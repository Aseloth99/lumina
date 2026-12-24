//! What is worked on in a window: the light and shape of a photo, or marks on it. The picture on the stage is the preview; the
//! file is written only when the user says so, by the same function that made the preview.
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::SeqCst};
use std::sync::{Arc, Condvar, Mutex, OnceLock};
use std::time::Duration;

use lu_canvas::stage::Show;
use lu_canvas::{Cmd, Gpu};
use lu_core::kinds::{self, Kind};
use lu_core::list::Item;
use lu_core::view::Mode;
use lu_core::{files, names, paths};
use lu_image::adjust::{self, Adjust};
use lu_image::markup::{self, Mark};
use lu_image::save::{self, Format, Keep, Source};
use lu_image::{Pixels, color, decode};
use serde_json::{Value, json};

use crate::lang::t;
use crate::viewer::Viewer;
use crate::{fileops, lock};

/// The preview is made from at most this many pixels on its longer side: every movement of a slider is seen at once.
const LEAST_PREVIEW: u32 = 1400;
const MOST_PREVIEW: u32 = 2200;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum What {
    Light,
    Marks,
}

/// Which file, and as it was when it was opened.
#[derive(Debug, Clone, PartialEq)]
struct Stamp {
    path: PathBuf,
    size: u64,
    modified: i64,
}

impl Stamp {
    fn of(i: &Item) -> Stamp {
        Stamp { path: i.path.clone(), size: i.size, modified: i.modified }
    }

    fn holds(&self) -> bool {
        lu_core::list::single(&self.path).is_ok_and(|i| (i.size, i.modified) == (self.size, self.modified))
    }
}

/// What the preview is to look like.
#[derive(Debug, Clone, Default, PartialEq)]
struct Wish {
    adjust: Adjust,
    /// The frame is being drawn: the picture is shown without its crop, and whole.
    framing: bool,
    before: bool,
    /// Marks that have to be under the page's own (a blurred part hides what lies below it).
    marks: Vec<Mark>,
}

pub struct Work {
    pub what: What,
    stamp: Stamp,
    id: u64,
    /// Where it began: the turns the user had made before.
    start: Adjust,
    source: OnceLock<Arc<Source>>,
    small: OnceLock<(Pixels, f64)>,
    /// None: may be written over.
    keep: OnceLock<Option<Keep>>,
    wish: Mutex<(Wish, u64)>,
    more: Condvar,
    over: AtomicBool,
    saving: AtomicBool,
    /// How many marks the page has, and how many of them are in a file already.
    marks: AtomicU64,
    failed: Mutex<Option<String>>,
}

#[derive(Default)]
pub struct Desk {
    work: Option<Arc<Work>>,
}

impl Desk {
    pub fn open(&self) -> bool {
        self.work.is_some()
    }

    pub fn work(&self) -> Option<Arc<Work>> {
        self.work.clone()
    }

    pub fn unsaved(&self) -> bool {
        self.work.as_ref().is_some_and(|w| w.saving.load(SeqCst) || w.changed())
    }

    /// Another file is shown: what was open for the old one is over (the page asked before).
    pub fn left(&mut self, path: &Path) {
        if self.work.as_ref().is_some_and(|w| w.stamp.path != path) {
            self.end();
        }
    }

    /// What was done to this file so far, when it is open here.
    pub fn adjust_of(&self, path: &Path) -> Option<Adjust> {
        self.work.as_ref().filter(|w| w.what == What::Light && w.stamp.path == path).map(|w| lock(&w.wish).0.adjust)
    }

    fn end(&mut self) -> Option<Arc<Work>> {
        let w = self.work.take()?;
        w.over.store(true, SeqCst);
        w.more.notify_all();
        Some(w)
    }

    pub fn describe(&self) -> Value {
        let Some(w) = &self.work else { return Value::Null };
        json!({
            "what": if w.what == What::Light { "light" } else { "marks" }, "ready": w.source.get().is_some() && w.small.get().is_some(), "saving": w.saving.load(SeqCst), "changed": w.changed(),
            "size": w.source.get().map(|s| (s.pixels.w, s.pixels.h)), "start": w.start, "adjust": lock(&w.wish).0.adjust, "keep": w.keep.get(), "failed": *lock(&w.failed), "path": w.stamp.path,
        })
    }
}

impl Work {
    fn changed(&self) -> bool {
        match self.what {
            What::Light => lock(&self.wish).0.adjust.clean() != self.start,
            What::Marks => self.marks.load(SeqCst) > 0,
        }
    }

    fn set(&self, f: impl FnOnce(&mut Wish)) {
        let mut w = lock(&self.wish);
        let old = w.0.clone();
        f(&mut w.0);
        if w.0 != old {
            w.1 += 1;
            drop(w);
            self.more.notify_all();
        }
    }
}

/// Lumina can work on this file.
pub fn possible(i: &Item) -> bool {
    match i.kind {
        Kind::Photo | Kind::Raw => !matches!(kinds::ext(&i.path).as_str(), "gif"),
        _ => false,
    }
}

fn turned(quarters: u8) -> Adjust {
    Adjust { rotation: quarters % 4, ..Adjust::default() }
}

impl Viewer {
    /// Opens the panel for the picture that is shown.
    pub fn work_on(self: &Arc<Self>, what: What) -> Result<(), String> {
        let (item, id, quarters) = lock(&self.session).now.as_ref().filter(|n| n.ready.is_some()).map(|n| (n.item.clone(), n.id, n.view.map_or(0, |v| v.turned))).ok_or("nothing_open")?;
        if !possible(&item) {
            return Err("not_editable".into());
        }
        if lock(&self.desk).unsaved() {
            return Err("unsaved".into());
        }
        // the photo itself, not the film that belongs to it
        self.stop_film();
        let start = turned(quarters);
        let w = Arc::new(Work {
            what, stamp: Stamp::of(&item), id, start, source: OnceLock::new(), small: OnceLock::new(), keep: OnceLock::new(), wish: Mutex::new((Wish { adjust: start, ..Wish::default() }, 0)), more: Condvar::new(),
            over: AtomicBool::new(false), saving: AtomicBool::new(false), marks: AtomicU64::new(0), failed: Mutex::default(),
        });
        {
            let mut d = lock(&self.desk);
            d.end();
            d.work = Some(w.clone());
        }
        self.bump();
        let me = self.clone();
        std::thread::Builder::new().name("edit".into()).spawn(move || me.at_work(&w)).map_err(|e| e.to_string())?;
        Ok(())
    }

    fn at_work(self: &Arc<Self>, w: &Arc<Work>) {
        let opened = decode::read(&w.stamp.path).and_then(|b| save::open(&w.stamp.path, &b).map(|s| (b, s)));
        let (bytes, source) = match opened {
            Ok(x) => x,
            Err(e) => {
                *lock(&w.failed) = Some(e.to_string());
                self.bump();
                return;
            }
        };
        let (sw, sh) = self.stage_size();
        let edge = sw.max(sh).clamp(LEAST_PREVIEW, MOST_PREVIEW);
        let p = &source.pixels;
        let small = if p.w.max(p.h) > edge {
            let (a, b) = p.fitting(edge, edge);
            p.averaged(a, b).or_else(|_| p.resized(a, b)).map(|s| (s, p.w as f64 / a as f64))
        } else {
            Ok((p.clone(), 1.0))
        };
        let Ok(small) = small else { return };
        let source = Arc::new(source);
        _ = w.small.set(small);
        _ = w.source.set(source.clone());
        self.bump();
        if w.what == What::Light {
            _ = w.keep.set(save::may_overwrite(&w.stamp.path, &bytes).err());
            self.bump();
        }
        drop(bytes);
        let screen = self.screen();
        let mut done = 0;
        loop {
            let (wish, n) = {
                let mut g = lock(&w.wish);
                while g.1 == done && !w.over.load(SeqCst) {
                    g = w.more.wait(g).unwrap_or_else(|e| e.into_inner());
                }
                g.clone()
            };
            if w.over.load(SeqCst) {
                return;
            }
            done = n;
            if let Err(e) = self.preview(w, &source, &wish, &screen) {
                log::warn!("the preview failed: {e}");
                self.say(json!({ "key": "preview_failed", "kind": "error" }));
            }
        }
    }

    fn preview(&self, w: &Work, s: &Source, wish: &Wish, screen: &color::Screen) -> Result<(), String> {
        let Some((small, k)) = w.small.get() else { return Ok(()) };
        let mut a = if wish.before { w.start } else { wish.adjust };
        if wish.framing {
            a.crop = None;
        }
        let mut p = if a.is_nothing() { small.clone() } else { adjust::apply(small, &a, *k, true) };
        if !wish.marks.is_empty() {
            p = markup::draw(&p, &wish.marks, *k).map_err(|e| e.to_string())?;
        }
        color::to_screen(&mut p.rgba, s.meta.icc.as_deref(), screen);
        let sheet = Arc::new(Gpu::shared().and_then(|g| g.upload_plain(&p)).map_err(|e| e.message())?);
        if w.over.load(SeqCst) || self.wanted() != w.id {
            return Ok(());
        }
        let full = ((p.w as f64 * k).round() as u32, (p.h as f64 * k).round() as u32);
        self.stage.send(Cmd::Show(Show { id: w.id, sheet: Some(sheet), turn: Default::default(), full, mode: Mode::Fit, keep_view: !wish.framing, fade: Duration::ZERO }));
        Ok(())
    }

    pub fn adjust(&self, a: Adjust, framing: bool, before: bool) {
        if let Some(w) = lock(&self.desk).work().filter(|w| w.what == What::Light) {
            let was = w.changed();
            w.set(|s| (s.adjust, s.framing, s.before) = (a.clean(), framing, before));
            if was != w.changed() {
                self.bump();
            }
        }
    }

    /// The values that make this photo look right by themselves. The others stay.
    pub fn auto(&self) -> Option<Adjust> {
        let w = lock(&self.desk).work().filter(|w| w.what == What::Light)?;
        let now = lock(&w.wish).0.adjust;
        let shaped = adjust::shape(&w.small.get()?.0, &now, true);
        let a = adjust::auto(&shaped);
        Some(Adjust { exposure: a.exposure, contrast: a.contrast, highlights: a.highlights, shadows: a.shadows, ..now })
    }

    /// The marks as they are now. `under`: those the stage has to draw itself.
    pub fn marks(&self, count: u64, under: Vec<Mark>) {
        if let Some(w) = lock(&self.desk).work().filter(|w| w.what == What::Marks) {
            let was = w.changed();
            w.marks.store(count, SeqCst);
            w.set(|s| s.marks = under);
            if was != w.changed() {
                self.bump();
            }
        }
    }

    /// Closes the panel; the picture is as the file is.
    pub fn work_over(self: &Arc<Self>) {
        let w = lock(&self.desk).end();
        if let Some(w) = w
            && self.wanted() == w.id
        {
            self.back_to_the_file(w.start.rotation);
        }
        self.bump();
    }

    /// The picture as it was before the panel was opened, with the turns the user had made.
    fn back_to_the_file(self: &Arc<Self>, quarters: u8) {
        let ready = lock(&self.session).now.as_ref().and_then(|n| Some((n.id, n.ready.clone()?)));
        let Some((id, r)) = ready else { return };
        self.stage.send(Cmd::Show(Show { id, sheet: Some(r.sheet.clone()), turn: r.turn, full: r.full, mode: self.start_mode(), keep_view: false, fade: self.state.fade(120) }));
        if quarters > 0 {
            self.stage.send(Cmd::Turn(quarters as i32));
        }
    }

    /// Writes what is seen. `over`: into the file itself, else beside it. Gives back where it is.
    pub fn save_work(self: &Arc<Self>, over: bool, marks: Vec<Mark>) -> Result<PathBuf, String> {
        let w = lock(&self.desk).work().ok_or("nothing_open")?;
        let s = w.source.get().ok_or("not_ready")?.clone();
        if w.saving.swap(true, SeqCst) {
            return Err("busy".into());
        }
        self.bump();
        let r = write(&w, &s, over, &marks);
        w.saving.store(false, SeqCst);
        match &r {
            Ok(to) => {
                w.marks.store(0, SeqCst);
                lock(&self.desk).end();
                if over {
                    self.state.loader.forget(Some(to));
                    let new = lu_core::list::single(to).ok();
                    if let Some(i) = new.filter(|_| self.wanted() == w.id) {
                        self.show(i, false, true);
                    }
                } else if self.wanted() == w.id {
                    self.back_to_the_file(w.start.rotation);
                }
                self.rescan(false);
            }
            Err(e) => log::warn!("the edited picture was not written: {e}"),
        }
        self.bump();
        r
    }

    /// The whole picture as it is seen, in sRGB: what goes to the clipboard, the printer, the desktop, the reader.
    pub fn as_seen(&self) -> Result<(Item, Pixels), String> {
        let (item, turns, page) = lock(&self.session).now.as_ref().map(|n| (n.item.clone(), n.view.map_or(0, |v| v.turned), n.page)).ok_or("nothing_open")?;
        if item.kind.is_film() {
            return Err("no_photo".into());
        }
        if let Some(w) = lock(&self.desk).work().filter(|w| w.what == What::Light)
            && let Some(s) = w.source.get()
        {
            let a = lock(&w.wish).0.adjust;
            let mut p = adjust::apply(&s.pixels, &a, 1.0, false);
            color::to_screen(&mut p.rgba, s.meta.icc.as_deref(), &color::Screen::default());
            return Ok((item, p));
        }
        let word = |e: lu_image::Error| e.code().to_string();
        let bytes = decode::read(&item.path).map_err(word)?;
        let p = if page > 0 {
            lu_image::movie::page(&bytes, page, &color::Screen::default()).map_err(word)?
        } else {
            let s = decode::full(&item.path, &bytes, &color::Screen::default()).map_err(word)?;
            s.pixels.turned(s.turn)
        };
        let p = if turns > 0 { p.turned(lu_image::Turn::default().then(turns as i32)) } else { p };
        Ok((item, p))
    }

    /// The turns the user made go into the file, without touching its pixels where the format can say it.
    pub fn save_turns(self: &Arc<Self>) -> Result<PathBuf, String> {
        let (item, quarters) = lock(&self.session).now.as_ref().map(|n| (n.item.clone(), n.view.map_or(0, |v| v.turned))).ok_or("nothing_open")?;
        if quarters == 0 {
            return Err("nothing_changed".into());
        }
        let bytes = decode::read(&item.path).map_err(|e| e.to_string())?;
        let whole = match save::turned_only(&bytes, quarters) {
            Some(b) => b,
            None => {
                let f = save::may_overwrite(&item.path, &bytes).map_err(|k| format!("keep_{}", word_of(k)))?;
                let s = save::open(&item.path, &bytes).map_err(|e| e.to_string())?;
                save::edited(&s, &turned(quarters), f).map_err(|e| e.to_string())?
            }
        };
        if !Stamp::of(&item).holds() {
            return Err("changed_outside".into());
        }
        files::replace(&item.path, &whole).map_err(|e| fileops::word(&e))?;
        self.state.loader.forget(Some(&item.path));
        self.again(false);
        self.rescan(false);
        Ok(item.path)
    }
}

fn word_of(k: Keep) -> String {
    serde_json::to_value(k).ok().and_then(|v| v.as_str().map(str::to_string)).unwrap_or_default()
}

/// Beside the photo; where nothing can be written, in the Pictures folder.
fn beside(path: &Path, ext: &str) -> PathBuf {
    let near = names::edited(path, t("düzenlenmiş", "edited"), ext);
    match path.parent() {
        Some(p) if files::writable(p) => near,
        _ => names::free(&pictures().join(paths::name(&near))),
    }
}

pub fn pictures() -> PathBuf {
    use windows::Win32::System::Com::CoTaskMemFree;
    use windows::Win32::UI::Shell::{FOLDERID_Pictures, KF_FLAG_DEFAULT, SHGetKnownFolderPath};
    // SAFETY: the text is copied and given back.
    unsafe {
        SHGetKnownFolderPath(&FOLDERID_Pictures, KF_FLAG_DEFAULT, None)
            .ok()
            .and_then(|p| {
                let s = p.to_string().ok();
                CoTaskMemFree(Some(p.0 as *const _));
                s
            })
            .map(PathBuf::from)
            .unwrap_or_else(std::env::temp_dir)
    }
}

fn write(w: &Work, s: &Source, over: bool, marks: &[Mark]) -> Result<PathBuf, String> {
    let text = |e: lu_image::Error| e.to_string();
    if !w.stamp.holds() {
        return Err(if w.stamp.path.exists() { "changed_outside" } else { "gone" }.into());
    }
    let a = lock(&w.wish).0.adjust;
    let path = &w.stamp.path;
    if over {
        let bytes = decode::read(path).map_err(text)?;
        let file = match save::turned_only(&bytes, a.rotation).filter(|_| a.only_turns()) {
            Some(b) => b,
            None => {
                let f = save::may_overwrite(path, &bytes).map_err(|k| format!("keep_{}", word_of(k)))?;
                save::edited(s, &a, f).map_err(text)?
            }
        };
        files::replace(path, &file).map_err(|e| fileops::word(&e))?;
        return Ok(path.clone());
    }
    let opaque = s.pixels.opaque;
    let format: Format = save::format_for_copy(path, opaque);
    let file = if w.what == What::Marks {
        let p = if w.start.is_nothing() { std::borrow::Cow::Borrowed(&s.pixels) } else { std::borrow::Cow::Owned(adjust::apply(&s.pixels, &w.start, 1.0, false)) };
        save::write(&markup::draw(&p, marks, 1.0).map_err(text)?, s, format)
    } else {
        save::edited(s, &a, format)
    }
    .map_err(text)?;
    let to = beside(path, &save::ext_for_copy(path, opaque));
    files::create(&to, &file).map_err(|e| fileops::word(&e))?;
    Ok(to)
}

/// The picture with its marks for the clipboard.
pub fn marked(v: &Viewer, marks: &[Mark]) -> Result<Pixels, String> {
    let w = lock(&v.desk).work().filter(|w| w.what == What::Marks).ok_or("nothing_open")?;
    let s = w.source.get().ok_or("not_ready")?;
    let p = adjust::apply(&s.pixels, &w.start, 1.0, false);
    let mut p = markup::draw(&p, marks, 1.0).map_err(|e| e.to_string())?;
    color::to_screen(&mut p.rgba, s.meta.icc.as_deref(), &color::Screen::default());
    Ok(p)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn work(name: &str, what: What) -> (Work, Source) {
        let d = std::env::temp_dir().join(format!("lu_edit_{}_{name}", std::process::id()));
        _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        let p = d.join("a.jpg");
        let px = Pixels::new(400, 300, [120, 90, 60, 255].repeat(120_000), true).unwrap();
        std::fs::write(&p, save::small(&px, Format::Jpeg).unwrap()).unwrap();
        let b = std::fs::read(&p).unwrap();
        let w = Work {
            what, stamp: Stamp::of(&lu_core::list::single(&p).unwrap()), id: 1, start: Adjust::default(), source: OnceLock::new(), small: OnceLock::new(), keep: OnceLock::new(), wish: Mutex::default(), more: Condvar::new(),
            over: AtomicBool::new(false), saving: AtomicBool::new(false), marks: AtomicU64::new(0), failed: Mutex::default(),
        };
        (w, save::open(&p, &b).unwrap())
    }

    #[test]
    fn a_copy_leaves_the_photo_alone_and_the_photo_can_be_written_over() {
        crate::lang::set_turkish(true);
        let (w, s) = work("save", What::Light);
        let before = std::fs::read(&w.stamp.path).unwrap();
        w.set(|x| x.adjust.exposure = 40.0);
        assert!(w.changed());
        let to = write(&w, &s, false, &[]).unwrap();
        assert!(["a (düzenlenmiş).jpg", "a (edited).jpg"].contains(&paths::name(&to).as_str()));
        assert_eq!(std::fs::read(&w.stamp.path).unwrap(), before);
        assert_eq!(write(&w, &s, true, &[]).unwrap(), w.stamp.path);
        assert_ne!(std::fs::read(&w.stamp.path).unwrap(), before);
        // and now it is another file than the one that was opened
        std::thread::sleep(Duration::from_millis(5));
        std::fs::write(&w.stamp.path, &before[..before.len() - 10]).unwrap();
        assert_eq!(write(&w, &s, true, &[]), Err("changed_outside".into()));
        std::fs::remove_file(&w.stamp.path).unwrap();
        assert_eq!(write(&w, &s, false, &[]), Err("gone".into()));
        std::fs::remove_dir_all(w.stamp.path.parent().unwrap()).unwrap();
    }

    #[test]
    fn marks_go_into_the_copy() {
        let (w, s) = work("marks", What::Marks);
        let m: Vec<Mark> = serde_json::from_str(r##"[{"tool":"rect","x":100,"y":100,"w":100,"h":80,"colour":"#0000ff","width":4,"fill":true}]"##).unwrap();
        let to = write(&w, &s, false, &m).unwrap();
        let p = decode::full(&to, &std::fs::read(&to).unwrap(), &color::Screen::default()).unwrap().pixels;
        let at = |x: usize, y: usize| p.rgba[(y * 400 + x) * 4 + 2];
        assert!(at(150, 140) > 240 && at(20, 20) < 80);
        std::fs::remove_dir_all(w.stamp.path.parent().unwrap()).unwrap();
    }

    #[test]
    fn what_can_be_worked_on() {
        let i = |n: &str, kind| Item { path: n.into(), kind, size: 0, modified: 0, taken: None, live: None };
        assert!(possible(&i("a.jpg", Kind::Photo)) && possible(&i("a.CR3", Kind::Raw)));
        assert!(!possible(&i("a.gif", Kind::Photo)) && !possible(&i("a.svg", Kind::Vector)) && !possible(&i("a.mp4", Kind::Film)));
    }
}
