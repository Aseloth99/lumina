//! Lumina in Windows: the "Open with" list, the clipboard, the printer, the desktop. Everything for this user only.
use std::path::Path;

use lu_core::kinds;
use lu_image::{Pixels, save};
use windows::Win32::Foundation::{HANDLE, HWND};
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::UI::Shell::*;
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
use windows::core::{HSTRING, PCWSTR, w};

use crate::lang::t;
use crate::reg::{self, Data};

const PROGID: &str = "Lumina.file";
const APP: &str = "Lumina.exe";

/// The keys below `Software`; a test has its own.
struct Keys(String);

impl Keys {
    fn real() -> Keys {
        Keys("Software".into())
    }

    fn at(&self, rel: &str) -> String {
        format!(r"{}\{rel}", self.0)
    }

    fn command(&self) -> String {
        self.at(&format!(r"Classes\{PROGID}\shell\open\command"))
    }
}

/// Files that Windows may open with Lumina when the user has not chosen anything else.
const TAKEN: &[&str] = &[
    "heic", "heif", "hif", "jpg", "jpeg", "png", "webp", "tif", "tiff", "mov", "mp4", "m4v", "livp", "avif", "gif", "dng", "webm", "mkv", "avi", "heics", "avifs", "jxl",
    "jp2", "jxr", "jfif", "m2ts", "mts", "3gp", "ogv", "wmv", "flv", "mpeg", "mpg",
];

/// Everything else Lumina opens is only offered (TypeScript and drawings belong to other programs; a .bmp of ours would put
/// "Lumina" into Explorer's "New" menu).
fn offered() -> impl Iterator<Item = &'static str> {
    [kinds::PHOTO, kinds::RAW, kinds::VECTOR, kinds::BUNDLE, kinds::FILM].into_iter().flatten().copied()
}

fn text(s: impl Into<String>) -> Data {
    Data::Text(s.into())
}

fn write(k: &Keys, exe: &str) {
    let command = format!("\"{exe}\" \"%1\"");
    let icon = format!("{exe},0");
    let class = k.at(&format!(r"Classes\{PROGID}"));
    for (key, name, v) in [
        (class.clone(), "", "Lumina"),
        (class.clone(), "FriendlyTypeName", "Lumina"),
        (format!(r"{class}\DefaultIcon"), "", &icon),
        (format!(r"{class}\Application"), "ApplicationName", "Lumina"),
        (format!(r"{class}\Application"), "ApplicationIcon", &icon),
        (format!(r"{class}\shell\open\command"), "", &command),
    ] {
        reg::set(&key, name, &text(v));
    }
    let app = k.at(&format!(r"Classes\Applications\{APP}"));
    for (key, name, v) in [
        (app.clone(), "FriendlyAppName", "Lumina"),
        (format!(r"{app}\DefaultIcon"), "", &icon),
        (format!(r"{app}\shell\open"), "", t("Lumina ile aç", "Open with Lumina")),
        (format!(r"{app}\shell\open\command"), "", &command),
    ] {
        reg::set(&key, name, &text(v));
    }
    let cap = k.at(r"Lumina\Capabilities");
    reg::set(&cap, "ApplicationName", &text("Lumina"));
    reg::set(&cap, "ApplicationIcon", &text(&icon));
    reg::set(&cap, "ApplicationDescription", &text(t("Fotoğraf ve video görüntüleyici", "Photo and video viewer")));
    for e in offered() {
        let ext = format!(".{e}");
        reg::set(&format!(r"{app}\SupportedTypes"), &ext, &text(""));
        reg::set(&format!(r"{cap}\FileAssociations"), &ext, &text(PROGID));
        let key = k.at(&format!(r"Classes\{ext}"));
        reg::set(&format!(r"{key}\OpenWithProgids"), PROGID, &text(""));
        reg::set(&format!(r"{key}\OpenWithList\{APP}"), "", &text(""));
        reg::set(&k.at(&format!(r"Microsoft\Windows\CurrentVersion\Explorer\FileExts\{ext}\OpenWithProgids")), PROGID, &Data::Other);
        let old = reg::text(&key, "").filter(|o| !o.is_empty());
        if TAKEN.contains(&e) {
            if old.as_deref() != Some(PROGID) {
                // what was there comes back when Lumina leaves
                if let Some(o) = &old
                    && reg::text(&k.at(r"Lumina\PrevDefault"), &ext).is_none()
                {
                    reg::set(&k.at(r"Lumina\PrevDefault"), &ext, &text(o));
                }
                reg::set(&key, "", &text(PROGID));
            }
        } else if old.as_deref() == Some(PROGID) {
            give_back(k, &ext);
        }
    }
    reg::set(&k.at("RegisteredApplications"), "Lumina", &text(k.at(r"Lumina\Capabilities")));
}

fn give_back(k: &Keys, ext: &str) {
    let key = k.at(&format!(r"Classes\{ext}"));
    if reg::text(&key, "").as_deref() != Some(PROGID) {
        return;
    }
    match reg::text(&k.at(r"Lumina\PrevDefault"), ext) {
        Some(o) if !o.is_empty() && o != PROGID => _ = reg::set(&key, "", &text(o)),
        _ => reg::delete(&key, ""),
    }
}

fn erase(k: &Keys) {
    for e in offered() {
        let ext = format!(".{e}");
        give_back(k, &ext);
        let key = k.at(&format!(r"Classes\{ext}"));
        reg::delete(&format!(r"{key}\OpenWithProgids"), PROGID);
        reg::delete_tree(&format!(r"{key}\OpenWithList\{APP}"));
        for sub in ["OpenWithList", "OpenWithProgids"] {
            reg::delete_empty(&format!(r"{key}\{sub}"));
        }
        reg::delete_empty(&key);
        reg::delete(&k.at(&format!(r"Microsoft\Windows\CurrentVersion\Explorer\FileExts\{ext}\OpenWithProgids")), PROGID);
    }
    reg::delete_tree(&k.at(&format!(r"Classes\{PROGID}")));
    reg::delete_tree(&k.at(&format!(r"Classes\Applications\{APP}")));
    reg::delete_tree(&k.at(r"Lumina\Capabilities"));
    reg::delete_tree(&k.at(r"Lumina\PrevDefault"));
    reg::delete(&k.at("RegisteredApplications"), "Lumina");
    // (the settings lie beside them and stay)
    reg::delete_empty(&k.at("Lumina"));
}

/// Explorer looks at the programs' icons and file types again (also needed after an update: the exe has another icon).
pub fn tell_explorer() {
    // SAFETY: plain call.
    unsafe { SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_FLUSH, None, None) };
}

fn me() -> String {
    std::env::current_exe().map(|p| p.display().to_string()).unwrap_or_default()
}

pub fn registered() -> bool {
    !crate::settings::no_registry() && reg::exists(&Keys::real().command())
}

/// Adds Lumina to "Open with", or takes it out; the user's choice is kept.
pub fn set_registered(s: &crate::settings::Settings, on: bool) -> bool {
    if crate::settings::no_registry() {
        return false;
    }
    let k = Keys::real();
    s.put("open_with_choice", &serde_json::json!(if on { "on" } else { "off" }));
    if on { write(&k, &me()) } else { erase(&k) }
    tell_explorer();
    registered() == on
}

/// At every start: in the list unless the user took it out, and with the exe where it is now. Nothing is written when all is
/// as it should be.
pub fn keep_registered(s: &crate::settings::Settings) {
    if cfg!(debug_assertions) || crate::settings::no_registry() || s.text("open_with_choice") == "off" {
        return;
    }
    let k = Keys::real();
    let right = format!("\"{}\" \"%1\"", me());
    // the types that are new in this version
    let known = reg::text(&k.at(r"Lumina\Capabilities\FileAssociations"), ".cr3").is_some();
    if reg::text(&k.command(), "").is_none_or(|c| !c.eq_ignore_ascii_case(&right)) || !known {
        write(&k, &me());
        tell_explorer();
    }
    // a line of its own in the menu of every file, from very old versions
    reg::delete_tree(&k.at(r"Classes\*\shell\LuminaViewer"));
}

/// The installed copy is being removed: only what leads into its folder goes.
pub fn leave(folder: &Path) {
    let k = Keys::real();
    let to = reg::text(&k.command(), "").unwrap_or_default();
    if crate::tektik::inside(&to, folder) {
        erase(&k);
        tell_explorer();
    }
}

// ------------------------------------------------------------------------------------------------ the clipboard

/// The picture as programs paste it: PNG for those that know it (transparency stays), a plain bitmap for the others.
pub fn copy_image(p: &Pixels) -> Result<(), String> {
    use windows::Win32::System::DataExchange::*;
    let png = save::small(p, save::Format::Png).map_err(|e| e.to_string())?;
    let flat = p.on([255; 3]);
    let head = BITMAPINFOHEADER { biSize: size_of::<BITMAPINFOHEADER>() as u32, biWidth: p.w as i32, biHeight: p.h as i32, biPlanes: 1, biBitCount: 32, biCompression: BI_RGB.0, biSizeImage: (p.w * p.h * 4), ..Default::default() };
    let mut dib = Vec::with_capacity(size_of::<BITMAPINFOHEADER>() + flat.rgba.len());
    // SAFETY: a plain structure read as bytes.
    dib.extend_from_slice(unsafe { std::slice::from_raw_parts((&raw const head).cast::<u8>(), size_of::<BITMAPINFOHEADER>()) });
    for row in flat.rgba.chunks_exact(flat.row()).rev() {
        dib.extend(row.as_chunks::<4>().0.iter().flat_map(|q| [q[2], q[1], q[0], 255]));
    }
    for _ in 0..12 {
        // SAFETY: the clipboard is closed again on every way out; the memory is taken over by it.
        unsafe {
            if OpenClipboard(None::<HWND>).is_err() {
                std::thread::sleep(std::time::Duration::from_millis(30));
                continue;
            }
            let put = (|| {
                EmptyClipboard()?;
                SetClipboardData(RegisterClipboardFormatW(w!("PNG")), Some(HANDLE(moved(&png)?.0)))?;
                SetClipboardData(8, Some(HANDLE(moved(&dib)?.0))).map(|_| ())
            })();
            _ = CloseClipboard();
            return put.map_err(|e: windows::core::Error| e.message());
        }
    }
    Err("busy".into())
}

/// SAFETY: the caller hands the memory over.
unsafe fn moved(b: &[u8]) -> windows::core::Result<windows::Win32::Foundation::HGLOBAL> {
    use windows::Win32::System::Memory::*;
    unsafe {
        let m = GlobalAlloc(GMEM_MOVEABLE, b.len())?;
        let to = GlobalLock(m).cast::<u8>();
        if to.is_null() {
            return Err(windows::core::Error::from_thread());
        }
        std::ptr::copy_nonoverlapping(b.as_ptr(), to, b.len());
        _ = GlobalUnlock(m);
        Ok(m)
    }
}

// ------------------------------------------------------------------------------------------------- the desktop

/// The desktop's background. The way Windows fits it (fill, centre ...) stays as the user has it.
pub fn wallpaper(p: &Pixels) -> Result<(), String> {
    use windows::Win32::UI::WindowsAndMessaging::{SPI_SETDESKWALLPAPER, SPIF_SENDCHANGE, SPIF_UPDATEINIFILE, SystemParametersInfoW};
    // (Windows shrinks bigger ones itself, badly)
    let p = if p.w.max(p.h) > 7680 {
        let (a, b) = p.fitting(7680, 7680);
        std::borrow::Cow::Owned(p.averaged(a, b).map_err(|e| e.to_string())?)
    } else {
        std::borrow::Cow::Borrowed(p)
    };
    let folder = crate::settings::data_dir().join("wallpaper");
    std::fs::create_dir_all(&folder).map_err(|e| e.to_string())?;
    let file = folder.join("arka-plan.jpg");
    let b = save::small(&p.on([255; 3]), save::Format::Jpeg).map_err(|e| e.to_string())?;
    lu_core::files::replace(&file, &b).map_err(|e| e.to_string())?;
    let mut name: Vec<u16> = file.display().to_string().encode_utf16().chain([0]).collect();
    // SAFETY: a zero-terminated path that outlives the call.
    unsafe { SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, Some(name.as_mut_ptr().cast()), SPIF_UPDATEINIFILE | SPIF_SENDCHANGE) }.map_err(|e| e.message())
}

// ------------------------------------------------------------------------------------------------- the printer

/// Windows' own print dialog, then the picture as big as the page allows. Ok(false): the user changed their mind.
pub fn print(p: &Pixels, name: &str, owner: isize) -> Result<bool, String> {
    let (p, name) = (p.on([255; 3]), name.to_string());
    std::thread::spawn(move || {
        // SAFETY: COM and the device context belong to this thread and are given back.
        unsafe {
            _ = windows::Win32::System::Com::CoInitializeEx(None, windows::Win32::System::Com::COINIT_APARTMENTTHREADED);
            let r = print_now(&p, &name, owner);
            windows::Win32::System::Com::CoUninitialize();
            r
        }
    })
    .join()
    .map_err(|_| "the printer gave up".to_string())?
}

/// Where a picture lies on a page: as big as fits, in the middle.
fn on_page(w: u32, h: u32, page: (i32, i32)) -> (i32, i32, i32, i32) {
    let k = (page.0 as f64 / w as f64).min(page.1 as f64 / h as f64);
    let (a, b) = ((w as f64 * k) as i32, (h as f64 * k) as i32);
    ((page.0 - a) / 2, (page.1 - b) / 2, a, b)
}

unsafe fn print_now(p: &Pixels, name: &str, owner: isize) -> Result<bool, String> {
    use windows::Win32::Storage::Xps::{DOCINFOW, EndDoc, EndPage, StartDocW, StartPage};
    use windows::Win32::Foundation::GlobalFree;
    use windows::Win32::System::Memory::{GlobalLock, GlobalUnlock};
    use windows::Win32::UI::Controls::Dialogs::*;
    let last = |what: &str| format!("{what}: {}", windows::core::Error::from_thread().message());
    unsafe {
        // the printer's usual settings, turned the way the picture lies
        let mut d = PRINTDLGW { lStructSize: size_of::<PRINTDLGW>() as u32, Flags: PD_RETURNDEFAULT, ..Default::default() };
        if PrintDlgW(&mut d).as_bool() && !d.hDevMode.is_invalid() {
            let m = GlobalLock(d.hDevMode).cast::<DEVMODEW>();
            if let Some(m) = m.as_mut() {
                m.dmFields |= DM_ORIENTATION;
                m.Anonymous1.Anonymous1.dmOrientation = if p.w > p.h { DMORIENT_LANDSCAPE } else { DMORIENT_PORTRAIT } as i16;
            }
            _ = GlobalUnlock(d.hDevMode);
        }
        d.hwndOwner = HWND(owner as *mut _);
        d.Flags = PD_RETURNDC | PD_NOSELECTION | PD_NOPAGENUMS | PD_USEDEVMODECOPIESANDCOLLATE;
        d.nCopies = 1;
        let ok = PrintDlgW(&mut d).as_bool();
        for h in [d.hDevMode, d.hDevNames] {
            if !h.is_invalid() {
                _ = GlobalFree(Some(h));
            }
        }
        if !ok {
            let why = CommDlgExtendedError();
            return if why.0 == 0 { Ok(false) } else { Err(format!("print dialog {:#x}", why.0)) };
        }
        let dc = d.hDC;
        let title = HSTRING::from(name);
        let r = (|| {
            if StartDocW(dc, &DOCINFOW { cbSize: size_of::<DOCINFOW>() as i32, lpszDocName: PCWSTR(title.as_ptr()), ..Default::default() }) <= 0 {
                return Err(last("StartDoc"));
            }
            if StartPage(dc) <= 0 {
                return Err(last("StartPage"));
            }
            let page = (GetDeviceCaps(Some(dc), HORZRES), GetDeviceCaps(Some(dc), VERTRES));
            let (x, y, w, h) = on_page(p.w, p.h, page);
            // more dots than the printer has only take time
            let p = if p.w > w.max(1) as u32 * 2 { p.averaged(w.max(1) as u32, h.max(1) as u32).map_err(|e| e.to_string())? } else { p.clone() };
            let mut bgr = p.rgba;
            bgr.as_chunks_mut::<4>().0.iter_mut().for_each(|q| q.swap(0, 2));
            let info = BITMAPINFO { bmiHeader: BITMAPINFOHEADER { biSize: size_of::<BITMAPINFOHEADER>() as u32, biWidth: p.w as i32, biHeight: -(p.h as i32), biPlanes: 1, biBitCount: 32, biCompression: BI_RGB.0, ..Default::default() }, ..Default::default() };
            SetStretchBltMode(dc, HALFTONE);
            if StretchDIBits(dc, x, y, w, h, 0, 0, p.w as i32, p.h as i32, Some(bgr.as_ptr().cast()), &info, DIB_RGB_COLORS, SRCCOPY) == 0 {
                return Err(last("StretchDIBits"));
            }
            if EndPage(dc) <= 0 || EndDoc(dc) <= 0 {
                return Err(last("EndDoc"));
            }
            Ok(true)
        })();
        _ = DeleteDC(dc);
        r
    }
}

// ------------------------------------------------------------------------------------------------- other programs

/// Windows' "Open with ..." for a file.
pub fn open_with(path: &Path, owner: isize) -> Result<(), String> {
    let p = HSTRING::from(path.as_os_str());
    let owner = Some(HWND(owner as *mut _));
    // SAFETY: zero-terminated strings that outlive the calls.
    unsafe {
        let i = OPENASINFO { pcszFile: PCWSTR(p.as_ptr()), pcszClass: PCWSTR::null(), oaifInFlags: OAIF_EXEC | OAIF_ALLOW_REGISTRATION };
        if SHOpenWithDialog(owner, &i).is_ok() {
            return Ok(());
        }
        let r = ShellExecuteW(owner, w!("openas"), &p, None, None, SW_SHOWNORMAL);
        if r.0 as isize > 32 { Ok(()) } else { Err("open_with_failed".into()) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// All of it below a key of the test's own.
    #[test]
    fn open_with_comes_and_goes_without_a_trace() {
        let k = Keys(format!(r"Software\LuminaTest{}", std::process::id()));
        reg::set(&k.at(r"Classes\.jpg"), "", &text("Other.jpg"));
        reg::set(&k.at(r"Lumina\LuminaViewer"), "theme", &text("dark"));
        write(&k, r"C:\x\Lumina.exe");
        assert_eq!(reg::text(&k.command(), "").as_deref(), Some(r#""C:\x\Lumina.exe" "%1""#));
        assert_eq!(reg::text(&k.at(r"Classes\.jpg"), "").as_deref(), Some(PROGID));
        assert_eq!(reg::text(&k.at(r"Classes\.ts"), ""), None, "TypeScript keeps its program");
        assert_eq!(reg::text(&k.at(r"Classes\.bmp"), ""), None);
        assert!(reg::text(&k.at(r"Lumina\Capabilities\FileAssociations"), ".cr3").is_some());
        // twice changes nothing
        write(&k, r"C:\x\Lumina.exe");
        assert_eq!(reg::text(&k.at(r"Lumina\PrevDefault"), ".jpg").as_deref(), Some("Other.jpg"));
        erase(&k);
        assert_eq!(reg::text(&k.at(r"Classes\.jpg"), "").as_deref(), Some("Other.jpg"));
        assert!(!reg::exists(&k.command()) && !reg::exists(&k.at(r"Classes\.heic")));
        assert_eq!(reg::text(&k.at(r"Lumina\LuminaViewer"), "theme").as_deref(), Some("dark"), "the settings stay");
        reg::delete_tree(&k.0);
    }

    #[test]
    fn a_picture_fills_its_page() {
        assert_eq!(on_page(200, 100, (1000, 1000)), (0, 250, 1000, 500));
        assert_eq!(on_page(100, 200, (1000, 1000)), (250, 0, 500, 1000));
    }

    #[test]
    fn every_taken_type_is_one_lumina_opens() {
        assert!(TAKEN.iter().all(|e| kinds::of_ext(e).is_some()));
    }
}
