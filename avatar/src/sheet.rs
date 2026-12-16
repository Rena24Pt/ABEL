//! A card over the app window, for what a click there still needs: a name, a yes before something is
//! closed, a look at what is about to be pasted. While it is open nothing behind it can be reached.

use std::cell::{Cell, RefCell};
use std::rc::Rc;

use gtk::prelude::*;
use gtk::{gdk, glib};
use gtk4 as gtk;

/// As much of a text is shown; the rest is counted.
const SHOWN: usize = 20_000;

pub const CSS: &str = "
.abel-sheet { background-color: rgba(2,3,4,0.66); }
.abel-sheet-card { background-color: #10141b; border-radius: 14px; box-shadow: 0 0 0 1px rgba(255,255,255,0.10), 0 24px 60px rgba(0,0,0,0.7); padding: 18px 20px 16px 20px; margin: 16px; }
.abel-outer label.abel-sheet-title { font-size: 15.5px; font-weight: 600; }
.abel-outer label.abel-sheet-name { color: #b4bac6; font-size: 12.5px; }
.abel-sheet-text { background-color: #05070a; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.07); }
.abel-outer label.abel-sheet-mono { font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 12.5px; color: #d5dae3; padding: 10px 12px; }
.abel-sheet-card entry { background-color: #171b23; color: #eceff4; border: none; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); min-height: 32px; padding: 0 10px; outline: none; }
.abel-sheet-card entry:focus-within { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.6); }
";

#[derive(Default)]
pub struct Ask {
    pub title: String,
    /// Said under it.
    pub says: String,
    /// Shown as it is, in the code face.
    pub text: String,
    /// Lines to type in: (name, what stands there, what it says while empty).
    pub fields: Vec<(String, String, String)>,
    pub yes: String,
    pub no: String,
    /// The yes ends or changes something: the focus starts on the no.
    pub careful: bool,
}

type Answer = Box<dyn FnOnce(Vec<String>)>;

pub fn card() -> gtk::Box {
    let card = gtk::Box::new(gtk::Orientation::Vertical, 10);
    card.add_css_class("abel-sheet-card");
    card.set_halign(gtk::Align::Center);
    card.set_valign(gtk::Align::Center);
    card.set_vexpand(true);
    card
}

pub fn label(text: &str, class: &str) -> gtk::Label {
    let label = gtk::Label::new(Some(text)); // plain text, whatever is in it
    label.set_xalign(0.0);
    label.set_wrap(true);
    label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    label.set_max_width_chars(56);
    label.add_css_class(class);
    label
}

pub struct Sheet {
    pub root: gtk::Box,
    /// What lies behind it.
    behind: gtk::Widget,
    before: RefCell<Option<glib::WeakRef<gtk::Widget>>>,
    answer: RefCell<Option<Answer>>,
    entries: RefCell<Vec<gtk::Entry>>,
    open: Cell<bool>,
}

impl Sheet {
    pub fn new(behind: &impl IsA<gtk::Widget>) -> Rc<Sheet> {
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.add_css_class("abel-sheet");
        root.set_visible(false);
        let sheet = Rc::new(Sheet { root, behind: behind.clone().upcast(), before: RefCell::default(), answer: RefCell::default(), entries: RefCell::default(), open: Cell::new(false) });
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = Rc::downgrade(&sheet);
        keys.connect_key_pressed(move |_, key, _, _| match weak.upgrade() {
            Some(sheet) if key == gdk::Key::Escape => {
                sheet.close();
                glib::Propagation::Stop
            }
            _ => glib::Propagation::Proceed,
        });
        sheet.root.add_controller(keys);
        sheet
    }

    pub fn is_open(&self) -> bool {
        self.open.get()
    }

    /// Show this card; `answer` gets what stands in the fields if the yes is pressed, and is never called otherwise.
    pub fn ask(self: &Rc<Self>, ask: Ask, answer: impl FnOnce(Vec<String>) + 'static) {
        let card = card();
        card.append(&label(&ask.title, "abel-sheet-title"));
        if !ask.says.is_empty() {
            card.append(&label(&ask.says, "abel-sheet-name"));
        }
        if !ask.text.is_empty() {
            let more = ask.text.chars().count().saturating_sub(SHOWN);
            let text: String = ask.text.chars().take(SHOWN).collect();
            let scroller = gtk::ScrolledWindow::new();
            scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
            scroller.set_propagate_natural_height(true);
            scroller.set_max_content_height(280);
            scroller.add_css_class("abel-sheet-text");
            scroller.set_child(Some(&label(&text, "abel-sheet-mono")));
            card.append(&scroller);
            if more > 0 {
                card.append(&label(&format!("and {more} more characters"), "abel-sheet-name"));
            }
        }
        let mut entries = Vec::new();
        for (name, value, hint) in &ask.fields {
            let entry = gtk::Entry::new();
            entry.set_text(value);
            entry.set_placeholder_text(Some(hint));
            entry.set_width_chars(34);
            let weak = Rc::downgrade(self);
            entry.connect_activate(move |_| {
                if let Some(sheet) = weak.upgrade() {
                    sheet.agree();
                }
            });
            card.append(&label(name, "abel-sheet-name"));
            card.append(&entry);
            entries.push(entry);
        }
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        buttons.set_halign(gtk::Align::End);
        let (no, yes) = (gtk::Button::with_label(&ask.no), gtk::Button::with_label(&ask.yes));
        no.add_css_class("abel-flat");
        yes.add_css_class("abel-flat");
        yes.add_css_class(if ask.careful { "danger" } else { "yes" });
        let weak = Rc::downgrade(self);
        no.connect_clicked(move |_| {
            if let Some(sheet) = weak.upgrade() {
                sheet.close();
            }
        });
        let weak = Rc::downgrade(self);
        yes.connect_clicked(move |_| {
            if let Some(sheet) = weak.upgrade() {
                sheet.agree();
            }
        });
        buttons.append(&no);
        buttons.append(&yes);
        card.append(&buttons);
        self.put(&card);
        self.answer.replace(Some(Box::new(answer)));
        match entries.first() {
            Some(entry) => entry.grab_focus(),
            None if ask.careful => no.grab_focus(),
            None => yes.grab_focus(),
        };
        self.entries.replace(entries);
    }

    /// Show a card that somebody else made, and drew its own buttons on.
    pub fn put(&self, card: &gtk::Box) {
        if !self.open.get() {
            let focused = self.behind.root().and_then(|root| gtk::prelude::RootExt::focus(&root));
            self.before.replace(focused.map(|widget| widget.downgrade()));
        }
        while let Some(child) = self.root.first_child() {
            self.root.remove(&child);
        }
        self.root.append(card);
        self.answer.take();
        self.entries.take();
        self.open.set(true);
        self.behind.set_can_focus(false); // Tab stays on the card
        self.root.set_visible(true);
    }

    fn agree(&self) {
        let typed = self.entries.borrow().iter().map(|entry| entry.text().trim().to_string()).collect();
        let answer = self.answer.take();
        self.close();
        if let Some(answer) = answer {
            answer(typed);
        }
    }

    pub fn close(&self) {
        if !self.open.replace(false) {
            return;
        }
        self.answer.take();
        self.root.set_visible(false);
        self.behind.set_can_focus(true);
        let before = self.before.take().and_then(|widget| widget.upgrade());
        if let Some(widget) = before {
            widget.grab_focus();
        }
    }
}
