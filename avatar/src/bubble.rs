//! Her speech bubble: a small box with a tail that points at her. It is how she says something
//! without the chat box: a notice ("Claude Code is done"), and a spoken exchange (what was heard,
//! and her answer typed out in step with her voice). It takes no keyboard, goes away by itself a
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

/// A question can be answered yes only after this: a double click on the one before must not reach it.
pub const YES_AFTER: Duration = Duration::from_millis(400);

/// The bubble's width in pixels.
pub const WIDTH: i32 = 344;
/// How much of a text it shows; the rest is in the chat.
pub const TEXT_CHARS: usize = 320;
const TAIL: (f64, f64) = (18.0, 10.0);
/// With no answer after this long the bubble goes anyway.
const WAITS_AT_MOST: Duration = Duration::from_secs(90);

/// One thing to show.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Say {
    /// What the user said aloud, when this is a spoken exchange.
    pub you: Option<String>,
    /// A notice's heading.
    pub heading: Option<String>,
    /// What she says; None while she is still thinking about what was heard.
    pub text: Option<String>,
    /// Milliseconds per character when the text is typed out with her voice.
    pub pace: Option<f64>,
    /// A question that needs a yes or a no: its details, short (see `ask_lines`). The text is the question.
    pub ask: Option<Vec<String>>,
    /// Which question that is: the answer given in the bubble is for this one and no other.
    pub ask_id: Option<String>,
    /// A notice: she stays on screen after it until the user puts her away. Its card goes by
    /// itself like any other, only later (`notice_seconds`).
    pub stay: bool,
    /// The terminal it is about: a button opens the app there.
    pub terminal: Option<String>,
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
pub const NOT_WHOLE: &str = "all of it: click her";

/// How long the bubble stays once its text is complete: 10 to 15 seconds, by length.
pub fn stays_seconds(chars: usize) -> u64 {
    10 + (chars as u64 / 40).min(5)
}

/// A notice's card: 20 to 25 seconds. It came unasked, so it gets twice the time of an answer.
pub fn notice_seconds(chars: usize) -> u64 {
    stays_seconds(chars) + 10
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

type Answer = Box<dyn Fn(&str, bool)>;
type Open = Box<dyn Fn(&str)>;

pub struct Bubble {
    window: gtk::Window,
    you: gtk::Label,
    heading: gtk::Label,
    text: gtk::Label,
    tails: [gtk::DrawingArea; 2], // above the box (it is under her), below the box (it is over her)
    tail_at: Rc<Cell<f64>>,
    leaving: RefCell<Option<glib::SourceId>>,
    typing: RefCell<Option<glib::SourceId>>,
    details: gtk::Label,
    buttons: gtk::Box,
    /// The question open in it (its id): a click beside the buttons does not put it away.
    asking: RefCell<Option<String>>,
    stay: Cell<bool>,
    /// Told when it has gone by itself (its text was up long enough, or a question ran out).
    gone: RefCell<Option<Box<dyn Fn()>>>,
    answer: RefCell<Option<Answer>>,
    /// "Open the app", and the terminal that is shown there then.
    open: gtk::Button,
    about: RefCell<Option<String>>,
    opens: RefCell<Option<Open>>,
}

pub const CSS: &str = "
window.abel-bubble { background: none; }
.abel-bubble-box { background-color: #0d1016; background-image: radial-gradient(ellipse 90% 70% at 50% 0%, alpha(@abel_accent, 0.13), transparent 75%); box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.26); border-radius: 15px; padding: 12px 16px 13px 16px; font-family: 'Adwaita Sans', Inter, sans-serif; }
.abel-bubble-you { color: #7d8594; font-size: 12px; }
.abel-bubble-heading { color: @abel_accent; font-size: 12px; font-weight: 600; }
.abel-bubble-text { color: #eceff4; font-size: 13.5px; }
.abel-bubble-details { color: #b4bac6; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', monospace; font-size: 10.5px; }
.abel-bubble-buttons button { background: rgba(255,255,255,0.06); color: #eceff4; border: none; border-radius: 999px; padding: 4px 18px; min-height: 20px; font-size: 12.5px; font-weight: 500; box-shadow: none; text-shadow: none; }
.abel-bubble-buttons button.yes { background: @abel_accent; color: #06120c; }
.abel-bubble-buttons button.yes:hover { background: shade(@abel_accent, 1.12); }
.abel-bubble-buttons button:hover { background: rgba(255,255,255,0.11); }
";

impl Bubble {
    pub fn new(app: &gtk::Application) -> Rc<Bubble> {
        let window = gtk::Window::builder().application(app).decorated(false).resizable(false).build();
        window.add_css_class("abel-bubble");
        window.init_layer_shell();
        window.set_namespace(Some("abel-bubble"));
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
        let (you, heading, text) = (label("abel-bubble-you"), label("abel-bubble-heading"), label("abel-bubble-text"));
        let inside = gtk::Box::new(gtk::Orientation::Vertical, 4);
        inside.add_css_class("abel-bubble-box");
        inside.set_size_request(WIDTH, -1);
        inside.append(&you);
        inside.append(&heading);
        inside.append(&text);
        let details = label("abel-bubble-details");
        details.set_max_width_chars(48);
        inside.append(&details);
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        buttons.add_css_class("abel-bubble-buttons");
        buttons.set_halign(gtk::Align::End);
        buttons.set_margin_top(3);
        buttons.set_visible(false);
        let (no, yes) = (gtk::Button::with_label("No"), gtk::Button::with_label("Yes"));
        yes.add_css_class("yes");
        buttons.append(&no);
        buttons.append(&yes);
        inside.append(&buttons);
        let open = gtk::Button::with_label("Open the app");
        let open_row = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        open_row.add_css_class("abel-bubble-buttons");
        open_row.append(&open);
        open.set_halign(gtk::Align::End);
        open.set_hexpand(true);
        open.set_margin_top(3);
        open.set_visible(false);
        inside.append(&open_row);

        let tail_at = Rc::new(Cell::new(f64::from(WIDTH) / 2.0));
        let tail = |down: bool| {
            let area = gtk::DrawingArea::new();
            area.set_content_width(WIDTH);
            area.set_content_height(TAIL.1 as i32);
            area.set_visible(false);
            let at = tail_at.clone();
            area.set_draw_func(move |_, cr: &cairo::Context, _, _| {
                // A triangle in the box's colour with the box's edge, its point towards her.
                let (x, half, tall) = (at.get(), TAIL.0 / 2.0, TAIL.1);
                let (base, point) = if down { (-1.0, tall - 1.0) } else { (tall + 1.0, 1.0) };
                cr.move_to(x - half, base);
                cr.line_to(x, point);
                cr.line_to(x + half, base);
                cr.set_source_rgba(0.051, 0.063, 0.086, 0.0); // no point any more: the card floats under her, the gap is kept
                let _ = cr.fill();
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
            details, buttons, asking: RefCell::new(None), answer: RefCell::new(None), stay: Cell::new(false), gone: RefCell::new(None), open, about: RefCell::default(), opens: RefCell::default(),
        });
        for (button, approved) in [(no, false), (yes, true)] {
            let weak = Rc::downgrade(&bubble);
            button.connect_clicked(move |_| {
                if let Some(bubble) = weak.upgrade() {
                    bubble.answered(approved);
                }
            });
        }
        let weak = Rc::downgrade(&bubble);
        bubble.open.connect_clicked(move |_| {
            let Some(bubble) = weak.upgrade() else { return };
            let Some(id) = bubble.about.take() else { return };
            bubble.hide();
            if let Some(tell) = bubble.opens.borrow().as_ref() {
                tell(&id);
            }
        });
        let click = gtk::GestureClick::new();
        let weak = Rc::downgrade(&bubble);
        click.connect_pressed(move |_, _, _, _| {
            if let Some(bubble) = weak.upgrade().filter(|bubble| bubble.asking.borrow().is_none() && bubble.about.borrow().is_none()) {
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

    /// Who opens the app at a terminal.
    pub fn on_open(&self, tell: impl Fn(&str) + 'static) {
        self.opens.replace(Some(Box::new(tell)));
    }

    /// The question in the bubble got its answer (a button, or no answer in time, which is a no).
    fn answered(&self, approved: bool) {
        self.take_clicks(false);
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

    /// Put it under her: its left edge and its top on the monitor, and where along its width the
    /// tail (which points up at her) is.
    pub fn put(&self, left: i32, top: i32, tail: i32) {
        for (edge, margin) in [(Edge::Left, Some(left)), (Edge::Top, Some(top)), (Edge::Bottom, None), (Edge::Right, None)] {
            self.window.set_anchor(edge, margin.is_some());
            self.window.set_margin(edge, margin.unwrap_or(0));
        }
        self.tail_at.set(f64::from(tail));
        self.tails[0].set_visible(true);
        self.tails[1].set_visible(false);
        self.tails[0].queue_draw();
    }

    /// Show this. Everything in it is plain text; only her own words get bold and code marks.
    /// Who is told when it has gone by itself.
    pub fn on_gone(&self, tell: impl Fn() + 'static) {
        self.gone.replace(Some(Box::new(tell)));
    }

    /// It takes clicks only while it asks something (its two buttons); otherwise the pointer goes
    /// straight through it to whatever is underneath, like the rest of her overlay.
    fn take_clicks(&self, takes: bool) {
        if let Some(surface) = self.window.surface() {
            surface.set_input_region(if takes { None } else { Some(cairo::Region::create()) }.as_ref());
        }
    }

    /// Only the one button takes the pointer, where it stands; the rest of the card lets it through.
    fn take_clicks_there(self: &Rc<Self>) {
        let weak = Rc::downgrade(self);
        glib::timeout_add_local_once(Duration::from_millis(120), move || { // once it has its place
            let Some(bubble) = weak.upgrade().filter(|bubble| bubble.about.borrow().is_some()) else { return };
            if let (Some(surface), Some(at)) = (bubble.window.surface(), bubble.open.compute_bounds(&bubble.window)) {
                let place = cairo::RectangleInt::new(at.x() as i32, at.y() as i32, at.width().ceil() as i32, at.height().ceil() as i32);
                surface.set_input_region(Some(&cairo::Region::create_rectangle(&place)));
            }
        });
    }

    /// Its text is whole: it goes after a while that fits its length. A notice is given a little
    /// longer (nobody was looking when it came); she herself stays after it, the card does not.
    fn read_and_go(self: &Rc<Self>, chars: usize) {
        self.leave_in(Duration::from_secs(if self.stay.get() { notice_seconds(chars) } else { stays_seconds(chars) }));
    }

    pub fn say(self: &Rc<Self>, say: Say) {
        self.stop_timers();
        self.stay.set(say.stay);
        self.open.set_visible(say.terminal.is_some());
        self.about.replace(say.terminal);
        self.asking.take(); // a question still open here was answered elsewhere, or is replaced
        self.buttons.set_visible(false);
        self.details.set_visible(false);
        let set = |label: &gtk::Label, text: Option<String>| {
            label.set_visible(text.is_some());
            label.set_text(text.as_deref().unwrap_or(""));
        };
        set(&self.you, say.you.map(|you| format!("> you: {}", shown_text(&you))));
        set(&self.heading, say.heading);
        let Some(text) = say.text.map(|text| shown_text(&text)) else {
            set(&self.text, None);
            self.window.present();
            self.take_clicks(false);
            return self.leave_in(WAITS_AT_MOST); // she is thinking: the answer replaces this
        };
        self.text.set_visible(true);
        if let Some(lines) = say.ask {
            // A question: asked whole at once, with its details and the two buttons. It waits for
            // the answer; none in time is a no.
            self.text.set_text(&text);
            set(&self.details, Some(lines.join("\n")).filter(|lines| !lines.is_empty()));
            let Some(id) = say.ask_id else { return self.hide() }; // a question nobody could be told the answer to
            self.buttons.set_visible(true);
            if let Some(yes) = self.buttons.last_child() {
                yes.set_sensitive(false);
                let (weak, asked) = (Rc::downgrade(self), id.clone());
                glib::timeout_add_local_once(YES_AFTER, move || {
                    if weak.upgrade().is_some_and(|bubble| bubble.asking.borrow().as_ref() == Some(&asked)) {
                        yes.set_sensitive(true);
                    }
                });
            }
            self.asking.replace(Some(id));
            self.window.present();
            self.take_clicks(true);
            return self.leave_in(WAITS_AT_MOST);
        }
        let chars: Vec<char> = text.chars().collect();
        let marked = crate::text::shown(&text);
        let marked = gtk::pango::parse_markup(&marked, '\0').is_ok().then_some(marked);
        let finish = move |bubble: &Bubble| match marked.as_deref() {
            Some(marked) => bubble.text.set_markup(marked),
            None => bubble.text.set_text(&text),
        };
        match say.pace {
            None => {
                finish(self);
                self.read_and_go(chars.len());
            }
            Some(pace) => {
                // Typed out by the clock, in step with her voice; whole and formatted at the end.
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
                    bubble.read_and_go(chars.len());
                    glib::ControlFlow::Break
                });
                self.typing.replace(Some(timer));
            }
        }
        self.window.present();
        self.take_clicks(false);
        if self.about.borrow().is_some() {
            self.take_clicks_there();
        }
    }

    /// Put it away. A question open in it is NOT answered by this: the chat box has it too.
    pub fn hide(&self) {
        self.asking.take();
        self.about.take();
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
                if let Some(tell) = bubble.gone.borrow().as_ref() {
                    tell();
                }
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
        assert_eq!((notice_seconds(20), notice_seconds(100_000)), (20, 25)); // a notice's card goes too, later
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
        assert_eq!(lines.last().unwrap(), "all of it: click her");
        // More details than fit: the first ones, and the pointer to the rest.
        let many: Vec<_> = (0..9).map(|n| pair(&format!("K{n}"), "v")).collect();
        let lines = ask_lines(&many);
        assert_eq!((lines.len(), lines[5].as_str(), lines[6].as_str()), (ASK_LINES + 1, "k5  v", "all of it: click her"));
    }

}
