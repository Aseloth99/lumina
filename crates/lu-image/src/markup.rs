//! Marks drawn on a photo. The window shows them as SVG while they are being made; the same SVG is drawn into the saved picture,
//! so both look alike. `src/lib/marks.ts` builds it letter by letter the same way (`tests/marks.json` holds both to it).
use std::fmt::Write;

use resvg::{tiny_skia, usvg};
use serde::Deserialize;

use crate::{Error, Pixels, Result};

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

/// Everything in pixels of the picture as it is seen.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "tool", rename_all = "lowercase")]
pub enum Mark {
    Pen { points: Vec<[f64; 2]>, colour: String, width: f64 },
    Highlight { points: Vec<[f64; 2]>, colour: String, width: f64 },
    Arrow { from: [f64; 2], to: [f64; 2], colour: String, width: f64 },
    Line { from: [f64; 2], to: [f64; 2], colour: String, width: f64 },
    Rect { #[serde(flatten)] at: Rect, colour: String, width: f64, #[serde(default)] fill: bool },
    Ellipse { #[serde(flatten)] at: Rect, colour: String, width: f64, #[serde(default)] fill: bool },
    /// `at`: the upper left corner of the words. `plate`: their size, measured by the window, for the ground behind them.
    Text { x: f64, y: f64, text: String, size: f64, colour: String, #[serde(default)] plate: Option<[f64; 2]> },
    Number { x: f64, y: f64, n: u32, size: f64, colour: String },
    /// Everything else becomes darker.
    Spot { #[serde(flatten)] at: Rect },
    /// Cannot be read any more, not even by a computer.
    Blur { #[serde(flatten)] at: Rect },
}

fn n(v: f64) -> String {
    let s = format!("{:.2}", if v.is_finite() { v } else { 0.0 });
    let s = s.trim_end_matches('0').trim_end_matches('.');
    if s == "-0" { "0".into() } else { s.into() }
}

fn colour(c: &str) -> &str {
    let ok = c.len() == 7 && c.starts_with('#') && c[1..].bytes().all(|b| b.is_ascii_hexdigit());
    if ok { c } else { "#ff3b30" }
}

/// Black or white, whichever can be read on it.
fn ink(c: &str) -> &'static str {
    let c = colour(c);
    let v = |i: usize| u32::from_str_radix(&c[i..i + 2], 16).unwrap_or(0);
    if v(1) * 299 + v(3) * 587 + v(5) * 114 > 160_000 { "#000000" } else { "#ffffff" }
}

fn escape(s: &str) -> String {
    s.chars().filter(|c| !c.is_control()).fold(String::new(), |mut o, c| {
        match c {
            '&' => o.push_str("&amp;"),
            '<' => o.push_str("&lt;"),
            '>' => o.push_str("&gt;"),
            c => o.push(c),
        }
        o
    })
}

fn path(p: &[[f64; 2]]) -> String {
    let at = |p: [f64; 2]| format!("{} {}", n(p[0]), n(p[1]));
    let mid = |a: [f64; 2], b: [f64; 2]| [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0];
    match p {
        [] => "M0 0".into(),
        [a] => format!("M{}l0.01 0", at(*a)),
        [a, b] => format!("M{}L{}", at(*a), at(*b)),
        [first, .., last] => {
            let mut d = format!("M{}L{}", at(*first), at(mid(*first, p[1])));
            for w in p[1..].windows(2) {
                let _ = write!(d, "Q{} {}", at(w[0]), at(mid(w[0], w[1])));
            }
            d + "L" + &at(*last)
        }
    }
}

pub const LINE: f64 = 1.25;
const FONT: &str = "Segoe UI";

/// The elements for one mark. Empty for the two that are not drawn (`Blur`, and `Spot`, which are drawn together).
pub fn element(m: &Mark) -> String {
    match m {
        Mark::Pen { points, colour: c, width } => format!(r#"<path d="{}" fill="none" stroke="{}" stroke-width="{}" stroke-linecap="round" stroke-linejoin="round"/>"#, path(points), colour(c), n(*width)),
        Mark::Highlight { points, colour: c, width } => {
            format!(r#"<path d="{}" fill="none" stroke="{}" stroke-width="{}" stroke-opacity="0.5" stroke-linecap="round" stroke-linejoin="round" style="mix-blend-mode:multiply"/>"#, path(points), colour(c), n(*width))
        }
        Mark::Line { from, to, colour: c, width } => format!(r#"<path d="{}" fill="none" stroke="{}" stroke-width="{}" stroke-linecap="round"/>"#, path(&[*from, *to]), colour(c), n(*width)),
        Mark::Arrow { from, to, colour: c, width } => {
            let (dx, dy) = (to[0] - from[0], to[1] - from[1]);
            let len = dx.hypot(dy).max(0.01);
            let head = (width * 4.5).min(len * 0.6);
            let (ux, uy) = (dx / len, dy / len);
            let half = head * 0.55;
            let base = [to[0] - ux * head, to[1] - uy * head];
            let neck = [to[0] - ux * head * 0.8, to[1] - uy * head * 0.8];
            format!(
                r#"<path d="M{} {}L{} {}" fill="none" stroke="{c}" stroke-width="{}" stroke-linecap="round"/><path d="M{} {}L{} {}L{} {}L{} {}Z" fill="{c}" stroke="{c}" stroke-width="{}" stroke-linejoin="round"/>"#,
                n(from[0]), n(from[1]), n(neck[0]), n(neck[1]), n(*width),
                n(to[0]), n(to[1]), n(base[0] - uy * half), n(base[1] + ux * half), n(neck[0]), n(neck[1]), n(base[0] + uy * half), n(base[1] - ux * half),
                n(width * 0.4),
                c = colour(c),
            )
        }
        Mark::Rect { at, colour: c, width, fill } => {
            let paint = if *fill { format!(r#"fill="{}""#, colour(c)) } else { format!(r#"fill="none" stroke="{}" stroke-width="{}""#, colour(c), n(*width)) };
            format!(r#"<rect x="{}" y="{}" width="{}" height="{}" rx="{}" {paint}/>"#, n(at.x), n(at.y), n(at.w), n(at.h), n(*width))
        }
        Mark::Ellipse { at, colour: c, width, fill } => {
            let paint = if *fill { format!(r#"fill="{}""#, colour(c)) } else { format!(r#"fill="none" stroke="{}" stroke-width="{}""#, colour(c), n(*width)) };
            format!(r#"<ellipse cx="{}" cy="{}" rx="{}" ry="{}" {paint}/>"#, n(at.x + at.w / 2.0), n(at.y + at.h / 2.0), n(at.w / 2.0), n(at.h / 2.0))
        }
        Mark::Text { x, y, text, size, colour: c, plate } => {
            let mut s = String::new();
            let mut fill = colour(c);
            if let Some([w, h]) = plate {
                let pad = size * 0.35;
                let _ = write!(s, r#"<rect x="{}" y="{}" width="{}" height="{}" rx="{}" fill="{fill}"/>"#, n(x - pad), n(y - pad * 0.6), n(w + pad * 2.0), n(h + pad * 1.2), n(size * 0.3));
                fill = ink(c);
            }
            for (i, line) in text.lines().enumerate().filter(|l| !l.1.trim().is_empty()) {
                let _ = write!(s, r#"<text x="{}" y="{}" font-family="{FONT}" font-weight="600" font-size="{}" fill="{fill}" xml:space="preserve">{}</text>"#, n(*x), n(y + size * (0.98 + LINE * i as f64)), n(*size), escape(line));
            }
            s
        }
        Mark::Number { x, y, n: number, size, colour: c } => format!(
            r#"<circle cx="{}" cy="{}" r="{}" fill="{}"/><text x="{}" y="{}" text-anchor="middle" font-family="{FONT}" font-weight="600" font-size="{}" fill="{}">{number}</text>"#,
            n(*x), n(*y), n(size * 0.85), colour(c), n(*x), n(y + size * 0.36), n(*size), ink(c)
        ),
        Mark::Spot { .. } | Mark::Blur { .. } => String::new(),
    }
}

/// All the lit places in one piece: they do not darken each other.
pub fn spots(marks: &[Mark], w: f64, h: f64) -> String {
    let holes: String = marks
        .iter()
        .filter_map(|m| match m {
            Mark::Spot { at } => Some(format!("M{} {}h{}v{}h{}Z", n(at.x), n(at.y), n(at.w), n(at.h), n(-at.w))),
            _ => None,
        })
        .collect();
    if holes.is_empty() { holes } else { format!(r##"<path d="M0 0H{}V{}H0Z{holes}" fill="#000000" fill-opacity="0.55" fill-rule="evenodd"/>"##, n(w), n(h)) }
}

/// The side of the squares a blurred part is made of.
pub fn block(w: u32, h: u32) -> u32 {
    (w.min(h) / 40).max(8)
}

/// The picture with the marks in it. `scale`: how many times smaller `p` is than the picture the marks were made for.
pub fn draw(p: &Pixels, marks: &[Mark], scale: f64) -> Result<Pixels> {
    let (w, h) = (p.w as f64 * scale, p.h as f64 * scale);
    let mut map = tiny_skia::Pixmap::from_vec(p.rgba.clone(), tiny_skia::IntSize::from_wh(p.w, p.h).ok_or(Error::TooBig)?).ok_or(Error::TooBig)?;
    let mut waiting = String::new();
    let mut lit = false;
    let k = 1.0 / scale as f32;
    let flush = |s: &mut String, map: &mut tiny_skia::Pixmap| -> Result<()> {
        if s.is_empty() {
            return Ok(());
        }
        let svg = format!(r#"<svg xmlns="http://www.w3.org/2000/svg" width="{}" height="{}">{s}</svg>"#, n(w), n(h));
        s.clear();
        let resolvers = usvg::Resolvers { image_href: usvg::ImageHrefResolver::default(), font: &*crate::svg::FONTS };
        let o = usvg::Options { font_family: FONT.into(), ..Default::default() };
        let tree = usvg::Tree::from_str(&svg, &o, &resolvers).map_err(|e| Error::Failed(e.to_string()))?;
        resvg::render(&tree, tiny_skia::Transform::from_scale(k, k), &mut map.as_mut());
        Ok(())
    };
    for m in marks {
        match m {
            Mark::Blur { at } => {
                flush(&mut waiting, &mut map)?;
                pixelate(map.data_mut(), p.w, p.h, at, scale);
            }
            Mark::Spot { .. } if !lit => {
                lit = true;
                waiting += &spots(marks, w, h);
            }
            m => waiting += &element(m),
        }
    }
    flush(&mut waiting, &mut map)?;
    Pixels::new(p.w, p.h, map.take(), p.opaque)
}

/// Squares of one colour, counted from the corner of the picture: two parts beside each other fit together.
fn pixelate(px: &mut [u8], w: u32, h: u32, at: &Rect, scale: f64) {
    let side = ((block((w as f64 * scale) as u32, (h as f64 * scale) as u32) as f64 / scale).round() as usize).max(2);
    let edge = |v: f64, most: u32| (v / scale).round().clamp(0.0, most as f64) as usize;
    let (l, r) = (edge(at.x.min(at.x + at.w), w), edge(at.x.max(at.x + at.w), w));
    let (t, b) = (edge(at.y.min(at.y + at.h), h), edge(at.y.max(at.y + at.h), h));
    let row = w as usize;
    let px = px.as_chunks_mut::<4>().0;
    for by in (t / side * side..b).step_by(side) {
        for bx in (l / side * side..r).step_by(side) {
            // measured over the whole square, also where it leaves the part: nothing of the edge can be guessed
            let (x1, y1) = ((bx + side).min(w as usize), (by + side).min(h as usize));
            let mut sum = [0u64; 4];
            (by..y1).for_each(|y| px[y * row + bx..y * row + x1].iter().for_each(|q| (0..4).for_each(|i| sum[i] += q[i] as u64)));
            let count = ((x1 - bx) * (y1 - by)) as u64;
            let c = sum.map(|v| ((v + count / 2) / count) as u8);
            (by.max(t)..y1.min(b)).for_each(|y| px[y * row + bx.max(l)..y * row + x1.min(r)].fill(c));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn marks(s: &str) -> Vec<Mark> {
        serde_json::from_str(s).unwrap()
    }

    fn white(w: u32, h: u32) -> Pixels {
        Pixels::new(w, h, vec![255; (w * h * 4) as usize], true).unwrap()
    }

    fn at(p: &Pixels, x: u32, y: u32) -> [u8; 3] {
        p.rgba[((y * p.w + x) * 4) as usize..][..3].try_into().unwrap()
    }

    /// The window's side is held to the same file (`src/lib/marks.test.ts`).
    #[test]
    fn the_same_svg_as_in_the_window() {
        #[derive(Deserialize)]
        struct Case {
            mark: Mark,
            svg: String,
        }
        let cases: Vec<Case> = serde_json::from_str(include_str!("../../../tests/marks.json")).unwrap();
        for c in &cases {
            let made = match &c.mark {
                Mark::Spot { .. } => spots(std::slice::from_ref(&c.mark), 400.0, 300.0),
                m => element(m),
            };
            assert_eq!(made, c.svg, "{:?}", c.mark);
        }
        assert!(cases.len() > 10);
    }

    #[test]
    fn marks_land_where_they_were_drawn() {
        let m = marks(r##"[{"tool":"rect","x":50,"y":50,"w":100,"h":60,"colour":"#ff0000","width":6},{"tool":"line","from":[10,180],"to":[190,180],"colour":"#0000ff","width":4},{"tool":"number","x":150,"y":150,"n":3,"size":30,"colour":"#34c759"}]"##);
        for scale in [1.0, 2.0] {
            let p = draw(&white((200.0 / scale) as u32, (200.0 / scale) as u32), &m, scale).unwrap();
            let c = |x: f64, y: f64| at(&p, (x / scale) as u32, (y / scale) as u32);
            assert_eq!(c(100.0, 50.0), [255, 0, 0]);
            assert_eq!(c(100.0, 80.0), [255, 255, 255]);
            assert_eq!(c(100.0, 180.0), [0, 0, 255]);
            assert_eq!(c(130.0, 150.0), [52, 199, 89]);
        }
    }

    #[test]
    fn a_highlighter_lets_the_writing_through() {
        let mut p = white(100, 40);
        for x in 40..60 { for y in 0..40usize { p.rgba[(y * 100 + x) * 4..][..3].fill(0) } }
        let q = draw(&p, &marks(r##"[{"tool":"highlight","points":[[0,20],[50,20],[100,20]],"colour":"#ffcc00","width":20}]"##), 1.0).unwrap();
        assert_eq!(at(&q, 50, 20), [0, 0, 0], "black stays black");
        assert!(at(&q, 20, 20)[2] < 140 && at(&q, 20, 20)[0] == 255);
        assert_eq!(at(&q, 20, 2), [255, 255, 255]);
    }

    #[test]
    fn blurring_leaves_nothing_to_read_and_covers_earlier_marks() {
        let mut p = white(200, 200);
        (0..200 * 200).filter(|i| i % 2 == 0).for_each(|i| p.rgba[i * 4..][..3].fill(0));
        let q = draw(&p, &marks(r##"[{"tool":"line","from":[0,100],"to":[200,100],"colour":"#ff0000","width":5},{"tool":"blur","x":40,"y":40,"w":80,"h":80},{"tool":"line","from":[50,60],"to":[60,60],"colour":"#0000ff","width":4}]"##), 1.0).unwrap();
        assert_eq!(at(&q, 48, 48), at(&q, 55, 55));
        assert!(at(&q, 48, 48)[0].abs_diff(128) < 3);
        assert_ne!(at(&q, 80, 100), [255, 0, 0], "the line below it is blurred too");
        assert_eq!(at(&q, 20, 100), [255, 0, 0]);
        assert_eq!(at(&q, 55, 60), [0, 0, 255], "the later line is not");
        assert_eq!(at(&q, 121, 20), at(&p, 121, 20));
    }

    #[test]
    fn a_spotlight_darkens_the_rest() {
        let q = draw(&white(100, 100), &marks(r#"[{"tool":"spot","x":10,"y":10,"w":20,"h":20},{"tool":"spot","x":60,"y":60,"w":20,"h":20}]"#), 1.0).unwrap();
        assert_eq!((at(&q, 20, 20), at(&q, 70, 70)), ([255; 3], [255; 3]));
        assert!(at(&q, 45, 45)[0] < 120);
    }

    #[test]
    fn words_are_drawn_and_cannot_break_out() {
        let q = draw(&white(300, 80), &marks(r##"[{"tool":"text","x":10,"y":10,"text":"Işık <b> & \"ğ\"","size":30,"colour":"#000000"}]"##), 1.0).unwrap();
        let dark = q.rgba.as_chunks::<4>().0.iter().filter(|c| c[0] < 90).count();
        assert!(dark > 300, "{dark}");
    }
}
