//! Where a long film was left: %LOCALAPPDATA%\Lumina\resume.json, the format of 1.x.
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
};

use serde_json::{Map, Value, json};

use crate::paths::{lower, plain};

const MIN_LENGTH: i64 = 3 * 60 * 1000;
const MIN_POSITION: i64 = 10 * 1000;
const END: i64 = 15 * 1000;
const MOST: usize = 300;

pub struct Resume {
    file: PathBuf,
    data: Map<String, Value>,
}

/// Path and size: another film under the same name starts at the beginning.
fn key(film: &Path) -> Option<String> {
    let real = plain(fs::canonicalize(film).ok()?);
    Some(format!("{}|{}", lower(&real.to_string_lossy()), fs::metadata(film).ok()?.len()))
}

/// Only a long film that was really begun and not nearly finished.
pub fn worth(pos: i64, length: i64) -> bool {
    length >= MIN_LENGTH && pos >= MIN_POSITION && pos <= length - END
}

impl Resume {
    pub fn load(file: PathBuf) -> Resume {
        let mut r = Resume { file, data: Map::new() };
        r.read();
        r
    }

    fn read(&mut self) {
        if let Some(Value::Object(m)) = fs::read(&self.file).ok().and_then(|b| serde_json::from_slice(&b).ok()) {
            self.data = m.into_iter().filter(|(_, v)| v.get("pos").is_some()).collect();
        }
    }

    pub fn get(&self, film: &Path) -> Option<i64> {
        let e = self.data.get(&key(film)?)?;
        let n = |k: &str| e.get(k).and_then(Value::as_i64).unwrap_or(0);
        worth(n("pos"), n("dur")).then(|| n("pos"))
    }

    /// Remembers the position, or forgets the film when there is nothing to come back to.
    pub fn set(&mut self, film: &Path, pos: i64, length: i64, now: i64) {
        let Some(k) = key(film) else { return };
        // another window may have written meanwhile
        self.read();
        if worth(pos, length) {
            if self.data.get(&k).and_then(|e| e.get("pos")).and_then(Value::as_i64).is_some_and(|old| (old - pos).abs() < 1000) {
                return;
            }
            self.data.insert(k, json!({ "pos": pos, "dur": length, "ts": now }));
            while self.data.len() > MOST {
                let oldest = self.data.iter().min_by_key(|(_, v)| v.get("ts").and_then(Value::as_i64).unwrap_or(0)).map(|(k, _)| k.clone());
                oldest.map(|k| self.data.shift_remove(&k));
            }
        } else if self.data.shift_remove(&k).is_none() {
            return;
        }
        let _ = self.write();
    }

    pub fn clear(&mut self, film: &Path) {
        self.set(film, 0, 0, 0);
    }

    fn write(&self) -> std::io::Result<()> {
        let dir = self.file.parent().unwrap_or(Path::new("."));
        fs::create_dir_all(dir)?;
        let tmp = self.file.with_extension(format!("{}.tmp", std::process::id()));
        let r = (|| {
            let mut f = fs::File::create(&tmp)?;
            f.write_all(&serde_json::to_vec(&self.data)?)?;
            f.sync_all()?;
            drop(f);
            fs::rename(&tmp, &self.file)
        })();
        if r.is_err() {
            let _ = fs::remove_file(&tmp);
        }
        r
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_long_film_in_its_middle_is_worth_it() {
        assert!(worth(60_000, 600_000));
        assert!(!worth(60_000, 170_000), "short");
        assert!(!worth(5_000, 600_000), "just begun");
        assert!(!worth(590_000, 600_000), "over");
    }

    #[test]
    fn positions_are_kept_in_the_old_format() {
        let d = std::env::temp_dir().join(format!("lu-resume-{}", std::process::id()));
        fs::create_dir_all(&d).unwrap();
        let film = d.join("Film.MP4");
        fs::write(&film, b"12345").unwrap();
        let file = d.join("resume.json");
        let mut r = Resume::load(file.clone());
        r.set(&film, 60_000, 600_000, 5);
        assert_eq!(Resume::load(file.clone()).get(&film), Some(60_000));
        let raw: Value = serde_json::from_slice(&fs::read(&file).unwrap()).unwrap();
        let (k, v) = raw.as_object().unwrap().iter().next().unwrap();
        assert!(k.ends_with("film.mp4|5") && !k.contains('?') && *k == lower(k), "{k}");
        assert_eq!(v, &json!({ "pos": 60_000, "dur": 600_000, "ts": 5 }));
        // the end of the film forgets it; a changed film too
        r.set(&film, 599_000, 600_000, 6);
        assert_eq!(r.get(&film), None);
        r.set(&film, 70_000, 600_000, 7);
        fs::write(&film, b"123456").unwrap();
        assert_eq!(r.get(&film), None);
        fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn a_broken_file_is_an_empty_one() {
        let f = std::env::temp_dir().join(format!("lu-resume-bad-{}.json", std::process::id()));
        fs::write(&f, b"{oops").unwrap();
        assert!(Resume::load(f.clone()).data.is_empty());
        fs::remove_file(f).unwrap();
    }
}
