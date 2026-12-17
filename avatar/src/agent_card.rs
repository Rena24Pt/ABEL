//! The card before a coding agent is started: which one, in which folder, and what it would and would
//! not have there. It stays until the core says that the agent runs, so that nothing typed in it is lost.

use std::cell::Cell;
use std::rc::{Rc, Weak};

use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk::{too_much, Card};
use crate::desk_list::{flat, retext};
use crate::icons::icon;
use crate::sheet::{self, Sheet};

pub const CSS: &str = "
.abel-sheet-card button.abel-choice { padding: 7px 12px 7px 10px; border-radius: 9px; background-color: #151a22; }
.abel-sheet-card button.abel-choice:hover { background-color: #1a1f28; }
.abel-sheet-card button.abel-choice.on { background-color: #1a1f28; box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.55); }
.abel-sheet-card button.abel-choice .abel-icon { color: #8c94a3; }
.abel-sheet-card button.abel-choice.on .abel-icon { color: @abel_accent; }
.abel-outer label.abel-choice-name { color: #eceff4; font-size: 13.5px; }
.abel-outer label.abel-sheet-why { color: #ff9d95; font-size: 12.5px; }
.abel-write { background-color: #171b23; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); }
.abel-write:focus-within { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.6); }
.abel-write textview, .abel-write textview text { background: none; color: #eceff4; caret-color: #eceff4; font-size: 13.5px; }
";

/// Bytes of a first prompt: more does not fit on a command line of tmux's.
pub const FIRST: usize = 12_000;

/// What is chosen when the card opens: the first agent that can be started, and a branch of its own where there can be one.
pub fn first(card: &Card) -> (usize, bool) {
    (card.agents.iter().position(|agent| agent.why.is_empty()).unwrap_or(0), card.own_branch)
}

/// What the owner should know about this place.
pub fn notes(card: &Card, own_branch: bool) -> Vec<String> {
    let mut notes = Vec::new();
    if own_branch {
        notes.push(format!("It starts from the last commit of {}, in a folder beside your project.", card.from));
        match card.unsaved {
            0 => {}
            ..0 => notes.push("Your unsaved changes could not be counted (git was too slow); they will not be in it.".to_string()),
            1 => notes.push("Your 1 unsaved change will not be in it.".to_string()),
            many => notes.push(format!("Your {many} unsaved changes will not be in it.")),
        }
        if !card.missing.is_empty() {
            notes.push(format!("Not in git, so it will not see: {}.", card.missing.join(", ")));
        }
        match card.submodules {
            ..=0 => {}
            1 => notes.push("Its submodule will be an empty folder until `git submodule update --init` is run in it.".to_string()),
            many => notes.push(format!("Its {many} submodules will be empty folders until `git submodule update --init` is run in it.")),
        }
    } else {
        notes.push("It works on the same files as you, unsaved changes included.".to_string());
    }
    notes.push("What it reads and what you write goes to its maker. What it may do is asked in its own terminal.".to_string());
    notes
}

/// Why there is no branch of its own. Empty: there is.
pub fn no_branch(card: &Card) -> &'static str {
    match (card.own_branch, card.repository) {
        (true, _) => "",
        (_, true) => "There is no commit yet to start from",
        _ => "This folder is not in a git repository",
    }
}

/// Why it cannot be started like this. Empty: it can.
pub fn why_not(card: &Card, agent: usize, own_branch: bool, prompt: &str) -> String {
    let Some(agent) = card.agents.get(agent) else { return "There is no agent to start.".to_string() };
    if !agent.why.is_empty() {
        return format!("{}: {}", agent.name, agent.why);
    }
    if card.room < 1 {
        return "As many agents run already as may at once: end one to start another.".to_string();
    }
    if !own_branch && !card.taken.is_empty() {
        return card.taken.clone();
    }
    if !agent.prompt || prompt.trim().is_empty() {
        return String::new();
    }
    if prompt.trim().len() > FIRST {
        return "That is too long to start with. Start the agent, then send it the text.".to_string();
    }
    too_much(prompt).unwrap_or_default()
}

/// What is started: the agent's key, whether on a branch of its own, and the first prompt.
type Start = Box<dyn Fn(String, bool, String)>;

pub struct AgentCard {
    card: Card,
    agent: Cell<usize>,
    own_branch: Cell<bool>,
    asked: Cell<bool>,
    agents: Vec<gtk::Button>,
    places: [gtk::Button; 2],
    notes: gtk::Label,
    writing: gtk::Box,
    buffer: gtk::TextBuffer,
    why: gtk::Label,
    start: gtk::Button,
}

/// One of several: a full dot for the chosen one, a ring for the others.
pub fn choice(name: &str, says: &str, able: bool) -> gtk::Button {
    let button = flat("", "");
    button.add_css_class("abel-choice");
    let face = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    face.append(&icon("prompt", 16));
    let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
    words.append(&sheet::label(name, "abel-choice-name"));
    if !says.is_empty() {
        words.append(&sheet::label(says, "abel-sheet-name"));
    }
    face.append(&words);
    button.set_child(Some(&face));
    button.set_sensitive(able);
    button.set_focus_on_click(true);
    button
}

pub fn choose(buttons: &[gtk::Button], chosen: usize) {
    for (at, button) in buttons.iter().enumerate() {
        let Some(face) = button.child().and_downcast::<gtk::Box>() else { continue };
        if let Some(old) = face.first_child() {
            face.remove(&old);
        }
        face.prepend(&icon(if at == chosen { "dot" } else { "prompt" }, 16));
        if at == chosen { button.add_css_class("on") } else { button.remove_css_class("on") }
        button.update_state(&[gtk::accessible::State::Pressed(if at == chosen { gtk::AccessibleTristate::True } else { gtk::AccessibleTristate::False })]);
    }
}

/// A field of several lines. Enter makes a new one; Tab goes on.
pub fn writing(name: &str, height: i32) -> (gtk::Box, gtk::TextView) {
    let view = gtk::TextView::new();
    view.set_wrap_mode(gtk::WrapMode::WordChar);
    view.set_accepts_tab(false);
    // A line's own room covers the tops of its capitals: with a size like 13.5 px the line is rounded shorter than they are, and the
    // cairo renderer, which draws again only what changed, cut them while typing and left them standing after a delete.
    view.set_pixels_above_lines(2);
    view.set_pixels_inside_wrap(2); // and above every wrapped line, not only a paragraph's first
    for set in [gtk::TextView::set_left_margin, gtk::TextView::set_right_margin, gtk::TextView::set_top_margin, gtk::TextView::set_bottom_margin] {
        set(&view, 10);
    }
    view.update_property(&[gtk::accessible::Property::Label(name)]);
    let scroller = gtk::ScrolledWindow::new();
    scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
    scroller.set_min_content_height(height);
    scroller.set_vexpand(true);
    scroller.set_child(Some(&view));
    let place = gtk::Box::new(gtk::Orientation::Vertical, 0);
    place.add_css_class("abel-write");
    place.append(&scroller);
    (place, view)
}

pub fn text_of(buffer: &gtk::TextBuffer) -> String {
    buffer.text(&buffer.start_iter(), &buffer.end_iter(), false).to_string()
}

impl AgentCard {
    pub fn show(sheet: &Rc<Sheet>, project: &str, card: Card, start: impl Fn(String, bool, String) + 'static) -> Rc<AgentCard> {
        let start: Start = Box::new(start);
        let root = sheet::card();
        root.append(&sheet::label(&format!("Start an agent in {project}"), "abel-sheet-title"));
        let group = |buttons: &[gtk::Button]| {
            let group = gtk::Box::new(gtk::Orientation::Vertical, 4);
            buttons.iter().for_each(|button| group.append(button));
            group
        };
        let agents: Vec<gtk::Button> = card.agents.iter().map(|agent| choice(&agent.name, &agent.why, agent.why.is_empty())).collect();
        let places = [choice("A branch of its own", no_branch(&card), card.own_branch), choice("This folder", &card.taken, card.taken.is_empty())];
        let notes = sheet::label("", "abel-sheet-name");
        let writing_place = gtk::Box::new(gtk::Orientation::Vertical, 6);
        writing_place.append(&sheet::label("Its first prompt (may stay empty)", "abel-sheet-name"));
        let (place, view) = writing("Its first prompt", 72);
        writing_place.append(&place);
        let why = sheet::label("", "abel-sheet-why");
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        buttons.set_halign(gtk::Align::End);
        let (no, yes) = (flat("Not now", ""), flat("Start", ""));
        yes.add_css_class("yes");
        buttons.append(&no);
        buttons.append(&yes);
        let inside = gtk::Box::new(gtk::Orientation::Vertical, 10);
        inside.append(&group(&agents));
        inside.append(&sheet::label("Where", "abel-sheet-name"));
        inside.append(&group(&places));
        inside.append(&notes);
        inside.append(&writing_place);
        let scroller = gtk::ScrolledWindow::new(); // the buttons stay in sight in a low window
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_propagate_natural_height(true);
        scroller.set_child(Some(&inside));
        root.set_size_request(430, -1); // a window is at least 500 wide
        root.append(&scroller);
        root.append(&why);
        root.append(&buttons);
        let (agent, own_branch) = first(&card);
        let made = Rc::new(AgentCard {
            card, agent: Cell::new(agent), own_branch: Cell::new(own_branch), asked: Cell::new(false), agents, places, notes, writing: writing_place, buffer: view.buffer(), why, start: yes,
        });
        let on = |button: &gtk::Button, act: Box<dyn Fn(&AgentCard)>| {
            let weak: Weak<AgentCard> = Rc::downgrade(&made);
            button.connect_clicked(move |_| {
                if let Some(card) = weak.upgrade() {
                    act(&card);
                    card.draw();
                }
            });
        };
        for (at, button) in made.agents.iter().enumerate() {
            on(button, Box::new(move |card| card.agent.set(at)));
        }
        for (at, button) in made.places.iter().enumerate() {
            on(button, Box::new(move |card| card.own_branch.set(at == 0)));
        }
        on(&made.start, Box::new(move |card| {
            card.asked.set(true);
            let agent = &card.card.agents[card.agent.get()];
            start(agent.key.clone(), card.own_branch.get(), if agent.prompt { text_of(&card.buffer) } else { String::new() });
        }));
        let weak = Rc::downgrade(sheet);
        no.connect_clicked(move |_| {
            if let Some(sheet) = weak.upgrade() {
                sheet.close();
            }
        });
        let weak = Rc::downgrade(&made);
        made.buffer.connect_changed(move |_| {
            if let Some(card) = weak.upgrade() {
                card.draw();
            }
        });
        made.draw();
        sheet.put(&root);
        match made.agents.get(agent).filter(|button| button.is_sensitive()) {
            Some(button) => button.grab_focus(),
            None => no.grab_focus(),
        };
        made
    }

    fn draw(&self) {
        let (agent, own, asked) = (self.agent.get(), self.own_branch.get(), self.asked.get());
        choose(&self.agents, agent);
        choose(&self.places, if own { 0 } else { 1 });
        retext(&self.notes, &notes(&self.card, own).join("\n"));
        self.writing.set_visible(self.card.agents.get(agent).is_some_and(|agent| agent.prompt));
        let why = why_not(&self.card, agent, own, &text_of(&self.buffer));
        self.say(&why);
        self.start.set_sensitive(why.is_empty() && !asked);
        self.start.set_label(if asked { "Starting…" } else { "Start" });
    }

    fn say(&self, why: &str) {
        self.why.set_visible(!why.is_empty());
        retext(&self.why, why);
    }

    /// Start was pressed and the core has not answered yet.
    pub fn waits(&self) -> bool {
        self.asked.get()
    }

    /// It could not be started: what was written stays, and it can be tried again.
    pub fn failed(&self, why: &str) {
        self.asked.set(false);
        self.draw();
        self.say(why);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::desk::Offered;

    fn card() -> Card {
        let offered = |key: &str, prompt, why: &str| Offered { key: key.into(), name: key.to_uppercase(), prompt, why: why.into() };
        Card { project: 1, agents: vec![offered("gone", true, "not installed"), offered("codex", true, ""), offered("mute", false, "")], own_branch: true, repository: true,
               from: "main".into(), missing: vec!["AGENTS.md".into()], unsaved: 3, submodules: 0, taken: String::new(), room: 3 }
    }

    #[test]
    fn what_the_card_offers() {
        assert_eq!(first(&card()), (1, true));
        let said = notes(&card(), true).join(" ");
        assert!(said.contains("commit of main") && said.contains("Your 3 unsaved changes will not") && said.contains("AGENTS.md") && said.contains("its maker"), "{said}");
        assert!(notes(&card(), false)[0].contains("same files as you"));
        let inner = Card { submodules: 2, ..card() };
        assert!(notes(&inner, true).join(" ").contains("2 submodules will be empty"));
        assert!(!notes(&inner, false).join(" ").contains("submodule"), "the real folder has them");
        let slow = Card { unsaved: -1, ..card() };
        assert!(notes(&slow, true).join(" ").contains("could not be counted"), "git was too slow to count them");
        assert_eq!((why_not(&card(), 1, true, ""), why_not(&card(), 1, true, "fix it")), (String::new(), String::new()));
        assert_eq!(why_not(&card(), 0, true, ""), "GONE: not installed");
        assert!(!why_not(&Card::default(), 0, true, "").is_empty());
    }

    #[test]
    fn without_a_repository_there_is_only_the_folder() {
        let plain = Card { own_branch: false, repository: false, ..card() };
        assert_eq!((first(&plain).1, no_branch(&plain)), (false, "This folder is not in a git repository"));
        assert!(no_branch(&Card { repository: true, ..plain }).contains("no commit") && no_branch(&card()).is_empty());
        let taken = Card { taken: "Codex 1 works in that folder already.".into(), ..card() };
        assert_eq!((why_not(&taken, 1, false, ""), why_not(&taken, 1, true, "")), (taken.taken.clone(), String::new()));
    }

    #[test]
    fn without_room_nothing_starts() {
        assert!(why_not(&Card { room: 0, ..card() }, 1, true, "").contains("end one"));
    }

    #[test]
    fn a_first_prompt_that_is_none_is_said_before_start() {
        for wrong in ["!ls", " /clear", "#x", "-p x", &"x".repeat(8001), &"日".repeat(5000)] {
            assert!(!why_not(&card(), 1, true, wrong).is_empty(), "{}", &wrong[..3]);
            assert!(why_not(&card(), 2, true, wrong).is_empty()); // it is not given one
        }
    }
}
