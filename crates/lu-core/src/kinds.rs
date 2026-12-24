//! What a file is, by its name (docs/lumina1_spec.md 2.1). The content is looked at only when it is opened.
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

/// Formats whose files may move (which ones really do is known after opening).
pub const MAY_MOVE: &[&str] = &["gif", "webp", "png", "apng", "avif", "avifs", "jxl", "heics"];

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
    of_ext(&ext(path))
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
    fn no_extension_is_in_two_lists() {
        let mut all: Vec<&str> = [PHOTO, RAW, VECTOR, BUNDLE, FILM].concat();
        let n = all.len();
        all.sort();
        all.dedup();
        assert_eq!(all.len(), n);
    }
}
