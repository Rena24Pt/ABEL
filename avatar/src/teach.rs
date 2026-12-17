//! The teaching workspace: her courses, the open one's overview and material, and its plan at the side.
//!
//! Everything here is done with the pointer: each button is one of the core's `/course` commands
//! (or, for a new course, the dialog's one message). The core describes the workspace (`Workspace`);
//! this module only draws it and reports what was pressed.

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::rc::Rc;

use gtk::prelude::*;
use gtk::{gdk, glib};
use gtk4 as gtk;
use serde::Deserialize;

use crate::page_view::{self, plain_button};
use crate::pages::Kind;
use crate::protocol::PageAction;

pub const SIDEBAR: i32 = 248;
pub const PLAN: i32 = 312;
pub const COLUMN: i32 = 700;
/// How wide Teach must be for a lesson and its plan side by side, the plan at its first width (measured on
/// Broadway with the window's style: see `by_hand`). Narrower, the plan folds away by itself.
pub const PLAN_ROOM: i32 = 1000;
/// The widget name of the field over the sessions: a redraw puts the typing back into it.
pub const FIND: &str = "abel-teach-find";
/// Files of a course listed before "Show all".
pub const FILES_SHOWN: usize = 6;

pub const CSS: &str = "
.abel-teach { font-family: 'Adwaita Sans', Inter, sans-serif; }
.abel-teach-side { padding: 6px 14px 10px 2px; box-shadow: inset -1px 0 0 rgba(255,255,255,0.05); }
.abel-teach-plan { padding: 6px 2px 10px 14px; box-shadow: inset 1px 0 0 rgba(255,255,255,0.05); }
.abel-teach-main { padding: 6px 26px 18px 26px; }
.abel-teach button.abel-teach-picker { background: none; border: none; box-shadow: none; border-radius: 10px; padding: 8px 10px; transition: background-color 150ms ease; }
.abel-teach button.abel-teach-picker:hover { background-color: rgba(255,255,255,0.05); }
.abel-outer label.abel-teach-name { color: #eceff4; font-size: 14px; font-weight: 600; }
.abel-outer label.abel-teach-dim { color: #7d8594; font-size: 12px; }
.abel-outer label.abel-teach-small { color: #808897; font-size: 11.5px; }
.abel-outer label.abel-teach-title { color: #f2f5f9; font-size: 23px; font-weight: 650; }
.abel-outer label.abel-teach-head { color: #eceff4; font-size: 14.5px; font-weight: 600; margin-top: 18px; }
.abel-outer label.abel-teach-text { color: #c5cad4; font-size: 13.5px; }
.abel-outer label.abel-teach-count { color: #eceff4; font-size: 15px; font-weight: 600; }
.abel-outer label.abel-teach-said { color: @abel_accent; font-size: 12.5px; }
.abel-outer label.abel-teach-said.warn { color: #e9b866; }
.abel-teach-tag { background-color: rgba(255,255,255,0.05); border-radius: 7px; padding: 2px 9px; }
.abel-outer .abel-teach-tag label, .abel-outer label.abel-teach-tag { color: #aab1be; font-size: 11.5px; }
.abel-teach-tag.amber { background-color: alpha(#e6b450, 0.12); }
.abel-outer label.abel-teach-tag.amber { color: #e6b450; }
.abel-teach-ring { color: @abel_accent; }
.abel-teach-row { padding: 9px 0; box-shadow: inset 0 1px 0 rgba(255,255,255,0.045); }
.abel-teach-row.first { box-shadow: none; }
.abel-teach-card { background-color: rgba(255,255,255,0.03); border-radius: 14px; padding: 16px 18px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.06); }
.abel-teach-card.failed { background-color: alpha(#e6b450, 0.06); box-shadow: inset 0 0 0 1px alpha(#e6b450, 0.3); }
.abel-teach-card.accent { background-color: alpha(@abel_accent, 0.05); box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.22); }
.abel-teach button.abel-teach-step { background: none; border: none; box-shadow: none; border-radius: 8px; padding: 5px 8px; min-height: 0; transition: background-color 140ms ease; }
.abel-teach button.abel-teach-step:hover { background-color: rgba(255,255,255,0.045); }
.abel-teach button.abel-teach-step.sel { background-color: rgba(255,255,255,0.085); box-shadow: inset 0 0 0 1px rgba(255,255,255,0.10); }
.abel-teach button.abel-teach-step.sub { margin-left: 16px; }
.abel-outer .abel-teach button.abel-teach-step label { color: #c5cad4; font-size: 12.5px; }
.abel-outer .abel-teach button.abel-teach-step.sel label { color: #f2f5f9; }
.abel-teach button.abel-teach-step image { color: #7d8594; -gtk-icon-size: 12px; }
.abel-teach-dot { min-width: 8px; min-height: 8px; border-radius: 99px; background-color: rgba(255,255,255,0.16); margin: 0 2px; }
.abel-teach-dot.known { background-color: alpha(@abel_accent, 0.8); }
.abel-teach-dot.checked { background-color: @abel_accent; box-shadow: 0 0 0 2.5px alpha(@abel_accent, 0.28); }
.abel-teach-dot.teach { background-color: transparent; box-shadow: inset 0 0 0 1.5px @abel_accent; }
.abel-teach-dot.skipped { background-color: transparent; box-shadow: inset 0 0 0 1.5px rgba(255,255,255,0.3); }
.abel-teach button.abel-teach-step.asking { background-color: alpha(@abel_accent, 0.10); }
.abel-outer .abel-teach button.abel-teach-step.asking label { color: #f2f5f9; }
.abel-teach-grip { min-width: 7px; }
.abel-teach-grip:hover { background-color: alpha(@abel_accent, 0.25); }
.abel-teach-dot.assumed { background-color: alpha(@abel_accent, 0.45); }
.abel-teach-dot.partly, .abel-teach-dot.repair { background-color: #e6b450; }
.abel-teach-dot.proposed { background-color: transparent; box-shadow: inset 0 0 0 1.5px rgba(255,255,255,0.28); }
.abel-teach-proposed { padding: 5px 8px; }
.abel-outer .abel-teach-proposed label { color: #7d8594; font-size: 12.5px; }
.abel-teach-session { padding: 7px 10px; border-radius: 9px; background-image: none; background-color: transparent; box-shadow: none; border: none; }
.abel-teach-session:hover { background-color: rgba(255,255,255,0.045); }
.abel-teach-session.open { background-color: rgba(255,255,255,0.07); }
.abel-outer label.abel-teach-small.live { color: @abel_accent; }
.abel-outer label.abel-teach-small.warn { color: #e9b866; }
.abel-teach-dot.current { background-color: #f2f5f9; box-shadow: 0 0 0 3px alpha(@abel_accent, 0.35); }
.abel-teach-detail { padding: 12px 4px 0 4px; box-shadow: inset 0 1px 0 rgba(255,255,255,0.06); }
.abel-teach button.abel-teach-course { background-image: none; background-color: rgba(255,255,255,0.03); border: none; border-radius: 13px; padding: 14px 16px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.06); transition: background-color 150ms ease, box-shadow 150ms ease; }
.abel-teach button.abel-teach-course:hover { background-color: rgba(255,255,255,0.055); box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.35); }
.abel-teach textview, .abel-dialog textview { border-radius: 10px; padding: 8px 10px; }
.abel-teach textview text, .abel-dialog textview text { background: none; color: #eceff4; }
.abel-dialog { background-color: #0d1014; border-radius: 18px; padding: 22px 24px 18px 24px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.08), 0 24px 60px -20px rgba(0,0,0,0.9); font-family: 'Adwaita Sans', Inter, sans-serif; }
.abel-outer label.abel-dialog-title, label.abel-dialog-title { color: #f2f5f9; font-size: 18px; font-weight: 650; }
label.abel-dialog-label { color: #dfe3ea; font-size: 13px; font-weight: 500; margin-top: 12px; }
label.abel-dialog-note { color: #808897; font-size: 12px; }
.abel-drop { border-radius: 12px; padding: 16px; background-color: rgba(255,255,255,0.025); box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); transition: background-color 150ms ease, box-shadow 150ms ease; }
.abel-drop.over { background-color: alpha(@abel_accent, 0.08); box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.55); }
.abel-drop image { color: #7d8594; -gtk-icon-size: 20px; }
";

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Workspace {
    #[serde(default)]
    pub courses: Vec<CourseLine>,
    #[serde(default)]
    pub open: Option<Course>,
    #[serde(default)]
    pub said: String,
    #[serde(default)]
    pub problem: String,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct CourseLine {
    pub id: u64,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub goal: String,
    #[serde(default)]
    pub steps: u64,
    #[serde(default)]
    pub files: u64,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Course {
    pub id: u64,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub goal: String,
    #[serde(default)]
    pub language: String,
    #[serde(default)]
    pub predict: bool,
    #[serde(default)]
    pub local_only: bool,
    #[serde(default)]
    pub files_count: u64,
    #[serde(default)]
    pub chars: u64,
    /// Planned in two levels: units first, a unit's own steps when it is reached.
    #[serde(default)]
    pub large: bool,
    #[serde(default)]
    pub files: Vec<FileLine>,
    /// What `done` and `total` count: "units" or "steps", the same thing the plan lists.
    #[serde(default)]
    pub counted: String,
    #[serde(default)]
    pub total: u64,
    #[serde(default)]
    pub done: u64,
    #[serde(default)]
    pub units: Vec<StepLine>,
    /// A plan is being made now.
    #[serde(default)]
    pub working: bool,
    /// What it is doing: "loading" (the model is brought into memory) or "planning"; and for how many seconds.
    #[serde(default)]
    pub stage: String,
    #[serde(default)]
    pub elapsed: u64,
    /// The plan that last could not be made, to try again.
    #[serde(default)]
    pub failed: Option<Failed>,
    /// What has arrived of the plan being made.
    #[serde(default)]
    pub progress: Option<Progress>,
    /// Its lessons, practice and measuring sessions, the newest first.
    #[serde(default)]
    pub sessions: Vec<SessionLine>,
    /// The session on screen, in place of the overview.
    #[serde(default)]
    pub lesson: Option<crate::lesson::Lesson>,
    /// What a new lesson would teach: a step, a unit to be planned first, or nothing more.
    #[serde(default)]
    pub next: Option<NextUp>,
    #[serde(default)]
    pub can_practise: bool,
    #[serde(default)]
    pub can_measure: bool,
    /// How many of the plan's own steps measuring has decided, and how many a lesson has checked.
    #[serde(default)]
    pub measured: u64,
    #[serde(default)]
    pub checked: u64,
    #[serde(default)]
    pub draft: Option<Draft>,
    /// Who plans and teaches it: "local", or the name of a brain elsewhere.
    #[serde(default)]
    pub teacher: String,
    /// That brain makes the plans only; the one here teaches.
    #[serde(default)]
    pub plan_only: bool,
    /// The brains elsewhere it can be given to; none for a course that stays on this machine.
    #[serde(default)]
    pub teachers: Vec<String>,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct SessionLine {
    pub id: u64,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub when: String,
    #[serde(default)]
    pub ended: bool,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct NextUp {
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub unit: String,
}

/// A statement kept about a step: a proposition, a confusion, or a decision of the owner's.
#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct RecordLine {
    pub id: u64,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub repaired: bool,
}

/// A plan as it is written: the titles that have arrived so far, in order.
#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Progress {
    #[serde(default)]
    pub course: u64,
    #[serde(default)]
    pub stage: String,
    #[serde(default)]
    pub elapsed: u64,
    /// What the titles are: "units" or "steps".
    #[serde(default)]
    pub what: String,
    /// The unit whose steps are planned, by its title; empty for the course's own plan.
    #[serde(default)]
    pub unit_title: String,
    #[serde(default)]
    pub titles: Vec<String>,
    /// Characters received so far, thinking included: that it is alive before the first title.
    #[serde(default)]
    pub chars: u64,
}

/// What accepting a proposed plan would change in the plan there is.
#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Diff {
    #[serde(default)]
    pub added: Vec<String>,
    #[serde(default)]
    pub removed: Vec<String>,
    #[serde(default)]
    pub changed: Vec<String>,
    /// Removed steps that have something on record (checked, known, to repair): lost with them.
    #[serde(default)]
    pub lost: Vec<String>,
    #[serde(default)]
    pub same: u64,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Failed {
    /// The unit whose steps were being planned; empty for the course's own plan.
    #[serde(default)]
    pub unit: String,
    #[serde(default)]
    pub why: String,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct FileLine {
    pub id: u64,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub local_only: bool,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Place {
    #[serde(default)]
    pub file: String,
    #[serde(default)]
    pub heading: String,
    /// The file's number when the core knows where it was read from: the chip then opens it. 0: it cannot.
    #[serde(default)]
    pub open: u64,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct StepLine {
    #[serde(default)]
    pub key: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub why: String,
    /// The topics it covers, when its title does not say them all.
    #[serde(default)]
    pub covers: String,
    /// What is on record for it.
    #[serde(default)]
    pub records: Vec<RecordLine>,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub needs: Vec<String>,
    #[serde(default)]
    pub places: Vec<Place>,
    #[serde(default)]
    pub steps: Vec<StepLine>,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Draft {
    #[serde(default)]
    pub unit: String,
    #[serde(default)]
    pub unit_title: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub steps: Vec<StepLine>,
    /// "import" for a plan read from a file; otherwise she made it.
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub diff: Option<Diff>,
}

/// What the user has open in the workspace: kept here, not by the core.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct View {
    /// The plan step whose details are shown.
    pub selected: Option<String>,
    pub plan_folded: bool,
    /// The plan as a small map in place of the list.
    pub plan_map: bool,
    /// Units whose own steps are listed.
    pub unfolded: HashSet<String>,
    pub all_files: bool,
    /// Which sessions the sidebar lists: "" (all), "teaching" or "practice".
    pub filter: String,
    /// What is typed in the field over the sessions.
    pub find: String,
    /// Teach is too narrow for the plan beside a lesson.
    pub narrow: bool,
    /// The plan was folded for that, not by the owner: it comes back when there is room.
    pub folded_for_room: bool,
}

impl View {
    /// Teach is this wide now (with the plan at its first width). True: the plan was folded or unfolded for it.
    pub fn fit(&mut self, width: i32) -> bool {
        let narrow = width < PLAN_ROOM + (PLAN_WIDTH.get() - PLAN).max(0); // a plan dragged wider needs more
        let was = self.plan_folded;
        if narrow && !self.narrow && !self.plan_folded {
            self.plan_folded = true;
            self.folded_for_room = true;
        } else if !narrow && self.narrow && self.folded_for_room {
            self.plan_folded = false;
            self.folded_for_room = false;
        }
        self.narrow = narrow;
        self.plan_folded != was
    }
}

pub enum Act {
    /// One of the core's commands, as its button.
    Run(String),
    /// The new-course dialog.
    New,
    /// The file window, to add material to the open course.
    Add { folder: bool },
    Select(Option<String>),
    Unit(String),
    FoldPlan,
    /// The plan column: the list or the small map.
    PlanMap,
    AllFiles,
    /// The file window: a folder to write the plan into, or a plan file to read.
    Export,
    Import,
    /// The owner's answer in a session: text of theirs, so a message of its own and never a command.
    Answer { text: String, dont_know: bool },
    Filter(String),
    /// What is typed over the sessions (kept for the next redraw).
    Find(String),
    /// The plan column was dragged to this width.
    PlanWidth(i32),
    /// The knowledge map, or back from it.
    Map(bool),
}

pub type Tell = Rc<dyn Fn(Act)>;

// --- rules --------------------------------------------------------------------------------------------

/// What a place's chip does when pressed: the core's command that opens that file where it was read
/// from, or None when the core does not know where that was (a file added before it kept that).
pub fn place_command(course: u64, open: u64, heading: &str) -> Option<String> {
    let heading = heading.split_whitespace().collect::<Vec<_>>().join(" "); // one line: it ends the command
    (course > 0 && open > 0).then(|| format!("/course place {course} {open} {heading}").trim_end().to_string())
}

/// A place of the material as a chip: pressed, it opens the file (a note of a vault in Obsidian).
/// One whose origin is not known stays a plain chip and says how to change that.
pub fn place_chip(words: gtk::Label, course: u64, file: &str, heading: &str, open: u64, tell: &Tell) -> gtk::Widget {
    let Some(command) = place_command(course, open, heading) else {
        let before = words.tooltip_text().map(|text| format!("{text}\n")).unwrap_or_default();
        words.set_tooltip_text(Some(&format!("{before}It cannot be opened from here yet: add its folder to the course again (nothing is read twice).")));
        return words.upcast();
    };
    let button = gtk::Button::new();
    button.set_has_frame(false);
    button.add_css_class("abel-place");
    button.set_halign(words.halign());
    button.set_tooltip_text(Some(&format!("Open {file} (a note of your vault opens in Obsidian)")));
    words.set_tooltip_text(None);
    button.set_child(Some(&words));
    let tell = tell.clone();
    button.connect_clicked(move |_| tell(Act::Run(command.clone())));
    button.upcast()
}

/// A path as one word of a command line, or None for one no command line can carry.
pub fn quoted(path: &str) -> Option<String> {
    if path.is_empty() || path.chars().count() > 900 || path.chars().any(char::is_control) {
        return None;
    }
    Some(format!("'{}'", path.replace('\'', "'\\''")))
}

/// "10 of 38 units done": the same thing the plan lists, and it says which.
pub fn progress_of(course: &Course) -> String {
    let what = if course.counted.is_empty() { "steps" } else { &course.counted };
    if course.total == 0 {
        return "No plan yet".to_string();
    }
    format!("{} of {} {what} done", course.done, course.total)
}

/// The plan's count: what lessons checked, and beside it what measuring found, once it found anything.
pub fn plan_count(course: &Course) -> String {
    if course.measured == 0 {
        return progress_of(course);
    }
    format!("{} measured, {} checked", course.measured, course.checked)
}

pub fn share(course: &Course) -> f64 {
    if course.total == 0 { 0.0 } else { (course.done as f64 / course.total as f64).clamp(0.0, 1.0) }
}

/// The one filled button of the overview: what moves the course on from where it stands.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Next {
    Accept,
    MakePlan,
    /// Lessons: the plan is there. (Nothing filled until they are built.)
    Learn,
    /// A plan is being made: nothing to press.
    Wait,
}

pub fn next(course: &Course) -> Next {
    if course.working {
        Next::Wait
    } else if course.draft.is_some() {
        Next::Accept
    } else if course.units.is_empty() {
        Next::MakePlan
    } else {
        Next::Learn
    }
}

/// A step's dot, by its state as the core names it: every state has a look of its own. None for
/// a step that nothing is known about yet.
pub fn dot_of(state: &str) -> Option<&'static str> {
    match state {
        "known" => Some("known"),
        "checked" => Some("checked"),
        "to teach" => Some("teach"),
        "skipped" => Some("skipped"),
        "assumed" => Some("assumed"),
        "teaching" => Some("current"),
        "to repair" => Some("repair"),
        _ => None,
    }
}

/// What she is doing about the plan, with how long it has taken: one line, counted on by the second.
pub fn status(stage: &str, seconds: u64) -> String {
    let what = if stage == "loading" { "Loading the model…" } else { "Making the plan…" };
    let time = if seconds >= 60 { format!("{} min {:02} s", seconds / 60, seconds % 60) } else { format!("{seconds} s") };
    format!("{what} {time}")
}

/// How far the plan being written is: "12 units so far", or that it is still thinking.
pub fn so_far(progress: &Progress) -> String {
    let what = if progress.what.is_empty() { "steps" } else { &progress.what };
    match progress.titles.len() {
        0 if progress.stage == "loading" => String::new(),
        0 if progress.chars == 0 => "nothing written yet".to_string(),
        0 => format!("thinking, {} characters so far", grouped(progress.chars)),
        1 => format!("1 {} so far", what.trim_end_matches('s')),
        many => format!("{many} {what} so far"),
    }
}

pub fn grouped(number: u64) -> String {
    let digits = number.to_string();
    let mut out = String::new();
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at) % 3 == 0 {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

/// What a proposed plan would change, in one line.
pub fn diff_line(diff: &Diff) -> String {
    let part = |count: usize, word: &str| (count > 0).then(|| format!("{count} {word}"));
    let parts: Vec<String> = [part(diff.added.len(), "added"), part(diff.removed.len(), "removed"), part(diff.changed.len(), "changed")].into_iter().flatten().collect();
    match (parts.is_empty(), diff.same) {
        (true, _) => "The same as the plan there is.".to_string(),
        (false, 0) => parts.join(", "),
        (false, same) => format!("{}, {same} unchanged", parts.join(", ")),
    }
}

/// The sessions a filter leaves: measuring is listed with the teaching.
pub fn filtered<'a>(sessions: &'a [SessionLine], filter: &str) -> Vec<&'a SessionLine> {
    sessions.iter().filter(|one| match filter {
        "practice" => one.kind == "practice",
        "teaching" => one.kind != "practice",
        _ => true,
    }).collect()
}

/// Whether a session is one that is looked for: every word typed is in its title, its state, its kind or its day.
pub fn matches(one: &SessionLine, typed: &str) -> bool {
    let said = format!("{} {} {} {}", one.title, one.status, kind_words(&one.kind), one.when).to_lowercase();
    typed.to_lowercase().split_whitespace().all(|word| said.contains(word))
}

fn kind_words(kind: &str) -> &'static str {
    match kind {
        "practice" => "Practice",
        "measure" => "What you know",
        _ => "Lesson",
    }
}

/// The command that gives the course to a brain: `local`, or one elsewhere for everything or for the plans only.
pub fn teacher_line(name: &str, plan_only: bool) -> String {
    format!("/course teacher {name}{}", if plan_only && name != "local" { " plan" } else { "" })
}

/// Why no lesson can start, for the button's tooltip; None when one can.
pub fn no_lesson(course: &Course) -> Option<String> {
    match course.next.as_ref().map(|next| (next.kind.as_str(), next)) {
        Some(("step", _)) => None,
        Some(("plan", next)) => Some(format!("The unit \"{}\" has no steps of its own yet: select it in the plan and plan its steps.", next.title)),
        Some(("done", _)) => Some("Every step of the plan is behind you. Practice keeps it fresh.".to_string()),
        Some(_) => Some("The steps that are left wait for others.".to_string()),
        None => Some("A plan comes first.".to_string()),
    }
}

/// The command that tries a failed plan again.
pub fn again_line(failed: &Failed) -> String {
    if failed.unit.is_empty() { "/course plan".to_string() } else { format!("/course unit {}", failed.unit) }
}

/// A step of the plan by its key, among the units and their own steps.
pub fn found<'a>(course: &'a Course, key: &str) -> Option<&'a StepLine> {
    course.units.iter().find_map(|unit| if unit.key == key { Some(unit) } else { unit.steps.iter().find(|step| step.key == key) })
}

pub fn is_unit(course: &Course, key: &str) -> bool {
    course.units.iter().any(|unit| unit.key == key)
}

/// The goal as one line of a command.
pub fn one_line(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(1900).collect()
}

pub fn size_words(files: u64, chars: u64) -> String {
    let size = if chars >= 1_000_000 { format!("{:.1} million characters", chars as f64 / 1e6) } else if chars >= 1000 { format!("{} thousand characters", chars / 1000) } else { format!("{chars} characters") };
    format!("{files} file{}, {size}", if files == 1 { "" } else { "s" })
}

// --- drawing ------------------------------------------------------------------------------------------

/// The parts of the workspace that move while a plan is written: updated in place (`progress`), so
/// that nothing is drawn anew twice a second.
struct Live {
    status: glib::WeakRef<gtk::Label>,
    count: glib::WeakRef<gtk::Label>,
    rows: glib::WeakRef<gtk::Box>,
    stage: String,
    from: u64,
    since: std::time::Instant,
    shown: Vec<String>,
}

thread_local! {
    static LIVE: RefCell<Option<Live>> = const { RefCell::new(None) };
}

fn proposed_row(title: &str) -> gtk::Box {
    let row = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    row.add_css_class("abel-teach-proposed");
    let dot = gtk::Box::new(gtk::Orientation::Horizontal, 0);
    dot.add_css_class("abel-teach-dot");
    dot.add_css_class("proposed");
    dot.set_valign(gtk::Align::Center);
    row.append(&dot);
    let name = gtk::Label::new(Some(title));
    name.set_xalign(0.0);
    name.set_ellipsize(gtk::pango::EllipsizeMode::End);
    name.set_tooltip_text(Some(title));
    row.append(&name);
    row
}

/// What arrived of the plan being written: the titles appear one by one, the count and the time follow.
pub fn progress(now: &Progress) {
    LIVE.with_borrow_mut(|live| {
        let Some(live) = live.as_mut() else { return };
        live.stage = now.stage.clone();
        live.from = now.elapsed;
        live.since = std::time::Instant::now();
        if let Some(status) = live.status.upgrade() {
            status.set_text(&status_of(&live.stage, live.from));
        }
        if let Some(count) = live.count.upgrade() {
            count.set_text(&so_far(now));
        }
        let Some(rows) = live.rows.upgrade() else { return };
        if !now.titles.starts_with(&live.shown) {
            // She began again (a plan the rules refused): what was listed is not the plan any more.
            while let Some(row) = rows.first_child() {
                rows.remove(&row);
            }
            live.shown.clear();
        }
        for title in &now.titles[live.shown.len()..] {
            rows.append(&proposed_row(title));
        }
        live.shown = now.titles.clone();
        // The newest is in view.
        if let Some(scroller) = rows.ancestor(gtk::ScrolledWindow::static_type()).and_downcast::<gtk::ScrolledWindow>() {
            let adjustment = scroller.vadjustment();
            glib::idle_add_local_once(move || adjustment.set_value(adjustment.upper()));
        }
    });
}

fn status_of(stage: &str, seconds: u64) -> String {
    status(stage, seconds)
}

pub(crate) fn label(text: &str, class: &str, chars: i32) -> gtk::Label {
    let label = gtk::Label::new(Some(text));
    label.add_css_class(class);
    label.set_xalign(0.0);
    label.set_wrap(true);
    label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    label.set_max_width_chars(chars);
    label
}

fn tag(text: &str, amber: bool) -> gtk::Label {
    let tag = gtk::Label::new(Some(text));
    tag.add_css_class("abel-teach-tag");
    if amber {
        tag.add_css_class("amber");
    }
    tag.set_valign(gtk::Align::Center);
    tag
}

pub(crate) fn run(words: &str, kind: Kind, icon: Option<&str>, line: String, tell: &Tell) -> gtk::Button {
    let button = plain_button(words, kind, icon);
    let tell = tell.clone();
    button.connect_clicked(move |_| tell(Act::Run(line.clone())));
    button
}

/// A button that takes something away and is asked once more in place ("Sure?").
fn sure(words: &str, line: &str, tell: &Tell) -> gtk::Button {
    sure_as(words, line, "", tell)
}

/// The same asked-once-more button, drawn as another kind (a plan made again takes nothing away at once).
pub(crate) fn sure_as(words: &str, line: &str, kind: &str, tell: &Tell) -> gtk::Button {
    let action = PageAction { label: words.to_string(), run: line.to_string(), sure: true, kind: kind.to_string(), ..Default::default() };
    let tell = tell.clone();
    let through: page_view::Tell = Rc::new(move |act| {
        if let page_view::Act::Run(line) = act {
            tell(Act::Run(line));
        }
    });
    page_view::button(&action, &through)
}

pub fn segment(options: &[(&str, &str)], chosen: &str, pick: impl Fn(&str) + 'static) -> gtk::Box {
    let group = gtk::Box::new(gtk::Orientation::Horizontal, 2);
    group.add_css_class("abel-seg");
    group.set_valign(gtk::Align::Center);
    group.set_halign(gtk::Align::Start);
    let pick = Rc::new(pick);
    for (value, words) in options {
        let one = gtk::Button::with_label(words);
        one.set_focus_on_click(false);
        if *value == chosen {
            one.add_css_class("on");
        }
        let (pick, value) = (pick.clone(), value.to_string());
        one.connect_clicked(move |one| {
            let mut sibling = one.parent().and_then(|group| group.first_child());
            while let Some(other) = sibling {
                other.remove_css_class("on");
                sibling = other.next_sibling();
            }
            one.add_css_class("on");
            pick(&value);
        });
        group.append(&one);
    }
    group
}

fn ring(share: f64, size: i32) -> gtk::DrawingArea {
    let area = gtk::DrawingArea::new();
    area.add_css_class("abel-teach-ring");
    area.set_content_width(size);
    area.set_content_height(size);
    area.set_valign(gtk::Align::Center);
    area.set_draw_func(move |area, cr, width, height| {
        let (middle, radius) = ((width as f64 / 2.0, height as f64 / 2.0), width.min(height) as f64 / 2.0 - 4.0);
        let colour = area.color();
        cr.set_line_width(5.0);
        cr.set_line_cap(gtk::cairo::LineCap::Round);
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.08);
        cr.arc(middle.0, middle.1, radius, 0.0, std::f64::consts::TAU);
        let _ = cr.stroke();
        if share > 0.0 {
            let start = -std::f64::consts::FRAC_PI_2;
            cr.set_source_rgba(colour.red() as f64, colour.green() as f64, colour.blue() as f64, 1.0);
            cr.arc(middle.0, middle.1, radius, start, start + std::f64::consts::TAU * share);
            let _ = cr.stroke();
        }
    });
    area
}

pub(crate) fn scrolled(child: &impl IsA<gtk::Widget>) -> gtk::ScrolledWindow {
    let scroller = gtk::ScrolledWindow::new();
    scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
    scroller.set_vexpand(true);
    scroller.set_child(Some(child));
    scroller
}

/// Nothing yet: what a course is in one line, and the one thing to press.
fn empty(tell: &Tell) -> gtk::Widget {
    let card = gtk::Box::new(gtk::Orientation::Vertical, 10);
    card.add_css_class("abel-teach-card");
    card.set_halign(gtk::Align::Center);
    card.set_valign(gtk::Align::Center);
    card.set_vexpand(true);
    card.set_size_request(440, -1);
    let title = label("Learn something with her", "abel-teach-title", 30);
    title.set_xalign(0.5);
    title.set_halign(gtk::Align::Center);
    let line = label("A course is a goal and your own material: she plans the steps from them and teaches them one at a time.", "abel-teach-text", 48);
    line.set_xalign(0.5);
    line.set_justify(gtk::Justification::Center);
    line.set_halign(gtk::Align::Center);
    let create = plain_button("Create your first course", Kind::Primary, Some("plus"));
    create.add_css_class("lg");
    create.set_halign(gtk::Align::Center);
    create.set_margin_top(8);
    let tell = tell.clone();
    create.connect_clicked(move |_| tell(Act::New));
    card.append(&title);
    card.append(&line);
    card.append(&create);
    card.upcast()
}

/// Courses, none of them open.
fn list(ws: &Workspace, said: &str, tell: &Tell) -> gtk::Widget {
    let column = gtk::Box::new(gtk::Orientation::Vertical, 10);
    column.add_css_class("abel-teach-main");
    column.set_halign(gtk::Align::Center);
    column.set_size_request(COLUMN, -1);
    let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    let title = label("Your courses", "abel-teach-title", 30);
    title.set_hexpand(true);
    head.append(&title);
    let map = plain_button("Knowledge map", Kind::Secondary, None);
    let to_map = tell.clone();
    map.connect_clicked(move |_| to_map(Act::Map(true)));
    head.append(&map);
    let new = plain_button("New course", Kind::Primary, Some("plus"));
    let again = tell.clone();
    new.connect_clicked(move |_| again(Act::New));
    head.append(&new);
    column.append(&head);
    says(&column, ws, said);
    for course in &ws.courses {
        let row = gtk::Button::new();
        row.add_css_class("abel-teach-course");
        row.set_focus_on_click(false);
        let words = gtk::Box::new(gtk::Orientation::Vertical, 3);
        words.append(&label(&course.title, "abel-teach-name", 60));
        if !course.goal.is_empty() {
            words.append(&label(&course.goal, "abel-teach-text", 80));
        }
        let plan = if course.steps == 0 { "no plan yet".to_string() } else { format!("{} steps planned", course.steps) };
        words.append(&label(&format!("{plan}, {} file{}", course.files, if course.files == 1 { "" } else { "s" }), "abel-teach-dim", 60));
        row.set_child(Some(&words));
        let (tell, id) = (tell.clone(), course.id);
        row.connect_clicked(move |_| tell(Act::Run(format!("/course open {id}"))));
        column.append(&row);
    }
    scrolled(&column).upcast()
}

/// One line at most: what went wrong, else the answer to the button just pressed, else her last word.
/// Nothing while a plan is at work or has failed: the status line or the failure's card says that.
fn says(into: &gtk::Box, ws: &Workspace, said: &str) {
    if ws.open.as_ref().is_some_and(|course| course.working || course.failed.is_some()) {
        return;
    }
    let line = if !ws.problem.is_empty() { (ws.problem.as_str(), true) } else if !said.is_empty() { (said, false) } else { (ws.said.as_str(), false) };
    for (text, warn) in [line] {
        if !text.is_empty() {
            let line = label(text, "abel-teach-said", 90);
            if warn {
                line.add_css_class("warn");
            }
            into.append(&line);
        }
    }
}

fn sidebar(ws: &Workspace, course: &Course, view: &View, tell: &Tell) -> gtk::Box {
    let side = gtk::Box::new(gtk::Orientation::Vertical, 8);
    side.add_css_class("abel-teach-side");
    side.set_size_request(SIDEBAR, -1);
    side.set_hexpand(false);
    // The course: its name opens its overview.
    let picker = gtk::Button::new();
    picker.add_css_class("abel-teach-picker");
    picker.set_focus_on_click(false);
    picker.set_tooltip_text(Some("Open its overview"));
    let words = gtk::Box::new(gtk::Orientation::Vertical, 2);
    let name = label(&course.title, "abel-teach-name", 24);
    name.set_wrap(false);
    name.set_ellipsize(gtk::pango::EllipsizeMode::End);
    words.append(&name);
    words.append(&label(&progress_of(course), "abel-teach-dim", 28));
    picker.set_child(Some(&words));
    let overview = tell.clone();
    picker.connect_clicked(move |_| overview(Act::Select(None)));
    side.append(&picker);
    let lesson = run("New lesson", Kind::Secondary, Some("plus"), "/course lesson".to_string(), tell);
    let practice = run("Practice", Kind::Secondary, None, "/course practice".to_string(), tell);
    let busy = course.lesson.as_ref().is_some_and(|lesson| !lesson.working.is_empty());
    match no_lesson(course) {
        Some(why) => {
            lesson.set_sensitive(false);
            lesson.set_tooltip_text(Some(&why));
        }
        None => {
            lesson.set_sensitive(!busy);
            lesson.set_tooltip_text(course.next.as_ref().map(|next| format!("Next: {}", next.title)).as_deref());
        }
    }
    practice.set_sensitive(course.can_practise && !busy);
    practice.set_tooltip_text(Some(if course.can_practise { "A problem on a step you have checked: nothing new is taught" } else { "Practice comes after the first checked step" }));
    let start = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    start.set_homogeneous(true);
    start.append(&lesson);
    start.append(&practice);
    side.append(&start);
    let map = plain_button("Knowledge map", Kind::Quiet, None);
    map.set_tooltip_text(Some("Every course's steps, and what she keeps about what you understand, as one map"));
    map.set_halign(gtk::Align::Start);
    let to_map = tell.clone();
    map.connect_clicked(move |_| to_map(Act::Map(true)));
    side.append(&map);
    let sessions = gtk::Box::new(gtk::Orientation::Vertical, 4);
    sessions.set_vexpand(true);
    sessions.set_margin_top(10);
    sessions.set_margin_start(if course.sessions.is_empty() { 10 } else { 2 });
    if course.sessions.is_empty() {
        sessions.append(&label("Sessions", "abel-teach-dim", 24));
        sessions.append(&label("None yet. Each lesson and practice session is listed here.", "abel-teach-small", 30));
    } else {
        let telling = tell.clone();
        let filter = segment(&[("", "All"), ("teaching", "Teaching"), ("practice", "Practice")], &view.filter, move |chosen| telling(Act::Filter(chosen.to_string())));
        filter.set_halign(gtk::Align::Start);
        sessions.append(&filter);
        let rows = gtk::Box::new(gtk::Orientation::Vertical, 2);
        let shown = filtered(&course.sessions, &view.filter);
        if shown.is_empty() {
            rows.append(&label("None of that kind yet.", "abel-teach-small", 30));
        }
        let none = label("No session matches.", "abel-teach-small", 30);
        let mut listed = Vec::new();
        for one in shown {
            let row = gtk::Button::new();
            row.add_css_class("abel-teach-session");
            row.set_focus_on_click(false);
            if course.lesson.as_ref().is_some_and(|open| open.id == one.id) {
                row.add_css_class("open");
            }
            let words = gtk::Box::new(gtk::Orientation::Vertical, 1);
            let name = label(&one.title, "abel-teach-text", 26);
            name.set_wrap(false);
            name.set_ellipsize(gtk::pango::EllipsizeMode::End);
            words.append(&name);
            let status = label(&one.status, "abel-teach-small", 30);
            status.set_wrap(false);
            status.set_ellipsize(gtk::pango::EllipsizeMode::End);
            if !one.ended {
                status.add_css_class("live");
            }
            words.append(&status);
            words.append(&label(&format!("{}, {}", kind_words(&one.kind), one.when), "abel-teach-small", 30));
            row.set_child(Some(&words));
            row.set_tooltip_text(Some(&format!("{}: {}", one.title, one.status)));
            let (telling, line) = (tell.clone(), format!("/course session {}", one.id));
            row.connect_clicked(move |_| telling(Act::Run(line.clone())));
            rows.append(&row);
            listed.push((one.clone(), row));
        }
        rows.append(&none);
        // Looked for in place: rows come and go as it is typed, and the field stays the same field.
        let some = !listed.is_empty();
        let show = move |typed: &str| {
            let mut any = false;
            for (one, row) in &listed {
                let on = matches(one, typed);
                row.set_visible(on);
                any |= on;
            }
            none.set_visible(some && !any);
        };
        show(&view.find);
        if course.sessions.len() > 1 {
            let find = gtk::Entry::new();
            find.set_widget_name(FIND);
            find.set_placeholder_text(Some("Search the sessions…"));
            find.set_icon_from_icon_name(gtk::EntryIconPosition::Primary, Some("system-search-symbolic"));
            find.set_max_length(100);
            find.set_text(&view.find);
            let telling = tell.clone();
            find.connect_changed(move |find| {
                show(&find.text());
                telling(Act::Find(find.text().to_string()));
            });
            sessions.append(&find);
        }
        let list = scrolled(&rows);
        list.set_margin_top(6);
        sessions.append(&list);
    }
    side.append(&sessions);
    if ws.courses.len() > 1 {
        let all = run("All courses", Kind::Quiet, Some("left"), "/course close".to_string(), tell);
        all.set_halign(gtk::Align::Start);
        side.append(&all);
    }
    let new = plain_button("New course", Kind::Quiet, Some("plus"));
    new.set_halign(gtk::Align::Start);
    let again = tell.clone();
    new.connect_clicked(move |_| again(Act::New));
    side.append(&new);
    side
}

fn step_lines(into: &gtk::Box, steps: &[StepLine], numbered: bool) {
    for (at, step) in steps.iter().enumerate() {
        let row = gtk::Box::new(gtk::Orientation::Vertical, 2);
        row.add_css_class("abel-teach-row");
        if at == 0 {
            row.add_css_class("first");
        }
        let title = if numbered { format!("{}. {}", at + 1, step.title) } else { step.title.clone() };
        row.append(&label(&title, "abel-teach-text", 84));
        if !step.covers.is_empty() {
            row.append(&label(&step.covers, "abel-teach-small", 92));
        }
        if !step.why.is_empty() {
            row.append(&label(&step.why, "abel-teach-dim", 92));
        }
        into.append(&row);
    }
}

fn overview(ws: &Workspace, course: &Course, view: &View, said: &str, tell: &Tell) -> gtk::ScrolledWindow {
    let column = gtk::Box::new(gtk::Orientation::Vertical, 8);
    column.add_css_class("abel-teach-main");
    column.set_hexpand(true);
    says(&column, ws, said);
    let head = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let title = label(&course.title, "abel-teach-title", 40);
    head.append(&title);
    head.append(&tag(if course.language == "pt" { "Português" } else { "English" }, false));
    if !course.teacher.is_empty() && course.teacher != "local" {
        let by = tag(&if course.plan_only { format!("planned by {}", course.teacher) } else { format!("taught by {}", course.teacher) }, true);
        by.set_tooltip_text(Some("A brain that is not on this machine: what it needs for that is sent to it."));
        head.append(&by);
    }
    if course.local_only {
        let local = tag("stays on this machine", true);
        local.set_tooltip_text(Some("Some of its material is in a local-only folder: nothing of this course goes to a brain elsewhere."));
        head.append(&local);
    }
    column.append(&head);
    // Where it stands, and what it is for.
    let stands = gtk::Box::new(gtk::Orientation::Horizontal, 16);
    stands.set_margin_top(8);
    stands.append(&ring(share(course), 62));
    let words = gtk::Box::new(gtk::Orientation::Vertical, 4);
    words.set_hexpand(true);
    words.set_valign(gtk::Align::Center);
    words.append(&label(&progress_of(course), "abel-teach-count", 60));
    let goal = gtk::Stack::new();
    goal.set_vhomogeneous(false);
    goal.set_hhomogeneous(false);
    let shown = gtk::Box::new(gtk::Orientation::Horizontal, 6);
    let text = label(if course.goal.is_empty() { "No goal yet: say what you want to be able to do at the end." } else { &course.goal }, "abel-teach-text", 70);
    text.set_hexpand(true);
    shown.append(&text);
    let edit = plain_button("Edit goal", Kind::Quiet, None);
    edit.set_valign(gtk::Align::Start);
    shown.append(&edit);
    let editing = gtk::Box::new(gtk::Orientation::Vertical, 6);
    let typed = gtk::TextView::new();
    typed.set_wrap_mode(gtk::WrapMode::WordChar);
    typed.set_pixels_above_lines(2); // the tops of capitals stay inside what is drawn again (agent_card::writing)
    typed.set_pixels_inside_wrap(2); // and above every wrapped line, not only a paragraph's first
    typed.buffer().set_text(&course.goal);
    typed.set_size_request(-1, 64);
    editing.append(&typed);
    let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    buttons.set_halign(gtk::Align::End);
    let cancel = plain_button("Cancel", Kind::Quiet, None);
    let save = plain_button("Save goal", Kind::Secondary, None);
    buttons.append(&cancel);
    buttons.append(&save);
    editing.append(&buttons);
    goal.add_named(&shown, Some("shown"));
    goal.add_named(&editing, Some("editing"));
    let (stack, field) = (goal.clone(), typed.clone());
    edit.connect_clicked(move |_| {
        stack.set_visible_child_name("editing");
        field.grab_focus();
    });
    let stack = goal.clone();
    cancel.connect_clicked(move |_| stack.set_visible_child_name("shown"));
    let (again, field) = (tell.clone(), typed.clone());
    save.connect_clicked(move |_| {
        let buffer = field.buffer();
        let text = one_line(buffer.text(&buffer.start_iter(), &buffer.end_iter(), false).as_str());
        if !text.is_empty() {
            again(Act::Run(format!("/course goal {text}")));
        }
    });
    words.append(&goal);
    stands.append(&words);
    column.append(&stands);

    // A plan that could not be made: what happened, and the one thing to do about it.
    if let (Some(failed), false) = (&course.failed, course.working) {
        let card = gtk::Box::new(gtk::Orientation::Horizontal, 12);
        card.add_css_class("abel-teach-card");
        card.add_css_class("failed");
        card.set_margin_top(12);
        let words = gtk::Box::new(gtk::Orientation::Vertical, 3);
        words.set_hexpand(true);
        words.append(&label(if failed.unit.is_empty() { "The plan could not be made" } else { "That unit's steps could not be planned" }, "abel-teach-name", 60));
        words.append(&label(if failed.why.is_empty() { "The model did not finish it." } else { &failed.why }, "abel-teach-text", 80));
        card.append(&words);
        let retry = run("Try again", Kind::Primary, None, again_line(failed), tell);
        retry.set_valign(gtk::Align::Center);
        card.append(&retry);
        column.append(&card);
    }

    // What moves it on.
    let actions = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    actions.set_margin_top(12);
    let stage = next(course);
    match stage {
        Next::Wait => {
            let spin = gtk::Spinner::new();
            spin.start();
            actions.append(&spin);
            // One status, with its time counted here by the second (the core says when the stage moves on).
            let line = label(&status(&course.stage, course.elapsed), "abel-teach-text", 60);
            line.set_tooltip_text(Some("With a lot of material a plan takes a minute or two. It is given up on only if the model goes silent."));
            LIVE.with_borrow_mut(|live| {
                *live = Some(Live { status: line.downgrade(), count: glib::WeakRef::new(), rows: glib::WeakRef::new(), stage: course.stage.clone(), from: course.elapsed,
                                    since: std::time::Instant::now(), shown: Vec::new() });
            });
            let weak = line.downgrade();
            glib::timeout_add_seconds_local(1, move || match weak.upgrade() {
                Some(line) if line.parent().is_some() => {
                    LIVE.with_borrow(|live| {
                        if let Some(live) = live.as_ref().filter(|live| live.status.upgrade().as_ref() == Some(&line)) {
                            line.set_text(&status(&live.stage, live.from + live.since.elapsed().as_secs()));
                        }
                    });
                    glib::ControlFlow::Continue
                }
                _ => glib::ControlFlow::Break,
            });
            actions.append(&line);
        }
        Next::MakePlan if course.failed.is_some() => {}
        Next::MakePlan => actions.append(&run("Make the plan", Kind::Primary, None, "/course plan".to_string(), tell)),
        Next::Accept => {}
        Next::Learn => {
            // One thing moves the course on: the next lesson, or the unit that needs its steps first.
            match course.next.as_ref().map(|next| (next.kind.as_str(), next)) {
                Some(("step", next)) => {
                    let start = run(if course.done == 0 && course.sessions.is_empty() { "Start the first lesson" } else { "Continue with a lesson" }, Kind::Primary, None, "/course lesson".to_string(), tell);
                    start.set_tooltip_text(Some(&format!("Next: {}", next.title)));
                    actions.append(&start);
                }
                Some(("plan", next)) if !next.unit.is_empty() => {
                    let own = run("Plan the next unit's steps", Kind::Primary, None, format!("/course unit {}", next.unit), tell);
                    own.set_tooltip_text(Some(&format!("{}: a unit is taught through steps of its own", next.title)));
                    actions.append(&own);
                }
                _ => {}
            }
            if course.can_measure {
                let measure = run("Find out what I know", Kind::Secondary, None, "/course measure".to_string(), tell);
                measure.set_tooltip_text(Some("She asks from the goal backwards and marks what you already know, so lessons start where your understanding ends. \"I don't know\" is an answer."));
                actions.append(&measure);
            }
        }
    }
    // What is about the plan itself goes in a row of its own: in one row they are wider than a screen has room for.
    let plans = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    if stage != Next::Wait {
        for (words, folder) in [("Add files", false), ("Add folder", true)] {
            let add = plain_button(words, Kind::Secondary, Some(if folder { "folder" } else { "plus" }));
            let tell = tell.clone();
            add.connect_clicked(move |_| tell(Act::Add { folder }));
            actions.append(&add);
        }
        if stage == Next::Learn {
            let again = sure_as("Make a new plan", "/course plan", "quiet", tell);
            again.set_tooltip_text(Some("She plans the course again from its goal and material; you accept it or keep this one."));
            plans.append(&again);
            let out = plain_button("Export the plan", Kind::Quiet, Some("hub"));
            out.set_tooltip_text(Some("Write it as a readable Markdown file and an exact JSON file, into a folder you choose: to read, or to have reviewed elsewhere."));
            let telling = tell.clone();
            out.connect_clicked(move |_| telling(Act::Export));
            plans.append(&out);
        }
        let read = plain_button("Import a plan", Kind::Quiet, Some("file"));
        read.set_tooltip_text(Some("Read a plan from a JSON file (an exported one, edited). It is checked like a plan of hers and shown for you to accept or discard."));
        let telling = tell.clone();
        read.connect_clicked(move |_| telling(Act::Import));
        plans.append(&read);
    }
    column.append(&actions);
    if plans.first_child().is_some() {
        plans.set_margin_top(6);
        column.append(&plans);
    }

    // A plan she proposes: kept only when accepted.
    if let Some(draft) = &course.draft {
        let card = gtk::Box::new(gtk::Orientation::Vertical, 4);
        card.add_css_class("abel-teach-card");
        card.add_css_class("accent");
        card.set_margin_top(14);
        let top = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let name = match (draft.source == "import", draft.unit.is_empty()) {
            (true, _) => "The plan from the file".to_string(),
            (false, true) => "The plan she proposes".to_string(),
            (false, false) => format!("Steps she proposes for: {}", draft.unit_title),
        };
        let name = label(&name, "abel-teach-name", 60);
        name.set_hexpand(true);
        top.append(&name);
        top.append(&sure("Discard", "/course discard", tell));
        top.append(&run("Accept the plan", Kind::Primary, Some("check"), "/course accept".to_string(), tell));
        card.append(&top);
        card.append(&label(&format!("{} steps, {}", draft.steps.len(), draft.notes), "abel-teach-dim", 90));
        if let Some(diff) = &draft.diff {
            // Against the plan there is: what accepting it changes, and what would be lost with it.
            card.append(&label(&diff_line(diff), "abel-teach-text", 90));
            for (name, titles, warn) in [("Added", &diff.added, false), ("Changed", &diff.changed, false), ("Removed", &diff.removed, false), ("Removed with what is on record for them", &diff.lost, true)] {
                if titles.is_empty() {
                    continue;
                }
                let shown: Vec<&str> = titles.iter().take(12).map(String::as_str).collect();
                let more = if titles.len() > shown.len() { format!(" and {} more", titles.len() - shown.len()) } else { String::new() };
                let line = label(&format!("{name}: {}{more}", shown.join("; ")), "abel-teach-dim", 96);
                if warn {
                    line.add_css_class("abel-teach-said");
                    line.add_css_class("warn");
                }
                card.append(&line);
            }
        }
        let steps = gtk::Box::new(gtk::Orientation::Vertical, 0);
        steps.set_margin_top(6);
        step_lines(&steps, &draft.steps, true);
        card.append(&steps);
        column.append(&card);
    }

    // Material.
    column.append(&label("Material", "abel-teach-head", 40));
    if course.files.is_empty() {
        column.append(&label("None yet. With material she teaches from your own notes and names the place; without it, from what she knows.", "abel-teach-dim", 90));
    } else {
        column.append(&label(&size_words(course.files_count, course.chars), "abel-teach-dim", 60));
        let shown = if view.all_files { course.files.len() } else { FILES_SHOWN.min(course.files.len()) };
        for (at, file) in course.files.iter().take(shown).enumerate() {
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 10);
            row.add_css_class("abel-teach-row");
            if at == 0 {
                row.add_css_class("first");
            }
            let icon = crate::icons::icon("file", 16);
            icon.add_css_class("abel-teach-small");
            row.append(&icon);
            let words = gtk::Box::new(gtk::Orientation::Vertical, 1);
            words.set_hexpand(true);
            let name = label(&file.name, "abel-teach-text", 70);
            name.set_wrap(false);
            name.set_ellipsize(gtk::pango::EllipsizeMode::Middle);
            words.append(&name);
            words.append(&label(&file.note, "abel-teach-small", 70));
            row.append(&words);
            let out = sure("", &format!("/course remove {}", file.id), tell);
            out.set_tooltip_text(Some("Take it out of the course (your file stays where it is)"));
            row.append(&out);
            column.append(&row);
        }
        if (course.files_count as usize) > shown {
            let more = plain_button(&format!("Show all {}", course.files_count), Kind::Quiet, None);
            more.set_halign(gtk::Align::Start);
            let tell = tell.clone();
            more.connect_clicked(move |_| tell(Act::AllFiles));
            column.append(&more);
        }
    }

    // How it is taught.
    column.append(&label("How it is taught", "abel-teach-head", 40));
    let setting = |name: &str, note: &str, control: &gtk::Widget, first: bool| {
        let row = gtk::Box::new(gtk::Orientation::Horizontal, 12);
        row.add_css_class("abel-teach-row");
        if first {
            row.add_css_class("first");
        }
        let words = gtk::Box::new(gtk::Orientation::Vertical, 1);
        words.set_hexpand(true);
        words.append(&label(name, "abel-teach-text", 50));
        words.append(&label(note, "abel-teach-small", 70));
        row.append(&words);
        control.set_valign(gtk::Align::Center);
        row.append(control);
        column.append(&row);
    };
    let speak = tell.clone();
    let language = segment(&[("en", "English"), ("pt", "Português")], &course.language, move |value| speak(Act::Run(format!("/course language {value}"))));
    setting("Language", "Plan, lessons and checks; technical terms stay as your material writes them", language.upcast_ref(), true);
    let predict = gtk::Switch::new();
    predict.set_active(course.predict);
    let guess = tell.clone();
    predict.connect_active_notify(move |switch| guess(Act::Run(format!("/course predict {}", if switch.is_active() { "on" } else { "off" }))));
    setting("Begin each step with a prediction", "She asks what you expect before she explains", predict.upcast_ref(), false);
    let away = !course.teacher.is_empty() && course.teacher != "local";
    if course.teachers.is_empty() && !away {
        let why = if course.local_only { "Its material is local-only, so it stays with the brain on this machine" } else { "No other brain is set up: add one on the Brains page to give a course to it" };
        setting("Teacher", why, gtk::Label::builder().label("This machine").css_classes(["abel-teach-dim"]).build().upcast_ref(), false);
    } else {
        // "This machine" first, then the brains elsewhere; one that is gone is still named while it is the course's.
        let mut names = vec!["local".to_string()];
        names.extend(course.teachers.iter().cloned());
        if away && !names.contains(&course.teacher) {
            names.push(course.teacher.clone());
        }
        let words: Vec<&str> = names.iter().map(|name| if name == "local" { "This machine" } else { name.as_str() }).collect();
        let who = gtk::DropDown::from_strings(&words);
        who.set_selected(names.iter().position(|name| *name == course.teacher).unwrap_or(0) as u32);
        let (telling, plan_only) = (tell.clone(), course.plan_only);
        who.connect_selected_notify(move |who| {
            if let Some(name) = names.get(who.selected() as usize) {
                telling(Act::Run(teacher_line(name, plan_only)));
            }
        });
        setting("Teacher", "The brain that plans and teaches this course. One elsewhere asks first, and says what it is sent", who.upcast_ref(), false);
        if away {
            let (telling, name) = (tell.clone(), course.teacher.clone());
            let what = segment(&[("all", "Plans and lessons"), ("plan", "Plans only")], if course.plan_only { "plan" } else { "all" }, move |value| telling(Act::Run(teacher_line(&name, value == "plan"))));
            setting(&format!("What {} does", course.teacher), "With plans only, the brain on this machine teaches every lesson", what.upcast_ref(), false);
        }
    }
    let delete = run("Delete this course", Kind::Danger, Some("bin"), format!("/course delete {}", course.id), tell);
    delete.set_halign(gtk::Align::Start);
    delete.set_margin_top(10);
    delete.set_tooltip_text(Some("Asks first. Your own files stay where they are."));
    column.append(&delete);
    scrolled(&column)
}

thread_local! {
    /// How wide the owner has dragged the plan column (remembered between starts, see `state.rs`).
    static PLAN_WIDTH: std::cell::Cell<i32> = const { std::cell::Cell::new(PLAN) };
}

/// The width it was left at, at the start.
pub fn set_plan_width(width: i32) {
    PLAN_WIDTH.set(width);
}

/// The widest the plan may be dragged in a Teach this wide: the lesson keeps the room it needs.
pub fn widest(room: i32) -> i32 {
    (room - (PLAN_ROOM - PLAN)).max(PLAN - 60)
}

/// The plan column's width for where the pointer is: between a readable minimum and most of a screen.
pub fn plan_width(right_edge: f64, pointer: f64) -> i32 {
    ((right_edge - pointer).round() as i32).clamp(PLAN - 60, 720)
}

/// The strip between the lesson and the plan: dragged, it makes the plan wider or narrower.
fn grip(column: &gtk::Box, tell: &Tell) -> gtk::Box {
    let grip = gtk::Box::new(gtk::Orientation::Vertical, 0);
    grip.add_css_class("abel-teach-grip");
    grip.set_cursor_from_name(Some("col-resize"));
    grip.set_tooltip_text(Some("Drag to make the plan wider or narrower"));
    let drag = gtk::GestureDrag::new();
    let (column, handle) = (column.downgrade(), grip.downgrade());
    drag.connect_drag_update(move |drag, x, y| {
        let (Some(column), Some(handle), Some((sx, sy))) = (column.upgrade(), handle.upgrade(), drag.start_point()) else { return };
        let Some(window) = handle.root() else { return };
        // Both measured in the window, which stays put while the strip itself moves under the pointer.
        let pointer = handle.compute_point(&window, &gtk::graphene::Point::new((sx + x) as f32, (sy + y) as f32));
        let edge = column.compute_point(&window, &gtk::graphene::Point::new(column.width() as f32, 0.0));
        if let (Some(pointer), Some(edge)) = (pointer, edge) {
            let room = column.parent().map_or(i32::MAX, |teach| teach.width());
            let width = plan_width(edge.x() as f64, pointer.x() as f64).min(widest(room));
            PLAN_WIDTH.set(width);
            column.set_size_request(width, -1);
        }
    });
    let tell = tell.clone();
    drag.connect_drag_end(move |_, _, _| tell(Act::PlanWidth(PLAN_WIDTH.get())));
    grip.add_controller(drag);
    grip
}

fn plan_row(step: &StepLine, sub: bool, open: Option<bool>, asking: &str, view: &View, tell: &Tell) -> gtk::Button {
    let row = gtk::Button::new();
    row.add_css_class("abel-teach-step");
    row.set_focus_on_click(false);
    if sub {
        row.add_css_class("sub");
    }
    let chosen = view.selected.as_deref() == Some(step.key.as_str());
    if chosen {
        row.add_css_class("sel"); // a grey row with an arrow: not the bright dot of the step being taught
    }
    if !asking.is_empty() && asking == step.key {
        row.add_css_class("asking"); // the step the open session is about right now
    }
    let state = match step.state.as_str() {
        "" | "not reached" => "not reached yet".to_string(),
        "to teach" => "to be taught".to_string(),
        "assumed" => "taken as known".to_string(),
        "teaching" => "being taught".to_string(),
        other => other.to_string(),
    };
    row.set_tooltip_text(Some(&format!("{}\n{state}", step.title)));
    let face = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let dot = gtk::Box::new(gtk::Orientation::Horizontal, 0);
    dot.add_css_class("abel-teach-dot");
    if let Some(class) = dot_of(&step.state) {
        dot.add_css_class(class);
    }
    dot.set_valign(gtk::Align::Center);
    face.append(&dot);
    let title = gtk::Label::new(Some(&step.title));
    title.set_xalign(0.0);
    title.set_hexpand(true);
    title.set_ellipsize(gtk::pango::EllipsizeMode::End);
    face.append(&title);
    if let Some(open) = open {
        face.append(&crate::icons::icon(if open { "down" } else { "right" }, 16));
    } else if chosen {
        face.append(&crate::icons::icon("right", 16));
    }
    row.set_child(Some(&face));
    let (tell, key, unit) = (tell.clone(), step.key.clone(), open.is_some());
    row.connect_clicked(move |_| {
        if unit {
            tell(Act::Unit(key.clone()));
        } else {
            tell(Act::Select(Some(key.clone())));
        }
    });
    row
}

/// One point of the small map, in the plan's own measure (a unit apart is 1): a unit, or one of a
/// unit's own steps, which stand closely round it.
#[derive(Debug, Clone, PartialEq)]
pub struct MiniDot {
    pub x: f64,
    pub y: f64,
    pub radius: f64,
    pub key: String,
    pub title: String,
    pub state: String,
}

/// The plan's points for the small map: the units on the arm of the knowledge map, seen from above
/// (the first at the rim, the last near the middle), each unit's own steps round it.
pub fn mini_dots(course: &Course) -> Vec<MiniDot> {
    let stars = crate::galaxy::arm(course.units.len());
    // So large that the nearest two units are 1 apart, whatever the number of them.
    let apart = |a: usize, b: usize| (stars[a].place.0 - stars[b].place.0).hypot(stars[a].place.2 - stars[b].place.2);
    let least = (0..stars.len()).flat_map(|a| (a + 1..stars.len()).map(move |b| (a, b))).map(|(a, b)| apart(a, b)).fold(f64::MAX, f64::min);
    let spots = stars.iter().map(|star| (star.place.0 / least, star.place.2 / least));
    let mut dots = Vec::new();
    for (unit, spot) in course.units.iter().zip(spots) {
        dots.push(MiniDot { x: spot.0, y: spot.1, radius: 0.17, key: unit.key.clone(), title: unit.title.clone(), state: unit.state.clone() });
        let many = unit.steps.len() as f64;
        for (nth, step) in unit.steps.iter().enumerate() {
            let turn = nth as f64 / many * std::f64::consts::TAU - std::f64::consts::FRAC_PI_2;
            dots.push(MiniDot { x: spot.0 + 0.36 * turn.cos(), y: spot.1 + 0.36 * turn.sin(), radius: 0.06, key: step.key.clone(), title: step.title.clone(), state: step.state.clone() });
        }
    }
    dots
}

/// The dot of a state on the small map: its colour, whether it is filled (else a ring), and whether it has a halo.
pub fn mini_paint(state: &str, asking: bool) -> ((f64, f64, f64), bool, bool) {
    if asking {
        return ((1.0, 1.0, 1.0), true, true);
    }
    match state {
        "known" => ((0.80, 0.86, 0.83), true, false),
        "checked" => ((0.88, 0.94, 0.91), true, true),
        "assumed" => ((0.52, 0.57, 0.55), true, false),
        "to teach" => ((0.70, 0.76, 0.73), false, false),
        "to repair" => ((0.96, 0.72, 0.26), true, false),
        "teaching" => ((1.0, 1.0, 1.0), true, false),
        "skipped" => ((0.38, 0.41, 0.40), false, false),
        _ => ((0.27, 0.30, 0.29), true, false),
    }
}

/// The plan as a small map: a dot a step in the colours of the list, the one being asked white, the
/// chosen one ringed. A click chooses a step, as a click on its row does; resting on one names it.
fn mini_map(course: &Course, asking: &str, view: &View, tell: &Tell) -> gtk::DrawingArea {
    let area = gtk::DrawingArea::new();
    area.set_content_height((PLAN_WIDTH.get() - 24).clamp(180, 420));
    area.set_vexpand(false);
    let dots = Rc::new(mini_dots(course));
    // Where each was last drawn, for the pointer.
    let placed: Rc<RefCell<Vec<(f64, f64, f64)>>> = Rc::new(RefCell::new(Vec::new()));
    let (asking, selected) = (asking.to_string(), view.selected.clone());
    {
        let (dots, placed) = (dots.clone(), placed.clone());
        area.set_draw_func(move |_, cr, wide, high| {
            let (wide, high) = (wide as f64, high as f64);
            let (mut left, mut top, mut right, mut bottom) = (f64::MAX, f64::MAX, f64::MIN, f64::MIN);
            for dot in dots.iter() {
                left = left.min(dot.x - dot.radius);
                right = right.max(dot.x + dot.radius);
                top = top.min(dot.y - dot.radius);
                bottom = bottom.max(dot.y + dot.radius);
            }
            if dots.is_empty() {
                return;
            }
            let scale = ((wide - 28.0) / (right - left).max(0.5)).min((high - 28.0) / (bottom - top).max(0.5)).min(70.0);
            let at = |dot: &MiniDot| ((dot.x - (left + right) / 2.0) * scale + wide / 2.0, (dot.y - (top + bottom) / 2.0) * scale + high / 2.0);
            // The order of the units, as one faint line through them.
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.08);
            cr.set_line_width(1.0);
            let mut first = true;
            for dot in dots.iter().filter(|dot| dot.radius > 0.1) {
                let (x, y) = at(dot);
                if first { cr.move_to(x, y) } else { cr.line_to(x, y) }
                first = false;
            }
            let _ = cr.stroke();
            let mut spots = Vec::with_capacity(dots.len());
            for dot in dots.iter() {
                let (x, y) = at(dot);
                let radius = (dot.radius * scale).clamp(if dot.radius > 0.1 { 3.5 } else { 1.6 }, 9.0);
                spots.push((x, y, radius));
                let ((red, green, blue), filled, halo) = mini_paint(&dot.state, !asking.is_empty() && dot.key == asking);
                if halo {
                    cr.set_source_rgba(red, green, blue, 0.22);
                    cr.arc(x, y, radius + 3.5, 0.0, std::f64::consts::TAU);
                    let _ = cr.fill();
                }
                cr.set_source_rgb(red, green, blue);
                cr.arc(x, y, if filled { radius } else { radius - 0.7 }, 0.0, std::f64::consts::TAU);
                if filled {
                    let _ = cr.fill();
                } else {
                    cr.set_line_width(1.4);
                    let _ = cr.stroke();
                }
                if selected.as_deref() == Some(dot.key.as_str()) {
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.9);
                    cr.set_line_width(1.2);
                    cr.arc(x, y, radius + 4.0, 0.0, std::f64::consts::TAU);
                    let _ = cr.stroke();
                }
            }
            *placed.borrow_mut() = spots;
        });
    }
    let nearest = |placed: &RefCell<Vec<(f64, f64, f64)>>, x: f64, y: f64| -> Option<usize> {
        let placed = placed.borrow();
        let mut best: Option<(usize, f64)> = None;
        for (n, spot) in placed.iter().enumerate() {
            let far = (spot.0 - x).hypot(spot.1 - y);
            if far <= spot.2 + 7.0 && best.is_none_or(|(_, least)| far < least) {
                best = Some((n, far));
            }
        }
        best.map(|(n, _)| n)
    };
    let click = gtk::GestureClick::new();
    {
        let (dots, placed, tell) = (dots.clone(), placed.clone(), tell.clone());
        click.connect_released(move |_, _, x, y| {
            // Found first and let go of: telling redraws the workspace, this map with it.
            let found = nearest(&placed, x, y);
            if let Some(key) = found.and_then(|n| dots.get(n)).map(|dot| dot.key.clone()) {
                tell(Act::Select(Some(key)));
            }
        });
    }
    area.add_controller(click);
    let motion = gtk::EventControllerMotion::new();
    {
        let (dots, placed) = (dots.clone(), placed.clone());
        let weak = area.downgrade();
        motion.connect_motion(move |_, x, y| {
            let Some(area) = weak.upgrade() else { return };
            let found = nearest(&placed, x, y);
            let name = found.and_then(|n| dots.get(n)).map(|dot| dot.title.clone());
            area.set_tooltip_text(name.as_deref());
            area.set_cursor_from_name(name.is_some().then_some("pointer"));
        });
    }
    area.add_controller(motion);
    area
}

fn plan(course: &Course, view: &View, tell: &Tell) -> gtk::Box {
    let side = gtk::Box::new(gtk::Orientation::Vertical, 6);
    side.add_css_class("abel-teach-plan");
    side.set_hexpand(false); // its width is its own: the lesson has the rest
    let fold = plain_button("", Kind::Quiet, Some(if view.plan_folded { "left" } else { "right" }));
    fold.set_tooltip_text(Some(if view.plan_folded { "Show the plan" } else { "Fold the plan away" }));
    let folding = tell.clone();
    fold.connect_clicked(move |_| folding(Act::FoldPlan));
    if view.plan_folded {
        side.append(&fold);
        return side;
    }
    side.set_size_request(PLAN_WIDTH.get(), -1);
    let head = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    head.append(&label("Plan", "abel-teach-name", 10));
    if course.working {
        // The plan as it is written: its titles appear one by one, greyed, and the count follows.
        let now = course.progress.clone().unwrap_or_default();
        let count = label(&so_far(&now), "abel-teach-dim", 30);
        count.set_hexpand(true);
        head.append(&count);
        head.append(&fold);
        side.append(&head);
        let what = if now.unit_title.is_empty() { "Proposed as she writes it; nothing is kept until you accept.".to_string() } else { format!("Proposed steps for: {}", now.unit_title) };
        side.append(&label(&what, "abel-teach-small", 40));
        let rows = gtk::Box::new(gtk::Orientation::Vertical, 1);
        for title in &now.titles {
            rows.append(&proposed_row(title));
        }
        LIVE.with_borrow_mut(|live| {
            if let Some(live) = live.as_mut() {
                live.count = count.downgrade();
                live.rows = rows.downgrade();
                live.shown = now.titles.clone();
            }
        });
        side.append(&scrolled(&rows));
        return side;
    }
    let count = label(&plan_count(course), "abel-teach-dim", 30);
    count.set_hexpand(true);
    head.append(&count);
    let legend = gtk::Label::new(Some("?"));
    legend.add_css_class("abel-badge");
    legend.add_css_class("help");
    legend.set_valign(gtk::Align::Center);
    legend.set_tooltip_text(Some("Grey: nothing known about it yet. Ring: to be taught. Filled: known. Pale: taken as known. Filled with a halo: checked in a lesson. Amber: to repair. White: being taught. The marked row is the step the open session is about."));
    head.append(&legend);
    let shape = plain_button("", Kind::Quiet, Some(if view.plan_map { "log" } else { "app" }));
    shape.set_tooltip_text(Some(if view.plan_map { "Show the plan as a list" } else { "Show the plan as a small map" }));
    let shaping = tell.clone();
    shape.connect_clicked(move |_| shaping(Act::PlanMap));
    head.append(&shape);
    head.append(&fold);
    side.append(&head);
    if course.units.is_empty() {
        side.append(&label(if course.working { "She is working on it." } else { "No plan yet. It is made from the goal and the material." }, "abel-teach-small", 36));
        return side;
    }
    let rows = gtk::Box::new(gtk::Orientation::Vertical, 1);
    let asking = course.lesson.as_ref().filter(|lesson| !lesson.ended).map(|lesson| lesson.step.as_str()).unwrap_or("");
    for unit in &course.units {
        let open = view.unfolded.contains(&unit.key);
        rows.append(&plan_row(unit, false, if unit.steps.is_empty() { None } else { Some(open) }, asking, view, tell));
        if open {
            for step in &unit.steps {
                rows.append(&plan_row(step, true, None, asking, view, tell));
            }
        }
    }
    if view.plan_map {
        side.append(&mini_map(course, asking, view, tell));
    } else {
        side.append(&scrolled(&rows));
    }
    // The chosen step: what it is, what it needs, where it is in the material.
    if let Some(step) = view.selected.as_deref().and_then(|key| found(course, key)) {
        let detail = gtk::Box::new(gtk::Orientation::Vertical, 6);
        detail.add_css_class("abel-teach-detail");
        detail.append(&label(&step.title, "abel-teach-name", 36));
        if !step.covers.is_empty() {
            detail.append(&label(&format!("Covers: {}", step.covers), "abel-teach-small", 42));
        }
        if !step.why.is_empty() {
            detail.append(&label(&step.why, "abel-teach-dim", 42));
        }
        if !step.needs.is_empty() {
            detail.append(&label(&format!("Needs: {}", step.needs.join("; ")), "abel-teach-small", 44));
        }
        for place in step.places.iter().take(6) {
            let chip = label(&if place.heading.is_empty() { place.file.clone() } else { format!("{}  ›  {}", place.file, place.heading) }, "abel-teach-tag", 40);
            chip.set_wrap(false);
            chip.set_ellipsize(gtk::pango::EllipsizeMode::Middle);
            chip.set_halign(gtk::Align::Start);
            chip.set_tooltip_text(Some(&format!("{}: {}", place.file, place.heading)));
            detail.append(&place_chip(chip, course.id, &place.file, &place.heading, place.open, tell));
        }
        if !step.records.is_empty() {
            detail.append(&label("On record", "abel-teach-dim", 30));
            for record in &step.records {
                let row = gtk::Box::new(gtk::Orientation::Horizontal, 6);
                let words = label(&record.text, "abel-teach-small", 34);
                words.set_hexpand(true);
                if record.kind == "confusion" && !record.repaired {
                    words.add_css_class("warn");
                }
                words.set_tooltip_text(Some(match (record.kind.as_str(), record.repaired) {
                    ("confusion", true) => "A confusion, repaired since",
                    ("confusion", false) => "A confusion, still to repair",
                    ("owner", _) => "Decided by you",
                    _ => "Something you showed you understand",
                }));
                row.append(&words);
                let forget = sure_as("", &format!("/course forget {}", record.id), "danger", tell);
                forget.set_tooltip_text(Some("Forget this record"));
                forget.set_valign(gtk::Align::Start);
                row.append(&forget);
                detail.append(&row);
            }
        }
        if !course.working {
            // The owner's word on a step, either way.
            let mark = gtk::Box::new(gtk::Orientation::Horizontal, 6);
            mark.set_margin_top(2);
            if !matches!(step.state.as_str(), "known" | "assumed" | "checked" | "skipped") {
                let known = run("I know this", Kind::Quiet, None, format!("/course mark {} known", step.key), tell);
                known.set_tooltip_text(Some("Mark it as known by you: it is not taught"));
                mark.append(&known);
            } else {
                let teach = run("Teach me this", Kind::Quiet, None, format!("/course mark {} teach", step.key), tell);
                teach.set_tooltip_text(Some("Mark it as not known: lessons come to it"));
                mark.append(&teach);
            }
            detail.append(&mark);
        }
        if is_unit(course, &step.key) && course.large && !course.working {
            let words = if step.steps.is_empty() { "Plan its steps" } else { "Plan its steps again" };
            let own = run(words, if step.steps.is_empty() { Kind::Secondary } else { Kind::Quiet }, None, format!("/course unit {}", step.key), tell);
            own.set_halign(gtk::Align::Start);
            own.set_margin_top(4);
            detail.append(&own);
        }
        side.append(&detail);
    }
    side
}

/// The whole workspace as it stands. `said` is the answer to the last button pressed here.
pub fn build(ws: &Workspace, view: &View, said: &str, tell: &Tell) -> gtk::Widget {
    let root = gtk::Box::new(gtk::Orientation::Horizontal, 0);
    root.add_css_class("abel-teach");
    root.add_css_class("abel-page"); // the window's buttons, fields, switches and segments
    root.set_vexpand(true);
    root.set_hexpand(true);
    if ws.courses.is_empty() {
        let middle = empty(tell);
        middle.set_hexpand(true);
        root.append(&middle);
        return root.upcast();
    }
    let Some(course) = &ws.open else {
        let all = list(ws, said, tell);
        all.set_hexpand(true);
        root.append(&all);
        return root.upcast();
    };
    root.append(&sidebar(ws, course, view, tell));
    match &course.lesson {
        Some(lesson) => {
            let main = gtk::Box::new(gtk::Orientation::Vertical, 0);
            main.set_hexpand(true);
            // What a button pressed here answered (a refusal, mostly) stands over the session.
            let line = gtk::Box::new(gtk::Orientation::Vertical, 0);
            line.set_margin_start(26);
            says(&line, ws, said);
            main.append(&line);
            main.append(&crate::lesson::build(course, lesson, tell));
            root.append(&main);
        }
        None => root.append(&overview(ws, course, view, said, tell)),
    }
    let column = plan(course, view, tell);
    if !view.plan_folded {
        root.append(&grip(&column, tell));
    }
    root.append(&column);
    root.upcast()
}

// --- the new-course dialog ----------------------------------------------------------------------------

pub enum Asked {
    Cancel,
    Pick { folder: bool },
    Create { title: String, goal: String, language: String, paths: Vec<String>, plan: bool },
}

/// A course made with the pointer: its title, its goal, its language and its material, no syntax.
pub struct Dialog {
    pub root: gtk::Box,
    title: gtk::Entry,
    goal: gtk::TextView,
    language: Rc<RefCell<String>>,
    languages: gtk::Box,
    paths: Rc<RefCell<Vec<String>>>,
    listed: gtk::Box,
    plan: gtk::Switch,
    create: gtk::Button,
    busy: Cell<bool>,
}

impl Dialog {
    pub fn new(asked: impl Fn(Asked) + 'static) -> Rc<Dialog> {
        let asked: Rc<dyn Fn(Asked)> = Rc::new(asked);
        let root = gtk::Box::new(gtk::Orientation::Vertical, 4);
        root.add_css_class("abel-dialog");
        root.add_css_class("abel-page");
        root.set_halign(gtk::Align::Center);
        root.set_valign(gtk::Align::Center);
        root.set_vexpand(true);
        root.set_size_request(520, -1);
        root.set_visible(false);
        let named = |text: &str, class: &str| {
            let label = gtk::Label::new(Some(text));
            label.add_css_class(class);
            label.set_xalign(0.0);
            label.set_wrap(true);
            label
        };
        root.append(&named("New course", "abel-dialog-title"));
        root.append(&named("Title", "abel-dialog-label"));
        let title = gtk::Entry::new();
        title.set_placeholder_text(Some("For example: Linear algebra"));
        title.set_max_length(120);
        root.append(&title);
        root.append(&named("Goal", "abel-dialog-label"));
        root.append(&named("What you want to be able to do at the end. The plan is made towards it.", "abel-dialog-note"));
        let goal = gtk::TextView::new();
        goal.set_wrap_mode(gtk::WrapMode::WordChar);
        goal.set_pixels_above_lines(2); // the tops of capitals stay inside what is drawn again (agent_card::writing)
        goal.set_pixels_inside_wrap(2); // and above every wrapped line, not only a paragraph's first
        goal.set_size_request(-1, 72);
        goal.set_accepts_tab(false);
        root.append(&goal);
        root.append(&named("Language", "abel-dialog-label"));
        let language = Rc::new(RefCell::new("en".to_string()));
        let chosen = language.clone();
        let languages = segment(&[("en", "English"), ("pt", "Português")], "en", move |value| {
            chosen.replace(value.to_string());
        });
        root.append(&languages);
        root.append(&named("Material", "abel-dialog-label"));
        root.append(&named("Your notes, slides and PDFs. Optional: without any she teaches from what she knows.", "abel-dialog-note"));
        let drop = gtk::Box::new(gtk::Orientation::Vertical, 8);
        drop.add_css_class("abel-drop");
        drop.set_margin_top(4);
        let hint = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        hint.set_halign(gtk::Align::Center);
        hint.append(&crate::icons::icon("folder", 16));
        hint.append(&named("Drop files or folders here", "abel-dialog-note"));
        drop.append(&hint);
        let adding = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        adding.set_halign(gtk::Align::Center);
        for (words, folder) in [("Add files", false), ("Add folder", true)] {
            let add = plain_button(words, Kind::Secondary, None);
            let asked = asked.clone();
            add.connect_clicked(move |_| asked(Asked::Pick { folder }));
            adding.append(&add);
        }
        drop.append(&adding);
        let listed = gtk::Box::new(gtk::Orientation::Vertical, 4);
        drop.append(&listed);
        root.append(&drop);
        let begin = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        begin.set_margin_top(12);
        let plan = gtk::Switch::new();
        plan.set_active(true);
        plan.set_valign(gtk::Align::Center);
        begin.append(&plan);
        begin.append(&named("Make the plan right away (it takes a minute or two)", "abel-dialog-note"));
        root.append(&begin);
        let foot = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        foot.set_halign(gtk::Align::End);
        foot.set_margin_top(14);
        let cancel = plain_button("Cancel", Kind::Quiet, None);
        let create = plain_button("Create course", Kind::Primary, None);
        create.set_sensitive(false);
        foot.append(&cancel);
        foot.append(&create);
        root.append(&foot);

        let dialog = Rc::new(Dialog { root, title, goal, language, languages, paths: Rc::new(RefCell::new(Vec::new())), listed, plan, create, busy: Cell::new(false) });
        let weak = Rc::downgrade(&dialog);
        dialog.title.connect_changed(move |title| {
            if let Some(dialog) = weak.upgrade() {
                dialog.create.set_sensitive(!title.text().trim().is_empty());
            }
        });
        let leave = asked.clone();
        cancel.connect_clicked(move |_| leave(Asked::Cancel));
        let (weak, make) = (Rc::downgrade(&dialog), asked.clone());
        dialog.create.connect_clicked(move |_| {
            if let Some(dialog) = weak.upgrade() {
                if let Some(course) = dialog.filled() {
                    make(course);
                }
            }
        });
        // Dropped from the file manager: the same as chosen in the file window.
        let target = gtk::DropTarget::new(gdk::FileList::static_type(), gdk::DragAction::COPY);
        let weak = Rc::downgrade(&dialog);
        target.connect_drop(move |_, value, _, _| {
            let (Some(dialog), Ok(files)) = (weak.upgrade(), value.get::<gdk::FileList>()) else { return false };
            dialog.add(files.files().iter().filter_map(|file| file.path().and_then(|path| path.to_str().map(str::to_string))).collect());
            true
        });
        let over = drop.downgrade();
        target.connect_enter(move |_, _, _| {
            if let Some(drop) = over.upgrade() {
                drop.add_css_class("over");
            }
            gdk::DragAction::COPY
        });
        let over = drop.downgrade();
        target.connect_leave(move |_| {
            if let Some(drop) = over.upgrade() {
                drop.remove_css_class("over");
            }
        });
        drop.add_controller(target);
        dialog
    }

    fn filled(&self) -> Option<Asked> {
        let title = self.title.text().trim().to_string();
        if title.is_empty() || self.busy.get() {
            return None;
        }
        let buffer = self.goal.buffer();
        let goal = one_line(buffer.text(&buffer.start_iter(), &buffer.end_iter(), false).as_str());
        Some(Asked::Create { title, goal, language: self.language.borrow().clone(), paths: self.paths.borrow().clone(), plan: self.plan.is_active() })
    }

    /// Opened afresh: nothing of the last course left in it.
    pub fn open(&self) {
        self.title.set_text("");
        self.goal.buffer().set_text("");
        self.language.replace("en".to_string());
        let mut at = 0;
        let mut one = self.languages.first_child();
        while let Some(button) = one {
            if at == 0 { button.add_css_class("on") } else { button.remove_css_class("on") }
            at += 1;
            one = button.next_sibling();
        }
        self.paths.borrow_mut().clear();
        self.plan.set_active(true);
        self.list();
        self.root.set_visible(true);
        self.title.grab_focus();
    }

    pub fn close(&self) {
        self.root.set_visible(false);
    }

    pub fn is_open(&self) -> bool {
        self.root.is_visible()
    }

    /// Places chosen in the file window or dropped: each once, at most forty.
    pub fn add(&self, more: Vec<String>) {
        {
            let mut paths = self.paths.borrow_mut();
            for path in more {
                if paths.len() < 40 && !paths.contains(&path) && path.chars().count() < 1000 && !path.chars().any(char::is_control) {
                    paths.push(path);
                }
            }
        }
        self.list();
    }

    fn list(&self) {
        while let Some(row) = self.listed.first_child() {
            self.listed.remove(&row);
        }
        let paths = self.paths.borrow().clone();
        for path in paths {
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            let name = gtk::Label::new(Some(&path));
            name.add_css_class("abel-dialog-note");
            name.set_xalign(0.0);
            name.set_hexpand(true);
            name.set_ellipsize(gtk::pango::EllipsizeMode::Start);
            row.append(&name);
            let out = plain_button("", Kind::Danger, Some("close"));
            out.set_tooltip_text(Some("Leave it out"));
            let (held, listed) = (self.paths.clone(), row.downgrade());
            out.connect_clicked(move |_| {
                held.borrow_mut().retain(|kept| *kept != path);
                if let Some(row) = listed.upgrade() {
                    row.set_visible(false);
                }
            });
            row.append(&out);
            self.listed.append(&row);
        }
    }
}

/// The field over the sessions inside a drawn workspace, if it has one.
pub fn find_field(root: &gtk::Widget) -> Option<gtk::Entry> {
    named(root, FIND).and_then(|field| field.downcast().ok())
}

/// The widget of this name in the tree under `root`.
pub fn named(root: &gtk::Widget, name: &str) -> Option<gtk::Widget> {
    if root.widget_name() == name {
        return Some(root.clone());
    }
    let mut child = root.first_child();
    while let Some(one) = child {
        if let Some(found) = named(&one, name) {
            return Some(found);
        }
        child = one.next_sibling();
    }
    None
}

/// Run something once the widget tree has settled (a file window closing, a rebuild).
pub fn soon(work: impl FnOnce() + 'static) {
    glib::idle_add_local_once(work);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn course(json: &str) -> Course {
        serde_json::from_str(json).unwrap()
    }

    #[test]
    fn a_path_is_one_word_of_a_command_or_not_sent() {
        assert_eq!(quoted("/srv/My notes/Algebra").as_deref(), Some("'/srv/My notes/Algebra'"));
        assert_eq!(quoted("/tmp/it's here").as_deref(), Some("'/tmp/it'\\''s here'"));
        assert_eq!((quoted(""), quoted("/tmp/a\nb"), quoted(&"x".repeat(901))), (None, None, None));
    }

    #[test]
    fn the_count_says_what_it_counts_and_matches_the_plan() {
        let large = course(r#"{"id": 1, "counted": "units", "total": 38, "done": 10}"#);
        assert_eq!((progress_of(&large).as_str(), (share(&large) * 100.0).round() as i32), ("10 of 38 units done", 26));
        assert_eq!(progress_of(&course(r#"{"id": 1, "counted": "steps", "total": 9, "done": 0}"#)), "0 of 9 steps done");
        let none = course(r#"{"id": 1}"#);
        assert_eq!((progress_of(&none).as_str(), share(&none)), ("No plan yet", 0.0));
    }

    #[test]
    fn one_status_with_its_time_and_a_failed_plan_is_tried_again_the_same_way() {
        assert_eq!((status("loading", 7).as_str(), status("planning", 48).as_str(), status("planning", 125).as_str()), ("Loading the model… 7 s", "Making the plan… 48 s", "Making the plan… 2 min 05 s"));
        let failed = course(r#"{"id": 1, "failed": {"unit": "", "why": "The model went silent for 60 s, so I stopped waiting."}}"#);
        assert_eq!(again_line(failed.failed.as_ref().unwrap()), "/course plan");
        assert_eq!(again_line(&Failed { unit: "cloud".into(), why: String::new() }), "/course unit cloud");
        assert_eq!(next(&course(r#"{"id": 1, "working": true, "stage": "loading", "elapsed": 3}"#)), Next::Wait);
    }

    #[test]
    fn a_place_opens_only_when_the_core_knows_where_its_file_is() {
        let place: Place = serde_json::from_str(r#"{"file": "a.md", "heading": "H", "open": 12}"#).unwrap();
        assert_eq!(place_command(3, place.open, &place.heading).as_deref(), Some("/course place 3 12 H"));
        assert_eq!(place_command(3, 12, "Two\nlines ").as_deref(), Some("/course place 3 12 Two lines"), "one line");
        assert_eq!(place_command(3, 12, "").as_deref(), Some("/course place 3 12"));
        let old: Place = serde_json::from_str(r#"{"file": "a.md", "heading": "H"}"#).unwrap(); // an older core, or a file from before
        assert_eq!((place_command(3, old.open, "H"), place_command(0, 12, "H")), (None, None));
    }

    #[test]
    fn the_small_map_has_a_dot_a_step_with_a_unit_s_own_steps_round_it() {
        let step = |key: &str, state: &str, steps: Vec<StepLine>| StepLine { key: key.into(), title: key.to_uppercase(), state: state.into(), steps, ..Default::default() };
        let course = Course { id: 1, units: vec![step("a", "known", vec![step("a.1", "checked", vec![]), step("a.2", "", vec![])]), step("b", "to teach", vec![]), step("c", "", vec![])], ..Default::default() };
        let dots = mini_dots(&course);
        assert_eq!(dots.iter().map(|dot| dot.key.as_str()).collect::<Vec<_>>(), ["a", "a.1", "a.2", "b", "c"]);
        assert!(dots[1].radius < dots[0].radius && (dots[1].x - dots[0].x).hypot(dots[1].y - dots[0].y) < 0.5 && dots[1] != dots[2]);
        assert!((dots[0].x - dots[3].x).hypot(dots[0].y - dots[3].y) > 0.5); // units stand apart
        // Every state looks its own; the one being asked is white with a halo whatever its state.
        let all = ["not reached", "to teach", "known", "assumed", "teaching", "checked", "to repair", "skipped"];
        let mut seen = Vec::new();
        for state in all {
            let paint = mini_paint(state, false);
            assert!(!seen.contains(&paint), "{state}");
            seen.push(paint);
        }
        assert_eq!(mini_paint("to teach", true), ((1.0, 1.0, 1.0), true, true));
        assert!(mini_dots(&Course::default()).is_empty());
    }

    #[test]
    fn every_state_has_its_own_dot_and_the_plan_counts_what_was_measured() {
        let all = ["not reached", "to teach", "known", "assumed", "teaching", "checked", "to repair", "skipped"];
        let dots: Vec<_> = all.iter().map(|state| dot_of(state)).collect();
        assert_eq!(dots[0], None);
        let mut seen = std::collections::HashSet::new();
        assert!(dots.iter().all(|dot| seen.insert(*dot)));
        let mut course = Course { id: 1, total: 35, done: 0, counted: "units".into(), ..Default::default() };
        assert_eq!(plan_count(&course), "0 of 35 units done");
        course.measured = 35;
        assert_eq!(plan_count(&course), "35 measured, 0 checked");
        assert_eq!((plan_width(1500.0, 1100.0), plan_width(1500.0, 1490.0), plan_width(1500.0, 0.0)), (400, PLAN - 60, 720));
        // Dragged no wider than leaves the lesson its room: the plan would fold away the moment it was let go.
        assert_eq!((widest(PLAN_ROOM), widest(PLAN_ROOM + 100), widest(500)), (PLAN, PLAN + 100, PLAN - 60));
        let mut view = View::default();
        view.fit(PLAN_ROOM + 100);
        PLAN_WIDTH.set(widest(PLAN_ROOM + 100));
        assert!(!view.fit(PLAN_ROOM + 100) && !view.plan_folded);
        PLAN_WIDTH.set(PLAN);
    }

    #[test]
    fn sessions_are_filtered_and_a_lesson_says_why_it_cannot_start() {
        let line = |id: u64, kind: &str| SessionLine { id, kind: kind.into(), ..Default::default() };
        let all = vec![line(3, "practice"), line(2, "lesson"), line(1, "measure")];
        let ids = |filter: &str| filtered(&all, filter).iter().map(|one| one.id).collect::<Vec<_>>();
        assert_eq!((ids(""), ids("teaching"), ids("practice")), (vec![3, 2, 1], vec![2, 1], vec![3]));
        let keys = SessionLine { id: 4, kind: "lesson".into(), title: "Who holds keys".into(), status: "Checked: Keys".into(), when: "2026-12-14 21:00".into(), ended: true };
        assert!(matches(&keys, "") && matches(&keys, "  KEYS lesson") && matches(&keys, "12-14") && !matches(&keys, "keys practice"));
        assert_eq!((teacher_line("far", false).as_str(), teacher_line("far", true).as_str(), teacher_line("local", true).as_str()), ("/course teacher far", "/course teacher far plan", "/course teacher local"));
        let next = |kind: &str| Course { id: 1, next: Some(NextUp { kind: kind.into(), title: "Tickets".into(), unit: "tickets".into() }), ..Default::default() };
        assert_eq!(no_lesson(&next("step")), None);
        assert!(no_lesson(&next("plan")).unwrap().contains("\"Tickets\" has no steps of its own yet"));
        assert!(no_lesson(&next("done")).unwrap().contains("behind you") && no_lesson(&Course::default()).unwrap().contains("plan comes first"));
        let read: Course = serde_json::from_str(r#"{"id": 1, "sessions": [{"id": 2, "kind": "lesson", "title": "Keys", "status": "Checked: Keys", "when": "2026-12-14 21:00", "ended": false}],
            "lesson": {"id": 2, "kind": "lesson", "awaiting": "next"}, "can_practise": true, "units": [{"key": "a", "records": [{"id": 1, "kind": "confusion", "text": "x", "repaired": true}]}]}"#).unwrap();
        assert_eq!((read.sessions[0].status.as_str(), read.lesson.unwrap().awaiting.as_str(), read.can_practise, read.units[0].records[0].repaired), ("Checked: Keys", "next", true, true));
    }

    #[test]
    fn the_plan_folds_itself_when_teach_is_narrow_and_comes_back_after() {
        let mut view = View::default();
        assert!(!view.fit(PLAN_ROOM) && !view.plan_folded, "room enough: nothing changes");
        assert!(view.fit(PLAN_ROOM - 1) && view.plan_folded);
        assert!(!view.fit(PLAN_ROOM - 50), "still narrow: no new build");
        assert!(view.fit(PLAN_ROOM + 200) && !view.plan_folded, "wide again: the plan is back");
        // Folded by the owner: it stays folded whatever the width does.
        view.plan_folded = true;
        view.fit(PLAN_ROOM - 1);
        view.fit(PLAN_ROOM);
        assert!(view.plan_folded);
        // Unfolded by the owner while narrow: theirs, and kept when it widens.
        view.fit(PLAN_ROOM - 1);
        view.plan_folded = false;
        view.fit(PLAN_ROOM);
        assert!(!view.plan_folded);
    }

    #[test]
    fn the_plan_being_written_says_how_far_it_is() {
        let now = |stage: &str, what: &str, titles: &[&str], chars: u64| Progress { stage: stage.into(), what: what.into(), titles: titles.iter().map(|t| t.to_string()).collect(), chars, ..Default::default() };
        assert_eq!(so_far(&now("planning", "units", &["a", "b", "c"], 9000)), "3 units so far");
        assert_eq!(so_far(&now("planning", "units", &["a"], 900)), "1 unit so far");
        assert_eq!(so_far(&now("planning", "steps", &[], 3400)), "thinking, 3,400 characters so far");
        assert_eq!((so_far(&now("planning", "steps", &[], 0)).as_str(), so_far(&now("loading", "units", &[], 0)).as_str()), ("nothing written yet", ""));
        assert_eq!((grouped(0), grouped(999), grouped(1000), grouped(1234567)), ("0".to_string(), "999".to_string(), "1,000".to_string(), "1,234,567".to_string()));
        let diff = Diff { added: vec!["A".into()], removed: vec!["B".into(), "C".into()], changed: vec![], lost: vec!["B".into()], same: 30 };
        assert_eq!((diff_line(&diff).as_str(), diff_line(&Diff::default()).as_str()), ("1 added, 2 removed, 30 unchanged", "The same as the plan there is."));
    }

    #[test]
    fn one_thing_moves_a_course_on() {
        let step = r#"{"key": "osi", "title": "OSI", "steps": [{"key": "osi.layers", "title": "Layers"}]}"#;
        assert_eq!(next(&course(r#"{"id": 1}"#)), Next::MakePlan);
        assert_eq!(next(&course(r#"{"id": 1, "working": true, "draft": {"steps": []}}"#)), Next::Wait);
        assert_eq!(next(&course(r#"{"id": 1, "draft": {"steps": []}}"#)), Next::Accept);
        let planned = course(&format!(r#"{{"id": 1, "units": [{step}]}}"#));
        assert_eq!(next(&planned), Next::Learn);
        assert_eq!(found(&planned, "osi.layers").map(|step| step.title.as_str()), Some("Layers"));
        assert_eq!((dot_of("checked"), dot_of("teaching"), dot_of("to repair"), dot_of("not reached"), dot_of("x y")), (Some("checked"), Some("current"), Some("repair"), None, None));
        assert!(is_unit(&planned, "osi") && !is_unit(&planned, "osi.layers") && found(&planned, "nope").is_none());
    }

    #[test]
    fn the_workspace_of_the_core_is_read_and_unknown_parts_do_not_break_it() {
        let ws: Workspace = serde_json::from_str(
            r#"{"type": "teach", "courses": [{"id": 3, "title": "Algorithms", "goal": "", "steps": 0, "files": 1, "new": true}], "said": "1 file added.",
                "open": {"id": 3, "title": "Algorithms", "language": "pt", "predict": true, "files_count": 1, "chars": 1500000, "counted": "steps",
                         "files": [{"id": 9, "name": "week1.md", "kind": "markdown", "note": "Markdown, 2 sections", "local_only": false}], "draft": null}}"#,
        )
        .unwrap();
        let open = ws.open.unwrap();
        assert_eq!((ws.courses[0].id, open.language.as_str(), open.files[0].id, open.draft), (3, "pt", 9, None));
        assert_eq!(size_words(open.files_count, open.chars), "1 file, 1.5 million characters");
        assert_eq!(one_line("  Pass the\n exam \t soon "), "Pass the exam soon");
    }
}

#[cfg(test)]
mod by_hand {
    use super::*;

    /// How narrow Teach can be in each of its states: the window's Teach page is about 830 px wide when
    /// the window is 1100 (its left column takes the rest).
    #[test]
    #[ignore]
    fn by_hand() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let css = gtk::CssProvider::new(); // the window's own style: its paddings count
        css.load_from_string(&format!("@define-color abel_accent #45e0a0; {}{}{}{}{}", crate::chat::CSS, crate::page_view::CSS, CSS, crate::lesson::CSS, crate::desk_list::CSS));
        gtk::style_context_add_provider_for_display(&gtk::gdk::Display::default().unwrap(), &css, 900);
        let tell: Tell = Rc::new(|_| {});
        let course: Course = serde_json::from_str(r#"{"id": 1, "title": "Algorithms", "goal": "Know the classic ones", "sessions": [{"id": 2, "kind": "lesson", "title": "Merge sort", "status": "Waiting for your answer", "when": "2026-12-16 16:48", "ended": false}],
            "lesson": {"id": 2, "kind": "lesson", "awaiting": "answer", "step": "a", "phase": "check", "text": "You have two sorted halves. How many looks would you expect it to take?"},
            "steps": [{"key": "a", "title": "Merge sort", "state": "teaching"}, {"key": "b", "title": "Quicksort with a long name for a step", "state": ""}]}"#).unwrap();
        let line = CourseLine { id: 1, title: "Algorithms".into(), goal: "Know the classic ones".into(), steps: 10, files: 3 };
        let mut overview = course.clone();
        overview.lesson = None;
        let cases = [
            ("courses", Workspace { courses: vec![line.clone()], ..Workspace::default() }, View::default()),
            ("overview", Workspace { courses: vec![line.clone()], open: Some(overview), ..Workspace::default() }, View::default()),
            ("lesson", Workspace { courses: vec![line.clone()], open: Some(course.clone()), ..Workspace::default() }, View::default()),
            ("lesson, plan folded", Workspace { courses: vec![line], open: Some(course), ..Workspace::default() }, View { plan_folded: true, ..View::default() }),
        ];
        let mut wide = Vec::new();
        for (name, ws, view) in cases {
            let root = build(&ws, &view, "", &tell);
            let frame = gtk::Box::new(gtk::Orientation::Vertical, 0);
            frame.add_css_class("abel-outer");
            frame.add_css_class("abel-app");
            frame.append(&root);
            let root = frame;
            let (least, _, _, _) = root.measure(gtk::Orientation::Horizontal, -1);
            println!("{name}: at least {least} px");
            wide.push((name, least));
        }
        // With the plan beside a lesson, Teach is at least PLAN_ROOM wide; narrower, it is folded and all fits 820.
        assert!(wide.iter().all(|(name, least)| *least <= if matches!(*name, "overview" | "lesson") { PLAN_ROOM } else { 820 }), "{wide:?}");
        // As a narrow window shows it: the plan folded by itself.
        let mut view = View::default();
        assert!(view.fit(830) && view.plan_folded);
        let ws = Workspace { courses: vec![CourseLine { id: 1, title: "Algorithms".into(), ..CourseLine::default() }], open: Some(serde_json::from_str(r#"{"id": 1, "title": "Algorithms", "goal": "Know the classic ones",
            "lesson": {"id": 2, "kind": "lesson", "awaiting": "answer", "step": "a", "phase": "check", "text": "You have two sorted halves. How many looks would you expect it to take to make one sorted list of them?"},
            "steps": [{"key": "a", "title": "Merge sort", "state": "teaching"}]}"#).unwrap()), ..Workspace::default() };
        let frame = gtk::Box::new(gtk::Orientation::Vertical, 0);
        frame.add_css_class("abel-outer");
        frame.add_css_class("abel-app");
        frame.append(&build(&ws, &view, "", &tell));
        let window = gtk::Window::builder().default_width(830).default_height(640).child(&frame).build();
        window.present();
        crate::plan_view::by_hand::wait(400);
        assert!(frame.width() <= 830, "no sideways scrolling: {}", frame.width());
        if let Ok(folder) = std::env::var("PLAN_SHOTS") {
            crate::plan_view::by_hand::save(&frame, &format!("{folder}/teach-830.png"));
        }
        window.destroy();
    }
}
