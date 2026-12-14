//! The microphone's meter on the Voice page: how loud the microphone is right now, with the
//! sensitivity mark on it. Sound left of the mark is ignored when she listens, so headphones
//! heard by the microphone are not taken for the user's voice. At the far left the mark means
//! "automatic": she learns how loud the room is herself.
//!
//! "Set it for me" measures the room (the user silent, their headphones playing), then a sentence
//! from the user, and proposes a mark between the two; the user takes it or not.
//!
//! The levels come from the core while the page shows (see `chat.rs`); only one meter exists at
//! a time, so the one on screen is kept here for the levels to find it.

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::time::{Duration, Instant};

use gtk::prelude::*;
use gtk::{cairo, glib};
use gtk4 as gtk;
use serde_json::Value;

use crate::protocol::Field;

/// How long the room is measured, and then the user's voice.
pub const ROOM: Duration = Duration::from_secs(4);
pub const VOICE: Duration = Duration::from_secs(5);
/// A voice has to stand this far above the room for a mark to fit between them.
const APART: f32 = 0.08;
/// Where between room and voice the mark goes: nearer the room, so a quiet word still counts.
const BETWEEN: f32 = 0.4;
const STILL: Duration = Duration::from_millis(400);

/// What a measurement found: how loud the room was, how loud the voice, and the mark proposed.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Proposal {
    pub room: f32,
    pub voice: f32,
    pub mark: f64,
}

/// The value below which this share of the levels lie (0 to 1). None when there are no levels.
fn share_below(levels: &[f32], share: f32) -> Option<f32> {
    let mut sorted: Vec<f32> = levels.iter().copied().filter(|level| level.is_finite()).collect();
    if sorted.is_empty() {
        return None;
    }
    sorted.sort_by(f32::total_cmp);
    let place = ((sorted.len() - 1) as f32 * share.clamp(0.0, 1.0)).round() as usize;
    Some(sorted[place])
}

/// A mark between the room and the voice. The room is taken at its loud moments (the beat in the
/// headphones, not the gaps), the voice at its ordinary loudness among the levels that stand above
/// the room (a sentence has pauses). None when the two cannot be told apart, or nothing was heard.
pub fn propose(room: &[f32], voice: &[f32], highest: f64) -> Option<Proposal> {
    let room = share_below(room, 0.95)?;
    let spoken: Vec<f32> = voice.iter().copied().filter(|level| *level > room).collect();
    let voice = share_below(&spoken, 0.5)?;
    if voice - room < APART {
        return None;
    }
    let mark = f64::from(room + (voice - room) * BETWEEN);
    Some(Proposal { room, voice, mark: ((mark * 100.0).round() / 100.0).clamp(0.01, highest) })
}

/// The mark in words.
pub fn mark_text(mark: f64) -> String {
    if mark <= 0.0 { "automatic".to_string() } else { format!("{:.0}%", mark * 100.0) }
}

fn percent(level: f32) -> String {
    format!("{:.0}%", level * 100.0)
}

/// What "Set it for me" is doing.
enum Measuring {
    No,
    Room { since: Instant, levels: Vec<f32> },
    Voice { since: Instant, room: Vec<f32>, levels: Vec<f32> },
}

struct Shown {
    area: gtk::DrawingArea,
    level: Rc<Cell<f32>>,
    measuring: Rc<RefCell<Measuring>>,
}

thread_local! {
    static SHOWN: RefCell<Option<Shown>> = const { RefCell::new(None) };
}

/// Whether the page that was drawn last has a meter.
pub fn built() -> bool {
    SHOWN.with(|shown| shown.borrow().is_some())
}

/// No page with a meter is shown any more.
pub fn forget() {
    SHOWN.with(|shown| shown.take());
}

/// The microphone's level right now (0 to 1 along the meter).
pub fn level(value: f32) {
    SHOWN.with(|shown| {
        if let Some(meter) = shown.borrow().as_ref() {
            // It falls back slowly, as a level meter does: a word stays readable.
            meter.level.set(value.max(meter.level.get() * 0.82));
            match &mut *meter.measuring.borrow_mut() {
                Measuring::Room { levels, .. } | Measuring::Voice { levels, .. } => levels.push(value),
                Measuring::No => {}
            }
            meter.area.queue_draw();
        }
    });
}

/// The control: the live level with the mark on it (a slider), the mark in words, and the button
/// that measures. `set` sends a new mark as the setting's value.
pub fn build(field: &Field, highest: f64, set: Rc<dyn Fn(Value)>) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 6);
    whole.add_css_class("abel-meter");
    let mark = field.value.as_f64().unwrap_or(0.0).clamp(0.0, highest);

    let level = Rc::new(Cell::new(0.0f32));
    let scale = gtk::Scale::with_range(gtk::Orientation::Horizontal, 0.0, highest, 0.01);
    scale.set_draw_value(false);
    scale.set_hexpand(true);
    scale.set_focus_on_click(false);
    scale.set_value(mark);
    scale.add_css_class("abel-meter-mark");
    let area = gtk::DrawingArea::new();
    area.set_content_height(26);
    area.add_css_class("abel-meter-level");
    area.set_hexpand(true);
    let (drawn, marked) = (level.clone(), scale.clone());
    area.set_draw_func(move |area, cr: &cairo::Context, wide, tall| {
        // The slider's mark travels from one end of the trough to the other: the level is drawn over
        // the same stretch, so the mark stands where its value is on the meter.
        let (inset, wide, tall) = (0.0, f64::from(wide), f64::from(tall));
        let (from, span, top, high): (f64, f64, f64, f64) = (inset, (wide - 2.0 * inset).max(1.0), tall / 2.0 - 4.0, 8.0);
        let colour = area.color();
        let (red, green, blue) = (f64::from(colour.red()), f64::from(colour.green()), f64::from(colour.blue()));
        let bar = |cr: &cairo::Context, upto: f64, alpha: f64| {
            let long = (span * upto.clamp(0.0, 1.0)).max(0.0);
            if long <= 0.0 {
                return;
            }
            let round = (high / 2.0).min(long / 2.0);
            cr.new_sub_path();
            cr.arc(from + round, top + high / 2.0, round, std::f64::consts::FRAC_PI_2, 3.0 * std::f64::consts::FRAC_PI_2);
            cr.arc(from + long - round, top + high / 2.0, round, 3.0 * std::f64::consts::FRAC_PI_2, std::f64::consts::FRAC_PI_2);
            cr.close_path();
            cr.set_source_rgba(red, green, blue, alpha);
            let _ = cr.fill();
        };
        let (now, at) = (f64::from(drawn.get()) / marked.adjustment().upper(), marked.value() / marked.adjustment().upper());
        bar(cr, 1.0, 0.13);
        // Sound that stays under the mark is ignored: it shows faintly. Sound that passes it counts.
        bar(cr, now, if at > 0.0 && now < at { 0.3 } else { 0.95 });
    });
    let stack = gtk::Overlay::new();
    stack.set_child(Some(&area));
    stack.add_overlay(&scale);
    stack.set_hexpand(true);
    let said = gtk::Label::new(Some(&mark_text(mark)));
    said.add_css_class("abel-slider-value");
    said.set_width_chars(9);
    said.set_xalign(1.0);
    let top = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    top.append(&stack);
    top.append(&said);
    whole.append(&top);

    let note = gtk::Label::new(Some(if mark > 0.0 { "Sound left of the mark is ignored." } else { "Automatic: she learns how loud the room is. Drag the mark to set it yourself." }));
    note.add_css_class("abel-row-note");
    note.set_xalign(0.0);
    note.set_wrap(true);
    note.set_hexpand(true);
    let measure = gtk::Button::with_label("Set it for me");
    measure.add_css_class("act");
    measure.set_focus_on_click(false);
    measure.set_valign(gtk::Align::Start);
    let (take, leave) = (gtk::Button::new(), gtk::Button::with_label("Keep mine"));
    for button in [&take, &leave] {
        button.add_css_class("act");
        button.add_css_class(if std::ptr::eq(button, &leave) { "quiet" } else { "secondary" });
        button.set_focus_on_click(false);
        button.set_valign(gtk::Align::Start);
        button.set_visible(false);
    }
    take.add_css_class("yes");
    let under = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    under.append(&note);
    under.append(&measure);
    under.append(&take);
    under.append(&leave);
    whole.append(&under);

    // The mark is sent once, when the slider has been still for a moment (as any slider's value is).
    let turn = Rc::new(Cell::new(0u32));
    {
        let (said, area, set, turn) = (said.clone(), area.clone(), set.clone(), turn.clone());
        scale.connect_value_changed(move |scale| {
            let at = (scale.value() * 100.0).round() / 100.0;
            said.set_text(&mark_text(at));
            area.queue_draw();
            turn.set(turn.get().wrapping_add(1));
            let (turn, mine, set) = (turn.clone(), turn.get(), set.clone());
            glib::timeout_add_local_once(STILL, move || {
                if turn.get() == mine {
                    set(serde_json::Number::from_f64(at).map_or(Value::Null, Value::Number));
                }
            });
        });
    }

    let measuring = Rc::new(RefCell::new(Measuring::No));
    let proposed = Rc::new(Cell::new(0.0f64));
    {
        let (measuring, note, measure, take, leave, proposed) = (measuring.clone(), note.clone(), measure.clone(), take.clone(), leave.clone(), proposed.clone());
        measure.clone().connect_clicked(move |_| {
            measuring.replace(Measuring::Room { since: Instant::now(), levels: Vec::new() });
            measure.set_visible(false);
            let (measuring, note, measure, take, leave, proposed) = (measuring.clone(), note.clone(), measure.clone(), take.clone(), leave.clone(), proposed.clone());
            glib::timeout_add_local(Duration::from_millis(200), move || {
                if note.root().is_none() {
                    return glib::ControlFlow::Break; // the page was redrawn: this measurement is gone
                }
                let mut state = measuring.borrow_mut();
                let left = |since: &Instant, whole: Duration| whole.saturating_sub(since.elapsed()).as_secs_f32().ceil() as u32;
                match &mut *state {
                    Measuring::Room { since, .. } if since.elapsed() < ROOM => {
                        note.set_text(&format!("Say nothing and leave your headphones playing… {}", left(since, ROOM)));
                    }
                    Measuring::Room { levels, .. } => {
                        let room = std::mem::take(levels);
                        *state = Measuring::Voice { since: Instant::now(), room, levels: Vec::new() };
                    }
                    Measuring::Voice { since, .. } if since.elapsed() < VOICE => {
                        note.set_text(&format!("Now say a sentence in your ordinary voice… {}", left(since, VOICE)));
                    }
                    Measuring::Voice { room, levels, .. } => {
                        let nothing = room.is_empty() && levels.is_empty();
                        let found = propose(room, levels, highest);
                        *state = Measuring::No;
                        measure.set_visible(true);
                        match found {
                            Some(found) => {
                                note.set_text(&format!("The room reached {}, your voice {}. A mark at {} sits between them.", percent(found.room), percent(found.voice), mark_text(found.mark)));
                                proposed.set(found.mark);
                                take.set_label(&format!("Use {}", mark_text(found.mark)));
                                take.set_visible(true);
                                leave.set_visible(true);
                                measure.set_visible(false);
                            }
                            None if nothing => note.set_text("No sound came from the microphone. Is the voice service running?"),
                            None => note.set_text("Your voice was not clearly louder than the room, so nothing was changed. Try again closer to the microphone."),
                        }
                        return glib::ControlFlow::Break;
                    }
                    Measuring::No => return glib::ControlFlow::Break,
                }
                glib::ControlFlow::Continue
            });
        });
    }
    {
        let (scale, take_too, leave_too, measure, proposed) = (scale.clone(), take.clone(), leave.clone(), measure.clone(), proposed.clone());
        take.connect_clicked(move |_| {
            scale.set_value(proposed.get()); // sent like a mark the user dragged there
            take_too.set_visible(false);
            leave_too.set_visible(false);
            measure.set_visible(true);
        });
    }
    {
        let (take, leave_too, measure, note) = (take.clone(), leave.clone(), measure.clone(), note.clone());
        leave.connect_clicked(move |_| {
            take.set_visible(false);
            leave_too.set_visible(false);
            measure.set_visible(true);
            note.set_text("Nothing was changed.");
        });
    }

    SHOWN.with(|shown| shown.replace(Some(Shown { area, level, measuring })));
    whole
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_mark_goes_between_the_room_and_the_voice_nearer_the_room() {
        let room: Vec<f32> = (0..80).map(|n| if n % 10 == 0 { 0.42 } else { 0.3 }).collect(); // music with a beat
        let voice: Vec<f32> = (0..100).map(|n| if n % 3 == 0 { 0.25 } else { 0.7 }).collect(); // a sentence with its pauses
        let found = propose(&room, &voice, 0.95).unwrap();
        assert_eq!((found.room, found.voice), (0.42, 0.7));
        assert!((found.mark - 0.53).abs() < 0.011, "{}", found.mark);
        assert!(f64::from(found.room) < found.mark && found.mark < f64::from(found.voice));
    }

    #[test]
    fn nothing_is_proposed_when_the_voice_does_not_stand_out_or_nothing_was_heard() {
        let room = vec![0.4f32; 50];
        assert_eq!(propose(&room, &[0.41; 50], 0.95), None); // as loud as the headphones
        assert_eq!(propose(&room, &[0.2; 50], 0.95), None); // quieter than the room: no voice at all
        assert_eq!(propose(&[], &[0.7; 50], 0.95), None);
        assert_eq!(propose(&room, &[], 0.95), None);
        assert_eq!(propose(&[f32::NAN], &[f32::NAN], 0.95), None);
    }

    #[test]
    fn a_proposed_mark_stays_inside_what_the_setting_takes() {
        let found = propose(&[0.9; 10], &[1.0; 10], 0.95).unwrap();
        assert!(found.mark <= 0.95);
        let quiet = propose(&[0.0; 10], &[0.5; 10], 0.95).unwrap();
        assert!(quiet.mark >= 0.01); // never 0: that would mean "automatic"
    }

    #[test]
    fn the_mark_is_said_in_words() {
        assert_eq!(mark_text(0.0), "automatic");
        assert_eq!(mark_text(0.43), "43%");
        assert_eq!(mark_text(0.95), "95%");
    }
}
