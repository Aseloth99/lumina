//! Writing files so that nothing is ever half there.
use std::{io, path::{Path, PathBuf}, time::Duration};

const TRIES: u32 = 12;
const PAUSE: Duration = Duration::from_millis(80);

/// A name nobody else uses. The clock alone is not enough: threads that wake at the same tick read the same time.
fn beside(path: &Path) -> PathBuf {
    static NEXT: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
    let n = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.subsec_nanos());
    path.with_file_name(format!("~lumina-{:x}-{t:x}-{n:x}.tmp", std::process::id()))
}

/// The new content is complete before it takes the place of the old one. Virus scanners and Explorer hold a file for moments:
/// it is tried for a second.
pub fn replace(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let tmp = beside(path);
    let had = path.exists();
    let written = (|| {
        use io::Write;
        let mut f = std::fs::File::create(&tmp)?;
        f.write_all(bytes)?;
        f.sync_data()
    })();
    let done = written.and_then(|()| patiently(|| over(&tmp, path)));
    // (Windows may have taken the old one away before it failed: then the new one is all there is, and it stays)
    if done.is_err() && (!had || path.exists()) {
        let _ = std::fs::remove_file(&tmp);
    }
    done
}

/// A new file; never over one that is there (another program may have made it in the last moment).
pub fn create(path: &Path, bytes: &[u8]) -> io::Result<()> {
    use io::Write;
    let mut f = std::fs::OpenOptions::new().write(true).create_new(true).open(path)?;
    f.write_all(bytes).and_then(|()| f.sync_data()).inspect_err(|_| {
        let _ = std::fs::remove_file(path);
    })
}

pub fn patiently<T>(mut f: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    for _ in 1..TRIES {
        match f() {
            // access denied, sharing violation, lock violation
            Err(e) if matches!(e.raw_os_error(), Some(5 | 32 | 33)) => std::thread::sleep(PAUSE),
            r => return r,
        }
    }
    f()
}

#[cfg(windows)]
fn over(new: &Path, old: &Path) -> io::Result<()> {
    use std::os::windows::ffi::OsStrExt;
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn ReplaceFileW(old: *const u16, new: *const u16, backup: *const u16, flags: u32, a: *const u8, b: *const u8) -> i32;
    }
    let wide = |p: &Path| p.as_os_str().encode_wide().chain([0]).collect::<Vec<u16>>();
    // keeps the day it was made, who may open it and its other notes; not every drive can do that
    // SAFETY: two texts that end with zero and live until the call is over.
    if old.exists() && unsafe { ReplaceFileW(wide(old).as_ptr(), wide(new).as_ptr(), std::ptr::null(), 2, std::ptr::null(), std::ptr::null()) } != 0 {
        return Ok(());
    }
    std::fs::rename(new, old)
}

#[cfg(not(windows))]
fn over(new: &Path, old: &Path) -> io::Result<()> {
    std::fs::rename(new, old)
}

/// Whether new files can be made in this folder.
pub fn writable(folder: &Path) -> bool {
    let probe = beside(&folder.join("x"));
    let ok = std::fs::OpenOptions::new().write(true).create_new(true).open(&probe).is_ok();
    let _ = std::fs::remove_file(probe);
    ok
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn many_at_once_never_mix() {
        let d = std::env::temp_dir().join(format!("lu-files-many-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let names: std::collections::HashSet<PathBuf> = std::thread::scope(|s| {
            let all: Vec<_> = (0..8).map(|_| s.spawn(|| (0..2000).map(|_| beside(&d.join("x"))).collect::<Vec<_>>())).collect();
            all.into_iter().flat_map(|h| h.join().unwrap()).collect()
        });
        assert_eq!(names.len(), 16_000);
        std::thread::scope(|s| {
            for n in 0..8u8 {
                let f = d.join(format!("{n}.txt"));
                s.spawn(move || (0..10).for_each(|_| replace(&f, &[n; 300]).unwrap()));
            }
        });
        for n in 0..8u8 {
            assert_eq!(std::fs::read(d.join(format!("{n}.txt"))).unwrap(), [n; 300]);
        }
        std::fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn a_file_is_replaced_and_keeps_its_birthday() {
        let d = std::env::temp_dir().join(format!("lu-files-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let f = d.join("a.txt");
        replace(&f, b"one").unwrap();
        let born = std::fs::metadata(&f).unwrap().created().unwrap();
        std::thread::sleep(Duration::from_millis(30));
        replace(&f, b"two").unwrap();
        assert_eq!(std::fs::read(&f).unwrap(), b"two");
        assert_eq!(std::fs::metadata(&f).unwrap().created().unwrap(), born);
        assert!(create(&f, b"three").is_err());
        assert_eq!(std::fs::read(&f).unwrap(), b"two");
        create(&d.join("b.txt"), b"three").unwrap();
        assert!(writable(&d) && !writable(&d.join("nowhere")));
        assert_eq!(std::fs::read_dir(&d).unwrap().count(), 2, "nothing is left behind");
        assert!(replace(&d.join("nowhere").join("a"), b"x").is_err());
        std::fs::remove_dir_all(d).unwrap();
    }
}
