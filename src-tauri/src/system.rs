//! Small things asked of Windows: open a file or folder, select it in Explorer, the clipboard, a sound.
use std::io;
use std::path::Path;
use std::time::Duration;

use windows::Win32::Foundation::{HANDLE, HWND};
use windows::Win32::System::Com::{COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE, CoInitializeEx, CoUninitialize};
use windows::Win32::System::DataExchange::{CloseClipboard, EmptyClipboard, OpenClipboard, SetClipboardData};
use windows::Win32::System::Memory::{GMEM_MOVEABLE, GlobalAlloc, GlobalLock, GlobalUnlock};
use windows::Win32::System::Threading::{GetCurrentProcess, TerminateProcess};
use windows::Win32::UI::Shell::{ILCreateFromPathW, ILFree, SHOpenFolderAndSelectItems, ShellExecuteW};
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
use windows::core::{HSTRING, PCWSTR, w};

/// Opens a file with its program, a folder in Explorer, or an address in the browser.
pub fn open(what: &Path) -> io::Result<()> {
    let target = HSTRING::from(what.as_os_str());
    // SAFETY: the strings live through the call.
    let code = unsafe { ShellExecuteW(None, w!("open"), &target, PCWSTR::null(), PCWSTR::null(), SW_SHOWNORMAL) };
    if code.0 as isize > 32 { Ok(()) } else { Err(io::Error::other(format!("ShellExecute {}", code.0 as isize))) }
}

/// Explorer with this file or folder selected. Not `explorer /select,`: a comma in the name breaks that.
pub fn select(path: &Path) {
    let path = HSTRING::from(path.as_os_str());
    std::thread::spawn(move || unsafe {
        // SAFETY: COM for this thread only; the item list is freed after use.
        let com = CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE).is_ok();
        let item = ILCreateFromPathW(&path);
        if !item.is_null() {
            let _ = SHOpenFolderAndSelectItems(item, None, 0);
            ILFree(Some(item));
        }
        if com {
            CoUninitialize();
        }
    });
}

/// Puts plain text on the clipboard. Another program may hold it for a moment.
pub fn copy_text(text: &str) -> io::Result<()> {
    const CF_UNICODETEXT: u32 = 13;
    let wide: Vec<u16> = text.replace("\r\n", "\n").replace('\n', "\r\n").encode_utf16().chain([0]).collect();
    for _ in 0..10 {
        // SAFETY: the memory is ours until SetClipboardData takes it.
        unsafe {
            if OpenClipboard(None::<HWND>).is_err() {
                std::thread::sleep(Duration::from_millis(30));
                continue;
            }
            let put = (|| {
                EmptyClipboard()?;
                let memory = GlobalAlloc(GMEM_MOVEABLE, wide.len() * 2)?;
                let to = GlobalLock(memory).cast::<u16>();
                if to.is_null() {
                    return Err(windows::core::Error::from_thread());
                }
                std::ptr::copy_nonoverlapping(wide.as_ptr(), to, wide.len());
                let _ = GlobalUnlock(memory);
                SetClipboardData(CF_UNICODETEXT, Some(HANDLE(memory.0))).map(|_| ())
            })();
            let _ = CloseClipboard();
            return put.map_err(io::Error::other);
        }
    }
    Err(io::ErrorKind::ResourceBusy.into())
}

/// The files themselves on the clipboard, as with Ctrl+C in Explorer: they can be pasted into a chat or a folder.
pub fn copy_files(paths: &[std::path::PathBuf]) -> io::Result<()> {
    use std::os::windows::ffi::OsStrExt;
    use windows::Win32::UI::Shell::DROPFILES;
    const CF_HDROP: u32 = 15;
    let names: Vec<u16> = paths.iter().flat_map(|p| p.as_os_str().encode_wide().chain([0])).chain([0]).collect();
    let head = DROPFILES { pFiles: size_of::<DROPFILES>() as u32, fWide: true.into(), ..Default::default() };
    for _ in 0..10 {
        // SAFETY: the memory is ours until SetClipboardData takes it, and big enough for the head and the names.
        unsafe {
            if OpenClipboard(None::<HWND>).is_err() {
                std::thread::sleep(Duration::from_millis(30));
                continue;
            }
            let put = (|| {
                EmptyClipboard()?;
                let memory = GlobalAlloc(GMEM_MOVEABLE, size_of::<DROPFILES>() + names.len() * 2)?;
                let to = GlobalLock(memory).cast::<u8>();
                if to.is_null() {
                    return Err(windows::core::Error::from_thread());
                }
                std::ptr::copy_nonoverlapping((&raw const head).cast::<u8>(), to, size_of::<DROPFILES>());
                std::ptr::copy_nonoverlapping(names.as_ptr().cast::<u8>(), to.add(size_of::<DROPFILES>()), names.len() * 2);
                let _ = GlobalUnlock(memory);
                SetClipboardData(CF_HDROP, Some(HANDLE(memory.0))).map(|_| ())
            })();
            let _ = CloseClipboard();
            return put.map_err(io::Error::other);
        }
    }
    Err(io::ErrorKind::ResourceBusy.into())
}

/// Drags files out of the window into another program; returns when they were dropped. On the window's own thread,
/// while the mouse button is down.
pub fn drag_files(owner: HWND, paths: &[std::path::PathBuf]) -> bool {
    use windows::Win32::System::Com::IDataObject;
    use windows::Win32::System::Ole::{DROPEFFECT_COPY, DROPEFFECT_NONE};
    use windows::Win32::UI::Shell::{BHID_DataObject, SHCreateShellItemArrayFromIDLists, SHDoDragDrop};
    // SAFETY: the item lists live until the data object was made and are freed afterwards.
    unsafe {
        let items: Vec<_> = paths.iter().map(|p| ILCreateFromPathW(&HSTRING::from(p.as_os_str())).cast_const()).filter(|p| !p.is_null()).collect();
        if items.is_empty() {
            return false;
        }
        let data = SHCreateShellItemArrayFromIDLists(&items).and_then(|a| a.BindToHandler::<_, IDataObject>(None, &BHID_DataObject));
        items.iter().for_each(|i| ILFree(Some(*i)));
        let Ok(data) = data else { return false };
        // (without a source of our own Windows uses its default one: Esc and the right button end it)
        SHDoDragDrop(Some(owner), &data, None, DROPEFFECT_COPY).is_ok_and(|e| e != DROPEFFECT_NONE)
    }
}

// What a window is like, straight from Windows: from every thread and without waiting for another one.

/// The process is over, without the farewell of every library in it.
pub fn end_now() -> ! {
    // SAFETY: our own process; everything that had to be written has been.
    unsafe { _ = TerminateProcess(GetCurrentProcess(), 0) };
    std::process::exit(0)
}

pub fn minimized(h: isize) -> bool {
    unsafe { windows::Win32::UI::WindowsAndMessaging::IsIconic(HWND(h as _)).as_bool() }
}

pub fn maximized(h: isize) -> bool {
    unsafe { windows::Win32::UI::WindowsAndMessaging::IsZoomed(HWND(h as _)).as_bool() }
}

pub fn in_front(h: isize) -> bool {
    unsafe { windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow().0 as isize == h }
}

/// The keyboard writes to this window itself, not to something inside it. (On the window's own thread.)
pub fn keys_go_to(h: isize) -> bool {
    unsafe { windows::Win32::UI::Input::KeyboardAndMouse::GetFocus().0 as isize == h }
}

/// Where a window was before it filled the screen.
#[derive(Clone, Copy)]
pub struct Before {
    at: windows::Win32::Foundation::RECT,
    placement: windows::Win32::UI::WindowsAndMessaging::WINDOWPLACEMENT,
    maximized: bool,
}

fn monitor(h: isize) -> Option<windows::Win32::Foundation::RECT> {
    use windows::Win32::Graphics::Gdi::{GetMonitorInfoW, MONITOR_DEFAULTTONEAREST, MONITORINFO, MonitorFromWindow};
    let mut m = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
    unsafe { GetMonitorInfoW(MonitorFromWindow(HWND(h as _), MONITOR_DEFAULTTONEAREST), &mut m).as_bool() }.then_some(m.rcMonitor)
}

/// The window lies exactly over its monitor.
pub fn fills_monitor(h: isize) -> bool {
    let Some((x, y, w, hh)) = place(h) else { return false };
    monitor(h).is_some_and(|m| (m.left, m.top, m.right - m.left, m.bottom - m.top) == (x, y, w as i32, hh as i32))
}

/// Full screen, without changing what kind of window it is: Tauri takes the title bar away and gives it back, and then Windows
/// draws one, which shows around a window that one can see through. (On the window's own thread.)
pub fn fill_monitor(h: isize) -> Option<Before> {
    use windows::Win32::UI::WindowsAndMessaging::*;
    let w = HWND(h as _);
    let m = monitor(h)?;
    let mut b = Before { at: Default::default(), placement: WINDOWPLACEMENT { length: size_of::<WINDOWPLACEMENT>() as u32, ..Default::default() }, maximized: maximized(h) };
    unsafe {
        GetWindowRect(w, &mut b.at).ok()?;
        GetWindowPlacement(w, &mut b.placement).ok()?;
        if b.maximized {
            // a maximised window is kept to the part of the screen that the taskbar leaves
            SetWindowLongPtrW(w, GWL_STYLE, GetWindowLongPtrW(w, GWL_STYLE) & !(WS_MAXIMIZE.0 as isize));
        }
        mark_full(w, true);
        SetWindowPos(w, None, m.left, m.top, m.right - m.left, m.bottom - m.top, SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_FRAMECHANGED).ok()?;
    }
    Some(b)
}

pub fn back_from_full(h: isize, b: &Before) {
    use windows::Win32::UI::WindowsAndMessaging::*;
    let w = HWND(h as _);
    unsafe {
        mark_full(w, false);
        if b.maximized {
            _ = SetWindowPlacement(w, &b.placement);
        } else {
            _ = SetWindowPos(w, None, b.at.left, b.at.top, b.at.right - b.at.left, b.at.bottom - b.at.top, SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_FRAMECHANGED);
        }
    }
}

/// The taskbar goes out of the way.
fn mark_full(w: HWND, on: bool) {
    use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
    use windows::Win32::UI::Shell::{ITaskbarList2, TaskbarList};
    unsafe {
        if let Ok(t) = CoCreateInstance::<_, ITaskbarList2>(&TaskbarList, None, CLSCTX_INPROC_SERVER) {
            _ = t.HrInit().and_then(|_| t.MarkFullscreenWindow(w, on));
        }
    }
}

pub fn factor(h: isize) -> f64 {
    let d = unsafe { windows::Win32::UI::HiDpi::GetDpiForWindow(HWND(h as _)) };
    if d == 0 { 1.0 } else { d as f64 / 96.0 }
}

/// What can be seen through the window's edge is what lies behind it, and nothing else. Under everything the app shows,
/// Windows keeps an old-fashioned drawing surface for the window. Nothing of ours is ever drawn there, but whatever gets
/// there once (from Windows, the web engine, a program that hooks into others) stays: a white frame around the window,
/// which even keeps its old size when the window grows. So it is wiped; black without opacity is "nothing" there.
pub fn wipe(h: isize) {
    use windows::Win32::Graphics::Gdi::{BLACKNESS, DCX_CACHE, GetDCEx, PatBlt, ReleaseDC};
    let (w, Some((_, _, wide, high))) = (HWND(h as _), place(h)) else { return };
    // SAFETY: a device context got and given back here; a window that is gone has none.
    unsafe {
        // (not cut out where the page lies: it is a window of its own over the whole of this one)
        let dc = GetDCEx(Some(w), None, DCX_CACHE);
        if !dc.is_invalid() {
            _ = PatBlt(dc, 0, 0, wide as i32, high as i32, BLACKNESS);
            ReleaseDC(Some(w), dc);
        }
    }
}

/// Wipes the window whenever it appears, changes its size, or comes to the front or leaves it. (On the window's own thread;
/// Tauri's own "focused" does not tell when the page has the keys.)
pub fn keep_wiped(h: isize) {
    use windows::Win32::Foundation::{LPARAM, LRESULT, WPARAM};
    use windows::Win32::UI::Shell::{DefSubclassProc, RemoveWindowSubclass, SetWindowSubclass};
    use windows::Win32::UI::WindowsAndMessaging::{WM_ACTIVATE, WM_NCDESTROY, WM_SHOWWINDOW, WM_SIZE};
    const ID: usize = 0x4c75;
    unsafe extern "system" fn proc(w: HWND, m: u32, a: WPARAM, b: LPARAM, _: usize, _: usize) -> LRESULT {
        // SAFETY: called by Windows for the window this was put on; it goes with the window.
        unsafe {
            if m == WM_NCDESTROY {
                _ = RemoveWindowSubclass(w, Some(proc), ID);
            }
            let r = DefSubclassProc(w, m, a, b);
            if matches!(m, WM_ACTIVATE | WM_SHOWWINDOW | WM_SIZE) {
                wipe(w.0 as isize);
            }
            r
        }
    }
    // SAFETY: a function that lives as long as the program.
    unsafe { _ = SetWindowSubclass(HWND(h as _), Some(proc), ID, 0) };
}

/// Where it is, and how big inside. None: it is gone.
pub fn place(h: isize) -> Option<(i32, i32, u32, u32)> {
    use windows::Win32::UI::WindowsAndMessaging::{GetClientRect, GetWindowRect};
    let (mut o, mut i) = (Default::default(), windows::Win32::Foundation::RECT::default());
    unsafe {
        GetWindowRect(HWND(h as _), &mut o).ok()?;
        GetClientRect(HWND(h as _), &mut i).ok()?;
    }
    Some((o.left, o.top, i.right.max(0) as u32, i.bottom.max(0) as u32))
}

/// The colours of the monitor a window is on. Without a profile, or with one that says sRGB, nothing has to be converted.
pub fn screen(hwnd: isize) -> lu_image::color::Screen {
    use windows::Win32::Graphics::Gdi::{CreateDCW, DeleteDC, GetMonitorInfoW, MONITOR_DEFAULTTOPRIMARY, MONITORINFOEXW, MonitorFromWindow};
    use windows::Win32::UI::ColorSystem::GetICMProfileW;
    use windows::core::{PCWSTR, PWSTR};
    // SAFETY: a structure that says its own size, a device context made and deleted here, a buffer with its length.
    let file = unsafe {
        let mut m = MONITORINFOEXW::default();
        m.monitorInfo.cbSize = size_of::<MONITORINFOEXW>() as u32;
        if !GetMonitorInfoW(MonitorFromWindow(HWND(hwnd as *mut _), MONITOR_DEFAULTTOPRIMARY), &raw mut m.monitorInfo).as_bool() {
            return lu_image::color::Screen::default();
        }
        let name = PCWSTR(m.szDevice.as_ptr());
        let dc = CreateDCW(name, name, None, None);
        let mut b = [0u16; 1024];
        let mut n = b.len() as u32;
        let ok = GetICMProfileW(dc, &mut n, Some(PWSTR(b.as_mut_ptr()))).as_bool();
        _ = DeleteDC(dc);
        ok.then(|| String::from_utf16_lossy(&b[..b.iter().position(|c| *c == 0).unwrap_or(0)]))
    };
    file.and_then(|f| std::fs::read(f).ok()).map(lu_image::color::Screen::from_icc).unwrap_or_default()
}
