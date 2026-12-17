//! The chat box: a small window next to ABEL where the user types and reads, and where the
//! core's questions ("may I do this?") are answered.
//!
//! There is one conversation (`talk`), and it is in one place: in the box under her, for a quick
//! question, or in the app window (app_window.rs) while that is open and the box is not. The pages
//! (`paper`: teaching, library, models, settings, log) are in the window only. The accent colour is
//! the colour of the brain that answers; the conversation's text can be made larger and smaller
//! (Ctrl and + or -, Ctrl and the wheel), and that is remembered.
//!
//! It also owns the connection to the core (a Unix socket, see `protocol.rs`). Everything runs on
//! GTK's own event loop: reading a line from the socket is asynchronous, so there are no threads
//! and nothing polls while the conversation is quiet. When the core is not running, the box says
//! so and looks for the socket again every few seconds.
//!
//! Every text from the core is shown as plain text, exactly as sent. The one exception is the
//! model's answer, where the Markdown a model writes (headings, lists, bold, code) is shown as
//! such, after the whole answer has been escaped (`text.rs`).

use std::cell::{Cell, RefCell};
use std::rc::Rc;

use gtk::prelude::*;
use gtk::{gdk, gio, glib};
use gtk4 as gtk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

use crate::app_rules::{self, App, Home};
use crate::overlay;
use crate::state;
use crate::hypr;
use crate::page_view;
use crate::pages::{self, Tab};
use crate::panel;
use crate::picker::{self, Picker};
use crate::protocol::{self, FromCore, Suggestion, ToCore, Typed};
use crate::wire::socket_path;

const MAX_ENTRIES: usize = 60;
/// The sound starts a moment after it is asked for: typing waits this long so that they begin together.
const TYPING_LEAD_MS: u64 = 90;
/// The most choices drawn at once: a longer list moves with the arrows (the head says where in it they are).
const PICKER_ROWS: usize = 9;
const MAX_REMEMBERED_INPUTS: usize = 30;
const RETRY_SECONDS: u32 = 3;
/// How often the core is asked again for the microphone's levels while the meter stays on screen.
/// How often the server page is asked for again while it is on screen.
const SERVER_AGAIN: std::time::Duration = std::time::Duration::from_secs(3);
const SERVER_WAITS: std::time::Duration = std::time::Duration::from_secs(60);
const METER_AGAIN: std::time::Duration = std::time::Duration::from_secs(240);

pub(crate) const CSS: &str = "
@keyframes abel-in { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
window.abel-chat { background: none; }
.abel-outer { background-color: #07090c; border-radius: 18px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.055); font-family: 'Adwaita Sans', Inter, sans-serif; }
.abel-outer button { transition: background-color 140ms, color 140ms, box-shadow 140ms; }
.abel-outer label { color: #eceff4; }
.abel-outer .abel-tabs button label, .abel-outer .abel-flat label, .abel-outer .abel-quick button label, .abel-outer .abel-plus label, .abel-outer .abel-send label, .abel-outer .abel-sizer label, .abel-outer .abel-copy label, .abel-outer .abel-code-copy label, .abel-outer .abel-confirm button label { color: inherit; }
.abel-top { padding: 9px 14px 5px 14px; }
.abel-top label.abel-name { font-weight: 600; font-size: 13px; letter-spacing: 0.14em; color: #b4bac6; padding: 0 4px; }
.abel-outer label.abel-brain { color: #b4bac6; font-size: 12px; padding: 0 4px; }
.abel-top label.abel-tag { font-size: 12px; padding: 0 6px; color: #7d8594; }
.abel-top label.abel-tag.on-air { color: @abel_accent; }
.abel-top label.abel-tag.no-signal { color: #e9b866; }
.abel-top label.abel-meter { color: #808897; font-size: 11px; }
.abel-sizer { background: none; border: none; box-shadow: none; color: #7d8594; padding: 4px 5px; border-radius: 7px; min-height: 0; min-width: 0; font-size: 12px; }
.abel-sizer:hover { color: #eceff4; background-color: rgba(255,255,255,0.06); }
.abel-outer label.abel-grip { color: #808897; font-size: 12px; padding: 0 3px; }
.abel-outer label.abel-grip:hover { color: @abel_accent; }
.abel-panel { padding: 8px 12px 12px 12px; }
.abel-panel.abel-paper { padding: 4px 28px 16px 28px; }
.abel-app .abel-panel.abel-talk { padding: 4px 12px 12px 12px; }
.abel-crown { padding: 12px 12px 8px 12px; background-image: radial-gradient(ellipse 120px 110px at 50% 84px, alpha(@abel_accent, 0.075), alpha(@abel_accent, 0)); }
.abel-outer label.abel-state { color: #eceff4; font-size: 14px; }
.abel-outer label.abel-state.busy { color: @abel_accent; }
.abel-outer label.abel-state.trouble { color: #ff9d95; }
.abel-outer label.abel-state.asking { color: #f0bd6a; }
.abel-scrim { background-color: rgba(2,3,4,0.72); font-family: 'Adwaita Sans', Inter, sans-serif; }
.abel-palette { background-color: #10131a; border-radius: 16px; box-shadow: 0 0 0 1px alpha(@abel_accent, 0.25), 0 0 60px -10px alpha(@abel_accent, 0.35), 0 30px 80px rgba(0,0,0,0.8); margin-top: 130px; padding-bottom: 6px; }
.abel-palette entry { background: none; border: none; box-shadow: inset 0 -1px 0 rgba(255,255,255,0.05); outline: none; border-radius: 0; color: #eceff4; font-size: 16px; padding: 15px 18px; min-height: 0; }
.abel-palette .abel-place { padding: 8px 18px; }
.abel-palette .abel-place.on { background-color: alpha(@abel_accent, 0.08); }
.abel-palette label.abel-place-name { color: #b4bac6; font-size: 14px; }
.abel-palette .abel-place.on label.abel-place-name { color: #eceff4; }
.abel-palette label.abel-place-where { color: #808897; font-size: 12px; }
.abel-palette label.abel-place-none { color: #808897; font-size: 13px; padding: 12px 18px; }
.abel-field.found { background-color: alpha(@abel_accent, 0.09); }
.abel-studio { box-shadow: inset 1px 0 0 rgba(255,255,255,0.045); padding: 12px 14px 14px 14px; }
.abel-outer label.abel-readout { color: #7d8594; font-size: 12px; }
.abel-outer label.abel-readout.value { color: #eceff4; }
.abel-outer label.abel-readout.warn { color: #e9b866; }
.abel-log { padding: 4px 2px 10px 2px; }
.abel-log > * { animation: abel-in 220ms ease-out; }
.abel-user { background-color: #171b22; border-radius: 16px 16px 5px 16px; padding: 8px 14px; }
.abel-answer { background-image: linear-gradient(to bottom, alpha(@abel_accent, 0.085), alpha(@abel_accent, 0.035)); box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.15); border-radius: 5px 16px 16px 16px; padding: 13px 17px; }
.abel-outer label.abel-answer-text { font-size: 1.04em; line-height: 1.5; }
.abel-outer label.abel-detail, .abel-outer label.abel-note, .abel-outer label.abel-tools { color: #7d8594; font-size: 0.85em; }
.abel-outer label.abel-tools { font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 0.78em; }
.abel-outer label.abel-elsewhere { color: @abel_accent; font-size: 11.5px; }
.abel-outer label.abel-error { color: #ff8a80; }
.abel-outer label.abel-command { font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 0.85em; color: #b4bac6; }
.abel-code { background-color: #05070a; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.05); border-radius: 10px; margin: 3px 0; }
.abel-outer label.abel-code-name { color: #7d8594; font-size: 0.78em; padding: 6px 12px 2px 12px; }
.abel-code-copy { background: none; border: none; box-shadow: none; color: #7d8594; font-size: 0.78em; padding: 4px 12px 0 12px; min-height: 0; }
.abel-code-copy:hover { color: @abel_accent; }
.abel-outer label.abel-code-text { color: #cfd5df; font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 0.88em; line-height: 1.22; padding: 4px 14px 12px 14px; }
.abel-outer box.abel-live { padding: 2px 3px; }
.abel-outer label.abel-live-head { color: @abel_accent; font-size: 0.9em; font-weight: 500; }
.abel-outer label.abel-live-text, .abel-outer label.abel-step-text { color: #7d8594; font-size: 0.86em; font-style: italic; }
.abel-outer .abel-fold { margin-bottom: 5px; }
.abel-outer .abel-fold title { min-height: 0; padding: 0; }
.abel-outer .abel-fold title label.abel-facts { color: #808897; }
.abel-outer .abel-fold title label { color: #7d8594; font-size: 0.84em; }
.abel-outer .abel-fold title:hover label { color: #b4bac6; }
.abel-outer .abel-fold title expander { color: #808897; min-width: 12px; min-height: 12px; -gtk-icon-size: 12px; margin-right: 5px; }
.abel-outer .abel-fold .abel-steps { box-shadow: inset 1px 0 0 alpha(@abel_accent, 0.3); margin: 5px 0 7px 5px; padding-left: 13px; }
.abel-outer label.abel-step-head { color: #b4bac6; font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 0.76em; }
.abel-outer label.abel-step-head.bad { color: #e9b866; }
.abel-outer label.abel-facts { color: #808897; font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 0.72em; padding-left: 3px; }
.abel-copy { background: none; border: none; box-shadow: none; color: #7d8594; font-size: 0.78em; padding: 0 8px; min-height: 0; opacity: 0; transition: opacity 150ms; }
.abel-turn:hover .abel-copy { opacity: 1; }
.abel-copy:hover { color: @abel_accent; }
.abel-quick { padding: 0 10px 0 10px; }
.abel-quick button { background: none; border: none; box-shadow: none; color: #808897; font-size: 12px; padding: 0 6px; min-height: 28px; }
.abel-quick button:hover { color: #b4bac6; }
.abel-notice { background-color: alpha(@abel_accent, 0.07); border-radius: 12px; padding: 8px 13px; }
.abel-notice .key { color: @abel_accent; font-size: 0.82em; }
.abel-confirm { background-color: #0d1015; box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.45), 0 0 26px alpha(@abel_accent, 0.10); border-radius: 14px; padding: 12px 15px; }
.abel-confirm.cloud { box-shadow: inset 0 0 0 1px alpha(#e9b866, 0.6), 0 0 26px alpha(#e9b866, 0.10); }
.abel-confirm .title { font-weight: 600; }
.abel-confirm .key { color: #7d8594; font-size: 0.82em; }
.abel-confirm button { background-image: none; background-color: rgba(255,255,255,0.06); color: #b4bac6; border: none; border-radius: 10px; box-shadow: none; padding: 5px 18px; min-height: 0; }
.abel-confirm button.yes { background-color: @abel_accent; color: #05100b; font-weight: 600; }
.abel-confirm button:hover { background-color: rgba(255,255,255,0.11); }
.abel-confirm button.yes:hover { background-color: @abel_accent; box-shadow: 0 0 16px alpha(@abel_accent, 0.5); }
.abel-waiting { padding: 3px 10px; margin: 2px 0; }
.abel-suggest, .abel-picker { background-color: #10131a; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.06); border-radius: 12px; padding: 4px; }
.abel-suggest button { background: none; border: none; box-shadow: none; padding: 4px 9px; border-radius: 8px; min-height: 0; }
.abel-suggest button.chosen, .abel-suggest button:hover { background-color: alpha(@abel_accent, 0.12); }
.abel-suggest .what { color: #7d8594; font-size: 11.5px; }
.abel-panel .abel-picker label.abel-picker-head { color: @abel_accent; font-size: 11.5px; font-weight: 600; padding: 3px 9px; }
.abel-picker .note { color: #7d8594; font-size: 11.5px; padding: 0 9px 2px 9px; }
.abel-picker button { border-radius: 8px; }
.abel-picker button.chosen, .abel-picker button.chosen:hover { background-color: alpha(@abel_accent, 0.12); }
.abel-picker button:hover { background-color: rgba(255,255,255,0.05); }
.abel-panel entry { background-color: #12151b; color: #eceff4; border: none; border-radius: 12px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.06); min-height: 34px; padding: 0 10px; outline: none; }
.abel-panel entry:focus-within { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.5); }
.abel-line { background-color: #12151b; border-radius: 20px; padding: 4px 5px 4px 6px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.065), 0 10px 26px rgba(0,0,0,0.45); transition: box-shadow 200ms; }
.abel-line:focus-within { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.45), 0 0 24px alpha(@abel_accent, 0.13), 0 10px 26px rgba(0,0,0,0.45); }
.abel-panel .abel-line entry, .abel-panel .abel-line entry:focus-within { background: none; box-shadow: none; min-height: 32px; padding: 0 4px; font-size: 14px; }
.abel-plus { background: none; color: #7d8594; border: none; border-radius: 999px; padding: 0; min-width: 30px; min-height: 30px; font-size: 18px; box-shadow: none; }
.abel-plus:hover { background-color: rgba(255,255,255,0.07); color: #eceff4; }
.abel-outer label.abel-key { color: #808897; font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 11px; padding: 1px 6px; border-radius: 5px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); }
.abel-outer label.abel-key-what { color: #808897; font-size: 12px; padding-right: 4px; }
.abel-send { background-image: none; background-color: @abel_accent; color: #05100b; border: none; border-radius: 999px; padding: 0; min-width: 32px; min-height: 32px; font-size: 15px; font-weight: bold; box-shadow: 0 0 16px alpha(@abel_accent, 0.42); }
.abel-send:hover { box-shadow: 0 0 22px alpha(@abel_accent, 0.7); }
";

/// Where the chat box goes on the monitor.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Place {
    /// In the bottom-right corner, this far from the right and bottom edges (beside the full body).
    Corner { right: i32, bottom: i32 },
    /// Its top-left corner here (under the head).
    Below { left: i32, top: i32 },
    /// Its top-right corner this far from the right and the top edges (under her, in the right corner).
    TopRight { right: i32, top: i32 },
}

/// Something typed or done in the chat box that concerns the avatar itself.
#[derive(Debug, Clone, PartialEq)]
pub enum Body {
    /// Put her away.
    Hide,
    /// Move her to the other top corner.
    Corner,
    /// The user's key, or a script: show or hide her, or open the chat line.
    Overlay(overlay::Event),
    /// How loud the user's voice is while she listens (0 to 1), and whether the microphone has closed.
    Level(f32, bool),
    /// The user's words for the listening pill changed (`Chat::words` has them): as they form, then as they were heard.
    Words,
    /// Something was heard after listening: an answer follows (or a question was answered).
    Heard,
    /// The brain that answers changed: her colour follows.
    Colour(overlay::Colour),
    /// A word of her answer was just spoken.
    Word,
    /// A key was pressed in the entry line (which one is not said).
    Typing,
    /// How loaded the machine is, for her readout.
    Load(overlay::Load),
    /// The box was opened or put away: she moves to where she belongs for it.
    Panel,
    /// The core is there, or has gone.
    Online(bool),
    /// The app window was asked for (None: by the key, which also leaves it).
    App(Option<app_rules::Key>),
    /// Another page of the window was chosen, or none.
    Tab,
    /// Something in the conversation was asked for by hand: it is shown if it is folded away (true: to type in).
    Talk(bool),
    /// This terminal was chosen in the palette.
    Terminal(String),
    /// Something to say without the chat box: her speech bubble shows it.
    Bubble,
    /// The box was resized to this width and list height.
    Resized(i32, i32),
    /// The conversation's text size changed (percent): to be remembered.
    Zoom(i32),
    /// The rings under her were folded to dots, or opened again: to be remembered.
    Vitals(bool),
    /// The plan column of the Teach section was dragged to this width: to be remembered.
    PlanWidth(i32),
    /// Less motion, or full motion again: the other of what it is now.
    Motion,
    /// What she is doing changed (for her face and her tie).
    Mood(Mood),
    /// The box was opened (true) or closed.
    Shown(bool),
    /// The user said hello.
    Greeting,
    /// An answer of this many characters arrived.
    Answered(usize),
    /// The expression she chose for her answer (one of her faces).
    Face(&'static str),
    /// A notice from a script or a reminder arrived: she comes over to say it.
    Notice,
    /// Coding agents elsewhere on this PC: how many are working, how many wait for the user.
    Code(u32, u32),
}

/// What she is doing, as far as the chat box knows.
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
    /// The microphone is open: she is listening to the user.
    Listening,
    /// She is saying her answer aloud.
    Talking,
}

impl Mood {
    /// What she is doing, as she would say it: shown beside her in the window.
    pub fn words(self) -> &'static str {
        match self {
            Mood::Idle => "Here when you need me",
            Mood::Thinking => "Thinking",
            Mood::Asking => "Waiting for your answer",
            Mood::Trouble => "Something went wrong",
            Mood::NoSignal => "No model is answering",
            Mood::Resting => "Resting while you play",
            Mood::Listening => "Listening",
            Mood::Talking => "Speaking",
        }
    }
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

/// A question of the core's, as it was asked.
#[derive(Clone)]
struct Question {
    level: String,
    summary: String,
    details: Vec<(String, String)>,
}

pub struct Chat {
    /// The small box beside her. The window is in app_window.rs; `app` is what it last said of itself.
    window: gtk::Window,
    app: Cell<App>,
    box_open: Cell<bool>,
    /// The conversation, with its question and its entry line. There is one: it is in the box or in
    /// the window (`home`), in the seat each has for it.
    talk: gtk::Box,
    home: Cell<Home>,
    box_seat: gtk::Box,
    window_seat: gtk::Box,
    /// The window shows it (it may be folded away there), and how wide.
    talk_shown: Cell<bool>,
    talk_width: Cell<i32>,
    /// What the question that is open says, to ask it again in another place, and its "No" button.
    asked: RefCell<Option<Question>>,
    no: RefCell<Option<gtk::Button>>,
    /// The pages with their tabs, and a drawer beside them: in the window.
    paper: gtk::Box,
    paper_width: Cell<i32>,
    tag: gtk::Label,
    /// A sentence under the header when there is something to explain ("the core is not running").
    detail: gtk::Label,
    /// Who is at work elsewhere (Claude Code, Codex): shown under the header while there is anyone.
    code: gtk::Label,
    waiting: gtk::Box,
    /// The quick actions above the entry line, and whether this core can be asked for them.
    quick: gtk::Box,
    quick_ok: Cell<bool>,
    /// The teaching workspace: where it is drawn, what the core last said of it, what is open in it.
    teach_place: gtk::Box,
    /// The knowledge map: in the teaching workspace's place while it is shown. Made when first asked for.
    map_place: gtk::Box,
    map: RefCell<Option<Rc<crate::map_view::MapView>>>,
    teach: RefCell<Option<crate::teach::Workspace>>,
    teach_view: RefCell<crate::teach::View>,
    dialog: RefCell<Option<Rc<crate::teach::Dialog>>>,
    pastes: Cell<u32>,
    plus: gtk::Button,
    /// "context 22%": how full the model's memory of the conversation is.
    meter: gtk::Label,
    log: gtk::Box,
    scroller: gtk::ScrolledWindow,
    question: gtk::Box,
    /// What the user could type next, shown while a command is being typed.
    suggest: gtk::Box,
    suggestions: RefCell<Vec<Suggestion>>,
    /// The menu the core sent for a command that still needs a choice (drawn where suggestions are).
    picker: RefCell<Picker>,
    /// Itself, for timers started from plain methods.
    me: RefCell<std::rc::Weak<Chat>>,
    /// The notice about each terminal that is still in the conversation: a newer one takes its place.
    notices: RefCell<std::collections::HashMap<String, gtk::Box>>,
    /// What the user said aloud, while its answer is awaited with the box closed: the answer goes
    /// to her speech bubble.
    heard: RefCell<Option<String>>,
    /// The question her speech bubble is showing (its id, and how it was asked).
    bubble_asks: RefCell<Option<(String, crate::bubble::Say)>>,
    /// The open question was asked on the desktop: there it is again when the window is left.
    outside: Cell<bool>,
    said: RefCell<Option<crate::bubble::Say>>,
    /// The small size puts itself away when nothing happens in it: the timer for that, and what it goes by.
    hide_timer: RefCell<Option<glib::SourceId>>,
    used: Cell<bool>,
    busy: Cell<bool>,
    pointer_on_it: Cell<bool>,
    newest_chars: Cell<usize>,
    /// Says that older entries exist (the small size shows only the newest).
    earlier: gtk::Label,
    /// The pages (in the window only): the tab row, which tab is shown, where a page is drawn, the
    /// filter line of the pages that have one, and the last thing that happened on the page.
    tabs: gtk::Box,
    /// The brain that answers: in the box's top bar, and under her in the window.
    chip: gtk::Label,
    chip_below: gtk::Label,
    /// The accent colour (the brain's) and the conversation's text size, each as a style of its own.
    accent_css: gtk::CssProvider,
    zoom_css: gtk::CssProvider,
    zoom: Cell<i32>,
    tab: Cell<Tab>,
    page: gtk::ScrolledWindow,
    /// The direct chat's own conversation (under its page): what was asked of the local model itself.
    direct_log: gtk::Box,
    direct_scroller: gtk::ScrolledWindow,
    /// Its own line to type in.
    direct_line: gtk::Entry,
    /// Whether the direct conversation stays at its newest entry (false while the user reads further up).
    direct_follow: Rc<Cell<bool>>,
    /// The card that shows what the model writes right now, with what it has written so far.
    direct_live: RefCell<Option<DirectLive>>,
    /// When the server page was last asked for and not yet answered.
    page_asked: Cell<Option<std::time::Instant>>,
    filter: gtk::Entry,
    page_said: RefCell<String>,
    /// How she is getting to the answer she works on: the request it belongs to, its steps, and the
    /// live card that shows them (see steps.rs). Gone when the answer is there or she stops.
    trail: RefCell<Option<(String, crate::steps::Trail)>>,
    /// The fold made from a finished trail, waiting for its answer card.
    fold: RefCell<Option<gtk::Expander>>,
    live: RefCell<Option<(gtk::Box, gtk::Label, gtk::Label, gtk::Box)>>,
    /// Her answer as far as it is written (shown on the live card until the whole one arrives).
    saying: RefCell<String>,
    /// The folds under the newest answers; an older answer loses its own.
    folds: RefCell<std::collections::VecDeque<glib::WeakRef<gtk::Expander>>>,
    /// The page that is drawn and what its fields showed when it was: to keep what is half typed.
    page_stale: Cell<bool>,
    page_drawn: RefCell<(String, std::collections::HashMap<String, String>)>,
    /// Per page: what was typed into fields that ask first and not sent, when the page was left.
    unsaved: RefCell<std::collections::HashMap<String, Vec<(String, String)>>>,
    /// A line is being sent by a page's button, not typed (see `pages::kept_off_chat`).
    from_page: Cell<bool>,
    /// Commands sent from a page whose answers are still to come: they stay out of the chat
    /// (true: the answer's first line is said on the page).
    off_chat: RefCell<std::collections::VecDeque<(u32, bool)>>,
    /// The number the next page's command gets.
    asks: Cell<u32>,
    /// The hub page as it was last drawn, without its first block (see `draw_page`).
    hub_rest: RefCell<String>,
    /// The folded blocks the user opened (page/title), so that a redraw leaves them open.
    opened: RefCell<std::collections::HashSet<String>>,
    /// The card chosen on each page (by page name), and the blocks of the page that is up: choosing
    /// a card redraws from these, with nothing asked of the core.
    card_chosen: RefCell<std::collections::HashMap<String, String>>,
    /// Changes made on a page that the core has not answered yet, oldest first: the first one is
    /// the one sent, the rest go one at a time, in order.
    changes: RefCell<std::collections::VecDeque<(String, pages::Change)>>,
    /// The change the saved line tells of (Undo takes it back), and which showing of the line this is.
    saved: RefCell<Option<pages::Change>>,
    saved_turn: Cell<u32>,
    page_blocks: RefCell<Vec<protocol::Block>>,
    /// Which corner she is in (for the behaviour page), and whether her overlay wants the readouts.
    corner_left: Cell<bool>,
    less_motion: Cell<bool>,
    /// The desktop's own animations are off: she moves less whatever is chosen.
    desktop_still: Cell<bool>,
    /// Windows on the agents' screen: the Workspace tab is listed only while there are some.
    workspace: Cell<usize>,
    overlay_watches: Cell<bool>,
    /// The core was asked for the microphone's levels (the Voice page's meter is on screen).
    metering: Cell<bool>,
    /// The server page is being looked at again every few seconds.
    watching_server: Cell<bool>,
    /// The user's words for the listening pill.
    words: RefCell<String>,
    meter_turn: Cell<u32>,
    watching: Cell<bool>,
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
    grips: [gtk::Label; 4],
    place: Cell<Place>,
    /// Width of the box and height of its message list.
    size: Cell<(i32, i32)>,
    resize_from: Cell<Option<ResizeStart>>,
    /// What was typed before, newest last; the up arrow brings it back.
    /// What was typed before, and whether it held text off a screen.
    inputs: RefCell<Vec<(String, bool)>>,
    /// The line holds text off a terminal's screen (until it is sent or replaced).
    quoted: Cell<bool>,
    input_at: Cell<Option<usize>>,
    /// What was typed in the direct chat's line, for its own up arrow, and where that arrow is in it.
    direct_inputs: RefCell<Vec<String>>,
    direct_at: Cell<Option<usize>>,
    body: RefCell<Option<BodyHandler>>,
    studio: gtk::Box,
    /// The list of a page that has one (the brains), at its left.
    index: gtk::ScrolledWindow,
    /// The settings of the page beside it, in the drawer in place of the readouts while they are
    /// open (the direct chat's sampling). Only what the core's page says is for the drawer.
    side: gtk::ScrolledWindow,
    side_open: Cell<bool>,
    /// Her place in the window: her picture, what she is doing in words, and the rings.
    stage: gtk::Box,
    crown: gtk::Box,
    state: gtk::Label,
    /// The entry line with its grips, the reminder of the commands in it, and the button that sends.
    slash: gtk::Box,
    send: gtk::Button,
    /// The window's colour: (as it is drawn now, the one it is becoming), and which change is under way.
    accent: Cell<((f32, f32, f32), (f32, f32, f32))>,
    accent_turn: Cell<u32>,
    /// The command palette (Ctrl+K): a veil over the window, the line to type in, the places found,
    /// and what had the focus before.
    scrim: gtk::Box,
    before: RefCell<Option<glib::WeakRef<gtk::Widget>>>,
    seek: gtk::Entry,
    places: gtk::Box,
    /// Every place it knows: the pages, and the settings of the pages the core has described.
    known: RefCell<Vec<crate::palette::Place>>,
    /// The places listed right now (indexes into `known`), and which one is chosen.
    listed: RefCell<Vec<usize>>,
    place_chosen: Cell<usize>,
    /// The pages whose settings were asked for since the core said hello.
    places_asked: Cell<bool>,
    /// A setting to bring into view when its page is drawn (chosen in the palette).
    sought: RefCell<Option<String>>,
    /// The five rings under her: the context and the machine's load.
    rings: Rc<crate::rings::Rings>,
    /// The brain's name and colour, for the top bar (the model's name is put beside it).
    brain: RefCell<(String, overlay::Colour)>,
    sizer: gtk::Button,
    /// The monitor's size, as the avatar last told it: where the full size goes depends on it.
    status: RefCell<panel::Status>,
    context: Cell<Option<(u64, u64)>>,
    connection: RefCell<Option<gio::SocketConnection>>,
    /// The id of the confirmation the core is waiting for, if any.
    pending: RefCell<Option<String>>,
    retrying: Cell<bool>,
    /// A message to send as soon as the core says hello (`--say`).
    say_first: RefCell<Option<String>>,
    /// Text to put into the entry, unsent, once the core says hello (`--type`; for trying things out).
    type_first: RefCell<Option<String>>,
}

/// How long the line that tells of a saved change stays, with its Undo.
const SAVED_LINE_S: u64 = 6;

/// About how many characters fit on a line of a box this wide.
fn chars_for(width: i32) -> i32 {
    ((width - 44) as f32 / 7.4) as i32
}

/// How long a readout's bar is, in pixels (the studio's width less its padding).

/// How much of a model's thinking the direct chat shows above its answer, in characters.
/// The most a live card keeps of one kind of text (the core stops sooner).
const DIRECT_LIVE_BYTES: usize = 200_000;
/// As much of her answer is shown while it is written (the whole one replaces it).
const SAID_LIVE_BYTES: usize = 48_000;

/// How wide the name of a detail is on a question's card, when its value sits beside it.
const DETAIL_NAME_WIDTH: i32 = 96;

/// The accent colour as a style: every other style names it, so one line recolours the window.
fn accent_style(colour: (f32, f32, f32)) -> String {
    format!("@define-color abel_accent {};", overlay::hex(colour))
}

/// How long the window's colour takes to become another brain's, and in how many steps.
const ACCENT_FADE: std::time::Duration = std::time::Duration::from_millis(400);
const ACCENT_STEPS: u32 = 12;

/// Whether things may move: the desktop's own setting for animations.
fn may_move() -> bool {
    gtk::Settings::default().is_none_or(|settings| settings.is_gtk_enable_animations())
}

/// What the empty entry line says.
const ENTRY_HINT: &str = "Ask ABEL";

/// Her body's own commands: carried out by the avatar, never sent to the core.
fn body_command(text: &str) -> Option<Body> {
    match text {
        "/hide" => Some(Body::Hide),
        "/corner" => Some(Body::Corner),
        "/motion" => Some(Body::Motion),
        _ => None,
    }
}

/// What the button says: in the box Escape does the same, in the window it does nothing.
fn no_words(home: Home) -> &'static str {
    if home == Home::Box { "No (Esc)" } else { "No" }
}

/// What the direct chat shows of an answer that is still being written.
struct DirectLive {
    card: gtk::Box,
    head: gtk::Label,
    thought: gtk::Label,
    answer: gtk::Label,
    thinking: String,
    saying: String,
}

/// Keep a list at its newest entry while the user is there: whenever it grows, and not while they
/// read further up. (A new entry is placed in a later pass, so the scrolling waits for the event loop.)
fn follow_end(scroller: &gtk::ScrolledWindow) -> Rc<Cell<bool>> {
    let follow = Rc::new(Cell::new(true));
    let queued = Rc::new(Cell::new(false));
    let adjustment = scroller.vadjustment();
    adjustment.connect_changed({
        let follow = follow.clone();
        move |adjustment| {
            if !follow.get() || queued.replace(true) {
                return;
            }
            let (adjustment, follow, queued) = (adjustment.clone(), follow.clone(), queued.clone());
            glib::idle_add_local_once(move || {
                queued.set(false);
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
    follow
}

impl Chat {
    pub fn new(app: &gtk::Application, say_first: Option<String>, type_first: Option<String>, size: (i32, i32)) -> Rc<Chat> {
        let size = state::chat_size(size.0, size.1);
        let accent_css = gtk::CssProvider::new();
        accent_css.load_from_string(&accent_style(overlay::Colour::default().rgb()));
        let zoom_css = gtk::CssProvider::new();
        let css = gtk::CssProvider::new();
        css.load_from_string(&format!("{CSS}{}{}{}{}{}", crate::rings::CSS, crate::page_view::CSS, crate::teach::CSS, crate::lesson::CSS, crate::map_view::CSS));
        if let Some(display) = gdk::Display::default() {
            for provider in [&accent_css, &css, &zoom_css] {
                gtk::style_context_add_provider_for_display(&display, provider, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
            }
        }

        let window = gtk::Window::builder().application(app).decorated(false).resizable(false).build();
        window.add_css_class("abel-chat");
        window.init_layer_shell();
        window.set_namespace(Some("abel-chat"));
        window.set_layer(Layer::Overlay);
        // On demand: the box gets the keyboard when it is clicked or opened, and gives it back when
        // another window is clicked. It never grabs the keyboard for itself.
        window.set_keyboard_mode(KeyboardMode::OnDemand);
        window.set_exclusive_zone(-1);

        let grip = |tip: &str| {
            let grip = gtk::Label::new(Some("◢"));
            grip.add_css_class("abel-grip");
            grip.set_tooltip_text(Some(tip));
            grip.set_cursor_from_name(Some("nwse-resize"));
            grip.set_visible(false);
            grip
        };
        let grips = [grip("Drag to resize"), grip("Drag to resize"), grip("Drag to resize"), grip("Drag to resize")];
        grips[0].set_text("◤");
        grips[1].set_text("◥");
        grips[1].set_cursor_from_name(Some("nesw-resize"));
        grips[3].set_text("◣"); // bottom-left: for the box under her in the right corner
        grips[3].set_cursor_from_name(Some("nesw-resize"));

        let tag = gtk::Label::new(Some("Ready"));
        tag.add_css_class("abel-tag");
        let name = gtk::Label::new(Some("ABEL"));
        name.add_css_class("abel-name");
        let chip = gtk::Label::new(None);
        chip.set_ellipsize(gtk::pango::EllipsizeMode::End); // a long brain and model name never widens the small box
        chip.add_css_class("abel-brain");
        chip.set_visible(false);
        let chip_below = gtk::Label::new(None);
        chip_below.set_ellipsize(gtk::pango::EllipsizeMode::End);
        chip_below.set_max_width_chars(28);
        chip_below.add_css_class("abel-brain");
        let meter = gtk::Label::new(None);
        meter.add_css_class("abel-meter");
        // Her name on the left, what she runs on at the right.
        let header = gtk::CenterBox::new();
        header.add_css_class("abel-top");
        let (left, right) = (gtk::Box::new(gtk::Orientation::Horizontal, 6), gtk::Box::new(gtk::Orientation::Horizontal, 8));
        left.append(&grips[0]);
        left.append(&name);
        right.append(&tag);
        right.append(&meter);
        right.append(&chip);
        // Two small arrows drawn by us: the window, which is larger.
        let sizer = gtk::Button::new();
        let arrows = gtk::DrawingArea::new();
        arrows.set_content_width(15);
        arrows.set_content_height(15);
        arrows.set_draw_func(|area, cr, width, height| {
            let colour = area.color();
            cr.set_source_rgba(f64::from(colour.red()), f64::from(colour.green()), f64::from(colour.blue()), f64::from(colour.alpha()));
            cr.set_line_width(1.6);
            cr.set_line_cap(gtk::cairo::LineCap::Round);
            cr.set_line_join(gtk::cairo::LineJoin::Round);
            let (w, h, head) = (f64::from(width), f64::from(height), 4.5);
            // One arrow in the top right corner, one in the bottom left: (tip, away from the tip).
            for (corner, centre) in [((w - 2.0, 2.0), (w / 2.0 + 1.2, h / 2.0 - 1.2)), ((2.0, h - 2.0), (w / 2.0 - 1.2, h / 2.0 + 1.2))] {
                let (tip, tail) = (corner, centre);
                cr.move_to(tail.0, tail.1);
                cr.line_to(tip.0, tip.1);
                let (dx, dy) = ((tail.0 - tip.0).signum(), (tail.1 - tip.1).signum());
                cr.move_to(tip.0 + dx * head, tip.1);
                cr.line_to(tip.0, tip.1);
                cr.line_to(tip.0, tip.1 + dy * head);
                let _ = cr.stroke();
            }
        });
        arrows.set_halign(gtk::Align::Center);
        arrows.set_valign(gtk::Align::Center); // never stretched: a taller top bar would pull the arrows apart
        sizer.set_child(Some(&arrows));
        sizer.set_valign(gtk::Align::Center);
        sizer.add_css_class("abel-sizer");
        sizer.set_focus_on_click(false);
        sizer.set_tooltip_text(Some("Open the app window (Ctrl+M)"));
        right.append(&sizer);
        right.append(&grips[1]);
        header.set_start_widget(Some(&left));
        header.set_end_widget(Some(&right));
        let detail = gtk::Label::new(None);
        detail.set_xalign(0.0);
        detail.set_wrap(true);
        detail.add_css_class("abel-detail");
        detail.set_visible(false);
        let code = gtk::Label::new(None);
        code.set_xalign(0.0);
        code.set_wrap(true);
        code.add_css_class("abel-elsewhere");
        code.set_visible(false);

        let log = gtk::Box::new(gtk::Orientation::Vertical, 10);
        log.add_css_class("abel-log");
        let scroller = gtk::ScrolledWindow::new();
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_propagate_natural_height(true);
        scroller.set_child(Some(&log));
        scroller.set_visible(false); // an empty list would still take room: it appears with the first entry
        let question = gtk::Box::new(gtk::Orientation::Vertical, 6);
        let suggest = gtk::Box::new(gtk::Orientation::Vertical, 1);
        suggest.add_css_class("abel-suggest");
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
        entry.set_width_chars(8); // it takes what there is, and asks for little
        entry.set_max_width_chars(8);
        // The entry line: one rounded bar that holds the attach button, the line itself, a reminder
        // of the commands while it is empty, and the button that sends.
        let footer = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        let plus = gtk::Button::new();
        plus.set_child(Some(&crate::icons::icon("plus", 16)));
        plus.add_css_class("abel-plus");
        plus.set_focus_on_click(false);
        plus.set_valign(gtk::Align::Center);
        plus.set_tooltip_text(Some("Show her an image (or paste one with Ctrl+V)"));
        let slash = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        slash.set_valign(gtk::Align::Center);
        slash.set_can_target(false);
        let key = gtk::Label::new(Some("/"));
        key.add_css_class("abel-key");
        let what = gtk::Label::new(Some("for commands"));
        what.add_css_class("abel-key-what");
        slash.append(&key);
        slash.append(&what);
        let send = gtk::Button::new();
        send.set_child(Some(&crate::icons::icon("send", 18)));
        send.add_css_class("abel-send");
        send.set_focus_on_click(false);
        send.set_valign(gtk::Align::Center);
        send.set_tooltip_text(Some("Send (Enter)"));
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        line.add_css_class("abel-line");
        line.set_hexpand(true);
        line.append(&plus);
        line.append(&entry);
        line.append(&slash);
        line.append(&send);
        footer.append(&grips[3]);
        footer.append(&line);
        footer.append(&grips[2]);

        let talk = gtk::Box::new(gtk::Orientation::Vertical, 7);
        talk.add_css_class("abel-panel");
        talk.add_css_class("abel-talk");
        let sheet = gtk::Box::new(gtk::Orientation::Vertical, 7);
        sheet.add_css_class("abel-panel");
        sheet.add_css_class("abel-paper");
        sheet.set_hexpand(true);
        let tabs = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        tabs.add_css_class("abel-tabs");
        tabs.set_spacing(2);
        for tab in Tab::ALL {
            let button = crate::desk_list::dressed(tab.icon(), tab.title(), tab.title());
            button.set_valign(gtk::Align::Center);
            button.set_visible(pages::Section::Chat.tabs().contains(&tab) && tab != Tab::Workspace);
            if tab == Tab::Chat {
                button.add_css_class("on");
            }
            tabs.append(&button);
        }
        // At the top of the window's list: she herself, and under her what she is doing, in words.
        let stage = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let state = gtk::Label::new(Some(Mood::Idle.words()));
        state.set_wrap(true);
        state.set_justify(gtk::Justification::Center);
        state.set_max_width_chars(28);
        state.add_css_class("abel-state");
        let crown = gtk::Box::new(gtk::Orientation::Vertical, 2);
        crown.add_css_class("abel-crown");
        stage.set_halign(gtk::Align::Center);
        crown.append(&stage);
        crown.append(&state);
        crown.append(&chip_below);
        let fold_to: Rc<RefCell<std::rc::Weak<Chat>>> = Rc::new(RefCell::new(std::rc::Weak::new()));
        let told = fold_to.clone();
        let rings = crate::rings::Rings::new(move |folded| {
            if let Some(chat) = told.borrow().upgrade() {
                chat.tell_body(Body::Vitals(folded));
            }
        });
        crown.append(&rings.root);
        let filter = gtk::Entry::new();
        filter.add_css_class("abel-filter");
        filter.set_icon_from_icon_name(gtk::EntryIconPosition::Primary, Some("system-search-symbolic"));
        filter.set_visible(false);
        filter.set_margin_top(22);
        let page = gtk::ScrolledWindow::new();
        page.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        page.set_vexpand(true);
        page.set_visible(false);
        talk.append(&detail);
        talk.append(&code);
        let earlier = gtk::Label::new(Some("▴ earlier messages are in the app window · Ctrl+M"));
        earlier.add_css_class("abel-readout");
        earlier.set_xalign(0.0);
        earlier.set_visible(false);
        talk.append(&earlier);
        talk.append(&scroller);
        sheet.append(&filter);
        sheet.append(&page);
        let teach_place = gtk::Box::new(gtk::Orientation::Vertical, 0);
        teach_place.set_vexpand(true);
        teach_place.set_visible(false);
        // Teach's width, told by a line of no height laid over it (a plain box says nothing when it is resized).
        let teach_ruler = gtk::DrawingArea::new();
        teach_ruler.set_can_target(false);
        teach_ruler.set_valign(gtk::Align::Start);
        let teach_frame = gtk::Overlay::new();
        teach_frame.set_child(Some(&teach_place));
        teach_frame.add_overlay(&teach_ruler);
        teach_place.bind_property("visible", &teach_frame, "visible").sync_create().build();
        sheet.append(&teach_frame);
        let map_place = gtk::Box::new(gtk::Orientation::Vertical, 0);
        map_place.set_vexpand(true);
        map_place.set_visible(false);
        sheet.append(&map_place);
        let direct_log = gtk::Box::new(gtk::Orientation::Vertical, 10);
        direct_log.add_css_class("abel-log");
        let direct_scroller = gtk::ScrolledWindow::new();
        direct_scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        direct_scroller.set_vexpand(true);
        direct_scroller.set_child(Some(&direct_log));
        direct_scroller.set_visible(false);
        let direct_follow = follow_end(&direct_scroller);
        let direct_line = gtk::Entry::new();
        direct_line.set_placeholder_text(Some("Ask the local model itself: no persona, no tools"));
        direct_line.set_max_length(8000);
        direct_line.set_visible(false);
        sheet.append(&direct_scroller);
        sheet.append(&direct_line);
        talk.append(&question);
        // The images that wait to go with the next message: a line of names, and a way to drop them.
        let waiting = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        waiting.add_css_class("abel-waiting");
        waiting.set_visible(false);
        talk.append(&waiting);
        let quick = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        quick.add_css_class("abel-quick");
        quick.set_visible(false);
        talk.append(&quick);
        talk.append(&suggest);
        talk.append(&footer);
        // The drawer on the right: only there while a page's own settings stand in it.
        let studio = gtk::Box::new(gtk::Orientation::Vertical, 0);
        studio.add_css_class("abel-studio");
        studio.set_size_request(panel::SIDE_WIDTH, -1);
        let side = gtk::ScrolledWindow::new();
        side.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        side.set_vexpand(true);
        side.set_visible(false);
        studio.append(&side);
        studio.set_visible(false);
        let paper = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        let index = gtk::ScrolledWindow::new();
        index.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        index.set_hexpand(false); // its rows fill it, it does not fill the window
        index.set_size_request(page_view::INDEX - 24, -1); // its padding is added to this
        index.add_css_class("abel-index");
        index.set_visible(false);
        paper.append(&index);
        paper.append(&sheet);
        paper.append(&studio);
        let (box_seat, window_seat) = (gtk::Box::new(gtk::Orientation::Vertical, 0), gtk::Box::new(gtk::Orientation::Vertical, 0));
        box_seat.append(&talk);
        let outer = gtk::Box::new(gtk::Orientation::Vertical, 0);
        outer.add_css_class("abel-outer");
        outer.set_overflow(gtk::Overflow::Hidden); // the round corners cut what is inside
        outer.append(&header);
        outer.append(&box_seat);
        // The command palette lies over everything, only while it is open.
        let seek = gtk::Entry::new();
        seek.set_placeholder_text(Some("Go to a page or a setting"));
        let places = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let palette = gtk::Box::new(gtk::Orientation::Vertical, 0);
        palette.add_css_class("abel-palette");
        palette.set_halign(gtk::Align::Center);
        palette.set_valign(gtk::Align::Start);
        palette.set_size_request(crate::palette::width(0), -1); // the window's own width when it opens
        palette.append(&seek);
        palette.append(&places);
        let scrim = gtk::Box::new(gtk::Orientation::Vertical, 0);
        scrim.add_css_class("abel-scrim");
        scrim.append(&palette);
        scrim.set_visible(false);
        window.set_child(Some(&outer));

        let chat = Rc::new(Chat {
            window,
            app: Cell::new(App::default()),
            box_open: Cell::new(false),
            talk,
            home: Cell::new(Home::Box),
            box_seat,
            window_seat,
            talk_shown: Cell::new(false),
            talk_width: Cell::new(app_rules::CHAT),
            asked: RefCell::new(None),
            no: RefCell::new(None),
            paper,
            paper_width: Cell::new(0),
            tag,
            detail,
            code,
            waiting,
            quick,
            teach_place,
            map_place,
            map: RefCell::new(None),
            teach: RefCell::new(None),
            teach_view: RefCell::new(crate::teach::View::default()),
            dialog: RefCell::new(None),
            quick_ok: Cell::new(false),
            pastes: Cell::new(0),
            plus,
            meter,
            log,
            scroller,
            question,
            suggest,
            suggestions: RefCell::new(Vec::new()),
            picker: RefCell::new(Picker::new()),
            me: RefCell::new(std::rc::Weak::new()),
            notices: RefCell::new(std::collections::HashMap::new()),
            heard: RefCell::new(None),
            bubble_asks: RefCell::new(None),
            outside: Cell::new(false),
            said: RefCell::new(None),
            hide_timer: RefCell::new(None),
            used: Cell::new(false),
            busy: Cell::new(false),
            pointer_on_it: Cell::new(false),
            newest_chars: Cell::new(0),
            earlier,
            tabs,
            direct_log,
            direct_scroller,
            direct_line,
            direct_follow,
            direct_live: RefCell::new(None),
            page_asked: Cell::new(None),
            chip,
            chip_below,
            accent_css,
            zoom_css,
            zoom: Cell::new(100),
            tab: Cell::new(Tab::Chat),
            page,
            filter,
            page_said: RefCell::new(String::new()),
            trail: RefCell::new(None),
            fold: RefCell::new(None),
            live: RefCell::new(None),
            saying: RefCell::new(String::new()),
            folds: RefCell::new(std::collections::VecDeque::new()),
            page_stale: Cell::new(false),
            page_drawn: RefCell::new((String::new(), std::collections::HashMap::new())),
            unsaved: RefCell::new(std::collections::HashMap::new()),
            hub_rest: RefCell::new(String::new()),
            off_chat: RefCell::new(std::collections::VecDeque::new()),
            asks: Cell::new(0),
            from_page: Cell::new(false),
            opened: RefCell::new(std::collections::HashSet::new()),
            card_chosen: RefCell::new(std::collections::HashMap::new()),
            changes: RefCell::new(std::collections::VecDeque::new()),
            saved: RefCell::new(None),
            saved_turn: Cell::new(0),
            page_blocks: RefCell::new(Vec::new()),
            corner_left: Cell::new(false),
            less_motion: Cell::new(false),
            desktop_still: Cell::new(false),
            workspace: Cell::new(0),
            overlay_watches: Cell::new(false),
            metering: Cell::new(false),
            watching_server: Cell::new(false),
            words: RefCell::new(String::new()),
            meter_turn: Cell::new(0),
            watching: Cell::new(false),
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
            quoted: Cell::new(false),
            input_at: Cell::new(None),
            direct_inputs: RefCell::new(Vec::new()),
            direct_at: Cell::new(None),
            body: RefCell::new(None),
            studio,
            index,
            side,
            side_open: Cell::new(false),
            stage,
            crown,
            state,
            slash,
            send,
            accent: Cell::new((overlay::Colour::default().rgb(), overlay::Colour::default().rgb())),
            accent_turn: Cell::new(0),
            scrim,
            before: RefCell::new(None),
            seek,
            places,
            known: RefCell::new(crate::palette::pages()),
            listed: RefCell::new(Vec::new()),
            place_chosen: Cell::new(0),
            places_asked: Cell::new(false),
            sought: RefCell::new(None),
            rings,
            brain: RefCell::new((String::new(), overlay::Colour::default())),
            sizer,
            status: RefCell::new(panel::Status::default()),
            context: Cell::new(None),
            connection: RefCell::new(None),
            pending: RefCell::new(None),
            retrying: Cell::new(false),
            say_first: RefCell::new(say_first),
            type_first: RefCell::new(type_first),
        });
        chat.me.replace(Rc::downgrade(&chat));
        fold_to.replace(Rc::downgrade(&chat));
        let weak = Rc::downgrade(&chat);
        chat.plus.connect_clicked(move |_| {
            if let Some(chat) = weak.upgrade() {
                chat.pick_image();
            }
        });
        let mut button = chat.tabs.first_child();
        for tab in Tab::ALL {
            let Some(widget) = button else { break };
            button = widget.next_sibling();
            let weak = Rc::downgrade(&chat);
            if let Some(widget) = widget.downcast_ref::<gtk::Button>() {
                widget.connect_clicked(move |_| {
                    if let Some(chat) = weak.upgrade() {
                        chat.show_tab(tab);
                    }
                });
            }
        }
        // Ctrl and the wheel over the conversation: its text larger or smaller.
        for scroller in [&chat.scroller, &chat.direct_scroller] {
            let wheel = gtk::EventControllerScroll::new(gtk::EventControllerScrollFlags::VERTICAL | gtk::EventControllerScrollFlags::DISCRETE);
            wheel.set_propagation_phase(gtk::PropagationPhase::Capture);
            let weak = Rc::downgrade(&chat);
            wheel.connect_scroll(move |wheel, _, down| {
                match weak.upgrade() {
                    Some(chat) if wheel.current_event_state().contains(gdk::ModifierType::CONTROL_MASK) => {
                        chat.zoom_by(if down < 0.0 { 1 } else { -1 });
                        glib::Propagation::Stop
                    }
                    _ => glib::Propagation::Proceed,
                }
            });
            scroller.add_controller(wheel);
        }
        let weak = Rc::downgrade(&chat);
        chat.filter.connect_changed(move |_| {
            if let Some(chat) = weak.upgrade() {
                chat.refresh_page();
            }
        });
        chat.apply_size();
        chat.show_grip();
        // The pointer on the panel keeps it open.
        let over = gtk::EventControllerMotion::new();
        let weak = Rc::downgrade(&chat);
        over.connect_enter(move |_, _, _| {
            if let Some(chat) = weak.upgrade() {
                chat.pointer_on_it.set(true);
                chat.used.set(true);
            }
        });
        let weak = Rc::downgrade(&chat);
        over.connect_leave(move |_| {
            if let Some(chat) = weak.upgrade() {
                chat.pointer_on_it.set(false);
                chat.stay();
            }
        });
        chat.window.add_controller(over);
        let weak = Rc::downgrade(&chat);
        chat.sizer.connect_clicked(move |_| {
            if let Some(chat) = weak.upgrade() {
                chat.open_app();
            }
        });

        let weak = Rc::downgrade(&chat);
        chat.send.connect_clicked(move |_| {
            if let Some(chat) = weak.upgrade() {
                chat.entry.emit_activate(); // the same as Enter in the line
            }
        });
        let weak = Rc::downgrade(&chat);
        chat.entry.connect_activate(move |entry| {
            if let Some(chat) = weak.upgrade() {
                let text = entry.text().to_string();
                entry.set_text("");
                chat.typed_with(&text, chat.quoted.take());
            }
        });
        let weak = Rc::downgrade(&chat);
        chat.direct_line.connect_activate(move |line| {
            if let Some(chat) = weak.upgrade() {
                let text = line.text().to_string();
                line.set_text("");
                chat.typed_direct(&text);
            }
        });
        // While a command is typed, offer what it could become: the avatar's own commands at once,
        // the core's when it answers.
        let weak = Rc::downgrade(&chat);
        chat.seek.connect_changed(move |_| {
            if let Some(chat) = weak.upgrade() {
                chat.list_places();
            }
        });
        // The new-course dialog stands on the same veil as the palette, one of them at a time.
        let weak = Rc::downgrade(&chat);
        let dialog = crate::teach::Dialog::new(move |asked| {
            if let Some(chat) = weak.upgrade() {
                crate::teach::soon(move || chat.dialog_asked(asked));
            }
        });
        chat.scrim.append(&dialog.root);
        chat.dialog.replace(Some(dialog));
        // A click beside the palette closes it.
        let aside = gtk::GestureClick::new();
        let weak = Rc::downgrade(&chat);
        aside.connect_released(move |click, _, x, y| {
            let Some(chat) = weak.upgrade() else { return };
            if chat.scrim.pick(x, y, gtk::PickFlags::DEFAULT).is_some_and(|hit| hit == *chat.scrim.upcast_ref::<gtk::Widget>()) {
                click.set_state(gtk::EventSequenceState::Claimed);
                if !chat.dialog_open() {
                    chat.close_palette(); // a form with something typed in it is not closed by a stray click
                }
            }
        });
        chat.scrim.add_controller(aside);
        let weak = Rc::downgrade(&chat);
        chat.entry.connect_changed(move |entry| {
            let Some(chat) = weak.upgrade() else { return };
            chat.slash.set_visible(entry.text().is_empty());
            chat.tell_body(Body::Typing); // only that a key was pressed, never which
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
        keys.connect_key_pressed(move |_, key, _, modifiers| {
            let Some(chat) = weak.upgrade() else { return glib::Propagation::Proceed };
            chat.used.set(true);
            chat.stay();
            let focused = gtk::prelude::GtkWindowExt::focus(&chat.window).unwrap_or_else(|| chat.box_seat.clone().upcast()); // everything in the box is the conversation's
            chat.key(key, modifiers, Some(focused))
        });
        chat.window.add_controller(keys);
        for (index, grip) in chat.grips.iter().enumerate() {
            chat.connect_grip(grip, index);
        }

        let weak = Rc::downgrade(&chat);
        teach_ruler.connect_resize(move |_, width, _| {
            let weak = weak.clone();
            // After the layout pass: the page is rebuilt then, never in the middle of it.
            glib::idle_add_local_once(move || {
                if let Some(chat) = weak.upgrade() {
                    let changed = chat.teach_view.borrow_mut().fit(width);
                    if changed {
                        chat.draw_teach();
                    }
                }
            });
        });
        chat.set_tag(Tag::NoSignal, "looking for ABEL's core…");
        chat.connect();
        chat
    }

    /// A key pressed in the window that has `focused`. Nothing is taken of what is typed outside the
    /// conversation and the pages, except the few keys that go to a page.
    pub fn key(self: &Rc<Self>, key: gdk::Key, modifiers: gdk::ModifierType, focused: Option<gtk::Widget>) -> glib::Propagation {
        let ctrl = modifiers.contains(gdk::ModifierType::CONTROL_MASK);
        if self.dialog_open() {
            // The dialog's fields have the keys; Esc puts it away.
            if key == gdk::Key::Escape {
                self.close_dialog();
                return glib::Propagation::Stop;
            }
            return glib::Propagation::Proceed;
        }
        if ctrl && matches!(key, gdk::Key::k | gdk::Key::K) {
            self.toggle_palette();
            return glib::Propagation::Stop;
        }
        if self.scrim.is_visible() {
            // The palette has the keyboard: arrows choose, Enter goes, Esc closes it (not the window).
            match key {
                gdk::Key::Escape => self.close_palette(),
                gdk::Key::Down | gdk::Key::Up => self.choose_place(crate::palette::moved(self.place_chosen.get(), key == gdk::Key::Down, self.listed.borrow().len())),
                gdk::Key::Return | gdk::Key::KP_Enter => self.go_place(self.place_chosen.get()),
                gdk::Key::Tab | gdk::Key::ISO_Left_Tab => {}
                _ => return if ctrl { glib::Propagation::Stop } else { glib::Propagation::Proceed },
            }
            return glib::Propagation::Stop;
        }
        if ctrl {
            // The pages: Ctrl+1 ... Ctrl+6, and Ctrl+Tab to the next one (with Shift, back).
            let tab = match key {
                _ if !self.app.get().focused => None,
                gdk::Key::Tab | gdk::Key::ISO_Left_Tab => {
                    let listed = |tab: Tab| tab != Tab::Workspace || self.workspace.get() > 0; // as the tabs over the page say
                    Some(self.tab.get().next(key == gdk::Key::ISO_Left_Tab, listed))
                }
                _ => key.to_unicode().and_then(|c| c.to_digit(10)).and_then(pages::Section::from_key).map(|section| section.tabs()[0]),
            };
            if let Some(tab) = tab {
                self.show_tab(tab);
                return glib::Propagation::Stop;
            }
        }
        // Everything from here on is the conversation's: in a field of a page, the list or anywhere
        // else in the window the keys do what they do there, and never anything here.
        if matches!(key, gdk::Key::Up | gdk::Key::Down) && focused.as_ref().is_some_and(|focused| focused.is_ancestor(&self.direct_line)) {
            self.recall_direct(key == gdk::Key::Up); // the direct chat's line has its own past
            return glib::Propagation::Stop;
        }
        if !focused.is_some_and(|focused| focused.is_ancestor(&self.talk) || focused.is_ancestor(&self.window)) {
            return glib::Propagation::Proceed;
        }
        if self.picker.borrow().is_open() {
            let pressed = match key {
                gdk::Key::Up => picker::Key::Up,
                gdk::Key::Down => picker::Key::Down,
                gdk::Key::Return | gdk::Key::KP_Enter => picker::Key::Enter,
                gdk::Key::Left | gdk::Key::BackSpace => picker::Key::Back,
                gdk::Key::Escape => picker::Key::Close, // closes the choices, not the chat box
                gdk::Key::Tab | gdk::Key::ISO_Left_Tab => return glib::Propagation::Stop,
                _ => return glib::Propagation::Proceed, // a letter goes to the entry line, which closes the choices
            };
            let action = self.picker.borrow_mut().key(pressed);
            self.picker_action(action);
            return glib::Propagation::Stop;
        }
        if self.key_for.borrow().is_some() {
            return match key {
                gdk::Key::Escape => {
                    self.end_key_entry();
                    self.note("No key was stored.");
                    glib::Propagation::Stop
                }
                gdk::Key::Up | gdk::Key::Down | gdk::Key::Tab | gdk::Key::ISO_Left_Tab => glib::Propagation::Stop, // no history, no suggestions
                _ => glib::Propagation::Proceed,
            };
        }
        if ctrl {
            // The conversation's text: Ctrl and + or - (0 puts it back).
            let steps = match key {
                gdk::Key::plus | gdk::Key::equal | gdk::Key::KP_Add => Some(1),
                gdk::Key::minus | gdk::Key::KP_Subtract => Some(-1),
                gdk::Key::_0 | gdk::Key::KP_0 => Some(0),
                _ => None,
            };
            if let Some(steps) = steps {
                if steps == 0 { self.zoom_to(100) } else { self.zoom_by(steps) }
                return glib::Propagation::Stop;
            }
        }
        if ctrl && matches!(key, gdk::Key::v | gdk::Key::V) && self.key_for.borrow().is_none() && self.paste_image() {
            return glib::Propagation::Stop; // a picture: taken for the next message (text pastes as always)
        }
        if ctrl && self.home.get() == Home::Box && matches!(key, gdk::Key::m | gdk::Key::M) {
            self.open_app();
            return glib::Propagation::Stop;
        }
        let offered = self.suggestions.borrow().len();
        match key {
            gdk::Key::Escape if self.home.get() == Home::Box => self.close(), // in the window Escape closes nothing
            gdk::Key::Tab | gdk::Key::ISO_Left_Tab if offered > 0 => self.take_suggestion(self.chosen.get()),
            gdk::Key::Down if offered > 0 => self.choose((self.chosen.get() + 1) % offered),
            gdk::Key::Up if offered > 0 => self.choose((self.chosen.get() + offered - 1) % offered),
            gdk::Key::Up => self.recall(true),
            gdk::Key::Down => self.recall(false),
            _ => return glib::Propagation::Proceed,
        }
        glib::Propagation::Stop
    }

    /// The words beside her, and their colour.
    pub fn say_mood(&self, mood: Mood) {
        self.state.set_text(mood.words());
        for (class, on) in [("busy", matches!(mood, Mood::Thinking | Mood::Listening | Mood::Talking)), ("trouble", matches!(mood, Mood::Trouble | Mood::NoSignal)), ("asking", mood == Mood::Asking)] {
            if on { self.state.add_css_class(class) } else { self.state.remove_css_class(class) }
        }
    }

    /// Who to tell about things that concern the avatar itself (`/hide`, a new size, ...).
    pub fn on_body(&self, handler: impl Fn(Body) + 'static) {
        self.body.replace(Some(Box::new(handler)));
    }

    fn tell_body(&self, what: Body) {
        if let Body::Mood(mood) = what {
            self.say_mood(mood);
        }
        if let Some(handler) = self.body.borrow().as_ref() {
            handler(what);
        }
    }

    // --- showing, placing and sizing -----------------------------------------------------------

    pub fn window(&self) -> &gtk::Window {
        &self.window
    }

    pub fn is_open(&self) -> bool {
        self.window.is_visible()
    }

    /// Where her picture is put, and the place around it: at the top of the window's list.
    pub fn stage(&self) -> &gtk::Box {
        &self.stage
    }

    pub fn crown(&self) -> &gtk::Box {
        &self.crown
    }

    /// The window's place for the conversation, its pages, and the veil for the palette and the new course.
    pub fn window_seat(&self) -> &gtk::Box {
        &self.window_seat
    }

    /// The pages of the section that is up: they stand in the window's bar.
    pub fn tabs(&self) -> &gtk::Box {
        &self.tabs
    }

    /// How many windows agents have open on their screen: the Workspace tab says so, and is listed only while there are some.
    pub fn set_workspace(&self, count: usize) {
        if self.workspace.replace(count) == count {
            return;
        }
        let at = Tab::ALL.iter().position(|one| *one == Tab::Workspace).unwrap_or(0);
        let button = std::iter::successors(self.tabs.first_child(), |one| one.next_sibling()).nth(at);
        if let Some(label) = button.as_ref().and_then(|one| one.first_child()).and_then(|face| face.last_child()).and_then(|one| one.downcast::<gtk::Label>().ok()) {
            label.set_text(&if count > 0 { format!("Workspace {count}") } else { "Workspace".to_string() });
        }
        if let Some(button) = button {
            button.set_visible(count > 0 && pages::Section::of(self.tab.get()) == pages::Section::Chat);
        }
    }

    /// Is there anything in the conversation?
    pub fn has_talk(&self) -> bool {
        self.log.first_child().is_some()
    }

    /// A new conversation, as `/reset` starts one.
    pub fn start_anew(&self) {
        self.typed("/reset");
    }

    /// Something to ask her about, put in the line for the owner to finish and to send.
    pub fn ask_about(&self, text: &str) {
        let before = self.entry.text();
        let start = if before.trim().is_empty() { "What does this mean?" } else { before.trim_end() };
        self.entry.set_text(&format!("{start} {}", text.trim()));
        self.quoted.set(true); // a program wrote it: the core asks before any change
        self.tell_body(Body::Talk(true));
        self.entry.set_position(-1);
    }

    pub fn paper(&self) -> &gtk::Box {
        &self.paper
    }

    pub fn scrim(&self) -> &gtk::Box {
        &self.scrim
    }

    pub fn tab(&self) -> Tab {
        self.tab.get()
    }

    /// The app window was opened or closed, or got or lost the focus. Nothing here answers an open
    /// question: it goes where the conversation goes.
    pub fn set_app(self: &Rc<Self>, now: App) {
        let was = self.app.replace(now);
        if now.focused && !was.focused && self.box_open.get() {
            self.put_away(); // the conversation is back in the window
        }
        if was.open && !now.open {
            self.leave_pages();
        }
        self.rehome();
        self.sync_watch();
        self.sync_meter();
        let left = was.focused && !now.focused && self.outside.get();
        if ((was.open && !now.open) || left) && !self.is_open() {
            self.present_question();
        }
    }

    /// The window shows the conversation, this wide, or has it folded away.
    pub fn set_talk(&self, shown: bool, width: i32) {
        self.talk_shown.set(shown);
        if self.talk_width.replace(width) != width && self.home.get() == Home::Window {
            self.apply_size();
        }
    }

    /// The pages have this width: the one that is up is drawn for it.
    pub fn set_paper_width(&self, width: i32) {
        if self.paper_width.replace(width) == width {
            return;
        }
        self.lay_out_column();
        if !matches!(self.tab.get(), Tab::Chat | Tab::Courses) && self.page.child().is_some() {
            self.page_stale.set(true);
            let blocks = self.page_blocks.borrow().clone();
            self.draw_page(self.tab.get().name(), &blocks);
        }
    }

    /// The line to type in, or away from it.
    pub fn focus_line(&self) {
        self.entry.grab_focus_without_selecting();
    }

    pub fn in_talk(&self, widget: &gtk::Widget) -> bool {
        widget.is_ancestor(&self.talk)
    }

    pub fn home(&self) -> Home {
        self.home.get()
    }

    pub fn toggle_palette(&self) {
        if self.scrim.is_visible() && !self.dialog_open() { self.close_palette() } else { self.open_palette() }
    }

    /// Does the user see the conversation where they are?
    fn seen(&self) -> bool {
        self.is_open() || (self.app.get().focused && self.talk_shown.get())
    }

    /// Put the conversation where it belongs now. What is typed in its line stays, and so does its place.
    fn rehome(&self) {
        let home = app_rules::home(self.box_open.get(), self.app.get());
        if self.home.replace(home) == home {
            return;
        }
        let (from, to) = match home {
            Home::Window => (&self.box_seat, &self.window_seat),
            Home::Box => (&self.window_seat, &self.box_seat),
        };
        from.remove(&self.talk);
        to.append(&self.talk);
        if let Some(no) = self.no.borrow().as_ref() {
            no.set_label(no_words(home));
        }
        self.show_grip();
        self.show_entries();
        self.apply_size();
        self.scroll_down();
    }

    /// The conversation from the box into the window, which asked for it.
    pub fn bring_here(&self) {
        self.put_away();
        self.entry.grab_focus_without_selecting();
    }

    /// The window, from the box: the conversation goes with it.
    fn open_app(&self) {
        // Open already, it may stand on another workspace: then it has to be gone to.
        self.tell_body(Body::App(Some(if self.app.get().open { app_rules::Key::Focus } else { app_rules::Key::Open })));
        if self.app.get().open && self.box_open.get() {
            self.put_away();
            self.tell_body(Body::Talk(true)); // its line was typed in: so it is there
        }
    }

    /// The window is closed: what is half typed on a page is kept or sent, as when another page is chosen.
    fn leave_pages(&self) {
        self.settle_page();
        self.drop_palette();
        self.show_tab(Tab::Chat);
        self.show_side(None);
        self.side_open.set(false);
    }

    /// Is a question waiting for the user's yes or no?
    pub fn asking(&self) -> bool {
        self.pending.borrow().is_some()
    }

    /// Whether she moves less: asked for, or the desktop's animations are off.
    pub fn less_motion(&self) -> bool {
        self.less_motion.get() || self.desktop_still.get()
    }

    pub fn set_less_motion(&self, less: bool, desktop_still: bool) {
        self.less_motion.set(less);
        self.desktop_still.set(desktop_still);
        self.refresh_page();
    }

    /// Which corner she is in, for the behaviour page.
    pub fn set_corner(&self, left: bool) {
        self.corner_left.set(left);
        self.refresh_page();
    }

    /// Her overlay is on the screen (or gone): the readouts are wanted for it too.
    pub fn watch_for_overlay(&self, on: bool) {
        self.overlay_watches.set(on);
        self.sync_watch();
    }

    /// Ask the core for the readouts while anything shows them, and stop when nothing does.
    fn sync_watch(&self) {
        let wanted = self.overlay_watches.get() || self.app.get().open;
        if self.watching.replace(wanted) != wanted {
            self.send(&ToCore::Watch { on: wanted });
        }
    }

    fn show_words(&self, text: String) {
        self.words.replace(text);
        self.tell_body(Body::Words);
    }

    /// The user's words for the listening pill, as they are now.
    pub fn words(&self) -> String {
        self.words.borrow().clone()
    }

    /// Ask the core for the microphone's levels while the Voice page shows its meter, and stop when
    /// it does not: the microphone is open for the meter only as long as someone looks at it.
    fn sync_meter(&self) {
        let wanted = self.app.get().open && self.tab.get() == Tab::Voice && crate::meter::built();
        if self.metering.replace(wanted) == wanted {
            return;
        }
        self.send(&ToCore::Meter { on: wanted });
        let turn = self.meter_turn.get().wrapping_add(1);
        self.meter_turn.set(turn);
        if wanted {
            // The voice service closes the microphone by itself after a few minutes, in case nobody
            // tells it to: while the page stays up, it is asked again before that.
            let weak = self.me.borrow().clone();
            glib::timeout_add_local(METER_AGAIN, move || match weak.upgrade() {
                Some(chat) if chat.metering.get() && chat.meter_turn.get() == turn => {
                    chat.send(&ToCore::Meter { on: true });
                    glib::ControlFlow::Continue
                }
                _ => glib::ControlFlow::Break,
            });
        }
    }

    /// Show this tab: the conversation, or one of the pages (which is asked for now).
    pub fn show_tab(&self, tab: Tab) {
        self.end_key_entry();
        let tab = if self.app.get().open { tab } else { Tab::Chat };
        if self.tab.get() != tab {
            self.settle_page(); // nothing half typed is lost with the page that goes
        }
        let changed = self.tab.replace(tab) != tab;
        // The pages of a section stand over it when it has several. (The sections are in the window's list.)
        let section = pages::Section::of(tab);
        let mut button = self.tabs.first_child();
        for one in Tab::ALL {
            let Some(widget) = button else { break };
            widget.set_visible(section.tabs().contains(&one) && (one != Tab::Workspace || self.workspace.get() > 0));
            if one == tab { widget.add_css_class("on") } else { widget.remove_css_class("on") }
            button = widget.next_sibling();
        }
        let on_page = tab != Tab::Chat;
        // The direct chat: its page (model, sampling) is as high as it needs, its conversation has the rest.
        let direct = tab == Tab::Direct;
        self.direct_scroller.set_visible(direct);
        self.direct_line.set_visible(direct);
        self.page.set_vexpand(!direct);
        self.page.set_propagate_natural_height(direct);
        self.page.set_max_content_height(if direct { 300 } else { -1 });
        // The teaching workspace has the whole middle, in place of a page.
        let teaching = tab == Tab::Courses;
        self.page.set_visible(on_page && !teaching);
        self.teach_place.set_visible(teaching && !self.map_on());
        self.map_place.set_visible(teaching && self.map_on());
        self.filter.set_visible(tab.filtered());
        if changed {
            self.tell_body(Body::Tab);
        }
        if !on_page {
            self.page.set_child(gtk::Widget::NONE); // a page left is dropped
            self.show_index(None);
            self.sync_meter();
            return;
        }
        if changed {
            crate::meter::forget();
            self.sync_meter();
            self.show_side(None); // a page's drawer goes with the page, and so does its list
            self.show_index(None);
            self.side_open.set(false);
            self.page_said.replace(String::new());
            self.saved.take(); // the saved line and its Undo belong to the page they were made on
            self.page.set_child(gtk::Widget::NONE);
            if teaching {
                self.draw_teach(); // what is known of it at once; the answer redraws it
            }
            if self.filter.text() != "" {
                return self.filter.set_text(""); // its change asks for the page
            }
            self.filter.set_placeholder_text(Some("Filter"));
        }
        self.refresh_page();
    }

    /// Ask for the shown page again (after something on it was done, or its filter changed).
    /// The server page shows figures that move: while it is the page on screen it is asked for again
    /// every few seconds. The timer ends itself when another page is shown or the window is closed.
    fn watch_server(&self) {
        if self.tab.get() != Tab::Server || self.watching_server.replace(true) {
            return;
        }
        let weak = self.me.borrow().clone();
        glib::timeout_add_local(SERVER_AGAIN, move || match weak.upgrade() {
            Some(chat) if chat.tab.get() == Tab::Server && chat.app.get().open => {
                // Not asked again while the last asking is unanswered (the core is busy with a request):
                // askings would pile up and all be answered at once afterwards. After a long while it
                // is asked anyway, in case that answer never comes.
                let waiting = chat.page_asked.get().is_some_and(|since| since.elapsed() < SERVER_WAITS);
                if !waiting {
                    chat.page_asked.set(Some(std::time::Instant::now()));
                    chat.refresh_page();
                }
                glib::ControlFlow::Continue
            }
            Some(chat) => {
                chat.watching_server.set(false);
                glib::ControlFlow::Break
            }
            None => glib::ControlFlow::Break,
        });
    }

    fn refresh_page(&self) {
        let tab = self.tab.get();
        if tab == Tab::Courses {
            if self.app.get().open {
                self.send(&ToCore::TeachGet);
            }
            return;
        }
        if !matches!(tab, Tab::Chat | Tab::Files | Tab::Plan | Tab::Workspace) && self.app.get().open {
            self.send(&ToCore::PageGet { page: tab.name().to_string(), filter: self.filter.text().trim().chars().take(100).collect() });
        }
    }

    /// A page arrived: drawn when it is the one shown, dropped otherwise.
    fn draw_page(&self, page: &str, blocks: &[protocol::Block]) {
        if !pages::accepts(self.tab.get(), self.app.get().open, page) {
            return;
        }
        let own = if self.tab.get() == Tab::Behaviour { pages::own_behaviour(self.corner_left.get(), self.less_motion.get(), self.desktop_still.get()) } else { Vec::new() };
        let weak = self.me.borrow().clone();
        let tell: page_view::Tell = Rc::new(move |act| {
            if let Some(chat) = weak.upgrade() {
                chat.act(act);
            }
        });
        self.watch_server();
        let at = self.page.vadjustment().value(); // the place the user had scrolled to is kept
        let chosen = pages::chosen_card(self.card_chosen.borrow().get(page).map(String::as_str), blocks);
        let apart = self.show_index(page_view::index(blocks, &chosen, &tell));
        let column = pages::one_column(self.tab.get()) || self.panel_width() < panel::TILES;
        let chars = if column { chars_for((page_view::COLUMN + 44).min(self.panel_width() - 2 * panel::PAD + 44)) } else { chars_for(self.panel_width() - 2 * panel::PAD + 44) };
        let (tab, opened) = (self.tab.get().name(), self.opened.borrow());
        let open = |title: &str| opened.contains(&format!("{tab}/{title}"));
        // What the user had typed into other fields and not applied stays when the same page is drawn again.
        let drafts = {
            let drawn = self.page_drawn.borrow();
            match self.page.child() {
                Some(old) if drawn.0 == page => pages::kept_drafts(&drawn.1, page_view::typed(&old)),
                _ => self.unsaved.borrow_mut().remove(page).unwrap_or_default(), // left with a change that asks first, unsent

            }
        };
        crate::meter::forget(); // the page is drawn anew: a meter on it says so itself
        let built = page_view::build(blocks, &chosen, &own, &self.page_said.borrow(), self.saved.borrow().is_some(), self.side_open.get(), column, apart, chars, &open, &tell);
        // The server page is looked at again every few seconds: when it has the shape it had, only
        // its texts and pictures change, so nothing flashes.
        // The hub's page arrives about once a second while a download runs. Only its first block (how
        // far the download is) may change in place: its buttons carry commands, and a list that
        // changed under the same shape would leave the old ones behind.
        let rest = if page == "hub" { pages::besides_the_download(blocks) } else { String::new() };
        let same_rest = page != "hub" || self.hub_rest.replace(rest.clone()) == rest;
        let stale = self.page_stale.take(); // another width: nothing of the old one is kept
        if !stale && (page == "server" || page == "hub") && same_rest && self.page_drawn.borrow().0 == page {
            if let Some(old) = self.page.child() {
                if page_view::carried(&old, built.upcast_ref()) {
                    return;
                }
            }
        }
        self.show_side(if self.side_open.get() { page_view::side(blocks, &tell) } else { None });
        if column {
            // One column to read down, in the middle of what the drawer leaves.
            let side = ((self.panel_width() - 2 * panel::PAD - page_view::COLUMN) / 2).max(0);
            built.set_margin_start(side);
            built.set_margin_end(side);
            // The filter stands over that column, not across the window.
            self.filter.set_margin_start(side);
            self.filter.set_margin_end(side);
        } else {
            self.filter.set_margin_start(0);
            self.filter.set_margin_end(0);
        }
        page_view::retype(&built, &drafts);
        self.page.set_child(Some(&built));
        self.show_sought(&built);
        self.page_drawn.replace((page.to_string(), pages::shown_values(blocks)));
        if !std::ptr::eq(blocks.as_ptr(), self.page_blocks.borrow().as_ptr()) {
            self.page_blocks.replace(blocks.to_vec());
        }
        let adjustment = self.page.vadjustment();
        glib::idle_add_local_once(move || adjustment.set_value(at));
        self.sync_meter();
    }

    /// Something was pressed or changed on a page. A button's line goes the way a typed line goes.
    fn act(&self, act: page_view::Act) {
        self.end_key_entry(); // a line sent from a page is never taken for a key being typed
        match act {
            page_view::Act::Run(line) => {
                // What opens a conversation or a long text is read in the chat, beside the page.
                if ["/chats open", "/chats new", "/guide"].iter().any(|start| line.starts_with(start)) {
                    self.tell_body(Body::Talk(false));
                }
                self.from_page.set(true);
                self.typed(&line);
                self.from_page.set(false);
                self.refresh_page(); // her own commands (do not disturb) answer nothing: look again
            }
            page_view::Act::Set { field, value } => self.change(field, value),
            page_view::Act::Undo => {
                if let Some(change) = self.saved.take() {
                    self.page_said.replace(String::new());
                    let (field, value) = pages::undo_of(&change);
                    self.change(field, value);
                }
            }
            page_view::Act::Choose { card } => {
                let page = self.tab.get().name().to_string();
                self.card_chosen.borrow_mut().insert(page.clone(), card);
                let blocks = self.page_blocks.borrow().clone();
                self.draw_page(&page, &blocks);
            }
            page_view::Act::Filter(filter) => {
                if self.filter.text() == filter {
                    self.refresh_page();
                } else {
                    self.filter.set_text(&filter); // its change asks for the page
                }
            }
            page_view::Act::Pick { field, folder } => self.pick_place(field, folder),
            page_view::Act::Side => {
                self.side_open.set(!self.side_open.get());
                let blocks = self.page_blocks.borrow().clone();
                self.draw_page(self.tab.get().name(), &blocks);
            }
            page_view::Act::Fold { title, open } => {
                let key = format!("{}/{title}", self.tab.get().name());
                let mut opened = self.opened.borrow_mut();
                if open { opened.insert(key); } else { opened.remove(&key); }
            }
        }
    }

    /// A setting was changed on a page: kept until the core answers, and sent when it is its turn.
    fn change(&self, field: String, value: serde_json::Value) {
        if self.connection.borrow().is_none() {
            // Nothing is kept for later: a change made now and applied at some other moment would surprise.
            self.saved.take();
            self.page_said.replace("ABEL's core is not running, so nothing was changed.".to_string());
            let blocks = self.page_blocks.borrow().clone();
            return self.draw_page(self.tab.get().name(), &blocks);
        }
        let (label, before) = {
            let blocks = self.page_blocks.borrow();
            pages::field_on(&blocks, &field).map_or((String::new(), serde_json::Value::Null), |found| (found.label.clone(), pages::before_of(found)))
        };
        let first = {
            let mut changes = self.changes.borrow_mut();
            changes.push_back((label, pages::Change { field: field.clone(), before, after: value.clone() }));
            changes.len() == 1
        };
        if first {
            self.send(&ToCore::SettingsSet { field, value });
        }
    }

    /// Put a page's own settings into the drawer on the right, or take them out again: the drawer
    /// is only there meanwhile, and the page gives it the room.
    fn show_side(&self, content: Option<gtk::Box>) {
        let open = content.is_some() && self.app.get().open;
        self.side.set_child(content.as_ref().filter(|_| open));
        self.side.set_visible(open);
        if self.studio.is_visible() != open {
            self.studio.set_visible(open);
            self.lay_out_column();
        }
    }

    /// How wide a page is, beside its drawer.
    fn panel_width(&self) -> i32 {
        self.paper_width.get() - if self.studio.is_visible() { panel::SIDE_WIDTH } else { 0 } - if self.index.is_visible() { page_view::INDEX } else { 0 }
    }

    /// The list beside the page, when it has one and there is room. True: it is shown there.
    fn show_index(&self, content: Option<gtk::Box>) -> bool {
        let content = content.filter(|_| self.paper_width.get() >= page_view::INDEX_FROM);
        let at = self.index.vadjustment().value();
        self.index.set_child(content.as_ref());
        self.index.set_visible(content.is_some());
        let place = self.index.vadjustment();
        glib::idle_add_local_once(move || place.set_value(at));
        content.is_some()
    }

    /// The core answered the change that was sent: it went through or it did not. The next one goes.
    fn change_answered(&self, ok: bool, field: Option<&str>, code: &str) {
        if !pages::answers(self.changes.borrow().front().map(|(_, change)| change), field, code) {
            return; // about something else: the change that waits keeps waiting for its own answer
        }
        let Some((label, change)) = self.changes.borrow_mut().pop_front() else { return };
        match pages::after_answer(ok, &label, &change) {
            pages::AfterAnswer::Saved(line) => {
                self.page_said.replace(line);
                self.saved.replace(Some(change));
                self.saved_turn.set(self.saved_turn.get().wrapping_add(1));
                let (weak, turn) = (self.me.borrow().clone(), self.saved_turn.get());
                glib::timeout_add_local_once(std::time::Duration::from_secs(SAVED_LINE_S), move || {
                    let Some(chat) = weak.upgrade() else { return };
                    if chat.saved_turn.get() == turn && chat.saved.take().is_some() {
                        // Only the line goes: the page itself stays as it is (a control in use, text being typed).
                        chat.page_said.replace(String::new());
                        if let Some(page) = chat.page.child() {
                            page_view::drop_saved(&page);
                        }
                    }
                });
            }
            pages::AfterAnswer::PutBack => {
                self.saved.take();
            }
        }
        let next = self.changes.borrow().front().map(|(_, change)| (change.field.clone(), change.after.clone()));
        if let Some((field, value)) = next {
            self.send(&ToCore::SettingsSet { field, value });
        }
    }

    /// The page that is up is about to go: its typed fields are sent (or, where a change asks first, kept).
    fn settle_page(&self) {
        let Some(old) = self.page.child() else { return };
        let page = self.page_drawn.borrow().0.clone();
        if page.is_empty() || self.tab.get().name() != page {
            return;
        }
        let kept = page_view::settle(&old);
        if kept.is_empty() {
            self.unsaved.borrow_mut().remove(&page);
        } else {
            self.unsaved.borrow_mut().insert(page.clone(), kept);
        }
        // What was sent is no draft any more: the page as drawn is forgotten, so nothing is typed back over the answer.
        self.page_drawn.replace((String::new(), std::collections::HashMap::new()));
    }

    /// The box is about to be shown: it was closed until now.
    fn shown_small(&self) {
        if !self.box_open.replace(true) {
            self.used.set(false);
            self.rehome();
            self.show_entries();
            self.stay();
            self.tell_body(Body::Panel);
        }
    }

    /// Open the command palette (Ctrl+K). It is in the window, which it brings about itself.
    pub fn open_palette(&self) {
        if self.dialog_open() {
            return; // the new-course dialog stands there: that comes first
        }
        if !self.app.get().focused {
            self.open_app();
            if !self.app.get().open {
                return;
            }
        }
        if let Some(palette) = self.scrim.first_child() {
            // The window it is in (the app's, or the small one): before its first layout, the size it asked for.
            let window = self.scrim.root().map_or(0, |root| if root.width() > 0 { root.width() } else { root.downcast_ref::<gtk::Window>().map_or(0, |window| window.default_width()) });
            palette.set_size_request(crate::palette::width(window), -1);
            palette.set_visible(true);
        }
        let focused = self.scrim.root().and_then(|root| gtk::prelude::RootExt::focus(&root));
        self.before.replace(focused.map(|widget| widget.downgrade()));
        if !self.places_asked.replace(true) {
            // The settings' names come from the pages the core describes: each is asked for once.
            for tab in crate::palette::WITH_SETTINGS {
                self.send(&ToCore::PageGet { page: tab.name().to_string(), filter: String::new() });
            }
        }
        self.seek.set_text("");
        self.scrim.set_visible(true);
        self.list_places();
        self.seek.grab_focus();
    }

    /// The palette is put away without a word (the window closes or becomes small under it).
    fn drop_palette(&self) {
        self.scrim.set_visible(false);
        if let Some(dialog) = self.dialog.borrow().as_ref() {
            dialog.close();
        }
    }

    fn dialog_open(&self) -> bool {
        self.scrim.is_visible() && self.dialog.borrow().as_ref().is_some_and(|dialog| dialog.is_open())
    }

    fn open_dialog(&self) {
        if let Some(palette) = self.scrim.first_child() {
            palette.set_visible(false);
        }
        self.scrim.set_visible(true);
        if let Some(dialog) = self.dialog.borrow().as_ref() {
            dialog.open();
        }
    }

    fn close_dialog(&self) {
        if let Some(dialog) = self.dialog.borrow().as_ref() {
            dialog.close();
        }
        self.scrim.set_visible(false);
    }

    fn dialog_asked(&self, asked: crate::teach::Asked) {
        match asked {
            crate::teach::Asked::Cancel => self.close_dialog(),
            crate::teach::Asked::Pick { folder } => self.pick_material(folder, true),
            crate::teach::Asked::Create { title, goal, language, paths, plan } => {
                self.close_dialog();
                self.page_said.replace(String::new());
                self.teach_view.replace(crate::teach::View::default());
                self.send(&ToCore::TeachNew { title, goal, language, paths, plan });
            }
        }
    }

    /// The workspace as the core last described it, drawn anew; where the user had scrolled to is kept.
    fn draw_teach(&self) {
        if self.tab.get() != Tab::Courses {
            return;
        }
        let Some(ws) = self.teach.borrow().clone() else { return };
        {
            // A step that is no longer in the plan is not chosen any more.
            let mut view = self.teach_view.borrow_mut();
            let there = match (&ws.open, &view.selected) {
                (Some(course), Some(key)) => crate::teach::found(course, key).is_some(),
                _ => false,
            };
            if !there {
                view.selected = None;
            }
        }
        let weak = self.me.borrow().clone();
        let tell: crate::teach::Tell = Rc::new(move |act| {
            // Done a moment later: the button that was pressed is gone when the workspace is drawn anew.
            let weak = weak.clone();
            crate::teach::soon(move || {
                if let Some(chat) = weak.upgrade() {
                    chat.teach_act(act);
                }
            });
        });
        let main = |root: &gtk::Widget| {
            let mut child = root.first_child();
            while let Some(one) = child {
                if let Ok(scroller) = one.clone().downcast::<gtk::ScrolledWindow>() {
                    return Some(scroller);
                }
                child = one.next_sibling();
            }
            None
        };
        let was = self.teach_place.first_child().and_then(|old| main(&old)).map(|scroller| scroller.vadjustment().value()).unwrap_or(0.0);
        let built = crate::teach::build(&ws, &self.teach_view.borrow(), &self.page_said.borrow(), &tell);
        if was > 0.0 {
            if let Some(scroller) = main(&built) {
                // Put back once the new content has its height.
                let wanted = Cell::new(Some(was));
                scroller.vadjustment().connect_changed(move |adjustment| {
                    if let Some(value) = wanted.get() {
                        if adjustment.upper() - adjustment.page_size() >= value - 1.0 {
                            wanted.set(None);
                            adjustment.set_value(value);
                        }
                    }
                });
            }
        }
        // Somebody typing in the field over the sessions goes on typing in the new one.
        let typing = self.teach_place.first_child().and_then(|old| crate::teach::find_field(&old)).filter(|field| field.focus_child().is_some()).map(|field| field.position());
        let answering = self.teach_place.first_child().and_then(|old| crate::teach::named(&old, crate::lesson::ANSWER)).is_some_and(|view| view.has_focus());
        while let Some(child) = self.teach_place.first_child() {
            self.teach_place.remove(&child);
        }
        self.teach_place.append(&built);
        if let (Some(at), Some(field)) = (typing, crate::teach::find_field(&built)) {
            field.grab_focus_without_selecting();
            field.set_position(at);
        }
        if answering && let Some(view) = crate::teach::named(&built, crate::lesson::ANSWER) {
            view.grab_focus(); // a rebuild while answering (the window resized): go on typing
        }
    }

    fn map_on(&self) -> bool {
        self.map.borrow().as_ref().is_some_and(|map| map.shown())
    }

    /// What a button of the map answered: said over the map.
    fn map_said(&self) {
        if let Some(map) = self.map.borrow().as_ref().filter(|map| map.shown()) {
            map.say(&self.page_said.borrow());
        }
    }

    /// The knowledge map in the workspace's place, or the workspace again.
    pub fn show_map(&self, on: bool) {
        if on && self.map.borrow().is_none() {
            let weak = self.me.borrow().clone();
            let tell: crate::teach::Tell = Rc::new(move |act| {
                let weak = weak.clone();
                crate::teach::soon(move || {
                    if let Some(chat) = weak.upgrade() {
                        chat.teach_act(act);
                    }
                });
            });
            let map = crate::map_view::MapView::new(tell);
            map.set_accent(self.accent.get().0);
            self.map_place.append(&map.root);
            self.map.replace(Some(map));
        }
        if let Some(map) = self.map.borrow().as_ref() {
            map.show(on);
        }
        let teaching = self.tab.get() == Tab::Courses;
        self.teach_place.set_visible(teaching && !on);
        self.map_place.set_visible(teaching && on);
        if on {
            self.send(&ToCore::MapGet);
        } else {
            self.draw_teach();
        }
    }

    fn teach_act(&self, act: crate::teach::Act) {
        self.end_key_entry();
        match act {
            crate::teach::Act::Map(on) => return self.show_map(on),
            crate::teach::Act::Run(line) => {
                // A lesson or practice started from the map is in the course's workspace: back to it.
                if self.map_on() && (line.starts_with("/course lesson ") || line.starts_with("/course practice ")) {
                    self.show_map(false);
                }
                self.page_said.replace(String::new());
                self.from_page.set(true);
                self.typed(&line);
                self.from_page.set(false);
                return;
            }
            crate::teach::Act::New => return self.open_dialog(),
            crate::teach::Act::Add { folder } => return self.pick_material(folder, false),
            crate::teach::Act::Select(key) => self.teach_view.borrow_mut().selected = key,
            crate::teach::Act::Unit(key) => {
                let mut view = self.teach_view.borrow_mut();
                // A unit's row shows its details and its own steps; pressed again while chosen, it folds them.
                if view.selected.as_deref() == Some(key.as_str()) && view.unfolded.contains(&key) {
                    view.unfolded.remove(&key);
                } else {
                    view.unfolded.insert(key.clone());
                }
                view.selected = Some(key);
            }
            crate::teach::Act::FoldPlan => {
                let mut view = self.teach_view.borrow_mut();
                view.plan_folded = !view.plan_folded;
                view.folded_for_room = false; // the owner's own choice from now on
            }
            crate::teach::Act::PlanMap => {
                let mut view = self.teach_view.borrow_mut();
                view.plan_map = !view.plan_map;
            }
            crate::teach::Act::AllFiles => self.teach_view.borrow_mut().all_files = true,
            crate::teach::Act::Answer { text, dont_know } => {
                self.page_said.replace(String::new());
                self.send(&ToCore::TeachAnswer { text, dont_know });
                return;
            }
            crate::teach::Act::PlanWidth(width) => {
                // Wider than Teach has room for: it folds (by the same rule as a narrower window).
                let room = self.teach_place.width();
                if room > 0 && self.teach_view.borrow_mut().fit(room) {
                    self.draw_teach();
                }
                return self.tell_body(Body::PlanWidth(width)); // it has that width already
            }
            crate::teach::Act::Find(text) => {
                self.teach_view.borrow_mut().find = text; // the list follows by itself: a redraw would take the field away
                return;
            }
            crate::teach::Act::Filter(kind) => self.teach_view.borrow_mut().filter = kind,
            crate::teach::Act::Export => return self.pick_plan(true),
            crate::teach::Act::Import => return self.pick_plan(false),
        }
        self.draw_teach();
    }

    /// The file window for a plan: a folder to write the open course's plan into, or a plan file to read.
    /// What is chosen goes to the core as the command a typed path would use; the core asks before it writes.
    fn pick_plan(&self, export: bool) {
        let dialog = gtk::FileDialog::builder().title(if export { "Choose a folder for the plan's files" } else { "Choose a plan file (JSON)" }).modal(false).build();
        dialog.set_initial_folder(Some(&gio::File::for_path(glib::home_dir())));
        self.step_aside();
        let weak = self.me.borrow().clone();
        let done = move |answer: Result<gio::File, glib::Error>| {
            let Some(chat) = weak.upgrade() else { return };
            chat.step_back();
            match answer {
                Ok(file) => {
                    let line = file.path().and_then(|path| path.to_str().and_then(crate::teach::quoted));
                    if let Some(line) = line {
                        chat.page_said.replace(String::new());
                        chat.from_page.set(true);
                        chat.typed(&format!("/course {} {line}", if export { "export" } else { "import" }));
                        chat.from_page.set(false);
                    }
                }
                Err(why) if !why.matches(gtk::DialogError::Dismissed) && !why.matches(gtk::DialogError::Cancelled) => {
                    chat.page_said.replace("The file window could not be opened.".to_string());
                    chat.draw_teach();
                }
                Err(_) => {}
            }
        };
        if export {
            dialog.select_folder(gtk::Window::NONE, gio::Cancellable::NONE, done);
        } else {
            let json = gtk::FileFilter::new();
            json.set_name(Some("Plan files (JSON)"));
            json.add_suffix("json");
            let filters = gio::ListStore::new::<gtk::FileFilter>();
            filters.append(&json);
            dialog.set_filters(Some(&filters));
            dialog.open(gtk::Window::NONE, gio::Cancellable::NONE, done);
        }
    }

    /// The file window for a course's material: for the dialog (the places are listed in it), or for the
    /// open course (each place is added with the command a typed path would use).
    fn pick_material(&self, folder: bool, for_dialog: bool) {
        let dialog = gtk::FileDialog::builder().title(if folder { "Choose a folder of material" } else { "Choose files of material" }).modal(false).build();
        dialog.set_initial_folder(Some(&gio::File::for_path(glib::home_dir())));
        self.step_aside();
        let weak = self.me.borrow().clone();
        let chosen = move |paths: Option<Vec<String>>| {
            let Some(chat) = weak.upgrade() else { return };
            chat.step_back();
            let Some(paths) = paths else {
                chat.page_said.replace("The file window could not be opened.".to_string());
                return chat.draw_teach();
            };
            if for_dialog {
                if let Some(dialog) = chat.dialog.borrow().as_ref() {
                    dialog.add(paths);
                }
                return;
            }
            for line in paths.iter().filter_map(|path| crate::teach::quoted(path)).take(40) {
                chat.from_page.set(true);
                chat.typed(&format!("/course add {line}"));
                chat.from_page.set(false);
            }
        };
        let failed = |why: &glib::Error| !why.matches(gtk::DialogError::Dismissed) && !why.matches(gtk::DialogError::Cancelled);
        let path_of = |file: gio::File| file.path().and_then(|path| path.to_str().map(str::to_string));
        if folder {
            dialog.select_folder(gtk::Window::NONE, gio::Cancellable::NONE, move |answer| match answer {
                Ok(file) => chosen(Some(path_of(file).into_iter().collect())),
                Err(why) => chosen(if failed(&why) { None } else { Some(Vec::new()) }),
            });
        } else {
            dialog.open_multiple(gtk::Window::NONE, gio::Cancellable::NONE, move |answer| match answer {
                Ok(files) => chosen(Some(files.iter::<gio::File>().flatten().filter_map(path_of).collect())),
                Err(why) => chosen(if failed(&why) { None } else { Some(Vec::new()) }),
            });
        }
    }

    fn close_palette(&self) {
        if self.scrim.is_visible() {
            self.scrim.set_visible(false);
            let before = self.before.take().and_then(|widget| widget.upgrade());
            if let Some(widget) = before {
                widget.grab_focus(); // back to what was typed in before
            }
        }
    }

    /// The places that what is typed finds, drawn anew; the first is chosen.
    fn list_places(&self) {
        if !self.scrim.is_visible() {
            return;
        }
        let found = crate::palette::found(&self.known.borrow(), self.seek.text().as_str());
        while let Some(child) = self.places.first_child() {
            self.places.remove(&child);
        }
        let weak = self.me.borrow().clone();
        for (line, &at) in found.iter().enumerate() {
            let known = self.known.borrow();
            let place = &known[at];
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 12);
            row.add_css_class("abel-place");
            let name = gtk::Label::new(Some(&place.label)); // plain text
            name.add_css_class("abel-place-name");
            name.set_xalign(0.0);
            name.set_hexpand(true);
            name.set_ellipsize(gtk::pango::EllipsizeMode::End);
            let place_label = gtk::Label::new(Some(&place.place));
            place_label.add_css_class("abel-place-where");
            row.append(&name);
            row.append(&place_label);
            let click = gtk::GestureClick::new();
            let weak = weak.clone();
            click.connect_released(move |_, _, _, _| {
                if let Some(chat) = weak.upgrade() {
                    chat.go_place(line);
                }
            });
            row.add_controller(click);
            self.places.append(&row);
        }
        if found.is_empty() {
            let none = gtk::Label::new(Some("Nothing by that name"));
            none.add_css_class("abel-place-none");
            none.set_xalign(0.0);
            self.places.append(&none);
        }
        self.listed.replace(found);
        self.choose_place(0);
    }

    /// The terminals there are, for the palette.
    pub fn set_terminals(&self, terminals: Vec<crate::palette::Place>) {
        let mut known = self.known.borrow_mut();
        known.retain(|place| place.terminal.is_none());
        known.splice(0..0, terminals);
        drop(known);
        self.list_places(); // if it is open: its lines are places in that list
    }

    fn choose_place(&self, line: usize) {
        self.place_chosen.set(line);
        let (mut row, mut at) = (self.places.first_child(), 0);
        while let Some(widget) = row {
            if at == line { widget.add_css_class("on") } else { widget.remove_css_class("on") }
            row = widget.next_sibling();
            at += 1;
        }
    }

    /// Go to the place on this line of the palette: its page, and its setting brought into view.
    fn go_place(&self, line: usize) {
        let place = self.listed.borrow().get(line).and_then(|&at| self.known.borrow().get(at).cloned());
        self.close_palette();
        let Some(place) = place else { return };
        if let Some(terminal) = place.terminal {
            return self.tell_body(Body::Terminal(terminal));
        }
        if place.tab == Tab::Chat {
            return self.tell_body(Body::Talk(true));
        }
        if let Some(fold) = &place.fold {
            self.opened.borrow_mut().insert(format!("{}/{fold}", place.tab.name()));
        }
        self.sought.replace(place.field);
        if self.tab.get() == place.tab {
            self.refresh_page(); // already there: drawn again, so the setting is found
        } else {
            self.show_tab(place.tab);
        }
    }

    /// The setting chosen in the palette, on the page just drawn: scrolled into view and lit for a moment.
    fn show_sought(&self, page: &gtk::Box) {
        let Some(id) = self.sought.take() else { return };
        let mut all = Vec::new();
        fn each(widget: &gtk::Widget, name: &str, found: &mut Vec<gtk::Widget>) {
            if widget.widget_name() == name {
                found.push(widget.clone());
            }
            let mut child = widget.first_child();
            while let Some(one) = child {
                each(&one, name, found);
                child = one.next_sibling();
            }
        }
        each(page.upcast_ref(), &format!("{}{id}", page_view::ROW), &mut all);
        let Some(row) = all.into_iter().next() else { return };
        row.add_css_class("found");
        let (scroller, page, lit) = (self.page.clone(), page.clone(), row.clone());
        // Where it is on the page is only known once the page has been laid out.
        glib::timeout_add_local_once(std::time::Duration::from_millis(120), move || {
            if let Some(point) = row.compute_point(&page, &gtk::graphene::Point::new(0.0, 0.0)) {
                scroller.vadjustment().set_value((f64::from(point.y()) - 90.0).max(0.0));
            }
        });
        glib::timeout_add_local_once(std::time::Duration::from_millis(2200), move || lit.remove_css_class("found"));
    }

    /// The rings under her and the model's name in the top bar, from what is known right now.
    fn draw_vitals(&self) {
        self.rings.show(panel::vitals(&self.status.borrow(), self.context.get()));
        self.draw_brain();
    }

    /// Whether the rings are folded to dots (remembered between starts).
    pub fn set_vitals_folded(&self, folded: bool) {
        self.rings.set_folded(folded);
    }

    /// The brain that answers: its name in the top bar, its colour as the window's accent.
    fn show_brain(&self, name: &str, colour: overlay::Colour) {
        self.fade_accent(colour.rgb());
        self.brain.replace((name.to_string(), colour));
        self.draw_brain();
    }

    /// The top bar's right end: a dot in the brain's colour, its name, and quieter the model that answers.
    fn draw_brain(&self) {
        let (name, colour) = self.brain.borrow().clone();
        let model = panel::runs_on(&self.status.borrow()).filter(|model| !model.eq_ignore_ascii_case(name.trim()));
        let model = model.map(|model| format!("  <span foreground=\"#8c94a3\">{}</span>", glib::markup_escape_text(&model))).unwrap_or_default();
        for chip in [&self.chip, &self.chip_below] {
            chip.set_markup(&format!("<span foreground=\"{}\">●</span> {}{model}", overlay::hex(colour.rgb()), glib::markup_escape_text(&name)));
            chip.set_visible(!name.trim().is_empty());
        }
    }

    /// The window's colour becomes this one: at once where nothing may move, else in a few steps.
    fn fade_accent(&self, to: (f32, f32, f32)) {
        let from = self.accent.get().1;
        let turn = self.accent_turn.get() + 1;
        self.accent_turn.set(turn);
        self.accent.set((from, to));
        if from == to || !may_move() || !(self.window.is_visible() || self.app.get().open) {
            self.accent.set((to, to));
            self.accent_css.load_from_string(&accent_style(to));
            self.rings.set_accent(to);
            if let Some(map) = self.map.borrow().as_ref() {
                map.set_accent(to);
            }
            return;
        }
        let weak = self.me.borrow().clone();
        let step = Cell::new(0u32);
        glib::timeout_add_local(ACCENT_FADE / ACCENT_STEPS, move || {
            let Some(chat) = weak.upgrade() else { return glib::ControlFlow::Break };
            if chat.accent_turn.get() != turn {
                return glib::ControlFlow::Break; // another colour is on its way already
            }
            step.set(step.get() + 1);
            let now = overlay::mixed(from, to, step.get() as f32 / ACCENT_STEPS as f32);
            chat.accent.set((now, to));
            chat.accent_css.load_from_string(&accent_style(now));
            chat.rings.set_accent(now);
            if let Some(map) = chat.map.borrow().as_ref() {
                map.set_accent(now);
            }
            if step.get() >= ACCENT_STEPS { glib::ControlFlow::Break } else { glib::ControlFlow::Continue }
        });
    }

    /// The colour her brain's own words get in code: the one the window is on its way to.
    fn accent_hex(&self) -> String {
        overlay::hex(self.accent.get().1)
    }

    /// The conversation's text size, in percent (kept inside its limits).
    pub fn set_zoom(&self, percent: i32) {
        let zoom = state::zoomed(percent, 0);
        self.zoom.set(zoom);
        self.zoom_css.load_from_string(&format!(".abel-log {{ font-size: {zoom}%; }}"));
    }

    fn zoom_to(&self, percent: i32) {
        let before = self.zoom.get();
        self.set_zoom(percent);
        if self.zoom.get() != before {
            self.tell_body(Body::Zoom(self.zoom.get())); // remembered for next time
        }
    }

    fn zoom_by(&self, steps: i32) {
        self.zoom_to(state::zoomed(self.zoom.get(), steps));
    }

    /// Have this said in her speech bubble.
    fn bubble(&self, say: crate::bubble::Say) {
        self.said.replace(Some(say));
        self.tell_body(Body::Bubble);
    }

    /// What is to be said in the bubble (taken once).
    pub fn take_said(&self) -> Option<crate::bubble::Say> {
        self.said.take()
    }

    /// Something happened in the small panel: it stays for a while from now, then puts itself away
    /// (unless something holds it open: see panel.rs). The other sizes have no such timer.
    fn stay(&self) {
        if let Some(timer) = self.hide_timer.take() {
            timer.remove();
        }
        if !self.box_open.get() {
            return;
        }
        let weak = self.me.borrow().clone();
        let seconds = panel::stays_seconds(self.newest_chars.get(), self.used.get());
        let timer = glib::timeout_add_local_once(std::time::Duration::from_secs(seconds), move || {
            let Some(chat) = weak.upgrade() else { return };
            chat.hide_timer.take(); // it has run: nothing to remove
            let held = panel::Held {
                question_open: chat.pending.borrow().is_some(),
                choosing: chat.picker.borrow().is_open() || chat.key_for.borrow().is_some(),
                draft: !chat.entry.text().is_empty(),
                busy: chat.busy.get(),
                pointer_on_it: chat.pointer_on_it.get(),
            };
            if panel::may_hide(held) { chat.put_away() } else { chat.stay() }
        });
        self.hide_timer.replace(Some(timer));
    }

    /// Which entries are seen: all in the window, the newest few in the box.
    fn show_entries(&self) {
        let (small, mut entries) = (self.home.get() == Home::Box, Vec::new());
        let mut child = self.log.first_child();
        while let Some(widget) = child {
            child = widget.next_sibling();
            entries.push(widget);
        }
        let mut hidden = false;
        for (index, entry) in entries.iter().enumerate() {
            let shown = panel::entry_shown(small, index, entries.len());
            entry.set_visible(shown);
            hidden |= !shown;
        }
        self.earlier.set_visible(hidden);
    }

    pub fn open(&self) {
        self.shown_small();
        self.used.set(true);
        self.stay();
        self.window.present();
        self.entry.grab_focus();
        self.scroll_down();
        self.tell_body(Body::Shown(true));
    }

    /// Show the box without taking the keyboard: for what she does by herself (listening, a notice).
    pub fn show_without_focus(&self) {
        self.shown_small();
        self.window.present();
        self.scroll_down();
        self.tell_body(Body::Shown(true));
    }

    /// Hide the box because the user said so. An unanswered question from the core is answered with no.
    pub fn close(&self) {
        self.end_key_entry();
        self.drop_picker();
        self.answer(false);
        self.put_away();
    }

    /// Hide the box and no more: nothing is answered, and if the window is open the conversation goes there.
    fn put_away(&self) {
        let was = self.box_open.replace(false);
        self.stay(); // closed: no timer
        self.window.set_visible(false);
        self.rehome();
        if was {
            self.tell_body(Body::Panel);
        }
        self.tell_body(Body::Shown(false));
    }

    pub fn place(&self, place: Place) {
        let set = |edge: Edge, margin: Option<i32>| {
            self.window.set_anchor(edge, margin.is_some());
            self.window.set_margin(edge, margin.unwrap_or(0).max(0));
        };
        match place {
            Place::Corner { right, bottom } => (set(Edge::Right, Some(right)), set(Edge::Bottom, Some(bottom)), set(Edge::Left, None), set(Edge::Top, None)),
            Place::Below { left, top } => (set(Edge::Left, Some(left)), set(Edge::Top, Some(top)), set(Edge::Right, None), set(Edge::Bottom, None)),
            Place::TopRight { right, top } => (set(Edge::Right, Some(right)), set(Edge::Top, Some(top)), set(Edge::Left, None), set(Edge::Bottom, None)),
        };
        self.place.set(place);
        self.show_grip();
    }

    /// The grip sits in the corner that is free to move: opposite the one the box is anchored by.
    fn show_grip(&self) {
        let free = match self.place.get() {
            Place::Corner { .. } => 0, // anchored bottom-right: grows up and to the left
            Place::Below { .. } => 2,  // anchored top-left: grows down and to the right
            Place::TopRight { .. } => 3, // anchored top-right: grows down and to the left
        };
        for (index, grip) in self.grips.iter().enumerate() {
            grip.set_visible(index == free && self.home.get() == Home::Box);
        }
    }

    /// How wide the conversation is right now: the box's remembered width, or its part of the window.
    fn text_width(&self) -> i32 {
        if self.home.get() == Home::Window { self.talk_width.get() } else { self.size.get().0 }
    }

    /// The direct chat is a column to read in, in the middle of what the drawer leaves.
    fn lay_out_column(&self) {
        let margin = panel::column_margin(self.panel_width());
        for widget in [self.direct_scroller.upcast_ref::<gtk::Widget>(), self.direct_line.upcast_ref()] {
            widget.set_margin_start(margin);
            widget.set_margin_end(margin);
        }
    }

    fn apply_size(&self) {
        let (width, height) = self.size.get();
        let within = self.home.get() == Home::Window;
        self.talk.set_size_request(if within { -1 } else { width }, -1);
        self.talk.set_vexpand(within);
        self.scroller.set_vexpand(within); // in the window the list fills what is there
        self.scroller.set_propagate_natural_height(!within);
        self.scroller.set_max_content_height(if within { -1 } else { height });
        self.scroller.set_visible(within || self.log.first_child().is_some());
        if !within {
            self.window.set_default_size(width, -1);
        }
        let chars = chars_for(self.text_width());
        self.detail.set_max_width_chars(chars);
        let mut child = self.log.first_child();
        while let Some(widget) = child {
            if let Some(label) = widget.downcast_ref::<gtk::Label>() {
                label.set_max_width_chars(chars);
            }
            child = widget.next_sibling();
        }
        self.talk.queue_resize();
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
                3 => (width - dx, height + dy),
                _ => (width + dx, height + dy),
            };
            let size = state::chat_size(wanted.0, wanted.1);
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
        label.set_max_width_chars(chars_for(self.text_width()));
        label.add_css_class(class);
        if class == "abel-user" {
            label.set_halign(gtk::Align::End); // what you said is on the right, what she says fills the width
        }
        label
    }

    /// The quick actions: one small button each, above the entry line. A button is its command, typed.
    fn show_quick(&self, items: Vec<protocol::MenuItem>) {
        while let Some(child) = self.quick.first_child() {
            self.quick.remove(&child);
        }
        self.quick.set_visible(!items.is_empty());
        for item in items {
            let button = gtk::Button::with_label(&item.label);
            button.set_focus_on_click(false);
            let weak = self.me.borrow().clone();
            button.connect_clicked(move |_| {
                let Some(chat) = weak.upgrade() else { return };
                chat.end_key_entry(); // a button's line is never taken for a key being typed
                if let Some(line) = &item.run {
                    chat.typed(line);
                } else if let Some(start) = &item.fill {
                    chat.entry.set_text(start);
                    chat.entry.grab_focus();
                    chat.entry.set_position(-1);
                }
            });
            self.quick.append(&button);
        }
    }

    /// An answer with what stands under it: the facts line, and a button that copies the answer's
    /// own text (shown while the pointer is on the answer).
    fn with_foot(&self, answer: &impl IsA<gtk::Widget>, text: &str, facts: &str) -> gtk::Box {
        let turn = gtk::Box::new(gtk::Orientation::Vertical, 2);
        turn.add_css_class("abel-turn");
        if let Some(fold) = self.fold.take() {
            turn.append(&fold); // how she got there, folded, above what she said
        }
        turn.append(answer);
        let foot = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let line = gtk::Label::new(Some(facts)); // plain text
        line.add_css_class("abel-facts");
        line.set_xalign(0.0);
        line.set_hexpand(true);
        line.set_ellipsize(gtk::pango::EllipsizeMode::End);
        foot.append(&line);
        let copy = gtk::Button::with_label("Copy");
        copy.add_css_class("abel-copy");
        copy.set_focus_on_click(false);
        let text = text.to_string();
        copy.connect_clicked(move |button| {
            if let Some(display) = gdk::Display::default() {
                display.clipboard().set_text(&text); // the user's own click: this answer, nothing else
                button.set_label("Copied");
                let weak = button.downgrade();
                glib::timeout_add_local_once(std::time::Duration::from_millis(1500), move || {
                    if let Some(button) = weak.upgrade() {
                        button.set_label("Copy");
                    }
                });
            }
        });
        foot.append(&copy);
        turn.append(&foot);
        turn
    }

    /// A step of the request she works on: kept in its trail and shown on the live card.
    #[allow(clippy::too_many_arguments)]
    fn step(&self, request: &str, kind: &str, text: &str, tool: &str, ok: bool, ms: u64, about: &str, cut: bool, reset: bool) {
        let now = glib::monotonic_time() as f64 / 1_000_000.0;
        {
            let mut trail = self.trail.borrow_mut();
            if trail.as_ref().is_none_or(|(of, _)| of != request) {
                *trail = Some((request.to_string(), crate::steps::Trail::default())); // another request: a new trail
                self.saying.borrow_mut().clear();
            }
            let Some((_, steps)) = trail.as_mut() else { return };
            match kind {
                "thought" => steps.thought(text, cut, now),
                "tool" => steps.tool(tool, about, ok, ms, now),
                // Her answer as it is written: shown, not a step (the whole answer comes at the end).
                "answer" => {
                    let said = crate::steps::said_with(&self.saying.borrow(), text, reset, SAID_LIVE_BYTES);
                    self.saying.replace(said);
                }
                _ => return, // a kind this build does not know
            }
        }
        let trail = self.trail.borrow();
        let Some((_, steps)) = trail.as_ref() else { return };
        let said = self.saying.borrow().trim_start().to_string();
        if steps.is_empty() && said.is_empty() && self.live.borrow().is_none() {
            return;
        }
        let (heading, newest) = steps.live(now);
        let (heading, newest) = if said.is_empty() { (heading, newest) } else { ("Answering…".to_string(), String::new()) };
        if self.live.borrow().is_none() {
            let card = gtk::Box::new(gtk::Orientation::Vertical, 4);
            card.add_css_class("abel-live");
            let head = gtk::Label::new(None);
            head.add_css_class("abel-live-head");
            head.set_xalign(0.0);
            let body = self.text_label("", "abel-live-text");
            body.set_selectable(false);
            let answer = gtk::Box::new(gtk::Orientation::Vertical, 0); // holds her answer so far, drawn as the finished one will be
            answer.set_visible(false);
            card.append(&head);
            card.append(&body);
            card.append(&answer);
            self.add(&card);
            self.live.replace(Some((card, head, body, answer)));
        }
        if let Some((_, head, body, answer)) = self.live.borrow().as_ref() {
            head.set_text(&heading);
            body.set_text(&newest); // plain text: nothing in her thinking is read as markup
            body.set_visible(!newest.is_empty());
            // Drawn again only when it grew (a step of thinking also comes through here).
            let drawn = said.len().to_string();
            if answer.widget_name() != drawn.as_str() {
                answer.set_widget_name(&drawn);
                while let Some(old) = answer.first_child() {
                    answer.remove(&old);
                }
                if !said.is_empty() {
                    answer.append(&self.answer_card(&said));
                }
                answer.set_visible(!said.is_empty());
            }
        }
        if self.follow.get() {
            self.scroll_down();
        }
    }

    /// The live card goes: the answer is there, or she stopped. With `keep` the steps become the
    /// fold that the next answer card takes (`with_foot`).
    fn end_steps(&self, keep: bool) {
        if let Some((card, _, _, _)) = self.live.take() {
            self.log.remove(&card);
        }
        self.saying.borrow_mut().clear();
        let Some((_, steps)) = self.trail.take() else { return };
        if !keep || steps.is_empty() {
            return;
        }
        // The fold's title: what it is, and beside it, quieter, how long it took and how many steps.
        let fold = gtk::Expander::new(None);
        fold.add_css_class("abel-fold");
        let title = gtk::Box::new(gtk::Orientation::Horizontal, 9);
        title.append(&gtk::Label::new(Some("How she got there")));
        let took = gtk::Label::new(Some(&steps.summary()));
        took.add_css_class("abel-facts");
        title.append(&took);
        fold.set_label_widget(Some(&title));
        let lines = gtk::Box::new(gtk::Orientation::Vertical, 4);
        lines.add_css_class("abel-steps");
        for step in steps.steps() {
            let (heading, text, ok) = crate::steps::worded(step);
            let head = gtk::Label::new(Some(&heading));
            head.add_css_class("abel-step-head");
            if !ok {
                head.add_css_class("bad");
            }
            head.set_xalign(0.0);
            head.set_wrap(true);
            head.set_wrap_mode(gtk::pango::WrapMode::WordChar);
            lines.append(&head);
            if !text.is_empty() {
                lines.append(&self.text_label(&text, "abel-step-text"));
            }
        }
        if steps.was_cut() {
            lines.append(&self.text_label("(the rest of her thinking was too long to keep)", "abel-step-head"));
        }
        fold.set_child(Some(&lines));
        let mut folds = self.folds.borrow_mut();
        folds.push_back(fold.downgrade());
        while folds.len() > crate::steps::KEPT {
            // An older answer keeps its words and loses its steps: they are not kept for ever.
            if let Some(old) = folds.pop_front().and_then(|weak| weak.upgrade()) {
                if let Some(parent) = old.parent().and_downcast::<gtk::Box>() {
                    parent.remove(&old);
                }
            }
        }
        self.fold.replace(Some(fold));
    }

    /// The line of images that wait to go with the next message.
    fn show_waiting(&self, images: &[protocol::Waiting]) {
        while let Some(child) = self.waiting.first_child() {
            self.waiting.remove(&child);
        }
        self.waiting.set_visible(!images.is_empty());
        if images.is_empty() {
            return;
        }
        let names: Vec<String> = images.iter().map(|image| format!("{} ({} KB)", image.name, image.kb)).collect();
        let label = gtk::Label::new(Some(&format!("With your next message: {}", names.join(", ")))); // plain text
        label.add_css_class("abel-readout");
        label.set_xalign(0.0);
        label.set_hexpand(true);
        label.set_ellipsize(gtk::pango::EllipsizeMode::End);
        let drop = gtk::Button::with_label("drop");
        drop.add_css_class("abel-code-copy");
        drop.set_focus_on_click(false);
        let weak = self.me.borrow().clone();
        drop.connect_clicked(move |_| {
            if let Some(chat) = weak.upgrade() {
                chat.send(&ToCore::Command { text: "/attach clear".to_string(), menus: false });
            }
        });
        self.waiting.append(&label);
        self.waiting.append(&drop);
        self.stay();
    }

    /// The "+" beside the entry: the desktop's own file window, to choose up to four images. What is
    /// chosen is only named to the core (as `/attach`), which reads it under its own rules.
    /// The file window for a setting that names a place: what is chosen is sent as that setting's new
    /// value, exactly as if its path had been typed and applied (so it asks where typing would).
    fn pick_place(&self, field: String, folder: bool) {
        let dialog = gtk::FileDialog::builder().title(if folder { "Choose a folder" } else { "Choose a file" }).modal(false).build();
        dialog.set_initial_folder(Some(&gio::File::for_path(glib::home_dir())));
        self.step_aside();
        let weak = self.me.borrow().clone();
        let done = move |chosen: Result<gio::File, glib::Error>| {
            let Some(chat) = weak.upgrade() else { return };
            chat.step_back();
            let path = match chosen {
                Ok(file) => file.path().and_then(|path| path.to_str().map(str::to_string)),
                Err(why) => {
                    if !why.matches(gtk::DialogError::Dismissed) && !why.matches(gtk::DialogError::Cancelled) {
                        eprintln!("abel-avatar: file dialog: {why}");
                        // Said on the page: without it the button would seem to do nothing.
                        chat.page_said.replace("The file window could not be opened. Type the path instead.".to_string());
                        chat.refresh_page();
                    }
                    return; // closed without choosing
                }
            };
            if let Some(path) = path.filter(|path| !path.chars().any(char::is_control) && path.chars().count() < 1000) {
                chat.change(field.clone(), serde_json::Value::String(path));
            }
        };
        if folder {
            dialog.select_folder(gtk::Window::NONE, gio::Cancellable::NONE, done);
        } else {
            dialog.open(gtk::Window::NONE, gio::Cancellable::NONE, done);
        }
    }

    /// The box is on the overlay layer, above every window: it steps aside while a file window is
    /// open, and comes back as it was (true: it did).
    fn step_aside(&self) {
        self.window.set_visible(false);
    }

    fn step_back(&self) -> bool {
        if self.box_open.get() {
            self.window.present();
        }
        self.box_open.get()
    }

    fn pick_image(&self) {
        let images = gtk::FileFilter::new();
        images.set_name(Some("Images (PNG, JPEG, WebP)"));
        for kind in ["image/png", "image/jpeg", "image/webp"] {
            images.add_mime_type(kind);
        }
        let filters = gio::ListStore::new::<gtk::FileFilter>();
        filters.append(&images);
        let dialog = gtk::FileDialog::builder().title("An image for ABEL").modal(false).filters(&filters).build();
        if let Some(pictures) = glib::user_special_dir(glib::UserDirectory::Pictures).filter(|folder| folder.is_dir()) {
            dialog.set_initial_folder(Some(&gio::File::for_path(pictures)));
        }
        self.step_aside();
        let weak = self.me.borrow().clone();
        dialog.open_multiple(gtk::Window::NONE, gio::Cancellable::NONE, move |chosen| {
            let Some(chat) = weak.upgrade() else { return };
            if chat.step_back() {
                chat.entry.grab_focus();
            }
            let files = match chosen {
                Ok(files) => files,
                Err(why) => {
                    if !why.matches(gtk::DialogError::Dismissed) && !why.matches(gtk::DialogError::Cancelled) {
                        chat.note("The file window could not be opened. /attach PATH still works.");
                        eprintln!("abel-avatar: file dialog: {why}");
                    }
                    return; // closed without choosing
                }
            };
            let paths: Vec<String> = (0..files.n_items())
                .filter_map(|at| files.item(at).and_downcast::<gio::File>().and_then(|file| file.path()))
                .filter_map(|path| path.to_str().map(str::to_string))
                .filter(|path| !path.chars().any(char::is_control) && path.chars().count() < 1000)
                .take(4)
                .collect();
            for path in paths {
                chat.send(&ToCore::Command { text: format!("/attach \"{path}\""), menus: false });
            }
        });
    }

    /// Ctrl+V with a picture on the clipboard: it is sent to the core in parts, to go with the next
    /// message. True when the clipboard held a picture (text is pasted as always).
    fn paste_image(&self) -> bool {
        let Some(display) = gdk::Display::default() else { return false };
        let clipboard = display.clipboard();
        if !clipboard.formats().contains_type(gdk::Texture::static_type()) {
            return false;
        }
        let weak = self.me.borrow().clone();
        clipboard.read_texture_async(gio::Cancellable::NONE, move |found| {
            let (Some(chat), Ok(Some(texture))) = (weak.upgrade(), found) else { return };
            if chat.connection.borrow().is_none() {
                return chat.note("ABEL's core is not running, so the image went nowhere.");
            }
            chat.pastes.set(chat.pastes.get().wrapping_add(1));
            let image = texture.save_to_png_bytes();
            match protocol::image_parts(&format!("p{}", chat.pastes.get()), &image) {
                Some(parts) => parts.iter().for_each(|part| chat.send(part)),
                None => chat.note("That image is larger than 5 MB, so it was not taken."),
            }
        });
        true
    }

    /// Where an answer came from and what it cost, when that is worth a line.
    fn cost_note(&self, source: &str, cost_usd: Option<f64>) {
        match (source, cost_usd) {
            ("cloud", Some(cost)) => self.note(&format!("from the cloud, about ${cost:.2} (estimate)")),
            ("cloud", None) => self.note("from the cloud"),
            (_, Some(cost)) if cost > 0.0 => self.note(&format!("about ${cost:.4} (estimate)")),
            _ => {}
        }
    }

    /// A block of code from an answer: shown as it is, with a button that puts it on the clipboard.
    fn code_block(&self, language: &str, body: &str) -> gtk::Box {
        let block = gtk::Box::new(gtk::Orientation::Vertical, 0);
        block.add_css_class("abel-code");
        let top = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        let name = gtk::Label::new(Some(if language.is_empty() { "code" } else { language }));
        name.add_css_class("abel-code-name");
        name.set_xalign(0.0);
        name.set_hexpand(true);
        let copy = gtk::Button::with_label("Copy");
        copy.add_css_class("abel-code-copy");
        copy.set_focus_on_click(false);
        let text = body.to_string();
        copy.connect_clicked(move |button| {
            if let Some(display) = gdk::Display::default() {
                display.clipboard().set_text(&text); // the user's own click: exactly this block, nothing else
                button.set_label("Copied");
                let weak = button.downgrade();
                glib::timeout_add_local_once(std::time::Duration::from_millis(1500), move || {
                    if let Some(button) = weak.upgrade() {
                        button.set_label("Copy");
                    }
                });
            }
        });
        top.append(&name);
        top.append(&copy);
        let code = gtk::Label::new(Some(body)); // plain: nothing in it is interpreted
        // Coloured where the language is known: the code is escaped piece by piece, and the only
        // tags are the colour spans (text.rs). If Pango refuses them all the same, it stays plain.
        let marked = crate::text::highlight(language, body, &self.accent_hex());
        if gtk::pango::parse_markup(&marked, '\0').is_ok() {
            code.set_markup(&marked);
        }
        code.add_css_class("abel-code-text");
        code.set_xalign(0.0);
        code.set_selectable(true);
        code.set_wrap(true);
        code.set_wrap_mode(gtk::pango::WrapMode::Char);
        code.set_max_width_chars(chars_for(self.text_width()));
        block.append(&top);
        block.append(&code);
        block
    }

    fn set_tag(&self, tag: Tag, detail: &str) {
        let (text, class) = match tag {
            Tag::Standby => ("Ready", None),
            Tag::OnAir => ("Working", Some("on-air")),
            Tag::NoSignal => ("No model", Some("no-signal")),
            Tag::Resting => ("Resting", Some("no-signal")),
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
        self.show_entries();
        self.stay();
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
        self.add(&self.text_label(text, "abel-note"));
    }

    /// The up and down arrows walk through what was typed before.
    fn recall(&self, older: bool) {
        let inputs = self.inputs.borrow();
        if inputs.is_empty() {
            return;
        }
        let at = picker::recalled(self.input_at.get(), older, inputs.len());
        if at.is_none() && self.input_at.get().is_none() {
            return; // from the new line to the new line: what is typed there stays
        }
        self.input_at.set(at);
        self.entry.set_text(at.map_or("", |i| inputs[i].0.as_str()));
        self.quoted.set(at.is_some_and(|i| inputs[i].1));
        self.entry.set_position(-1);
    }

    /// The same in the direct chat's own line, through what was typed there.
    fn recall_direct(&self, older: bool) {
        let typed = self.direct_inputs.borrow();
        let at = picker::recalled(self.direct_at.get(), older, typed.len());
        if at.is_none() && self.direct_at.get().is_none() {
            return; // from the new line to the new line: what is typed there stays
        }
        self.direct_at.set(at);
        self.direct_line.set_text(at.map_or("", |i| typed[i].as_str()));
        self.direct_line.set_position(-1);
    }

    /// The entry line stops being the masked field for a key (stored, cancelled, or the box closed).
    fn end_key_entry(&self) {
        if self.key_for.take().is_some() {
            self.entry.set_text("");
            self.entry.set_visibility(true);
            self.entry.set_placeholder_text(Some(ENTRY_HINT));
        }
    }

    /// Add to the direct chat's conversation and keep its newest entry in view.
    fn add_direct(&self, widget: &impl IsA<gtk::Widget>) {
        if let Some(label) = widget.dynamic_cast_ref::<gtk::Label>() {
            label.set_max_width_chars(chars_for(panel::COLUMN));
        }
        self.direct_log.append(widget);
        let mut count = 0;
        let mut child = self.direct_log.first_child();
        while let Some(entry) = child {
            count += 1;
            child = entry.next_sibling();
        }
        for _ in MAX_ENTRIES..count {
            if let Some(oldest) = self.direct_log.first_child() {
                self.direct_log.remove(&oldest);
            }
        }
    }

    /// A piece of what the model writes right now: its thinking, then its answer, growing in one card
    /// at the end of the direct conversation. The reply itself replaces the card.
    fn direct_piece(&self, kind: &str, text: &str) {
        if !matches!(kind, "thought" | "answer") {
            return; // a kind this build does not know
        }
        if self.direct_live.borrow().is_none() {
            let card = gtk::Box::new(gtk::Orientation::Vertical, 4);
            card.add_css_class("abel-live");
            let head = gtk::Label::new(None);
            head.add_css_class("abel-live-head");
            head.set_xalign(0.0);
            let thought = self.text_label("", "abel-live-text");
            let answer = self.text_label("", "abel-answer-text");
            for label in [&thought, &answer] {
                label.set_selectable(false);
                label.set_visible(false);
            }
            card.append(&head);
            card.append(&thought);
            card.append(&answer);
            self.add_direct(&card);
            *self.direct_live.borrow_mut() = Some(DirectLive { card, head, thought, answer, thinking: String::new(), saying: String::new() });
        }
        let mut live = self.direct_live.borrow_mut();
        let Some(live) = live.as_mut() else { return };
        let (kept, label) = if kind == "thought" { (&mut live.thinking, &live.thought) } else { (&mut live.saying, &live.answer) };
        if kept.len() + text.len() <= DIRECT_LIVE_BYTES {
            kept.push_str(text);
        }
        label.set_text(kept.trim_start());
        label.set_visible(!kept.trim().is_empty());
        live.head.set_text(if live.saying.trim().is_empty() { "Thinking…" } else { "Answering…" });
    }

    /// The live card goes: the reply has arrived, the conversation was cleared, or the core is gone.
    fn end_direct_live(&self) {
        if let Some(live) = self.direct_live.take() {
            if live.card.parent().is_some() {
                self.direct_log.remove(&live.card);
            }
        }
    }

    /// What the model thought before an answer, folded away under one line.
    fn thought_fold(&self, thinking: &str) -> gtk::Expander {
        let words = thinking.split_whitespace().count();
        let fold = gtk::Expander::new(Some(&format!("Thought first · {words} word{}", if words == 1 { "" } else { "s" })));
        fold.add_css_class("abel-fold");
        let lines = gtk::Box::new(gtk::Orientation::Vertical, 2);
        lines.add_css_class("abel-steps");
        lines.append(&self.text_label(thinking, "abel-step-text"));
        fold.set_child(Some(&lines));
        fold
    }

    /// An answer as a card: its words with the Markdown shown, each code block in a box of its own.
    /// (Escaped first, as every answer; if Pango still refuses the markup, plain text is shown.)
    fn answer_card(&self, text: &str) -> gtk::Box {
        let card = gtk::Box::new(gtk::Orientation::Vertical, 6);
        card.add_css_class("abel-answer");
        for piece in crate::text::parts(text) {
            match piece {
                crate::text::Part::Text(words) => {
                    let label = self.text_label(&words, "abel-answer-text");
                    let marked = crate::text::shown(&words);
                    if gtk::pango::parse_markup(&marked, '\0').is_ok() {
                        label.set_markup(&marked);
                    }
                    card.append(&label);
                }
                crate::text::Part::Code { language, body } => card.append(&self.code_block(&language, &body)),
            }
        }
        card
    }

    /// A line typed on the direct page goes to the local model itself. (A command is still a command.)
    fn typed_direct(&self, input: &str) {
        let text = input.trim();
        self.direct_at.set(None);
        if !text.is_empty() && self.direct_inputs.borrow().last().map(String::as_str) != Some(text) {
            let mut typed = self.direct_inputs.borrow_mut();
            typed.push(text.to_string());
            if typed.len() > MAX_REMEMBERED_INPUTS {
                typed.remove(0);
            }
        }
        if text.starts_with('/') {
            self.tell_body(Body::Talk(false)); // its answer is in the conversation
            return self.typed(text);
        }
        if text.is_empty() {
            return;
        }
        if self.connection.borrow().is_none() {
            return self.add_direct(&self.text_label("ABEL's core is not running, so the model cannot be reached.", "abel-note"));
        }
        let text: String = text.chars().take(protocol::MAX_TEXT_CHARS.min(8000)).collect();
        self.end_direct_live();
        self.direct_follow.set(true); // a line of your own: back to the newest entry
        self.add_direct(&self.text_label(&text, "abel-user"));
        self.send(&ToCore::DirectMessage { text });
    }

    fn typed(&self, input: &str) {
        self.typed_with(input, false);
    }

    fn typed_with(&self, input: &str, quoted: bool) {
        // A key typed into the masked field: sent to be sealed, and kept nowhere here (not in the
        // log, not in the lines the up arrow brings back).
        // (The name is taken out first: ending the entry changes that very cell, and a value still
        // being read from it there stopped the whole program. Found by the owner.)
        let key_for = self.key_for.borrow().clone();
        if let Some(name) = key_for {
            self.end_key_entry();
            match protocol::key_value(input) {
                Some(value) if self.connection.borrow().is_some() => self.send(&ToCore::KeySet { name, value }),
                Some(_) => self.note("ABEL's core is not running, so the key was not stored."),
                None => self.note("That is not a key I can store (empty, too long, or more than one line). Nothing was stored."),
            }
            return;
        }
        let text = input.trim();
        self.heard.take(); // something typed: what follows is not the answer to something said aloud
        if !text.is_empty() {
            let mut inputs = self.inputs.borrow_mut();
            match inputs.last_mut() {
                Some(last) if last.0 == text => last.1 |= quoted,
                _ => inputs.push((text.to_string(), quoted)),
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
        if text == "/attach" {
            return self.pick_image(); // the same as the "+" beside the entry
        }
        if text == "/paste" {
            // The same as Ctrl+V with a picture on the clipboard, for when the key is not at hand.
            if !self.paste_image() {
                self.note("There is no picture on the clipboard.");
            }
            return;
        }
        // Her body's own commands are carried out here; they are not the core's business.
        if let Some(body) = body_command(text) {
            self.tell_body(body);
            return;
        }
        match protocol::typed(input) {
            Typed::Nothing => {}
            Typed::Notice(text) => self.note(text),
            Typed::Send(mut message) => {
                if let ToCore::UserMessage { quoted: marked, .. } = &mut message {
                    *marked = quoted;
                }
                if self.connection.borrow().is_none() {
                    self.note("ABEL's core is not running, so nobody is there to answer.");
                    return;
                }
                if let ToCore::UserMessage { text, .. } = &message
                    && protocol::is_greeting(text)
                {
                    self.tell_body(Body::Greeting);
                }
                let pending = self.asked_bubble.take();
                // The hub's own commands, used on its page, belong to the page: its lists are not a conversation.
                let quiet = matches!(&message, ToCore::Command { text, .. } if pages::kept_off_chat(self.tab.get(), self.from_page.get(), text));
                if quiet {
                    // Numbered: its answer comes back with the number, so a typed command's answer never takes its place.
                    let ask = (self.asks.get().wrapping_add(1) & 0x7fff_ffff).max(1); // the core takes 1 to 2^31 - 1
                    self.asks.set(ask);
                    let mut waiting = self.off_chat.borrow_mut();
                    waiting.push_back((ask, pages::said_on_page(text)));
                    if waiting.len() > 16 {
                        waiting.pop_front(); // one whose answer never came
                    }
                    drop(waiting);
                    self.send(&ToCore::PageCommand { text: text.to_string(), ask });
                    return;
                } else if let ToCore::UserMessage { text, .. } | ToCore::Command { text, .. } = &message {
                    let last = |bubble: &gtk::Label| self.log.last_child().is_some_and(|child| &child == bubble.upcast_ref::<gtk::Widget>());
                    let asked = pending.as_ref().map(|bubble| (bubble.text(), last(bubble)));
                    let again = matches!(&message, ToCore::Command { menus: true, .. }) && picker::same_ask(asked.as_ref().map(|(said, last)| (said.as_str(), *last)), text);
                    let bubble = match pending.filter(|_| again) {
                        Some(bubble) => bubble,
                        None => {
                            let bubble = self.text_label(text, "abel-user");
                            bubble.set_halign(gtk::Align::End);
                            self.add(&bubble);
                            bubble
                        }
                    };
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
        if matches!(message, ToCore::Command { text, .. } if text.trim() == "/direct clear") {
            // The core forgets the direct conversation: what is shown of it goes too.
            self.end_direct_live();
            while let Some(entry) = self.direct_log.first_child() {
                self.direct_log.remove(&entry);
            }
        }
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
            // The list of all commands also has her body's own, which the core knows nothing about.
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
        self.suggest.add_css_class("abel-picker");
        let shown = picker.shown(PICKER_ROWS);
        let count = if shown.len() < picker.items().len() { format!(" · {} of {}", picker.chosen() + 1, picker.items().len()) } else { String::new() };
        let head = gtk::Label::new(Some(&format!("{}{count} · ↑↓ ENTER · ESC", picker.title())));
        head.set_xalign(0.0);
        head.add_css_class("abel-picker-head");
        self.suggest.append(&head);
        if !picker.note().is_empty() {
            let note = gtk::Label::new(Some(picker.note()));
            note.set_xalign(0.0);
            note.set_wrap(true);
            note.add_css_class("note");
            self.suggest.append(&note);
        }
        for (index, item) in picker.items().iter().enumerate().skip(shown.start).take(shown.len()) {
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
                    self.tell_body(body); // one of her body's own: carried out here, never sent
                    return;
                }
                // What was picked is a command line like a typed one: it is shown and sent as one.
                let bubble = self.text_label(&text, "abel-user");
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
        self.suggest.remove_css_class("abel-picker");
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
            text.add_css_class("abel-command");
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
        self.bubble_asks.take();
        let Some(id) = self.pending.take() else { return };
        self.asked.take();
        self.no.take();
        self.send(&ToCore::ConfirmResponse { id, approved });
        self.clear_question();
        if self.off_chat.borrow().is_empty() {
            // Asked by something done on a page: the page says how it went, the conversation is left alone.
            self.note(if approved { "You said yes." } else { "You said no." });
        }
    }

    /// She goes on without an answer: the core waited long enough and took it for a no.
    fn expired(&self) {
        if self.pending.take().is_none() {
            return; // it was answered
        }
        self.bubble_asks.take();
        self.asked.take();
        self.no.take();
        self.clear_question();
        self.note("No answer in time: taken as a no.");
        if !self.seen() {
            self.bubble(crate::bubble::Say { text: Some("No answer in time: taken as a no.".to_string()), ..Default::default() });
        }
    }

    /// The answer given in her speech bubble.
    pub fn answer_from_bubble(&self, id: &str, approved: bool) {
        if self.pending.borrow().as_deref() == Some(id) {
            self.answer(approved); // only for the question that bubble showed
        }
    }

    fn clear_question(&self) {
        while let Some(child) = self.question.first_child() {
            self.question.remove(&child);
        }
    }

    fn ask(self: &Rc<Self>, id: String, level: &str, summary: &str, details: &[(String, String)]) {
        self.clear_question();
        let card = gtk::Box::new(gtk::Orientation::Vertical, 5);
        card.add_css_class("abel-confirm");
        if level == "cloud" {
            card.add_css_class("cloud"); // this one sends something off the machine
        }
        card.append(&self.text_label(summary, "title"));
        for (key, value) in details {
            let name = self.text_label(&key.to_uppercase(), "key");
            let what = self.text_label(value, "value");
            if panel::fits_beside(key, value, self.text_width()) {
                // A short detail sits beside its name: the card is as low as it can be.
                name.set_size_request(DETAIL_NAME_WIDTH, -1);
                name.set_valign(gtk::Align::Center);
                let row = gtk::Box::new(gtk::Orientation::Horizontal, 8);
                row.append(&name);
                row.append(&what);
                card.append(&row);
            } else {
                card.append(&name);
                card.append(&what);
            }
        }
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        buttons.set_halign(gtk::Align::End);
        for (label, approved) in [(no_words(self.home.get()), false), ("Yes", true)] {
            let button = gtk::Button::with_label(label);
            button.set_focus_on_click(false);
            if approved {
                button.add_css_class("yes");
                button.set_sensitive(false); // a second click meant for the card before must not answer this one
                let yes = button.downgrade();
                glib::timeout_add_local_once(crate::bubble::YES_AFTER, move || {
                    if let Some(yes) = yes.upgrade() {
                        yes.set_sensitive(true);
                    }
                });
            } else {
                self.no.replace(Some(button.clone()));
            }
            let weak = Rc::downgrade(self);
            button.connect_clicked(move |_| {
                if let Some(chat) = weak.upgrade() {
                    chat.answer(approved);
                    if chat.home.get() == Home::Box {
                        chat.entry.grab_focus(); // in the window the typing stays where it was
                    }
                }
            });
            buttons.append(&button);
        }
        card.append(&buttons);
        self.question.append(&card);
        self.outside.set(false);
        self.pending.replace(Some(id));
        self.asked.replace(Some(Question { level: level.to_string(), summary: summary.to_string(), details: details.to_vec() }));
        self.present_question();
    }

    /// Show the open question where the user is. The card itself is in the conversation; here it is
    /// decided what brings it into view.
    fn present_question(self: &Rc<Self>) {
        let Some(Question { level, summary, details }) = self.asked.borrow().clone() else { return };
        let spoken = |chat: &Self, say: &crate::bubble::Say| {
            // So that a spoken yes or no can answer it.
            chat.bubble_asks.replace(say.ask_id.clone().map(|id| (id, say.clone())));
        };
        // Asked while answering something said aloud, the box closed: the question goes into her
        // speech bubble, short, with its two buttons (the whole card is here when the box is
        // opened). Anything that sends data off the machine is always asked here, in full.
        let lines = crate::bubble::ask_lines(&details);
        let whole = lines.last().map(String::as_str) != Some(crate::bubble::NOT_WHOLE);
        // With the box closed a question never opens it over what the user is typing: it is asked
        // on her notice card, short, with its two buttons (and a spoken yes or no after a spoken
        // request). Anything that sends data off the machine, or does not fit the card, is shown
        // in the box in full, which then comes up WITHOUT taking the keyboard.
        if level != "cloud" && whole && !self.is_open() {
            let (you, ask_id) = (self.heard.borrow().clone(), self.pending.borrow().clone());
            let say = crate::bubble::Say { you, text: Some(summary), ask: Some(lines), ask_id, ..Default::default() };
            if self.app.get().focused {
                self.tell_body(Body::Talk(false));
                if self.seen() {
                    spoken(self, &say); // only what is on the screen
                }
                return;
            }
            self.outside.set(true);
            spoken(self, &say);
            return self.bubble(say);
        }
        if self.app.get().focused && !self.is_open() {
            return self.tell_body(Body::Talk(false)); // the window unfolds the conversation; the typing stays where it is
        }
        if !self.is_open() {
            self.outside.set(true);
            self.tell_body(Body::Overlay(overlay::Event::Notice)); // she is there for it, and the box is placed by her
            self.show_without_focus();
        }
    }

    // --- what the core says ------------------------------------------------------------------------

    fn handle(self: &Rc<Self>, message: FromCore) {
        match message {
            FromCore::Hello { protocol } if protocol != protocol::VERSION => {
                self.set_tag(Tag::NoSignal, "ABEL's core speaks another version of the protocol: restart both.");
            }
            FromCore::Hello { .. } => {
                self.tell_body(Body::Online(true));
                self.quick_ok.set(true);
                self.places_asked.set(false); // another core may describe other settings
                self.changes.borrow_mut().clear(); // a new connection owes no answers
                self.send(&ToCore::QuickGet);
                // A new connection knows nothing: if something shows the readouts, ask for them again.
                self.watching.set(false);
                self.sync_watch();
                self.metering.set(false);
                self.sync_meter();
                self.set_tag(Tag::Standby, "");
                self.tell_body(Body::Mood(Mood::Idle));
                if let Some(text) = self.say_first.take() {
                    // Each line is typed and sent in turn (for trying things that take two lines,
                    // like a key and its value, without a keyboard).
                    // (A little apart, as a person would send them.)
                    for (at, line) in text.lines().enumerate() {
                        let (weak, line) = (self.me.borrow().clone(), line.to_string());
                        glib::timeout_add_local_once(std::time::Duration::from_millis(1200 * at as u64), move || {
                            if let Some(chat) = weak.upgrade() {
                                chat.typed(&line);
                            }
                        });
                    }
                }
                if let Some(text) = self.type_first.take() {
                    self.entry.set_text(&text);
                    self.entry.set_position(-1);
                }
            }
            // Shown and nothing else: these words are never sent anywhere, typed anywhere or taken for an answer.
            FromCore::Words { text } => self.show_words(text),
            FromCore::Level { source, value, over } => match source.as_str() {
                "talk" => self.tell_body(Body::Level(value, over)),
                "meter" if self.metering.get() => crate::meter::level(value),
                _ => {}
            },
            FromCore::Step { request_id, kind, text, tool, ok, ms, about, cut, reset } => self.step(&request_id, &kind, &text, &tool, ok, ms, &about, cut, reset),
            FromCore::State { value } => {
                if !matches!(value.as_str(), "thinking" | "confirm_request" | "speaking" | "listening") {
                    // She stopped without an answer (an error, a reset): the live card goes with nothing kept.
                    self.end_steps(false);
                    self.fold.take();
                }
                // While she works the small panel does not put itself away; the wait starts when she is done.
                self.busy.set(matches!(value.as_str(), "thinking" | "confirm_request" | "listening" | "speaking"));
                if self.quick_ok.get() && matches!(value.as_str(), "idle" | "resting" | "offline") {
                    self.send(&ToCore::QuickGet); // what is worth one click may have changed
                }
                self.stay();
                match value.as_str() {
                "thinking" => {
                    self.expired();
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
                }
            }
            FromCore::CommandResult { text, ask } => {
                // The command ran (it had nothing to choose after all): choices still open belong to
                // a step that is over.
                self.drop_picker();
                let first: String = text.lines().next().unwrap_or("").chars().take(200).collect();
                let waited = pages::answered(&mut self.off_chat.borrow_mut(), ask); // taken first: nothing is borrowed while the log is added to
                match waited {
                    // Asked on the hub's page: the page shows the outcome, the chat is left alone.
                    Some(said) => {
                        self.page_said.replace(if said { first } else { String::new() });
                    }
                    None => {
                        self.page_said.replace(first);
                        self.add(&self.text_label(&text, "abel-command"));
                    }
                }
                self.map_said();
                self.refresh_page();
            }
            FromCore::Menu(menu) => self.take_menu(menu),
            FromCore::Completions { typed, items } => {
                if typed == self.entry.text().as_str() && !self.picker.borrow().is_open() {
                    // An answer for something typed earlier is out of date and is dropped.
                    self.show_suggestions(protocol::merged(items, protocol::body_suggestions(&typed)));
                }
            }
            FromCore::AssistantMessage { text, source, actions, cost_usd, context_used, context_size, face, typing_ms, seconds, tokens_out, model } => {
                let facts = panel::facts_line(model.as_deref(), seconds, tokens_out, &source);
                let stepped = self.trail.borrow().as_ref().is_some_and(|(_, steps)| steps.has_tools());
                self.end_steps(true);
                if let Some(face) = face.as_deref().and_then(protocol::face_name) {
                    self.tell_body(Body::Face(face));
                }
                self.newest_chars.set(text.chars().count()); // a longer answer stays longer
                self.meter.set_text(protocol::context_short(context_used, context_size).as_deref().unwrap_or(""));
                if let (Some(used), Some(size)) = (context_used, context_size) {
                    self.context.set(Some((used, size)));
                    self.draw_vitals();
                }
                self.meter.set_tooltip_text(protocol::context_meter(context_used, context_size).as_deref());
                self.tell_body(Body::Answered(text.chars().count()));
                if let Some(you) = self.heard.take().filter(|_| !self.seen()) {
                    // The answer to something said aloud, the box closed: typed out in her bubble.
                    self.bubble(crate::bubble::Say { you: Some(you), heading: None, text: Some(text.clone()), pace: protocol::typing_pace(typing_ms), ask: None, ask_id: None, stay: false, terminal: None });
                }
                if !actions.is_empty() && !stepped {
                    // (With her steps shown, the tools are in the fold and this line would say them twice.)
                    let ran: Vec<String> = actions.iter().map(|a| format!("· {} → {}", a.tool, a.error_code.as_deref().unwrap_or(&a.outcome))).collect();
                    self.add(&self.text_label(&ran.join("\n"), "abel-tools"));
                }
                // The answer is escaped first; the only markup in it is the bold and monospace
                // that `text::markup` adds itself. If Pango still refuses it, plain text is shown.
                let pieces = crate::text::parts(&text);
                if pieces.iter().any(|piece| matches!(piece, crate::text::Part::Code { .. })) {
                    // An answer with code: the text as usual, each block in a box of its own with
                    // a button that copies exactly that block. Shown whole (not typed out).
                    let whole = gtk::Box::new(gtk::Orientation::Vertical, 6);
                    whole.add_css_class("abel-answer"); // one card: the words and the code inside it
                    for piece in pieces {
                        match piece {
                            crate::text::Part::Text(words) => {
                                let label = self.text_label(&words, "abel-answer-text");
                                let marked = crate::text::shown(&words);
                                if gtk::pango::parse_markup(&marked, '\0').is_ok() {
                                    label.set_markup(&marked);
                                }
                                whole.append(&label);
                            }
                            crate::text::Part::Code { language, body } => whole.append(&self.code_block(&language, &body)),
                        }
                    }
                    self.add(&self.with_foot(&whole, &text, &facts));
                    return self.cost_note(&source, cost_usd);
                }
                let answer = self.text_label(&text, "abel-answer");
                let marked = crate::text::shown(&text);
                let marked = gtk::pango::parse_markup(&marked, '\0').is_ok().then_some(marked);
                match protocol::typing_pace(typing_ms) {
                    // She "talks" in blips: the text is typed out in step with them, then shown whole.
                    Some(pace) => self.type_out(&answer, text.clone(), marked, pace),
                    None => {
                        if let Some(marked) = marked.as_deref() {
                            answer.set_markup(marked);
                        }
                    }
                }
                self.add(&self.with_foot(&answer, &text, &facts));
                self.cost_note(&source, cost_usd);
            }
            FromCore::ConfirmRequest { id, level, summary, details, .. } => {
                self.drop_picker();
                self.ask(id, &level, &summary, &details)
            }
            FromCore::Error { message, code, field, ask } => {
                self.drop_picker();
                // A refusal is also an answer: a command sent from a page that waited for one has it now
                // (the page says it), so the next answer is not taken for this one's.
                let waited = pages::answered(&mut self.off_chat.borrow_mut(), ask);
                if waited.is_none() {
                    self.add(&self.text_label(&message, "abel-error"));
                }
                self.page_said.replace(message.chars().take(200).collect());
                self.map_said();
                self.change_answered(false, field.as_deref(), &code); // the change that waited for this did not go through
                // The page shows what is really so, and why nothing changed. Not when asking for the
                // page is what failed: asking again would go round for ever.
                if !matches!(code.as_str(), "bad_message" | "unknown_page" | "not_available") {
                    self.refresh_page();
                }
                if let Some(you) = self.heard.take().filter(|_| !self.seen()) {
                    self.bubble(crate::bubble::Say { you: Some(you), text: Some(message.clone()), ..Default::default() });
                }
                self.tell_body(Body::Mood(Mood::Trouble));
            }
            FromCore::Attached { images } => self.show_waiting(&images),
            FromCore::Quick { items } => self.show_quick(protocol::quick_items(items)),
            FromCore::CodeSessions { line, working, waiting } => {
                self.code.set_text(&line);
                self.code.set_visible(!line.is_empty());
                self.tell_body(Body::Code(working, waiting));
            }
            FromCore::Heard { text, answer } => {
                self.tell_body(Body::Heard);
                self.show_words(text.clone()); // what was really heard takes the place of the words that formed
                // A question is open in her speech bubble: what is said now is its answer or
                // nothing. A plain yes or no that the core vouches for answers it; anything else
                // leaves it open (it is never sent on as a new request, which could not be taken
                // while the question waits).
                let asked = self.bubble_asks.borrow().clone();
                if let Some((id, say)) = asked.filter(|(id, _)| self.pending.borrow().as_deref() == Some(id.as_str())) {
                    match answer {
                        Some(approved) => {
                            self.bubble_asks.take();
                            self.answer_from_bubble(&id, approved);
                            if !self.seen() {
                                self.bubble(crate::bubble::Say { you: Some(text.trim().to_string()), ..Default::default() });
                            }
                        }
                        None if self.seen() => self.note(&format!("I heard \"{}\". Say yes or no, or click.", text.trim())),
                        None => self.bubble(crate::bubble::Say { you: Some(format!("{} (say yes or no)", text.trim())), ..say }),
                    }
                    return;
                }
                // What the user said aloud: shown and sent like a typed message, but never run as a
                // command (a misheard "slash reset" must not do anything).
                let text = text.trim();
                if text.is_empty() || text.chars().count() > protocol::MAX_TEXT_CHARS || self.connection.borrow().is_none() {
                    return;
                }
                // With the box closed the exchange is shown in her speech bubble; it is in the
                // conversation all the same.
                if !self.seen() {
                    self.heard.replace(Some(text.to_string()));
                    self.bubble(crate::bubble::Say { you: Some(text.to_string()), ..Default::default() });
                }
                if protocol::is_greeting(text) {
                    self.tell_body(Body::Greeting);
                }
                let bubble = self.text_label(&format!("\u{1F399} {text}"), "abel-user");
                bubble.set_halign(gtk::Align::End);
                self.add(&bubble);
                self.send(&ToCore::UserMessage { text: text.to_string(), spoken: true, quoted: false });
            }
            FromCore::Teach(ws) => {
                self.teach.replace(Some(ws));
                self.draw_teach();
                if self.map_on() {
                    self.send(&ToCore::MapGet); // something about a course changed: the map follows
                }
            }
            FromCore::Map(part) => {
                if let Some(map) = self.map.borrow().as_ref() {
                    map.part(part);
                }
            }
            FromCore::TeachPiece { session, text } => {
                if self.tab.get() == Tab::Courses {
                    crate::lesson::piece(session, &text);
                }
            }
            FromCore::TeachProgress(now) => {
                // Kept with what is known of the course (a redraw shows it too), and shown in place.
                if let Some(course) = self.teach.borrow_mut().as_mut().and_then(|ws| ws.open.as_mut()).filter(|course| course.id == now.course) {
                    course.stage = now.stage.clone();
                    course.elapsed = now.elapsed;
                    course.progress = Some(now.clone());
                } else {
                    return;
                }
                if self.tab.get() == Tab::Courses {
                    crate::teach::progress(&now);
                }
            }
            FromCore::TeachReady { text } => {
                // With the workspace on screen it already shows the plan; otherwise she says so.
                if !(self.tab.get() == Tab::Courses && self.app.get().open) {
                    self.handle(FromCore::Notice { text, title: Some("Courses".to_string()), terminal: None });
                }
            }
            FromCore::Notice { text, title, terminal } => {
                // Shown as it came (plain text, no markup), under its heading. The body is told
                // first, so that she comes over before the box opens beside her.
                self.tell_body(Body::Notice);
                self.newest_chars.set(text.chars().count());
                self.drop_picker();
                let shown_heading = title.unwrap_or_else(|| "Notice".to_string());
                let heading = gtk::Label::new(Some(&shown_heading.to_uppercase()));
                heading.set_xalign(0.0);
                heading.add_css_class("key");
                let card = gtk::Box::new(gtk::Orientation::Vertical, 2);
                card.add_css_class("abel-notice");
                card.append(&heading);
                card.append(&self.text_label(&text, "abel-notice-text"));
                if let Some(id) = terminal.clone() {
                    let show = crate::desk_list::flat("Show it", "Go to its terminal");
                    show.add_css_class("on");
                    show.set_halign(gtk::Align::Start);
                    show.set_margin_top(4);
                    let (weak, gone) = (self.me.borrow().clone(), card.downgrade());
                    show.connect_clicked(move |_| {
                        if let Some(chat) = weak.upgrade() {
                            chat.tell_body(Body::Terminal(id.clone()));
                            if let Some(card) = gone.upgrade().filter(|card| card.parent().as_ref() == Some(chat.log.upcast_ref())) {
                                chat.log.remove(&card); // looked at: it has been said
                            }
                        }
                    });
                    card.append(&show);
                    let older = self.notices.borrow_mut().insert(terminal.clone().unwrap_or_default(), card.clone());
                    if let Some(older) = older.filter(|older| older.parent().as_ref() == Some(self.log.upcast_ref())) {
                        self.log.remove(&older); // the newest about this terminal says it all
                    }
                }
                self.add(&card);
                if !self.seen() && self.pending.borrow().is_some() && !self.app.get().focused {
                    self.show_without_focus(); // a question waits on her card: it must not be covered, so the box takes both (and no keyboard)
                } else if !self.seen() {
                    // Said in her speech bubble; the card is in the conversation for later.
                    self.bubble(crate::bubble::Say { heading: Some(shown_heading), text: Some(text), stay: true, terminal, ..Default::default() }); // a notice stays until she is put away
                }
                self.scroll_down();
            }
            FromCore::Page { page, blocks } => {
                if page == Tab::Server.name() {
                    self.page_asked.set(None);
                }
                if let Some(tab) = crate::palette::WITH_SETTINGS.into_iter().find(|tab| tab.name() == page) {
                    // What the palette lists of this page: as the page says now.
                    let mut known = self.known.borrow_mut();
                    known.retain(|place| place.tab != tab || place.field.is_none());
                    known.extend(crate::palette::settings(tab, &blocks));
                    drop(known);
                    let was = self.listed.borrow().get(self.place_chosen.get()).copied();
                    self.list_places();
                    // The list may have grown under the user's hand: what they had chosen stays chosen.
                    let again = was.and_then(|at| self.listed.borrow().iter().position(|&listed| listed == at));
                    if let Some(line) = again {
                        self.choose_place(line);
                    }
                }
                self.draw_page(&page, &blocks);
            }
            FromCore::DirectPiece { kind, text } => self.direct_piece(&kind, &text),
            FromCore::DirectReply { text, ok, thinking } => {
                self.end_direct_live();
                if !thinking.trim().is_empty() {
                    // What the model thought first: folded under one line, plain text.
                    self.add_direct(&self.thought_fold(thinking.trim()));
                }
                if ok {
                    self.add_direct(&self.answer_card(&text));
                } else {
                    self.add_direct(&self.text_label(&text, "abel-error")); // plain text, as sent
                }
                if self.tab.get() == Tab::Direct {
                    self.refresh_page(); // the page counts the turns
                }
            }
            // `abel panel` and `abel app` ask for the same: the window. A question that is open goes
            // where the conversation goes, so nothing of this answers it.
            FromCore::Panel { action } => match action.as_str() {
                "toggle" => self.tell_body(Body::App(None)),
                "open" => self.tell_body(Body::App(Some(app_rules::key(App { focused: false, ..self.app.get() })))),
                "close" => self.tell_body(Body::App(Some(app_rules::Key::Leave))),
                _ => {} // a word this avatar does not know: nothing happens
            },
            FromCore::Status(status) => {
                self.tell_body(Body::Load(status.load()));
                self.status.replace(status);
                self.draw_vitals();
            }
            FromCore::Overlay { action } => {
                let event = match action.as_str() {
                    "toggle" => overlay::Event::Toggle,
                    "show" => overlay::Event::Show,
                    "hide" => overlay::Event::Hide,
                    "chat" => overlay::Event::Chat,
                    "app" => return self.tell_body(Body::App(None)),
                    _ => return, // a word this avatar does not know: nothing happens
                };
                self.tell_body(Body::Overlay(event));
            }
            FromCore::Brain { name, colour } => {
                self.show_brain(&name, overlay::Colour::named(&colour));
                self.tell_body(Body::Colour(overlay::Colour::named(&colour)));
            }
            FromCore::Word => self.tell_body(Body::Word),
            FromCore::SettingsDone { field, ok } => {
                if let Some(name) = field.strip_prefix("keys.").filter(|_| ok) {
                    self.note(&format!("Key {name}: stored."));
                }
                if field.starts_with("keys.") {
                    self.page_said.replace(String::new());
                } else {
                    self.change_answered(ok, Some(&field), "");
                }
                self.refresh_page();
            }
            FromCore::ResetDone => {
                self.heard.take();
                self.off_chat.borrow_mut().clear();
                while let Some(child) = self.log.first_child() {
                    self.log.remove(&child);
                }
                self.meter.set_text("");
                self.context.set(None);
                self.draw_vitals();
                self.note("Conversation forgotten.");
            }
        }
    }

    // --- the connection ------------------------------------------------------------------------

    fn connect(self: &Rc<Self>) {
        let Some(path) = socket_path().filter(|p| p.exists()) else {
            self.lost("ABEL's core is not running.");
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
                Err(_) => chat.lost("ABEL's core is not answering."),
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
                _ => chat.lost("ABEL's core went away."),
            }
        });
    }

    /// No core: say so, drop what was open, and look again in a few seconds.
    fn lost(self: &Rc<Self>, why: &str) {
        // Whatever she was showing of a request belongs to a core that is gone: it must not end up
        // folded under the next answer.
        self.end_steps(false);
        self.fold.take();
        self.page_asked.set(None);
        self.off_chat.borrow_mut().clear();
        self.end_direct_live(); // nothing more of that answer will come
        self.quick_ok.set(false);
        self.show_quick(Vec::new());
        self.changes.borrow_mut().clear(); // nothing that was waiting for an answer will get one
        self.saved.take();
        self.connection.replace(None);
        self.tell_body(Body::Online(false));
        self.heard.take();
        self.busy.set(false);
        self.end_key_entry();
        self.drop_picker();
        self.asked.take();
        self.no.take();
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
