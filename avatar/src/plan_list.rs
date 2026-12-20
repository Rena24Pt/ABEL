//! The plan as a list: a line for each objective in the order of the work, its parts under it, with what it needs and how
//! it stands in columns of their own. It is kept: choosing, or an agent that moves, leaves the keyboard and the place.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use gtk::{gdk, glib};
use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk::Desk;
use crate::desk_list::flat;
use crate::plan::{capital, mark, parts, rows, says, who, Mark, Objective, Plan, Status};
use crate::plan_parts::{column, line, mark_class, mark_icon, row};

/// Under this the needs have no column of their own.
const ROOMY: i32 = 620;
const NEEDS: i32 = 98;
const SAYS: i32 = 126;

/// What a line shows: another one is drawn only when this changes.
#[derive(Debug, Clone, PartialEq)]
pub struct Line {
    pub key: String,
    pub title: String,
    pub depth: u8,
    pub mark: Mark,
    /// What it needs, and whether that is done.
    pub needs: Vec<(String, bool)>,
    pub says: String,
    pub whole: bool,
    /// All of it, for the pointer and for a screen reader.
    pub full: String,
}

pub fn lines(plan: &Plan, desk: &Desk) -> Vec<Line> {
    rows(plan).into_iter().map(|(n, depth)| {
        let o = &plan.objectives[n];
        let shown = mark(o, desk);
        let needs = o.needs.iter().map(|key| (key.clone(), plan.objective(key).is_some_and(|one| one.status == Status::Done))).collect();
        Line { key: o.key.clone(), title: o.title.clone(), depth, mark: shown, needs, says: short(plan, o, shown, desk), whole: !o.leaf, full: format!("{} {}, {}", o.key, o.title, says(o, desk)) }
    }).collect() // fmt: skip
}

/// Its state in a word or two: who is on it, where somebody is.
fn short(plan: &Plan, o: &Objective, shown: Mark, desk: &Desk) -> String {
    let (done, of) = parts(plan, &o.key);
    match shown {
        Mark::Pending | Mark::Waits | Mark::Working if of > 0 => format!("{done} of {of} parts"),
        Mark::Working => who(o, desk).unwrap_or_else(|| capital(shown.word())),
        Mark::Needs => format!("{} needs you", who(o, desk).unwrap_or_default()).trim().to_string(),
        Mark::Check => "Check the work".to_string(),
        Mark::Failed => "Stopped".to_string(),
        _ => capital(shown.word()),
    }
}

/// The line's words and marks, on its button.
fn dress(button: &gtk::Button, one: &Line, roomy: bool) {
    let face = row(10);
    let picture = mark_icon(one.mark, 16);
    picture.set_margin_start(i32::from(one.depth) * 26);
    face.append(&picture);
    let number = line(&one.key, "abel-plan-key");
    number.set_width_chars(4);
    face.append(&number);
    let title = line(&one.title, "abel-plan-row-title");
    mark_class(&title, "done", matches!(one.mark, Mark::Done | Mark::Cancelled));
    mark_class(&title, "whole", one.whole);
    title.set_hexpand(true);
    face.append(&title);
    if roomy {
        face.append(&needs(&one.needs));
    }
    let says = line(&one.says, "abel-plan-says");
    says.add_css_class(one.mark.tone());
    says.set_size_request(if roomy { SAYS } else { -1 }, -1);
    says.set_max_width_chars(20);
    face.append(&says);
    button.set_child(Some(&face));
    button.set_tooltip_text(Some(&one.full));
    button.update_property(&[gtk::accessible::Property::Label(&one.full)]);
}

type Told = Box<dyn Fn(&str, bool)>;

pub struct ListView {
    pub root: gtk::Box,
    scroll: gtk::ScrolledWindow,
    list: gtk::Box,
    columns: gtk::Box,
    shown: RefCell<(Vec<Line>, bool)>,
    buttons: RefCell<Vec<(String, gtk::Button)>>,
    chosen: RefCell<Option<String>>,
    /// An objective was chosen here; true: with Enter, for its next step.
    told: Told,
    me: Weak<ListView>,
}

impl ListView {
    pub fn new(told: impl Fn(&str, bool) + 'static) -> Rc<ListView> {
        let root = column(0);
        root.set_hexpand(true);
        root.set_vexpand(true);
        let columns = row(10);
        columns.add_css_class("abel-plan-columns");
        let name = line("Objective", "abel-plan-column");
        name.set_hexpand(true);
        columns.append(&name);
        for (words, width) in [("Needs", NEEDS), ("Status", SAYS)] {
            let label = line(words, "abel-plan-column");
            label.set_size_request(width, -1);
            columns.append(&label);
        }
        root.append(&columns);
        let list = column(1);
        list.add_css_class("abel-plan-list");
        list.update_property(&[gtk::accessible::Property::Label("The plan's objectives")]);
        let scroll = gtk::ScrolledWindow::new();
        scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroll.set_vexpand(true);
        scroll.set_child(Some(&list));
        root.append(&scroll);
        let view = Rc::new_cyclic(|me: &Weak<ListView>| ListView { root, scroll, list, columns, shown: RefCell::new((Vec::new(), true)), buttons: RefCell::default(), chosen: RefCell::default(), told: Box::new(told), me: me.clone() });
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = view.me.clone();
        keys.connect_key_pressed(move |_, key, _, held| {
            use gdk::{Key as K, ModifierType};
            let Some(view) = weak.upgrade() else { return glib::Propagation::Proceed };
            if held.intersects(ModifierType::CONTROL_MASK | ModifierType::ALT_MASK | ModifierType::SUPER_MASK) {
                return glib::Propagation::Proceed;
            }
            match key {
                K::Down | K::KP_Down => view.go(|at, _| at + 1),
                K::Up | K::KP_Up => view.go(|at, _| at.saturating_sub(1)),
                K::Page_Down | K::KP_Page_Down => view.go(|at, _| at + 10),
                K::Page_Up | K::KP_Page_Up => view.go(|at, _| at.saturating_sub(10)),
                K::Home | K::KP_Home => view.go(|_, _| 0),
                K::End | K::KP_End => view.go(|_, last| last),
                K::Return | K::KP_Enter => {
                    let focused = view.buttons.borrow().iter().find(|(_, one)| one.is_focus()).map(|(key, _)| key.clone());
                    let Some(key) = focused else { return glib::Propagation::Proceed };
                    view.choose(Some(&key));
                    (view.told)(&key, true);
                }
                _ => return glib::Propagation::Proceed,
            }
            glib::Propagation::Stop
        });
        view.list.add_controller(keys);
        view
    }

    /// The keyboard goes to another line, and chooses it.
    fn go(&self, to: impl Fn(usize, usize) -> usize) {
        let found = {
            let buttons = self.buttons.borrow();
            let Some(last) = buttons.len().checked_sub(1) else { return };
            let at = buttons.iter().position(|(_, one)| one.is_focus()).unwrap_or(0);
            buttons[to(at, last).min(last)].clone()
        };
        found.1.grab_focus(); // and it comes into view
        if self.chosen.borrow().as_deref() != Some(found.0.as_str()) {
            self.choose(Some(&found.0));
            (self.told)(&found.0, false);
        }
    }

    /// The plan as it is now, in this width.
    pub fn take(&self, plan: &Plan, desk: &Desk, width: i32) {
        let now = (lines(plan, desk), width >= ROOMY);
        if *self.shown.borrow() == now {
            return;
        }
        let same = {
            let was = self.shown.borrow();
            was.1 == now.1 && was.0.iter().map(|one| &one.key).eq(now.0.iter().map(|one| &one.key))
        };
        if same {
            // The same objectives: only the lines with something new are drawn, and all stay where they are.
            let was = self.shown.replace(now.clone());
            for ((_, button), (old, new)) in self.buttons.borrow().iter().zip(was.0.iter().zip(&now.0)) {
                if old != new {
                    dress(button, new, now.1);
                }
            }
            return;
        }
        let focused = self.buttons.borrow().iter().find(|(_, one)| one.is_focus()).map(|(key, _)| key.clone());
        while let Some(child) = self.list.first_child() {
            self.list.remove(&child);
        }
        self.columns.set_visible(now.1); // two things on a line need no headings
        let chosen = self.chosen.borrow().clone();
        let buttons = now.0.iter().map(|one| {
            let button = self.row(one, now.1);
            mark_class(&button, "on", chosen.as_deref() == Some(one.key.as_str()));
            self.list.append(&button);
            (one.key.clone(), button)
        }).collect(); // fmt: skip
        self.buttons.replace(buttons);
        self.shown.replace(now);
        if let Some(key) = focused {
            self.focus_on(&key);
        }
    }

    fn row(&self, one: &Line, roomy: bool) -> gtk::Button {
        let button = flat("", "");
        button.add_css_class("abel-plan-row");
        button.set_focus_on_click(true);
        dress(&button, one, roomy);
        let (weak, key) = (self.me.clone(), one.key.clone());
        button.connect_clicked(move |_| {
            if let Some(view) = weak.upgrade() {
                view.choose(Some(&key));
                (view.told)(&key, false);
            }
        });
        button
    }

    pub fn choose(&self, key: Option<&str>) {
        if self.chosen.borrow().as_deref() == key {
            return;
        }
        self.chosen.replace(key.map(str::to_string));
        for (one, button) in self.buttons.borrow().iter() {
            mark_class(button, "on", key == Some(one.as_str()));
        }
    }

    /// The keyboard is on one of its lines, whether or not the window is the one being used.
    pub fn has_focus(&self) -> bool {
        self.buttons.borrow().iter().any(|(_, one)| one.is_focus())
    }

    /// The keyboard goes to the chosen line.
    pub fn focus(&self) {
        let chosen = self.chosen.borrow().clone();
        if let Some(key) = chosen {
            self.focus_on(&key);
        }
    }

    fn focus_on(&self, key: &str) {
        let button = self.buttons.borrow().iter().find(|(one, _)| one == key).map(|(_, button)| button.clone());
        if let Some(button) = button {
            button.grab_focus();
        }
    }

    /// The chosen line comes into view (it was chosen somewhere else).
    pub fn bring_in(&self) {
        let button = self.chosen.borrow().as_ref().and_then(|key| self.buttons.borrow().iter().find(|(one, _)| one == key).map(|(_, button)| button.clone()));
        let Some(button) = button else { return };
        let (weak, list) = (self.scroll.downgrade(), self.list.downgrade());
        glib::idle_add_local_once(move || {
            let (Some(scroll), Some(list)) = (weak.upgrade(), list.upgrade()) else { return };
            if let Some(at) = button.compute_bounds(&list) {
                let (top, bottom) = (f64::from(at.y()), f64::from(at.y() + at.height()));
                scroll.vadjustment().clamp_page(top - 12.0, bottom + 20.0);
            }
        });
    }
}

/// The numbers of what it needs: those still to come stand out, the done ones step back.
fn needs(all: &[(String, bool)]) -> gtk::Label {
    const MOST: usize = 3;
    let label = line("", "abel-plan-needs");
    label.set_size_request(NEEDS, -1);
    let (text, done) = needs_text(all, MOST);
    label.set_text(&text);
    let attributes = gtk::pango::AttrList::new();
    for (from, to) in done {
        let mut dim = gtk::pango::AttrColor::new_foreground(0x6a00, 0x7200, 0x8000);
        dim.set_start_index(from as u32);
        dim.set_end_index(to as u32);
        attributes.insert(dim);
    }
    label.set_attributes(Some(&attributes));
    label
}

/// The text, and where the done ones are in it.
fn needs_text(all: &[(String, bool)], most: usize) -> (String, Vec<(usize, usize)>) {
    let (mut text, mut done) = (String::new(), Vec::new());
    let mut order: Vec<&(String, bool)> = all.iter().collect();
    order.sort_by_key(|(_, done)| *done); // what it still waits for is never the part that is cut
    for (n, (key, is_done)) in order.iter().take(most).enumerate() {
        if n > 0 {
            text.push_str(", ");
        }
        let from = text.len();
        text.push_str(key);
        if *is_done {
            done.push((from, text.len()));
        }
    }
    if all.len() > most {
        text.push_str(&format!(" +{}", all.len() - most));
    }
    (text, done)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_is_still_waited_for_comes_first_and_is_never_cut() {
        let needs: Vec<(String, bool)> = [("O1", true), ("O2", true), ("O3", true), ("O4", false), ("O5", false)].map(|(key, done)| (key.to_string(), done)).to_vec();
        assert_eq!(needs_text(&needs, 3), ("O4, O5, O1 +2".to_string(), vec![(8, 10)]));
        assert_eq!(needs_text(&[], 3), (String::new(), vec![]));
    }

    #[test]
    fn a_line_says_who_or_how_many() {
        let one = |key: &str, parent: &str, status, leaf| Objective { key: key.into(), title: "T".into(), parent: parent.into(), status, leaf, ..Default::default() };
        let plan = Plan { objectives: vec![one("O1", "", Status::Pending, false), one("O2", "O1", Status::Done, true), one("O3", "O1", Status::Pending, true)], ..Default::default() };
        let found = lines(&plan, &Desk::default());
        assert_eq!(found.iter().map(|one| (one.key.as_str(), one.depth, one.says.as_str(), one.whole)).collect::<Vec<_>>(),
                   [("O1", 0, "1 of 2 parts", true), ("O2", 1, "Done", false), ("O3", 1, "Not begun", false)]);
        assert_eq!(found[2].full, "O3 T, not begun");
    }
}
