//! A file becomes a picture on the screen. First, where it helps, a small quick one; then the whole picture.
use std::path::Path;

use imagia::{ColorType, Decode, Format, Limits};
use lu_core::kinds::{self, Kind};

use crate::{
    Error, Pixels, Result, Turn,
    color::{self, Screen},
    hdr::{self, Curve, Gamut},
    movie,
    svg::Drawing,
};

/// A small file can claim any size: refused before anything is reserved.
pub const MOST_PIXELS: u64 = 400_000_000;
pub(crate) const LIMITS: Limits = Limits { max_side: 65_535, max_pixels: MOST_PIXELS, max_bytes: 3 << 30 };

pub struct Shot {
    pub pixels: Pixels,
    /// How it has to be turned to stand upright.
    pub turn: Turn,
    /// The size of the real picture, upright.
    pub full: (u32, u32),
    /// Made for the size of the window only; the whole picture is still to come.
    pub quick: bool,
    /// A part of the file is missing: this is what was left of it.
    pub torn: bool,
    pub pages: u32,
    /// It may be a moving picture (`movie::Movie` finds out).
    pub may_move: bool,
    /// Brighter than white in the file, pressed together for the screen.
    pub hdr: bool,
    pub format: &'static str,
    pub drawing: Option<Drawing>,
}

impl Shot {
    fn new(pixels: Pixels, format: &'static str) -> Shot {
        let full = (pixels.w, pixels.h);
        Shot { pixels, turn: Turn::NONE, full, quick: false, torn: false, pages: 1, may_move: false, hdr: false, format, drawing: None }
    }
}

pub fn read(path: &Path) -> Result<Vec<u8>> {
    std::fs::read(path).map_err(|e| Error::Closed(e.to_string()))
}

/// Width and height as the picture is shown, and the turn its EXIF asks for (1 to 8); from the file's head where the format allows it.
pub fn size(path: &Path, bytes: &[u8]) -> Result<(u32, u32, Option<u8>)> {
    let broken = |e: imagia::Error| Error::Broken(e.to_string());
    match kinds::of(path) {
        Some(Kind::Vector) => {
            let (d, _) = Drawing::open(bytes, path.parent())?;
            let (w, h) = d.size();
            return Ok(((w.round() as u32).max(1), (h.round() as u32).max(1), None));
        }
        Some(Kind::Raw) => {
            let s = full(path, bytes, &Screen::default())?;
            return Ok((s.full.0, s.full.1, imagia::metadata(bytes).ok().and_then(|m| m.orientation).map(|o| o as u8)));
        }
        _ => {}
    }
    #[cfg(windows)]
    if bytes.starts_with(b"II\xBC") {
        return crate::jxr::size(bytes).map(|(w, h)| (w, h, None)).ok_or_else(|| Error::Broken("jxr".into()));
    }
    let i = imagia::info(bytes).map_err(broken)?;
    if i.width as u64 * i.height as u64 > MOST_PIXELS {
        return Err(Error::TooBig);
    }
    let m = imagia::metadata(bytes).unwrap_or_default();
    // these two carry their turn in the picture itself, which `info` has seen already
    let done = matches!(i.format, Format::Heif | Format::Avif | Format::Jxl);
    let (w, h) = if done { (i.width, i.height) } else { exif_turn(&m).size(i.width, i.height) };
    Ok((w, h, m.orientation.map(|o| o as u8)))
}

/// The same from a file's first bytes, and never by decoding it: for thousands of files at once. None: the picture itself has
/// to be opened for it, or `head` is too short.
pub fn head_size(path: &Path, head: &[u8]) -> Option<(u32, u32)> {
    let quick = match kinds::of(path) {
        Some(Kind::Raw) | None => false,
        Some(Kind::Vector) => true,
        // `imagia::info` opens all others
        Some(_) => match Format::detect(head) {
            Some(Format::Heif | Format::Avif) => return crate::boxes::size(head),
            Some(Format::Jpeg | Format::Png | Format::Webp | Format::Gif | Format::Bmp | Format::Tiff | Format::Qoi) => true,
            _ => false,
        },
    };
    quick.then(|| size(path, head).ok()).flatten().map(|(w, h, _)| (w, h))
}

fn exif_turn(m: &imagia::Metadata) -> Turn {
    Turn::from_exif(m.orientation.map_or(1, |o| o as u16))
}

/// A picture just big enough for `want` (the window in device pixels, upright), in a fraction of the time. None: the whole
/// picture is just as quick, or there is no such way for this format.
pub fn quick(path: &Path, bytes: &[u8], want: (u32, u32), screen: &Screen) -> Option<Shot> {
    if want.0 < 100 || want.1 < 100 {
        return None;
    }
    match kinds::of(path) {
        Some(Kind::Raw) => raw_preview(bytes, screen).map(|(s, whole)| Shot { quick: !whole, ..s }),
        _ if bytes.starts_with(&[0xFF, 0xD8]) => {
            let m = imagia::metadata(bytes).unwrap_or_default();
            let turn = exif_turn(&m);
            let (w, h) = jpeg_size(bytes)?;
            let (uw, uh) = turn.size(w, h);
            let fit = (want.0 as f64 / uw as f64).min(want.1 as f64 / uh as f64);
            // an eighth, a quarter, half: the steps libjpeg makes nearly for free
            let eighths = [1u8, 2, 4].into_iter().find(|n| *n as f64 / 8.0 >= fit)?;
            let mut pixels = jpeg(bytes, eighths)?;
            color::to_screen(&mut pixels.rgba, m.icc.as_deref(), screen);
            Some(Shot { turn, full: (uw, uh), quick: true, ..Shot::new(pixels, "jpeg") })
        }
        _ => None,
    }
}

pub fn full(path: &Path, bytes: &[u8], screen: &Screen) -> Result<Shot> {
    let ext = kinds::ext(path);
    // the content decides, not the name: a WebP called .jpg opens as well
    let head = &bytes[..bytes.len().min(4)];
    if kinds::of_ext(&ext) == Some(Kind::Vector) {
        return svg(path, bytes, screen);
    }
    if kinds::of_ext(&ext) == Some(Kind::Raw) {
        return raw(bytes, screen);
    }
    #[cfg(windows)]
    if head.starts_with(b"II\xBC") {
        let mut p = crate::jxr::open(bytes)?;
        color::to_screen(&mut p.rgba, None, screen);
        return Ok(Shot { hdr: true, ..Shot::new(p, "jxr") });
    }
    if head.starts_with(&[0xFF, 0xD8]) {
        let m = imagia::metadata(bytes).unwrap_or_default();
        // inks go through their own profile, which the quick way does not know
        if !m.icc.as_deref().is_some_and(|p| p.get(16..20) == Some(b"CMYK"))
            && let Some(mut p) = jpeg(bytes, 8)
        {
            color::to_screen(&mut p.rgba, m.icc.as_deref(), screen);
            let turn = exif_turn(&m);
            return Ok(Shot { turn, full: turn.size(p.w, p.h), torn: torn_jpeg(bytes), ..Shot::new(p, "jpeg") });
        }
    }
    let Some(format) = Format::detect(bytes).or_else(|| Format::from_extension(&ext)) else {
        // a drawing without its extension
        return if looks_like_svg(bytes) { svg(path, bytes, screen) } else { Err(Error::Broken("unknown format".into())) };
    };
    let m = imagia::metadata(bytes).unwrap_or_default();
    let name = name_of(format);
    if matches!(format, Format::Exr | Format::Hdr) {
        return light(bytes, format, screen).map(|p| Shot { hdr: true, ..Shot::new(p, name) });
    }
    let cmyk = m.icc.as_deref().is_some_and(|p| p.get(16..20) == Some(b"CMYK"));
    let run = |partial| Decode::new(bytes).format(format).limits(LIMITS).orient(true).to_srgb(cmyk).partial(partial).run();
    let (image, torn) = match run(false) {
        Ok(i) => (i, false),
        // what is left of a file that was cut off is better than nothing
        Err(e) => match second(bytes, format).map(Ok).unwrap_or_else(|| run(true)) {
            Ok(i) => (i, true),
            Err(_) => return Err(Error::Broken(e.to_string())),
        },
    };
    let (pixels, hdr) = to_pixels(image, &m, if cmyk { None } else { m.icc.as_deref() }, screen)?;
    let pages = movie::pages(bytes);
    Ok(Shot { pages, may_move: may_move(format, bytes), hdr, torn, ..Shot::new(pixels, name) })
}

fn may_move(format: Format, bytes: &[u8]) -> bool {
    let has = |what: &[u8], within: usize| bytes[..bytes.len().min(within)].windows(what.len()).any(|w| w == what);
    match format {
        Format::Gif | Format::Jxl => true,
        Format::Webp => has(b"ANIM", 128),
        Format::Png => has(b"acTL", 64 << 10),
        Format::Avif | Format::Heif => has(b"avis", 64),
        _ => false,
    }
}

fn name_of(f: Format) -> &'static str {
    match f {
        Format::Jpeg | Format::JpegLossless => "jpeg",
        Format::Png => "png",
        Format::Webp => "webp",
        Format::Avif => "avif",
        Format::Heif => "heic",
        Format::Jxl => "jxl",
        Format::Tiff => "tiff",
        Format::Bmp => "bmp",
        Format::Gif => "gif",
        Format::Ico => "ico",
        Format::Psd => "psd",
        Format::Jpeg2000 => "jp2",
        Format::Raw => "raw",
        Format::Exr => "exr",
        Format::Hdr => "hdr",
        Format::Tga => "tga",
        Format::Dds => "dds",
        Format::Qoi => "qoi",
        Format::Icns => "icns",
        Format::Pnm => "pnm",
        _ => "other",
    }
}

/// The profile of a picture that says with numbers that its colours are P3.
pub(crate) fn wide(m: &imagia::Metadata) -> Option<&'static [u8]> {
    m.cicp.filter(|c| matches!(c.primaries, 11 | 12) && !matches!(c.transfer, 16 | 18)).map(|_| color::p3())
}

/// RGBA of the screen from whatever the decoder gave; true: it was brighter than white.
fn to_pixels(image: imagia::Image, m: &imagia::Metadata, icc: Option<&[u8]>, screen: &Screen) -> Result<(Pixels, bool)> {
    let (w, h) = image.dimensions();
    let curve = m.cicp.and_then(|c| match c.transfer {
        16 => Some(Curve::Pq),
        18 => Some(Curve::Hlg),
        _ => None,
    });
    if let (Some(curve), true) = (curve, matches!(image.color(), ColorType::Rgb | ColorType::Rgba)) {
        let gamut = match m.cicp.map(|c| c.primaries) {
            Some(9) => Gamut::Rec2020,
            Some(12 | 11) => Gamut::P3,
            _ => Gamut::Srgb,
        };
        let samples = image.samples_u16();
        if let Some(mut p) = hdr::from_coded(w, h, &samples, image.channels(), image.max_value(), curve, gamut) {
            color::to_screen(&mut p.rgba, None, screen);
            return Ok((p, true));
        }
    }
    let mut rgba = image.into_rgba8();
    color::to_screen(&mut rgba, icc.or_else(|| wide(m)), screen);
    Ok((Pixels::from_straight(w, h, rgba)?, false))
}

fn light(bytes: &[u8], format: Format, screen: &Screen) -> Result<Pixels> {
    let f = Decode::new(bytes).format(format).limits(LIMITS).run_float().map_err(|e| Error::Broken(e.to_string()))?;
    let (w, h, c) = (f.width(), f.height(), f.channels());
    let d = f.into_data();
    let rgba: Vec<f32> = d
        .chunks_exact(c)
        .flat_map(|p| match c {
            1 => [p[0], p[0], p[0], 1.0],
            2 => [p[0], p[0], p[0], p[1]],
            3 => [p[0], p[1], p[2], 1.0],
            _ => [p[0], p[1], p[2], p[3]],
        })
        .map(|v| if v.is_finite() { v.max(0.0) } else { 0.0 })
        .collect();
    let mut p = hdr::tone(w, h, rgba).ok_or(Error::Broken("empty picture".into()))?;
    color::to_screen(&mut p.rgba, None, screen);
    Ok(p)
}

fn svg(path: &Path, bytes: &[u8], screen: &Screen) -> Result<Shot> {
    let (d, mut p) = Drawing::open(bytes, path.parent())?;
    if p.opaque {
        color::to_screen(&mut p.rgba, None, screen);
    }
    Ok(Shot { drawing: Some(d), ..Shot::new(p, "svg") })
}

fn looks_like_svg(bytes: &[u8]) -> bool {
    let head = String::from_utf8_lossy(&bytes[..bytes.len().min(1024)]);
    head.contains("<svg")
}

/// The picture the camera itself made and put into the raw file; true: it is as big as the raw picture.
fn raw_preview(bytes: &[u8], screen: &Screen) -> Option<(Shot, bool)> {
    let image = Decode::new(bytes).format(Format::Raw).limits(LIMITS).orient(true).raw_preview(true).raw_preview_min_long_edge(800).run().ok()?;
    let (w, h) = image.dimensions();
    let real = raw_size(bytes);
    let whole = real.is_none_or(|(rw, rh)| w.max(h) as f64 >= rw.max(rh) as f64 * 0.9);
    let mut rgba = image.into_rgba8();
    color::to_screen(&mut rgba, None, screen);
    let p = Pixels::from_straight(w, h, rgba).ok()?;
    let full = if whole { (w, h) } else { real.map_or((w, h), |(rw, rh)| if (w > h) == (rw > rh) { (rw, rh) } else { (rh, rw) }) };
    Some((Shot { full, ..Shot::new(p, "raw") }, whole))
}

/// The size of the developed picture, as the camera noted it.
fn raw_size(bytes: &[u8]) -> Option<(u32, u32)> {
    let e = imagia::metadata(bytes).ok()?.parsed_exif()?.ok()?;
    let n = |id: &str| e.get(imagia::meta::Tag::by_name(id)?)?.as_u32().filter(|v| *v > 800);
    Some((n("PixelXDimension").or_else(|| n("ExifImageWidth"))?, n("PixelYDimension").or_else(|| n("ExifImageHeight"))?))
}

fn raw(bytes: &[u8], screen: &Screen) -> Result<Shot> {
    // the camera's own picture has the colours the photographer saw; it is developed only when that one is too small
    if let Some((s, true)) = raw_preview(bytes, screen) {
        return Ok(s);
    }
    let image = Decode::new(bytes).format(Format::Raw).limits(LIMITS).orient(true).run().map_err(|e| Error::Broken(e.to_string()))?;
    let (w, h) = image.dimensions();
    let mut rgba = image.into_rgba8();
    color::to_screen(&mut rgba, None, screen);
    Ok(Shot::new(Pixels::from_straight(w, h, rgba)?, "raw"))
}

// ------------------------------------------------------------------------------------------------ JPEG

fn jpeg_size(bytes: &[u8]) -> Option<(u32, u32)> {
    let d = mozjpeg::Decompress::new_mem(bytes).ok()?;
    Some((d.width() as u32, d.height() as u32))
}

/// With libjpeg-turbo, straight into the memory the screen gets. `eighths`: 8 is the whole size.
fn jpeg(bytes: &[u8], eighths: u8) -> Option<Pixels> {
    std::panic::catch_unwind(|| {
        let mut d = mozjpeg::Decompress::new_mem(bytes).ok()?;
        if d.width() as u64 * d.height() as u64 > MOST_PIXELS || d.components().len() > 3 {
            return None;
        }
        d.scale(eighths);
        let mut d = d.to_colorspace(mozjpeg::ColorSpace::JCS_EXT_RGBA).ok()?;
        let (w, h) = (d.width() as u32, d.height() as u32);
        let rgba: Vec<u8> = d.read_scanlines().ok()?;
        Pixels::new(w, h, rgba, true).ok()
    })
    .ok()
    .flatten()
}

/// The file ends before its picture does. (Phones hang films behind the picture; those have an end marker before it.)
fn torn_jpeg(b: &[u8]) -> bool {
    let mut i = 2;
    // the headers
    loop {
        match (b.get(i), b.get(i + 1)) {
            (Some(0xFF), Some(0xFF)) => i += 1,
            (Some(0xFF), Some(0xDA)) => break,
            (Some(0xFF), Some(_)) => {
                let Some(len) = b.get(i + 2..i + 4) else { return true };
                i += 2 + u16::from_be_bytes([len[0], len[1]]) as usize;
            }
            _ => return true,
        }
    }
    // the packed picture: FF D9 can only be its end
    !b[i..].windows(2).any(|w| w == [0xFF, 0xD9])
}

/// A second, independent decoder for the format most pictures on the web have.
fn second(bytes: &[u8], format: Format) -> Option<imagia::Image> {
    if format != Format::Webp {
        return None;
    }
    let (mut w, mut h) = (0i32, 0i32);
    // SAFETY: the decoder reads only `bytes`; it returns a buffer of w*h*4 bytes that is copied and freed.
    unsafe {
        let p = libwebp_sys::WebPDecodeRGBA(bytes.as_ptr(), bytes.len(), &mut w, &mut h);
        if p.is_null() {
            return None;
        }
        let px = std::slice::from_raw_parts(p, w as usize * h as usize * 4).to_vec();
        libwebp_sys::WebPFree(p.cast());
        imagia::Image::from_u8(w as u32, h as u32, ColorType::Rgba, px).ok()
    }
}

/// A panorama stands as high as its neighbours in the gallery: it may be up to one and a half times as long, or it would be blurred.
fn long_enough(edge: u32, (w, h): (u32, u32)) -> u32 {
    let flat = w as f64 / h.max(1) as f64;
    ((edge as f64 * 0.45 * flat) as u32).clamp(edge, edge + edge / 2)
}

/// A small upright picture for the gallery. `edge`: the longest side (`long_enough`: of all but panoramas).
pub fn thumb(path: &Path, edge: u32, screen: &Screen) -> Result<Pixels> {
    let bytes = read(path)?;
    let edge = head_size(path, &bytes).map_or(edge, |s| long_enough(edge, s));
    let shot = match quick(path, &bytes, (edge.max(100), edge.max(100)), screen) {
        Some(s) => s,
        None => full(path, &bytes, screen)?,
    };
    // a raw file's own preview is more than enough here
    let (w, h) = shot.pixels.fitting(edge, edge);
    Ok(shot.pixels.averaged(w, h)?.turned(shot.turn))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn picture(w: u32, h: u32) -> Vec<u8> {
        (0..h).flat_map(|y| (0..w).flat_map(move |x| [(x * 255 / w) as u8, (y * 255 / h) as u8, 90])).collect()
    }

    fn jpeg_file(w: u32, h: u32) -> Vec<u8> {
        let mut c = mozjpeg::Compress::new(mozjpeg::ColorSpace::JCS_RGB);
        c.set_size(w as usize, h as usize);
        c.set_quality(90.0);
        let mut c = c.start_compress(vec![]).unwrap();
        c.write_scanlines(&picture(w, h)).unwrap();
        c.finish().unwrap()
    }

    fn turned_jpeg(w: u32, h: u32, orientation: u16) -> Vec<u8> {
        let mut e = imagia::meta::Exif::empty();
        e.set(imagia::meta::Tag::ORIENTATION, orientation).unwrap();
        imagia::embed_metadata(&jpeg_file(w, h), &imagia::Metadata { exif: Some(e.into_bytes()), ..Default::default() }).unwrap()
    }

    #[test]
    fn a_big_photo_comes_quickly_first() {
        let b = turned_jpeg(1600, 1200, 6);
        let s = quick(Path::new("a.jpg"), &b, (500, 500), &Screen::default()).unwrap();
        assert_eq!((s.pixels.w, s.pixels.h, s.full, s.quick), (800, 600, (1200, 1600), true));
        assert_eq!(s.turn, Turn { quarters: 1, mirror: false });
        let f = full(Path::new("a.jpg"), &b, &Screen::default()).unwrap();
        assert_eq!((f.pixels.w, f.pixels.h, f.full, f.quick, f.torn), (1600, 1200, (1200, 1600), false, false));
        // the window is nearly as big as the picture: no detour
        assert!(quick(Path::new("a.jpg"), &b, (1100, 1100), &Screen::default()).is_none());
    }

    #[test]
    fn the_first_bytes_tell_the_size() {
        let p = Pixels::new(700, 500, picture(700, 500).chunks(3).flat_map(|c| [c[0], c[1], c[2], 255]).collect(), true).unwrap();
        for (name, format) in [("a.jpg", crate::save::Format::Jpeg), ("a.png", crate::save::Format::Png), ("a.webp", crate::save::Format::Webp), ("a.avif", crate::save::Format::Avif)] {
            let b = crate::save::small(&p, format).unwrap();
            assert_eq!(head_size(Path::new(name), &b[..b.len().min(900)]), Some((700, 500)), "{name}");
            assert_eq!(size(Path::new(name), &b).map(|s| (s.0, s.1)).unwrap(), (700, 500), "{name}");
            // the content counts here as well
            assert_eq!(head_size(Path::new("other.bmp"), &b), Some((700, 500)), "{name}");
        }
        assert_eq!(head_size(Path::new("a.jpg"), &turned_jpeg(1600, 1200, 6)[..9000]), Some((1200, 1600)));
        let jxl = crate::save::small(&p, crate::save::Format::Jxl).unwrap();
        for (name, b) in [("a.jxl", &jxl[..]), ("a.cr2", &jpeg_file(80, 60)), ("a.txt", &jpeg_file(80, 60)), ("a.jpg", b"no picture"), ("a.jpg", b"")] {
            assert_eq!(head_size(Path::new(name), b), None, "{name}");
        }
    }

    #[test]
    fn a_cut_photo_shows_what_is_left_and_says_so() {
        let b = jpeg_file(1600, 1200);
        let f = full(Path::new("a.jpg"), &b[..b.len() / 2], &Screen::default()).unwrap();
        assert!(f.torn);
        assert_eq!(f.pixels.w, 1600);
        // a film behind the picture is no damage
        let mut with_film = b.clone();
        with_film.extend_from_slice(&[7; 5000]);
        assert!(!full(Path::new("a.jpg"), &with_film, &Screen::default()).unwrap().torn);
    }

    #[test]
    fn the_content_counts_not_the_name() {
        let i = imagia::Image::from_u8(40, 30, ColorType::Rgb, picture(40, 30)).unwrap();
        let b = i.to_png().unwrap();
        let s = full(Path::new("wrong.jpg"), &b, &Screen::default()).unwrap();
        assert_eq!((s.format, s.full, s.pixels.opaque), ("png", (40, 30), true));
        assert!(matches!(full(Path::new("x.jpg"), b"no picture", &Screen::default()), Err(Error::Broken(_))));
        assert!(matches!(full(Path::new("x.png"), b"", &Screen::default()), Err(Error::Broken(_))));
    }

    #[test]
    fn deep_and_see_through_pictures() {
        let i = imagia::Image::from_u16(2, 1, 16, ColorType::Rgba, vec![65535, 0, 0, 65535, 65535, 65535, 65535, 32768]).unwrap();
        let s = full(Path::new("a.png"), &i.to_png().unwrap(), &Screen::default()).unwrap();
        assert!(!s.pixels.opaque);
        assert_eq!(s.pixels.rgba, [255, 0, 0, 255, 128, 128, 128, 128]);
    }

    #[test]
    fn a_thumbnail_is_small_and_upright() {
        let d = std::env::temp_dir().join(format!("lu-thumb-{}.jpg", std::process::id()));
        std::fs::write(&d, turned_jpeg(1600, 1200, 8)).unwrap();
        let t = thumb(&d, 288, &Screen::default()).unwrap();
        assert_eq!((t.w, t.h), (216, 288));
        // a panorama is longer, a usual picture and a tower are not
        for (size, small) in [((3000, 800), (1536, 410)), ((2400, 1000), (1106, 461)), ((1920, 1080), (1024, 576)), ((800, 3000), (273, 1024))] {
            std::fs::write(&d, jpeg_file(size.0, size.1)).unwrap();
            let t = thumb(&d, 1024, &Screen::default()).unwrap();
            assert!(t.w.abs_diff(small.0) < 3 && t.h.abs_diff(small.1) < 3, "{size:?}: {}x{}", t.w, t.h);
        }
        std::fs::remove_file(d).unwrap();
        assert!(matches!(thumb(&PathBuf::from("does not exist.jpg"), 288, &Screen::default()), Err(Error::Closed(_))));
    }

    #[test]
    fn a_hdr_avif_is_pressed_into_the_screen() {
        // the coded values are taken for PQ: 0.58 is paper white
        let i = imagia::Image::from_u16(4, 4, 10, ColorType::Rgb, vec![594; 48]).unwrap();
        let m = imagia::Metadata { cicp: Some(imagia::Cicp { primaries: 9, transfer: 16, matrix: 9, full_range: true }), ..Default::default() };
        let (p, hdr) = to_pixels(i, &m, None, &Screen::default()).unwrap();
        assert!(hdr && p.rgba[0] > 240, "{:?}", &p.rgba[..4]);
    }
}
