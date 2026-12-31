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

const EDGE: u32 = 448;
/// For big tiles on a fine screen.
const BIG: u32 = 1024;
const BUDGET: u64 = 400 << 20;
const WORKERS: usize = 3;
/// Threads that read shapes, and how much of a file they read: more only if the size does not stand in the first part (a big
/// profile or preview comes before it).
const READERS: usize = 4;
const HEADS: [u64; 3] = [32 << 10, 256 << 10, 1 << 20];
/// More than this many wishes at once come from fast scrolling: the oldest are forgotten, the page asks again.
const MOST_WISHES: usize = 400;

type Answer = Box<dyn FnOnce(Option<(Vec<u8>, &'static str)>) + Send>;

#[derive(Default)]
struct Wishes {
    /// The newest last: what is on the screen now is made first.
    list: Vec<(PathBuf, bool, Answer)>,
    started: bool,
}

pub struct Thumbs {
    folder: PathBuf,
    wishes: Arc<(Mutex<Wishes>, Condvar)>,
    stored: AtomicUsize,
    lengths: Mutex<HashMap<PathBuf, i64>>,
}

/// The file's name in the cache: another size or time of the file is another picture.
fn key(path: &Path, edge: u32) -> Option<String> {
    let m = std::fs::metadata(path).ok()?;
    let t = m.modified().ok()?.duration_since(SystemTime::UNIX_EPOCH).ok()?.as_nanos();
    // 3: films held upright were drawn wrongly until 2.0.1 (included)
    let made = if kinds::of(path).is_some_and(Kind::is_film) { 3 } else { 2 };
    let text = format!("{made}|{edge}|{}|{}|{t}", lu_core::paths::key(path), m.len());
    let d = ring::digest::digest(&ring::digest::SHA1_FOR_LEGACY_USE_ONLY, text.as_bytes());
    Some(d.as_ref().iter().map(|b| format!("{b:02x}")).collect())
}

impl Thumbs {
    pub fn new(folder: PathBuf) -> Thumbs {
        Thumbs { folder, wishes: Arc::default(), stored: AtomicUsize::new(0), lengths: Mutex::default() }
    }

    /// Answers now or later, on another thread. `big`: the finer one.
    pub fn ask(self: &Thumbs, state: &Arc<crate::AppState>, path: PathBuf, big: bool, answer: Answer) {
        let (m, more) = &*self.wishes;
        let mut w = lock(m);
        if !w.started {
            w.started = true;
            for i in 0..WORKERS {
                let s = state.clone();
                _ = std::thread::Builder::new().name(format!("thumb-{i}")).spawn(move || s.thumbs.work());
            }
        }
        w.list.push((path, big, answer));
        let forgotten = (w.list.len() > MOST_WISHES).then(|| w.list.remove(0));
        drop(w);
        more.notify_one();
        if let Some((.., a)) = forgotten {
            a(None);
        }
    }

    fn work(&self) {
        quietly();
        let (m, more) = &*self.wishes;
        loop {
            let (path, big, answer) = {
                let mut w = lock(m);
                loop {
                    if let Some(x) = w.list.pop() {
                        break x;
                    }
                    w = more.wait(w).unwrap_or_else(|e| e.into_inner());
                }
            };
            let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| self.get(&path, if big { BIG } else { EDGE }))).unwrap_or(None);
            answer(r);
        }
    }

    /// The bytes of a small picture and their type.
    fn get(&self, path: &Path, edge: u32) -> Option<(Vec<u8>, &'static str)> {
        let k = key(path, edge)?;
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
        let small = if kinds::of(path).is_some_and(Kind::is_film) { self.film(path, edge)? } else { decode::thumb(path, edge, &Screen::default()).ok()? };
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

    fn film(&self, path: &Path, edge: u32) -> Option<Pixels> {
        lu_canvas::mpv::load(&crate::mpvlib::path().ok()?).ok()?;
        let mut p = Peek::open(&Where::File(path.into()), (edge, edge)).ok()?;
        let ms = (p.length * 1000.0) as i64;
        lock(&self.lengths).insert(path.into(), ms);
        if std::fs::create_dir_all(&self.folder).is_ok() {
            _ = std::fs::write(self.folder.join(format!("{}.dur", key(path, EDGE)?)), ms.to_string());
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
        let ms = std::fs::read_to_string(self.folder.join(format!("{}.dur", key(path, EDGE)?))).ok()?.trim().parse().ok()?;
        lock(&self.lengths).insert(path.into(), ms);
        Some(ms)
    }

    /// How wide the file's picture is for its height, upright: from its first bytes, or from the small picture that was made
    /// of it before. None: only its small picture will tell.
    fn shape(&self, path: &Path) -> Option<f32> {
        let kind = kinds::of(path).filter(|_| path.is_absolute())?;
        let made = || head(&self.folder.join(format!("{}.thumb", key(path, EDGE)?)), HEADS[0]).and_then(|b| decode::head_size(Path::new("a.jpg"), &b));
        // a file that lies in the cloud only would be fetched
        let own = || (!kind.is_film() && kind != Kind::Raw && !away(path)).then(|| HEADS.iter().find_map(|n| decode::head_size(path, &head(path, *n)?))).flatten();
        let (w, h) = own().or_else(made)?;
        (w > 0 && h > 0).then(|| w as f32 / h as f32)
    }

    /// The shapes of many files, in their order.
    pub fn shapes(&self, paths: &[PathBuf]) -> Vec<Option<f32>> {
        let one = |p: &PathBuf| std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| self.shape(p))).unwrap_or(None);
        let part = paths.len().div_ceil(READERS).max(16);
        let read = |c: &[PathBuf]| {
            quietly();
            c.iter().map(one).collect::<Vec<_>>()
        };
        std::thread::scope(|s| {
            let all: Vec<_> = paths.chunks(part).map(|c| (c.len(), s.spawn(move || read(c)))).collect();
            all.into_iter().flat_map(|(n, t)| t.join().unwrap_or_else(|_| vec![None; n])).collect()
        })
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

/// The first `most` bytes.
fn head(path: &Path, most: u64) -> Option<Vec<u8>> {
    use std::io::Read;
    let mut b = Vec::new();
    std::fs::File::open(path).ok()?.take(most).read_to_end(&mut b).ok()?;
    Some(b)
}

/// Only a stand-in is here; reading it would bring the whole file from the cloud, or from a tape.
fn away(path: &Path) -> bool {
    use std::os::windows::fs::MetadataExt;
    const OFFLINE: u32 = 0x1000 | 0x4_0000 | 0x40_0000; // OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS
    std::fs::metadata(path).is_ok_and(|m| m.file_attributes() & OFFLINE != 0)
}

/// The big picture goes first, and so do the other programs, also while this one is moved ahead (`app_shell::quick`).
fn quietly() {
    use windows::Win32::System::Threading::{GetCurrentThread, SetThreadPriority, THREAD_PRIORITY_LOWEST};
    // SAFETY: this thread's own priority.
    unsafe { _ = SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_LOWEST) };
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
        let (a, kind) = t.get(&photo, EDGE).unwrap();
        assert_eq!(kind, "image/jpeg");
        assert_eq!(std::fs::read_dir(d.join("cache")).unwrap().count(), 1);
        assert_eq!(t.get(&photo, EDGE).unwrap().0, a);
        std::thread::sleep(std::time::Duration::from_millis(20));
        write(40);
        assert_ne!(t.get(&photo, EDGE).unwrap().0, a);
        assert_eq!(t.get(&d.join("none.jpg"), EDGE), None);
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn shapes_come_from_the_first_bytes() {
        let d = std::env::temp_dir().join(format!("lu_shape_{}", std::process::id()));
        _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        // noise: much longer than what is read of it
        let mut n = 7u32;
        let noise: Vec<u8> = (0..1200 * 800).flat_map(|_| { n = n.wrapping_mul(1_664_525).wrapping_add(1_013_904_223); let [a, b, c, _] = n.to_be_bytes(); [a, b, c, 255] }).collect();
        let p = Pixels::new(1200, 800, noise, true).unwrap();
        std::fs::write(d.join("a.jpg"), save::small(&p, save::Format::Jpeg).unwrap()).unwrap();
        std::fs::write(d.join("b.png"), save::small(&p, save::Format::Png).unwrap()).unwrap();
        assert!(std::fs::metadata(d.join("a.jpg")).unwrap().len() > HEADS[1] && std::fs::metadata(d.join("b.png")).unwrap().len() > HEADS[1]);
        std::fs::write(d.join("c.svg"), r#"<svg xmlns="http://www.w3.org/2000/svg" width="30" height="60"/>"#).unwrap();
        std::fs::write(d.join("d.jpg"), b"no picture").unwrap();
        let t = Thumbs::new(d.join("cache"));
        let names = ["a.jpg", "b.png", "c.svg", "d.jpg", "none.jpg", "e.mp4", "f.txt"];
        let mut all: Vec<PathBuf> = names.iter().map(|n| d.join(n)).collect();
        all.push("a.jpg".into());
        assert_eq!(t.shapes(&all), [Some(1.5), Some(1.5), Some(0.5), None, None, None, None, None]);
        assert_eq!(t.shapes(&[]), []);
        // what stands in for a file in the cloud is not read
        let set = |b: &str| assert!(std::process::Command::new("attrib").arg(b).arg(d.join("b.png")).status().unwrap().success());
        set("+o");
        assert_eq!(t.shapes(&all[..2]), [Some(1.5), None]);
        set("-o");
        // a big one is made for itself and is finer
        let len = |b: &[u8]| decode::size(Path::new("a.jpg"), b).map(|(w, h, _)| (w, h)).unwrap();
        assert_eq!((len(&t.get(&all[0], EDGE).unwrap().0).0, len(&t.get(&all[0], BIG).unwrap().0).0), (EDGE, BIG));
        // the small one that is there now stands in for what is not read
        set("+o");
        _ = t.get(&all[1], EDGE).unwrap();
        assert!((t.shapes(&all[1..2])[0].unwrap() - 1.5).abs() < 0.01);
        set("-o");
        // more than one part, the order stays
        let many: Vec<PathBuf> = (0..100).map(|i| all[i % 3].clone()).collect();
        let got = t.shapes(&many);
        assert!(got.len() == 100 && got.iter().enumerate().all(|(i, s)| *s == Some(if i % 3 == 2 { 0.5 } else { 1.5 })));
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn a_black_frame_is_no_picture() {
        assert!(dark(&Pixels::new(100, 100, [3, 3, 3, 255].repeat(10_000), true).unwrap()));
        assert!(!dark(&Pixels::new(100, 100, [90, 3, 3, 255].repeat(10_000), true).unwrap()));
    }
}
