//! One of the owner's terminals on the screen: GNOME's terminal widget (VTE) without a process. What is
//! printed comes from the core over a connection of its own, and what is typed goes up the same way.
//! Closing the view ends the connection; the terminal itself lives in the core's tmux and goes on.

use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};
use std::time::{Duration, Instant};

use gtk::{gdk, glib};
use gtk4 as gtk;
use vte4::prelude::*;

use crate::terminal_rules::{self as rules, Down};
use crate::wire::Wire;

/// A new size is sent when it has stood still for this long (every one brings a whole new screen).
const SETTLED: Duration = Duration::from_millis(150);
/// At most this much is taken from the core in one turn. VTE does not say how far behind it is; what
/// waits in the socket is what makes the core skip. The turn is a clock and not the window's pictures:
/// on another workspace there are none, and the core gives up a stream that nobody reads.
const BUDGET: usize = 256 * 1024;
const TURN: Duration = Duration::from_millis(16);
/// VTE writes Shift+F3 in the same moment as the key.
const JUST_NOW: Duration = Duration::from_millis(100);
const HISTORY: i64 = 5000;
const FONT: &str = "JetBrainsMono Nerd Font Mono, JetBrains Mono, Adwaita Mono, monospace 10.5";
const GROUND: &str = "#07090c";
const TEXT: &str = "#d5dae3";
const COLOURS: [&str; 16] = ["#1b2029", "#ff7b72", "#5fd98a", "#e3c06a", "#6cb0ff", "#c99bff", "#5ad1d6", "#c3cad6",
                             "#808897", "#ff9d95", "#86eaa9", "#f2d58d", "#94c6ff", "#dcbcff", "#86e6ea", "#f3f5f9"]; // fmt: skip

/// What the window has to know of it.
#[derive(Debug, Clone, PartialEq)]
pub enum Told {
    Ended(Option<i32>),
    /// It cannot be shown, and why.
    Refused(String),
    /// The core went away; it is tried again.
    Away,
    Back,
    /// Text of several lines is about to be pasted: show it first, then `paste`.
    AskPaste(String),
    /// A picture was pasted (a PNG): a terminal takes only text, so the core hands it over.
    Image(glib::Bytes),
}

pub struct TerminalView {
    vte: vte4::Terminal,
    root: gtk::Overlay,
    name: String,
    on: Box<dyn Fn(Told)>,
    wire: RefCell<Option<Rc<Wire>>>,
    closed: Cell<bool>,
    /// The conversation's connection is there: only then is a stream opened, as the core takes its first caller for the avatar.
    online: Cell<bool>,
    size: Cell<(i64, i64)>,
    sized: Cell<u32>,
    f3: Cell<Option<Instant>>,
    /// An agent's: the window keeps the mouse, for selecting and the menu.
    mouse: Option<RefCell<rules::Mouse>>,
    /// Itself, for what is answered later.
    me: Weak<TerminalView>,
}

impl TerminalView {
    pub fn new(name: &str, agent: bool, on: impl Fn(Told) + 'static) -> Rc<TerminalView> {
        let vte = vte4::Terminal::new();
        vte.set_hexpand(true);
        vte.set_vexpand(true);
        vte.set_scrollback_lines(HISTORY);
        vte.set_allow_hyperlink(false);
        vte.set_audible_bell(false);
        vte.set_cursor_blink_mode(vte4::CursorBlinkMode::Off); // a blink redraws it twice a second for nothing
        vte.set_font(Some(&gtk::pango::FontDescription::from_string(FONT)));
        let colour = |name: &str| gdk::RGBA::parse(name).unwrap_or(gdk::RGBA::WHITE);
        let palette = COLOURS.map(colour);
        vte.set_colors(Some(&colour(TEXT)), Some(&colour(GROUND)), &palette.iter().collect::<Vec<_>>());
        let scroller = gtk::ScrolledWindow::new();
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_child(Some(&vte));
        // Lies over it and draws nothing: the one widget that says when its size changes.
        let ruler = gtk::DrawingArea::new();
        ruler.set_can_target(false);
        let root = gtk::Overlay::new();
        root.set_child(Some(&scroller));
        root.add_overlay(&ruler);

        let view = Rc::new_cyclic(|me| TerminalView { vte, root, name: name.to_string(), on: Box::new(on), wire: RefCell::default(), closed: Cell::new(false), online: Cell::new(false), size: Cell::new((0, 0)), sized: Cell::new(0), f3: Cell::new(None), mouse: agent.then(RefCell::default), me: me.clone() });
        let weak = Rc::downgrade(&view);
        ruler.connect_resize(move |_, _, _| {
            if let Some(view) = weak.upgrade() {
                view.measure();
            }
        });
        let weak = Rc::downgrade(&view);
        view.vte.connect_commit(move |_, text, length| {
            let Some(view) = weak.upgrade() else { return };
            let mut bytes = text.as_bytes().to_vec();
            bytes.resize(bytes.len().max(length as usize), 0); // Ctrl+Space is a zero byte, which a text cannot hold
            let after_f3 = view.f3.get().is_some_and(|at| at.elapsed() < JUST_NOW);
            if !rules::is_answer(&bytes, after_f3) {
                view.send(rules::key_lines(&bytes));
            }
        });
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = Rc::downgrade(&view);
        keys.connect_key_pressed(move |_, key, _, held| {
            let Some(view) = weak.upgrade() else { return glib::Propagation::Proceed };
            view.f3.set((key == gdk::Key::F3).then(Instant::now));
            if matches!(key, gdk::Key::Insert | gdk::Key::KP_Insert) && held.contains(gdk::ModifierType::SHIFT_MASK) {
                // VTE would paste by itself, without the question about several lines.
                view.paste_from(&if held.contains(gdk::ModifierType::CONTROL_MASK) { view.vte.clipboard() } else { view.vte.primary_clipboard() });
                return glib::Propagation::Stop;
            }
            glib::Propagation::Proceed
        });
        view.vte.add_controller(keys);
        // The middle button pastes what is selected elsewhere; here it asks like any paste does.
        let middle = gtk::GestureClick::new();
        middle.set_button(gdk::BUTTON_MIDDLE);
        middle.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = Rc::downgrade(&view);
        middle.connect_pressed(move |click, _, _, _| {
            click.set_state(gtk::EventSequenceState::Claimed);
            if let Some(view) = weak.upgrade() {
                view.paste_from(&view.vte.primary_clipboard());
            }
        });
        view.vte.add_controller(middle);
        if agent {
            view.pass_on_the_mouse();
        }
        glib::spawn_future_local(Self::run(Rc::downgrade(&view)));
        view
    }

    pub fn online(&self, on: bool) {
        self.online.set(on);
    }

    pub fn name(&self) -> &str {
        &self.name
    }

    pub fn widget(&self) -> &gtk::Widget {
        self.root.upcast_ref()
    }

    pub fn focus(&self) {
        self.vte.grab_focus();
    }

    pub fn has_focus(&self) -> bool {
        self.vte.has_focus()
    }

    pub fn copy(&self) {
        if self.vte.has_selection() {
            self.vte.copy_clipboard_format(vte4::Format::Text);
        }
    }

    pub fn selected(&self) -> Option<String> {
        self.vte.has_selection().then(|| self.vte.text_selected(vte4::Format::Text)).flatten().map(|text| text.to_string())
    }

    /// A click and the wheel are the agent's, if it asked for them; a drag selects.
    fn pass_on_the_mouse(&self) {
        let wheel = gtk::EventControllerScroll::new(gtk::EventControllerScrollFlags::VERTICAL | gtk::EventControllerScrollFlags::DISCRETE);
        wheel.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = self.me.clone();
        let at = Rc::new(Cell::new((0.0, 0.0)));
        let motion = gtk::EventControllerMotion::new();
        let (entered, moved, place) = (at.clone(), at.clone(), at.clone());
        motion.connect_enter(move |_, x, y| entered.set((x, y)));
        motion.connect_motion(move |_, x, y| moved.set((x, y)));
        wheel.connect_scroll(move |_, _, steps| {
            let Some(view) = weak.upgrade() else { return glib::Propagation::Proceed };
            let Some(report) = view.report(if steps < 0.0 { 64 } else { 65 }, at.get(), true) else { return glib::Propagation::Proceed };
            view.send(rules::key_lines(report.repeat(steps.abs() as usize).as_bytes()));
            glib::Propagation::Stop
        });
        let click = gtk::EventControllerLegacy::new(); // VTE claims the button, and a gesture of ours would never end
        click.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = self.me.clone();
        click.connect_event(move |_, event| {
            let left = event.event_type() == gdk::EventType::ButtonRelease && event.downcast_ref::<gdk::ButtonEvent>().is_some_and(|event| event.button() == gdk::BUTTON_PRIMARY);
            if let Some(view) = weak.upgrade().filter(|view| left && !view.vte.has_selection())
                && let (Some(down), Some(up)) = (view.report(0, place.get(), true), view.report(0, place.get(), false))
            {
                view.send(rules::key_lines((down + &up).as_bytes()));
            }
            glib::Propagation::Proceed
        });
        self.vte.add_controller(motion);
        self.vte.add_controller(wheel);
        self.vte.add_controller(click);
    }

    /// None also while older output is looked at: the agent would take the place for one on its screen.
    fn report(&self, button: u8, at: (f64, f64), down: bool) -> Option<String> {
        let older = self.vte.vadjustment().is_some_and(|place| place.value() + place.page_size() < place.upper() - 0.5);
        let cell = |at: f64, size: i64, count: i64| (at as i64 / size.max(1)).clamp(0, (count - 1).max(0));
        let (columns, rows) = self.columns_and_rows();
        let cell = (cell(at.0, self.vte.char_width(), columns), cell(at.1, self.vte.char_height(), rows));
        self.mouse.as_ref().filter(|_| !older)?.borrow().report(button, cell, down)
    }

    fn show(&self, bytes: &[u8]) {
        match &self.mouse {
            Some(mouse) => {
                let shown = mouse.borrow_mut().without(bytes);
                self.vte.feed(&shown);
            }
            None => self.vte.feed(bytes),
        }
    }

    /// The right button's menu. VTE says when one is due: in a shell, a program that takes the mouse gets the button
    /// itself, unless Shift is held.
    pub fn on_menu(&self, wanted: impl Fn(&gtk::Widget, (f64, f64)) + 'static) {
        let motion = gtk::EventControllerMotion::new();
        let at = Rc::new(Cell::new((20.0, 20.0)));
        let (entered, moved) = (at.clone(), at.clone());
        motion.connect_enter(move |_, x, y| entered.set((x, y)));
        motion.connect_motion(move |_, x, y| moved.set((x, y)));
        self.root.add_controller(motion);
        let root = self.root.downgrade();
        self.vte.connect_local("setup-context-menu", false, move |_| {
            if let Some(root) = root.upgrade() {
                wanted(root.upcast_ref(), at.get());
            }
            None
        });
    }

    /// Ctrl+Shift+V.
    pub fn paste_clipboard(&self) {
        self.paste_from(&self.vte.clipboard());
    }

    /// The clipboard holds a picture and no text.
    pub fn picture_waits(&self) -> bool {
        is_picture(&self.vte.clipboard())
    }

    fn paste_from(&self, clipboard: &gdk::Clipboard) {
        let view = self.me.clone();
        if is_picture(clipboard) {
            return clipboard.read_texture_async(gtk::gio::Cancellable::NONE, move |found| {
                let (Some(view), Ok(Some(texture))) = (view.upgrade(), found) else { return };
                (view.on)(Told::Image(texture.save_to_png_bytes()));
            });
        }
        clipboard.read_text_async(gtk::gio::Cancellable::NONE, move |text| {
            let (Some(view), Ok(Some(text))) = (view.upgrade(), text) else { return };
            if rules::asks_before_paste(&text) { (view.on)(Told::AskPaste(text.to_string())) } else { view.paste(&text) }
        });
    }

    /// Paste this: one line, or several that the owner has seen. VTE makes an Escape in it harmless.
    pub fn paste(&self, text: &str) {
        self.vte.paste_text(text);
    }

    /// End the stream. The terminal goes on.
    pub fn close(&self) {
        self.closed.set(true);
        if let Some(wire) = self.wire.take() {
            wire.hang_up();
        }
    }

    fn send(&self, lines: Vec<String>) {
        let wire = self.wire.borrow().clone();
        if let Some(wire) = wire {
            for line in lines {
                wire.send(line);
            }
        } // without a stream nothing is kept: keys that arrive later would not be what was meant
    }

    fn columns_and_rows(&self) -> (i64, i64) {
        (self.vte.column_count(), self.vte.row_count())
    }

    /// The widget's size changed: tell the core once it stands still.
    fn measure(&self) {
        let weak = self.me.clone();
        let turn = self.sized.get().wrapping_add(1);
        self.sized.set(turn);
        glib::timeout_add_local_once(SETTLED, move || {
            let Some(view) = weak.upgrade() else { return };
            let now = view.columns_and_rows();
            if view.sized.get() == turn && view.wire.borrow().is_some() && view.size.get() != now
                && let Some(line) = rules::size_line(now)
            {
                view.size.set(now);
                view.send(vec![line]);
            }
        });
    }

    async fn run(weak: Weak<TerminalView>) {
        let mut tries = 0;
        let mut away = false;
        loop {
            // It has a size once it is laid out in a window that is shown (until then VTE says 80 by 24) and that size stands
            // still. Every other size would reach its program, and a full-screen one may not draw itself right again.
            let mut before = None;
            let opening = loop {
                let Some(view) = weak.upgrade().filter(|view| !view.closed.get()) else { return };
                let size = view.columns_and_rows();
                let laid_out = view.root.is_mapped() && view.vte.width() > 0;
                let still = laid_out && before.replace(size) == Some(size);
                if let Some(opening) = rules::opening(&view.name, size).filter(|_| view.online.get() && still) {
                    view.size.set(size);
                    break opening;
                }
                drop(view);
                glib::timeout_future(Duration::from_millis(50)).await;
            };
            if let Some(wire) = Wire::open().await {
                let Some(view) = weak.upgrade().filter(|view| !view.closed.get()) else { return wire.hang_up() };
                view.wire.replace(Some(wire.clone()));
                wire.send(opening);
                drop(view);
                if Self::follow(&weak, &wire, &mut tries, &mut away).await {
                    return;
                }
            }
            let Some(view) = weak.upgrade().filter(|view| !view.closed.get()) else { return };
            view.wire.take();
            if !std::mem::replace(&mut away, true) {
                (view.on)(Told::Away);
            }
            drop(view);
            glib::timeout_future(rules::again_after(tries)).await;
            tries += 1;
        }
    }

    /// Read until the connection closes. True: there is nothing to try again.
    async fn follow(weak: &Weak<TerminalView>, wire: &Rc<Wire>, tries: &mut u32, away: &mut bool) -> bool {
        let (mut taken, mut since) = (0, Instant::now());
        while let Some(line) = wire.read().await {
            let Some(view) = weak.upgrade().filter(|view| !view.closed.get()) else {
                wire.hang_up();
                return true;
            };
            match rules::down(&line) {
                Some(Down::Out(bytes)) => {
                    *tries = 0;
                    if std::mem::take(away) {
                        (view.on)(Told::Back);
                    }
                    view.show(&bytes);
                }
                Some(Down::End(code)) => {
                    view.wire.take();
                    (view.on)(Told::Ended(code));
                    return true;
                }
                Some(Down::Refused { code, message }) if matches!(code.as_str(), "not_found" | "full" | "unavailable") => {
                    view.wire.take();
                    (view.on)(Told::Refused(message));
                    return true;
                }
                Some(Down::Refused { .. } | Down::Gap) | None => {} // a gap is followed by a whole screen
            }
            drop(view);
            if since.elapsed() >= TURN {
                (taken, since) = (0, Instant::now());
            }
            taken += line.len();
            if taken >= BUDGET {
                glib::timeout_future(TURN.saturating_sub(since.elapsed())).await;
                (taken, since) = (0, Instant::now());
            }
        }
        false
    }
}

fn is_picture(clipboard: &gdk::Clipboard) -> bool {
    let formats = clipboard.formats();
    formats.contains_type(gdk::Texture::static_type()) && !formats.contains_type(glib::Type::STRING)
}

/// How wide a terminal of so many columns is, with the room around its text.
pub fn width_of(columns: i32) -> i32 {
    let one = vte4::Terminal::new();
    one.set_font(Some(&gtk::pango::FontDescription::from_string(FONT)));
    columns * one.char_width() as i32 + 34
}

#[cfg(test)]
mod by_hand {
    use super::*;
    use std::io::{BufRead, BufReader};
    use std::sync::{Arc, Mutex};

    /// Plays the core in an empty XDG_RUNTIME_DIR: every line it is sent.
    fn core() -> Arc<Mutex<Vec<String>>> {
        let path = crate::wire::socket_path().unwrap();
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        let core = std::os::unix::net::UnixListener::bind(&path).expect("an XDG_RUNTIME_DIR of its own");
        let asked = Arc::new(Mutex::new(Vec::new()));
        let heard = asked.clone();
        std::thread::spawn(move || {
            for line in core.incoming().flatten() {
                let heard = heard.clone();
                std::thread::spawn(move || BufReader::new(line).lines().map_while(Result::ok).for_each(|line| heard.lock().unwrap().push(line)));
            }
        });
        asked
    }

    /// What a terminal asks of the core each time it is shown again, as after a look at another tab: its program sees every size.
    /// Needs a `gtk4-broadwayd` in an empty XDG_RUNTIME_DIR, where this also plays the core.
    #[test]
    #[ignore]
    fn shown_again_it_asks_for_one_size() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        let asked = core();
        gtk::init().unwrap();
        let place = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let window = gtk::Window::builder().default_width(1200).default_height(800).child(&place).build();
        window.present();
        crate::plan_view::by_hand::wait(400);
        for turn in 0..3 {
            let view = TerminalView::new("t1", false, |_| {});
            view.online(true);
            place.append(view.widget());
            crate::plan_view::by_hand::wait(900);
            let now = view.columns_and_rows();
            let lines = std::mem::take(&mut *asked.lock().unwrap());
            println!("turn {turn}: stands at {now:?}, asked {lines:?}");
            assert_eq!(lines, [rules::opening("t1", now).unwrap()], "turn {turn}");
            view.close();
            place.remove(view.widget());
        }
    }

    /// A picture on the clipboard is told as a PNG, text as always. Needs a `gtk4-broadwayd`, too.
    #[test]
    #[ignore]
    fn a_picture_is_told_and_not_dropped() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let told = Rc::new(RefCell::new(Vec::new()));
        let heard = told.clone();
        let view = TerminalView::new("t1", false, move |what| heard.borrow_mut().push(what));
        let clipboard = view.vte.clipboard();
        clipboard.set_texture(&gdk::MemoryTexture::new(2, 1, gdk::MemoryFormat::R8g8b8, &glib::Bytes::from_static(&[9; 6]), 6));
        assert!(view.picture_waits());
        view.paste_clipboard();
        crate::plan_view::by_hand::wait(300);
        assert!(matches!(&told.borrow()[..], [Told::Image(png)] if png.starts_with(b"\x89PNG")), "{:?}", told.borrow());
        clipboard.set_text("a\nb");
        assert!(!view.picture_waits());
        view.paste_clipboard();
        crate::plan_view::by_hand::wait(300);
        assert_eq!(told.borrow().last(), Some(&Told::AskPaste("a\nb".into())));
    }

    /// What a drag, the right button, a click and the wheel do, in a shell and in a program that takes the mouse.
    /// Needs a `gtk4-broadwayd` and a headless browser that does each step when its file is there.
    #[test]
    #[ignore]
    fn the_mouse_in_a_terminal() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        let folder = std::path::PathBuf::from(std::env::var("XDG_RUNTIME_DIR").unwrap());
        let heard = core();
        gtk::init().unwrap();
        for (phase, modes) in [("shell", ""), ("agent", "\x1b[?1049h\x1b[?1000h\x1b[?1002h\x1b[?1006h")] {
            let view = TerminalView::new("t1", phase == "agent", |_| {});
            view.online(true);
            let menus = Rc::new(Cell::new(0));
            let seen = menus.clone();
            view.on_menu(move |_, _| seen.set(seen.get() + 1));
            let window = gtk::Window::builder().decorated(false).maximized(true).child(view.widget()).build();
            window.present();
            crate::plan_view::by_hand::wait(500);
            view.show(format!("{modes}\x1b[H{}", "some words to select in here\r\n".repeat(8)).as_bytes());
            crate::plan_view::by_hand::wait(300);
            for step in ["drag", "right", "click", "wheel"] {
                std::fs::write(folder.join(format!("{phase}.{step}.ready")), "").unwrap();
                let begun = Instant::now();
                while !folder.join(format!("{phase}.{step}.done")).exists() && begun.elapsed().as_secs() < 25 {
                    crate::plan_view::by_hand::wait(20);
                }
                let sent: String = std::mem::take(&mut *heard.lock().unwrap()).iter().filter_map(|line| serde_json::from_str::<serde_json::Value>(line).ok()?["in"].as_str().map(glib::base64_decode))
                    .map(|bytes| String::from_utf8(bytes).unwrap()).collect();
                println!("{phase} {step}: menus {}, selected {:?}, sent {sent:?}", menus.get(), view.selected());
                let agent = phase == "agent";
                match step {
                    "drag" => assert!(view.selected().is_some_and(|text| text.contains("words to select")) && sent.is_empty()),
                    "right" => assert!(menus.get() == 1 && view.selected().is_some() && sent.is_empty()),
                    "click" => assert!(view.selected().is_none() && if agent { sent.starts_with("\x1b[<0;") && sent.ends_with('m') && sent.matches('<').count() == 2 } else { sent.is_empty() }),
                    _ => assert!(if agent { sent.starts_with("\x1b[<64;") && sent.ends_with('M') } else { sent.is_empty() }),
                }
            }
            view.close();
            window.close();
        }
    }
}
