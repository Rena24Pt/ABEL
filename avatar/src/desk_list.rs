//! The list at the left of the app window: she with what she has to say, the owner's projects with their worktrees,
//! plans and terminals, terminals in other windows, and the pages. It draws what navigator.rs says and tells what was
//! clicked; it decides nothing.
//!
//! A line that says the same as before is kept as it is, so that the scroll, the pointer and the keyboard stay where they
//! are while agents come and go.

use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};

use gtk::{gdk, glib};
use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk::State;
use crate::icons::icon;
use crate::menu;
use crate::navigator::{Group, Grouping, Row, Tally};
use crate::pages::Section;
use crate::plan_parts::{mark_class, Bar};
use crate::plan_picker::{running, state_icon};

pub const CSS: &str = "
.abel-list { background-color: #0b0e13; box-shadow: inset -1px 0 0 rgba(255,255,255,0.07); padding: 0; }
button.abel-flat { background: none; border: none; box-shadow: none; border-radius: 8px; color: #b4bac6; padding: 4px 9px; min-height: 22px; min-width: 14px; font-size: 13px; }
button.abel-flat:hover { background-color: rgba(255,255,255,0.07); color: #eceff4; }
button.abel-flat:focus-visible { outline: 2px solid alpha(@abel_accent, 0.8); outline-offset: -2px; }
button.abel-flat.on { background-color: #1a1f28; color: #eceff4; }
button.abel-flat.yes { background-color: @abel_accent; color: #04140a; font-weight: 600; }
button.abel-flat.danger { background-color: #3a1f20; color: #ffb3ad; }
button.abel-flat:disabled { opacity: 0.45; }
.abel-list button.abel-row { padding: 3px 8px; border-radius: 8px; margin: 1px 0; }
.abel-list button.abel-row.under { padding-left: 4px; }
.abel-list button.abel-row:hover { background-color: rgba(255,255,255,0.05); }
.abel-list button.abel-row.on { background-color: #1a1f28; box-shadow: inset 2px 0 0 @abel_accent; }
.abel-list button.abel-row .abel-icon.what { color: #7d8594; }
.abel-list button.abel-row:hover .abel-icon.what { color: #b4bac6; }
.abel-list button.abel-row.on .abel-icon.what, .abel-list button.abel-row.holds .abel-icon.what { color: @abel_accent; }
.abel-list button.abel-row .abel-icon.fold { color: #7d8594; }
.abel-outer label.abel-row-name { color: #d5dae3; font-size: 13px; }
.abel-outer .on label.abel-row-name { color: #eceff4; }
.abel-outer .gone label.abel-row-name { color: #9aa1ad; }
.abel-outer label.abel-row-group { color: #d5dae3; font-size: 13px; font-weight: 500; }
.abel-outer label.abel-row-says { color: #8c94a3; font-size: 12px; }
.abel-outer label.abel-row-says.needs { color: #f0bd6a; }
.abel-outer label.abel-row-says.stop { color: #ff9d95; }
.abel-outer label.abel-row-says.work { color: @abel_accent; }
.abel-outer label.abel-row-about { color: #7d8594; font-size: 12px; }
.abel-outer label.abel-row-count { color: #8c94a3; font-size: 12px; font-feature-settings: 'tnum'; }
.abel-tally.needs, .abel-outer .abel-tally.needs label { color: #f0bd6a; }
.abel-tally.stop, .abel-outer .abel-tally.stop label { color: #ff9d95; }
.abel-tally.work, .abel-outer .abel-tally.work label { color: @abel_accent; }
.abel-outer .abel-tally label { font-size: 12px; font-feature-settings: 'tnum'; }
.abel-list .abel-plan-running label { font-size: 12px; }
.abel-guide { border-left: 1px solid rgba(255,255,255,0.08); min-width: 5px; }
@keyframes abel-come { from { opacity: 0; } }
.abel-seat.come { animation: abel-come 140ms ease-out; }
.abel-list.still .abel-seat.come { animation: none; }
.abel-list-tools { padding: 2px 8px 3px 8px; }
.abel-list-tools button.abel-flat.by { color: #8c94a3; font-size: 12.5px; padding: 3px 8px; }
.abel-list-tools button.abel-flat.by:hover { color: #eceff4; }
.abel-list-tools button.abel-flat.call { color: #f0bd6a; background-color: rgba(240,189,106,0.13); font-size: 12px; padding: 1px 9px 1px 7px; border-radius: 999px; min-height: 20px; }
.abel-list-tools button.abel-flat.call:hover { background-color: rgba(240,189,106,0.22); }
.abel-outer entry.abel-find { background-color: #171b23; color: #eceff4; border: none; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); min-height: 30px; padding: 0 9px; margin: 0 8px 4px 8px; font-size: 13px; outline: none; }
.abel-outer entry.abel-find:focus-within { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.6); }
.abel-outer entry.abel-find image { color: #8c94a3; -gtk-icon-size: 14px; }
.abel-list-grip { min-width: 6px; transition: background-color 120ms; }
.abel-list-grip:hover, .abel-list-grip.drag { background-color: alpha(@abel_accent, 0.35); }
.abel-outer .abel-state-mark { color: #8c94a3; }
.abel-outer .abel-state-mark.running { color: @abel_accent; }
.abel-outer .abel-state-mark.done { color: #eceff4; }
.abel-outer .abel-state-mark.check { color: @abel_accent; }
.abel-outer .abel-state-mark.failed { color: #ff9d95; }
.abel-outer .abel-state-mark.waiting { color: #f0bd6a; }
.abel-list .abel-seat.head { margin-top: 5px; }
.abel-outer label.abel-project { color: #eceff4; font-weight: 600; font-size: 13.5px; }
.abel-outer label.abel-project.others { color: #b4bac6; }
button.abel-flat.abel-picture { padding: 4px 7px; color: #8c94a3; }
button.abel-flat.abel-picture:hover { color: #eceff4; }
.abel-list.away .abel-rows { opacity: 0.55; }
.abel-outer label.abel-list-note { color: #b4bac6; font-size: 12.5px; padding: 2px 8px; }
.abel-outer label.abel-list-note.error { color: #ff9d95; }
.abel-say { background-color: #1a1f28; border-radius: 12px; padding: 9px 6px 10px 13px; margin: 0 8px; }
.abel-say button.abel-flat.on { background-color: #2a313d; }
.abel-outer label.abel-say-head { color: #b4bac6; font-size: 12px; }
.abel-outer label.abel-say-text { font-size: 13px; }
.abel-nav { border-top: 1px solid rgba(255,255,255,0.07); padding: 8px; }
.abel-nav button.abel-flat { padding: 8px 0 6px 0; border-radius: 10px; color: #8c94a3; }
.abel-nav button.abel-flat:hover { background-color: #10141b; color: #eceff4; }
.abel-nav button.abel-flat.on { background-color: #1a1f28; color: #eceff4; }
.abel-nav button.abel-flat.on .abel-icon { color: @abel_accent; }
.abel-nav button.abel-flat label { font-size: 11.5px; }
.abel-fresh { background-color: rgba(0,0,0,0.012); }
";

#[derive(Debug, Clone, PartialEq)]
pub enum Act {
    Terminal(String),
    /// A group, and whether it is to be folded.
    Fold(String, bool),
    /// A shell at once.
    New(i64),
    /// A menu of what can be started in this project.
    Add(i64, f64, f64),
    /// The same in one of its folders.
    TreeAdd(i64, String, f64, f64),
    /// A menu for this terminal, or this group, at a place in the list.
    TerminalMenu(String, f64, f64),
    ProjectMenu(i64, f64, f64),
    PlanMenu(i64, i64, f64, f64),
    TreeMenu(i64, String, f64, f64),
    /// How the list is grouped and what it leaves out.
    LookMenu(f64, f64),
    /// The Plan tab with this plan of the project.
    Plan(i64, i64),
    ProjectNew,
    Other(String),
    /// A terminal here, in the folder of that window.
    OtherHere(String),
    OtherMenu { id: String, here: bool, x: f64, y: f64 },
    /// What she said is about this terminal: show it.
    Show(String),
    /// The agent that has asked for the longest time.
    Next,
    Search(String),
    Page(Section),
}

type Told = Rc<dyn Fn(Act)>;

/// A line that is on the screen: what it says, all of it, and the button that the keyboard goes to.
struct Drawn {
    row: Row,
    line: gtk::Box,
    main: gtk::Button,
}

pub struct DeskList {
    pub root: gtk::Box,
    say: gtk::Box,
    note: gtk::Label,
    by: gtk::Box,
    call: gtk::Button,
    look_for: gtk::Button,
    find: gtk::SearchEntry,
    rows: gtk::Box,
    scroller: gtk::ScrolledWindow,
    pages: Vec<(Section, gtk::Button)>,
    told: Told,
    drawn: RefCell<Vec<Drawn>>,
    grouping: Cell<Option<Grouping>>,
    /// The terminal that what she says is about.
    about: RefCell<Option<String>>,
    me: Weak<DeskList>,
}

/// Have all of this drawn again. GTK redraws one row of pixels too few when a text changes, and leaves the
/// tops of the old letters standing; a background that comes and goes, too faint to see, takes in the whole box.
pub fn freshen(widget: &impl IsA<gtk::Widget>) {
    if widget.has_css_class("abel-fresh") { widget.remove_css_class("abel-fresh") } else { widget.add_css_class("abel-fresh") }
}

/// Another text in a label.
pub fn retext(label: &gtk::Label, text: &str) {
    if label.text() != text {
        label.set_text(text);
        freshen(label);
    }
}

/// A button that looks like its text.
pub fn flat(label: &str, tip: &str) -> gtk::Button {
    let button = gtk::Button::with_label(label);
    button.add_css_class("abel-flat");
    button.set_focus_on_click(false); // the typing stays where it is
    if !tip.is_empty() {
        button.set_tooltip_text(Some(tip));
    }
    button
}

/// A button that is only a picture: what it does is said under the pointer, and to a screen reader.
pub fn picture(name: &str, tip: &str) -> gtk::Button {
    let button = flat("", tip);
    button.set_child(Some(&icon(name, 16)));
    button.add_css_class("abel-picture");
    button.set_valign(gtk::Align::Center);
    button.update_property(&[gtk::accessible::Property::Label(tip)]);
    button
}

/// A button with a picture before its words.
pub fn dressed(name: &str, words: &str, tip: &str) -> gtk::Button {
    let button = flat("", tip);
    let face = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    face.append(&icon(name, 16));
    face.append(&gtk::Label::new(Some(words)));
    button.set_child(Some(&face));
    button.update_property(&[gtk::accessible::Property::Label(words)]);
    button
}

fn text(words: &str, class: &str) -> gtk::Label {
    let label = gtk::Label::new(Some(words)); // plain text
    label.set_xalign(0.0);
    label.set_ellipsize(gtk::pango::EllipsizeMode::End);
    label.add_css_class(class);
    label
}

impl DeskList {
    /// `crown`: she herself, with what she is doing in words.
    pub fn new(crown: &gtk::Box, told: impl Fn(Act) + 'static) -> Rc<DeskList> {
        let told: Told = Rc::new(told);
        let root = gtk::Box::new(gtk::Orientation::Vertical, 4);
        root.add_css_class("abel-list");
        root.append(crown);
        let say = gtk::Box::new(gtk::Orientation::Horizontal, 2);
        say.add_css_class("abel-say");
        say.set_visible(false);
        root.append(&say);
        let note = gtk::Label::new(None);
        note.set_xalign(0.0);
        note.set_wrap(true);
        note.set_max_width_chars(26); // the list keeps its width, whatever is said in it
        note.set_wrap_mode(gtk::pango::WrapMode::WordChar);
        note.add_css_class("abel-list-note");
        note.set_visible(false);
        root.append(&note);
        let tools = gtk::Box::new(gtk::Orientation::Horizontal, 2);
        tools.add_css_class("abel-list-tools");
        let by = gtk::Box::new(gtk::Orientation::Horizontal, 7);
        let grouped = flat("", "How this list is grouped, and what it shows");
        grouped.add_css_class("by");
        grouped.set_child(Some(&by));
        let call = flat("", "Go to the agent that has asked for the longest time (Ctrl+Shift+J)");
        call.add_css_class("call");
        call.set_valign(gtk::Align::Center);
        let look_for = picture("search", "Find a project, a branch, an objective or a terminal");
        tools.append(&grouped);
        let room = gtk::Box::new(gtk::Orientation::Horizontal, 0); // a widget of its own: the search stays at the edge when nobody calls
        room.set_hexpand(true);
        tools.append(&room);
        tools.append(&call);
        tools.append(&look_for);
        root.append(&tools);
        let find = gtk::SearchEntry::new();
        find.add_css_class("abel-find");
        find.set_placeholder_text(Some("Find in projects"));
        find.update_property(&[gtk::accessible::Property::Label("Find a project, a branch, an objective or a terminal")]);
        find.set_search_delay(60);
        find.set_visible(false);
        find.set_width_chars(8);
        root.append(&find);
        let rows = gtk::Box::new(gtk::Orientation::Vertical, 0);
        rows.add_css_class("abel-rows");
        rows.set_margin_start(8);
        rows.set_margin_end(8);
        let scroller = gtk::ScrolledWindow::new();
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_vexpand(true);
        scroller.set_child(Some(&rows));
        root.append(&scroller);
        let press = |button: &gtk::Button, act: Act| {
            let told = told.clone();
            button.connect_clicked(move |_| told(act.clone()));
        };
        let new = dressed("folder", "New project", "Choose the folder you work in");
        new.add_css_class("abel-row");
        new.set_margin_start(8);
        new.set_margin_end(8);
        new.set_margin_bottom(4);
        press(&new, Act::ProjectNew);
        root.append(&new);
        let nav = gtk::Box::new(gtk::Orientation::Horizontal, 2);
        nav.add_css_class("abel-nav");
        nav.set_homogeneous(true);
        let mut pages = Vec::new();
        let sections = Section::ALL.into_iter().filter(|section| *section != Section::Chat);
        for (at, section) in sections.enumerate() {
            let face = gtk::Box::new(gtk::Orientation::Vertical, 4);
            face.append(&icon(section.icon(), 19));
            face.append(&gtk::Label::new(Some(section.label())));
            let button = flat("", &format!("Ctrl+{}", at + 2));
            button.set_child(Some(&face));
            button.update_property(&[gtk::accessible::Property::Label(section.label())]);
            press(&button, Act::Page(section));
            nav.append(&button);
            pages.push((section, button));
        }
        root.append(&nav);
        press(&call, Act::Next);
        let list = Rc::new_cyclic(|me: &Weak<DeskList>| DeskList {
            root, say, note, by, call, look_for, find, rows, scroller, pages, told, drawn: RefCell::default(), grouping: Cell::default(), about: RefCell::default(), me: me.clone(),
        });
        list.at(&grouped, Act::LookMenu);
        list.keys();
        list
    }

    /// A button whose menu opens under it.
    fn at(&self, button: &gtk::Button, act: impl Fn(f64, f64) -> Act + 'static) {
        let (told, root) = (self.told.clone(), self.root.downgrade());
        button.connect_clicked(move |button| {
            if let Some(root) = root.upgrade() {
                let (x, y) = menu::place_in(button.upcast_ref(), &root, 0.0, f64::from(button.height()));
                told(act(x, y));
            }
        });
    }

    /// The line to look for something in, and the arrow keys through the rows.
    fn keys(&self) {
        let on = |work: fn(&DeskList)| {
            let weak = self.me.clone();
            move || weak.upgrade().iter().for_each(|list| work(list))
        };
        let press = on(|list| if list.find.is_visible() { list.stop_finding() } else { list.look() });
        self.look_for.connect_clicked(move |_| press());
        let typed = on(|list| (list.told)(Act::Search(list.find.text().to_string())));
        self.find.connect_search_changed(move |_| typed());
        let stop = on(DeskList::stop_finding);
        self.find.connect_stop_search(move |_| stop());
        let first = on(|list| {
            let found = list.drawn.borrow().iter().find(|one| matches!(one.row, Row::Session { .. } | Row::Other { .. })).map(|one| one.main.clone());
            let Some(button) = found else { return };
            list.stop_finding(); // found: the list is whole again, and opens at it
            button.emit_clicked();
        });
        self.find.connect_activate(move |_| first());
        for (widget, searching) in [(self.find.upcast_ref::<gtk::Widget>(), true), (self.rows.upcast_ref(), false)] {
            let keys = gtk::EventControllerKey::new();
            keys.set_propagation_phase(gtk::PropagationPhase::Capture);
            let weak = self.me.clone();
            keys.connect_key_pressed(move |_, key, _, held| {
                let Some(list) = weak.upgrade().filter(|_| !held.intersects(gdk::ModifierType::CONTROL_MASK | gdk::ModifierType::ALT_MASK)) else { return glib::Propagation::Proceed };
                let done = match key {
                    gdk::Key::Down | gdk::Key::KP_Down => list.go(1),
                    gdk::Key::Up | gdk::Key::KP_Up if !searching => list.go(-1),
                    gdk::Key::Right | gdk::Key::KP_Right if !searching => list.deeper(true),
                    gdk::Key::Left | gdk::Key::KP_Left if !searching => list.deeper(false),
                    gdk::Key::slash if !searching => {
                        list.look();
                        true
                    }
                    _ => false,
                };
                if done { glib::Propagation::Stop } else { glib::Propagation::Proceed }
            });
            widget.add_controller(keys);
        }
    }

    /// Something is being typed in the line to look for something.
    pub fn finding(&self) -> bool {
        self.find.delegate().is_some_and(|text| gtk::prelude::WidgetExt::has_focus(&text))
    }

    fn look(&self) {
        self.find.set_visible(true);
        mark_class(&self.look_for, "on", true);
        self.find.grab_focus();
    }

    fn stop_finding(&self) {
        if self.finding() {
            self.look_for.grab_focus(); // the keyboard stays in the list
        }
        self.find.set_visible(false);
        mark_class(&self.look_for, "on", false);
        self.find.set_text("");
        (self.told)(Act::Search(String::new()));
    }

    /// Where the keyboard is among the rows.
    fn focused(&self) -> Option<usize> {
        let focus = self.rows.root().and_then(|root| gtk::prelude::RootExt::focus(&root))?;
        self.drawn.borrow().iter().position(|one| focus == one.main || focus.is_ancestor(&one.line))
    }

    fn go(&self, by: i32) -> bool {
        let at = self.focused().map_or(0, |at| at as i32 + by);
        if at < 0 && self.find.is_visible() {
            return self.find.grab_focus();
        }
        let next = self.drawn.borrow().get(at.max(0) as usize).map(|one| one.main.clone());
        next.iter().for_each(|button| _ = button.grab_focus()); // past the last: it stays
        true
    }

    /// Right opens a group, or goes into it; left folds it, or goes to the one over this line.
    fn deeper(&self, deeper: bool) -> bool {
        let Some(at) = self.focused() else { return false };
        let (group, over) = {
            let drawn = self.drawn.borrow();
            let depth = drawn[at].row.depth();
            (foldable(&drawn[at].row).cloned(), drawn[..at].iter().rposition(|one| one.row.depth() < depth))
        };
        match group {
            Some(group) if group.folded == deeper => (self.told)(Act::Fold(group.key, !deeper)),
            Some(_) if deeper => _ = self.go(1),
            _ if !deeper => {
                let up = over.and_then(|at| self.drawn.borrow().get(at).map(|one| one.main.clone()));
                up.iter().for_each(|button| _ = button.grab_focus());
            }
            _ => {}
        }
        true
    }

    /// The projects and what is in them. `needs`: how many agents ask the owner something, wherever they are folded away.
    pub fn draw(&self, rows: Vec<Row>, grouping: Grouping, needs: usize) {
        if self.grouping.replace(Some(grouping)) != Some(grouping) {
            while let Some(child) = self.by.first_child() {
                self.by.remove(&child);
            }
            self.by.append(&icon(grouping.icon(), 15));
            self.by.append(&gtk::Label::new(Some(grouping.word())));
            self.by.append(&icon("down", 12));
        }
        self.call.set_visible(needs > 0);
        if needs > 0 {
            let words = if needs == 1 { "1 needs you".to_string() } else { format!("{needs} need you") };
            if self.call.child().is_none_or(|face| face.widget_name() != words) {
                let face = gtk::Box::new(gtk::Orientation::Horizontal, 5);
                face.set_widget_name(&words);
                face.append(&icon("waiting", 14));
                face.append(&gtk::Label::new(Some(&words)));
                self.call.set_child(Some(&face));
            }
        }
        if self.drawn.borrow().iter().map(|one| &one.row).eq(rows.iter()) {
            return; // nothing of it changed
        }
        // Somebody going through the list with the keyboard stays on their line.
        let focused = self.focused().map(|at| self.drawn.borrow()[at].row.key());
        let mut old = self.drawn.take();
        let begun = !old.is_empty();
        let known: Vec<String> = old.iter().map(|one| one.row.key()).collect();
        let mut drawn: Vec<Drawn> = Vec::with_capacity(rows.len());
        for row in rows {
            let kept = old.iter().position(|one| one.row == row).map(|at| old.swap_remove(at));
            let one = kept.unwrap_or_else(|| {
                let (line, main) = self.row(&row);
                if begun && !known.contains(&row.key()) {
                    line.add_css_class("come");
                }
                Drawn { row, line, main }
            });
            drawn.push(one);
        }
        // Those that stay are never taken out of the list: a line that is put in again loses the pointer.
        old.iter().for_each(|one| self.rows.remove(&one.line));
        let mut before: Option<gtk::Box> = None;
        for one in &drawn {
            if one.line.parent().is_none() {
                self.rows.insert_child_after(&one.line, before.as_ref());
            } else if one.line.prev_sibling().as_ref() != before.as_ref().map(|line| line.upcast_ref()) {
                self.rows.reorder_child_after(&one.line, before.as_ref());
            }
            before = Some(one.line.clone());
        }
        self.drawn.replace(drawn);
        freshen(&self.rows);
        if let Some(key) = focused {
            let found = self.drawn.borrow().iter().find(|one| one.row.key() == key).map(|one| one.main.clone());
            found.iter().filter(|button| !button.has_focus()).for_each(|button| _ = button.grab_focus());
        }
    }

    /// Scroll this terminal's line into sight, and no further than that takes.
    pub fn bring_in(&self, terminal: &str) {
        let key = format!("shell-{terminal}");
        let weak = self.me.clone();
        glib::idle_add_local_once(move || {
            let Some(list) = weak.upgrade() else { return };
            let line = list.drawn.borrow().iter().find(|one| one.row.key() == key).map(|one| one.line.clone());
            if let Some(at) = line.and_then(|line| line.compute_bounds(&list.rows)) {
                list.scroller.vadjustment().clamp_page(f64::from(at.y()) - 34.0, f64::from(at.y() + at.height()) + 14.0);
            }
        });
    }

    /// No motion in it.
    pub fn set_still(&self, still: bool) {
        mark_class(&self.root, "still", still);
    }

    fn press(&self, button: &gtk::Button, act: Act) {
        let told = self.told.clone();
        button.connect_clicked(move |_| told(act.clone()));
    }

    fn menu(&self, button: &gtk::Button, act: impl Fn(f64, f64) -> Act + 'static) {
        let (told, root) = (self.told.clone(), self.root.downgrade());
        menu::wanted(button, move |button, x, y| {
            if let Some(root) = root.upgrade() {
                let (x, y) = menu::place_in(button, &root, x, y); // the rows are drawn anew under an open menu
                told(act(x, y));
            }
        });
    }

    fn row(&self, row: &Row) -> (gtk::Box, gtk::Button) {
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        line.add_css_class("abel-seat");
        for step in 0..row.depth() {
            let guide = gtk::Box::new(gtk::Orientation::Horizontal, 0);
            guide.add_css_class("abel-guide");
            guide.set_margin_start(if step == 0 { 14 } else { 10 }); // under the middle of the sign that folds its group
            line.append(&guide);
        }
        let inside = gtk::Box::new(gtk::Orientation::Horizontal, 7);
        let button = flat("", "");
        button.set_child(Some(&inside));
        button.add_css_class("abel-row");
        button.set_hexpand(true);
        button.set_widget_name(&row.key());
        mark_class(&button, "under", row.depth() > 0);
        line.append(&button);
        if let Some(group) = row.group() {
            if let Some(group) = foldable(row) {
                let fold = icon(if group.folded { "right" } else { "down" }, 12);
                fold.add_css_class("fold");
                inside.append(&fold);
                button.update_state(&[gtk::accessible::State::Expanded(Some(!group.folded))]);
                self.press(&button, Act::Fold(group.key.clone(), !group.folded));
            }
            mark_class(&button, "holds", group.holds);
            button.set_tooltip_text(Some(&group.tip));
        }
        match row {
            Row::Project { group, id, name, branch, there } => {
                let id = *id;
                line.add_css_class("head");
                inside.append(&first(name, "abel-project", 11));
                // Folded, the counts have the place.
                detail(&inside, if !*there { GONE } else if group.folded { "" } else { branch }, gtk::pango::EllipsizeMode::Middle);
                tally(&inside, &group.tally, true, group.folded);
                self.menu(&button, move |x, y| Act::ProjectMenu(id, x, y));
                let add = picture("plus", &format!("New in {name}: a shell or an agent\nCtrl+click or the middle button: a shell at once"));
                add.update_property(&[gtk::accessible::Property::Label(&format!("New in {name}"))]);
                add.set_sensitive(*there);
                let (told, root) = (self.told.clone(), self.root.downgrade());
                add.connect_clicked(move |add| {
                    let held = add.display().default_seat().and_then(|seat| seat.keyboard()).map(|keys| keys.modifier_state());
                    if held.is_some_and(|held| held.contains(gdk::ModifierType::CONTROL_MASK)) {
                        return told(Act::New(id));
                    }
                    if let Some(root) = root.upgrade() {
                        let (x, y) = menu::place_in(add.upcast_ref(), &root, 0.0, f64::from(add.height()));
                        told(Act::Add(id, x, y));
                    }
                });
                let middle = gtk::GestureClick::new();
                middle.set_button(gdk::BUTTON_MIDDLE);
                let told = self.told.clone();
                middle.connect_released(move |_, _, _, _| told(Act::New(id)));
                add.add_controller(middle);
                line.append(&add);
            }
            Row::Plan { group, project, id, name, summary, open } => {
                let (project, id) = (*project, *id);
                let what = if id == 0 { icon("term", 14) } else { state_icon(summary, 12) };
                if id == 0 {
                    what.add_css_class("what");
                }
                inside.append(&what);
                inside.append(&first(name, "abel-row-group", 9));
                detail(&inside, "", gtk::pango::EllipsizeMode::End);
                tally(&inside, &group.tally, group.folded, group.folded);
                if id == 0 {
                    return (line, button);
                }
                if let Some(tag) = summary.tag() {
                    inside.append(&text(tag, "abel-plan-tag"));
                }
                if summary.of > 0 {
                    if summary.state == "active" {
                        let bar = Bar::new(26);
                        bar.set(summary.done, summary.of);
                        inside.append(&bar.root);
                    }
                    inside.append(&count(&format!("{}/{}", summary.done, summary.of)));
                }
                if *open {
                    self.press(&button, Act::Plan(project, id));
                }
                self.menu(&button, move |x, y| Act::PlanMenu(project, id, x, y));
                let show = late(&line, "plan", &format!("Open {name} in the Plan tab"));
                self.press(&show, Act::Plan(project, id));
            }
            Row::Tree { group, project, id, title, key, detail: more, main, git, there, changed, .. } => {
                let what = icon(if *main || !*git { "folder" } else { "git" }, 15);
                what.add_css_class("what");
                inside.append(&what);
                if !key.is_empty() {
                    inside.append(&count(key));
                }
                mark_class(&button, "gone", !*there);
                let name = first(short(title), "abel-row-group", 9);
                if key.is_empty() && !*main {
                    name.set_ellipsize(gtk::pango::EllipsizeMode::Middle); // a branch: its end tells two of them apart
                }
                inside.append(&name);
                detail(&inside, more, gtk::pango::EllipsizeMode::Middle);
                if let Some(many) = changed {
                    inside.append(&count(&format!("±{many}")));
                }
                tally(&inside, &group.tally, group.folded, group.folded);
                let (of, tree) = (*project, id.clone());
                self.menu(&button, move |x, y| Act::TreeMenu(of, tree.clone(), x, y));
                let add = late(&line, "plus", &format!("New in {title}: a shell or an agent, in this folder"));
                add.set_sensitive(*there);
                let (of, tree) = (*project, id.clone());
                self.at(&add, move |x, y| Act::TreeAdd(of, tree.clone(), x, y));
            }
            Row::Ended { count, .. } => {
                let what = icon("clock", 14);
                what.add_css_class("what");
                inside.append(&what);
                inside.append(&text(&format!("{count} ended"), "abel-row-says"));
            }
            Row::OthersHead { group, count: many } => {
                line.add_css_class("head");
                let name = text("In other windows", "abel-project");
                name.add_css_class("others");
                inside.append(&name);
                detail(&inside, "", gtk::pango::EllipsizeMode::End);
                if group.folded {
                    inside.append(&count(&many.to_string()));
                }
            }
            Row::Session { id, title, agent, says, about, state, check, slim, chosen, tip, .. } => {
                let what = icon(agent_icon(agent), 16);
                what.add_css_class("what");
                inside.append(&what);
                mark_class(&button, "on", *chosen);
                mark_class(&button, "gone", *state == State::Ended);
                let doing = text(says, "abel-row-says");
                doing.add_css_class(tone(*state, *check));
                if *slim {
                    inside.append(&text(title, "abel-row-name"));
                    detail(&inside, about, gtk::pango::EllipsizeMode::End);
                    doing.set_visible(!says.is_empty());
                    inside.append(&doing);
                } else {
                    let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
                    words.set_hexpand(true);
                    words.append(&text(title, "abel-row-name"));
                    let under = gtk::Box::new(gtk::Orientation::Horizontal, 6);
                    doing.set_ellipsize(gtk::pango::EllipsizeMode::None);
                    under.append(&doing);
                    if !about.is_empty() {
                        under.append(&text(about, "abel-row-about"));
                    }
                    words.append(&under);
                    inside.append(&words);
                }
                let shape = mark(*state);
                mark_class(&shape, "check", *check);
                inside.append(&shape);
                button.set_tooltip_text(Some(tip));
                let said = [title.as_str(), says, about].into_iter().filter(|one| !one.is_empty()).collect::<Vec<_>>().join(", ");
                button.update_property(&[gtk::accessible::Property::Label(&said)]);
                let of = id.clone();
                self.menu(&button, move |x, y| Act::TerminalMenu(of.clone(), x, y));
                self.press(&button, Act::Terminal(id.clone()));
            }
            Row::Other { id, name, says, here } => {
                let what = icon("out", 15);
                what.add_css_class("what");
                inside.append(&what);
                inside.append(&text(name, "abel-row-name"));
                detail(&inside, says, gtk::pango::EllipsizeMode::End);
                button.set_tooltip_text(Some(&format!("{name}: {says}\nGo to that window\nRight-click for more")));
                self.press(&button, Act::Other(id.clone()));
                let (of, here) = (id.clone(), *here);
                self.menu(&button, move |x, y| Act::OtherMenu { id: of.clone(), here, x, y });
                if here {
                    let add = late(&line, "plus", "Open a terminal here, in the same folder. That window stays as it is.");
                    self.press(&add, Act::OtherHere(id.clone()));
                }
            }
            Row::Nothing => {
                inside.append(&text("Nothing here is called that", "abel-row-says"));
                button.set_sensitive(false);
            }
        }
        (line, button)
    }

    /// Which page is up (Chat: none, the terminals are).
    pub fn show_page(&self, shown: Section) {
        for (section, button) in &self.pages {
            if *section == shown { button.add_css_class("on") } else { button.remove_css_class("on") }
        }
    }

    /// A sentence over the rows: an error of the core's, or that it is away. Empty: none.
    pub fn note(&self, words: &str, error: bool) {
        self.note.set_text(words);
        self.note.set_visible(!words.is_empty());
        if error { self.note.add_css_class("error") } else { self.note.remove_css_class("error") }
    }

    /// What is shown is as it was: the core does not say how it is now.
    pub fn set_away(&self, away: bool) {
        if away { self.root.add_css_class("away") } else { self.root.remove_css_class("away") }
    }

    /// What she has to say while the window is looked at and the conversation is folded away.
    /// `about`: the terminal it is about, which a button shows.
    pub fn say(&self, heading: &str, words: &str, about: Option<String>) {
        self.hush();
        let inside = gtk::Box::new(gtk::Orientation::Vertical, 2);
        inside.set_hexpand(true);
        if !heading.is_empty() {
            inside.append(&text(heading, "abel-say-head"));
        }
        let label = gtk::Label::new(Some(words));
        label.set_xalign(0.0);
        label.set_wrap(true);
        label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
        label.set_lines(8);
        label.set_max_width_chars(22);
        label.set_ellipsize(gtk::pango::EllipsizeMode::End);
        label.add_css_class("abel-say-text");
        inside.append(&label);
        if let Some(id) = &about {
            let show = flat("Show it", "Go to its terminal (Ctrl+Shift+J)");
            show.set_halign(gtk::Align::Start);
            show.set_margin_top(4);
            show.add_css_class("on");
            let (told, id) = (self.told.clone(), id.clone());
            show.connect_clicked(move |_| told(Act::Show(id.clone())));
            inside.append(&show);
        }
        self.about.replace(about);
        let gone = picture("close", "Close");
        gone.set_valign(gtk::Align::Start);
        let weak = self.say.downgrade();
        gone.connect_clicked(move |_| {
            if let Some(say) = weak.upgrade() {
                say.set_visible(false);
            }
        });
        self.say.append(&inside);
        self.say.append(&gone);
        self.say.set_visible(true);
    }

    /// The terminal that what she says is about.
    pub fn about(&self) -> Option<String> {
        self.about.borrow().clone()
    }

    pub fn hush(&self) {
        self.about.take();
        while let Some(child) = self.say.first_child() {
            self.say.remove(&child);
        }
        self.say.set_visible(false);
    }

    pub fn says(&self) -> bool {
        self.say.is_visible()
    }
}

/// The group of a row that folds: a plan's line that only opens the plan does not.
fn foldable(row: &Row) -> Option<&Group> {
    row.group().filter(|_| !matches!(row, Row::Plan { open: true, .. }))
}

/// A button that is there while the pointer or the keyboard is on its line: the words have its place else.
fn late(line: &gtk::Box, name: &str, tip: &str) -> gtk::Button {
    let button = picture(name, tip);
    button.set_visible(false);
    let (pointer, keyboard) = (gtk::EventControllerMotion::new(), gtk::EventControllerFocus::new());
    let (there, typed, weak) = (pointer.downgrade(), keyboard.downgrade(), button.downgrade());
    let look = Rc::new(move || {
        if let Some(button) = weak.upgrade() {
            button.set_visible(there.upgrade().is_some_and(|there| there.contains_pointer()) || typed.upgrade().is_some_and(|typed| typed.contains_focus()));
        }
    });
    let again = look.clone();
    pointer.connect_contains_pointer_notify(move |_| again());
    keyboard.connect_contains_focus_notify(move |_| look());
    line.add_controller(pointer);
    line.add_controller(keyboard);
    line.append(&button);
    button
}

fn count(words: &str) -> gtk::Label {
    let label = gtk::Label::new(Some(words));
    label.add_css_class("abel-row-count");
    label
}

const GONE: &str = "folder gone";

/// A branch without what ABEL puts before the name of each of its own: the place is small, and the tooltip has it whole.
fn short(words: &str) -> &str {
    words.strip_prefix("abel/").unwrap_or(words)
}

/// A name that keeps so many letters, whatever stands beside it.
fn first(words: &str, class: &str, letters: usize) -> gtk::Label {
    let label = text(words, class);
    label.set_width_chars((words.chars().count().min(letters) * 3 / 4) as i32); // GTK counts in wide letters
    label
}

/// The quieter words after a name. They are cut before the name is, and what follows them stands at the right.
fn detail(inside: &gtk::Box, words: &str, cut: gtk::pango::EllipsizeMode) {
    let label = text(short(words), "abel-row-about");
    label.set_ellipsize(if words == GONE { gtk::pango::EllipsizeMode::None } else { cut });
    label.set_hexpand(true);
    inside.append(&label);
}

/// What is in a group: how many agents are open (`agents`), who needs the owner, what stopped; and, folded, whose work waits for a check.
fn tally(inside: &gtk::Box, all: &Tally, agents: bool, folded: bool) {
    let chip = |name: &str, tone: &str, many: usize| {
        let chip = gtk::Box::new(gtk::Orientation::Horizontal, 3);
        chip.add_css_class("abel-tally");
        chip.add_css_class(tone);
        chip.append(&icon(name, 14));
        chip.append(&gtk::Label::new(Some(&many.to_string())));
        inside.append(&chip);
    };
    for (name, tone, many) in [("waiting", "needs", all.needs), ("failed", "stop", all.failed), ("done", "work", all.checks)] {
        if many > 0 && (folded || agents && tone != "work") {
            chip(name, tone, many);
        }
    }
    if agents && all.agents > 0 {
        let open = running(all.agents as i64, false);
        open.set_has_tooltip(false); // the line's own says all of it
        inside.append(&open);
    }
}

/// An agent's own picture, or a shell's.
pub fn agent_icon(agent: &str) -> &'static str {
    match agent {
        "" => "term",
        "claude" => "a-claude",
        "codex" => "a-codex",
        "agy" => "a-agy",
        _ => "brain",
    }
}

/// The class that colours what a terminal says, as the Plan tab's marks have it.
fn tone(state: State, check: bool) -> &'static str {
    match state {
        State::Waiting => "needs",
        State::Failed => "stop",
        State::Done if check => "work",
        _ => "plain",
    }
}

/// A terminal's state as a small shape.
pub fn mark(state: State) -> gtk::DrawingArea {
    let mark = icon(state.mark(), 18);
    mark.add_css_class("abel-state-mark");
    mark.add_css_class(state.mark());
    mark
}
