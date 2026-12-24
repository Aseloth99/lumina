//! From a file to a picture on the graphics card. Nothing here knows a window: whoever wants a picture gets it from the memory,
//! from somebody who is just making it, or makes it.
use std::collections::{HashSet, VecDeque};
use std::path::Path;
use std::sync::{Arc, Condvar, Mutex};

use lu_canvas::{Gpu, Sheet};
use lu_core::list::Item;
use lu_image::color::Screen;
use lu_image::decode::{self, Shot};
use lu_image::motion::{self, Film};
use lu_image::svg::Drawing;
use lu_image::{Error, Turn};

use crate::lock;

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct Key {
    path: String,
    modified: i64,
    size: u64,
    /// The colours of the monitor it was made for.
    screen: u64,
}

impl Key {
    pub fn of(item: &Item, screen: &Screen) -> Key {
        Key { path: lu_core::paths::key(&item.path), modified: item.modified, size: item.size, screen: screen.key() }
    }
}

/// A picture that can be shown at once.
pub struct Ready {
    pub sheet: Arc<Sheet>,
    pub turn: Turn,
    /// Upright.
    pub full: (u32, u32),
    pub quick: bool,
    pub torn: bool,
    pub pages: u32,
    pub may_move: bool,
    pub hdr: bool,
    pub format: &'static str,
    pub drawing: Option<Arc<Drawing>>,
    /// The film inside a .livp.
    pub film: Option<Film>,
}

/// So much of the graphics card's memory (or, on small computers, of the main memory) old pictures may hold.
const MOST_BYTES: usize = 640 << 20;
const MOST: usize = 24;

#[derive(Default)]
struct Shelf {
    /// The newest last.
    ready: VecDeque<(Key, Arc<Ready>)>,
    making: HashSet<(Key, bool)>,
    /// The quick picture and the file of the last few that were asked for.
    quick: VecDeque<(Key, Option<Arc<Ready>>)>,
    files: VecDeque<(Key, Arc<Vec<u8>>)>,
}

impl Shelf {
    fn put(&mut self, k: Key, r: Arc<Ready>) {
        self.ready.retain(|(o, _)| *o != k);
        self.ready.push_back((k, r));
        while self.ready.len() > 1 && (self.ready.len() > MOST || self.ready.iter().map(|(_, r)| r.sheet.weight()).sum::<usize>() > MOST_BYTES) {
            self.ready.pop_front();
        }
    }

    fn get(&mut self, k: &Key) -> Option<Arc<Ready>> {
        let i = self.ready.iter().position(|(o, _)| o == k)?;
        let e = self.ready.remove(i)?;
        let r = e.1.clone();
        self.ready.push_back(e);
        Some(r)
    }
}

#[derive(Default)]
pub struct Loader {
    shelf: Mutex<Shelf>,
    done: Condvar,
}

/// Says at its end that a picture is no longer being made, also when the decoder panicked.
struct Making<'a>(&'a Loader, (Key, bool));

impl Drop for Making<'_> {
    fn drop(&mut self) {
        lock(&self.0.shelf).making.remove(&self.1);
        self.0.done.notify_all();
    }
}

impl Loader {
    /// What is there already, the whole picture.
    pub fn at_hand(&self, k: &Key) -> Option<Arc<Ready>> {
        lock(&self.shelf).get(k)
    }

    /// Other pictures of the same file after it was changed, or after the graphics card was reset.
    pub fn forget(&self, path: Option<&Path>) {
        let mut s = lock(&self.shelf);
        let key = path.map(lu_core::paths::key);
        let other = |k: &Key| key.as_ref().is_some_and(|p| *p != k.path);
        s.ready.retain(|(k, _)| other(k));
        s.quick.retain(|(k, _)| other(k));
        s.files.retain(|(k, _)| other(k));
    }

    /// Waits while somebody else makes this very picture. None: there is nobody, and now it is our turn.
    fn turn<'a, T>(&'a self, k: &Key, quick: bool, there: impl Fn(&mut Shelf) -> Option<T>) -> Result<T, Making<'a>> {
        let mut s = lock(&self.shelf);
        loop {
            if let Some(r) = there(&mut s) {
                return Ok(r);
            }
            if s.making.insert((k.clone(), quick)) {
                return Err(Making(self, (k.clone(), quick)));
            }
            s = self.done.wait(s).unwrap_or_else(|e| e.into_inner());
        }
    }

    fn file(&self, k: &Key, item: &Item) -> Result<Arc<Vec<u8>>, Error> {
        if let Some((_, b)) = lock(&self.shelf).files.iter().find(|(o, _)| o == k) {
            return Ok(b.clone());
        }
        let b = Arc::new(decode::read(&item.path)?);
        let mut s = lock(&self.shelf);
        s.files.push_back((k.clone(), b.clone()));
        while s.files.len() > 2 {
            s.files.pop_front();
        }
        Ok(b)
    }

    /// A picture for the size of the window, where that is quicker than the whole one.
    pub fn quick(&self, item: &Item, want: (u32, u32), screen: &Screen) -> Option<Arc<Ready>> {
        let k = Key::of(item, screen);
        let making = match self.turn(&k, true, |s| s.quick.iter().find(|(o, _)| *o == k).map(|(_, r)| r.clone())) {
            Ok(r) => return r,
            Err(m) => m,
        };
        let r = (|| {
            let bytes = self.file(&k, item).ok()?;
            let shot = decode::quick(&item.path, &bytes, want, screen)?;
            Some(Arc::new(on_card(shot, None).ok()?))
        })();
        let mut s = lock(&self.shelf);
        s.quick.push_back((k, r.clone()));
        while s.quick.len() > 3 {
            s.quick.pop_front();
        }
        drop(s);
        drop(making);
        r
    }

    /// `wanted` is asked right before the work begins.
    pub fn whole(&self, item: &Item, screen: &Screen, wanted: &dyn Fn() -> bool) -> Result<Arc<Ready>, Error> {
        let k = Key::of(item, screen);
        let making = match self.turn(&k, false, |s| s.get(&k)) {
            Ok(r) => return Ok(r),
            Err(m) => m,
        };
        if !wanted() {
            return Err(Error::Stopped);
        }
        let r = Arc::new(if item.kind == lu_core::kinds::Kind::Bundle {
            let (still, film) = motion::bundle(&item.path).map_err(|e| Error::Closed(e.to_string()))?;
            on_card(decode::full(Path::new("still"), &still, screen)?, film)?
        } else {
            let bytes = self.file(&k, item)?;
            on_card(decode::full(&item.path, &bytes, screen)?, None)?
        });
        let mut s = lock(&self.shelf);
        s.files.retain(|(o, _)| *o != k);
        s.put(k, r.clone());
        drop(s);
        drop(making);
        Ok(r)
    }
}

fn on_card(shot: Shot, film: Option<Film>) -> Result<Ready, Error> {
    let up = || Gpu::shared().and_then(|g| g.upload(&shot.pixels));
    // the card may have been reset at this very moment
    let sheet = up().or_else(|_| {
        std::thread::sleep(std::time::Duration::from_millis(300));
        up()
    });
    Ok(Ready {
        sheet: Arc::new(sheet.map_err(|e| Error::Failed(e.to_string()))?),
        turn: shot.turn,
        full: shot.full,
        quick: shot.quick,
        torn: shot.torn,
        pages: shot.pages,
        may_move: shot.may_move,
        hdr: shot.hdr,
        format: shot.format,
        drawing: shot.drawing.map(Arc::new),
        film,
    })
}

// ------------------------------------------------------------------------------------------------ who works

type Job = Box<dyn FnOnce() + Send>;

#[derive(Default)]
struct Desk {
    /// What somebody waits for: the newest first.
    now: Vec<Job>,
    /// What may be useful soon.
    later: VecDeque<Job>,
    busy: usize,
}

/// A few threads for pictures. The one asked for last is made first.
pub struct Pool {
    desk: Mutex<Desk>,
    more: Condvar,
}

const WORKERS: usize = 4;

impl Pool {
    pub fn new() -> Arc<Pool> {
        let p = Arc::new(Pool { desk: Mutex::default(), more: Condvar::new() });
        for i in 0..WORKERS {
            let p = p.clone();
            _ = std::thread::Builder::new().name(format!("load-{i}")).spawn(move || p.work());
        }
        p
    }

    fn work(&self) {
        loop {
            let job = {
                let mut d = lock(&self.desk);
                loop {
                    if let Some(j) = d.now.pop() {
                        d.busy += 1;
                        break j;
                    }
                    // one worker always stays free for what the user asks next
                    if d.busy < WORKERS - 1
                        && let Some(j) = d.later.pop_front()
                    {
                        d.busy += 1;
                        break j;
                    }
                    d = self.more.wait(d).unwrap_or_else(|e| e.into_inner());
                }
            };
            // (the panic hook has written it down)
            _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(job));
            lock(&self.desk).busy -= 1;
            self.more.notify_one();
        }
    }

    pub fn now(&self, f: impl FnOnce() + Send + 'static) {
        lock(&self.desk).now.push(Box::new(f));
        self.more.notify_one();
    }

    /// Takes the place of everything that was planned before.
    pub fn later(&self, jobs: Vec<Job>) {
        lock(&self.desk).later = jobs.into();
        self.more.notify_all();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering::SeqCst};
    use std::time::{Duration, Instant};

    fn key(n: &str) -> Key {
        Key { path: n.into(), modified: 0, size: 0, screen: 0 }
    }

    #[test]
    fn two_who_want_the_same_make_it_once() {
        let l = Arc::new(Loader::default());
        let made = Arc::new(AtomicUsize::new(0));
        let there = Arc::new(Mutex::new(false));
        let t: Vec<_> = (0..6)
            .map(|_| {
                let (l, made, there) = (l.clone(), made.clone(), there.clone());
                std::thread::spawn(move || {
                    if let Err(m) = l.turn(&key("a"), false, |_| there.lock().unwrap().then_some(())) {
                        made.fetch_add(1, SeqCst);
                        std::thread::sleep(Duration::from_millis(30));
                        *there.lock().unwrap() = true;
                        drop(m);
                    }
                })
            })
            .collect();
        t.into_iter().for_each(|t| t.join().unwrap());
        assert_eq!(made.load(SeqCst), 1);
        assert!(lock(&l.shelf).making.is_empty());
    }

    #[test]
    fn a_failure_lets_the_next_one_try() {
        let l = Loader::default();
        drop(l.turn(&key("a"), false, |_| None::<()>).err().unwrap());
        assert!(l.turn(&key("a"), false, |_| None::<()>).is_err(), "it is our turn again");
    }

    #[test]
    fn the_last_wish_comes_first_and_plans_do_not_take_every_worker() {
        let p = Pool::new();
        let seen = Arc::new(Mutex::new(vec![]));
        let gate = Arc::new((Mutex::new(false), Condvar::new()));
        for _ in 0..WORKERS {
            let g = gate.clone();
            p.now(move || {
                let mut o = g.0.lock().unwrap();
                while !*o {
                    o = g.1.wait(o).unwrap();
                }
                // (the four of them would otherwise take the wishes in any order)
                std::thread::sleep(Duration::from_millis(20));
            });
        }
        let t = Instant::now();
        while lock(&p.desk).busy < WORKERS && t.elapsed() < Duration::from_secs(20) {
            std::thread::sleep(Duration::from_millis(2));
        }
        for i in 0..3 {
            let s = seen.clone();
            p.now(move || s.lock().unwrap().push(i));
        }
        assert_eq!(lock(&p.desk).now.len(), 3);
        *gate.0.lock().unwrap() = true;
        gate.1.notify_all();
        while seen.lock().unwrap().len() < 3 && t.elapsed() < Duration::from_secs(20) {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(seen.lock().unwrap().len(), 3);
    }
}
