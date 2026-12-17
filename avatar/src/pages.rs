//! The panel's pages, as plain logic: which tabs there are, which page is shown, what a late answer
//! does, what a button sends and what a changed field becomes. The widgets are in page_view.rs.
//!
//! The core describes every page (protocol.rs: `Block`, `Row`, `Field`, `Action`); the avatar only
//! draws it. A button never does anything here: it becomes a command line, sent as if typed.

use serde_json::Value;

use crate::protocol::{self, Block, Field, PageAction as Action, Row};

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Tab {
    Chat,
    Chats,
    Memory,
    /// What she teaches towards a goal: a course's material and its plan.
    Courses,
    Brains,
    Models,
    /// What the model server says about itself: state, speed, requests, hardware. Looked at again every few seconds.
    Server,
    /// Straight to the local model: a page from the core on top, and a conversation of its own under it.
    Direct,
    /// The model hub: find and download model packs.
    Hub,
    Voice,
    Behaviour,
    Privacy,
    Log,
    About,
    /// What she did on this machine: beside the terminals.
    Done,
    /// What an agent changed. Not a page of the core's: the window draws it (files.rs).
    Files,
    /// The windows agents opened on their own screen; listed only while there are some.
    Workspace,
    /// A project's plan: drawn by the window too (plan_view.rs).
    Plan,
}

impl Tab {
    pub const ALL: [Tab; 18] = [Tab::Chat, Tab::Plan, Tab::Files, Tab::Workspace, Tab::Done, Tab::Chats, Tab::Memory, Tab::Courses, Tab::Brains, Tab::Models, Tab::Server, Tab::Direct, Tab::Hub, Tab::Voice, Tab::Behaviour, Tab::Privacy, Tab::Log, Tab::About];

    /// The page's name for the core (the chat is not a page: it is the conversation itself).
    pub fn name(self) -> &'static str {
        match self {
            Tab::Chat => "chat",
            Tab::Chats => "chats",
            Tab::Memory => "memory",
            Tab::Courses => "courses",
            Tab::Brains => "brains",
            Tab::Models => "models",
            Tab::Server => "server",
            Tab::Direct => "direct",
            Tab::Hub => "hub",
            Tab::Voice => "voice",
            Tab::Behaviour => "behaviour",
            Tab::Privacy => "privacy",
            Tab::Log => "log",
            Tab::About => "about",
            Tab::Done => "activity",
            Tab::Files => "files",
            Tab::Workspace => "workspace",
            Tab::Plan => "plan",
        }
    }

    /// As written on the small row inside a section that has several pages.
    pub fn title(self) -> &'static str {
        match self {
            Tab::Chat => "Terminals",
            Tab::Chats => "Saved chats",
            Tab::Memory => "Memory",
            Tab::Courses => "Courses",
            Tab::Brains => "Brains",
            Tab::Models => "Local models",
            Tab::Server => "Server",
            Tab::Direct => "Direct chat",
            Tab::Hub => "Hub",
            Tab::Voice => "Voice",
            Tab::Behaviour => "Behaviour",
            Tab::Privacy => "Privacy",
            Tab::Log => "Log",
            Tab::About => "About",
            Tab::Done => "Activity",
            Tab::Files => "Files",
            Tab::Workspace => "Workspace",
            Tab::Plan => "Plan",
        }
    }

    /// Its picture in the window's bar.
    pub fn icon(self) -> &'static str {
        match self {
            Tab::Chat => "term",
            Tab::Chats | Tab::Direct => "chat",
            Tab::Memory => "memory",
            Tab::Courses => "teach",
            Tab::Brains => "model",
            Tab::Models => "star",
            Tab::Server => "server",
            Tab::Hub => "hub",
            Tab::Voice => "voice",
            Tab::Behaviour => "set",
            Tab::Privacy => "shield",
            Tab::Log => "log",
            Tab::About => "info",
            Tab::Done => "act",
            Tab::Files => "file",
            Tab::Workspace => "overlay",
            Tab::Plan => "plan",
        }
    }

    /// The next listed tab beside this one (Ctrl+Tab, and back with Shift), going round at the ends.
    pub fn next(self, back: bool, listed: impl Fn(Tab) -> bool) -> Tab {
        let at = Tab::ALL.iter().position(|tab| *tab == self).unwrap_or(0);
        let n = Tab::ALL.len();
        (1..n).map(|step| Tab::ALL[(at + if back { n - step } else { step }) % n]).find(|&tab| listed(tab)).unwrap_or(self)
    }

    /// Pages that have a filter line at the top.
    pub fn filtered(self) -> bool {
        matches!(self, Tab::Memory | Tab::Chats) // the log is filtered with the chips on its page
    }
}

/// The six sections the window's top bar shows: fewer, clearer places than one tab per page.
/// Each holds one or more of the pages.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Section {
    Chat,
    /// Her courses: a workspace of its own, not a page of text.
    Teach,
    Library,
    Models,
    Settings,
    Activity,
}

impl Section {
    pub const ALL: [Section; 6] = [Section::Chat, Section::Teach, Section::Library, Section::Models, Section::Settings, Section::Activity];

    pub fn label(self) -> &'static str {
        match self {
            Section::Chat => "Chat",
            Section::Teach => "Teach",
            Section::Library => "Library",
            Section::Models => "Models",
            Section::Settings => "Settings",
            Section::Activity => "Log",
        }
    }

    pub fn icon(self) -> &'static str {
        match self {
            Section::Chat => "term",
            Section::Teach => "teach",
            Section::Library => "library",
            Section::Models => "model",
            Section::Settings => "set",
            Section::Activity => "log",
        }
    }

    /// The pages in this section, in the order they are offered; the first is shown when the section is chosen.
    pub fn tabs(self) -> &'static [Tab] {
        match self {
            Section::Chat => &[Tab::Chat, Tab::Plan, Tab::Files, Tab::Workspace, Tab::Done],
            Section::Teach => &[Tab::Courses],
            Section::Library => &[Tab::Chats, Tab::Memory],
            Section::Models => &[Tab::Brains, Tab::Models, Tab::Server, Tab::Direct, Tab::Hub],
            Section::Settings => &[Tab::Voice, Tab::Behaviour, Tab::Privacy],
            Section::Activity => &[Tab::Log, Tab::About],
        }
    }

    /// The section a page is in.
    pub fn of(tab: Tab) -> Section {
        Section::ALL.into_iter().find(|section| section.tabs().contains(&tab)).unwrap_or(Section::Chat)
    }

    /// Ctrl+1 … Ctrl+6.
    pub fn from_key(digit: u32) -> Option<Section> {
        (1..=6).contains(&digit).then(|| Section::ALL[digit as usize - 1])
    }
}

/// Is a page that just arrived drawn? Only at the full size, and only when it is for the tab that
/// is shown now: an answer that comes after the user moved on is dropped.
pub fn accepts(shown: Tab, full: bool, page: &str) -> bool {
    full && shown != Tab::Chat && shown.name() == page
}

/// The command line a button sends: its own line, or for an entry its line and what was typed
/// (one line, trimmed, within the protocol's limit). None when an entry is empty or the line is not a command.
pub fn line_for(action: &Action, typed: &str) -> Option<String> {
    if !action.run.starts_with('/') {
        return None;
    }
    if !action.run.ends_with(' ') {
        return Some(action.run.clone());
    }
    let typed = typed.lines().next().unwrap_or("").trim();
    if typed.is_empty() {
        return None;
    }
    Some(format!("{}{}", action.run, typed).chars().take(protocol::MAX_TEXT_CHARS).collect())
}

/// A field's value as text to show and to edit: a list has one item per line.
pub fn value_text(field: &Field) -> String {
    match &field.value {
        Value::String(text) => text.clone(),
        Value::Bool(on) => if *on { "on" } else { "off" }.to_string(),
        Value::Number(number) => number.to_string(),
        Value::Array(items) => items.iter().map(|item| item.as_str().map_or_else(|| item.to_string(), str::to_string)).collect::<Vec<_>>().join("\n"),
        Value::Null => String::new(),
        other => other.to_string(),
    }
}

/// What a page's fields show, by setting: kept while the page is up, to tell typed text from shown text.
pub fn shown_values(blocks: &[crate::protocol::Block]) -> std::collections::HashMap<String, String> {
    blocks.iter().flat_map(|block| &block.fields).map(|field| (field.id.clone(), value_text(field))).collect()
}

/// Which of the texts standing in a page's fields were typed by the user and not applied yet: those
/// that differ from what the page showed there. They are put back when the same page is drawn again
/// (after another field's change, or a button), so that nothing half typed is lost.
pub fn kept_drafts(shown: &std::collections::HashMap<String, String>, typed: Vec<(String, String)>) -> Vec<(String, String)> {
    typed.into_iter().filter(|(id, text)| shown.get(id).is_some_and(|was| was != text)).collect()
}

/// What to send for a change the user made to a field, or None when it is not a value of that
/// kind. A key is never sent this way: it goes through the masked field only.
pub fn change(field: &Field, input: &str) -> Option<Value> {
    let input = input.trim();
    match field.kind.as_str() {
        "switch" => match input {
            "on" | "true" => Some(Value::Bool(true)),
            "off" | "false" => Some(Value::Bool(false)),
            _ => None,
        },
        "number" => {
            if let Ok(whole) = input.parse::<i64>() {
                return Some(Value::from(whole));
            }
            input.parse::<f64>().ok().filter(|number| number.is_finite()).and_then(|number| serde_json::Number::from_f64(number).map(Value::Number))
        }
        "choice" => field.choices.iter().any(|choice| choice == input).then(|| Value::String(input.to_string())),
        "text" => Some(Value::String(input.lines().next().unwrap_or("").trim().to_string())),
        "list" | "folders" => Some(Value::Array(input.lines().map(str::trim).filter(|line| !line.is_empty()).map(|line| Value::String(line.to_string())).collect())),
        _ => None, // a secret, or a kind this avatar does not know
    }
}

/// The avatar's own row on the behaviour page: which corner she is in (decided here, not in the
/// core). Its button is her own command, which the chat box already knows.
pub fn own_behaviour(corner_left: bool, less_motion: bool, desktop_still: bool) -> Vec<Row> {
    let other = |label: &str, left: bool| Action { label: label.to_string(), run: "/corner".to_string(), on: corner_left == left, ..Default::default() };
    let motion = |label: &str, less: bool| Action { label: label.to_string(), run: "/motion".to_string(), on: less_motion == less, ..Default::default() };
    let moving = if desktop_still {
        // The choice would change nothing: say why instead of showing "Full".
        Row { text: "Motion".to_string(), note: "Less: your desktop has its animations turned off".to_string(), ..Default::default() }
    } else {
        Row { text: "Motion".to_string(), note: "Less: no fades, a still figure, no pulses".to_string(), actions: vec![motion("Full", false), motion("Less", true)], ..Default::default() }
    };
    vec![moving, Row { text: "Her corner".to_string(), note: "Where she appears".to_string(), actions: vec![other("Top left", true), other("Top right", false)], ..Default::default() }]
}

/// The widget a setting is changed with.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Control {
    Switch,
    /// A few short choices side by side.
    Segment,
    /// Choices as cards, each with a title and a line of help.
    Pick,
    Slider { min: f64, max: f64, step: f64 },
    /// A mark on the microphone's live level meter, from 0 ("automatic") up to this.
    Meter { highest: f64 },
    /// A list, one chip per item.
    Chips,
    Text,
    Number,
    /// Shown, never changed here.
    Secret,
    /// A drop-down.
    List,
}

/// How to draw a field: what the core asked for when that can be drawn, else by the field's kind
/// (an older core names no control). Drawing only: the core judges every change when it arrives.
pub fn control_of(field: &Field) -> Control {
    let by_kind = || match field.kind.as_str() {
        "switch" => Control::Switch,
        "choice" if field.choices.len() <= 4 => Control::Segment,
        "choice" => Control::List,
        "number" => Control::Number,
        "text" => Control::Text,
        "list" | "folders" => Control::Chips,
        _ => Control::Secret,
    };
    match field.control.as_str() {
        "switch" => Control::Switch,
        "segment" => Control::Segment,
        "pick" if !field.options.is_empty() => Control::Pick,
        "pick" => by_kind(),
        "slider" => match (field.min, field.max) {
            (Some(min), Some(max)) if min.is_finite() && max.is_finite() && min < max => {
                let step = field.step.filter(|step| step.is_finite() && *step > 0.0 && *step < max - min).unwrap_or((max - min) / 100.0);
                Control::Slider { min, max, step }
            }
            _ => Control::Number,
        },
        "meter" => match field.max {
            Some(highest) if highest.is_finite() && highest > 0.0 && highest <= 1.0 => Control::Meter { highest },
            _ => by_kind(),
        },
        "chips" => Control::Chips,
        "text" => Control::Text,
        "number" => Control::Number,
        "secret" => Control::Secret,
        "list" => Control::List,
        _ => by_kind(),
    }
}

/// How many digits after the point a slider with this step shows and sends.
fn decimals(step: f64) -> usize {
    if step >= 1.0 { 0 } else { (-step.log10() - 1e-9).ceil().clamp(0.0, 6.0) as usize }
}

fn snapped(field: &Field, at: f64) -> Option<(f64, usize)> {
    let Control::Slider { min, max, step } = control_of(field) else { return None };
    let at = if at.is_finite() { at.clamp(min, max) } else { min };
    let places = decimals(step);
    let scale = 10f64.powi(places as i32);
    let value = (min + ((at - min) / step).round() * step).clamp(min, max);
    Some((if step >= 1.0 { value } else { (value * scale).round() / scale }, places))
}

/// The value a slider sends where it was let go: on its step, inside its range, a whole number
/// when the step is whole.
pub fn slider_value(field: &Field, at: f64) -> Value {
    match snapped(field, at) {
        Some((value, 0)) => Value::from(value.round() as i64),
        Some((value, _)) => serde_json::Number::from_f64(value).map_or(Value::Null, Value::Number),
        None => Value::Null,
    }
}

/// The same value as the words beside the slider.
pub fn slider_text(field: &Field, at: f64, unit: &str) -> String {
    let Some((value, places)) = snapped(field, at) else { return String::new() };
    let number = format!("{value:.places$}");
    if unit.is_empty() { number } else { format!("{number} {unit}") }
}

/// A list field's items.
pub fn chips_of(field: &Field) -> Vec<String> {
    match &field.value {
        Value::Array(items) => items.iter().filter_map(|item| item.as_str().map(str::to_string)).collect(),
        _ => Vec::new(),
    }
}

/// A list without one item. The list is the one the control holds now (what the page showed, and
/// every change made to it since), never only what the page showed.
pub fn list_without(items: &[String], item: &str) -> Vec<String> {
    items.iter().filter(|one| *one != item).cloned().collect()
}

/// A list with one more item (its first line, trimmed), or None when there is nothing to add.
pub fn list_with(items: &[String], item: &str) -> Option<Vec<String>> {
    let item = item.lines().next().unwrap_or("").trim();
    if item.is_empty() || items.iter().any(|one| one == item) {
        return None;
    }
    Some(items.iter().cloned().chain(std::iter::once(item.to_string())).collect())
}

/// A list as the value that is sent.
pub fn list_value(items: &[String]) -> Value {
    Value::Array(items.iter().cloned().map(Value::String).collect())
}

/// The field's list without one item.
#[cfg(test)]
pub fn chips_without(field: &Field, item: &str) -> Value {
    list_value(&list_without(&chips_of(field), item))
}

/// The field's list with one more item, or None when there is nothing to add.
#[cfg(test)]
pub fn chips_with(field: &Field, item: &str) -> Option<Value> {
    list_with(&chips_of(field), item).map(|items| list_value(&items))
}

/// A setting says at most one short line under its name; anything longer waits behind its "?".
pub const HELP_LINE: usize = 58;

/// What stands under a name, and what the "?" beside it says: the help's first sentence when it
/// is short (without its full stop), and the rest of the help together with the longer explanation.
pub fn short_help(help: &str, explain: &str, limit: usize) -> (String, String) {
    let help = help.trim();
    let (first, rest) = match help.find(". ") {
        Some(at) => (&help[..at], help[at + 2..].trim()),
        None => (help.strip_suffix('.').unwrap_or(help), ""),
    };
    let fits = !first.is_empty() && first.chars().count() <= limit;
    let (line, kept) = if fits { (first.to_string(), rest) } else { (String::new(), help) };
    let more: Vec<&str> = [kept, explain.trim()].into_iter().filter(|part| !part.is_empty()).collect();
    (line, more.join("\n\n"))
}

/// Is this page one column to read down, in the middle? Pages of settings and lists are; pages of
/// figures and long lines (the server, the direct chat's top line) take the window's width.
pub fn one_column(tab: Tab) -> bool {
    !matches!(tab, Tab::Chat | Tab::Server | Tab::Direct)
}

/// The kinds of button, everywhere in the window. One primary per view at most.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    /// Filled with the brain's colour: the one thing this view is for.
    Primary,
    /// A quiet surface with an edge: an ordinary action.
    Secondary,
    /// Words only: going back, undoing, showing more.
    Quiet,
    /// Takes something away: quiet, red under the pointer, and asked once more.
    Danger,
}

impl Kind {
    pub fn class(self) -> &'static str {
        match self {
            Kind::Primary => "primary",
            Kind::Secondary => "secondary",
            Kind::Quiet => "quiet",
            Kind::Danger => "danger",
        }
    }
}

/// Words that only move about or take a step back: never more than quiet.
const QUIET: [&str; 14] = ["back", "undo", "reset", "close", "previous", "next", "show all", "web page", "open its page", "copy", "stop", "cancel", "keep mine", "default"];

/// How an action is drawn: what the core says, else by what it does.
pub fn kind_of(action: &Action) -> Kind {
    match action.kind.as_str() {
        "primary" => Kind::Primary,
        "quiet" => Kind::Quiet,
        "danger" => Kind::Danger,
        "secondary" => Kind::Secondary,
        _ if action.sure => Kind::Danger,
        _ if QUIET.contains(&action.label.trim().to_lowercase().as_str()) => Kind::Quiet,
        _ => Kind::Secondary,
    }
}

/// The picture a button carries before its words, by the system's symbolic names.
pub fn icon_of(action: &Action) -> Option<&'static str> {
    let label = action.label.trim().to_lowercase();
    match kind_of(action) {
        Kind::Danger => Some("bin"),
        _ if label == "undo" => Some("undo"),
        _ if label == "back" => Some("left"),
        _ if label.starts_with("add ") || label.starts_with("new ") => Some("plus"),
        _ => None,
    }
}

/// Whether a typed field is sent when it is left (and on Enter), with no button beside it: every one
/// but a change that asks first, whose question must not come up from a click elsewhere.
pub fn saves_itself(field: &Field) -> bool {
    !field.badges.iter().any(|badge| badge == "asks_first")
}

/// Blocks as rows of tiles on twelve columns: each block's index and how many columns it takes.
/// "wide" is a row of its own; a "major" (7) and a "minor" (5) share one; what is left alone in
/// a row takes all of it, and tiles that do not fill their row share it evenly.
pub fn tile_rows(layouts: &[&str], one_column: bool) -> Vec<Vec<(usize, u8)>> {
    if one_column {
        return (0..layouts.len()).map(|at| vec![(at, 12)]).collect();
    }
    let span = |layout: &str| match layout {
        "major" => 7u8,
        "minor" => 5,
        _ => 12,
    };
    let mut rows: Vec<Vec<(usize, u8)>> = Vec::new();
    for (at, layout) in layouts.iter().enumerate() {
        let wants = span(layout);
        match rows.last_mut() {
            Some(row) if row.iter().map(|(_, span)| *span).sum::<u8>() + wants <= 12 => row.push((at, wants)),
            _ => rows.push(vec![(at, wants)]),
        }
    }
    for row in &mut rows {
        let (count, used) = (row.len() as u8, row.iter().map(|(_, span)| *span).sum::<u8>());
        if used < 12 {
            row.iter_mut().for_each(|(_, span)| *span = 12 / count);
        }
    }
    rows
}

/// Which blocks are shown while this card is the chosen one: those of no card, and its own.
pub fn shown_blocks(blocks: &[Block], chosen: &str) -> Vec<usize> {
    blocks.iter().enumerate().filter(|(_, block)| block.look != "side" && (block.of.is_empty() || block.of == chosen)).map(|(at, _)| at).collect()
}

/// Cards under their headings, in the order the headings first appear: per heading, which cards.
pub fn card_groups(cards: &[protocol::Card]) -> Vec<(String, Vec<usize>)> {
    let mut groups: Vec<(String, Vec<usize>)> = Vec::new();
    for (at, card) in cards.iter().enumerate() {
        match groups.iter_mut().find(|(name, _)| *name == card.group) {
            Some((_, of)) => of.push(at),
            None => groups.push((card.group.clone(), vec![at])),
        }
    }
    groups
}

/// What a setting was before a change, for Undo: its value, or "default" (which hands it back)
/// when nothing was set.
pub fn before_of(field: &Field) -> Value {
    if field.unset { Value::String("default".to_string()) } else { field.value.clone() }
}

/// Chips of these lengths (in characters) as lines that fit a width: which chips are on each line.
pub fn chip_lines(lengths: &[usize], room: usize) -> Vec<Vec<usize>> {
    const AROUND: usize = 4; // a chip's padding and the gap after it, in characters
    let mut lines: Vec<Vec<usize>> = Vec::new();
    let mut used = 0;
    for (at, length) in lengths.iter().enumerate() {
        let wants = length + AROUND;
        match lines.last_mut() {
            Some(line) if used + wants <= room => {
                line.push(at);
                used += wants;
            }
            _ => {
                lines.push(vec![at]);
                used = wants;
            }
        }
    }
    lines
}

/// The card a page starts on: the one in use, else the first that can be chosen.
pub fn first_card(blocks: &[Block]) -> String {
    let cards = || blocks.iter().flat_map(|block| &block.cards).filter(|card| !card.id.is_empty());
    cards().find(|card| card.current).or_else(|| cards().next()).map(|card| card.id.clone()).unwrap_or_default()
}

/// The chosen card: the one the user chose on this page while it still exists, else `first_card`.
pub fn chosen_card(remembered: Option<&str>, blocks: &[Block]) -> String {
    match remembered {
        Some(id) if blocks.iter().flat_map(|block| &block.cards).any(|card| card.id == id && !id.is_empty()) => id.to_string(),
        _ => first_card(blocks),
    }
}

/// One change the user made on a page, kept until the core has answered it.
#[derive(Debug, Clone, PartialEq)]
pub struct Change {
    pub field: String,
    /// What the page showed before, for Undo.
    pub before: Value,
    pub after: Value,
}

/// The longest a saved line gets.
const SAVED_CHARS: usize = 80;

fn said_value(value: &Value) -> String {
    match value {
        Value::Bool(on) => if *on { "on" } else { "off" }.to_string(),
        Value::String(text) if text.is_empty() => "nothing".to_string(),
        Value::String(text) => text.lines().next().unwrap_or("").to_string(),
        Value::Array(items) if items.is_empty() => "nothing".to_string(),
        Value::Array(items) => items.iter().map(said_value).collect::<Vec<_>>().join(", "),
        Value::Null => "nothing".to_string(),
        other => other.to_string(),
    }
}

/// The line shown after a change went through: the setting by its name on the page, and what it is now.
pub fn saved_line(label: &str, change: &Change) -> String {
    let line = format!("Saved: {} → {}", if label.is_empty() { &change.field } else { label }, said_value(&change.after));
    if line.chars().count() <= SAVED_CHARS {
        return line;
    }
    line.chars().take(SAVED_CHARS - 1).chain(std::iter::once('…')).collect()
}

/// What Undo sends: the same setting, with the value from before. An ordinary change: the core
/// judges it like any other, and may ask.
pub fn undo_of(change: &Change) -> (String, Value) {
    (change.field.clone(), change.before.clone())
}

#[derive(Debug, Clone, PartialEq)]
pub enum AfterAnswer {
    /// It went through: this line is shown, with Undo.
    Saved(String),
    /// It did not: the page is read again from the core, so every control shows what really holds.
    PutBack,
}

/// What the page does when the core has answered a change.
pub fn after_answer(ok: bool, label: &str, change: &Change) -> AfterAnswer {
    if ok { AfterAnswer::Saved(saved_line(label, change)) } else { AfterAnswer::PutBack }
}

/// Whether a message from the core is the answer to the change that waits: a `settings_done` or an
/// `error` that names that very setting, or the refusal of a message the core could not read (it
/// names nothing). Any other error (a question that failed, a request dropped while a card is open)
/// is about something else, and the change keeps waiting.
pub fn answers(waiting: Option<&Change>, field: Option<&str>, code: &str) -> bool {
    match (waiting, field) {
        (Some(change), Some(field)) => change.field == field,
        (Some(_), None) => code == "bad_message",
        (None, _) => false,
    }
}

/// A setting on the page that is up, by its id.
pub fn field_on<'a>(blocks: &'a [Block], id: &str) -> Option<&'a Field> {
    blocks.iter().flat_map(|block| &block.fields).find(|field| field.id == id)
}

/// Is this a command of the model hub, used on its own page? Its lists and page turns are shown by the
/// page, so neither the command nor its answer is put into the conversation.
pub fn kept_off_chat(tab: Tab, from_page: bool, line: &str) -> bool {
    // A button pressed on a page is the page's business; a line typed into the entry is the conversation's.
    from_page && tab != Tab::Chat && line.starts_with('/')
}

/// Of the hub's commands, those whose answer is a sentence worth a line on the page (a download that
/// started or was declined, a stop, a page opened in the browser), not a list the page already shows.
pub fn said_on_page(line: &str) -> bool {
    let mut words = line.split_whitespace();
    match (words.next(), words.next()) {
        (Some("/hub"), None | Some("search" | "next" | "previous" | "files" | "back")) => false,
        // What the teaching workspace shows by itself once it is done.
        (Some("/course"), None | Some("open" | "close" | "language" | "predict" | "goal" | "discard" | "plan" | "unit" | "accept" | "import" | "measure" | "lesson" | "practice" | "stop" | "leave" | "session" | "drop" | "go" | "next"
            | "skip" | "known" | "nopredict" | "hint" | "right" | "wrong" | "retry" | "forget" | "mark" | "answer" | "dontknow" | "earlier")) => false,
        _ => true,
    }
}

/// Whether the page's command with this number wanted its answer said on the page; taken off the list.
/// None: not a page's command (a typed one, or one whose answer came already).
pub fn answered(waiting: &mut std::collections::VecDeque<(u32, bool)>, ask: Option<u32>) -> Option<bool> {
    let at = waiting.iter().position(|(number, _)| Some(*number) == ask)?;
    waiting.remove(at).map(|(_, said)| said)
}

/// The hub's page without the block that shows a running download: while the rest is the same, only
/// that block's words and bar are changed in place.
pub fn besides_the_download(blocks: &[Block]) -> String {
    let rest: Vec<&Block> = blocks.iter().filter(|block| !(block.kind == "cards" && block.cards.first().is_some_and(|card| card.id == "download"))).collect();
    format!("{rest:?}")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::{parse, FromCore};

    #[test]
    fn the_hub_s_commands_stay_out_of_the_chat_on_its_page_only() {
        assert!(kept_off_chat(Tab::Hub, true, "/hub search qwen") && kept_off_chat(Tab::Direct, true, "/direct load qwen4") && kept_off_chat(Tab::Memory, true, "/memory forget 2"));
        // Typed into the entry, or on the chat itself, or not a command: the conversation's.
        assert!(!kept_off_chat(Tab::Hub, false, "/hub next") && !kept_off_chat(Tab::Chat, true, "/guide hub") && !kept_off_chat(Tab::Hub, true, "hello"));
        assert!(said_on_page("/hub get a/b c.basalt") && said_on_page("/hub cancel") && said_on_page("/hub install c.basalt") && said_on_page("/direct load qwen4"));
        assert!(!said_on_page("/hub search get") && !said_on_page("/hub next") && !said_on_page("/hub"));
        // A page's command is answered by its number: a typed one's answer (no number) never takes its place.
        let mut waiting = std::collections::VecDeque::from([(3, true), (4, false)]);
        assert_eq!((answered(&mut waiting, None), answered(&mut waiting, Some(4)), answered(&mut waiting, Some(4))), (None, Some(false), None));
        assert_eq!(waiting, [(3, true)]);
        let page = |sub: &str| -> Vec<Block> {
            let text = format!(r#"{{"type":"page","page":"hub","blocks":[{{"kind":"cards","cards":[{{"id":"download","title":"Downloading","sub":"{sub}"}}]}},{{"kind":"rows","title":"In your models folder"}}]}}"#);
            match parse(&text) {
                Some(FromCore::Page { blocks, .. }) => blocks,
                _ => panic!("not a page"),
            }
        };
        assert_eq!(besides_the_download(&page("1 GB of 20 GB")), besides_the_download(&page("2 GB of 20 GB")));
        assert_ne!(besides_the_download(&page("1 GB")), besides_the_download(&page("1 GB")[..1]));
    }

    #[test]
    fn a_button_is_one_of_four_kinds() {
        let act = |label: &str, sure: bool, kind: &str| Action { label: label.to_string(), sure, kind: kind.to_string(), ..Default::default() };
        assert_eq!((kind_of(&act("Load qwen4", false, "")), kind_of(&act("Forget", true, "")), kind_of(&act(" Undo ", false, "")), kind_of(&act("Back", false, ""))),
                   (Kind::Secondary, Kind::Danger, Kind::Quiet, Kind::Quiet));
        assert_eq!((kind_of(&act("Back", false, "primary")), kind_of(&act("Forget", true, "secondary")), kind_of(&act("x", false, "nonsense"))), (Kind::Primary, Kind::Secondary, Kind::Secondary));
        assert_eq!((icon_of(&act("Forget", true, "")), icon_of(&act("Add a fact", false, "")), icon_of(&act("Load", false, "")), icon_of(&act("Undo", false, ""))),
                   (Some("bin"), Some("plus"), None, Some("undo")));
        assert_eq!((Kind::Primary.class(), Kind::Danger.class()), ("primary", "danger"));
        let field = |badges: &[&str]| Field { badges: badges.iter().map(|b| b.to_string()).collect(), ..Default::default() };
        assert!(saves_itself(&field(&[])) && saves_itself(&field(&["restart"])) && !saves_itself(&field(&["asks_first"])));
    }

    #[test]
    fn every_tab_has_its_own_name() {
        let names: std::collections::HashSet<_> = Tab::ALL.iter().map(|tab| tab.name()).collect();
        assert_eq!((Tab::ALL.len(), names.len()), (18, 18));
        assert_eq!((Tab::Chat.title(), Tab::Chats.title(), Tab::Models.title()), ("Terminals", "Saved chats", "Local models"));
        assert!(Tab::Memory.filtered() && !Tab::Log.filtered() && Tab::Chats.filtered());
    }

    #[test]
    fn the_number_keys_and_tab_reach_every_tab() {
        assert_eq!((Section::from_key(1), Section::from_key(2), Section::from_key(6), Section::from_key(0), Section::from_key(7)), (Some(Section::Chat), Some(Section::Teach), Some(Section::Activity), None, None));
        assert_eq!((Section::of(Tab::Courses), Section::Teach.tabs().len(), Section::of(Tab::Memory)), (Section::Teach, 1, Section::Library));
        let all = |_: Tab| true;
        assert_eq!((Tab::Chat.next(false, all), Tab::About.next(false, all), Tab::Chat.next(true, all), Tab::Chats.next(true, all)), (Tab::Plan, Tab::Chat, Tab::About, Tab::Done));
        let mut tab = Tab::Chat;
        for _ in 0..Tab::ALL.len() {
            tab = tab.next(false, all);
        }
        assert_eq!(tab, Tab::Chat);
        // A tab that is not listed (the Workspace with no windows on the agents' screen) is gone past.
        let listed = |tab: Tab| tab != Tab::Workspace;
        assert_eq!((Tab::Files.next(false, listed), Tab::Done.next(true, listed)), (Tab::Done, Tab::Files));
        assert_eq!(Tab::Workspace.next(false, |_| false), Tab::Workspace, "nothing listed: it stays");
    }

    #[test]
    fn five_sections_hold_every_page_exactly_once() {
        let all: Vec<Tab> = Section::ALL.iter().flat_map(|section| section.tabs().iter().copied()).collect();
        assert_eq!(all.len(), Tab::ALL.len());
        assert!(Tab::ALL.iter().all(|tab| all.contains(tab)));
        assert_eq!((Section::of(Tab::Chat), Section::of(Tab::Memory), Section::of(Tab::Models), Section::of(Tab::Privacy), Section::of(Tab::About)),
                   (Section::Chat, Section::Library, Section::Models, Section::Settings, Section::Activity));
        assert_eq!((Section::Library.tabs()[0], Section::Settings.tabs().len(), Section::Chat.tabs()), (Tab::Chats, 3, &[Tab::Chat, Tab::Plan, Tab::Files, Tab::Workspace, Tab::Done][..]));
        assert!(Tab::ALL.iter().all(|tab| crate::icons::known(tab.icon())) && Section::ALL.iter().all(|section| crate::icons::known(section.icon())));
        assert!(Tab::ALL.iter().all(|tab| !tab.title().is_empty()) && Section::ALL.iter().all(|section| !section.label().is_empty()));
    }

    #[test]
    fn a_page_is_drawn_only_at_full_size_and_for_the_tab_that_is_shown() {
        assert!(accepts(Tab::Memory, true, "memory"));
        assert!(!accepts(Tab::Memory, false, "memory")); // the small size has no pages
        assert!(!accepts(Tab::Log, true, "memory")); // the user moved on: a late answer is dropped
        assert!(!accepts(Tab::Chat, true, "chat") && !accepts(Tab::Chat, true, "memory"));
    }

    #[test]
    fn a_button_sends_its_line_and_an_entry_its_line_with_what_was_typed() {
        let action = |run: &str| Action { label: "x".into(), run: run.into(), ..Default::default() };
        assert_eq!(line_for(&action("/memory forget 3"), "ignored"), Some("/memory forget 3".to_string()));
        assert_eq!(line_for(&action("/memory add "), "  likes tea  "), Some("/memory add likes tea".to_string()));
        assert_eq!(line_for(&action("/memory add "), "   "), None);
        assert_eq!(line_for(&action("/memory add "), "one\n/reset"), Some("/memory add one".to_string())); // one line only
        assert_eq!(line_for(&action("rm -rf"), ""), None); // not a command of her: never sent
        assert_eq!(line_for(&action(""), "x"), None);
        assert_eq!(line_for(&action("/folder add "), &"n".repeat(9000)).unwrap().chars().count(), protocol::MAX_TEXT_CHARS);
    }

    #[test]
    fn a_changed_field_becomes_a_value_of_its_kind_or_nothing() {
        let field = |kind: &str, choices: &[&str]| Field { kind: kind.into(), choices: choices.iter().map(|c| c.to_string()).collect(), ..Default::default() };
        assert_eq!((change(&field("switch", &[]), "on"), change(&field("switch", &[]), "off"), change(&field("switch", &[]), "maybe")), (Some(Value::Bool(true)), Some(Value::Bool(false)), None));
        assert_eq!((change(&field("number", &[]), "12"), change(&field("number", &[]), "0.4")), (Some(Value::from(12)), Some(Value::from(0.4))));
        assert_eq!((change(&field("number", &[]), "twelve"), change(&field("number", &[]), "inf"), change(&field("number", &[]), "NaN")), (None, None, None));
        assert_eq!((change(&field("choice", &["always", "never"]), "never"), change(&field("choice", &["always", "never"]), "sometimes")), (Some(Value::from("never")), None));
        assert_eq!(change(&field("text", &[]), " sir \nsecond"), Some(Value::from("sir")));
        assert_eq!(change(&field("folders", &[]), "~/a\n\n  ~/b  \n"), Some(serde_json::json!(["~/a", "~/b"])));
        assert_eq!(change(&field("list", &[]), ""), Some(serde_json::json!([])));
        assert_eq!((change(&field("secret", &[]), "sk-something"), change(&field("unheard-of", &[]), "x")), (None, None)); // a key never goes this way
    }

    #[test]
    fn a_fields_value_is_shown_as_text() {
        let field = |value: Value| Field { value, ..Default::default() };
        assert_eq!(value_text(&field(serde_json::json!(["~/a", "~/b"]))), "~/a\n~/b");
        assert_eq!((value_text(&field(Value::Bool(true))), value_text(&field(Value::from(0.4))), value_text(&field(Value::Null))), ("on".to_string(), "0.4".to_string(), String::new()));
        assert_eq!(value_text(&field(Value::from("stored, sealed"))), "stored, sealed");
    }

    #[test]
    fn a_page_message_is_read_whatever_is_missing_or_unknown() {
        let line = r#"{"type":"page","page":"memory","blocks":[{"kind":"rows","title":"Facts","rows":[{"text":"/reset","note":"n","actions":[{"label":"Forget","run":"/memory forget 3","sure":true}]}],"entry":{"label":"Add","run":"/memory add "}},{"kind":"hologram","surprise":1},{}]}"#;
        let Some(FromCore::Page { page, blocks }) = parse(line) else { panic!("not read") };
        assert_eq!((page.as_str(), blocks.len()), ("memory", 3));
        assert_eq!(blocks[0].rows[0].actions, vec![Action { label: "Forget".into(), run: "/memory forget 3".into(), sure: true, ..Default::default() }]);
        assert_eq!(blocks[0].entry.as_ref().map(|entry| entry.run.as_str()), Some("/memory add "));
        // A row whose text looks like a command has no button for it: buttons come from `actions` only.
        assert_eq!(blocks[0].rows[0].text, "/reset");
        assert_eq!((blocks[1].kind.as_str(), blocks[2].kind.as_str(), blocks[2].rows.len()), ("hologram", "", 0));
        let long = format!(r#"{{"type":"page","page":"log","blocks":[{{"kind":"text","text":"{}"}}]}}"#, "x".repeat(10_000));
        assert!(matches!(parse(&long), Some(FromCore::Page { .. })));
        assert_eq!(parse(r#"{"type":"page","page":"log","blocks":"no"}"#), None);
    }

    #[test]
    fn her_own_behaviour_row_offers_the_other_corner() {
        let right = own_behaviour(false, false, false)[1..].to_vec();
        assert_eq!((own_behaviour(false, false, false)[0].actions[0].on, own_behaviour(false, true, false)[0].actions[0].on), (true, false));
        assert!(own_behaviour(true, true, false)[0].actions[0].run == "/motion");
        let corner = |rows: Vec<Row>| rows[1].actions.iter().find(|one| one.on).map(|one| (one.label.clone(), one.run.clone()));
        assert_eq!((right.len(), corner(own_behaviour(false, false, false)), corner(own_behaviour(true, false, false))), (1, Some(("Top right".into(), "/corner".into())), Some(("Top left".into(), "/corner".into()))));
        // The desktop's animations off: she moves less whatever was chosen, and the row says so instead of "Full".
        let still = &own_behaviour(false, false, true)[0];
        assert!(still.actions.is_empty() && still.note.contains("desktop"));
    }

    #[test]
    fn the_requests_are_written_as_the_core_reads_them() {
        use crate::protocol::ToCore;
        assert_eq!(ToCore::PageGet { page: "log".into(), filter: String::new() }.line(), "{\"type\":\"page_get\",\"page\":\"log\"}\n");
        assert_eq!(ToCore::PageGet { page: "log".into(), filter: "cloud".into() }.line(), "{\"type\":\"page_get\",\"page\":\"log\",\"filter\":\"cloud\"}\n");
        assert_eq!(ToCore::SettingsSet { field: "voice.volume".into(), value: Value::from(0.4) }.line(), "{\"type\":\"settings_set\",\"field\":\"voice.volume\",\"value\":0.4}\n");
    }

    #[test]
    fn what_was_half_typed_is_kept_when_the_page_is_drawn_again() {
        let shown: std::collections::HashMap<String, String> =
            [("voice.volume", "0.4"), ("voice.words", "Hyprland"), ("assistant.address", "")].into_iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
        let typed = |pairs: &[(&str, &str)]| pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect::<Vec<_>>();
        // Untouched fields are not drafts (the new page's own value must show); typed ones are.
        assert_eq!(kept_drafts(&shown, typed(&[("voice.volume", "0.4"), ("voice.words", "Hyprland\nSteam"), ("assistant.address", "Cre")])),
                   typed(&[("voice.words", "Hyprland\nSteam"), ("assistant.address", "Cre")]));
        assert!(kept_drafts(&shown, typed(&[("brains.x.url", "http://a")])).is_empty()); // not a field of the page that was drawn
        assert!(kept_drafts(&std::collections::HashMap::new(), typed(&[("voice.volume", "0.9")])).is_empty()); // another page
    }

    fn shown(control: &str, kind: &str, choices: usize) -> Field {
        Field { control: control.into(), kind: kind.into(), choices: (0..choices).map(|n| n.to_string()).collect(), ..Default::default() }
    }

    #[test]
    fn the_core_names_the_control_and_an_old_core_still_gets_one() {
        for (name, control) in [("switch", Control::Switch), ("segment", Control::Segment), ("chips", Control::Chips),
                                ("text", Control::Text), ("number", Control::Number), ("secret", Control::Secret), ("list", Control::List)] {
            assert_eq!(control_of(&shown(name, "text", 0)), control, "{name}");
        }
        for (kind, choices, control) in [("switch", 0, Control::Switch), ("choice", 3, Control::Segment), ("choice", 5, Control::List), ("number", 0, Control::Number),
                                         ("text", 0, Control::Text), ("list", 0, Control::Chips), ("folders", 0, Control::Chips), ("secret", 0, Control::Secret),
                                         ("hologram", 0, Control::Secret)] {
            assert_eq!(control_of(&shown("", kind, choices)), control, "{kind}");
            assert_eq!(control_of(&shown("hologram", kind, choices)), control, "unknown control, {kind}");
        }
        let cards = Field { control: "pick".into(), kind: "choice".into(), options: vec![crate::protocol::PickOption::default()], ..Default::default() };
        assert_eq!(control_of(&cards), Control::Pick);
        // A pick without its cards falls back to plain choices.
        assert_eq!(control_of(&shown("pick", "choice", 3)), Control::Segment);
    }

    #[test]
    fn a_slider_without_limits_is_a_number_field() {
        let slider = |min, max, step| Field { control: "slider".into(), kind: "number".into(), min, max, step, ..Default::default() };
        assert_eq!(control_of(&slider(Some(0.05), Some(1.0), Some(0.01))), Control::Slider { min: 0.05, max: 1.0, step: 0.01 });
        assert_eq!(control_of(&slider(None, Some(1.0), Some(0.01))), Control::Number);
        assert_eq!(control_of(&slider(Some(1.0), Some(1.0), Some(0.01))), Control::Number);
        assert_eq!(control_of(&slider(Some(0.0), Some(f64::NAN), Some(0.01))), Control::Number);
        // No step, or a senseless one: a hundredth of the range.
        assert_eq!(control_of(&slider(Some(0.0), Some(10.0), None)), Control::Slider { min: 0.0, max: 10.0, step: 0.1 });
        assert_eq!(control_of(&slider(Some(0.0), Some(10.0), Some(-3.0))), Control::Slider { min: 0.0, max: 10.0, step: 0.1 });
    }

    #[test]
    fn a_slider_reports_once_when_it_is_let_go() {
        let volume = Field { control: "slider".into(), kind: "number".into(), min: Some(0.05), max: Some(1.0), step: Some(0.01), ..Default::default() };
        assert_eq!(slider_value(&volume, 0.403), serde_json::json!(0.4));
        assert_eq!(slider_value(&volume, 7.0), serde_json::json!(1.0));
        assert_eq!(slider_value(&volume, -1.0), serde_json::json!(0.05));
        let pitch = Field { control: "slider".into(), kind: "number".into(), min: Some(150.0), max: Some(800.0), step: Some(10.0), ..Default::default() };
        assert_eq!(slider_value(&pitch, 304.0), serde_json::json!(300));
        assert!(slider_value(&pitch, 304.0).is_i64());
        assert_eq!(slider_text(&volume, 0.403, ""), "0.40");
        let near = Field { step: Some(0.010000000000000002), ..volume.clone() }; // a step that is a hair over its digits
        assert_eq!(slider_text(&near, 0.403, ""), "0.40");
        assert_eq!(slider_text(&pitch, 304.0, "Hz"), "300 Hz");
    }

    #[test]
    fn chips_send_whole_items() {
        let list = Field { kind: "list".into(), value: serde_json::json!(["a b", "c,d"]), ..Default::default() };
        assert_eq!(chips_of(&list), vec!["a b".to_string(), "c,d".to_string()]);
        assert_eq!(chips_without(&list, "c,d"), serde_json::json!(["a b"]));
        assert_eq!(chips_without(&list, "not there"), serde_json::json!(["a b", "c,d"]));
        assert_eq!(chips_with(&list, " e f "), Some(serde_json::json!(["a b", "c,d", "e f"])));
        assert_eq!(chips_with(&list, "a b"), None);
        assert_eq!(chips_with(&list, "  "), None);
        assert_eq!(chips_with(&list, "two\nlines"), Some(serde_json::json!(["a b", "c,d", "two"])));
        let empty = Field { kind: "folders".into(), value: Value::Null, ..Default::default() };
        assert_eq!(chips_with(&empty, "~/Notes"), Some(serde_json::json!(["~/Notes"])));
    }

    #[test]
    fn tiles_fill_rows_of_twelve() {
        assert_eq!(tile_rows(&["major", "minor", "major", "minor", "wide"], false), vec![vec![(0, 7), (1, 5)], vec![(2, 7), (3, 5)], vec![(4, 12)]]);
        assert_eq!(tile_rows(&["minor", "wide"], false), vec![vec![(0, 12)], vec![(1, 12)]]);
        assert_eq!(tile_rows(&["hologram"], false), vec![vec![(0, 12)]]);
        assert_eq!(tile_rows(&["minor", "major"], false), vec![vec![(0, 5), (1, 7)]]);
        assert_eq!(tile_rows(&["major", "major"], false), vec![vec![(0, 12)], vec![(1, 12)]]);
        assert_eq!(tile_rows(&["minor", "minor", "minor"], false), vec![vec![(0, 6), (1, 6)], vec![(2, 12)]]);
        assert!(tile_rows(&[], false).is_empty());
    }

    #[test]
    fn a_card_shows_only_its_own_fields() {
        let of = |of: &str, id: &str| Block { of: of.into(), fields: vec![Field { id: id.into(), ..Default::default() }], ..Default::default() };
        let card = |id: &str, current: bool| crate::protocol::Card { id: id.into(), current, ..Default::default() };
        let cards = Block { kind: "cards".into(), cards: vec![card("local", false), card("haiku", true)], ..Default::default() };
        let blocks = vec![cards, of("local", "brains.local.ask"), of("haiku", "brains.haiku.ask")];
        assert_eq!(shown_blocks(&blocks, "haiku"), vec![0, 2]);
        assert!(shown_blocks(&blocks, "haiku").iter().flat_map(|at| &blocks[*at].fields).all(|field| field.id.starts_with("brains.haiku.")));
        assert_eq!(shown_blocks(&blocks, ""), vec![0]);
        assert_eq!(first_card(&blocks), "haiku");
        assert_eq!(first_card(&[Block { cards: vec![card("", false), card("a", false), card("b", false)], ..Default::default() }]), "a");
        assert_eq!(first_card(&[]), "");
    }

    #[test]
    fn choosing_a_card_is_remembered_per_page() {
        let card = |id: &str, current: bool| crate::protocol::Card { id: id.into(), current, ..Default::default() };
        let blocks = vec![Block { cards: vec![card("local", true), card("haiku", false)], ..Default::default() }];
        assert_eq!(chosen_card(Some("haiku"), &blocks), "haiku");
        assert_eq!(chosen_card(Some("removed"), &blocks), "local");
        assert_eq!(chosen_card(None, &blocks), "local");
    }
    fn volume_change() -> Change {
        Change { field: "voice.volume".into(), before: serde_json::json!(0.4), after: serde_json::json!(0.55) }
    }

    #[test]
    fn the_saved_line_names_the_setting_and_its_new_value() {
        assert_eq!(saved_line("How loud she is", &volume_change()), "Saved: How loud she is → 0.55");
        let on = Change { field: "voice.wake_word".into(), before: Value::Bool(false), after: Value::Bool(true) };
        assert_eq!(saved_line("Listen for her spoken commands", &on), "Saved: Listen for her spoken commands → on");
        let list = Change { field: "voice.words".into(), before: serde_json::json!([]), after: serde_json::json!(["Hyprland", "PolyStrata"]) };
        assert_eq!(saved_line("Words", &list), "Saved: Words → Hyprland, PolyStrata");
        let long = Change { field: "x".into(), before: Value::Null, after: Value::String("y".repeat(300)) };
        assert_eq!(saved_line("A setting", &long).chars().count(), 80);
        assert!(saved_line("A setting", &long).ends_with('…'));
        assert_eq!(saved_line("", &volume_change()), "Saved: voice.volume → 0.55");
    }

    #[test]
    fn undo_sends_the_value_from_before() {
        assert_eq!(undo_of(&volume_change()), ("voice.volume".to_string(), serde_json::json!(0.4)));
    }

    #[test]
    fn a_refused_change_puts_the_control_back() {
        assert_eq!(after_answer(false, "How loud she is", &volume_change()), AfterAnswer::PutBack);
        assert_eq!(after_answer(true, "How loud she is", &volume_change()), AfterAnswer::Saved("Saved: How loud she is → 0.55".into()));
    }

    #[test]
    fn a_field_on_the_page_is_found_with_its_name_and_value() {
        let field = Field { id: "voice.volume".into(), label: "How loud she is".into(), value: serde_json::json!(0.4), ..Default::default() };
        let blocks = vec![Block::default(), Block { fields: vec![field], ..Default::default() }];
        assert_eq!(field_on(&blocks, "voice.volume").map(|f| f.label.as_str()), Some("How loud she is"));
        assert!(field_on(&blocks, "voice.pace").is_none());
    }
    #[test]
    fn an_answer_counts_only_for_the_change_it_names() {
        let waiting = volume_change();
        assert!(answers(Some(&waiting), Some("voice.volume"), "declined"));
        assert!(answers(Some(&waiting), Some("voice.volume"), ""));
        assert!(!answers(Some(&waiting), Some("voice.pace"), "")); // another change's answer (a typed command, a key)
        assert!(!answers(Some(&waiting), None, "llm_unavailable")); // a question that failed
        assert!(!answers(Some(&waiting), None, "waiting_for_confirmation")); // some other request, dropped under a card
        assert!(answers(Some(&waiting), None, "bad_message")); // the change itself could not be read: it will get no other answer
        assert!(!answers(None, Some("voice.volume"), ""));
    }

    #[test]
    fn two_chip_changes_in_a_row_keep_both() {
        let shown = vec!["~/Notes".to_string()];
        let first = list_with(&shown, "~/a").unwrap();
        let second = list_with(&first, " ~/b ").unwrap();
        assert_eq!(second, vec!["~/Notes", "~/a", "~/b"]);
        assert_eq!(list_without(&list_without(&second, "~/a"), "~/Notes"), vec!["~/b"]);
        assert_eq!(list_with(&second, "~/a"), None);
        assert_eq!(list_with(&second, "\n"), None);
    }

    #[test]
    fn a_whole_step_is_counted_from_the_lowest_value() {
        let odd = Field { control: "slider".into(), kind: "number".into(), min: Some(3.0), max: Some(53.0), step: Some(10.0), ..Default::default() };
        assert_eq!(slider_value(&odd, 3.0), serde_json::json!(3));
        assert_eq!(slider_value(&odd, 19.0), serde_json::json!(23));
        assert_eq!(slider_value(&odd, 999.0), serde_json::json!(53));
    }
    #[test]
    fn cards_are_listed_under_their_headings_in_the_order_given() {
        let card = |id: &str, group: &str| protocol::Card { id: id.into(), group: group.into(), ..Default::default() };
        let cards = [card("local", "On this machine"), card("claude", "Cloud"), card("second", "On this machine"), card("codex", "Cloud")];
        assert_eq!(card_groups(&cards), vec![("On this machine".to_string(), vec![0, 2]), ("Cloud".to_string(), vec![1, 3])]);
        assert_eq!(card_groups(&[]), vec![]);
    }

    #[test]
    fn a_block_for_the_drawer_is_not_on_the_page() {
        let blocks = [Block { look: "bar".into(), ..Default::default() }, Block { look: "side".into(), ..Default::default() }];
        assert_eq!(shown_blocks(&blocks, ""), vec![0]);
    }

    #[test]
    fn undo_of_a_setting_that_was_not_set_hands_it_back() {
        let unset = Field { value: serde_json::json!(0.7), unset: true, ..Default::default() };
        assert_eq!(before_of(&unset), serde_json::json!("default"));
        assert_eq!(before_of(&Field { value: serde_json::json!(0.7), ..Default::default() }), serde_json::json!(0.7));
    }

    #[test]
    fn chips_wrap_to_the_room_there_is() {
        assert_eq!(chip_lines(&[5, 5, 5], 30), vec![vec![0, 1, 2]]);
        assert_eq!(chip_lines(&[5, 5, 5], 20), vec![vec![0, 1], vec![2]]);
        assert_eq!(chip_lines(&[50], 10), vec![vec![0]]); // one that is too long still gets its line
        assert!(chip_lines(&[], 10).is_empty());
    }

    #[test]
    fn a_setting_says_one_short_line_and_keeps_the_rest_for_the_question_mark() {
        assert_eq!(short_help("In hertz: 150 (low) to 800 (high).", "", 58), ("In hertz: 150 (low) to 800 (high)".to_string(), String::new()));
        assert_eq!(short_help("Short one. And a second sentence that says more.", "Why it matters.", 58),
                   ("Short one".to_string(), "And a second sentence that says more.\n\nWhy it matters.".to_string()));
        let long = "On: the microphone is listened to all the time, on this PC only, for her three phrases. Off: only the key.";
        assert_eq!(short_help(long, "", 58), (String::new(), long.to_string()));
        assert_eq!(short_help(long, "More.", 58), (String::new(), format!("{long}\n\nMore.")));
        assert_eq!(short_help("", "Only this.", 58), (String::new(), "Only this.".to_string()));
        assert_eq!(short_help("  ", " ", 58), (String::new(), String::new()));
        assert_eq!(short_help("Größe über alles.", "", 5), (String::new(), "Größe über alles.".to_string())); // counted in characters, cut nowhere
    }

    #[test]
    fn pages_of_settings_are_one_column() {
        assert!(one_column(Tab::Voice) && one_column(Tab::Privacy) && one_column(Tab::Brains) && one_column(Tab::Memory) && one_column(Tab::About));
        assert!(!one_column(Tab::Server) && one_column(Tab::Log) && !one_column(Tab::Direct) && !one_column(Tab::Chat));
        assert_eq!(tile_rows(&["major", "minor", "wide"], true), vec![vec![(0, 12)], vec![(1, 12)], vec![(2, 12)]]);
        assert!(tile_rows(&[], true).is_empty());
    }
}
