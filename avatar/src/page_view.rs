//! One page of the panel, drawn from what the core described (see pages.rs and protocol.rs).
//!
//! Everything here is a widget and nothing else: a button or a changed field only reports what
//! the user did (`Act`); chat.rs sends it. All text is shown plain: `Label::new` never reads markup.

use std::rc::Rc;
use std::time::Duration;

use gtk::glib;
use gtk::prelude::*;
use gtk4 as gtk;
use serde_json::Value;

use crate::pages;
use crate::protocol::{Block, Field, PageAction, Row};

/// What the user did on a page.
#[derive(Debug, Clone, PartialEq)]
pub enum Act {
    /// Send this command line, as if typed.
    Run(String),
    /// Put this start of a command in the entry line, for the user to finish.
    Fill(String),
    /// Change one setting.
    Set { field: String, value: Value },
    /// A folded block was opened or closed (remembered, so that a redraw keeps it as it was).
    Fold { title: String, open: bool },
}

pub type Tell = Rc<dyn Fn(Act)>;

pub const CSS: &str = "
.abel-tabs { padding: 0 0 6px 0; }
.abel-tabs button { background: none; border: none; box-shadow: none; border-radius: 8px; color: #8d92a3; font-size: 12px; padding: 3px 11px; min-height: 0; }
.abel-tabs button:hover { color: #e8e9ee; }
.abel-tabs button.shown { color: #e8e9ee; background-color: #1b1e26; }
.abel-page { padding: 6px 4px 10px 2px; animation: abel-in 160ms ease-out; }
.abel-outer label.abel-page-title { color: @abel_accent; font-size: 10px; font-weight: bold; letter-spacing: 1px; margin-top: 12px; }
.abel-outer label.abel-page-text { color: #b9bcc8; font-size: 12px; }
.abel-outer label.abel-page-text.warn, .abel-page-row.warn label.abel-row-text { color: #ffb347; }
.abel-outer label.abel-page-text.dim, .abel-page-row.dim label.abel-row-text { color: #8d92a3; }
.abel-page-row { padding: 4px 8px; border-bottom: 1px solid #1b1e26; }
.abel-outer label.abel-row-text { color: #e8e9ee; font-size: 12px; }
.abel-outer label.abel-row-note { color: #8d92a3; font-size: 11px; }
.abel-page button.act, .abel-page button.pick { background-color: #15171d; color: #d6d8e0; border: 1px solid #262a35; border-radius: 8px; padding: 2px 10px; min-height: 0; font-size: 11px; box-shadow: none; }
.abel-page button.act:hover, .abel-page button.pick:hover { background-color: #1f222b; }
.abel-page button.sure { border-color: #ffb347; color: #ffb347; }
.abel-page button.pick.on { border-color: @abel_accent; color: @abel_accent; }
.abel-page entry, .abel-page textview, .abel-panel entry.abel-filter { background-color: #15171d; color: #e8e9ee; border: 1px solid #262a35; border-radius: 8px; padding: 2px 8px; min-height: 0; font-size: 12px; }
.abel-page textview text { background: none; color: #e8e9ee; }
.abel-page entry.bad { border-color: #ffb347; }
.abel-page dropdown > button { background-color: #15171d; color: #d6d8e0; border: 1px solid #262a35; border-radius: 8px; padding: 1px 8px; min-height: 0; font-size: 11px; box-shadow: none; }
.abel-fold { border-bottom: 1px solid #1b1e26; padding: 5px 2px; }
.abel-fold > title { color: #8d92a3; }
.abel-outer label.abel-fold-title { color: @abel_accent; font-size: 11px; font-weight: bold; letter-spacing: 1px; }
.abel-outer label.abel-page-said { color: @abel_accent; font-size: 12px; padding: 3px 8px; }
";

fn label(text: &str, class: &str, chars: i32) -> gtk::Label {
    let label = gtk::Label::new(Some(text)); // plain: nothing in it is interpreted
    label.add_css_class(class);
    label.set_xalign(0.0);
    label.set_wrap(true);
    label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    label.set_max_width_chars(chars);
    label
}

fn button(action: &PageAction, tell: &Tell) -> gtk::Button {
    let button = gtk::Button::with_label(&action.label);
    button.add_css_class("act");
    button.set_focus_on_click(false);
    button.set_valign(gtk::Align::Center);
    let (action, tell) = (action.clone(), tell.clone());
    button.connect_clicked(move |button| {
        if action.run.ends_with(' ') {
            return tell(Act::Fill(action.run.clone())); // it needs something typed after it
        }
        let Some(line) = pages::line_for(&action, "") else { return };
        if action.sure && !button.has_css_class("sure") {
            // Asked once more, in place; left alone for three seconds it is as it was.
            button.add_css_class("sure");
            button.set_label("Sure?");
            let (weak, was) = (button.downgrade(), action.label.clone());
            glib::timeout_add_local_once(Duration::from_secs(3), move || {
                if let Some(button) = weak.upgrade() {
                    button.remove_css_class("sure");
                    button.set_label(&was);
                }
            });
            return;
        }
        tell(Act::Run(line));
    });
    button
}

fn row(row: &Row, chars: i32, tell: &Tell) -> gtk::Box {
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    line.add_css_class("abel-page-row");
    if !row.tone.is_empty() {
        line.add_css_class(if row.tone == "warn" { "warn" } else { "dim" });
    }
    let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
    words.set_hexpand(true);
    words.append(&label(&row.text, "abel-row-text", chars));
    if !row.note.is_empty() {
        words.append(&label(&row.note, "abel-row-note", chars));
    }
    line.append(&words);
    for action in &row.actions {
        line.append(&button(action, tell));
    }
    line
}

/// One setting: its name, what it is now, and the way to change it that fits its kind.
fn field(field: &Field, chars: i32, tell: &Tell) -> gtk::Box {
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    line.add_css_class("abel-page-row");
    let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
    words.set_hexpand(true);
    words.set_size_request(260, -1); // the name keeps its room whatever stands beside it
    words.append(&label(&field.label, "abel-row-text", chars / 2));
    let mut help = field.help.clone();
    if !field.asks.is_empty() {
        help = format!("{help}{}Asks first: {}", if help.is_empty() { "" } else { " " }, field.asks);
    }
    if !help.is_empty() {
        words.append(&label(&help, "abel-row-note", chars / 2));
    }
    line.append(&words);
    let send = {
        let (tell, field) = (tell.clone(), field.clone());
        move |input: &str| -> bool {
            let Some(value) = pages::change(&field, input) else { return false };
            if value != field.value {
                tell(Act::Set { field: field.id.clone(), value });
            }
            true
        }
    };
    let now = pages::value_text(field);
    match field.kind.as_str() {
        "choice" if field.choices.len() > 4 || field.choices.iter().map(|choice| choice.chars().count()).sum::<usize>() > 40 => {
            // Many choices, or long ones: a list to pick from, so the row keeps its width.
            let names: Vec<&str> = field.choices.iter().map(String::as_str).collect();
            let list = gtk::DropDown::from_strings(&names);
            list.set_valign(gtk::Align::Center);
            if let Some(at) = field.choices.iter().position(|choice| *choice == now) {
                list.set_selected(at as u32);
            }
            let choices = field.choices.clone();
            list.connect_selected_notify(move |list| {
                if let Some(choice) = choices.get(list.selected() as usize) {
                    send(choice);
                }
            });
            line.append(&list);
        }
        "switch" | "choice" => {
            let options: Vec<String> = if field.kind == "switch" { vec!["on".into(), "off".into()] } else { field.choices.clone() };
            for option in options {
                let pick = gtk::Button::with_label(&option);
                pick.add_css_class("pick");
                pick.set_focus_on_click(false);
                pick.set_valign(gtk::Align::Center);
                if option == now {
                    pick.add_css_class("on");
                }
                let send = send.clone();
                pick.connect_clicked(move |_| {
                    send(&option);
                });
                line.append(&pick);
            }
        }
        "number" | "text" => {
            let entry = gtk::Entry::new();
            entry.set_widget_name(&format!("{FIELD}{}", field.id)); // found again when the page is redrawn (`typed`)
            entry.set_text(&now);
            entry.set_width_chars(if field.kind == "number" { 8 } else { 28 });
            entry.set_valign(gtk::Align::Center);
            entry.connect_activate(move |entry| {
                if send(entry.text().as_str()) { entry.remove_css_class("bad") } else { entry.add_css_class("bad") }
            });
            line.append(&entry);
        }
        "list" | "folders" => {
            let text = gtk::TextView::new();
            text.set_widget_name(&format!("{FIELD}{}", field.id));
            text.buffer().set_text(&now);
            text.set_size_request(300, 44);
            text.set_monospace(true);
            let apply = gtk::Button::with_label("Apply");
            apply.add_css_class("act");
            apply.set_valign(gtk::Align::Center);
            let buffer = text.buffer();
            apply.connect_clicked(move |_| {
                send(buffer.text(&buffer.start_iter(), &buffer.end_iter(), false).as_str());
            });
            line.append(&text);
            line.append(&apply);
        }
        _ => line.append(&label(&now, "abel-row-note", 30)), // a key's state, or a kind not known here: shown, not changed
    }
    line
}

const FIELD: &str = "field:";

/// Every setting field on a page that takes typed text, with what stands in it now.
fn text_fields(root: &gtk::Widget, found: &mut Vec<(String, gtk::Widget)>) {
    if let Some(id) = root.widget_name().strip_prefix(FIELD) {
        found.push((id.to_string(), root.clone()));
        return; // what is inside a field is its own business
    }
    let mut child = root.first_child();
    while let Some(widget) = child {
        text_fields(&widget, found);
        child = widget.next_sibling();
    }
}

/// What stands in each typed field of a page: the setting's id and the text.
pub fn typed(root: &impl IsA<gtk::Widget>) -> Vec<(String, String)> {
    let mut found = Vec::new();
    text_fields(root.as_ref(), &mut found);
    found.into_iter().filter_map(|(id, widget)| {
        if let Some(entry) = widget.downcast_ref::<gtk::Entry>() {
            return Some((id, entry.text().to_string()));
        }
        let buffer = widget.downcast_ref::<gtk::TextView>()?.buffer();
        Some((id, buffer.text(&buffer.start_iter(), &buffer.end_iter(), false).to_string()))
    }).collect()
}

/// Put texts back into a page's typed fields (what was half typed when the page was drawn again).
pub fn retype(root: &impl IsA<gtk::Widget>, texts: &[(String, String)]) {
    let mut found = Vec::new();
    text_fields(root.as_ref(), &mut found);
    for (id, widget) in found {
        let Some((_, text)) = texts.iter().find(|(of, _)| *of == id) else { continue };
        if let Some(entry) = widget.downcast_ref::<gtk::Entry>() {
            entry.set_text(text);
        } else if let Some(view) = widget.downcast_ref::<gtk::TextView>() {
            view.buffer().set_text(text);
        }
    }
}

/// The whole page. `own` are rows the avatar adds itself (her behaviour), `said` the last thing
/// that happened on this page (a command's answer).
pub fn build(blocks: &[Block], own: &[Row], said: &str, chars: i32, open: &dyn Fn(&str) -> bool, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 2);
    whole.add_css_class("abel-page");
    if !said.is_empty() {
        whole.append(&label(said, "abel-page-said", chars));
    }
    for block in blocks {
        // A folded block is one line (its title and a summary) until it is opened; what is in it
        // is built all the same, inside the fold.
        let page = gtk::Box::new(gtk::Orientation::Vertical, 2);
        if block.folded && !block.title.is_empty() {
            let fold = gtk::Expander::new(None);
            fold.add_css_class("abel-fold");
            let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
            // One line each: the title in a column of its own, the summary beside it, cut if long.
            let title = gtk::Label::new(Some(&block.title.to_uppercase()));
            title.add_css_class("abel-fold-title");
            title.set_xalign(0.0);
            title.set_width_chars(40);
            title.set_max_width_chars(40);
            title.set_ellipsize(gtk::pango::EllipsizeMode::End);
            let summary = gtk::Label::new(Some(&block.summary));
            summary.add_css_class("abel-row-note");
            summary.set_xalign(0.0);
            summary.set_hexpand(true);
            summary.set_ellipsize(gtk::pango::EllipsizeMode::End);
            head.set_hexpand(true);
            head.append(&title);
            head.append(&summary);
            fold.set_label_widget(Some(&head));
            fold.set_expanded(open(&block.title));
            fold.set_child(Some(&page));
            let (tell, title) = (tell.clone(), block.title.clone());
            fold.connect_expanded_notify(move |fold| tell(Act::Fold { title: title.clone(), open: fold.is_expanded() }));
            whole.append(&fold);
        } else {
            if !block.title.is_empty() {
                page.append(&label(&block.title.to_uppercase(), "abel-page-title", chars));
            }
            whole.append(&page);
        }
        if !block.text.is_empty() {
            let text = label(&block.text, "abel-page-text", chars);
            if !block.tone.is_empty() {
                text.add_css_class(if block.tone == "warn" { "warn" } else { "dim" });
            }
            page.append(&text);
        }
        for one in &block.fields {
            page.append(&field(one, chars, tell));
        }
        for one in &block.rows {
            page.append(&row(one, chars, tell));
        }
        if let Some(entry) = block.entry.clone() {
            let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            line.add_css_class("abel-page-row");
            let input = gtk::Entry::new();
            input.set_hexpand(true);
            input.set_placeholder_text(Some(&entry.label));
            let add = gtk::Button::with_label(&entry.label);
            add.add_css_class("act");
            let send = {
                let (tell, input) = (tell.clone(), input.clone());
                move || {
                    if let Some(line) = pages::line_for(&entry, input.text().as_str()) {
                        input.set_text("");
                        tell(Act::Run(line));
                    }
                }
            };
            let again = send.clone();
            input.connect_activate(move |_| again());
            add.connect_clicked(move |_| send());
            line.append(&input);
            line.append(&add);
            page.append(&line);
        }
    }
    if !own.is_empty() {
        whole.append(&label("ON THE DESKTOP", "abel-page-title", chars));
        for one in own {
            whole.append(&row(one, chars, tell));
        }
    }
    whole
}
