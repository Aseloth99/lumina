//! A window with only the stage in it, for looking at and measuring: `probe photo.jpg film.mp4|- out-folder`
//! Run it on a hidden desktop; it takes pictures of itself.
use std::{
    path::Path,
    sync::{Arc, Mutex, mpsc},
    time::{Duration, Instant},
};

use lu_canvas::{Cmd, Event, Gpu, Pane, Rect, Stage, Tone, mpv, stage::Show};
use lu_core::view::{Insets, Mode};
use lu_image::{color::Screen, decode, motion::Where};
use windows::{
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        Storage::Xps::{PRINT_WINDOW_FLAGS, PrintWindow},
        System::LibraryLoader::GetModuleHandleW,
        UI::WindowsAndMessaging::*,
    },
    core::*,
};

extern "system" fn proc(h: HWND, m: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    unsafe { DefWindowProcW(h, m, w, l) }
}

fn grab(h: isize, to: &Path) {
    unsafe {
        let hw = HWND(h as _);
        let mut r = RECT::default();
        GetWindowRect(hw, &mut r).unwrap();
        let (w, hh) = (r.right - r.left, r.bottom - r.top);
        let screen = GetDC(None);
        let m = CreateCompatibleDC(Some(screen));
        let bi = BITMAPINFO { bmiHeader: BITMAPINFOHEADER { biSize: 40, biWidth: w, biHeight: -hh, biPlanes: 1, biBitCount: 32, ..Default::default() }, ..Default::default() };
        let mut bits = std::ptr::null_mut();
        let b = CreateDIBSection(Some(m), &bi, DIB_RGB_COLORS, &mut bits, None, 0).unwrap();
        SelectObject(m, b.into());
        _ = PrintWindow(hw, m, PRINT_WINDOW_FLAGS(2));
        let px = std::slice::from_raw_parts(bits as *const u8, (w * hh * 4) as usize);
        let rgba: Vec<u8> = px.as_chunks::<4>().0.iter().flat_map(|c| [c[2], c[1], c[0], 255]).collect();
        let i = imagia::Image::from_u8(w as u32, hh as u32, imagia::ColorType::Rgba, rgba).unwrap();
        std::fs::write(to, i.to_png().unwrap()).unwrap();
        println!("  {} {w}x{hh}", to.display());
    }
}

fn main() {
    let t0 = Instant::now();
    let a: Vec<String> = std::env::args().collect();
    let (photo, film, out) = (a[1].clone(), a[2].clone(), Path::new(&a[3]).to_path_buf());
    let gpu = std::thread::spawn(Gpu::shared);
    let (w, h) = (1400, 900);
    let hwnd = unsafe {
        let inst = GetModuleHandleW(None).unwrap();
        let c = WNDCLASSW { lpfnWndProc: Some(proc), hInstance: inst.into(), lpszClassName: w!("lu-probe"), ..Default::default() };
        RegisterClassW(&c);
        CreateWindowExW(WS_EX_NOREDIRECTIONBITMAP | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, w!("lu-probe"), w!("lu-probe"), WS_POPUP, 50, 50, w, h, None, None, Some(inst.into()), None).unwrap()
    };
    let h0 = hwnd.0 as isize;
    std::thread::spawn(move || script(h0, gpu, photo, film, out, t0, (w as f64, h as f64)));
    unsafe {
        _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        let mut m = MSG::default();
        while GetMessageW(&mut m, None, 0, 0).as_bool() {
            DispatchMessageW(&m);
        }
    }
}

fn script(h: isize, gpu: std::thread::JoinHandle<Result<Gpu>>, photo: String, film: String, out: std::path::PathBuf, t0: Instant, (w, hh): (f64, f64)) {
    let (tx, rx) = mpsc::channel();
    let frames = Arc::new(Mutex::new(Vec::<Instant>::new()));
    let f2 = frames.clone();
    let gpu = gpu.join().unwrap().unwrap();
    let stage = Stage::new(h, std::time::Duration::from_millis(250), move |e| {
        if matches!(e, Event::View(_)) {
            f2.lock().unwrap().push(Instant::now());
        }
        _ = tx.send((Instant::now(), e));
    })
    .unwrap();
    println!("stage {:?}", t0.elapsed());
    let insets = Insets { top: 52.0, bottom: 110.0, left: 0.0, right: 0.0 };
    let tone = Tone { blur: 18.0, saturation: 1.6, keep: 0.42, add: [0.05; 3] };
    stage.send(Cmd::Look { ground: [15, 15, 15], light: Some(Tone { blur: 40.0, saturation: 1.2, keep: 0.30, add: [0.03; 3] }), checks: Some([[60; 3], [80; 3]]), calm: false });
    stage.send(Cmd::Space { frame: Rect { x: 0.0, y: 0.0, w, h: hh }, radius: 14.0, insets, glide: false });
    stage.send(Cmd::Glass { tone, panes: vec![Pane { id: 1, at: Rect { x: w * 0.2, y: hh - 96.0, w: w * 0.6, h: 76.0 }, radius: 22.0 }, Pane { id: 2, at: Rect { x: w - 340.0, y: 70.0, w: 320.0, h: hh - 200.0 }, radius: 18.0 }], away: false });
    let screen = Screen::default();
    let p = Path::new(&photo);
    let bytes = decode::read(p).unwrap();
    let send = |id: u64, s: decode::Shot, fade: u64, refine: bool| {
        let sheet = Arc::new(gpu.upload(&s.pixels).unwrap());
        if refine {
            stage.send(Cmd::Refine { id, sheet, turn: s.turn });
        } else {
            stage.send(Cmd::Show(Show { id, sheet: Some(sheet), turn: s.turn, full: s.full, mode: Mode::Fit, keep_view: false, fade: Duration::from_millis(fade) }));
        }
    };
    if let Some(q) = decode::quick(p, &bytes, (w as u32, hh as u32), &screen) {
        println!("quick {:?} {:?}", q.pixels, t0.elapsed());
        send(1, q, 0, false);
        let painted = rx.iter().find(|e| e.1 == Event::Painted(1)).unwrap().0;
        println!("FIRST PICTURE {:?}", painted - t0);
        send(1, decode::full(p, &bytes, &screen).unwrap(), 0, true);
    } else {
        send(1, decode::full(p, &bytes, &screen).unwrap(), 0, false);
        let painted = rx.iter().find(|e| e.1 == Event::Painted(1)).unwrap().0;
        println!("FIRST PICTURE {:?}", painted - t0);
    }
    println!("full {:?}", t0.elapsed());
    std::thread::sleep(Duration::from_millis(700));
    grab(h, &out.join("1_fit.png"));
    // how even the frames come while zooming
    let measure = |what: &str| {
        let f = frames.lock().unwrap();
        let mut d: Vec<f64> = f.windows(2).map(|w| (w[1] - w[0]).as_secs_f64() * 1000.0).collect();
        d.sort_by(f64::total_cmp);
        if let (Some(m), Some(x)) = (d.get(d.len() / 2), d.last()) {
            println!("{what}: {} frames, middle {m:.2} ms, 95% {:.2} ms, longest {x:.2} ms", d.len(), d[d.len() * 95 / 100]);
        }
    };
    frames.lock().unwrap().clear();
    for i in 0..40 {
        stage.send(Cmd::Zoom { factor: if i < 20 { 1.18 } else { 1.0 / 1.18 }, at: Some((w * 0.3, hh * 0.4)) });
        std::thread::sleep(Duration::from_millis(40));
        if i == 12 {
            grab(h, &out.join("2_zoom.png"));
            frames.lock().unwrap().clear();
        }
    }
    measure("zoom");
    std::thread::sleep(Duration::from_millis(400));
    stage.send(Cmd::ZoomTo { scale: 1.0, at: Some((w * 0.3, hh * 0.4)) });
    std::thread::sleep(Duration::from_millis(600));
    grab(h, &out.join("3_real.png"));
    stage.send(Cmd::ZoomTo { scale: 12.0, at: Some((w * 0.3, hh * 0.4)) });
    std::thread::sleep(Duration::from_millis(600));
    grab(h, &out.join("4_near.png"));
    stage.send(Cmd::Mode(Mode::Fit));
    std::thread::sleep(Duration::from_millis(500));
    stage.send(Cmd::Turn(1));
    std::thread::sleep(Duration::from_millis(90));
    grab(h, &out.join("5_turning.png"));
    std::thread::sleep(Duration::from_millis(400));
    grab(h, &out.join("6_turned.png"));
    // see-through
    let svg = br##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="40" fill="#6cf" fill-opacity=".6"/></svg>"##;
    let s = decode::full(Path::new("a.svg"), svg, &screen).unwrap();
    let drawing = s.drawing.as_ref().map(|d| d.part((0.4, 0.05, 0.2, 0.2), 900, 900).unwrap());
    send(2, s, 150, false);
    std::thread::sleep(Duration::from_millis(500));
    grab(h, &out.join("7_drawing.png"));
    let part = Arc::new(gpu.upload_plain(&drawing.unwrap()).unwrap());
    stage.send(Cmd::Part { id: 2, part: Some((part, Rect { x: 0.4, y: 0.05, w: 0.2, h: 0.2 })) });
    std::thread::sleep(Duration::from_millis(200));
    grab(h, &out.join("8_part.png"));

    if film != "-" {
        let t = Instant::now();
        mpv::load(&mpv::from_env().expect("LUMINA_MPV")).unwrap();
        println!("library {:?}", t.elapsed());
        let t = Instant::now();
        let mut peek = mpv::Peek::open(&Where::File(film.clone().into()), (w as u32, hh as u32)).unwrap();
        println!("peek open {:?} {:?} {:.1} s", t.elapsed(), peek.size, peek.length);
        let t = Instant::now();
        let poster = peek.frame(0.0, false).unwrap();
        println!("poster {poster:?} {:?}", t.elapsed());
        for (at, exact) in [(1.5, false), (3.2, false), (2.4, true)] {
            let t = Instant::now();
            println!("frame at {at} exact {exact}: {:?} {:?}", peek.frame(at, exact).unwrap(), t.elapsed());
        }
        let sheet = Arc::new(gpu.upload(&poster).unwrap());
        stage.send(Cmd::Show(Show { id: 3, sheet: Some(sheet), turn: Default::default(), full: peek.size, mode: Mode::Fit, keep_view: false, fade: Duration::from_millis(150) }));
        std::thread::sleep(Duration::from_millis(400));
        grab(h, &out.join("9_poster.png"));
        let (tx, news) = mpsc::channel();
        let t = Instant::now();
        let s2 = stage.clone();
        let mut player = mpv::Player::new((1200, 700), true, move |n| {
            let s = match n {
                mpv::News::Surface(s) => {
                    s2.send(Cmd::Film(Some(s)));
                    "surface".to_string()
                }
                mpv::News::Open { id, size, length } => format!("open {id} {size:?} {length:.2}"),
                mpv::News::Frame { id, .. } => format!("frame {id}"),
                mpv::News::Time(t) => {
                    _ = tx.send((Instant::now(), format!("time {t:.3}")));
                    return;
                }
                mpv::News::End { id } => format!("end {id}"),
                mpv::News::Failed { id, why, code } => format!("failed {id} {why} {code}"),
                mpv::News::Changed(n) => format!("changed {n}"),
                mpv::News::Paused(p) => format!("paused {p}"),
                mpv::News::Length(l) => format!("length {l}"),
            };
            _ = tx.send((Instant::now(), s));
        })
        .unwrap();
        println!("player {:?}", t.elapsed());
        let t = Instant::now();
        let id = player.open(&Where::File(film.clone().into()), false, 0.0, 0).unwrap();
        println!("number {id}");
        let until = Instant::now() + Duration::from_secs(5);
        for (at, n) in news.iter() {
            if !n.starts_with("time") {
                println!("  {:?} {n}", at - t);
            }
            if n == format!("frame {id}") || Instant::now() > until {
                break;
            }
        }
        stage.send(Cmd::Roll { on: true, fade: Duration::from_millis(120) });
        std::thread::sleep(Duration::from_millis(1500));
        grab(h, &out.join("10_film.png"));
        player.resize(1400, 788);
        stage.send(Cmd::Zoom { factor: 2.0, at: None });
        std::thread::sleep(Duration::from_millis(700));
        grab(h, &out.join("11_film_zoom.png"));
        let l = player.number("duration").unwrap();
        player.seek(l - 0.5, true);
        let until = Instant::now() + Duration::from_secs(5);
        while let Ok((_, n)) = news.recv_timeout(Duration::from_millis(500)) {
            if n.starts_with("end") || Instant::now() > until {
                println!("  {n}");
                break;
            }
        }
        println!("  dropped {:?} decoder {:?} tracks {}", player.get("frame-drop-count"), player.get("hwdec-current"), player.get("track-list").unwrap_or_default().len());
        // a film inside another file
        let bytes = std::fs::read(&film).unwrap();
        let inside = out.join("inside.bin");
        std::fs::write(&inside, [&[7u8; 1234][..], &bytes[..], &[9u8; 999]].concat()).unwrap();
        let t = Instant::now();
        let id = player.open(&Where::Inside(inside.clone(), 1234, bytes.len() as u64), false, 0.0, 90).unwrap();
        let ok = news.iter().take(400).any(|(_, n)| n == format!("frame {id}"));
        println!("a film inside a file: {ok} {:?}", t.elapsed());
        std::thread::sleep(Duration::from_millis(400));
        grab(h, &out.join("12_film_turned.png"));
        // it lets go of the file at once
        println!("deleted while playing: {:?}", std::fs::remove_file(&inside));
        player.close();
        println!("gone after closing: {}", !inside.exists());
        let t = Instant::now();
        drop(player);
        println!("player closed {:?}", t.elapsed());
    }
    stage.send(Cmd::Quit);
    std::thread::sleep(Duration::from_millis(100));
    println!("done {:?}", t0.elapsed());
    std::process::exit(0);
}
