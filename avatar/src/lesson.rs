//! A course session on screen: a lesson, practice, or finding out what the owner knows. What was
//! said, where it is (the core decides that), and the one thing to do now, in a card at the foot.
//! Presentation only: every button is one of the core's commands, an answer is one message.

use gtk::glib;
use gtk::prelude::*;
use gtk4 as gtk;
use serde::Deserialize;
use std::cell::RefCell;

use crate::page_view::plain_button;
use crate::pages::Kind;
use crate::teach::{label, run, scrolled, sure_as, Act, Course, Place, Tell};

pub const CSS: &str = "
.abel-outer label.abel-teach-warn { color: #e6b450; font-size: 12px; }
.abel-lesson { padding: 6px 26px 14px 26px; }
.abel-outer label.abel-lesson-over { color: #8b93a1; font-size: 12.5px; }
.abel-lesson-steps { margin-top: 2px; }
.abel-outer label.abel-lesson-phase { color: #808897; font-size: 12.5px; padding: 2px 0; }
.abel-outer label.abel-lesson-phase.now { color: @abel_accent; font-weight: 600; }
.abel-outer label.abel-lesson-phase.done { color: #aab1bd; }
.abel-outer label.abel-lesson-arrow { color: #808897; font-size: 12px; }
.abel-lesson-turns { padding: 4px 2px 10px 2px; }
.abel-outer label.abel-lesson-say { color: #e4e8ee; font-size: 14.5px; }
.abel-outer label.abel-lesson-step { color: #f2f5f9; font-size: 16px; font-weight: 650; margin-top: 14px; }
.abel-lesson-you { background-color: rgba(255,255,255,0.055); border-radius: 14px 14px 4px 14px; padding: 9px 13px; }
.abel-outer .abel-lesson-you label { color: #dfe3ea; font-size: 14px; }
.abel-lesson-code { background-color: rgba(0,0,0,0.32); border-radius: 9px; padding: 9px 12px; }
.abel-outer .abel-lesson-code label { font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', monospace; font-size: 12.5px; color: #cfd6e0; }
.abel-outer label.abel-lesson-note { color: #9aa2af; font-size: 12.5px; padding: 3px 10px; border-radius: 999px; background-color: rgba(255,255,255,0.04); }
.abel-outer label.abel-lesson-note.ok { color: @abel_accent; background-color: alpha(@abel_accent, 0.09); }
.abel-outer label.abel-lesson-note.warn { color: #e9b866; background-color: alpha(#e6b450, 0.09); }
.abel-outer label.abel-lesson-live { color: #aab1bd; font-size: 14.5px; }
.abel-lesson-answer { background-color: rgba(255,255,255,0.035); border-radius: 16px; padding: 12px 14px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.07); }
.abel-lesson-answer textview, .abel-lesson-answer textview text { background-color: transparent; color: #eef1f5; font-size: 14.5px; }
.abel-lesson button.abel-lesson-jump { border-radius: 999px; padding: 4px 12px; min-height: 0; margin-bottom: 10px; background-image: none; background-color: #1b2026; box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.45), 0 4px 14px rgba(0,0,0,0.45); }
.abel-outer .abel-lesson button.abel-lesson-jump label { color: @abel_accent; font-size: 12.5px; }
.abel-lesson progressbar.abel-lesson-bar trough { min-height: 3px; border-radius: 3px; background-color: rgba(255,255,255,0.07); border: none; }
.abel-lesson progressbar.abel-lesson-bar progress { min-height: 3px; border-radius: 3px; background-color: @abel_accent; background-image: none; border: none; }
.abel-lesson-found { padding: 7px 2px; box-shadow: inset 0 1px 0 rgba(255,255,255,0.05); }
.abel-lesson-answer.failed { background-color: alpha(#e6b450, 0.06); box-shadow: inset 0 0 0 1px alpha(#e6b450, 0.3); }
";

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Turn {
    #[serde(default)]
    pub who: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub text: String,
}

/// The session on screen, as the core describes it.
#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Lesson {
    pub id: u64,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub ended: bool,
    #[serde(default)]
    pub step_title: String,
    #[serde(default)]
    pub unit_title: String,
    #[serde(default)]
    pub places: Vec<Place>,
    #[serde(default)]
    pub phase: String,
    #[serde(default)]
    pub predicts: bool,
    #[serde(default)]
    pub count: u64,
    #[serde(default)]
    pub hints: u64,
    #[serde(default)]
    pub turns: Vec<Turn>,
    #[serde(default)]
    pub earlier: u64,
    /// What she waits for: answer, go (on to the check, or a question first), next; empty while she writes.
    #[serde(default)]
    pub awaiting: String,
    /// What she is doing right now, in words; empty when she waits.
    #[serde(default)]
    pub working: String,
    #[serde(default)]
    pub stage: String,
    #[serde(default)]
    pub elapsed: u64,
    #[serde(default)]
    pub said: String,
    #[serde(default)]
    pub failed: String,
    #[serde(default)]
    pub can_disagree: bool,
    /// The step it is about now, by its key in the plan.
    #[serde(default)]
    pub step: String,
    /// While finding out what is known: how far it is.
    #[serde(default)]
    pub measure: Option<Measuring>,
    /// What measuring found, step by step, once it has ended.
    #[serde(default)]
    pub summary: Vec<Found>,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Measuring {
    #[serde(default)]
    pub asked: u64,
    #[serde(default)]
    pub left: u64,
    #[serde(default)]
    pub decided: u64,
}

#[derive(Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Found {
    #[serde(default)]
    pub key: String,
    #[serde(default)]
    pub title: String,
    /// What measuring made of it: known, to teach, assumed.
    #[serde(default)]
    pub found: String,
    /// What the plan says now (the owner may have overruled it since).
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub why: String,
}

// --- rules --------------------------------------------------------------------------------------------

/// The phases of a step as a quiet stepper: (name, "done" | "now" | "").
pub fn stepper(lesson: &Lesson) -> Vec<(&'static str, &'static str)> {
    if lesson.kind != "lesson" {
        return Vec::new();
    }
    let order = ["predict", "explain", "check"];
    let at = match lesson.phase.as_str() {
        "done" => 3,
        phase => order.iter().position(|one| *one == phase).unwrap_or(0),
    };
    [("Predict", 0), ("Explain", 1), ("Check", 2)]
        .into_iter()
        .filter(|(_, index)| *index != 0 || lesson.predicts)
        .map(|(name, index)| (name, if index < at { "done" } else if index == at { "now" } else { "" }))
        .collect()
}

/// What stands over the title: the course, then the unit when the plan has units.
pub fn over(course: &str, lesson: &Lesson) -> String {
    let what = match lesson.kind.as_str() {
        "measure" if lesson.ended => format!("{} asked", if lesson.count == 1 { "1 question".to_string() } else { format!("{} questions", lesson.count) }),
        "measure" if lesson.count > 0 => format!("Finding out what you know, question {}", lesson.count),
        "measure" => "Finding out what you know".to_string(),
        "practice" if lesson.count > 0 => format!("Practice, problem {}", lesson.count),
        "practice" => "Practice".to_string(),
        _ if lesson.unit_title.is_empty() => String::new(),
        _ => lesson.unit_title.clone(),
    };
    if what.is_empty() {
        course.to_string()
    } else {
        format!("{course}   {what}")
    }
}

pub fn title(lesson: &Lesson) -> &str {
    if lesson.step_title.is_empty() {
        &lesson.title
    } else {
        &lesson.step_title
    }
}

/// "Explaining… 12 s", or that the model is being loaded first.
pub fn working_line(lesson: &Lesson, seconds: u64) -> String {
    if lesson.stage == "loading" {
        format!("Loading the model… {seconds} s")
    } else {
        format!("{}… {seconds} s", if lesson.working.is_empty() { "Working" } else { &lesson.working })
    }
}

pub fn hint_words(hints: u64) -> String {
    match hints {
        0 => "Hint".to_string(),
        n if n >= 3 => "No hints left".to_string(),
        n => format!("Another hint ({n} of 3 used)"),
    }
}

/// "Question 28, about 7 left" and how much of the bar is filled.
pub fn measuring_line(now: &Measuring) -> (String, f64) {
    let words = match now.left {
        0 => format!("Question {}, the last one", now.asked.max(1)),
        left => format!("Question {}, about {} left", now.asked.max(1), left),
    };
    let all = now.decided + now.left;
    (words, if all == 0 { 0.0 } else { now.decided as f64 / all as f64 })
}

/// What measuring found, in the owner's words, and whether the plan still says so.
pub fn found_words(one: &Found) -> String {
    let said = |state: &str| match state {
        "known" => "known",
        "assumed" => "taken as known",
        "to teach" => "to teach",
        "checked" => "checked",
        other => other,
    }.to_string();
    let found = said(&one.found);
    let now = said(&one.state);
    if now == found { found } else { format!("{now} (changed by you; found: {found})") }
}

/// Whether the view is at its end, give or take a few pixels.
pub fn at_end(value: f64, upper: f64, page: f64) -> bool {
    value >= upper - page - 28.0
}

/// How a line the core wrote is drawn: "ok", "warn" or plain.
pub fn note_class(kind: &str) -> &'static str {
    match kind {
        "understood" => "ok",
        "partly" | "confused" => "warn",
        _ => "",
    }
}

// --- drawing ------------------------------------------------------------------------------------------

struct Live {
    session: u64,
    text: glib::WeakRef<gtk::Label>,
}

thread_local! {
    static LIVE: RefCell<Option<Live>> = const { RefCell::new(None) };
    /// What is typed into the answer card: kept over a redraw of the workspace, and after it was
    /// sent until the core has taken it (a refused answer, or one sent while the core was away, is
    /// still there to send again).
    static DRAFT: RefCell<Draft> = const { RefCell::new(Draft { key: String::new(), text: String::new(), cursor: 0, sent: false }) };
}

/// The longest answer the core takes in one message.
pub const MAX_ANSWER: usize = 8000;
/// The answer box's name in the widget tree.
pub const ANSWER: &str = "abel-lesson-answer";

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Draft {
    /// The question it answers: another question never gets this text.
    pub key: String,
    pub text: String,
    pub cursor: i32,
    pub sent: bool,
}

/// Which question the answer card asks now: the session, what is awaited, and the step and its round.
pub fn question_key(lesson: &Lesson) -> String {
    format!("{}|{}|{}|{}|{}|{}", lesson.id, lesson.kind, lesson.awaiting, lesson.phase, lesson.step_title, lesson.count)
}

/// The draft as it stands when the session is drawn again. It goes when the question is another
/// one, and when a sent answer was taken (she is working on it); a sent answer that was not taken
/// is a draft again.
pub fn draft_after(draft: &Draft, key: &str, working: bool) -> Draft {
    if draft.key.is_empty() || (draft.sent && working) || (!working && draft.key != key) {
        return Draft::default();
    }
    Draft { sent: draft.sent && working, ..draft.clone() }
}

/// What to say of an answer that is too long to send, or nothing.
pub fn too_long(chars: usize) -> Option<String> {
    (chars > MAX_ANSWER).then(|| format!("Too long to send: {chars} of {MAX_ANSWER} characters. Shorten it, or send it in two parts."))
}

/// Where the owner is in the session: following its end, or reading further up (then it stays put).
#[derive(Clone, Copy)]
struct Scroll {
    session: u64,
    follow: bool,
    from_end: f64,
    lines: usize,
    ended: bool,
}

thread_local! {
    static SCROLL: std::cell::Cell<Scroll> = const { std::cell::Cell::new(Scroll { session: 0, follow: true, from_end: 0.0, lines: 0, ended: false }) };
}

/// The session's text in a view that follows its newest line until the owner scrolls up, and a
/// small button to jump back down when something new has arrived meanwhile.
fn following(list: &gtk::Box, lesson: &Lesson) -> (gtk::Overlay, gtk::ScrolledWindow) {
    let scroller = scrolled(list);
    let lines = lesson.turns.len() + lesson.earlier as usize;
    let mut now = SCROLL.get();
    let mut unseen = false;
    if now.session != lesson.id {
        // Another session: at its end, or for a finished measuring at its top, where the summary is.
        let top = lesson.ended && lesson.kind == "measure";
        now = Scroll { session: lesson.id, follow: !top, from_end: f64::MAX, lines, ended: lesson.ended };
    } else if lesson.ended && !now.ended && lesson.kind == "measure" {
        now = Scroll { follow: false, from_end: f64::MAX, ended: true, ..now };
    } else if !now.follow && lines != now.lines {
        unseen = true;
    }
    now.lines = lines;
    now.ended = lesson.ended;
    SCROLL.set(now);
    let jump = gtk::Button::new();
    jump.add_css_class("abel-lesson-jump");
    jump.set_focus_on_click(false);
    let face = gtk::Box::new(gtk::Orientation::Horizontal, 5);
    face.append(&crate::icons::icon("down", 16));
    face.append(&gtk::Label::new(Some("New")));
    jump.set_child(Some(&face));
    jump.set_halign(gtk::Align::Center);
    jump.set_valign(gtk::Align::End);
    jump.set_tooltip_text(Some("Go to the newest line"));
    jump.set_visible(unseen);
    let adjustment = scroller.vadjustment();
    // A view that was just built settles for a moment: until then it is put where the owner was.
    let settling = std::rc::Rc::new(std::cell::Cell::new(true));
    {
        let settling = settling.clone();
        glib::timeout_add_local_once(std::time::Duration::from_millis(400), move || settling.set(false));
    }
    {
        let (settling, jump) = (settling.clone(), jump.downgrade());
        adjustment.connect_changed(move |adjustment| {
            let now = SCROLL.get();
            if now.follow || settling.get() {
                // A moment later: the view is still being laid out when it says that it grew.
                let (adjustment, settling) = (adjustment.clone(), settling.clone());
                glib::idle_add_local_once(move || {
                    let now = SCROLL.get();
                    let end = (adjustment.upper() - adjustment.page_size()).max(0.0);
                    if now.follow {
                        adjustment.set_value(end);
                    } else if settling.get() {
                        adjustment.set_value((adjustment.upper() - now.from_end).clamp(0.0, end));
                    }
                });
            } else if let Some(jump) = jump.upgrade() {
                jump.set_visible(true); // it grew while they read further up
            }
        });
    }
    {
        let jump = jump.downgrade();
        adjustment.connect_value_changed(move |adjustment| {
            if settling.get() {
                return;
            }
            let mut now = SCROLL.get();
            now.follow = at_end(adjustment.value(), adjustment.upper(), adjustment.page_size());
            now.from_end = adjustment.upper() - adjustment.value();
            SCROLL.set(now);
            if now.follow {
                if let Some(jump) = jump.upgrade() {
                    jump.set_visible(false);
                }
            }
        });
    }
    {
        let adjustment = adjustment.clone();
        jump.connect_clicked(move |jump| {
            let mut now = SCROLL.get();
            now.follow = true;
            SCROLL.set(now);
            adjustment.set_value((adjustment.upper() - adjustment.page_size()).max(0.0));
            jump.set_visible(false);
        });
    }
    let over = gtk::Overlay::new();
    over.set_child(Some(&scroller));
    over.add_overlay(&jump);
    over.set_vexpand(true);
    (over, scroller)
}

/// More of the turn she is writing: put into the page in place.
pub fn piece(session: u64, text: &str) {
    LIVE.with_borrow(|live| {
        let Some(live) = live.as_ref().filter(|live| live.session == session) else { return };
        if let Some(label) = live.text.upgrade() {
            label.set_markup(&crate::text::markup(text));
            label.set_visible(true);
        }
    });
}

fn said(into: &gtk::Box, text: &str) {
    for part in crate::text::parts(text) {
        match part {
            crate::text::Part::Text(text) => {
                let words = label("", "abel-lesson-say", 86);
                words.set_markup(&crate::text::markup(&text));
                words.set_selectable(true);
                into.append(&words);
            }
            crate::text::Part::Code { body, .. } => {
                let code = gtk::Box::new(gtk::Orientation::Vertical, 0);
                code.add_css_class("abel-lesson-code");
                let words = gtk::Label::new(Some(&body));
                words.set_xalign(0.0);
                words.set_selectable(true);
                words.set_wrap(true);
                words.set_wrap_mode(gtk::pango::WrapMode::WordChar);
                code.append(&words);
                into.append(&code);
            }
        }
    }
}

/// What measuring found, step by step, each with why and a button to say otherwise.
fn summary(lesson: &Lesson, tell: &Tell) -> gtk::Box {
    let rows = gtk::Box::new(gtk::Orientation::Vertical, 0);
    rows.append(&label("What I found", "abel-lesson-step", 40));
    rows.append(&label("Each step that was decided, and why. Where I am wrong, say so: your word is what counts.", "abel-teach-small", 90));
    for one in &lesson.summary {
        let row = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        row.add_css_class("abel-lesson-found");
        let dot = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        dot.add_css_class("abel-teach-dot");
        if let Some(class) = crate::teach::dot_of(&one.state) {
            dot.add_css_class(class);
        }
        dot.set_valign(gtk::Align::Center);
        row.append(&dot);
        let words = gtk::Box::new(gtk::Orientation::Vertical, 1);
        words.set_hexpand(true);
        words.append(&label(&one.title, "abel-teach-text", 70));
        let why = if one.why.is_empty() { found_words(one) } else { format!("{}: {}", found_words(one), one.why) };
        words.append(&label(&why, "abel-teach-small", 84));
        row.append(&words);
        let known = matches!(one.state.as_str(), "known" | "assumed" | "checked" | "skipped");
        let change = run(if known { "Teach me this" } else { "I know this" }, Kind::Quiet, None, format!("/course mark {} {}", one.key, if known { "teach" } else { "known" }), tell);
        change.set_valign(gtk::Align::Center);
        row.append(&change);
        rows.append(&row);
    }
    rows
}

fn turns(lesson: &Lesson, tell: &Tell) -> gtk::Box {
    let list = gtk::Box::new(gtk::Orientation::Vertical, 10);
    list.add_css_class("abel-lesson-turns");
    if !lesson.summary.is_empty() {
        list.append(&summary(lesson, tell));
        list.append(&label("The questions and your answers", "abel-lesson-step", 40));
    }
    if lesson.earlier > 0 {
        let more = run(&format!("Show earlier ({} more lines)", lesson.earlier), Kind::Secondary, Some("go-up-symbolic"), "/course earlier".to_string(), tell);
        more.set_halign(gtk::Align::Start);
        list.append(&more);
    }
    let mut first_step = true;
    for turn in &lesson.turns {
        match (turn.who.as_str(), turn.kind.as_str()) {
            ("note", "step") => {
                // The first step's name is the page's title already.
                if !first_step || turn.text != title(lesson) {
                    list.append(&label(&turn.text, "abel-lesson-step", 70));
                }
                first_step = false;
            }
            ("note", kind) => {
                let note = label(&turn.text, "abel-lesson-note", 90);
                let class = note_class(kind);
                if !class.is_empty() {
                    note.add_css_class(class);
                }
                note.set_halign(gtk::Align::Start);
                list.append(&note);
            }
            ("you", _) => {
                let bubble = gtk::Box::new(gtk::Orientation::Vertical, 0);
                bubble.add_css_class("abel-lesson-you");
                bubble.set_halign(gtk::Align::End);
                let words = label(&turn.text, "abel-lesson-mine", 64);
                words.set_selectable(true);
                bubble.append(&words);
                list.append(&bubble);
            }
            _ => said(&list, &turn.text),
        }
    }
    list
}

fn quiet(words: &str, tip: &str, line: &str, tell: &Tell) -> gtk::Button {
    let button = run(words, Kind::Quiet, None, line.to_string(), tell);
    button.set_tooltip_text(Some(tip));
    button
}

/// The card at the foot: the one thing to do now.
fn answer_card(lesson: &Lesson, tell: &Tell) -> gtk::Box {
    let now = question_key(lesson);
    DRAFT.with_borrow_mut(|draft| *draft = draft_after(draft, &now, !lesson.working.is_empty()));
    let card = gtk::Box::new(gtk::Orientation::Vertical, 10);
    card.add_css_class("abel-lesson-answer");
    let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let spring = gtk::Box::new(gtk::Orientation::Horizontal, 0);
    spring.set_hexpand(true);
    if !lesson.failed.is_empty() {
        card.add_css_class("failed");
        card.append(&label("That turn did not work", "abel-teach-name", 60));
        card.append(&label(&lesson.failed, "abel-teach-text", 90));
        buttons.append(&spring);
        buttons.append(&quiet("End session", "End it here; the course keeps its place", "/course stop", tell));
        buttons.append(&run("Try again", Kind::Primary, Some("view-refresh-symbolic"), "/course retry".to_string(), tell));
        card.append(&buttons);
        return card;
    }
    if lesson.ended {
        card.append(&label("This session has ended. The course keeps its place.", "abel-teach-text", 80));
        buttons.append(&spring);
        buttons.append(&run("Back to the course", Kind::Secondary, None, "/course leave".to_string(), tell));
        card.append(&buttons);
        return card;
    }
    let is_lesson = lesson.kind == "lesson";
    match lesson.awaiting.as_str() {
        "answer" | "go" => {
            let asks = lesson.awaiting == "go";
            let view = gtk::TextView::new();
            view.set_widget_name(ANSWER); // found again after a rebuild, to give it its focus back
            view.set_wrap_mode(gtk::WrapMode::WordChar);
            view.set_pixels_above_lines(2); // the tops of capitals stay inside what is drawn again (agent_card::writing)
            view.set_pixels_inside_wrap(2); // and above every wrapped line, not only a paragraph's first
            view.set_accepts_tab(false);
            view.set_top_margin(4);
            view.set_bottom_margin(4);
            let buffer = view.buffer();
            let key = question_key(lesson);
            DRAFT.with_borrow(|draft| {
                if draft.key == key && !draft.text.is_empty() {
                    buffer.set_text(&draft.text);
                    buffer.place_cursor(&buffer.iter_at_offset(draft.cursor)); // where it was, not the end
                }
            });
            let long = label("", "abel-teach-warn", 60);
            long.set_visible(false);
            {
                let (key, long) = (key.clone(), long.clone());
                let keep = move |buffer: &gtk::TextBuffer| {
                    let text = buffer.text(&buffer.start_iter(), &buffer.end_iter(), false).to_string();
                    let said = too_long(text.trim().chars().count());
                    long.set_text(said.as_deref().unwrap_or(""));
                    long.set_visible(said.is_some());
                    DRAFT.with_borrow_mut(|draft| *draft = Draft { key: key.clone(), text, cursor: buffer.cursor_position(), sent: false });
                };
                let on_move = keep.clone();
                buffer.connect_changed(move |buffer| keep(buffer));
                buffer.connect_cursor_position_notify(move |buffer| {
                    if DRAFT.with_borrow(|draft| !draft.text.is_empty()) {
                        on_move(buffer);
                    }
                });
            }
            let scroller = gtk::ScrolledWindow::new();
            scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
            scroller.set_min_content_height(if asks { 44 } else { 84 });
            scroller.set_max_content_height(200);
            scroller.set_propagate_natural_height(true);
            scroller.set_child(Some(&view));
            card.append(&label(if asks { "Ask something first, or go on to the check" } else { "Your answer, in your own words" }, "abel-teach-dim", 60));
            card.append(&scroller);
            card.append(&long);
            let send = {
                let (tell, buffer) = (tell.clone(), buffer.clone());
                move || {
                    let text = buffer.text(&buffer.start_iter(), &buffer.end_iter(), false).trim().to_string();
                    if !text.is_empty() && too_long(text.chars().count()).is_none() {
                        // Kept until the core has taken it: refused or unheard, it is still here.
                        DRAFT.with_borrow_mut(|draft| draft.sent = true);
                        tell(Act::Answer { text, dont_know: false });
                    }
                }
            };
            // Ctrl+Enter sends; Enter alone is a new line of the answer.
            let keys = gtk::EventControllerKey::new();
            let on_key = send.clone();
            keys.connect_key_pressed(move |_, key, _, state| {
                if matches!(key, gtk::gdk::Key::Return | gtk::gdk::Key::KP_Enter) && state.contains(gtk::gdk::ModifierType::CONTROL_MASK) {
                    on_key();
                    return glib::Propagation::Stop;
                }
                glib::Propagation::Proceed
            });
            view.add_controller(keys);
            if lesson.kind == "measure" {
                let stop = run("Stop here, teach the rest", Kind::Secondary, None, "/course stop".to_string(), tell);
                stop.set_tooltip_text(Some("What was found so far is kept; the steps not asked about are simply taught"));
                buttons.append(&stop);
            }
            if is_lesson {
                buttons.append(&quiet("Skip this step", "Marked as skipped by you, not as checked", "/course skip", tell));
                if lesson.phase != "check" {
                    buttons.append(&quiet("I know this", "Straight to the check, without the explanation", "/course known", tell));
                }
                if lesson.phase == "predict" && !asks {
                    buttons.append(&quiet("No prediction", "Start this step at the explanation", "/course nopredict", tell));
                }
            }
            buttons.append(&spring);
            if asks {
                let ask = plain_button("Ask", Kind::Secondary, None);
                ask.connect_clicked(move |_| send());
                buttons.append(&ask);
                buttons.append(&run("Go on to the check", Kind::Primary, None, "/course go".to_string(), tell));
            } else {
                if lesson.kind == "practice" {
                    let hint = run(&hint_words(lesson.hints), Kind::Secondary, None, "/course hint".to_string(), tell);
                    hint.set_sensitive(lesson.hints < 3);
                    hint.set_tooltip_text(Some("First a nudge, then where to look, then the first step worked out. A third hint sends the step back to be repaired."));
                    buttons.append(&hint);
                }
                let unknown = plain_button("I don't know", Kind::Secondary, None);
                unknown.set_tooltip_text(Some("An answer too: she goes on from there"));
                let telling = tell.clone();
                unknown.connect_clicked(move |_| {
                    DRAFT.with_borrow_mut(|draft| draft.sent = true);
                    telling(Act::Answer { text: String::new(), dont_know: true });
                });
                buttons.append(&unknown);
                let submit = plain_button("Submit answer", Kind::Primary, None);
                submit.set_tooltip_text(Some("Ctrl+Enter"));
                submit.connect_clicked(move |_| send());
                buttons.append(&submit);
            }
            card.append(&buttons);
            glib::idle_add_local_once(move || {
                view.grab_focus();
            });
        }
        "next" => {
            if lesson.can_disagree {
                card.append(&label("Her judgement is not the last word: yours is.", "abel-teach-dim", 70));
                buttons.append(&quiet("That was right", "Mark it as checked, decided by you", "/course right", tell));
                buttons.append(&quiet("That was wrong", "Mark it to be repaired, decided by you", "/course wrong", tell));
            }
            buttons.append(&spring);
            buttons.append(&run(if is_lesson { "Next step" } else { "Another problem" }, Kind::Primary, None, "/course next".to_string(), tell));
            card.append(&buttons);
        }
        _ => {
            // She is writing: what she does and for how long, counted here by the second.
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 10);
            let spin = gtk::Spinner::new();
            spin.start();
            row.append(&spin);
            let line = label(&working_line(lesson, lesson.elapsed), "abel-teach-text", 60);
            let (weak, now, since) = (line.downgrade(), lesson.clone(), std::time::Instant::now());
            glib::timeout_add_seconds_local(1, move || match weak.upgrade() {
                Some(line) if line.parent().is_some() => {
                    line.set_text(&working_line(&now, now.elapsed + since.elapsed().as_secs()));
                    glib::ControlFlow::Continue
                }
                _ => glib::ControlFlow::Break,
            });
            line.set_hexpand(true);
            row.append(&line);
            row.append(&quiet("Stop", "End this session", "/course stop", tell));
            card.append(&row);
        }
    }
    card
}

/// The session as the main part of the workspace.
pub fn build(course: &Course, lesson: &Lesson, tell: &Tell) -> gtk::Box {
    let column = gtk::Box::new(gtk::Orientation::Vertical, 8);
    column.add_css_class("abel-lesson");
    column.set_hexpand(true);
    let top = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let names = gtk::Box::new(gtk::Orientation::Vertical, 2);
    names.set_hexpand(true);
    names.append(&label(&over(&course.title, lesson), "abel-lesson-over", 80));
    names.append(&label(title(lesson), "abel-teach-title", 46));
    top.append(&names);
    if !lesson.ended {
        let stop = sure_as("End session", "/course stop", "quiet", tell);
        stop.set_valign(gtk::Align::Start);
        top.append(&stop);
    }
    let close = run("Overview", Kind::Quiet, Some("left"), "/course leave".to_string(), tell);
    close.set_tooltip_text(Some("Back to the course; the session stays as it is"));
    close.set_valign(gtk::Align::Start);
    top.append(&close);
    column.append(&top);
    let phases = stepper(lesson);
    if !phases.is_empty() {
        let row = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        row.add_css_class("abel-lesson-steps");
        for (at, (name, state)) in phases.iter().enumerate() {
            if at > 0 {
                row.append(&label("›", "abel-lesson-arrow", 2));
            }
            let phase = label(name, "abel-lesson-phase", 12);
            if !state.is_empty() {
                phase.add_css_class(state);
            }
            row.append(&phase);
        }
        column.append(&row);
    }
    if !lesson.places.is_empty() {
        let chips = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        for place in lesson.places.iter().take(3) {
            let chip = label(&if place.heading.is_empty() { place.file.clone() } else { format!("{}  ›  {}", place.file, place.heading) }, "abel-teach-tag", 34);
            chip.set_wrap(false);
            chip.set_ellipsize(gtk::pango::EllipsizeMode::Middle);
            chip.set_tooltip_text(Some(&format!("From your material: {} {}", place.file, place.heading)));
            chips.append(&crate::teach::place_chip(chip, course.id, &place.file, &place.heading, place.open, tell));
        }
        if lesson.places.len() > 3 {
            chips.append(&label(&format!("and {} more", lesson.places.len() - 3), "abel-teach-small", 14));
        }
        column.append(&chips);
    }
    if let Some(now) = lesson.measure.as_ref().filter(|_| !lesson.ended) {
        let (words, share) = measuring_line(now);
        let row = gtk::Box::new(gtk::Orientation::Vertical, 5);
        row.append(&label(&words, "abel-lesson-over", 60));
        let bar = gtk::ProgressBar::new();
        bar.add_css_class("abel-lesson-bar");
        bar.set_fraction(share);
        row.append(&bar);
        column.append(&row);
    }
    let list = turns(lesson, tell);
    // What she is writing now, as it arrives.
    let live = label("", "abel-lesson-live", 86);
    if !lesson.said.is_empty() {
        live.set_markup(&crate::text::markup(&lesson.said));
    }
    live.set_visible(!lesson.said.is_empty());
    list.append(&live);
    let (over, _) = following(&list, lesson);
    LIVE.with_borrow_mut(|now| *now = Some(Live { session: lesson.id, text: live.downgrade() }));
    column.append(&over);
    column.append(&answer_card(lesson, tell));
    column
}

#[cfg(test)]
mod tests {
    use super::*;

    fn lesson(kind: &str, phase: &str, predicts: bool) -> Lesson {
        Lesson { id: 1, kind: kind.into(), phase: phase.into(), predicts, ..Default::default() }
    }

    #[test]
    fn the_stepper_shows_where_a_step_is() {
        assert_eq!(stepper(&lesson("lesson", "predict", true)), vec![("Predict", "now"), ("Explain", ""), ("Check", "")]);
        assert_eq!(stepper(&lesson("lesson", "check", true)), vec![("Predict", "done"), ("Explain", "done"), ("Check", "now")]);
        assert_eq!(stepper(&lesson("lesson", "explain", false)), vec![("Explain", "now"), ("Check", "")]);
        assert_eq!(stepper(&lesson("lesson", "done", false)), vec![("Explain", "done"), ("Check", "done")]);
        assert!(stepper(&lesson("measure", "", true)).is_empty() && stepper(&lesson("practice", "", true)).is_empty());
    }

    #[test]
    fn the_head_says_the_course_and_what_kind_of_session_it_is() {
        let mut one = lesson("lesson", "explain", true);
        one.title = "Keys".into();
        assert_eq!((over("Kerberos", &one).as_str(), title(&one)), ("Kerberos", "Keys"));
        one.unit_title = "Tickets".into();
        one.step_title = "The TGT".into();
        assert_eq!((over("Kerberos", &one).as_str(), title(&one)), ("Kerberos   Tickets", "The TGT"));
        let mut asked = lesson("measure", "", true);
        asked.count = 3;
        assert_eq!(over("Kerberos", &asked), "Kerberos   Finding out what you know, question 3");
        assert_eq!(over("Kerberos", &lesson("practice", "", true)), "Kerberos   Practice");
        asked.ended = true;
        assert_eq!(over("Kerberos", &asked), "Kerberos   3 questions asked");
    }

    #[test]
    fn a_typed_answer_stays_until_the_core_has_taken_it_and_never_moves_to_another_question() {
        let mut asked = lesson("lesson", "check", true);
        asked.awaiting = "answer".to_string();
        asked.step_title = "Keys".to_string();
        let key = question_key(&asked);
        let typed = Draft { key: key.clone(), text: "half an answer".to_string(), cursor: 4, sent: false };
        assert_eq!(draft_after(&typed, &key, false), typed); // a redraw keeps it, cursor and all
        let sent = Draft { sent: true, ..typed.clone() };
        assert_eq!(draft_after(&sent, &key, false), typed); // refused, or the core was away: a draft again
        assert_eq!(draft_after(&sent, "other", true), Draft::default()); // taken: she is working on it
        let mut next = asked.clone();
        next.step_title = "Tickets".to_string();
        assert_eq!(draft_after(&typed, &question_key(&next), false), Draft::default()); // another question
        assert_eq!(draft_after(&typed, "", true), typed); // while she works on something else it waits
        next.step_title = "Keys".to_string();
        next.awaiting = "go".to_string();
        assert_ne!(question_key(&next), key); // a side question is not the check's answer
        assert_eq!(too_long(MAX_ANSWER), None);
        assert!(too_long(MAX_ANSWER + 1).unwrap().contains("8001 of 8000"));
    }

    #[test]
    fn the_small_words() {
        let mut busy = lesson("lesson", "explain", true);
        busy.working = "Explaining".into();
        assert_eq!(working_line(&busy, 12), "Explaining… 12 s");
        busy.stage = "loading".into();
        assert_eq!(working_line(&busy, 3), "Loading the model… 3 s");
        assert_eq!((hint_words(0).as_str(), hint_words(2).as_str(), hint_words(3).as_str()), ("Hint", "Another hint (2 of 3 used)", "No hints left"));
        assert_eq!((note_class("understood"), note_class("partly"), note_class("confused"), note_class("change")), ("ok", "warn", "warn", ""));
    }

    #[test]
    fn measuring_says_how_far_it_is_and_what_it_found() {
        assert_eq!(measuring_line(&Measuring { asked: 28, left: 7, decided: 28 }), ("Question 28, about 7 left".to_string(), 0.8));
        assert_eq!(measuring_line(&Measuring { asked: 0, left: 0, decided: 0 }), ("Question 1, the last one".to_string(), 0.0));
        let found = |found: &str, state: &str| Found { found: found.into(), state: state.into(), ..Default::default() };
        assert_eq!(found_words(&found("to teach", "to teach")), "to teach");
        assert_eq!(found_words(&found("assumed", "assumed")), "taken as known");
        assert_eq!(found_words(&found("to teach", "known")), "known (changed by you; found: to teach)");
        assert!(at_end(972.0, 1500.0, 500.0) && at_end(1000.0, 1500.0, 500.0) && !at_end(900.0, 1500.0, 500.0) && at_end(0.0, 300.0, 500.0));
        let read: Lesson = serde_json::from_str(r#"{"id": 1, "kind": "measure", "step": "tgt", "measure": {"asked": 3, "left": 4, "decided": 2},
            "summary": [{"key": "tgt", "title": "The TGT", "found": "to teach", "state": "to teach", "why": "you said you don't know"}]}"#).unwrap();
        assert_eq!((read.step.as_str(), read.measure.unwrap().left, read.summary[0].why.as_str()), ("tgt", 4, "you said you don't know"));
    }

    #[test]
    fn a_session_is_read_from_the_core() {
        let got: Lesson = serde_json::from_str(r#"{"id": 4, "kind": "practice", "hints": 2, "awaiting": "answer", "turns": [{"who": "abel", "kind": "question", "text": "Solve it."}],
            "places": [{"file": "a.md", "heading": "H"}], "new_field": 1}"#).unwrap();
        assert_eq!((got.id, got.hints, got.awaiting.as_str(), got.turns[0].text.as_str(), got.places.len()), (4, 2, "answer", "Solve it.", 1));
    }
}
