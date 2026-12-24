//! A picture ready for the screen: RGBA, 8 bits, colours already multiplied by the transparency (what Direct2D wants).
use rayon::prelude::*;

use crate::{Error, Result};

#[derive(Clone)]
pub struct Pixels {
    pub w: u32,
    pub h: u32,
    pub rgba: Vec<u8>,
    pub opaque: bool,
}

impl std::fmt::Debug for Pixels {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Pixels({}x{}{})", self.w, self.h, if self.opaque { "" } else { " see-through" })
    }
}

/// How the stored picture has to be turned to stand upright (EXIF 1-8) and what the user turned on top of it. The canvas turns
/// it while drawing, which costs nothing; whoever needs the pixels upright calls `Pixels::turned`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Hash)]
pub struct Turn {
    /// Quarter turns clockwise, 0-3.
    pub quarters: u8,
    /// Mirrored left to right before turning.
    pub mirror: bool,
}

impl Turn {
    pub const NONE: Turn = Turn { quarters: 0, mirror: false };

    pub fn from_exif(o: u16) -> Turn {
        let (quarters, mirror) = match o {
            2 => (0, true),
            3 => (2, false),
            4 => (2, true),
            5 => (3, true),
            6 => (1, false),
            7 => (1, true),
            8 => (3, false),
            _ => (0, false),
        };
        Turn { quarters, mirror }
    }

    pub fn to_exif(self) -> u16 {
        (1..=8).find(|o| Turn::from_exif(*o) == self).unwrap_or(1)
    }

    /// Then `quarters` more, clockwise, as the user sees it.
    pub fn then(self, quarters: i32) -> Turn {
        Turn { quarters: (self.quarters as i32 + quarters).rem_euclid(4) as u8, ..self }
    }

    pub fn swaps(self) -> bool {
        self.quarters % 2 == 1
    }

    pub fn size(self, w: u32, h: u32) -> (u32, u32) {
        if self.swaps() { (h, w) } else { (w, h) }
    }
}

const ROWS: usize = 64;

impl Pixels {
    pub fn new(w: u32, h: u32, rgba: Vec<u8>, opaque: bool) -> Result<Pixels> {
        if w == 0 || h == 0 || rgba.len() != w as usize * h as usize * 4 {
            return Err(Error::Broken("empty picture".into()));
        }
        Ok(Pixels { w, h, rgba, opaque })
    }

    /// Straight RGBA; finds out itself whether anything is see-through.
    pub fn from_straight(w: u32, h: u32, mut rgba: Vec<u8>) -> Result<Pixels> {
        let opaque = rgba.par_chunks(1 << 20).all(|c| c.as_chunks::<4>().0.iter().all(|p| p[3] == 255));
        if !opaque {
            premultiply(&mut rgba);
        }
        Pixels::new(w, h, rgba, opaque)
    }

    pub fn count(&self) -> usize {
        self.w as usize * self.h as usize
    }

    pub fn row(&self) -> usize {
        self.w as usize * 4
    }

    /// The colours as they were before the multiplication.
    pub fn straight(&self) -> std::borrow::Cow<'_, [u8]> {
        if self.opaque {
            return self.rgba.as_slice().into();
        }
        let mut v = self.rgba.clone();
        v.par_chunks_mut(1 << 20).for_each(|c| {
            for p in c.as_chunks_mut::<4>().0 {
                let a = p[3] as u32;
                if a != 0 && a != 255 {
                    for c in &mut p[..3] {
                        *c = ((*c as u32 * 255 + a / 2) / a).min(255) as u8;
                    }
                }
            }
        });
        v.into()
    }

    /// On one colour, without transparency.
    pub fn on(&self, ground: [u8; 3]) -> Pixels {
        if self.opaque {
            return self.clone();
        }
        let mut rgba = self.rgba.clone();
        rgba.par_chunks_mut(1 << 20).for_each(|c| {
            for p in c.as_chunks_mut::<4>().0 {
                let rest = 255 - p[3] as u32;
                for (c, g) in p[..3].iter_mut().zip(ground) {
                    *c = (*c as u32 + (g as u32 * rest + 127) / 255).min(255) as u8;
                }
                p[3] = 255;
            }
        });
        Pixels { rgba, opaque: true, ..*self }
    }

    pub fn turned(&self, t: Turn) -> Pixels {
        if t == Turn::NONE {
            return self.clone();
        }
        let (w, h) = (self.w as usize, self.h as usize);
        let (nw, nh) = t.size(self.w, self.h);
        let src: &[[u8; 4]] = self.rgba.as_chunks::<4>().0;
        let mut out = vec![0u8; self.rgba.len()];
        // in stripes, and inside them in blocks: a picture read column by column misses the cache at every pixel
        out.par_chunks_mut(nw as usize * 4 * ROWS).enumerate().for_each(|(n, stripe)| {
            let dst: &mut [[u8; 4]] = stripe.as_chunks_mut::<4>().0;
            let rows = dst.len() / nw as usize;
            for bx in (0..nw as usize).step_by(ROWS) {
                for r in 0..rows {
                    let y = n * ROWS + r;
                    for x in bx..(bx + ROWS).min(nw as usize) {
                        let (sx, sy) = match t.quarters {
                            0 => (x, y),
                            1 => (y, h - 1 - x),
                            2 => (w - 1 - x, h - 1 - y),
                            _ => (w - 1 - y, x),
                        };
                        let sx = if t.mirror { w - 1 - sx } else { sx };
                        dst[r * nw as usize + x] = src[sy * w + sx];
                    }
                }
            }
        });
        Pixels { w: nw, h: nh, rgba: out, opaque: self.opaque }
    }

    /// Lanczos, in all processor cores.
    pub fn resized(&self, w: u32, h: u32) -> Result<Pixels> {
        self.resized_with(w, h, fast_image_resize::ResizeAlg::Convolution(fast_image_resize::FilterType::Lanczos3))
    }

    /// Averages of areas: right for much smaller pictures (thumbnails) and quick.
    pub fn averaged(&self, w: u32, h: u32) -> Result<Pixels> {
        self.resized_with(w, h, fast_image_resize::ResizeAlg::Convolution(fast_image_resize::FilterType::Box))
    }

    fn resized_with(&self, w: u32, h: u32, alg: fast_image_resize::ResizeAlg) -> Result<Pixels> {
        use fast_image_resize as fir;
        let (w, h) = (w.max(1), h.max(1));
        if (w, h) == (self.w, self.h) {
            return Ok(self.clone());
        }
        let failed = |e: &dyn std::fmt::Display| Error::Failed(e.to_string());
        let src = fir::images::ImageRef::new(self.w, self.h, &self.rgba, fir::PixelType::U8x4).map_err(|e| failed(&e))?;
        let mut dst = fir::images::Image::new(w, h, fir::PixelType::U8x4);
        // the colours are multiplied already: the resizer must not do it again
        let o = fir::ResizeOptions::new().resize_alg(alg).use_alpha(false);
        fir::Resizer::new().resize(&src, &mut dst, &o).map_err(|e| failed(&e))?;
        let mut rgba = dst.into_vec();
        if !self.opaque {
            // Lanczos overshoots: a colour must not become brighter than its transparency allows
            rgba.as_chunks_mut::<4>().0.iter_mut().for_each(|p| (p[0], p[1], p[2]) = (p[0].min(p[3]), p[1].min(p[3]), p[2].min(p[3])));
        }
        Ok(Pixels { w, h, rgba, opaque: self.opaque })
    }

    /// The size with which the picture fits into w x h; never bigger than it is.
    pub fn fitting(&self, w: u32, h: u32) -> (u32, u32) {
        fitting(self.w, self.h, w, h)
    }

    pub fn crop(&self, x: u32, y: u32, w: u32, h: u32) -> Pixels {
        let (x, y) = (x.min(self.w - 1), y.min(self.h - 1));
        let (w, h) = (w.clamp(1, self.w - x), h.clamp(1, self.h - y));
        let mut rgba = Vec::with_capacity(w as usize * h as usize * 4);
        for r in 0..h as usize {
            let at = ((y as usize + r) * self.w as usize + x as usize) * 4;
            rgba.extend_from_slice(&self.rgba[at..at + w as usize * 4]);
        }
        Pixels { w, h, rgba, opaque: self.opaque }
    }
}

pub fn fitting(w: u32, h: u32, into_w: u32, into_h: u32) -> (u32, u32) {
    let k = (into_w as f64 / w as f64).min(into_h as f64 / h as f64).min(1.0);
    (((w as f64 * k).round() as u32).max(1), ((h as f64 * k).round() as u32).max(1))
}

pub fn premultiply(rgba: &mut [u8]) {
    rgba.par_chunks_mut(1 << 20).for_each(|c| {
        for p in c.as_chunks_mut::<4>().0 {
            let a = p[3] as u32;
            for c in &mut p[..3] {
                *c = ((*c as u32 * a + 127) / 255) as u8;
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 3 x 2 with a different value in every pixel.
    fn numbered() -> Pixels {
        Pixels::new(3, 2, (0..6).flat_map(|i| [i, 0, 0, 255]).collect(), true).unwrap()
    }

    fn reds(p: &Pixels) -> Vec<u8> {
        p.rgba.as_chunks::<4>().0.iter().map(|p| p[0]).collect()
    }

    #[test]
    fn every_exif_orientation_stands_upright() {
        let p = numbered();
        let t = |o| p.turned(Turn::from_exif(o));
        assert_eq!(reds(&t(1)), [0, 1, 2, 3, 4, 5]);
        assert_eq!(reds(&t(2)), [2, 1, 0, 5, 4, 3]);
        assert_eq!(reds(&t(3)), [5, 4, 3, 2, 1, 0]);
        assert_eq!(reds(&t(4)), [3, 4, 5, 0, 1, 2]);
        assert_eq!((t(6).w, reds(&t(6))), (2, vec![3, 0, 4, 1, 5, 2]));
        assert_eq!((t(8).w, reds(&t(8))), (2, vec![2, 5, 1, 4, 0, 3]));
        assert_eq!(reds(&t(5)), [0, 3, 1, 4, 2, 5], "transposed");
        assert_eq!(reds(&t(7)), [5, 2, 4, 1, 3, 0], "transversed");
        for o in 1..=8 {
            assert_eq!(Turn::from_exif(o).to_exif(), o);
        }
    }

    #[test]
    fn the_users_turn_comes_on_top() {
        let p = numbered();
        for o in 1..=8 {
            let t = Turn::from_exif(o);
            assert_eq!(reds(&p.turned(t.then(1))), reds(&p.turned(t).turned(Turn { quarters: 1, mirror: false })), "{o}");
            assert_eq!(t.then(4), t);
            assert_eq!(t.then(-1), t.then(3));
        }
    }

    #[test]
    fn a_big_picture_is_turned_like_a_small_one() {
        let (w, h) = (333u32, 211u32);
        let p = Pixels::new(w, h, (0..w * h).flat_map(|i| i.to_le_bytes()).collect(), false).unwrap();
        let q = p.turned(Turn { quarters: 1, mirror: false });
        for (x, y) in [(0u32, 0u32), (210, 332), (100, 200), (64, 64), (63, 65)] {
            let at = ((y * h + x) * 4) as usize;
            let v = u32::from_le_bytes(q.rgba[at..at + 4].try_into().unwrap());
            assert_eq!(v, (h - 1 - x) * w + y);
        }
        assert_eq!(q.turned(Turn { quarters: 3, mirror: false }).rgba, p.rgba);
    }

    #[test]
    fn transparency_is_multiplied_and_back() {
        let p = Pixels::from_straight(2, 1, vec![200, 100, 50, 128, 10, 20, 30, 255]).unwrap();
        assert_eq!(p.rgba, [100, 50, 25, 128, 10, 20, 30, 255]);
        assert!(!p.opaque);
        let s = p.straight();
        assert!(s.iter().zip([200u8, 100, 50, 128, 10, 20, 30, 255]).all(|(a, b)| a.abs_diff(b) <= 1), "{s:?}");
        assert_eq!(p.on([255, 255, 255]).rgba, [227, 177, 152, 255, 10, 20, 30, 255]);
        assert!(Pixels::from_straight(1, 1, vec![1, 2, 3, 255]).unwrap().opaque);
    }

    #[test]
    fn sizes() {
        assert_eq!(fitting(4000, 3000, 800, 800), (800, 600));
        assert_eq!(fitting(100, 50, 800, 800), (100, 50));
        assert_eq!(fitting(10000, 10, 100, 100), (100, 1));
        let p = numbered().resized(6, 4).unwrap();
        assert_eq!((p.w, p.h, p.rgba[3]), (6, 4, 255));
        assert_eq!(reds(&numbered().crop(1, 0, 2, 9)), [1, 2, 4, 5]);
    }
}
