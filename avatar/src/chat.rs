//! The chat box: a small window next to Mr. Kiri where the user types and reads, and where the
//! core's questions ("may I do this?") are answered.
//!
//! It is styled after him: a dark TV panel with faint scanlines, a small tag that reads STANDBY,
//! ON AIR (lit red while he works) or NO SIGNAL, and his red and cyan glitch as the mark beside
//! his answers. Nothing in it animates: it is drawn again only when its content changes.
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

use crate::head;
use crate::hypr;
use crate::picker::{self, Picker};
use crate::protocol::{self, FromCore, Suggestion, ToCore, Typed};

const MAX_ENTRIES: usize = 60;
/// The sound starts a moment after it is asked for: typing waits this long so that they begin together.
const TYPING_LEAD_MS: u64 = 90;
const MAX_REMEMBERED_INPUTS: usize = 30;
const RETRY_SECONDS: u32 = 3;

const CSS: &str = "
window.kiri-chat { background: none; }
.kiri-panel {
  background-color: #101013;
  background-image: repeating-linear-gradient(to bottom, rgba(255,255,255,0.028) 0px, rgba(255,255,255,0.028) 1px, rgba(255,255,255,0) 1px, rgba(255,255,255,0) 3px);
  border: 2px solid #2c2c31; border-radius: 7px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.05);
  padding: 7px 10px 10px 10px;
}
.kiri-panel label { color: #ececec; }
.kiri-tag { font-family: monospace; font-size: 10px; font-weight: bold; letter-spacing: 2px; padding: 1px 7px; border-radius: 2px; background: #1b1b1f; color: #74747d; }
.kiri-tag.on-air { background: #210c0f; color: #ff3b47; text-shadow: 0 0 6px rgba(255,59,71,0.75); }
.kiri-tag.no-signal { color: #2fb8b8; }
.kiri-meter, .kiri-detail, .kiri-note, .kiri-tools { color: #8f8f98; font-size: 11px; }
.kiri-code { color: #2fb8b8; font-family: monospace; font-size: 10px; letter-spacing: 1px; }
.kiri-meter { font-family: monospace; font-size: 10px; letter-spacing: 1px; }
.kiri-grip { color: #5d5d66; font-size: 12px; padding: 0 3px; }
.kiri-grip:hover { color: #2fb8b8; }
.kiri-rule { background: #2c2c31; min-height: 1px; }
.kiri-user { background: rgba(255,255,255,0.07); border: 1px solid #3b3b42; border-radius: 3px; padding: 5px 9px; }
.kiri-answer { border-left: 2px solid #e23a48; box-shadow: -3px 2px 0 0 #2fb8b8; margin-left: 4px; padding: 1px 0 1px 9px; }
.kiri-tools { font-family: monospace; font-size: 10px; }
.kiri-error { color: #ff6b74; }
.kiri-command { font-family: monospace; font-size: 11px; color: #cfcfd6; }
.kiri-notice { background: #16161a; border: 1px solid #3b3b42; border-left: 2px solid #e23a48; border-radius: 3px; padding: 6px 9px; }
.kiri-notice .key { color: #ff3b47; font-size: 10px; font-family: monospace; letter-spacing: 1px; }
.kiri-confirm { background: #16161a; border: 1px solid #2fb8b8; border-radius: 3px; padding: 8px 9px; }
.kiri-confirm.cloud { border-color: #e23a48; }
.kiri-confirm .title { font-weight: bold; }
.kiri-confirm .key { color: #8f8f98; font-size: 10px; font-family: monospace; letter-spacing: 1px; }
.kiri-confirm button { background: #1f1f24; color: #ececec; border: 1px solid #3b3b42; border-radius: 3px; box-shadow: none; padding: 3px 12px; min-height: 0; }
.kiri-confirm button.yes { border-color: #2fb8b8; }
.kiri-confirm button:hover { background: #2a2a31; }
.kiri-suggest button { background: none; border: none; box-shadow: none; padding: 2px 6px; border-radius: 3px; min-height: 0; }
.kiri-suggest button.chosen, .kiri-suggest button:hover { background: rgba(47,184,184,0.20); }
.kiri-suggest .what { color: #8f8f98; font-size: 11px; }
.kiri-picker { border: 1px solid #2b2b33; border-radius: 3px; padding: 3px; background: #131317; }
.kiri-panel .kiri-picker label.kiri-picker-head { color: #2fb8b8; font-family: monospace; font-size: 10px; letter-spacing: 1px; padding: 2px 6px; }
.kiri-picker .note { color: #8f8f98; font-size: 11px; padding: 0 6px 2px 6px; }
.kiri-picker button { border-radius: 0; }
.kiri-picker button.chosen, .kiri-picker button.chosen:hover { background: #2a1517; box-shadow: inset 2px 0 0 #ff3b47; }
.kiri-picker button:hover { background: rgba(255,255,255,0.05); }
.kiri-panel entry { background: #18181c; color: #ececec; border: 1px solid #34343a; border-radius: 3px; box-shadow: none; min-height: 28px; }
.kiri-panel entry:focus-within { border-color: #2fb8b8; }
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

/// Something typed or done in the chat box that concerns the avatar itself.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Body {
    /// "Not here": he goes somewhere else.
    Away,
    /// Do not disturb, on or off.
    Quiet,
    Hide,
    NextMonitor,
    Head,
    Whole,
    /// The box was resized to this width and list height.
    Resized(i32, i32),
    /// What he is doing changed (for his face and his tie).
    Mood(Mood),
    /// The box was opened (true) or closed.
    Shown(bool),
    /// The user said hello.
    Greeting,
    /// An answer of this many characters arrived.
    Answered(usize),
    /// The expression he chose for his answer (one of his faces).
    Face(&'static str),
    /// A notice from a script or a reminder arrived: he comes over to say it.
    Notice,
    /// Coding agents elsewhere on this PC: how many are working, how many wait for the user.
    Code(u32, u32),
}

/// What he is doing, as far as the chat box knows.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub enum Mood {
    #[default]
    Idle,
    Thinking,
    /// Waiting for a yes or no.
    Asking,
    /// Something just went wrong.
    Trouble,
    /// No core, or no model answering.
    NoSignal,
    /// Resting while the user plays: the model is off the GPU.
    Resting,
    /// The microphone is open: he is listening to the user.
    Listening,
    /// He is saying his answer aloud.
    Talking,
}

/// (the pointer on the desktop, the box's size) when a resize began.
type ResizeStart = ((i32, i32), (i32, i32));
type BodyHandler = Box<dyn Fn(Body)>;

#[derive(Clone, Copy, PartialEq)]
enum Tag {
    Standby,
    OnAir,
    NoSignal,
    Resting,
}

pub struct Chat {
    window: gtk::Window,
    panel: gtk::Box,
    tag: gtk::Label,
    /// A sentence under the header when there is something to explain ("the core is not running").
    detail: gtk::Label,
    /// Who is at work elsewhere (Claude Code, Codex): shown under the header while there is anyone.
    code: gtk::Label,
    /// "CTX 22%": how full the model's memory of the conversation is.
    meter: gtk::Label,
    log: gtk::Box,
    scroller: gtk::ScrolledWindow,
    question: gtk::Box,
    /// What the user could type next, shown while a command is being typed.
    suggest: gtk::Box,
    suggestions: RefCell<Vec<Suggestion>>,
    /// The menu the core sent for a command that still needs a choice (drawn where suggestions are).
    picker: RefCell<Picker>,
    /// The typed command whose menu is awaited: its line in the log is taken away when the menu
    /// opens, because the command that really runs is the one picked.
    asked_bubble: RefCell<Option<gtk::Label>>,
    /// Set while the entry line is the masked field for an API key: the name the key is stored under.
    key_for: RefCell<Option<String>>,
    chosen: Cell<usize>,
    /// Stay at the newest entry. Off while the user has scrolled up to read.
    follow: Rc<Cell<bool>>,
    entry: gtk::Entry,
    /// The three corners the box can be resized from; the one away from its anchored corner shows.
    grips: [gtk::Label; 3],
    place: Cell<Place>,
    /// Width of the box and height of its message list.
    size: Cell<(i32, i32)>,
    resize_from: Cell<Option<ResizeStart>>,
    /// What was typed before, newest last; the up arrow brings it back.
    inputs: RefCell<Vec<String>>,
    input_at: Cell<Option<usize>>,
    body: RefCell<Option<BodyHandler>>,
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

/// About how many characters fit on a line of a box this wide.
fn chars_for(width: i32) -> i32 {
    ((width - 44) as f32 / 7.4) as i32
}

/// What the empty entry line says.
const ENTRY_HINT: &str = "Ask Mr. Kiri…   / for commands";

/// His body's own commands: carried out by the avatar, never sent to the core.
fn body_command(text: &str) -> Option<Body> {
    match text {
        "/away" => Some(Body::Away),
        "/quiet" => Some(Body::Quiet),
        "/hide" => Some(Body::Hide),
        "/monitor" => Some(Body::NextMonitor),
        "/head" => Some(Body::Head),
        "/body" => Some(Body::Whole),
        _ => None,
    }
}

impl Chat {
    pub fn new(app: &gtk::Application, say_first: Option<String>, type_first: Option<String>, size: (i32, i32)) -> Rc<Chat> {
        let size = head::chat_size(size.0, size.1);
        let css = gtk::CssProvider::new();
        css.load_from_string(CSS);
        if let Some(display) = gdk::Display::default() {
            gtk::style_context_add_provider_for_display(&display, &css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
        }

        let window = gtk::Window::builder().application(app).decorated(false).resizable(false).build();
        window.add_css_class("kiri-chat");
        window.init_layer_shell();
        window.set_namespace(Some("kiri-chat"));
        window.set_layer(Layer::Overlay);
        // On demand: the box gets the keyboard when it is clicked or opened, and gives it back when
        // another window is clicked. It never grabs the keyboard for itself.
        window.set_keyboard_mode(KeyboardMode::OnDemand);
        window.set_exclusive_zone(-1);

        let grip = |tip: &str| {
            let grip = gtk::Label::new(Some("◢"));
            grip.add_css_class("kiri-grip");
            grip.set_tooltip_text(Some(tip));
            grip.set_cursor_from_name(Some("nwse-resize"));
            grip.set_visible(false);
            grip
        };
        let grips = [grip("Drag to resize"), grip("Drag to resize"), grip("Drag to resize")];
        grips[0].set_text("◤");
        grips[1].set_text("◥");
        grips[1].set_cursor_from_name(Some("nesw-resize"));

        let tag = gtk::Label::new(Some("STANDBY"));
        tag.add_css_class("kiri-tag");
        let meter = gtk::Label::new(None);
        meter.add_css_class("kiri-meter");
        meter.set_hexpand(true);
        meter.set_xalign(1.0);
        let header = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        header.append(&grips[0]);
        header.append(&tag);
        header.append(&meter);
        header.append(&grips[1]);
        let rule = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        rule.add_css_class("kiri-rule");
        let detail = gtk::Label::new(None);
        detail.set_xalign(0.0);
        detail.set_wrap(true);
        detail.add_css_class("kiri-detail");
        detail.set_visible(false);
        let code = gtk::Label::new(None);
        code.set_xalign(0.0);
        code.set_wrap(true);
        code.add_css_class("kiri-code");
        code.set_visible(false);

        let log = gtk::Box::new(gtk::Orientation::Vertical, 8);
        let scroller = gtk::ScrolledWindow::new();
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_propagate_natural_height(true);
        scroller.set_child(Some(&log));
        scroller.set_visible(false); // an empty list would still take room: it appears with the first entry
        let question = gtk::Box::new(gtk::Orientation::Vertical, 6);
        let suggest = gtk::Box::new(gtk::Orientation::Vertical, 1);
        suggest.add_css_class("kiri-suggest");
        suggest.set_visible(false);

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
        entry.set_placeholder_text(Some(ENTRY_HINT));
        entry.set_max_length(protocol::MAX_TEXT_CHARS as i32);
        entry.set_hexpand(true);
        let footer = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        footer.append(&entry);
        footer.append(&grips[2]);

        let panel = gtk::Box::new(gtk::Orientation::Vertical, 7);
        panel.add_css_class("kiri-panel");
        panel.append(&header);
        panel.append(&rule);
        panel.append(&detail);
        panel.append(&code);
        panel.append(&scroller);
        panel.append(&question);
        panel.append(&suggest);
        panel.append(&footer);
        window.set_child(Some(&panel));

        let chat = Rc::new(Chat {
            window,
            panel,
            tag,
            detail,
            code,
            meter,
            log,
            scroller,
            question,
            suggest,
            suggestions: RefCell::new(Vec::new()),
            picker: RefCell::new(Picker::new()),
            asked_bubble: RefCell::new(None),
            key_for: RefCell::new(None),
            chosen: Cell::new(0),
            follow,
            entry,
            grips,
            place: Cell::new(Place::Corner { right: 0, bottom: 0 }),
            size: Cell::new(size),
            resize_from: Cell::new(None),
            inputs: RefCell::new(Vec::new()),
            input_at: Cell::new(None),
            body: RefCell::new(None),
            connection: RefCell::new(None),
            pending: RefCell::new(None),
            retrying: Cell::new(false),
            say_first: RefCell::new(say_first),
            type_first: RefCell::new(type_first),
        });
        chat.apply_size();
        chat.show_grip();

        let weak = Rc::downgrade(&chat);
        chat.entry.connect_activate(move |entry| {
            if let Some(chat) = weak.upgrade() {
                let text = entry.text().to_string();
                entry.set_text("");
                chat.typed(&text);
            }
        });
        // While a command is typed, offer what it could become: the avatar's own commands at once,
        // the core's when it answers.
        let weak = Rc::downgrade(&chat);
        chat.entry.connect_changed(move |entry| {
            let Some(chat) = weak.upgrade() else { return };
            if chat.key_for.borrow().is_some() {
                return; // a key is being typed: it is no command, and nothing about it goes anywhere yet
            }
            let text = entry.text();
            chat.drop_picker(); // typing takes over from choosing
            chat.show_suggestions(protocol::body_suggestions(&text));
            if let Some(request) = protocol::suggestions_for(&text).filter(|_| chat.connection.borrow().is_some()) {
                chat.send(&request);
            }
        });
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture); // before the entry handles Tab and the arrows itself
        let weak = Rc::downgrade(&chat);
        keys.connect_key_pressed(move |_, key, _, _| {
            let Some(chat) = weak.upgrade() else { return glib::Propagation::Proceed };
            if chat.picker.borrow().is_open() {
                let pressed = match key {
                    gdk::Key::Up => picker::Key::Up,
                    gdk::Key::Down => picker::Key::Down,
                    gdk::Key::Return | gdk::Key::KP_Enter => picker::Key::Enter,
                    gdk::Key::Left | gdk::Key::BackSpace => picker::Key::Back,
                    gdk::Key::Escape => picker::Key::Close, // closes the choices, not the chat box
                    gdk::Key::Tab | gdk::Key::ISO_Left_Tab => return glib::Propagation::Stop,
                    _ => return glib::Propagation::Proceed, // a letter goes to the entry line, which closes the choices
                };
                let action = chat.picker.borrow_mut().key(pressed);
                chat.picker_action(action);
                return glib::Propagation::Stop;
            }
            if chat.key_for.borrow().is_some() {
                return match key {
                    gdk::Key::Escape => {
                        chat.end_key_entry();
                        chat.note("No key was stored.");
                        glib::Propagation::Stop
                    }
                    gdk::Key::Up | gdk::Key::Down | gdk::Key::Tab | gdk::Key::ISO_Left_Tab => glib::Propagation::Stop, // no history, no suggestions
                    _ => glib::Propagation::Proceed,
                };
            }
            let offered = chat.suggestions.borrow().len();
            match key {
                gdk::Key::Escape => chat.close(),
                gdk::Key::Tab | gdk::Key::ISO_Left_Tab if offered > 0 => chat.take_suggestion(chat.chosen.get()),
                gdk::Key::Down if offered > 0 => chat.choose((chat.chosen.get() + 1) % offered),
                gdk::Key::Up if offered > 0 => chat.choose((chat.chosen.get() + offered - 1) % offered),
                gdk::Key::Up => chat.recall(true),
                gdk::Key::Down => chat.recall(false),
                _ => return glib::Propagation::Proceed,
            }
            glib::Propagation::Stop
        });
        chat.window.add_controller(keys);
        for (index, grip) in chat.grips.iter().enumerate() {
            chat.connect_grip(grip, index);
        }

        chat.set_tag(Tag::NoSignal, "looking for Mr. Kiri's core…");
        chat.connect();
        chat
    }

    /// Who to tell about things that concern the avatar itself (`/hide`, a new size, ...).
    pub fn on_body(&self, handler: impl Fn(Body) + 'static) {
        self.body.replace(Some(Box::new(handler)));
    }

    fn tell_body(&self, what: Body) {
        if let Some(handler) = self.body.borrow().as_ref() {
            handler(what);
        }
    }

    // --- showing, placing and sizing -----------------------------------------------------------

    pub fn window(&self) -> &gtk::Window {
        &self.window
    }

    pub fn width(&self) -> i32 {
        self.size.get().0
    }

    pub fn is_open(&self) -> bool {
        self.window.is_visible()
    }

    pub fn open(&self) {
        self.window.present();
        self.entry.grab_focus();
        self.scroll_down();
        self.tell_body(Body::Shown(true));
    }

    /// Show the box without taking the keyboard: for what he does by himself (listening, a notice).
    pub fn show_without_focus(&self) {
        self.window.present();
        self.scroll_down();
        self.tell_body(Body::Shown(true));
    }

    /// Hide the box. An unanswered question from the core is answered with no.
    pub fn close(&self) {
        self.end_key_entry();
        self.drop_picker();
        self.answer(false);
        self.window.set_visible(false);
        self.tell_body(Body::Shown(false));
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
        self.place.set(place);
        self.show_grip();
    }

    /// The grip sits in the corner that is free to move: opposite the one the box is anchored by.
    fn show_grip(&self) {
        let free = match self.place.get() {
            Place::Corner { .. } => 0, // anchored bottom-right: grows up and to the left
            Place::Above { .. } => 1,  // anchored bottom-left: grows up and to the right
            Place::Below { .. } => 2,  // anchored top-left: grows down and to the right
        };
        for (index, grip) in self.grips.iter().enumerate() {
            grip.set_visible(index == free);
        }
    }

    fn apply_size(&self) {
        let (width, height) = self.size.get();
        self.panel.set_size_request(width, -1);
        self.scroller.set_max_content_height(height);
        self.window.set_default_size(width, -1);
        let chars = chars_for(width);
        self.detail.set_max_width_chars(chars);
        let mut child = self.log.first_child();
        while let Some(widget) = child {
            if let Some(label) = widget.downcast_ref::<gtk::Label>() {
                label.set_max_width_chars(chars);
            }
            child = widget.next_sibling();
        }
        self.window.queue_resize();
    }

    fn connect_grip(self: &Rc<Self>, grip: &gtk::Label, corner: usize) {
        // The box moves under the pointer while it is resized, so the pointer's place on the desktop
        // is asked from the compositor (as for dragging the head).
        let drag = gtk::GestureDrag::new();
        let weak = Rc::downgrade(self);
        drag.connect_drag_begin(move |_, _, _| {
            if let Some(chat) = weak.upgrade() {
                chat.resize_from.set(hypr::cursor().map(|pointer| (pointer, chat.size.get())));
            }
        });
        let weak = Rc::downgrade(self);
        drag.connect_drag_update(move |_, _, _| {
            let Some(chat) = weak.upgrade() else { return };
            let (Some((from, (width, height))), Some(pointer)) = (chat.resize_from.get(), hypr::cursor()) else { return };
            let (dx, dy) = (pointer.0 - from.0, pointer.1 - from.1);
            // Pulling the grip away from the anchored corner makes the box bigger.
            let wanted = match corner {
                0 => (width - dx, height - dy),
                1 => (width + dx, height - dy),
                _ => (width + dx, height + dy),
            };
            let size = head::chat_size(wanted.0, wanted.1);
            if chat.size.replace(size) != size {
                chat.apply_size();
            }
        });
        let weak = Rc::downgrade(self);
        drag.connect_drag_end(move |_, _, _| {
            let Some(chat) = weak.upgrade() else { return };
            if chat.resize_from.take().is_some() {
                let (width, height) = chat.size.get();
                chat.tell_body(Body::Resized(width, height)); // remembered for next time
            }
        });
        grip.add_controller(drag);
    }

    // --- the conversation ----------------------------------------------------------------------

    fn text_label(&self, text: &str, class: &str) -> gtk::Label {
        // `Label::new` shows the text as it is: markup stays off, so nothing in it is interpreted.
        let label = gtk::Label::new(Some(text));
        label.set_wrap(true);
        label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
        label.set_xalign(0.0);
        label.set_selectable(true);
        label.set_max_width_chars(chars_for(self.size.get().0));
        label.add_css_class(class);
        label
    }

    fn set_tag(&self, tag: Tag, detail: &str) {
        let (text, class) = match tag {
            Tag::Standby => ("STANDBY", None),
            Tag::OnAir => ("ON AIR", Some("on-air")),
            Tag::NoSignal => ("NO SIGNAL", Some("no-signal")),
            Tag::Resting => ("BE RIGHT BACK", Some("no-signal")),
        };
        self.tag.set_text(text);
        for known in ["on-air", "no-signal"] {
            if Some(known) == class { self.tag.add_css_class(known) } else { self.tag.remove_css_class(known) }
        }
        self.detail.set_text(detail);
        self.detail.set_visible(!detail.is_empty());
        if tag == Tag::NoSignal {
            self.tell_body(Body::Mood(Mood::NoSignal));
        }
    }

    fn add(&self, widget: &impl IsA<gtk::Widget>) {
        let reading_up = !self.follow.get();
        self.scroller.set_visible(true);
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

    /// Show an answer a character at a time, `pace_ms` apart, counted from the clock (so that a
    /// late tick catches up and the letters stay in step with the sound), then with its formatting.
    fn type_out(self: &Rc<Self>, label: &gtk::Label, text: String, marked: Option<String>, pace_ms: f64) {
        let chars: Vec<char> = text.chars().collect();
        label.set_text("");
        let began = std::time::Instant::now() + std::time::Duration::from_millis(TYPING_LEAD_MS);
        let (label, weak) = (label.downgrade(), Rc::downgrade(self));
        let mut shown = 0;
        glib::timeout_add_local(std::time::Duration::from_millis(pace_ms.clamp(16.0, 50.0) as u64), move || {
            let (Some(label), Some(chat)) = (label.upgrade(), weak.upgrade()) else { return glib::ControlFlow::Break };
            if label.parent().is_none() {
                return glib::ControlFlow::Break; // the conversation was cleared meanwhile
            }
            let now = std::time::Instant::now();
            if now < began {
                return glib::ControlFlow::Continue;
            }
            let upto = protocol::typed_so_far((now - began).as_secs_f64() * 1000.0, pace_ms, chars.len());
            if upto >= chars.len() {
                match marked.as_deref() {
                    Some(marked) => label.set_markup(marked),
                    None => label.set_text(&text),
                }
                chat.scroll_down();
                return glib::ControlFlow::Break;
            }
            if upto != shown {
                shown = upto;
                // The marks of bold and code are left out while typing; the formatting comes at the end.
                let so_far: String = chars[..upto].iter().collect::<String>().replace("**", "").replace('`', "");
                label.set_text(&so_far);
                chat.scroll_down();
            }
            glib::ControlFlow::Continue
        });
    }

    fn note(&self, text: &str) {
        self.add(&self.text_label(text, "kiri-note"));
    }

    /// The up and down arrows walk through what was typed before.
    fn recall(&self, older: bool) {
        let inputs = self.inputs.borrow();
        if inputs.is_empty() {
            return;
        }
        let at = match (self.input_at.get(), older) {
            (None, true) => Some(inputs.len() - 1),
            (None, false) => None,
            (Some(i), true) => Some(i.saturating_sub(1)),
            (Some(i), false) => (i + 1 < inputs.len()).then_some(i + 1),
        };
        self.input_at.set(at);
        self.entry.set_text(at.map_or("", |i| inputs[i].as_str()));
        self.entry.set_position(-1);
    }

    /// The entry line stops being the masked field for a key (stored, cancelled, or the box closed).
    fn end_key_entry(&self) {
        if self.key_for.take().is_some() {
            self.entry.set_text("");
            self.entry.set_visibility(true);
            self.entry.set_placeholder_text(Some(ENTRY_HINT));
        }
    }

    fn typed(&self, input: &str) {
        // A key typed into the masked field: sent to be sealed, and kept nowhere here (not in the
        // log, not in the lines the up arrow brings back).
        if let Some(name) = self.key_for.borrow().clone() {
            self.end_key_entry();
            match protocol::key_value(input) {
                Some(value) if self.connection.borrow().is_some() => self.send(&ToCore::KeySet { name, value }),
                Some(_) => self.note("Mr. Kiri's core is not running, so the key was not stored."),
                None => self.note("That is not a key I can store (empty, too long, or more than one line). Nothing was stored."),
            }
            return;
        }
        let text = input.trim();
        if !text.is_empty() {
            let mut inputs = self.inputs.borrow_mut();
            if inputs.last().map(String::as_str) != Some(text) {
                inputs.push(text.to_string());
            }
            if inputs.len() > MAX_REMEMBERED_INPUTS {
                inputs.remove(0);
            }
        }
        self.input_at.set(None);
        if let Some(name) = protocol::key_command(text) {
            // The next line typed is the key: the entry hides what is typed until it is sent or dropped.
            self.drop_picker();
            self.clear_choices();
            self.note(&format!("Key for {name}: type or paste it below."));
            self.entry.set_visibility(false);
            self.entry.set_placeholder_text(Some(&format!("Paste the key for {name} · Enter stores it · Esc cancels")));
            self.key_for.replace(Some(name));
            return;
        }
        // His body's own commands are carried out here; they are not the core's business.
        if let Some(body) = body_command(text) {
            self.tell_body(body);
            return;
        }
        match protocol::typed(input) {
            Typed::Nothing => {}
            Typed::Notice(text) => self.note(text),
            Typed::Send(message) => {
                if self.connection.borrow().is_none() {
                    self.note("Mr. Kiri's core is not running, so nobody is there to answer.");
                    return;
                }
                if let ToCore::UserMessage { text, .. } = &message
                    && protocol::is_greeting(text)
                {
                    self.tell_body(Body::Greeting);
                }
                self.asked_bubble.replace(None);
                if let ToCore::UserMessage { text, .. } | ToCore::Command { text, .. } = &message {
                    let bubble = self.text_label(text, "kiri-user");
                    bubble.set_halign(gtk::Align::End);
                    self.add(&bubble);
                    if let ToCore::Command { text, menus: true } = &message {
                        // It may come back as choices instead of an answer (see `take_menu`).
                        self.picker.borrow_mut().expect(text);
                        self.asked_bubble.replace(Some(bubble));
                    }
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

    // --- choices (the picker) --------------------------------------------------------------------

    /// A menu came from the core. Only the answer to what was asked last is shown: one that comes
    /// late, after the user went on, is dropped.
    fn take_menu(self: &Rc<Self>, menu: protocol::Menu) {
        if !self.picker.borrow().accepts(&menu) {
            return;
        }
        if let Some(bubble) = self.asked_bubble.take() {
            self.log.remove(&bubble);
            if self.log.first_child().is_none() {
                self.scroller.set_visible(false); // an empty list would still take room
            }
        }
        let mut menu = menu;
        if menu.typed == "/" {
            // The list of all commands also has his body's own, which the core knows nothing about.
            menu.items.extend(protocol::BODY_COMMANDS.iter().map(|(name, what)| protocol::MenuItem {
                label: name.to_string(),
                detail: what.to_string(),
                run: Some(name.to_string()),
                more: None,
                fill: None,
            }));
        }
        self.picker.borrow_mut().open(menu);
        self.draw_picker();
    }

    /// Draw the open menu where suggestions are shown (the two are never shown together). It only
    /// reads the picker: every change goes through `picker_action`.
    fn draw_picker(self: &Rc<Self>) {
        self.clear_choices();
        let picker = self.picker.borrow();
        if !picker.is_open() {
            return;
        }
        self.suggest.add_css_class("kiri-picker");
        let head = gtk::Label::new(Some(&format!("{} · ↑↓ ENTER · ESC", picker.title())));
        head.set_xalign(0.0);
        head.add_css_class("kiri-picker-head");
        self.suggest.append(&head);
        if !picker.note().is_empty() {
            let note = gtk::Label::new(Some(picker.note()));
            note.set_xalign(0.0);
            note.set_wrap(true);
            note.add_css_class("note");
            self.suggest.append(&note);
        }
        for (index, item) in picker.items().iter().enumerate() {
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 12);
            let label = gtk::Label::new(Some(&item.label));
            label.set_xalign(0.0);
            label.set_ellipsize(gtk::pango::EllipsizeMode::End);
            let detail = gtk::Label::new(Some(&item.detail));
            detail.add_css_class("what");
            detail.set_hexpand(true);
            detail.set_xalign(1.0);
            detail.set_ellipsize(gtk::pango::EllipsizeMode::End);
            row.append(&label);
            row.append(&detail);
            let button = gtk::Button::new();
            button.set_child(Some(&row));
            button.set_focus_on_click(false);
            if index == picker.chosen() {
                button.add_css_class("chosen");
            }
            let weak = Rc::downgrade(self);
            button.connect_clicked(move |_| {
                if let Some(chat) = weak.upgrade() {
                    let action = chat.picker.borrow_mut().click(index);
                    chat.picker_action(action);
                }
            });
            self.suggest.append(&button);
        }
        self.suggest.set_visible(true);
    }

    /// Carry out what the picker decided after a key or a click.
    fn picker_action(self: &Rc<Self>, action: picker::Action) {
        match action {
            picker::Action::None => {}
            picker::Action::Redraw | picker::Action::Closed => self.draw_picker(),
            picker::Action::Ask(text) => {
                self.asked_bubble.replace(None);
                self.send(&ToCore::Command { text, menus: true });
            }
            picker::Action::Run(text) => {
                self.draw_picker();
                if let Some(body) = body_command(&text) {
                    self.tell_body(body); // one of his body's own: carried out here, never sent
                    return;
                }
                // What was picked is a command line like a typed one: it is shown and sent as one.
                let bubble = self.text_label(&text, "kiri-user");
                bubble.set_halign(gtk::Align::End);
                self.add(&bubble);
                self.send(&ToCore::Command { text, menus: false });
            }
            picker::Action::Fill(text) => {
                self.draw_picker();
                self.entry.set_text(&text);
                self.entry.set_position(-1);
                self.entry.grab_focus_without_selecting();
            }
        }
    }

    /// Something else needs the box (typing, a question, a notice, the box closing): the choices go.
    fn drop_picker(&self) {
        let mut picker = self.picker.borrow_mut();
        let was_open = picker.is_open();
        picker.close();
        drop(picker);
        if was_open {
            self.clear_choices();
        }
    }

    fn clear_choices(&self) {
        while let Some(child) = self.suggest.first_child() {
            self.suggest.remove(&child);
        }
        self.suggest.remove_css_class("kiri-picker");
        self.suggest.set_visible(false);
        self.suggestions.replace(Vec::new());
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

    // --- confirmations ---------------------------------------------------------------------------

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
        card.append(&self.text_label(summary, "title"));
        for (key, value) in details {
            card.append(&self.text_label(&key.to_uppercase(), "key"));
            card.append(&self.text_label(value, "value"));
        }
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        buttons.set_halign(gtk::Align::End);
        for (label, approved) in [("No (Esc)", false), ("Yes", true)] {
            let button = gtk::Button::with_label(label);
            if approved {
                button.add_css_class("yes");
            }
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

    // --- what the core says ------------------------------------------------------------------------

    fn handle(self: &Rc<Self>, message: FromCore) {
        match message {
            FromCore::Hello { protocol } if protocol != protocol::VERSION => {
                self.set_tag(Tag::NoSignal, "Mr. Kiri's core speaks another version of the protocol: restart both.");
            }
            FromCore::Hello { .. } => {
                self.set_tag(Tag::Standby, "");
                self.tell_body(Body::Mood(Mood::Idle));
                if let Some(text) = self.say_first.take() {
                    self.typed(&text);
                }
                if let Some(text) = self.type_first.take() {
                    self.entry.set_text(&text);
                    self.entry.set_position(-1);
                }
            }
            FromCore::State { value } => match value.as_str() {
                "thinking" => {
                    self.set_tag(Tag::OnAir, "");
                    self.tell_body(Body::Mood(Mood::Thinking));
                }
                "confirm_request" => {
                    self.set_tag(Tag::OnAir, "waiting for your answer");
                    self.tell_body(Body::Mood(Mood::Asking));
                }
                "offline" => self.set_tag(Tag::NoSignal, "the model is not answering. Is one loaded? /load lists them."),
                "listening" => {
                    self.set_tag(Tag::OnAir, "listening...");
                    self.tell_body(Body::Mood(Mood::Listening));
                }
                "speaking" => {
                    self.set_tag(Tag::OnAir, "");
                    self.tell_body(Body::Mood(Mood::Talking));
                }
                "resting" => {
                    self.set_tag(Tag::Resting, "resting while your game runs. /rest off wakes me.");
                    self.tell_body(Body::Mood(Mood::Resting));
                }
                _ => {
                    self.set_tag(Tag::Standby, "");
                    self.tell_body(Body::Mood(Mood::Idle));
                }
            },
            FromCore::CommandResult { text } => {
                // The command ran (it had nothing to choose after all): choices still open belong to
                // a step that is over.
                self.drop_picker();
                self.add(&self.text_label(&text, "kiri-command"))
            }
            FromCore::Menu(menu) => self.take_menu(menu),
            FromCore::Completions { typed, items } => {
                if typed == self.entry.text().as_str() && !self.picker.borrow().is_open() {
                    // An answer for something typed earlier is out of date and is dropped.
                    self.show_suggestions(protocol::merged(items, protocol::body_suggestions(&typed)));
                }
            }
            FromCore::AssistantMessage { text, source, actions, cost_usd, context_used, context_size, face, typing_ms } => {
                if let Some(face) = face.as_deref().and_then(protocol::face_name) {
                    self.tell_body(Body::Face(face));
                }
                self.meter.set_text(protocol::context_short(context_used, context_size).as_deref().unwrap_or(""));
                self.meter.set_tooltip_text(protocol::context_meter(context_used, context_size).as_deref());
                self.tell_body(Body::Answered(text.chars().count()));
                if !actions.is_empty() {
                    let ran: Vec<String> = actions.iter().map(|a| format!("· {} → {}", a.tool, a.error_code.as_deref().unwrap_or(&a.outcome))).collect();
                    self.add(&self.text_label(&ran.join("\n"), "kiri-tools"));
                }
                // The answer is escaped first; the only markup in it is the bold and monospace
                // that `text::markup` adds itself. If Pango still refuses it, plain text is shown.
                let answer = self.text_label(&text, "kiri-answer");
                let marked = crate::text::markup(&text);
                let marked = gtk::pango::parse_markup(&marked, '\0').is_ok().then_some(marked);
                match protocol::typing_pace(typing_ms) {
                    // He "talks" in blips: the text is typed out in step with them, then shown whole.
                    Some(pace) => self.type_out(&answer, text.clone(), marked, pace),
                    None => {
                        if let Some(marked) = marked.as_deref() {
                            answer.set_markup(marked);
                        }
                    }
                }
                self.add(&answer);
                match (source.as_str(), cost_usd) {
                    ("cloud", Some(cost)) => self.note(&format!("from the cloud, about ${cost:.2} (estimate)")),
                    ("cloud", None) => self.note("from the cloud"),
                    (_, Some(cost)) if cost > 0.0 => self.note(&format!("about ${cost:.4} (estimate)")),
                    _ => {}
                }
            }
            FromCore::ConfirmRequest { id, level, summary, details, .. } => {
                self.drop_picker();
                self.ask(id, &level, &summary, &details)
            }
            FromCore::Error { message, .. } => {
                self.drop_picker();
                self.add(&self.text_label(&message, "kiri-error"));
                self.tell_body(Body::Mood(Mood::Trouble));
            }
            FromCore::CodeSessions { line, working, waiting } => {
                self.code.set_text(&line);
                self.code.set_visible(!line.is_empty());
                self.tell_body(Body::Code(working, waiting));
            }
            FromCore::Heard { text } => {
                // What the user said aloud: shown and sent like a typed message, but never run as a
                // command (a misheard "slash reset" must not do anything).
                let text = text.trim();
                if text.is_empty() || text.chars().count() > protocol::MAX_TEXT_CHARS || self.connection.borrow().is_none() {
                    return;
                }
                if !self.is_open() {
                    self.window.present();
                    self.tell_body(Body::Shown(true));
                }
                if protocol::is_greeting(text) {
                    self.tell_body(Body::Greeting);
                }
                let bubble = self.text_label(&format!("\u{1F399} {text}"), "kiri-user");
                bubble.set_halign(gtk::Align::End);
                self.add(&bubble);
                self.send(&ToCore::UserMessage { text: text.to_string(), spoken: true });
            }
            FromCore::Notice { text, title } => {
                // Shown as it came (plain text, no markup), under its heading. The body is told
                // first, so that he comes over before the box opens beside him.
                self.tell_body(Body::Notice);
                self.drop_picker();
                let heading = gtk::Label::new(Some(&title.unwrap_or_else(|| "Notice".to_string()).to_uppercase()));
                heading.set_xalign(0.0);
                heading.add_css_class("key");
                let card = gtk::Box::new(gtk::Orientation::Vertical, 2);
                card.add_css_class("kiri-notice");
                card.append(&heading);
                card.append(&self.text_label(&text, "kiri-notice-text"));
                self.add(&card);
                if !self.is_open() {
                    self.window.present(); // shown, but the keyboard stays where the user is typing
                    self.tell_body(Body::Shown(true));
                }
                self.scroll_down();
            }
            FromCore::Panel { .. } | FromCore::Status { .. } => {} // the panel (next commit)
            FromCore::SettingsDone { field, ok } => {
                if let Some(name) = field.strip_prefix("keys.").filter(|_| ok) {
                    self.note(&format!("Key {name}: stored."));
                }
            }
            FromCore::ResetDone => {
                while let Some(child) = self.log.first_child() {
                    self.log.remove(&child);
                }
                self.meter.set_text("");
                self.note("Conversation forgotten.");
            }
        }
    }

    // --- the connection ------------------------------------------------------------------------

    fn connect(self: &Rc<Self>) {
        let Some(path) = socket_path().filter(|p| p.exists()) else {
            self.lost("Mr. Kiri's core is not running.");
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
                Err(_) => chat.lost("Mr. Kiri's core is not answering."),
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
                _ => chat.lost("Mr. Kiri's core went away."),
            }
        });
    }

    /// No core: say so, drop what was open, and look again in a few seconds.
    fn lost(self: &Rc<Self>, why: &str) {
        self.connection.replace(None);
        self.end_key_entry();
        self.drop_picker();
        if self.pending.take().is_some() {
            self.clear_question(); // the core is gone: for it, the question was answered with no
        }
        self.set_tag(Tag::NoSignal, why);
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
