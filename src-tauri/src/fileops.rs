//! What is done to files: the recycle bin, renaming, moving, copying; and taking it back.
//!
//! A photo and the film that belongs to it always go together.
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering::SeqCst};
use std::sync::{Arc, Mutex};

use lu_core::files::patiently;
use lu_core::list::Item;
use lu_core::{names, paths};
use serde_json::{Value, json};
use windows::Win32::Foundation::E_ABORT;
use windows::Win32::Storage::FileSystem::{GetDriveTypeW, GetVolumePathNameW};
use windows::Win32::System::Com::{CLSCTX_ALL, COINIT_APARTMENTTHREADED, CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize};
use windows::Win32::UI::Shell::*;
use windows::core::{HRESULT, HSTRING, PCWSTR, Ref, Result as WinResult, implement};

use crate::appstate::AppState;
use crate::lock;

/// What can be taken back.
#[derive(Debug, Clone, PartialEq)]
pub enum Undo {
    /// Where it was, and what the recycle bin calls it.
    Trash { files: Vec<(PathBuf, String)>, stars: Vec<PathBuf> },
    /// From, to.
    Move(Vec<(PathBuf, PathBuf)>),
    Rename(Vec<(PathBuf, PathBuf)>),
}

impl Undo {
    fn first(&self) -> Option<&PathBuf> {
        match self {
            Undo::Trash { files, .. } => files.first().map(|f| &f.0),
            Undo::Move(l) | Undo::Rename(l) => l.first().map(|f| &f.0),
        }
    }

    pub fn describe(&self) -> Value {
        let what = match self {
            Undo::Trash { .. } => "trash",
            Undo::Move(_) => "move",
            Undo::Rename(_) => "rename",
        };
        json!({ "what": what, "name": self.first().map(|p| paths::name(p)) })
    }
}

/// A photo and what belongs to it.
pub fn family(i: &Item) -> Vec<PathBuf> {
    std::iter::once(i.path.clone()).chain(i.live.clone().filter(|p| p.exists())).collect()
}

/// Files on this drive can be thrown away and fetched back.
pub fn has_bin(path: &Path) -> bool {
    if paths::is_remote(path) {
        return false;
    }
    let mut root = [0u16; 300];
    // SAFETY: a zero-terminated path, a buffer with its length.
    unsafe {
        _ = GetVolumePathNameW(&HSTRING::from(path.as_os_str()), &mut root);
        let r = PCWSTR(root.as_ptr());
        let mut i = SHQUERYRBINFO { cbSize: size_of::<SHQUERYRBINFO>() as u32, ..Default::default() };
        // 3: a fixed disk; sticks and cards have no bin
        GetDriveTypeW(r) == 3 && SHQueryRecycleBinW(r, &mut i).is_ok()
    }
}

#[implement(IFileOperationProgressSink)]
struct Sink {
    /// The names the recycle bin gave.
    binned: Arc<Mutex<Vec<(PathBuf, String)>>>,
    /// Windows wanted to delete one for good (too big for the bin, or the bin is switched off for this drive).
    too_much: Arc<AtomicBool>,
}

fn name_of(i: Option<&IShellItem>, kind: SIGDN) -> Option<String> {
    // SAFETY: the text is copied and given back.
    unsafe {
        let p = i?.GetDisplayName(kind).ok()?;
        let s = p.to_string().ok();
        CoTaskMemFree(Some(p.0 as *const _));
        s
    }
}

#[allow(non_snake_case)]
impl IFileOperationProgressSink_Impl for Sink_Impl {
    fn StartOperations(&self) -> WinResult<()> {
        Ok(())
    }
    fn FinishOperations(&self, _: HRESULT) -> WinResult<()> {
        Ok(())
    }
    fn PreRenameItem(&self, _: u32, _: Ref<IShellItem>, _: &PCWSTR) -> WinResult<()> {
        Ok(())
    }
    fn PostRenameItem(&self, _: u32, _: Ref<IShellItem>, _: &PCWSTR, _: HRESULT, _: Ref<IShellItem>) -> WinResult<()> {
        Ok(())
    }
    fn PreMoveItem(&self, _: u32, _: Ref<IShellItem>, _: Ref<IShellItem>, _: &PCWSTR) -> WinResult<()> {
        Ok(())
    }
    fn PostMoveItem(&self, _: u32, _: Ref<IShellItem>, _: Ref<IShellItem>, _: &PCWSTR, _: HRESULT, _: Ref<IShellItem>) -> WinResult<()> {
        Ok(())
    }
    fn PreCopyItem(&self, _: u32, _: Ref<IShellItem>, _: Ref<IShellItem>, _: &PCWSTR) -> WinResult<()> {
        Ok(())
    }
    fn PostCopyItem(&self, _: u32, _: Ref<IShellItem>, _: Ref<IShellItem>, _: &PCWSTR, _: HRESULT, _: Ref<IShellItem>) -> WinResult<()> {
        Ok(())
    }
    fn PreDeleteItem(&self, flags: u32, _: Ref<IShellItem>) -> WinResult<()> {
        if flags & TSF_DELETE_RECYCLE_IF_POSSIBLE.0 as u32 == 0 {
            self.too_much.store(true, SeqCst);
            return Err(E_ABORT.into());
        }
        Ok(())
    }
    fn PostDeleteItem(&self, _: u32, item: Ref<IShellItem>, done: HRESULT, new: Ref<IShellItem>) -> WinResult<()> {
        if done.is_ok()
            && let (Some(old), Some(new)) = (name_of(item.as_ref(), SIGDN_FILESYSPATH), name_of(new.as_ref(), SIGDN_DESKTOPABSOLUTEPARSING))
        {
            lock(&self.binned).push((old.into(), new));
        }
        Ok(())
    }
    fn PreNewItem(&self, _: u32, _: Ref<IShellItem>, _: &PCWSTR) -> WinResult<()> {
        Ok(())
    }
    fn PostNewItem(&self, _: u32, _: Ref<IShellItem>, _: &PCWSTR, _: &PCWSTR, _: u32, _: HRESULT, _: Ref<IShellItem>) -> WinResult<()> {
        Ok(())
    }
    fn UpdateProgress(&self, _: u32, _: u32) -> WinResult<()> {
        Ok(())
    }
    fn ResetTimer(&self) -> WinResult<()> {
        Ok(())
    }
    fn PauseTimer(&self) -> WinResult<()> {
        Ok(())
    }
    fn ResumeTimer(&self) -> WinResult<()> {
        Ok(())
    }
}

/// Runs something with COM on a thread of its own: the shell wants an apartment that nobody else uses.
pub fn with_shell<T: Send + 'static>(f: impl FnOnce() -> WinResult<T> + Send + 'static) -> Result<T, String> {
    std::thread::spawn(move || {
        // SAFETY: COM begins and ends on this thread, and `f` is over before.
        unsafe {
            CoInitializeEx(None, COINIT_APARTMENTTHREADED).ok().map_err(|e| e.message())?;
            let r = f().map_err(|e| e.message());
            CoUninitialize();
            r
        }
    })
    .join()
    .map_err(|_| "the shell gave up".to_string())?
}

/// Into the recycle bin, without a question. Gives back what was really moved there.
pub fn bin(files: Vec<PathBuf>) -> Result<Vec<(PathBuf, String)>, String> {
    let want = files.len();
    let too_much = Arc::new(AtomicBool::new(false));
    let told = too_much.clone();
    let done = with_shell(move || {
        let binned = Arc::new(Mutex::new(vec![]));
        // SAFETY: plain COM calls; the sink lives until the operation is over.
        unsafe {
            let op: IFileOperation = CoCreateInstance(&FileOperation, None, CLSCTX_ALL)?;
            op.SetOperationFlags(FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOFX_RECYCLEONDELETE | FOFX_EARLYFAILURE)?;
            let sink: IFileOperationProgressSink = Sink { binned: binned.clone(), too_much }.into();
            for f in &files {
                let i: IShellItem = SHCreateItemFromParsingName(&HSTRING::from(f.as_os_str()), None)?;
                op.DeleteItem(&i, &sink)?;
            }
            // what went into the bin before it stopped is still told
            if let Err(e) = op.PerformOperations()
                && lock(&binned).is_empty()
            {
                return Err(e);
            }
        }
        Ok(std::mem::take(&mut *lock(&binned)))
    });
    if told.load(SeqCst) && done.as_ref().map_or(true, Vec::is_empty) {
        return Err("too_big_for_bin".into());
    }
    let done = done?;
    if done.is_empty() && want > 0 { Err("in_use".into()) } else { Ok(done) }
}

/// Back from the recycle bin to where they were. A name that is taken by now gets a number.
pub fn unbin(files: Vec<(PathBuf, String)>) -> Result<Vec<PathBuf>, String> {
    with_shell(move || {
        let mut back = vec![];
        // SAFETY: plain COM calls.
        unsafe {
            let op: IFileOperation = CoCreateInstance(&FileOperation, None, CLSCTX_ALL)?;
            op.SetOperationFlags(FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR)?;
            for (old, binned) in &files {
                let to = names::free(old);
                let Some(folder) = to.parent() else { continue };
                std::fs::create_dir_all(folder).ok();
                let i: IShellItem = SHCreateItemFromParsingName(&HSTRING::from(binned.as_str()), None)?;
                let f: IShellItem = SHCreateItemFromParsingName(&HSTRING::from(folder.as_os_str()), None)?;
                op.MoveItem(&i, &f, &HSTRING::from(paths::name(&to)), None)?;
                back.push(to);
            }
            op.PerformOperations()?;
        }
        back.retain(|p| p.exists());
        Ok(back)
    })
}

/// Renames several files that belong together: all or none.
pub fn rename_all(pairs: &[(PathBuf, PathBuf)]) -> Result<(), String> {
    for (i, (a, b)) in pairs.iter().enumerate() {
        if let Err(e) = move_one(a, b) {
            for (a, b) in pairs[..i].iter().rev() {
                _ = move_one(b, a);
            }
            return Err(word(&e));
        }
    }
    Ok(())
}

/// Moves a file, also to another drive.
fn move_one(a: &Path, b: &Path) -> std::io::Result<()> {
    use windows::Win32::Storage::FileSystem::{MOVEFILE_COPY_ALLOWED, MOVEFILE_WRITE_THROUGH, MoveFileExW};
    if b.exists() && !paths::same(a, b) {
        return Err(std::io::ErrorKind::AlreadyExists.into());
    }
    // SAFETY: two zero-terminated paths.
    patiently(|| unsafe { MoveFileExW(&HSTRING::from(a.as_os_str()), &HSTRING::from(b.as_os_str()), MOVEFILE_COPY_ALLOWED | MOVEFILE_WRITE_THROUGH) }.map_err(std::io::Error::from))
}

/// A word of the page's dictionary for what went wrong.
pub fn word(e: &std::io::Error) -> String {
    // Windows' own functions give the same number in another dress (0x8007....)
    if let Some(n) = e.raw_os_error().map(|n| n as u32).filter(|n| n >> 16 == 0x8007) {
        return word(&std::io::Error::from_raw_os_error((n & 0xFFFF) as i32));
    }
    match (e.kind(), e.raw_os_error()) {
        (std::io::ErrorKind::AlreadyExists, _) | (_, Some(80 | 183)) => "exists",
        (std::io::ErrorKind::NotFound, _) => "gone",
        (_, Some(32 | 33)) => "in_use",
        (std::io::ErrorKind::PermissionDenied, _) => "no_permission",
        (std::io::ErrorKind::StorageFull, _) => "disk_full",
        _ => return e.to_string(),
    }
    .into()
}

/// Another name in the same folder; the ending stays. Gives back the pairs that changed.
pub fn rename(item: &Item, typed: &str) -> Result<Vec<(PathBuf, PathBuf)>, String> {
    let ext = item.path.extension().map(|e| e.to_string_lossy().into_owned()).unwrap_or_default();
    let stem = names::new_stem(typed, &ext).map_err(|e| match e {
        names::BadName::Empty => "name_empty",
        _ => "name_bad",
    })?;
    let named = |p: &Path, stem: &str| {
        let e = p.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
        p.with_file_name(format!("{stem}{e}"))
    };
    let to = named(&item.path, &stem);
    if to == item.path {
        return Ok(vec![]);
    }
    if to.exists() && !paths::same(&to, &item.path) {
        return Err("exists".into());
    }
    let mut pairs = vec![(item.path.clone(), to)];
    if let Some(f) = item.live.as_ref().filter(|f| f.exists()) {
        let to = named(f, &stem);
        // the two halves keep one name, or nothing is renamed
        if to.exists() && !paths::same(&to, f) {
            return Err("exists".into());
        }
        pairs.push((f.clone(), to));
    }
    rename_all(&pairs)?;
    Ok(pairs)
}

/// Into another folder; the names of a pair stay alike.
pub fn move_to(item: &Item, folder: &Path) -> Result<Vec<(PathBuf, PathBuf)>, String> {
    if item.path.parent().is_some_and(|p| paths::same(p, folder)) {
        return Ok(vec![]);
    }
    let files = family(item);
    let pairs: Vec<_> = files.iter().cloned().zip(names::free_group(&files, folder)).collect();
    rename_all(&pairs)?;
    Ok(pairs)
}

pub fn copy_to(item: &Item, folder: &Path) -> Result<Vec<PathBuf>, String> {
    let files = family(item);
    let to = names::free_group(&files, folder);
    for (i, (a, b)) in files.iter().zip(&to).enumerate() {
        if let Err(e) = patiently(|| std::fs::copy(a, b)) {
            to[..=i].iter().for_each(|f| _ = std::fs::remove_file(f));
            return Err(word(&e));
        }
    }
    Ok(to)
}

/// For good.
pub fn erase(files: &[PathBuf]) -> Vec<(PathBuf, String)> {
    files.iter().filter_map(|f| patiently(|| std::fs::remove_file(f)).err().map(|e| (f.clone(), word(&e)))).collect()
}

/// Takes the last step back. Gives back the file to show.
pub fn undo(state: &AppState) -> Result<PathBuf, String> {
    let u = lock(&state.undo).pop().ok_or("nothing_to_undo")?;
    let r = match u.clone() {
        Undo::Trash { files, stars } => unbin(files).and_then(|back| {
            if !stars.is_empty() {
                lock(&state.favorites).set(&stars, true, crate::updater::now_secs() as i64);
            }
            back.into_iter().next().ok_or("gone".to_string())
        }),
        Undo::Move(l) | Undo::Rename(l) => {
            let back: Vec<_> = l.iter().map(|(a, b)| (b.clone(), a.clone())).collect();
            rename_all(&back).map(|_| {
                lock(&state.favorites).moved(&back);
                back[0].1.clone()
            })
        }
    };
    if r.is_err() {
        lock(&state.undo).push(u);
    }
    r
}

const MOST_UNDO: usize = 50;

pub fn remember(state: &AppState, u: Undo) {
    let mut l = lock(&state.undo);
    l.push(u);
    if l.len() > MOST_UNDO {
        l.remove(0);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use lu_core::kinds::Kind;

    fn folder(n: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("lu_ops_{}_{n}", std::process::id()));
        _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn item(d: &Path, n: &str, live: Option<&str>) -> Item {
        let p = d.join(n);
        std::fs::write(&p, n).unwrap();
        let live = live.map(|l| d.join(l));
        live.iter().for_each(|l| std::fs::write(l, b"film").unwrap());
        Item { path: p, kind: Kind::Photo, size: 0, modified: 0, taken: None, live }
    }

    #[test]
    fn a_photo_takes_its_film_along() {
        let d = folder("pair");
        let i = item(&d, "a.heic", Some("a.mov"));
        let r = rename(&i, "yaz tatili").unwrap();
        assert_eq!(r.len(), 2);
        assert!(d.join("yaz tatili.heic").exists() && d.join("yaz tatili.mov").exists() && !d.join("a.mov").exists());
        // into a folder where the name is taken
        let other = d.join("x");
        std::fs::create_dir(&other).unwrap();
        std::fs::write(other.join("yaz tatili.mov"), b"other").unwrap();
        let i = Item { path: r[0].1.clone(), live: Some(r[1].1.clone()), ..i };
        let m = move_to(&i, &other).unwrap();
        assert_eq!(paths::stem(&m[0].1), paths::stem(&m[1].1));
        assert!(m.iter().all(|(a, b)| !a.exists() && b.exists()));
        assert_eq!(std::fs::read(other.join("yaz tatili.mov")).unwrap(), b"other");
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn names_that_are_taken_or_make_no_sense() {
        let d = folder("names");
        let i = item(&d, "a.jpg", None);
        item(&d, "b.jpg", None);
        assert_eq!(rename(&i, "b"), Err("exists".into()));
        assert_eq!(rename(&i, "a?b"), Err("name_bad".into()));
        assert_eq!(rename(&i, "  "), Err("name_empty".into()));
        assert_eq!(rename(&i, "a"), Ok(vec![]));
        assert_eq!(rename(&i, "A").unwrap().len(), 1, "only the case");
        assert_eq!(std::fs::read_dir(&d).unwrap().flatten().filter(|e| e.file_name() == "A.jpg").count(), 1);
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn half_a_move_is_taken_back() {
        let d = folder("half");
        let (a, b) = (item(&d, "a.jpg", None).path, item(&d, "b.jpg", None).path);
        let pairs = [(a.clone(), d.join("c.jpg")), (d.join("missing.mov"), d.join("c.mov"))];
        assert_eq!(rename_all(&pairs), Err("gone".into()));
        assert!(a.exists() && b.exists() && !d.join("c.jpg").exists());
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn the_recycle_bin_gives_back() {
        let d = folder("bin");
        if !has_bin(&d) {
            return;
        }
        let i = item(&d, "çöp deneme.jpg", Some("çöp deneme.mov"));
        let files = bin(family(&i)).unwrap();
        assert_eq!(files.len(), 2);
        assert!(!i.path.exists());
        let back = unbin(files).unwrap();
        assert_eq!(back, family(&i));
        assert_eq!(std::fs::read(&i.path).unwrap(), "çöp deneme.jpg".as_bytes());
        std::fs::remove_dir_all(&d).unwrap();
    }
}
