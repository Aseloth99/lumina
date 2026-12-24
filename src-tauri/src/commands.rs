//! What a window's page can ask for. Every command belongs to the window it comes from.
//!
//! Commands that move the picture run on the main thread, one after another as they were sent; those that wait for a file, a
//! dialog or a program run on a thread of their own.
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::Ordering::SeqCst;

use lu_canvas::Cmd;
use lu_canvas::fx::Tone;
use lu_canvas::stage::Pane;
use lu_core::list::Item;
use lu_core::view::Mode;
use lu_core::{files, names, paths};
use lu_image::adjust::Adjust;
use lu_image::markup::Mark;
use lu_image::save;
use serde::Deserialize;
use serde_json::{Value, json};
use tauri::{AppHandle, State, Webview};

use crate::appstate::AppState;
use crate::edit::{self, What};
use crate::fileops::{self, Undo};
use crate::lang::t;
use crate::viewer::{self, Space, Viewer};
use crate::{dialogs, info, lock, ocr, shell, system, update};

pub type S<'a> = State<'a, Arc<AppState>>;
type Done<T = ()> = Result<T, String>;

fn me(s: &AppState, w: &Webview) -> Done<Arc<Viewer>> {
    s.viewer(w.label()).ok_or_else(|| "no window".into())
}

fn owner(v: &Viewer) -> isize {
    v.hwnd
}

fn current(v: &Viewer) -> Done<Item> {
    v.current().ok_or_else(|| "nothing_open".into())
}

// -------------------------------------------------------------------------------------------------- the page

/// The page is there: everything it needs to draw itself.
#[tauri::command]
pub fn boot(s: S, w: Webview) -> Done<Value> {
    let v = me(&s, &w)?;
    v.page_ready();
    s.worked.store(true, SeqCst);
    Ok(json!({
        "n": v.n, "version": env!("CARGO_PKG_VERSION"), "settings": s.settings.all(), "state": v.describe(), "list": v.list_json(), "update": update::update_status(&s), "turkish": crate::lang::turkish(),
        "calm": s.calm.load(SeqCst), "dark": crate::look::system_dark(), "factor": v.factor(), "dev": cfg!(debug_assertions),
    }))
}

#[tauri::command]
pub fn list(s: S, w: Webview) -> Done<Value> {
    Ok(me(&s, &w)?.list_json())
}

#[tauri::command]
pub fn set_setting(s: S, key: String, value: Value) -> bool {
    s.set(&key, &value)
}

#[tauri::command]
pub fn reset_settings(s: S) {
    s.reset();
}

#[tauri::command]
pub fn recent(s: S) -> Vec<String> {
    // a drive in the network is not asked: that can take many seconds
    s.settings.recent().into_iter().filter(|p| paths::is_remote(Path::new(p)) || Path::new(p).exists()).collect()
}

#[tauri::command]
pub fn clear_recent(s: S) {
    s.settings.put("recent_paths", &json!([]));
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Layout {
    space: Space,
    #[serde(default)]
    glide: bool,
    #[serde(default)]
    panes: Vec<Pane>,
    tone: Option<Tone>,
    #[serde(default)]
    away: bool,
}

/// Where the page wants the picture and its glass; in its own pixels.
#[tauri::command]
pub fn layout(s: S, w: Webview, layout: Layout) -> Done {
    let v = me(&s, &w)?;
    let changed = {
        let mut sp = lock(&v.space);
        let c = *sp != layout.space;
        *sp = layout.space;
        c
    };
    if changed {
        v.lay_out(layout.glide);
        // the next window begins with it
        if layout.space.edge > 0.0 {
            s.settings.put("stage_space", &json!(json!(layout.space).to_string()));
        }
    }
    let k = v.factor();
    let panes = layout
        .panes
        .into_iter()
        .map(|mut p| {
            (p.at.x, p.at.y, p.at.w, p.at.h) = (p.at.x * k, p.at.y * k, p.at.w * k, p.at.h * k);
            p.radius *= k as f32;
            p
        })
        .collect::<Vec<_>>();
    if let Some(tone) = layout.tone {
        v.stage.send(Cmd::Glass { tone, panes, away: layout.away });
    } else if !panes.is_empty() {
        return Err("glass without a tone".into());
    } else {
        v.stage.send(Cmd::Glass { tone: Tone { blur: 1.0, saturation: 1.0, keep: 0.0, add: [0.0; 3] }, panes, away: layout.away });
    }
    Ok(())
}

/// Zoom, place and turn of the picture. `x`, `y`: where the pointer is, in the page's pixels.
#[tauri::command]
pub fn view(s: S, w: Webview, what: String, value: Option<f64>, x: Option<f64>, y: Option<f64>) -> Done {
    let v = me(&s, &w)?;
    let k = v.factor();
    let at = x.zip(y).map(|(x, y)| (x * k, y * k));
    let n = value.unwrap_or(0.0);
    v.stage.send(match what.as_str() {
        "zoom" => Cmd::Zoom { factor: n, at },
        "scale" => Cmd::ZoomTo { scale: n, at },
        "pan" => at.map(|(x, y)| Cmd::Pan(x, y)).ok_or("where to")?,
        "throw" => at.map(|(x, y)| Cmd::Throw(x, y)).ok_or("where to")?,
        "stop" => Cmd::Stop,
        "drift" => Cmd::Drift(n.clamp(0.0, 120.0), x.unwrap_or(0.0) as u32),
        "fit" => {
            s.set("view_fill", &json!(false));
            Cmd::Mode(Mode::Fit)
        }
        "fill" => {
            s.set("view_fill", &json!(true));
            Cmd::Mode(Mode::Fill)
        }
        "actual" => Cmd::ZoomTo { scale: 1.0, at },
        "turn" => {
            v.turn_film(n as i32);
            Cmd::Turn(n as i32)
        }
        _ => return Err("unknown".into()),
    });
    Ok(())
}

#[tauri::command]
pub fn go(s: S, w: Webview, by: i32, round: bool, fast: bool) -> Done<bool> {
    Ok(me(&s, &w)?.go(by, round, fast))
}

#[tauri::command]
pub fn go_index(s: S, w: Webview, index: usize) -> Done<bool> {
    Ok(me(&s, &w)?.go_index(index))
}

/// An arrow key: within a film, or to the next file.
#[tauri::command]
pub fn arrow(s: S, w: Webview, forward: bool, held: bool) -> Done<bool> {
    let v = me(&s, &w)?;
    Ok(v.arrow(forward, held) || v.go(if forward { 1 } else { -1 }, false, held))
}

#[tauri::command]
pub fn film(s: S, w: Webview, what: String, value: Option<Value>) -> Done<bool> {
    let v = me(&s, &w)?;
    let value = value.unwrap_or(Value::Null);
    if v.film_do(&what, &value) {
        return Ok(true);
    }
    // the film of a photo is opened only when it is wanted
    if matches!(what.as_str(), "toggle" | "play" | "restart") {
        return Ok(v.play_live(v.wanted()));
    }
    Ok(false)
}

/// A subtitle file for the film that is shown.
#[tauri::command(async)]
pub fn add_subtitle(s: S, w: Webview) -> Done<bool> {
    let v = me(&s, &w)?;
    let filters = [(t("Altyazılar", "Subtitles"), "*.srt;*.ass;*.ssa;*.vtt;*.sub;*.idx;*.sup"), (t("Tüm dosyalar", "All files"), "*.*")];
    let Some(f) = dialogs::open(t("Altyazı Dosyası Aç", "Open Subtitle File"), &filters, owner(&v), false) else { return Ok(false) };
    if v.film_do("add_sub", &json!(f.display().to_string())) { Ok(true) } else { Err("subtitle_failed".into()) }
}

#[tauri::command(async)]
pub fn film_devices(s: S, w: Webview) -> Done<Value> {
    Ok(me(&s, &w)?.audio_devices())
}

#[tauri::command(async)]
pub fn page(s: S, w: Webview, to: u32) -> Done {
    me(&s, &w)?.turn_page(to);
    Ok(())
}

// ----------------------------------------------------------------------------------------------- the window

#[tauri::command]
pub fn window(s: S, w: Webview, what: String) -> Done {
    let v = me(&s, &w)?;
    let win = &v.window;
    let e = |e: tauri::Error| e.to_string();
    match what.as_str() {
        "minimize" => win.minimize().map_err(e)?,
        "maximize" => if system::maximized(v.hwnd) { win.unmaximize() } else { win.maximize() }.map_err(e)?,
        "full" | "window" => v.fill_screen(what == "full" && !v.whole.load(SeqCst)),
        "drag" => win.start_dragging().map_err(e)?,
        "close" => _ = win.close(),
        "close_now" => v.close(),
        "hide" => viewer::hide_windows(&s.app),
        "new" => viewer::spawn(&s, vec![]),
        "quit" => viewer::quit_all(&s),
        dir => {
            use tauri_runtime::ResizeDirection::*;
            let d = match dir {
                "n" => North,
                "s" => South,
                "e" => East,
                "w" => West,
                "ne" => NorthEast,
                "nw" => NorthWest,
                "se" => SouthEast,
                "sw" => SouthWest,
                _ => return Err("unknown".into()),
            };
            win.start_resize_dragging(d).map_err(e)?;
        }
    }
    v.bump();
    Ok(())
}

/// Every window closes; one with unsaved work asks first and stays.

// ---------------------------------------------------------------------------------------------------- opening

#[tauri::command(async)]
pub fn open(s: S, w: Webview, paths: Vec<String>, new_window: bool) -> Done {
    let p: Vec<PathBuf> = paths.into_iter().map(PathBuf::from).collect();
    if let Some(first) = p.first().filter(|f| !f.exists()) {
        let mut l = s.settings.recent();
        l.retain(|r| !paths::same(Path::new(r), first));
        s.settings.put("recent_paths", &json!(l));
        return Err("gone".into());
    }
    if new_window { viewer::spawn(&s, p) } else { me(&s, &w)?.open(p, true) }
    Ok(())
}

fn patterns() -> String {
    use lu_core::kinds::*;
    [PHOTO, RAW, VECTOR, BUNDLE, FILM].into_iter().flatten().map(|e| format!("*.{e}")).collect::<Vec<_>>().join(";")
}

#[tauri::command(async)]
pub fn open_dialog(s: S, w: Webview, folder: bool) -> Done<bool> {
    let v = me(&s, &w)?;
    let all = patterns();
    let l = if folder {
        dialogs::open(t("Klasör Aç", "Open Folder"), &[], owner(&v), true).into_iter().collect()
    } else {
        dialogs::open_many(t("Dosya Aç", "Open File"), &[(t("Fotoğraflar ve videolar", "Photos and videos"), &all), (t("Tüm dosyalar", "All files"), "*.*")], owner(&v), false)
    };
    if l.is_empty() {
        return Ok(false);
    }
    v.open(l, true);
    Ok(true)
}

#[tauri::command(async)]
pub fn open_stars(s: S, w: Webview) -> Done {
    me(&s, &w)?.open_stars();
    Ok(())
}

#[tauri::command]
pub fn close_file(s: S, w: Webview) -> Done {
    me(&s, &w)?.close_file();
    Ok(())
}

// ------------------------------------------------------------------------------------------------------ files

/// The files meant: those of the gallery's selection, or the one that is shown.
fn meant(v: &Viewer, given: Option<Vec<String>>) -> Done<Vec<Item>> {
    let Some(l) = given else { return Ok(vec![current(v)?]) };
    let s = lock(&v.session);
    let found: Vec<Item> = l.iter().filter_map(|p| s.all.iter().find(|i| paths::same(&i.path, Path::new(p))).cloned().or_else(|| lu_core::list::single(Path::new(p)).ok())).collect();
    if found.is_empty() { Err("gone".into()) } else { Ok(found) }
}

/// The player and the previews let go of their files.
fn let_go(s: &AppState, items: &[Item]) {
    for v in s.all_viewers() {
        v.peep.close();
        let mine = lock(&v.reel).now.as_ref().map(|f| f.path.clone());
        if mine.is_some_and(|p| items.iter().any(|i| i.path == p || i.live.as_ref() == Some(&p))) {
            v.stop_film();
        }
    }
}

/// A file that was open a moment ago is free only a little later.
fn again<T>(mut f: impl FnMut() -> Result<T, String>) -> Result<T, String> {
    for n in 0.. {
        match f() {
            Err(e) if e == "in_use" && n < 10 => std::thread::sleep(std::time::Duration::from_millis(100)),
            r => return r,
        }
    }
    unreachable!()
}

/// Into the recycle bin, at once; Ctrl+Z brings it back. A drive without a bin says so and nothing happens.
#[tauri::command(async)]
pub fn trash(s: S, w: Webview, paths: Option<Vec<String>>) -> Done<Value> {
    let v = me(&s, &w)?;
    let items = meant(&v, paths)?;
    if let Some(i) = items.iter().find(|i| !fileops::has_bin(&i.path)) {
        return Err(if i.path.exists() { "no_bin" } else { "gone" }.into());
    }
    let_go(&s, &items);
    v.take_out(&items);
    let files: Vec<PathBuf> = items.iter().flat_map(fileops::family).collect();
    let done = again(|| fileops::bin(files.clone()));
    v.rescan(false);
    let done = done?;
    let gone: Vec<PathBuf> = done.iter().map(|d| d.0.clone()).collect();
    let stars = lock(&s.favorites).removed(&gone);
    fileops::remember(&s, Undo::Trash { files: done, stars });
    v.bump();
    Ok(json!({ "count": items.len(), "name": items[0].name() }))
}

/// For good. The page has asked.
#[tauri::command(async)]
pub fn erase(s: S, w: Webview, paths: Option<Vec<String>>) -> Done<Value> {
    let v = me(&s, &w)?;
    let items = meant(&v, paths)?;
    let_go(&s, &items);
    v.take_out(&items);
    let files: Vec<PathBuf> = items.iter().flat_map(fileops::family).collect();
    let failed = fileops::erase(&files);
    let gone: Vec<PathBuf> = files.into_iter().filter(|f| !failed.iter().any(|x| x.0 == *f)).collect();
    lock(&s.favorites).removed(&gone);
    v.rescan(false);
    if let Some((_, why)) = failed.first() {
        return Err(why.clone());
    }
    Ok(json!({ "count": items.len(), "name": items[0].name() }))
}

#[tauri::command(async)]
pub fn undo(s: S, w: Webview) -> Done<String> {
    let v = me(&s, &w)?;
    let back = fileops::undo(&s)?;
    v.found_again(&back);
    Ok(paths::name(&back))
}

#[tauri::command(async)]
pub fn rename(s: S, w: Webview, path: Option<String>, name: String) -> Done<String> {
    let v = me(&s, &w)?;
    let i = meant(&v, path.map(|p| vec![p]))?.remove(0);
    let_go(&s, std::slice::from_ref(&i));
    let pairs = again(|| fileops::rename(&i, &name))?;
    let Some(to) = pairs.first().map(|p| p.1.clone()) else { return Ok(i.name()) };
    lock(&s.favorites).moved(&pairs);
    fileops::remember(&s, Undo::Rename(pairs));
    v.now_named(&i.path, &to);
    Ok(paths::name(&to))
}

fn pick_folder(v: &Viewer, title: &str) -> Option<PathBuf> {
    dialogs::open(title, &[], owner(v), true)
}

#[tauri::command(async)]
pub fn move_to(s: S, w: Webview, paths: Option<Vec<String>>, folder: Option<String>) -> Done<Option<Value>> {
    let v = me(&s, &w)?;
    let items = meant(&v, paths)?;
    let Some(to) = folder.map(PathBuf::from).or_else(|| pick_folder(&v, t("Klasöre Taşı", "Move to Folder"))) else { return Ok(None) };
    let_go(&s, &items);
    let (mut pairs, mut failed) = (vec![], None);
    for i in &items {
        match again(|| fileops::move_to(i, &to)) {
            Ok(p) => pairs.extend(p),
            Err(e) => {
                failed = Some(e);
                break;
            }
        }
    }
    if !pairs.is_empty() {
        let gone: Vec<Item> = items.iter().filter(|i| pairs.iter().any(|p| p.0 == i.path)).cloned().collect();
        v.take_out(&gone);
        lock(&s.favorites).moved(&pairs);
        fileops::remember(&s, Undo::Move(pairs.clone()));
    }
    v.rescan(false);
    match failed {
        Some(e) => Err(e),
        None => Ok(Some(json!({ "count": items.len(), "name": items[0].name(), "folder": paths::name(&to), "moved": !pairs.is_empty() }))),
    }
}

#[tauri::command(async)]
pub fn copy_to(s: S, w: Webview, paths: Option<Vec<String>>, folder: Option<String>) -> Done<Option<Value>> {
    let v = me(&s, &w)?;
    let items = meant(&v, paths)?;
    let Some(to) = folder.map(PathBuf::from).or_else(|| pick_folder(&v, t("Klasöre Kopyala", "Copy to Folder"))) else { return Ok(None) };
    let mut first = None;
    for i in &items {
        let c = fileops::copy_to(i, &to)?;
        first = first.or(c.into_iter().next());
    }
    v.rescan(false);
    Ok(Some(json!({ "count": items.len(), "name": items[0].name(), "folder": paths::name(&to), "path": first })))
}

/// Another name, place or format. The same format stays byte for byte the same, unless the user has turned the picture.
#[tauri::command(async)]
pub fn save_as(s: S, w: Webview) -> Done<Option<String>> {
    let v = me(&s, &w)?;
    let i = current(&v)?;
    let own = paths::name(&i.path);
    let ext = lu_core::kinds::ext(&i.path);
    let folder = i.path.parent().filter(|p| files::writable(p)).map(Path::to_path_buf).or_else(|| Some(PathBuf::from(s.settings.text("save_as_dir"))).filter(|p| p.is_dir())).unwrap_or_else(edit::pictures);
    let own_filter = format!("*.{ext}");
    let mut filters: Vec<(&str, &str)> = vec![(t("Aynı biçim", "Same format"), &own_filter)];
    if !i.kind.is_film() {
        filters.extend([("JPEG", "*.jpg"), ("PNG", "*.png"), ("WebP", "*.webp"), ("AVIF", "*.avif"), ("JPEG XL", "*.jxl"), ("TIFF", "*.tif"), ("BMP", "*.bmp")]);
    }
    let Some(to) = dialogs::save(t("Farklı Kaydet", "Save As"), &own, &filters, &folder, owner(&v)) else { return Ok(None) };
    if paths::same(&to, &i.path) {
        return Err("same_file".into());
    }
    let turns = lock(&v.session).now.as_ref().and_then(|n| n.view).map_or(0, |x| x.turned);
    let new = lu_core::kinds::ext(&to);
    if new == ext && (turns == 0 || i.kind.is_film()) {
        files::patiently(|| std::fs::copy(&i.path, &to)).map_err(|e| fileops::word(&e))?;
    } else {
        let f = save::Format::of_ext(&new).ok_or("format_unknown")?;
        let b = lu_image::decode::read(&i.path).map_err(|e| e.to_string())?;
        let src = save::open(&i.path, &b).map_err(|e| e.to_string())?;
        let out = save::edited(&src, &Adjust { rotation: turns, ..Default::default() }, f).map_err(|e| e.to_string())?;
        files::replace(&to, &out).map_err(|e| fileops::word(&e))?;
    }
    if let Some(p) = to.parent() {
        s.settings.put("save_as_dir", &json!(p.display().to_string()));
    }
    v.rescan(false);
    Ok(Some(to.display().to_string()))
}

#[tauri::command(async)]
pub fn star(s: S, w: Webview, paths: Option<Vec<String>>, on: Option<bool>) -> Done<bool> {
    let v = me(&s, &w)?;
    let l: Vec<PathBuf> = meant(&v, paths)?.into_iter().map(|i| i.path).collect();
    let on = on.unwrap_or_else(|| {
        let have = lock(&s.favorites).among(l.iter().map(PathBuf::as_path));
        have.len() < l.len()
    });
    if !lock(&s.favorites).set(&l, on, crate::updater::now_secs() as i64) {
        return Err("stars_not_written".into());
    }
    for v in s.all_viewers() {
        v.starred();
    }
    Ok(on)
}

// ------------------------------------------------------------------------------------------ copying, elsewhere

#[tauri::command(async)]
pub fn copy(s: S, w: Webview, what: String, paths: Option<Vec<String>>, text: Option<String>) -> Done {
    let v = me(&s, &w)?;
    let io = |e: std::io::Error| e.to_string();
    match what.as_str() {
        "text" => system::copy_text(&text.unwrap_or_default()).map_err(io),
        "files" => system::copy_files(&meant(&v, paths)?.into_iter().map(|i| i.path).collect::<Vec<_>>()).map_err(io),
        "name" => system::copy_text(&current(&v)?.name()).map_err(io),
        "path" => system::copy_text(&paths::display(&current(&v)?.path).display().to_string()).map_err(io),
        "image" => {
            if current(&v)?.kind.is_film() {
                let f = std::env::temp_dir().join(format!("lumina-frame-{}.png", std::process::id()));
                v.film_frame(&f)?;
                let r = lu_image::decode::read(&f).and_then(|b| lu_image::decode::full(&f, &b, &Default::default())).map_err(|e| e.to_string());
                _ = std::fs::remove_file(&f);
                return shell::copy_image(&r?.pixels);
            }
            shell::copy_image(&v.as_seen()?.1)
        }
        _ => Err("unknown".into()),
    }
}

/// Drags the files out of the window (on the window's own thread, while the button is down).
#[tauri::command]
pub fn drag_out(s: S, w: Webview, paths: Option<Vec<String>>) -> Done<bool> {
    let v = me(&s, &w)?;
    let l: Vec<PathBuf> = meant(&v, paths)?.into_iter().map(|i| i.path).collect();
    Ok(system::drag_files(windows::Win32::Foundation::HWND(v.hwnd as _), &l))
}

#[tauri::command(async)]
pub fn outside(s: S, w: Webview, what: String, path: Option<String>) -> Done<Option<bool>> {
    let v = me(&s, &w)?;
    let it = || path.clone().map(PathBuf::from).or_else(|| v.current().map(|i| i.path)).ok_or("nothing_open".to_string());
    match what.as_str() {
        "explorer" => system::select(&it()?),
        "open_with" => shell::open_with(&it()?, owner(&v))?,
        "program" => system::open(&it()?).map_err(|e| e.to_string())?,
        "default_apps" => system::open(Path::new("ms-settings:defaultapps")).map_err(|e| e.to_string())?,
        "wallpaper" => shell::wallpaper(&v.as_seen()?.1)?,
        "print" => {
            let (i, p) = v.as_seen()?;
            return shell::print(&p, &i.name(), owner(&v)).map(Some);
        }
        _ => return Err("unknown".into()),
    }
    Ok(None)
}

/// Only the places Lumina itself links to.
#[tauri::command(async)]
pub fn link(url: String) -> Done {
    const GOOD: [&str; 3] = ["https://macik.com.tr/", "https://www.google.com/maps?q=", "https://github.com/Aseloth99/"];
    if !(url == "https://macik.com.tr" || GOOD.iter().any(|g| url.starts_with(g))) || url.contains(['"', ' ', '\\']) {
        return Err("not allowed".into());
    }
    system::open(Path::new(&url)).map_err(|e| e.to_string())
}

#[tauri::command(async)]
pub fn open_with_list(s: S, on: Option<bool>) -> bool {
    match on {
        Some(on) => {
            shell::set_registered(&s.settings, on);
            shell::registered()
        }
        None => shell::registered(),
    }
}

#[tauri::command(async)]
pub fn details(s: S, w: Webview) -> Done<Value> {
    let v = me(&s, &w)?;
    let i = current(&v)?;
    let mut d = info::of(&i);
    if i.kind.is_film() {
        d["player"] = v.film_details();
    }
    Ok(d)
}

// ------------------------------------------------------------------------------------------------ working on it

fn what_of(s: &str) -> What {
    if s == "marks" { What::Marks } else { What::Light }
}

#[tauri::command(async)]
pub fn work_on(s: S, w: Webview, what: String) -> Done {
    me(&s, &w)?.work_on(what_of(&what))
}

#[tauri::command]
pub fn adjust(s: S, w: Webview, adjust: Adjust, framing: bool, before: bool) -> Done {
    me(&s, &w)?.adjust(adjust, framing, before);
    Ok(())
}

#[tauri::command(async)]
pub fn auto(s: S, w: Webview) -> Done<Adjust> {
    me(&s, &w)?.auto().ok_or_else(|| "not_ready".into())
}

#[tauri::command]
pub fn marks(s: S, w: Webview, count: u64, under: Vec<Mark>) -> Done {
    me(&s, &w)?.marks(count, under);
    Ok(())
}

#[tauri::command(async)]
pub fn save_work(s: S, w: Webview, over: bool, marks: Vec<Mark>) -> Done<String> {
    me(&s, &w)?.save_work(over, marks).map(|p| p.display().to_string())
}

#[tauri::command]
pub fn work_over(s: S, w: Webview) -> Done {
    me(&s, &w)?.work_over();
    Ok(())
}

#[tauri::command(async)]
pub fn copy_marked(s: S, w: Webview, marks: Vec<Mark>) -> Done {
    shell::copy_image(&edit::marked(&*me(&s, &w)?, &marks)?)
}

#[tauri::command(async)]
pub fn save_turns(s: S, w: Webview) -> Done {
    me(&s, &w)?.save_turns().map(|_| ())
}

/// The frame of the film that is shown, as a PNG beside it.
#[tauri::command(async)]
pub fn save_frame(s: S, w: Webview) -> Done<String> {
    let v = me(&s, &w)?;
    let i = current(&v)?;
    let at = v.film_time().ok_or("no_film")?.max(0.0);
    let ms = (at * 1000.0).round() as u64;
    let (h, m, sec, ms) = (ms / 3_600_000, ms / 60_000 % 60, ms / 1000 % 60, ms % 1000);
    let time = if h > 0 { format!("{h}-{m:02}-{sec:02}-{ms:03}") } else { format!("{m:02}-{sec:02}-{ms:03}") };
    let folder = i.path.parent().filter(|p| files::writable(p)).map(Path::to_path_buf).unwrap_or_else(edit::pictures);
    let to = names::free(&folder.join(format!("{}_{time}.png", paths::stem(&i.path))));
    v.film_frame(&to)?;
    v.rescan(false);
    Ok(to.display().to_string())
}

// ------------------------------------------------------------------------------------------------------ export

fn source(v: &Viewer, i: &Item) -> Done<Arc<save::Source>> {
    let mut c = lock(&v.export);
    if let Some((p, m, s)) = &*c
        && (p, *m) == (&i.path, i.modified)
    {
        return Ok(s.clone());
    }
    *c = None;
    let b = lu_image::decode::read(&i.path).map_err(|e| e.to_string())?;
    let s = Arc::new(save::open(&i.path, &b).map_err(|e| e.to_string())?);
    // a very big one would only fill the memory while the window waits
    if s.pixels.count() <= 60_000_000 {
        *c = Some((i.path.clone(), i.modified, s.clone()));
    }
    Ok(s)
}

fn seen_as(v: &Viewer, i: &Item) -> Adjust {
    let turns = lock(&v.session).now.as_ref().filter(|n| n.item.path == i.path).and_then(|n| n.view).map_or(0, |x| x.turned);
    let open = lock(&v.desk).adjust_of(&i.path);
    open.unwrap_or(Adjust { rotation: turns, ..Default::default() })
}

/// How big the file would be: it is really made, only not written.
#[tauri::command(async)]
pub fn export_try(s: S, w: Webview, options: save::Export) -> Done<Option<Value>> {
    let v = me(&s, &w)?;
    let mine = v.tries.fetch_add(1, SeqCst) + 1;
    let i = current(&v)?;
    let src = source(&v, &i)?;
    let old = || v.tries.load(SeqCst) != mine;
    if old() {
        return Ok(None);
    }
    match save::export(&src, &seen_as(&v, &i), &options, &old) {
        Ok(e) => Ok(Some(json!({ "bytes": e.file.len(), "w": e.w, "h": e.h, "quality": e.quality, "from": [src.pixels.w, src.pixels.h] }))),
        Err(lu_image::Error::Stopped) => Ok(None),
        Err(e) => Err(e.code().into()),
    }
}

#[tauri::command]
pub fn export_end(s: S, w: Webview) -> Done {
    let v = me(&s, &w)?;
    let mine = v.tries.fetch_add(1, SeqCst) + 1;
    // not here: an attempt that still opens the picture holds it, and the window would wait
    std::thread::spawn(move || {
        let mut c = lock(&v.export);
        if v.tries.load(SeqCst) == mine {
            *c = None;
        }
    });
    Ok(())
}

/// Exports the picture that is shown to a place the user picks, or several into a folder. None: the user changed their mind.
#[tauri::command(async)]
pub fn export(s: S, w: Webview, options: save::Export, paths: Option<Vec<String>>) -> Done<Option<Value>> {
    let v = me(&s, &w)?;
    v.tries.fetch_add(1, SeqCst);
    let items: Vec<Item> = meant(&v, paths)?.into_iter().filter(|i| !i.kind.is_film()).collect();
    let first = items.first().ok_or("nothing_open")?.clone();
    let kept = Some(PathBuf::from(s.settings.text("export_dir"))).filter(|p| p.is_dir());
    let start = kept.or_else(|| first.path.parent().filter(|p| files::writable(p)).map(Path::to_path_buf)).unwrap_or_else(edit::pictures);
    let ext = options.format.ext();
    if items.len() == 1 {
        let name = paths::name(&names::free(&start.join(format!("{}.{ext}", paths::stem(&first.path)))));
        let pattern = format!("*.{ext}");
        let Some(to) = dialogs::save(t("Dışa Aktar", "Export"), &name, &[(&ext.to_uppercase(), &pattern)], &start, owner(&v)) else { return Ok(None) };
        if paths::same(&to, &first.path) {
            return Err("same_file".into());
        }
        let e = save::export(&*source(&v, &first)?, &seen_as(&v, &first), &options, &|| false).map_err(|e| e.code().to_string())?;
        files::replace(&to, &e.file).map_err(|e| fileops::word(&e))?;
        if let Some(p) = to.parent() {
            s.settings.put("export_dir", &json!(p.display().to_string()));
        }
        v.rescan(false);
        return Ok(Some(json!({ "count": 1, "path": to, "name": paths::name(&to), "bytes": e.file.len(), "w": e.w, "h": e.h })));
    }
    let Some(folder) = pick_folder(&v, t("Dışa Aktarılacak Klasör", "Folder for the Exported Files")) else { return Ok(None) };
    s.settings.put("export_dir", &json!(folder.display().to_string()));
    let mine = v.tries.load(SeqCst);
    let (mut bytes, mut done, mut failed, mut one) = (0u64, 0, vec![], None);
    for (n, i) in items.iter().enumerate() {
        if v.tries.load(SeqCst) != mine {
            break;
        }
        v.emit("lu://export", json!({ "done": n, "of": items.len(), "name": i.name() }));
        let r = source(&v, i).and_then(|src| save::export(&src, &seen_as(&v, i), &options, &|| v.tries.load(SeqCst) != mine).map_err(|e| e.code().to_string())).and_then(|e| {
            let to = names::free(&folder.join(format!("{}.{ext}", paths::stem(&i.path))));
            files::create(&to, &e.file).map_err(|e| fileops::word(&e)).map(|_| (to, e.file.len() as u64))
        });
        match r {
            Ok((to, n)) => {
                (bytes, done) = (bytes + n, done + 1);
                one = one.or(Some(to));
            }
            Err(e) => failed.push(json!([i.name(), e])),
        }
    }
    *lock(&v.export) = None;
    v.rescan(false);
    Ok(Some(json!({ "count": done, "of": items.len(), "path": one, "folder": paths::name(&folder), "bytes": bytes, "failed": failed })))
}

// ------------------------------------------------------------------------------------------------------- words

/// The text in the picture. None: another picture came meanwhile.
#[tauri::command(async)]
pub fn read_text(s: S, w: Webview) -> Done<Option<Value>> {
    let v = me(&s, &w)?;
    let id = v.wanted();
    let (_, p) = v.as_seen()?;
    let lang = if crate::lang::turkish() { "tr" } else { "en-US" };
    match ocr::read(&p, Some(lang), &|| v.wanted() != id) {
        Ok(t) if v.wanted() == id => Ok(Some(json!(t))),
        Ok(_) | Err("cancelled") => Ok(None),
        Err(e) => Err(e.into()),
    }
}

// ----------------------------------------------------------------------------------------- halves of Live Photos

static PAIR_STOP: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// Gives the films of a folder the names of the photos they belong to. None: no folder was chosen.
#[tauri::command(async)]
pub fn pair_photos(s: S, w: Webview) -> Done<Option<Value>> {
    let v = me(&s, &w)?;
    let Some(folder) = pick_folder(&v, t("Eşleştirilecek Klasör", "Folder to Match")) else { return Ok(None) };
    PAIR_STOP.store(false, SeqCst);
    for v in s.all_viewers() {
        v.peep.close();
    }
    let r = crate::pairs::pair(&folder, &|done, of| if done % 20 == 0 || done == of { v.emit("lu://pair", json!({ "done": done, "of": of })) }, &PAIR_STOP)?;
    if !r.paired.is_empty() {
        for v in s.all_viewers() {
            v.rescan(false);
        }
    }
    Ok(Some(json!(r)))
}

#[tauri::command]
pub fn pair_stop() {
    PAIR_STOP.store(true, SeqCst);
}

// ------------------------------------------------------------------------------------------------ the tray's menu

#[tauri::command]
pub fn tray_menu_state(app: AppHandle) -> Option<crate::tray::MenuState> {
    crate::tray::menu_state_now(&app)
}

#[tauri::command]
pub fn tray_menu_action(app: AppHandle, id: String) {
    crate::tray::menu_action(&app, &id);
}

#[tauri::command]
pub fn tray_menu_size(app: AppHandle, width: u32, height: u32) {
    crate::tray::set_menu_size(&app, width, height);
}

#[tauri::command]
pub fn tray_menu_hide(app: AppHandle) {
    crate::tray::hide_menu(&app);
}

/// Something in the page went wrong: into the log, where it can be found.
#[tauri::command]
pub fn page_error(s: S, text: String) {
    crate::update::log_tagged(&s.dir, "page", &text.chars().take(800).collect::<String>());
}
