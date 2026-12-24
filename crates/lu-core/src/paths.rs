//! How two spellings of one path are recognised as the same file. Matches what 1.x wrote into favorites.json and resume.json.
use std::path::{Path, PathBuf};

/// Lower case letter by letter, as Windows compares names: `İ` keeps its own identity instead of becoming two characters.
pub fn lower(s: &str) -> String {
    s.chars()
        .map(|c| {
            let mut l = c.to_lowercase();
            match (l.next(), l.next()) {
                (Some(one), None) => one,
                _ => c,
            }
        })
        .collect()
}

/// Absolute, without `.` and `..`, backslashes only, the user's spelling kept. The disk is not asked.
pub fn display(path: &Path) -> PathBuf {
    std::path::absolute(path).unwrap_or_else(|_| path.to_path_buf())
}

/// The same for every spelling of one path.
pub fn key(path: &Path) -> String {
    lower(&display(path).to_string_lossy().replace('/', "\\"))
}

pub fn name(path: &Path) -> String {
    path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

pub fn stem(path: &Path) -> String {
    path.file_stem().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

pub fn same(a: &Path, b: &Path) -> bool {
    a == b || key(a) == key(b)
}

/// A network path; asking it whether a file exists can take many seconds.
pub fn is_remote(path: &Path) -> bool {
    let s = path.to_string_lossy();
    (s.starts_with(r"\\") || s.starts_with("//")) && !s.starts_with(r"\\?\") && !s.starts_with(r"\\.\")
}

/// `\\?\C:\x` as people write it.
pub fn plain(path: PathBuf) -> PathBuf {
    let s = path.to_string_lossy();
    if let Some(rest) = s.strip_prefix(r"\\?\UNC\") {
        PathBuf::from(format!(r"\\{rest}"))
    } else if let Some(rest) = s.strip_prefix(r"\\?\") {
        PathBuf::from(rest)
    } else {
        path
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spellings_of_one_path_are_equal() {
        assert_eq!(key(Path::new(r"C:\Foto\A.JPG")), key(Path::new("c:/foto/./b/../a.jpg")));
        assert!(same(Path::new(r"C:\ÇĞÖ\x.png"), Path::new(r"c:\çğö\X.png")));
        assert_eq!(lower("İSTANBUL Ş"), "İstanbul ş");
    }

    #[test]
    fn network_and_long_paths_are_told_apart() {
        assert!(is_remote(Path::new(r"\\nas\foto\a.jpg")));
        assert!(!is_remote(Path::new(r"\\?\C:\a.jpg")));
        assert_eq!(plain(PathBuf::from(r"\\?\C:\a.jpg")), PathBuf::from(r"C:\a.jpg"));
        assert_eq!(plain(PathBuf::from(r"\\?\UNC\nas\a.jpg")), PathBuf::from(r"\\nas\a.jpg"));
    }
}
