//! ABEL's figure on the screen: the widget that draws her points (points.rs) and the clock that moves them.
//!
//! Drawn on the CPU: that needs no video memory (which the local model fills) and no new library. The
//! dots are written into a picture by hand, which costs a tenth of filling as many circles with cairo. The clock follows what she does: 30 pictures a second while she moves, 10 while she is
//! calm, none when nothing changes, and none while she is not on the screen. Measured numbers are in
//! docs/DECISIONS.md.

use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};
use std::time::{Duration, Instant};

use gtk::prelude::*;
use gtk::{cairo, glib};
use gtk4 as gtk;

use crate::overlay::{self, Colour};
use crate::points::{ARRIVE, Dot, Figure, LEAVE, MOVING, Presence};

pub use crate::points::Mood;

/// What every orb that is her shares: one figure, moved once however many of them are on the screen
/// (the overlay's, the window's). Each draws it at its own size.
struct Her {
    figure: RefCell<Figure>,
    last: Cell<Option<Instant>>,
    orbs: RefCell<Vec<Weak<Orb>>>,
}

pub struct Orb {
    area: gtk::DrawingArea,
    her: Rc<Her>,
    /// The one picture that is due next; none while she is not on the screen or stands still.
    clock: RefCell<Option<glib::SourceId>>,
    /// This one is coming (true) or going, since then.
    began: Cell<Option<(bool, Instant)>>,
    /// This one lies over whatever is on the desktop: a soft dark shade behind it keeps the pale points in sight.
    shaded: Cell<bool>,
    /// That shade, drawn once: working it out for every picture cost more than all her points.
    shade: RefCell<Option<cairo::ImageSurface>>,
}

impl Her {
    fn new() -> Her {
        Her { figure: RefCell::new(Figure::new()), last: Cell::new(None), orbs: RefCell::default() }
    }

    fn move_to(&self, now: Instant) {
        let passed = passed(&self.last, now);
        self.figure.borrow_mut().advance(passed);
    }

    fn change(&self, now: Instant, what: impl FnOnce(&mut Figure)) {
        self.move_to(now); // first: the time before it was told is not part of it
        what(&mut self.figure.borrow_mut());
    }
}

/// Seconds since the last picture of any of her: she is moved by the time that really passed.
fn passed(last: &Cell<Option<Instant>>, now: Instant) -> f64 {
    last.replace(Some(now)).map_or(0.0, |before| now.duration_since(before).as_secs_f64())
}

/// Where an orb is in coming or going. Coming ends by itself; gone she stays until she is called again.
fn presence(began: Option<(bool, Instant)>, now: Instant) -> Presence {
    let Some((coming, since)) = began else { return Presence::Here };
    let seconds = now.duration_since(since).as_secs_f64();
    match coming {
        true if seconds >= ARRIVE => Presence::Here,
        true => Presence::Arriving(seconds),
        false => Presence::Leaving(seconds.min(LEAVE)),
    }
}

/// When the next picture is due: by her own pace, or at once while this orb comes or goes. Gone, never.
fn due(presence: Presence, pace: Option<Duration>) -> Option<Duration> {
    match presence {
        Presence::Here => pace,
        Presence::Leaving(seconds) if seconds >= LEAVE => None,
        _ => Some(MOVING),
    }
}

impl Orb {
    pub fn new(size: i32) -> Rc<Orb> {
        Orb::of(Rc::new(Her::new()), size)
    }

    /// One more of her, of another size: whatever either is told, both show.
    pub fn another(&self, size: i32) -> Rc<Orb> {
        Orb::of(self.her.clone(), size)
    }

    fn of(her: Rc<Her>, size: i32) -> Rc<Orb> {
        let area = gtk::DrawingArea::new();
        area.set_content_width(size);
        area.set_content_height(size);
        area.set_can_target(false); // she takes no clicks
        let orb = Rc::new(Orb { area, her, clock: RefCell::new(None), began: Cell::new(None), shaded: Cell::new(false), shade: RefCell::new(None) });
        orb.her.orbs.borrow_mut().push(Rc::downgrade(&orb));
        let weak = Rc::downgrade(&orb);
        orb.area.set_draw_func(move |_, cr, width, _| {
            if let Some(orb) = weak.upgrade() {
                orb.draw(cr, width);
            }
        });
        // The clock runs only while she can be seen.
        let weak = Rc::downgrade(&orb);
        orb.area.connect_map(move |_| {
            if let Some(orb) = weak.upgrade() {
                orb.tick();
            }
        });
        let weak = Rc::downgrade(&orb);
        orb.area.connect_unmap(move |_| {
            if let Some(orb) = weak.upgrade() {
                orb.stop();
            }
        });
        orb
    }

    pub fn widget(&self) -> &gtk::DrawingArea {
        &self.area
    }

    pub fn set_colour(&self, colour: Colour) {
        self.tell(|her| her.set_colour(colour));
    }

    pub fn set_mood(&self, mood: Mood) {
        self.tell(|her| her.set_mood(mood));
    }

    /// Less motion: one standing picture for each state, and no clock at all.
    pub fn set_still(&self, still: bool) {
        self.tell(|her| her.set_still(still));
    }

    /// How strongly the user's voice stands out (0 to 1), while she listens.
    pub fn set_level(&self, level: f32) {
        self.tell(|her| her.set_level(level));
    }

    /// A word was just spoken: she swells for a moment.
    pub fn pulse(&self) {
        self.tell(Figure::word);
    }

    /// Something small happened (a key was typed): a small pulse.
    pub fn nudge(&self) {
        self.tell(Figure::typed);
    }

    /// Put a soft dark shade behind this one.
    pub fn set_shaded(&self) {
        self.shaded.set(true);
    }

    /// This one is about to be shown: its points come together.
    pub fn arrive(&self) {
        let still = self.her.figure.borrow().is_still();
        self.began.set((!still).then(|| (true, Instant::now())));
    }

    /// This one is about to be hidden: its points drift apart. How long to wait before hiding it.
    pub fn leave(self: &Rc<Self>) -> Duration {
        if self.her.figure.borrow().is_still() {
            return Duration::ZERO;
        }
        self.began.set(Some((false, Instant::now())));
        self.tick();
        Duration::from_secs_f64(LEAVE)
    }

    /// Tell her something. Every orb of hers draws at once: the clock may be slow, or not running.
    fn tell(&self, what: impl FnOnce(&mut Figure)) {
        self.her.change(Instant::now(), what);
        let orbs: Vec<Rc<Orb>> = self.her.orbs.borrow().iter().filter_map(Weak::upgrade).collect();
        orbs.iter().filter(|orb| orb.area.is_mapped()).for_each(Orb::tick);
    }

    fn stop(&self) {
        if let Some(clock) = self.clock.take() {
            clock.remove();
        }
    }

    /// Move her to now, draw her, and see when the next picture is due.
    fn tick(self: &Rc<Self>) {
        self.stop();
        self.her.move_to(Instant::now());
        self.area.queue_draw();
        let pace = self.her.figure.borrow().pace();
        if let Some(due) = due(presence(self.began.get(), Instant::now()), pace) {
            let weak = Rc::downgrade(self);
            let clock = glib::timeout_add_local_once(due, move || {
                if let Some(orb) = weak.upgrade() {
                    orb.clock.take(); // it has fired: GLib has let go of it, and removing it again would be an error
                    orb.tick();
                }
            });
            self.clock.replace(Some(clock));
        }
    }

    fn draw(&self, cr: &cairo::Context, width: i32) {
        let (dots, colour, (strength, sunk)) = {
            let (figure, presence) = (self.her.figure.borrow(), presence(self.began.get(), Instant::now()));
            (figure.dots(width, presence), figure.colour(), figure.shade(presence))
        };
        let (size, scale) = (width.max(0) as usize, self.area.scale_factor().max(1) as usize);
        let side = (size * scale) as i32;
        if self.shaded.get() {
            self.draw_shade(cr, side, f64::from(width), strength, sunk);
        }
        let pixels = paint(&dots, size, scale, colour, overlay::mixed(colour, (1.0, 1.0, 1.0), 0.8));
        if let Ok(surface) = cairo::ImageSurface::create_for_data(pixels, cairo::Format::ARgb32, side, side, side * 4) {
            surface.set_device_scale(scale as f64, scale as f64);
            let _ = cr.set_source_surface(&surface, 0.0, 0.0);
            let _ = cr.paint();
        }
    }

    /// The shade, `side` pixels wide, on `width` units. Sunk, it lies low and flat, as she does.
    fn draw_shade(&self, cr: &cairo::Context, side: i32, width: f64, strength: f64, sunk: f64) {
        let mut kept = self.shade.borrow_mut();
        if kept.as_ref().is_none_or(|shade| shade.width() != side) {
            *kept = shade(side);
        }
        let Some(shade) = kept.as_ref() else { return };
        let unit = width / f64::from(side.max(1));
        let _ = cr.save();
        cr.translate(0.0, width * (0.23 + 0.25) * sunk); // its middle goes down by 0.23, its height is halved
        cr.scale(unit, unit * (1.0 - 0.5 * sunk));
        let _ = cr.set_source_surface(shade, 0.0, 0.0);
        let _ = cr.paint_with_alpha(strength);
        let _ = cr.restore();
    }
}

/// The shade behind her: dark in the middle, nothing at the edge. `side` is in pixels.
fn shade(side: i32) -> Option<cairo::ImageSurface> {
    let surface = cairo::ImageSurface::create(cairo::Format::ARgb32, side, side).ok()?;
    let half = f64::from(side) / 2.0;
    let dark = cairo::RadialGradient::new(half, half, 0.0, half, half, half);
    for (at, alpha) in [(0.0, 0.78), (0.6, 0.66), (0.85, 0.3), (1.0, 0.0)] {
        dark.add_color_stop_rgba(at, 0.027, 0.035, 0.047, alpha);
    }
    let cr = cairo::Context::new(&surface).ok()?;
    cr.set_source(&dark).ok()?;
    cr.paint().ok()?;
    Some(surface)
}

/// The dots as a picture (premultiplied ARGB32) of a square of `size`, with `scale` pixels to each of its units.
pub fn paint(dots: &[Dot], size: usize, scale: usize, colour: (f32, f32, f32), light: (f32, f32, f32)) -> Vec<u8> {
    let side = size * scale;
    let mut pixels = vec![0u8; side * side * 4];
    // The pixels a dot may touch along one axis; outside the picture, or not a number, there are none.
    let reach = |middle: f32, radius: f32| (middle - radius - 1.0).max(0.0) as usize..((middle + radius + 2.0).max(0.0) as usize).min(side);
    for dot in dots {
        let unit = scale as f64;
        let (cx, cy, radius) = ((dot.x * unit) as f32, (dot.y * unit) as f32, (dot.radius * unit) as f32);
        let (r, g, b) = if dot.light { light } else { colour };
        for y in reach(cy, radius) {
            for x in reach(cx, radius) {
                let far = (x as f32 + 0.5 - cx).hypot(y as f32 + 0.5 - cy);
                let alpha = (radius + 0.5 - far).clamp(0.0, 1.0) * dot.alpha as f32; // a soft edge, one pixel wide
                if alpha > 0.0 {
                    let at = (y * side + x) * 4;
                    for (under, over) in pixels[at..at + 4].iter_mut().zip([b, g, r, 1.0]) {
                        *under = (over * alpha * 255.0 + f32::from(*under) * (1.0 - alpha)).round() as u8;
                    }
                }
            }
        }
    }
    pixels
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn two_of_her_on_the_screen_do_not_make_her_faster() {
        let (last, start) = (Cell::new(None), Instant::now());
        assert_eq!(passed(&last, start), 0.0);
        let mut sum = 0.0;
        for step in 1..=30 {
            // Two orbs, the second 5 ms after the first.
            sum += passed(&last, start + Duration::from_millis(step * 33));
            sum += passed(&last, start + Duration::from_millis(step * 33 + 5));
        }
        assert!((sum - 0.995).abs() < 1e-6, "{sum}");
    }

    #[test]
    fn what_she_is_told_begins_now_and_not_at_her_last_picture() {
        let (told_late, told_at_once, start) = (Her::new(), Her::new(), Instant::now());
        told_late.move_to(start);
        told_late.change(start + Duration::from_millis(100), Figure::word); // calm: the last picture is 100 ms old
        told_at_once.move_to(start);
        told_at_once.move_to(start + Duration::from_millis(100));
        told_at_once.change(start + Duration::from_millis(100), Figure::word);
        let picture = |her: &Her| her.figure.borrow().dots(190, Presence::Here);
        assert_eq!(picture(&told_late), picture(&told_at_once));
    }

    #[test]
    fn arriving_ends_by_itself_and_leaving_stays_gone() {
        let start = Instant::now();
        assert_eq!(presence(None, start), Presence::Here);
        assert_eq!(presence(Some((true, start)), start + Duration::from_millis(500)), Presence::Arriving(0.5));
        assert_eq!(presence(Some((true, start)), start + Duration::from_secs(1)), Presence::Here);
        assert_eq!(presence(Some((false, start)), start + Duration::from_secs(9)), Presence::Leaving(LEAVE));
        // Gone, there is nothing left to draw: no clock goes on, whether or not the window was taken down.
        assert_eq!(due(Presence::Leaving(0.1), None), Some(MOVING));
        assert_eq!(due(Presence::Leaving(LEAVE), Some(MOVING)), None);
        assert_eq!(due(Presence::Arriving(0.1), None), Some(MOVING));
        assert_eq!(due(Presence::Here, None), None);
    }

    #[test]
    fn a_dot_is_as_large_and_as_strong_as_it_says_wherever_it_lies() {
        let (colour, light) = ((0.2, 1.0, 0.5), (1.0, 1.0, 1.0));
        let one = |x: f64, y: f64, radius: f64, scale: usize| paint(&[Dot { x, y, radius, alpha: 0.5, light: false }], 20, scale, colour, light);
        for (x, y, radius, scale) in [(10.0, 10.0, 3.0, 1), (7.3, 11.8, 1.2, 1), (10.5, 9.25, 2.0, 2)] {
            let pixels = one(x, y, radius, scale);
            assert_eq!(pixels.len(), 20 * scale * 20 * scale * 4);
            let covered = pixels.chunks(4).map(|p| f64::from(p[3]) / 255.0).sum::<f64>() / (0.5 * (scale * scale) as f64);
            let area = std::f64::consts::PI * radius * radius;
            assert!((covered / area - 1.0).abs() < 0.12, "{covered} {area}");
            // Premultiplied, blue green red alpha in memory: no colour is brighter than its alpha allows, green leads.
            assert!(pixels.chunks(4).all(|p| p[0] <= p[3] && p[1] <= p[3] && p[2] <= p[3]));
            assert!(pixels.chunks(4).any(|p| p[1] > p[0] && p[0] > p[2]));
        }
        // Over the edge, outside, or not a number at all: nothing breaks.
        for (x, y) in [(0.0, 0.0), (20.0, 20.0), (-50.0, 5.0), (5.0, 900.0), (f64::NAN, 5.0)] {
            assert_eq!(one(x, y, 3.0, 1).len(), 1600);
        }
        assert!(paint(&[], 0, 1, colour, light).is_empty());
    }
}
