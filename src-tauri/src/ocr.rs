//! The text in a picture, read by Windows itself: nothing leaves the computer.
use std::time::{Duration, Instant};

use lu_image::Pixels;
use serde::Serialize;
use windows::Globalization::Language;
use windows::Graphics::Imaging::{BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap};
use windows::Media::Ocr::OcrEngine;
use windows::Win32::System::WinRT::{RO_INIT_MULTITHREADED, RoInitialize};
use windows::core::HSTRING;

/// Smaller than this nothing can be read.
const LEAST: u32 = 40;
/// Small letters are read better twice as big.
const SMALL: u32 = 1000;
/// Noise of 24 million pixels once took the engine 30 seconds and gigabytes.
const MOST: f64 = 12.5e6;
/// A second look, in gray with more contrast, when the first was this fast.
const SECOND: Duration = Duration::from_millis(1500);

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct Place {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Word {
    pub text: String,
    #[serde(flatten)]
    pub at: Place,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Line {
    pub text: String,
    #[serde(flatten)]
    pub at: Place,
    pub words: Vec<Word>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Text {
    pub language: String,
    pub w: u32,
    pub h: u32,
    pub text: String,
    pub lines: Vec<Line>,
    pub angle: Option<f64>,
}

fn begin() {
    // SAFETY: COM for this thread; it stays until the thread ends.
    unsafe { _ = RoInitialize(RO_INIT_MULTITHREADED) };
}

/// The languages Windows can read.
pub fn languages() -> Vec<String> {
    begin();
    OcrEngine::AvailableRecognizerLanguages().map(|l| l.into_iter().filter_map(|l| l.LanguageTag().ok()).map(|t| t.to_string()).collect()).unwrap_or_default()
}

/// The language that fits best: the same one, else the one that shares the most from the left (`tr-TR` is read as `tr`).
fn best(wanted: &str, have: &[String]) -> Option<String> {
    let parts = |s: &str| s.trim().replace('_', "-").to_lowercase().split('-').filter(|p| !p.is_empty()).map(str::to_string).collect::<Vec<_>>();
    let want = parts(wanted);
    let mut found: Option<(usize, &String)> = None;
    for tag in have {
        let it = parts(tag);
        if it == want {
            return Some(tag.clone());
        }
        let same = want.iter().zip(&it).take_while(|(a, b)| a == b).count();
        if same > 0 && found.is_none_or(|f| same > f.0) {
            found = Some((same, tag));
        }
    }
    found.map(|f| f.1.clone())
}

fn engine(wanted: Option<&str>) -> Result<(OcrEngine, String), &'static str> {
    let have = languages();
    if have.is_empty() {
        return Err("ocr_no_language");
    }
    if let Some(tag) = wanted.and_then(|w| best(w, &have))
        && let Ok(l) = Language::CreateLanguage(&HSTRING::from(tag.as_str()))
        && let Ok(e) = OcrEngine::TryCreateFromLanguage(&l)
    {
        return Ok((e, tag));
    }
    let e = OcrEngine::TryCreateFromUserProfileLanguages().or_else(|_| Language::CreateLanguage(&HSTRING::from(have[0].as_str())).and_then(|l| OcrEngine::TryCreateFromLanguage(&l))).map_err(|_| "ocr_no_language")?;
    let tag = e.RecognizerLanguage().and_then(|l| l.LanguageTag()).map(|t| t.to_string()).unwrap_or_default();
    Ok((e, tag))
}

fn size(w: u32, h: u32, most: u32) -> (u32, u32) {
    let k = (most as f64 / w.max(h) as f64).min((MOST / (w as f64 * h as f64)).sqrt()).min(1.0);
    if k < 1.0 {
        return (((w as f64 * k) as u32).max(1), ((h as f64 * k) as u32).max(1));
    }
    if w.max(h) < SMALL && w.max(h) * 2 <= most { (w * 2, h * 2) } else { (w, h) }
}

fn bitmap(px: &[u8], w: u32, h: u32, gray: bool) -> windows::core::Result<SoftwareBitmap> {
    use windows::Storage::Streams::DataWriter;
    let d = DataWriter::new()?;
    d.WriteBytes(px)?;
    let (f, a) = if gray { (BitmapPixelFormat::Gray8, BitmapAlphaMode::Ignore) } else { (BitmapPixelFormat::Bgra8, BitmapAlphaMode::Ignore) };
    SoftwareBitmap::CreateCopyWithAlphaFromBuffer(&d.DetachBuffer()?, f, w as i32, h as i32, a)
}

/// One reading. `k`: how many pixels of the picture one of these is.
fn once(e: &OcrEngine, b: &SoftwareBitmap, k: (f64, f64), whole: (f64, f64), stop: &dyn Fn() -> bool) -> Result<(Vec<Line>, Option<f64>), &'static str> {
    use windows_future::AsyncStatus;
    let op = e.RecognizeAsync(b).map_err(|_| "ocr_failed")?;
    loop {
        match op.Status().map_err(|_| "ocr_failed")? {
            AsyncStatus::Started if stop() => {
                _ = op.Cancel();
                return Err("cancelled");
            }
            AsyncStatus::Started => std::thread::sleep(Duration::from_millis(5)),
            _ => break,
        }
    }
    let r = op.GetResults().map_err(|_| "ocr_failed")?;
    let place = |x: f32, y: f32, w: f32, h: f32| {
        let (x0, y0) = ((x as f64 * k.0).clamp(0.0, whole.0), (y as f64 * k.1).clamp(0.0, whole.1));
        let (x1, y1) = (((x + w) as f64 * k.0).clamp(0.0, whole.0), ((y + h) as f64 * k.1).clamp(0.0, whole.1));
        Place { x: x0, y: y0, w: x1 - x0, h: y1 - y0 }
    };
    let mut lines = vec![];
    for l in r.Lines().map_err(|_| "ocr_failed")? {
        let words: Vec<Word> = l.Words().map_err(|_| "ocr_failed")?.into_iter().filter_map(|w| Some((w.Text().ok()?.to_string(), w.BoundingRect().ok()?))).map(|(text, b)| Word { text, at: place(b.X, b.Y, b.Width, b.Height) }).collect();
        lines.push(Line { text: l.Text().map(|t| t.to_string()).unwrap_or_default(), at: around(&words), words });
    }
    Ok((lines, r.TextAngle().ok().and_then(|a| a.Value().ok())))
}

fn around(words: &[Word]) -> Place {
    let f = |g: fn(&Place) -> f64, m: fn(f64, f64) -> f64| words.iter().map(|w| g(&w.at)).reduce(m).unwrap_or(0.0);
    let (x, y) = (f(|p| p.x, f64::min), f(|p| p.y, f64::min));
    Place { x, y, w: f(|p| p.x + p.w, f64::max) - x, h: f(|p| p.y + p.h, f64::max) - y }
}

/// Reads a picture (sRGB). `wanted`: a language tag.
pub fn read(p: &Pixels, wanted: Option<&str>, stop: &dyn Fn() -> bool) -> Result<Text, &'static str> {
    begin();
    if p.w.min(p.h) < LEAST {
        return Err("ocr_too_small");
    }
    let (e, language) = engine(wanted)?;
    let most = OcrEngine::MaxImageDimension().unwrap_or(2600).max(LEAST);
    let (w, h) = size(p.w, p.h, most);
    let flat = p.on([255; 3]);
    let mut flat = if (w, h) == (p.w, p.h) {
        flat
    } else if w < p.w {
        flat.averaged(w, h).map_err(|_| "ocr_failed")?
    } else {
        flat.resized(w, h).map_err(|_| "ocr_failed")?
    };
    flat.rgba.as_chunks_mut::<4>().0.iter_mut().for_each(|q| q.swap(0, 2));
    let (k, whole) = ((p.w as f64 / w as f64, p.h as f64 / h as f64), (p.w as f64, p.h as f64));
    let t = Instant::now();
    let (mut lines, angle) = once(&e, &bitmap(&flat.rgba, w, h, false).map_err(|_| "ocr_failed")?, k, whole, stop)?;
    if t.elapsed() <= SECOND
        && let Ok(b) = bitmap(&contrast(&flat.rgba), w, h, true)
    {
        match once(&e, &b, k, whole, stop) {
            Ok((more, _)) => lines = together(lines, more),
            Err("cancelled") => return Err("cancelled"),
            Err(_) => {}
        }
    }
    lines.iter_mut().for_each(bars);
    let text = lines.iter().map(|l| l.text.as_str()).collect::<Vec<_>>().join("\n");
    Ok(Text { language, w: p.w, h: p.h, text, lines, angle })
}

/// Gray, stretched from the darkest to the brightest hundredth.
fn contrast(bgra: &[u8]) -> Vec<u8> {
    let g: Vec<u8> = bgra.as_chunks::<4>().0.iter().map(|q| ((q[0] as u32 * 29 + q[1] as u32 * 150 + q[2] as u32 * 77) >> 8) as u8).collect();
    let mut n = [0usize; 256];
    g.iter().for_each(|v| n[*v as usize] += 1);
    let cut = g.len() / 100;
    let end = |it: &mut dyn Iterator<Item = usize>| {
        let mut sum = 0;
        for v in it {
            sum += n[v];
            if sum > cut {
                return v;
            }
        }
        0
    };
    let (lo, hi) = (end(&mut (0..256)), end(&mut (0..256).rev()));
    if hi <= lo {
        return g;
    }
    let map: Vec<u8> = (0..256).map(|v| ((v as f64 - lo as f64) * 255.0 / (hi - lo) as f64).clamp(0.0, 255.0) as u8).collect();
    g.into_iter().map(|v| map[v as usize]).collect()
}

fn same_place(a: &Place, b: &Place) -> bool {
    let w = (a.x + a.w).min(b.x + b.w) - a.x.max(b.x);
    let h = (a.y + a.h).min(b.y + b.h) - a.y.max(b.y);
    let least = (a.w * a.h).min(b.w * b.h);
    least > 0.0 && w > 0.0 && h > 0.0 && w * h / least > 0.3
}

/// More than single signs read out of a picture: two letters side by side, or a number like 0.1.
fn worth(s: &str) -> bool {
    let c: Vec<char> = s.chars().collect();
    c.windows(2).any(|p| p.iter().all(|c| c.is_alphanumeric())) || c.windows(3).any(|p| p[0].is_ascii_digit() && matches!(p[1], '.' | ',' | ':') && p[2].is_ascii_digit())
}

/// Lines of the second look where the first found nothing, each before the line that lies below it.
fn together(first: Vec<Line>, more: Vec<Line>) -> Vec<Line> {
    let mut out = first;
    let mut new: Vec<Line> = vec![];
    for l in more {
        if worth(&l.text) && !out.iter().chain(&new).any(|o| same_place(&l.at, &o.at)) {
            new.push(l);
        }
    }
    for l in new {
        let near = out
            .iter()
            .enumerate()
            .filter(|(_, o)| (l.at.x + l.at.w).min(o.at.x + o.at.w) - l.at.x.max(o.at.x) > 0.3 * l.at.w.min(o.at.w))
            .map(|(i, o)| (o.at.y - l.at.y, i))
            .min_by(|a, b| (a.0 <= 0.0, a.0.abs()).partial_cmp(&(b.0 <= 0.0, b.0.abs())).unwrap_or(std::cmp::Ordering::Equal));
        let at = near.map_or(out.len(), |(dy, i)| if dy > 0.0 { i } else { i + 1 });
        out.insert(at, l);
    }
    out
}

/// A lone "I" that reaches clearly below the line and is taller than a capital letter was a bar.
fn bars(l: &mut Line) {
    if l.words.len() < 2 || l.text.split(' ').count() != l.words.len() {
        return;
    }
    let mut changed = false;
    for i in 0..l.words.len() {
        if l.words[i].text != "I" {
            continue;
        }
        let others: Vec<&Word> = l.words.iter().enumerate().filter(|(j, o)| *j != i && o.text != "I" && o.at.h > 0.0 && o.text.chars().any(char::is_alphanumeric)).map(|o| o.1).collect();
        let tallest = others.iter().map(|o| o.at.h).fold(0.0, f64::max);
        // a misread "~" is no measure
        let others: Vec<&&Word> = others.iter().filter(|o| o.at.h >= 0.4 * tallest).collect();
        let tall = |c: char| c.is_uppercase() || c.is_ascii_digit() || "bdfhklßİğ".contains(c);
        let top = others.iter().filter(|o| o.text.chars().any(tall)).map(|o| o.at.y).fold(f64::MAX, f64::min);
        let line = others.iter().map(|o| o.at.y + o.at.h).fold(f64::MAX, f64::min);
        let cap = line - top;
        if top == f64::MAX || cap <= 0.0 {
            continue;
        }
        let me = l.words[i].at;
        if (me.y + me.h - line) / cap >= 0.10 && me.h / cap >= 1.15 {
            l.words[i].text = "|".into();
            changed = true;
        }
    }
    if changed {
        l.text = l.words.iter().map(|w| w.text.as_str()).collect::<Vec<_>>().join(" ");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn word(t: &str, x: f64, y: f64, w: f64, h: f64) -> Word {
        Word { text: t.into(), at: Place { x, y, w, h } }
    }

    fn line(words: Vec<Word>) -> Line {
        Line { text: words.iter().map(|w| w.text.as_str()).collect::<Vec<_>>().join(" "), at: around(&words), words }
    }

    #[test]
    fn languages_are_matched_from_the_left() {
        let have = ["en-US", "tr", "zh-Hans-CN", "zh-Hant-TW"].map(String::from);
        assert_eq!(best("tr-TR", &have).as_deref(), Some("tr"));
        assert_eq!(best("en", &have).as_deref(), Some("en-US"));
        assert_eq!(best("zh-Hant-HK", &have).as_deref(), Some("zh-Hant-TW"));
        assert_eq!(best("de", &have), None);
    }

    #[test]
    fn a_bar_is_no_letter() {
        let mut l = line(vec![word("Ana", 0.0, 10.0, 30.0, 20.0), word("I", 40.0, 7.0, 3.0, 27.0), word("Son", 50.0, 10.0, 30.0, 20.0)]);
        bars(&mut l);
        assert_eq!(l.text, "Ana | Son");
        let mut l = line(vec![word("Henry", 0.0, 10.0, 30.0, 20.0), word("I", 40.0, 10.0, 3.0, 20.0)]);
        bars(&mut l);
        assert_eq!(l.text, "Henry I");
    }

    #[test]
    fn the_second_look_fills_the_gaps() {
        let first = vec![line(vec![word("Bir", 0.0, 0.0, 40.0, 10.0)]), line(vec![word("Üç", 0.0, 40.0, 40.0, 10.0)])];
        let more = vec![line(vec![word("Blr", 0.0, 0.0, 40.0, 10.0)]), line(vec![word("İki", 0.0, 20.0, 40.0, 10.0)]), line(vec![word("%", 90.0, 90.0, 5.0, 5.0)])];
        let t: Vec<String> = together(first, more).into_iter().map(|l| l.text).collect();
        assert_eq!(t, ["Bir", "İki", "Üç"]);
    }

    #[test]
    fn the_size_the_engine_gets() {
        assert_eq!(size(400, 300, 10_000), (800, 600));
        assert_eq!(size(2000, 1500, 10_000), (2000, 1500));
        assert_eq!(size(20_000, 100, 10_000), (10_000, 50));
        let (w, h) = size(8000, 6000, 10_000);
        assert!(w as f64 * h as f64 <= MOST && w > 4000);
    }

    #[test]
    fn windows_reads_drawn_words() {
        if languages().is_empty() {
            return;
        }
        let white = Pixels::new(900, 300, vec![255; 900 * 300 * 4], true).unwrap();
        let m: Vec<lu_image::markup::Mark> = serde_json::from_str(r##"[{"tool":"text","x":60,"y":60,"text":"Merhaba Lumina 2026","size":54,"colour":"#000000"}]"##).unwrap();
        let p = lu_image::markup::draw(&white, &m, 1.0).unwrap();
        let t = read(&p, Some("en-US"), &|| false).unwrap();
        assert!(t.text.contains("Lumina") && t.text.contains("2026"), "{}", t.text);
        let w = t.lines[0].words.iter().find(|w| w.text.contains("2026")).unwrap();
        assert!(w.at.x > 400.0 && w.at.x + w.at.w < 700.0 && w.at.y > 50.0, "{w:?}");
    }
}
