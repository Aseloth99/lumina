//! How the picture lies in the window: fit, fill, zoom, pan, and the way from one to the other. Everything in device pixels.
//!
//! The picture is fitted between the bars (the insets), but a zoomed one goes on behind them, under the glass. It can be
//! pushed until its edges come out from under the bars.

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Insets {
    pub left: f64,
    pub top: f64,
    pub right: f64,
    pub bottom: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    #[default]
    Fit,
    Fill,
    Free,
}

/// A point of the picture (px, py) is shown at (px * scale + x, py * scale + y).
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct View {
    pub scale: f64,
    pub x: f64,
    pub y: f64,
}

impl View {
    pub fn rect(&self, w: f64, h: f64) -> (f64, f64, f64, f64) {
        (self.x, self.y, w * self.scale, h * self.scale)
    }
}

const MOST: f64 = 64.0;
/// The time after which about two thirds of a zoom step are done.
const GLIDE: f64 = 0.055;
const FRICTION: f64 = 0.26;
/// Two places to stop at that lie closer together than this are one.
const APART: f64 = 1.04;
/// Slower than this (px/s) a throw is over.
const STILL: f64 = 12.0;

/// The slow movement of a slideshow.
struct Drift {
    from: View,
    to: View,
    gone: f64,
    time: f64,
}
/// How much bigger the picture is at its end.
const DRIFT: f64 = 1.085;

pub struct Camera {
    window: (f64, f64),
    insets: Insets,
    /// The picture's size as it stands (turned by the user's rotation).
    size: (f64, f64),
    mode: Mode,
    now: View,
    goal: View,
    speed: Option<(f64, f64)>,
    drift: Option<Drift>,
    /// Windows' "show animations" is off: everything happens at once.
    pub calm: bool,
}

impl Default for Camera {
    fn default() -> Self {
        Camera { window: (1.0, 1.0), insets: Insets::default(), size: (1.0, 1.0), mode: Mode::Fit, now: View::default(), goal: View::default(), speed: None, drift: None, calm: false }
    }
}

fn near(a: View, b: View) -> bool {
    (a.scale - b.scale).abs() <= b.scale * 1e-4 && (a.x - b.x).abs() < 0.3 && (a.y - b.y).abs() < 0.3
}

impl Camera {
    pub fn view(&self) -> View {
        self.now
    }

    pub fn goal(&self) -> View {
        self.goal
    }

    pub fn mode(&self) -> Mode {
        self.mode
    }

    /// Where the picture lies or is on its way to: fitted, filled, or a size of the user's own.
    pub fn place(&self) -> Mode {
        if self.mode == Mode::Free && self.goal.scale == self.fill_scale() { Mode::Fill } else { self.mode }
    }

    pub fn moving(&self) -> bool {
        self.speed.is_some() || self.drift.is_some() || self.now != self.goal
    }

    fn inner(&self) -> (f64, f64, f64, f64) {
        let i = self.insets;
        (i.left, i.top, (self.window.0 - i.left - i.right).max(1.0), (self.window.1 - i.top - i.bottom).max(1.0))
    }

    pub fn fit_scale(&self) -> f64 {
        let (_, _, w, h) = self.inner();
        (w / self.size.0).min(h / self.size.1)
    }

    pub fn fill_scale(&self) -> f64 {
        (self.window.0 / self.size.0).max(self.window.1 / self.size.1)
    }

    fn placed(&self, mode: Mode) -> View {
        let (l, t, w, h) = self.inner();
        match mode {
            Mode::Fill => {
                let scale = self.fill_scale();
                self.clamp(View { scale, x: (self.window.0 - self.size.0 * scale) / 2.0, y: (self.window.1 - self.size.1 * scale) / 2.0 })
            }
            _ => {
                let scale = self.fit_scale();
                View { scale, x: l + (w - self.size.0 * scale) / 2.0, y: t + (h - self.size.1 * scale) / 2.0 }
            }
        }
    }

    /// Smaller than the space: in its middle. Bigger: no gap opens between the picture and the space.
    fn clamp(&self, v: View) -> View {
        let (l, t, w, h) = self.inner();
        let axis = |at: f64, size: f64, from: f64, len: f64| {
            if size <= len + 0.5 { from + (len - size) / 2.0 } else { at.clamp(from + len - size, from) }
        };
        View { x: axis(v.x, self.size.0 * v.scale, l, w), y: axis(v.y, self.size.1 * v.scale, t, h), ..v }
    }

    fn go(&mut self, v: View, at_once: bool) {
        self.goal = v;
        (self.speed, self.drift) = (None, None);
        if at_once || self.calm {
            self.now = v;
        }
    }

    /// Another picture: it starts fitted or filled, without any movement.
    pub fn show(&mut self, w: f64, h: f64, mode: Mode) {
        self.drift = None;
        self.size = (w.max(1.0), h.max(1.0));
        self.mode = if mode == Mode::Free { Mode::Fit } else { mode };
        self.go(self.placed(self.mode), true);
    }

    /// The same picture with other dimensions (the full one after the quick one, or turned by a quarter).
    pub fn resize_picture(&mut self, w: f64, h: f64) {
        let k = self.size.0 / w.max(1.0);
        self.size = (w.max(1.0), h.max(1.0));
        if self.mode == Mode::Free {
            let same = |v: View| View { scale: v.scale * k, ..v };
            (self.now, self.goal) = (same(self.now), self.clamp(same(self.goal)));
        } else {
            self.go(self.placed(self.mode), true);
        }
    }

    /// Turned by a quarter: a zoomed picture keeps its size and turns around the middle.
    pub fn turn_picture(&mut self, w: f64, h: f64, clockwise: bool) {
        let (l, t, iw, ih) = self.inner();
        let (mx, my) = (l + iw / 2.0, t + ih / 2.0);
        let (px, py) = ((mx - self.goal.x) / self.goal.scale, (my - self.goal.y) / self.goal.scale);
        let (old_w, old_h) = self.size;
        self.size = (w.max(1.0), h.max(1.0));
        if self.mode == Mode::Free {
            let (qx, qy) = if clockwise { (old_h - py, px) } else { (py, old_w - px) };
            self.go(self.clamp(View { x: mx - qx * self.goal.scale, y: my - qy * self.goal.scale, ..self.goal }), true);
        } else {
            self.go(self.placed(self.mode), true);
        }
    }

    /// The window or its bars changed: a fitted picture follows, a zoomed one keeps its middle.
    pub fn set_space(&mut self, w: f64, h: f64, insets: Insets, glide: bool) {
        let old = self.window;
        self.window = (w.max(1.0), h.max(1.0));
        self.insets = insets;
        let v = match self.mode {
            Mode::Free => self.clamp(View { x: self.goal.x + (self.window.0 - old.0) / 2.0, y: self.goal.y + (self.window.1 - old.1) / 2.0, ..self.goal }),
            m => self.placed(m),
        };
        self.go(v, !glide);
    }

    pub fn set_mode(&mut self, mode: Mode) {
        if mode != Mode::Free {
            self.mode = mode;
            self.go(self.placed(mode), false);
        }
    }

    pub fn limits(&self) -> (f64, f64) {
        (self.fit_scale().min(1.0), MOST.max(self.fit_scale() * 8.0))
    }

    /// The places a zoom stops at when passing by: fitted, real pixels, filled.
    fn stops(&self) -> impl Iterator<Item = f64> {
        let (fit, fill) = (self.fit_scale(), self.fill_scale());
        let apart = |a: f64, b: f64| a.max(b) / a.min(b) > APART;
        [Some(1.0), Some(fit).filter(|s| apart(*s, 1.0)), Some(fill).filter(|s| apart(*s, 1.0) && apart(*s, fit))].into_iter().flatten()
    }

    /// `factor` around a point of the window; None: around the middle.
    pub fn zoom(&mut self, factor: f64, at: Option<(f64, f64)>) {
        let old = self.goal.scale;
        let to = old * factor;
        let passed = self.stops().filter(|s| (old < s * 0.999 && to > *s) || (old > s * 1.001 && to < *s));
        // the first one on the way
        match passed.min_by(|a, b| (a / old).ln().abs().total_cmp(&(b / old).ln().abs())) {
            Some(s) if s == self.fit_scale() => self.set_mode(Mode::Fit),
            Some(s) => self.zoom_to(s, at),
            None => self.zoom_to(to, at),
        }
    }

    pub fn zoom_to(&mut self, scale: f64, at: Option<(f64, f64)>) {
        let (least, most) = self.limits();
        let fit = self.fit_scale();
        if scale < self.goal.scale && scale <= fit * 1.001 && fit <= 1.0 || scale < least {
            return self.set_mode(Mode::Fit);
        }
        let scale = scale.clamp(least, most);
        let (l, t, w, h) = self.inner();
        let (ax, ay) = at.unwrap_or((l + w / 2.0, t + h / 2.0));
        // the point under the pointer stays under the pointer, measured on what is really shown now
        let (px, py) = ((ax - self.now.x) / self.now.scale, (ay - self.now.y) / self.now.scale);
        self.mode = Mode::Free;
        let mut v = self.clamp(View { scale, x: ax - px * scale, y: ay - py * scale });
        if scale == self.fill_scale() {
            // the side that just fits lies from edge to edge of the window, not shifted under a bar
            let middle = |at: f64, size: f64, len: f64| if size <= len + 0.5 { (len - size) / 2.0 } else { at };
            v = View { x: middle(v.x, self.size.0 * scale, self.window.0), y: middle(v.y, self.size.1 * scale, self.window.1), ..v };
        }
        self.go(v, false);
    }

    /// By hand: the picture sticks to the pointer.
    pub fn pan(&mut self, dx: f64, dy: f64) {
        let v = self.clamp(View { x: self.goal.x + dx, y: self.goal.y + dy, ..self.goal });
        // a zoom under way goes on, the hand only shifts it
        let (mx, my) = (v.x - self.goal.x, v.y - self.goal.y);
        if (mx, my) != (0.0, 0.0) && self.mode == Mode::Fit {
            self.mode = Mode::Free;
        }
        self.goal = v;
        (self.speed, self.drift) = (None, None);
        self.now.x += mx;
        self.now.y += my;
    }

    /// The hand let go while moving (px/s).
    pub fn throw(&mut self, vx: f64, vy: f64) {
        if !self.calm && self.can_pan() && vx.hypot(vy) > 80.0 {
            self.speed = Some((vx, vy));
        }
    }

    pub fn stop(&mut self) {
        (self.speed, self.drift) = (None, None);
    }

    /// The picture grows and wanders a little for so many seconds. `way`: into which corner.
    pub fn drift(&mut self, seconds: f64, way: u32) {
        if self.calm || seconds <= 0.0 {
            return;
        }
        let (a, scale) = (self.goal, self.goal.scale * DRIFT);
        let (w, h) = (self.size.0 * a.scale * (DRIFT - 1.0), self.size.1 * a.scale * (DRIFT - 1.0));
        let share = |on: bool| if on { 0.85 } else { 0.15 };
        let to = View { scale, x: a.x - w * share(way & 1 == 1), y: a.y - h * share(way & 2 == 2) };
        self.now = a;
        self.speed = None;
        self.drift = Some(Drift { from: a, to, gone: 0.0, time: seconds });
    }

    pub fn can_pan(&self) -> bool {
        let (_, _, w, h) = self.inner();
        self.size.0 * self.goal.scale > w + 0.5 || self.size.1 * self.goal.scale > h + 0.5
    }

    /// `dt` seconds later. True: it still moves.
    pub fn tick(&mut self, dt: f64) -> bool {
        if let Some(d) = self.drift.as_mut() {
            d.gone += dt;
            let t = (d.gone / d.time).min(1.0);
            // it starts and ends softly
            let u = t - (std::f64::consts::TAU * t).sin() / std::f64::consts::TAU * 0.35;
            let mix = |a: f64, b: f64| a + (b - a) * u;
            self.now = View { scale: mix(d.from.scale, d.to.scale), x: mix(d.from.x, d.to.x), y: mix(d.from.y, d.to.y) };
            self.goal = self.now;
            if t >= 1.0 {
                self.drift = None;
            }
            return self.moving();
        }
        if let Some((vx, vy)) = self.speed {
            let slow = (-dt / FRICTION).exp();
            let way = FRICTION * (1.0 - slow);
            let before = self.goal;
            let v = self.clamp(View { x: before.x + vx * way, y: before.y + vy * way, ..before });
            let hit = |moved: f64, speed: f64| if (moved - speed * way).abs() > 0.01 { 0.0 } else { speed * slow };
            let next = (hit(v.x - before.x, vx), hit(v.y - before.y, vy));
            self.now.x += v.x - before.x;
            self.now.y += v.y - before.y;
            self.goal = v;
            self.speed = (next.0.hypot(next.1) > STILL).then_some(next);
        }
        if self.now != self.goal {
            let k = 1.0 - (-dt / GLIDE).exp();
            let (a, b) = (self.now, self.goal);
            let scale = a.scale * (b.scale / a.scale).powf(k);
            // along the scale, not along the time: so the point under the pointer really does not move
            let u = if (b.scale - a.scale).abs() > a.scale * 1e-6 { (scale - a.scale) / (b.scale - a.scale) } else { k };
            self.now = View { scale, x: a.x + (b.x - a.x) * u, y: a.y + (b.y - a.y) * u };
            if near(self.now, b) {
                self.now = b;
            }
        }
        self.moving()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cam(w: f64, h: f64) -> Camera {
        let mut c = Camera::default();
        c.set_space(1000.0, 800.0, Insets { top: 50.0, bottom: 100.0, ..Default::default() }, false);
        c.show(w, h, Mode::Fit);
        c
    }

    fn settle(c: &mut Camera) {
        for _ in 0..2000 {
            if !c.tick(1.0 / 144.0) {
                return;
            }
        }
        panic!("it never stands still");
    }

    #[test]
    fn a_picture_is_fitted_between_the_bars() {
        let c = cam(4000.0, 2000.0);
        assert_eq!(c.view().scale, 0.25);
        assert_eq!(c.view().rect(4000.0, 2000.0), (0.0, 50.0 + 75.0, 1000.0, 500.0));
        // a small one is made bigger
        assert_eq!(cam(100.0, 100.0).view().scale, 6.5);
    }

    #[test]
    fn a_zoomed_picture_turns_around_the_middle() {
        let mut c = cam(4000.0, 2000.0);
        c.zoom_to(1.0, Some((100.0, 300.0)));
        settle(&mut c);
        let mid = |v: View| ((500.0 - v.x) / v.scale, (375.0 - v.y) / v.scale);
        let (x, y) = mid(c.view());
        c.turn_picture(2000.0, 4000.0, true);
        let (qx, qy) = mid(c.view());
        assert!((qx - (2000.0 - y)).abs() < 0.01 && (qy - x).abs() < 0.01 && c.view().scale == 1.0, "{x},{y} -> {qx},{qy}");
        c.turn_picture(4000.0, 2000.0, false);
        let back = mid(c.view());
        assert!((back.0 - x).abs() < 0.01 && (back.1 - y).abs() < 0.01, "{back:?}");
    }

    #[test]
    fn a_drift_grows_slowly_and_any_hand_ends_it() {
        let mut c = cam(4000.0, 2000.0);
        c.drift(2.0, 3);
        assert!(c.moving());
        let mut last = c.view().scale;
        for _ in 0..287 {
            c.tick(1.0 / 144.0);
            let s = c.view().scale;
            assert!(s >= last && s - last < 0.25 * 0.001, "{last} -> {s}");
            last = s;
        }
        settle(&mut c);
        assert!((c.view().scale / 0.25 - DRIFT).abs() < 1e-9);
        // the lower right corner stays in sight
        let (x, _, w, _) = c.view().rect(4000.0, 2000.0);
        assert!(x < -60.0 && x + w > 1000.0 && x + w < 1020.0, "{x} {w}");
        c.show(4000.0, 2000.0, Mode::Fit);
        c.drift(5.0, 0);
        c.tick(0.5);
        c.set_mode(Mode::Fit);
        settle(&mut c);
        assert_eq!(c.view().scale, 0.25);
        c.calm = true;
        c.drift(5.0, 0);
        assert!(!c.moving());
    }

    #[test]
    fn fill_covers_the_whole_window() {
        let mut c = cam(4000.0, 2000.0);
        c.set_mode(Mode::Fill);
        settle(&mut c);
        let (x, y, w, h) = c.view().rect(4000.0, 2000.0);
        assert!((h - 800.0).abs() < 1e-6 && y.abs() < 1e-6 && x < 0.0 && x + w > 1000.0);
    }

    #[test]
    fn the_point_under_the_pointer_stays() {
        let mut c = cam(4000.0, 2000.0);
        let at = (300.0, 300.0);
        let point = |v: View| ((at.0 - v.x) / v.scale, (at.1 - v.y) / v.scale);
        // big enough on both sides, so that no edge interferes
        c.zoom_to(1.0, Some(at));
        settle(&mut c);
        let p = point(c.view());
        c.zoom(3.0, Some(at));
        while c.tick(0.01) {
            let q = point(c.view());
            assert!((q.0 - p.0).abs() < 0.2 && (q.1 - p.1).abs() < 0.2, "{p:?} {q:?}");
        }
        assert_eq!(c.view().scale, 3.0);
    }

    #[test]
    fn zooming_stops_at_real_pixels_and_falls_back_to_fit() {
        let mut c = cam(4000.0, 2000.0);
        for _ in 0..9 {
            c.zoom(1.18, None);
        }
        assert_eq!(c.goal().scale, 1.0);
        c.zoom(1.18, None);
        assert!((c.goal().scale - 1.18).abs() < 1e-9);
        for _ in 0..12 {
            c.zoom(1.0 / 1.18, None);
        }
        assert_eq!((c.mode(), c.goal().scale), (Mode::Fit, 0.25));
        for _ in 0..100 {
            c.zoom(1.5, None);
        }
        assert_eq!(c.goal().scale, 64.0);
    }

    #[test]
    fn zooming_stops_where_the_window_is_filled() {
        let mut c = cam(4000.0, 2000.0);
        assert_eq!(c.place(), Mode::Fit);
        // near a corner, where the pointer would pull the picture away from an edge
        let at = Some((30.0, 60.0));
        c.zoom(1.18, at);
        assert_eq!(c.place(), Mode::Free);
        c.zoom(1.5, at);
        assert_eq!((c.place(), c.goal().scale), (Mode::Fill, 0.4));
        settle(&mut c);
        let (x, y, w, h) = c.view().rect(4000.0, 2000.0);
        assert!(y.abs() < 1e-6 && (h - 800.0).abs() < 1e-6 && x <= 0.0 && x + w >= 1000.0, "{x} {y} {w} {h}");
        // the next step goes on, and the way back stops there too
        c.zoom(1.18, at);
        assert_eq!(c.place(), Mode::Free);
        c.zoom(0.5, at);
        assert_eq!((c.place(), c.goal().scale), (Mode::Fill, 0.4));
        c.zoom(0.1, at);
        assert_eq!((c.place(), c.goal().scale), (Mode::Fit, 0.25));
    }

    #[test]
    fn steps_of_a_touch_pad_pass_every_stop() {
        let mut c = cam(4000.0, 2000.0);
        let mut seen = vec![c.place()];
        for _ in 0..400 {
            c.zoom(1.004, None);
            if *seen.last().unwrap() != c.place() {
                seen.push(c.place());
            }
        }
        assert_eq!(seen, [Mode::Fit, Mode::Free, Mode::Fill, Mode::Free]);
        assert!(c.goal().scale > 1.0);
    }

    #[test]
    fn a_small_picture_stops_where_it_fits_too() {
        let mut c = cam(100.0, 100.0);
        c.zoom_to(1.0, None);
        assert_eq!(c.place(), Mode::Free);
        c.zoom(50.0, None);
        assert_eq!((c.place(), c.goal().scale), (Mode::Fit, 6.5));
        c.zoom(50.0, None);
        assert_eq!((c.place(), c.goal().scale), (Mode::Fill, 10.0));
        c.zoom(0.2, None);
        assert_eq!((c.place(), c.goal().scale), (Mode::Fit, 6.5));
    }

    #[test]
    fn stops_that_lie_close_together_are_one() {
        // as wide as the space between the bars, almost: fitted and filled are nearly the same
        let mut c = Camera::default();
        c.set_space(1000.0, 800.0, Insets { top: 8.0, bottom: 8.0, ..Default::default() }, false);
        c.show(4000.0, 3200.0, Mode::Fit);
        assert!((c.fill_scale() / c.fit_scale()) < APART);
        c.zoom(1.18, None);
        assert_eq!(c.place(), Mode::Free);
        assert!((c.goal().scale / c.fit_scale() - 1.18).abs() < 1e-9);
    }

    #[test]
    fn a_small_picture_can_go_down_to_its_real_size() {
        let mut c = cam(100.0, 100.0);
        c.zoom(0.5, None);
        assert_eq!((c.mode(), c.goal().scale), (Mode::Free, 3.25));
        c.zoom(0.1, None);
        assert_eq!(c.goal().scale, 1.0);
        c.zoom(0.5, None);
        assert_eq!((c.mode(), c.goal().scale), (Mode::Fit, 6.5));
    }

    #[test]
    fn no_gap_opens_while_panning() {
        let mut c = cam(4000.0, 2000.0);
        c.zoom_to(1.0, None);
        settle(&mut c);
        c.pan(1e6, 1e6);
        assert_eq!((c.view().x, c.view().y), (0.0, 50.0));
        c.pan(-1e6, -1e6);
        assert_eq!((c.view().x + 4000.0, c.view().y + 2000.0), (1000.0, 700.0));
        // fitted: nothing to pan
        let mut c = cam(4000.0, 2000.0);
        c.pan(50.0, 50.0);
        assert_eq!(c.mode(), Mode::Fit);
        assert!(!c.can_pan());
    }

    #[test]
    fn a_throw_runs_out_and_stops_at_the_edge() {
        let mut c = cam(4000.0, 2000.0);
        c.zoom_to(1.0, None);
        settle(&mut c);
        let x = c.view().x;
        c.throw(-1000.0, 0.0);
        assert!(c.moving());
        settle(&mut c);
        let way = x - c.view().x;
        assert!((220.0..265.0).contains(&way), "{way}");
        c.throw(1e5, 0.0);
        settle(&mut c);
        assert_eq!(c.view().x, 0.0);
    }

    #[test]
    fn the_window_changes_but_a_zoom_the_user_made_stays() {
        let mut c = cam(4000.0, 2000.0);
        c.zoom_to(2.0, None);
        settle(&mut c);
        let middle = |c: &Camera, w: f64| (w / 2.0 - c.view().x) / c.view().scale;
        let m = middle(&c, 1000.0);
        c.set_space(1400.0, 900.0, Insets { top: 50.0, bottom: 100.0, ..Default::default() }, false);
        assert_eq!(c.view().scale, 2.0);
        assert!((middle(&c, 1400.0) - m).abs() < 1e-6);
        c.set_mode(Mode::Fit);
        settle(&mut c);
        c.set_space(500.0, 900.0, Insets::default(), false);
        assert_eq!(c.view().scale, 0.125);
    }

    #[test]
    fn the_full_picture_replaces_the_quick_one_without_a_jump() {
        let mut c = cam(1000.0, 500.0);
        let r = c.view().rect(1000.0, 500.0);
        c.resize_picture(4000.0, 2000.0);
        assert_eq!(c.view().rect(4000.0, 2000.0), r);
        let mut c = cam(1000.0, 500.0);
        c.zoom_to(3.0, Some((100.0, 200.0)));
        settle(&mut c);
        let r = c.view().rect(1000.0, 500.0);
        c.resize_picture(4000.0, 2000.0);
        assert_eq!(c.view().rect(4000.0, 2000.0), r);
    }

    #[test]
    fn without_animations_everything_happens_at_once() {
        let mut c = cam(4000.0, 2000.0);
        c.calm = true;
        c.zoom(2.0, None);
        assert_eq!(c.view(), c.goal());
        assert!(!c.moving());
        c.throw(900.0, 0.0);
        assert!(!c.moving());
    }
}
