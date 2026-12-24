//! Light, colour and shape of a photo. The live preview and the saved file go through the same function, so what is seen is what
//! is saved.
//!
//! Order: rotation, straightening, crop, light and colour, clarity, sharpness, vignette. The colours are computed in floating
//! point and rounded once.
use rayon::prelude::*;
use serde::{Deserialize, Serialize};

use crate::{Pixels, Turn};

const LUMA: [f32; 3] = [0.2126, 0.7152, 0.0722];
pub const MOST_ANGLE: f64 = 15.0;

#[derive(Debug, Clone, Copy, PartialEq, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Adjust {
    /// All from -100 to 100 ...
    pub exposure: f32,
    pub contrast: f32,
    pub highlights: f32,
    pub shadows: f32,
    pub saturation: f32,
    /// Lifts pale colours and leaves strong ones and skin alone.
    pub vibrance: f32,
    pub temperature: f32,
    /// Contrast of larger shapes.
    pub clarity: f32,
    pub vignette: f32,
    /// ... but this one from 0 to 100.
    pub sharpness: f32,
    /// Degrees; the picture turns clockwise.
    pub straighten: f64,
    /// Quarters clockwise, before everything else.
    pub rotation: u8,
    /// Left, top, right, bottom in shares of the straightened picture.
    pub crop: Option<[f64; 4]>,
}

fn within(v: f32, least: f32) -> f32 {
    if v.is_finite() { v.round().clamp(least, 100.0) } else { 0.0 }
}

impl Adjust {
    /// Every value in its range; nothing from outside can break the arithmetic.
    pub fn clean(self) -> Adjust {
        let f = |v| within(v, -100.0);
        let crop = self.crop.filter(|c| c.iter().all(|v| v.is_finite())).map(|c| c.map(|v| v.clamp(0.0, 1.0))).map(|[l, t, r, b]| [l.min(r), t.min(b), l.max(r), t.max(b)]);
        Adjust {
            exposure: f(self.exposure), contrast: f(self.contrast), highlights: f(self.highlights), shadows: f(self.shadows), saturation: f(self.saturation),
            vibrance: f(self.vibrance), temperature: f(self.temperature), clarity: f(self.clarity), vignette: f(self.vignette), sharpness: within(self.sharpness, 0.0),
            straighten: if self.straighten.is_finite() { self.straighten.clamp(-MOST_ANGLE, MOST_ANGLE) } else { 0.0 },
            rotation: self.rotation % 4,
            crop: crop.filter(|c| *c != [0.0, 0.0, 1.0, 1.0]),
        }
    }

    /// The colours stay as they are.
    pub fn no_tone(&self) -> bool {
        let c = self.clean();
        [c.exposure, c.contrast, c.highlights, c.shadows, c.saturation, c.vibrance, c.temperature, c.clarity, c.vignette, c.sharpness].iter().all(|v| *v == 0.0)
    }

    pub fn is_nothing(&self) -> bool {
        let c = self.clean();
        c.no_tone() && c.straighten == 0.0 && c.rotation == 0 && c.crop.is_none()
    }

    /// Nothing but quarter turns, which some files can be told without touching their pixels.
    pub fn only_turns(&self) -> bool {
        Adjust { rotation: 0, ..*self }.is_nothing() && self.rotation % 4 != 0
    }
}

// ------------------------------------------------------------------------------------------------- curves

fn to_linear(v: f64) -> f64 {
    if v <= 0.04045 { v / 12.92 } else { ((v + 0.055) / 1.055).powf(2.4) }
}

fn to_srgb(v: f64) -> f64 {
    let v = v.clamp(0.0, 1.0);
    if v <= 0.003_130_8 { v * 12.92 } else { 1.055 * v.powf(1.0 / 2.4) - 0.055 }
}

fn smooth(from: f64, to: f64, x: f64) -> f64 {
    let t = ((x - from) / (to - from)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

/// 0 -> 0, 1 -> 1, with this slope at 1 and its inverse at 0.
fn bias(t: f64, slope: f64) -> f64 {
    t / ((slope - 1.0) * (1.0 - t) + 1.0)
}

/// Up to two stops. Making darker is what a camera would do; making brighter bends before white, so nothing burns out.
fn expose(x: f64, v: f64) -> f64 {
    if v == 0.0 {
        return x;
    }
    let gain = 2f64.powf(2.0 * v / 100.0);
    let t = to_linear(x) * gain;
    if gain <= 1.0 || t <= 0.5 {
        return to_srgb(t);
    }
    let slope = (gain - 0.5) / 0.5;
    let u = ((t - 0.5) / (gain - 0.5)).clamp(0.0, 1.0);
    to_srgb(0.5 + 0.5 * slope * u / (1.0 + (slope - 1.0) * u))
}

/// An S around the middle; black and white stay.
fn contrast(x: f64, v: f64) -> f64 {
    if v == 0.0 {
        return x;
    }
    let slope = 3f64.powf(v / 100.0);
    if x < 0.5 { 0.5 * bias(2.0 * x, slope) } else { 1.0 - 0.5 * bias(2.0 - 2.0 * x, slope) }
}

/// Bright and dark parts by their brightness.
fn parts(y: f64, highlights: f64, shadows: f64) -> f64 {
    let y = if highlights == 0.0 { y } else { y + smooth(0.30, 0.95, y) * (y.powf(2f64.powf(-highlights / 100.0)) - y) };
    if shadows == 0.0 { y } else { y + (1.0 - smooth(0.0, 0.75, y)) * (bias(y, 1.0 / 2.5f64.powf(shadows / 100.0)) - y) }
}

/// What becomes of a gray of this value (0-255).
fn curve(a: &Adjust) -> [f64; 256] {
    std::array::from_fn(|i| parts(contrast(expose(i as f64 / 255.0, a.exposure as f64), a.contrast as f64), a.highlights as f64, a.shadows as f64).clamp(0.0, 1.0) * 255.0)
}

struct Tables {
    channel: [f32; 256],
    /// By brightness: colour * factor + add.
    luma: Option<[(f32, f32); 256]>,
    matrix: Option<[[f32; 3]; 3]>,
    vibrance: f32,
}

impl Tables {
    fn new(a: &Adjust) -> Tables {
        let channel = std::array::from_fn(|i| (contrast(expose(i as f64 / 255.0, a.exposure as f64), a.contrast as f64) * 255.0) as f32);
        let (hi, sh) = (a.highlights as f64, a.shadows as f64);
        let luma = (hi != 0.0 || sh != 0.0).then(|| {
            std::array::from_fn(|i| {
                let y = i as f64 / 255.0;
                let to = parts(y, hi, sh);
                let ratio = if i == 0 { 2.5f64.powf(sh / 100.0) } else { to / y };
                // darker: the colour keeps its proportions; brighter: half of the way is added, or strong colours would overflow
                if to > y { ((1.0 + 0.5 * (ratio - 1.0)) as f32, (0.5 * (to - y) * 255.0) as f32) } else { (ratio as f32, 0.0) }
            })
        });
        let matrix = (a.saturation != 0.0 || a.temperature != 0.0).then(|| {
            let red = 1.3f32.powf(a.temperature / 100.0);
            let norm = LUMA[0] * red + LUMA[1] + LUMA[2] / red;
            let gain = [red / norm, 1.0 / norm, 1.0 / red / norm];
            let s = 1.0 + a.saturation / 100.0;
            std::array::from_fn(|r| std::array::from_fn(|c| ((1.0 - s) * LUMA[c] + if r == c { s } else { 0.0 }) * gain[c]))
        });
        Tables { channel, luma, matrix, vibrance: a.vibrance / 100.0 }
    }

    #[inline(always)]
    fn pixel(&self, p: &[u8; 4]) -> [f32; 3] {
        let mut v = [self.channel[p[0] as usize], self.channel[p[1] as usize], self.channel[p[2] as usize]];
        if let Some(t) = &self.luma {
            let (k, add) = t[(luma(v) + 0.5) as usize & 255];
            v = v.map(|c| c * k + add);
        }
        if let Some(m) = &self.matrix {
            v = [dot(m[0], v), dot(m[1], v), dot(m[2], v)];
        }
        if self.vibrance != 0.0 {
            let (top, low) = (v[0].max(v[1]).max(v[2]), v[0].min(v[1]).min(v[2]));
            let strong = ((top - low) / top.max(1.0)).clamp(0.0, 1.0);
            // skin lies between red and yellow: half of the effect
            let skin = if v[0] > v[1] && v[1] > v[2] { 0.5 } else { 1.0 };
            let s = 1.0 + self.vibrance * (1.0 - strong) * skin;
            let y = luma(v);
            v = v.map(|c| y + (c - y) * s);
        }
        v
    }
}

#[inline(always)]
fn dot(m: [f32; 3], v: [f32; 3]) -> f32 {
    m[0] * v[0] + m[1] * v[1] + m[2] * v[2]
}

#[inline(always)]
fn luma(v: [f32; 3]) -> f32 {
    dot(LUMA, v)
}

// ------------------------------------------------------------------------------------------------ apply

/// `reduction`: how many times smaller `p` is than the picture that will be saved (1: it is that picture). It only matters for the
/// sharpness, whose reach is measured in saved pixels.
pub fn apply(p: &Pixels, a: &Adjust, reduction: f64, quick: bool) -> Pixels {
    let a = a.clean();
    let mut out = shape(p, &a, quick);
    tone(&mut out, &a, reduction);
    out
}

/// Rotation, straightening and crop.
pub fn shape(p: &Pixels, a: &Adjust, quick: bool) -> Pixels {
    let a = a.clean();
    let mut out = p.turned(Turn { quarters: a.rotation, mirror: false });
    if a.straighten != 0.0 {
        out = straighten(&out, a.straighten, quick);
    }
    if let Some(c) = a.crop {
        let (x, y, w, h) = crop_box(out.w, out.h, c);
        out = out.crop(x, y, w, h);
    }
    out
}

/// Left, top, width, height of a crop in pixels.
pub fn crop_box(w: u32, h: u32, [l, t, r, b]: [f64; 4]) -> (u32, u32, u32, u32) {
    let at = |v: f64, n: u32| (v * n as f64).round() as u32;
    let (x, y) = (at(l, w).min(w - 1), at(t, h).min(h - 1));
    (x, y, at(r, w).clamp(x + 1, w) - x, at(b, h).clamp(y + 1, h) - y)
}

/// The biggest picture of the same proportions without empty corners.
pub fn straightened_size(w: u32, h: u32, degrees: f64) -> (u32, u32) {
    if degrees == 0.0 {
        return (w, h);
    }
    let (s, c) = degrees.abs().to_radians().sin_cos();
    let (fw, fh) = (w as f64, h as f64);
    let k = 1.0 / (c + (fw / fh).max(fh / fw) * s);
    (((fw * k + 1e-9) as u32).max(1), ((fh * k + 1e-9) as u32).max(1))
}

fn straighten(p: &Pixels, degrees: f64, quick: bool) -> Pixels {
    let (w, h) = straightened_size(p.w, p.h, degrees);
    let (sin, cos) = degrees.to_radians().sin_cos();
    let (mx, my) = (p.w as f64 / 2.0 - 0.5, p.h as f64 / 2.0 - 0.5);
    let (ox, oy) = (w as f64 / 2.0 - 0.5, h as f64 / 2.0 - 0.5);
    // the weights of the neighbours for 256 places between two pixels
    let reach: usize = if quick { 2 } else { 3 };
    let taps = reach * 2;
    let weights: Vec<f32> = (0..256)
        .flat_map(|i| {
            let f = i as f64 / 256.0;
            let k: Vec<f64> = (0..taps).map(|t| kernel(t as f64 - (reach as f64 - 1.0) - f, quick)).collect();
            let sum: f64 = k.iter().sum();
            k.into_iter().map(move |v| (v / sum) as f32)
        })
        .collect();
    let (pw, ph) = (p.w as i64, p.h as i64);
    let src = p.rgba.as_chunks::<4>().0;
    let mut rgba = vec![0u8; w as usize * h as usize * 4];
    rgba.par_chunks_mut(w as usize * 4).enumerate().for_each(|(y, row)| {
        let dy = y as f64 - oy;
        for (x, o) in row.as_chunks_mut::<4>().0.iter_mut().enumerate() {
            let dx = x as f64 - ox;
            let (sx, sy) = (mx + dx * cos + dy * sin, my - dx * sin + dy * cos);
            let (fx, fy) = (sx.floor(), sy.floor());
            let wx = &weights[((sx - fx) * 256.0) as usize * taps..][..taps];
            let wy = &weights[((sy - fy) * 256.0) as usize * taps..][..taps];
            let (fx, fy) = (fx as i64 - reach as i64 + 1, fy as i64 - reach as i64 + 1);
            let mut v = [0f32; 4];
            for (j, wy) in wy.iter().enumerate() {
                let line = (fy + j as i64).clamp(0, ph - 1) * pw;
                let mut r = [0f32; 4];
                for (i, wx) in wx.iter().enumerate() {
                    let q = &src[(line + (fx + i as i64).clamp(0, pw - 1)) as usize];
                    for c in 0..4 {
                        r[c] += q[c] as f32 * wx;
                    }
                }
                for c in 0..4 {
                    v[c] += r[c] * wy;
                }
            }
            let a = (v[3] + 0.5).clamp(0.0, 255.0);
            // premultiplied: no colour can be brighter than its opacity
            let c = |c: f32| (c + 0.5).clamp(0.0, a) as u8;
            *o = [c(v[0]), c(v[1]), c(v[2]), a as u8];
        }
    });
    Pixels { w, h, rgba, opaque: p.opaque }
}

fn kernel(x: f64, quick: bool) -> f64 {
    let x = x.abs();
    if quick {
        // Catmull-Rom
        if x < 1.0 { 1.5 * x * x * x - 2.5 * x * x + 1.0 } else if x < 2.0 { -0.5 * x * x * x + 2.5 * x * x - 4.0 * x + 2.0 } else { 0.0 }
    } else if x < 1e-9 {
        1.0
    } else if x < 3.0 {
        let p = std::f64::consts::PI * x;
        3.0 * p.sin() * (p / 3.0).sin() / (p * p)
    } else {
        0.0
    }
}

const STRIP: usize = 32;

fn tone(p: &mut Pixels, a: &Adjust, reduction: f64) {
    if a.no_tone() {
        return;
    }
    let (w, h) = (p.w as usize, p.h as usize);
    if !p.opaque {
        p.rgba = p.straight().into_owned();
    }
    let t = Tables::new(a);
    // the shapes: the brightness of a picture about 400 pixels wide, blurred; the same for the preview and the file
    let shapes = (a.clarity != 0.0).then(|| Shapes::new(p, &t));
    let clarity = a.clarity / 100.0 * if a.clarity > 0.0 { 0.9 } else { 0.6 };
    let sharp = (a.sharpness > 0.0).then(|| {
        let edge = w.max(h) as f64 * reduction.max(1.0);
        (gauss((edge / 2400.0).max(0.6) / reduction.max(1.0)), 1.8 * a.sharpness / 100.0)
    });
    let rim = sharp.as_ref().map_or(0, |s| s.0.len() - 1);
    let vignette = a.vignette / 100.0;
    let (cx, cy) = (w as f32 / 2.0, h as f32 / 2.0);
    let far = 1.0 / (cx * cx + cy * cy);
    let src = std::mem::take(&mut p.rgba);
    let mut out = vec![0u8; src.len()];
    let strip = STRIP.max(rim * 2);
    out.par_chunks_mut(w * 4 * strip).enumerate().for_each(|(i, o)| {
        let top = i * strip;
        let rows = o.len() / (w * 4);
        let (from, to) = (top.saturating_sub(rim), (top + rows + rim).min(h));
        let mut f: Vec<[f32; 3]> = src[from * w * 4..to * w * 4].as_chunks::<4>().0.iter().map(|q| t.pixel(q)).collect();
        if let Some(s) = &shapes {
            for (n, v) in f.iter_mut().enumerate() {
                let y = luma(*v).clamp(0.0, 255.0);
                let m = y / 127.5 - 1.0;
                // black and white stay clean
                let add = clarity * (1.0 - m * m) * (y - s.at((n % w) as f32 / w as f32, (n / w + from) as f32 / h as f32));
                *v = v.map(|c| c + add);
            }
        }
        if let Some((k, amount)) = &sharp {
            sharpen(&mut f, w, k, *amount, top - from, rows);
        }
        let inner = &f[(top - from) * w..][..rows * w];
        for (n, (o, v)) in o.as_chunks_mut::<4>().0.iter_mut().zip(inner).enumerate() {
            let mut v = *v;
            if vignette != 0.0 {
                let (dx, dy) = ((n % w) as f32 + 0.5 - cx, (n / w + top) as f32 + 0.5 - cy);
                let r = (dx * dx + dy * dy) * far;
                let k = r * r * (3.0 - 2.0 * r);
                v = if vignette < 0.0 { v.map(|c| c * (1.0 + vignette * 0.85 * k)) } else { v.map(|c| c + (255.0 - c) * vignette * 0.85 * k) };
            }
            let q = src[(top * w + n) * 4 + 3];
            *o = [(v[0] + 0.5) as u8, (v[1] + 0.5) as u8, (v[2] + 0.5) as u8, q];
        }
    });
    if !p.opaque {
        crate::pixels::premultiply(&mut out);
    }
    p.rgba = out;
}

/// One half of a bell curve, the middle first. For very narrow ones (a small preview of a big photo) the sampled curve would be
/// zero beside the middle: it is computed from its frequencies instead.
fn gauss(sigma: f64) -> Vec<f32> {
    let k: Vec<f64> = if sigma < 0.6 {
        let n = 2000;
        let step = std::f64::consts::PI / n as f64;
        (0..=4)
            .map(|t| {
                let f = |i: usize| { let w = i as f64 * step; (-0.5 * (sigma * w).powi(2)).exp() * (w * t as f64).cos() };
                ((0..=n).map(f).sum::<f64>() - 0.5 * (f(0) + f(n))) * step / std::f64::consts::PI
            })
            .collect()
    } else {
        (0..=(3.0 * sigma).ceil() as i32).map(|t| (-0.5 * (t as f64 / sigma).powi(2)).exp()).collect()
    };
    let sum = k[0] + 2.0 * k[1..].iter().sum::<f64>();
    k.into_iter().map(|v| (v / sum) as f32).collect()
}

/// On the brightness only, so that no coloured rims appear. `f`: rows with a rim above and below; `top`: the first real one.
fn sharpen(f: &mut [[f32; 3]], w: usize, k: &[f32], amount: f32, top: usize, rows: usize) {
    f.iter_mut().for_each(|v| *v = v.map(|c| c.clamp(0.0, 255.0)));
    let y: Vec<f32> = f.iter().map(|v| luma(*v)).collect();
    let h = y.len() / w;
    let mut side = vec![0f32; y.len()];
    for (row, o) in y.chunks_exact(w).zip(side.chunks_exact_mut(w)) {
        for (x, o) in o.iter_mut().enumerate() {
            *o = row[x] * k[0] + k.iter().enumerate().skip(1).map(|(i, k)| k * (row[x.saturating_sub(i)] + row[(x + i).min(w - 1)])).sum::<f32>();
        }
    }
    let mut sum = vec![0f32; w];
    for r in top..top + rows {
        sum.iter_mut().zip(&side[r * w..]).for_each(|(s, v)| *s = v * k[0]);
        for (i, k) in k.iter().enumerate().skip(1) {
            let (a, b) = (&side[r.saturating_sub(i) * w..], &side[(r + i).min(h - 1) * w..]);
            for x in 0..w {
                sum[x] += k * (a[x] + b[x]);
            }
        }
        for x in 0..w {
            let add = (y[r * w + x] - sum[x]) * amount;
            f[r * w + x] = f[r * w + x].map(|c| c + add);
        }
    }
}

struct Shapes {
    w: usize,
    h: usize,
    y: Vec<f32>,
}

impl Shapes {
    fn new(p: &Pixels, t: &Tables) -> Shapes {
        let (w, h) = p.fitting(400, 400);
        let small = p.averaged(w, h).unwrap_or_else(|_| p.clone());
        let (w, h) = (small.w as usize, small.h as usize);
        let mut y: Vec<f32> = small.rgba.as_chunks::<4>().0.iter().map(|q| luma(t.pixel(q)).clamp(0.0, 255.0)).collect();
        // three box blurs make a good bell curve
        let r = (w.max(h) / 40).max(1);
        for _ in 0..3 {
            y = boxes(&y, w, h, r);
            y = boxes(&y, h, w, r);
        }
        Shapes { w, h, y }
    }

    #[inline(always)]
    fn at(&self, x: f32, y: f32) -> f32 {
        let (x, y) = ((x * self.w as f32 - 0.5).max(0.0), (y * self.h as f32 - 0.5).max(0.0));
        let (x0, y0) = ((x as usize).min(self.w - 1), (y as usize).min(self.h - 1));
        let (x1, y1) = ((x0 + 1).min(self.w - 1), (y0 + 1).min(self.h - 1));
        let (fx, fy) = (x - x0 as f32, y - y0 as f32);
        let g = |x: usize, y: usize| self.y[y * self.w + x];
        (g(x0, y0) * (1.0 - fx) + g(x1, y0) * fx) * (1.0 - fy) + (g(x0, y1) * (1.0 - fx) + g(x1, y1) * fx) * fy
    }
}

/// Blurs the rows and gives back the picture lying on its side.
fn boxes(v: &[f32], w: usize, h: usize, r: usize) -> Vec<f32> {
    let mut out = vec![0f32; v.len()];
    for y in 0..h {
        let row = &v[y * w..][..w];
        let at = |x: isize| row[x.clamp(0, w as isize - 1) as usize];
        let mut sum: f32 = (-(r as isize)..=r as isize).map(at).sum();
        for x in 0..w {
            out[x * h + y] = sum / (2 * r + 1) as f32;
            sum += at((x + r + 1) as isize) - at(x as isize - r as isize);
        }
    }
    out
}

// ------------------------------------------------------------------------------------------------- automatic

/// Light that suits the picture: too dark ones become brighter, flat ones get contrast. Pages, slides and screenshots stay as they
/// are, black film bars do not count, and nothing may burn out by it.
pub fn auto(p: &Pixels) -> Adjust {
    let nothing = Adjust::default();
    let step = (((p.w as f64 * p.h as f64 / 200_000.0).sqrt()) as usize).max(1);
    let (w, h) = (p.w as usize, p.h as usize);
    let sample: Vec<[u8; 4]> = (0..h).step_by(step).flat_map(|y| p.rgba[y * w * 4..][..w * 4].as_chunks::<4>().0.iter().step_by(step).copied()).collect();
    let level = |q: &[u8; 4]| (luma([q[0] as f32, q[1] as f32, q[2] as f32]) + 0.5) as usize;
    let mut whole = [0f64; 256];
    sample.iter().for_each(|q| whole[level(q)] += 1.0 / sample.len() as f64);
    let band = |h: &[f64; 256], n: usize| (0..=256 - n).map(|i| (i, h[i..i + n].iter().sum::<f64>())).fold((0, -1.0), |a, b| if b.1 > a.1 { b } else { a });
    let at_share = |h: &[f64; 256], s: f64| { let mut c = 0.0; h.iter().position(|v| { c += v; c >= s }).unwrap_or(255) };

    // a flat ground with things far from it: writing
    let (start, share) = band(&whole, 16);
    let ground = (start as f64 + 7.5) / 255.0;
    let (darkest, brightest) = (at_share(&whole, 0.001) as f64 / 255.0, at_share(&whole, 0.999) as f64 / 255.0);
    if share >= 0.5 && (brightest >= (ground + 0.35).max(0.80) || darkest <= ground - 0.35) {
        return nothing;
    }
    // big flat black or white borders are not measured
    let mut hist = whole;
    let mut borders = vec![];
    for _ in 0..2 {
        let (start, share) = band(&hist, 6);
        let ground = (start as f64 + 2.5) / 255.0;
        let beside = hist[start.saturating_sub(6)..start].iter().sum::<f64>().max(hist[(start + 6).min(256)..(start + 12).min(256)].iter().sum());
        if share < 0.15 || (0.20..0.80).contains(&ground) || beside > share / 3.0 {
            break;
        }
        hist[start..start + 6].fill(0.0);
        borders.push(start..start + 6);
    }
    let left: f64 = hist.iter().sum();
    if left < 0.05 {
        return nothing;
    }
    hist.iter_mut().for_each(|v| *v /= left);
    let mean = hist.iter().enumerate().map(|(i, v)| v * i as f64 / 255.0).sum::<f64>();
    let flat = band(&hist, 16).1 >= 0.5;
    let median = at_share(&hist, 0.5) as f64 / 255.0;
    let mean_with = |e: f32| hist.iter().zip(curve(&Adjust { exposure: e, ..nothing })).map(|(v, c)| v * c / 255.0).sum::<f64>();

    let lack = 0.44 - mean;
    let exposure = if lack > 0.05 {
        let goal = mean + (lack - 0.05) * 0.9;
        let white = (at_share(&hist, 0.995) as f64 / 255.0).max(1.0 / 255.0);
        let room = (to_linear(0.92) / to_linear(white)).log2().max(0.0);
        let most = (room / 2.0 * 100.0 + 20.0).min(100.0) as i32;
        (0..most).find(|e| mean_with(*e as f32) >= goal).unwrap_or(most)
    } else if lack < -0.18 && at_share(&hist, 0.05) as f64 / 255.0 > 0.20 && !flat && median < 0.80 {
        let goal = mean - (-lack - 0.18) * 0.6;
        (-60..=0).rev().find(|e| mean_with(*e as f32) <= goal).unwrap_or(-60)
    } else {
        0
    };

    let rest = |e: i32| -> [f64; 4] {
        let after = curve(&Adjust { exposure: e as f32, ..nothing }).map(|v| v / 255.0);
        let share = |f: &dyn Fn(f64) -> bool| hist.iter().zip(after).filter(|(_, a)| f(*a)).map(|(v, _)| v).sum::<f64>();
        let mean = hist.iter().zip(after).map(|(v, a)| v * a).sum::<f64>();
        let (dark, bright) = (share(&|a| a < 0.18), share(&|a| a > 0.90));
        let spread = after[at_share(&hist, 0.98)] - after[at_share(&hist, 0.02)];
        let shadows = 60.0 * (dark - 0.35).max(0.0) + 150.0 * (0.44 - mean - 0.05).max(0.0);
        let highlights = if bright <= 0.5 && median < 0.80 { -150.0 * (bright - 0.10).max(0.0) } else { 0.0 };
        let contrast = if flat { 0.0 } else { 160.0 * (0.62 - spread).max(0.0) };
        [e as f64, contrast.min(60.0), highlights.max(-40.0), shadows.min(50.0)]
    };
    let mut plans = vec![rest(exposure)];
    if exposure > 0 {
        plans.push(rest(0));
    }

    // tried on the sample itself: strong colours burn out earlier than grays
    let judge = |px: &[[u8; 4]], from: &[[u8; 4]]| {
        let n = px.len() as f64;
        let blown = px.iter().filter(|q| q[0].max(q[1]).max(q[2]) >= 250).count() as f64 / n;
        let crushed = px.iter().filter(|q| q[0].min(q[1]).min(q[2]) <= 5).count() as f64 / n;
        let inner: Vec<f64> = px.iter().zip(from).filter(|(_, f)| !borders.iter().any(|b| b.contains(&level(f)))).map(|(q, _)| level(q) as f64).collect();
        let m = inner.iter().sum::<f64>() / inner.len().max(1) as f64;
        (blown, crushed, (inner.iter().map(|v| (v - m).powi(2)).sum::<f64>() / inner.len().max(1) as f64).sqrt())
    };
    let before = judge(&sample, &sample);
    let safe = |a: &Adjust| {
        let t = Tables::new(a);
        let px: Vec<[u8; 4]> = sample.iter().map(|q| { let v = t.pixel(q); [(v[0] + 0.5) as u8, (v[1] + 0.5) as u8, (v[2] + 0.5) as u8, 255] }).collect();
        let now = judge(&px, &sample);
        let c = curve(a);
        let slope = (0..256usize).map(|i| hist[i] * (c[(i + 1).min(255)] - c[i.saturating_sub(1)]) / if i == 0 || i == 255 { 1.0 } else { 2.0 }).sum::<f64>();
        let slack = if a.shadows != 0.0 || a.highlights != 0.0 { 0.95 } else { 0.999 };
        now.0 <= before.0 + 0.002 && now.1 <= before.1 + 0.002 && now.2 >= before.2 * slack && slope >= 0.999
    };
    for k in [1.0, 0.75, 0.5, 0.25] {
        for [e, c, hi, sh] in &plans {
            let f = |v: &f64| (v * k).round() as f32;
            let a = Adjust { exposure: f(e), contrast: f(c), highlights: f(hi), shadows: f(sh), ..nothing };
            if !a.no_tone() && safe(&a) {
                return a;
            }
        }
    }
    nothing
}

#[cfg(test)]
mod tests {
    use super::*;

    fn gray(v: u8, w: u32, h: u32) -> Pixels {
        Pixels::new(w, h, [v, v, v, 255].repeat((w * h) as usize), true).unwrap()
    }

    fn ramp() -> Pixels {
        Pixels::new(256, 4, (0..4).flat_map(|_| (0..=255u8).flat_map(|i| [i, i, i, 255])).collect(), true).unwrap()
    }

    fn photo(w: u32, h: u32, f: impl Fn(f64, f64) -> [f64; 3]) -> Pixels {
        let rgba = (0..h).flat_map(|y| (0..w).map(move |x| (x, y))).flat_map(|(x, y)| { let c = f(x as f64 / w as f64, y as f64 / h as f64); [(c[0] * 255.0) as u8, (c[1] * 255.0) as u8, (c[2] * 255.0) as u8, 255] }).collect();
        Pixels::new(w, h, rgba, true).unwrap()
    }

    const NONE: Adjust = Adjust { exposure: 0.0, contrast: 0.0, highlights: 0.0, shadows: 0.0, saturation: 0.0, vibrance: 0.0, temperature: 0.0, clarity: 0.0, vignette: 0.0, sharpness: 0.0, straighten: 0.0, rotation: 0, crop: None };

    #[test]
    fn nothing_changes_nothing() {
        let p = photo(60, 40, |x, y| [x, y, x * y]);
        assert_eq!(apply(&p, &NONE, 1.0, false).rgba, p.rgba);
        assert!(NONE.is_nothing() && Adjust { crop: Some([0.0, 0.0, 1.0, 1.0]), straighten: f64::NAN, ..NONE }.is_nothing());
        assert!(Adjust { rotation: 3, ..NONE }.only_turns() && !Adjust { rotation: 3, exposure: 1.0, ..NONE }.only_turns());
    }

    #[test]
    fn every_curve_rises_and_keeps_black_and_white() {
        for v in [-100.0, -40.0, 30.0, 100.0] {
            for a in [Adjust { contrast: v, ..NONE }, Adjust { highlights: v, ..NONE }, Adjust { shadows: v, ..NONE }, Adjust { exposure: v, ..NONE }] {
                let r = apply(&ramp(), &a, 1.0, false).rgba;
                let g: Vec<u8> = r[..1024].iter().step_by(4).copied().collect();
                assert!(g.windows(2).all(|w| w[1] >= w[0]), "{a:?}");
                assert_eq!(g[0], 0, "{a:?}");
                if a.exposure >= 0.0 {
                    assert_eq!(g[255], 255, "{a:?}");
                }
            }
        }
        // dark parts only, bright parts only
        let r = apply(&ramp(), &Adjust { shadows: 100.0, ..NONE }, 1.0, false).rgba;
        assert!(r[40 * 4] > 60 && r[200 * 4] == 200);
        let r = apply(&ramp(), &Adjust { highlights: -100.0, ..NONE }, 1.0, false).rgba;
        assert!(r[220 * 4] < 200 && r[70 * 4] == 70);
        // two stops: twice the light, twice
        let r = apply(&ramp(), &Adjust { exposure: 100.0, ..NONE }, 1.0, false).rgba;
        assert_eq!(r[60 * 4], (to_srgb(to_linear(60.0 / 255.0) * 4.0) * 255.0).round() as u8);
    }

    #[test]
    fn colours_change_without_changing_gray() {
        let g = gray(128, 8, 8);
        for a in [Adjust { saturation: 80.0, ..NONE }, Adjust { vibrance: 80.0, ..NONE }, Adjust { saturation: -100.0, ..NONE }] {
            assert_eq!(apply(&g, &a, 1.0, false).rgba[..3], [128; 3]);
        }
        let warm = apply(&g, &Adjust { temperature: 60.0, ..NONE }, 1.0, false).rgba;
        assert!(warm[0] > 140 && warm[2] < 115 && (luma([warm[0] as f32, warm[1] as f32, warm[2] as f32]) - 128.0).abs() < 1.5, "{:?}", &warm[..3]);
        let c = photo(4, 4, |_, _| [0.8, 0.3, 0.2]);
        let r = apply(&c, &Adjust { saturation: -100.0, ..NONE }, 1.0, false).rgba;
        assert!(r[0] == r[1] && r[1] == r[2]);
        // a pale colour gains more than a strong one
        let gain = |c: [f64; 3]| { let p = photo(4, 4, |_, _| c); let r = apply(&p, &Adjust { vibrance: 100.0, ..NONE }, 1.0, false).rgba; let d = |v: &[u8]| v[..3].iter().max().unwrap() - v[..3].iter().min().unwrap(); d(&r) as f32 / d(&p.rgba) as f32 };
        assert!(gain([0.45, 0.5, 0.6]) > 1.5 && gain([0.1, 0.2, 0.9]) < 1.3);
    }

    #[test]
    fn sharpness_and_clarity_look_the_same_in_the_preview() {
        let edge = |w: u32| photo(w, w / 2, |x, _| [if x < 0.5 { 0.35 } else { 0.65 }; 3]);
        let over = |p: &Pixels, n: u32| p.rgba[(n as usize) * 4] as i32;
        for a in [Adjust { clarity: 100.0, ..NONE }] {
            let (big, small) = (apply(&edge(4800), &a, 1.0, false), apply(&edge(1200), &a, 4.0, false));
            let far = |p: &Pixels| over(p, p.w / 2 + p.w / 50);
            assert!((far(&big) - far(&small)).abs() <= 2 && far(&big) > 170, "{} {}", far(&big), far(&small));
        }
        let (big, small) = (apply(&edge(4800), &Adjust { sharpness: 100.0, ..NONE }, 1.0, false), apply(&edge(1200), &Adjust { sharpness: 100.0, ..NONE }, 4.0, false));
        assert!(over(&big, 2400) > 190 && over(&small, 600) > 175, "{} {}", over(&big, 2400), over(&small, 600));
        assert_eq!((over(&big, 2300), over(&big, 2500)), (89, 165));
    }

    #[test]
    fn straightening_leaves_no_empty_corner_and_turns_clockwise() {
        for d in [-15.0, -3.5, 0.4, 15.0] {
            let p = apply(&gray(200, 300, 200), &Adjust { straighten: d, ..NONE }, 1.0, false);
            assert!(p.rgba.as_chunks::<4>().0.iter().all(|q| *q == [200, 200, 200, 255]), "{d}");
            assert!((p.w as f64 / p.h as f64 - 1.5).abs() < 0.02 && p.w < 300);
        }
        // a point right of the middle moves down
        let mut p = gray(0, 201, 201);
        for y in 98..103 { for x in 168..173 { p.rgba[(y * 201 + x) * 4..][..3].fill(255) } }
        for quick in [true, false] {
            let q = shape(&p, &Adjust { straighten: 10.0, ..NONE }, quick);
            let (mut sy, mut n) = (0.0, 0.0);
            q.rgba.as_chunks::<4>().0.iter().enumerate().filter(|(_, c)| c[0] > 100).for_each(|(i, _)| { sy += (i as u32 / q.w) as f64; n += 1.0 });
            assert!((sy / n - (q.h as f64 / 2.0 + 70.0 * 10f64.to_radians().sin())).abs() < 1.0, "{}", sy / n);
        }
    }

    #[test]
    fn crop_follows_the_rotation() {
        let p = photo(200, 100, |x, _| [x, 0.0, 0.0]);
        let q = shape(&p, &Adjust { rotation: 1, crop: Some([0.0, 0.0, 1.0, 0.25]), ..NONE }, false);
        assert_eq!((q.w, q.h), (100, 50));
        assert!(q.rgba[0] < 5, "clockwise: the left side came to the top");
        assert_eq!(crop_box(100, 50, [0.999, 0.0, 1.0, 0.001]), (99, 0, 1, 1));
    }

    #[test]
    fn a_dark_photo_becomes_brighter_and_a_page_stays() {
        let dark = photo(400, 300, |x, y| [x * 0.35, y * 0.3, (x + y) * 0.15]);
        let a = auto(&dark);
        assert!(a.exposure > 20.0, "{a:?}");
        let page = photo(400, 300, |x, y| [if (x * 40.0) as i32 % 3 == 0 && (y * 60.0) as i32 % 4 == 0 { 0.05 } else { 0.97 }; 3]);
        assert!(auto(&page).is_nothing());
        let good = photo(400, 300, |x, y| [(x * 0.6 + y * 0.4).powf(1.1), (x * 0.5 + y * 0.45).powf(1.1), (0.3 + y * 0.5).powf(1.1)]);
        let a = auto(&good);
        assert!(a.exposure.abs() < 12.0 && a.contrast < 15.0, "{a:?}");
        assert_eq!(auto(&dark), auto(&dark));
    }

    #[test]
    fn see_through_pictures_keep_their_transparency() {
        let p = Pixels::from_straight(2, 1, vec![200, 100, 50, 128, 0, 0, 0, 0]).unwrap();
        let q = apply(&p, &Adjust { exposure: 30.0, vignette: -10.0, ..NONE }, 1.0, false);
        assert_eq!((q.rgba[3], q.rgba[7], q.rgba[4]), (128, 0, 0));
        assert!(q.rgba[0] > p.rgba[0]);
    }
}
