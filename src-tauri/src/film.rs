//! Films and the moving part of Live Photos: one player for each window, made with the first film.
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use lu_canvas::mpv::{News, Player};
use lu_canvas::stage::Show;
use lu_canvas::Cmd;
use lu_core::arrows::{self, Arrow};
use lu_core::list::Item;
use lu_core::view::Mode;
use lu_image::Turn;
use lu_image::motion::Where;
use serde_json::{Value, json};

use crate::viewer::Viewer;
use crate::lock;

#[derive(Default)]
pub struct Reel {
    player: Option<Player>,
    pub now: Option<Roll>,
    /// Kept from film to film.
    pub speed: f64,
    pub muted: bool,
}

/// The film that is open.
#[derive(Debug, Clone)]
pub struct Roll {
    /// The number of the player's news ...
    entry: i64,
    /// ... and of the picture on the stage.
    show: u64,
    pub path: PathBuf,
    pub live: bool,
    pub size: Option<(u32, u32)>,
    pub length: f64,
    pub at: f64,
    pub paused: bool,
    pub ended: bool,
    /// The film stands still because it was over, not because somebody paused it: going back in it plays on.
    halted: bool,
    /// The first frame is on the screen.
    pub seen: bool,
    /// Open, but without a picture.
    pub sound_only: bool,
    pub failed: Option<String>,
    began: Instant,
    /// Since when it runs, when it was reached by browsing and nobody has touched it yet.
    browsing: Option<Instant>,
    came_by_browsing: bool,
    pub resumed: Option<f64>,
    pub points: (Option<f64>, Option<f64>),
    kept: Instant,
    tracks: Value,
    chapters: Value,
    surface: (u32, u32),
}

pub const SPEEDS: [f64; 9] = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0];
const STEP: f64 = 5.0;
/// Nothing moves the film to its very last moment, or it would end at once.
const TAIL: f64 = 0.08;
/// "Play" this close to the end starts at the beginning: there is nothing left to see.
const REST: f64 = 0.15;
const KEEP_EVERY: Duration = Duration::from_secs(10);
/// What a film is drawn into at most; the card stretches the rest.
const MOST_EDGE: f64 = 4096.0;

/// The biggest size of this shape that the stage has room for.
fn fitting(film: (u32, u32), stage: (u32, u32)) -> (u32, u32) {
    let k = (stage.0 as f64 / film.0 as f64).min(stage.1 as f64 / film.1 as f64);
    ((film.0 as f64 * k) as u32, (film.1 as f64 * k) as u32)
}

/// Nothing is left of the film (`length` 0: not known yet).
fn over(at: f64, length: f64) -> bool {
    length > 1.0 && at > length - REST
}

/// How a film is started.
pub struct Start {
    pub show: u64,
    pub at: Where,
    pub path: PathBuf,
    pub live: bool,
    pub paused: bool,
    pub from: f64,
    pub browsing: bool,
    pub turned: u16,
}

impl Viewer {
    /// Opens a film; the picture before it stays until the first frame is there.
    pub fn play(self: &Arc<Self>, s: Start) {
        let me = self.clone();
        // the first film loads the player's library: not on the thread that asked
        self.state.pool.now(move || {
            if let Err(why) = me.play_now(&s) {
                log::warn!("the player did not open a film: {why}");
                me.film_failed(&s, why);
            }
        });
    }

    fn play_now(self: &Arc<Self>, s: &Start) -> Result<(), String> {
        // the first time this takes a moment; nobody may have to wait for the reel meanwhile
        lu_canvas::mpv::load(&crate::mpvlib::path()?)?;
        let mut r = lock(&self.reel);
        if self.wanted() != s.show {
            return Ok(());
        }
        if r.player.is_none() {
            let me = Arc::downgrade(self);
            let silent = std::env::var_os("LUMINA_SILENT").is_some();
            r.player = Some(Player::new(self.stage_size(), silent, move |n| {
                if let Some(v) = me.upgrade() {
                    v.heard(n);
                }
            })?);
            r.speed = 1.0;
        }
        let set = &self.state.settings;
        let (volume, device) = (set.number("volume"), set.text("audio_device"));
        let looping = !s.live && set.flag("loop_video");
        let (speed, muted) = (if s.live { 1.0 } else { r.speed }, r.muted);
        let p = r.player.as_mut().ok_or("no player")?;
        if !s.live {
            self.stage.send(Cmd::Roll { on: false, fade: Duration::ZERO });
        }
        // the film of a photo covers the photo, whatever its shape; every other one fills its own rectangle exactly
        p.set("keepaspect", if s.live { "yes" } else { "no" });
        p.set("panscan", if s.live { "1" } else { "0" });
        p.set("audio-device", &device);
        p.set("volume", &volume.to_string());
        p.set("mute", if muted { "yes" } else { "no" });
        p.set("speed", &speed.to_string());
        p.set("loop-file", if looping { "inf" } else { "no" });
        p.set("ab-loop-a", "no");
        p.set("ab-loop-b", "no");
        let entry = p.open(&s.at, s.paused, s.from, s.turned)?;
        r.now = Some(Roll {
            entry, show: s.show, path: s.path.clone(), live: s.live, size: None, length: 0.0, at: s.from, paused: s.paused, ended: false, halted: false, seen: false, sound_only: false, failed: None,
            began: Instant::now(), browsing: None, came_by_browsing: s.browsing, resumed: (s.from > 0.0).then_some(s.from), points: (None, None), kept: Instant::now(),
            tracks: Value::Null, chapters: Value::Null, surface: (0, 0),
        });
        drop(r);
        self.bump();
        Ok(())
    }

    fn film_failed(&self, s: &Start, why: String) {
        if self.wanted() != s.show {
            return;
        }
        if s.live {
            self.say(json!({ "key": "play_failed", "kind": "error" }));
        } else {
            self.stage.send(Cmd::Clear);
            self.fail("film", &why);
        }
    }

    /// What the player tells, on the player's own thread.
    fn heard(self: &Arc<Self>, n: News) {
        let mut r = lock(&self.reel);
        // the surface belongs to the player, not to a film
        if let News::Surface(s) = n {
            self.stage.send(Cmd::Film(Some(s)));
            return;
        }
        let Some(f) = r.now.as_mut() else { return };
        match n {
            News::Open { id, size, length } if id == f.entry => {
                (f.size, f.length) = (size, length);
                if size.is_none() {
                    f.sound_only = true;
                    f.seen = true;
                    self.stage.send(Cmd::Clear);
                } else if let Some(size) = size.filter(|_| !f.live) {
                    // the first frame is drawn at the size it will have
                    let want = fitting(size, self.stage_size());
                    f.surface = want;
                    if let Some(p) = &r.player {
                        p.resize(want.0, want.1);
                    }
                }
                drop(r);
                self.read_tracks();
                self.bump();
            }
            News::Frame { id, size } if id == f.entry => {
                if !f.seen {
                    f.seen = true;
                    // the frame knows better than what the file said when it was opened
                    let other = size.filter(|s| !f.live && f.size != Some(*s)).map(|s| (s, fitting(s, self.stage_size())));
                    if let Some((size, want)) = other {
                        (f.size, f.surface) = (Some(size), want);
                    }
                    if !f.paused && f.came_by_browsing {
                        f.browsing = Some(Instant::now());
                    }
                    let (show, live, size) = (f.show, f.live, f.size);
                    if let (Some((_, want)), Some(p)) = (other, &r.player) {
                        p.resize(want.0, want.1);
                    }
                    if self.wanted() == show {
                        if let Some(full) = size.filter(|_| !live) {
                            let mode = self.start_mode();
                            self.stage.send(Cmd::Show(Show { id: show, sheet: None, turn: Turn::default(), full, mode, keep_view: false, fade: self.state.fade(120) }));
                        }
                        self.stage.send(Cmd::Roll { on: true, fade: self.state.fade(if live { 160 } else { 120 }) });
                    }
                    drop(r);
                    self.shown_now();
                }
                self.bump();
            }
            News::Time(t) => {
                f.at = t;
                let keep = !f.live && !f.paused && f.kept.elapsed() > KEEP_EVERY;
                if keep {
                    f.kept = Instant::now();
                }
                let film = f.clone();
                drop(r);
                if keep {
                    self.keep_place(&film);
                }
                self.tell_time();
            }
            News::Length(t) => {
                f.length = t;
                drop(r);
                self.bump();
            }
            News::Paused(p) => {
                // the player pauses by itself at the end
                f.paused = p;
                if !p {
                    (f.ended, f.halted) = (false, false);
                }
                drop(r);
                self.bump();
            }
            News::End { id } if id == f.entry => {
                if f.live {
                    self.stage.send(Cmd::Roll { on: false, fade: self.state.fade(220) });
                    r.now = None;
                    if let Some(p) = r.player.as_mut() {
                        // closing at once would show black for a moment
                        p.set("pause", "yes");
                    }
                } else {
                    (f.ended, f.halted) = (true, true);
                    f.browsing = None;
                    let path = f.path.clone();
                    lock(&self.state.resume).clear(&path);
                }
                drop(r);
                self.bump();
                self.film_ended();
            }
            News::Failed { id, why, code } if id == f.entry => {
                let live = f.live;
                f.failed = Some(why.clone());
                r.now = None;
                drop(r);
                log::warn!("a film could not be played ({code}): {why}");
                if live {
                    self.stage.send(Cmd::Roll { on: false, fade: self.state.fade(120) });
                    self.say(json!({ "key": "play_failed", "kind": "error" }));
                } else {
                    self.stage.send(Cmd::Clear);
                    self.fail("film", &code.to_string());
                }
                self.bump();
            }
            News::Changed(what) => {
                drop(r);
                if matches!(what, "track-list" | "chapter-list") {
                    self.read_tracks();
                }
                self.bump();
            }
            _ => {}
        }
    }

    fn read_tracks(&self) {
        let mut r = lock(&self.reel);
        let r = &mut *r;
        let (Some(p), Some(f)) = (&r.player, r.now.as_mut()) else { return };
        let read = |n: &str| p.get(n).and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null);
        f.tracks = tracks(&read("track-list"));
        f.chapters = chapters(&read("chapter-list"));
    }

    /// Remembers where a long film was left.
    fn keep_place(&self, f: &Roll) {
        if f.live || f.sound_only || !self.state.settings.flag("resume_video") {
            return;
        }
        let ms = |t: f64| (t * 1000.0) as i64;
        lock(&self.state.resume).set(&f.path, ms(f.at), ms(f.length), crate::updater::now_secs() as i64);
    }

    /// The film goes away: another file, a delete, the end of the window. The file is free afterwards.
    pub fn stop_film(&self) {
        let mut r = lock(&self.reel);
        let Some(f) = r.now.take() else { return };
        if let Some(p) = r.player.as_mut() {
            p.close();
        }
        drop(r);
        self.stage.send(Cmd::Roll { on: false, fade: self.state.fade(if f.live { 120 } else { 0 }) });
        if !f.ended && f.seen {
            self.keep_place(&f);
        }
    }

    pub fn film_over(&self) {
        self.stop_film();
        self.stage.send(Cmd::Film(None));
        // (outside the lock: the player's thread may just be in `heard`)
        let p = lock(&self.reel).player.take();
        drop(p);
    }

    pub fn film_state(&self) -> Value {
        let r = lock(&self.reel);
        let Some(f) = &r.now else { return Value::Null };
        let set = &self.state.settings;
        let has_sound = f.tracks["audio"].as_array().is_none_or(|a| !a.is_empty());
        json!({
            "live": f.live, "open": f.seen, "paused": f.paused, "ended": f.ended, "length": f.length, "at": f.at, "size": f.size, "soundOnly": f.sound_only, "slow": !f.seen && f.began.elapsed() > Duration::from_millis(400),
            "hasSound": has_sound, "audio": f.tracks["audio"], "subs": f.tracks["sub"], "chapters": f.chapters, "speed": r.speed, "muted": r.muted, "volume": set.number("volume"),
            "loop": set.flag("loop_video"), "a": f.points.0, "b": f.points.1, "resumed": f.resumed, "cover": f.tracks["cover"],
        })
    }

    pub fn film_time(&self) -> Option<f64> {
        lock(&self.reel).now.as_ref().map(|f| f.at)
    }

    /// The arrows of the keyboard: true, when they moved within the film.
    pub fn arrow(&self, forward: bool, held: bool) -> bool {
        let film = {
            let r = lock(&self.reel);
            let Some(f) = r.now.as_ref().filter(|f| f.seen) else { return false };
            arrows::Film {
                live: f.live, length: f.length, position: f.at, ended: f.ended, looping: self.state.settings.flag("loop_video"),
                browsing: f.browsing.map(|b| b.elapsed().as_secs_f64()),
            }
        };
        if arrows::arrow(&film, forward, held) == Arrow::File {
            return false;
        }
        self.seek_by(if forward { STEP } else { -STEP });
        true
    }

    pub fn seek_by(&self, by: f64) {
        let mut r = lock(&self.reel);
        let r = &mut *r;
        let (Some(p), Some(f)) = (&r.player, r.now.as_mut()) else { return };
        f.browsing = None;
        if f.ended && by > 0.0 {
            return;
        }
        let to = (f.at + by).clamp(0.0, (f.length - TAIL).max(0.0));
        (f.at, f.ended) = (to, false);
        p.seek(to, true);
        if f.halted {
            p.set("pause", "no");
        }
    }

    /// Everything the controls of a film can do. False: there is no film, or the wish makes no sense.
    pub fn film_do(self: &Arc<Self>, what: &str, v: &Value) -> bool {
        let set = &self.state.settings;
        // these mean something without a film, too
        match what {
            "volume" => {
                let n = v.as_f64().unwrap_or(100.0).clamp(0.0, 100.0).round();
                set.set("volume", &json!(n as i64));
                let mut r = lock(&self.reel);
                r.muted &= n <= 0.0;
                if let Some(p) = &r.player {
                    p.set("volume", &n.to_string());
                    p.set("mute", if r.muted { "yes" } else { "no" });
                }
                drop(r);
                self.touched();
                self.bump();
                return true;
            }
            "mute" => {
                let mut r = lock(&self.reel);
                r.muted = v.as_bool().unwrap_or(!r.muted);
                if let Some(p) = &r.player {
                    p.set("mute", if r.muted { "yes" } else { "no" });
                }
                drop(r);
                self.touched();
                self.bump();
                return true;
            }
            "loop" => {
                let on = v.as_bool().unwrap_or(!set.flag("loop_video"));
                self.state.set("loop_video", &json!(on));
                let r = lock(&self.reel);
                if let (Some(p), Some(f)) = (&r.player, &r.now)
                    && !f.live
                {
                    p.set("loop-file", if on { "inf" } else { "no" });
                }
                drop(r);
                self.bump();
                return true;
            }
            "device" => {
                let name = v.as_str().unwrap_or("auto");
                set.set("audio_device", &json!(name));
                if let Some(p) = &lock(&self.reel).player {
                    p.set("audio-device", name);
                }
                self.bump();
                return true;
            }
            _ => {}
        }
        let mut guard = lock(&self.reel);
        let r = &mut *guard;
        let (Some(p), Some(f)) = (&r.player, r.now.as_mut()) else { return false };
        f.browsing = None;
        let n = v.as_f64();
        match what {
            "toggle" | "play" | "pause" => {
                let pause = match what {
                    "play" => false,
                    "pause" => true,
                    _ => !f.paused && !f.ended,
                };
                if !pause && (f.ended || f.paused && over(f.at, f.length)) {
                    (f.at, f.ended) = (0.0, false);
                    p.seek(0.0, true);
                }
                p.set("pause", if pause { "yes" } else { "no" });
                if pause {
                    let film = f.clone();
                    drop(guard);
                    self.keep_place(&film);
                }
            }
            // "drag": the bar is held and moves; "rest": it is held still; "seek": it was let go
            "rest" if !f.paused => {} // (it runs on under the finger)
            "seek" | "drag" | "rest" => {
                let to = n.unwrap_or(0.0).clamp(0.0, (f.length - TAIL).max(0.0));
                (f.at, f.ended) = (to, false);
                p.seek(to, what != "drag");
                if what == "seek" && f.halted {
                    p.set("pause", "no");
                }
            }
            "by" => {
                drop(guard);
                self.seek_by(n.unwrap_or(STEP));
            }
            "restart" => {
                (f.at, f.ended, f.resumed) = (0.0, false, None);
                p.seek(0.0, true);
                p.set("pause", "no");
            }
            "frame" => {
                (f.ended, f.halted) = (false, false);
                _ = p.command(&[if n.unwrap_or(1.0) < 0.0 { "frame-back-step" } else { "frame-step" }]);
            }
            "speed" => {
                let s = n.unwrap_or(1.0).clamp(SPEEDS[0], SPEEDS[8]);
                p.set("speed", &s.to_string());
                r.speed = s;
            }
            "faster" | "slower" => {
                let s = if what == "faster" { SPEEDS.iter().find(|s| **s > r.speed + 0.01) } else { SPEEDS.iter().rev().find(|s| **s < r.speed - 0.01) };
                let s = *s.unwrap_or(&r.speed);
                p.set("speed", &s.to_string());
                r.speed = s;
            }
            "audio" | "sub" => {
                let name = if what == "audio" { "aid" } else { "sid" };
                p.set(name, &v.as_i64().map_or("no".into(), |n| n.to_string()));
            }
            "next_audio" | "next_sub" => _ = p.command(&["cycle", if what == "next_audio" { "audio" } else { "sub" }]),
            "sub_delay" => _ = p.command(&["add", "sub-delay", &n.unwrap_or(0.0).to_string()]),
            "add_sub" => return v.as_str().is_some_and(|t| p.command(&["sub-add", t, "select"]).is_ok()),
            "chapter" => {
                f.ended = false;
                p.set("chapter", &n.unwrap_or(0.0).to_string());
                if f.halted {
                    p.set("pause", "no");
                }
            }
            // the first press sets the beginning, the second the end, the third takes both away
            "ab" => {
                let at = f.at;
                f.points = match f.points {
                    (None, _) => (Some(at), None),
                    (Some(a), None) if at > a + 0.1 => (Some(a), Some(at)),
                    _ => (None, None),
                };
                let text = |t: Option<f64>| t.map_or("no".to_string(), |t| t.to_string());
                p.set("ab-loop-a", &text(f.points.0));
                p.set("ab-loop-b", &text(f.points.1));
            }
            _ => return false,
        }
        self.bump();
        true
    }

    /// Any deliberate action ends the time in which the arrows still browse.
    pub fn touched(&self) {
        if let Some(f) = lock(&self.reel).now.as_mut() {
            f.browsing = None;
        }
    }

    pub fn audio_devices(&self) -> Value {
        lock(&self.reel).player.as_ref().and_then(|p| p.get("audio-device-list")).and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(json!([]))
    }

    /// The film is drawn as big as it is shown, a moment after the last change.
    pub fn film_size(&self) {
        let Some((id, at)) = lock(&self.session).now.as_ref().and_then(|n| n.view.as_ref()).map(|v| (v.id, v.at)) else { return };
        let mut r = lock(&self.reel);
        let r = &mut *r;
        let (Some(p), Some(f)) = (&r.player, r.now.as_mut()) else { return };
        let k = (MOST_EDGE / at.w.max(at.h).max(1.0)).min(1.0);
        let want = ((at.w * k).round() as u32, (at.h * k).round() as u32);
        if f.show == id && want != f.surface && want.0 > 0 {
            f.surface = want;
            p.resize(want.0, want.1);
        }
    }

    pub fn turn_film(&self, quarters: i32) {
        let r = lock(&self.reel);
        if let (Some(p), Some(_)) = (&r.player, &r.now) {
            let now = p.number("video-rotate").unwrap_or(0.0) as i32;
            p.set("video-rotate", &(now + quarters * 90).rem_euclid(360).to_string());
        }
    }

    /// The frame that is shown, in its own size and without subtitles.
    pub fn film_frame(&self, to: &Path) -> Result<(), String> {
        let r = lock(&self.reel);
        let p = r.player.as_ref().ok_or("no film")?;
        p.command(&["screenshot-to-file", &to.display().to_string(), "video"])
    }

    /// Where a film starts: where it was left, or at its beginning.
    pub fn film_from(&self, item: &Item) -> f64 {
        if !self.state.settings.flag("resume_video") {
            return 0.0;
        }
        lock(&self.state.resume).get(&item.path).map_or(0.0, |ms| ms as f64 / 1000.0)
    }

    /// What the player knows about the film that is open.
    pub fn film_details(&self) -> Value {
        let r = lock(&self.reel);
        let (Some(p), Some(f)) = (&r.player, &r.now) else { return Value::Null };
        let n = |k: &str| p.number(k);
        json!({
            "video": p.get("video-codec"), "videoFormat": p.get("video-format"), "size": f.size, "fps": n("container-fps"), "length": f.length, "videoRate": n("video-bitrate"), "hw": p.get("hwdec-current"),
            "audio": p.get("audio-codec"), "audioFormat": p.get("audio-codec-name"), "audioRate": n("audio-bitrate"), "channels": n("audio-params/channel-count"), "sampleRate": n("audio-params/samplerate"),
            "gamma": p.get("video-params/gamma"), "primaries": p.get("video-params/primaries"), "depth": p.get("video-params/pixelformat"), "container": p.get("file-format"),
        })
    }

    pub fn start_mode(&self) -> Mode {
        if self.state.settings.flag("view_fill") { Mode::Fill } else { Mode::Fit }
    }
}

/// mpv's list of tracks, as the menus need it.
fn tracks(all: &Value) -> Value {
    let list = all.as_array().cloned().unwrap_or_default();
    let of = |kind: &str| -> Vec<Value> {
        list.iter()
            .filter(|t| t["type"] == kind)
            .map(|t| {
                json!({ "id": t["id"], "lang": t["lang"], "title": t["title"], "codec": t["codec"], "channels": t["demux-channel-count"], "on": t["selected"], "external": t["external"] })
            })
            .collect()
    };
    let cover = list.iter().any(|t| t["type"] == "video" && t["albumart"] == true);
    json!({ "audio": of("audio"), "sub": of("sub"), "cover": cover })
}

fn chapters(all: &Value) -> Value {
    all.as_array().map(|l| l.iter().map(|c| json!({ "at": c["time"], "title": c["title"] })).collect()).unwrap_or(json!([]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn play_at_the_very_end_means_from_the_beginning() {
        assert!(over(43.0, 43.0) && over(42.9, 43.0) && over(43.0 - TAIL, 43.0));
        assert!(!over(42.5, 43.0) && !over(0.0, 43.0));
        // the length is not known yet, or the film is a blink
        assert!(!over(5.0, 0.0) && !over(0.5, 0.6));
    }

    #[test]
    fn the_tracks_of_the_player_become_menus() {
        let all = json!([
            { "id": 1, "type": "video", "selected": true, "albumart": false },
            { "id": 1, "type": "audio", "lang": "tur", "codec": "ac3", "demux-channel-count": 6, "selected": true },
            { "id": 2, "type": "audio", "lang": "eng", "codec": "aac", "selected": false },
            { "id": 1, "type": "sub", "lang": "tur", "title": "Forced", "external": true, "selected": false }
        ]);
        let t = tracks(&all);
        assert_eq!(t["audio"].as_array().unwrap().len(), 2);
        assert_eq!((&t["audio"][0]["lang"], &t["audio"][0]["channels"]), (&json!("tur"), &json!(6)));
        assert_eq!((&t["sub"][0]["title"], &t["cover"]), (&json!("Forced"), &json!(false)));
        assert_eq!(tracks(&Value::Null)["audio"], json!([]));
        assert_eq!(chapters(&json!([{ "time": 12.5, "title": "Bir" }])), json!([{ "at": 12.5, "title": "Bir" }]));
    }
}
