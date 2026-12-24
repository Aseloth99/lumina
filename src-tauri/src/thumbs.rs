//! Small pictures for the strip and the gallery: `http://lumina.localhost/thumb?p=<path>&m=<modified>`. Kept on the disk.
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::SystemTime;

use lu_canvas::mpv::Peek;
use lu_core::kinds::{self, Kind};
use lu_image::color::Screen;
use lu_image::motion::Where;
use lu_image::{Pixels, decode, save};

use crate::lock;

pub const EDGE: u32 = 448;
const BUDGET: u64 = 400 << 20;
const WORKERS: usize = 3;
/// More than this many wishes at once come from fast scrolling: the oldest are forgotten, the page asks again.
const MOST_WISHES: usize = 400;

type Answer = Box<dyn FnOnce(Option<(Vec<u8>, &'static str)>) + Send>;

#[derive(Default)]
struct Wishes {
    /// The newest last: what is on the screen now is made first.
    list: Vec<(PathBuf, Answer)>,
    started: bool,
}

pub struct Thumbs {
    folder: PathBuf,
    wishes: Arc<(Mutex<Wishes>, Condvar)>,
    stored: AtomicUsize,
    lengths: Mutex<HashMap<PathBuf, i64>>,
}

/// The file's name in the cache: another size or time of the file is another picture.
fn key(path: &Path) -> Option<String> {
    let m = std::fs::metadata(path).ok()?;
    let t = m.modified().ok()?.duration_since(SystemTime::UNIX_EPOCH).ok()?.as_nanos();
    // 3: films held upright were drawn wrongly until 2.0.1 (included)
    let made = if kinds::of(path).is_some_and(Kind::is_film) { 3 } else { 2 };
    let text = format!("{made}|{EDGE}|{}|{}|{t}", lu_core::paths::key(path), m.len());
    let d = ring::digest::digest(&ring::digest::SHA1_FOR_LEGACY_USE_ONLY, text.as_bytes());
    Some(d.as_ref().iter().map(|b| format!("{b:02x}")).collect())
}

impl Thumbs {
    pub fn new(folder: PathBuf) -> Thumbs {
        Thumbs { folder, wishes: Arc::default(), stored: AtomicUsize::new(0), lengths: Mutex::default() }
    }

    /// Answers now or later, on another thread.
    pub fn ask(self: &Thumbs, state: &Arc<crate::AppState>, path: PathBuf, answer: Answer) {
        let (m, more) = &*self.wishes;
        let mut w = lock(m);
        if !w.started {
            w.started = true;
            for i in 0..WORKERS {
                let s = state.clone();
                _ = std::thread::Builder::new().name(format!("thumb-{i}")).spawn(move || s.thumbs.work());
            }
        }
        w.list.push((path, answer));
        let forgotten = (w.list.len() > MOST_WISHES).then(|| w.list.remove(0));
        drop(w);
        more.notify_one();
        if let Some((_, a)) = forgotten {
            a(None);
        }
    }

    fn work(&self) {
        use windows::Win32::System::Threading::{GetCurrentThread, SetThreadPriority, THREAD_PRIORITY_BELOW_NORMAL};
        // SAFETY: this thread's own priority: the big picture goes first.
        unsafe { _ = SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL) };
        let (m, more) = &*self.wishes;
        loop {
            let (path, answer) = {
                let mut w = lock(m);
                loop {
                    if let Some(x) = w.list.pop() {
                        break x;
                    }
                    w = more.wait(w).unwrap_or_else(|e| e.into_inner());
                }
            };
            let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| self.get(&path))).unwrap_or(None);
            answer(r);
        }
    }

    /// The bytes of a small picture and their type.
    pub fn get(&self, path: &Path) -> Option<(Vec<u8>, &'static str)> {
        let k = key(path)?;
        let file = self.folder.join(format!("{k}.thumb"));
        if let Ok(b) = std::fs::read(&file).as_ref()
            && !b.is_empty()
        {
            // the time of the last use decides what goes first when there is no more room
            if let Ok(f) = std::fs::OpenOptions::new().append(true).open(&file) {
                _ = f.set_modified(SystemTime::now());
            }
            return Some((b.clone(), kind(b)));
        }
        let small = if kinds::of(path).is_some_and(Kind::is_film) { self.film(path, &k)? } else { decode::thumb(path, EDGE, &Screen::default()).ok()? };
        let format = if small.opaque { save::Format::Jpeg } else { save::Format::Png };
        let b = save::small(&small, format).ok()?;
        if std::fs::create_dir_all(&self.folder).is_ok() {
            _ = lu_core::files::replace(&file, &b);
            if self.stored.fetch_add(1, Ordering::Relaxed) % 400 == 399 {
                self.prune();
            }
        }
        let t = kind(&b);
        Some((b, t))
    }

    fn film(&self, path: &Path, k: &str) -> Option<Pixels> {
        lu_canvas::mpv::load(&crate::mpvlib::path().ok()?).ok()?;
        let mut p = Peek::open(&Where::File(path.into()), (EDGE, EDGE)).ok()?;
        let ms = (p.length * 1000.0) as i64;
        lock(&self.lengths).insert(path.into(), ms);
        if std::fs::create_dir_all(&self.folder).is_ok() {
            _ = std::fs::write(self.folder.join(format!("{k}.dur")), ms.to_string());
        }
        // the very first frame is often black
        let at = (p.length * 0.1).min(3.0);
        let first = p.frame(at, false).ok()?;
        if dark(&first) { p.frame((p.length * 0.3).min(20.0), false).ok().filter(|q| !dark(q)).or(Some(first)) } else { Some(first) }
    }

    /// How long a film is, as far as its small picture was made. Milliseconds.
    pub fn length(&self, path: &Path) -> Option<i64> {
        if let Some(l) = lock(&self.lengths).get(path) {
            return Some(*l);
        }
        let ms = std::fs::read_to_string(self.folder.join(format!("{}.dur", key(path)?))).ok()?.trim().parse().ok()?;
        lock(&self.lengths).insert(path.into(), ms);
        Some(ms)
    }

    /// Makes room: what was used longest ago goes first.
    pub fn prune(&self) {
        let mut all: Vec<(SystemTime, u64, PathBuf)> = std::fs::read_dir(&self.folder)
            .into_iter()
            .flatten()
            .flatten()
            .filter_map(|e| {
                let m = e.metadata().ok()?;
                Some((m.modified().ok()?, m.len(), e.path()))
            })
            .collect();
        let mut sum: u64 = all.iter().map(|a| a.1).sum();
        if sum <= BUDGET {
            return;
        }
        all.sort();
        for (_, n, p) in all {
            if sum <= BUDGET / 5 * 4 {
                break;
            }
            if std::fs::remove_file(p).is_ok() {
                sum -= n;
            }
        }
    }
}

fn kind(b: &[u8]) -> &'static str {
    if b.starts_with(b"\x89PNG") { "image/png" } else { "image/jpeg" }
}

/// Nearly nothing to see.
fn dark(p: &Pixels) -> bool {
    let q = p.rgba.as_chunks::<4>().0;
    let sum: u64 = q.iter().step_by(37).map(|p| p[0].max(p[1]).max(p[2]) as u64).sum();
    sum / (q.len() as u64 / 37 + 1) < 14
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_small_picture_is_made_once_and_again_after_a_change() {
        let d = std::env::temp_dir().join(format!("lu_thumb_{}", std::process::id()));
        _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        let photo = d.join("a.bmp");
        let write = |c: u8| {
            let p = Pixels::new(900, 600, [c, 20, 30, 255].repeat(540_000), true).unwrap();
            std::fs::write(&photo, save::small(&p, save::Format::Jpeg).unwrap()).unwrap();
        };
        write(200);
        let t = Thumbs::new(d.join("cache"));
        let (a, kind) = t.get(&photo).unwrap();
        assert_eq!(kind, "image/jpeg");
        assert_eq!(std::fs::read_dir(d.join("cache")).unwrap().count(), 1);
        assert_eq!(t.get(&photo).unwrap().0, a);
        std::thread::sleep(std::time::Duration::from_millis(20));
        write(40);
        assert_ne!(t.get(&photo).unwrap().0, a);
        assert_eq!(t.get(&d.join("none.jpg")), None);
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn a_black_frame_is_no_picture() {
        assert!(dark(&Pixels::new(100, 100, [3, 3, 3, 255].repeat(10_000), true).unwrap()));
        assert!(!dark(&Pixels::new(100, 100, [90, 3, 3, 255].repeat(10_000), true).unwrap()));
    }
}
