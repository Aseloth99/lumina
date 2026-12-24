//! Edited copies, exports, and what may be written over the original.
use std::path::Path;

use imagia::{Metadata, meta::{Exif, Ifd, Tag}};
use lu_core::kinds::{self, Kind};
use serde::{Deserialize, Serialize};

use crate::{Error, Pixels, Result, adjust::{self, Adjust}, color::{self, Screen}, decode};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Format {
    Jpeg,
    Png,
    Webp,
    Avif,
    Jxl,
    Tiff,
    Bmp,
}

impl Format {
    pub fn ext(self) -> &'static str {
        match self {
            Format::Jpeg => "jpg",
            Format::Png => "png",
            Format::Webp => "webp",
            Format::Avif => "avif",
            Format::Jxl => "jxl",
            Format::Tiff => "tif",
            Format::Bmp => "bmp",
        }
    }

    pub fn of_ext(ext: &str) -> Option<Format> {
        Some(match ext.trim_start_matches('.').to_lowercase().as_str() {
            "jpg" | "jpeg" | "jpe" | "jfif" => Format::Jpeg,
            "png" => Format::Png,
            "webp" => Format::Webp,
            "avif" => Format::Avif,
            "jxl" => Format::Jxl,
            "tif" | "tiff" => Format::Tiff,
            "bmp" => Format::Bmp,
            _ => return None,
        })
    }

    fn see_through(self) -> bool {
        !matches!(self, Format::Jpeg | Format::Bmp)
    }

    fn most_side(self) -> u32 {
        match self {
            Format::Webp => 16_383,
            Format::Jpeg => 65_500,
            _ => 65_535,
        }
    }
}

/// A picture opened to be written again: upright, in its own colours.
pub struct Source {
    pub pixels: Pixels,
    pub meta: Metadata,
    pub format: &'static str,
    /// The file threw something away already: written again the same way, it does not become many times bigger.
    pub lossy: bool,
    pub gray: bool,
    pub torn: bool,
}

pub fn open(path: &Path, bytes: &[u8]) -> Result<Source> {
    let mut meta = imagia::metadata(bytes).unwrap_or_default();
    meta.exif = crate::details::exif_of(bytes, &meta).map(Exif::into_bytes);
    let own = meta.icc.as_deref().is_some_and(color::is_rgb);
    if !own {
        // grays and inks were converted on the way
        meta.icc = decode::wide(&meta).map(<[u8]>::to_vec);
    }
    let shot = decode::full(path, bytes, &Screen::own())?;
    if shot.hdr || shot.format == "svg" || shot.format == "raw" {
        meta.icc = None;
    }
    let lossy = match shot.format {
        "webp" => bytes.windows(4).take(256).any(|w| w == b"VP8 "),
        "png" | "bmp" | "tiff" | "gif" | "svg" => false,
        _ => true,
    };
    let mut pixels = shot.pixels.turned(shot.turn);
    if !own && meta.icc.is_none() && let Some(icc) = imagia::metadata(bytes).ok().and_then(|m| m.icc).filter(|i| i.get(16..20) == Some(b"GRAY")) {
        color::gray_to_srgb(&mut pixels.rgba, &icc);
    }
    let gray = is_gray(&pixels);
    Ok(Source { pixels, meta, format: shot.format, lossy, gray, torn: shot.torn })
}

fn is_gray(p: &Pixels) -> bool {
    use rayon::prelude::*;
    p.rgba.par_chunks(1 << 20).all(|c| c.as_chunks::<4>().0.iter().all(|q| q[0] == q[1] && q[1] == q[2]))
}

/// What a copy of this file is written as: its own format where it can be written, JPEG otherwise (PNG when see-through).
pub fn format_for_copy(path: &Path, opaque: bool) -> Format {
    match Format::of_ext(&kinds::ext(path)) {
        Some(Format::Avif | Format::Jxl) | None => if opaque { Format::Jpeg } else { Format::Png },
        Some(f) if !opaque && !f.see_through() => Format::Png,
        Some(f) => f,
    }
}

/// The extension of the copy: `.jpeg` stays `.jpeg`.
pub fn ext_for_copy(path: &Path, opaque: bool) -> String {
    let f = format_for_copy(path, opaque);
    let e = kinds::ext(path);
    if Format::of_ext(&e) == Some(f) { e.trim_start_matches('.').to_string() } else { f.ext().to_string() }
}

/// The finished file of an edit.
pub fn edited(s: &Source, a: &Adjust, format: Format) -> Result<Vec<u8>> {
    let p = adjust::apply(&s.pixels, a, 1.0, false);
    write(&p, s, format)
}

/// These pixels with everything else the source says.
pub fn write(p: &Pixels, s: &Source, format: Format) -> Result<Vec<u8>> {
    let p = if format.see_through() { std::borrow::Cow::Borrowed(p) } else { std::borrow::Cow::Owned(p.on([255; 3])) };
    let gray = s.gray && is_gray(&p);
    let file = match format {
        Format::Jpeg => jpeg(&p, 95, gray, true, s.meta.resolution)?,
        Format::Webp if s.lossy => webp(&p, Some(95), 4)?,
        Format::Webp => webp(&p, None, 4)?,
        f => encode(&p, f, 95, gray)?,
    };
    Ok(describe(file, &metadata(s, (p.w, p.h), false, None), format, gray, s.meta.resolution))
}

// ------------------------------------------------------------------------------------------------ export

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase", tag = "kind", content = "value")]
pub enum Size {
    Original,
    /// The longest side in pixels.
    Edge(u32),
    Percent(f64),
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Export {
    pub format: Format,
    pub size: Size,
    pub quality: u8,
    /// Bytes.
    pub limit: Option<u64>,
    pub strip_location: bool,
}

#[derive(Debug)]
pub struct Exported {
    pub file: Vec<u8>,
    pub w: u32,
    pub h: u32,
    pub quality: u8,
}

/// Below this a picture looks bad: it becomes smaller instead.
const LEAST_QUALITY: u8 = 30;
const LEAST_EDGE: u32 = 64;

impl Size {
    /// Never bigger than the picture is.
    pub fn of(self, w: u32, h: u32) -> (u32, u32) {
        let k = match self {
            Size::Original => 1.0,
            Size::Edge(e) => e.max(1) as f64 / w.max(h) as f64,
            Size::Percent(p) => p.clamp(1.0, 100.0) / 100.0,
        }
        .min(1.0);
        (((w as f64 * k).round() as u32).max(1), ((h as f64 * k).round() as u32).max(1))
    }
}

/// `a`: what is seen on the screen (its rotation above all) goes into the file. `stop` is asked between the attempts.
pub fn export(s: &Source, a: &Adjust, o: &Export, stop: &dyn Fn() -> bool) -> Result<Exported> {
    let shaped = if a.is_nothing() { std::borrow::Cow::Borrowed(&s.pixels) } else { std::borrow::Cow::Owned(adjust::apply(&s.pixels, a, 1.0, false)) };
    let (w, h) = o.size.of(shaped.w, shaped.h);
    if w.max(h) > o.format.most_side() {
        return Err(Error::TooBig);
    }
    let ground = |p: Pixels| if o.format.see_through() { p } else { p.on([255; 3]) };
    let at = |w: u32, h: u32| if (w, h) == (shaped.w, shaped.h) { Ok(ground(shaped.clone().into_owned())) } else { shaped.resized(w, h).map(ground) };
    let go = || if stop() { Err(Error::Stopped) } else { Ok(()) };
    let make = |p: &Pixels, q: u8| -> Result<Vec<u8>> {
        go()?;
        let gray = s.gray && is_gray(p);
        let file = encode(p, o.format, q, gray)?;
        Ok(describe(file, &metadata(s, (p.w, p.h), o.strip_location, o.limit), o.format, gray, None))
    };
    let quality = o.quality.clamp(1, 100);
    let mut p = at(w, h)?;
    let first = make(&p, quality)?;
    let Some(limit) = o.limit else { return Ok(Exported { file: first, w, h, quality }) };
    let fits = |f: &[u8]| f.len() as u64 <= limit;
    if fits(&first) {
        return Ok(Exported { file: first, w, h, quality });
    }
    let has_quality = !matches!(o.format, Format::Png | Format::Tiff | Format::Bmp);
    let mut last = first.len() as u64;
    loop {
        if has_quality && quality > LEAST_QUALITY {
            // the highest quality that fits
            let least = make(&p, LEAST_QUALITY)?;
            if fits(&least) {
                let (mut low, mut high, mut best) = (LEAST_QUALITY, quality, (least, LEAST_QUALITY));
                while high - low > 1 {
                    let q = (low + high) / 2;
                    let f = make(&p, q)?;
                    if fits(&f) { (low, best) = (q, (f, q)) } else { high = q }
                }
                return Ok(Exported { file: best.0, w: p.w, h: p.h, quality: best.1 });
            }
            last = least.len() as u64;
        }
        // smaller: a guess from how much is too much
        let k = ((limit as f64 / last as f64).sqrt() * 0.97).clamp(0.3, 0.92);
        let (nw, nh) = ((p.w as f64 * k).round() as u32, (p.h as f64 * k).round() as u32);
        if nw.max(nh) < LEAST_EDGE || nw == 0 || nh == 0 {
            return Err(Error::Unreachable);
        }
        p = at(nw, nh)?;
        if !has_quality || quality <= LEAST_QUALITY {
            let f = make(&p, quality)?;
            if fits(&f) {
                return Ok(Exported { file: f, w: nw, h: nh, quality });
            }
            last = f.len() as u64;
        }
    }
}

// ------------------------------------------------------------------------------------------------ encoders

fn guarded<T>(what: &str, f: impl FnOnce() -> Option<T>) -> Result<T> {
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(f)).ok().flatten().ok_or_else(|| Error::Encoder(what.into()))
}

fn encode(p: &Pixels, format: Format, q: u8, gray: bool) -> Result<Vec<u8>> {
    let foreign = |e: imagia::Error| Error::Encoder(e.to_string());
    match format {
        Format::Jpeg => jpeg(p, q, gray, false, None),
        Format::Webp => webp(p, Some(q), 4),
        Format::Avif => avif(p, q),
        Format::Png => png(p, gray),
        Format::Jxl => image(p, gray)?.encode(imagia::Encode::JxlLossy { quality: q }).map_err(foreign),
        Format::Tiff => image(p, gray)?.encode(imagia::Encode::Tiff).map_err(foreign),
        Format::Bmp => Ok(bmp(p)),
    }
}

/// A picture of our own (sRGB, no information about it): thumbnails, the clipboard, the desktop.
pub fn small(p: &Pixels, format: Format) -> Result<Vec<u8>> {
    encode(p, format, if p.count() > 600_000 { 95 } else { 86 }, false)
}

fn rgb(p: &Pixels) -> Vec<u8> {
    use rayon::prelude::*;
    let mut out = vec![0u8; p.count() * 3];
    let row = p.w as usize;
    out.par_chunks_mut(row * 3).zip(p.rgba.par_chunks(row * 4)).for_each(|(o, i)| o.as_chunks_mut::<3>().0.iter_mut().zip(i.as_chunks::<4>().0).for_each(|(o, i)| *o = [i[0], i[1], i[2]]));
    out
}

fn gray_of(p: &Pixels) -> Vec<u8> {
    p.rgba.as_chunks::<4>().0.iter().map(|q| q[0]).collect()
}

/// `same`: the picture will be looked at again and again and edited again: full colour, quickly written.
fn jpeg(p: &Pixels, q: u8, gray: bool, same: bool, dpi: Option<imagia::Resolution>) -> Result<Vec<u8>> {
    let px = if gray { gray_of(p) } else { rgb(p) };
    guarded("JPEG", || {
        let mut c = mozjpeg::Compress::new(if gray { mozjpeg::ColorSpace::JCS_GRAYSCALE } else { mozjpeg::ColorSpace::JCS_RGB });
        c.set_size(p.w as usize, p.h as usize);
        if same {
            c.set_fastest_defaults();
        } else {
            c.set_progressive_mode();
            c.set_optimize_scans(false);
        }
        c.set_optimize_coding(true);
        c.set_quality(q as f32);
        if !gray {
            c.set_chroma_sampling_pixel_sizes((1, 1), (1, 1));
        }
        if let Some((x, y)) = dpi.and_then(per_inch) {
            c.set_pixel_density(mozjpeg::PixelDensity { unit: mozjpeg::PixelDensityUnit::Inches, x: x.round() as u16, y: y.round() as u16 });
        }
        let mut c = c.start_compress(Vec::with_capacity(px.len() / 6)).ok()?;
        c.write_scanlines(&px).ok()?;
        c.finish().ok()
    })
}

/// `quality`: none = every pixel as it is.
fn webp(p: &Pixels, quality: Option<u8>, method: i32) -> Result<Vec<u8>> {
    use libwebp_sys::*;
    if p.w > 16_383 || p.h > 16_383 {
        return Err(Error::TooBig);
    }
    let px = if p.opaque { rgb(p).into() } else { p.straight() };
    // SAFETY: plain C structs, initialised by the library's own functions before use; the picture is imported from a buffer of
    // exactly w*h*channels bytes; both are freed on every way out.
    guarded("WebP", || unsafe {
        let mut c: WebPConfig = std::mem::zeroed();
        if WebPConfigInitInternal(&mut c, WebPPreset::WEBP_PRESET_DEFAULT, 75.0, WEBP_ENCODER_ABI_VERSION as i32) == 0 {
            return None;
        }
        match quality {
            Some(q) => (c.quality, c.alpha_quality, c.use_sharp_yuv) = (q as f32, 100, 1),
            None => (c.lossless, c.quality, c.exact) = (1, 60.0, 0),
        }
        (c.method, c.thread_level) = (method, 1);
        if WebPValidateConfig(&c) == 0 {
            return None;
        }
        let mut pic: WebPPicture = std::mem::zeroed();
        if !WebPPictureInit(&mut pic) {
            return None;
        }
        (pic.width, pic.height, pic.use_argb) = (p.w as i32, p.h as i32, 1);
        let imported = if p.opaque { WebPPictureImportRGB(&mut pic, px.as_ptr(), (p.w * 3) as i32) } else { WebPPictureImportRGBA(&mut pic, px.as_ptr(), (p.w * 4) as i32) };
        let mut w: WebPMemoryWriter = std::mem::zeroed();
        WebPMemoryWriterInit(&mut w);
        pic.writer = Some(WebPMemoryWrite);
        pic.custom_ptr = (&raw mut w).cast();
        let out = (imported != 0 && WebPEncode(&c, &mut pic) != 0).then(|| std::slice::from_raw_parts(w.mem, w.size).to_vec());
        WebPPictureFree(&mut pic);
        WebPMemoryWriterClear(&mut w);
        out
    })
}

fn avif(p: &Pixels, q: u8) -> Result<Vec<u8>> {
    let (w, h) = (p.w as usize, p.h as usize);
    let e = ravif::Encoder::new().with_quality(q as f32).with_alpha_quality((q as f32 + 10.0).min(100.0)).with_speed(7).with_num_threads(None);
    let done = if p.opaque {
        let px: Vec<rgb::RGB8> = p.rgba.as_chunks::<4>().0.iter().map(|c| rgb::RGB8::new(c[0], c[1], c[2])).collect();
        e.encode_rgb(imgref::Img::new(&px, w, h))
    } else {
        let px: Vec<rgb::RGBA8> = p.straight().as_chunks::<4>().0.iter().map(|c| rgb::RGBA8::new(c[0], c[1], c[2], c[3])).collect();
        e.encode_rgba(imgref::Img::new(&px, w, h))
    };
    done.map(|d| d.avif_file).map_err(|e| Error::Encoder(e.to_string()))
}

fn png(p: &Pixels, gray: bool) -> Result<Vec<u8>> {
    use oxipng::{BitDepth, ColorType, RawImage};
    let (color, px) = match (p.opaque, gray) {
        (true, true) => (ColorType::Grayscale { transparent_shade: None }, gray_of(p)),
        (true, false) => (ColorType::RGB { transparent_color: None }, rgb(p)),
        _ => (ColorType::RGBA, p.straight().into_owned()),
    };
    // a photo as PNG: trying many filters costs seconds and gives nothing
    let mut o = oxipng::Options::from_preset(if p.count() > 3_000_000 { 0 } else { 1 });
    o.optimize_alpha = true;
    RawImage::new(p.w, p.h, color, BitDepth::Eight, px).and_then(|r| r.create_optimized_png(&o)).map_err(|e| Error::Encoder(e.to_string()))
}

fn image(p: &Pixels, gray: bool) -> Result<imagia::Image> {
    let (color, px) = match (p.opaque, gray) {
        (true, true) => (imagia::ColorType::Gray, gray_of(p)),
        (true, false) => (imagia::ColorType::Rgb, rgb(p)),
        _ => (imagia::ColorType::Rgba, p.straight().into_owned()),
    };
    imagia::Image::from_u8(p.w, p.h, color, px).map_err(|e| Error::Encoder(e.to_string()))
}

fn bmp(p: &Pixels) -> Vec<u8> {
    let row = (p.w as usize * 3).next_multiple_of(4);
    let size = row * p.h as usize;
    let mut f = Vec::with_capacity(54 + size);
    f.extend(b"BM");
    f.extend(((54 + size) as u32).to_le_bytes());
    f.extend([0, 0, 0, 0, 54, 0, 0, 0, 40, 0, 0, 0]);
    f.extend(p.w.to_le_bytes());
    f.extend(p.h.to_le_bytes());
    f.extend([1, 0, 24, 0, 0, 0, 0, 0]);
    f.extend((size as u32).to_le_bytes());
    f.extend(2835u32.to_le_bytes());
    f.extend(2835u32.to_le_bytes());
    f.extend([0; 8]);
    for r in p.rgba.chunks_exact(p.row()).rev() {
        r.as_chunks::<4>().0.iter().for_each(|q| f.extend([q[2], q[1], q[0]]));
        f.resize(f.len() + row - p.w as usize * 3, 0);
    }
    f
}

// ------------------------------------------------------------------------------------------------ metadata

/// JPEG keeps EXIF and XMP in one segment of at most 64 KB each.
const MOST_BLOCK: usize = 65_000;

fn per_inch(r: imagia::Resolution) -> Option<(f64, f64)> {
    let (x, y) = r.dpi()?;
    ((1.0..=60_000.0).contains(&x) && (1.0..=60_000.0).contains(&y)).then_some((x as f64, y as f64))
}

/// Phones write there where the brightness map or the short film behind the photo begins. The copy has neither, and a viewer
/// that believes the note shows a broken picture.
pub(crate) fn speaks_of_more(xmp: &[u8]) -> bool {
    [&b"hdrgm:"[..], b"GContainer", b"Container:Directory", b"MicroVideo", b"MotionPhoto"].iter().any(|s| memchr::memmem::find(xmp, s).is_some())
}

fn metadata(s: &Source, size: (u32, u32), no_place: bool, limit: Option<u64>) -> Metadata {
    let mut out = Metadata { icc: s.meta.icc.clone(), ..Metadata::default() };
    // with a limit a small part of it only
    let most = limit.map_or(MOST_BLOCK, |l| (l / 10) as usize).min(MOST_BLOCK);
    if let Some(raw) = &s.meta.exif {
        out.exif = Exif::parse(raw).ok().and_then(|mut e| {
            if e.get(Tag::ORIENTATION).is_some() {
                e.set(Tag::ORIENTATION, 1u16).ok()?;
            }
            for (tag, v) in [("PixelXDimension", size.0), ("PixelYDimension", size.1)] {
                if let Some(t) = Tag::by_name(tag).filter(|t| e.get(*t).is_some()) {
                    e.set(t, v).ok()?;
                }
            }
            // it shows the picture as it was
            e.remove_thumbnail();
            if no_place {
                e.remove_ifd(Ifd::Gps).ok()?;
                // the camera maker's notes may name the place too
                for id in ["MakerNote", "ImageResources", "ImageSourceData", "IPTC", "DNGPrivateData", "OriginalRawFileData"] {
                    if let Some(t) = Tag::by_name(id) {
                        let _ = e.remove(t);
                    }
                }
                e.compact().ok()?;
                if e.entries().iter().any(|x| x.tag.ifd == Ifd::Gps) {
                    return None;
                }
            }
            if e.as_bytes().len() > most {
                e.compact().ok()?;
            }
            if e.as_bytes().len() > most && let Some(t) = Tag::by_name("MakerNote") {
                let _ = e.remove(t);
                e.compact().ok()?;
            }
            Some(e.into_bytes())
        });
        out.exif = out.exif.filter(|b| b.len() <= most);
    }
    if !no_place && limit.is_none() {
        out.xmp = s.meta.xmp.clone().filter(|x| x.len() <= MOST_BLOCK && !speaks_of_more(x)).and_then(upright_xmp);
        out.iptc = s.meta.iptc.clone().filter(|x| x.len() <= MOST_BLOCK);
        out.comments = s.meta.comments.clone();
    }
    out
}

/// The orientation may stand there a second time.
fn upright_xmp(x: Vec<u8>) -> Option<Vec<u8>> {
    let has = memchr::memmem::find(&x, b"tiff:Orientation").is_some();
    if !has {
        return Some(x);
    }
    let text = String::from_utf8(x).ok()?;
    let mut out = String::with_capacity(text.len());
    let mut rest = text.as_str();
    while let Some(i) = rest.find("tiff:Orientation") {
        let (before, after) = rest.split_at(i + "tiff:Orientation".len());
        out.push_str(before);
        if out.ends_with("</tiff:Orientation") {
            rest = after;
            continue;
        }
        // the first digit after the name, as an attribute or as an element
        let j = after.find(|c: char| c.is_ascii_digit())?;
        out.push_str(&after[..j]);
        out.push('1');
        rest = &after[j + 1..];
    }
    out.push_str(rest);
    Some(out.into_bytes())
}

fn describe(file: Vec<u8>, m: &Metadata, format: Format, gray: bool, dpi: Option<imagia::Resolution>) -> Vec<u8> {
    let mut m = m.clone();
    if format == Format::Bmp {
        return file;
    }
    if gray && matches!(format, Format::Jpeg | Format::Png | Format::Tiff) {
        // a gray picture must not carry a profile for red, green and blue
        m.icc = None;
    }
    let comments = std::mem::take(&mut m.comments);
    let mut out = if m.exif.is_none() && m.icc.is_none() && m.xmp.is_none() && m.iptc.is_none() { file } else { imagia::embed_metadata(&file, &m).unwrap_or(file) };
    if format == Format::Jpeg {
        for c in comments.iter().filter(|c| !c.is_empty() && c.len() < MOST_BLOCK).rev() {
            let mut seg = vec![0xFF, 0xFE];
            seg.extend(((c.len() + 2) as u16).to_be_bytes());
            seg.extend(c.as_bytes());
            let at = after_app0(&out);
            out.splice(at..at, seg);
        }
    }
    if format == Format::Png && let Some((x, y)) = dpi.and_then(per_inch) && out.len() > 33 && memchr::memmem::find(&out[..out.len().min(4096)], b"pHYs").is_none() {
        let mut c = b"pHYs".to_vec();
        c.extend(((x / 0.0254).round() as u32).to_be_bytes());
        c.extend(((y / 0.0254).round() as u32).to_be_bytes());
        c.push(1);
        let mut crc = flate2::Crc::new();
        crc.update(&c);
        let chunk: Vec<u8> = 9u32.to_be_bytes().into_iter().chain(c).chain(crc.sum().to_be_bytes()).collect();
        // right behind the header
        out.splice(33..33, chunk);
    }
    out
}

fn after_app0(b: &[u8]) -> usize {
    match b.get(2..6) {
        Some([0xFF, 0xE0, a, c]) => 4 + u16::from_be_bytes([*a, *c]) as usize,
        _ => 2,
    }
}

// ------------------------------------------------------------------------------------------------ the original

/// Turned by quarters without touching a single pixel: only the note how to hold the picture changes. None: this file has no
/// place for it.
pub fn turned_only(bytes: &[u8], quarters: u8) -> Option<Vec<u8>> {
    if !bytes.starts_with(&[0xFF, 0xD8]) {
        return None;
    }
    let m = imagia::metadata(bytes).ok()?;
    let now = crate::Turn::from_exif(m.orientation.map_or(1, |o| o as u16));
    let next = now.then(quarters as i32).to_exif();
    let out = match &m.exif {
        Some(_) => imagia::edit_exif(bytes, |e| {
            e.set(Tag::ORIENTATION, next)?;
            e.remove_thumbnail();
            Ok(())
        })
        .ok()?
        .into_owned(),
        None => {
            let mut e = Exif::empty();
            e.set(Tag::ORIENTATION, next).ok()?;
            imagia::edit_exif(bytes, |x| {
                *x = e;
                Ok(())
            })
            .ok()?
            .into_owned()
        }
    };
    // read again: the note must say what was meant
    (imagia::metadata(&out).ok()?.orientation.map_or(1, |o| o as u16) == next).then_some(out)
}

/// Why the original may not be written over.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Keep {
    /// Lumina does not write this format.
    Format,
    /// More than one picture in the file.
    Frames,
    /// Something hangs on it that would be lost: a film, a brightness map, a signature.
    More,
    /// Finer steps than 8 bits.
    Deep,
    /// Colours for print.
    Inks,
    Broken,
}

/// Only when the file loses nothing but the edit itself.
pub fn may_overwrite(path: &Path, bytes: &[u8]) -> std::result::Result<Format, Keep> {
    let named = Format::of_ext(&kinds::ext(path)).filter(|f| !matches!(f, Format::Avif | Format::Jxl)).ok_or(Keep::Format)?;
    if kinds::of(path) != Some(Kind::Photo) {
        return Err(Keep::Format);
    }
    let real = match imagia::Format::detect(bytes) {
        Some(imagia::Format::Jpeg) => Format::Jpeg,
        Some(imagia::Format::Png) => Format::Png,
        Some(imagia::Format::Webp) => Format::Webp,
        Some(imagia::Format::Tiff) => Format::Tiff,
        Some(imagia::Format::Bmp) => Format::Bmp,
        Some(_) => return Err(Keep::Format),
        None => return Err(Keep::Broken),
    };
    if real != named {
        return Err(Keep::Format);
    }
    if crate::movie::pages(bytes) > 1 {
        return Err(Keep::Frames);
    }
    let m = imagia::metadata(bytes).map_err(|_| Keep::Broken)?;
    if m.icc.as_deref().is_some_and(|p| p.get(16..20) == Some(b"CMYK")) {
        return Err(Keep::Inks);
    }
    if m.xmp.as_deref().is_some_and(|x| speaks_of_more(x) || x.len() > MOST_BLOCK) || m.exif.as_deref().is_some_and(|e| e.len() > MOST_BLOCK || Exif::parse(e).is_err()) {
        return Err(Keep::More);
    }
    match real {
        Format::Jpeg => jpeg_plain(bytes)?,
        Format::Png => png_plain(bytes)?,
        Format::Webp => webp_plain(bytes)?,
        Format::Bmp if bytes.get(28..30).is_some_and(|b| b == [32, 0]) => return Err(Keep::More),
        _ => {}
    }
    let info = imagia::Decode::new(bytes).limits(decode::LIMITS).run().map_err(|_| Keep::Broken)?;
    if info.max_value() > 255 {
        return Err(Keep::Deep);
    }
    Ok(real)
}

fn jpeg_plain(b: &[u8]) -> std::result::Result<(), Keep> {
    let mut i = 2;
    let (mut exif, mut xmp) = (0, 0);
    loop {
        let (Some(0xFF), Some(&m)) = (b.get(i), b.get(i + 1)) else { return Err(Keep::Broken) };
        if m == 0xFF {
            i += 1;
            continue;
        }
        if m == 0xDA {
            break;
        }
        let len = b.get(i + 2..i + 4).map(|l| u16::from_be_bytes([l[0], l[1]]) as usize).ok_or(Keep::Broken)?;
        let body = b.get(i + 4..i + 2 + len).ok_or(Keep::Broken)?;
        match m {
            0xE1 if body.starts_with(b"Exif\0") => exif += 1,
            0xE1 if body.starts_with(b"http://ns.adobe.com/xap/1.0/\0") => xmp += 1,
            0xE0 if body.starts_with(b"JFIF\0") || body.starts_with(b"JFXX\0") => {}
            0xE2 if body.starts_with(b"ICC_PROFILE\0") => {}
            0xED | 0xEE => {}
            0xE0..=0xEF => return Err(Keep::More),
            // the number of colours: four are inks
            0xC0..=0xCF if !matches!(m, 0xC4 | 0xC8 | 0xCC) && body.get(5) == Some(&4) => return Err(Keep::Inks),
            _ => {}
        }
        i += 2 + len;
    }
    if exif > 1 || xmp > 1 {
        return Err(Keep::More);
    }
    let end = memchr::memmem::rfind(&b[i..], &[0xFF, 0xD9]).ok_or(Keep::Broken)? + i + 2;
    let first = memchr::memmem::find(&b[i..], &[0xFF, 0xD9]).ok_or(Keep::Broken)? + i + 2;
    // a few zeros at the end are no attachment
    if end != first || b[end..].iter().any(|v| *v != 0) { Err(Keep::More) } else { Ok(()) }
}

fn png_plain(b: &[u8]) -> std::result::Result<(), Keep> {
    const KNOWN: [&[u8; 4]; 19] = [b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT", b"bKGD", b"hIST", b"pHYs", b"tIME", b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"cICP"];
    let mut i = 8;
    loop {
        let head = b.get(i..i + 8).ok_or(Keep::Broken)?;
        let len = u32::from_be_bytes([head[0], head[1], head[2], head[3]]) as usize;
        let kind = &head[4..8];
        if !KNOWN.iter().any(|k| *k == kind) {
            return Err(Keep::More);
        }
        i = i.checked_add(len + 12).filter(|i| *i <= b.len()).ok_or(Keep::Broken)?;
        if kind == b"IEND" {
            return if i == b.len() { Ok(()) } else { Err(Keep::More) };
        }
    }
}

fn webp_plain(b: &[u8]) -> std::result::Result<(), Keep> {
    let mut i = 12;
    while i + 8 <= b.len() {
        let len = u32::from_le_bytes([b[i + 4], b[i + 5], b[i + 6], b[i + 7]]) as usize;
        if ![b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ICCP", b"EXIF", b"XMP "].iter().any(|k| **k == b[i..i + 4]) {
            return Err(Keep::More);
        }
        i += 8 + len.next_multiple_of(2);
    }
    if i >= b.len() { Ok(()) } else { Err(Keep::More) }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn photo(w: u32, h: u32) -> Pixels {
        let rgba = (0..h).flat_map(|y| (0..w).flat_map(move |x| { let n = ((x * 7919 + y * 104_729) % 23) as u8; [(x * 200 / w) as u8 + n, (y * 200 / h) as u8 + n, 90 + n, 255] })).collect();
        Pixels::new(w, h, rgba, true).unwrap()
    }

    fn exif(orientation: u16) -> Vec<u8> {
        let mut e = Exif::empty();
        e.set(Tag::ORIENTATION, orientation).unwrap();
        e.set(Tag::by_name("Make").unwrap(), "Lumina").unwrap();
        e.set(Tag::by_name("PixelXDimension").unwrap(), 1u32).unwrap();
        e.set(Tag::by_name("GPSLatitudeRef").unwrap(), "N").unwrap();
        e.into_bytes()
    }

    fn file(format: Format, meta: Metadata) -> Vec<u8> {
        let f = encode(&photo(320, 200), format, 90, false).unwrap();
        imagia::embed_metadata(&f, &meta).unwrap()
    }

    fn src(format: Format, meta: Metadata) -> Source {
        open(Path::new(&format!("a.{}", format.ext())), &file(format, meta)).unwrap()
    }

    #[test]
    fn a_copy_keeps_what_the_file_says_and_stands_upright() {
        for f in [Format::Jpeg, Format::Png, Format::Webp, Format::Tiff] {
            let s = src(f, Metadata { exif: Some(exif(6)), icc: Some(color::p3().to_vec()), ..Default::default() });
            assert_eq!((s.pixels.w, s.pixels.h), (200, 320), "{f:?}");
            let out = edited(&s, &Adjust { exposure: 20.0, ..Default::default() }, f).unwrap();
            let m = imagia::metadata(&out).unwrap();
            let e = crate::details::exif_of(&out, &m).unwrap();
            assert_eq!(e.make().as_deref(), Some("Lumina"), "{f:?}");
            assert_eq!(m.orientation.map_or(1, |o| o as u16), 1, "{f:?}");
            assert_eq!(e.get(Tag::by_name("PixelXDimension").unwrap()).and_then(|v| v.as_u32()), Some(200), "{f:?}");
            assert_eq!(m.icc.as_deref(), Some(color::p3()), "{f:?}");
            let again = decode::full(Path::new("a.x"), &out, &Screen::own()).unwrap();
            assert_eq!(again.full, (200, 320), "{f:?}");
        }
    }

    #[test]
    fn a_picture_without_changes_keeps_its_pixels() {
        for f in [Format::Png, Format::Webp, Format::Tiff, Format::Bmp] {
            let p = photo(33, 21);
            let s = Source { pixels: p.clone(), meta: Metadata::default(), format: "png", lossy: false, gray: false, torn: false };
            let out = write(&p, &s, f).unwrap();
            assert_eq!(decode::full(Path::new("a.x"), &out, &Screen::default()).unwrap().pixels.rgba, p.rgba, "{f:?}");
        }
        let p = Pixels::from_straight(3, 1, vec![255, 0, 0, 128, 0, 255, 0, 255, 9, 9, 9, 0]).unwrap();
        let s = Source { pixels: p.clone(), meta: Metadata::default(), format: "png", lossy: false, gray: false, torn: false };
        for f in [Format::Png, Format::Webp] {
            let again = decode::full(Path::new("a.x"), &write(&p, &s, f).unwrap(), &Screen::default()).unwrap().pixels;
            assert_eq!((again.rgba[..8].to_vec(), again.rgba[11]), (p.rgba[..8].to_vec(), 0), "{f:?}");
        }
        assert!(decode::full(Path::new("a.x"), &write(&p, &s, Format::Jpeg).unwrap(), &Screen::default()).unwrap().pixels.rgba[8..11].iter().all(|v| *v > 250), "see-through becomes white");
    }

    #[test]
    fn names_and_formats_of_copies() {
        let f = |n: &str, o| ext_for_copy(Path::new(n), o);
        assert_eq!((f("a.JPEG", true), f("a.heic", true), f("a.heic", false), f("a.bmp", false), f("a.webp", false)), ("jpeg".into(), "jpg".into(), "png".into(), "png".into(), "webp".into()));
    }

    #[test]
    fn a_gray_photo_stays_gray_until_it_gets_a_colour() {
        let p = Pixels::new(64, 64, (0..4096u32).flat_map(|i| [(i / 16) as u8; 3].into_iter().chain([255])).collect(), true).unwrap();
        let f = jpeg(&p, 90, true, true, None).unwrap();
        let s = open(Path::new("a.jpg"), &f).unwrap();
        assert!(s.gray);
        let colours = |b: &[u8]| mozjpeg::Decompress::new_mem(b).unwrap().components().len();
        assert_eq!(colours(&edited(&s, &Adjust { contrast: 20.0, ..Default::default() }, Format::Jpeg).unwrap()), 1);
        assert_eq!(colours(&edited(&s, &Adjust { temperature: 50.0, ..Default::default() }, Format::Jpeg).unwrap()), 3);
    }

    #[test]
    fn turning_a_jpeg_touches_no_pixel() {
        for meta in [Metadata { exif: Some(exif(6)), ..Default::default() }, Metadata::default()] {
            let before = file(Format::Jpeg, meta.clone());
            let after = turned_only(&before, 1).unwrap();
            let o = imagia::metadata(&after).unwrap().orientation.unwrap() as u16;
            assert_eq!(o, if meta.exif.is_some() { 3 } else { 6 });
            let scan = |b: &[u8]| b[memchr::memmem::find(b, &[0xFF, 0xDA]).unwrap()..].to_vec();
            assert_eq!(scan(&before), scan(&after));
        }
        assert!(turned_only(b"\x89PNG", 1).is_none());
    }

    #[test]
    fn exports_fit_the_limit_and_never_grow() {
        let s = src(Format::Jpeg, Metadata { exif: Some(exif(1)), ..Default::default() });
        let o = Export { format: Format::Jpeg, size: Size::Edge(4000), quality: 85, limit: None, strip_location: false };
        let r = export(&s, &Adjust::default(), &o, &|| false).unwrap();
        assert_eq!((r.w, r.h, r.quality), (320, 200, 85));
        assert!(imagia::metadata(&r.file).unwrap().parsed_exif().unwrap().unwrap().entries().iter().any(|e| e.tag.ifd == Ifd::Gps));
        let r = export(&s, &Adjust { rotation: 1, ..Default::default() }, &Export { size: Size::Percent(50.0), strip_location: true, ..o }, &|| false).unwrap();
        assert_eq!((r.w, r.h), (100, 160), "turned as it is seen");
        assert!(!imagia::metadata(&r.file).unwrap().parsed_exif().unwrap().unwrap().entries().iter().any(|e| e.tag.ifd == Ifd::Gps));
        for format in [Format::Jpeg, Format::Webp, Format::Png] {
            let full = export(&s, &Adjust::default(), &Export { format, ..o }, &|| false).unwrap().file.len() as u64;
            for part in [2, 12] {
                let r = export(&s, &Adjust::default(), &Export { format, limit: Some(full / part), ..o }, &|| false).unwrap();
                assert!(r.file.len() as u64 <= full / part, "{format:?}");
                assert!(r.w == 320 || format == Format::Png || r.quality <= 85);
            }
        }
        assert!(matches!(export(&s, &Adjust::default(), &Export { limit: Some(200), ..o }, &|| false), Err(Error::Unreachable)));
        assert!(matches!(export(&s, &Adjust::default(), &o, &|| true), Err(Error::Stopped)));
    }

    #[test]
    fn modern_formats_open_again() {
        let s = src(Format::Png, Metadata { icc: Some(color::p3().to_vec()), ..Default::default() });
        for format in [Format::Avif, Format::Jxl] {
            let o = Export { format, size: Size::Original, quality: 90, limit: None, strip_location: false };
            let r = export(&s, &Adjust::default(), &o, &|| false).unwrap();
            let again = decode::full(Path::new("a.x"), &r.file, &Screen::own()).unwrap();
            let off = again.pixels.rgba.iter().zip(&s.pixels.rgba).map(|(a, b)| a.abs_diff(*b) as u64).sum::<u64>() / again.pixels.rgba.len() as u64;
            assert!(again.full == (320, 200) && off < 12, "{format:?} {off}");
        }
    }

    #[test]
    fn the_original_is_only_written_over_when_nothing_gets_lost() {
        let ask = |n: &str, b: &[u8]| may_overwrite(Path::new(n), b);
        let j = file(Format::Jpeg, Metadata { exif: Some(exif(1)), ..Default::default() });
        assert_eq!(ask("a.jpg", &j), Ok(Format::Jpeg));
        assert_eq!(ask("a.png", &j), Err(Keep::Format));
        assert_eq!(ask("a.heic", &j), Err(Keep::Format));
        let film: Vec<u8> = j.iter().copied().chain(*b"\0\0\0\x18ftypmp42").collect();
        assert_eq!(ask("a.jpg", &film), Err(Keep::More));
        let x = file(Format::Jpeg, Metadata { xmp: Some(br#"<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" hdrgm:Version="1.0"/></rdf:RDF></x:xmpmeta>"#.to_vec()), ..Default::default() });
        assert_eq!(ask("a.jpg", &x), Err(Keep::More));
        let deep = imagia::Image::from_u16(2, 2, 16, imagia::ColorType::Rgb, vec![999; 12]).unwrap().to_png().unwrap();
        assert_eq!(ask("a.png", &deep), Err(Keep::Deep));
        assert_eq!(ask("a.png", &file(Format::Png, Metadata::default())), Ok(Format::Png));
        assert_eq!(ask("a.webp", &file(Format::Webp, Metadata::default())), Ok(Format::Webp));
        assert_eq!(ask("a.tif", &file(Format::Tiff, Metadata::default())), Ok(Format::Tiff));
        assert_eq!(ask("a.jpg", &j[..j.len() - 40]), Err(Keep::Broken));
    }

    #[test]
    fn the_orientation_in_words_is_corrected_too() {
        let a = upright_xmp(b"<a tiff:Orientation=\"6\" b='6'/>".to_vec()).unwrap();
        assert_eq!(a, b"<a tiff:Orientation=\"1\" b='6'/>");
        assert_eq!(upright_xmp(b"<tiff:Orientation>8</tiff:Orientation>x".to_vec()).unwrap(), b"<tiff:Orientation>1</tiff:Orientation>x");
    }
}
