//! Films, by libmpv. `Player` draws into a swap chain of its own, which the stage shows like any other surface; `Peek` fetches
//! single frames for posters and for the preview above the seek bar.
//!
//! The library is big (117 MB) and only loaded when the first film appears.
use std::{
    collections::HashMap,
    ffi::{CStr, CString, c_char, c_int, c_void},
    fs::File,
    io::{Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    ptr::{null, null_mut},
    sync::{
        Arc, Mutex, OnceLock,
        atomic::{AtomicBool, AtomicU64, Ordering::SeqCst},
    },
    time::{Duration, Instant},
};

use lu_image::{Pixels, motion::Where};
use windows::core::{IUnknown, Interface};

use crate::stage::Surface;

type Handle = *mut c_void;

#[repr(C)]
struct RawEvent {
    id: c_int,
    error: c_int,
    userdata: u64,
    data: *mut c_void,
}

#[repr(C)]
struct RawProperty {
    name: *const c_char,
    format: c_int,
    data: *mut c_void,
}

#[repr(C)]
struct RawEnd {
    reason: c_int,
    error: c_int,
    entry: i64,
    insert_id: i64,
    inserted: c_int,
}

#[repr(C)]
#[derive(Clone, Copy)]
union NodeValue {
    text: *mut c_char,
    flag: c_int,
    int: i64,
    double: f64,
    list: *mut NodeList,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Node {
    u: NodeValue,
    format: c_int,
}

#[repr(C)]
struct NodeList {
    num: c_int,
    values: *mut Node,
    keys: *mut *mut c_char,
}

#[repr(C)]
struct StreamInfo {
    cookie: *mut c_void,
    read: Option<unsafe extern "C" fn(*mut c_void, *mut c_char, u64) -> i64>,
    seek: Option<unsafe extern "C" fn(*mut c_void, i64) -> i64>,
    size: Option<unsafe extern "C" fn(*mut c_void) -> i64>,
    close: Option<unsafe extern "C" fn(*mut c_void)>,
    cancel: Option<unsafe extern "C" fn(*mut c_void)>,
}

#[repr(C)]
struct RenderParam {
    kind: c_int,
    data: *mut c_void,
}

const TEXT: c_int = 1;
const FLAG: c_int = 3;
const INT: c_int = 4;
const DOUBLE: c_int = 5;
const MAP: c_int = 8;

const EV_SHUTDOWN: c_int = 1;
const EV_START: c_int = 6;
const EV_END: c_int = 7;
const EV_LOADED: c_int = 8;
const EV_RECONFIG: c_int = 17;
const EV_RESTART: c_int = 21;
const EV_PROPERTY: c_int = 22;

const ERR_LOADING: c_int = -13;

macro_rules! lib {
    ($($name:ident: fn($($a:ty),*) $(-> $r:ty)?;)*) => {
        #[allow(non_snake_case)]
        struct Lib { $($name: unsafe extern "C" fn($($a),*) $(-> $r)?,)* _lib: libloading::Library }
        impl Lib {
            unsafe fn open(path: &Path) -> Result<Lib, String> {
                // SAFETY: the types are those of mpv/client.h, render.h and stream_cb.h of API version 2.
                unsafe {
                    let lib = libloading::Library::new(path).map_err(|e| e.to_string())?;
                    Ok(Lib { $($name: *lib.get(concat!("mpv_", stringify!($name), "\0").as_bytes()).map_err(|e| e.to_string())?,)* _lib: lib })
                }
            }
        }
    };
}

lib! {
    create: fn() -> Handle;
    initialize: fn(Handle) -> c_int;
    terminate_destroy: fn(Handle);
    set_option_string: fn(Handle, *const c_char, *const c_char) -> c_int;
    set_property_string: fn(Handle, *const c_char, *const c_char) -> c_int;
    get_property_string: fn(Handle, *const c_char) -> *mut c_char;
    get_property: fn(Handle, *const c_char, c_int, *mut c_void) -> c_int;
    observe_property: fn(Handle, u64, *const c_char, c_int) -> c_int;
    command: fn(Handle, *const *const c_char) -> c_int;
    command_async: fn(Handle, u64, *const *const c_char) -> c_int;
    command_ret: fn(Handle, *const *const c_char, *mut Node) -> c_int;
    wait_event: fn(Handle, f64) -> *mut RawEvent;
    wakeup: fn(Handle);
    free: fn(*mut c_void);
    free_node_contents: fn(*mut Node);
    error_string: fn(c_int) -> *const c_char;
    stream_cb_add_ro: fn(Handle, *const c_char, *mut c_void, unsafe extern "C" fn(*mut c_void, *mut c_char, *mut StreamInfo) -> c_int) -> c_int;
    render_context_create: fn(*mut *mut c_void, Handle, *mut RenderParam) -> c_int;
    render_context_render: fn(*mut c_void, *mut RenderParam) -> c_int;
    render_context_update: fn(*mut c_void) -> u64;
    render_context_report_swap: fn(*mut c_void);
    render_context_free: fn(*mut c_void);
}

static LIB: OnceLock<Result<Lib, String>> = OnceLock::new();

/// Loads the library; the first call decides from where.
pub fn load(dll: &Path) -> Result<(), String> {
    // SAFETY: our own copy of libmpv.
    LIB.get_or_init(|| unsafe { Lib::open(dll) }).as_ref().map(|_| ()).map_err(Clone::clone)
}

fn lib() -> Result<&'static Lib, String> {
    LIB.get().ok_or("libmpv is not loaded")?.as_ref().map_err(Clone::clone)
}

fn c(s: &str) -> CString {
    CString::new(s.replace('\0', "")).unwrap()
}

// ---------------------------------------------------------------------------------- films that are no files

/// Films inside photos and archives, by number: `lumina://7`.
static SOURCES: Mutex<Option<HashMap<u64, Where>>> = Mutex::new(None);
static NEXT: AtomicU64 = AtomicU64::new(1);

enum Stream {
    Part { file: File, from: u64, len: u64, at: u64 },
    Memory { bytes: Arc<Vec<u8>>, at: usize },
}

unsafe extern "C" fn open_stream(_: *mut c_void, uri: *mut c_char, info: *mut StreamInfo) -> c_int {
    // SAFETY: mpv gives a string and a structure to fill in; the cookie is freed in `close`.
    unsafe {
        let n = CStr::from_ptr(uri).to_string_lossy().rsplit('/').next().and_then(|n| n.parse::<u64>().ok());
        let source = n.and_then(|n| SOURCES.lock().unwrap().as_ref()?.get(&n).cloned());
        let stream = match source {
            Some(Where::Inside(p, from, len)) => File::open(p).ok().and_then(|mut file| file.seek(SeekFrom::Start(from)).ok().map(|_| Stream::Part { file, from, len, at: 0 })),
            Some(Where::Memory(bytes)) => Some(Stream::Memory { bytes, at: 0 }),
            _ => None,
        };
        let Some(s) = stream else { return ERR_LOADING };
        *info = StreamInfo { cookie: Box::into_raw(Box::new(s)).cast(), read: Some(read), seek: Some(seek), size: Some(size), close: Some(close), cancel: None };
        0
    }
}

unsafe extern "C" fn read(s: *mut c_void, to: *mut c_char, n: u64) -> i64 {
    // SAFETY: the cookie of `open_stream` and a buffer of `n` bytes.
    let (s, to) = unsafe { (&mut *s.cast::<Stream>(), std::slice::from_raw_parts_mut(to.cast::<u8>(), n as usize)) };
    match s {
        Stream::Part { file, len, at, .. } => {
            let n = (*len - *at).min(n) as usize;
            match file.read(&mut to[..n]) {
                Ok(n) => {
                    *at += n as u64;
                    n as i64
                }
                Err(_) => -1,
            }
        }
        Stream::Memory { bytes, at } => {
            let n = (bytes.len() - *at).min(to.len());
            to[..n].copy_from_slice(&bytes[*at..*at + n]);
            *at += n;
            n as i64
        }
    }
}

unsafe extern "C" fn seek(s: *mut c_void, to: i64) -> i64 {
    // SAFETY: as above.
    match unsafe { &mut *s.cast::<Stream>() } {
        Stream::Part { file, from, len, at } => {
            let to = (to.max(0) as u64).min(*len);
            if file.seek(SeekFrom::Start(*from + to)).is_err() {
                return -1;
            }
            *at = to;
            to as i64
        }
        Stream::Memory { bytes, at } => {
            *at = (to.max(0) as usize).min(bytes.len());
            *at as i64
        }
    }
}

unsafe extern "C" fn size(s: *mut c_void) -> i64 {
    // SAFETY: as above.
    match unsafe { &*s.cast::<Stream>() } {
        Stream::Part { len, .. } => *len as i64,
        Stream::Memory { bytes, .. } => bytes.len() as i64,
    }
}

unsafe extern "C" fn close(s: *mut c_void) {
    // SAFETY: called once by mpv.
    drop(unsafe { Box::from_raw(s.cast::<Stream>()) });
}

/// An address mpv understands; it is forgotten when dropped.
struct Address(String, Option<u64>);

impl Address {
    fn new(w: &Where) -> Address {
        match w {
            Where::File(p) => Address(p.to_string_lossy().into_owned(), None),
            w => {
                let n = NEXT.fetch_add(1, SeqCst);
                SOURCES.lock().unwrap().get_or_insert_default().insert(n, w.clone());
                Address(format!("lumina://{n}"), Some(n))
            }
        }
    }
}

impl Drop for Address {
    fn drop(&mut self) {
        if let (Some(n), Some(s)) = (self.1, SOURCES.lock().unwrap().as_mut()) {
            s.remove(&n);
        }
    }
}

// ---------------------------------------------------------------------------------------------- one mpv

struct Core {
    lib: &'static Lib,
    h: Handle,
}
// SAFETY: a mpv handle may be used from any thread.
unsafe impl Send for Core {}
unsafe impl Sync for Core {}

/// `pixel`: how much wider than high one pixel is. `turned`: degrees.
fn shown((w, h): (f64, f64), pixel: f64, turned: f64) -> (u32, u32) {
    let (w, h) = if pixel >= 1.0 { (w * pixel, h) } else { (w, h / pixel.max(0.01)) };
    let (w, h) = (w.round().max(1.0) as u32, h.round().max(1.0) as u32);
    if (turned as i32).rem_euclid(180) == 90 { (h, w) } else { (w, h) }
}

impl Core {
    fn new(options: &[(&str, &str)]) -> Result<Core, String> {
        let lib = lib()?;
        // SAFETY: calls as in the documentation of client.h.
        unsafe {
            let h = (lib.create)();
            if h.is_null() {
                return Err("mpv_create".into());
            }
            let core = Core { lib, h };
            for (k, v) in options {
                let e = (lib.set_option_string)(h, c(k).as_ptr(), c(v).as_ptr());
                if e < 0 {
                    // another version of the library may not know it
                    log::warn!("mpv does not take {k}={v}: {}", core.error(e));
                }
            }
            let e = (lib.initialize)(h);
            if e < 0 {
                return Err(core.error(e));
            }
            (lib.stream_cb_add_ro)(h, c"lumina".as_ptr(), null_mut(), open_stream);
            Ok(core)
        }
    }

    fn error(&self, e: c_int) -> String {
        // SAFETY: a static string.
        unsafe { CStr::from_ptr((self.lib.error_string)(e)).to_string_lossy().into_owned() }
    }

    fn with_args<R>(args: &[&str], f: impl FnOnce(*const *const c_char) -> R) -> R {
        let a: Vec<CString> = args.iter().map(|a| c(a)).collect();
        let p: Vec<*const c_char> = a.iter().map(|a| a.as_ptr()).chain([null()]).collect();
        f(p.as_ptr())
    }

    fn run(&self, args: &[&str]) -> Result<(), String> {
        // SAFETY: a list of strings with a null at its end.
        let e = Self::with_args(args, |p| unsafe { (self.lib.command)(self.h, p) });
        if e < 0 { Err(self.error(e)) } else { Ok(()) }
    }

    /// Does not wait for the player.
    fn run_later(&self, args: &[&str]) {
        // SAFETY: as above.
        Self::with_args(args, |p| unsafe { (self.lib.command_async)(self.h, 0, p) });
    }

    /// The size on the screen according to the file, before any frame was drawn. mpv's own `dwidth` still belongs to the film
    /// before this one at that moment. None: sound only.
    fn track_size(&self) -> Option<(u32, u32)> {
        let of = |k: &str| self.number(&format!("current-tracks/video/{k}")).filter(|v| *v > 0.0);
        self.get("current-tracks/video").filter(|t| t.len() > 2)?;
        // some streams do not say it; the first frame will
        let (w, h) = of("demux-w").zip(of("demux-h")).unwrap_or((1280.0, 720.0));
        Some(shown((w, h), of("demux-par").unwrap_or(1.0), of("demux-rotation").unwrap_or(0.0)))
    }

    /// The size on the screen of the frame that was just drawn, as the file wants it: without the user's own turn.
    fn frame_size(&self) -> Option<(u32, u32)> {
        let size = self.number("dwidth").zip(self.number("dheight")).filter(|s| s.0 > 0.0 && s.1 > 0.0)?;
        // it knows the shape of the pixels, but not that the phone was held upright
        let turned = self.number("video-params/rotate").unwrap_or(0.0) - self.number("video-rotate").unwrap_or(0.0);
        Some(shown(size, 1.0, turned))
    }

    /// Loads and says which number the events of this file carry.
    fn load(&self, address: &str, options: &str) -> Result<i64, String> {
        // SAFETY: the node is filled in by mpv and freed by mpv.
        unsafe {
            let mut n: Node = std::mem::zeroed();
            let e = Self::with_args(&["loadfile", address, "replace", "-1", options], |p| (self.lib.command_ret)(self.h, p, &mut n));
            if e < 0 {
                return Err(self.error(e));
            }
            let mut id = 0;
            if n.format == MAP && !n.u.list.is_null() {
                let l = &*n.u.list;
                for i in 0..l.num as usize {
                    if CStr::from_ptr(*l.keys.add(i)) == c"playlist_entry_id" && (*l.values.add(i)).format == INT {
                        id = (*l.values.add(i)).u.int;
                    }
                }
            }
            (self.lib.free_node_contents)(&mut n);
            Ok(id)
        }
    }

    fn set(&self, name: &str, value: &str) -> bool {
        // SAFETY: two strings.
        unsafe { (self.lib.set_property_string)(self.h, c(name).as_ptr(), c(value).as_ptr()) >= 0 }
    }

    /// Lists and maps come as JSON.
    fn get(&self, name: &str) -> Option<String> {
        // SAFETY: the string is copied and given back to mpv.
        unsafe {
            let p = (self.lib.get_property_string)(self.h, c(name).as_ptr());
            if p.is_null() {
                return None;
            }
            let s = CStr::from_ptr(p).to_string_lossy().into_owned();
            (self.lib.free)(p.cast());
            Some(s)
        }
    }

    fn number(&self, name: &str) -> Option<f64> {
        let mut v = 0f64;
        // SAFETY: a double for a double.
        unsafe { ((self.lib.get_property)(self.h, c(name).as_ptr(), DOUBLE, (&raw mut v).cast()) >= 0).then_some(v) }
    }
}

impl Drop for Core {
    fn drop(&mut self) {
        // SAFETY: once, and nobody waits for events any more.
        unsafe { (self.lib.terminate_destroy)(self.h) };
    }
}

// ---------------------------------------------------------------------------------------------- the player

pub enum News {
    /// Where the film is drawn; it can change at any time.
    Surface(Surface),
    /// The file is open: width and height as shown (None: sound only), length in seconds.
    Open { id: i64, size: Option<(u32, u32)>, length: f64 },
    /// The first frame (also after a jump) is there. Its size is the sure one; `Open` had only the file's word for it.
    Frame { id: i64, size: Option<(u32, u32)> },
    Time(f64),
    Length(f64),
    Paused(bool),
    /// The last frame is shown and stays.
    End { id: i64 },
    /// A text of mpv's own.
    Failed { id: i64, why: String, code: i32 },
    /// Sound, subtitles, chapters or speed changed: read them again.
    Changed(&'static str),
}

pub struct Player {
    core: Arc<Core>,
    alive: Arc<AtomicBool>,
    thread: Option<std::thread::JoinHandle<()>>,
    address: Option<Address>,
}

const WATCHED: [(&str, c_int); 14] = [
    ("time-pos", DOUBLE), ("duration", DOUBLE), ("pause", FLAG), ("eof-reached", FLAG), ("display-swapchain", INT), ("volume", DOUBLE), ("mute", FLAG),
    ("speed", DOUBLE), ("track-list", TEXT), ("chapter-list", TEXT), ("chapter", INT), ("audio-device-list", TEXT), ("ab-loop-a", TEXT), ("ab-loop-b", TEXT),
];

impl Player {
    /// `size`: of the film's surface at the start, device pixels. `on` is called on the player's own thread.
    pub fn new(size: (u32, u32), silent: bool, on: impl Fn(News) + Send + 'static) -> Result<Player, String> {
        let size = format!("{}x{}", size.0.max(16), size.1.max(16));
        let mut options = vec![
            ("vo", "gpu-next"), ("gpu-api", "d3d11"), ("gpu-context", "d3d11"), ("d3d11-output-mode", "composition"), ("d3d11-composition-size", size.as_str()),
            ("hwdec", "auto-safe"), ("d3d11va-zero-copy", "yes"), ("keep-open", "yes"), ("idle", "yes"), ("force-window", "yes"), ("audio-exclusive", "no"),
            ("sub-auto", "fuzzy"), ("osc", "no"), ("osd-level", "0"), ("input-default-bindings", "no"), ("ytdl", "no"), ("load-scripts", "no"), ("config", "no"),
            ("video-sync", "audio"), ("scale", "spline36"), ("cscale", "bilinear"), ("dscale", "hermite"), ("deband", "no"), ("demuxer-max-bytes", "64MiB"), ("demuxer-max-back-bytes", "32MiB"),
            ("audio-display", "no"), ("hr-seek", "yes"), ("sub-font", "Segoe UI"), ("sub-border-size", "2.5"), ("video-timing-offset", "0"),
        ];
        if silent {
            options.push(("ao", "null"));
        }
        let core = Arc::new(Core::new(&options)?);
        for (i, (name, format)) in WATCHED.iter().enumerate() {
            // SAFETY: a name and a format of client.h.
            unsafe { (core.lib.observe_property)(core.h, i as u64 + 1, c(name).as_ptr(), *format) };
        }
        let alive = Arc::new(AtomicBool::new(true));
        let (c2, a2) = (core.clone(), alive.clone());
        let thread = std::thread::Builder::new().name("player".into()).spawn(move || listen(&c2, &a2, &on)).map_err(|e| e.to_string())?;
        Ok(Player { core, alive, thread: Some(thread), address: None })
    }

    /// `from`: seconds. The number comes back with the news of this film.
    pub fn open(&mut self, w: &Where, paused: bool, from: f64, turned: u16) -> Result<i64, String> {
        let a = Address::new(w);
        self.core.set("pause", if paused { "yes" } else { "no" });
        self.core.set("video-rotate", &turned.to_string());
        let id = self.core.load(&a.0, &if from > 0.0 { format!("start={from:.3}") } else { String::new() })?;
        self.address = Some(a);
        Ok(id)
    }

    /// Lets go of the file, so that it can be moved or deleted.
    pub fn close(&mut self) {
        _ = self.core.run(&["stop"]);
        self.address = None;
    }

    pub fn set(&self, name: &str, value: &str) -> bool {
        self.core.set(name, value)
    }

    pub fn get(&self, name: &str) -> Option<String> {
        self.core.get(name)
    }

    pub fn number(&self, name: &str) -> Option<f64> {
        self.core.number(name)
    }

    pub fn command(&self, args: &[&str]) -> Result<(), String> {
        self.core.run(args)
    }

    /// Dragging the bar goes from key frame to key frame; letting go finds the very frame.
    pub fn seek(&self, to: f64, exact: bool) {
        self.core.run_later(&["seek", &format!("{to:.3}"), if exact { "absolute+exact" } else { "absolute+keyframes" }]);
    }

    pub fn resize(&self, w: u32, h: u32) {
        self.core.set("d3d11-composition-size", &format!("{}x{}", w.max(16), h.max(16)));
    }
}

impl Drop for Player {
    fn drop(&mut self) {
        self.alive.store(false, SeqCst);
        // SAFETY: the handle lives until the last `Arc` goes.
        unsafe { (self.core.lib.wakeup)(self.core.h) };
        if let Some(t) = self.thread.take() {
            _ = t.join();
        }
    }
}

fn listen(core: &Core, alive: &AtomicBool, on: &dyn Fn(News)) {
    let mut id = 0i64;
    let mut open = false;
    let mut chain = 0i64;
    while alive.load(SeqCst) {
        // SAFETY: the event belongs to this thread until the next call; the kinds of data are those of client.h.
        unsafe {
            let e = &*(core.lib.wait_event)(core.h, -1.0);
            match e.id {
                EV_SHUTDOWN => return,
                EV_START => {
                    id = *(e.data as *const i64);
                    open = false;
                }
                EV_LOADED => {
                    open = true;
                    on(News::Open { id, size: core.track_size(), length: core.number("duration").unwrap_or(0.0) });
                }
                EV_RESTART => on(News::Frame { id, size: core.frame_size() }),
                EV_END => {
                    let end = &*(e.data as *const RawEnd);
                    // 4: an error; everything else was our own wish
                    if end.reason == 4 {
                        on(News::Failed { id: end.entry, why: core.error(end.error), code: end.error });
                    }
                }
                EV_PROPERTY => {
                    let p = &*(e.data as *const RawProperty);
                    let name = CStr::from_ptr(p.name).to_str().unwrap_or("");
                    let double = || (p.format == DOUBLE).then(|| *(p.data as *const f64));
                    let flag = || (p.format == FLAG).then(|| *(p.data as *const c_int) != 0);
                    match name {
                        "time-pos" => {
                            if let Some(t) = double().filter(|_| open) {
                                on(News::Time(t));
                            }
                        }
                        "duration" => {
                            if let Some(t) = double() {
                                on(News::Length(t));
                            }
                        }
                        "pause" => {
                            if let Some(p) = flag() {
                                on(News::Paused(p));
                            }
                        }
                        "eof-reached" => {
                            if open && flag() == Some(true) {
                                on(News::End { id });
                            }
                        }
                        "display-swapchain" => {
                            let now = if p.format == INT { *(p.data as *const i64) } else { 0 };
                            if now != 0 && now != chain {
                                let raw = now as *mut c_void;
                                if let Some(u) = IUnknown::from_raw_borrowed(&raw) {
                                    on(News::Surface(Surface(u.clone())));
                                }
                            }
                            chain = now;
                        }
                        _ => {
                            if let Some((n, _)) = WATCHED.iter().find(|w| w.0 == name) {
                                on(News::Changed(n));
                            }
                        }
                    }
                }
                _ => {}
            }
        }
    }
}

// -------------------------------------------------------------------------------------------- single frames

/// A film opened only to look at single frames: no sound, no window, no graphics card.
pub struct Peek {
    core: Core,
    render: *mut c_void,
    _address: Address,
    pub size: (u32, u32),
    pub length: f64,
    /// Nothing was asked for yet: the frame that is ready is the first one.
    fresh: bool,
    edge: (u32, u32),
    /// The size mpv gives its frames and the quarter turns they still need. None: to be asked again.
    shape: Option<((f64, f64), i32)>,
    last: Option<Pixels>,
}
// SAFETY: used by one thread at a time.
unsafe impl Send for Peek {}

impl Peek {
    /// The frames are fitted into `edge`.
    pub fn open(w: &Where, edge: (u32, u32)) -> Result<Peek, String> {
        let core = Core::new(&[
            ("vo", "libmpv"), ("ao", "null"), ("aid", "no"), ("sid", "no"), ("pause", "yes"), ("keep-open", "yes"), ("hwdec", "no"), ("config", "no"), ("load-scripts", "no"), ("ytdl", "no"),
            ("osd-level", "0"), ("vd-lavc-threads", "4"), ("demuxer-max-bytes", "8MiB"), ("demuxer-readahead-secs", "0"), ("sws-scaler", "fast-bilinear"), ("audio-display", "no"),
            // drawing into memory cannot turn: it reads past the end of the picture then (garbage, or a crash). `draw` does it
            ("video-rotate", "no"),
        ])?;
        let mut render = null_mut();
        let api = c"sw";
        let mut p = [RenderParam { kind: 1, data: api.as_ptr() as *mut c_void }, RenderParam { kind: 0, data: null_mut() }];
        // SAFETY: the parameters live during the call.
        let e = unsafe { (core.lib.render_context_create)(&mut render, core.h, p.as_mut_ptr()) };
        if e < 0 {
            return Err(core.error(e));
        }
        let address = Address::new(w);
        let mut peek = Peek { core, render, _address: address, size: (0, 0), length: 0.0, fresh: true, edge, shape: None, last: None };
        peek.core.load(&peek._address.0, "")?;
        peek.wait(Duration::from_secs(8))?;
        peek.length = peek.core.number("duration").unwrap_or(0.0);
        if peek.last.is_none() { Err("no picture".into()) } else { Ok(peek) }
    }

    /// Until the frame asked for is ready. Every frame that comes is drawn at once: the player waits for that.
    fn wait(&mut self, most: Duration) -> Result<(), String> {
        let until = Instant::now() + most;
        let mut there = None;
        self.last = None;
        loop {
            // SAFETY: as in `listen`; `update` says with 1 that a frame waits.
            unsafe {
                if (self.core.lib.render_context_update)(self.render) & 1 == 1 {
                    self.last = self.draw()?.or(self.last.take());
                    (self.core.lib.render_context_report_swap)(self.render);
                }
                let e = &*(self.core.lib.wait_event)(self.core.h, 0.002);
                match e.id {
                    EV_RESTART => there = Some(Instant::now()),
                    EV_RECONFIG => {
                        self.shape = None;
                        if self.last.is_some() {
                            self.last = self.draw()?;
                        }
                    }
                    EV_LOADED if self.core.get("current-tracks/video").is_none() => return Err("no picture".into()),
                    EV_END => return Err(self.core.error((*(e.data as *const RawEnd)).error)),
                    EV_SHUTDOWN => return Err("closed".into()),
                    _ => {}
                }
            }
            match there {
                Some(t) if self.last.is_some() || t.elapsed() > Duration::from_millis(300) => return Ok(()),
                None if Instant::now() > until => return Err("the film does not answer".into()),
                _ => {}
            }
        }
    }

    /// The frame at `at` seconds, or the key frame near it, which is found much faster.
    pub fn frame(&mut self, at: f64, exact: bool) -> Result<Pixels, String> {
        if !(self.fresh && at <= 0.0) {
            self.core.run(&["seek", &format!("{at:.3}"), if exact { "absolute+exact" } else { "absolute+keyframes" }])?;
            self.wait(Duration::from_secs(4))?;
        }
        self.fresh = false;
        self.last.clone().ok_or("no picture".into())
    }

    fn shape(&self) -> Option<((f64, f64), i32)> {
        let size = self.core.number("dwidth").zip(self.core.number("dheight")).filter(|s| s.0 > 0.0 && s.1 > 0.0)?;
        // mpv was told not to turn anything (see `open`)
        Some((size, (self.core.number("current-tracks/video/demux-rotation").unwrap_or(0.0) / 90.0).round() as i32))
    }

    fn draw(&mut self) -> Result<Option<Pixels>, String> {
        if self.shape.is_none() {
            // While a frame waits to be drawn the player answers no question, and both sides stand still until its patience is
            // over (0.2 s, once for every single picture). So the frame is taken first, into nothing, and drawn again below.
            self.render(16, 16)?;
            self.shape = self.shape();
        }
        let Some((size, quarters)) = self.shape else { return Ok(None) };
        let shown = shown(size, 1.0, quarters as f64 * 90.0);
        self.size = shown;
        let (size, edge) = if quarters % 2 == 0 { (shown, self.edge) } else { ((shown.1, shown.0), (self.edge.1, self.edge.0)) };
        let (w, h) = lu_image::pixels::fitting(size.0, size.1, edge.0.min(size.0), edge.1.min(size.1));
        let p = Pixels::new(w, h, self.render(w, h)?, true).map_err(|e| e.to_string())?;
        Ok(Some(if quarters % 4 == 0 { p } else { p.turned(lu_image::Turn::default().then(quarters)) }))
    }

    /// The newest frame in this size, RGBA without gaps.
    fn render(&self, w: u32, h: u32) -> Result<Vec<u8>, String> {
        // rows on 64 bytes, as the scaler likes them
        let row = (w as usize * 4).next_multiple_of(64);
        let mut raw = vec![0u8; row * h as usize + 64];
        let skip = raw.as_ptr().align_offset(64);
        let mut size = [w as c_int, h as c_int];
        let mut stride = row;
        let mut wait: c_int = 0;
        let format = c"rgb0";
        let mut p = [
            RenderParam { kind: 17, data: size.as_mut_ptr().cast() },
            RenderParam { kind: 18, data: format.as_ptr() as *mut c_void },
            RenderParam { kind: 19, data: (&raw mut stride).cast() },
            // SAFETY: the buffer is bigger by what is skipped.
            RenderParam { kind: 20, data: unsafe { raw.as_mut_ptr().add(skip) }.cast() },
            RenderParam { kind: 12, data: (&raw mut wait).cast() },
            RenderParam { kind: 0, data: null_mut() },
        ];
        // SAFETY: `h` rows of `row` bytes.
        let e = unsafe { (self.core.lib.render_context_render)(self.render, p.as_mut_ptr()) };
        if e < 0 {
            return Err(self.core.error(e));
        }
        let mut rgba: Vec<u8> = raw[skip..].chunks(row).take(h as usize).flat_map(|r| &r[..w as usize * 4]).copied().collect();
        rgba.as_chunks_mut::<4>().0.iter_mut().for_each(|p| p[3] = 255);
        Ok(rgba)
    }
}

impl Drop for Peek {
    fn drop(&mut self) {
        // SAFETY: before the player itself goes (its field is dropped after this).
        unsafe { (self.core.lib.render_context_free)(self.render) };
    }
}

/// Where the library lies when a program is run from the source folder.
pub fn from_env() -> Option<PathBuf> {
    std::env::var_os("LUMINA_MPV").map(PathBuf::from)
}
