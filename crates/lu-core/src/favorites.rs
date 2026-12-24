//! Favourites: %APPDATA%\Lumina\favorites.json, the format of 1.x. Nothing is ever written into the pictures.
//!
//! Several windows (and an old 1.x beside us) may change the file at the same time: every change takes a short lock, reads the
//! newest file, applies itself to it and replaces the file as a whole. A record whose file is missing stays (a drive that is
//! not plugged in); only Lumina's own delete removes it.
use std::{
    collections::{BTreeMap, HashSet},
    fs::{self, File},
    io::{self, ErrorKind, Write},
    path::{Path, PathBuf},
    thread::sleep,
    time::{Duration, Instant, SystemTime},
};

use serde_json::{Map, Value, json};

use crate::paths::{display, key};

const LOCK_WAIT: Duration = Duration::from_secs(2);

#[derive(Debug, Clone, PartialEq)]
struct Entry {
    path: String,
    added: i64,
}

type Items = BTreeMap<String, Entry>;
type Mark = Option<(SystemTime, u64)>;

pub struct Favorites {
    file: PathBuf,
    items: Items,
    mark: Mark,
    loaded: bool,
}

enum Read {
    Items(Items, Mark),
    Broken(Mark),
    /// Locked or forbidden: nothing may be written over it.
    Closed,
}

fn parse(raw: &[u8]) -> Option<Items> {
    let raw = raw.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(raw);
    let v: Value = serde_json::from_slice(raw).ok()?;
    let mut out = Items::new();
    for e in v.get("items")?.as_object()?.values() {
        let Some(path) = e.get("path").and_then(Value::as_str).filter(|p| !p.trim().is_empty()) else { continue };
        let added = e.get("added").and_then(|a| a.as_i64().or(a.as_f64().map(|f| f as i64))).unwrap_or(0);
        out.insert(key(Path::new(path)), Entry { path: path.into(), added });
    }
    Some(out)
}

fn mark(file: &Path) -> io::Result<Mark> {
    match fs::metadata(file) {
        Ok(m) => Ok(Some((m.modified()?, m.len()))),
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

/// The lock is released with the handle, also when the program dies.
fn lock(file: &Path) -> Option<File> {
    let f = File::options().create(true).append(true).read(true).open(with_tail(file, ".lock")).ok()?;
    let end = Instant::now() + LOCK_WAIT;
    while f.try_lock().is_err() {
        if Instant::now() > end {
            break;
        }
        sleep(Duration::from_millis(5));
    }
    Some(f)
}

fn with_tail(file: &Path, tail: &str) -> PathBuf {
    let mut n = file.file_name().unwrap_or_default().to_os_string();
    n.push(tail);
    file.with_file_name(n)
}

/// Windows refuses to replace a file somebody is just reading.
fn replace(from: &Path, to: &Path) -> io::Result<()> {
    let mut last = Ok(());
    for _ in 0..12 {
        last = fs::rename(from, to);
        match &last {
            Err(e) if e.kind() == ErrorKind::PermissionDenied || e.raw_os_error() == Some(32) => sleep(Duration::from_millis(50)),
            _ => break,
        }
    }
    last
}

impl Favorites {
    pub fn new(file: PathBuf) -> Favorites {
        Favorites { file, items: Items::new(), mark: None, loaded: false }
    }

    fn read(&self) -> Read {
        for _ in 0..6 {
            let m = mark(&self.file).unwrap_or(None);
            match fs::read(&self.file) {
                Ok(raw) => return parse(&raw).map_or(Read::Broken(m), |i| Read::Items(i, m)),
                Err(e) if e.kind() == ErrorKind::NotFound => return Read::Items(Items::new(), None),
                Err(_) => sleep(Duration::from_millis(20)),
            }
        }
        Read::Closed
    }

    /// Reads the file again when it changed. True: the favourites are others now.
    pub fn refresh(&mut self) -> bool {
        if self.loaded && mark(&self.file).is_ok_and(|m| m == self.mark) {
            return false;
        }
        self.loaded = true;
        match self.read() {
            Read::Items(items, m) => {
                let changed = !items.keys().eq(self.items.keys());
                (self.items, self.mark) = (items, m);
                changed
            }
            Read::Broken(m) => {
                let _l = lock(&self.file);
                self.put_aside(m);
                self.mark = None;
                !std::mem::take(&mut self.items).is_empty()
            }
            Read::Closed => false,
        }
    }

    /// A broken file is kept for its owner, never thrown away; an earlier one is not overwritten.
    fn put_aside(&self, m: Mark) {
        if mark(&self.file).unwrap_or(None) != m {
            return;
        }
        let mut bad = with_tail(&self.file, ".bad");
        if bad.exists() {
            bad = with_tail(&self.file, &format!(".{}.bad", chrono::Local::now().format("%Y%m%d-%H%M%S")));
        }
        let _ = replace(&self.file, &bad);
    }

    fn change(&mut self, apply: impl FnOnce(&mut Items) -> bool) -> bool {
        if let Some(d) = self.file.parent() {
            let _ = fs::create_dir_all(d);
        }
        let _l = lock(&self.file);
        let mut items = match self.read() {
            Read::Items(i, _) => i,
            Read::Broken(m) => {
                self.put_aside(m);
                Items::new()
            }
            Read::Closed => return false,
        };
        let before = items.clone();
        let ok = !apply(&mut items) || self.write(&items).is_ok();
        self.items = if ok { items } else { before };
        self.mark = mark(&self.file).unwrap_or(None);
        self.loaded = true;
        ok
    }

    fn write(&self, items: &Items) -> io::Result<()> {
        let list: Map<String, Value> = items.iter().map(|(k, e)| (k.clone(), json!({ "path": e.path, "added": e.added }))).collect();
        let tmp = self.file.with_file_name(format!(".favorites.{}.tmp", std::process::id()));
        let r = (|| {
            let mut raw = vec![];
            let mut s = serde_json::Serializer::with_formatter(&mut raw, serde_json::ser::PrettyFormatter::with_indent(b" "));
            serde::Serialize::serialize(&json!({ "version": 1, "items": list }), &mut s)?;
            let mut f = File::create(&tmp)?;
            f.write_all(&raw)?;
            f.sync_all()?;
            drop(f);
            replace(&tmp, &self.file)
        })();
        if r.is_err() {
            let _ = fs::remove_file(&tmp);
        }
        r
    }

    pub fn contains(&mut self, path: &Path) -> bool {
        self.ensure();
        self.items.contains_key(&key(path))
    }

    fn ensure(&mut self) {
        if !self.loaded {
            self.refresh();
        }
    }

    pub fn is_empty(&mut self) -> bool {
        self.ensure();
        self.items.is_empty()
    }

    /// Which of these files are favourites. One look at the folder, not one per file.
    pub fn among<'a>(&mut self, paths: impl Iterator<Item = &'a Path>) -> HashSet<PathBuf> {
        self.ensure();
        if self.items.is_empty() {
            return HashSet::new();
        }
        paths.filter(|p| self.items.contains_key(&key(p))).map(Path::to_path_buf).collect()
    }

    /// Every favourite, the newest first.
    pub fn all(&mut self) -> Vec<PathBuf> {
        self.ensure();
        let mut v: Vec<&Entry> = self.items.values().collect();
        v.sort_by_key(|e| std::cmp::Reverse(e.added));
        v.into_iter().map(|e| PathBuf::from(&e.path)).collect()
    }

    /// False: it could not be saved.
    pub fn set(&mut self, paths: &[PathBuf], on: bool, now: i64) -> bool {
        self.refresh();
        if paths.iter().all(|p| self.items.contains_key(&key(p)) == on) {
            return true;
        }
        self.change(|items| {
            let mut changed = false;
            for p in paths {
                let k = key(p);
                if on && !items.contains_key(&k) {
                    items.insert(k, Entry { path: display(p).to_string_lossy().into(), added: now });
                    changed = true;
                } else if !on {
                    changed |= items.remove(&k).is_some();
                }
            }
            changed
        })
    }

    /// Files Lumina itself deleted. Gives back those that were favourites, for the undo.
    pub fn removed(&mut self, paths: &[PathBuf]) -> Vec<PathBuf> {
        self.refresh();
        let was: Vec<PathBuf> = paths.iter().filter(|p| self.items.contains_key(&key(p))).cloned().collect();
        if was.is_empty() || !self.set(&was, false, 0) {
            return vec![];
        }
        was
    }

    /// Renamed or moved by Lumina: the star goes along, with its date.
    pub fn moved(&mut self, pairs: &[(PathBuf, PathBuf)]) -> bool {
        self.refresh();
        if !pairs.iter().any(|(old, _)| self.items.contains_key(&key(old))) {
            return true;
        }
        self.change(|items| {
            let mut changed = false;
            for (old, new) in pairs {
                if let Some(e) = items.remove(&key(old)) {
                    items.insert(key(new), Entry { path: display(new).to_string_lossy().into(), ..e });
                    changed = true;
                }
            }
            changed
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dir(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("lu-fav-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn a_star_is_kept_in_the_old_format() {
        let d = dir("format");
        let file = d.join("favorites.json");
        let mut f = Favorites::new(file.clone());
        let p = PathBuf::from(r"C:\Foto\Çiçek.JPG");
        assert!(!f.contains(&p));
        assert!(f.set(std::slice::from_ref(&p), true, 42));
        assert!(f.contains(Path::new("c:/foto/çiçek.jpg")));
        let raw = fs::read_to_string(&file).unwrap();
        assert_eq!(serde_json::from_str::<Value>(&raw).unwrap(), json!({"version": 1, "items": {r"c:\foto\çiçek.jpg": {"path": r"C:\Foto\Çiçek.JPG", "added": 42}}}));
        assert!(raw.contains("Çiçek") && raw.contains("\n \"items\""));
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn two_windows_do_not_lose_each_others_stars() {
        let d = dir("two");
        let file = d.join("favorites.json");
        let threads: Vec<_> = (0..4)
            .map(|t| {
                let file = file.clone();
                std::thread::spawn(move || {
                    let mut f = Favorites::new(file);
                    for i in 0..15 {
                        assert!(f.set(&[PathBuf::from(format!(r"C:\{t}\{i}.jpg"))], true, i));
                    }
                })
            })
            .collect();
        threads.into_iter().for_each(|t| t.join().unwrap());
        assert_eq!(Favorites::new(file).all().len(), 60);
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn another_windows_change_is_seen() {
        let d = dir("seen");
        let file = d.join("favorites.json");
        let (mut a, mut b) = (Favorites::new(file.clone()), Favorites::new(file));
        assert!(!b.refresh());
        a.set(&[PathBuf::from(r"C:\x.jpg")], true, 1);
        assert!(b.refresh());
        assert!(b.contains(Path::new(r"C:\x.jpg")));
        assert!(!b.refresh());
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn a_broken_file_is_put_aside() {
        let d = dir("bad");
        let file = d.join("favorites.json");
        fs::write(&file, b"{half").unwrap();
        let mut f = Favorites::new(file.clone());
        assert!(f.is_empty());
        assert_eq!(fs::read(d.join("favorites.json.bad")).unwrap(), b"{half");
        assert!(f.set(&[PathBuf::from(r"C:\x.jpg")], true, 1));
        fs::write(&file, b"again").unwrap();
        f.refresh();
        assert_eq!(fs::read(d.join("favorites.json.bad")).unwrap(), b"{half", "the first one is not overwritten");
        assert_eq!(fs::read_dir(&d).unwrap().filter(|e| e.as_ref().unwrap().path().to_string_lossy().ends_with(".bad")).count(), 2);
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn delete_and_rename_take_the_star_along() {
        let d = dir("move");
        let mut f = Favorites::new(d.join("favorites.json"));
        let (a, b) = (PathBuf::from(r"C:\a.jpg"), PathBuf::from(r"C:\b.jpg"));
        f.set(std::slice::from_ref(&a), true, 7);
        assert!(f.moved(&[(a.clone(), b.clone())]));
        assert!(!f.contains(&a) && f.contains(&b));
        assert_eq!(f.removed(&[a, b.clone()]), [b.clone()]);
        assert!(!f.contains(&b));
        fs::remove_dir_all(d).unwrap();
    }
}
