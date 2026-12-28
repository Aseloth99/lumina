//! What a file is, by its name (docs/lumina1_spec.md 2.1). The content is looked at only when it is opened;
//! the one exception is TypeScript, which carries the endings of two film formats.
use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, serde::Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Photo,
    Raw,
    Vector,
    /// A Live Photo in one ZIP file (.livp).
    Bundle,
    Film,
}

pub const PHOTO: &[&str] = &[
    "heic", "heif", "hif", "heics", "avif", "avifs", "webp", "jxl", "jp2", "j2k", "jpx", "jxr", "wdp", "hdp", "jpg", "jpeg", "jpe", "jfif", "png",
    "apng", "tif", "tiff", "bmp", "gif", "ico", "cur", "tga", "psd", "psb", "qoi", "dds", "exr", "hdr", "ppm", "pgm", "pbm", "pnm", "pam", "icns",
];
pub const RAW: &[&str] = &[
    "dng", "cr2", "cr3", "nef", "nrw", "arw", "srf", "sr2", "raf", "rw2", "orf", "pef", "mrw", "erf", "mef", "mos", "kdc", "dcr", "3fr", "fff", "iiq",
];
pub const VECTOR: &[&str] = &["svg", "svgz"];
pub const BUNDLE: &[&str] = &["livp"];
pub const FILM: &[&str] =
    &["mov", "mp4", "m4v", "webm", "mkv", "avi", "ts", "m2ts", "mts", "3gp", "ogv", "wmv", "flv", "mpeg", "mpg"];

pub fn ext(path: &Path) -> String {
    path.extension().map(|e| e.to_string_lossy().to_ascii_lowercase()).unwrap_or_default()
}

pub fn of_ext(ext: &str) -> Option<Kind> {
    let has = |l: &[&str]| l.contains(&ext);
    if has(PHOTO) {
        Some(Kind::Photo)
    } else if has(FILM) {
        Some(Kind::Film)
    } else if has(RAW) {
        Some(Kind::Raw)
    } else if has(VECTOR) {
        Some(Kind::Vector)
    } else if has(BUNDLE) {
        Some(Kind::Bundle)
    } else {
        None
    }
}

pub fn of(path: &Path) -> Option<Kind> {
    let ext = ext(path);
    of_ext(&ext).filter(|_| !matches!(ext.as_str(), "ts" | "mts") || !is_source_text(path))
}

/// TypeScript carries two endings of films (`.ts`, `.mts`). Such a film is binary from its first packet on, source text never is.
/// A file that lies only in the cloud is not fetched for this: its name decides.
fn is_source_text(path: &Path) -> bool {
    use std::{io::Read, os::windows::fs::MetadataExt};
    const CLOUD: u32 = 0x1000 | 0x4_0000 | 0x40_0000; // OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS
    if !path.metadata().is_ok_and(|m| m.is_file() && m.file_attributes() & CLOUD == 0) {
        return false;
    }
    let mut head = [0u8; 512];
    let Ok(n) = std::fs::File::open(path).and_then(|mut f| f.read(&mut head)) else { return false };
    head[..n].iter().all(|b| *b >= b' ' || matches!(b, b'\t' | b'\n' | b'\r' | 0x0c))
}

impl Kind {
    pub fn is_film(self) -> bool {
        self == Kind::Film
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_format_of_the_old_version_is_still_known() {
        let old = "heic heif hif heics avif avifs webp jxl jp2 jxr wdp hdp jpg jpeg jfif png tif tiff bmp gif ico tga dng cr2 cr3 nef nrw arw srf sr2 raf rw2 orf pef \
                   psd psb svg svgz livp mov mp4 m4v webm mkv avi ts m2ts mts 3gp ogv wmv flv mpeg mpg";
        for e in old.split_whitespace() {
            assert!(of_ext(e).is_some(), "{e}");
        }
    }

    #[test]
    fn the_name_decides_in_any_case() {
        assert_eq!(of(Path::new(r"C:\a\IMG_1.HEIC")), Some(Kind::Photo));
        assert_eq!(of(Path::new("clip.MOV")), Some(Kind::Film));
        assert_eq!(of(Path::new("notes.txt")), None);
        assert_eq!(of(Path::new("jpg")), None);
    }

    #[test]
    fn typescript_is_not_a_film() {
        let d = std::env::temp_dir().join(format!("lu-kinds-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let put = |name: &str, what: &[u8]| {
            std::fs::write(d.join(name), what).unwrap();
            d.join(name)
        };
        // the first packet of a transport stream: sync byte, header, program table, stuffing
        let packet: Vec<u8> = [0x47, 0x40, 0x00, 0x10, 0x00].into_iter().chain([0xff; 183]).collect();
        assert_eq!(of(&put("app.ts", "/** Ölçüm */\r\nexport const a = 1;\n".as_bytes())), None);
        assert_eq!(of(&put("page.MTS", b"export {};\n")), None);
        assert_eq!(of(&put("empty.ts", b"")), None);
        assert_eq!(of(&put("rec.ts", &packet)), Some(Kind::Film));
        assert_eq!(of(&put("cam.m2ts", b"text")), Some(Kind::Film), "only the endings that TypeScript uses are looked into");
        assert_eq!(of(&d.join("not there.ts")), Some(Kind::Film));
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn no_extension_is_in_two_lists() {
        let mut all: Vec<&str> = [PHOTO, RAW, VECTOR, BUNDLE, FILM].concat();
        let n = all.len();
        all.sort();
        all.dedup();
        assert_eq!(all.len(), n);
    }
}
