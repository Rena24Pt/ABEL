//! The chat box: a small window next to Mr. Kiri where the user types and reads, and where the
//! core's questions ("may I do this?") are answered.
//!
//! It also owns the connection to the core (a Unix socket, see `protocol.rs`). Everything runs on
//! GTK's own event loop: reading a line from the socket is asynchronous, so there are no threads
//! and nothing polls while the conversation is quiet. When the core is not running, the box says
//! so and looks for the socket again every few seconds.
//!
//! Every text from the core is shown as plain text, exactly as sent. The one exception is the
//! model's answer, where `**bold**` and `` `code` `` are shown as such, after the whole answer
//! has been escaped (`text.rs`).

use std::cell::{Cell, RefCell};
use std::path::PathBuf;
use std::rc::Rc;

use gtk::prelude::*;
use gtk::{gdk, gio, glib};
use gtk4 as gtk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

use crate::protocol::{self, FromCore, Suggestion, ToCore, Typed};

pub const WIDTH: i32 = 380;
const MAX_LOG_HEIGHT: i32 = 340;
const MAX_ENTRIES: usize = 60;
const RETRY_SECONDS: u32 = 3;

const CSS: &str = "
window.kiri-chat { background: none; }
.kiri-panel { background: rgba(22, 22, 26, 0.97); border: 1px solid rgba(235, 235, 235, 0.22); border-radius: 12px; padding: 10px; }
.kiri-panel label { color: #ececec; }
.kiri-status { color: #9a9aa2; font-size: 11px; }
.kiri-user { background: rgba(255, 255, 255, 0.10); border-radius: 9px; padding: 6px 9px; }
.kiri-answer { padding: 2px 2px; }
.kiri-note, .kiri-tools { color: #9a9aa2; font-size: 11px; }
.kiri-error { color: #ff6b74; }
.kiri-confirm { border: 1px solid #2fb8b8; border-radius: 9px; padding: 8px; }
.kiri-confirm.cloud { border-color: #e23a48; }
.kiri-confirm .title { font-weight: bold; }
.kiri-confirm .key { color: #9a9aa2; font-size: 11px; }
.kiri-command { font-family: monospace; font-size: 11px; color: #cfcfd6; }
.kiri-suggest { border-top: 1px solid rgba(235, 235, 235, 0.14); padding-top: 4px; }
.kiri-suggest button { background: none; border: none; box-shadow: none; padding: 2px 6px; border-radius: 6px; min-height: 0; }
.kiri-suggest button.chosen, .kiri-suggest button:hover { background: rgba(47, 184, 184, 0.22); }
.kiri-suggest .what { color: #9a9aa2; font-size: 11px; }
.kiri-panel entry { background: rgba(255, 255, 255, 0.07); color: #ececec; border-radius: 8px; border: 1px solid rgba(235, 235, 235, 0.18); }
";

/// Where the chat box goes on the monitor.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Place {
    /// In the bottom-right corner, this far from the right and bottom edges (beside the full body).
    Corner { right: i32, bottom: i32 },
    /// Its top-left corner here (under the head).
    Below { left: i32, top: i32 },
    /// Its bottom-left corner this far from the left and the bottom edges (above the head).
    Above { left: i32, bottom: i32 },
}

pub struct Chat {
    window: gtk::Window,
    status: gtk::Label,
    log: gtk::Box,
    scroller: gtk::ScrolledWindow,
    question: gtk::Box,
    /// What the user could type next, shown while a command is being typed.
    suggest: gtk::Box,
    suggestions: RefCell<Vec<Suggestion>>,
    chosen: Cell<usize>,
    /// "context 6.7k of 32k": how full the model's memory of the conversation is.
    meter: gtk::Label,
    /// Stay at the newest entry. Off while the user has scrolled up to read.
    follow: Rc<Cell<bool>>,
    entry: gtk::Entry,
    connection: RefCell<Option<gio::SocketConnection>>,
    /// The id of the confirmation the core is waiting for, if any.
    pending: RefCell<Option<String>>,
    retrying: Cell<bool>,
    /// A message to send as soon as the core says hello (`--say`).
    say_first: RefCell<Option<String>>,
    /// Text to put into the entry, unsent, once the core says hello (`--type`; for trying things out).
    type_first: RefCell<Option<String>>,
}

fn socket_path() -> Option<PathBuf> {
    let runtime = std::env::var_os("XDG_RUNTIME_DIR").map(PathBuf::from).filter(|p| p.is_absolute())?;
    Some(runtime.join("kiri.sock"))
}

fn text_label(text: &str, class: &str) -> gtk::Label {
    // `Label::new` shows the text as it is: markup stays off, so nothing in it is interpreted.
    let label = gtk::Label::new(Some(text));
    label.set_wrap(true);
    label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    label.set_xalign(0.0);
    label.set_selectable(true);
    label.set_max_width_chars(46);
    label.add_css_class(class);
    label
}

impl Chat {
    pub fn new(app: &gtk::Application, say_first: Option<String>, type_first: Option<String>) -> Rc<Chat> {
        let css = gtk::CssProvider::new();
        css.load_from_string(CSS);
        if let Some(display) = gdk::Display::default() {
            gtk::style_context_add_provider_for_display(&display, &css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
        }

        let window = gtk::Window::builder().application(app).decorated(false).resizable(false).default_width(WIDTH).build();
        window.add_css_class("kiri-chat");
        window.init_layer_shell();
        window.set_namespace(Some("kiri-chat"));
        window.set_layer(Layer::Overlay);
        // On demand: the box gets the keyboard when it is clicked or opened, and gives it back when
        // another window is clicked. It never grabs the keyboard for itself.
        window.set_keyboard_mode(KeyboardMode::OnDemand);
        window.set_exclusive_zone(-1);

        let status = gtk::Label::new(None);
        status.set_xalign(0.0);
        status.set_wrap(true);
        status.set_max_width_chars(46);
        status.add_css_class("kiri-status");
        let log = gtk::Box::new(gtk::Orientation::Vertical, 8);
        let scroller = gtk::ScrolledWindow::new();
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_propagate_natural_height(true);
        scroller.set_max_content_height(MAX_LOG_HEIGHT);
        scroller.set_child(Some(&log));
        let question = gtk::Box::new(gtk::Orientation::Vertical, 6);
        let suggest = gtk::Box::new(gtk::Orientation::Vertical, 1);
        suggest.add_css_class("kiri-suggest");
        suggest.set_visible(false);
        let meter = gtk::Label::new(None);
        meter.set_xalign(1.0);
        meter.add_css_class("kiri-status");
        meter.set_visible(false);

        // Keep the newest entry in view. The list's length changes a moment after an entry is added
        // (once it has been measured), so the scrolling happens when the length changes, not when
        // the entry is added. Scrolling up by hand turns this off; back at the bottom turns it on.
        //
        // The length changes in the middle of GTK's layout pass. A new position set right then is
        // stored but not drawn (the list has already been placed for this pass), so the scrolling is
        // done just after the pass, from the event loop.
        let follow = Rc::new(Cell::new(true));
        let adjustment = scroller.vadjustment();
        let scroll_queued = Rc::new(Cell::new(false));
        adjustment.connect_changed({
            let follow = follow.clone();
            move |adjustment| {
                if !follow.get() || scroll_queued.replace(true) {
                    return;
                }
                let (adjustment, follow, scroll_queued) = (adjustment.clone(), follow.clone(), scroll_queued.clone());
                glib::idle_add_local_once(move || {
                    scroll_queued.set(false);
                    if follow.get() {
                        adjustment.set_value(adjustment.upper() - adjustment.page_size());
                    }
                });
            }
        });
        adjustment.connect_value_changed({
            let follow = follow.clone();
            move |adjustment| follow.set(adjustment.value() >= adjustment.upper() - adjustment.page_size() - 2.0)
        });
        let entry = gtk::Entry::new();
        entry.set_placeholder_text(Some("Ask Mr. Kiri…"));
        entry.set_max_length(protocol::MAX_TEXT_CHARS as i32);

        let panel = gtk::Box::new(gtk::Orientation::Vertical, 8);
        panel.add_css_class("kiri-panel");
        panel.set_size_request(WIDTH, -1);
        panel.append(&status);
        panel.append(&scroller);
        panel.append(&question);
        panel.append(&meter);
        panel.append(&suggest);
        panel.append(&entry);
        window.set_child(Some(&panel));

        let chat = Rc::new(Chat {
            window,
            status,
            log,
            scroller,
            question,
            suggest,
            suggestions: RefCell::new(Vec::new()),
            chosen: Cell::new(0),
            meter,
            follow,
            entry,
            connection: RefCell::new(None),
            pending: RefCell::new(None),
            retrying: Cell::new(false),
            say_first: RefCell::new(say_first),
            type_first: RefCell::new(type_first),
        });

        let weak = Rc::downgrade(&chat);
        chat.entry.connect_activate(move |entry| {
            if let Some(chat) = weak.upgrade() {
                let text = entry.text().to_string();
                entry.set_text("");
                chat.typed(&text);
            }
        });
        // While a command is typed, ask the core what it could become.
        let weak = Rc::downgrade(&chat);
        chat.entry.connect_changed(move |entry| {
            let Some(chat) = weak.upgrade() else { return };
            match protocol::suggestions_for(&entry.text()) {
                Some(request) if chat.connection.borrow().is_some() => chat.send(&request),
                _ => chat.show_suggestions(Vec::new()),
            }
        });
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture); // before the entry handles Tab and the arrows itself
        let weak = Rc::downgrade(&chat);
        keys.connect_key_pressed(move |_, key, _, _| {
            let Some(chat) = weak.upgrade() else { return glib::Propagation::Proceed };
            let offered = chat.suggestions.borrow().len();
            match key {
                gdk::Key::Escape => chat.close(),
                gdk::Key::Tab | gdk::Key::ISO_Left_Tab if offered > 0 => chat.take_suggestion(chat.chosen.get()),
                gdk::Key::Down if offered > 0 => chat.choose((chat.chosen.get() + 1) % offered),
                gdk::Key::Up if offered > 0 => chat.choose((chat.chosen.get() + offered - 1) % offered),
                _ => return glib::Propagation::Proceed,
            }
            glib::Propagation::Stop
        });
        chat.window.add_controller(keys);

        chat.set_status("looking for Mr. Kiri's core…");
        chat.connect();
        chat
    }

    // --- showing and hiding ------------------------------------------------------------------

    pub fn is_open(&self) -> bool {
        self.window.is_visible()
    }

    pub fn open(&self) {
        self.window.present();
        self.entry.grab_focus();
        self.scroll_down();
    }

    /// Hide the box. An unanswered question from the core is answered with no.
    pub fn close(&self) {
        self.answer(false);
        self.window.set_visible(false);
    }

    pub fn toggle(&self) {
        if self.is_open() { self.close() } else { self.open() }
    }

    pub fn place(&self, place: Place) {
        let set = |edge: Edge, margin: Option<i32>| {
            self.window.set_anchor(edge, margin.is_some());
            self.window.set_margin(edge, margin.unwrap_or(0).max(0));
        };
        match place {
            Place::Corner { right, bottom } => (set(Edge::Right, Some(right)), set(Edge::Bottom, Some(bottom)), set(Edge::Left, None), set(Edge::Top, None)),
            Place::Below { left, top } => (set(Edge::Left, Some(left)), set(Edge::Top, Some(top)), set(Edge::Right, None), set(Edge::Bottom, None)),
            Place::Above { left, bottom } => (set(Edge::Left, Some(left)), set(Edge::Bottom, Some(bottom)), set(Edge::Right, None), set(Edge::Top, None)),
        };
    }

    // --- the conversation ----------------------------------------------------------------------

    fn set_status(&self, text: &str) {
        self.status.set_text(text);
        self.status.set_visible(!text.is_empty());
    }

    fn add(&self, widget: &impl IsA<gtk::Widget>) {
        let reading_up = !self.follow.get();
        self.log.append(widget);
        let mut count = 0;
        let mut child = self.log.first_child();
        while let Some(widget) = child {
            count += 1;
            child = widget.next_sibling();
        }
        while count > MAX_ENTRIES {
            if let Some(oldest) = self.log.first_child() {
                self.log.remove(&oldest);
            }
            count -= 1;
        }
        if !reading_up {
            self.scroll_down(); // the user is at the newest entry: stay there
        }
    }

    fn scroll_down(&self) {
        self.follow.set(true);
        let adjustment = self.scroller.vadjustment();
        adjustment.set_value(adjustment.upper() - adjustment.page_size());
    }

    // --- suggestions ---------------------------------------------------------------------------

    fn show_suggestions(self: &Rc<Self>, items: Vec<Suggestion>) {
        while let Some(child) = self.suggest.first_child() {
            self.suggest.remove(&child);
        }
        for (index, item) in items.iter().enumerate() {
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            let text = gtk::Label::new(Some(&item.text));
            text.add_css_class("kiri-command");
            let what = gtk::Label::new(Some(&item.note));
            what.add_css_class("what");
            what.set_ellipsize(gtk::pango::EllipsizeMode::End);
            what.set_xalign(0.0);
            row.append(&text);
            row.append(&what);
            let button = gtk::Button::new();
            button.set_child(Some(&row));
            button.set_focus_on_click(false);
            let weak = Rc::downgrade(self);
            button.connect_clicked(move |_| {
                if let Some(chat) = weak.upgrade() {
                    chat.take_suggestion(index);
                }
            });
            self.suggest.append(&button);
        }
        self.suggest.set_visible(!items.is_empty());
        self.suggestions.replace(items);
        self.choose(0);
    }

    fn choose(&self, index: usize) {
        self.chosen.set(index);
        let mut child = self.suggest.first_child();
        let mut at = 0;
        while let Some(row) = child {
            if at == index { row.add_css_class("chosen") } else { row.remove_css_class("chosen") }
            child = row.next_sibling();
            at += 1;
        }
    }

    /// Put a suggestion into the entry (Tab, or a click on it). Nothing is sent: Enter does that.
    fn take_suggestion(&self, index: usize) {
        let Some(item) = self.suggestions.borrow().get(index).cloned() else { return };
        // A command that takes something after it gets a space, so its own suggestions come up next.
        let takes_more = !item.text.contains(' ') && item.note.starts_with(&format!("{} ", item.text));
        self.entry.set_text(&if takes_more { format!("{} ", item.text) } else { item.text });
        self.entry.set_position(-1);
        self.entry.grab_focus_without_selecting();
    }

    fn note(&self, text: &str) {
        self.add(&text_label(text, "kiri-note"));
    }

    fn typed(&self, input: &str) {
        match protocol::typed(input) {
            Typed::Nothing => {}
            Typed::Notice(text) => self.note(text),
            Typed::Send(message) => {
                if self.connection.borrow().is_none() {
                    self.note("Mr. Kiri's core is not running, so nobody is there to answer.");
                    return;
                }
                if let ToCore::UserMessage { text } | ToCore::Command { text } = &message {
                    let bubble = text_label(text, "kiri-user");
                    bubble.set_halign(gtk::Align::End);
                    self.add(&bubble);
                }
                self.send(&message);
            }
        }
    }

    fn send(&self, message: &ToCore) {
        let connection = self.connection.borrow();
        let Some(connection) = connection.as_ref() else { return };
        // A short line into a local socket: written at once. If it fails, the reading side notices
        // the broken connection and the box goes back to looking for the core.
        let _ = connection.output_stream().write_all(message.line().as_bytes(), gio::Cancellable::NONE);
    }

    /// Answer the open question from the core, if there is one, and take the question away.
    fn answer(&self, approved: bool) {
        let Some(id) = self.pending.take() else { return };
        self.send(&ToCore::ConfirmResponse { id, approved });
        self.clear_question();
        self.note(if approved { "You said yes." } else { "You said no." });
    }

    fn clear_question(&self) {
        while let Some(child) = self.question.first_child() {
            self.question.remove(&child);
        }
    }

    fn ask(self: &Rc<Self>, id: String, level: &str, summary: &str, details: &[(String, String)]) {
        self.clear_question();
        let card = gtk::Box::new(gtk::Orientation::Vertical, 5);
        card.add_css_class("kiri-confirm");
        if level == "cloud" {
            card.add_css_class("cloud"); // this one sends something off the machine
        }
        card.append(&text_label(summary, "title"));
        for (key, value) in details {
            card.append(&text_label(key, "key"));
            card.append(&text_label(value, "value"));
        }
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        buttons.set_halign(gtk::Align::End);
        for (label, approved) in [("No (Esc)", false), ("Yes", true)] {
            let button = gtk::Button::with_label(label);
            let weak = Rc::downgrade(self);
            button.connect_clicked(move |_| {
                if let Some(chat) = weak.upgrade() {
                    chat.answer(approved);
                    chat.entry.grab_focus();
                }
            });
            buttons.append(&button);
        }
        card.append(&buttons);
        self.question.append(&card);
        self.pending.replace(Some(id));
        self.open(); // he needs an answer: the box comes up by itself, the keyboard stays where the user clicks
    }

    fn handle(self: &Rc<Self>, message: FromCore) {
        match message {
            FromCore::Hello { protocol } if protocol != protocol::VERSION => {
                self.set_status("Mr. Kiri's core speaks another version of the protocol; update both.");
            }
            FromCore::Hello { .. } => {
                self.set_status("");
                if let Some(text) = self.say_first.take() {
                    self.typed(&text);
                }
                if let Some(text) = self.type_first.take() {
                    self.entry.set_text(&text);
                    self.entry.set_position(-1);
                }
            }
            FromCore::State { value } => self.set_status(match value.as_str() {
                "thinking" => "thinking…",
                "confirm_request" => "waiting for your answer",
                "offline" => "NO SIGNAL: the model server is not answering",
                _ => "",
            }),
            FromCore::CommandResult { text } => self.add(&text_label(&text, "kiri-command")),
            FromCore::Completions { typed, items } => {
                if typed == self.entry.text().as_str() {
                    self.show_suggestions(items); // an answer for something typed earlier is out of date
                }
            }
            FromCore::AssistantMessage { text, source, actions, cost_usd, context_used, context_size } => {
                let meter = protocol::context_meter(context_used, context_size);
                self.meter.set_text(meter.as_deref().unwrap_or(""));
                self.meter.set_visible(meter.is_some());
                if !actions.is_empty() {
                    let ran: Vec<String> = actions.iter().map(|a| format!("· {} → {}", a.tool, a.error_code.as_deref().unwrap_or(&a.outcome))).collect();
                    self.add(&text_label(&ran.join("\n"), "kiri-tools"));
                }
                // The answer is escaped first; the only markup in it is the bold and monospace
                // that `text::markup` adds itself. If Pango still refuses it, plain text is shown.
                let answer = text_label(&text, "kiri-answer");
                let marked = crate::text::markup(&text);
                if gtk::pango::parse_markup(&marked, '\0').is_ok() {
                    answer.set_markup(&marked);
                }
                self.add(&answer);
                match (source.as_str(), cost_usd) {
                    ("cloud", Some(cost)) => self.note(&format!("from the cloud, about ${cost:.2} (estimate)")),
                    ("cloud", None) => self.note("from the cloud"),
                    (_, Some(cost)) if cost > 0.0 => self.note(&format!("about ${cost:.4} (estimate)")),
                    _ => {}
                }
            }
            FromCore::ConfirmRequest { id, level, summary, details, .. } => self.ask(id, &level, &summary, &details),
            FromCore::Error { message, .. } => self.add(&text_label(&message, "kiri-error")),
            FromCore::ResetDone => {
                while let Some(child) = self.log.first_child() {
                    self.log.remove(&child);
                }
                self.meter.set_visible(false);
                self.note("Conversation forgotten.");
            }
        }
    }

    // --- the connection ------------------------------------------------------------------------

    fn connect(self: &Rc<Self>) {
        let Some(path) = socket_path().filter(|p| p.exists()) else {
            self.lost("Mr. Kiri's core is not running (start it with: python -m kiri_core --serve)");
            return;
        };
        let weak = Rc::downgrade(self);
        gio::SocketClient::new().connect_async(&gio::UnixSocketAddress::new(&path), gio::Cancellable::NONE, move |result| {
            let Some(chat) = weak.upgrade() else { return };
            match result {
                Ok(connection) => {
                    let lines = gio::DataInputStream::new(&connection.input_stream());
                    chat.connection.replace(Some(connection));
                    chat.read_next(lines);
                }
                Err(_) => chat.lost("Mr. Kiri's core is not answering"),
            }
        });
    }

    fn read_next(self: &Rc<Self>, lines: gio::DataInputStream) {
        let weak = Rc::downgrade(self);
        let stream = lines.clone();
        lines.read_line_utf8_async(glib::Priority::DEFAULT, gio::Cancellable::NONE, move |result| {
            let Some(chat) = weak.upgrade() else { return };
            match result {
                Ok(Some(line)) => {
                    if let Some(message) = protocol::parse(&line) {
                        chat.handle(message);
                    }
                    chat.read_next(stream);
                }
                _ => chat.lost("Mr. Kiri's core went away"),
            }
        });
    }

    /// No core: say so, drop what was open, and look again in a few seconds.
    fn lost(self: &Rc<Self>, why: &str) {
        self.connection.replace(None);
        if self.pending.take().is_some() {
            self.clear_question(); // the core is gone: for it, the question was answered with no
        }
        self.set_status(why);
        if self.retrying.replace(true) {
            return;
        }
        let weak = Rc::downgrade(self);
        glib::timeout_add_seconds_local_once(RETRY_SECONDS, move || {
            if let Some(chat) = weak.upgrade() {
                chat.retrying.set(false);
                chat.connect();
            }
        });
    }
}
