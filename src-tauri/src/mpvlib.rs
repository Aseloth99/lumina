//! The player's library. It travels inside the exe, compressed, and is unpacked once for each version of it.
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

/// Made by `cargo run --release -p lumina --example pack_mpv -- <libmpv-2.dll>`: its size and its zstd stream.
static PACKED: &[u8] = include_bytes!("../resources/libmpv.zst");
const NAME: &str = "libmpv-2.dll";

/// Where the library lies; the first call after an update unpacks it.
pub fn path() -> Result<PathBuf, String> {
    static ONE: Mutex<()> = Mutex::new(());
    static DONE: OnceLock<PathBuf> = OnceLock::new();
    if let Some(p) = lu_canvas::mpv::from_env() {
        return Ok(p);
    }
    if PACKED.is_empty() {
        // built from the public source without the library (build.rs)
        let beside = std::env::current_exe().map_err(|e| e.to_string())?.with_file_name(NAME);
        return if beside.exists() { Ok(beside) } else { Err(format!("{NAME} is missing")) };
    }
    let _one = crate::lock(&ONE);
    if let Some(p) = DONE.get() {
        return Ok(p.clone());
    }
    let p = unpack(PACKED, &crate::settings::data_dir().join("mpv")).map_err(|e| format!("libmpv could not be unpacked: {e}"))?;
    _ = DONE.set(p.clone());
    Ok(p)
}

fn key(packed: &[u8]) -> String {
    let d = ring::digest::digest(&ring::digest::SHA256, packed);
    d.as_ref()[..8].iter().map(|b| format!("{b:02x}")).collect()
}

fn unpack(packed: &[u8], base: &Path) -> std::io::Result<PathBuf> {
    let (size, stream) = packed.split_first_chunk::<8>().ok_or_else(|| std::io::Error::other("nothing inside"))?;
    let size = u64::from_le_bytes(*size);
    let folder = base.join(key(packed));
    let file = folder.join(NAME);
    if std::fs::metadata(&file).is_ok_and(|m| m.len() == size) {
        return Ok(file);
    }
    std::fs::create_dir_all(&folder)?;
    let part = folder.join(format!("{NAME}.{}", std::process::id()));
    let done = (|| {
        let mut out = std::fs::File::create(&part)?;
        out.set_len(size)?;
        zstd::stream::copy_decode(stream, &mut out)?;
        out.sync_data()?;
        drop(out);
        std::fs::rename(&part, &file)
    })();
    if let Err(e) = done {
        _ = std::fs::remove_file(&part);
        // another Lumina was faster, or uses it right now
        if !std::fs::metadata(&file).is_ok_and(|m| m.len() == size) {
            return Err(e);
        }
    }
    Ok(file)
}

/// After an installation or an update: unpacks the library before the first film needs it, and loads it once (the virus scanner looks
/// at a new file of this size for seconds). Afterwards this does nothing.
pub fn prepare() {
    if PACKED.is_empty() {
        return;
    }
    let there = lu_canvas::mpv::from_env().is_some() || crate::settings::data_dir().join("mpv").join(key(PACKED)).join(NAME).exists();
    if !there && let Ok(p) = path() {
        _ = lu_canvas::mpv::load(&p);
    }
}

/// The library of older versions, and what 1.x unpacked for itself (hundreds of megabytes for each version).
pub fn tidy() {
    let data = crate::settings::data_dir();
    let mine = key(PACKED);
    let mut old: Vec<PathBuf> = vec![];
    let hex = |n: &str| n.len() == 16 && n.bytes().all(|b| b.is_ascii_hexdigit());
    for (folder, keep) in [(data.join("mpv"), mine.as_str()), (data.join("runtime"), "")] {
        for e in std::fs::read_dir(folder).into_iter().flatten().flatten() {
            let n = e.file_name().to_string_lossy().into_owned();
            let first = n.split('.').next().unwrap_or("");
            if n != keep && hex(first) && (n.len() == 16 || n.contains(".tmp") || n.contains(".old")) {
                old.push(e.path());
            }
        }
    }
    for f in old {
        // one that is in use stays: its exe or library cannot be opened for writing
        let used = ["Lumina.exe", NAME].iter().map(|n| f.join(n)).any(|p| p.exists() && std::fs::OpenOptions::new().write(true).open(p).is_err());
        if !used {
            _ = std::fs::remove_dir_all(&f);
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    _ = std::fs::remove_dir(data.join("runtime"));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_library_is_unpacked_once_and_a_damaged_one_again() {
        let d = std::env::temp_dir().join(format!("lu_mpv_{}", std::process::id()));
        let what = b"not really a library".repeat(500);
        let mut packed = (what.len() as u64).to_le_bytes().to_vec();
        packed.extend(zstd::stream::encode_all(&what[..], 3).unwrap());
        let p = unpack(&packed, &d).unwrap();
        assert_eq!(std::fs::read(&p).unwrap(), what);
        let t = std::fs::metadata(&p).unwrap().modified().unwrap();
        assert_eq!(unpack(&packed, &d).unwrap(), p);
        assert_eq!(std::fs::metadata(&p).unwrap().modified().unwrap(), t, "not written again");
        std::fs::write(&p, b"cut off").unwrap();
        unpack(&packed, &d).unwrap();
        assert_eq!(std::fs::read(&p).unwrap(), what);
        assert!(unpack(b"abc", &d).is_err());
        std::fs::remove_dir_all(&d).unwrap();
    }
}
