//! The little picture above a film's time bar. Its own decoder, so the film itself is not disturbed.
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering::SeqCst};

use lu_canvas::mpv::Peek;
use lu_image::motion::Where;
use lu_image::save;

use crate::lock;

const EDGE: (u32, u32) = (400, 280);
const MOST_KEPT: usize = 240;

#[derive(Default)]
pub struct Peep {
    open: Mutex<Option<(PathBuf, Peek)>>,
    newest: AtomicU64,
    kept: Mutex<(PathBuf, HashMap<(i64, bool), Vec<u8>>)>,
}

impl Peep {
    /// The frame at `at` seconds as a JPEG. None: a newer wish came, or there is nothing to see. `exact`: this very moment, not
    /// only the key frame near it.
    pub fn frame(&self, path: PathBuf, at: f64, exact: bool) -> Option<Vec<u8>> {
        let mine = self.newest.fetch_add(1, SeqCst) + 1;
        let key = ((at * 5.0).round() as i64, exact);
        {
            let mut k = lock(&self.kept);
            if k.0 != path {
                *k = (path.clone(), HashMap::new());
            }
            if let Some(b) = k.1.get(&key) {
                return Some(b.clone());
            }
        }
        let mut o = lock(&self.open);
        if self.newest.load(SeqCst) != mine {
            return None;
        }
        if o.as_ref().is_none_or(|(p, _)| *p != path) {
            *o = None;
            lu_canvas::mpv::load(&crate::mpvlib::path().ok()?).ok()?;
            *o = Some((path.clone(), Peek::open(&Where::File(path.clone()), EDGE).ok()?));
        }
        let p = o.as_mut()?.1.frame(at.max(0.0), exact).ok()?;
        drop(o);
        let b = save::small(&p, save::Format::Jpeg).ok()?;
        let mut k = lock(&self.kept);
        if k.0 == path {
            if k.1.len() >= MOST_KEPT {
                k.1.clear();
            }
            k.1.insert(key, b.clone());
        }
        Some(b)
    }

    /// Lets the file go: it may be deleted or renamed now.
    pub fn close(&self) {
        self.newest.fetch_add(1, SeqCst);
        *lock(&self.open) = None;
    }
}
