//! The list at the left of the app window: she with what she has to say, the owner's projects with
//! their terminals, terminals in other windows, and the pages. It draws what `desk::rows` says and tells
//! what was clicked; it decides nothing.

use std::cell::RefCell;
use std::rc::Rc;

use gtk::gdk;
use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk::{Row, State, OTHERS};
use crate::icons::icon;
use crate::menu;
use crate::pages::Section;

pub const CSS: &str = "
.abel-list { background-color: #0b0e13; box-shadow: inset -1px 0 0 rgba(255,255,255,0.07); padding: 0; }
button.abel-flat { background: none; border: none; box-shadow: none; border-radius: 8px; color: #b4bac6; padding: 4px 9px; min-height: 22px; min-width: 14px; font-size: 13px; }
button.abel-flat:hover { background-color: rgba(255,255,255,0.07); color: #eceff4; }
button.abel-flat:focus-visible { outline: 2px solid alpha(@abel_accent, 0.8); outline-offset: -2px; }
button.abel-flat.on { background-color: #1a1f28; color: #eceff4; }
button.abel-flat.yes { background-color: @abel_accent; color: #04140a; font-weight: 600; }
button.abel-flat.danger { background-color: #3a1f20; color: #ffb3ad; }
button.abel-flat:disabled { opacity: 0.45; }
.abel-list button.abel-row { padding: 5px 10px; border-radius: 9px; }
.abel-outer label.abel-row-name { color: inherit; font-size: 13.5px; }
.abel-outer label.abel-row-says { color: #8c94a3; font-size: 12px; }
.abel-list button.abel-row > box > .abel-icon { color: #8c94a3; }
.abel-list button.abel-row.on > box > .abel-icon:first-child { color: @abel_accent; }
.abel-outer .abel-state-mark { color: #8c94a3; }
.abel-outer .abel-state-mark.running { color: @abel_accent; }
.abel-list button.abel-row > box > .abel-state-mark.running { color: @abel_accent; }
.abel-outer .abel-state-mark.done { color: #eceff4; }
.abel-outer .abel-state-mark.failed { color: #ff9d95; }
.abel-outer .abel-state-mark.waiting, .abel-list button.abel-row > box > .abel-state-mark.waiting, .abel-list button.abel-head .abel-state-mark.waiting { color: #f0bd6a; }
.abel-outer label.abel-row-on { color: #7d8594; font-size: 11px; }
.abel-outer label.abel-row-says.waiting { color: #f0bd6a; }
.abel-list button.abel-head { padding: 5px 8px; }
.abel-list button.abel-head .abel-icon { color: #8c94a3; }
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
    Fold(i64),
    /// A shell at once.
    New(i64),
    /// A menu of what can be started in this project.
    Add(i64, f64, f64),
    /// A menu for this terminal, or this project, at a place in the list.
    TerminalMenu(String, f64, f64),
    ProjectMenu(i64, f64, f64),
    ProjectNew,
    Other(String),
    /// A terminal here, in the folder of that window.
    OtherHere(String),
    OtherMenu { id: String, here: bool, x: f64, y: f64 },
    /// What she said is about this terminal: show it.
    Show(String),
    Page(Section),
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
    /// The terminal that what she says is about.
    about: RefCell<Option<String>>,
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
        let rows = gtk::Box::new(gtk::Orientation::Vertical, 1);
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
        Rc::new(DeskList { root, say, note, rows, pages, told, drawn: RefCell::default(), about: RefCell::default() })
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

    fn menu(&self, button: &gtk::Button, act: impl Fn(f64, f64) -> Act + 'static) {
        let (told, root) = (self.told.clone(), self.root.downgrade());
        menu::wanted(button, move |button, x, y| {
            if let Some(root) = root.upgrade() {
                let (x, y) = menu::place_in(button, &root, x, y); // the rows are drawn anew under an open menu
                told(act(x, y));
            }
        });
    }

    fn row(&self, row: &Row, chosen: &[String]) -> gtk::Widget {
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        match row {
            Row::Project { id, name, folder, folded, there, says, needs, .. } => {
                let (id, head) = (*id, self.head(name, *folded, says, *needs));
                head.set_tooltip_text(Some(&format!("{folder}\nRight-click for more")));
                self.press(&head, format!("project-{id}"), Act::Fold(id));
                line.append(&head);
                self.menu(&head, move |x, y| Act::ProjectMenu(id, x, y));
                let add = picture("plus", &format!("New in {name}: a shell or an agent\nCtrl+click or the middle button: a shell at once"));
                add.update_property(&[gtk::accessible::Property::Label(&format!("New in {name}"))]);
                add.set_sensitive(*there);
                add.set_widget_name(&format!("add-{id}"));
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
            Row::OtherHead { folded, count } => {
                let head = self.head("In other windows", *folded, &if *folded { count.to_string() } else { String::new() }, 0);
                self.press(&head, "others".into(), Act::Fold(OTHERS));
                line.append(&head);
            }
            Row::Shell { id, title, says, state, agent, branch, on } => {
                let button = entry_row(if *agent { "brain" } else { "term" }, title, says, on, Some(*state));
                let place = if branch.is_empty() { "In the project's folder, on branch" } else { "On its own branch" };
                if !on.is_empty() {
                    button.set_tooltip_text(Some(&format!("{title}: {says}\n{place} {on}\nRight-click for more")));
                }
                let of = id.clone();
                self.menu(&button, move |x, y| Act::TerminalMenu(of.clone(), x, y));
                if chosen.contains(id) {
                    button.add_css_class("on");
                }
                self.press(&button, format!("shell-{id}"), Act::Terminal(id.clone()));
                line.append(&button);
            }
            Row::Other { id, name, says, here } => {
                let button = entry_row("out", name, says, "", None);
                button.set_tooltip_text(Some("Go to that window\nRight-click for more"));
                button.set_hexpand(true);
                self.press(&button, format!("other-{id}"), Act::Other(id.clone()));
                let (of, here) = (id.clone(), *here);
                self.menu(&button, move |x, y| Act::OtherMenu { id: of.clone(), here, x, y });
                line.append(&button);
                if here {
                    let add = picture("plus", "Open a terminal here, in the same folder. That window stays as it is.");
                    self.press(&add, format!("here-{id}"), Act::OtherHere(id.clone()));
                    line.append(&add);
                }
            }
        }
        line.upcast()
    }

    fn head(&self, name: &str, folded: bool, says: &str, needs: usize) -> gtk::Button {
        let inside = gtk::Box::new(gtk::Orientation::Horizontal, 7);
        inside.append(&icon(if folded { "right" } else { "down" }, 14));
        let name = text(name, "abel-project");
        name.set_hexpand(true);
        inside.append(&name);
        if needs > 0 {
            let count = text(&format!("{needs}"), "abel-row-says");
            count.add_css_class("waiting");
            inside.append(&mark(State::Waiting));
            inside.append(&count);
        }
        if !says.is_empty() {
            inside.append(&text(says, "abel-row-says"));
        }
        let button = flat("", "");
        button.set_child(Some(&inside));
        button.add_css_class("abel-head");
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

/// A terminal's line: its name, under it what it does, and at the right a mark whose shape says it too.
fn entry_row(picture: &str, name: &str, says: &str, on: &str, state: Option<State>) -> gtk::Button {
    let inside = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    inside.append(&icon(picture, 16));
    let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
    words.set_hexpand(true);
    words.append(&text(name, "abel-row-name"));
    let doing = text(says, "abel-row-says");
    if state == Some(State::Waiting) {
        doing.add_css_class("waiting");
    }
    words.append(&doing);
    if !on.is_empty() {
        let branch = text(&format!("on {on}"), "abel-row-on");
        branch.set_ellipsize(gtk::pango::EllipsizeMode::Middle); // its end tells two agents' branches apart
        words.append(&branch);
    }
    inside.append(&words);
    let button = flat("", "");
    if let Some(state) = state {
        inside.append(&mark(state));
        button.set_tooltip_text(Some(&format!("{name}: {says}\nRight-click for more")));
    }
    button.set_child(Some(&inside));
    button.add_css_class("abel-row");
    button.set_hexpand(true);
    button
}

/// A terminal's state as a small shape.
pub fn mark(state: State) -> gtk::DrawingArea {
    let mark = icon(state.mark(), 18);
    mark.add_css_class("abel-state-mark");
    mark.add_css_class(state.mark());
    mark
}

fn each(widget: &gtk::Widget) -> Vec<gtk::Widget> {
    let children = std::iter::successors(widget.first_child(), |one| one.next_sibling());
    children.flat_map(|child| std::iter::once(child.clone()).chain(each(&child))).collect()
}
