//! The files of a folder that can be shown, in order; a Live Photo and its film are one item.
use std::{
    collections::HashMap,
    fs,
    io,
    path::{Path, PathBuf},
    time::SystemTime,
};

use crate::{
    kinds::{self, Kind},
    paths::{lower, name},
    sort::{Sort, natural},
};

#[derive(Debug, Clone, PartialEq)]
pub struct Item {
    pub path: PathBuf,
    pub kind: Kind,
    pub size: u64,
    /// Milliseconds since 1970.
    pub modified: i64,
    /// When the picture was taken, once somebody has read it.
    pub taken: Option<i64>,
    /// The film that belongs to this photo (IMG_1.MOV beside IMG_1.HEIC).
    pub live: Option<PathBuf>,
}

impl Item {
    pub fn name(&self) -> String {
        name(&self.path)
    }

    fn date(&self) -> i64 {
        self.taken.unwrap_or(self.modified)
    }
}

const LIVE_STILL: &[&str] = &["heic", "heif", "hif", "jpg", "jpeg", "png"];
const LIVE_FILM: &[&str] = &["mov", "mp4", "m4v"];
/// The film of a Live Photo lasts about three seconds. Something bigger is a film of its own that happens to have a picture
/// with the same name (a poster): it must stay reachable.
const LIVE_FILM_MAX: u64 = 80 << 20;

pub fn millis(t: SystemTime) -> i64 {
    match t.duration_since(SystemTime::UNIX_EPOCH) {
        Ok(d) => d.as_millis() as i64,
        Err(e) => -(e.duration().as_millis() as i64),
    }
}

/// Everything in `folder` that can be shown, unordered. Folders inside it are not entered.
pub fn scan(folder: &Path) -> io::Result<Vec<Item>> {
    let mut items = vec![];
    for entry in fs::read_dir(folder)? {
        let Ok(entry) = entry else { continue };
        let path = entry.path();
        let Some(kind) = kinds::of(&path) else { continue };
        // Windows delivers these with the name: no file is touched
        let Ok(m) = entry.metadata() else { continue };
        if m.is_dir() {
            continue;
        }
        items.push(Item { path, kind, size: m.len(), modified: m.modified().map(millis).unwrap_or(0), taken: None, live: None });
    }
    Ok(pair(items))
}

/// One item for a single file, for the time until its folder has been read.
pub fn single(path: &Path) -> io::Result<Item> {
    let m = fs::metadata(path)?;
    let kind = kinds::of(path).unwrap_or(Kind::Photo);
    Ok(Item { path: path.to_path_buf(), kind, size: m.len(), modified: m.modified().map(millis).unwrap_or(0), taken: None, live: None })
}

/// `img_1` for IMG_1.MOV and IMG_1_HEVC.MOV.
fn live_stem(path: &Path) -> String {
    let s = lower(&crate::paths::stem(path));
    s.strip_suffix("_hevc").map(str::to_string).unwrap_or(s)
}

fn pair(items: Vec<Item>) -> Vec<Item> {
    let is = |i: &Item, l: &[&str]| l.contains(&kinds::ext(&i.path).as_str());
    let mut films: HashMap<String, PathBuf> = HashMap::new();
    for i in items.iter().filter(|i| i.kind == Kind::Film && i.size <= LIVE_FILM_MAX && is(i, LIVE_FILM)) {
        let e = films.entry(live_stem(&i.path)).or_insert_with(|| i.path.clone());
        // the plain name wins over _HEVC
        if lower(&crate::paths::stem(&i.path)) == live_stem(&i.path) {
            *e = i.path.clone();
        }
    }
    let stills: std::collections::HashSet<String> =
        items.iter().filter(|i| i.kind == Kind::Photo && is(i, LIVE_STILL)).map(|i| lower(&crate::paths::stem(&i.path))).collect();
    items
        .into_iter()
        .filter(|i| !(i.kind == Kind::Film && i.size <= LIVE_FILM_MAX && is(i, LIVE_FILM) && stills.contains(&live_stem(&i.path))))
        .map(|mut i| {
            if i.kind == Kind::Photo && is(&i, LIVE_STILL) {
                i.live = films.get(&lower(&crate::paths::stem(&i.path))).cloned();
            }
            i
        })
        .collect()
}

/// The photo whose film this is, when it lies beside it.
pub fn still_of(film: &Path) -> Option<PathBuf> {
    if !LIVE_FILM.contains(&kinds::ext(film).as_str()) || fs::metadata(film).ok()?.len() > LIVE_FILM_MAX {
        return None;
    }
    let stem = crate::paths::stem(film);
    let stem = if lower(&stem).ends_with("_hevc") { &stem[..stem.len() - 5] } else { &stem };
    LIVE_STILL.iter().map(|e| film.with_file_name(format!("{stem}.{e}"))).find(|p| p.is_file()).map(real_name)
}

/// The film files that belong to a photo: they are deleted, renamed and moved with it.
pub fn films_of(photo: &Path) -> Vec<PathBuf> {
    if !LIVE_STILL.contains(&kinds::ext(photo).as_str()) {
        return vec![];
    }
    let stem = crate::paths::stem(photo);
    let mut out: Vec<PathBuf> = vec![];
    for tail in ["", "_HEVC"] {
        for e in LIVE_FILM {
            let p = photo.with_file_name(format!("{stem}{tail}.{e}"));
            if fs::metadata(&p).is_ok_and(|m| m.is_file() && m.len() <= LIVE_FILM_MAX) {
                out.push(real_name(p));
            }
        }
    }
    out
}

/// The name as it is written on the disk (`x.jpg` was asked for, `X.JPG` lies there).
pub fn real_name(p: PathBuf) -> PathBuf {
    match (fs::canonicalize(&p), p.parent()) {
        (Ok(c), Some(dir)) => c.file_name().map(|n| dir.join(n)).unwrap_or(p),
        _ => p,
    }
}

pub fn order(items: &mut [Item], by: Sort) {
    // the names are taken once, not at every comparison
    let names: HashMap<PathBuf, String> = items.iter().map(|i| (i.path.clone(), i.name())).collect();
    let by_name = |a: &Item, b: &Item| natural(&names[&a.path], &names[&b.path]).then_with(|| names[&a.path].cmp(&names[&b.path]));
    items.sort_by(|a, b| match by {
        Sort::DateAsc => a.date().cmp(&b.date()).then_with(|| by_name(a, b)),
        Sort::DateDesc => b.date().cmp(&a.date()).then_with(|| by_name(b, a)),
        Sort::NameAsc => by_name(a, b),
        Sort::NameDesc => by_name(b, a),
        Sort::SizeAsc => a.size.cmp(&b.size).then_with(|| by_name(a, b)),
        Sort::SizeDesc => b.size.cmp(&a.size).then_with(|| by_name(b, a)),
    });
}

pub fn position(items: &[Item], path: &Path) -> Option<usize> {
    items.iter().position(|i| i.path == path).or_else(|| {
        let n = lower(&name(path));
        items.iter().position(|i| lower(&i.name()) == n)
    })
}

/// Where to stand after the folder changed: on the same file; when it is gone, on the next one that is still there, else the
/// one before.
pub fn after_change(old: &[Item], at: usize, new: &[Item]) -> Option<usize> {
    if new.is_empty() {
        return None;
    }
    let find = |i: &Item| new.iter().position(|n| lower(&n.name()) == lower(&i.name()));
    let at_end = at.min(old.len());
    old[at_end..].iter().find_map(find).or_else(|| old[..at_end].iter().rev().find_map(find)).or(Some(at.min(new.len() - 1)))
}

/// One step; None: there is nothing in that direction (the list does not run in a circle unless `round`).
pub fn step(len: usize, at: usize, by: i32, round: bool) -> Option<usize> {
    if len == 0 {
        return None;
    }
    let to = at as i64 + by as i64;
    if (0..len as i64).contains(&to) {
        Some(to as usize)
    } else if round && len > 1 {
        Some(to.rem_euclid(len as i64) as usize)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn folder(files: &[(&str, usize)]) -> tempdir::Dir {
        let d = tempdir::Dir::new();
        for (n, size) in files {
            fs::write(d.path().join(n), vec![0u8; *size]).unwrap();
        }
        d
    }

    mod tempdir {
        use std::{
            path::{Path, PathBuf},
            sync::atomic::{AtomicU32, Ordering},
        };
        pub struct Dir(PathBuf);
        impl Dir {
            pub fn new() -> Dir {
                static N: AtomicU32 = AtomicU32::new(0);
                let p = std::env::temp_dir().join(format!("lu-core-{}-{}", std::process::id(), N.fetch_add(1, Ordering::Relaxed)));
                std::fs::create_dir_all(&p).unwrap();
                Dir(p)
            }
            pub fn path(&self) -> &Path {
                &self.0
            }
        }
        impl Drop for Dir {
            fn drop(&mut self) {
                let _ = std::fs::remove_dir_all(&self.0);
            }
        }
    }

    fn names(items: &[Item]) -> Vec<String> {
        items.iter().map(Item::name).collect()
    }

    #[test]
    fn a_live_photo_is_one_item() {
        let d = folder(&[("IMG_1.HEIC", 5), ("img_1.mov", 5), ("IMG_2.JPG", 5), ("IMG_2_HEVC.MOV", 5), ("film.mp4", 5), ("poster.jpg", 5), ("poster.mkv", 5), ("x.txt", 5)]);
        let mut v = scan(d.path()).unwrap();
        order(&mut v, Sort::NameAsc);
        assert_eq!(names(&v), ["film.mp4", "IMG_1.HEIC", "IMG_2.JPG", "poster.jpg", "poster.mkv"]);
        assert_eq!(v[1].live.as_deref(), Some(d.path().join("img_1.mov").as_path()));
        assert!(v[2].live.is_some());
        assert!(v[3].live.is_none(), "a film in a container phones never use is no Live Photo");
        assert_eq!(films_of(&d.path().join("IMG_1.HEIC")), [d.path().join("img_1.mov")]);
        assert_eq!(still_of(&d.path().join("img_1.mov")), Some(d.path().join("IMG_1.HEIC")));
        assert_eq!(still_of(&d.path().join("film.mp4")), None);
    }

    fn item(name: &str, modified: i64, size: u64) -> Item {
        Item { path: PathBuf::from(format!(r"C:\f\{name}")), kind: Kind::Photo, size, modified, taken: None, live: None }
    }

    #[test]
    fn orders() {
        let mut v = vec![item("b10.jpg", 3, 1), item("b2.jpg", 3, 9), item("a.jpg", 7, 5)];
        order(&mut v, Sort::DateAsc);
        assert_eq!(names(&v), ["b2.jpg", "b10.jpg", "a.jpg"]);
        order(&mut v, Sort::DateDesc);
        assert_eq!(names(&v), ["a.jpg", "b10.jpg", "b2.jpg"]);
        order(&mut v, Sort::NameAsc);
        assert_eq!(names(&v), ["a.jpg", "b2.jpg", "b10.jpg"]);
        order(&mut v, Sort::SizeDesc);
        assert_eq!(names(&v), ["b2.jpg", "a.jpg", "b10.jpg"]);
        // the day it was taken counts, not the day it was copied
        v.iter_mut().find(|i| i.name() == "a.jpg").unwrap().taken = Some(1);
        order(&mut v, Sort::DateAsc);
        assert_eq!(names(&v)[0], "a.jpg");
    }

    #[test]
    fn after_a_change_the_eye_stays_where_it_was() {
        let old = [item("a", 0, 0), item("b", 0, 0), item("c", 0, 0), item("d", 0, 0)];
        let new = [item("a", 0, 0), item("d", 0, 0)];
        assert_eq!(after_change(&old, 1, &new), Some(1), "the next one that is left");
        assert_eq!(after_change(&old, 0, &new), Some(0));
        assert_eq!(after_change(&old, 3, &[item("a", 0, 0)]), Some(0));
        assert_eq!(after_change(&old, 2, &[]), None);
        assert_eq!(after_change(&[], 0, &new), Some(0));
    }

    #[test]
    fn steps_stop_at_the_ends_or_run_round() {
        assert_eq!(step(3, 2, 1, false), None);
        assert_eq!(step(3, 2, 1, true), Some(0));
        assert_eq!(step(3, 0, -1, true), Some(2));
        assert_eq!(step(3, 0, 2, false), Some(2));
        assert_eq!(step(1, 0, 1, true), None);
        assert_eq!(step(0, 0, 1, true), None);
    }
}
