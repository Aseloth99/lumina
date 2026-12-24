//! One Lumina for each user. A second start hands its files over to the one that runs and is gone after a few milliseconds:
//! before Tauri, before any window. The names are those of tauri-plugin-single-instance (tektik.rs looks for them too).
use std::os::windows::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

use serde::{Deserialize, Serialize};
use windows::Win32::Foundation::*;
use windows::Win32::System::DataExchange::COPYDATASTRUCT;
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::CreateMutexW;
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::{HSTRING, w};

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Letter {
    pub paths: Vec<PathBuf>,
    pub new_window: bool,
}

const MARK: usize = 0x4C55_3230;

/// The name that says "a Lumina runs"; the handle as a number.
static MINE: Mutex<Option<isize>> = Mutex::new(None);
/// True: this one is leaving and takes no letters any more. Held while a letter is read: nobody leaves in between.
static LEAVING: Mutex<bool> = Mutex::new(false);

static ON: OnceLock<Box<dyn Fn(Letter) + Send + Sync>> = OnceLock::new();

/// The app's identifier; a copy with a folder of its own is another app and must not hand its files to the installed one.
pub fn identifier() -> String {
    match crate::settings::home() {
        None => crate::IDENTIFIER.into(),
        Some(h) => {
            let sum = ring::digest::digest(&ring::digest::SHA256, h.display().to_string().to_lowercase().as_bytes());
            format!("{}.test-{}", crate::IDENTIFIER, sum.as_ref()[..4].iter().map(|b| format!("{b:02x}")).collect::<String>())
        }
    }
}

/// The files and folders of a command line; flags and their values are none.
pub fn paths_of(args: &[String], cwd: &Path) -> Vec<PathBuf> {
    let mut out = vec![];
    let mut it = args.iter().skip(1);
    while let Some(a) = it.next() {
        if matches!(a.as_str(), "--wait-pid" | "--updated") {
            it.next();
        } else if !a.starts_with("--") && !a.is_empty() {
            out.push(cwd.join(a));
        }
    }
    out
}

/// The end of this process begins, when `nobody` is left: from now on the next Lumina starts by itself and at once. (Windows can need
/// seconds to clear a process with a graphics card away.) False: a letter came first, somebody is still needed.
pub fn leave_if(nobody: impl FnOnce() -> bool) -> bool {
    let mut leaving = crate::lock(&LEAVING);
    if !*leaving && nobody() {
        *leaving = true;
        if let Some(h) = crate::lock(&MINE).take() {
            // SAFETY: our own handle, taken out so that it is closed once.
            _ = unsafe { CloseHandle(HANDLE(h as _)) };
        }
    }
    *leaving
}

/// True: another Lumina runs and has the letter now.
pub fn hand_over(letter: &Letter) -> bool {
    let id = identifier();
    // SAFETY: plain calls; the mutex is kept until this process leaves.
    unsafe {
        for _ in 0..60 {
            // again each time: the other one may be leaving
            let mine = CreateMutexW(None, true, &HSTRING::from(format!("{id}-sim")));
            let there = GetLastError() == ERROR_ALREADY_EXISTS;
            let Ok(mine) = mine else { return false };
            if !there {
                *crate::lock(&MINE) = Some(mine.0 as isize);
                return false;
            }
            _ = CloseHandle(mine);
            if let Ok(h) = FindWindowW(&HSTRING::from(format!("{id}-sic")), &HSTRING::from(format!("{id}-siw"))) {
                let mut pid = 0;
                GetWindowThreadProcessId(h, Some(&mut pid));
                // Explorer gave us the right to come to the front: pass it on
                _ = AllowSetForegroundWindow(pid);
                let text = serde_json::to_vec(letter).unwrap_or_default();
                let data = COPYDATASTRUCT { dwData: MARK, cbData: text.len() as u32, lpData: text.as_ptr() as *mut _ };
                let mut answer = 0;
                let ok = SendMessageTimeoutW(h, WM_COPYDATA, WPARAM(0), LPARAM(&raw const data as isize), SMTO_ABORTIFHUNG, 5000, Some(&mut answer));
                if ok.0 != 0 && answer == 1 {
                    return true;
                }
            }
            // the other one is only just starting, or on its way out
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
    }
    false
}

/// The process that shows the windows, when there is one.
pub fn running() -> Option<u32> {
    let id = identifier();
    // SAFETY: a window is looked up by name.
    unsafe {
        let h = FindWindowW(&HSTRING::from(format!("{id}-sic")), &HSTRING::from(format!("{id}-siw"))).ok()?;
        let mut pid = 0;
        GetWindowThreadProcessId(h, Some(&mut pid));
        (pid != 0).then_some(pid)
    }
}

unsafe extern "system" fn proc(h: HWND, m: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    if m == WM_COPYDATA {
        // SAFETY: Windows copied the sender's structure and bytes for the time of this call.
        let letter = unsafe {
            let d = &*(l.0 as *const COPYDATASTRUCT);
            (d.dwData == MARK && !d.lpData.is_null()).then(|| std::slice::from_raw_parts(d.lpData.cast::<u8>(), d.cbData as usize).to_vec())
        };
        let leaving = crate::lock(&LEAVING);
        if let (Some(b), Some(on), false) = (letter, ON.get(), *leaving)
            && let Ok(letter) = serde_json::from_slice(&b)
        {
            on(letter);
            return LRESULT(1);
        }
        return LRESULT(0);
    }
    // SAFETY: the default for everything else.
    unsafe { DefWindowProcW(h, m, w, l) }
}

/// Waits for letters on a thread of its own, so that a busy window cannot keep the other process waiting.
pub fn listen(on: impl Fn(Letter) + Send + Sync + 'static) {
    _ = ON.set(Box::new(on));
    let id = identifier();
    _ = std::thread::Builder::new().name("instance".into()).spawn(move || {
        // SAFETY: a hidden window that lives as long as the process.
        unsafe {
            let class = HSTRING::from(format!("{id}-sic"));
            let Ok(inst) = GetModuleHandleW(None) else { return };
            let c = WNDCLASSW { lpfnWndProc: Some(proc), hInstance: inst.into(), lpszClassName: windows::core::PCWSTR(class.as_ptr()), ..Default::default() };
            RegisterClassW(&c);
            let h = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, &class, &HSTRING::from(format!("{id}-siw")), WS_POPUP, 0, 0, 0, 0, None, None, Some(inst.into()), None);
            if h.is_err() {
                log::warn!("no window for letters: {h:?}");
                return;
            }
            let mut m = MSG::default();
            while GetMessageW(&mut m, None, 0, 0).as_bool() {
                DispatchMessageW(&m);
            }
        }
    });
}

/// The taskbar id of the windows (1.x's: a pinned icon keeps belonging to them).
pub fn set_app_id() {
    // SAFETY: a constant string.
    _ = unsafe { windows::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID(w!("Lumina.Viewer")) };
}

/// After an update the new exe is started with `--wait-pid <old pid>`: let the old process end first.
pub fn wait_for_the_old_one(args: &[String]) {
    let Some(pid) = crate::updater::arg_value(args, "--wait-pid").and_then(|p| p.parse::<u32>().ok()) else { return };
    // SAFETY: a handle opened and closed here.
    unsafe {
        use windows::Win32::System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE, WaitForSingleObject};
        if let Ok(h) = OpenProcess(PROCESS_SYNCHRONIZE, false, pid) {
            WaitForSingleObject(h, 15_000);
            _ = CloseHandle(h);
        }
    }
}

/// A long path as the few characters Explorer passes on are turned into its real one.
pub fn long(path: &Path) -> PathBuf {
    if !path.as_os_str().to_string_lossy().contains('~') {
        return path.into();
    }
    let short: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
    let mut b = vec![0u16; 32_768];
    // SAFETY: a zero-terminated name and a buffer of its own length.
    let n = unsafe { windows::Win32::Storage::FileSystem::GetLongPathNameW(windows::core::PCWSTR(short.as_ptr()), Some(&mut b)) } as usize;
    if n == 0 || n > b.len() { path.into() } else { PathBuf::from(String::from_utf16_lossy(&b[..n])) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn flags_are_no_files() {
        let a = |l: &[&str]| std::iter::once("Lumina.exe").chain(l.iter().copied()).map(str::to_string).collect::<Vec<_>>();
        let cwd = Path::new(r"C:\Resimler");
        assert_eq!(paths_of(&a(&["--wait-pid", "12", "--updated", "1.4.1", "--show-window", r"D:\a b.jpg", "x.png"]), cwd), vec![PathBuf::from(r"D:\a b.jpg"), PathBuf::from(r"C:\Resimler\x.png")]);
        assert!(paths_of(&a(&["--updated=1.4.1", "--minimized"]), cwd).is_empty());
    }

    #[test]
    fn a_letter_arrives_whole() {
        let l = Letter { paths: vec![r"C:\ş ç\ı.jpg".into()], new_window: true };
        assert_eq!(serde_json::from_slice::<Letter>(&serde_json::to_vec(&l).unwrap()).unwrap(), l);
    }
}
