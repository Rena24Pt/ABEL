//! The plan's name in the Plan tab's header, and the list of plans under it: look for one, choose one, begin a new one.
//! What can be done WITH a plan is in the header's own menu. The list is kept and filled again, so that an agent that
//! moves does not close it or lose what is typed in it.

use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};

use gtk::{gdk, glib};
use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk_list::{dressed, flat};
use crate::icons::icon;
use crate::menu;
use crate::plan::{percent, Summary};
use crate::plan_parts::{column, line, mark_class, row, Bar};

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Pick {
    Plan(i64),
    New,
}

struct Choice {
    button: gtk::Button,
    id: i64,
    name: String,
    archived: bool,
}

pub struct Picker {
    pub button: gtk::MenuButton,
    face: gtk::Box,
    list: gtk::Box,
    pub(crate) search: gtk::SearchEntry,
    none: gtk::Label,
    /// The list's place: gone while nothing is found.
    scroll: gtk::ScrolledWindow,
    pub(crate) archive: gtk::Button,
    /// Archived plans are listed too.
    all: Cell<bool>,
    choices: RefCell<Vec<Choice>>,
    shown: RefCell<(Vec<Summary>, i64)>,
    told: Box<dyn Fn(Pick)>,
    me: Weak<Picker>,
}

/// What a search finds: the places of the plans to show, and how many archived ones it leaves out.
pub fn found<'a>(plans: impl Iterator<Item = (&'a str, bool)>, query: &str, all: bool) -> (Vec<bool>, usize) {
    let query = query.trim().to_lowercase();
    let mut left = 0;
    let shown = plans.map(|(name, archived)| {
        let fits = name.to_lowercase().contains(&query);
        let hidden = archived && !all;
        left += usize::from(fits && hidden);
        fits && !hidden
    }).collect(); // fmt: skip
    (shown, left)
}

impl Picker {
    pub fn new(told: impl Fn(Pick) + 'static) -> Rc<Picker> {
        let button = gtk::MenuButton::new();
        button.add_css_class("abel-plan-pick");
        button.set_valign(gtk::Align::Center);
        button.set_visible(false);
        let face = row(8);
        button.set_child(Some(&face));
        let popover = menu::popover();
        popover.add_css_class("abel-plan-plans");
        popover.set_halign(gtk::Align::Start); // its edge at the button's
        popover.set_position(gtk::PositionType::Bottom);
        let body = column(6);
        body.set_size_request(316, -1);
        let search = gtk::SearchEntry::new();
        search.set_placeholder_text(Some("Find a plan"));
        search.update_property(&[gtk::accessible::Property::Label("Find a plan")]);
        body.append(&search);
        let list = column(2);
        let scroll = gtk::ScrolledWindow::new();
        scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroll.set_propagate_natural_height(true);
        scroll.set_max_content_height(312);
        scroll.set_child(Some(&list));
        body.append(&scroll);
        let none = crate::sheet::label("", "abel-plan-none");
        none.set_max_width_chars(36);
        none.set_visible(false);
        body.append(&none);
        body.append(&gtk::Separator::new(gtk::Orientation::Horizontal));
        let foot = row(4);
        let new = dressed("plus", "New plan", "");
        new.set_focus_on_click(true);
        let archive = flat("", "");
        archive.set_hexpand(true);
        archive.set_halign(gtk::Align::End);
        foot.append(&new);
        foot.append(&archive);
        body.append(&foot);
        popover.set_child(Some(&body));
        button.set_popover(Some(&popover));
        menu::calm(&popover);
        button.connect_active_notify(|button| button.set_has_tooltip(!button.is_active())); // it would stand over the list
        search.set_key_capture_widget(Some(&body)); // typing on a row goes on looking

        let picker = Rc::new_cyclic(|me: &Weak<Picker>| Picker { button, face, list, search, none, scroll, archive, all: Cell::new(false), choices: RefCell::default(), shown: RefCell::default(), told: Box::new(told), me: me.clone() });
        let weak = picker.me.clone();
        picker.search.connect_changed(move |_| weak.upgrade().into_iter().for_each(|picker| picker.filter()));
        let weak = picker.me.clone();
        picker.search.connect_activate(move |_| {
            if let Some(first) = weak.upgrade().and_then(|picker| picker.seen().into_iter().next()) {
                first.emit_clicked();
            }
        });
        let close = popover.downgrade();
        picker.search.connect_stop_search(move |_| close.upgrade().into_iter().for_each(|popover| popover.popdown()));
        let weak = picker.me.clone();
        picker.archive.connect_clicked(move |_| {
            if let Some(picker) = weak.upgrade() {
                picker.all.set(!picker.all.get());
                picker.filter();
            }
        });
        let weak = picker.me.clone();
        new.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|picker| picker.pick(Pick::New)));
        let weak = picker.me.clone();
        popover.connect_show(move |_| {
            if let Some(picker) = weak.upgrade() {
                picker.search.set_text("");
                picker.filter();
                picker.search.grab_focus();
            }
        });
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = picker.me.clone();
        keys.connect_key_pressed(move |_, key, _, _| {
            let Some(picker) = weak.upgrade() else { return glib::Propagation::Proceed };
            match key {
                gdk::Key::Down | gdk::Key::KP_Down => picker.go(1),
                gdk::Key::Up | gdk::Key::KP_Up => picker.go(-1),
                _ => return glib::Propagation::Proceed,
            }
            glib::Propagation::Stop
        });
        body.add_controller(keys);
        picker
    }

    fn pick(&self, what: Pick) {
        self.button.popdown();
        (self.told)(what);
    }

    /// The rows that are shown, from the top.
    fn seen(&self) -> Vec<gtk::Button> {
        self.choices.borrow().iter().filter(|one| one.button.is_visible()).map(|one| one.button.clone()).collect()
    }

    /// The arrow keys: from the search into the rows, through them, and back.
    fn go(&self, by: i32) {
        let rows = self.seen();
        let at = rows.iter().position(|row| row.is_focus()).map_or(-1, |at| at as i32) + by;
        match rows.get(at.max(0) as usize) {
            Some(row) if at >= 0 => _ = row.grab_focus(),
            _ if at < 0 => _ = self.search.grab_focus(),
            _ => {} // past the last: it stays
        }
    }

    /// The plans as they are now, and the chosen one.
    pub fn take(&self, plans: &[Summary], chosen: i64) {
        if *self.shown.borrow() == (plans.to_vec(), chosen) {
            return;
        }
        self.shown.replace((plans.to_vec(), chosen));
        let Some(current) = plans.iter().find(|one| one.id == chosen) else { return self.button.set_visible(false) };
        while let Some(child) = self.face.first_child() {
            self.face.remove(&child);
        }
        self.face.append(&state_icon(current, 12));
        self.face.append(&line(&current.name, "abel-plan-name"));
        let chevron = icon("down", 14);
        chevron.add_css_class("chevron");
        self.face.append(&chevron);
        let caption = current.caption();
        self.button.set_tooltip_text(Some(&caption));
        self.button.set_has_tooltip(!self.button.is_active());
        self.button.update_property(&[gtk::accessible::Property::Label(&format!("Choose plan, {caption}"))]);
        self.button.set_visible(true);

        let focused = self.choices.borrow().iter().find(|one| one.button.is_focus()).map(|one| one.id);
        while let Some(child) = self.list.first_child() {
            self.list.remove(&child);
        }
        // The living ones in the core's order, and the archived ones after them.
        let mut order: Vec<&Summary> = plans.iter().collect();
        order.sort_by_key(|one| one.state == "archived");
        let choices: Vec<Choice> = order.into_iter().map(|one| {
            let button = choice(one, one.id == chosen);
            let (weak, id) = (self.me.clone(), one.id);
            button.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|picker| picker.pick(Pick::Plan(id))));
            self.list.append(&button);
            Choice { button, id, name: one.name.clone(), archived: one.state == "archived" && one.id != chosen }
        }).collect(); // fmt: skip
        self.choices.replace(choices);
        self.filter();
        if let Some(row) = focused.and_then(|id| self.choices.borrow().iter().find(|one| one.id == id).map(|one| one.button.clone())) {
            row.grab_focus();
        }
    }

    fn filter(&self) {
        let (query, all) = (self.search.text(), self.all.get());
        let choices = self.choices.borrow();
        let (shown, left) = found(choices.iter().map(|one| (one.name.as_str(), one.archived)), &query, all);
        let mut first = !query.trim().is_empty();
        for (one, shown) in choices.iter().zip(&shown) {
            one.button.set_visible(*shown);
            mark_class(&one.button, "first", *shown && std::mem::take(&mut first)); // what Enter takes
        }
        let archived = choices.iter().filter(|one| one.archived).count();
        self.archive.set_visible(archived > 0);
        self.archive.set_label(&if all { "Hide archived".to_string() } else { format!("Show {archived} archived") });
        self.none.set_visible(!shown.contains(&true));
        self.scroll.set_visible(shown.contains(&true));
        self.none.set_text(match left {
            0 => "No plan has that in its name.",
            1 => "Only an archived plan has that in its name.",
            _ => "Only archived plans have that in their names.",
        });
    }
}

pub fn state_icon(plan: &Summary, size: i32) -> gtk::DrawingArea {
    let picture = icon(plan.icon(), size);
    picture.add_css_class("abel-plan-state");
    picture.add_css_class(&plan.state);
    picture
}

/// Agents with a terminal open for a plan: a terminal's picture and how many.
pub fn running(many: i64, words: bool) -> gtk::Box {
    let shown = row(5);
    shown.add_css_class("abel-plan-running");
    shown.append(&icon("term", 14));
    shown.append(&gtk::Label::new(Some(&if words { format!("{many} running") } else { many.to_string() })));
    shown.set_tooltip_text(Some(&if many == 1 { "1 agent is open for this plan".to_string() } else { format!("{many} agents are open for this plan") }));
    shown
}

fn choice(one: &Summary, chosen: bool) -> gtk::Button {
    let button = flat("", "");
    button.add_css_class("abel-plan-choice");
    button.set_focus_on_click(true);
    let face = row(10);
    let state = state_icon(one, 12);
    state.set_valign(gtk::Align::Start);
    state.set_margin_top(4);
    face.append(&state);
    let words = column(4);
    words.set_hexpand(true);
    let name = line(&one.name, "abel-plan-choice-name");
    name.set_max_width_chars(34);
    words.append(&name);
    let under = row(8);
    let bar = Bar::new(64);
    bar.set(one.done, one.of);
    mark_class(&bar.root, "still", one.state != "active");
    under.append(&bar.root);
    under.append(&line(&if one.of == 0 { "No objectives yet".to_string() } else { format!("{} of {}", one.done, one.of) }, "abel-plan-count"));
    if let Some(tag) = one.tag() {
        under.append(&line(tag, "abel-plan-count"));
    }
    if one.running > 0 {
        under.append(&running(one.running, true));
    }
    words.append(&under);
    face.append(&words);
    if chosen {
        let tick = icon("check", 16);
        tick.add_css_class("chosen");
        face.append(&tick);
        button.add_css_class("on");
    }
    button.set_child(Some(&face));
    let share = percent(one.done, one.of);
    button.update_property(&[gtk::accessible::Property::Label(&format!("{}, {}, {} of {} done, {share} percent, {} running{}", one.name, one.state, one.done, one.of, one.running, if chosen { ", chosen" } else { "" }))]);
    button
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn archived_plans_are_found_only_when_they_are_asked_for_but_said() {
        let plans = || [("Packet Lab", false), ("Voice", false), ("Old lab", true)].into_iter();
        assert_eq!(found(plans(), "", false), (vec![true, true, false], 1));
        assert_eq!(found(plans(), " LAB ", false), (vec![true, false, false], 1));
        assert_eq!(found(plans(), "lab", true), (vec![true, false, true], 0));
        assert_eq!(found(plans(), "old", false), (vec![false, false, false], 1), "nothing is shown, and it is said why");
        assert_eq!(found(plans(), "none of them", true), (vec![false; 3], 0));
    }
}
