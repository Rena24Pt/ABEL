//! The messages between the avatar and the core (see `docs/ipc-protocol.md`, version 27).
//!
//! One JSON object per line. The avatar shows what the core sends and passes on what the user
//! typed or clicked; it decides nothing. Everything here is plain data and is unit tested.

use serde::{Deserialize, Serialize};

/// The protocol version this avatar speaks.
pub const VERSION: u32 = 27;
/// The longest API key the core accepts.
pub const MAX_KEY_CHARS: usize = 512;
/// The longest typed text a request for suggestions may carry.
pub const MAX_TYPED_CHARS: usize = 200;
/// The longest text the core accepts in one message.
pub const MAX_TEXT_CHARS: usize = 4000;

/// A tool call that really ran, as the core recorded it.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Action {
    pub tool: String,
    pub outcome: String,
    #[serde(default)]
    pub error_code: Option<String>,
}

/// Something the user could type next: the full text, and a short note about it.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Suggestion {
    pub text: String,
    #[serde(default)]
    pub note: String,
}

/// One row of a menu: a label, a short detail, and what choosing it does. The core writes exactly
/// one of `run`, `more` and `fill`.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct MenuItem {
    pub label: String,
    #[serde(default)]
    pub detail: String,
    #[serde(default)]
    pub run: Option<String>,
    #[serde(default)]
    pub more: Option<String>,
    #[serde(default)]
    pub fill: Option<String>,
}

/// How many quick actions are shown at most.
pub const MAX_QUICK: usize = 4;

/// The quick actions that can be shown: those with a name that run a command or fill the entry
/// line, the first few.
pub fn quick_items(items: Vec<MenuItem>) -> Vec<MenuItem> {
    items.into_iter().filter(|item| !item.label.trim().is_empty() && (item.run.is_some() || item.fill.is_some())).take(MAX_QUICK).collect()
}

/// What choosing a menu row does.
#[derive(Debug, Clone, PartialEq)]
pub enum Step {
    /// A complete command: send it to be run.
    Run(String),
    /// A partial command: ask for its menu.
    More(String),
    /// Text for the entry line; the user types the rest.
    Fill(String),
    /// A row that is not exactly one of those: it does nothing (never guessed at).
    Nothing,
}

impl MenuItem {
    pub fn step(&self) -> Step {
        match (&self.run, &self.more, &self.fill) {
            (Some(text), None, None) => Step::Run(text.clone()),
            (None, Some(text), None) => Step::More(text.clone()),
            (None, None, Some(text)) => Step::Fill(text.clone()),
            _ => Step::Nothing,
        }
    }
}

/// The choices a command still needs, as the core sent them.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Menu {
    /// The command this menu answers (the field is called `for` on the wire).
    #[serde(rename = "for")]
    pub typed: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub items: Vec<MenuItem>,
}

/// What the core sends.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum FromCore {
    Hello {
        protocol: u32,
    },
    State {
        value: String,
    },
    AssistantMessage {
        text: String,
        #[serde(default)]
        source: String,
        #[serde(default)]
        actions: Vec<Action>,
        #[serde(default)]
        cost_usd: Option<f64>,
        /// How many tokens the model's context held after this answer, and how many it can hold.
        #[serde(default)]
        context_used: Option<u64>,
        #[serde(default)]
        context_size: Option<u64>,
        /// The expression she chose for this answer (see `face_name`).
        #[serde(default)]
        face: Option<String>,
        /// She "talks" in blips for this answer: type the text out, one character every this many
        /// milliseconds, so that letters and sound go together. Absent: show it at once.
        #[serde(default)]
        typing_ms: Option<f64>,
        /// How long the model worked on it, how many tokens it wrote, and which model it was.
        #[serde(default)]
        seconds: Option<f64>,
        #[serde(default)]
        tokens_out: Option<u32>,
        #[serde(default)]
        model: Option<String>,
    },
    /// One step of the request she is working on: a piece of her thinking (`kind` "thought", `text`
    /// to append) or a tool that just ran (`kind` "tool": its name, whether it worked, how long it
    /// took and what may be shown of its arguments). `cut`: no more thinking follows, it was too long.
    Step {
        #[serde(default)]
        request_id: String,
        kind: String,
        #[serde(default)]
        text: String,
        #[serde(default)]
        tool: String,
        #[serde(default)]
        ok: bool,
        #[serde(default)]
        ms: u64,
        #[serde(default)]
        about: String,
        #[serde(default)]
        cut: bool,
        /// With kind "answer": what was shown of the answer so far is taken away again.
        #[serde(default)]
        reset: bool,
    },
    /// How loud the microphone is (0 to 1 along a meter): while a request is listened to (`source`
    /// "talk": what is not speech comes as 0; `over` when the microphone has closed), and while the
    /// Voice page shows its meter ("meter": as it is).
    Level {
        source: String,
        value: f32,
        #[serde(default)]
        over: bool,
    },
    /// The words made out so far while the user speaks: shown in the listening pill and nowhere
    /// else. They are not what she is asked: that comes as `heard` when the user has stopped.
    Words {
        text: String,
    },
    /// The few commands worth one click right now, for the row above the entry line.
    Quick {
        #[serde(default)]
        items: Vec<MenuItem>,
    },
    /// The choices a command still needs: answered to a command sent with `menus`.
    Menu(Menu),
    /// What one of ABEL's own commands had to say.
    CommandResult {
        text: String,
        /// The number of the page's command it answers (none for a typed one).
        #[serde(default)]
        ask: Option<u32>,
    },
    /// Suggestions for the text `typed` (the field is called `for` on the wire).
    Completions {
        #[serde(rename = "for")]
        typed: String,
        #[serde(default)]
        items: Vec<Suggestion>,
    },
    ConfirmRequest {
        id: String,
        #[serde(default)]
        action: String,
        #[serde(default)]
        level: String,
        summary: String,
        #[serde(default)]
        details: Vec<(String, String)>,
    },
    Error {
        code: String,
        message: String,
        /// The setting it is about, when it answers a change of one.
        #[serde(default)]
        field: Option<String>,
        /// The number of the page's command it answers.
        #[serde(default)]
        ask: Option<u32>,
    },
    ResetDone,
    /// The user asked for the panel (`abel panel`, bound to a key): "toggle", "open" or "close".
    Panel {
        action: String,
    },
    /// The readouts for the panel's studio, sent while the avatar watches.
    Status(crate::panel::Status),
    /// `abel show`, `abel hide`, `abel chat`: "toggle", "show", "hide" or "chat".
    Overlay {
        action: String,
    },
    /// The brain that answers now: its name, her colour for it ("green", "blue", "red"), and "local" or "cloud".
    Brain {
        #[serde(default)]
        name: String,
        #[serde(default)]
        colour: String,
    },
    /// One word of her answer is being spoken right now.
    Word,
    /// The images that wait to go with the user's next message (an empty list: none).
    Attached {
        #[serde(default)]
        images: Vec<Waiting>,
    },
    /// One of the panel's pages (see pages.rs): blocks of text, rows with buttons, and setting fields.
    Page {
        page: String,
        #[serde(default)]
        blocks: Vec<Block>,
    },
    /// A piece of what the local model writes in the direct chat, while it writes: `kind` is
    /// "thought" or "answer". Shown until the reply itself arrives.
    DirectPiece {
        #[serde(default)]
        kind: String,
        text: String,
    },
    /// The local model's answer in the direct chat (`ok` false: why there is none, in plain words).
    DirectReply {
        text: String,
        #[serde(default)]
        ok: bool,
        /// What a thinking model reasoned before answering (may be empty).
        #[serde(default)]
        thinking: String,
    },
    /// One setting was changed, or a key stored (`field` is then `keys.NAME`).
    SettingsDone {
        field: String,
        #[serde(default)]
        ok: bool,
    },
    /// Coding agents at work elsewhere on this PC (Claude Code, Codex), as they report themselves:
    /// one line to show, and how many are working and how many wait for the user.
    CodeSessions {
        #[serde(default)]
        line: String,
        #[serde(default)]
        working: u32,
        #[serde(default)]
        waiting: u32,
    },
    /// What the voice service heard the user say: it goes into the chat as if it had been typed.
    Heard {
        text: String,
        /// Set by the core when this was a plain yes or no, said after the user's own key and
        /// reported by the voice service itself: it may answer the question her bubble shows.
        #[serde(default)]
        answer: Option<bool>,
    },
    /// Something one of the user's scripts (or a reminder) wants said: shown, never answered.
    /// The teaching workspace as it stands (see teach.rs).
    Teach(Box<crate::teach::Workspace>),
    /// The knowledge map, a course to a message.
    Map(crate::map::Part),
    /// More of the turn she is writing in a course session: shown in place.
    TeachPiece { session: u64, #[serde(default)] text: String },
    /// What has arrived of a plan being written: shown in place, never a redraw.
    TeachProgress(crate::teach::Progress),
    /// A plan she was asked for is ready: said when the workspace is not what is on screen.
    TeachReady {
        text: String,
    },
    Notice {
        text: String,
        #[serde(default)]
        title: Option<String>,
        /// The agent's terminal it is about.
        #[serde(default)]
        terminal: Option<String>,
    },
}

/// Read one line from the core. None for anything this avatar does not understand: it is skipped,
/// never guessed at.
pub fn parse(line: &str) -> Option<FromCore> {
    serde_json::from_str(line).ok()
}

/// An image that waits to go with the next message.
#[derive(Debug, Clone, PartialEq, Deserialize, Default)]
pub struct Waiting {
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub kb: u64,
}

/// The largest image that is sent on at all (the core has the same limit and checks it again).
pub const MAX_IMAGE_BYTES: usize = 5 * 1024 * 1024;
/// How many bytes of an image go in one part (as base64 it stays well under a line's limit).
pub const IMAGE_PART_BYTES: usize = 30_000;

/// An image as the parts that are sent, each encoded by itself. None when it is empty or too big.
pub fn image_parts(id: &str, image: &[u8]) -> Option<Vec<ToCore>> {
    if image.is_empty() || image.len() > MAX_IMAGE_BYTES {
        return None;
    }
    let pieces: Vec<&[u8]> = image.chunks(IMAGE_PART_BYTES).collect();
    let count = pieces.len();
    Some(pieces.into_iter().enumerate().map(|(index, piece)| ToCore::AttachPart { id: id.to_string(), index: index as u32, last: index + 1 == count, data: gtk4::glib::base64_encode(piece).to_string() }).collect())
}

/// A button on a page: a command line the avatar sends as the user's own command.
#[derive(Debug, Clone, PartialEq, Deserialize, Default)]
pub struct PageAction {
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub run: String,
    /// Pressed twice before it is sent.
    #[serde(default)]
    pub sure: bool,
    /// Not a command: the page is asked for again with this filter.
    #[serde(default)]
    pub show: Option<String>,
    /// The one of several that holds now.
    #[serde(default)]
    pub on: bool,
    /// How it is drawn when the core says so: "primary", "quiet" or "danger"; otherwise `pages::kind_of` decides.
    #[serde(default)]
    pub kind: String,
}

#[derive(Debug, Clone, PartialEq, Deserialize, Default)]
pub struct Row {
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub actions: Vec<PageAction>,
    #[serde(default)]
    pub tone: String,
    /// A time of day, before the text.
    #[serde(default)]
    pub when: String,
    /// A small light before the text: "green", "blue", "violet", "white", "amber" or "off".
    #[serde(default)]
    pub mark: String,
    /// How it ended, at the right.
    #[serde(default)]
    pub result: String,
    /// Details, shown when the row is clicked.
    #[serde(default)]
    pub more: String,
    /// Keys to press, as key caps at the right.
    #[serde(default)]
    pub keys: Vec<String>,
    /// A picture before the text (icons.rs; one that is not known is left out).
    #[serde(default)]
    pub icon: String,
    /// What a click on the row does. Its `actions` are then in a menu.
    #[serde(default)]
    pub press: Option<PageAction>,
}

/// One setting as a page shows it. `value` is whatever the core says it is now.
#[derive(Debug, Clone, PartialEq, Deserialize, Default)]
pub struct Field {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub value: serde_json::Value,
    #[serde(default)]
    pub choices: Vec<String>,
    #[serde(default)]
    pub help: String,
    #[serde(default)]
    pub asks: String,
    /// How the core wants it drawn (see `pages::control_of`); empty from an older core.
    #[serde(default)]
    pub control: String,
    #[serde(default)]
    pub min: Option<f64>,
    #[serde(default)]
    pub max: Option<f64>,
    #[serde(default)]
    pub step: Option<f64>,
    #[serde(default)]
    pub unit: String,
    #[serde(default)]
    pub options: Vec<PickOption>,
    #[serde(default)]
    pub badges: Vec<String>,
    /// Nothing is set: `value` is only where the control rests.
    #[serde(default)]
    pub unset: bool,
    /// It can be handed back, by sending the value "default".
    #[serde(default)]
    pub resets: bool,
    /// What the setting does, at more length: shown when the pointer rests on its "?".
    #[serde(default)]
    pub explain: String,
    /// "folder" or "file" for a setting that names a place on this machine: the file window is offered.
    #[serde(default)]
    pub choose: String,
}

/// One choice of a field that is picked from cards.
#[derive(Debug, Clone, PartialEq, Deserialize, Default)]
pub struct PickOption {
    #[serde(default)]
    pub value: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub help: String,
    /// "out": choosing it sends data off this machine.
    #[serde(default)]
    pub tone: String,
}

/// A number drawn as a ring.
#[derive(Debug, Clone, PartialEq, Deserialize, Default)]
pub struct Stat {
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub percent: u8,
}

/// One thing among several of its kind, shown as a card (a brain).
#[derive(Debug, Clone, PartialEq, Deserialize, Default)]
pub struct Card {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub sub: String,
    #[serde(default)]
    pub colour: String,
    #[serde(default)]
    pub badges: Vec<String>,
    #[serde(default)]
    pub stat: Option<Stat>,
    #[serde(default)]
    pub actions: Vec<PageAction>,
    #[serde(default)]
    pub current: bool,
    /// The heading it is listed under.
    #[serde(default)]
    pub group: String,
}

#[derive(Debug, Clone, PartialEq, Deserialize, Default)]
pub struct Block {
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub tone: String,
    #[serde(default)]
    pub rows: Vec<Row>,
    #[serde(default)]
    pub fields: Vec<Field>,
    #[serde(default)]
    pub entry: Option<PageAction>,
    /// Shown closed, as its title and `summary`, until the user opens it.
    #[serde(default)]
    pub folded: bool,
    #[serde(default)]
    pub summary: String,
    /// How much of a row its tile takes: "wide", "major" or "minor".
    #[serde(default)]
    pub layout: String,
    /// Shown only while the card with this id is the chosen one.
    #[serde(default)]
    pub of: String,
    /// How it is drawn when not as a plain tile: "list", "stats", "filters", "timeline", "chips",
    /// "bar" (one line above a conversation), "side" (in the drawer, not on the page), "map" or "chart" (pictures of `numbers`).
    #[serde(default)]
    pub look: String,
    #[serde(default)]
    pub help: String,
    #[serde(default)]
    pub cards: Vec<Card>,
    /// What a "map" or a "chart" draws (see figures.rs).
    #[serde(default)]
    pub numbers: Vec<Vec<f32>>,
    #[serde(default)]
    pub icon: String,
    /// What can be done with all of it, in a menu beside its title.
    #[serde(default)]
    pub menu: Vec<PageAction>,
}

/// What the avatar sends.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum ToCore {
    UserMessage {
        text: String,
        /// Said aloud and heard by the voice service, not typed: the answer may be spoken too.
        #[serde(skip_serializing_if = "std::ops::Not::not")]
        spoken: bool,
        /// It holds text off a terminal's screen, which is not the user's own words.
        #[serde(skip_serializing_if = "std::ops::Not::not")]
        quoted: bool,
    },
    ConfirmResponse { id: String, approved: bool },
    Reset,
    /// One of ABEL's own commands ("/load ..."). The core runs it; it never goes to a model.
    /// With `menus`, a command that still needs a choice is answered with a menu instead of run.
    Command {
        text: String,
        #[serde(skip_serializing_if = "std::ops::Not::not")]
        menus: bool,
    },
    /// A command sent by a page's button, numbered: its answer carries the number back, and so finds its page.
    #[serde(rename = "command")]
    PageCommand { text: String, ask: u32 },
    /// The full panel is open (or closed again): send the readouts meanwhile.
    Watch { on: bool },
    /// The Voice page shows the microphone's meter (or stopped): send the levels meanwhile.
    Meter { on: bool },
    /// An API key typed into the masked field. The core seals it; it is never shown or sent back.
    KeySet { name: String, value: String },
    /// "This is what is typed so far: what could it become?"
    Complete { text: String },
    /// A line for the direct chat: to the local model as it is, with nothing of hers added.
    DirectMessage { text: String },
    /// Which quick actions to offer right now (reading only).
    QuickGet,
    /// How the courses stand (reading only).
    TeachGet,
    /// Every course's steps and records, for the knowledge map (reading only).
    MapGet,
    /// The new-course dialog, filled in.
    /// The owner's answer in a course session, or that they do not know.
    TeachAnswer { text: String, dont_know: bool },
    TeachNew {
        title: String,
        goal: String,
        language: String,
        paths: Vec<String>,
        plan: bool,
    },
    /// One of the panel's pages, as it is now (reading only).
    PageGet {
        page: String,
        #[serde(skip_serializing_if = "String::is_empty")]
        filter: String,
    },
    /// One part of an image pasted into the chat (a line carries only so much): the core puts the
    /// parts together, checks that it is an image, and keeps it for the next message.
    AttachPart { id: String, index: u32, last: bool, data: String },
    /// The user changed one setting on a page. The core decides whether a card comes first.
    SettingsSet { field: String, value: serde_json::Value },
}

impl ToCore {
    /// The message as one line, newline included. JSON escapes line breaks inside texts, so a
    /// message is always exactly one line.
    pub fn line(&self) -> String {
        let mut line = serde_json::to_string(self).unwrap_or_default();
        line.push('\n');
        line
    }
}

/// The request for suggestions for this entry text, if it is worth asking: only while a command is
/// being typed, and never with a long text.
pub fn suggestions_for(entry: &str) -> Option<ToCore> {
    (entry.starts_with('/') && entry.chars().count() <= MAX_TYPED_CHARS).then(|| ToCore::Complete { text: entry.to_string() })
}

/// Commands the avatar carries out itself, because they are about her body, not her brain:
/// (what is typed, what it does). They never leave the avatar.
pub const BODY_COMMANDS: [(&str, &str); 3] = [
    ("/hide", "put her away; her key, or a notice, brings her back"),
    ("/corner", "move her to the other top corner of the screen"),
    ("/motion", "less motion (no fades, a still figure), or full motion again"),
];

/// The avatar's own commands that what is typed so far could become.
pub fn body_suggestions(entry: &str) -> Vec<Suggestion> {
    if !entry.starts_with('/') || entry.contains(' ') {
        return Vec::new();
    }
    BODY_COMMANDS.iter().filter(|(name, _)| name.starts_with(entry)).map(|(name, what)| Suggestion { text: name.to_string(), note: what.to_string() }).collect()
}

/// The core's suggestions followed by the avatar's own, without repeats.
pub fn merged(core: Vec<Suggestion>, own: Vec<Suggestion>) -> Vec<Suggestion> {
    let mut all = core;
    for item in own {
        if !all.iter().any(|have| have.text == item.text) {
            all.push(item);
        }
    }
    all
}

/// "context 22%" for the header; None when the core did not say. The full numbers go in the tooltip.
pub fn context_short(used: Option<u64>, size: Option<u64>) -> Option<String> {
    match (used?, size) {
        (used, Some(size)) if size > 0 => Some(format!("context {}%", used * 100 / size)),
        (used, _) => Some(format!("context {:.1}k", used as f64 / 1000.0)),
    }
}

/// "6.7k of 32k" for the context meter; None when the core did not say.
pub fn context_meter(used: Option<u64>, size: Option<u64>) -> Option<String> {
    let short = |n: u64| if n >= 1000 { format!("{:.1}k", n as f64 / 1000.0) } else { n.to_string() };
    match (used?, size) {
        (used, Some(size)) if size > 0 => Some(format!("context {} of {} ({}%)", short(used), short(size), used * 100 / size)),
        (used, _) => Some(format!("context {}", short(used))),
    }
}

/// What the user typed in the chat box, turned into what to do with it.
#[derive(Debug, PartialEq)]
pub enum Typed {
    /// Send this to the core.
    Send(ToCore),
    /// Do not send; tell the user this instead.
    Notice(&'static str),
    /// Nothing was typed.
    Nothing,
}

/// The pace for typing an answer out, if the core gave a usable one: between 1 ms and 200 ms a
/// character (anything else, and the answer is simply shown at once).
pub fn typing_pace(typing_ms: Option<f64>) -> Option<f64> {
    typing_ms.filter(|ms| ms.is_finite() && (1.0..=200.0).contains(ms))
}

/// How many characters of an answer are shown `elapsed_ms` after typing began.
pub fn typed_so_far(elapsed_ms: f64, pace_ms: f64, total: usize) -> usize {
    if pace_ms <= 0.0 || !elapsed_ms.is_finite() {
        return total;
    }
    ((elapsed_ms.max(0.0) / pace_ms) as usize + 1).min(total)
}

/// The expressions a reply may be tagged with (the names of Mr. Kiri's face drawings; ABEL's orb draws none).
pub const FACES: [&str; 15] = [
    "neutral", "smirk", "smirk_alt", "curious", "skeptical", "laugh", "laugh_hard", "laugh_wink", "smug_wink", "surprised", "annoyed",
    "sad", "tired", "bored", "playful",
];

/// A face named by the core, if it is one of her: the name becomes a file name, so nothing else
/// is ever accepted, whatever the core (or the model behind it) sent.
pub fn face_name(name: &str) -> Option<&'static str> {
    FACES.iter().copied().find(|known| *known == name)
}

/// Is this message a greeting ("hi", "hello there", "good morning Abel")? She waves back.
pub fn is_greeting(text: &str) -> bool {
    let lower = text.to_lowercase();
    let words: Vec<&str> = lower.split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).collect();
    let hello = match words.as_slice() {
        ["hi" | "hello" | "hey" | "hiya" | "yo" | "howdy" | "greetings", ..] => 1,
        ["good", "morning" | "afternoon" | "evening", ..] => 2,
        _ => return false,
    };
    // A greeting and little else: "hey, find my notes on TLS" is a request, not a hello.
    words[hello..].iter().all(|w| matches!(*w, "there" | "abel" | "again" | "buddy" | "friend")) && words.len() <= hello + 3
}

/// The key name in `/brain key NAME`, if that is what was typed. The avatar handles this command
/// itself: the next line typed is the key, entered in a masked field, and never an ordinary message.
pub fn key_command(entry: &str) -> Option<String> {
    let mut words = entry.split_whitespace();
    if (words.next(), words.next()) != (Some("/brain"), Some("key")) {
        return None;
    }
    let (name, nothing_more) = (words.next()?, words.next().is_none());
    let mut chars = name.chars();
    let starts_right = chars.next().is_some_and(|c| c.is_ascii_lowercase());
    let rest_right = chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-');
    (nothing_more && starts_right && rest_right && name.len() <= 32).then(|| name.to_string())
}

/// What was typed into the masked field, as the key to store: one line of plain characters, not
/// empty and not longer than the core accepts. None: nothing is sent.
pub fn key_value(typed: &str) -> Option<String> {
    let key = typed.trim();
    (!key.is_empty() && key.chars().count() <= MAX_KEY_CHARS && !key.chars().any(char::is_control)).then(|| key.to_string())
}

pub fn typed(input: &str) -> Typed {
    let text = input.trim();
    if text.is_empty() {
        return Typed::Nothing;
    }
    if text == "/reset" || text == "/clear" {
        // Both wipe the chat and start a conversation with an empty context.
        return Typed::Send(ToCore::Reset);
    }
    if text.chars().count() > MAX_TEXT_CHARS {
        return Typed::Notice("That message is too long.");
    }
    if text.starts_with('/') {
        // A command is sent as a command: the core runs it itself and never shows it to a model.
        // Typed commands ask for their menu: one that still needs a choice comes back as choices.
        return Typed::Send(ToCore::Command { text: text.to_string(), menus: true });
    }
    Typed::Send(ToCore::UserMessage { text: text.to_string(), spoken: false, quoted: false })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_answer_is_typed_out_at_the_pace_the_core_gives() {
        let with = parse(r#"{"type": "assistant_message", "text": "x", "typing_ms": 42.0}"#);
        assert!(matches!(with, Some(FromCore::AssistantMessage { typing_ms: Some(ms), .. }) if ms == 42.0));
        assert!(matches!(parse(r#"{"type": "assistant_message", "text": "x"}"#), Some(FromCore::AssistantMessage { typing_ms: None, .. })));
        assert_eq!(typing_pace(Some(42.0)), Some(42.0));
        for bad in [None, Some(0.0), Some(-3.0), Some(5000.0), Some(f64::NAN), Some(f64::INFINITY)] {
            assert_eq!(typing_pace(bad), None, "{bad:?}");
        }
        // One character at once, then one more every 42 ms, never more than there are.
        assert_eq!(typed_so_far(0.0, 42.0, 10), 1);
        assert_eq!(typed_so_far(41.0, 42.0, 10), 1);
        assert_eq!(typed_so_far(42.0, 42.0, 10), 2);
        assert_eq!(typed_so_far(300.0, 42.0, 10), 8);
        assert_eq!(typed_so_far(99_999.0, 42.0, 10), 10);
        assert_eq!(typed_so_far(-5.0, 42.0, 10), 1);
        assert_eq!(typed_so_far(10.0, 0.0, 10), 10); // a pace that makes no sense: all of it
        assert_eq!(typed_so_far(0.0, 42.0, 0), 0);
    }

    #[test]
    fn only_his_own_faces_are_accepted_by_name() {
        assert_eq!(face_name("smug_wink"), Some("smug_wink"));
        for bad in ["", "grin", "Smirk", "smirk.png", "../smirk", "smirk/../../x", "smirk\0", " smirk"] {
            assert_eq!(face_name(bad), None, "{bad:?}");
        }
        let with = parse(r#"{"type": "assistant_message", "text": "x", "face": "laugh"}"#);
        assert!(matches!(with, Some(FromCore::AssistantMessage { face: Some(ref f), .. }) if f == "laugh"));
        let without = parse(r#"{"type": "assistant_message", "text": "x", "face": null}"#);
        assert!(matches!(without, Some(FromCore::AssistantMessage { face: None, .. })));
    }

    #[test]
    fn a_menu_is_read_and_each_item_is_one_step() {
        let line = r#"{"type":"menu","for":"/rest","title":"REST","note":"awake","items":[
            {"label":"rest now","detail":"","run":"/rest on"},{"label":"x","more":"/a"},{"label":"y","fill":"/b "},
            {"label":"both","run":"/a","more":"/b"},{"label":"none"}]}"#;
        let Some(FromCore::Menu(menu)) = parse(&line.replace('\n', " ")) else { panic!("not read as a menu") };
        assert_eq!((menu.typed.as_str(), menu.title.as_str(), menu.note.as_str()), ("/rest", "REST", "awake"));
        let steps: Vec<Step> = menu.items.iter().map(MenuItem::step).collect();
        assert_eq!(steps, vec![Step::Run("/rest on".into()), Step::More("/a".into()), Step::Fill("/b ".into()), Step::Nothing, Step::Nothing]);
        assert_eq!(parse(r#"{"type":"menu","for":"/x"}"#), Some(FromCore::Menu(Menu { typed: "/x".into(), title: String::new(), note: String::new(), items: vec![] })));
        assert_eq!(parse(r#"{"type":"menu","title":"no for"}"#), None);
    }

    #[test]
    fn a_typed_command_asks_for_its_menu_and_a_picked_one_does_not() {
        assert_eq!(typed("/model"), Typed::Send(ToCore::Command { text: "/model".into(), menus: true }));
        assert_eq!(typed("/"), Typed::Send(ToCore::Command { text: "/".into(), menus: true }));
        assert_eq!(ToCore::Command { text: "/model".into(), menus: true }.line(), "{\"type\":\"command\",\"text\":\"/model\",\"menus\":true}\n");
        assert_eq!(ToCore::Command { text: "/model x".into(), menus: false }.line(), "{\"type\":\"command\",\"text\":\"/model x\"}\n");
        assert_eq!(ToCore::PageCommand { text: "/hub cancel".into(), ask: 3 }.line(), "{\"type\":\"command\",\"text\":\"/hub cancel\",\"ask\":3}\n");
        assert_eq!(parse(r#"{"type": "command_result", "text": "Stopping.", "ask": 3}"#), Some(FromCore::CommandResult { text: "Stopping.".into(), ask: Some(3) }));
    }

    #[test]
    fn the_key_command_is_recognised_and_nothing_else_is() {
        assert_eq!(key_command("/brain key venice"), Some("venice".into()));
        assert_eq!(key_command("  /brain key my-key_2  "), Some("my-key_2".into()));
        for other in ["/brain key", "/brain key Bad Name", "/brain key a b", "/brain keys x", "/brain venice", "brain key x", "/brain key ../x",
                      "/brain key 9lives", "/brain key x/y", "/brain  key x extra", &format!("/brain key {}", "a".repeat(33))] {
            assert_eq!(key_command(other), None, "{other}");
        }
    }

    #[test]
    fn a_key_is_sent_whole_and_a_bad_one_is_not_sent() {
        assert_eq!(key_value("  sk-not-real-123  "), Some("sk-not-real-123".into()));
        assert_eq!(key_value(&"x".repeat(512)), Some("x".repeat(512)));
        for bad in ["", "   ", "a\nb", "a\tb", "a\u{7f}b", &"x".repeat(513)] {
            assert_eq!(key_value(bad), None);
        }
        assert_eq!(ToCore::KeySet { name: "venice".into(), value: "k".into() }.line(), "{\"type\":\"key_set\",\"name\":\"venice\",\"value\":\"k\"}\n");
    }

    #[test]
    fn settings_done_is_understood_and_the_version_is_the_cores() {
        assert_eq!(
            parse(r#"{"type":"settings_done","field":"keys.venice","ok":true,"asked":false}"#),
            Some(FromCore::SettingsDone { field: "keys.venice".into(), ok: true })
        );
        assert_eq!(parse(r#"{"type":"settings_done","field":"x"}"#), Some(FromCore::SettingsDone { field: "x".into(), ok: false }));
        assert_eq!(parse(r#"{"type":"settings","sections":[]}"#), None); // the list of settings is for the panel, which does not exist yet
        let core = include_str!("../../core/src/abel_core/ipc.py"); // an avatar of another version than its core shows nothing
        assert!(core.contains(&format!("\nPROTOCOL = {VERSION}\n")));
        let thought = parse(r#"{"type":"step","request_id":"r1","kind":"thought","text":"Let me look.","cut":true}"#);
        assert!(matches!(thought, Some(FromCore::Step { ref kind, ref text, cut: true, .. }) if kind == "thought" && text == "Let me look."));
        let tool = parse(r#"{"type":"step","request_id":"r1","kind":"tool","tool":"read_file","ok":true,"ms":250,"about":"path: ~/a"}"#);
        assert!(matches!(tool, Some(FromCore::Step { ref tool, ok: true, ms: 250, ref about, cut: false, .. }) if tool == "read_file" && about == "path: ~/a"));
        let said = parse(r#"{"type":"step","request_id":"r","kind":"answer","text":"Hello"}"#);
        assert!(matches!(said, Some(FromCore::Step { ref kind, ref text, reset: false, .. }) if kind == "answer" && text == "Hello"));
        let back = parse(r#"{"type":"step","request_id":"r","kind":"answer","text":"","reset":true}"#);
        assert!(matches!(back, Some(FromCore::Step { reset: true, .. })));
    }

    #[test]
    fn panel_and_status_are_read_and_watch_is_written() {
        assert_eq!(parse(r#"{"type":"panel","action":"toggle"}"#), Some(FromCore::Panel { action: "toggle".into() }));
        assert_eq!(parse(r#"{"type":"panel","action":"explode"}"#), Some(FromCore::Panel { action: "explode".into() })); // kept as text: the chat box ignores what it does not know
        assert_eq!(parse(r#"{"type":"panel"}"#), None);
        assert_eq!(
            parse(r#"{"type":"status","brain":"local","model":"inkling","gpu_used_mb":12800,"gpu_total_mb":16300,"resting":false}"#),
            Some(FromCore::Status(crate::panel::Status { brain: Some("local".into()), model: Some("inkling".into()), gpu_used_mb: Some(12800), gpu_total_mb: Some(16300), ..Default::default() }))
        );
        assert_eq!(
            parse(r#"{"type":"status","brain":null,"model":null,"gpu_used_mb":null,"gpu_total_mb":null}"#),
            Some(FromCore::Status(crate::panel::Status::default()))
        );
        assert_eq!(parse(r#"{"type":"status"}"#), Some(FromCore::Status(crate::panel::Status::default())));
        let Some(FromCore::Status(loaded)) = parse(r#"{"type":"status","cpu_percent":7,"gpu_percent":41,"ram_used_mb":9318,"ram_total_mb":31900,"gpu_used_mb":12800,"gpu_total_mb":16300}"#) else { panic!("not read") };
        assert_eq!(loaded.load(), crate::overlay::Load { cpu_percent: Some(7), ram_mb: Some((9318, 31900)), gpu_percent: Some(41), vram_mb: Some((12800, 16300)) });
        assert_eq!(parse(r#"{"type":"overlay","action":"toggle"}"#), Some(FromCore::Overlay { action: "toggle".into() }));
        assert_eq!(parse(r#"{"type":"brain","name":"local","colour":"green","where":"local"}"#), Some(FromCore::Brain { name: "local".into(), colour: "green".into() }));
        assert_eq!(parse(r#"{"type":"word","index":3,"of":9}"#), Some(FromCore::Word));
        assert_eq!(parse(r#"{"type":"direct_reply","text":"Hello.","ok":true,"model":"m","tokens_out":3}"#), Some(FromCore::DirectReply { text: "Hello.".into(), ok: true, thinking: String::new() }));
        assert_eq!(parse(r#"{"type":"direct_reply","text":"No model is loaded."}"#), Some(FromCore::DirectReply { text: "No model is loaded.".into(), ok: false, thinking: String::new() }));
        assert!(matches!(parse(r#"{"type":"direct_reply","text":"x","ok":true,"thinking":"hm"}"#), Some(FromCore::DirectReply { thinking, .. }) if thinking == "hm"));
        assert_eq!(parse(r#"{"type":"direct_piece","kind":"thought","text":"Hm, "}"#), Some(FromCore::DirectPiece { kind: "thought".into(), text: "Hm, ".into() }));
        assert_eq!(ToCore::DirectMessage { text: "hi".into() }.line(), "{\"type\":\"direct_message\",\"text\":\"hi\"}\n");
        assert_eq!(parse(r#"{"type":"status","gpu_used_mb":-5}"#), None); // not a number of megabytes: the whole line is skipped
        assert_eq!(ToCore::Watch { on: true }.line(), "{\"type\":\"watch\",\"on\":true}\n");
        assert_eq!(ToCore::Watch { on: false }.line(), "{\"type\":\"watch\",\"on\":false}\n");
        assert_eq!(ToCore::Meter { on: true }.line(), "{\"type\":\"meter\",\"on\":true}\n");
        assert_eq!(parse(r#"{"type":"level","source":"talk","value":0.412}"#), Some(FromCore::Level { source: "talk".into(), value: 0.412, over: false }));
        assert_eq!(parse(r#"{"type":"level","source":"talk","value":0.0,"over":true}"#), Some(FromCore::Level { source: "talk".into(), value: 0.0, over: true }));
        assert_eq!(parse(r#"{"type":"level","source":"meter","value":"loud"}"#), None);
        assert_eq!(parse(r#"{"type":"words","text":"Open my"}"#), Some(FromCore::Words { text: "Open my".into() }));
    }

    #[test]
    fn a_pasted_image_is_sent_in_parts_that_each_stand_alone() {
        let image: Vec<u8> = (0..70_001u32).map(|n| (n % 251) as u8).collect();
        let parts = image_parts("p7", &image).unwrap();
        assert_eq!(parts.len(), 3);
        let mut whole = Vec::new();
        for (at, part) in parts.iter().enumerate() {
            let ToCore::AttachPart { id, index, last, data } = part else { panic!("not a part") };
            assert_eq!((id.as_str(), *index as usize, *last), ("p7", at, at == 2));
            assert!(part.line().len() < 60_000); // well under what one line may be
            whole.extend(gtk4::glib::base64_decode(data));
        }
        assert_eq!(whole, image);
        assert_eq!(image_parts("p", &[]), None);
        assert_eq!(image_parts("p", &vec![0u8; MAX_IMAGE_BYTES + 1]), None); // too big: nothing is sent
        assert_eq!(image_parts("p", &[1, 2, 3]).unwrap().len(), 1);
        assert_eq!(
            parse(r#"{"type":"attached","images":[{"name":"pasted image","kb":212}]}"#),
            Some(FromCore::Attached { images: vec![Waiting { name: "pasted image".into(), kb: 212 }] })
        );
        assert_eq!(parse(r#"{"type":"attached"}"#), Some(FromCore::Attached { images: vec![] }));
    }

    #[test]
    fn a_greeting_is_a_hello_and_little_else() {
        for hello in ["hi", "Hello!", "hey ABEL", "Hi there, ABEL!", "good morning", "Good evening, ABEL.", "yo"] {
            assert!(is_greeting(hello), "{hello}");
        }
        for other in ["", "hey, find my notes on TLS", "high load?", "history of git", "good", "good morning, what is on my disk", "say hi", "/help", "hi hi hi hi hi hi"] {
            assert!(!is_greeting(other), "{other}");
        }
    }

    #[test]
    fn the_teaching_workspace_is_asked_for_and_read() {
        assert_eq!(ToCore::TeachGet.line(), "{\"type\":\"teach_get\"}\n");
        assert_eq!(ToCore::MapGet.line(), "{\"type\":\"map_get\"}\n");
        assert!(matches!(parse(r#"{"type": "map", "at": 1, "of": 1, "course": {"id": 2, "title": "A"}}"#), Some(FromCore::Map(part)) if part.course.is_some()));
        let new = ToCore::TeachNew { title: "Algorithms".into(), goal: String::new(), language: "pt".into(), paths: vec!["/tmp/a b".into()], plan: true };
        assert_eq!(new.line(), "{\"type\":\"teach_new\",\"title\":\"Algorithms\",\"goal\":\"\",\"language\":\"pt\",\"paths\":[\"/tmp/a b\"],\"plan\":true}\n");
        assert!(matches!(parse(r#"{"type": "teach", "courses": [{"id": 2, "title": "A"}], "open": null, "said": "", "problem": ""}"#), Some(FromCore::Teach(ref ws)) if ws.courses[0].id == 2 && ws.open.is_none()));
        assert_eq!(ToCore::TeachAnswer { text: "a \"b\"".into(), dont_know: false }.line(), "{\"type\":\"teach_answer\",\"text\":\"a \\\"b\\\"\",\"dont_know\":false}\n");
        assert_eq!(parse(r#"{"type": "teach_piece", "session": 3, "text": "So far"}"#), Some(FromCore::TeachPiece { session: 3, text: "So far".into() }));
        let Some(FromCore::TeachProgress(now)) = parse(r#"{"type": "teach_progress", "course": 3, "stage": "planning", "elapsed": 48, "what": "units", "titles": ["Keys", "Tickets"], "chars": 900}"#) else { panic!("not read") };
        assert_eq!((now.course, now.elapsed, now.what.as_str(), now.titles.len(), now.chars), (3, 48, "units", 2, 900));
        assert_eq!(parse(r#"{"type": "teach_ready", "text": "The plan is ready to look at."}"#), Some(FromCore::TeachReady { text: "The plan is ready to look at.".into() }));
    }

    #[test]
    fn every_message_of_the_core_is_understood() {
        assert_eq!(parse(r#"{"type": "hello", "protocol": 5, "state": "idle", "commands": [{"name": "/help"}]}"#), Some(FromCore::Hello { protocol: 5 }));
        assert_eq!(parse(r#"{"type": "command_result", "text": "Model unloaded."}"#), Some(FromCore::CommandResult { text: "Model unloaded.".into(), ask: None }));
        assert_eq!(
            parse(r#"{"type": "completions", "for": "/lo", "items": [{"text": "/load", "note": "load a model"}]}"#),
            Some(FromCore::Completions { typed: "/lo".into(), items: vec![Suggestion { text: "/load".into(), note: "load a model".into() }] })
        );
        let with_context = parse(r#"{"type": "assistant_message", "text": "x", "context_used": 6700, "context_size": 32768}"#);
        assert!(matches!(with_context, Some(FromCore::AssistantMessage { context_used: Some(6700), context_size: Some(32768), .. })));
        assert_eq!(parse(r#"{"type": "state", "value": "thinking"}"#), Some(FromCore::State { value: "thinking".into() }));
        assert_eq!(parse(r#"{"type": "reset_done"}"#), Some(FromCore::ResetDone));
        assert_eq!(
            parse(r#"{"type": "notice", "text": "The backup is done.", "title": "Backup"}"#),
            Some(FromCore::Notice { text: "The backup is done.".into(), title: Some("Backup".into()), terminal: None })
        );
        assert_eq!(parse(r#"{"type": "notice", "text": "x", "title": null}"#), Some(FromCore::Notice { text: "x".into(), title: None, terminal: None }));
        assert!(matches!(parse(r#"{"type": "notice", "text": "x", "title": "Codex 1", "terminal": "t7"}"#), Some(FromCore::Notice { terminal: Some(id), .. }) if id == "t7"));
        assert_eq!(parse(r#"{"type": "heard", "text": "what time is it"}"#), Some(FromCore::Heard { text: "what time is it".into(), answer: None }));
        assert_eq!(parse(r#"{"type": "heard", "text": "Yes.", "answer": true}"#), Some(FromCore::Heard { text: "Yes.".into(), answer: Some(true) }));
        assert_eq!(parse(r#"{"type": "heard", "text": "Yes.", "answer": "true"}"#), None); // not a yes or a no: the line is not read
        assert_eq!(
            parse(r#"{"type": "code_sessions", "line": "Claude Code is working in demo", "working": 1, "waiting": 0}"#),
            Some(FromCore::CodeSessions { line: "Claude Code is working in demo".into(), working: 1, waiting: 0 })
        );
        assert_eq!(parse(r#"{"type": "code_sessions"}"#), Some(FromCore::CodeSessions { line: String::new(), working: 0, waiting: 0 }));
        assert_eq!(
            parse(r#"{"type": "error", "code": "llm_unavailable", "message": "Down.", "request_id": "r1"}"#),
            Some(FromCore::Error { code: "llm_unavailable".into(), message: "Down.".into(), field: None, ask: None })
        );
        let answer = parse(
            r#"{"type": "assistant_message", "text": "16 GB\nfree", "request_id": "r1", "source": "local",
                "actions": [{"tool": "system_status", "outcome": "ok", "error_code": null},
                            {"tool": "read_file", "outcome": "error", "error_code": "denied_path"}], "cost_usd": null}"#,
        );
        let Some(FromCore::AssistantMessage { text, source, actions, cost_usd, .. }) = answer else { panic!("{answer:?}") };
        assert_eq!((text.as_str(), source.as_str(), cost_usd), ("16 GB\nfree", "local", None));
        assert_eq!(actions[1], Action { tool: "read_file".into(), outcome: "error".into(), error_code: Some("denied_path".into()) });
    }

    #[test]
    fn a_confirmation_request_keeps_every_detail_as_sent() {
        let request = parse(
            r#"{"type": "confirm_request", "id": "c1", "action": "add_note", "level": "change", "summary": "Save this note?",
                "details": [["File", "~/Notes/notes.md"], ["Note", "<b>dentist</b>\non Monday"]]}"#,
        );
        let Some(FromCore::ConfirmRequest { id, level, summary, details, .. }) = request else { panic!("{request:?}") };
        assert_eq!((id.as_str(), level.as_str(), summary.as_str()), ("c1", "change", "Save this note?"));
        assert_eq!(details[1], ("Note".to_string(), "<b>dentist</b>\non Monday".to_string())); // text, never markup
    }

    #[test]
    fn what_is_not_understood_is_skipped() {
        for bad in ["", "not json", "[1, 2]", r#"{"type": "launch"}"#, r#"{"type": "state"}"#, r#"{"type": "confirm_request", "summary": "x"}"#, r#"{"value": "idle"}"#] {
            assert_eq!(parse(bad), None, "{bad}");
        }
    }

    #[test]
    fn messages_to_the_core_are_single_lines_in_the_protocols_shape() {
        let aloud = ToCore::UserMessage { text: "hello".into(), spoken: true, quoted: false }.line();
        assert_eq!(aloud, "{\"type\":\"user_message\",\"text\":\"hello\",\"spoken\":true}\n");
        let said = ToCore::UserMessage { text: "two\nlines \"quoted\"".into(), spoken: false, quoted: false }.line();
        assert!(ToCore::UserMessage { text: "x".into(), spoken: false, quoted: true }.line().contains("\"quoted\":true"));
        assert!(!said.contains("spoken")); // typed: the field is simply not there
        assert_eq!(said, "{\"type\":\"user_message\",\"text\":\"two\\nlines \\\"quoted\\\"\"}\n");
        assert_eq!(said.matches('\n').count(), 1);
        assert_eq!(ToCore::ConfirmResponse { id: "c1".into(), approved: true }.line(), "{\"type\":\"confirm_response\",\"id\":\"c1\",\"approved\":true}\n");
        assert_eq!(ToCore::ConfirmResponse { id: "c1".into(), approved: false }.line(), "{\"type\":\"confirm_response\",\"id\":\"c1\",\"approved\":false}\n");
        assert_eq!(ToCore::Reset.line(), "{\"type\":\"reset\"}\n");
    }

    #[test]
    fn suggestions_are_asked_for_only_while_a_command_is_typed() {
        assert_eq!(suggestions_for("/"), Some(ToCore::Complete { text: "/".into() }));
        assert_eq!(suggestions_for("/load "), Some(ToCore::Complete { text: "/load ".into() }));
        assert_eq!(suggestions_for("what is /etc/fstab"), None); // what the user writes to her is not sent anywhere while typing
        assert_eq!(suggestions_for(""), None);
        assert_eq!(suggestions_for(&format!("/{}", "x".repeat(300))), None);
    }

    #[test]
    fn the_context_meter_reads_like_the_model_server_shows_it() {
        assert_eq!(context_meter(Some(6700), Some(32768)).as_deref(), Some("context 6.7k of 32.8k (20%)"));
        assert_eq!(context_meter(Some(950), Some(32768)).as_deref(), Some("context 950 of 32.8k (2%)"));
        assert_eq!(context_meter(Some(6700), None).as_deref(), Some("context 6.7k"));
        assert_eq!(context_meter(Some(10), Some(0)).as_deref(), Some("context 10"));
        assert_eq!(context_meter(None, Some(32768)), None);
    }

    #[test]
    fn the_avatars_own_commands_are_offered_alongside_the_cores() {
        let names = |items: Vec<Suggestion>| items.into_iter().map(|s| s.text).collect::<Vec<_>>();
        assert_eq!(names(body_suggestions("/")), ["/hide", "/corner", "/motion"]);
        assert_eq!(names(body_suggestions("/h")), ["/hide"]);
        assert_eq!(names(body_suggestions("/cor")), ["/corner"]);
        assert!(body_suggestions("/hide now").is_empty() && body_suggestions("hide").is_empty() && body_suggestions("").is_empty());
        let core = vec![Suggestion { text: "/help".into(), note: "x".into() }, Suggestion { text: "/hide".into(), note: "from the core".into() }];
        let all = merged(core, body_suggestions("/h"));
        assert_eq!(names(all.clone()), ["/help", "/hide"]);
        assert_eq!(all[1].note, "from the core"); // the core's entry wins a tie
    }

    #[test]
    fn the_short_context_reading_for_the_header() {
        assert_eq!(context_short(Some(6700), Some(32768)).as_deref(), Some("context 20%"));
        assert_eq!(context_short(Some(6700), None).as_deref(), Some("context 6.7k"));
        assert_eq!(context_short(None, Some(1)), None);
    }

    #[test]
    fn typed_text_becomes_a_message_and_commands_are_sent_as_commands() {
        assert_eq!(typed("  where is my config?  "), Typed::Send(ToCore::UserMessage { text: "where is my config?".into(), spoken: false, quoted: false }));
        assert_eq!(typed("   "), Typed::Nothing);
        assert_eq!(typed("/reset"), Typed::Send(ToCore::Reset));
        assert_eq!(typed("/clear"), Typed::Send(ToCore::Reset));
        // Commands go to the core as commands, never as something for the model to read.
        assert_eq!(typed("/load big-q3"), Typed::Send(ToCore::Command { text: "/load big-q3".into(), menus: true }));
        assert_eq!(typed(" /cloud review this "), Typed::Send(ToCore::Command { text: "/cloud review this".into(), menus: true }));
        assert_eq!(ToCore::Command { text: "/unload".into(), menus: false }.line(), "{\"type\":\"command\",\"text\":\"/unload\"}\n");
        assert_eq!(ToCore::Complete { text: "/lo".into() }.line(), "{\"type\":\"complete\",\"text\":\"/lo\"}\n");
        assert!(matches!(typed(&"x".repeat(4001)), Typed::Notice(_)));
        assert!(matches!(typed(&"é".repeat(4000)), Typed::Send(_))); // counted in characters, like the core does
    }
    #[test]
    fn a_page_with_cards_and_controls_is_read() {
        let line = r#"{"type":"page","page":"brains","blocks":[{"kind":"cards","title":"Brains","layout":"minor","of":"","help":"h","cards":[{"id":"local","title":"local","sub":"m","colour":"green","badges":["a","b"],"stat":{"label":"of today","percent":12},"actions":[{"label":"Use","run":"/brain local"}],"current":true},{"title":"no id"}]},{"kind":"fields","of":"local","fields":[{"id":"voice.volume","kind":"number","value":0.4,"control":"slider","min":0.05,"max":1.0,"step":0.01,"unit":"","badges":["asks_first"],"options":[{"value":"v","title":"T","help":"H","tone":"out"}]}]},{"kind":"hologram"}]}"#;
        let Some(FromCore::Page { blocks, .. }) = parse(line) else { panic!("not a page") };
        let card = &blocks[0].cards[0];
        assert_eq!((blocks[0].layout.as_str(), blocks[0].help.as_str(), blocks[0].cards.len()), ("minor", "h", 2));
        assert_eq!((card.id.as_str(), card.colour.as_str(), card.current, card.stat.as_ref().map(|s| s.percent)), ("local", "green", true, Some(12)));
        assert_eq!((blocks[0].cards[1].id.as_str(), blocks[0].cards[1].stat.is_none()), ("", true));
        let field = &blocks[1].fields[0];
        assert_eq!((blocks[1].of.as_str(), field.control.as_str(), field.min, field.max, field.step), ("local", "slider", Some(0.05), Some(1.0), Some(0.01)));
        assert_eq!((field.badges.len(), field.options[0].tone.as_str()), (1, "out"));
        // An older core sends none of this: everything has its empty value.
        let old = r#"{"type":"page","page":"voice","blocks":[{"kind":"fields","fields":[{"id":"a","kind":"switch","value":true}]}]}"#;
        let Some(FromCore::Page { blocks, .. }) = parse(old) else { panic!("not a page") };
        assert_eq!((blocks[0].layout.as_str(), blocks[0].cards.len(), blocks[0].fields[0].control.as_str(), blocks[0].fields[0].min), ("", 0, "", None));
    }
    #[test]
    fn a_quick_message_is_read() {
        let line = r#"{"type":"quick","items":[{"label":"Load big-q3","run":"/load big-q3"},{"label":"Load a model","fill":"/load "},{"label":"nothing to do"},{"label":"","run":"/x"},{"label":"A menu","more":"/brain"},{"label":"c","run":"/c"},{"label":"d","run":"/d"},{"label":"e","run":"/e"}]}"#;
        let Some(FromCore::Quick { items }) = parse(line) else { panic!("not quick") };
        let shown = quick_items(items);
        assert_eq!(shown.iter().map(|item| item.label.as_str()).collect::<Vec<_>>(), vec!["Load big-q3", "Load a model", "c", "d"]);
        assert_eq!((shown[0].run.as_deref(), shown[1].fill.as_deref()), (Some("/load big-q3"), Some("/load ")));
        assert!(matches!(parse(r#"{"type":"quick"}"#), Some(FromCore::Quick { items }) if items.is_empty()));
        assert_eq!(serde_json::to_string(&ToCore::QuickGet).unwrap(), r#"{"type":"quick_get"}"#);
        let answer = parse(r#"{"type":"assistant_message","text":"x","seconds":5.2,"tokens_out":369,"model":"m"}"#);
        assert!(matches!(answer, Some(FromCore::AssistantMessage { seconds: Some(s), tokens_out: Some(369), model: Some(m), .. }) if s == 5.2 && m == "m"));
    }
    #[test]
    fn an_error_about_a_setting_names_it() {
        let named = parse(r#"{"type":"error","code":"declined","message":"Nothing was changed.","field":"voice.volume"}"#);
        assert!(matches!(named, Some(FromCore::Error { field: Some(field), .. }) if field == "voice.volume"));
        assert!(matches!(parse(r#"{"type":"error","code":"x","message":"y"}"#), Some(FromCore::Error { field: None, .. })));
    }
}
