//! How she moves: a loose cloud of points that gathers into a sphere while she thinks.
//!
//! Plain numbers, no GTK: `Figure` is what she is doing now, moved on by the time that passed, and
//! `dots` is the picture of it at one size. The widget that draws them is in orb.rs. What each state
//! looks like, and for how long, is in docs/app-mode-design.md, part 3.

use std::f64::consts::{FRAC_PI_2, PI, TAU};
use std::time::Duration;

use crate::overlay::{self, Colour};

/// Seconds she takes to come and to go.
pub const ARRIVE: f64 = 0.9;
pub const LEAVE: f64 = 0.35;
/// Each point starts up to this much later than the first when she comes.
const ARRIVE_SPREAD: f64 = 0.35;

const GATHER: f64 = 0.5;
const LOOSEN: f64 = 0.9;
const TURN: f64 = 0.35;
const BETWEEN: f64 = 0.09;
const REST: f64 = 0.8;
const SINK: f64 = 0.5;
const PULSE: f64 = 0.28;
const RECOLOUR: f64 = 0.4;
/// How strong a typed key's pulse is beside a spoken word's.
const KEY: f64 = 0.55;
/// The longest step she takes at once: after a long pause she goes on from where she was.
const STEP: f64 = 0.2;

/// Between two pictures while she moves.
pub const MOVING: Duration = Duration::from_millis(33);
const CALM: Duration = Duration::from_millis(100);

const COUNTS: [usize; 4] = [60, 130, 280, 420];
const TILT: f64 = 0.42;

type Point = [f64; 3];

/// How lively she is.
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub enum Mood {
    #[default]
    Calm,
    Listening,
    Thinking,
    Speaking,
    Trouble,
}

/// Where one orb is in coming and going: the seconds since it began.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Presence {
    Here,
    Arriving(f64),
    Leaving(f64),
}

/// One dot, in pixels of a square of the asked size. `light`: drawn in the lighter tint.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Dot {
    pub x: f64,
    pub y: f64,
    pub radius: f64,
    pub alpha: f64,
    pub light: bool,
}

/// A quarter turn of one of the three layers along an axis.
#[derive(Clone, Copy, PartialEq, Debug)]
struct Turn {
    axis: usize,
    layer: usize,
    back: bool,
}

/// The turns of one thought, and how far along they are (`at` past the last one: the rest after them).
struct Turning {
    row: Vec<Turn>,
    at: usize,
    spent: f64,
    /// The turn at `at` has ended and is in the points already.
    kept: bool,
}

/// What the picture is made from, whether she moves or stands still.
struct Look {
    form: f64,
    turn: Option<(Turn, f64)>,
    level: f64,
    swell: f64,
    sink: f64,
}

pub struct Figure {
    mood: Mood,
    still: bool,
    /// Her own time, in seconds (f64: f32 gets coarse after some days).
    time: f64,
    /// The sphere's slow turning, in radians.
    yaw: f64,
    /// 0 is the cloud, 1 the sphere.
    form: f64,
    turning: Option<Turning>,
    thoughts: i32,
    sink: f64,
    pulse: f64,
    level: f64,
    from: (f32, f32, f32),
    wanted: (f32, f32, f32),
    /// How far the colour has come from `from` to `wanted`.
    arrived: f64,
    /// The points on the sphere, a set for each count: a turn that ended is in all of them.
    sets: [Vec<Point>; 4],
}

fn which(size: i32) -> usize {
    match size {
        ..48 => 0,
        48..100 => 1,
        100..175 => 2,
        _ => 3,
    }
}

/// How many dots she has at this size.
#[cfg(test)]
pub fn count(size: i32) -> usize {
    COUNTS[which(size)]
}

fn hash(x: i32, y: i32) -> f64 {
    let mut n = (x as u32).wrapping_mul(374_761_393) ^ (y as u32).wrapping_mul(668_265_263);
    n = (n ^ (n >> 13)).wrapping_mul(1_274_126_177);
    f64::from((n ^ (n >> 16)) & 0xffff) / 65535.0
}

fn in_out(t: f64) -> f64 {
    if t < 0.5 { 4.0 * t * t * t } else { 1.0 - (2.0 - 2.0 * t).powi(3) / 2.0 }
}

fn out(t: f64) -> f64 {
    1.0 - (1.0 - t).powi(4)
}

/// Points spread evenly over a sphere, along a spiral from one pole to the other.
fn sphere(n: usize) -> Vec<Point> {
    let place = |i: usize| {
        let y = 1.0 - 2.0 * (i as f64 + 0.5) / n as f64;
        let (around, angle) = ((1.0 - y * y).sqrt(), i as f64 * 2.39996);
        [around * angle.cos(), y, around * angle.sin()]
    };
    (0..n).map(place).collect()
}

fn turned(p: Point, axis: usize, angle: f64) -> Point {
    let (i, j, (sin, cos)) = ((axis + 1) % 3, (axis + 2) % 3, angle.sin_cos());
    let mut to = p;
    to[i] = p[i] * cos - p[j] * sin;
    to[j] = p[i] * sin + p[j] * cos;
    to
}

impl Turn {
    fn has(self, p: &Point) -> bool {
        let at = p[self.axis];
        self.layer == if at <= -1.0 / 3.0 { 0 } else if at <= 1.0 / 3.0 { 1 } else { 2 }
    }

    fn angle(self, share: f64) -> f64 {
        FRAC_PI_2 * share * if self.back { -1.0 } else { 1.0 }
    }
}

/// The turns of the `nth` thought: two to four, never two in a row about the same axis.
fn thought(nth: i32) -> Vec<Turn> {
    let pick = |i: i32, k: i32, of: f64| (hash(nth * 7 + i, k) * of).min(of - 1.0) as usize;
    let mut row: Vec<Turn> = Vec::new();
    for i in 0..2 + pick(0, 9, 3.0) as i32 {
        let mut axis = pick(i, 1, 3.0);
        if row.last().is_some_and(|before| before.axis == axis) {
            axis = (axis + 1) % 3;
        }
        row.push(Turn { axis, layer: pick(i, 2, 3.0), back: hash(nth * 7 + i, 3) < 0.5 });
    }
    row
}

/// Towards 1 or back to 0, over so many seconds.
fn step(value: f64, up: bool, passed: f64, over: f64) -> f64 {
    (value + if up { passed / over } else { -passed / over }).clamp(0.0, 1.0)
}

impl Figure {
    pub fn new() -> Figure {
        let colour = Colour::default().rgb();
        Figure {
            mood: Mood::default(),
            still: false,
            time: 0.0,
            yaw: 0.6,
            form: 0.0,
            turning: None,
            thoughts: 0,
            sink: 0.0,
            pulse: 0.0,
            level: 0.0,
            from: colour,
            wanted: colour,
            arrived: 1.0,
            sets: COUNTS.map(sphere),
        }
    }

    pub fn advance(&mut self, seconds: f64) {
        if self.still {
            return;
        }
        let passed = if seconds.is_finite() { seconds.clamp(0.0, STEP) } else { 0.0 };
        self.time += passed;
        let around = match self.mood {
            Mood::Calm => 60.0,
            Mood::Listening | Mood::Speaking => 30.0,
            Mood::Thinking => 14.0,
            Mood::Trouble => f64::INFINITY,
        };
        self.yaw = (self.yaw + passed / around * TAU) % TAU;
        let thinking = self.mood == Mood::Thinking;
        if thinking || self.turning.is_none() {
            self.form = step(self.form, thinking, passed, if thinking { GATHER } else { LOOSEN });
        }
        self.turn(passed);
        self.sink = step(self.sink, self.mood == Mood::Trouble, passed, SINK);
        self.pulse = step(self.pulse, false, passed, PULSE);
        self.arrived = step(self.arrived, true, passed, RECOLOUR);
    }

    fn turn(&mut self, passed: f64) {
        let thinking = self.mood == Mood::Thinking;
        let Some(turning) = self.turning.as_mut() else {
            if thinking && self.form >= 1.0 {
                self.turning = Some(Turning { row: thought(self.thoughts), at: 0, spent: 0.0, kept: false });
                self.thoughts = (self.thoughts + 1) % 10_000;
            }
            return;
        };
        turning.spent += passed;
        let now = turning.row.get(turning.at).copied();
        if let Some(turn) = now.filter(|_| turning.spent >= TURN && !turning.kept) {
            turning.kept = true;
            for p in self.sets.iter_mut().flatten().filter(|p| turn.has(p)) {
                *p = turned(*p, turn.axis, turn.angle(1.0));
            }
        }
        let over = match now {
            Some(_) if !turning.kept => false,
            Some(_) if thinking && turning.spent >= TURN + BETWEEN => {
                (turning.at, turning.spent, turning.kept) = (turning.at + 1, 0.0, false);
                false
            }
            Some(_) => !thinking,
            None => !thinking || turning.spent >= REST,
        };
        if over {
            self.turning = None;
        }
    }

    pub fn set_mood(&mut self, mood: Mood) {
        self.mood = mood;
        self.settle();
    }

    pub fn set_colour(&mut self, colour: Colour) {
        if colour.rgb() != self.wanted {
            (self.from, self.wanted, self.arrived) = (self.colour(), colour.rgb(), 0.0);
        }
        self.settle();
    }

    /// Less motion: one standing picture for each state.
    pub fn set_still(&mut self, still: bool) {
        self.still = still;
        self.settle();
    }

    /// While she stands still nothing is on its way: full motion goes on from how things are then.
    fn settle(&mut self) {
        if self.still {
            self.form = if self.mood == Mood::Thinking { 1.0 } else { 0.0 };
            self.sink = if self.mood == Mood::Trouble { 1.0 } else { 0.0 };
            (self.turning, self.pulse, self.arrived) = (None, 0.0, 1.0);
        }
    }

    pub fn is_still(&self) -> bool {
        self.still
    }

    /// How strongly the user's voice stands out, 0 to 1. Shown only while she listens.
    pub fn set_level(&mut self, level: f32) {
        self.level = if level.is_finite() { f64::from(level.clamp(0.0, 1.0)) } else { 0.0 };
    }

    /// A word was just spoken.
    pub fn word(&mut self) {
        if !self.still {
            self.pulse = 1.0;
        }
    }

    /// A key was typed: a small pulse, never less than there is.
    pub fn typed(&mut self) {
        if !self.still {
            self.pulse = self.pulse.max(KEY);
        }
    }

    pub fn colour(&self) -> (f32, f32, f32) {
        if self.still || self.arrived >= 1.0 { self.wanted } else { overlay::mixed(self.from, self.wanted, self.arrived as f32) }
    }

    /// How long until the next picture is due. None: nothing will change until she is told something.
    pub fn pace(&self) -> Option<Duration> {
        if self.still {
            return None;
        }
        let sunk = if self.mood == Mood::Trouble { 1.0 } else { 0.0 };
        let busy = matches!(self.mood, Mood::Thinking | Mood::Speaking) || (self.mood == Mood::Listening && self.level > 0.0);
        if busy || self.form > 0.0 || self.turning.is_some() || self.pulse > 0.0 || self.sink != sunk || self.arrived < 1.0 {
            Some(MOVING)
        } else if self.mood == Mood::Trouble {
            None
        } else {
            Some(CALM)
        }
    }

    fn look(&self) -> Look {
        let listening = self.mood == Mood::Listening;
        if self.still {
            let thinking = self.mood == Mood::Thinking;
            return Look {
                form: if thinking { 1.0 } else { 0.0 },
                turn: thinking.then_some((Turn { axis: 1, layer: 2, back: false }, 0.27)),
                level: if listening { 0.5 } else { 0.0 },
                swell: if self.mood == Mood::Speaking { 0.35 } else { 0.0 },
                sink: if self.mood == Mood::Trouble { 1.0 } else { 0.0 },
            };
        }
        let turn = self.turning.as_ref().filter(|turning| !turning.kept).and_then(|turning| {
            let turn = turning.row.get(turning.at)?;
            Some((*turn, in_out((turning.spent / TURN).min(1.0))))
        });
        Look {
            form: in_out(self.form),
            turn,
            level: if listening { self.level } else { 0.0 },
            swell: self.pulse * self.pulse,
            sink: out(self.sink),
        }
    }

    /// The dark shade behind her: how strong it is, and how far it has sunk with her (both 0 to 1).
    pub fn shade(&self, presence: Presence) -> (f64, f64) {
        let strength = match presence {
            _ if self.still => 1.0,
            Presence::Here => 1.0,
            Presence::Arriving(seconds) => out((seconds / ARRIVE).clamp(0.0, 1.0)),
            Presence::Leaving(seconds) => 1.0 - (seconds / LEAVE).clamp(0.0, 1.0),
        };
        (strength, self.look().sink)
    }

    /// Her picture at this size, the far dots first.
    pub fn dots(&self, size: i32, presence: Presence) -> Vec<Dot> {
        let look = self.look();
        let presence = if self.still { Presence::Here } else { presence };
        let side = f64::from(size);
        let lift = look.turn.map_or(0.0, |(_, share)| (PI * share).sin());
        let mut found: Vec<(f64, Dot)> = Vec::with_capacity(COUNTS[which(size)]);
        for (i, home) in self.sets[which(size)].iter().enumerate() {
            let h = |k: i32| hash(i as i32, k);
            let (mut p, mut raised) = (*home, 0.0);
            if let Some((turn, share)) = look.turn {
                if turn.has(&p) {
                    p = turned(p, turn.axis, turn.angle(share));
                    raised = lift;
                } else {
                    // The others stand a little apart, so that the cut is seen.
                    let middle = (turn.layer as f64 - 1.0) * 2.0 / 3.0;
                    p[turn.axis] += 0.13 * lift * (p[turn.axis] - middle).signum();
                }
            }
            let mut p = turned(turned(p, 1, self.yaw), 0, TILT);
            let loose = 1.0 - look.form;
            if loose > 0.0 {
                // A path and phases of its own for every point: with shared ones the cloud clumps.
                let wave = |k: i32| (self.time * (0.28 + 0.22 * h(k)) + h(k + 20) * TAU).sin();
                let (far, (sin, cos)) = (h(7).sqrt(), (h(8) * TAU).sin_cos());
                let flat = [far * cos + 0.2 * wave(10) + 0.1 * wave(11), far * sin + 0.2 * wave(12) + 0.1 * wave(13)];
                let deep = 0.55 * wave(14) + 0.4 * wave(15);
                p = [
                    p[0] * (look.form + 0.35 * loose) + flat[0] * 0.75 * loose,
                    p[1] * (look.form + 0.35 * loose) + flat[1] * 0.75 * loose,
                    p[2] * look.form + deep * loose,
                ];
            }
            let near = (p[2] + 1.0) / 2.0;
            let mut away = (1.0 + 0.04 * raised) * (1.0 + 0.07 * look.swell);
            away *= 1.0 + look.level * 0.16 * (5.0 * p[0] + 7.7 * self.time).sin().max(0.0) * (0.4 + 0.6 * near);
            let mut alpha = (0.14 + 0.86 * near * near) * (1.0 + 0.3 * look.swell) * (1.0 - 0.4 * look.sink) + 0.25 * raised;
            if size < 48 && p[2] < -0.1 {
                alpha *= 0.35;
            }
            p[0] *= 1.0 + 0.12 * look.sink;
            p[1] = p[1] * (1.0 - 0.62 * look.sink) + 0.62 * look.sink;
            match presence {
                Presence::Here => {}
                Presence::Arriving(seconds) => {
                    let share = out(((seconds - ARRIVE_SPREAD * h(6)) / (ARRIVE - ARRIVE_SPREAD)).clamp(0.0, 1.0));
                    away *= 1.0 + 0.45 * (1.0 - share);
                    alpha *= share;
                }
                Presence::Leaving(seconds) => {
                    let share = (seconds / LEAVE).clamp(0.0, 1.0);
                    away *= 1.0 + 0.3 * share * share;
                    alpha *= 1.0 - share;
                }
            }
            let scale = 0.37 * (1.0 + 0.1 * p[2]) * away;
            let (x, y) = (p[0] * scale, p[1] * scale);
            // Far out the way gets shorter and shorter: nothing is cut at the edge of her square.
            let r = x.hypot(y);
            let held = if r > 0.40 { (0.40 + 0.05 * ((r - 0.40) / 0.05).tanh()) / r } else { 1.0 };
            let dot = Dot {
                x: side * (0.5 + x * held),
                y: side * (0.5 + y * held),
                radius: (0.52 + 0.45 * side / 200.0) * (0.6 + 1.35 * near) * (1.0 + 0.25 * look.swell + 0.2 * raised),
                alpha: alpha.clamp(0.0, 1.0),
                light: look.sink == 0.0 && (near > 0.86 || (raised > 0.35 && near > 0.72)),
            };
            found.push((p[2], dot));
        }
        found.sort_by(|a, b| a.0.total_cmp(&b.0));
        found.into_iter().map(|(_, dot)| dot).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(figure: &mut Figure, seconds: f64) {
        let mut gone = 0.0;
        while gone < seconds {
            figure.advance(0.033);
            gone += 0.033;
        }
    }

    /// The farthest a dot reaches from the middle, its own radius included, as a share of the size.
    fn reach(dots: &[Dot], size: i32) -> f64 {
        let half = f64::from(size) / 2.0;
        dots.iter().map(|d| ((d.x - half).hypot(d.y - half) + d.radius) / f64::from(size)).fold(0.0, f64::max)
    }

    fn same(a: &[Dot], b: &[Dot]) -> bool {
        a == b
    }

    #[test]
    fn calm_is_a_cloud_and_thinking_a_sphere() {
        // A sphere has an empty-handed rim: no dot lies beyond its radius. The cloud has dots beyond it.
        let beyond = |f: &Figure| f.dots(190, Presence::Here).iter().filter(|d| ((d.x - 95.0).powi(2) + (d.y - 95.0).powi(2)).sqrt() > 190.0 * 0.375).count();
        let mut figure = Figure::new();
        assert!(beyond(&figure) > 5);
        figure.set_mood(Mood::Thinking);
        run(&mut figure, 0.53); // gathered, the first turn has hardly begun
        assert!(beyond(&figure) <= 2);
        figure.set_mood(Mood::Calm);
        run(&mut figure, 1.4); // a turn to end, then 0.9
        assert!(beyond(&figure) > 5);
        assert_eq!(figure.pace(), Some(Duration::from_millis(100)));
    }

    #[test]
    fn the_cloud_is_even_and_every_point_goes_its_own_way() {
        let mut figure = Figure::new();
        for _ in 0..12 {
            run(&mut figure, 5.0);
            let dots = figure.dots(190, Presence::Here);
            let left = dots.iter().filter(|d| d.x < 95.0).count();
            let top = dots.iter().filter(|d| d.y < 95.0).count();
            assert!((170..=250).contains(&left) && (170..=250).contains(&top), "{left} {top}"); // of 420: no clump on one side
            let light = dots.iter().filter(|d| d.light).count();
            assert!((4..=105).contains(&light), "{light}"); // some stand out, not most
        }
    }

    #[test]
    fn nothing_is_ever_cut_at_her_edge() {
        for size in [36, 72, 150, 190] {
            for mood in [Mood::Calm, Mood::Listening, Mood::Thinking, Mood::Speaking, Mood::Trouble] {
                let mut figure = Figure::new();
                figure.set_mood(mood);
                for level in [f32::NAN, f32::INFINITY, -3.0, 1.0, 900.0] {
                    figure.set_level(level);
                    figure.word();
                    run(&mut figure, 0.4);
                    for presence in [Presence::Here, Presence::Arriving(0.1), Presence::Leaving(0.3)] {
                        let dots = figure.dots(size, presence);
                        assert_eq!(dots.len(), count(size));
                        assert!(dots.iter().all(|d| d.x.is_finite() && d.y.is_finite() && (0.0..=1.0).contains(&d.alpha)));
                        assert!(reach(&dots, size) <= 0.5, "{mood:?} {size}");
                    }
                }
            }
        }
    }

    #[test]
    fn a_row_of_turns_is_two_to_four_never_twice_about_one_axis_and_leaves_the_sphere_whole() {
        for nth in 0..200 {
            let row = thought(nth); // private: Vec<Turn { axis: usize, layer: usize, back: bool }>
            assert!((2..=4).contains(&row.len()));
            assert!(row.windows(2).all(|two| two[0].axis != two[1].axis));
        }
        let mut figure = Figure::new();
        figure.set_mood(Mood::Thinking);
        run(&mut figure, 60.0);
        for set in &figure.sets { // private: [Vec<[f64; 3]>; 4]
            assert!(set.iter().all(|p| (p.iter().map(|v| v * v).sum::<f64>() - 1.0).abs() < 1e-6));
        }
    }

    #[test]
    fn a_thought_shorter_than_the_gathering_makes_no_turn_and_no_jump() {
        let mut figure = Figure::new();
        figure.set_mood(Mood::Thinking);
        run(&mut figure, 0.3);
        figure.set_mood(Mood::Calm);
        let mut before = figure.form; // private, 0 to 1
        assert!(before > 0.5 && before < 0.75);
        while figure.form > 0.0 {
            figure.advance(0.033);
            assert!(figure.turning.is_none() && before - figure.form < 0.05); // private: Option<Turning>
            before = figure.form;
        }
    }

    #[test]
    fn a_long_pause_is_one_short_step() {
        let (mut paused, mut not) = (Figure::new(), Figure::new());
        paused.advance(60.0 * 60.0 * 24.0);
        not.advance(0.2);
        assert!(same(&paused.dots(190, Presence::Here), &not.dots(190, Presence::Here)));
        for odd in [-5.0, f64::NAN, f64::INFINITY] {
            not.advance(odd);
        }
        assert!(not.dots(190, Presence::Here).iter().all(|d| d.x.is_finite()));
    }

    #[test]
    fn trouble_sinks_dims_and_then_nothing_is_drawn_until_it_is_over() {
        let mut figure = Figure::new();
        let light = |f: &Figure| f.dots(190, Presence::Here).iter().map(|d| d.alpha).sum::<f64>();
        let calm = light(&figure);
        figure.set_mood(Mood::Trouble);
        run(&mut figure, 0.6);
        assert!(light(&figure) < calm * 0.8);
        assert!(figure.dots(190, Presence::Here).iter().all(|d| d.y > 190.0 * 0.45 && !d.light));
        assert_eq!(figure.pace(), None);
        figure.set_mood(Mood::Calm);
        assert_eq!(figure.pace(), Some(Duration::from_millis(33)));
        run(&mut figure, 0.6);
        assert_eq!(figure.pace(), Some(Duration::from_millis(100)));
    }

    #[test]
    fn still_is_one_picture_for_each_state() {
        let mut figure = Figure::new();
        figure.set_still(true);
        let mut seen: Vec<Vec<Dot>> = Vec::new();
        for mood in [Mood::Calm, Mood::Listening, Mood::Thinking, Mood::Speaking, Mood::Trouble] {
            figure.set_mood(mood);
            assert_eq!(figure.pace(), None);
            let picture = figure.dots(190, Presence::Here);
            figure.word();
            figure.typed();
            assert!(same(&picture, &figure.dots(190, Presence::Arriving(0.0)))); // there at once, no pulse
            assert!(seen.iter().all(|other| !same(other, &picture)), "{mood:?} looks like another state");
            seen.push(picture);
        }
        figure.set_colour(Colour::Red);
        assert_eq!(figure.colour(), Colour::Red.rgb());
    }

    #[test]
    fn full_motion_comes_back_to_how_things_are_now() {
        let mut figure = Figure::new();
        figure.set_mood(Mood::Trouble);
        run(&mut figure, 1.0);
        figure.word();
        figure.set_still(true);
        figure.set_colour(Colour::Blue);
        figure.set_mood(Mood::Calm);
        figure.set_still(false);
        assert_eq!(figure.colour(), Colour::Blue.rgb());
        assert_eq!((figure.form, figure.sink, figure.pulse), (0.0, 0.0, 0.0));
        figure.set_mood(Mood::Thinking);
        run(&mut figure, 0.7); // in the middle of a turn
        figure.set_still(true);
        figure.set_still(false);
        assert!(figure.form == 1.0 && figure.turning.is_none());
        figure.set_still(true);
        figure.set_mood(Mood::Trouble);
        figure.set_still(false);
        assert_eq!((figure.form, figure.sink, figure.pace()), (0.0, 1.0, None));
    }

    #[test]
    fn the_shade_comes_goes_and_sinks_with_her() {
        let mut figure = Figure::new();
        assert_eq!(figure.shade(Presence::Here), (1.0, 0.0));
        assert_eq!(figure.shade(Presence::Arriving(0.0)).0, 0.0);
        assert_eq!(figure.shade(Presence::Arriving(ARRIVE)).0, 1.0);
        assert_eq!(figure.shade(Presence::Leaving(LEAVE)).0, 0.0);
        figure.set_mood(Mood::Trouble);
        run(&mut figure, 0.6);
        assert_eq!(figure.shade(Presence::Here), (1.0, 1.0));
        figure.set_still(true);
        assert_eq!(figure.shade(Presence::Arriving(0.0)), (1.0, 1.0)); // standing still she is there at once
    }

    #[test]
    fn a_word_a_key_and_a_colour_each_take_their_time() {
        let mut figure = Figure::new();
        figure.typed();
        let small = figure.pulse; // private
        figure.word();
        assert!(figure.pulse > small);
        figure.typed();
        assert_eq!(figure.pulse, 1.0); // never less than there is
        run(&mut figure, 0.3);
        assert_eq!(figure.pulse, 0.0);
        figure.set_colour(Colour::Blue);
        run(&mut figure, 0.2);
        assert!(figure.colour() != Colour::Green.rgb() && figure.colour() != Colour::Blue.rgb());
        run(&mut figure, 0.25);
        assert_eq!(figure.colour(), Colour::Blue.rgb());
    }

    #[test]
    fn she_arrives_from_nothing_and_leaves_to_nothing() {
        let figure = Figure::new();
        let light = |presence| figure.dots(190, presence).iter().map(|d| d.alpha).sum::<f64>();
        assert_eq!(light(Presence::Arriving(0.0)), 0.0);
        assert!(same(&figure.dots(190, Presence::Arriving(ARRIVE)), &figure.dots(190, Presence::Here)));
        assert!(light(Presence::Leaving(LEAVE)) < 1e-9);
    }

    /// Not a check: a sheet of pictures to look at, and what one costs.
    /// `ABEL_SHEET=/some/where.ppm cargo test --release a_sheet -- --ignored --nocapture`
    #[test]
    #[ignore]
    fn a_sheet_for_the_eye() {
        use gtk4::cairo;
        let path = std::env::var("ABEL_SHEET").expect("ABEL_SHEET: where the picture goes");
        let paint = |cr: &cairo::Context, dots: &[Dot], colour: (f32, f32, f32)| {
            let pixels = crate::orb::paint(dots, 190, 1, colour, overlay::mixed(colour, (1.0, 1.0, 1.0), 0.8));
            let surface = cairo::ImageSurface::create_for_data(pixels, cairo::Format::ARgb32, 190, 190, 760).unwrap();
            cr.set_source_surface(&surface, 0.0, 0.0).unwrap();
            cr.paint().unwrap();
        };
        let rows = [
            (Mood::Calm, [0.0, 3.0, 6.0, 9.0, 12.0, 15.0]),
            (Mood::Thinking, [0.0, 0.2, 0.32, 0.5, 0.69, 0.86]),
            (Mood::Listening, [0.0, 0.12, 0.24, 0.36, 0.48, 0.6]),
            (Mood::Speaking, [0.0, 0.06, 0.12, 0.2, 0.28, 0.4]),
            (Mood::Trouble, [0.0, 0.12, 0.25, 0.37, 0.5, 0.7]),
        ];
        let (wide, high) = (7 * 190, rows.len() as i32 * 190);
        let mut surface = cairo::ImageSurface::create(cairo::Format::Rgb24, wide, high).unwrap();
        {
            let cr = cairo::Context::new(&surface).unwrap();
            for (row, (mood, times)) in rows.into_iter().enumerate() {
                for column in 0..7 {
                    let mut figure = Figure::new();
                    figure.set_mood(mood);
                    figure.set_still(column == 6);
                    figure.set_level(0.8);
                    if mood == Mood::Speaking {
                        figure.word();
                    }
                    (0..(times.get(column).unwrap_or(&0.0) * 100.0_f64).round() as i32).for_each(|_| figure.advance(0.01));
                    cr.save().unwrap();
                    cr.translate(column as f64 * 190.0, row as f64 * 190.0);
                    paint(&cr, &figure.dots(190, Presence::Here), figure.colour());
                    cr.restore().unwrap();
                }
            }
            let one = cairo::ImageSurface::create(cairo::Format::ARgb32, 190, 190).unwrap();
            let cr = cairo::Context::new(&one).unwrap();
            let mut figure = Figure::new();
            figure.set_mood(Mood::Thinking);
            let start = std::time::Instant::now();
            for _ in 0..300 {
                figure.advance(0.033);
                paint(&cr, &figure.dots(190, Presence::Here), figure.colour());
            }
            println!("{:.2} ms a picture", start.elapsed().as_secs_f64() * 1000.0 / 300.0);
        }
        let mut out = format!("P6 {wide} {high} 255\n").into_bytes();
        out.extend(surface.data().unwrap().chunks(4).flat_map(|p| [p[2], p[1], p[0]]));
        std::fs::write(path, out).unwrap();
    }
}
