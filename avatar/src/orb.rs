//! ABEL's figure on the screen: the widget that draws her points (points.rs) and the clock that moves them.
//!
//! Drawn with cairo on the CPU: that needs no video memory (which the local model fills) and no new
//! library. The clock follows what she does: 30 pictures a second while she moves, 10 while she is
//! calm, none when nothing changes, and none while she is not on the screen. Measured numbers are in
//! docs/DECISIONS.md.

use std::cell::{Cell, RefCell};
use std::f64::consts::TAU;
use std::rc::{Rc, Weak};
use std::time::{Duration, Instant};

use gtk::prelude::*;
use gtk::{cairo, glib};
use gtk4 as gtk;

use crate::overlay::{self, Colour};
use crate::points::{ARRIVE, Figure, LEAVE, MOVING, Presence};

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
        let orb = Rc::new(Orb { area, her, clock: RefCell::new(None), began: Cell::new(None) });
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
        let passing = presence(self.began.get(), Instant::now()) != Presence::Here;
        let due = if passing { Some(MOVING) } else { pace };
        if let Some(due) = due {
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
        let (dots, colour) = {
            let figure = self.her.figure.borrow();
            (figure.dots(width, presence(self.began.get(), Instant::now())), figure.colour())
        };
        let light = overlay::mixed(colour, (1.0, 1.0, 1.0), 0.8);
        for dot in dots {
            let (r, g, b) = if dot.light { light } else { colour };
            cr.set_source_rgba(r.into(), g.into(), b.into(), dot.alpha);
            cr.arc(dot.x, dot.y, dot.radius, 0.0, TAU);
            let _ = cr.fill();
        }
    }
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
    }
}
