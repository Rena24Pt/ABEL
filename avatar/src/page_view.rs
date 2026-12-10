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

use crate::pages::{self, Control};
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
    /// A card was chosen: the blocks that belong to it are shown. Nothing is sent.
    Choose { card: String },
    /// The change the saved line tells of is taken back.
    Undo,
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
.abel-page button.act, .abel-page button.pick { background-image: none; background-color: #15171d; color: #d6d8e0; border: 1px solid #262a35; border-radius: 8px; padding: 2px 10px; min-height: 0; font-size: 11px; box-shadow: none; }
.abel-page button.act:hover, .abel-page button.pick:hover { background-color: #1f222b; }
.abel-page button.sure { border-color: #ffb347; color: #ffb347; }
.abel-page button.pick.on { border-color: @abel_accent; color: @abel_accent; }
.abel-page entry, .abel-page textview, .abel-panel entry.abel-filter { background-color: #15171d; color: #e8e9ee; border: 1px solid #262a35; border-radius: 8px; padding: 2px 8px; min-height: 0; font-size: 12px; }
.abel-page textview text { background: none; color: #e8e9ee; }
.abel-page entry.bad { border-color: #ffb347; }
.abel-page dropdown > button { background-image: none; background-color: #15171d; color: #d6d8e0; border: 1px solid #262a35; border-radius: 8px; padding: 1px 8px; min-height: 0; font-size: 11px; box-shadow: none; }
.abel-fold { padding: 0; }
.abel-tile { background-image: linear-gradient(160deg, #191c24, #15171d 60%); border: 1px solid #262a35; border-radius: 16px; padding: 14px 18px 14px 18px; transition: border-color 200ms; }
.abel-tile:hover { border-color: alpha(@abel_accent, 0.38); }
.abel-outer label.abel-tile-title { color: #e8e9ee; font-size: 14px; font-weight: bold; }
.abel-outer label.abel-tile-help { color: #8d92a3; font-size: 12px; margin-bottom: 6px; }
.abel-tile .abel-page-row { padding: 6px 0; border-bottom: none; border-top: 1px solid #1e222b; }
.abel-field { padding: 7px 0; border-top: 1px solid #1e222b; }
.abel-tile > box > .abel-field:first-child, .abel-tile > box > .abel-page-row:first-child { border-top: none; }
.abel-outer label.abel-badge { font-size: 9px; letter-spacing: 1px; border: 1px solid #262a35; border-radius: 999px; padding: 0 7px; color: #8d92a3; }
.abel-outer label.abel-badge.amber { color: #ffb347; border-color: alpha(#ffb347, 0.45); }
.abel-outer label.abel-badge.accent { color: @abel_accent; border-color: alpha(@abel_accent, 0.4); }
.abel-seg { background-color: #0c0d11; border: 1px solid #262a35; border-radius: 10px; padding: 3px; }
.abel-seg button { background: none; border: none; box-shadow: none; border-radius: 7px; color: #8d92a3; font-size: 12px; padding: 3px 12px; min-height: 0; transition: background-color 150ms, color 150ms; }
.abel-seg button:hover { color: #e8e9ee; }
.abel-seg button.on { background-color: alpha(@abel_accent, 0.14); color: @abel_accent; box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.38); }
.abel-page button.abel-pick { background-image: none; background-color: #111318; border: 1px solid #262a35; border-radius: 12px; padding: 10px 12px; box-shadow: none; transition: border-color 180ms, background-color 180ms; }
.abel-page button.abel-pick:hover { border-color: alpha(@abel_accent, 0.38); }
.abel-page button.abel-pick.on { border-color: @abel_accent; background-color: alpha(@abel_accent, 0.14); box-shadow: 0 0 18px -8px @abel_accent; }
.abel-outer label.abel-pick-title { color: #e8e9ee; font-size: 13px; font-weight: bold; }
.abel-outer label.abel-row-note.out { color: #ffb347; }
.abel-page switch { background-color: #2a2e3a; border: none; border-radius: 999px; min-width: 38px; min-height: 20px; transition: background-color 180ms; }
.abel-page switch:checked { background-color: alpha(@abel_accent, 0.4); }
.abel-page switch image { color: transparent; }
.abel-page switch slider { background-color: #9aa0b2; border: none; box-shadow: none; border-radius: 999px; min-width: 16px; min-height: 16px; margin: 2px; }
.abel-page switch:checked slider { background-color: @abel_accent; }
.abel-page scale { padding: 6px 0; min-height: 0; }
.abel-page scale trough { background-color: #262a35; border: none; border-radius: 2px; min-height: 4px; }
.abel-page scale highlight { background-color: @abel_accent; border: none; border-radius: 2px; }
.abel-page scale slider { background-color: #e8e9ee; border: 2px solid @abel_accent; box-shadow: none; border-radius: 999px; min-width: 10px; min-height: 10px; margin: -5px; }
.abel-outer label.abel-slider-value { color: #e8e9ee; font-family: monospace; font-size: 12px; }
.abel-saved { background-color: alpha(@abel_accent, 0.08); border: 1px solid alpha(@abel_accent, 0.3); border-radius: 10px; padding: 4px 10px; }
.abel-cards { padding: 0; }
.abel-cards flowboxchild { padding: 0; }
.abel-card { border: 1px solid #262a35; border-radius: 16px; padding: 14px 16px; background-image: linear-gradient(170deg, alpha(#8d92a3, 0.10), #15171d 55%); transition: border-color 200ms, box-shadow 200ms; }
.abel-card.green { background-image: linear-gradient(170deg, alpha(#4df28c, 0.13), #15171d 55%); }
.abel-card.blue { background-image: linear-gradient(170deg, alpha(#4d9eff, 0.13), #15171d 55%); }
.abel-card.red { background-image: linear-gradient(170deg, alpha(#ff4d57, 0.13), #15171d 55%); }
.abel-card.green:hover { border-color: alpha(#4df28c, 0.45); }
.abel-card.blue:hover { border-color: alpha(#4d9eff, 0.45); }
.abel-card.red:hover { border-color: alpha(#ff4d57, 0.45); }
.abel-card.green.chosen { border-color: #4df28c; box-shadow: 0 0 22px -10px #4df28c; }
.abel-card.blue.chosen { border-color: #4d9eff; box-shadow: 0 0 22px -10px #4d9eff; }
.abel-card.red.chosen { border-color: #ff4d57; box-shadow: 0 0 22px -10px #ff4d57; }
.abel-card.plain.chosen { border-color: #8d92a3; }
.abel-outer label.abel-card-title { color: #e8e9ee; font-size: 15px; font-weight: bold; }
.abel-outer label.abel-card-sub { color: #8d92a3; font-family: monospace; font-size: 12px; }
.abel-chips { padding: 0; }
.abel-chips flowboxchild { padding: 0; min-width: 0; }
.abel-chip { border: 1px solid #262a35; border-radius: 999px; padding: 0 2px 0 10px; }
.abel-chip label { color: #e8e9ee; font-size: 12px; }
.abel-chip button { background: none; border: none; box-shadow: none; color: #8d92a3; padding: 0 6px; min-height: 0; min-width: 0; }
.abel-chip button:hover { color: #ff8a80; }
.abel-page entry.abel-chip-add { border-style: dashed; border-radius: 999px; min-height: 22px; font-size: 12px; padding: 0 10px; }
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

fn badge(text: &str, class: &str, tip: &str) -> gtk::Label {
    let badge = gtk::Label::new(Some(text));
    badge.add_css_class("abel-badge");
    if !class.is_empty() {
        badge.add_css_class(class);
    }
    badge.set_valign(gtk::Align::Center);
    if !tip.is_empty() {
        badge.set_tooltip_text(Some(tip));
    }
    badge
}

/// One setting: its name, what it is now, and the control that fits it (`pages::control_of`).
/// A control only reports the new value; whether it may be set is the core's decision.
fn field(field: &Field, chars: i32, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 6);
    whole.add_css_class("abel-field");
    let head = gtk::Box::new(gtk::Orientation::Horizontal, 12);
    let words = gtk::Box::new(gtk::Orientation::Vertical, 1);
    words.set_hexpand(true);
    words.set_valign(gtk::Align::Center);
    let name = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    name.append(&label(&field.label, "abel-row-text", chars / 2));
    for one in &field.badges {
        match one.as_str() {
            "asks_first" => name.append(&badge("ASKS FIRST", "amber", &field.asks)),
            "restart" => name.append(&badge("NEEDS A RESTART", "", "Takes effect when the voice service restarts.")),
            _ => {}
        }
    }
    words.append(&name);
    if !field.help.is_empty() {
        words.append(&label(&field.help, "abel-row-note", chars / 2));
    }
    head.append(&words);
    whole.append(&head);
    // What the control holds now: what the page showed, then every value sent since. (Comparing
    // with what the page showed would swallow a change back to it, made before the page is redrawn.)
    let set = {
        let (tell, id, held) = (tell.clone(), field.id.clone(), std::cell::RefCell::new(field.value.clone()));
        Rc::new(move |value: Value| {
            if value != *held.borrow() && !value.is_null() {
                held.replace(value.clone());
                tell(Act::Set { field: id.clone(), value });
            }
        })
    };
    // The chosen one of several buttons side by side is marked at once, before the page is redrawn.
    fn mark(chosen: &gtk::Button) {
        let mut next = chosen.parent().and_then(|parent| parent.first_child());
        while let Some(one) = next {
            one.remove_css_class("on");
            next = one.next_sibling();
        }
        chosen.add_css_class("on");
    }
    // Typed text becomes a value of the field's kind, or is refused in place.
    let typed = {
        let (set, field) = (set.clone(), field.clone());
        Rc::new(move |input: &str| -> bool {
            let Some(value) = pages::change(&field, input) else { return false };
            set(value);
            true
        })
    };
    let now = pages::value_text(field);
    match pages::control_of(field) {
        Control::Switch => {
            let switch = gtk::Switch::new();
            switch.set_active(field.value == Value::Bool(true));
            switch.set_valign(gtk::Align::Center);
            switch.set_focus_on_click(false);
            switch.connect_state_set(move |_, on| {
                set(Value::Bool(on));
                glib::Propagation::Proceed
            });
            head.append(&switch);
        }
        Control::Segment => {
            let group = gtk::Box::new(gtk::Orientation::Horizontal, 2);
            group.add_css_class("abel-seg");
            group.set_valign(gtk::Align::Center);
            for option in &field.choices {
                let pick = gtk::Button::with_label(option);
                pick.set_focus_on_click(false);
                if *option == now {
                    pick.add_css_class("on");
                }
                let (set, option) = (set.clone(), option.clone());
                pick.connect_clicked(move |pick| {
                    mark(pick);
                    set(Value::String(option.clone()));
                });
                group.append(&pick);
            }
            head.append(&group);
        }
        Control::Pick => {
            let group = gtk::Box::new(gtk::Orientation::Horizontal, 10);
            group.set_homogeneous(true);
            for option in &field.options {
                let card = gtk::Box::new(gtk::Orientation::Vertical, 2);
                card.append(&label(&option.title, "abel-pick-title", 20));
                let help = label(&option.help, "abel-row-note", 22);
                if option.tone == "out" {
                    help.add_css_class("out");
                }
                card.append(&help);
                let pick = gtk::Button::new();
                pick.set_child(Some(&card));
                pick.add_css_class("abel-pick");
                pick.set_focus_on_click(false);
                if option.value == now {
                    pick.add_css_class("on");
                }
                let (set, value) = (set.clone(), option.value.clone());
                pick.connect_clicked(move |pick| {
                    mark(pick);
                    set(Value::String(value.clone()));
                });
                group.append(&pick);
            }
            whole.append(&group);
        }
        Control::Slider { min, max, step } => {
            let scale = gtk::Scale::with_range(gtk::Orientation::Horizontal, min, max, step);
            scale.set_draw_value(false);
            scale.set_size_request(170, -1);
            scale.set_valign(gtk::Align::Center);
            scale.set_focus_on_click(false);
            let at = field.value.as_f64().unwrap_or(min);
            scale.set_value(at);
            let shown = gtk::Label::new(Some(&pages::slider_text(field, at, &field.unit)));
            shown.add_css_class("abel-slider-value");
            shown.set_width_chars(7);
            shown.set_xalign(1.0);
            // Sent once, when the slider has been still for a moment: not for every step of a drag.
            let turn = Rc::new(std::cell::Cell::new(0u32));
            let (field, shown_too) = (field.clone(), shown.clone());
            scale.connect_value_changed(move |scale| {
                shown_too.set_text(&pages::slider_text(&field, scale.value(), &field.unit));
                turn.set(turn.get().wrapping_add(1));
                // The place it stands at is taken now: the page may be redrawn (and this slider gone)
                // before the moment is over, and what the user set must still be sent.
                let (turn, mine, set, field, at) = (turn.clone(), turn.get(), set.clone(), field.clone(), scale.value());
                glib::timeout_add_local_once(Duration::from_millis(SLIDER_STILL_MS), move || {
                    if turn.get() == mine {
                        set(pages::slider_value(&field, at));
                    }
                });
            });
            head.append(&scale);
            head.append(&shown);
        }
        Control::Chips => {
            let chips = gtk::FlowBox::new();
            chips.set_selection_mode(gtk::SelectionMode::None);
            chips.set_homogeneous(false);
            chips.set_max_children_per_line(12);
            chips.set_row_spacing(4);
            chips.set_column_spacing(4);
            chips.add_css_class("abel-chips");
            // The list as it is now: each add or remove works on this, so two changes made before the
            // page is redrawn are both kept.
            let held = Rc::new(std::cell::RefCell::new(pages::chips_of(field)));
            for item in pages::chips_of(field) {
                let chip = gtk::Box::new(gtk::Orientation::Horizontal, 2);
                chip.add_css_class("abel-chip");
                chip.set_halign(gtk::Align::Start);
                let text = gtk::Label::new(Some(&item));
                text.set_ellipsize(gtk::pango::EllipsizeMode::Middle);
                text.set_max_width_chars(34);
                chip.append(&text);
                let remove = gtk::Button::with_label("×");
                remove.set_focus_on_click(false);
                remove.set_tooltip_text(Some("Remove"));
                let (set, held, gone) = (set.clone(), held.clone(), chip.downgrade());
                remove.connect_clicked(move |_| {
                    let left = pages::list_without(&held.borrow(), &item);
                    held.replace(left.clone());
                    if let Some(parent) = gone.upgrade().and_then(|chip| chip.parent()) {
                        parent.set_visible(false); // gone at once; the page is redrawn when the core has answered
                    }
                    set(pages::list_value(&left));
                });
                chip.append(&remove);
                chips.insert(&chip, -1);
            }
            let add = gtk::Entry::new();
            add.set_widget_name(&format!("{FIELD}{}", field.id)); // what is half typed survives a redraw (`typed`)
            add.set_placeholder_text(Some(if field.kind == "folders" { "+ add a folder" } else { "+ add" }));
            add.set_width_chars(14);
            add.add_css_class("abel-chip-add");
            add.set_halign(gtk::Align::Start);
            add.connect_activate(move |entry| {
                let more = pages::list_with(&held.borrow(), entry.text().as_str());
                match more {
                    Some(items) => {
                        entry.set_text("");
                        entry.remove_css_class("bad");
                        held.replace(items.clone());
                        set(pages::list_value(&items));
                    }
                    None => entry.add_css_class("bad"),
                }
            });
            chips.insert(&add, -1);
            whole.append(&chips);
        }
        Control::List => {
            let names: Vec<&str> = field.choices.iter().map(String::as_str).collect();
            let list = gtk::DropDown::from_strings(&names);
            list.set_valign(gtk::Align::Center);
            if let Some(at) = field.choices.iter().position(|choice| *choice == now) {
                list.set_selected(at as u32);
            }
            let choices = field.choices.clone();
            list.connect_selected_notify(move |list| {
                if let Some(choice) = choices.get(list.selected() as usize) {
                    typed(choice);
                }
            });
            head.append(&list);
        }
        Control::Text | Control::Number => {
            let entry = gtk::Entry::new();
            entry.set_widget_name(&format!("{FIELD}{}", field.id)); // found again when the page is redrawn (`typed`)
            entry.set_text(&now);
            entry.set_width_chars(if field.kind == "number" { 8 } else { 24 });
            entry.set_valign(gtk::Align::Center);
            let apply_it = Rc::new(move |entry: &gtk::Entry| {
                if typed(entry.text().as_str()) { entry.remove_css_class("bad") } else { entry.add_css_class("bad") }
            });
            let on_enter = apply_it.clone();
            entry.connect_activate(move |entry| on_enter(entry));
            // Free text is not applied while it is typed: Enter, or this button.
            let apply = gtk::Button::with_label("Apply");
            apply.add_css_class("act");
            apply.set_focus_on_click(false);
            apply.set_valign(gtk::Align::Center);
            let from = entry.downgrade();
            apply.connect_clicked(move |_| {
                if let Some(entry) = from.upgrade() {
                    apply_it(&entry);
                }
            });
            head.append(&entry);
            head.append(&apply);
        }
        Control::Secret => head.append(&label(&now, "abel-row-note", 30)), // a key's state, or a kind not known here: shown, not changed
    }
    whole
}

/// A slider's value is sent when it has not moved for this long.
const SLIDER_STILL_MS: u64 = 400;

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

/// Take the saved line (with its Undo) off the page that is up, leaving everything else as it is.
pub fn drop_saved(root: &gtk::Widget) {
    fn find(widget: &gtk::Widget) -> Option<gtk::Widget> {
        if widget.has_css_class("abel-saved") {
            return Some(widget.clone());
        }
        let mut next = widget.first_child();
        while let Some(child) = next {
            if child.has_css_class("abel-tile") {
                return None; // the line stands above the tiles: nothing further down
            }
            if let Some(found) = find(&child) {
                return Some(found);
            }
            next = child.next_sibling();
        }
        None
    }
    if let Some(line) = find(root) {
        if let Some(parent) = line.parent().and_then(|parent| parent.downcast::<gtk::Box>().ok()) {
            parent.remove(&line);
        }
    }
}

/// What stands inside one block: its text, fields, rows and entry line.
fn contents(block: &Block, chars: i32, tell: &Tell) -> gtk::Box {
    let page = gtk::Box::new(gtk::Orientation::Vertical, 4);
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
    page
}

/// One block as a tile: its title, a line of help, and what is in it (closed to one line when
/// the block comes folded).
fn tile(block: &Block, chars: i32, open: &dyn Fn(&str) -> bool, tell: &Tell) -> gtk::Widget {
    let inside = contents(block, chars, tell);
    if block.title.is_empty() && block.help.is_empty() && block.fields.is_empty() && block.rows.is_empty() && block.entry.is_none() {
        return inside.upcast(); // a line of text on the page itself, not a tile
    }
    let tile = gtk::Box::new(gtk::Orientation::Vertical, 4);
    tile.add_css_class("abel-tile");
    if block.folded && !block.title.is_empty() {
        let fold = gtk::Expander::new(None);
        fold.add_css_class("abel-fold");
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let title = gtk::Label::new(Some(&block.title));
        title.add_css_class("abel-tile-title");
        title.set_xalign(0.0);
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
        fold.set_child(Some(&inside));
        let (tell, title) = (tell.clone(), block.title.clone());
        fold.connect_expanded_notify(move |fold| tell(Act::Fold { title: title.clone(), open: fold.is_expanded() }));
        tile.append(&fold);
        return tile.upcast();
    }
    if !block.title.is_empty() {
        tile.append(&label(&block.title, "abel-tile-title", chars));
    }
    if !block.help.is_empty() {
        tile.append(&label(&block.help, "abel-tile-help", chars));
    }
    tile.append(&inside);
    tile.upcast()
}

/// The whole page, as rows of tiles on twelve columns (`pages::tile_rows`). `chosen` is the card
/// whose own blocks are shown, `own` are rows the avatar adds itself (her behaviour), `said` the
/// last thing that happened on this page (a command's answer).
pub fn build(blocks: &[Block], chosen: &str, own: &[Row], said: &str, undo: bool, chars: i32, open: &dyn Fn(&str) -> bool, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 8);
    whole.add_css_class("abel-page");
    if !said.is_empty() {
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let words = label(said, "abel-page-said", chars - 12);
        line.append(&words);
        if undo {
            line.add_css_class("abel-saved");
            let back = gtk::Button::with_label("Undo");
            back.add_css_class("act");
            back.set_focus_on_click(false);
            let tell = tell.clone();
            back.connect_clicked(move |_| tell(Act::Undo));
            line.append(&back);
        }
        whole.append(&line);
    }
    let own_block = Block { title: "On the desktop".to_string(), rows: own.to_vec(), layout: "minor".to_string(), ..Default::default() };
    let mut shown: Vec<&Block> = pages::shown_blocks(blocks, chosen).into_iter().map(|at| &blocks[at]).collect();
    if !own.is_empty() {
        shown.push(&own_block);
    }
    let layouts: Vec<&str> = shown.iter().map(|block| block.layout.as_str()).collect();
    let grid = gtk::Grid::new();
    grid.set_column_homogeneous(true);
    grid.set_column_spacing(14);
    grid.set_row_spacing(14);
    for (line, row) in pages::tile_rows(&layouts).into_iter().enumerate() {
        let mut column = 0;
        for (at, span) in row {
            let room = (chars * i32::from(span) / 12 - 6).max(24);
            let widget = if shown[at].kind == "cards" { cards(shown[at], chosen, room, tell) } else { tile(shown[at], room, open, tell) };
            grid.attach(&widget, column, line as i32, i32::from(span), 1);
            column += i32::from(span);
        }
    }
    whole.append(&grid);
    whole
}

fn rgb(colour: &str) -> (f64, f64, f64) {
    match colour {
        "green" => (0.302, 0.949, 0.549),
        "blue" => (0.302, 0.620, 1.0),
        "red" => (1.0, 0.302, 0.341),
        _ => (0.553, 0.573, 0.639),
    }
}

/// A percentage as a ring, with the figure in its middle.
fn ring(percent: u8, colour: &str) -> gtk::DrawingArea {
    let area = gtk::DrawingArea::new();
    area.set_content_width(46);
    area.set_content_height(46);
    area.set_valign(gtk::Align::Center);
    let (percent, (r, g, b)) = (f64::from(percent.min(100)), rgb(colour));
    area.set_draw_func(move |_, cr, width, height| {
        let (x, y, radius) = (f64::from(width) / 2.0, f64::from(height) / 2.0, f64::from(width.min(height)) / 2.0 - 4.0);
        let top = -std::f64::consts::FRAC_PI_2;
        cr.set_line_width(4.0);
        cr.set_source_rgb(0.149, 0.165, 0.208);
        cr.arc(x, y, radius, 0.0, std::f64::consts::TAU);
        let _ = cr.stroke();
        if percent > 0.0 {
            cr.set_line_cap(gtk::cairo::LineCap::Round);
            cr.set_source_rgb(r, g, b);
            cr.arc(x, y, radius, top, top + std::f64::consts::TAU * percent / 100.0);
            let _ = cr.stroke();
        }
        let text = format!("{percent:.0}%");
        cr.select_font_face("monospace", gtk::cairo::FontSlant::Normal, gtk::cairo::FontWeight::Normal);
        cr.set_font_size(10.0);
        cr.set_source_rgb(0.91, 0.914, 0.933);
        if let Ok(size) = cr.text_extents(&text) {
            cr.move_to(x - size.width() / 2.0 - size.x_bearing(), y - size.height() / 2.0 - size.y_bearing());
            let _ = cr.show_text(&text);
        }
    });
    area
}

/// The small round glow that stands for her orb in a brain's colour.
fn dot(colour: &str) -> gtk::DrawingArea {
    let area = gtk::DrawingArea::new();
    area.set_content_width(32);
    area.set_content_height(32);
    area.set_valign(gtk::Align::Start);
    let (r, g, b) = rgb(colour);
    area.set_draw_func(move |_, cr, width, height| {
        let (x, y, radius) = (f64::from(width) / 2.0, f64::from(height) / 2.0, f64::from(width.min(height)) / 2.0);
        let glow = gtk::cairo::RadialGradient::new(x - radius * 0.25, y - radius * 0.25, 0.0, x, y, radius);
        glow.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.95);
        glow.add_color_stop_rgba(0.35, r, g, b, 0.9);
        glow.add_color_stop_rgba(1.0, r, g, b, 0.0);
        let _ = cr.set_source(&glow);
        cr.arc(x, y, radius, 0.0, std::f64::consts::TAU);
        let _ = cr.fill();
    });
    area
}

/// A block of cards: one per thing (a brain), in its colour. A click on a card that has an id
/// chooses it (`Act::Choose`); nothing is sent for that.
fn cards(block: &Block, chosen: &str, chars: i32, tell: &Tell) -> gtk::Widget {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 4);
    if !block.title.is_empty() {
        whole.append(&label(&block.title, "abel-tile-title", chars));
    }
    if !block.help.is_empty() {
        whole.append(&label(&block.help, "abel-tile-help", chars));
    }
    let flow = gtk::FlowBox::new();
    flow.set_selection_mode(gtk::SelectionMode::None);
    flow.set_homogeneous(true);
    flow.set_min_children_per_line(if chars > 90 { 3 } else { 1 });
    flow.set_max_children_per_line(if chars > 90 { 3 } else { 1 });
    flow.set_row_spacing(12);
    flow.set_column_spacing(12);
    flow.add_css_class("abel-cards");
    for card in &block.cards {
        let one = gtk::Box::new(gtk::Orientation::Vertical, 8);
        one.add_css_class("abel-card");
        one.add_css_class(match card.colour.as_str() {
            "green" => "green",
            "blue" => "blue",
            "red" => "red",
            _ => "plain",
        });
        if !card.id.is_empty() && card.id == chosen {
            one.add_css_class("chosen");
        }
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        if !card.id.is_empty() {
            head.append(&dot(&card.colour));
        }
        let words = gtk::Box::new(gtk::Orientation::Vertical, 1);
        words.set_hexpand(true);
        let name = gtk::Label::new(Some(&card.title));
        name.add_css_class("abel-card-title");
        name.set_xalign(0.0);
        name.set_ellipsize(gtk::pango::EllipsizeMode::End);
        words.append(&name);
        if !card.sub.is_empty() {
            let sub = gtk::Label::new(Some(&card.sub));
            sub.add_css_class("abel-card-sub");
            sub.set_xalign(0.0);
            sub.set_ellipsize(gtk::pango::EllipsizeMode::End);
            words.append(&sub);
        }
        head.append(&words);
        if card.current {
            head.append(&badge("IN USE", "accent", ""));
        }
        if let Some(stat) = &card.stat {
            head.append(&ring(stat.percent, &card.colour));
        }
        one.append(&head);
        if let Some(stat) = card.stat.as_ref().filter(|stat| !stat.label.is_empty()) {
            one.append(&label(&stat.label, "abel-row-note", 30));
        }
        if !card.badges.is_empty() {
            let badges = gtk::FlowBox::new();
            badges.set_selection_mode(gtk::SelectionMode::None);
            badges.set_homogeneous(false);
            badges.set_max_children_per_line(6);
            badges.set_row_spacing(4);
            badges.set_column_spacing(4);
            badges.add_css_class("abel-chips");
            for text in &card.badges {
                let one_badge = badge(text, "", "");
                one_badge.set_halign(gtk::Align::Start);
                badges.insert(&one_badge, -1);
            }
            one.append(&badges);
        }
        if !card.actions.is_empty() {
            let line = gtk::Box::new(gtk::Orientation::Horizontal, 6);
            line.set_halign(gtk::Align::End);
            line.set_valign(gtk::Align::End);
            line.set_vexpand(true);
            for action in &card.actions {
                line.append(&button(action, tell));
            }
            one.append(&line);
        }
        if !card.id.is_empty() {
            let click = gtk::GestureClick::new();
            let (tell, id) = (tell.clone(), card.id.clone());
            click.connect_released(move |_, _, _, _| tell(Act::Choose { card: id.clone() }));
            one.add_controller(click);
            one.set_cursor_from_name(Some("pointer"));
        }
        flow.insert(&one, -1);
    }
    whole.append(&flow);
    whole.upcast()
}
