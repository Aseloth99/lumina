//! The registry of this user, in the few ways Lumina needs it.
use windows::Win32::Foundation::ERROR_SUCCESS;
use windows::Win32::System::Registry::*;
use windows::core::HSTRING;

#[derive(Debug, Clone, PartialEq)]
pub enum Data {
    Text(String),
    Number(u32),
    List(Vec<String>),
    /// A name without a value (REG_NONE), or something Lumina never writes.
    Other,
}

struct Key(HKEY);

impl Drop for Key {
    fn drop(&mut self) {
        // SAFETY: opened by us.
        unsafe { _ = RegCloseKey(self.0) };
    }
}

fn open(root: HKEY, path: &str) -> Option<Key> {
    let mut k = HKEY::default();
    // SAFETY: plain call, the key is closed by `Key`.
    let r = unsafe { RegOpenKeyExW(root, &HSTRING::from(path), None, KEY_READ, &mut k) };
    (r == ERROR_SUCCESS).then_some(Key(k))
}

fn create(path: &str) -> Option<Key> {
    let mut k = HKEY::default();
    // SAFETY: as above.
    let r = unsafe { RegCreateKeyExW(HKEY_CURRENT_USER, &HSTRING::from(path), None, None, REG_OPTION_NON_VOLATILE, KEY_READ | KEY_WRITE, None, &mut k, None) };
    (r == ERROR_SUCCESS).then_some(Key(k))
}

fn wide(b: &[u8]) -> Vec<u16> {
    b.as_chunks::<2>().0.iter().map(|c| u16::from_le_bytes(*c)).collect()
}

fn read(root: HKEY, path: &str, name: &str) -> Option<Data> {
    let k = open(root, path)?;
    let name = HSTRING::from(name);
    let (mut kind, mut len) = (REG_VALUE_TYPE::default(), 0u32);
    // SAFETY: asked twice: first how much, then into a buffer of that size.
    let bytes = unsafe {
        if RegQueryValueExW(k.0, &name, None, Some(&mut kind), None, Some(&mut len)) != ERROR_SUCCESS {
            return None;
        }
        let mut b = vec![0u8; len as usize];
        if len > 0 && RegQueryValueExW(k.0, &name, None, Some(&mut kind), Some(b.as_mut_ptr()), Some(&mut len)) != ERROR_SUCCESS {
            return None;
        }
        b.truncate(len as usize);
        b
    };
    let text = || String::from_utf16_lossy(&wide(&bytes)).trim_end_matches('\0').to_string();
    Some(match kind {
        REG_SZ | REG_EXPAND_SZ => Data::Text(text()),
        REG_DWORD if bytes.len() == 4 => Data::Number(u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]])),
        REG_MULTI_SZ => Data::List(text().split('\0').filter(|s| !s.is_empty()).map(str::to_string).collect()),
        _ => Data::Other,
    })
}

/// A value of HKEY_CURRENT_USER; the name "" is the key's own value.
pub fn get(path: &str, name: &str) -> Option<Data> {
    read(HKEY_CURRENT_USER, path, name)
}

pub fn text(path: &str, name: &str) -> Option<String> {
    match get(path, name)? {
        Data::Text(t) => Some(t),
        _ => None,
    }
}

pub fn exists(path: &str) -> bool {
    open(HKEY_CURRENT_USER, path).is_some()
}

pub fn set(path: &str, name: &str, data: &Data) -> bool {
    let Some(k) = create(path) else { return false };
    let bytes = |s: &str| -> Vec<u8> { s.encode_utf16().chain([0]).flat_map(u16::to_le_bytes).collect() };
    let (kind, b) = match data {
        Data::Text(t) => (REG_SZ, bytes(t)),
        Data::Number(n) => (REG_DWORD, n.to_le_bytes().to_vec()),
        Data::List(l) => (REG_MULTI_SZ, l.iter().flat_map(|s| bytes(s)).chain([0, 0]).collect()),
        Data::Other => (REG_NONE, vec![]),
    };
    // SAFETY: a buffer of its own length.
    unsafe { RegSetValueExW(k.0, &HSTRING::from(name), None, kind, Some(&b)) == ERROR_SUCCESS }
}

pub fn delete(path: &str, name: &str) {
    // SAFETY: plain call.
    unsafe { _ = RegDeleteKeyValueW(HKEY_CURRENT_USER, &HSTRING::from(path), &HSTRING::from(name)) };
}

/// The key and everything below it.
pub fn delete_tree(path: &str) {
    // SAFETY: plain call.
    unsafe { _ = RegDeleteTreeW(HKEY_CURRENT_USER, &HSTRING::from(path)) };
}

/// The key only when nothing is in it.
pub fn delete_empty(path: &str) {
    if names(path).is_empty() && keys(path).is_empty() {
        delete_tree(path);
    }
}

/// The names of all values of a key.
pub fn names(path: &str) -> Vec<String> {
    let Some(k) = open(HKEY_CURRENT_USER, path) else { return vec![] };
    let mut out = vec![];
    for i in 0.. {
        let mut b = vec![0u16; 16_384];
        let mut n = b.len() as u32;
        // SAFETY: a buffer of its own length.
        if unsafe { RegEnumValueW(k.0, i, Some(windows::core::PWSTR(b.as_mut_ptr())), &mut n, None, None, None, None) } != ERROR_SUCCESS {
            break;
        }
        out.push(String::from_utf16_lossy(&b[..n as usize]));
    }
    out
}

pub fn keys(path: &str) -> Vec<String> {
    let Some(k) = open(HKEY_CURRENT_USER, path) else { return vec![] };
    let mut out = vec![];
    for i in 0.. {
        let mut b = [0u16; 256];
        // SAFETY: as above.
        if unsafe { RegEnumKeyW(k.0, i, Some(&mut b)) } != ERROR_SUCCESS {
            break;
        }
        let n = b.iter().position(|c| *c == 0).unwrap_or(b.len());
        out.push(String::from_utf16_lossy(&b[..n]));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn everything_comes_back_as_it_was_written() {
        let path = format!("Software\\Lumina\\test-{}", std::process::id());
        for d in [Data::Text("çğ ü".into()), Data::Number(176), Data::List(vec!["C:\\a.jpg".into(), "D:\\ş.png".into()]), Data::Other, Data::Text(String::new())] {
            assert!(set(&path, "x", &d));
            assert_eq!(get(&path, "x"), Some(d));
        }
        set(&format!("{path}\\sub"), "", &Data::Text("own".into()));
        assert_eq!(text(&format!("{path}\\sub"), "").as_deref(), Some("own"));
        assert_eq!((names(&path), keys(&path)), (vec!["x".to_string()], vec!["sub".to_string()]));
        delete_empty(&path);
        assert!(exists(&path), "something is in it");
        delete(&path, "x");
        assert_eq!(get(&path, "x"), None);
        delete_tree(&path);
        assert!(!exists(&path));
    }
}
