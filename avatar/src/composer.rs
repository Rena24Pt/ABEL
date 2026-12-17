//! Where the owner writes a prompt for an agent, with her help if they like. It lies over the lower part
//! of the workspace, so the terminal under it keeps its size. Only a click on Send sends, and only to an
//! agent that waits for its next prompt; what was not sent stays here, for each terminal its own.

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::rc::{Rc, Weak};

use gtk::prelude::*;
use gtk::{gdk, glib};
use gtk4 as gtk;

use crate::agent_card::{text_of, writing};
use crate::desk::{too_much, State, Terminal, SENT};
use crate::desk_list::{dressed, flat, mark, picture, retext};
use crate::sheet::label;

pub const CSS: &str = "
.abel-composer { background-color: #10141b; border-radius: 14px; box-shadow: 0 0 0 1px rgba(255,255,255,0.12), 0 12px 40px rgba(0,0,0,0.7); padding: 12px 14px; margin: 12px; }
.abel-composer .abel-write { background-color: #07090c; }
";

/// Why nothing can be sent to it now. None: it waits for its next prompt. (The core decides; this only says it earlier.)
pub fn why_send_is_off(one: &Terminal) -> Option<&'static str> {
    match one.state {
        State::Done => None,
        State::Ended => Some("It has ended."),
        _ if !one.reports => Some("Type in its terminal: ABEL cannot see when it is ready."),
        State::Starting => Some("It is starting: give it its first prompt in its terminal."),
        State::Working => Some("It is working: you can send when it is done."),
        State::Waiting => Some("It asks you something: answer in its terminal."),
        State::Failed => Some("It stopped with an error: look at its terminal."),
        _ => Some("What it is doing is not known: it tells at its next step."),
    }
}

/// What is written for one terminal.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Draft {
    pub text: String,
    /// The owner's own text, while hers stands in its place.
    pub mine: Option<String>,
    /// The number of the question she works on.
    pub asked: Option<u32>,
    pub helped: bool,
    pub problem: String,
}

impl Draft {
    /// The owner wrote. True: she worked on the text as it was, and that is over.
    pub fn typed(&mut self, text: &str) -> bool {
        if self.text == text {
            return false;
        }
        self.text = text.to_string();
        self.problem.clear();
        self.asked.take().is_some()
    }

    /// Her answer to question `number`. False: it is not for what stands here now.
    pub fn improved(&mut self, number: u32, text: &str, problem: &str) -> bool {
        if self.asked != Some(number) {
            return false;
        }
        self.asked = None;
        self.problem = problem.to_string();
        if !text.is_empty() {
            self.mine.get_or_insert(std::mem::replace(&mut self.text, text.to_string()));
            self.helped = true;
        }
        true
    }

    pub fn back(&mut self) {
        if let Some(mine) = self.mine.take() {
            self.text = mine;
            self.helped = false;
        }
    }
}

/// She begins with one, and that ends what she was writing for another: she does one at a time.
fn begin(drafts: &mut HashMap<String, Draft>, id: &str, number: u32) {
    drafts.values_mut().for_each(|draft| draft.asked = None);
    let draft = drafts.entry(id.to_string()).or_default();
    (draft.asked, draft.problem) = (Some(number), String::new());
}

/// What the owner pressed.
pub enum Act {
    Improve { terminal: String, number: u32, text: String },
    Stop,
    Send { terminal: String, text: String, helped: bool },
    Closed,
}

pub struct Composer {
    pub root: gtk::Box,
    title: gtk::Label,
    state: gtk::Box,
    view: gtk::TextView,
    problem: gtk::Label,
    improve: gtk::Button,
    stop: gtk::Button,
    back: gtk::Button,
    why: gtk::Label,
    send: gtk::Button,
    drafts: RefCell<HashMap<String, Draft>>,
    one: RefCell<Option<Terminal>>,
    number: Cell<u32>,
    /// A text is on its way to this terminal.
    sending: RefCell<Option<String>>,
    /// The text is being put in by us, not typed.
    filling: Cell<bool>,
    told: Box<dyn Fn(Act)>,
}

impl Composer {
    pub fn new(told: impl Fn(Act) + 'static) -> Rc<Composer> {
        let root = gtk::Box::new(gtk::Orientation::Vertical, 8);
        root.add_css_class("abel-composer");
        root.set_valign(gtk::Align::End);
        root.set_visible(false);
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let title = label("", "abel-pane-name");
        title.set_hexpand(true);
        let state = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        let close = picture("close", "Close (what you wrote stays)");
        head.append(&title);
        head.append(&state);
        head.append(&close);
        let (place, view) = writing("A prompt for this agent", 120);
        let problem = label("", "abel-sheet-why");
        let foot = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        let improve = dressed("star", "Improve it", "She rewrites it as a clear prompt, on this machine. Nothing is sent.");
        let (stop, back) = (flat("Stop", ""), flat("Back to my text", ""));
        let why = label("", "abel-pane-says");
        why.set_hexpand(true);
        why.set_xalign(1.0);
        let send = flat("Send", "");
        send.add_css_class("yes");
        for one in [improve.upcast_ref::<gtk::Widget>(), stop.upcast_ref(), back.upcast_ref(), why.upcast_ref(), send.upcast_ref()] {
            one.set_valign(gtk::Align::Center);
            foot.append(one);
        }
        root.append(&head);
        root.append(&place);
        root.append(&problem);
        root.append(&foot);
        let made = Rc::new(Composer {
            root, title, state, view, problem, improve, stop, back, why, send, drafts: RefCell::default(), one: RefCell::default(), number: Cell::new(0), sending: RefCell::default(),
            filling: Cell::new(false), told: Box::new(told),
        });
        let on = |button: &gtk::Button, act: fn(&Composer)| {
            let weak: Weak<Composer> = Rc::downgrade(&made);
            button.connect_clicked(move |_| {
                if let Some(composer) = weak.upgrade() {
                    act(&composer);
                }
            });
        };
        on(&close, Composer::close);
        on(&made.improve, Composer::ask_her);
        on(&made.stop, |composer| {
            composer.change(|draft| draft.asked = None);
            (composer.told)(Act::Stop);
        });
        on(&made.back, |composer| composer.change(Draft::back));
        on(&made.send, |composer| {
            let Some((terminal, draft)) = composer.now() else { return };
            composer.sending.replace(Some(terminal.clone()));
            composer.draw();
            (composer.told)(Act::Send { terminal, text: draft.text, helped: draft.helped });
        });
        let weak = Rc::downgrade(&made);
        made.view.buffer().connect_changed(move |buffer| {
            let Some(composer) = weak.upgrade().filter(|composer| !composer.filling.get()) else { return };
            let text = text_of(buffer);
            let mut over = false;
            composer.change(|draft| over = draft.typed(&text));
            if over {
                (composer.told)(Act::Stop); // she worked on what stood there before
            }
        });
        let keys = gtk::EventControllerKey::new();
        let weak = Rc::downgrade(&made);
        keys.connect_key_pressed(move |_, key, _, _| match weak.upgrade() {
            Some(composer) if key == gdk::Key::Escape => {
                composer.close();
                glib::Propagation::Stop
            }
            _ => glib::Propagation::Proceed,
        });
        made.root.add_controller(keys);
        made
    }

    pub fn terminal(&self) -> Option<String> {
        self.one.borrow().as_ref().map(|one| one.id.clone())
    }

    /// The terminal it is open for, and what is written for it.
    fn now(&self) -> Option<(String, Draft)> {
        let id = self.terminal()?;
        let draft = self.drafts.borrow().get(&id).cloned().unwrap_or_default();
        Some((id, draft))
    }

    fn change(&self, change: impl FnOnce(&mut Draft)) {
        if let Some(id) = self.terminal() {
            change(self.drafts.borrow_mut().entry(id).or_default());
            self.draw();
        }
    }

    pub fn open(&self, one: &Terminal) {
        self.one.replace(Some(one.clone()));
        self.root.set_visible(true);
        self.draw();
        self.view.grab_focus();
    }

    /// Open with this text in it, as if typed: what was written for it before is kept to go back to.
    pub fn open_with(&self, one: &Terminal, text: &str) {
        {
            let mut drafts = self.drafts.borrow_mut();
            let draft = drafts.entry(one.id.clone()).or_default();
            if !draft.text.trim().is_empty() && draft.text != text {
                draft.mine = Some(draft.text.clone());
            }
            draft.typed(text);
        }
        self.filling.set(true);
        self.open(one);
        self.filling.set(false);
    }

    pub fn close(&self) {
        if self.one.take().is_some() {
            self.root.set_visible(false);
            (self.told)(Act::Closed);
        }
    }

    pub fn has_focus(&self) -> bool {
        self.root.is_visible() && self.view.is_focus()
    }

    /// What its terminal is now; None: it is not shown any more, and this goes too.
    pub fn follow(&self, one: Option<&Terminal>) {
        match one {
            None => self.close(),
            Some(one) if self.one.borrow().as_ref() != Some(one) => {
                self.one.replace(Some(one.clone()));
                self.draw();
            }
            _ => {}
        }
    }

    fn ask_her(&self) {
        self.number.set(self.number.get() + 1);
        let number = self.number.get();
        let Some((terminal, draft)) = self.now() else { return };
        begin(&mut self.drafts.borrow_mut(), &terminal, number);
        self.draw();
        (self.told)(Act::Improve { terminal, number, text: draft.text });
    }

    /// Her answer, whichever terminal it was written for.
    pub fn improved(&self, number: u32, text: &str, problem: &str) {
        self.drafts.borrow_mut().values_mut().any(|draft| draft.improved(number, text, problem));
        self.draw();
    }

    /// Was something asked for this terminal, so that the core's refusal belongs here?
    pub fn waits(&self, terminal: &str) -> bool {
        self.sending.borrow().as_deref() == Some(terminal) || self.drafts.borrow().get(terminal).is_some_and(|draft| draft.asked.is_some())
    }

    /// It was not done; what was written stays.
    pub fn failed(&self, terminal: &str, why: &str) {
        self.sending.take();
        if let Some(draft) = self.drafts.borrow_mut().get_mut(terminal) {
            (draft.asked, draft.problem) = (None, why.to_string());
        }
        self.draw();
    }

    /// The core or the line to it went away: nothing that was asked is answered any more.
    pub fn away(&self) {
        self.sending.take();
        self.drafts.borrow_mut().values_mut().for_each(|draft| draft.asked = None);
        self.draw();
    }

    /// What stands here for this terminal, to send it after all.
    pub fn again(&self, terminal: &str) -> Option<Draft> {
        self.sending.replace(Some(terminal.to_string()));
        self.draw();
        self.drafts.borrow().get(terminal).cloned()
    }

    pub fn sent(&self, terminal: &str) {
        self.sending.take();
        self.drafts.borrow_mut().remove(terminal);
        if self.terminal().as_deref() == Some(terminal) {
            self.close();
        }
    }

    /// Terminals that are gone take what was written for them along.
    pub fn keep(&self, there: impl Fn(&str) -> bool) {
        self.drafts.borrow_mut().retain(|id, _| there(id));
    }

    fn draw(&self) {
        let Some((id, draft)) = self.now() else { return };
        let Some(one) = self.one.borrow().clone() else { return };
        retext(&self.title, &format!("A prompt for {}", one.title));
        if self.state.widget_name() != one.state.mark() {
            self.state.set_widget_name(one.state.mark());
            while let Some(child) = self.state.first_child() {
                self.state.remove(&child);
            }
            let word = label(one.state.word(), "abel-pane-state");
            word.add_css_class(one.state.mark());
            self.state.append(&mark(one.state));
            self.state.append(&word);
        }
        let buffer = self.view.buffer();
        if text_of(&buffer) != draft.text {
            self.filling.set(true);
            buffer.set_text(&draft.text);
            self.filling.set(false);
        }
        let (asked, empty) = (draft.asked.is_some(), draft.text.trim().is_empty());
        let sending = self.sending.borrow().as_deref() == Some(id.as_str());
        let wrong = too_much(&draft.text);
        let said = if draft.problem.is_empty() { wrong.clone().unwrap_or_default() } else { draft.problem.clone() };
        self.problem.set_visible(!said.is_empty());
        retext(&self.problem, &said);
        self.improve.set_visible(!asked);
        self.improve.set_sensitive(!empty && !sending && draft.text.chars().count() <= SENT);
        self.stop.set_visible(asked);
        self.back.set_visible(draft.mine.is_some() && !asked);
        let off = why_send_is_off(&one);
        retext(&self.why, if asked { "She is writing it anew…" } else if sending { "Sending…" } else { off.unwrap_or("") });
        self.send.set_sensitive(off.is_none() && wrong.is_none() && !empty && !asked && !sending);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn why_send_is_off_for_each_state() {
        let one = |state, reports| Terminal { state, reports, agent: "codex".into(), ..Default::default() };
        assert_eq!(why_send_is_off(&one(State::Done, true)), None);
        let others = [State::Starting, State::Working, State::Waiting, State::Failed, State::Unknown, State::Ended];
        let said: std::collections::HashSet<_> = others.iter().map(|state| why_send_is_off(&one(*state, true)).expect("off")).collect();
        assert_eq!(said.len(), others.len());
        assert!(why_send_is_off(&one(State::Running, false)).is_some_and(|why| why.contains("cannot see")));
    }

    #[test]
    fn an_improved_text_never_replaces_what_was_typed_meanwhile() {
        let mut draft = Draft { text: "rough".into(), asked: Some(3), ..Default::default() };
        assert!(!draft.improved(2, "older", "") && draft.text == "rough");
        assert!(draft.typed("rough and more")); // and she is told to stop
        assert!(!draft.improved(3, "better", "") && draft.text == "rough and more" && !draft.helped);
    }

    #[test]
    fn a_text_for_a_second_agent_ends_the_wait_of_the_first() {
        let mut drafts = HashMap::from([("t1".to_string(), Draft { text: "a".into(), asked: Some(1), ..Default::default() })]);
        begin(&mut drafts, "t2", 2);
        assert_eq!((drafts["t1"].asked, drafts["t1"].text.as_str(), drafts["t2"].asked), (None, "a", Some(2)));
    }

    #[test]
    fn the_owners_text_comes_back_whole() {
        let mut draft = Draft { text: "mine".into(), asked: Some(1), ..Default::default() };
        assert!(draft.improved(1, "hers", "") && draft.helped);
        draft.asked = Some(2);
        assert!(draft.improved(2, "hers again", "") && draft.text == "hers again");
        draft.back();
        assert_eq!((draft.text.as_str(), draft.helped, draft.mine.clone()), ("mine", false, None));
        draft.asked = Some(4);
        assert!(draft.improved(4, "", "She wrote nothing.") && draft.text == "mine" && draft.mine.is_none() && !draft.problem.is_empty());
    }
}
