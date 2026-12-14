//! ABEL's orb: a soft, drifting mist with an edge that is never a circle, drawn by code.
//!
//! It is computed on the CPU, per pixel, at a small size and scaled up: that needs no video
//! memory (which the local model fills), no new library, and costs a percent or two of one core
//! while she is on the screen, nothing while she is not (the clock that redraws her only runs
//! while the orb is mapped). Measured numbers are in docs/DECISIONS.md.
//!
//! What she looks like follows three things: her colour (the brain that answers), her mood (calm,
//! thinking, listening, speaking, trouble) and a pulse that brightens her on every spoken word.

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::time::{Duration, Instant};

use gtk::prelude::*;
use gtk::{cairo, glib};
use gtk4 as gtk;

use crate::overlay::Colour;

/// The side of the square she is computed in (drawn scaled up to the widget's size).
const GRID: usize = 72;
const FRAME: Duration = Duration::from_millis(50); // 20 pictures a second: mist is slow, and this halves her cost
/// How fast a word's pulse fades, per second.
const PULSE_FADE: f32 = 3.2;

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

impl Mood {
    /// How fast the mist moves, and how bright she is at rest.
    fn pace_and_glow(self) -> (f32, f32) {
        match self {
            Mood::Calm => (1.0, 0.0),
            Mood::Listening => (1.3, 0.18),
            Mood::Thinking => (2.4, 0.08),
            Mood::Speaking => (1.5, 0.10),
            Mood::Trouble => (0.6, -0.15),
        }
    }
}

fn hash(x: i32, y: i32, z: i32) -> f32 {
    let mut n = (x as u32).wrapping_mul(374_761_393) ^ (y as u32).wrapping_mul(668_265_263) ^ (z as u32).wrapping_mul(2_147_483_647);
    n = (n ^ (n >> 13)).wrapping_mul(1_274_126_177);
    ((n ^ (n >> 16)) & 0xffff) as f32 / 65535.0
}

fn smooth(t: f32) -> f32 {
    t * t * (3.0 - 2.0 * t)
}

/// Value noise in three dimensions (the third is time), 0 to 1.
fn noise(x: f32, y: f32, z: f32) -> f32 {
    let (xi, yi, zi) = (x.floor() as i32, y.floor() as i32, z.floor() as i32);
    let (xf, yf, zf) = (smooth(x - x.floor()), smooth(y - y.floor()), smooth(z - z.floor()));
    let mix = |a: f32, b: f32, t: f32| a + (b - a) * t;
    let plane = |z: i32| mix(mix(hash(xi, yi, z), hash(xi + 1, yi, z), xf), mix(hash(xi, yi + 1, z), hash(xi + 1, yi + 1, z), xf), yf);
    mix(plane(zi), plane(zi + 1), zf)
}

fn fbm(x: f32, y: f32, z: f32) -> f32 {
    noise(x, y, z) * 0.55 + noise(x * 2.1, y * 2.1, z * 1.7 + 9.0) * 0.30 + noise(x * 4.3, y * 4.3, z * 2.9 + 31.0) * 0.15
}

/// One picture of her into `pixels` (premultiplied ARGB32, `n` by `n`), at time `t` seconds.
/// `pulse` (0 to 1) is a spoken word's brightening; `glow` her mood's.
pub fn frame(pixels: &mut [u8], n: usize, t: f32, colour: (f32, f32, f32), pulse: f32, glow: f32) {
    for py in 0..n {
        for px in 0..n {
            let (x, y) = ((px as f32 + 0.5) / n as f32 * 2.0 - 1.0, (py as f32 + 0.5) / n as f32 * 2.0 - 1.0);
            let r = (x * x + y * y).sqrt();
            // The edge is not a circle: its radius wanders with the angle and with time.
            let (ax, ay) = (x / r.max(1e-4), y / r.max(1e-4));
            let edge = 0.74 + 0.17 * (fbm(ax * 1.3 + 4.0, ay * 1.3 + 4.0, t * 0.35) - 0.5) * 2.0 + 0.05 * pulse;
            let body = ((edge - r) / 0.46).clamp(0.0, 1.0);
            let at = (py * n + px) * 4;
            if body <= 0.0 {
                // Outside her: nothing is there, so the mist is not worked out (a third of the picture).
                pixels[at..at + 4].fill(0);
                continue;
            }
            // The mist inside: slow billows, finer wisps over them, a brighter heart.
            let mist = fbm(x * 2.2 + t * 0.12, y * 2.2 - t * 0.09, t * 0.5);
            let wisps = fbm(x * 5.0 - t * 0.2, y * 5.0 + t * 0.15, t * 0.8 + 50.0);
            let density = smooth(body) * (0.45 + 0.75 * mist) * (0.8 + 0.4 * wisps);
            let heart = (1.0 - r / 0.62).clamp(0.0, 1.0).powi(2);
            let light = (density * (0.78 + 0.6 * heart) * (1.0 + 0.55 * pulse + glow)).clamp(0.0, 1.0);
            let alpha = (density * 1.3).clamp(0.0, 1.0);
            let white = heart * 0.35 * light;
            let channel = |c: f32| ((c * light + white).min(1.0) * alpha * 255.0) as u8;
            pixels[at] = channel(colour.2);
            pixels[at + 1] = channel(colour.1);
            pixels[at + 2] = channel(colour.0);
            pixels[at + 3] = (alpha * 255.0) as u8;
        }
    }
}

/// A step of a colour towards another (she changes colour over about half a second, not at once).
pub fn towards(now: (f32, f32, f32), wanted: (f32, f32, f32), seconds: f32) -> (f32, f32, f32) {
    let share = (seconds * 5.0).clamp(0.0, 1.0);
    (now.0 + (wanted.0 - now.0) * share, now.1 + (wanted.1 - now.1) * share, now.2 + (wanted.2 - now.2) * share)
}

/// A pulse some time after its word.
pub fn faded(pulse: f32, seconds: f32) -> f32 {
    (pulse - PULSE_FADE * seconds).max(0.0)
}

/// The mist itself: what she looks like at this moment. Every orb that is her shows the same one, so
/// it is worked out once however many of them are on screen (the overlay's, the window's).
struct Mist {
    wanted: Cell<Colour>,
    colour: Cell<(f32, f32, f32)>,
    mood: Cell<Mood>,
    pulse: Cell<f32>,
    /// Her own time: it runs faster when she thinks, so the mist never jumps when her mood changes.
    time: Cell<f32>,
    last: Cell<Option<Instant>>,
    pixels: RefCell<Vec<u8>>,
    /// Less motion was asked for: the mist drifts slowly and she does not brighten in pulses.
    still: Cell<bool>,
}

impl Mist {
    /// The picture for now. Worked out again only when the one there is older than most of a frame:
    /// a second orb drawn a moment later shows the same picture.
    fn picture(&self, now: Instant) -> Vec<u8> {
        let before = self.last.get();
        if before.is_none_or(|before| now.duration_since(before) >= FRAME * 9 / 10) {
            let passed = before.map_or(0.0, |before| now.duration_since(before).as_secs_f32().min(0.2));
            self.last.set(Some(now));
            let (pace, glow) = self.mood.get().pace_and_glow();
            self.time.set(self.time.get() + passed * if self.still.get() { STILL_PACE } else { pace });
            self.colour.set(towards(self.colour.get(), self.wanted.get().rgb(), passed));
            self.pulse.set(faded(self.pulse.get(), passed));
            frame(&mut self.pixels.borrow_mut(), GRID, self.time.get(), self.colour.get(), self.pulse.get(), glow);
        }
        self.pixels.borrow().clone()
    }
}

pub struct Orb {
    area: gtk::DrawingArea,
    mist: Rc<Mist>,
    clock: RefCell<Option<glib::SourceId>>,
}

/// How much slower the mist drifts when less motion is asked for.
const STILL_PACE: f32 = 0.3;

/// Several orbs that are all her (above the conversation, beside her name): what one is told, all are.
pub struct Orbs(pub Vec<Rc<Orb>>);

impl Orbs {
    pub fn set_colour(&self, colour: Colour) {
        self.0.iter().for_each(|orb| orb.set_colour(colour));
    }
    pub fn set_mood(&self, mood: Mood) {
        self.0.iter().for_each(|orb| orb.set_mood(mood));
    }
    pub fn pulse(&self) {
        self.0.iter().for_each(|orb| orb.pulse());
    }
    pub fn nudge(&self) {
        self.0.iter().for_each(|orb| orb.nudge());
    }
    pub fn set_still(&self, still: bool) {
        self.0.iter().for_each(|orb| orb.set_still(still));
    }
}

impl Orb {
    pub fn new(size: i32) -> Rc<Orb> {
        let mist = Rc::new(Mist {
            wanted: Cell::new(Colour::default()),
            colour: Cell::new(Colour::default().rgb()),
            mood: Cell::new(Mood::default()),
            pulse: Cell::new(0.0),
            time: Cell::new(0.0),
            last: Cell::new(None),
            pixels: RefCell::new(vec![0u8; GRID * GRID * 4]),
            still: Cell::new(false),
        });
        Orb::of(mist, size)
    }

    /// One more of her, of another size: it shows the same mist as this one, at no cost of its own.
    pub fn another(&self, size: i32) -> Rc<Orb> {
        Orb::of(self.mist.clone(), size)
    }

    fn of(mist: Rc<Mist>, size: i32) -> Rc<Orb> {
        let area = gtk::DrawingArea::new();
        area.set_content_width(size);
        area.set_content_height(size);
        area.set_can_target(false); // she takes no clicks
        let orb = Rc::new(Orb {
            area,
            mist,
            clock: RefCell::new(None),
        });
        let weak = Rc::downgrade(&orb);
        orb.area.set_draw_func(move |_, cr, width, _| {
            if let Some(orb) = weak.upgrade() {
                orb.draw(cr, width);
            }
        });
        // The clock runs only while she can be seen.
        let weak = Rc::downgrade(&orb);
        orb.area.connect_map(move |_| {
            let Some(orb) = weak.upgrade() else { return };
            let ticking = Rc::downgrade(&orb);
            let clock = glib::timeout_add_local(FRAME, move || match ticking.upgrade() {
                Some(orb) => {
                    orb.area.queue_draw();
                    glib::ControlFlow::Continue
                }
                None => glib::ControlFlow::Break,
            });
            if let Some(old) = orb.clock.replace(Some(clock)) {
                old.remove();
            }
        });
        let weak = Rc::downgrade(&orb);
        orb.area.connect_unmap(move |_| {
            if let Some(clock) = weak.upgrade().and_then(|orb| orb.clock.take()) {
                clock.remove();
            }
        });
        orb
    }

    pub fn widget(&self) -> &gtk::DrawingArea {
        &self.area
    }

    pub fn set_colour(&self, colour: Colour) {
        self.mist.wanted.set(colour);
    }

    pub fn set_mood(&self, mood: Mood) {
        self.mist.mood.set(mood);
    }

    /// A word was just spoken: she brightens for a moment.
    pub fn pulse(&self) {
        if !self.mist.still.get() {
            self.mist.pulse.set(1.0);
        }
    }

    /// Less motion: a slow mist, no pulses (her colour and her mood's glow still say what she does).
    pub fn set_still(&self, still: bool) {
        self.mist.still.set(still);
        if still {
            self.mist.pulse.set(0.0);
        }
    }

    /// Something small happened (a key was typed): she brightens a little, never less than she already does.
    pub fn nudge(&self) {
        if self.mist.still.get() {
            return;
        }
        self.mist.pulse.set(self.mist.pulse.get().max(0.3));
    }

    fn draw(&self, cr: &cairo::Context, width: i32) {
        let data = self.mist.picture(Instant::now());
        if let Ok(surface) = cairo::ImageSurface::create_for_data(data, cairo::Format::ARgb32, GRID as i32, GRID as i32, GRID as i32 * 4) {
            let scale = f64::from(width) / GRID as f64;
            cr.scale(scale, scale);
            let _ = cr.set_source_surface(&surface, 0.0, 0.0);
            cr.source().set_filter(cairo::Filter::Bilinear);
            let _ = cr.paint();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn picture(t: f32, colour: (f32, f32, f32), pulse: f32) -> Vec<u8> {
        let mut pixels = vec![0u8; 48 * 48 * 4];
        frame(&mut pixels, 48, t, colour, pulse, 0.0);
        pixels
    }

    fn alpha(pixels: &[u8], x: usize, y: usize) -> u8 {
        pixels[(y * 48 + x) * 4 + 3]
    }

    #[test]
    fn she_is_a_soft_shape_in_the_middle_with_nothing_at_the_corners() {
        let pixels = picture(3.0, Colour::Green.rgb(), 0.0);
        assert!(alpha(&pixels, 24, 24) > 120, "the middle is there");
        for (x, y) in [(0, 0), (47, 0), (0, 47), (47, 47)] {
            assert_eq!(alpha(&pixels, x, y), 0, "the corners are empty");
        }
        // Premultiplied: no colour is ever brighter than its own alpha allows.
        assert!(pixels.chunks(4).all(|p| p[0] <= p[3] && p[1] <= p[3] && p[2] <= p[3]));
    }

    #[test]
    fn her_edge_is_not_a_circle_and_it_moves() {
        let pixels = picture(3.0, Colour::Green.rgb(), 0.0);
        // How far out she reaches, in eight directions: a circle would give eight equal numbers.
        let reach = |dx: f32, dy: f32| (0..24).rev().find(|&step| alpha(&pixels, (24.0 + dx * step as f32) as usize, (24.0 + dy * step as f32) as usize) > 40).unwrap_or(0);
        let reaches: Vec<usize> = [(1.0, 0.0), (0.7, 0.7), (0.0, 1.0), (-0.7, 0.7), (-1.0, 0.0), (-0.7, -0.7), (0.0, -1.0), (0.7, -0.7)].iter().map(|&(dx, dy)| reach(dx, dy)).collect();
        assert!(reaches.iter().max() != reaches.iter().min(), "{reaches:?}");
        assert_ne!(picture(3.0, Colour::Green.rgb(), 0.0), picture(9.0, Colour::Green.rgb(), 0.0));
    }

    #[test]
    fn a_spoken_word_makes_her_brighter_and_her_colour_is_her_brains() {
        let light = |pixels: &[u8]| pixels.chunks(4).map(|p| u64::from(p[0]) + u64::from(p[1]) + u64::from(p[2])).sum::<u64>();
        assert!(light(&picture(3.0, Colour::Blue.rgb(), 1.0)) > light(&picture(3.0, Colour::Blue.rgb(), 0.0)));
        let sum = |pixels: &[u8], channel: usize| pixels.chunks(4).map(|p| u64::from(p[channel])).sum::<u64>();
        let (green, blue, red) = (picture(3.0, Colour::Green.rgb(), 0.0), picture(3.0, Colour::Blue.rgb(), 0.0), picture(3.0, Colour::Red.rgb(), 0.0));
        assert!(sum(&green, 1) > sum(&green, 0) && sum(&green, 1) > sum(&green, 2)); // ARGB32 in memory: blue, green, red, alpha
        assert!(sum(&blue, 0) > sum(&blue, 2) && sum(&red, 2) > sum(&red, 0));
    }

    #[test]
    fn a_pulse_fades_and_a_colour_arrives() {
        assert_eq!(faded(1.0, 0.0), 1.0);
        assert!(faded(1.0, 0.1) < 1.0 && faded(1.0, 0.1) > 0.5);
        assert_eq!(faded(1.0, 5.0), 0.0);
        let (from, to) = (Colour::Green.rgb(), Colour::Red.rgb());
        assert_eq!(towards(from, to, 0.0), from);
        let there = towards(from, to, 10.0);
        assert!((there.0 - to.0).abs() < 1e-5 && (there.1 - to.1).abs() < 1e-5 && (there.2 - to.2).abs() < 1e-5);
        let part = towards(from, to, 0.04);
        assert!(part.0 > from.0 && part.0 < to.0);
    }

    #[test]
    fn thinking_moves_the_mist_faster_and_trouble_dims_her() {
        assert!(Mood::Thinking.pace_and_glow().0 > Mood::Calm.pace_and_glow().0);
        assert!(Mood::Listening.pace_and_glow().1 > 0.0 && Mood::Trouble.pace_and_glow().1 < 0.0);
    }
}
