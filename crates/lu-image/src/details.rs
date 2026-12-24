//! What a photo tells about itself, as numbers: the window writes them in the user's language.
use imagia::{Metadata, meta::{Exif, Ifd, Tag}};
use serde::Serialize;

use crate::Pixels;

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Details {
    pub camera: Option<String>,
    pub lens: Option<String>,
    /// `2026-07-01T12:34:56`, in the time of the place where it was taken.
    pub taken: Option<String>,
    pub iso: Option<u32>,
    pub aperture: Option<f64>,
    /// Seconds.
    pub exposure: Option<f64>,
    /// In stops.
    pub bias: Option<f64>,
    pub focal: Option<f64>,
    /// What it would be on a 35 mm film.
    pub focal35: Option<u32>,
    pub flash: Option<bool>,
    pub colours: Option<String>,
    pub gps: Option<(f64, f64)>,
    pub altitude: Option<f64>,
    pub software: Option<String>,
    pub artist: Option<String>,
    pub copyright: Option<String>,
    pub text: Option<String>,
}

/// Tags of a TIFF file that describe the picture and not how it is stored.
const DESCRIBE: [u16; 16] = [270, 271, 272, 274, 282, 283, 296, 305, 306, 315, 33_432, 40_091, 40_092, 40_093, 40_094, 40_095];

/// The EXIF block of any file. In a TIFF it is spread over the file itself.
pub fn exif_of(bytes: &[u8], m: &Metadata) -> Option<Exif> {
    if let Some(e) = &m.exif {
        return Exif::parse(e).ok();
    }
    if !(bytes.starts_with(b"II*\0") || bytes.starts_with(b"MM\0*")) {
        return None;
    }
    let mut out = Exif::empty();
    let mut any = false;
    for e in Exif::parse(bytes).ok()?.entries() {
        let wanted = match e.tag.ifd {
            Ifd::Primary => DESCRIBE.contains(&e.tag.id),
            // the camera maker's notes point into the old file
            Ifd::Exif => e.tag.id != 0x927C,
            Ifd::Gps => true,
            _ => false,
        };
        any |= wanted && out.set(e.tag, e.value).is_ok();
    }
    any.then_some(out)
}

fn clean(s: String) -> Option<String> {
    let s = s.trim_matches(|c: char| c.is_whitespace() || c == '\0').to_string();
    (!s.is_empty()).then_some(s)
}

fn moment(s: &str) -> Option<String> {
    let b = s.trim().as_bytes();
    let ok = b.len() >= 19 && b[..19].iter().enumerate().all(|(i, c)| matches!(i, 4 | 7 | 10 | 13 | 16) || c.is_ascii_digit());
    if !ok || &b[..4] == b"0000" {
        return None;
    }
    let s = std::str::from_utf8(&b[..19]).ok()?;
    Some(format!("{}-{}-{}T{}:{}:{}", &s[..4], &s[5..7], &s[8..10], &s[11..13], &s[14..16], &s[17..19]))
}

pub fn of(bytes: &[u8]) -> Details {
    let m = imagia::metadata(bytes).unwrap_or_default();
    let profile = m.icc.as_deref().and_then(crate::color::name).or_else(|| crate::decode::wide(&m).map(|_| "Display P3".to_string()));
    let mut d = Details { colours: profile, ..Details::default() };
    let Some(e) = exif_of(bytes, &m) else { return d };
    let text = |id: &str| e.get(Tag::by_name(id)?)?.as_str().map(str::to_string).and_then(clean);
    let num = |id: &str| e.get(Tag::by_name(id)?)?.as_f64().filter(|v| v.is_finite());
    let (make, model) = (e.make().and_then(clean), e.model().and_then(clean));
    d.camera = match (make, model) {
        // "Canon Canon EOS R5"
        (Some(a), Some(b)) if b.to_lowercase().starts_with(&a.to_lowercase()) => Some(b),
        (Some(a), Some(b)) => Some(format!("{a} {b}")),
        (a, b) => b.or(a),
    };
    d.lens = e.lens_model().and_then(clean);
    d.taken = e.date_time_original().or_else(|| text("DateTime")).and_then(|t| moment(&t));
    d.iso = e.iso().filter(|v| *v > 0);
    d.aperture = e.f_number().filter(|v| *v > 0.0 && v.is_finite());
    d.exposure = e.exposure_time().filter(|v| *v > 0.0 && v.is_finite());
    d.bias = num("ExposureBiasValue").or_else(|| num("ExposureCompensation")).filter(|v| v.abs() < 20.0);
    d.focal = e.focal_length().filter(|v| *v > 0.0 && v.is_finite());
    d.focal35 = num("FocalLengthIn35mmFilm").map(|v| v as u32).filter(|v| *v > 0);
    d.flash = num("Flash").map(|v| v as u32 & 1 == 1);
    if d.colours.is_none() {
        d.colours = match num("ColorSpace").map(|v| v as u32) {
            Some(1) => Some("sRGB".into()),
            Some(2) => Some("Adobe RGB".into()),
            _ => None,
        };
    }
    d.gps = e.gps_position().filter(|(a, b)| a.is_finite() && b.is_finite() && a.abs() <= 90.0 && b.abs() <= 180.0 && (*a, *b) != (0.0, 0.0));
    if d.gps.is_some() {
        let below = e.get(Tag { ifd: Ifd::Gps, id: 5 }).and_then(|v| v.as_u32()) == Some(1);
        d.altitude = e.get(Tag { ifd: Ifd::Gps, id: 6 }).and_then(|v| v.as_f64()).filter(|v| v.is_finite() && *v < 20_000.0).map(|v| if below { -v } else { v });
    }
    d.software = text("Software");
    d.artist = text("Artist");
    d.copyright = text("Copyright");
    // some cameras write their own name there
    d.text = text("ImageDescription").filter(|t| t.len() < 2000 && Some(t) != d.camera.as_ref());
    d
}

/// When a photo was taken, in milliseconds since 1970, read from as little of the file as possible: for sorting a whole folder.
pub fn taken(path: &std::path::Path) -> Option<i64> {
    use std::io::{Read, Seek, SeekFrom};
    let mut f = std::fs::File::open(path).ok()?;
    let mut part = |at: u64, len: usize| -> Option<Vec<u8>> {
        let mut b = Vec::with_capacity(len);
        f.seek(SeekFrom::Start(at)).ok()?;
        f.by_ref().take(len as u64).read_to_end(&mut b).ok()?;
        Some(b)
    };
    let head = part(0, 96 << 10)?;
    let when = |e: &Exif| {
        let t = e.date_time_original().or_else(|| e.get(Tag::by_name("DateTime")?)?.as_str().map(str::to_string)).and_then(|t| moment(&t))?;
        let t = chrono::NaiveDateTime::parse_from_str(&t, "%Y-%m-%dT%H:%M:%S").ok()?;
        t.and_local_timezone(chrono::Local).earliest().map(|t| t.timestamp_millis())
    };
    if head.get(4..8) == Some(b"ftyp") {
        let (at, len) = exif_place(&head)?;
        let b = part(at, len.min(256 << 10) as usize)?;
        // how many bytes come before the directories
        let skip = u32::from_be_bytes(*b.first_chunk::<4>()?) as usize + 4;
        return when(&Exif::parse(b.get(skip..)?).ok()?);
    }
    when(&exif_of(&head, &imagia::metadata(&head).unwrap_or_default())?)
}

fn be(b: &[u8], at: &mut usize, n: usize) -> Option<u64> {
    let v = b.get(*at..*at + n)?.iter().fold(0u64, |v, x| v << 8 | *x as u64);
    *at += n;
    Some(v)
}

/// The boxes of a HEIC or AVIF file: (name, from, to) of each.
fn boxes(b: &[u8], mut at: usize, end: usize) -> Vec<([u8; 4], usize, usize)> {
    let mut out = vec![];
    while let Some(h) = b.get(at..at + 8).filter(|_| at + 8 <= end) {
        let mut n = u32::from_be_bytes([h[0], h[1], h[2], h[3]]) as usize;
        let mut from = at + 8;
        if n == 1 {
            let mut p = from;
            n = be(b, &mut p, 8).unwrap_or(0) as usize;
            from = p;
        }
        let to = if n == 0 { end } else { at.saturating_add(n) };
        if to < from {
            break;
        }
        out.push(([h[4], h[5], h[6], h[7]], from, to.min(end)));
        at = to;
    }
    out
}

/// Where the EXIF block of a HEIC or AVIF file lies.
fn exif_place(b: &[u8]) -> Option<(u64, u64)> {
    let find = |l: &[([u8; 4], usize, usize)], n: &[u8; 4]| l.iter().find(|x| x.0 == *n).map(|x| (x.1, x.2));
    let (from, to) = find(&boxes(b, 0, b.len()), b"meta")?;
    let inner = boxes(b, from + 4, to);
    let (mut p, end) = find(&inner, b"iinf")?;
    let version = be(b, &mut p, 4)? >> 24;
    be(b, &mut p, if version == 0 { 2 } else { 4 })?;
    let id = boxes(b, p, end).iter().filter(|x| x.0 == *b"infe").find_map(|x| {
        let mut p = x.1;
        let v = be(b, &mut p, 4)? >> 24;
        let id = be(b, &mut p, if v >= 3 { 4 } else { 2 })?;
        be(b, &mut p, 2)?;
        (v >= 2 && b.get(p..p + 4) == Some(b"Exif")).then_some(id)
    })?;
    let (mut p, _) = find(&inner, b"iloc")?;
    let v = be(b, &mut p, 4)? >> 24;
    let sizes = be(b, &mut p, 2)?;
    let n = |shift: u64| (sizes >> shift & 15) as usize;
    let (offset, length, base, index) = (n(12), n(8), n(4), if v == 0 { 0 } else { n(0) });
    let count = be(b, &mut p, if v < 2 { 2 } else { 4 })?;
    for _ in 0..count {
        let item = be(b, &mut p, if v < 2 { 2 } else { 4 })?;
        // (1: the bytes lie in the meta box itself, which no camera does with EXIF)
        let method = if v == 0 { 0 } else { be(b, &mut p, 2)? & 15 };
        be(b, &mut p, 2)?;
        let start = be(b, &mut p, base)?;
        for i in 0..be(b, &mut p, 2)? {
            be(b, &mut p, index)?;
            let (o, l) = (be(b, &mut p, offset)?, be(b, &mut p, length)?);
            if item == id && i == 0 && method == 0 {
                return Some((start + o, l));
            }
        }
    }
    None
}

/// How often every brightness occurs: red, green, blue, brightness; 128 steps each, 0-255 of the highest (without the ends,
/// or a black border would press everything else flat).
#[derive(Debug, Clone, Serialize)]
pub struct Histogram {
    pub r: Vec<u8>,
    pub g: Vec<u8>,
    pub b: Vec<u8>,
    pub y: Vec<u8>,
}

pub fn histogram(p: &Pixels) -> Histogram {
    let step = ((p.count() / 260_000).max(1) as f64).sqrt().ceil() as usize;
    let mut n = [[0u32; 128]; 4];
    for row in p.rgba.chunks_exact(p.row()).step_by(step) {
        for q in row.as_chunks::<4>().0.iter().step_by(step).filter(|q| q[3] > 127) {
            let y = (54 * q[0] as u32 + 183 * q[1] as u32 + 19 * q[2] as u32) >> 8;
            n[0][q[0] as usize / 2] += 1;
            n[1][q[1] as usize / 2] += 1;
            n[2][q[2] as usize / 2] += 1;
            n[3][y as usize / 2] += 1;
        }
    }
    let top = n.iter().flat_map(|c| c[2..126].iter()).copied().max().unwrap_or(0).max(1) as f32;
    let [r, g, b, y] = n.map(|c| c.iter().map(|v| (*v as f32 / top).min(1.0).powf(0.8)).map(|v| (v * 255.0) as u8).collect());
    Histogram { r, g, b, y }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_photo_tells_how_it_was_taken() {
        let mut e = Exif::empty();
        let mut set = |n: &str, v: imagia::meta::Value| e.set(Tag::by_name(n).unwrap(), v).unwrap();
        use imagia::meta::Value as V;
        set("Make", V::Ascii("Canon".into()));
        set("Model", V::Ascii("Canon EOS R5".into()));
        set("DateTimeOriginal", V::Ascii("2026:07:01 12:34:56".into()));
        set("ExposureTime", V::Rational(vec![(1, 250)]));
        set("FNumber", V::Rational(vec![(28, 10)]));
        set("Flash", V::Short(vec![16]));
        set("GPSLatitudeRef", V::Ascii("N".into()));
        set("GPSLatitude", V::Rational(vec![(39, 1), (30, 1), (0, 1)]));
        set("GPSLongitudeRef", V::Ascii("W".into()));
        set("GPSLongitude", V::Rational(vec![(32, 1), (0, 1), (36, 1)]));
        let p = Pixels::new(8, 8, [90, 20, 200, 255].repeat(64), true).unwrap();
        for f in [crate::save::Format::Jpeg, crate::save::Format::Tiff, crate::save::Format::Png] {
            let s = crate::save::Source { pixels: p.clone(), meta: Metadata { exif: Some(e.clone().into_bytes()), icc: Some(crate::color::p3().to_vec()), ..Default::default() }, format: "x", lossy: false, gray: false, torn: false };
            let d = of(&crate::save::write(&p, &s, f).unwrap());
            assert_eq!((d.camera.as_deref(), d.taken.as_deref(), d.exposure, d.aperture, d.flash), (Some("Canon EOS R5"), Some("2026-07-01T12:34:56"), Some(0.004), Some(2.8), Some(false)), "{f:?}");
            let (a, b) = d.gps.unwrap();
            assert!((a - 39.5).abs() < 1e-6 && (b + 32.01).abs() < 1e-6);
            assert!(d.colours.unwrap().contains("P3"));
        }
        assert_eq!(moment("0000:00:00 00:00:00"), None);
        assert_eq!(of(b"nothing"), Details::default());
    }

    #[test]
    fn the_histogram_shows_where_the_light_is() {
        let p = Pixels::new(64, 64, [[60, 60, 60, 255], [200, 60, 60, 255]].concat().repeat(2048), true).unwrap();
        let h = histogram(&p);
        assert_eq!((h.g[30], h.r.len()), (255, 128));
        assert!(h.r[30] > 100 && h.r[100] > 100 && h.b[100] == 0);
    }
}
