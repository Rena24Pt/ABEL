//! The list at the left of the app window: she with what she has to say, the owner's projects with
//! their terminals, terminals in other windows, and the pages. It draws what `desk::rows` says and tells
//! what was clicked; it decides nothing.

use std::cell::RefCell;
use std::rc::Rc;

use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk::{Row, State, OTHERS};
use crate::pages::Section;

pub const CSS: &str = "
.abel-list { background-color: #0b0e13; box-shadow: inset -1px 0 0 rgba(255,255,255,0.07); padding: 10px 8px 8px 8px; }
button.abel-flat { background: none; border: none; box-shadow: none; border-radius: 8px; color: #b4bac6; padding: 4px 9px; min-height: 22px; min-width: 14px; font-size: 13px; }
button.abel-flat:hover { background-color: rgba(255,255,255,0.07); color: #eceff4; }
button.abel-flat:focus-visible { outline: 2px solid alpha(@abel_accent, 0.8); outline-offset: -2px; }
button.abel-flat.on { background-color: #1a1f28; color: #eceff4; }
button.abel-flat.yes { background-color: @abel_accent; color: #04140a; font-weight: 600; }
button.abel-flat.danger { background-color: #3a1f20; color: #ffb3ad; }
button.abel-flat:disabled { opacity: 0.45; }
.abel-list button.abel-row { padding: 4px 8px 5px 10px; }
.abel-outer label.abel-row-name { color: inherit; font-size: 13.5px; }
.abel-outer label.abel-row-says { color: #8c94a3; font-size: 12px; }
.abel-outer label.abel-mark { color: #8c94a3; font-size: 11px; }
.abel-outer label.abel-mark.running { color: @abel_accent; }
.abel-outer label.abel-project { color: #eceff4; font-weight: 600; font-size: 13.5px; }
.abel-list.away .abel-rows { opacity: 0.55; }
.abel-outer label.abel-list-note { color: #b4bac6; font-size: 12.5px; padding: 2px 8px; }
.abel-outer label.abel-list-note.error { color: #ff9d95; }
.abel-say { background-color: #141922; border-radius: 11px; box-shadow: inset 2px 0 0 @abel_accent; padding: 8px 6px 8px 12px; }
.abel-outer label.abel-say-head { color: #b4bac6; font-size: 12px; }
.abel-outer label.abel-say-text { font-size: 13px; }
.abel-list .abel-pages { border-top: 1px solid rgba(255,255,255,0.07); padding-top: 6px; }
.abel-fresh { background-color: rgba(0,0,0,0.012); }
popover.abel-menu contents { background-color: #151a22; border-radius: 11px; box-shadow: 0 0 0 1px rgba(255,255,255,0.10), 0 12px 32px rgba(0,0,0,0.6); padding: 5px; }
popover.abel-menu button.abel-flat label { color: inherit; }
";

#[derive(Debug, Clone, PartialEq)]
pub enum Act {
    Terminal(String),
    Fold(i64),
    /// A shell at once.
    New(i64),
    /// A shell with a name or a command.
    NewAsked(i64),
    Forget(i64),
    ProjectNew,
    Other(String),
    Page(Section),
    Overlay,
}

type Told = Rc<dyn Fn(Act)>;

pub struct DeskList {
    pub root: gtk::Box,
    say: gtk::Box,
    note: gtk::Label,
    rows: gtk::Box,
    pages: Vec<(Section, gtk::Button)>,
    told: Told,
    drawn: RefCell<(Vec<Row>, Vec<String>)>,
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

/// A button that opens a small menu: (what it says, whether it can be chosen, what it does).
pub fn menu(label: &str, tip: &str, items: Vec<(String, bool, Box<dyn Fn()>)>) -> gtk::MenuButton {
    let list = gtk::Box::new(gtk::Orientation::Vertical, 1);
    let popover = gtk::Popover::new();
    popover.set_has_arrow(false);
    popover.add_css_class("abel-menu");
    for (text, able, act) in items {
        let item = flat(&text, "");
        item.set_sensitive(able);
        if let Some(label) = item.child().and_downcast::<gtk::Label>() {
            label.set_xalign(0.0);
        }
        let weak = popover.downgrade();
        item.connect_clicked(move |_| {
            if let Some(popover) = weak.upgrade() {
                popover.popdown();
            }
            act();
        });
        list.append(&item);
    }
    popover.set_child(Some(&list));
    let button = gtk::MenuButton::new();
    button.set_child(Some(&gtk::Label::new(Some(label)))); // a child of our own: no arrow beside it
    button.set_tooltip_text(Some(tip));
    button.set_popover(Some(&popover));
    button.set_focus_on_click(false);
    if let Some(inner) = button.first_child() {
        inner.add_css_class("abel-flat");
    }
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
        let root = gtk::Box::new(gtk::Orientation::Vertical, 8);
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
        let rows = gtk::Box::new(gtk::Orientation::Vertical, 1);
        rows.add_css_class("abel-rows");
        let scroller = gtk::ScrolledWindow::new();
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_vexpand(true);
        scroller.set_child(Some(&rows));
        root.append(&scroller);
        let press = |button: &gtk::Button, act: Act| {
            let told = told.clone();
            button.connect_clicked(move |_| told(act.clone()));
        };
        let new = flat("+  New project", "Choose the folder you work in");
        if let Some(label) = new.child().and_downcast::<gtk::Label>() {
            label.set_xalign(0.0);
        }
        press(&new, Act::ProjectNew);
        root.append(&new);
        let grid = gtk::Grid::new();
        grid.add_css_class("abel-pages");
        grid.set_column_homogeneous(true);
        let mut pages = Vec::new();
        let sections = Section::ALL.into_iter().filter(|section| *section != Section::Chat);
        for (at, section) in sections.enumerate() {
            let button = flat(section.label(), &format!("Ctrl+{}", at + 2));
            press(&button, Act::Page(section));
            grid.attach(&button, at as i32 % 3, at as i32 / 3, 1, 1);
            pages.push((section, button));
        }
        let away = flat("Overlay", "Close this window, and she is on the desktop");
        press(&away, Act::Overlay);
        grid.attach(&away, 2, 1, 1, 1);
        root.append(&grid);
        Rc::new(DeskList { root, say, note, rows, pages, told, drawn: RefCell::default() })
    }

    /// The projects and what is in them. `chosen`: the terminals that are shown beside.
    pub fn draw(&self, rows: Vec<Row>, chosen: Vec<String>) {
        if *self.drawn.borrow() == (rows.clone(), chosen.clone()) {
            return; // nothing of it changed: a menu that is open stays open
        }
        // Somebody going through the list with the keyboard stays on their line.
        let root = self.rows.root();
        let focused = root.and_then(|root| gtk::prelude::RootExt::focus(&root)).filter(|one| one.is_ancestor(&self.rows)).map(|one| one.widget_name());
        while let Some(child) = self.rows.first_child() {
            self.rows.remove(&child);
        }
        for row in &rows {
            self.rows.append(&self.row(row, &chosen));
        }
        self.drawn.replace((rows, chosen));
        freshen(&self.rows);
        if let Some(name) = focused {
            let found = each(self.rows.upcast_ref()).into_iter().find(|one| one.widget_name() == name);
            if let Some(widget) = found {
                widget.grab_focus();
            }
        }
    }

    fn press(&self, button: &gtk::Button, name: String, act: Act) {
        button.set_widget_name(&name);
        let told = self.told.clone();
        button.connect_clicked(move |_| told(act.clone()));
    }

    fn row(&self, row: &Row, chosen: &[String]) -> gtk::Widget {
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        match row {
            Row::Project { id, name, folder, folded, there, says, done } => {
                let (id, head) = (*id, self.head(name, *folded, says));
                head.set_tooltip_text(Some(folder));
                self.press(&head, format!("project-{id}"), Act::Fold(id));
                line.append(&head);
                let add = flat("+", &format!("A new shell in {name}"));
                add.set_sensitive(*there);
                self.press(&add, format!("add-{id}"), Act::New(id));
                line.append(&add);
                let act = |act: Act| {
                    let told = self.told.clone();
                    Box::new(move || told(act.clone())) as Box<dyn Fn()>
                };
                let forget = if *done { "Forget this project" } else { "Forget this project (close its terminals first)" };
                let more = menu("⋯", "More", vec![("New shell with a name or a command".into(), *there, act(Act::NewAsked(id))), (forget.into(), *done, act(Act::Forget(id)))]);
                line.append(&more);
            }
            Row::OtherHead { folded, count } => {
                let head = self.head("In other windows", *folded, &if *folded { count.to_string() } else { String::new() });
                self.press(&head, "others".into(), Act::Fold(OTHERS));
                line.append(&head);
            }
            Row::Shell { id, title, says, state } => {
                let button = entry_row(title, says, *state);
                if chosen.contains(id) {
                    button.add_css_class("on");
                }
                self.press(&button, format!("shell-{id}"), Act::Terminal(id.clone()));
                line.append(&button);
            }
            Row::Other { id, name, says } => {
                let button = entry_row(name, says, State::Prompt);
                button.set_tooltip_text(Some("Go to that window"));
                self.press(&button, format!("other-{id}"), Act::Other(id.clone()));
                line.append(&button);
            }
        }
        line.upcast()
    }

    fn head(&self, name: &str, folded: bool, says: &str) -> gtk::Button {
        let inside = gtk::Box::new(gtk::Orientation::Horizontal, 7);
        inside.append(&text(if folded { "▸" } else { "▾" }, "abel-mark"));
        let name = text(name, "abel-project");
        name.set_hexpand(true);
        inside.append(&name);
        if !says.is_empty() {
            inside.append(&text(says, "abel-row-says"));
        }
        let button = flat("", "");
        button.set_child(Some(&inside));
        button.set_hexpand(true);
        button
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
    pub fn say(&self, heading: &str, words: &str) {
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
        let gone = flat("✕", "Close");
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

    pub fn hush(&self) {
        while let Some(child) = self.say.first_child() {
            self.say.remove(&child);
        }
        self.say.set_visible(false);
    }

    pub fn says(&self) -> bool {
        self.say.is_visible()
    }
}

/// A terminal's line: its name, and under it what it does, with a mark whose shape says it too.
fn entry_row(name: &str, says: &str, state: State) -> gtk::Button {
    let inside = gtk::Box::new(gtk::Orientation::Horizontal, 9);
    let (mark, class) = match state {
        State::Running => ("●", "running"),
        State::Prompt => ("○", "prompt"),
        State::Ended => ("✕", "ended"),
    };
    let mark = text(mark, "abel-mark");
    mark.add_css_class(class);
    inside.append(&mark);
    let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
    words.set_hexpand(true);
    words.append(&text(name, "abel-row-name"));
    words.append(&text(says, "abel-row-says"));
    inside.append(&words);
    let button = flat("", name);
    button.set_child(Some(&inside));
    button.add_css_class("abel-row");
    button.set_hexpand(true);
    button
}

fn each(widget: &gtk::Widget) -> Vec<gtk::Widget> {
    let children = std::iter::successors(widget.first_child(), |one| one.next_sibling());
    children.flat_map(|child| std::iter::once(child.clone()).chain(each(&child))).collect()
}
