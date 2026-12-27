//! The stage: one thread for each window that draws whatever moves, at the pace of the monitor and only when something changed.
//!
//! From back to front: the ground, the light of the picture around it (its own colours, blurred), the photo, the film, the glass
//! panes. The controls lie above all this in a see-through web view.
use std::{
    collections::HashMap,
    ffi::c_void,
    sync::{Arc, Condvar, Mutex},
    time::{Duration, Instant},
};

use lu_core::view::{Camera, Insets, Mode, View};
use lu_image::Turn;
use windows::{
    Foundation::TimeSpan,
    System::DispatcherQueueController,
    UI::{Color, Composition::Desktop::DesktopWindowTarget, Composition::*},
    Win32::{
        Foundation::*,
        Graphics::{
            Direct2D::{Common::*, *},
            Dxgi::{Common::*, *},
        },
        System::{
            Threading::{CreateEventW, SetEvent},
            WinRT::{Composition::*, *},
        },
        UI::WindowsAndMessaging::*,
    },
    core::*,
};
use windows_numerics::{Vector2, Vector3};

use crate::{
    fx::{self, Tone},
    gpu::{Gpu, Matrix, Sheet, upright},
};

/// Device pixels of the window.
#[derive(Debug, Clone, Copy, PartialEq, Default, serde::Serialize, serde::Deserialize)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

/// A piece of glass under a bar or panel.
#[derive(Debug, Clone, Copy, PartialEq, serde::Deserialize)]
pub struct Pane {
    pub id: u32,
    #[serde(flatten)]
    pub at: Rect,
    pub radius: f32,
}

pub struct Show {
    /// Whatever arrives later for another number is thrown away.
    pub id: u64,
    /// None: only the place is known (a film without a poster).
    pub sheet: Option<Arc<Sheet>>,
    pub turn: Turn,
    /// Of the real picture, upright.
    pub full: (u32, u32),
    pub mode: Mode,
    /// The zoom and the place stay as they were.
    pub keep_view: bool,
    pub fade: Duration,
}

pub enum Cmd {
    /// The window's own body behind the stage (the window itself is see-through): where it lies, how round it is, its colour.
    Shell { at: Rect, radius: f32, ground: [u8; 3] },
    /// Where the stage lies in the window, and how much of it the bars cover.
    Space { frame: Rect, radius: f32, insets: Insets, glide: bool },
    Look { ground: [u8; 3], light: Option<Tone>, checks: Option<[[u8; 3]; 2]>, calm: bool },
    Show(Show),
    /// Better or other pixels of the picture that is shown.
    Refine { id: u64, sheet: Arc<Sheet>, turn: Turn },
    /// A part of a drawing, sharper than the whole; its place in shares of the picture.
    Part { id: u64, part: Option<(Arc<Sheet>, Rect)> },
    Clear,
    /// Quarters clockwise.
    Turn(i32),
    Mode(Mode),
    Zoom { factor: f64, at: Option<(f64, f64)> },
    ZoomTo { scale: f64, at: Option<(f64, f64)> },
    Pan(f64, f64),
    Throw(f64, f64),
    Stop,
    /// The slow movement of a slideshow: for so many seconds, into one of the four corners.
    Drift(f64, u32),
    /// `away`: something covers the whole stage, only the light of the picture stays behind it.
    Glass { tone: Tone, panes: Vec<Pane>, away: bool },
    /// The picture a player draws itself.
    Film(Option<Surface>),
    /// The film comes or goes.
    Roll { on: bool, fade: Duration },
    Quit,
}

/// The swap chain of a player.
pub struct Surface(pub IUnknown);
// SAFETY: a swap chain is only handed over to the compositor, which locks for itself.
unsafe impl Send for Surface {}

#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize)]
pub struct Shown {
    pub id: u64,
    pub scale: f64,
    pub fit: f64,
    pub mode: Mode,
    /// Where it is on its way to: a zoom can end where the picture fills the window, too.
    pub place: Mode,
    /// Where the picture lies in the window.
    pub at: Rect,
    pub moving: bool,
    pub can_pan: bool,
    /// Quarters the user turned it.
    pub turned: u8,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Event {
    View(Shown),
    /// The first frame of this picture is on its way to the screen.
    Painted(u64),
    /// The graphics card was reset (a new driver, a long sleep): the pictures have to be sent again.
    Lost,
}

struct Shared {
    queue: Mutex<Vec<Cmd>>,
    wake: HANDLE,
}
// SAFETY: an event handle may be used from any thread.
unsafe impl Send for Shared {}
unsafe impl Sync for Shared {}

impl Drop for Shared {
    fn drop(&mut self) {
        // SAFETY: our own handle, closed once.
        unsafe { _ = CloseHandle(self.wake) };
    }
}

#[derive(Clone)]
pub struct Stage(Arc<Shared>);

/// How many stages stand; whoever ends the process waits until they have given the graphics card back.
static STANDING: (Mutex<u32>, Condvar) = (Mutex::new(0), Condvar::new());

struct Standing;

impl Standing {
    fn new() -> Standing {
        *STANDING.0.lock().unwrap_or_else(|e| e.into_inner()) += 1;
        Standing
    }
}

impl Drop for Standing {
    fn drop(&mut self) {
        *STANDING.0.lock().unwrap_or_else(|e| e.into_inner()) -= 1;
        STANDING.1.notify_all();
    }
}

/// True: every stage is gone. Waits for that, at most this long.
pub fn all_gone(most: Duration) -> bool {
    let n = STANDING.0.lock().unwrap_or_else(|e| e.into_inner());
    STANDING.1.wait_timeout_while(n, most, |n| *n > 0).is_ok_and(|(n, _)| *n == 0)
}

impl Stage {
    /// Nothing is seen until the first picture is ready, at most for `hold`: the window comes up whole.
    pub fn new(hwnd: isize, hold: Duration, on: impl Fn(Event) + Send + 'static) -> Result<Stage> {
        // SAFETY: an event without a name.
        let wake = unsafe { CreateEventW(None, false, false, None)? };
        let shared = Arc::new(Shared { queue: Mutex::default(), wake });
        let (s, standing) = (shared.clone(), Standing::new());
        std::thread::Builder::new()
            .name("stage".into())
            .spawn(move || {
                let _standing = standing;
                if let Err(e) = run(hwnd, hold, &s, &on) {
                    log::error!("the stage closed: {e}");
                }
            })
            .map_err(|_| Error::from(E_OUTOFMEMORY))?;
        Ok(Stage(shared))
    }

    pub fn send(&self, c: Cmd) {
        self.0.queue.lock().unwrap().push(c);
        // SAFETY: the handle lives as long as `Shared`.
        unsafe { _ = SetEvent(self.0.wake) };
    }
}

// ---------------------------------------------------------------------------------------------------- the thread

const LIGHT: u32 = 128;
const PANE_FADE: Duration = Duration::from_millis(160);
const SPIN: f64 = 0.22;

fn v2(x: f64, y: f64) -> Vector2 {
    Vector2 { X: x as f32, Y: y as f32 }
}

fn v3(x: f64, y: f64) -> Vector3 {
    Vector3 { X: x as f32, Y: y as f32, Z: 0.0 }
}

fn ease(t: f64) -> f64 {
    let t = t.clamp(0.0, 1.0);
    1.0 - (1.0 - t).powi(3)
}

struct Picture {
    id: u64,
    sheet: Option<Arc<Sheet>>,
    turn: Turn,
    turned: u8,
    /// Upright and turned by the user.
    size: (f64, f64),
    part: Option<(Arc<Sheet>, Rect)>,
}

impl Picture {
    /// From the pixels of `sheet` to the window.
    fn matrix(&self, sheet: &Sheet, v: View) -> (Matrix, f64) {
        let turn = self.turn.then(self.turned as i32);
        let (w, h) = turn.size(sheet.w, sheet.h);
        let (kx, ky) = (self.size.0 / w as f64, self.size.1 / h as f64);
        let m = upright(turn, sheet.w as f64, sheet.h as f64).then(Matrix::scale(kx * v.scale, ky * v.scale)).then(Matrix::shift(v.x, v.y));
        (m, kx.max(ky) * v.scale)
    }
}

/// A picture leaving, and how it lay.
struct Leaving {
    picture: Picture,
    view: View,
    since: Instant,
    fade: Duration,
}

struct Glass {
    visual: SpriteVisual,
    shape: CompositionRoundedRectangleGeometry,
    pane: Pane,
    /// Gone at this time.
    until: Option<Instant>,
}

/// What dies with the graphics card.
struct Card {
    ctx: ID2D1DeviceContext,
    turn: ID2D1Multithread,
    chain: IDXGISwapChain2,
    slot: HANDLE,
    target: Option<ID2D1Bitmap1>,
    size: (u32, u32),
    lights: [IDXGISwapChain1; 2],
    checks: Option<ID2D1BitmapBrush1>,
}

impl Drop for Card {
    fn drop(&mut self) {
        // SAFETY: the handle was given to us by the swap chain.
        unsafe { _ = CloseHandle(self.slot) };
    }
}

impl Card {
    fn new(gpu: &Gpu, size: (u32, u32)) -> Result<Card> {
        // SAFETY: plain object creation on the drawing thread.
        unsafe {
            let dxgi: IDXGIDevice = gpu.dev.cast()?;
            let factory: IDXGIFactory2 = dxgi.GetAdapter()?.GetParent()?;
            let chain = |(w, h): (u32, u32), flags: u32| {
                let d = DXGI_SWAP_CHAIN_DESC1 {
                    Width: w,
                    Height: h,
                    Format: DXGI_FORMAT_B8G8R8A8_UNORM,
                    SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
                    BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT,
                    BufferCount: 2,
                    SwapEffect: DXGI_SWAP_EFFECT_FLIP_SEQUENTIAL,
                    AlphaMode: DXGI_ALPHA_MODE_PREMULTIPLIED,
                    Flags: flags,
                    ..Default::default()
                };
                factory.CreateSwapChainForComposition(&gpu.dev, &d, None)
            };
            let main: IDXGISwapChain2 = chain(size, DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT.0 as u32)?.cast()?;
            main.SetMaximumFrameLatency(1)?;
            let ctx = gpu.d2.CreateDeviceContext(D2D1_DEVICE_CONTEXT_OPTIONS_NONE)?;
            let slot = main.GetFrameLatencyWaitableObject();
            Ok(Card { ctx, turn: gpu.turn.clone(), slot, chain: main, target: None, size, lights: [chain((LIGHT, LIGHT), 0)?, chain((LIGHT, LIGHT), 0)?], checks: None })
        }
    }

    fn target_of(&self, chain: &IDXGISwapChain1) -> Result<ID2D1Bitmap1> {
        let p = D2D1_BITMAP_PROPERTIES1 {
            pixelFormat: D2D1_PIXEL_FORMAT { format: DXGI_FORMAT_B8G8R8A8_UNORM, alphaMode: D2D1_ALPHA_MODE_PREMULTIPLIED },
            dpiX: 96.0,
            dpiY: 96.0,
            bitmapOptions: D2D1_BITMAP_OPTIONS_TARGET | D2D1_BITMAP_OPTIONS_CANNOT_DRAW,
            ..Default::default()
        };
        // SAFETY: the buffer belongs to the device of the context.
        unsafe { self.ctx.CreateBitmapFromDxgiSurface(&chain.GetBuffer::<IDXGISurface>(0)?, Some(&p)) }
    }

    /// The swap chain is the card's, not Direct2D's: no other window may be drawing at that moment.
    fn present(&self, chain: &IDXGISwapChain1, beats: u32) -> Result<()> {
        // SAFETY: a living swap chain; entered and left on this thread.
        unsafe {
            self.turn.Enter();
            let r = chain.Present(beats, DXGI_PRESENT(0));
            self.turn.Leave();
            r.ok()
        }
    }

    fn resize(&mut self, size: (u32, u32)) -> Result<()> {
        if size == self.size {
            return Ok(());
        }
        self.target = None;
        self.size = size;
        // SAFETY: nothing holds the buffers any more.
        unsafe {
            self.ctx.SetTarget(None);
            self.turn.Enter();
            let r = self.chain.ResizeBuffers(0, size.0, size.1, DXGI_FORMAT_UNKNOWN, DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT);
            self.turn.Leave();
            r
        }
    }

    fn set_checks(&mut self, colors: Option<[[u8; 3]; 2]>) -> Result<()> {
        let Some([a, b]) = colors else {
            self.checks = None;
            return Ok(());
        };
        const N: usize = 20;
        let px: Vec<u8> = (0..N * N).flat_map(|i| { let c = if (i % N < N / 2) == (i / N < N / 2) { a } else { b }; [c[2], c[1], c[0], 255] }).collect();
        let p = D2D1_BITMAP_PROPERTIES1 { pixelFormat: D2D1_PIXEL_FORMAT { format: DXGI_FORMAT_B8G8R8A8_UNORM, alphaMode: D2D1_ALPHA_MODE_PREMULTIPLIED }, dpiX: 96.0, dpiY: 96.0, ..Default::default() };
        let how = D2D1_BITMAP_BRUSH_PROPERTIES1 { extendModeX: D2D1_EXTEND_MODE_WRAP, extendModeY: D2D1_EXTEND_MODE_WRAP, interpolationMode: D2D1_INTERPOLATION_MODE_NEAREST_NEIGHBOR };
        // SAFETY: `px` holds N rows of N pixels.
        unsafe {
            let bmp = self.ctx.CreateBitmap(D2D_SIZE_U { width: N as u32, height: N as u32 }, Some(px.as_ptr().cast()), N as u32 * 4, &p)?;
            self.checks = Some(self.ctx.CreateBitmapBrush(&bmp, Some(&how), None)?);
        }
        Ok(())
    }
}

struct Scene<'a> {
    /// Of the card in use.
    age: u64,
    on: &'a dyn Fn(Event),
    c: Compositor,
    interop: ICompositorInterop,
    _target: DesktopWindowTarget,
    root: ContainerVisual,
    /// Until then nothing is seen.
    hold: Option<Instant>,
    body: SpriteVisual,
    body_shape: CompositionRoundedRectangleGeometry,
    well: ContainerVisual,
    shape: CompositionRoundedRectangleGeometry,
    ground: SpriteVisual,
    lights: [SpriteVisual; 2],
    /// Which of the two lights belongs to the picture shown.
    lit: usize,
    film_light: SpriteVisual,
    veil: SpriteVisual,
    /// Hides the lights without a blur having to stop at once.
    cover: SpriteVisual,
    covered: bool,
    /// The photo and the film, which step back together.
    play: ContainerVisual,
    away: bool,
    photo: SpriteVisual,
    film: SpriteVisual,
    rolling: bool,
    top: ContainerVisual,
    panes: HashMap<u32, Glass>,
    tone: Option<(Tone, CompositionBrush)>,

    card: Card,
    cam: Camera,
    frame: Rect,
    insets: Insets,
    light: Option<Tone>,
    look_checks: Option<[[u8; 3]; 2]>,
    now: Option<Picture>,
    old: Option<Leaving>,
    came: Instant,
    fade: Duration,
    spin: Option<(f64, f64, Instant)>,
    dirty: bool,
    unpainted: bool,
    told: Option<Shown>,
    last: Instant,
}

fn run(hwnd: isize, hold: Duration, shared: &Shared, on: &dyn Fn(Event)) -> Result<()> {
    // SAFETY: COM and message calls of this thread's own objects; the window outlives the stage (the app sends Quit first), and a
    // target of a dead window only reports errors.
    unsafe {
        let _queue: DispatcherQueueController =
            CreateDispatcherQueueController(DispatcherQueueOptions { dwSize: size_of::<DispatcherQueueOptions>() as u32, threadType: DQTYPE_THREAD_CURRENT, apartmentType: DQTAT_COM_NONE })?;
        let mut s = Scene::new(HWND(hwnd as *mut c_void), hold, on)?;
        let mut slot = false;
        loop {
            let handles = [shared.wake, s.card.slot];
            let wants = s.wants_frame();
            let wait = if wants && !slot { &handles[..] } else { &handles[..1] };
            let timeout = if wants { if slot { 0 } else { 100 } } else { s.next_job().map_or(INFINITE_MS, |d| d.as_millis() as u32 + 1) };
            let r = MsgWaitForMultipleObjectsEx(Some(wait), timeout, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
            slot |= r.0 == 1 && wait.len() == 2 || r == WAIT_TIMEOUT && wants;
            let mut m = MSG::default();
            while PeekMessageW(&mut m, None, 0, 0, PM_REMOVE).as_bool() {
                _ = TranslateMessage(&m);
                DispatchMessageW(&m);
            }
            let jobs = std::mem::take(&mut *shared.queue.lock().unwrap());
            for c in jobs {
                if matches!(c, Cmd::Quit) {
                    return Ok(());
                }
                if let Err(e) = s.apply(c) {
                    s.recover(&e)?;
                    slot = false;
                }
            }
            s.tidy();
            if s.wants_frame() && slot {
                slot = false;
                if let Err(e) = s.draw() {
                    s.recover(&e)?;
                }
            }
        }
    }
}

const INFINITE_MS: u32 = u32::MAX;

impl<'a> Scene<'a> {
    unsafe fn new(hwnd: HWND, hold: Duration, on: &'a dyn Fn(Event)) -> Result<Scene<'a>> {
        let mut rc = RECT::default();
        // SAFETY: see `run`.
        let (target, c, interop) = unsafe {
            GetClientRect(hwnd, &mut rc)?;
            let c = Compositor::new()?;
            let desk: ICompositorDesktopInterop = c.cast()?;
            (desk.CreateDesktopWindowTarget(hwnd, false)?, c.clone(), c.cast()?)
        };
        let frame = Rect { x: 0.0, y: 0.0, w: (rc.right.max(1)) as f64, h: (rc.bottom.max(1)) as f64 };
        let root = c.CreateContainerVisual()?;
        root.SetRelativeSizeAdjustment(v2(1.0, 1.0))?;
        target.SetRoot(&root)?;
        let well = c.CreateContainerVisual()?;
        let shape = c.CreateRoundedRectangleGeometry()?;
        well.SetClip(&c.CreateGeometricClipWithGeometry(&shape)?)?;
        let top = c.CreateContainerVisual()?;
        top.SetRelativeSizeAdjustment(v2(1.0, 1.0))?;
        let body = c.CreateSpriteVisual()?;
        let body_shape = c.CreateRoundedRectangleGeometry()?;
        body.SetClip(&c.CreateGeometricClipWithGeometry(&body_shape)?)?;
        root.Children()?.InsertAtTop(&body)?;
        root.Children()?.InsertAtTop(&well)?;
        root.Children()?.InsertAtTop(&top)?;
        let kids = well.Children()?;
        let layer = |kids: &VisualCollection, opacity: f32| -> Result<SpriteVisual> {
            let v = c.CreateSpriteVisual()?;
            v.SetRelativeSizeAdjustment(v2(1.0, 1.0))?;
            v.SetOpacity(opacity)?;
            kids.InsertAtTop(&v)?;
            Ok(v)
        };
        let (ground, a, b, film_light, veil, cover) = (layer(&kids, 1.0)?, layer(&kids, 0.0)?, layer(&kids, 0.0)?, layer(&kids, 0.0)?, layer(&kids, 1.0)?, layer(&kids, 1.0)?);
        let play = c.CreateContainerVisual()?;
        play.SetRelativeSizeAdjustment(v2(1.0, 1.0))?;
        kids.InsertAtTop(&play)?;
        let (photo, film) = (layer(&play.Children()?, 1.0)?, layer(&play.Children()?, 0.0)?);
        film.SetRelativeSizeAdjustment(v2(0.0, 0.0))?;
        let gpu = Gpu::shared()?;
        let mut s = Scene {
            card: Card::new(&gpu, (frame.w as u32, frame.h as u32))?,
            age: gpu.age, on, interop, _target: target, root, hold: Some(Instant::now() + hold), body, body_shape, well, shape, ground, lights: [a, b], lit: 0, film_light, veil, cover, covered: true,
            play, away: false, photo, film, rolling: false, top, panes: HashMap::new(), tone: None, cam: Camera::default(), frame, insets: Insets::default(),
            light: None, look_checks: None, now: None, old: None, came: Instant::now(), fade: Duration::ZERO, spin: None, dirty: false, unpainted: false,
            told: None, last: Instant::now(), c,
        };
        s.root.SetIsVisible(false)?;
        s.wear()?;
        s.place(frame, 0.0, Insets::default(), false)?;
        Ok(s)
    }

    /// The surfaces of the card become the clothes of the visuals.
    fn wear(&self) -> Result<()> {
        let brush = |chain: &IUnknown| -> Result<CompositionSurfaceBrush> {
            // SAFETY: a living swap chain.
            let b = self.c.CreateSurfaceBrushWithSurface(&unsafe { self.interop.CreateCompositionSurfaceForSwapChain(chain)? })?;
            b.SetStretch(CompositionStretch::Fill)?;
            Ok(b)
        };
        self.photo.SetBrush(&brush(&self.card.chain.cast()?)?)?;
        for (v, l) in self.lights.iter().zip(&self.card.lights) {
            v.SetBrush(&brush(&l.cast()?)?)?;
        }
        Ok(())
    }

    /// The card is gone: a new one, and the app sends the pictures again.
    fn recover(&mut self, e: &Error) -> Result<()> {
        if ![DXGI_ERROR_DEVICE_REMOVED, DXGI_ERROR_DEVICE_RESET, D2DERR_RECREATE_TARGET, DXGI_ERROR_DEVICE_HUNG].contains(&e.code()) {
            log::warn!("the stage missed a step: {e}");
            self.dirty = false;
            return Ok(());
        }
        log::warn!("the graphics card was reset: {e}");
        let mut last = Error::empty();
        for _ in 0..50 {
            match Gpu::renewed(self.age).and_then(|g| Ok((Card::new(&g, (self.frame.w as u32, self.frame.h as u32))?, g.age))) {
                Ok((card, age)) => {
                    self.age = age;
                    self.card = card;
                    self.card.set_checks(self.look_checks)?;
                    self.wear()?;
                    (self.now, self.old, self.dirty) = (None, None, true);
                    (self.on)(Event::Lost);
                    return Ok(());
                }
                Err(e) => last = e,
            }
            std::thread::sleep(Duration::from_millis(200));
        }
        Err(last)
    }

    fn wants_frame(&self) -> bool {
        self.dirty || self.cam.moving() || self.old.is_some() || self.spin.is_some() || self.came.elapsed() < self.fade
    }

    fn next_job(&self) -> Option<Duration> {
        self.panes.values().filter_map(|g| g.until).chain(self.hold).min().map(|t| t.saturating_duration_since(Instant::now()))
    }

    /// The curtain rises.
    fn reveal(&mut self) {
        if self.hold.take().is_some() {
            _ = self.root.SetIsVisible(true);
        }
    }

    fn tidy(&mut self) {
        let now = Instant::now();
        if self.hold.is_some_and(|t| t <= now) {
            self.reveal();
        }
        let gone: Vec<u32> = self.panes.iter().filter(|(_, g)| g.until.is_some_and(|t| t <= now)).map(|(id, _)| *id).collect();
        for id in gone {
            if let Some(g) = self.panes.remove(&id) {
                _ = self.top.Children().and_then(|k| k.Remove(&g.visual));
            }
        }
    }

    fn fade_to(&self, v: &impl windows::core::Interface, to: f32, time: Duration) -> Result<()> {
        let v: Visual = v.cast()?;
        if time.is_zero() || self.cam.calm {
            v.StopAnimation(h!("Opacity"))?;
            return v.SetOpacity(to);
        }
        let a = self.c.CreateScalarKeyFrameAnimation()?;
        a.InsertKeyFrameWithEasingFunction(1.0, to, &self.c.CreateCubicBezierEasingFunction(v2(0.3, 0.0), v2(0.3, 1.0))?)?;
        a.SetDuration(TimeSpan { Duration: time.as_nanos() as i64 / 100 })?;
        v.StartAnimation(h!("Opacity"), &a)
    }

    fn place(&mut self, frame: Rect, radius: f32, insets: Insets, glide: bool) -> Result<()> {
        self.well.SetOffset(v3(frame.x, frame.y))?;
        self.well.SetSize(v2(frame.w, frame.h))?;
        self.shape.SetSize(v2(frame.w, frame.h))?;
        self.shape.SetCornerRadius(v2(radius as f64, radius as f64))?;
        self.card.resize(((frame.w as u32).max(1), (frame.h as u32).max(1)))?;
        self.cam.set_space(frame.w, frame.h, insets, glide);
        (self.frame, self.insets) = (frame, insets);
        self.dirty = true;
        Ok(())
    }

    /// The light shows only where a picture leaves room and is not see-through.
    fn light_up(&mut self, time: Duration) -> Result<()> {
        let on = self.light.is_some() && (self.rolling || self.now.as_ref().and_then(|p| p.sheet.as_ref()).is_some_and(|s| s.opaque));
        if on == self.covered {
            self.covered = !on;
            self.fade_to(&self.cover, if on { 0.0 } else { 1.0 }, time)?;
        }
        self.veil.SetIsVisible(self.light.is_some())
    }

    fn apply(&mut self, c: Cmd) -> Result<()> {
        let local = |f: &Rect, at: Option<(f64, f64)>| at.map(|(x, y)| (x - f.x, y - f.y));
        match c {
            Cmd::Shell { at, radius, ground } => {
                self.body.SetOffset(v3(at.x, at.y))?;
                self.body.SetSize(v2(at.w, at.h))?;
                self.body_shape.SetSize(v2(at.w, at.h))?;
                self.body_shape.SetCornerRadius(v2(radius as f64, radius as f64))?;
                self.body.SetBrush(&self.c.CreateColorBrushWithColor(Color { A: 255, R: ground[0], G: ground[1], B: ground[2] })?)?;
            }
            Cmd::Space { frame, radius, insets, glide } => self.place(frame, radius, insets, glide)?,
            Cmd::Look { ground, light, checks, calm } => {
                self.cam.calm = calm;
                let brush = self.c.CreateColorBrushWithColor(Color { A: 255, R: ground[0], G: ground[1], B: ground[2] })?;
                self.ground.SetBrush(&brush)?;
                self.cover.SetBrush(&brush)?;
                if light != self.light {
                    if let Some(t) = &light {
                        self.veil.SetBrush(&fx::glass(&self.c, t)?)?;
                    }
                    self.light = light;
                    if let Some(p) = self.now.take() {
                        self.shine(&p)?;
                        self.now = Some(p);
                    }
                }
                self.look_checks = checks;
                self.card.set_checks(checks)?;
                self.light_up(PANE_FADE)?;
                self.dirty = true;
            }
            // made on a card that is gone: the app was told and sends it again
            Cmd::Show(Show { sheet: Some(s), .. }) | Cmd::Refine { sheet: s, .. } | Cmd::Part { part: Some((s, _)), .. } if s.age != self.age => {}
            Cmd::Show(s) => self.show(s)?,
            Cmd::Refine { id, sheet, turn } => {
                if let Some(p) = self.now.as_mut().filter(|p| p.id == id) {
                    let first = p.sheet.is_none();
                    (p.sheet, p.turn) = (Some(sheet), turn);
                    self.dirty = true;
                    self.unpainted |= first;
                    if first {
                        let p = self.now.take().unwrap();
                        self.shine(&p)?;
                        self.now = Some(p);
                    }
                    self.light_up(PANE_FADE)?;
                }
            }
            Cmd::Part { id, part } => {
                if let Some(p) = self.now.as_mut().filter(|p| p.id == id) {
                    p.part = part;
                    self.dirty = true;
                }
            }
            Cmd::Clear => {
                (self.now, self.old, self.spin) = (None, None, None);
                self.told = None;
                self.light_up(PANE_FADE)?;
                self.dirty = true;
            }
            Cmd::Turn(q) => {
                let calm = self.cam.calm;
                let Some(p) = self.now.as_mut() else { return Ok(()) };
                let q = q.rem_euclid(4);
                p.turned = (p.turned + q as u8) % 4;
                let before = self.cam.view().scale;
                for _ in 0..q {
                    p.size = (p.size.1, p.size.0);
                    self.cam.turn_picture(p.size.0, p.size.1, true);
                }
                if q != 0 && !calm && !self.rolling {
                    let angle = if q == 3 { 90.0 } else { -90.0 * q as f64 };
                    self.spin = Some((angle, before / self.cam.view().scale, Instant::now()));
                }
                self.dirty = true;
            }
            Cmd::Mode(m) => self.cam.set_mode(m),
            Cmd::Zoom { factor, at } => self.cam.zoom(factor, local(&self.frame, at)),
            Cmd::ZoomTo { scale, at } => self.cam.zoom_to(scale, local(&self.frame, at)),
            Cmd::Pan(x, y) => {
                self.cam.pan(x, y);
                self.dirty = true;
            }
            Cmd::Throw(x, y) => self.cam.throw(x, y),
            Cmd::Stop => self.cam.stop(),
            Cmd::Drift(seconds, way) => self.cam.drift(seconds, way),
            Cmd::Glass { tone, panes, away } => {
                self.glaze(tone, panes)?;
                if std::mem::replace(&mut self.away, away) != away {
                    self.fade_to(&self.play, if away { 0.0 } else { 1.0 }, PANE_FADE)?;
                }
            }
            Cmd::Film(s) => {
                let brush = |s: &Surface| -> Result<CompositionSurfaceBrush> {
                    // SAFETY: the player keeps its swap chain until the app takes the film away.
                    let b = self.c.CreateSurfaceBrushWithSurface(&unsafe { self.interop.CreateCompositionSurfaceForSwapChain(&s.0)? })?;
                    b.SetStretch(CompositionStretch::Fill)?;
                    Ok(b)
                };
                match &s {
                    Some(s) => {
                        self.film.SetBrush(&brush(s)?)?;
                        self.film_light.SetBrush(&brush(s)?)?;
                    }
                    None => {
                        self.film.SetBrush(None)?;
                        self.film_light.SetBrush(None)?;
                    }
                }
            }
            Cmd::Roll { on, fade } => {
                self.rolling = on;
                if on {
                    self.reveal();
                }
                let to = if on { 1.0 } else { 0.0 };
                self.fade_to(&self.film, to, fade)?;
                self.fade_to(&self.film_light, to, fade)?;
                self.light_up(fade)?;
                self.dirty = true;
            }
            Cmd::Quit => {}
        }
        Ok(())
    }

    fn show(&mut self, s: Show) -> Result<()> {
        let fade = if self.cam.calm { Duration::ZERO } else { s.fade };
        let (w, h) = (s.full.0.max(1) as f64, s.full.1.max(1) as f64);
        let view = self.cam.view();
        let leaving = self.now.take().filter(|p| p.sheet.is_some() && !fade.is_zero());
        self.old = leaving.map(|picture| Leaving { picture, view, since: Instant::now(), fade });
        if s.keep_view && self.cam.mode() == Mode::Free { self.cam.resize_picture(w, h) } else { self.cam.show(w, h, s.mode) }
        let p = Picture { id: s.id, sheet: s.sheet, turn: s.turn, turned: 0, size: (w, h), part: None };
        self.fade = if self.old.is_some() { fade } else { Duration::ZERO };
        (self.came, self.spin, self.dirty) = (Instant::now(), None, true);
        self.unpainted = p.sheet.is_some();
        if p.sheet.is_some() {
            self.shine(&p)?;
        }
        self.now = Some(p);
        self.light_up(fade)
    }

    /// The colours of the picture for the light around it: a tiny copy, which the veil in front of it blurs.
    fn shine(&mut self, p: &Picture) -> Result<()> {
        let Some(sheet) = p.sheet.as_ref().filter(|_| self.light.is_some()) else { return Ok(()) };
        let next = 1 - self.lit;
        let chain = &self.card.lights[next];
        let n = LIGHT as f64;
        let turn = p.turn.then(p.turned as i32);
        let (w, h) = turn.size(sheet.w, sheet.h);
        let m = upright(turn, sheet.w as f64, sheet.h as f64).then(Matrix::scale(n / w as f64, n / h as f64));
        let ctx = &self.card.ctx;
        // SAFETY: our own context and buffers.
        unsafe {
            ctx.SetTarget(&self.card.target_of(chain)?);
            ctx.BeginDraw();
            ctx.Clear(None);
            // (what was begun is ended, also when it went wrong: the context would refuse everything afterwards)
            let r = sheet.draw(ctx, m, n / w.min(h) as f64, 1.0, (LIGHT, LIGHT), false);
            let e = ctx.EndDraw(None, None);
            ctx.SetTarget(None);
            r.and(e)?;
            self.card.present(chain, 0)?;
        }
        self.lit = next;
        // the upper one comes in front of the lower one, or goes away from it
        self.lights[0].StopAnimation(h!("Opacity"))?;
        self.lights[0].SetOpacity(1.0)?;
        self.fade_to(&self.lights[1], next as f32, self.old.as_ref().map_or(Duration::ZERO, |o| o.fade))
    }

    fn glaze(&mut self, tone: Tone, panes: Vec<Pane>) -> Result<()> {
        if self.tone.as_ref().is_none_or(|(t, _)| *t != tone) {
            let b = fx::glass(&self.c, &tone)?;
            for g in self.panes.values() {
                g.visual.SetBrush(&b)?;
            }
            self.tone = Some((tone, b));
        }
        for p in &panes {
            let fresh = !self.panes.contains_key(&p.id);
            if fresh {
                let visual = self.c.CreateSpriteVisual()?;
                let shape = self.c.CreateRoundedRectangleGeometry()?;
                visual.SetClip(&self.c.CreateGeometricClipWithGeometry(&shape)?)?;
                visual.SetOpacity(0.0)?;
                visual.SetBrush(&self.tone.as_ref().unwrap().1)?;
                self.top.Children()?.InsertAtTop(&visual)?;
                self.panes.insert(p.id, Glass { visual, shape, pane: Pane { radius: -1.0, ..*p }, until: None });
            }
            let g = self.panes.get_mut(&p.id).unwrap();
            if g.pane != *p {
                g.visual.SetOffset(v3(p.at.x, p.at.y))?;
                g.visual.SetSize(v2(p.at.w, p.at.h))?;
                g.shape.SetSize(v2(p.at.w, p.at.h))?;
                g.shape.SetCornerRadius(v2(p.radius as f64, p.radius as f64))?;
                g.pane = *p;
            }
            if fresh || g.until.take().is_some() {
                let v = g.visual.clone();
                self.fade_to(&v, 1.0, PANE_FADE)?;
            }
        }
        let gone: Vec<SpriteVisual> = self.panes.iter_mut().filter(|(id, g)| g.until.is_none() && !panes.iter().any(|p| p.id == **id)).map(|(_, g)| {
            g.until = Some(Instant::now() + PANE_FADE);
            g.visual.clone()
        }).collect();
        gone.iter().try_for_each(|v| self.fade_to(v, 0.0, PANE_FADE))
    }

    // ------------------------------------------------------------------------------------------------ a frame

    fn draw(&mut self) -> Result<()> {
        let now = Instant::now();
        // after a pause the first step is an ordinary one
        let dt = now.duration_since(self.last).as_secs_f64().clamp(0.001, 1.0 / 30.0);
        self.last = now;
        self.dirty = false;
        self.cam.tick(dt);
        if self.card.target.is_none() {
            self.card.target = Some(self.card.target_of(&self.card.chain.cast()?)?);
        }
        let ctx = self.card.ctx.clone();
        let v = self.cam.view();
        // SAFETY: our own context; every way out of the middle ends the drawing.
        unsafe {
            ctx.SetTarget(self.card.target.as_ref().unwrap());
            ctx.BeginDraw();
            ctx.Clear(None);
            let r = self.paint(&ctx, v, now);
            let e = ctx.EndDraw(None, None);
            ctx.SetTarget(None);
            r.and(e)?;
            self.card.present(&self.card.chain, 1)?;
        }
        if self.old.as_ref().is_some_and(|o| o.since.elapsed() >= o.fade) {
            self.old = None;
            self.dirty = true;
        }
        if self.spin.is_some_and(|(_, _, t)| t.elapsed().as_secs_f64() >= SPIN) {
            self.spin = None;
            self.dirty = true;
        }
        self.tell(v)
    }

    fn tell(&mut self, v: View) -> Result<()> {
        let Some(p) = &self.now else { return Ok(()) };
        let (x, y, w, h) = v.rect(p.size.0, p.size.1);
        // where the hand can grab the film too
        self.film.SetOffset(v3(x, y))?;
        self.film.SetSize(v2(w, h))?;
        let s = Shown {
            id: p.id,
            scale: v.scale,
            fit: self.cam.fit_scale(),
            mode: self.cam.mode(),
            place: self.cam.place(),
            at: Rect { x: x + self.frame.x, y: y + self.frame.y, w, h },
            moving: self.cam.moving() || self.spin.is_some(),
            can_pan: self.cam.can_pan(),
            turned: p.turned,
        };
        if self.told != Some(s) {
            self.told = Some(s);
            (self.on)(Event::View(s));
        }
        if std::mem::take(&mut self.unpainted) {
            let id = p.id;
            self.reveal();
            (self.on)(Event::Painted(id));
        }
        Ok(())
    }

    fn paint(&self, ctx: &ID2D1DeviceContext, v: View, now: Instant) -> Result<()> {
        let size = self.card.size;
        let t = if self.fade.is_zero() { 1.0 } else { ease(now.duration_since(self.came).as_secs_f64() / self.fade.as_secs_f64()) };
        // see-through things must not pile up while they change places
        let solid = self.now.as_ref().and_then(|p| p.sheet.as_ref()).is_some_and(|s| s.opaque);
        if let Some(o) = &self.old {
            let left = 1.0 - ease(now.duration_since(o.since).as_secs_f64() / o.fade.as_secs_f64());
            if solid {
                // below the new picture the old one stays whole, so that nothing shines through; around it, it goes
                let p = self.now.as_ref().unwrap();
                let (x, y, w, h) = v.rect(p.size.0, p.size.1);
                let (l, t, r, b) = (x.round(), y.round(), (x + w).round(), (y + h).round());
                let (fw, fh) = (size.0 as f64, size.1 as f64);
                for (part, opacity) in [((l, t, r, b), 1.0), ((0.0, 0.0, fw, t), left), ((0.0, b, fw, fh), left), ((0.0, t, l, b), left), ((r, t, fw, b), left)] {
                    if part.2 > part.0 && part.3 > part.1 {
                        self.clipped(ctx, part, || self.picture(ctx, &o.picture, o.view, opacity, None))?;
                    }
                }
            } else {
                self.picture(ctx, &o.picture, o.view, left, None)?;
            }
        }
        let Some(p) = &self.now else { return Ok(()) };
        let spin = self.spin.map(|(angle, scale, since)| {
            let left = 1.0 - ease(now.duration_since(since).as_secs_f64() / SPIN);
            (angle * left, scale.powf(left))
        });
        self.picture(ctx, p, v, t, spin)
    }

    fn clipped(&self, ctx: &ID2D1DeviceContext, (l, t, r, b): (f64, f64, f64, f64), f: impl FnOnce() -> Result<()>) -> Result<()> {
        // SAFETY: push and pop belong together, whatever `f` says.
        unsafe {
            ctx.PushAxisAlignedClip(&D2D_RECT_F { left: l as f32, top: t as f32, right: r as f32, bottom: b as f32 }, D2D1_ANTIALIAS_MODE_ALIASED);
            let x = f();
            ctx.PopAxisAlignedClip();
            x
        }
    }

    fn picture(&self, ctx: &ID2D1DeviceContext, p: &Picture, v: View, opacity: f64, spin: Option<(f64, f64)>) -> Result<()> {
        let Some(sheet) = &p.sheet else { return Ok(()) };
        let real = (v.scale - 1.0).abs() < 1e-9;
        // real pixels lie on real pixels
        let v = if real { View { x: v.x.round(), y: v.y.round(), ..v } } else { v };
        let (x, y, w, h) = v.rect(p.size.0, p.size.1);
        let (mut m, scale) = p.matrix(sheet, v);
        if let Some((angle, k)) = spin {
            let mid = (x + w / 2.0, y + h / 2.0);
            m = m.then(Matrix::shift(-mid.0, -mid.1)).then(Matrix::scale(k, k)).then(Matrix::shift(mid.0, mid.1)).then(Matrix::turn(angle, mid));
        }
        let checks = || {
            if let Some(b) = self.card.checks.as_ref().filter(|_| !sheet.opaque && spin.is_none()) {
                // SAFETY: between BeginDraw and EndDraw.
                unsafe {
                    b.SetOpacity(opacity as f32);
                    b.SetTransform(&windows_numerics::Matrix3x2::translation(x.round() as f32, y.round() as f32));
                    ctx.FillRectangle(&D2D_RECT_F { left: x as f32, top: y as f32, right: (x + w) as f32, bottom: (y + h) as f32 }, b);
                }
            }
        };
        checks();
        // someone who goes so near wants to see the pixels themselves
        let sharp = spin.is_none() && (real && scale == 1.0 || scale >= 6.0 && p.part.is_none());
        sheet.draw(ctx, m, scale, opacity as f32, self.card.size, sharp)?;
        if let Some((part, r)) = p.part.as_ref().filter(|_| spin.is_none()) {
            let (l, t) = (x + r.x * w, y + r.y * h);
            let m = Matrix::scale(r.w * w / part.w as f64, r.h * h / part.h as f64).then(Matrix::shift(l, t));
            self.clipped(ctx, (l.round(), t.round(), (l + r.w * w).round(), (t + r.h * h).round()), || {
                if !part.opaque {
                    // it takes the place of the coarse one instead of lying on it
                    // SAFETY: between BeginDraw and EndDraw; the clip keeps it in its place.
                    unsafe { ctx.Clear(None) };
                    checks();
                }
                part.draw(ctx, m, r.w * w / part.w as f64, opacity as f32, self.card.size, false)
            })?;
        }
        Ok(())
    }
}
