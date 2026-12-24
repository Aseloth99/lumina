//! Drawings without pixels (.svg, .svgz): a base picture for the window, and any part of it as sharp as the screen can show.
use std::{
    io::Read,
    path::{Path, PathBuf},
    sync::{Arc, LazyLock},
};

use resvg::{tiny_skia, usvg};

use crate::{Error, Pixels, Result};

const MOST_FILE: usize = 64 << 20;
const MOST_TEXT: u64 = 192 << 20;
/// The long edge of the base picture: also a 24-pixel icon fills the window sharply.
const BASE: f32 = 3200.0;
const BASE_PIXELS: f32 = 12e6;
/// The ground of dark drawings, which nobody could see on the dark stage.
pub const LIGHT: [u8; 3] = [246, 247, 249];

pub struct Drawing {
    tree: usvg::Tree,
    /// It is drawn on a light ground.
    pub light: bool,
}

/// UTF-8 whatever it was; a drawing from an old Turkish program keeps its letters.
fn text(raw: &[u8]) -> Result<String> {
    let packed;
    let raw = if raw.starts_with(&[0x1F, 0x8B]) {
        let mut v = vec![];
        flate2::read::MultiGzDecoder::new(raw).take(MOST_TEXT + 1).read_to_end(&mut v).map_err(|e| Error::Broken(e.to_string()))?;
        if v.len() as u64 > MOST_TEXT {
            return Err(Error::TooBig);
        }
        packed = v;
        &packed[..]
    } else {
        raw
    };
    let wide = |b: &[u8], little: bool| -> String {
        let u: Vec<u16> = b.as_chunks::<2>().0.iter().map(|c| if little { u16::from_le_bytes(*c) } else { u16::from_be_bytes(*c) }).collect();
        String::from_utf16_lossy(&u)
    };
    if let Some(b) = raw.strip_prefix(&[0xFF, 0xFE]) {
        return Ok(wide(b, true));
    }
    if let Some(b) = raw.strip_prefix(&[0xFE, 0xFF]) {
        return Ok(wide(b, false));
    }
    let raw = raw.strip_prefix(&[0xEF, 0xBB, 0xBF]).unwrap_or(raw);
    if let Ok(s) = std::str::from_utf8(raw) {
        return Ok(s.to_string());
    }
    let head = String::from_utf8_lossy(&raw[..raw.len().min(200)]).to_ascii_lowercase();
    let turkish = head.contains("1254") || head.contains("8859-9");
    Ok(raw
        .iter()
        .map(|b| match (turkish, b) {
            (true, 0xD0) => 'Ğ',
            (true, 0xDD) => 'İ',
            (true, 0xDE) => 'Ş',
            (true, 0xF0) => 'ğ',
            (true, 0xFD) => 'ı',
            (true, 0xFE) => 'ş',
            _ => *b as char,
        })
        .collect())
}

/// Looked for only when a drawing has words in it.
pub(crate) static FONTS: LazyLock<usvg::FontdbResolver> = LazyLock::new(|| {
    usvg::FontdbResolver::new(|| {
        let mut db = usvg::fontdb::Database::new();
        db.load_system_fonts();
        db.set_sans_serif_family("Segoe UI");
        db
    })
});

/// A picture beside the drawing or below its folder. Nothing else: a drawing from the internet must not make Windows sign in to
/// a stranger's server or show other files.
fn neighbour(folder: &Path, href: &str) -> Option<PathBuf> {
    let href = href.strip_prefix("./").unwrap_or(href);
    let p = Path::new(href);
    if href.contains(':') || href.starts_with(['/', '\\']) || p.components().any(|c| !matches!(c, std::path::Component::Normal(_))) {
        return None;
    }
    Some(folder.join(p)).filter(|p| p.is_file())
}

fn parse(text: &str, folder: Option<&Path>) -> std::result::Result<usvg::Tree, usvg::Error> {
    let resolve_string = Box::new(move |href: &str, _: &usvg::Options, _: &usvg::Resolvers| {
        let file = neighbour(folder?, href)?;
        let data = Arc::new(std::fs::read(&file).ok().filter(|d| d.len() < MOST_FILE)?);
        Some(match imagia::Format::detect(&data)? {
            imagia::Format::Jpeg => usvg::ImageKind::JPEG(data),
            imagia::Format::Png => usvg::ImageKind::PNG(data),
            imagia::Format::Gif => usvg::ImageKind::GIF(data),
            imagia::Format::Webp => usvg::ImageKind::WEBP(data),
            _ => return None,
        })
    });
    let resolvers = usvg::Resolvers {
        image_href: usvg::ImageHrefResolver { resolve_data: usvg::ImageHrefResolver::default_data_resolver(), resolve_string },
        font: &*FONTS,
    };
    usvg::Tree::from_str(text, &usvg::Options { dpi: 96.0, font_family: "Segoe UI".into(), ..Default::default() }, &resolvers)
}

impl Drawing {
    pub fn open(raw: &[u8], folder: Option<&Path>) -> Result<(Drawing, Pixels)> {
        if raw.len() > MOST_FILE {
            return Err(Error::TooBig);
        }
        let text = text(raw)?;
        let folder = folder.map(Path::to_path_buf);
        // a drawing can be nested deeper than a thread's usual stack
        std::thread::Builder::new()
            .stack_size(32 << 20)
            .spawn(move || {
                let tree = parse(&text, folder.as_deref()).map_err(|e| Error::Broken(e.to_string()))?;
                let mut d = Drawing { tree, light: false };
                let base = d.base()?;
                d.light = !base.opaque && dark(&base);
                let base = if d.light { base.on(LIGHT) } else { base };
                Ok((d, base))
            })
            .map_err(|e| Error::Failed(e.to_string()))?
            .join()
            .map_err(|_| Error::Broken("the drawing cannot be drawn".into()))?
    }

    /// The size the drawing itself names, at 96 dpi.
    pub fn size(&self) -> (f32, f32) {
        (self.tree.size().width(), self.tree.size().height())
    }

    fn base(&self) -> Result<Pixels> {
        let (w, h) = self.size();
        let k = (BASE / w.max(h)).min((BASE_PIXELS / (w * h)).sqrt());
        let side = |v: f32| ((v * k).round() as u32).max(1);
        self.draw((0.0, 0.0, 1.0, 1.0), side(w), side(h))
    }

    /// A part of the drawing (x, y, width, height as shares of the whole) in w x h pixels.
    pub fn part(&self, part: (f64, f64, f64, f64), w: u32, h: u32) -> Result<Pixels> {
        let p = self.draw((part.0 as f32, part.1 as f32, part.2 as f32, part.3 as f32), w, h)?;
        Ok(if self.light { p.on(LIGHT) } else { p })
    }

    fn draw(&self, (x, y, pw, ph): (f32, f32, f32, f32), w: u32, h: u32) -> Result<Pixels> {
        let mut map = tiny_skia::Pixmap::new(w, h).ok_or(Error::TooBig)?;
        let (tw, th) = self.size();
        let (kx, ky) = (w as f32 / (pw * tw), h as f32 / (ph * th));
        let t = tiny_skia::Transform::from_row(kx, 0.0, 0.0, ky, -x * tw * kx, -y * th * ky);
        resvg::render(&self.tree, t, &mut map.as_mut());
        let rgba = map.take();
        let opaque = rgba.as_chunks::<4>().0.iter().all(|p| p[3] == 255);
        Pixels::new(w, h, rgba, opaque)
    }
}

/// The visible part is mostly dark.
fn dark(p: &Pixels) -> bool {
    let (w, h) = p.fitting(128, 128);
    let Ok(s) = p.averaged(w, h) else { return false };
    let (mut luma, mut alpha) = (0f64, 0f64);
    for q in s.rgba.as_chunks::<4>().0 {
        // the colours are multiplied by their transparency already
        luma += 0.2126 * q[0] as f64 + 0.7152 * q[1] as f64 + 0.0722 * q[2] as f64;
        alpha += q[3] as f64;
    }
    alpha > 127.0 && luma / alpha < 0.6
}

#[cfg(test)]
mod tests {
    use super::*;

    fn svg(body: &str) -> Vec<u8> {
        format!(r#"<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="20mm" height="10mm" viewBox="0 0 200 100">{body}</svg>"#).into_bytes()
    }

    #[test]
    fn a_small_drawing_becomes_a_big_picture() {
        let (d, p) = Drawing::open(&svg(r##"<rect width="200" height="100" fill="#ff0000"/>"##), None).unwrap();
        assert_eq!((p.w, p.h, p.opaque, d.light), (3200, 1600, true, false));
        assert_eq!(p.rgba[..4], [255, 0, 0, 255]);
        assert!((d.size().0 - 75.59).abs() < 0.1, "20 mm at 96 dpi: {:?}", d.size());
    }

    #[test]
    fn dark_lines_get_a_light_ground_and_white_icons_stay() {
        let (d, p) = Drawing::open(&svg(r##"<circle cx="100" cy="50" r="30" fill="#111"/>"##), None).unwrap();
        assert!(d.light && p.opaque);
        assert_eq!(p.rgba[..3], LIGHT);
        let (d, p) = Drawing::open(&svg(r##"<circle cx="100" cy="50" r="30" fill="#fff"/>"##), None).unwrap();
        assert!(!d.light && !p.opaque);
        assert_eq!(p.rgba[..4], [0, 0, 0, 0]);
    }

    #[test]
    fn a_part_is_drawn_sharp_and_in_its_place() {
        let (d, _) = Drawing::open(&svg(r##"<rect width="200" height="100" fill="#fff"/><rect x="100" y="50" width="1" height="1" fill="#00f"/>"##), None).unwrap();
        // one unit of the drawing in 100 pixels
        let p = d.part((0.495, 0.49, 0.015, 0.03), 300, 300).unwrap();
        let at = |x: usize, y: usize| p.rgba[(y * 300 + x) * 4..][..3].to_vec();
        assert_eq!(at(150, 150), [0, 0, 255]);
        assert_eq!(at(95, 150), [255, 255, 255]);
        assert_eq!(at(205, 150), [255, 255, 255]);
        assert_eq!(at(102, 102), [0, 0, 255], "the edge is where it should be");
    }

    #[test]
    fn packed_wide_and_old_files_are_read() {
        use std::io::Write;
        let plain = svg(r##"<rect width="200" height="100" fill="#0f0"/>"##);
        let mut z = flate2::write::GzEncoder::new(vec![], Default::default());
        z.write_all(&plain).unwrap();
        assert_eq!(Drawing::open(&z.finish().unwrap(), None).unwrap().1.rgba[..3], [0, 255, 0]);
        let wide: Vec<u8> = [0xFF, 0xFE].into_iter().chain(String::from_utf8(plain).unwrap().encode_utf16().flat_map(u16::to_le_bytes)).collect();
        assert_eq!(Drawing::open(&wide, None).unwrap().1.rgba[..3], [0, 255, 0]);
        assert_eq!(text(b"<?xml encoding=\"windows-1254\"?>\xDEi\xFE").unwrap(), "<?xml encoding=\"windows-1254\"?>Şiş");
    }

    #[test]
    fn only_neighbours_are_loaded() {
        let d = std::env::temp_dir().join(format!("lu-svg-{}", std::process::id()));
        std::fs::create_dir_all(d.join("sub")).unwrap();
        std::fs::write(d.join("sub/a.png"), b"x").unwrap();
        assert!(neighbour(&d, "sub/a.png").is_some());
        assert!(neighbour(&d, "./sub/a.png").is_some());
        for bad in [r"\\server\share\a.png", "//server/a.png", "../a.png", "C:/a.png", "file:///C:/a.png", "http://x/a.png", "/a.png"] {
            assert!(neighbour(&d, bad).is_none(), "{bad}");
        }
        std::fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn words_are_written() {
        let (_, p) = Drawing::open(&svg(r##"<text x="10" y="60" font-size="40" fill="#fff">Şiir</text>"##), None).unwrap();
        assert!(p.rgba.as_chunks::<4>().0.iter().filter(|p| p[3] > 200).count() > 10_000);
    }

    #[test]
    fn rubbish_is_an_error() {
        assert!(matches!(Drawing::open(b"<svg", None), Err(Error::Broken(_))));
        assert!(matches!(Drawing::open(b"hello", None), Err(Error::Broken(_))));
        assert!(matches!(Drawing::open(&[0x1F, 0x8B, 8, 0, 1, 2], None), Err(Error::Broken(_))));
    }
}
