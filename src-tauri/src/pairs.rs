//! Puts the two halves of Live Photos together: a film that carries the same number as a photo but another name gets the photo's
//! name. Only inside one folder; nothing is deleted, and no file is ever written over.
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering::SeqCst};

use lu_core::kinds::{self, Kind};
use lu_core::paths;
use lu_image::motion;
use serde::Serialize;

#[derive(Debug, Default, Serialize, PartialEq)]
pub struct Pairs {
    pub folder: String,
    pub photos: usize,
    pub films: usize,
    /// Together already.
    pub already: usize,
    /// (the photo, the film's old name)
    pub paired: Vec<(String, String)>,
    pub failed: Vec<(String, String)>,
}

pub fn pair(folder: &Path, tell: &(dyn Fn(usize, usize) + Sync), stop: &AtomicBool) -> Result<Pairs, String> {
    let (mut photos, mut films) = (vec![], vec![]);
    for e in std::fs::read_dir(folder).map_err(|e| crate::fileops::word(&e))?.flatten() {
        if e.file_type().is_ok_and(|t| t.is_file()) {
            match kinds::of(&e.path()) {
                Some(Kind::Photo) => photos.push(e.path()),
                Some(Kind::Film) => films.push(e.path()),
                _ => {}
            }
        }
    }
    photos.sort();
    films.sort();
    let mut r = Pairs { folder: folder.display().to_string(), photos: photos.len(), films: films.len(), ..Default::default() };
    if photos.is_empty() || films.is_empty() {
        return Ok(r);
    }
    let all: Vec<PathBuf> = photos.iter().chain(&films).cloned().collect();
    let ids = numbers(&all, tell, stop);
    if stop.load(SeqCst) {
        return Err("stopped".into());
    }
    let mut by: HashMap<&str, (Vec<&PathBuf>, Vec<&PathBuf>)> = HashMap::new();
    for (i, (p, id)) in all.iter().zip(&ids).enumerate() {
        if let Some(id) = id {
            let e = by.entry(id).or_default();
            if i < photos.len() { e.0.push(p) } else { e.1.push(p) }
        }
    }
    let mut groups: Vec<_> = by.into_values().filter(|(p, f)| !p.is_empty() && !f.is_empty()).collect();
    groups.sort();
    for (p, f) in groups {
        let stem = |p: &Path| paths::stem(p).to_lowercase();
        let belongs = |p: &Path, f: &Path| stem(f) == stem(p) || stem(f) == format!("{}_hevc", stem(p));
        let mut lonely: Vec<_> = p.iter().filter(|p| !f.iter().any(|f| belongs(p, f))).collect();
        r.already += p.len() - lonely.len();
        for film in f.iter().filter(|f| !p.iter().any(|p| belongs(p, f))) {
            if lonely.is_empty() {
                break;
            }
            let photo = lonely.remove(0);
            let ext = film.extension().map(|e| e.to_string_lossy().into_owned()).unwrap_or_default();
            let to = photo.with_file_name(format!("{}.{ext}", paths::stem(photo)));
            // another film, or a file of any kind, has this name
            let done = if to.exists() { Err("exists".to_string()) } else { crate::fileops::rename_all(&[((*film).clone(), to)]) };
            match done {
                Ok(()) => r.paired.push((paths::name(photo), paths::name(film))),
                Err(e) => r.failed.push((paths::name(film), e)),
            }
        }
    }
    Ok(r)
}

/// Reads the number of every file, several at a time (most of the time goes into waiting for the disk).
fn numbers(all: &[PathBuf], tell: &(dyn Fn(usize, usize) + Sync), stop: &AtomicBool) -> Vec<Option<String>> {
    let (next, done) = (AtomicUsize::new(0), AtomicUsize::new(0));
    let out: Vec<std::sync::OnceLock<Option<String>>> = all.iter().map(|_| Default::default()).collect();
    std::thread::scope(|s| {
        for _ in 0..4.min(all.len()) {
            s.spawn(|| {
                loop {
                    let i = next.fetch_add(1, SeqCst);
                    let Some(p) = all.get(i).filter(|_| !stop.load(SeqCst)) else { break };
                    _ = out[i].set(motion::apple_id(p));
                    tell(done.fetch_add(1, SeqCst) + 1, all.len());
                }
            });
        }
    });
    out.into_iter().map(|o| o.into_inner().flatten()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn halves_with_one_number_get_one_name() {
        let d = std::env::temp_dir().join(format!("lu_pairs_{}", std::process::id()));
        _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        let id = |n: u32| format!("xx com.apple.quicktime.content.identifier {n:08x}-0000-4AAA-8BBB-1234567890AB yy");
        let put = |name: &str, text: String| std::fs::write(d.join(name), text).unwrap();
        put("IMG_1.JPG", id(1));
        put("IMG_9.MOV", id(1)); // belongs to IMG_1
        put("IMG_2.HEIC", id(2));
        put("IMG_2.MOV", id(2)); // together already
        put("IMG_3.jpg", id(3));
        put("a.mov", id(3));
        put("IMG_3.mov", "a film of its own".into()); // in the way
        put("IMG_4.jpg", "no number".into());
        put("b.mov", id(7));
        let told = AtomicUsize::new(0);
        let r = pair(&d, &|_, of| { assert_eq!(of, 9); told.fetch_add(1, SeqCst); }, &AtomicBool::new(false)).unwrap();
        assert_eq!((r.photos, r.films, r.already), (4, 5, 1));
        assert_eq!(told.load(SeqCst), 9);
        assert_eq!(r.paired, [("IMG_1.JPG".to_string(), "IMG_9.MOV".to_string())]);
        assert_eq!(r.failed, [("a.mov".to_string(), "exists".to_string())]);
        assert!(d.join("IMG_1.MOV").exists() && !d.join("IMG_9.MOV").exists() && d.join("b.mov").exists() && d.join("a.mov").exists());
        assert_eq!(std::fs::read_to_string(d.join("IMG_3.mov")).unwrap(), "a film of its own");
        std::fs::remove_dir_all(&d).unwrap();
    }
}
