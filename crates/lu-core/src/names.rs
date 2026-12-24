//! Names of new files. Nothing that exists is ever overwritten by them.
use std::path::{Path, PathBuf};

/// `name.jpg`, then `name 2.jpg`, `name 3.jpg` ...
pub fn free(wanted: &Path) -> PathBuf {
    free_with(wanted, |n| format!(" {n}"), |p| p.exists())
}

/// `name.jpg`, then `name (2).jpg` ...: how moved and copied files are named.
pub fn free_moved(wanted: &Path) -> PathBuf {
    free_with(wanted, |n| format!(" ({n})"), |p| p.exists())
}

fn free_with(wanted: &Path, tail: impl Fn(u32) -> String, taken: impl Fn(&Path) -> bool) -> PathBuf {
    if !taken(wanted) {
        return wanted.to_path_buf();
    }
    (2..).map(|n| with_tail(wanted, &tail(n))).find(|p| !taken(p)).expect("some number is free")
}

fn with_tail(p: &Path, tail: &str) -> PathBuf {
    let stem = crate::paths::stem(p);
    match p.extension() {
        Some(e) => p.with_file_name(format!("{stem}{tail}.{}", e.to_string_lossy())),
        None => p.with_file_name(format!("{stem}{tail}")),
    }
}

/// The names several files of one item get in another folder: all with the same number, so that a Live Photo stays a pair.
pub fn free_group(files: &[PathBuf], folder: &Path) -> Vec<PathBuf> {
    let to = |tail: &str| -> Vec<PathBuf> { files.iter().map(|f| with_tail(&folder.join(f.file_name().unwrap_or_default()), tail)).collect() };
    let free = |v: &[PathBuf]| v.iter().all(|p| !p.exists());
    let plain = to("");
    if free(&plain) {
        return plain;
    }
    (2..).map(|n| to(&format!(" ({n})"))).find(|v| free(v)).expect("some number is free")
}

/// `photo (edited).jpg` beside the photo; `ext` when the format changes.
pub fn edited(source: &Path, word: &str, ext: &str) -> PathBuf {
    free(&source.with_file_name(format!("{} ({word}).{ext}", crate::paths::stem(source))))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BadName {
    Empty,
    Letter,
    Reserved,
    TooLong,
}

/// What the user typed as a new name, without the extension; `ext` is what the file has.
pub fn new_stem(typed: &str, ext: &str) -> Result<String, BadName> {
    let mut s = typed.trim();
    // typed with the extension by habit
    if !ext.is_empty()
        && let Some(i) = s.len().checked_sub(ext.len() + 1)
        && s.is_char_boundary(i)
        && s[i..].starts_with('.')
        && s[i + 1..].eq_ignore_ascii_case(ext)
    {
        s = &s[..i];
    }
    let s = s.trim_end_matches(['.', ' ']);
    if s.is_empty() {
        return Err(BadName::Empty);
    }
    if s.chars().any(|c| r#"<>:"/\|?*"#.contains(c) || (c as u32) < 32) {
        return Err(BadName::Letter);
    }
    let first = s.split('.').next().unwrap_or("").trim_end().to_ascii_uppercase();
    let numbered = |p: &str| first.strip_prefix(p).is_some_and(|n| n.len() == 1 && n.as_bytes()[0].is_ascii_digit() && n != "0");
    if ["CON", "PRN", "AUX", "NUL"].contains(&first.as_str()) || numbered("COM") || numbered("LPT") {
        return Err(BadName::Reserved);
    }
    if s.encode_utf16().count() + ext.len() + 1 > 255 {
        return Err(BadName::TooLong);
    }
    Ok(s.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_taken_name_gets_a_number() {
        let taken = ["a.jpg", "a 2.jpg"];
        let t = |p: &Path| taken.contains(&crate::paths::name(p).as_str());
        assert_eq!(free_with(Path::new("x/a.jpg"), |n| format!(" {n}"), t), Path::new("x/a 3.jpg"));
        assert_eq!(free_with(Path::new("x/b.jpg"), |n| format!(" {n}"), t), Path::new("x/b.jpg"));
        assert_eq!(with_tail(Path::new("x/a.b.jpg"), " (2)"), Path::new("x/a.b (2).jpg"));
    }

    #[test]
    fn typed_names_are_checked() {
        assert_eq!(new_stem(" tatil.JPG ", "jpg").unwrap(), "tatil");
        assert_eq!(new_stem("tatil.v2", "jpg").unwrap(), "tatil.v2");
        assert_eq!(new_stem("tatil. . ", "jpg").unwrap(), "tatil");
        assert_eq!(new_stem("çiğ köfte", "png").unwrap(), "çiğ köfte");
        assert_eq!(new_stem("a/b", "jpg"), Err(BadName::Letter));
        assert_eq!(new_stem("...", "jpg"), Err(BadName::Empty));
        assert_eq!(new_stem(".jpg", "jpg"), Err(BadName::Empty));
        assert_eq!(new_stem("con", "jpg"), Err(BadName::Reserved));
        assert_eq!(new_stem("COM1.foto", "jpg"), Err(BadName::Reserved));
        assert_eq!(new_stem("community", "jpg").unwrap(), "community");
        assert_eq!(new_stem(&"a".repeat(300), "jpg"), Err(BadName::TooLong));
    }
}
