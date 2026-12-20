//! The card for handing an objective over: who takes it, where a new one works and from what, the whole brief, editable, and
//! what the core checked. It stays until the core says that it was handed over, so that an edited brief is never lost.

use std::cell::Cell;
use std::rc::{Rc, Weak};

use gtk::prelude::*;
use gtk4 as gtk;

use crate::agent_card::{self, choice, choose, text_of, writing};
use crate::desk::{too_much, Card};
use crate::desk_list::{flat, retext};
use crate::icons::icon;
use crate::plan::Handoff;
use crate::sheet::{self, Sheet};

pub const CSS: &str = "
.abel-outer label.abel-check-ok { color: #b4bac6; font-size: 12.5px; }
.abel-outer label.abel-check-no { color: #ff9d95; font-size: 12.5px; }
.abel-handoff .abel-icon.check { color: @abel_accent; }
.abel-handoff .abel-icon.o-blocked { color: #ff9d95; }
";

/// Who takes it: a new agent (its place in `agents`) or a running one (in `running`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Who {
    New(usize),
    Running(usize),
}

/// What the owner said yes to.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Chosen {
    pub agent: String,
    pub terminal: String,
    pub own_branch: bool,
    pub start: String,
    pub text: String,
    pub sure: bool,
}

/// What is chosen when the card opens.
pub fn first(card: &Handoff) -> Who {
    let new = card.agents.iter().position(|agent| agent.why.is_empty()).map(Who::New);
    new.or_else(|| card.running.iter().position(|one| one.why.is_empty()).map(Who::Running)).unwrap_or(Who::New(0))
}

/// The agent card's part of it, with the branch a new one would begin from.
fn as_card(card: &Handoff, start: usize) -> Card {
    let from = card.starts.get(start).filter(|one| !one.branch.is_empty()).map_or(card.from.clone(), |one| one.branch.clone());
    Card { project: card.project, agents: card.agents.clone(), own_branch: card.own_branch, repository: card.repository, from, missing: card.missing.clone(),
           unsaved: card.unsaved, submodules: card.submodules, taken: card.taken.clone(), room: card.room, ..Card::default() } // fmt: skip
}

/// What the owner should know about where it works.
pub fn notes(card: &Handoff, who: Who, own_branch: bool, start: usize) -> Vec<String> {
    match who {
        Who::New(_) => {
            let mut notes = agent_card::notes(&as_card(card, start), own_branch);
            if own_branch {
                notes.splice(1..1, card.notes.iter().cloned());
            }
            notes
        }
        Who::Running(n) => card.running.get(n).map(|one| vec![format!("{} goes on in its own folder, with what it knows from its last turn.", one.title)]).unwrap_or_default(),
    }
}

/// Who reads the brief besides the agent.
pub fn maker(card: &Handoff, who: Who) -> String {
    let name = match who {
        Who::New(n) => card.agents.get(n).map(|agent| agent.name.clone()),
        Who::Running(n) => card.running.get(n).map(|one| one.title.clone()),
    };
    format!("{} sends this text to its maker.", name.unwrap_or_else(|| "The agent".into()))
}

/// Why it cannot be handed over like this. Empty: it can.
pub fn why_not(card: &Handoff, who: Who, own_branch: bool, start: usize, text: &str) -> String {
    if let Some(check) = card.checks.iter().find(|check| !check.ok) {
        return check.says.clone();
    }
    if text.trim().is_empty() {
        return "The brief is empty.".into();
    }
    match who {
        Who::New(n) if text.trim().len() > agent_card::FIRST && card.agents.get(n).is_some_and(|agent| agent.why.is_empty()) => {
            format!("A new agent is started with at most {} bytes, and this brief has {}: shorten it, or hand it to a running agent.", agent_card::FIRST, text.trim().len())
        }
        Who::New(n) => agent_card::why_not(&as_card(card, start), n, own_branch, text),
        Who::Running(n) => match card.running.get(n) {
            None => "There is no agent to hand it to.".into(),
            Some(one) if !one.why.is_empty() => format!("{}: {}", one.title, one.why),
            Some(_) => too_much(text).unwrap_or_default(),
        },
    }
}

pub struct HandoffCard {
    card: Handoff,
    who: Cell<Who>,
    own_branch: Cell<bool>,
    start: Cell<usize>,
    asked: Cell<bool>,
    looking: Cell<bool>,
    sure: Cell<bool>,
    agents: Vec<gtk::Button>,
    places: [gtk::Button; 2],
    places_box: gtk::Box,
    starts: Vec<gtk::Button>,
    starts_box: gtk::Box,
    notes: gtk::Label,
    buffer: gtk::TextBuffer,
    maker: gtk::Label,
    why: gtk::Label,
    again: gtk::Button,
    yes: gtk::Button,
    send: Box<dyn Fn(Chosen)>,
}

impl HandoffCard {
    /// `kept`: a brief the owner edited on the card this one takes the place of; `stale`: the objective's own brief changed since.
    pub fn show(sheet: &Rc<Sheet>, card: Handoff, kept: Option<String>, stale: bool, send: impl Fn(Chosen) + 'static, again: impl Fn() + 'static) -> Rc<HandoffCard> {
        let root = sheet::card();
        root.add_css_class("abel-handoff");
        root.append(&sheet::label(&format!("Hand over {}, {}", card.key, card.objective.title), "abel-sheet-title"));
        let group = |buttons: &[gtk::Button]| {
            let group = gtk::Box::new(gtk::Orientation::Vertical, 4);
            buttons.iter().for_each(|button| group.append(button));
            group
        };
        let mut agents: Vec<gtk::Button> = card.agents.iter().map(|agent| choice(&agent.name, &agent.why, agent.why.is_empty())).collect();
        agents.extend(card.running.iter().map(|one| choice(&one.title, if one.why.is_empty() { "running, waits for its next prompt" } else { &one.why }, one.why.is_empty())));
        let places = [choice("A branch of its own", agent_card::no_branch(&as_card(&card, 0)), card.own_branch), choice("This folder", &card.taken, card.taken.is_empty())];
        let places_box = gtk::Box::new(gtk::Orientation::Vertical, 6);
        places_box.append(&sheet::label("Where", "abel-sheet-name"));
        places_box.append(&group(&places));
        let starts: Vec<gtk::Button> = card.starts.iter().map(|one| choice(&one.says, "", true)).collect();
        let starts_box = gtk::Box::new(gtk::Orientation::Vertical, 6);
        starts_box.append(&sheet::label("Its branch begins from", "abel-sheet-name"));
        starts_box.append(&group(&starts));
        let notes = sheet::label("", "abel-sheet-name");
        let (place, view) = writing("The brief", 180);
        view.buffer().set_text(kept.as_deref().unwrap_or(&card.brief));
        let maker = sheet::label("", "abel-sheet-name");
        let checks = gtk::Box::new(gtk::Orientation::Vertical, 4);
        for check in &card.checks {
            let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            line.append(&icon(if check.ok { "check" } else { "o-blocked" }, 14));
            line.append(&sheet::label(&check.says, if check.ok { "abel-check-ok" } else { "abel-check-no" }));
            checks.append(&line);
        }
        let inside = gtk::Box::new(gtk::Orientation::Vertical, 10);
        inside.append(&sheet::label("Who takes it", "abel-sheet-name"));
        inside.append(&group(&agents));
        inside.append(&places_box);
        inside.append(&starts_box);
        inside.append(&notes);
        inside.append(&sheet::label("The brief: all of it is sent, as it stands here", "abel-sheet-name"));
        let fresh = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        if stale && kept.is_some() {
            let says = sheet::label("The objective changed meanwhile, and its brief with it. Your text is kept here.", "abel-sheet-why");
            says.set_hexpand(true);
            fresh.append(&says);
            let new = flat("Use the new brief", "");
            let (buffer, brief, row) = (view.buffer(), card.brief.clone(), fresh.clone());
            new.connect_clicked(move |_| {
                buffer.set_text(&brief);
                row.set_visible(false);
            });
            fresh.append(&new);
            inside.append(&fresh);
        }
        inside.append(&place);
        inside.append(&maker);
        inside.append(&checks);
        let scroller = gtk::ScrolledWindow::new(); // the buttons stay in sight in a low window
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_propagate_natural_height(true);
        scroller.set_child(Some(&inside));
        let why = sheet::label("", "abel-sheet-why");
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        buttons.set_halign(gtk::Align::End);
        let (no, again_button, yes) = (flat("Not now", ""), flat("Look again", ""), flat("Hand over", ""));
        yes.add_css_class("yes");
        again_button.set_visible(false);
        buttons.append(&no);
        buttons.append(&again_button);
        buttons.append(&yes);
        root.set_size_request(470, -1);
        root.append(&scroller);
        root.append(&why);
        root.append(&buttons);
        let who = first(&card);
        let made = Rc::new(HandoffCard {
            own_branch: Cell::new(card.own_branch), card, who: Cell::new(who), start: Cell::new(0), asked: Cell::new(false), looking: Cell::new(false), sure: Cell::new(false), agents, places,
            places_box, starts, starts_box, notes, buffer: view.buffer(), maker, why, again: again_button, yes, send: Box::new(send),
        }); // fmt: skip
        let on = |button: &gtk::Button, act: Box<dyn Fn(&HandoffCard)>| {
            let weak: Weak<HandoffCard> = Rc::downgrade(&made);
            button.connect_clicked(move |_| {
                if let Some(card) = weak.upgrade() {
                    act(&card);
                    card.draw();
                }
            });
        };
        let new = made.card.agents.len();
        for (at, button) in made.agents.iter().enumerate() {
            on(button, Box::new(move |card| card.who.set(if at < new { Who::New(at) } else { Who::Running(at - new) })));
        }
        for (at, button) in made.places.iter().enumerate() {
            on(button, Box::new(move |card| card.own_branch.set(at == 0)));
        }
        for (at, button) in made.starts.iter().enumerate() {
            on(button, Box::new(move |card| card.start.set(at)));
        }
        on(&made.yes, Box::new(|card| {
            card.asked.set(true);
            (card.send)(card.chosen());
        }));
        let weak = Rc::downgrade(&made);
        made.again.connect_clicked(move |button| {
            button.set_sensitive(false);
            if let Some(card) = weak.upgrade() {
                card.looking.set(true);
            }
            again();
        });
        let weak = Rc::downgrade(sheet);
        no.connect_clicked(move |_| {
            if let Some(sheet) = weak.upgrade() {
                sheet.close();
            }
        });
        let weak = Rc::downgrade(&made);
        made.buffer.connect_changed(move |_| {
            if let Some(card) = weak.upgrade() {
                card.sure.set(false);
                card.draw();
            }
        });
        made.draw();
        sheet.put(&root);
        root.set_focusable(true); // on the card, on no button: a stray Enter hands nothing over
        root.grab_focus();
        made
    }

    fn chosen(&self) -> Chosen {
        let text = text_of(&self.buffer);
        let start = self.card.starts.get(self.start.get()).map(|one| one.branch.clone()).unwrap_or_default();
        match self.who.get() {
            Who::New(n) => Chosen { agent: self.card.agents.get(n).map(|agent| agent.key.clone()).unwrap_or_default(), own_branch: self.own_branch.get(),
                                    start: if self.own_branch.get() { start } else { String::new() }, text, ..Default::default() }, // fmt: skip
            Who::Running(n) => Chosen { terminal: self.card.running.get(n).map(|one| one.terminal.clone()).unwrap_or_default(), text, sure: self.sure.get(), ..Default::default() },
        }
    }

    fn draw(&self) {
        let (who, own, start, asked) = (self.who.get(), self.own_branch.get(), self.start.get(), self.asked.get());
        let at = match who {
            Who::New(n) => n,
            Who::Running(n) => self.card.agents.len() + n,
        };
        choose(&self.agents, at);
        choose(&self.places, if own { 0 } else { 1 });
        choose(&self.starts, start);
        let new = matches!(who, Who::New(_));
        self.places_box.set_visible(new);
        self.starts_box.set_visible(new && own && self.starts.len() > 1);
        retext(&self.notes, &notes(&self.card, who, own, start).join("\n"));
        retext(&self.maker, &maker(&self.card, who));
        let why = why_not(&self.card, who, own, start, &text_of(&self.buffer));
        self.say(&why);
        self.yes.set_sensitive(why.is_empty() && !asked);
        self.yes.set_label(match (asked, self.sure.get()) {
            (true, _) => "Handing over…",
            (_, true) => "Hand over anyway",
            _ => "Hand over",
        });
    }

    fn say(&self, why: &str) {
        self.why.set_visible(!why.is_empty());
        retext(&self.why, why);
    }

    /// Hand over, or Look again, was pressed and the core has not answered yet.
    pub fn waits(&self) -> bool {
        self.asked.get() || self.looking.get()
    }

    /// Which objective it hands over.
    pub fn of(&self) -> (i64, i64, &str) {
        (self.card.project, self.card.plan_id, &self.card.key)
    }

    /// The objective's brief, as the core wrote it.
    pub fn brief(&self) -> &str {
        &self.card.brief
    }

    /// The brief, if the owner changed it.
    pub fn edited(&self) -> Option<String> {
        Some(text_of(&self.buffer)).filter(|text| *text != self.card.brief)
    }

    /// It was not handed over: the brief stays as it was edited. A plan that changed meanwhile can be looked at again;
    /// a line that may not be empty can be sent to all the same.
    pub fn failed(&self, code: &str, why: &str) {
        self.asked.set(false);
        self.looking.set(false);
        self.sure.set(code == "half_typed" && matches!(self.who.get(), Who::Running(_)));
        let old = matches!(code, "old_plan" | "old_card");
        self.again.set_visible(old);
        self.again.set_sensitive(true);
        self.draw();
        if old {
            self.yes.set_sensitive(false);
        }
        self.say(why);
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::desk::Offered;
    use crate::plan::{Checked, Running, Start};

    pub(crate) fn card() -> Handoff {
        let offered = |key: &str, prompt, why: &str| Offered { key: key.into(), name: key.to_uppercase(), prompt, why: why.into() };
        Handoff { project: 1, key: "O5".into(), revision: 4, brief: "Objective O5: Draw the timeline".into(), own_branch: true, repository: true, from: "main".into(), room: 3,
                  agents: vec![offered("agy", false, "It takes no first prompt."), offered("codex", true, "")],
                  running: vec![Running { terminal: "t2".into(), title: "Codex 2".into(), why: "It is on O3.".into() }, Running { terminal: "t4".into(), title: "Claude Code 4".into(), why: String::new() }],
                  starts: vec![Start { branch: String::new(), says: "main".into() }, Start { branch: "abel/o3".into(), says: "O3: abel/o3".into() }, Start { branch: "abel/o4".into(), says: "O4: abel/o4".into() }],
                  notes: vec!["O3 and O4 are not merged into it.".into()], missing: vec!["AGENTS.md".into()], unsaved: 1,
                  checks: vec![Checked { says: "The plan is as you see it.".into(), ok: true }, Checked { says: "What it needs is done.".into(), ok: true }], ..Default::default() } // fmt: skip
    }

    #[test]
    fn a_new_agent_that_can_is_chosen_first_then_a_waiting_one() {
        assert_eq!(first(&card()), Who::New(1));
        let none_new = Handoff { agents: vec![card().agents[0].clone()], ..card() };
        assert_eq!(first(&none_new), Who::Running(1));
        assert_eq!(first(&Handoff { running: vec![], ..none_new }), Who::New(0));
    }

    #[test]
    fn the_notes_say_where_it_begins_and_what_is_missing() {
        let said = notes(&card(), Who::New(1), true, 0).join(" ");
        assert!(said.contains("last commit of main") && said.contains("AGENTS.md") && said.contains("O3 and O4 are not merged"), "{said}");
        assert!(notes(&card(), Who::New(1), true, 2).join(" ").contains("last commit of abel/o4"));
        assert!(notes(&card(), Who::New(1), false, 0)[0].contains("same files as you"));
        let running = notes(&card(), Who::Running(1), true, 0).join(" ");
        assert!(running.contains("Claude Code 4") && !running.contains("not merged"), "{running}");
        assert_eq!(maker(&card(), Who::New(1)), "CODEX sends this text to its maker.");
        assert_eq!(maker(&card(), Who::Running(1)), "Claude Code 4 sends this text to its maker.");
    }

    #[test]
    fn what_stops_a_hand_over_is_said() {
        let brief = card().brief;
        assert_eq!(why_not(&card(), Who::New(1), true, 0, &brief), "");
        assert_eq!(why_not(&card(), Who::Running(1), true, 0, &brief), "");
        assert_eq!(why_not(&card(), Who::New(0), true, 0, &brief), "AGY: It takes no first prompt.");
        assert_eq!(why_not(&card(), Who::Running(0), true, 0, &brief), "Codex 2: It is on O3.");
        assert_eq!(why_not(&card(), Who::New(1), true, 0, "  "), "The brief is empty.");
        assert!(why_not(&card(), Who::Running(1), true, 0, &"x".repeat(8001)).contains("at most"));
        assert!(why_not(&card(), Who::New(1), true, 0, &"x".repeat(8001)).contains("at most"));
        let wide = "é".repeat(6500); // under 8,000 characters, over 12,000 bytes
        assert!(why_not(&card(), Who::New(1), true, 0, &wide).contains("hand it to a running agent"));
        assert_eq!(why_not(&card(), Who::Running(1), true, 0, &wide), "");
        assert!(why_not(&Handoff { room: 0, ..card() }, Who::New(1), true, 0, &brief).contains("end one"));
        assert_eq!(why_not(&Handoff { room: 0, ..card() }, Who::Running(1), true, 0, &brief), "", "a running one needs no room");
        let stale = Handoff { checks: vec![Checked { says: "It waits for O3.".into(), ok: false }], ..card() };
        assert_eq!(why_not(&stale, Who::Running(1), true, 0, &brief), "It waits for O3.");
    }
}

/// The card, worked by its own buttons, on a display nobody sees, with pictures of it:
/// `GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 PLAN_SHOTS=folder cargo test handoff_card::by_hand -- --ignored --nocapture`
#[cfg(test)]
mod by_hand {
    use std::cell::RefCell;

    use super::*;
    use crate::plan::Checked;
    use crate::plan_view::by_hand::{button, save, texts, wait};

    #[test]
    #[ignore]
    fn by_hand() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let behind = gtk::Box::new(gtk::Orientation::Vertical, 0);
        behind.set_vexpand(true);
        let sheet = Sheet::new(&behind);
        let frame = gtk::Overlay::new();
        frame.add_css_class("abel-outer");
        frame.add_css_class("abel-app");
        frame.set_child(Some(&behind));
        frame.add_overlay(&sheet.root);
        let window = gtk::Window::builder().default_width(1000).default_height(860).child(&frame).build();
        let css = gtk::CssProvider::new();
        css.load_from_string(&format!("@define-color abel_accent #45e0a0; .abel-app {{ background: #07090c; color: #eceff4; }} {}{}{}{}{}{}{}", crate::chat::CSS, crate::app_window::CSS,
                                      crate::desk_list::CSS, crate::menu::CSS, crate::sheet::CSS, agent_card::CSS, CSS)); // fmt: skip
        gtk::style_context_add_provider_for_display(&WidgetExt::display(&window), &css, 900);
        window.present();
        let shots = std::env::var("PLAN_SHOTS").ok();
        let picture = |name: &str, width: i32| {
            window.set_default_size(width, 860);
            frame.set_size_request(width, 860);
            wait(400);
            if let Some(folder) = &shots {
                save(&frame, &format!("{folder}/{name}.png"));
            }
        };
        let root: gtk::Widget = sheet.root.clone().upcast();
        let press = |words: &str| button(&root, words).unwrap_or_else(|| panic!("no button {words}: {:?}", texts(&root))).emit_clicked();
        let sent: Rc<RefCell<Vec<Chosen>>> = Rc::default();
        let looked = Rc::new(Cell::new(0));
        let show_kept = |card: Handoff, kept: Option<String>, stale: bool| {
            let (into, again) = (sent.clone(), looked.clone());
            HandoffCard::show(&sheet, card, kept, stale, move |chosen| into.borrow_mut().push(chosen), move || again.set(again.get() + 1))
        };
        let show = |card: Handoff, kept: Option<String>| show_kept(card, kept, false);
        let mut card = tests::card();
        card.objective.title = "Draw the timeline".into();
        card.brief = "Objective O5: Draw the timeline\nOne bar per flow, from its first packet to its last.\n\nIt is done when:\n- a sample capture shows every flow\n- the tests pass\n\nBefore it: O3 and O4 (done).".into();
        card.checks.extend([Checked { says: "It has no parts.".into(), ok: true }, Checked { says: "It waits to be done.".into(), ok: true }]);

        // A new agent, on a branch of its own: the focus is on the card, on no button.
        let shown = show(card.clone(), None);
        picture("handoff-new-1000", 1000);
        let focus = gtk::prelude::RootExt::focus(&window).expect("something has the focus");
        assert!(focus.downcast_ref::<gtk::Button>().is_none(), "a stray Enter hands nothing over");
        press("O4: abel/o4");
        press("Hand over");
        assert_eq!(sent.borrow().last().unwrap(), &Chosen { agent: "codex".into(), own_branch: true, start: "abel/o4".into(), text: card.brief.clone(), ..Default::default() });
        assert!(shown.waits() && button(&root, "Handing over…").is_some_and(|button| !button.is_sensitive()));
        // The plan changed meanwhile: the edited brief stays, and Look again asks for a new card that keeps it.
        shown.buffer.insert_at_cursor(" Mind the time zones.");
        shown.failed("old_plan", "The plan changed meanwhile. Look at it again.");
        picture("handoff-refused-620", 620);
        assert!(!shown.waits());
        press("Look again");
        assert!(shown.waits() && looked.get() == 1);
        let kept = shown.edited();
        assert!(kept.as_deref().is_some_and(|text| text.ends_with("Mind the time zones.")));
        // A running one that waits: no place, no branch; a line that may not be empty is sent to only when said.
        // The objective's brief changed too: the owner's text stays, and the new one is a click away.
        let changed = Handoff { brief: format!("{}\nAnd the DNS names.", card.brief), ..card.clone() };
        let shown = show_kept(changed.clone(), kept.clone(), true);
        assert_eq!(text_of(&shown.buffer), kept.clone().unwrap());
        picture("handoff-stale-1000", 1000);
        press("Use the new brief");
        assert_eq!(text_of(&shown.buffer), changed.brief);
        assert!(button(&root, "Use the new brief").is_none());
        let shown = show(card.clone(), kept.clone());
        assert!(button(&root, "Use the new brief").is_none(), "the same brief: nothing to say");
        assert_eq!(texts(&root).iter().filter(|text| text.ends_with("Mind the time zones.")).count(), 0, "a text view is no label");
        assert_eq!(text_of(&shown.buffer), kept.unwrap());
        press("Claude Code 4");
        picture("handoff-running-1000", 1000);
        press("Hand over");
        shown.failed("half_typed", "Something may have been typed in it since its last turn.");
        press("Hand over anyway");
        assert_eq!((sent.borrow().last().unwrap().terminal.as_str(), sent.borrow().last().unwrap().sure), ("t4", true));
        // A brief of 8,000 characters is there whole, and may be sent.
        let long: String = "Every flow gets one bar; ".repeat(320);
        assert_eq!(long.chars().count(), 8000);
        let shown = show(Handoff { brief: long.clone(), ..card.clone() }, None);
        picture("handoff-long-1000", 1000);
        assert_eq!(text_of(&shown.buffer), long);
        assert!(button(&root, "Hand over").unwrap().is_sensitive());
        // What the core found stands with a mark and words, and stops it.
        let mut waiting = card.clone();
        waiting.checks[1] = Checked { says: "It waits for O3.".into(), ok: false };
        show(waiting, None);
        picture("handoff-waits-620", 620);
        assert!(!button(&root, "Hand over").unwrap().is_sensitive());
        window.destroy();
    }
}
