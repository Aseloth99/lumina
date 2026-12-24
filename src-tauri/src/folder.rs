//! The folder around a file: in which order Explorer shows it, when its photos were taken, and what changes in it.
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering::SeqCst};
use std::sync::{Arc, Mutex, mpsc};
use std::time::{Duration, Instant};

use lu_core::kinds::{self, Kind};
use lu_core::list::Item;
use lu_core::paths::lower;
use lu_core::sort::Sort;
use windows::Win32::Foundation::*;
use windows::Win32::Storage::FileSystem::*;
use windows::Win32::System::Com::*;
use windows::Win32::System::Threading::{CreateEventW, SetEvent, WaitForMultipleObjects, INFINITE};
use windows::Win32::System::Variant::VARIANT;
use windows::Win32::Foundation::PROPERTYKEY;
use windows::Win32::UI::Shell::*;
use windows::Win32::UI::WindowsAndMessaging::{GW_HWNDNEXT, GetTopWindow, GetWindow};
use windows::core::{GUID, HSTRING, Interface};

use crate::lock;

/// What the Explorer window of a folder shows.
#[derive(Debug, Clone, PartialEq)]
pub enum Order {
    By(Sort),
    /// Sorted or grouped by something Lumina does not know (type, rating, length ...): simply the names as they stand there.
    Names(Vec<String>),
}

const STORAGE: GUID = GUID::from_u128(0xB725F130_47EF_101A_A5F1_02608C9EEBAC);
const DATES: GUID = GUID::from_u128(0xF7DB74B4_4287_4103_AFBA_F1B13DCD75CF);
const PHOTO: GUID = GUID::from_u128(0x14B81DA1_0135_4D31_96D9_6CBFC9671A99);
const NAME: GUID = GUID::from_u128(0xD6942081_D53B_443D_AD47_5E059D9CD27A);
const MOST_NAMES: u32 = 6000;
const PATIENCE: Duration = Duration::from_millis(1500);

fn known(k: &PROPERTYKEY, down: bool) -> Option<Sort> {
    let two = |a, b| Some(if down { b } else { a });
    match (k.fmtid, k.pid) {
        (STORAGE, 10) | (NAME, 2 | 3) => two(Sort::NameAsc, Sort::NameDesc),
        (STORAGE, 12) => two(Sort::SizeAsc, Sort::SizeDesc),
        (STORAGE, 14) | (DATES, 100) | (PHOTO, 36867) => two(Sort::DateAsc, Sort::DateDesc),
        _ => None,
    }
}

/// Asks the Explorer window that shows this folder. None: there is none, or it does not answer in time.
pub fn explorer_order(folder: &Path) -> Option<Order> {
    let (tx, rx) = mpsc::channel();
    let folder = folder.to_path_buf();
    // (a hanging Explorer keeps only this thread)
    std::thread::Builder::new()
        .name("explorer".into())
        .spawn(move || {
            // SAFETY: COM for this thread only.
            unsafe {
                if CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE).is_ok() {
                    _ = tx.send(ask(&folder, Instant::now() + PATIENCE));
                    CoUninitialize();
                }
            }
        })
        .ok()?;
    rx.recv_timeout(PATIENCE + Duration::from_millis(200)).ok().flatten()
}

/// SAFETY: on a thread with COM.
unsafe fn ask(folder: &Path, until: Instant) -> Option<Order> {
    // SAFETY: plain COM calls; every pointer is checked by the wrappers.
    unsafe {
        let all: IShellWindows = CoCreateInstance(&ShellWindows, None, CLSCTX_ALL).ok()?;
        let mut found: Vec<(usize, IFolderView2)> = vec![];
        for i in 0..all.Count().ok()? {
            let view = (|| {
                let w: IDispatch = all.Item(&VARIANT::from(i)).ok()?;
                let b: IShellBrowser = w.cast::<windows::Win32::System::Com::IServiceProvider>().ok()?.QueryService(&SID_STopLevelBrowser).ok()?;
                let v: IFolderView2 = b.QueryActiveShellView().ok()?.cast().ok()?;
                let at: IShellItem = v.GetFolder().ok()?;
                let name = at.GetDisplayName(SIGDN_FILESYSPATH).ok()?;
                let path = name.to_string().ok();
                CoTaskMemFree(Some(name.0 as *const _));
                lu_core::paths::same(Path::new(&path?), folder).then_some(())?;
                Some((depth(b.GetWindow().ok()?), v))
            })();
            found.extend(view);
        }
        found.sort_by_key(|f| f.0);
        let v = found.into_iter().next()?.1;
        let (mut group, mut up) = (PROPERTYKEY::default(), windows::core::BOOL::default());
        let grouped = v.GetGroupBy(&mut group, Some(&mut up)).is_ok() && group.fmtid != GUID::zeroed();
        if !grouped {
            let n = v.GetSortColumnCount().ok()?;
            let mut c = vec![SORTCOLUMN::default(); n as usize];
            v.GetSortColumns(&mut c).ok()?;
            if let Some(s) = c.first().and_then(|c| known(&c.propkey, c.direction == SORT_DESCENDING)) {
                return Some(Order::By(s));
            }
        }
        let items: IShellItemArray = v.Items(_SVGIO(SVGIO_ALLVIEW.0 | SVGIO_FLAG_VIEWORDER.0)).ok()?;
        let n = items.GetCount().ok()?;
        if n > MOST_NAMES {
            return None;
        }
        let mut names = vec![];
        for i in 0..n {
            if Instant::now() > until {
                return None;
            }
            let name = items.GetItemAt(i).ok()?.GetDisplayName(SIGDN_PARENTRELATIVEPARSING).ok()?;
            names.extend(name.to_string());
            CoTaskMemFree(Some(name.0 as *const _));
        }
        Some(Order::Names(names))
    }
}

/// How many windows lie above this one.
fn depth(h: HWND) -> usize {
    // SAFETY: plain queries.
    unsafe {
        let mut w = GetTopWindow(None).ok();
        for i in 0..4000 {
            match w {
                Some(x) if x == h => return i,
                Some(x) => w = GetWindow(x, GW_HWNDNEXT).ok(),
                None => break,
            }
        }
    }
    usize::MAX
}

/// Puts the items in the order of these names; what has no place there comes last, by name.
pub fn like_names(items: &mut Vec<Item>, names: &[String]) {
    let at: HashMap<String, usize> = names.iter().enumerate().map(|(i, n)| (lower(n), i)).collect();
    lu_core::list::order(items, Sort::NameAsc);
    items.sort_by_key(|i| at.get(&lower(&i.name())).copied().unwrap_or(usize::MAX));
}

// ------------------------------------------------------------------------------------------------ dates

type Known = HashMap<(String, i64), Option<i64>>;
static DATES_READ: Mutex<Option<Known>> = Mutex::new(None);

/// Fills in when the photos were taken. False: somebody lost interest.
pub fn dates(items: &mut [Item], wanted: &(dyn Fn() -> bool + Sync)) -> bool {
    let key = |i: &Item| (lu_core::paths::key(&i.path), i.modified);
    let mut open: Vec<&mut Item> = vec![];
    {
        let known = lock(&DATES_READ);
        for i in items.iter_mut().filter(|i| matches!(i.kind, Kind::Photo | Kind::Raw) && !matches!(kinds::ext(&i.path).as_str(), "bmp" | "gif" | "ico" | "cur" | "tga" | "qoi" | "dds" | "psd" | "psb")) {
            match known.as_ref().and_then(|k| k.get(&key(i))) {
                Some(t) => i.taken = *t,
                None => open.push(i),
            }
        }
    }
    let next = Mutex::new(open.iter_mut());
    let read = Mutex::new(vec![]);
    std::thread::scope(|s| {
        for _ in 0..4 {
            s.spawn(|| {
                while wanted() {
                    let Some(i) = lock(&next).next() else { break };
                    i.taken = lu_image::details::taken(&i.path);
                    lock(&read).push((key(i), i.taken));
                }
            });
        }
    });
    let mut known = lock(&DATES_READ);
    let known = known.get_or_insert_default();
    if known.len() > 50_000 {
        known.clear();
    }
    known.extend(read.into_inner().unwrap_or_default());
    wanted()
}

// ------------------------------------------------------------------------------------------------ changes

struct Event(HANDLE);
// SAFETY: an event may be set from any thread.
unsafe impl Send for Event {}
unsafe impl Sync for Event {}
impl Drop for Event {
    fn drop(&mut self) {
        // SAFETY: our own handle.
        unsafe { _ = CloseHandle(self.0) };
    }
}

/// Tells when something in a folder changes, until it is dropped.
pub struct Watch {
    stop: Arc<Event>,
    ended: Arc<AtomicBool>,
}

const QUIET: Duration = Duration::from_millis(300);

impl Watch {
    pub fn new(folder: PathBuf, on: impl Fn() + Send + 'static) -> Option<Watch> {
        // SAFETY: an event without a name.
        let stop = Arc::new(Event(unsafe { CreateEventW(None, true, false, None).ok()? }));
        let ended = Arc::new(AtomicBool::new(false));
        let (s, e) = (stop.clone(), ended.clone());
        std::thread::Builder::new()
            .name("watch".into())
            .spawn(move || {
                let what = FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_SIZE | FILE_NOTIFY_CHANGE_LAST_WRITE;
                // SAFETY: a handle opened and closed here; `s` keeps the event alive.
                unsafe {
                    let Ok(h) = FindFirstChangeNotificationW(&HSTRING::from(folder.as_os_str()), false, what) else { return };
                    let mut changed = false;
                    loop {
                        // it is told only when the folder has come to rest (a copy of a hundred photos is one change)
                        let time = if changed { QUIET.as_millis() as u32 } else { INFINITE };
                        match WaitForMultipleObjects(&[s.0, h], false, time) {
                            WAIT_TIMEOUT => {
                                changed = false;
                                on();
                            }
                            r if r.0 == WAIT_OBJECT_0.0 + 1 => {
                                changed = true;
                                if FindNextChangeNotification(h).is_err() {
                                    break;
                                }
                            }
                            _ => break,
                        }
                        if e.load(SeqCst) {
                            break;
                        }
                    }
                    _ = FindCloseChangeNotification(h);
                }
            })
            .ok()?;
        Some(Watch { stop, ended })
    }
}

impl Drop for Watch {
    fn drop(&mut self) {
        self.ended.store(true, SeqCst);
        // SAFETY: our own event.
        unsafe { _ = SetEvent(self.stop.0) };
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(n: &str) -> Item {
        Item { path: Path::new(r"C:\x").join(n), kind: Kind::Photo, size: 0, modified: 0, taken: None, live: None }
    }

    #[test]
    fn the_columns_of_explorer() {
        let k = |f, p| PROPERTYKEY { fmtid: f, pid: p };
        assert_eq!(known(&k(STORAGE, 14), true), Some(Sort::DateDesc));
        assert_eq!(known(&k(PHOTO, 36867), false), Some(Sort::DateAsc));
        assert_eq!(known(&k(STORAGE, 10), false), Some(Sort::NameAsc));
        assert_eq!(known(&k(STORAGE, 4), false), None, "the type is taken as it stands");
    }

    #[test]
    fn any_order_can_be_followed() {
        let mut l = vec![item("a.jpg"), item("b.jpg"), item("c.jpg"), item("new.jpg")];
        like_names(&mut l, &["C.JPG".into(), "folder".into(), "a.jpg".into(), "b.jpg".into()]);
        assert_eq!(l.iter().map(Item::name).collect::<Vec<_>>(), ["c.jpg", "a.jpg", "b.jpg", "new.jpg"]);
    }

    #[test]
    fn many_changes_are_told_when_all_is_quiet() {
        let d = std::env::temp_dir().join(format!("lu_watch_{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let (tx, rx) = mpsc::channel();
        let w = Watch::new(d.clone(), move || _ = tx.send(())).unwrap();
        std::thread::sleep(Duration::from_millis(100));
        for i in 0..5 {
            std::fs::write(d.join(format!("{i}.jpg")), b"x").unwrap();
            std::thread::sleep(Duration::from_millis(20));
        }
        rx.recv_timeout(Duration::from_secs(5)).unwrap();
        // (the disk itself may write a file's time down a moment later)
        let more = std::iter::from_fn(|| rx.recv_timeout(Duration::from_millis(700)).ok()).take(5).count();
        assert!(more <= 1, "not for every file: {more}");
        drop(w);
        assert!(rx.recv_timeout(Duration::from_secs(2)).is_err_and(|e| e == mpsc::RecvTimeoutError::Disconnected), "the thread is gone");
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn a_folder_without_a_window_has_no_order() {
        assert_eq!(explorer_order(Path::new(r"C:\there\is\no\such\folder")), None);
    }
}
