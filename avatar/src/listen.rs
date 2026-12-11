//! The listening pill: a small bar at the bottom middle of the screen while the microphone is open
//! for a request (the talk key, or "Abel, listen"). It says LISTENING and its bars follow the
//! user's voice, so that they can see she hears them; then THINKING until her answer starts.
//!
//! When the voice service makes out the words while the user speaks, they form beside the bars and
//! the pill grows with them; when the user has stopped, what was really heard takes their place.
//!
//! It takes no keyboard and no clicks, and it exists only while it shows: the window is built when
//! the microphone opens and dropped when it is put away.
//!
//! The rules (when it shows, how a level becomes bars) are plain functions with tests; the window
//! around them is thin.

use std::cell::{Cell, RefCell};
use std::collections::VecDeque;
use std::rc::Rc;
use std::time::{Duration, Instant};

use gtk::prelude::*;
use gtk::{cairo, gdk, glib};
use gtk4 as gtk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

use crate::chat::Mood;
use crate::overlay::Colour;

/// How many bars it has: one in the middle and five on each side.
pub const BARS: usize = 11;
/// How far above the screen's bottom edge it sits.
const ABOVE_EDGE: i32 = 56;
const TICK: Duration = Duration::from_millis(33);
/// The bars' place: each bar's width, the gap between two, and how tall the tallest is.
const BAR: (f64, f64, f64) = (4.0, 4.0, 28.0);
/// A level this far along the meter is a quiet voice; the bars start to rise from here.
const FROM: f32 = 0.3;
/// And this much further along they are at their full height.
const SPAN: f32 = 0.5;
/// How much of the middle bar's height each bar gets, by its distance from the middle.
const SHARE: [f32; 6] = [1.0, 0.9, 0.76, 0.6, 0.44, 0.3];

/// What the pill says.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Phase {
    Listening,
    Thinking,
}

impl Phase {
    pub fn word(self) -> &'static str {
        match self {
            Phase::Listening => "LISTENING",
            Phase::Thinking => "THINKING",
        }
    }
}

/// What the pill shows once she is in this mood, given what it shows now (None: it is not there).
/// It opens only for listening: a typed question never brings it up. It stays while she thinks
/// about what she heard, and goes with anything else: her answer, a question of hers, nothing heard.
pub fn after(now: Option<Phase>, mood: Mood) -> Option<Phase> {
    match (now, mood) {
        (_, Mood::Listening) => Some(Phase::Listening),
        (Some(_), Mood::Thinking) => Some(Phase::Thinking),
        _ => None,
    }
}

/// How high the middle bar stands for this level (0 to 1 along the meter), as a share of its full
/// height. Nothing at all stays nothing: the voice service sends 0 for sound that is not speech.
pub fn lift(level: f32) -> f32 {
    if !level.is_finite() || level <= 0.0 {
        return 0.0;
    }
    ((level - FROM) / SPAN).clamp(0.12, 1.0)
}

/// The bars: the newest level stands in the middle and moves outwards, two bars per level, so a
/// word runs through the pill like a ripple and still reaches its ends within a tenth of a second.
#[derive(Debug, Default, Clone, PartialEq)]
pub struct Bars {
    newest: VecDeque<f32>,
    shown: [f32; BARS],
}

impl Bars {
    pub fn push(&mut self, level: f32) {
        self.newest.push_front(lift(level));
        self.newest.truncate(SHARE.len());
    }

    /// The microphone is closed: what was heard runs out of the pill.
    pub fn rest(&mut self) {
        self.newest.clear();
    }

    /// Where each bar is heading (0 to 1).
    pub fn wanted(&self) -> [f32; BARS] {
        let mut bars = [0.0; BARS];
        for (place, bar) in bars.iter_mut().enumerate() {
            let away = place.abs_diff(BARS / 2);
            *bar = self.newest.get(away / 2).copied().unwrap_or(0.0) * SHARE[away];
        }
        bars
    }

    /// One step of the bars towards where they are heading: up quickly, down slowly, as a level
    /// meter does. Returns them as they are to be drawn.
    pub fn step(&mut self) -> [f32; BARS] {
        let wanted = self.wanted();
        for (shown, wanted) in self.shown.iter_mut().zip(wanted) {
            let pull = if wanted > *shown { 0.55 } else { 0.2 };
            *shown += (wanted - *shown) * pull;
            if *shown < 0.004 {
                *shown = 0.0;
            }
        }
        self.shown
    }
}

/// The bars while she thinks: a slow wave from left to right, the same whatever was said.
pub fn thinking(seconds: f64) -> [f32; BARS] {
    let mut bars = [0.0; BARS];
    for (place, bar) in bars.iter_mut().enumerate() {
        *bar = (0.3 + 0.22 * (seconds * 5.0 - place as f64 * 0.7).sin()) as f32;
    }
    bars
}

const CSS: &str = "
window.abel-listen { background: none; }
.abel-listen-pill { background: rgba(13, 15, 21, 0.93); border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 26px; padding: 11px 22px 11px 20px; }
.abel-listen-word { color: #d5dbe8; font-size: 12px; font-weight: 700; letter-spacing: 2px; }
.abel-listen-words { color: #eef0f5; font-size: 13px; margin-left: 4px; }
";

/// How many characters of the words the pill shows before it cuts their start off.
const WORDS_CHARS: i32 = 54;

struct Open {
    window: gtk::Window,
    word: gtk::Label,
    words: gtk::Label,
    phase: Cell<Phase>,
    bars: RefCell<Bars>,
    tick: glib::SourceId,
}

pub struct Pill {
    app: gtk::Application,
    colour: Rc<Cell<Colour>>,
    open: RefCell<Option<Rc<Open>>>,
}

impl Pill {
    pub fn new(app: &gtk::Application) -> Rc<Pill> {
        if let Some(display) = gdk::Display::default() {
            let css = gtk::CssProvider::new();
            css.load_from_string(CSS);
            gtk::style_context_add_provider_for_display(&display, &css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
        }
        Rc::new(Pill { app: app.clone(), colour: Rc::new(Cell::new(Colour::default())), open: RefCell::new(None) })
    }

    pub fn set_colour(&self, colour: Colour) {
        self.colour.set(colour);
    }

    pub fn phase(&self) -> Option<Phase> {
        self.open.borrow().as_ref().map(|open| open.phase.get())
    }

    /// Show this (on the monitor in use when it is not up yet), or put the pill away.
    pub fn show(&self, phase: Option<Phase>, monitor: Option<&gdk::Monitor>) {
        let Some(phase) = phase else {
            if let Some(open) = self.open.take() {
                // The tick holds the bars and the drawing area: without it nothing of the pill is left.
                if let Ok(open) = Rc::try_unwrap(open) {
                    open.tick.remove();
                    open.window.destroy();
                }
            }
            return;
        };
        if self.open.borrow().is_none() {
            let built = self.build(phase, monitor);
            self.open.replace(Some(built));
        }
        if let Some(open) = self.open.borrow().as_ref() {
            if phase == Phase::Thinking {
                open.bars.borrow_mut().rest();
            }
            open.phase.set(phase);
            open.word.set_text(phase.word());
        }
    }

    /// How loud the user's voice is now (0 to 1 along the meter). `over`: the microphone has closed.
    pub fn level(&self, value: f32, over: bool) {
        if let Some(open) = self.open.borrow().as_ref() {
            if over {
                open.bars.borrow_mut().rest();
                if open.phase.get() == Phase::Listening {
                    // What was said is being worked out: no more of it comes.
                    open.phase.set(Phase::Thinking);
                    open.word.set_text(Phase::Thinking.word());
                }
            } else if open.phase.get() == Phase::Listening {
                open.bars.borrow_mut().push(value);
            }
        }
    }

    /// The user's words: as they form while they speak, then as they were heard. The newest end is
    /// what shows when they do not fit.
    pub fn words(&self, text: &str) {
        if let Some(open) = self.open.borrow().as_ref() {
            let text = text.trim();
            open.words.set_text(text);
            open.words.set_visible(!text.is_empty());
        }
    }

    fn build(&self, phase: Phase, monitor: Option<&gdk::Monitor>) -> Rc<Open> {
        let window = gtk::Window::builder().application(&self.app).decorated(false).resizable(false).build();
        window.add_css_class("abel-listen");
        window.init_layer_shell();
        window.set_namespace(Some("abel-listen"));
        window.set_layer(Layer::Overlay);
        window.set_keyboard_mode(KeyboardMode::None); // it never takes the keyboard
        window.set_exclusive_zone(-1);
        window.set_anchor(Edge::Bottom, true); // and no side: it stands in the middle
        window.set_margin(Edge::Bottom, ABOVE_EDGE);
        window.set_monitor(monitor);

        let pill = gtk::Box::new(gtk::Orientation::Horizontal, 12);
        pill.add_css_class("abel-listen-pill");
        let word = gtk::Label::new(Some(phase.word()));
        word.add_css_class("abel-listen-word");
        word.set_width_chars(10); // the longer word's width: the pill does not jump when it changes
        word.set_xalign(0.0);
        let area = gtk::DrawingArea::new();
        area.set_content_width((BARS as f64 * BAR.0 + (BARS as f64 - 1.0) * BAR.1) as i32);
        area.set_content_height(BAR.2 as i32);
        area.set_valign(gtk::Align::Center);
        let words = gtk::Label::new(None);
        words.add_css_class("abel-listen-words");
        words.set_single_line_mode(true);
        words.set_ellipsize(gtk::pango::EllipsizeMode::Start);
        words.set_max_width_chars(WORDS_CHARS);
        words.set_visible(false);
        pill.append(&word);
        pill.append(&area);
        pill.append(&words);
        window.set_child(Some(&pill));

        let heights = Rc::new(Cell::new([0.0f32; BARS]));
        let (drawn, colour) = (heights.clone(), self.colour.clone());
        area.set_draw_func(move |_, cr: &cairo::Context, _, tall| {
            let (red, green, blue) = colour.get().rgb();
            let tall = f64::from(tall);
            for (place, height) in drawn.get().iter().enumerate() {
                // A bar at rest is a dot: the pill is alive before the first word.
                let high = (f64::from(*height) * BAR.2).max(BAR.0);
                let (x, y, round) = (place as f64 * (BAR.0 + BAR.1), (tall - high) / 2.0, BAR.0 / 2.0);
                cr.new_sub_path();
                cr.arc(x + round, y + round, round, std::f64::consts::PI, 0.0);
                cr.arc(x + round, y + high - round, round, 0.0, std::f64::consts::PI);
                cr.close_path();
                cr.set_source_rgba(f64::from(red), f64::from(green), f64::from(blue), 0.55 + 0.45 * f64::from(*height).min(1.0));
                let _ = cr.fill();
            }
        });

        // Clicks go through it to whatever is underneath.
        window.connect_map(|window| {
            if let Some(surface) = window.surface() {
                surface.set_input_region(Some(&cairo::Region::create()));
            }
        });

        let started = Instant::now();
        let open = Rc::new_cyclic(|weak: &std::rc::Weak<Open>| {
            let (weak, area) = (weak.clone(), area.clone());
            let tick = glib::timeout_add_local(TICK, move || {
                let Some(open) = weak.upgrade() else { return glib::ControlFlow::Break };
                heights.set(match open.phase.get() {
                    Phase::Listening => open.bars.borrow_mut().step(),
                    Phase::Thinking => thinking(started.elapsed().as_secs_f64()),
                });
                area.queue_draw();
                glib::ControlFlow::Continue
            });
            Open { window: window.clone(), word, words, phase: Cell::new(phase), bars: RefCell::new(Bars::default()), tick }
        });
        window.present();
        open
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn it_opens_for_listening_stays_while_she_thinks_and_goes_with_anything_else() {
        assert_eq!(after(None, Mood::Listening), Some(Phase::Listening));
        assert_eq!(after(Some(Phase::Listening), Mood::Thinking), Some(Phase::Thinking));
        assert_eq!(after(Some(Phase::Thinking), Mood::Thinking), Some(Phase::Thinking));
        assert_eq!(after(Some(Phase::Thinking), Mood::Listening), Some(Phase::Listening)); // the key again
        assert_eq!(after(None, Mood::Thinking), None); // a typed question: no pill
        for mood in [Mood::Idle, Mood::Talking, Mood::Asking, Mood::Resting, Mood::Trouble, Mood::NoSignal] {
            assert_eq!(after(Some(Phase::Listening), mood), None, "{mood:?}");
            assert_eq!(after(Some(Phase::Thinking), mood), None, "{mood:?}");
        }
    }

    #[test]
    fn silence_is_flat_and_a_louder_voice_stands_higher() {
        assert_eq!(lift(0.0), 0.0);
        assert_eq!(lift(-1.0), 0.0);
        assert_eq!(lift(f32::NAN), 0.0);
        assert!(lift(0.1) > 0.0); // above the mark, however quiet: it shows
        assert!(lift(0.45) < lift(0.6) && lift(0.6) < lift(0.75));
        assert_eq!(lift(0.9), 1.0);
        assert_eq!(lift(1.0), 1.0);
    }

    #[test]
    fn a_level_starts_in_the_middle_and_runs_outwards() {
        let mut bars = Bars::default();
        assert_eq!(bars.wanted(), [0.0; BARS]);
        bars.push(0.9);
        let first = bars.wanted();
        assert_eq!(first[5], 1.0);
        assert!(first[4] > 0.8 && first[4] == first[6]); // the bars beside the middle rise with it
        assert!(first.iter().enumerate().all(|(place, bar)| (4..=6).contains(&place) || *bar == 0.0));
        bars.push(0.0);
        let second = bars.wanted();
        assert_eq!((second[5], second[4]), (0.0, 0.0));
        assert!(second[3] > 0.7 && second[3] == second[7] && second[2] > 0.5); // further out, on both sides
        for _ in 0..10 {
            bars.push(0.0);
        }
        assert_eq!(bars.wanted(), [0.0; BARS]); // and out of the pill
        bars.push(0.9);
        bars.rest();
        assert_eq!(bars.wanted(), [0.0; BARS]);
    }

    #[test]
    fn bars_rise_quickly_fall_slowly_and_come_to_rest() {
        let mut bars = Bars::default();
        bars.push(0.9);
        let up = bars.step()[5];
        assert!(up > 0.5 && up < 1.0);
        bars.rest();
        let down = bars.step()[5];
        assert!(down < up && down > up * 0.7);
        for _ in 0..60 {
            bars.step();
        }
        assert_eq!(bars.step(), [0.0; BARS]);
    }

    #[test]
    fn while_she_thinks_the_bars_move_by_themselves_within_the_pill() {
        let (one, two) = (thinking(0.0), thinking(0.4));
        assert_ne!(one, two);
        assert!(one.iter().chain(two.iter()).all(|bar| (0.05..=0.6).contains(bar)));
    }
}
