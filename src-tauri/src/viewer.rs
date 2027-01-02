//! One window: the picture on its stage, the list around it, and what its page is told.
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering::SeqCst};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use app_shell::redraw::Page;
use lu_canvas::stage::{Event, Rect, Show, Shown};
use lu_canvas::{Cmd, Stage};
use lu_core::kinds;
use lu_core::list::{self, Item};
use lu_core::paths;
use lu_core::sort::{Choice, Sort};
use lu_core::view::Insets;
use lu_image::color::Screen;
use lu_image::motion::{self, Where};
use serde::Deserialize;
use serde_json::{Value, json};
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, Window, WindowEvent};

use crate::appstate::AppState;
use crate::film::{Reel, Start};
use crate::folder::{self, Order, Watch};
use crate::load::{Key, Ready};
use crate::peep::Peep;
use crate::{edit, lock, look, system};

pub const STATE_EVENT: &str = "lu://state";
pub const VIEW_EVENT: &str = "lu://view";
pub const TIME_EVENT: &str = "lu://time";
/// A message for the window's own toast.
pub const SAY_EVENT: &str = "lu://say";
/// Something from outside the page is to be opened in it: settings, the update.
pub const OPEN_EVENT: &str = "lu://open";
/// Files are dragged over the window.
pub const DROP_EVENT: &str = "lu://drop";

pub const BROWSER_ARGS: &str = "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --disable-breakpad --force-color-profile=srgb";

/// The see-through edge of the window in which its shadow lies (logical pixels; the page has the same number).
const EDGE: f64 = 10.0;
const ROUND: f64 = 14.0;
/// The window appears with its picture, but not later than this.
const CURTAIN: Duration = Duration::from_millis(260);
/// Dates are read from the photos themselves in folders up to this size.
const MOST_DATES: usize = 1500;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Source {
    #[default]
    Folder,
    /// Several files opened together.
    Files,
    /// The favourites of all folders.
    Stars,
}

/// What is shown, or is about to be.
pub struct Now {
    pub id: u64,
    pub item: Item,
    pub ready: Option<Arc<Ready>>,
    /// A word of the page's dictionary, and what the decoder said.
    pub error: Option<(String, String)>,
    pub view: Option<Shown>,
    pub live: Option<motion::Film>,
    pub page: u32,
    pub came_by_browsing: bool,
    asked: Instant,
}

#[derive(Default)]
pub struct Session {
    pub folder: Option<PathBuf>,
    /// Everything in the folder ...
    pub all: Arc<Vec<Item>>,
    /// ... and what one goes through (only the favourites, when the user wants that).
    pub items: Arc<Vec<Item>>,
    pub at: Option<usize>,
    pub source: Source,
    /// The order in use; None: as Explorer shows it by something else than name, date or size.
    pub order: Option<Sort>,
    /// The Explorer window of the folder told it.
    pub from_explorer: bool,
    pub list_rev: u64,
    pub now: Option<Now>,
    watch: Option<Watch>,
    /// +1 or -1: where the user is going.
    way: i32,
}

#[derive(Default)]
struct Voice {
    state: bool,
    view: Option<Shown>,
    time: bool,
    size_at: Option<Instant>,
    part_at: Option<Instant>,
    over: bool,
}

/// Where the stage lies, measured from the edges of the window (logical pixels): right for every size of it.
#[derive(Debug, Clone, Copy, PartialEq, Deserialize, serde::Serialize)]
#[serde(default)]
pub struct Space {
    pub left: f64,
    pub top: f64,
    pub right: f64,
    pub bottom: f64,
    pub radius: f64,
    /// What the bars cover of it.
    pub in_left: f64,
    pub in_top: f64,
    pub in_right: f64,
    pub in_bottom: f64,
    /// The window's own edge and corners.
    pub edge: f64,
    pub round: f64,
}

impl Default for Space {
    fn default() -> Self {
        Space { left: EDGE, top: EDGE, right: EDGE, bottom: EDGE, radius: ROUND, in_left: 8.0, in_top: 52.0, in_right: 8.0, in_bottom: 76.0, edge: EDGE, round: ROUND }
    }
}

pub struct Viewer {
    pub n: u32,
    pub window: Window,
    /// The window for Windows. What it is like is asked with this, never over `window`: Tauri asks the main thread and waits for
    /// it, and the main thread may be waiting for a lock that the asker holds.
    pub hwnd: isize,
    /// Full screen.
    pub whole: AtomicBool,
    before: Mutex<Option<system::Before>>,
    pub stage: Stage,
    pub state: Arc<AppState>,
    pub session: Mutex<Session>,
    pub reel: Mutex<Reel>,
    pub desk: Mutex<edit::Desk>,
    pub peep: Peep,
    /// The picture that is being exported, opened once for all the attempts; and the number of the newest attempt.
    pub export: Mutex<Option<(PathBuf, i64, Arc<lu_image::save::Source>)>>,
    pub tries: AtomicU64,
    pub screen: Mutex<Screen>,
    pub space: Mutex<Space>,
    /// The number of the picture that is wanted: everything that arrives for an older one is thrown away.
    wanted: AtomicU64,
    /// Every new list of files makes the scans for older ones worthless.
    scan: AtomicU64,
    voice: Mutex<Voice>,
    speak: Condvar,
    pub hidden: AtomicBool,
    closed: AtomicBool,
    /// The window is closing; nothing is opened in it any more.
    pub going: AtomicBool,
    page: AtomicBool,
}

/// The web engine of this process keeps its files in the second folder.
static OTHER_FOLDER: AtomicBool = AtomicBool::new(false);

/// Where the web engine keeps its files; the same for all pages of a process. None: the usual place.
pub fn web_folder() -> Option<PathBuf> {
    let other = OTHER_FOLDER.load(SeqCst);
    let own = crate::settings::home().is_some();
    (own || other).then(|| crate::settings::data_dir().join(if other { "web-b" } else { "web-a" }))
}

static NEXT_WINDOW: AtomicU32 = AtomicU32::new(1);
static NEXT_PICTURE: AtomicU64 = AtomicU64::new(1);

// ------------------------------------------------------------------------------------------------ windows

/// Makes a window. On the main thread, but never inside an event (see `spawn`).
pub fn create(state: &Arc<AppState>, paths: Vec<PathBuf>) -> tauri::Result<Arc<Viewer>> {
    let app = &state.app;
    let n = NEXT_WINDOW.fetch_add(1, SeqCst);
    let mut b = tauri::window::WindowBuilder::new(app, format!("v{n}"))
        .title("Lumina")
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .min_inner_size(580.0, 440.0)
        .visible(false);
    if let Some(i) = app.default_window_icon() {
        b = b.icon(i.clone())?;
    }
    let window = b.build()?;
    let full = place(state, &window, n);
    let look = look::look(&state.settings);
    let mut space: Space = serde_json::from_str(&state.settings.text("stage_space")).unwrap_or_default();
    if full {
        space = whole(space);
    }
    let hwnd = window.hwnd()?.0 as isize;
    let slot: Arc<Mutex<std::sync::Weak<Viewer>>> = Arc::default();
    let s2 = slot.clone();
    let stage = Stage::new(hwnd, CURTAIN, move |e| {
        if let Some(v) = lock(&s2).upgrade() {
            v.seen(e);
        }
    })
    .map_err(|e| tauri::Error::Io(std::io::Error::other(e.to_string())))?;
    let v = Arc::new(Viewer {
        n, window: window.clone(), hwnd, whole: AtomicBool::new(false), before: Mutex::default(), stage, state: state.clone(), session: Mutex::default(), reel: Mutex::default(), desk: Mutex::default(), peep: Peep::default(), export: Mutex::default(), tries: AtomicU64::new(0), screen: Mutex::new(system::screen(hwnd)), space: Mutex::new(space),
        wanted: AtomicU64::new(0), scan: AtomicU64::new(0), voice: Mutex::default(), speak: Condvar::new(), hidden: AtomicBool::new(false), closed: AtomicBool::new(false), going: AtomicBool::new(false), page: AtomicBool::new(false),
    });
    *lock(&slot) = Arc::downgrade(&v);
    v.stage.send(Cmd::Look { ground: look.ground, light: look.light, checks: None, calm: state.calm.load(SeqCst) });
    v.lay_out(false);
    lock(&state.viewers).push(v.clone());
    let me = v.clone();
    std::thread::Builder::new().name(format!("voice-{n}")).spawn(move || me.voice()).map_err(tauri::Error::Io)?;
    // the picture first; the page takes a moment
    v.open(paths, false);
    app_shell::clear::keep(hwnd);
    _ = window.show();
    _ = window.set_focus();
    let me = Arc::downgrade(&v);
    window.on_window_event(move |e| {
        if let Some(v) = me.upgrade() {
            v.window_event(e);
        }
    });
    let size = window.inner_size()?;
    // The picture is on the screen meanwhile, it has a thread of its own.
    let began = Instant::now();
    let ui = loop {
        let mut ui = tauri::webview::WebviewBuilder::new(format!("ui-{n}"), tauri::WebviewUrl::App("index.html".into()))
            .transparent(true)
            .auto_resize()
            // F5, Ctrl+R and the like would load the page again and forget what is being edited
            .browser_accelerator_keys(cfg!(debug_assertions))
            .additional_browser_args(BROWSER_ARGS);
        if let Some(d) = web_folder() {
            ui = ui.data_directory(d);
        }
        match window.add_child(ui, PhysicalPosition::new(0, 0), size) {
            Ok(ui) => break ui,
            Err(e) if began.elapsed() > Duration::from_secs(60) => return Err(e),
            Err(e) => {
                // Closed a moment ago and opened again: the browser of the last run still ends (that takes seconds when the graphics
                // card is busy) and holds its folder. Another one will do: nothing is kept in it.
                log::warn!("the page takes the other folder: {e}");
                if state.all_viewers().len() == 1 {
                    OTHER_FOLDER.fetch_xor(true, SeqCst);
                }
                std::thread::sleep(Duration::from_millis(20));
            }
        }
    };
    let me = Arc::downgrade(&v);
    ui.on_webview_event(move |e| {
        if let (Some(v), tauri::WebviewEvent::DragDrop(d)) = (me.upgrade(), e) {
            v.dropped(d);
        }
    });
    _ = ui.set_focus();
    state.kick();
    Ok(v)
}

/// A window from anywhere, also from inside an event: over another thread and back, or Windows would never go on.
pub fn spawn(state: &Arc<AppState>, paths: Vec<PathBuf>) {
    let st = state.clone();
    st.coming.fetch_add(1, SeqCst);
    std::thread::spawn(move || {
        let app = st.app.clone();
        _ = app.run_on_main_thread(move || {
            let made = create(&st, paths);
            st.coming.fetch_sub(1, SeqCst);
            if let Err(e) = made {
                log::error!("a window could not be made: {e}");
                crate::update::window_closed(&st);
            }
        });
    });
}

/// Where the window opens: where the last one was, moved a little when that one is still open. True: maximised.
fn place(state: &AppState, w: &Window, n: u32) -> bool {
    let kept: Option<(i32, i32, u32, u32, bool)> = serde_json::from_str(&state.settings.text("win_rect")).ok();
    let front = state.front();
    let monitors = w.available_monitors().unwrap_or_default();
    if let Some((x, y, wide, high, max)) = kept {
        // the monitor may be gone: enough of the top has to be on one to drag it by
        let seen = monitors.iter().any(|m| {
            let (p, s) = (m.position(), m.size());
            x + wide as i32 > p.x + 80 && x < p.x + s.width as i32 - 80 && y > p.y - 40 && y < p.y + s.height as i32 - 80
        });
        if seen && wide > 300 && high > 200 {
            let step = if front.is_some() { 28 * (1 + n as i32 % 5) } else { 0 };
            _ = w.set_position(PhysicalPosition::new(x + step, y + step));
            _ = w.set_size(PhysicalSize::new(wide, high));
            _ = w.set_position(PhysicalPosition::new(x + step, y + step));
            if max {
                _ = w.maximize();
            }
            return max;
        }
    }
    if let Some(m) = w.primary_monitor().ok().flatten().or_else(|| monitors.into_iter().next()) {
        let (a, k) = (m.work_area(), m.scale_factor());
        let wide = (a.size.width as f64 * 0.72).clamp(900.0 * k, 1800.0 * k).min(a.size.width as f64);
        let high = (a.size.height as f64 * 0.84).clamp(620.0 * k, 1300.0 * k).min(a.size.height as f64);
        _ = w.set_size(PhysicalSize::new(wide as u32, high as u32));
        _ = w.set_position(PhysicalPosition::new(a.position.x + ((a.size.width as f64 - wide) / 2.0) as i32, a.position.y + ((a.size.height as f64 - high) / 2.0) as i32));
    }
    false
}

/// The same space in a window without an edge of its own.
fn whole(s: Space) -> Space {
    let e = s.edge;
    let less = |v: f64| (v - e).max(0.0);
    Space { left: less(s.left), top: less(s.top), right: less(s.right), bottom: less(s.bottom), radius: if s.left <= e { 0.0 } else { s.radius }, edge: 0.0, round: 0.0, ..s }
}

fn state_of(app: &AppHandle) -> Option<Arc<AppState>> {
    app.try_state::<Arc<AppState>>().map(|s| s.inner().clone())
}

pub fn window_visible(app: &AppHandle) -> bool {
    state_of(app).is_some_and(|s| s.all_viewers().iter().any(|v| !v.hidden.load(SeqCst) && !system::minimized(v.hwnd)))
}

/// Brings the window used last to the front; without one, a new one opens.
pub fn show_window(app: &AppHandle) {
    app_shell::quick::for_a_moment(app);
    let Some(s) = state_of(app) else { return };
    match s.front() {
        Some(v) => v.come(),
        None => spawn(&s, vec![]),
    }
}

pub fn hide_windows(app: &AppHandle) {
    let Some(s) = state_of(app) else { return };
    for v in s.all_viewers() {
        v.hidden.store(true, SeqCst);
        _ = v.window.hide();
        v.page_visible(false);
    }
    s.kick();
}

/// Everything closes. A window with changes that are not saved comes to the front and asks first; the process ends with the last one.
pub fn quit_all(s: &AppState) {
    let all = s.all_viewers();
    if all.is_empty() {
        return crate::quit(&s.app);
    }
    for v in all {
        if v.busy() {
            v.come();
        }
        _ = v.window.close();
    }
}

pub fn toggle_window(app: &AppHandle) {
    if window_visible(app) { hide_windows(app) } else { show_window(app) }
}

fn in_front(app: &AppHandle, what: &'static str) {
    show_window(app);
    if let Some(v) = state_of(app).and_then(|s| s.front()) {
        v.emit(OPEN_EVENT, json!(what));
    }
}

pub fn open_settings(app: &AppHandle) {
    in_front(app, "settings");
}

pub fn open_update(app: &AppHandle) {
    in_front(app, "update");
}

pub fn ask_for_a_file(app: &AppHandle) {
    in_front(app, "file");
}

/// Files another start handed over.
pub fn arrived(state: &Arc<AppState>, letter: crate::instance::Letter) {
    let paths: Vec<PathBuf> = letter.paths.iter().map(|p| crate::instance::long(p)).filter(|p| p.exists()).collect();
    let front = state.front();
    let same = state.settings.text("open_in") == "same";
    match front {
        // a start page is as good as a new window
        Some(v) if !letter.new_window && (paths.is_empty() || same || v.is_empty()) => {
            v.come();
            if paths.is_empty() {
                return;
            }
            if v.busy() {
                v.emit(OPEN_EVENT, json!({ "ask": "leave", "paths": paths }));
            } else {
                v.open(paths, true);
            }
        }
        _ => spawn(state, paths),
    }
}

impl Viewer {
    pub fn emit(&self, event: &str, what: Value) {
        _ = self.state.app.emit_to(format!("ui-{}", self.n), event, what);
    }

    pub fn say(&self, what: Value) {
        self.emit(SAY_EVENT, what);
    }

    /// To the front, as it was: maximised or full screen stays so.
    pub fn come(&self) {
        if self.hidden.swap(false, SeqCst) {
            self.page_visible(true);
        }
        _ = self.window.unminimize();
        _ = self.window.show();
        _ = self.window.set_focus();
        self.state.kick();
    }

    /// A page nobody sees must not be drawn (it would keep a processor core busy).
    fn page_visible(&self, on: bool) {
        for w in self.window.webviews() {
            _ = w.with_webview(move |wv| unsafe {
                _ = wv.controller().SetIsVisible(on);
            });
        }
    }

    /// Its page, for `app_shell::redraw`.
    pub fn pages(&self) -> Vec<Page> {
        let window = self.hwnd;
        self.window.webviews().into_iter().map(|w| Page { window, with: Box::new(move |ask| _ = w.with_webview(ask)) }).collect()
    }

    fn window_event(self: &Arc<Self>, e: &WindowEvent) {
        match e {
            WindowEvent::Resized(_) => {
                let small = system::minimized(self.hwnd);
                self.page_visible(!small && !self.hidden.load(SeqCst));
                if !small {
                    // Windows moved it itself (Win and an arrow, a monitor that went away)
                    if self.whole.load(SeqCst) && !system::fills_monitor(self.hwnd) {
                        self.whole.store(false, SeqCst);
                        *lock(&self.before) = None;
                        self.dress();
                    }
                    self.lay_out(false);
                    self.bump();
                }
                self.state.kick();
            }
            WindowEvent::Moved(_) => self.monitor_changed(),
            WindowEvent::ScaleFactorChanged { .. } => {
                self.lay_out(false);
                self.bump();
            }
            WindowEvent::Focused(true) => {
                {
                    let mut l = lock(&self.state.viewers);
                    if let Some(i) = l.iter().position(|v| v.n == self.n) {
                        let me = l.remove(i);
                        l.push(me);
                    }
                }
                // the keys belong to the page. Only when they are not there yet: the page getting them is told as another "focused"
                if system::keys_go_to(self.hwnd) {
                    for w in self.window.webviews() {
                        _ = w.set_focus();
                    }
                }
                self.bump();
            }
            WindowEvent::Focused(false) => self.bump(),
            WindowEvent::ThemeChanged(_) => self.dress(),
            WindowEvent::CloseRequested { api, .. } => {
                // what is not saved is asked about in the page
                if self.busy() && !self.closed.load(SeqCst) {
                    api.prevent_close();
                    self.emit(OPEN_EVENT, json!("close"));
                } else {
                    self.leave();
                }
            }
            WindowEvent::Destroyed => self.gone(),
            _ => {}
        }
    }

    /// The window closes now, whatever is open in it.
    pub fn close(self: &Arc<Self>) {
        self.closed.store(true, SeqCst);
        _ = self.window.close();
    }

    /// Full screen, or back. (On the main thread.)
    pub fn fill_screen(&self, on: bool) {
        if on == self.whole.load(SeqCst) {
            return;
        }
        // first: Windows tells about the new size while it is still changing it
        self.whole.store(on, SeqCst);
        if on {
            let b = system::fill_monitor(self.hwnd);
            self.whole.store(b.is_some(), SeqCst);
            *lock(&self.before) = b;
        } else {
            let b = lock(&self.before).take();
            if let Some(b) = b {
                system::back_from_full(self.hwnd, &b);
            }
        }
        self.dress();
        self.bump();
    }

    /// It looks closed at once; everything else happens behind the curtain.
    fn leave(self: &Arc<Self>) {
        self.going.store(true, SeqCst);
        self.keep_window_place();
        _ = self.window.hide();
        self.wanted.store(0, SeqCst);
        self.stop_film();
    }

    /// The process ends while this window is still open: off the screen, and what draws in it ends as it does with a window
    /// that was closed. (Else the next start opens its window over the remains of this one.)
    pub fn end(self: &Arc<Self>) {
        self.leave();
        self.end_stage();
    }

    fn end_stage(self: &Arc<Self>) {
        let me = self.clone();
        // the player needs a moment to end; the stage goes after it
        std::thread::spawn(move || {
            me.film_over();
            me.stage.send(Cmd::Quit);
        });
    }

    fn keep_window_place(&self) {
        let max = system::maximized(self.hwnd);
        if self.whole.load(SeqCst) || system::minimized(self.hwnd) {
            return;
        }
        let set = &self.state.settings;
        if max {
            // the place it goes back to stays
            if let Ok((x, y, a, b, _)) = serde_json::from_str::<(i32, i32, u32, u32, bool)>(&set.text("win_rect")) {
                set.put("win_rect", &json!(json!([x, y, a, b, true]).to_string()));
            }
        } else if let Some((x, y, wide, high)) = system::place(self.hwnd) {
            set.put("win_rect", &json!(json!([x, y, wide, high, false]).to_string()));
        }
    }

    fn gone(self: &Arc<Self>) {
        lock(&self.state.viewers).retain(|v| v.n != self.n);
        {
            let mut v = lock(&self.voice);
            v.over = true;
        }
        self.speak.notify_all();
        self.scan.fetch_add(1, SeqCst);
        lock(&self.session).watch = None;
        self.end_stage();
        self.state.kick();
        crate::update::window_closed(&self.state);
    }

    pub fn busy(&self) -> bool {
        lock(&self.desk).unsaved()
    }

    // -------------------------------------------------------------------------------------------- the stage

    pub fn factor(&self) -> f64 {
        system::factor(self.hwnd)
    }

    /// Puts the window's body and the stage where they belong at this size of the window.
    pub fn lay_out(&self, glide: bool) {
        let Some((_, _, wide, high)) = system::place(self.hwnd) else { return };
        let (s, k) = (*lock(&self.space), self.factor());
        let look = look::look(&self.state.settings);
        let full = self.whole.load(SeqCst);
        let r = |a: f64, b: f64, c: f64, d: f64| {
            let (x, y) = ((a * k).round(), (b * k).round());
            Rect { x, y, w: (wide as f64 - x - (c * k).round()).max(1.0), h: (high as f64 - y - (d * k).round()).max(1.0) }
        };
        self.stage.send(Cmd::Shell { at: r(s.edge, s.edge, s.edge, s.edge), radius: (s.round * k) as f32, ground: if full { [0; 3] } else { look.shell } });
        let insets = Insets { left: s.in_left * k, top: s.in_top * k, right: s.in_right * k, bottom: s.in_bottom * k };
        self.stage.send(Cmd::Space { frame: r(s.left, s.top, s.right, s.bottom), radius: (s.radius * k) as f32, insets, glide });
    }

    pub fn dress(&self) {
        let l = look::look(&self.state.settings);
        let full = self.whole.load(SeqCst);
        let checks = (self.state.settings.text("transparency") == "checks").then(|| if l.ground[0] > 128 { [[255; 3], [222; 3]] } else { [[62; 3], [84; 3]] });
        self.stage.send(Cmd::Look { ground: if full { [0; 3] } else { l.ground }, light: l.light.filter(|_| !full), checks, calm: self.state.calm.load(SeqCst) });
        self.lay_out(false);
    }

    /// What a picture is made for: the stage in device pixels.
    pub fn stage_size(&self) -> (u32, u32) {
        let (_, _, w, h) = system::place(self.hwnd).unwrap_or_default();
        (w.max(64), h.max(64))
    }

    fn monitor_changed(self: &Arc<Self>) {
        let new = system::screen(self.hwnd);
        let mut s = lock(&self.screen);
        if s.key() != new.key() {
            *s = new;
            drop(s);
            self.again(true);
        }
    }

    pub fn screen(&self) -> Screen {
        lock(&self.screen).clone()
    }

    /// What the stage tells, on the stage's own thread.
    fn seen(self: &Arc<Self>, e: Event) {
        match e {
            Event::View(s) => {
                let mut changed = false;
                if let Some(n) = lock(&self.session).now.as_mut().filter(|n| n.id == s.id) {
                    changed = n.view.is_none_or(|o| (o.at.w, o.at.h) != (s.at.w, s.at.h) || o.turned != s.turned);
                    n.view = Some(s);
                }
                let mut v = lock(&self.voice);
                v.view = Some(s);
                if changed {
                    v.size_at = Some(Instant::now() + Duration::from_millis(150));
                }
                v.part_at = Some(Instant::now() + Duration::from_millis(120));
                drop(v);
                self.speak.notify_all();
            }
            Event::Painted(id) => {
                if id == self.wanted() {
                    self.shown_now();
                }
            }
            Event::Lost => {
                self.state.loader.forget(None);
                self.again(false);
            }
        }
    }

    // -------------------------------------------------------------------------------------------- the page

    /// Something the page shows has changed.
    pub fn bump(&self) {
        lock(&self.voice).state = true;
        self.speak.notify_all();
    }

    pub fn tell_time(&self) {
        lock(&self.voice).time = true;
        self.speak.notify_all();
    }

    /// The page listens now.
    pub fn page_ready(self: &Arc<Self>) {
        self.page.store(true, SeqCst);
        self.bump();
        // whatever was drawn under the window while everything started, also by those who come a little later
        let me = Arc::downgrade(self);
        std::thread::spawn(move || {
            for wait in [0, 700, 2000, 5000] {
                std::thread::sleep(Duration::from_millis(wait));
                // (a closed window's number may belong to another one by now)
                let Some(v) = me.upgrade().filter(|v| v.state.all_viewers().iter().any(|o| o.n == v.n)) else { return };
                app_shell::clear::wipe(v.hwnd);
            }
        });
    }

    /// Tells the page what is new, all of it together and never faster than a screen draws.
    fn voice(self: Arc<Self>) {
        let mut time_at = Instant::now();
        loop {
            let (state, view, time);
            {
                let mut v = lock(&self.voice);
                loop {
                    if v.over {
                        return;
                    }
                    let now = Instant::now();
                    let due = |t: Option<Instant>| t.is_some_and(|t| t <= now);
                    if v.state || v.view.is_some() || v.time && now >= time_at || due(v.size_at) || due(v.part_at) {
                        break;
                    }
                    let next = [v.size_at, v.part_at, v.time.then_some(time_at)].into_iter().flatten().min();
                    let wait = next.map_or(Duration::from_secs(3600), |t| t.saturating_duration_since(now) + Duration::from_millis(1));
                    v = self.speak.wait_timeout(v, wait).unwrap_or_else(|e| e.into_inner()).0;
                }
                let now = Instant::now();
                (state, view, time) = (std::mem::take(&mut v.state), v.view.take(), v.time && now >= time_at);
                if time {
                    v.time = false;
                    time_at = now + Duration::from_millis(33);
                }
                let due = |t: &mut Option<Instant>| t.is_some_and(|x| x <= now).then(|| *t = None).is_some();
                let (size, part) = (due(&mut v.size_at), due(&mut v.part_at));
                drop(v);
                if size {
                    self.film_size();
                }
                if part {
                    self.sharpen();
                }
            }
            if self.page.load(SeqCst) {
                if state {
                    self.emit(STATE_EVENT, self.describe());
                }
                if let Some(s) = view {
                    self.emit(VIEW_EVENT, self.view_json(&s));
                }
                if time && let Some(t) = self.film_time() {
                    self.emit(TIME_EVENT, json!(t));
                }
            }
            std::thread::sleep(Duration::from_millis(7));
        }
    }

    fn view_json(&self, s: &Shown) -> Value {
        let k = self.factor();
        json!({ "id": s.id, "scale": s.scale, "fit": s.fit, "mode": s.mode, "place": s.place, "moving": s.moving, "canPan": s.can_pan, "turned": s.turned, "x": s.at.x / k, "y": s.at.y / k, "w": s.at.w / k, "h": s.at.h / k })
    }

    pub fn describe(&self) -> Value {
        let film = self.film_state();
        let desk = lock(&self.desk).describe();
        let s = lock(&self.session);
        let star = s.now.as_ref().is_some_and(|n| lock(&self.state.favorites).contains(&n.item.path));
        let now = s.now.as_ref().map(|n| {
            let r = n.ready.as_deref();
            json!({
                "id": n.id, "path": paths::display(&n.item.path), "name": n.item.name(), "folder": n.item.path.parent().map(paths::name), "kind": n.item.kind, "size": n.item.size, "modified": n.item.modified, "taken": n.item.taken,
                "full": r.map(|r| r.full), "format": r.map(|r| r.format), "quick": r.is_none_or(|r| r.quick), "torn": r.is_some_and(|r| r.torn), "pages": r.map_or(1, |r| r.pages), "page": n.page, "moves": r.is_some_and(|r| r.may_move), "hdr": r.is_some_and(|r| r.hdr),
                "vector": r.is_some_and(|r| r.drawing.is_some()), "error": n.error, "live": n.live.is_some(), "pair": n.item.live.is_some(), "slow": r.is_none() && n.error.is_none() && n.asked.elapsed() > Duration::from_millis(350),
                "view": n.view.map(|v| self.view_json(&v)),
            })
        });
        json!({
            "now": now, "star": star, "index": s.at, "count": s.items.len(), "all": s.all.len(), "listRev": s.list_rev, "source": match s.source { Source::Folder => "folder", Source::Files => "files", Source::Stars => "stars" },
            "folder": s.folder.as_deref().map(paths::display), "order": s.order.map(|o| o.key()), "fromExplorer": s.from_explorer, "film": film, "desk": desk,
            "undo": lock(&self.state.undo).last().map(|u| u.describe()), "max": system::maximized(self.hwnd), "full": self.whole.load(SeqCst), "focus": system::in_front(self.hwnd), "factor": self.factor(),
        })
    }

    /// The list for the strip and the gallery: rows of [name, kind, size, modified, film beside it, favourite], and the folder.
    pub fn list_json(&self) -> Value {
        let (items, rev, source, folder) = {
            let s = lock(&self.session);
            (s.items.clone(), s.list_rev, s.source, s.folder.clone())
        };
        let stars = lock(&self.state.favorites).among(items.iter().map(|i| i.path.as_path()));
        let whole = source != Source::Folder;
        let rows: Vec<Value> = items
            .iter()
            .map(|i| json!([if whole { i.path.display().to_string() } else { i.name() }, i.kind, i.size, i.taken.unwrap_or(i.modified), i.live.is_some(), stars.contains(&i.path), i.modified]))
            .collect();
        json!({ "rev": rev, "folder": folder, "rows": rows })
    }

    pub fn setting_changed(self: &Arc<Self>, key: &str) {
        match key {
            "theme" | "design" | "transparency" | "" => self.dress(),
            "sort_by" | "sort_fallback" => self.rescan(true),
            "favorites_only" => self.sieve(),
            _ => {}
        }
        self.bump();
    }

    fn dropped(self: &Arc<Self>, d: &tauri::DragDropEvent) {
        match d {
            tauri::DragDropEvent::Enter { paths, .. } => self.emit(DROP_EVENT, json!(paths.len())),
            tauri::DragDropEvent::Leave => self.emit(DROP_EVENT, json!(0)),
            tauri::DragDropEvent::Drop { paths, .. } => {
                self.emit(DROP_EVENT, json!(0));
                // after the drop is over, or Explorer hangs as long as we load
                let (me, paths) = (self.clone(), paths.clone());
                std::thread::spawn(move || {
                    if me.busy() {
                        me.emit(OPEN_EVENT, json!({ "ask": "leave", "paths": paths }));
                    } else {
                        me.open(paths, true);
                    }
                });
            }
            _ => {}
        }
    }

    // -------------------------------------------------------------------------------------------- opening

    pub fn is_empty(&self) -> bool {
        lock(&self.session).now.is_none()
    }

    pub fn wanted(&self) -> u64 {
        self.wanted.load(SeqCst)
    }

    /// Files or folders from outside: the command line, Explorer, a drop, a dialog.
    pub fn open(self: &Arc<Self>, given: Vec<PathBuf>, keep: bool) {
        let given: Vec<PathBuf> = given.into_iter().map(|p| std::path::absolute(&p).unwrap_or(p)).collect();
        let files: Vec<PathBuf> = given.iter().filter(|p| p.is_file()).cloned().collect();
        if files.len() > 1 {
            return self.open_files(files, Source::Files);
        }
        match given.into_iter().find(|p| p.exists()) {
            Some(p) if p.is_dir() => self.open_folder(p),
            Some(p) => self.open_file(p),
            None if keep => {}
            None => self.bump(),
        }
    }

    fn open_file(self: &Arc<Self>, path: PathBuf) {
        let path = list::real_name(path);
        // the film of a Live Photo is shown as its photo
        let path = list::still_of(&path).unwrap_or(path);
        let Ok(item) = list::single(&path) else { return };
        let supported = kinds::of(&path).is_some();
        {
            let mut s = lock(&self.session);
            let folder = path.parent().map(Path::to_path_buf);
            let known = s.source == Source::Folder && s.folder == folder;
            if known && let Some(i) = list::position(&s.items, &path) {
                s.at = Some(i);
            } else {
                s.watch = None;
                *s = Session { folder, at: None, list_rev: s.list_rev + 1, way: 1, now: s.now.take(), ..Session::default() };
            }
        }
        self.state.settings.add_recent(&path);
        if !supported {
            // the name says nothing: the first bytes may
            log::info!("a file without a known name is tried as a picture");
        }
        self.show(item, false, false);
        self.rescan(true);
    }

    fn open_folder(self: &Arc<Self>, folder: PathBuf) {
        {
            let mut s = lock(&self.session);
            *s = Session { folder: Some(folder), list_rev: s.list_rev + 1, way: 1, now: s.now.take(), ..Session::default() };
        }
        self.rescan(true);
    }

    pub fn open_files(self: &Arc<Self>, files: Vec<PathBuf>, source: Source) {
        let items: Vec<Item> = files.iter().filter(|p| kinds::of(p).is_some()).filter_map(|p| list::single(p).ok()).collect();
        if items.is_empty() {
            if let Some(p) = files.into_iter().next() {
                return self.open_file(p);
            }
            self.say(json!({ "key": "nothing_to_show" }));
            return;
        }
        let first = items[0].clone();
        {
            let mut s = lock(&self.session);
            self.scan.fetch_add(1, SeqCst);
            let l = Arc::new(items);
            *s = Session { all: l.clone(), items: l, at: Some(0), source, list_rev: s.list_rev + 1, way: 1, now: s.now.take(), ..Session::default() };
        }
        self.show(first, false, false);
    }

    pub fn open_stars(self: &Arc<Self>) {
        let l: Vec<PathBuf> = lock(&self.state.favorites).all().into_iter().filter(|p| paths::is_remote(p) || p.exists()).collect();
        if l.is_empty() {
            self.say(json!({ "key": "no_stars" }));
        } else {
            self.open_files(l, Source::Stars);
        }
    }

    /// The start page.
    pub fn close_file(self: &Arc<Self>) {
        self.wanted.store(0, SeqCst);
        self.stop_film();
        self.stage.send(Cmd::Clear);
        lock(&self.session).now = None;
        self.bump();
    }

    // -------------------------------------------------------------------------------------------- the folder

    /// Reads the folder again, in the background. `ask`: the order, too (else the list must not jump because an Explorer window
    /// was closed meanwhile).
    pub fn rescan(self: &Arc<Self>, ask: bool) {
        let (folder, source) = {
            let s = lock(&self.session);
            (s.folder.clone(), s.source)
        };
        let (Some(folder), Source::Folder) = (folder, source) else { return };
        let mine = self.scan.fetch_add(1, SeqCst) + 1;
        let me = self.clone();
        _ = std::thread::Builder::new().name("scan".into()).spawn(move || me.scan(&folder, mine, ask));
    }

    fn scan(self: Arc<Self>, folder: &Path, mine: u64, ask: bool) {
        let wanted = || self.scan.load(SeqCst) == mine;
        let mut items = match list::scan(folder) {
            Ok(i) => i,
            Err(e) => {
                log::warn!("the folder could not be read: {e}");
                return;
            }
        };
        let set = &self.state.settings;
        let fallback = Sort::parse(&set.text("sort_fallback")).unwrap_or(Sort::DateAsc);
        let choice = Choice::parse(&set.text("sort_by"));
        let (mut by, mut explorer) = (Some(fallback), false);
        match choice {
            Choice::Fixed(s) => by = Some(s),
            Choice::Explorer if ask => match folder::explorer_order(folder) {
                Some(Order::By(s)) => (by, explorer) = (Some(s), true),
                Some(Order::Names(n)) => {
                    folder::like_names(&mut items, &n);
                    (by, explorer) = (None, true);
                }
                None => {}
            },
            Choice::Explorer => {
                let s = lock(&self.session);
                (by, explorer) = (s.order.or(by), s.from_explorer);
                if s.order.is_none() && s.from_explorer {
                    let n: Vec<String> = s.all.iter().map(Item::name).collect();
                    folder::like_names(&mut items, &n);
                    by = None;
                }
            }
        }
        // the dates that are known already
        {
            let s = lock(&self.session);
            let old: std::collections::HashMap<&Path, &Item> = s.all.iter().map(|i| (i.path.as_path(), i)).collect();
            for i in items.iter_mut() {
                if let Some(o) = old.get(i.path.as_path()).filter(|o| o.modified == i.modified) {
                    i.taken = o.taken;
                }
            }
        }
        if let Some(by) = by {
            list::order(&mut items, by);
        }
        if !wanted() {
            return;
        }
        self.take_list(items.clone(), by, explorer);
        {
            let mut s = lock(&self.session);
            if s.watch.is_none() && s.folder.as_deref() == Some(folder) {
                let me = Arc::downgrade(&self);
                s.watch = Watch::new(folder.to_path_buf(), move || {
                    if let Some(v) = me.upgrade() {
                        v.rescan(false);
                    }
                });
            }
        }
        // the second look: when the photos were taken. The first picture goes before.
        if by.is_none_or(|b| b.by_date()) && items.len() <= MOST_DATES {
            let t = Instant::now();
            while wanted() && t.elapsed() < Duration::from_millis(2500) && !self.settled() {
                std::thread::sleep(Duration::from_millis(30));
            }
            let before: Vec<Option<i64>> = items.iter().map(|i| i.taken).collect();
            if folder::dates(&mut items, &wanted) && wanted() && items.iter().map(|i| i.taken).ne(before) {
                if let Some(by) = by {
                    list::order(&mut items, by);
                }
                self.take_list(items, by, explorer);
            }
        }
    }

    /// The picture is on the screen, or will never be.
    fn settled(&self) -> bool {
        lock(&self.session).now.as_ref().is_none_or(|n| n.error.is_some() || n.ready.as_ref().is_some_and(|r| !r.quick)) || lock(&self.reel).now.as_ref().is_some_and(|f| f.seen)
    }

    fn take_list(self: &Arc<Self>, items: Vec<Item>, by: Option<Sort>, explorer: bool) {
        let mut changed = None;
        let mut next = None;
        // asked before the lock: a drive that went away answers after many seconds
        let shown = lock(&self.session).now.as_ref().map(|n| n.item.path.clone());
        let lost = shown.filter(|p| list::position(&items, p).is_none() && !p.exists());
        {
            let mut guard = lock(&self.session);
            let s = &mut *guard;
            (s.order, s.from_explorer) = (by, explorer);
            let old = s.items.clone();
            s.all = Arc::new(items);
            s.items = self.sieved(s);
            s.list_rev += 1;
            match s.now.as_mut() {
                Some(n) => {
                    let at = list::position(&s.items, &n.item.path);
                    match at {
                        Some(i) => {
                            let new = s.items[i].clone();
                            if (new.size, new.modified) != (n.item.size, n.item.modified) {
                                changed = Some(new.clone());
                            }
                            if n.live.is_none() && let Some(f) = &new.live {
                                n.live = Some(motion::Film { at: Where::File(f.clone()), source: "apple" });
                            }
                            n.item = new;
                            s.at = Some(i);
                        }
                        // gone from the folder: the next one that is still there
                        None if lost.as_ref() == Some(&n.item.path) => {
                            next = Some(s.at.and_then(|at| list::after_change(&old, at, &s.items)).map(|i| s.items[i].clone()));
                        }
                        // not a favourite, or a file with an unknown name: it stays until the user leaves it
                        None => s.at = None,
                    }
                }
                None => next = Some(s.items.first().cloned()),
            }
        }
        if let Some(i) = changed {
            if !self.busy() {
                self.state.loader.forget(Some(&i.path));
                self.show(i, true, false);
            }
        } else if let Some(n) = next {
            match n {
                Some(i) => self.show(i, false, false),
                None => self.close_file(),
            }
        }
        self.bump();
        self.look_ahead();
    }

    fn sieved(&self, s: &Session) -> Arc<Vec<Item>> {
        if s.source != Source::Folder || !self.state.settings.flag("favorites_only") {
            return s.all.clone();
        }
        let stars = lock(&self.state.favorites).among(s.all.iter().map(|i| i.path.as_path()));
        Arc::new(s.all.iter().filter(|i| stars.contains(&i.path)).cloned().collect())
    }

    /// Only the favourites, or everything again.
    pub fn sieve(self: &Arc<Self>) {
        {
            let mut s = lock(&self.session);
            s.items = self.sieved(&s);
            s.at = s.now.as_ref().and_then(|n| list::position(&s.items, &n.item.path));
            s.list_rev += 1;
        }
        self.bump();
        self.look_ahead();
    }

    /// These files go: the next one is shown before anything is done to them, so nobody waits for the disk.
    pub fn take_out(self: &Arc<Self>, gone: &[Item]) {
        let is_gone = |i: &Item| gone.iter().any(|g| g.path == i.path);
        let next = {
            let mut s = lock(&self.session);
            // a scan that runs has seen them still
            self.scan.fetch_add(1, SeqCst);
            let shown = s.now.as_ref().is_some_and(|n| is_gone(&n.item));
            let at = s.at.unwrap_or(0);
            // the next one that stays, or the last before them
            let next = s.items.iter().skip(at).chain(s.items.iter().take(at).rev()).find(|i| !is_gone(i)).cloned();
            s.all = Arc::new(s.all.iter().filter(|i| !is_gone(i)).cloned().collect());
            s.items = Arc::new(s.items.iter().filter(|i| !is_gone(i)).cloned().collect());
            s.list_rev += 1;
            if shown {
                s.at = next.as_ref().and_then(|n| list::position(&s.items, &n.path));
                Some(next)
            } else {
                s.at = s.now.as_ref().and_then(|n| list::position(&s.items, &n.item.path));
                None
            }
        };
        match next {
            Some(Some(i)) => self.show(i, false, true),
            Some(None) => self.close_file(),
            None => self.bump(),
        }
    }

    /// A file came back: it is shown, in its folder.
    pub fn found_again(self: &Arc<Self>, path: &Path) {
        let here = lock(&self.session).folder.as_deref().is_some_and(|f| path.parent().is_some_and(|p| paths::same(p, f)));
        let empty = self.is_empty();
        if here || empty {
            self.open_file(path.to_path_buf());
        } else {
            self.rescan(false);
        }
    }

    /// The file that is shown, or another one of the list, has a new name.
    pub fn now_named(self: &Arc<Self>, from: &Path, to: &Path) {
        let shown = lock(&self.session).now.as_ref().is_some_and(|n| n.item.path == from);
        if shown {
            let new = list::single(to).ok();
            {
                let mut s = lock(&self.session);
                self.scan.fetch_add(1, SeqCst);
                let swap = |l: &Arc<Vec<Item>>| Arc::new(l.iter().map(|i| if i.path == from { new.clone().unwrap_or_else(|| i.clone()) } else { i.clone() }).collect::<Vec<_>>());
                (s.all, s.items) = (swap(&s.all), swap(&s.items));
                s.list_rev += 1;
                if let (Some(n), Some(i)) = (s.now.as_mut(), new) {
                    n.item = i;
                }
            }
            _ = self.window.set_title(&format!("{} — Lumina", paths::name(to)));
            if lock(&self.session).now.as_ref().is_some_and(|n| n.item.kind.is_film()) {
                self.again(true);
            }
        }
        self.bump();
        self.rescan(false);
    }

    /// The favourites changed. One that is none any more stays in the list until the next one is shown.
    pub fn starred(self: &Arc<Self>) {
        {
            let mut s = lock(&self.session);
            s.list_rev += 1;
        }
        self.bump();
    }

    // -------------------------------------------------------------------------------------------- going

    /// `by`: how many files on. False: there is nothing in that direction.
    pub fn go(self: &Arc<Self>, by: i32, round: bool, fast: bool) -> bool {
        let next = {
            let mut s = lock(&self.session);
            s.way = if by < 0 { -1 } else { 1 };
            let len = s.items.len();
            let to = match s.at {
                Some(at) => list::step(len, at, by, round || self.state.settings.flag("wrap")),
                // standing on a file outside the list: its neighbour by the place it would have
                None => (len > 0).then(|| {
                    let at = s.now.as_ref().and_then(|n| list::position(&s.all, &n.item.path)).unwrap_or(0);
                    let near = |i: &Item| list::position(&s.all, &i.path).unwrap_or(0);
                    if by > 0 { s.items.iter().position(|i| near(i) > at).unwrap_or(len - 1) } else { s.items.iter().rposition(|i| near(i) < at).unwrap_or(0) }
                }),
            };
            to.map(|i| (i, s.items[i].clone()))
        };
        let Some((i, item)) = next else { return false };
        self.go_to(i, item, fast);
        true
    }

    pub fn go_index(self: &Arc<Self>, i: usize) -> bool {
        let item = {
            let mut s = lock(&self.session);
            s.way = if s.at.is_some_and(|a| i < a) { -1 } else { 1 };
            s.items.get(i).cloned()
        };
        item.map(|item| self.go_to(i, item, false)).is_some()
    }

    fn go_to(self: &Arc<Self>, i: usize, item: Item, fast: bool) {
        lock(&self.session).at = Some(i);
        self.show_browsed(item, fast);
    }

    fn show_browsed(self: &Arc<Self>, item: Item, fast: bool) {
        self.show_as(item, false, fast, true);
    }

    pub fn show(self: &Arc<Self>, item: Item, keep_view: bool, fast: bool) {
        self.show_as(item, keep_view, fast, false);
    }

    /// The same file again: it changed, or the picture was lost.
    pub fn again(self: &Arc<Self>, keep_view: bool) {
        let item = lock(&self.session).now.as_ref().map(|n| n.item.clone());
        if let Some(i) = item {
            self.show(i, keep_view, true);
        }
    }

    fn show_as(self: &Arc<Self>, item: Item, keep_view: bool, fast: bool, browsing: bool) {
        let id = NEXT_PICTURE.fetch_add(1, SeqCst);
        self.wanted.store(id, SeqCst);
        self.stop_film();
        lock(&self.desk).left(&item.path);
        {
            let mut s = lock(&self.session);
            let live = item.live.clone().map(|f| motion::Film { at: Where::File(f), source: "apple" });
            s.now = Some(Now { id, item: item.clone(), ready: None, error: None, view: None, live, page: 0, came_by_browsing: browsing, asked: Instant::now() });
        }
        _ = self.window.set_title(&format!("{} — Lumina", item.name()));
        self.bump();
        if item.kind.is_film() {
            let from = self.film_from(&item);
            let paused = !self.state.settings.flag("autoplay_once");
            self.play(Start { show: id, at: Where::File(item.path.clone()), path: item.path.clone(), live: false, paused, from, browsing, turned: 0 });
            self.slow_after(id);
            return;
        }
        let screen = self.screen();
        let keep = keep_view || self.state.settings.flag("keep_zoom");
        let fade = self.state.fade(if fast { 0 } else { 140 });
        if let Some(r) = self.state.loader.at_hand(&Key::of(&item, &screen)) {
            self.put(id, &r, keep, fade);
            return;
        }
        self.slow_after(id);
        let me = self.clone();
        let it = item.clone();
        let sc = screen.clone();
        // the whole picture and, where that takes long, a quick one before it
        self.state.pool.now(move || {
            if me.wanted() == id && let Some(r) = me.state.loader.quick(&it, me.stage_size(), &sc) {
                me.put(id, &r, keep, fade);
            }
        });
        let me = self.clone();
        self.state.pool.now(move || {
            if me.wanted() != id {
                return;
            }
            match me.state.loader.whole(&item, &screen, &|| me.wanted() == id) {
                Ok(r) => me.put(id, &r, keep, fade),
                Err(lu_image::Error::Stopped) => {}
                Err(e) => {
                    if me.wanted() == id {
                        me.stage.send(Cmd::Clear);
                        me.fail(e.code(), &e.to_string());
                    }
                }
            }
        });
    }

    /// A picture that takes long: the old one must not stay under the new name.
    fn slow_after(self: &Arc<Self>, id: u64) {
        let me = self.clone();
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(400));
            if me.wanted() != id {
                return;
            }
            let empty = lock(&me.session).now.as_ref().is_some_and(|n| n.ready.is_none() && n.error.is_none()) && !lock(&me.reel).now.as_ref().is_some_and(|f| f.seen);
            if empty {
                me.stage.send(Cmd::Clear);
                me.bump();
            }
        });
    }

    /// A picture is ready: the first one is shown, a better one takes its place.
    fn put(self: &Arc<Self>, id: u64, r: &Arc<Ready>, keep_view: bool, fade: Duration) {
        let first = {
            let mut s = lock(&self.session);
            let Some(n) = s.now.as_mut().filter(|n| n.id == id && self.wanted() == id) else { return };
            // the whole one was faster than the quick one
            if r.quick && n.ready.is_some() {
                return;
            }
            let first = n.ready.is_none();
            n.ready = Some(r.clone());
            n.error = None;
            if n.live.is_none() {
                n.live = r.film.clone();
            }
            first
        };
        if first {
            self.stage.send(Cmd::Show(Show { id, sheet: Some(r.sheet.clone()), turn: r.turn, full: r.full, mode: self.start_mode(), keep_view, fade }));
        } else {
            self.stage.send(Cmd::Refine { id, sheet: r.sheet.clone(), turn: r.turn });
        }
        self.bump();
        if !r.quick {
            self.after_whole(id);
        }
    }

    pub fn fail(&self, code: &str, why: &str) {
        if let Some(n) = lock(&self.session).now.as_mut() {
            n.error = Some((code.into(), why.into()));
        }
        self.bump();
    }

    /// Called when the first pixels are on the screen.
    pub fn shown_now(self: &Arc<Self>) {
        self.look_ahead();
    }

    /// The picture is complete: what belongs to it.
    fn after_whole(self: &Arc<Self>, id: u64) {
        let me = self.clone();
        self.state.pool.now(move || me.complete(id));
    }

    fn complete(self: &Arc<Self>, id: u64) {
        let Some((item, had, moves)) = lock(&self.session).now.as_ref().filter(|n| n.id == id).map(|n| (n.item.clone(), n.live.clone(), n.ready.as_ref().is_some_and(|r| r.may_move))) else { return };
        if moves {
            self.animate(id, &item);
            return;
        }
        let film = had.or_else(|| {
            motion::of(&item.path).or_else(|| {
                // the film may have another name and only the same number inside
                let mut seen = Default::default();
                motion::by_id(&item.path, &list::films_of(&item.path), &mut seen)
            })
        });
        let Some(film) = film else { return };
        {
            let mut s = lock(&self.session);
            let Some(n) = s.now.as_mut().filter(|n| n.id == id) else { return };
            n.live = Some(film);
        }
        self.bump();
        if self.state.settings.flag("autoplay_once") && !lock(&self.desk).open() {
            self.play_live(id);
        }
    }

    /// The moving part of the photo that is shown, once. True: it runs.
    pub fn play_live(self: &Arc<Self>, id: u64) -> bool {
        let Some((film, path, turned)) = lock(&self.session).now.as_ref().filter(|n| n.id == id).and_then(|n| Some((n.live.clone()?, n.item.path.clone(), n.view.map_or(0, |v| v.turned)))) else { return false };
        self.play(Start { show: id, at: film.at, path, live: true, paused: false, from: 0.0, browsing: false, turned: turned as u16 * 90 });
        true
    }

    /// An animated GIF or WebP runs until another picture is wanted.
    fn animate(self: &Arc<Self>, id: u64, item: &Item) {
        let me = self.clone();
        let (path, screen) = (item.path.clone(), self.screen());
        _ = std::thread::Builder::new().name("movie".into()).spawn(move || {
            let Ok(bytes) = lu_image::decode::read(&path) else { return };
            let Some(mut m) = lu_image::movie::Movie::new(Arc::new(bytes), screen) else { return };
            let mut next = Instant::now();
            while me.wanted() == id {
                let Ok(Some((p, ms))) = m.frame() else { return };
                let Ok(sheet) = lu_canvas::Gpu::shared().and_then(|g| g.upload_plain(&p)) else { return };
                let now = Instant::now();
                if next > now {
                    std::thread::sleep(next - now);
                } else {
                    next = now;
                }
                while me.wanted() == id && (me.hidden.load(SeqCst) || system::minimized(me.hwnd)) {
                    std::thread::sleep(Duration::from_millis(200));
                    next = Instant::now();
                }
                if me.wanted() == id {
                    me.stage.send(Cmd::Refine { id, sheet: Arc::new(sheet), turn: Default::default() });
                }
                next += Duration::from_millis(ms as u64);
            }
        });
    }

    /// Another page of a TIFF, an icon or a PDF-like file.
    pub fn turn_page(self: &Arc<Self>, to: u32) {
        let Some((id, path)) = lock(&self.session).now.as_mut().filter(|n| n.ready.as_ref().is_some_and(|r| to < r.pages && !r.may_move)).map(|n| {
            n.page = to;
            (n.id, n.item.path.clone())
        }) else {
            return;
        };
        let (me, screen) = (self.clone(), self.screen());
        self.bump();
        self.state.pool.now(move || {
            let page = lu_image::decode::read(&path).and_then(|b| lu_image::movie::page(&b, to, &screen));
            let still = || lock(&me.session).now.as_ref().is_some_and(|n| n.id == id && n.page == to);
            match page {
                Ok(p) if still() => {
                    if let Ok(sheet) = lu_canvas::Gpu::shared().and_then(|g| g.upload(&p)) {
                        me.stage.send(Cmd::Show(Show { id, full: (sheet.w, sheet.h), sheet: Some(Arc::new(sheet)), turn: Default::default(), mode: me.start_mode(), keep_view: false, fade: me.state.fade(120) }));
                    }
                }
                Err(e) if still() => me.say(json!({ "key": "page_failed", "arg": e.to_string(), "kind": "error" })),
                _ => {}
            }
        });
    }

    /// Makes the neighbours ready.
    fn look_ahead(self: &Arc<Self>) {
        if !self.settled() {
            return;
        }
        let screen = self.screen();
        let next: Vec<Item> = {
            let s = lock(&self.session);
            let Some(at) = s.at else { return };
            let way = if s.way < 0 { -1 } else { 1 };
            [way, 2 * way, -way].iter().filter_map(|d| s.items.get(usize::try_from(at as i64 + *d as i64).ok()?)).filter(|i| !i.kind.is_film()).cloned().collect()
        };
        let id = self.wanted();
        let jobs = next
            .into_iter()
            .map(|i| {
                let (me, screen) = (self.clone(), screen.clone());
                Box::new(move || {
                    if me.wanted() == id {
                        _ = me.state.loader.whole(&i, &screen, &|| true);
                    }
                }) as Box<dyn FnOnce() + Send>
            })
            .collect();
        self.state.pool.later(jobs);
    }

    /// A drawing is drawn again as sharp as the screen, but only the part of it that is seen.
    fn sharpen(self: &Arc<Self>) {
        let Some((id, drawing, v, sheet_w, sheet_h)) = lock(&self.session).now.as_ref().and_then(|n| {
            let r = n.ready.as_ref()?;
            Some((n.id, r.drawing.clone()?, n.view?, r.sheet.w as f64, r.sheet.h as f64))
        }) else {
            return;
        };
        if v.moving || v.turned != 0 {
            return;
        }
        if v.at.w <= sheet_w * 1.05 && v.at.h <= sheet_h * 1.05 {
            self.stage.send(Cmd::Part { id, part: None });
            return;
        }
        let me = self.clone();
        self.state.pool.now(move || {
            let (w, h) = me.stage_size();
            // what is seen, and a little around it for the next step
            let cut = |from: f64, len: f64, all: f64| {
                let m = all * 0.15;
                (((-from - m) / len).clamp(0.0, 1.0), ((all - from + m) / len).clamp(0.0, 1.0))
            };
            let ((x0, x1), (y0, y1)) = (cut(v.at.x, v.at.w, w as f64), cut(v.at.y, v.at.h, h as f64));
            if x1 <= x0 || y1 <= y0 {
                return;
            }
            let (pw, ph) = (((x1 - x0) * v.at.w).round(), ((y1 - y0) * v.at.h).round());
            let k = (16e6 / (pw * ph)).sqrt().min(1.0);
            let same = || lock(&me.session).now.as_ref().is_some_and(|n| n.id == id && n.view.is_some_and(|o| o.at == v.at));
            if !same() {
                return;
            }
            if let Ok(p) = drawing.part((x0, y0, x1 - x0, y1 - y0), (pw * k) as u32, (ph * k) as u32)
                && let Ok(s) = lu_canvas::Gpu::shared().and_then(|g| g.upload_plain(&p))
                && lock(&me.session).now.as_ref().is_some_and(|n| n.id == id)
            {
                me.stage.send(Cmd::Part { id, part: Some((Arc::new(s), Rect { x: x0, y: y0, w: x1 - x0, h: y1 - y0 })) });
            }
        });
    }

    /// The slide show waits for this.
    pub fn film_ended(&self) {
        self.emit("lu://film-ended", Value::Null);
    }

    /// The item that is shown.
    pub fn current(&self) -> Option<Item> {
        lock(&self.session).now.as_ref().map(|n| n.item.clone())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_maximised_window_has_no_edge() {
        let s = whole(Space::default());
        assert_eq!((s.left, s.top, s.radius, s.edge, s.round), (0.0, 0.0, 0.0, 0.0, 0.0));
        assert_eq!(s.in_bottom, Space::default().in_bottom);
        // a stage that lies inside the window keeps its corners
        let well = whole(Space { left: 22.0, top: 58.0, radius: 12.0, ..Space::default() });
        assert_eq!((well.left, well.top, well.radius), (12.0, 48.0, 12.0));
    }

    #[test]
    fn a_space_of_an_older_version_is_filled_up() {
        let s: Space = serde_json::from_str(r#"{"left":5}"#).unwrap();
        assert_eq!((s.left, s.top), (5.0, Space::default().top));
    }

    /// Tauri answers questions about a window on the main thread only, and the asker waits. With a lock in the hand that is the end:
    /// the main thread waits for the lock. So nothing here asks; `system` knows it all.
    #[test]
    fn nobody_asks_the_main_thread() {
        let asks = [".is_fullscreen(", ".is_maximized(", ".is_minimized(", ".is_focused(", ".is_visible(", ".inner_size(", ".outer_size(", ".inner_position(", ".outer_position(", ".scale_factor(", ".hwnd("];
        for (name, text) in [("viewer.rs", include_str!("viewer.rs")), ("commands.rs", include_str!("commands.rs")), ("film.rs", include_str!("film.rs")), ("edit.rs", include_str!("edit.rs")), ("load.rs", include_str!("load.rs"))] {
            let text = text.split("#[cfg(test)]").next().unwrap();
            // a window is made on the main thread: there it may
            let text = match (text.find("pub fn create("), text.find("fn whole(")) {
                (Some(a), Some(b)) => format!("{}{}", &text[..a], &text[b..]),
                _ => text.to_string(),
            };
            for a in asks {
                assert!(!text.contains(a), "{name}: {a}");
            }
        }
    }
}
