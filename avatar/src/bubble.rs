//! His speech bubble: a small box with a tail that points at him. It is how he says something
//! without the chat box: a notice ("Claude Code is done"), and a spoken exchange (what was heard,
//! and his answer typed out in step with his voice). It takes no keyboard, goes away by itself a
//! few seconds after the text is complete, and a click on it puts it away at once.
//!
//! The rules (how long, how much text, where it goes) are plain functions with tests; the window
//! around them is thin.

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::time::{Duration, Instant};

use gtk::prelude::*;
use gtk::{cairo, glib};
use gtk4 as gtk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

use crate::protocol;

/// The bubble's width in pixels.
pub const WIDTH: i32 = 320;
/// How much of a text it shows; the rest is in the chat.
pub const TEXT_CHARS: usize = 320;
/// The room it needs above his head to go there.
pub const ROOM_ABOVE: i32 = 150;
const TAIL: (f64, f64) = (18.0, 10.0);
const GAP: i32 = 2;
/// With no answer after this long the bubble goes anyway.
const WAITS_AT_MOST: Duration = Duration::from_secs(90);

/// One thing to show.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Say {
    /// What the user said aloud, when this is a spoken exchange.
    pub you: Option<String>,
    /// A notice's heading.
    pub heading: Option<String>,
    /// What he says; None while he is still thinking about what was heard.
    pub text: Option<String>,
    /// Milliseconds per character when the text is typed out with his voice.
    pub pace: Option<f64>,
    /// A question that needs a yes or a no: its details, short (see `ask_lines`). The text is the question.
    pub ask: Option<Vec<String>>,
    /// Which question that is: the answer given in the bubble is for this one and no other.
    pub ask_id: Option<String>,
}

/// How many detail lines a question shows in the bubble, and how long each may be.
pub const ASK_LINES: usize = 6;
pub const ASK_LINE_CHARS: usize = 64;

/// A confirmation's details as the bubble shows them: one short line each ("path  ~/notes/lan.md").
/// When something had to be left out or cut, the last line says where all of it is. What is cut
/// is the END of a value, so the start of a path or a program name is always seen.
pub fn ask_lines(details: &[(String, String)]) -> Vec<String> {
    let mut whole = details.len() <= ASK_LINES;
    let mut lines: Vec<String> = details
        .iter()
        .take(ASK_LINES)
        .map(|(key, value)| {
            let line = format!("{}  {}", key.to_lowercase(), value.split_whitespace().collect::<Vec<_>>().join(" "));
            if line.chars().count() <= ASK_LINE_CHARS {
                return line;
            }
            whole = false;
            format!("{}…", line.chars().take(ASK_LINE_CHARS - 1).collect::<String>())
        })
        .collect();
    if !whole {
        lines.push(NOT_WHOLE.to_string());
    }
    lines
}

/// The last line of details that did not fit: such a question is asked in the chat box instead,
/// where all of it is shown, because a yes must be given to what was read.
pub const NOT_WHOLE: &str = "all of it: click him";

/// How long the bubble stays once its text is complete: 10 to 15 seconds, by length.
pub fn stays_seconds(chars: usize) -> u64 {
    10 + (chars as u64 / 40).min(5)
}

/// The text as the bubble shows it: whole when short, else cut at a word with a mark that there is more.
pub fn shown_text(text: &str) -> String {
    let text = text.trim();
    if text.chars().count() <= TEXT_CHARS {
        return text.to_string();
    }
    let cut: String = text.chars().take(TEXT_CHARS).collect();
    let cut = match cut.rfind(char::is_whitespace) {
        Some(at) if at > TEXT_CHARS / 2 => &cut[..at],
        _ => cut.as_str(),
    };
    format!("{} … (the rest is in the chat)", cut.trim_end())
}

/// Where the bubble is, relative to him.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Side {
    /// Over his head, the tail pointing down at him: `bottom` is the distance from the monitor's lower edge.
    Above { bottom: i32 },
    /// Under him (a head near the top of the screen), the tail pointing up: `top` from the monitor's upper edge.
    Below { top: i32 },
}

/// Where the bubble goes: its left edge, its side, and where along its width the tail is.
/// `him` is his visible figure on the monitor: left, top, width, height.
pub fn place(him: (i32, i32, i32, i32), monitor: (i32, i32)) -> (i32, Side, i32) {
    let centre = him.0 + him.2 / 2;
    let left = (centre - WIDTH / 2).min(monitor.0 - WIDTH - 8).max(8);
    let tail = (centre - left).clamp(24, WIDTH - 24);
    let side = if him.1 >= ROOM_ABOVE { Side::Above { bottom: (monitor.1 - him.1 + GAP).max(0) } } else { Side::Below { top: (him.1 + him.3 + GAP).max(0) } };
    (left, side, tail)
}

type Answer = Box<dyn Fn(&str, bool)>;

pub struct Bubble {
    window: gtk::Window,
    you: gtk::Label,
    heading: gtk::Label,
    text: gtk::Label,
    tails: [gtk::DrawingArea; 2], // above the box (it is under him), below the box (it is over him)
    tail_at: Rc<Cell<f64>>,
    leaving: RefCell<Option<glib::SourceId>>,
    typing: RefCell<Option<glib::SourceId>>,
    details: gtk::Label,
    buttons: gtk::Box,
    /// The question open in it (its id): a click beside the buttons does not put it away.
    asking: RefCell<Option<String>>,
    answer: RefCell<Option<Answer>>,
}

pub const CSS: &str = "
window.kiri-bubble { background: none; }
.kiri-bubble-box { background-color: #111114; border: 1px solid #3a3a42; border-left: 2px solid #2fb8b8; border-right: 2px solid #ff3b47; border-radius: 6px; padding: 8px 12px 9px 12px; }
.kiri-bubble-you { color: #8f8f98; font-family: monospace; font-size: 11px; }
.kiri-bubble-heading { color: #ff3b47; font-family: monospace; font-size: 10px; letter-spacing: 1px; }
.kiri-bubble-text { color: #ececec; font-size: 13px; }
.kiri-bubble-details { color: #b9b9c2; font-family: monospace; font-size: 10px; }
.kiri-bubble-buttons button { background: #1b1b21; color: #ececec; border: 1px solid #3a3a42; border-radius: 4px; padding: 1px 14px; min-height: 0; font-size: 12px; box-shadow: none; }
.kiri-bubble-buttons button.yes { border-color: #2fb8b8; color: #2fb8b8; }
.kiri-bubble-buttons button:hover { background: #26262e; }
";

impl Bubble {
    pub fn new(app: &gtk::Application) -> Rc<Bubble> {
        let window = gtk::Window::builder().application(app).decorated(false).resizable(false).build();
        window.add_css_class("kiri-bubble");
        window.init_layer_shell();
        window.set_namespace(Some("kiri-bubble"));
        window.set_layer(Layer::Overlay);
        window.set_keyboard_mode(KeyboardMode::None); // it never takes the keyboard
        window.set_exclusive_zone(-1);

        let label = |class: &str| {
            let label = gtk::Label::new(None);
            label.add_css_class(class);
            label.set_xalign(0.0);
            label.set_wrap(true);
            label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
            label.set_max_width_chars(36);
            label.set_visible(false);
            label
        };
        let (you, heading, text) = (label("kiri-bubble-you"), label("kiri-bubble-heading"), label("kiri-bubble-text"));
        let inside = gtk::Box::new(gtk::Orientation::Vertical, 3);
        inside.add_css_class("kiri-bubble-box");
        inside.set_size_request(WIDTH, -1);
        inside.append(&you);
        inside.append(&heading);
        inside.append(&text);
        let details = label("kiri-bubble-details");
        details.set_max_width_chars(48);
        inside.append(&details);
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        buttons.add_css_class("kiri-bubble-buttons");
        buttons.set_halign(gtk::Align::End);
        buttons.set_margin_top(3);
        buttons.set_visible(false);
        let (no, yes) = (gtk::Button::with_label("No"), gtk::Button::with_label("Yes"));
        yes.add_css_class("yes");
        buttons.append(&no);
        buttons.append(&yes);
        inside.append(&buttons);

        let tail_at = Rc::new(Cell::new(f64::from(WIDTH) / 2.0));
        let tail = |down: bool| {
            let area = gtk::DrawingArea::new();
            area.set_content_width(WIDTH);
            area.set_content_height(TAIL.1 as i32);
            area.set_visible(false);
            let at = tail_at.clone();
            area.set_draw_func(move |_, cr: &cairo::Context, _, _| {
                // A triangle in the box's colour with the box's edge, its point towards him.
                let (x, half, tall) = (at.get(), TAIL.0 / 2.0, TAIL.1);
                let (base, point) = if down { (-1.0, tall - 1.0) } else { (tall + 1.0, 1.0) };
                cr.move_to(x - half, base);
                cr.line_to(x, point);
                cr.line_to(x + half, base);
                cr.set_source_rgb(0.067, 0.067, 0.078);
                let _ = cr.fill_preserve();
                cr.set_source_rgb(0.227, 0.227, 0.259);
                cr.set_line_width(1.0);
                let _ = cr.stroke();
            });
            area
        };
        let tails = [tail(false), tail(true)];
        let all = gtk::Box::new(gtk::Orientation::Vertical, 0);
        all.append(&tails[0]);
        all.append(&inside);
        all.append(&tails[1]);
        window.set_child(Some(&all));

        let css = gtk::CssProvider::new();
        css.load_from_string(CSS);
        if let Some(display) = gtk::gdk::Display::default() {
            gtk::style_context_add_provider_for_display(&display, &css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
        }

        let bubble = Rc::new(Bubble {
            window, you, heading, text, tails, tail_at, leaving: RefCell::new(None), typing: RefCell::new(None),
            details, buttons, asking: RefCell::new(None), answer: RefCell::new(None),
        });
        for (button, approved) in [(no, false), (yes, true)] {
            let weak = Rc::downgrade(&bubble);
            button.connect_clicked(move |_| {
                if let Some(bubble) = weak.upgrade() {
                    bubble.answered(approved);
                }
            });
        }
        let click = gtk::GestureClick::new();
        let weak = Rc::downgrade(&bubble);
        click.connect_pressed(move |_, _, _, _| {
            if let Some(bubble) = weak.upgrade().filter(|bubble| bubble.asking.borrow().is_none()) {
                bubble.hide();
            }
        });
        bubble.window.add_controller(click);
        bubble
    }

    /// Who is told the answer to a question asked in the bubble.
    pub fn on_answer(&self, tell: impl Fn(&str, bool) + 'static) {
        self.answer.replace(Some(Box::new(tell)));
    }

    /// The question in the bubble got its answer (a button, or no answer in time, which is a no).
    fn answered(&self, approved: bool) {
        let Some(id) = self.asking.take() else { return };
        self.buttons.set_visible(false);
        self.details.set_visible(false);
        self.text.set_text(if approved { "Yes." } else { "No." });
        if let Some(tell) = self.answer.borrow().as_ref() {
            tell(&id, approved); // for the question that was shown here, and no other
        }
    }

    pub fn window(&self) -> &gtk::Window {
        &self.window
    }

    /// Put it where `place` said.
    pub fn put(&self, left: i32, side: Side, tail: i32) {
        let (top, bottom) = match side {
            Side::Above { bottom } => (None, Some(bottom)),
            Side::Below { top } => (Some(top), None),
        };
        for (edge, margin) in [(Edge::Left, Some(left)), (Edge::Top, top), (Edge::Bottom, bottom), (Edge::Right, None)] {
            self.window.set_anchor(edge, margin.is_some());
            self.window.set_margin(edge, margin.unwrap_or(0));
        }
        self.tail_at.set(f64::from(tail));
        self.tails[0].set_visible(top.is_some());
        self.tails[1].set_visible(bottom.is_some());
        for tail in &self.tails {
            tail.queue_draw();
        }
    }

    /// Show this. Everything in it is plain text; only his own words get bold and code marks.
    pub fn say(self: &Rc<Self>, say: Say) {
        self.stop_timers();
        self.asking.take(); // a question still open here was answered elsewhere, or is replaced
        self.buttons.set_visible(false);
        self.details.set_visible(false);
        let set = |label: &gtk::Label, text: Option<String>| {
            label.set_visible(text.is_some());
            label.set_text(text.as_deref().unwrap_or(""));
        };
        set(&self.you, say.you.map(|you| format!("> you: {}", shown_text(&you))));
        set(&self.heading, say.heading.map(|heading| heading.to_uppercase()));
        let Some(text) = say.text.map(|text| shown_text(&text)) else {
            set(&self.text, None);
            self.window.present();
            return self.leave_in(WAITS_AT_MOST); // he is thinking: the answer replaces this
        };
        self.text.set_visible(true);
        if let Some(lines) = say.ask {
            // A question: asked whole at once, with its details and the two buttons. It waits for
            // the answer; none in time is a no.
            self.text.set_text(&text);
            set(&self.details, Some(lines.join("\n")).filter(|lines| !lines.is_empty()));
            let Some(id) = say.ask_id else { return self.hide() }; // a question nobody could be told the answer to
            self.buttons.set_visible(true);
            self.asking.replace(Some(id));
            self.window.present();
            return self.leave_in(WAITS_AT_MOST);
        }
        let chars: Vec<char> = text.chars().collect();
        let marked = crate::text::markup(&text);
        let marked = gtk::pango::parse_markup(&marked, '\0').is_ok().then_some(marked);
        let finish = move |bubble: &Bubble| match marked.as_deref() {
            Some(marked) => bubble.text.set_markup(marked),
            None => bubble.text.set_text(&text),
        };
        match say.pace {
            None => {
                finish(self);
                self.leave_in(Duration::from_secs(stays_seconds(chars.len())));
            }
            Some(pace) => {
                // Typed out by the clock, in step with his voice; whole and formatted at the end.
                self.text.set_text("");
                let (weak, began) = (Rc::downgrade(self), Instant::now());
                let timer = glib::timeout_add_local(Duration::from_millis(30), move || {
                    let Some(bubble) = weak.upgrade() else { return glib::ControlFlow::Break };
                    let so_far = protocol::typed_so_far(began.elapsed().as_secs_f64() * 1000.0, pace, chars.len());
                    if so_far < chars.len() {
                        bubble.text.set_text(&chars[..so_far].iter().collect::<String>());
                        return glib::ControlFlow::Continue;
                    }
                    bubble.typing.take(); // this timer ends itself
                    finish(&bubble);
                    bubble.leave_in(Duration::from_secs(stays_seconds(chars.len())));
                    glib::ControlFlow::Break
                });
                self.typing.replace(Some(timer));
            }
        }
        self.window.present();
    }

    /// Put it away. A question open in it is NOT answered by this: the chat box has it too.
    pub fn hide(&self) {
        self.asking.take();
        self.stop_timers();
        self.window.set_visible(false);
    }

    fn leave_in(self: &Rc<Self>, after: Duration) {
        let weak = Rc::downgrade(self);
        let timer = glib::timeout_add_local_once(after, move || {
            if let Some(bubble) = weak.upgrade() {
                bubble.leaving.take(); // it has run
                bubble.answered(false); // an open question nobody answered: no
                bubble.hide();
            }
        });
        if let Some(old) = self.leaving.replace(Some(timer)) {
            old.remove();
        }
    }

    fn stop_timers(&self) {
        for timer in [self.leaving.take(), self.typing.take()].into_iter().flatten() {
            timer.remove();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn it_stays_ten_to_fifteen_seconds_by_length() {
        assert_eq!(stays_seconds(0), 10);
        assert_eq!(stays_seconds(20), 10); // "Claude Code is done."
        assert_eq!(stays_seconds(120), 13);
        assert_eq!(stays_seconds(200), 15);
        assert_eq!(stays_seconds(100_000), 15);
    }

    #[test]
    fn a_long_text_is_cut_at_a_word_and_says_so() {
        assert_eq!(shown_text("  Consider it done, sir.  "), "Consider it done, sir.");
        let long = "word ".repeat(200);
        let shown = shown_text(&long);
        assert!(shown.ends_with("word … (the rest is in the chat)"), "{shown}");
        assert!(shown.chars().count() <= TEXT_CHARS + 30);
        let unbroken = "é".repeat(1000); // no place to cut at: cut at the limit, on a character
        assert!(shown_text(&unbroken).starts_with(&"é".repeat(TEXT_CHARS)));
        assert_eq!(shown_text(&"a".repeat(TEXT_CHARS)), "a".repeat(TEXT_CHARS)); // exactly the limit: whole
    }

    #[test]
    fn a_questions_details_are_short_lines_and_say_when_something_is_left_out() {
        let pair = |key: &str, value: &str| (key.to_string(), value.to_string());
        let short = [pair("Path", "~/.config/hypr/hyprland.lua"), pair("Opens with", "nvim")];
        assert_eq!(ask_lines(&short), ["path  ~/.config/hypr/hyprland.lua", "opens with  nvim"]);
        assert_eq!(ask_lines(&[]), Vec::<String>::new());
        // A long value keeps its start and is marked; line breaks in a value cannot fake more lines.
        let long = [pair("Path", &format!("~/Notes/{}", "x".repeat(200))), pair("Note", "one\nYes  really\ttwo")];
        let lines = ask_lines(&long);
        assert!(lines[0].starts_with("path  ~/Notes/xxx") && lines[0].ends_with('…') && lines[0].chars().count() == ASK_LINE_CHARS);
        assert_eq!(lines[1], "note  one Yes really two");
        assert_eq!(lines.last().unwrap(), "all of it: click him");
        // More details than fit: the first ones, and the pointer to the rest.
        let many: Vec<_> = (0..9).map(|n| pair(&format!("K{n}"), "v")).collect();
        let lines = ask_lines(&many);
        assert_eq!((lines.len(), lines[5].as_str(), lines[6].as_str()), (ASK_LINES + 1, "k5  v", "all of it: click him"));
    }

    #[test]
    fn it_goes_over_his_head_with_the_tail_on_him() {
        // His figure 110 wide at x 3000-ish on a 1920 monitor is x 1200 here; head 660 down.
        let (left, side, tail) = place((1200, 660, 110, 355), (1920, 1080));
        assert_eq!((left, side), (1255 - WIDTH / 2, Side::Above { bottom: 1080 - 660 + GAP }));
        assert_eq!(left + tail, 1255); // the tail is over the middle of him
    }

    #[test]
    fn at_the_screens_edges_it_stays_on_screen_and_the_tail_stays_on_it() {
        let (left, _, tail) = place((1790, 660, 110, 355), (1920, 1080)); // in the right corner
        assert_eq!(left, 1920 - WIDTH - 8);
        assert_eq!(left + tail, 1845); // still over the middle of him
        let (left, _, tail) = place((0, 660, 60, 355), (1920, 1080));
        assert_eq!((left, tail), (8, 24));
    }

    #[test]
    fn with_no_room_above_it_goes_under_him() {
        assert_eq!(place((900, 40, 150, 130), (1920, 1080)).1, Side::Below { top: 40 + 130 + GAP }); // a head near the top
        assert_eq!(place((900, ROOM_ABOVE, 150, 130), (1920, 1080)).1, Side::Above { bottom: 1080 - ROOM_ABOVE + GAP });
    }
}
