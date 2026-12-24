//! From the colours of the file to the colours of the monitor.
use std::{
    collections::hash_map::DefaultHasher,
    hash::{Hash, Hasher},
    sync::{Arc, Mutex},
};

use moxcms::{ColorProfile, DataColorSpace, InPlaceTransformExecutor, Layout, RenderingIntent, TransformOptions};
use rayon::prelude::*;

/// The colour space of the screen the window is on. The default is sRGB.
#[derive(Clone, Default)]
pub struct Screen(Option<Arc<Vec<u8>>>);

/// Phones write P3 pictures with three numbers instead of a profile.
pub fn p3() -> &'static [u8] {
    static P: std::sync::LazyLock<Vec<u8>> = std::sync::LazyLock::new(|| ColorProfile::new_display_p3().encode().unwrap_or_default());
    &P
}

/// A profile that pictures with red, green and blue can keep.
pub fn is_rgb(icc: &[u8]) -> bool {
    ColorProfile::new_from_slice(icc).is_ok_and(|p| p.color_space == DataColorSpace::Rgb)
}

/// What the profile calls itself.
pub fn name(icc: &[u8]) -> Option<String> {
    let text = match ColorProfile::new_from_slice(icc).ok()?.description? {
        moxcms::ProfileText::PlainString(s) => s,
        moxcms::ProfileText::Localizable(v) => v.into_iter().next()?.value,
        moxcms::ProfileText::Description(d) => if d.ascii_string.is_empty() { d.unicode_string } else { d.ascii_string },
    };
    let text = text.trim_matches(|c: char| c == '\0' || c.is_whitespace());
    (!text.is_empty()).then(|| text.chars().take(60).collect())
}

impl Screen {
    /// Nothing is changed: for pictures that will be saved with their own profile.
    pub fn own() -> Screen {
        static OWN: std::sync::LazyLock<Arc<Vec<u8>>> = std::sync::LazyLock::new(|| Arc::new(b"own".to_vec()));
        Screen(Some(OWN.clone()))
    }

    fn is_own(&self) -> bool {
        self.0.as_deref().is_some_and(|b| b == b"own")
    }

    /// The monitor's ICC profile; an unusable one counts as sRGB.
    pub fn from_icc(icc: Vec<u8>) -> Screen {
        let ok = ColorProfile::new_from_slice(&icc).is_ok_and(|p| p.color_space == DataColorSpace::Rgb && !is_srgb(&p));
        Screen(ok.then(|| Arc::new(icc)))
    }

    pub fn is_srgb(&self) -> bool {
        self.0.is_none()
    }

    pub fn key(&self) -> u64 {
        self.0.as_deref().map_or(0, |b| hash(b))
    }

    fn profile(&self) -> ColorProfile {
        self.0.as_deref().and_then(|b| ColorProfile::new_from_slice(b).ok()).unwrap_or_else(ColorProfile::new_srgb)
    }
}

type Exec = Arc<dyn InPlaceTransformExecutor<u8> + Send + Sync>;
/// None: there is nothing to do.
type Known = Vec<(u64, u64, Option<Exec>)>;
static KNOWN: Mutex<Known> = Mutex::new(vec![]);

fn hash(b: &[u8]) -> u64 {
    let mut h = DefaultHasher::new();
    b.hash(&mut h);
    h.finish()
}

fn build(from: &ColorProfile, to: &ColorProfile) -> Option<Exec> {
    let o = TransformOptions { rendering_intent: RenderingIntent::RelativeColorimetric, ..Default::default() };
    let t = from.create_in_place_transform_8bit(Layout::Rgba, to, o).ok()?;
    // a profile that changes no colour visibly (sRGB under another name) is not worth the time
    let mut probe: Vec<u8> = vec![];
    for r in 0..5u8 {
        for g in 0..5u8 {
            for b in 0..5u8 {
                probe.extend([r * 63, g * 63, b * 63, 255]);
            }
        }
    }
    let before = probe.clone();
    t.transform(&mut probe).ok()?;
    probe.iter().zip(&before).any(|(a, b)| a.abs_diff(*b) > 2).then_some(t)
}

fn is_srgb(p: &ColorProfile) -> bool {
    build(p, &ColorProfile::new_srgb()).is_none()
}

fn transform(icc: Option<&[u8]>, screen: &Screen) -> Option<Exec> {
    if screen.is_own() || (icc.is_none() && screen.is_srgb()) {
        return None;
    }
    let (a, b) = (icc.map_or(0, hash), screen.key());
    if let Some((_, _, t)) = KNOWN.lock().unwrap().iter().find(|k| (k.0, k.1) == (a, b)) {
        return t.clone();
    }
    let from = icc.and_then(|i| ColorProfile::new_from_slice(i).ok()).filter(|p| p.color_space == DataColorSpace::Rgb);
    // a profile we cannot read (or of inks or grays, which are RGB by now) counts as sRGB
    let t = if from.is_none() && screen.is_srgb() { None } else { build(&from.unwrap_or_else(ColorProfile::new_srgb), &screen.profile()) };
    let mut known = KNOWN.lock().unwrap();
    known.push((a, b, t.clone()));
    if known.len() > 16 {
        known.remove(0);
    }
    t
}

/// Straight or opaque RGBA in the colours of `icc` (None: sRGB) becomes RGBA in the colours of the screen.
pub fn to_screen(rgba: &mut [u8], icc: Option<&[u8]>, screen: &Screen) {
    if let Some(t) = transform(icc, screen) {
        rgba.par_chunks_mut(256 << 10).for_each(|c| {
            let _ = t.transform(c);
        });
    }
}

/// A gray picture whose steps are not those of sRGB (scanners): only its curve counts.
pub fn gray_to_srgb(rgba: &mut [u8], icc: &[u8]) {
    let table = || -> Option<Vec<u8>> {
        let from = ColorProfile::new_from_slice(icc).ok()?;
        let t = from.create_transform_8bit(Layout::Gray, &ColorProfile::new_srgb(), Layout::Rgb, TransformOptions::default()).ok()?;
        let (g, mut out): (Vec<u8>, _) = ((0..=255).collect(), vec![0u8; 768]);
        t.transform(&g, &mut out).ok()?;
        Some(out.iter().step_by(3).copied().collect())
    };
    if let Some(t) = table().filter(|t| t.iter().enumerate().any(|(i, v)| v.abs_diff(i as u8) > 2)) {
        rgba.par_chunks_mut(1 << 20).for_each(|c| c.as_chunks_mut::<4>().0.iter_mut().filter(|q| q[3] == 255).for_each(|q| *q = [t[q[0] as usize], t[q[1] as usize], t[q[2] as usize], 255]));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn icc(p: &ColorProfile) -> Vec<u8> {
        p.encode().unwrap()
    }

    #[test]
    fn a_wide_colour_becomes_stronger_on_an_ordinary_screen() {
        let p3 = icc(&ColorProfile::new_display_p3());
        let mut px = [200, 60, 60, 255, 128, 128, 128, 77];
        to_screen(&mut px, Some(&p3), &Screen::default());
        assert!(px[0] > 210 && px[1] < 55, "{px:?}");
        assert!(px[4].abs_diff(128) <= 1 && px[7] == 77, "gray and transparency stay: {px:?}");
    }

    #[test]
    fn srgb_under_any_name_is_left_alone() {
        let s = icc(&ColorProfile::new_srgb());
        assert!(transform(Some(&s), &Screen::default()).is_none());
        assert!(transform(None, &Screen::default()).is_none());
        assert!(transform(Some(b"no profile at all"), &Screen::default()).is_none());
        assert!(Screen::from_icc(s).is_srgb());
        assert!(Screen::from_icc(vec![1, 2, 3]).is_srgb());
    }

    #[test]
    fn a_wide_screen_shows_the_wide_colour_itself() {
        let p3 = icc(&ColorProfile::new_display_p3());
        let screen = Screen::from_icc(p3.clone());
        assert!(!screen.is_srgb());
        let mut px = [200, 60, 60, 255];
        to_screen(&mut px, Some(&p3), &screen);
        assert_eq!(px, [200, 60, 60, 255]);
        // and an sRGB red is not blown up to the screen's red
        let mut px = [255, 0, 0, 255];
        to_screen(&mut px, None, &screen);
        assert!(px[0] < 240 && px[1] > 30, "{px:?}");
    }
}
