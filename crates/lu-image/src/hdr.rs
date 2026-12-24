//! Pictures brighter than white (HDR screenshots, HEIC and AVIF in PQ or HLG, EXR) on an ordinary screen.
//!
//! What an ordinary picture could show stays exactly as it is; only the light above it is pressed together, without changing
//! the hue. White on paper is 203 nits (BT.2408).
use rayon::prelude::*;

use crate::Pixels;

const PAPER: f32 = 203.0;
/// Up to here nothing changes.
const KNEE: f32 = 0.75;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Curve {
    Pq,
    Hlg,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Gamut {
    Srgb,
    P3,
    Rec2020,
}

impl Gamut {
    fn to_srgb(self) -> Option<[[f32; 3]; 3]> {
        match self {
            Gamut::Srgb => None,
            Gamut::P3 => Some([[1.224_94, -0.224_94, 0.0], [-0.042_057, 1.042_057, 0.0], [-0.019_638, -0.078_636, 1.098_274]]),
            Gamut::Rec2020 => Some([[1.660_491, -0.587_641, -0.072_85], [-0.124_55, 1.132_9, -0.008_349], [-0.018_151, -0.100_579, 1.118_73]]),
        }
    }
}

/// A coded value (0-1) as light, 1.0 being white paper.
pub fn light(curve: Curve, v: f32) -> f32 {
    match curve {
        Curve::Pq => {
            let (m1, m2, c1, c2, c3) = (0.159_301_76f32, 78.843_75f32, 0.835_937_5f32, 18.851_563f32, 18.687_5f32);
            let p = v.max(0.0).powf(1.0 / m2);
            ((p - c1).max(0.0) / (c2 - c3 * p)).powf(1.0 / m1) * 10_000.0 / PAPER
        }
        Curve::Hlg => {
            let (a, b, c) = (0.178_832_77f32, 0.284_668_92f32, 0.559_910_73f32);
            let v = v.max(0.0);
            // the display's own curve is applied to the brightness later (`from_coded`)
            if v <= 0.5 { v * v / 3.0 } else { (((v - c) / a).exp() + b) / 12.0 }
        }
    }
}

fn encode(v: f32) -> u8 {
    static TABLE: std::sync::OnceLock<Vec<u8>> = std::sync::OnceLock::new();
    // over the square root, so that the dark end has enough steps
    let t = TABLE.get_or_init(|| {
        (0..=8192)
            .map(|i| {
                let v = (i as f32 / 8192.0).powi(2);
                let s = if v <= 0.003_130_8 { v * 12.92 } else { 1.055 * v.powf(1.0 / 2.4) - 0.055 };
                (s * 255.0 + 0.5) as u8
            })
            .collect()
    });
    t[(v.clamp(0.0, 1.0).sqrt() * 8192.0 + 0.5) as usize]
}

/// `rgba`: light, 1.0 = white paper, sRGB primaries.
pub fn tone(w: u32, h: u32, mut rgba: Vec<f32>) -> Option<Pixels> {
    let peak = peak(&rgba).max(1.0);
    let soft = (peak - KNEE) / (1.0 - KNEE);
    let mut out = vec![0u8; rgba.len()];
    out.par_chunks_mut(1 << 16).zip(rgba.par_chunks_mut(1 << 16)).for_each(|(o, i)| {
        for (o, p) in o.as_chunks_mut::<4>().0.iter_mut().zip(i.as_chunks_mut::<4>().0) {
            let m = p[0].max(p[1]).max(p[2]);
            if m > KNEE && peak > 1.001 {
                let x = (m - KNEE) / (1.0 - KNEE);
                let k = (KNEE + (1.0 - KNEE) * (x * (1.0 + x / (soft * soft)) / (1.0 + x)).min(1.0)) / m;
                p[0] *= k;
                p[1] *= k;
                p[2] *= k;
            }
            *o = [encode(p[0]), encode(p[1]), encode(p[2]), (p[3].clamp(0.0, 1.0) * 255.0 + 0.5) as u8];
        }
    });
    Pixels::from_straight(w, h, out).ok()
}

/// The brightest light that matters: a few single sparks may be cut.
fn peak(rgba: &[f32]) -> f32 {
    let step = (rgba.len() / 4 / 400_000).max(1);
    let mut v: Vec<f32> = rgba.as_chunks::<4>().0.iter().step_by(step).map(|p| p[0].max(p[1]).max(p[2])).filter(|v| v.is_finite()).collect();
    if v.is_empty() {
        return 1.0;
    }
    let at = ((v.len() - 1) as f64 * 0.9995) as usize;
    *v.select_nth_unstable_by(at, f32::total_cmp).1
}

/// Samples coded with a HDR curve (0..=max), 3 or 4 per pixel.
pub fn from_coded(w: u32, h: u32, samples: &[u16], channels: usize, max: u16, curve: Curve, gamut: Gamut) -> Option<Pixels> {
    let table: Vec<f32> = (0..=max).map(|i| light(curve, i as f32 / max as f32)).collect();
    let m = gamut.to_srgb();
    let mut rgba = vec![0f32; w as usize * h as usize * 4];
    rgba.par_chunks_mut(4 << 14).zip(samples.par_chunks(channels << 14)).for_each(|(o, i)| {
        for (o, p) in o.as_chunks_mut::<4>().0.iter_mut().zip(i.chunks_exact(channels)) {
            let c = |n: usize| table[p[n.min(channels - 1)].min(max) as usize];
            let mut v = [c(0), c(1), c(2)];
            if curve == Curve::Hlg {
                // a screen of 1000 nits, as the format assumes
                let y = 0.2627 * v[0] + 0.678 * v[1] + 0.0593 * v[2];
                let k = y.max(1e-6).powf(0.2) * 1000.0 / PAPER;
                v = v.map(|c| c * k);
            }
            if let Some(m) = &m {
                v = m.map(|r| (r[0] * v[0] + r[1] * v[1] + r[2] * v[2]).max(0.0));
            }
            *o = [v[0], v[1], v[2], if channels == 4 { p[3] as f32 / max as f32 } else { 1.0 }];
        }
    });
    tone(w, h, rgba)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_curves_match_their_standards() {
        // BT.2408: paper white (203 nits) is coded 0.58 in PQ and 0.75 in HLG
        assert!((light(Curve::Pq, 0.5806) - 1.0).abs() < 0.02, "{}", light(Curve::Pq, 0.5806));
        assert!((light(Curve::Pq, 1.0) - 10_000.0 / 203.0).abs() < 0.1);
        let v = light(Curve::Hlg, 0.75);
        assert!((v.powf(1.2) * 1000.0 - 203.0).abs() < 3.0, "{}", v.powf(1.2) * 1000.0);
        assert_eq!(light(Curve::Pq, 0.0), 0.0);
    }

    #[test]
    fn an_ordinary_picture_stays_as_it_is() {
        let px: Vec<f32> = [0.0, 0.2159, 1.0].into_iter().flat_map(|v| [v, v, v, 1.0]).collect();
        let p = tone(3, 1, px).unwrap();
        assert_eq!(p.rgba, [0, 0, 0, 255, 128, 128, 128, 255, 255, 255, 255, 255]);
    }

    #[test]
    fn bright_light_is_pressed_together_in_its_own_hue() {
        // half white paper, half a lamp four times as bright
        let mut px = vec![];
        for i in 0..2000 {
            px.extend(if i % 2 == 0 { [1.0, 1.0, 1.0, 1.0] } else { [4.0, 2.0, 1.0, 1.0] });
        }
        let p = tone(2000, 1, px).unwrap();
        let (paper, lamp) = (&p.rgba[..4], &p.rgba[4..8]);
        assert!(paper[0] < 250 && paper[0] > 225, "{paper:?}");
        assert_eq!(lamp[0], 255);
        assert!(lamp[1] > 180 && lamp[1] < 192 && lamp[2] < lamp[1], "{lamp:?}");
    }

    #[test]
    fn a_wide_gamut_gray_stays_gray() {
        for g in [Gamut::P3, Gamut::Rec2020] {
            let m = g.to_srgb().unwrap();
            for r in m {
                assert!((r.iter().sum::<f32>() - 1.0).abs() < 1e-3);
            }
        }
        let p = from_coded(1, 1, &[400, 400, 400], 3, 1023, Curve::Pq, Gamut::Rec2020).unwrap();
        assert!(p.rgba[0].abs_diff(p.rgba[2]) <= 1 && p.rgba[0] > 60, "{:?}", p.rgba);
    }
}
