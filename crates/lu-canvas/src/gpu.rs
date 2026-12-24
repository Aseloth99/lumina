//! Pictures on the graphics card.
use std::sync::{Mutex, OnceLock};

use lu_image::Pixels;
use windows::{
    Win32::{
        Foundation::HMODULE,
        Graphics::{
            Direct2D::{Common::*, *},
            Direct3D::*,
            Direct3D11::*,
            Dxgi::{Common::*, *},
        },
    },
    core::*,
};

/// Every card can do this; bigger pictures are cut.
const TILE: u32 = 8192;
/// What a tile knows of its neighbour, so that no seam shows.
const RIM: u32 = 16;

#[derive(Clone)]
pub struct Gpu {
    pub(crate) dev: ID3D11Device,
    /// Its Direct2D side, one for all windows as well: a picture can only be drawn by contexts of the device it was made for.
    pub(crate) d2: ID2D1Device,
    /// Keeps the windows' threads apart where they give the card work past Direct2D.
    pub(crate) turn: ID2D1Multithread,
    /// Grows with every reset of the card: pictures of an older one are lost.
    pub age: u64,
}

/// One card for all windows, so that a picture made once can be shown in each of them.
static SHARED: Mutex<Option<Gpu>> = Mutex::new(None);

// SAFETY: a D3D11 device (made without the single-threaded flag) creates textures from any thread.
unsafe impl Send for Gpu {}
unsafe impl Sync for Gpu {}

impl Gpu {
    /// The card everybody uses. The first call makes it, which takes a moment.
    pub fn shared() -> Result<Gpu> {
        let mut s = SHARED.lock().unwrap();
        if s.is_none() {
            *s = Some(Gpu::new()?);
        }
        Ok(s.clone().unwrap())
    }

    /// After a reset: the one another window has made meanwhile, or a new one.
    pub(crate) fn renewed(old: u64) -> Result<Gpu> {
        let mut s = SHARED.lock().unwrap();
        if s.as_ref().is_none_or(|g| g.age <= old) {
            *s = Some(Gpu { age: old + 1, ..Gpu::new()? });
        }
        Ok(s.clone().unwrap())
    }

    pub fn new() -> Result<Gpu> {
        let make = |kind| {
            let mut dev = None;
            // SAFETY: only fills in `dev`.
            unsafe {
                D3D11CreateDevice(None, kind, HMODULE::default(), D3D11_CREATE_DEVICE_BGRA_SUPPORT, None, D3D11_SDK_VERSION, Some(&mut dev), None, None)?;
            }
            dev.ok_or(Error::from(DXGI_ERROR_UNSUPPORTED))
        };
        // a computer without a graphics card (some virtual ones) draws with the processor
        let dev = make(D3D_DRIVER_TYPE_HARDWARE).or_else(|_| make(D3D_DRIVER_TYPE_WARP))?;
        // SAFETY: plain object creation; several windows draw at once, each on a thread of its own.
        unsafe {
            _ = dev.GetImmediateContext()?.cast::<ID3D11Multithread>()?.SetMultithreadProtected(true);
            let factory: ID2D1Factory1 = D2D1CreateFactory(D2D1_FACTORY_TYPE_MULTI_THREADED, None)?;
            Ok(Gpu { d2: factory.CreateDevice(&dev.cast::<IDXGIDevice>()?)?, turn: factory.cast()?, dev, age: 0 })
        }
    }

    /// On the thread that made the picture, so that the one that draws never waits.
    pub fn upload(&self, p: &Pixels) -> Result<Sheet> {
        let mut levels = vec![self.level(p)?];
        let mut last: Option<Pixels> = None;
        // each half as big as the one before: a photo is shown small most of the time
        loop {
            let from = last.as_ref().unwrap_or(p);
            if from.w.max(from.h) <= 512 || from.w.min(from.h) < 2 {
                break;
            }
            let Ok(half) = from.averaged(from.w.div_ceil(2), from.h.div_ceil(2)) else { break };
            levels.push(self.level(&half)?);
            last = Some(half);
        }
        Ok(Sheet { w: p.w, h: p.h, opaque: p.opaque, age: self.age, levels })
    }

    /// Without the smaller copies: for frames of moving pictures and parts of drawings.
    pub fn upload_plain(&self, p: &Pixels) -> Result<Sheet> {
        Ok(Sheet { w: p.w, h: p.h, opaque: p.opaque, age: self.age, levels: vec![self.level(p)?] })
    }

    fn level(&self, p: &Pixels) -> Result<Level> {
        let mut tiles = vec![];
        for y in (0..p.h).step_by(TILE as usize) {
            for x in (0..p.w).step_by(TILE as usize) {
                let (x0, y0) = (x.saturating_sub(RIM), y.saturating_sub(RIM));
                let (x1, y1) = ((x + TILE + RIM).min(p.w), (y + TILE + RIM).min(p.h));
                let desc = D3D11_TEXTURE2D_DESC {
                    Width: x1 - x0,
                    Height: y1 - y0,
                    MipLevels: 1,
                    ArraySize: 1,
                    Format: DXGI_FORMAT_R8G8B8A8_UNORM,
                    SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
                    Usage: D3D11_USAGE_DEFAULT,
                    BindFlags: D3D11_BIND_SHADER_RESOURCE.0 as u32,
                    ..Default::default()
                };
                let from = &p.rgba[(y0 as usize * p.w as usize + x0 as usize) * 4..];
                let data = D3D11_SUBRESOURCE_DATA { pSysMem: from.as_ptr().cast(), SysMemPitch: p.w * 4, SysMemSlicePitch: 0 };
                let mut tex = None;
                // SAFETY: the tile lies inside the picture, whose rows are `SysMemPitch` apart.
                unsafe { self.dev.CreateTexture2D(&desc, Some(&data), Some(&mut tex))? };
                tiles.push(Tile {
                    core: (x, y, (x + TILE).min(p.w), (y + TILE).min(p.h)),
                    at: (x0, y0),
                    surface: tex.ok_or(Error::from(DXGI_ERROR_UNSUPPORTED))?.cast()?,
                    bitmap: OnceLock::new(),
                });
            }
        }
        Ok(Level { w: p.w, h: p.h, tiles })
    }
}

struct Tile {
    /// What it shows (left, top, right, bottom) ...
    core: (u32, u32, u32, u32),
    /// ... and where its own first pixel lies.
    at: (u32, u32),
    surface: IDXGISurface,
    bitmap: OnceLock<Option<ID2D1Bitmap1>>,
}

struct Level {
    w: u32,
    h: u32,
    tiles: Vec<Tile>,
}

/// A picture on the graphics card, in several sizes.
pub struct Sheet {
    pub w: u32,
    pub h: u32,
    pub opaque: bool,
    /// Of the card it lies on.
    pub age: u64,
    levels: Vec<Level>,
}

// SAFETY: textures may be passed on and dropped anywhere; the Direct2D bitmaps are made on the drawing thread by a factory for
// several threads, which locks for itself.
unsafe impl Send for Sheet {}
unsafe impl Sync for Sheet {}

/// x' = a x + c y + e, y' = b x + d y + f
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Matrix(pub [f64; 6]);

impl Matrix {
    pub fn scale(x: f64, y: f64) -> Matrix {
        Matrix([x, 0.0, 0.0, y, 0.0, 0.0])
    }

    pub fn shift(x: f64, y: f64) -> Matrix {
        Matrix([1.0, 0.0, 0.0, 1.0, x, y])
    }

    pub fn turn(degrees: f64, (x, y): (f64, f64)) -> Matrix {
        let (s, c) = degrees.to_radians().sin_cos();
        Matrix::shift(-x, -y).then(Matrix([c, s, -s, c, 0.0, 0.0])).then(Matrix::shift(x, y))
    }

    pub fn then(self, n: Matrix) -> Matrix {
        let ([a, b, c, d, e, f], [p, q, r, s, t, u]) = (self.0, n.0);
        Matrix([a * p + b * r, a * q + b * s, c * p + d * r, c * q + d * s, e * p + f * r + t, e * q + f * s + u])
    }

    pub fn point(&self, x: f64, y: f64) -> (f64, f64) {
        let m = self.0;
        (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])
    }

    /// The box around a rectangle after the change.
    pub fn bounds(&self, x0: f64, y0: f64, x1: f64, y1: f64) -> (f64, f64, f64, f64) {
        let p = [self.point(x0, y0), self.point(x1, y0), self.point(x0, y1), self.point(x1, y1)];
        let f = |g: fn(f64, f64) -> f64, i: fn(&(f64, f64)) -> f64| p.iter().map(i).reduce(g).unwrap();
        (f(f64::min, |p| p.0), f(f64::min, |p| p.1), f(f64::max, |p| p.0), f(f64::max, |p| p.1))
    }

    fn d2d(&self) -> windows_numerics::Matrix3x2 {
        let m = self.0.map(|v| v as f32);
        windows_numerics::Matrix3x2 { M11: m[0], M12: m[1], M21: m[2], M22: m[3], M31: m[4], M32: m[5] }
    }
}

/// Pixels of a picture as the file has them -> the same picture standing upright.
pub fn upright(t: lu_image::Turn, w: f64, h: f64) -> Matrix {
    let m = if t.mirror { Matrix([-1.0, 0.0, 0.0, 1.0, w, 0.0]) } else { Matrix::scale(1.0, 1.0) };
    m.then(match t.quarters {
        1 => Matrix([0.0, 1.0, -1.0, 0.0, h, 0.0]),
        2 => Matrix([-1.0, 0.0, 0.0, -1.0, w, h]),
        3 => Matrix([0.0, -1.0, 1.0, 0.0, 0.0, w]),
        _ => Matrix::scale(1.0, 1.0),
    })
}

impl Sheet {
    /// `m` leads from the picture's pixels to the window's; `scale` is how much bigger they get.
    pub(crate) fn draw(&self, ctx: &ID2D1DeviceContext, m: Matrix, scale: f64, opacity: f32, target: (u32, u32), sharp: bool) -> Result<()> {
        // the smallest copy that is still big enough
        let level = self.levels.iter().rev().find(|l| scale * self.w as f64 / l.w as f64 <= 1.001).unwrap_or(&self.levels[0]);
        let m = Matrix::scale(self.w as f64 / level.w as f64, self.h as f64 / level.h as f64).then(m);
        let how = if sharp { D2D1_INTERPOLATION_MODE_NEAREST_NEIGHBOR } else { D2D1_INTERPOLATION_MODE_HIGH_QUALITY_CUBIC };
        for t in &level.tiles {
            let (x0, y0, x1, y1) = t.core;
            let b = m.bounds(x0 as f64, y0 as f64, x1 as f64, y1 as f64);
            if b.2 < 0.0 || b.3 < 0.0 || b.0 > target.0 as f64 || b.1 > target.1 as f64 {
                continue;
            }
            let bitmap = t.bitmap.get_or_init(|| {
                let p = D2D1_BITMAP_PROPERTIES1 {
                    pixelFormat: D2D1_PIXEL_FORMAT { format: DXGI_FORMAT_R8G8B8A8_UNORM, alphaMode: if self.opaque { D2D1_ALPHA_MODE_IGNORE } else { D2D1_ALPHA_MODE_PREMULTIPLIED } },
                    dpiX: 96.0,
                    dpiY: 96.0,
                    bitmapOptions: D2D1_BITMAP_OPTIONS_NONE,
                    ..Default::default()
                };
                // SAFETY: the surface belongs to the device the context draws with.
                unsafe { ctx.CreateBitmapFromDxgiSurface(&t.surface, Some(&p)) }.inspect_err(|e| log::warn!("a tile cannot be drawn: {e}")).ok()
            });
            let Some(bitmap) = bitmap else { continue };
            let cut = level.tiles.len() > 1;
            // SAFETY: between BeginDraw and EndDraw of the thread that owns the context.
            unsafe {
                if cut {
                    ctx.SetTransform(&Matrix::scale(1.0, 1.0).d2d());
                    // whole pixels: neighbours share the edge without a gap
                    let r = D2D_RECT_F { left: b.0.round() as f32, top: b.1.round() as f32, right: b.2.round() as f32, bottom: b.3.round() as f32 };
                    ctx.PushAxisAlignedClip(&r, D2D1_ANTIALIAS_MODE_ALIASED);
                }
                ctx.SetTransform(&Matrix::shift(t.at.0 as f64, t.at.1 as f64).then(m).d2d());
                ctx.DrawBitmap(bitmap, None, opacity, how, None, None);
                if cut {
                    ctx.PopAxisAlignedClip();
                }
            }
        }
        // SAFETY: as above.
        unsafe { ctx.SetTransform(&Matrix::scale(1.0, 1.0).d2d()) };
        Ok(())
    }

    /// Bytes on the graphics card, about.
    pub fn weight(&self) -> usize {
        self.levels.iter().map(|l| l.w as usize * l.h as usize * 4).sum()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use lu_image::Turn;

    #[test]
    fn upright_agrees_with_the_turned_pixels() {
        // a picture of 3 x 2 pixels, each with its own number
        let rgba: Vec<u8> = (0..6u8).flat_map(|i| [i, 0, 0, 255]).collect();
        let p = Pixels::new(3, 2, rgba, true).unwrap();
        for o in 1..=8 {
            let t = Turn::from_exif(o);
            let q = p.turned(t);
            let m = upright(t, 3.0, 2.0);
            for y in 0..2 {
                for x in 0..3 {
                    let (a, b) = m.point(x as f64 + 0.5, y as f64 + 0.5);
                    let at = (b.floor() as usize * q.w as usize + a.floor() as usize) * 4;
                    assert_eq!(q.rgba[at], (y * 3 + x) as u8, "orientation {o}, pixel {x},{y} -> {a},{b}");
                }
            }
        }
    }

    /// Two windows showing the same picture: the second one stayed empty when each had a Direct2D of its own.
    #[test]
    fn a_picture_can_be_drawn_in_every_window() {
        let gpu = Gpu::new().unwrap();
        let sheet = gpu.upload(&Pixels::new(2, 2, vec![200; 16], true).unwrap()).unwrap();
        for _ in 0..2 {
            // SAFETY: our own context and picture.
            unsafe {
                let ctx = gpu.d2.CreateDeviceContext(D2D1_DEVICE_CONTEXT_OPTIONS_NONE).unwrap();
                let p = D2D1_BITMAP_PROPERTIES1 {
                    pixelFormat: D2D1_PIXEL_FORMAT { format: DXGI_FORMAT_B8G8R8A8_UNORM, alphaMode: D2D1_ALPHA_MODE_PREMULTIPLIED },
                    bitmapOptions: D2D1_BITMAP_OPTIONS_TARGET,
                    ..Default::default()
                };
                ctx.SetTarget(&ctx.CreateBitmap(D2D_SIZE_U { width: 8, height: 8 }, None, 0, &p).unwrap());
                ctx.BeginDraw();
                sheet.draw(&ctx, Matrix::scale(4.0, 4.0), 4.0, 1.0, (8, 8), false).unwrap();
                ctx.EndDraw(None, None).unwrap();
            }
        }
    }

    #[test]
    fn matrices_follow_each_other() {
        let m = Matrix::scale(2.0, 3.0).then(Matrix::shift(10.0, 20.0));
        assert_eq!(m.point(1.0, 1.0), (12.0, 23.0));
        let t = Matrix::turn(90.0, (5.0, 5.0)).point(5.0, 0.0);
        assert!((t.0 - 10.0).abs() < 1e-9 && (t.1 - 5.0).abs() < 1e-9, "clockwise on the screen: {t:?}");
    }
}
