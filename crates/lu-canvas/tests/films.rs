//! One player shows one film after another; every one must get its own shape. Needs the player's library: LUMINA_MPV.
use lu_canvas::mpv::{self, News, Peek, Player};
use lu_image::motion::Where;
use std::path::PathBuf;
use std::sync::mpsc::channel;
use std::time::Duration;

fn film(name: &str) -> Where {
    Where::File(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/films").join(name))
}

fn there() -> bool {
    match mpv::from_env() {
        Some(p) => mpv::load(&p).is_ok(),
        None => {
            eprintln!("LUMINA_MPV is not set: nothing was tested");
            false
        }
    }
}

#[test]
fn every_film_gets_its_own_shape_and_not_that_of_the_one_before() {
    if !there() {
        return;
    }
    let (tx, rx) = channel();
    let mut p = Player::new((640, 360), true, move |n| _ = tx.send(n)).unwrap();
    // a phone held upright, and pixels that are not square, included
    let films = [
        ("plain.mp4", Some((160, 90))), ("wide.mp4", Some((320, 90))), ("plain.mp4", Some((160, 90))), ("upright.mp4", Some((90, 160))), ("pixels.mp4", Some((128, 72))),
        ("upright.mp4", Some((90, 160))), ("sound.mp4", None), ("wide.mp4", Some((320, 90))),
    ];
    for (name, want) in films {
        let id = p.open(&film(name), true, 0.0, 0).unwrap();
        loop {
            match rx.recv_timeout(Duration::from_secs(10)).expect(name) {
                News::Open { id: i, size, .. } if i == id => {
                    assert_eq!(size, want, "{name} when it is opened");
                    if want.is_none() {
                        break;
                    }
                }
                News::Frame { id: i, size } if i == id => {
                    assert_eq!(size, want, "{name} with its first frame");
                    break;
                }
                News::Failed { why, .. } => panic!("{name}: {why}"),
                _ => {}
            }
        }
    }
    // turned by the user: the film's own shape stays what it was, the view does the turning
    let id = p.open(&film("upright.mp4"), true, 0.0, 90).unwrap();
    while let Ok(n) = rx.recv_timeout(Duration::from_secs(10)) {
        if let News::Frame { id: i, size } = n
            && i == id
        {
            assert_eq!(size, Some((90, 160)));
            return;
        }
    }
    panic!("no frame");
}

#[test]
fn a_single_frame_stands_as_the_film_does() {
    if !there() {
        return;
    }
    for (name, size) in [("plain.mp4", (160, 90)), ("upright.mp4", (90, 160)), ("pixels.mp4", (128, 72))] {
        let mut k = Peek::open(&film(name), (1000, 1000)).unwrap();
        let f = k.frame(0.0, true).unwrap();
        assert_eq!((k.size, (f.w, f.h)), (size, size), "{name}");
        if name == "upright.mp4" {
            // red and blue lie above each other now, blue on top
            let at = |x: u32, y: u32| &f.rgba[((y * f.w + x) * 4) as usize..][..3];
            assert!(at(45, 20)[2] > 150 && at(45, 20)[0] < 90, "{:?}", at(45, 20));
            assert!(at(45, 140)[0] > 150 && at(45, 140)[2] < 90, "{:?}", at(45, 140));
            assert_eq!(at(10, 20), at(80, 20));
        }
    }
}

#[test]
fn a_single_frame_does_not_wait_for_the_players_patience() {
    if !there() {
        return;
    }
    // (the quickest of several: a busy computer may slow down any one of them; the wait was 0.2 s for every single one)
    let quickest = |f: &mut dyn FnMut()| {
        let one = |f: &mut dyn FnMut()| {
            let t = std::time::Instant::now();
            f();
            t.elapsed()
        };
        (0..6).map(|_| one(f)).min().unwrap()
    };
    let open = quickest(&mut || _ = Peek::open(&film("plain.mp4"), (400, 280)).unwrap());
    let mut k = Peek::open(&film("plain.mp4"), (400, 280)).unwrap();
    let mut at = 0.0;
    let frame = quickest(&mut || {
        at += 0.1;
        k.frame(at, true).unwrap();
    });
    assert!(open < Duration::from_millis(150) && frame < Duration::from_millis(100), "{open:?} {frame:?}");
}
