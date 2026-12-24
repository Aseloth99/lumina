//! How long each step takes for the files given: `cargo run --release -p lu-image --example speed -- a.jpg b.heic`
use std::{path::Path, time::Instant};

use lu_image::{color::Screen, decode, movie::Movie};

fn main() {
    let screen = Screen::default();
    for a in std::env::args().skip(1) {
        let p = Path::new(&a);
        let t = Instant::now();
        let Ok(b) = decode::read(p) else { continue };
        let read = t.elapsed();
        let ms = |f: &mut dyn FnMut()| {
            let mut best = f64::MAX;
            for _ in 0..3 {
                let t = Instant::now();
                f();
                best = best.min(t.elapsed().as_secs_f64() * 1000.0);
            }
            best
        };
        let mut what = String::new();
        let q = ms(&mut || {
            if let Some(s) = decode::quick(p, &b, (1600, 1000), &screen) {
                what = format!("{:?}", s.pixels)
            }
        });
        println!("{a}\n  read {read:?}, quick {q:.1} ms {what}");
        let f = ms(&mut || match decode::full(p, &b, &screen) {
            Ok(s) => what = format!("{:?} {} full {:?} turn {:?} torn {} hdr {} may_move {} pages {}", s.pixels, s.format, s.full, s.turn, s.torn, s.hdr, s.may_move, s.pages),
            Err(e) => what = e.to_string(),
        });
        let th = ms(&mut || drop(decode::thumb(p, 288, &screen)));
        println!("  full {f:.1} ms {what}\n  thumbnail {th:.1} ms");
        if std::env::var_os("EDITS").is_some() {
            edits(p, &b);
        }
        if let Some(mut m) = Movie::new(b.into(), screen.clone()) {
            let t = Instant::now();
            let n = (0..50).map_while(|_| m.frame().ok().flatten()).count();
            println!("  frames asked for: {n} in {:.1} ms", t.elapsed().as_secs_f64() * 1000.0);
        }
    }
}

/// What the edit panel and the saving need.
fn edits(path: &std::path::Path, bytes: &[u8]) {
    use lu_image::{adjust::{self, Adjust}, details, save::{self, Export, Format, Size}};
    let clock = |what: &str, f: &mut dyn FnMut()| { let t = std::time::Instant::now(); f(); println!("  {what} {:.1} ms", t.elapsed().as_secs_f64() * 1000.0) };
    let mut s = None;
    clock("open for saving", &mut || s = Some(save::open(path, bytes).unwrap()));
    let s = s.unwrap();
    let (w, h) = s.pixels.fitting(2560, 1600);
    let small = s.pixels.resized(w, h).unwrap();
    let light = Adjust { exposure: 20.0, shadows: 30.0, saturation: 10.0, ..Default::default() };
    let all = Adjust { clarity: 30.0, sharpness: 40.0, vignette: -20.0, vibrance: 20.0, ..light };
    let k = s.pixels.w as f64 / w as f64;
    clock("preview, light", &mut || drop(adjust::apply(&small, &light, k, true)));
    clock("preview, everything", &mut || drop(adjust::apply(&small, &all, k, true)));
    clock("preview, straightened", &mut || drop(adjust::apply(&small, &Adjust { straighten: 3.0, ..all }, k, true)));
    clock("automatic", &mut || println!("  {:?}", adjust::auto(&s.pixels)));
    clock("histogram", &mut || drop(details::histogram(&s.pixels)));
    clock("details", &mut || drop(details::of(bytes)));
    clock("save jpeg", &mut || println!("  {} KB", save::edited(&s, &Adjust { straighten: 3.0, ..all }, Format::Jpeg).unwrap().len() / 1024));
    clock("save png", &mut || println!("  {} KB", save::edited(&s, &light, Format::Png).unwrap().len() / 1024));
    for f in [Format::Jpeg, Format::Webp, Format::Avif, Format::Jxl] {
        let o = Export { format: f, size: Size::Edge(2048), quality: 85, limit: None, strip_location: false };
        clock(&format!("export {f:?} 2048"), &mut || println!("  {} KB", save::export(&s, &Adjust::default(), &o, &|| false).unwrap().file.len() / 1024));
    }
    let o = Export { format: Format::Jpeg, size: Size::Original, quality: 90, limit: Some(1 << 20), strip_location: false };
    clock("export jpeg 1 MB", &mut || { let r = save::export(&s, &Adjust::default(), &o, &|| false).unwrap(); println!("  {} KB {}x{} q{}", r.file.len() / 1024, r.w, r.h, r.quality) });
}
