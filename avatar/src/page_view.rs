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
    /// The page is asked for again, with this filter.
    Filter(String),
    /// The drawer beside the page is opened or closed (the direct chat's settings).
    Side,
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
.abel-page button.act, .abel-side button.act, .abel-page button.pick { background-image: none; background-color: #15171d; color: #d6d8e0; border: 1px solid #262a35; border-radius: 8px; padding: 2px 10px; min-height: 0; font-size: 11px; box-shadow: none; }
.abel-page button.act:hover, .abel-page button.pick:hover { background-color: #1f222b; }
.abel-page button.sure { border-color: #ffb347; color: #ffb347; }
.abel-page button.pick.on { border-color: @abel_accent; color: @abel_accent; }
.abel-page entry, .abel-side entry, .abel-page textview, .abel-panel entry.abel-filter { background-color: #15171d; color: #e8e9ee; border: 1px solid #262a35; border-radius: 8px; padding: 2px 8px; min-height: 0; font-size: 12px; }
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
.abel-page switch, .abel-side switch { background-color: #2a2e3a; border: none; border-radius: 999px; min-width: 38px; min-height: 20px; transition: background-color 180ms; }
.abel-page switch:checked, .abel-side switch:checked { background-color: alpha(@abel_accent, 0.4); }
.abel-page switch image, .abel-side switch image { color: transparent; }
.abel-page switch slider, .abel-side switch slider { background-color: #9aa0b2; border: none; box-shadow: none; border-radius: 999px; min-width: 16px; min-height: 16px; margin: 2px; }
.abel-page switch:checked slider, .abel-side switch:checked slider { background-color: @abel_accent; }
.abel-page scale, .abel-side scale { padding: 6px 0; min-height: 0; }
.abel-page scale trough, .abel-side scale trough { background-color: #262a35; border: none; border-radius: 2px; min-height: 4px; }
.abel-page scale highlight, .abel-side scale highlight { background-color: @abel_accent; border: none; border-radius: 2px; min-width: 4px; min-height: 4px; }
.abel-page scale slider, .abel-side scale slider { background-color: #e8e9ee; border: 2px solid @abel_accent; box-shadow: none; border-radius: 999px; min-width: 10px; min-height: 10px; margin: -5px; }
.abel-outer label.abel-slider-value { color: #e8e9ee; font-family: monospace; font-size: 12px; }
.abel-page scale.abel-meter-mark { padding: 11px 0; }
.abel-page scale.abel-meter-mark trough, .abel-page scale.abel-meter-mark highlight { background: none; }
.abel-page scale.abel-meter-mark slider { background-color: #e8e9ee; border: 1px solid #0f1117; border-radius: 3px; min-width: 4px; min-height: 20px; margin: -9px -3px; }
.abel-meter-level { color: @abel_accent; }
.abel-outer label.abel-badge.help { border-radius: 9px; padding: 0 6px; color: #aeb3c2; }
.abel-outer label.abel-badge.help:hover { color: @abel_accent; border-color: alpha(@abel_accent, 0.5); }
.abel-saved { background-color: alpha(@abel_accent, 0.08); border: 1px solid alpha(@abel_accent, 0.3); border-radius: 10px; padding: 4px 10px; }
.abel-brow { background-color: #15171d; border: 1px solid #262a35; border-radius: 10px; padding: 7px 14px; transition: border-color 150ms, background-color 150ms; }
.abel-brow:hover { background-color: #181b22; }
.abel-brow.green.chosen { border-color: #4df28c; }
.abel-brow.blue.chosen { border-color: #4d9eff; }
.abel-brow.red.chosen { border-color: #ff4d57; }
.abel-brow.plain.chosen { border-color: #8d92a3; }
.abel-outer label.abel-inuse { font-size: 9px; letter-spacing: 1px; font-weight: bold; }
.abel-outer .abel-brow.green label.abel-inuse { color: #4df28c; }
.abel-outer .abel-brow.blue label.abel-inuse { color: #4d9eff; }
.abel-outer .abel-brow.red label.abel-inuse { color: #ff4d57; }
.abel-outer label.abel-card-title { color: #e8e9ee; font-size: 13px; font-weight: bold; }
.abel-outer label.abel-card-sub { color: #8d92a3; font-family: monospace; font-size: 12px; }
.abel-outer label.abel-day { color: #8d92a3; font-size: 10px; font-weight: bold; letter-spacing: 1px; margin-top: 6px; }
.abel-stat { background-color: #15171d; border: 1px solid #262a35; border-radius: 14px; padding: 11px 14px; }
.abel-outer label.abel-stat-label { color: #8d92a3; font-size: 10px; letter-spacing: 1px; }
.abel-outer label.abel-stat-figure { color: #e8e9ee; font-size: 21px; font-weight: bold; }
.abel-page progressbar.abel-meter { margin-top: 6px; }
.abel-page progressbar.abel-meter trough { background-color: #262a35; border: none; border-radius: 2px; min-height: 3px; }
.abel-page progressbar.abel-meter progress { background-color: @abel_accent; border: none; border-radius: 2px; min-height: 3px; }
.abel-page button.abel-fchip, .abel-studio button.abel-fchip { background-image: none; background-color: transparent; color: #8d92a3; border: 1px solid #262a35; border-radius: 999px; padding: 2px 12px; min-height: 0; font-size: 12px; box-shadow: none; }
.abel-page button.abel-fchip:hover { color: @abel_accent; border-color: alpha(@abel_accent, 0.38); }
.abel-page button.abel-fchip.on { color: @abel_accent; border-color: alpha(@abel_accent, 0.38); background-color: alpha(@abel_accent, 0.14); }
.abel-timeline .abel-page-row { padding: 5px 10px; border-bottom: none; border-radius: 9px; }
.abel-timeline .abel-page-row:hover { background-color: #15171d; }
.abel-outer label.abel-row-when { color: #6c7182; font-family: monospace; font-size: 11px; }
.abel-outer label.abel-row-result { color: #8d92a3; font-size: 11px; }
.abel-outer .abel-page-row.warn label.abel-row-result { color: #ffb347; }
.abel-outer label.abel-row-more { color: #8d92a3; font-family: monospace; font-size: 11px; padding: 2px 0 2px 0; }
.abel-outer label.abel-mark { font-size: 9px; }
.abel-outer label.abel-mark.green { color: #4df28c; }
.abel-outer label.abel-mark.blue { color: #4d9eff; }
.abel-outer label.abel-mark.violet { color: #b48cff; }
.abel-outer label.abel-mark.white { color: #e8e9ee; }
.abel-outer label.abel-mark.amber { color: #ffb347; }
.abel-outer label.abel-mark.off { color: #4a4f5e; }
.abel-outer label.abel-key { color: #e8e9ee; font-family: monospace; font-size: 11px; background-color: #0c0d11; border: 1px solid #262a35; border-bottom-width: 2px; border-radius: 6px; padding: 0 7px; }
.abel-headline { padding: 2px 2px 8px 2px; border-bottom: 1px solid #262a35; }
.abel-outer label.abel-bar-title { color: #e8e9ee; font-family: monospace; font-size: 12px; }
.abel-outer label.abel-pill { color: #8d92a3; font-family: monospace; font-size: 11px; border: 1px solid #262a35; border-radius: 999px; padding: 0 9px; }
.abel-page button.act.on { border-color: alpha(@abel_accent, 0.38); color: @abel_accent; background-color: alpha(@abel_accent, 0.14); }
.abel-side { padding: 0 0 8px 0; }
.abel-side .abel-field { padding: 9px 0; }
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
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 0);
    whole.add_css_class("abel-page-row");
    if !row.tone.is_empty() {
        whole.add_css_class(if row.tone == "warn" { "warn" } else { "dim" });
    }
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let timed = !row.when.is_empty();
    if timed {
        let when = gtk::Label::new(Some(&row.when));
        when.add_css_class("abel-row-when");
        when.set_width_chars(5);
        line.append(&when);
    }
    if !row.mark.is_empty() {
        let mark = gtk::Label::new(Some("●"));
        mark.add_css_class("abel-mark");
        mark.add_css_class(match row.mark.as_str() {
            "green" => "green",
            "blue" => "blue",
            "violet" => "violet",
            "amber" => "amber",
            "off" => "off",
            _ => "white",
        });
        mark.set_valign(gtk::Align::Center);
        line.append(&mark);
    }
    // An event's line has its words side by side; any other row has the note under the text.
    let words = gtk::Box::new(if timed { gtk::Orientation::Horizontal } else { gtk::Orientation::Vertical }, if timed { 10 } else { 0 });
    words.set_hexpand(true);
    words.append(&label(&row.text, "abel-row-text", if timed { chars / 2 } else { chars }));
    if !row.note.is_empty() {
        words.append(&label(&row.note, "abel-row-note", if timed { chars / 2 } else { chars }));
    }
    line.append(&words);
    if !row.result.is_empty() {
        let result = gtk::Label::new(Some(&row.result));
        result.add_css_class("abel-row-result");
        result.set_ellipsize(gtk::pango::EllipsizeMode::Middle);
        result.set_max_width_chars(44);
        line.append(&result);
    }
    for key in &row.keys {
        let cap = gtk::Label::new(Some(key));
        cap.add_css_class("abel-key");
        cap.set_valign(gtk::Align::Center);
        line.append(&cap);
    }
    for action in &row.actions {
        line.append(&button(action, tell));
    }
    whole.append(&line);
    if !row.more.is_empty() {
        let more = label(&row.more, "abel-row-more", chars);
        more.set_visible(false);
        more.set_margin_start(if timed { 62 } else { 0 });
        whole.append(&more);
        let click = gtk::GestureClick::new();
        click.connect_released(move |_, _, _, _| more.set_visible(!more.is_visible()));
        whole.add_controller(click);
        whole.set_cursor_from_name(Some("pointer"));
    }
    whole
}

/// Buttons as chips, on as many lines as they need (`pages::chip_lines`). A chip that is a filter
/// asks for the page again; any other is its command, as a button is.
fn chips(actions: &[PageAction], chars: i32, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 6);
    let lengths: Vec<usize> = actions.iter().map(|action| action.label.chars().count()).collect();
    for line in pages::chip_lines(&lengths, chars.max(10) as usize) {
        let row = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        for at in line {
            let action = &actions[at];
            let chip = match &action.show {
                Some(filter) => {
                    let chip = gtk::Button::with_label(&action.label);
                    chip.set_focus_on_click(false);
                    let (tell, filter) = (tell.clone(), filter.clone());
                    chip.connect_clicked(move |_| tell(Act::Filter(filter.clone())));
                    chip
                }
                None => {
                    let chip = button(action, tell);
                    chip.remove_css_class("act");
                    chip
                }
            };
            chip.add_css_class("abel-fchip");
            if action.on {
                chip.add_css_class("on");
            }
            row.append(&chip);
        }
        whole.append(&row);
    }
    whole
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
fn field(field: &Field, chars: i32, narrow: bool, tell: &Tell) -> gtk::Box {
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
    if field.unset {
        name.append(&badge("DEFAULT", "", "Nothing is set here: the default holds. Change it to set a value of your own."));
    }
    if !field.explain.is_empty() {
        name.append(&badge("?", "help", &field.explain));
    }
    words.append(&name);
    if !field.help.is_empty() {
        words.append(&label(&field.help, "abel-row-note", chars / 2));
    }
    head.append(&words);
    whole.append(&head);
    // Where the control stands: beside the words, or under them where there is little width.
    let place = if narrow {
        let under = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        whole.append(&under);
        under
    } else {
        head.clone()
    };
    // What the control holds now: what the page showed, then every value sent since. (Comparing
    // with what the page showed would swallow a change back to it, made before the page is redrawn.)
    let set = {
        let (tell, id, held) = (tell.clone(), field.id.clone(), std::cell::RefCell::new(if field.unset { Value::Null } else { field.value.clone() }));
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
            place.append(&switch);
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
            place.append(&group);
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
            scale.set_size_request(if narrow { 120 } else { 170 }, -1);
            scale.set_hexpand(narrow);
            scale.set_valign(gtk::Align::Center);
            scale.set_focus_on_click(false);
            let at = field.value.as_f64().unwrap_or(min);
            scale.set_value(at);
            let shown = gtk::Label::new(Some(&if field.unset { "default".to_string() } else { pages::slider_text(field, at, &field.unit) }));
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
            place.append(&scale);
            place.append(&shown);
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
            place.append(&list);
        }
        Control::Meter { highest } => {
            // Under the words, across the tile: a meter wants width.
            whole.append(&crate::meter::build(field, highest, set.clone()));
        }
        Control::Text | Control::Number => {
            let entry = gtk::Entry::new();
            entry.set_widget_name(&format!("{FIELD}{}", field.id)); // found again when the page is redrawn (`typed`)
            entry.set_text(&now);
            entry.set_width_chars(if field.kind == "number" { 8 } else if narrow { 14 } else { 24 });
            entry.set_hexpand(narrow);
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
            place.append(&entry);
            place.append(&apply);
        }
        Control::Secret => place.append(&label(&now, "abel-row-note", 30)), // a key's state, or a kind not known here: shown, not changed
    }
    if field.resets && !field.unset {
        // Handed back: the default holds again. An ordinary change, sent like any other.
        let reset = gtk::Button::with_label("Reset");
        reset.add_css_class("act");
        reset.set_focus_on_click(false);
        reset.set_valign(gtk::Align::Center);
        reset.set_tooltip_text(Some("Back to the default"));
        let (tell, id) = (tell.clone(), field.id.clone());
        reset.connect_clicked(move |_| tell(Act::Set { field: id.clone(), value: Value::String("default".to_string()) }));
        place.append(&reset);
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
        page.append(&field(one, chars, false, tell));
    }
    if block.look == "chips" {
        let all: Vec<PageAction> = block.rows.iter().flat_map(|row| row.actions.clone()).collect();
        page.append(&chips(&all, chars, tell));
    } else {
        for one in &block.rows {
            page.append(&row(one, chars, tell));
        }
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
    match block.look.as_str() {
        "filters" => {
            let all: Vec<PageAction> = block.rows.iter().flat_map(|row| row.actions.clone()).collect();
            return chips(&all, chars, tell).upcast();
        }
        "timeline" => {
            // A day of events: a heading and its lines, on the page itself.
            let day = gtk::Box::new(gtk::Orientation::Vertical, 2);
            day.add_css_class("abel-timeline");
            day.append(&label(&block.title.to_uppercase(), "abel-day", chars));
            for one in &block.rows {
                day.append(&row(one, chars, tell));
            }
            return day.upcast();
        }
        _ => {}
    }
    if matches!(block.look.as_str(), "map" | "chart") {
        // A picture of numbers: the numbers are kept beside it (figures.rs), so they can change without the page being built again.
        crate::figures::set(&block.look, &block.numbers);
        let tile = gtk::Box::new(gtk::Orientation::Vertical, 4);
        tile.add_css_class("abel-tile");
        tile.append(&label(&block.title, "abel-tile-title", chars));
        tile.append(&crate::figures::area(&block.look));
        if !block.help.is_empty() {
            tile.append(&label(&block.help, "abel-tile-help", chars));
        }
        return tile.upcast();
    }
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

fn each(widget: &gtk::Widget, found: &mut Vec<gtk::Widget>) {
    if widget.is::<gtk::Label>() || widget.is::<gtk::ProgressBar>() {
        found.push(widget.clone());
    }
    let mut child = widget.first_child();
    while let Some(one) = child {
        each(&one, found);
        child = one.next_sibling();
    }
}

/// Put what a newly built page says into the page already on screen, when the two have the same
/// shape (the same labels and bars in the same places, each of the same kind): then only the texts
/// change and nothing is drawn anew. False when the shapes differ: the new page has to be shown.
/// For a page that is looked at again every few seconds.
pub fn carried(old: &gtk::Widget, new: &gtk::Widget) -> bool {
    let (mut before, mut after) = (Vec::new(), Vec::new());
    each(old, &mut before);
    each(new, &mut after);
    if before.len() != after.len() || before.iter().zip(&after).any(|(a, b)| a.type_() != b.type_() || a.css_classes() != b.css_classes()) {
        return false;
    }
    for (a, b) in before.iter().zip(&after) {
        if let (Some(a), Some(b)) = (a.downcast_ref::<gtk::Label>(), b.downcast_ref::<gtk::Label>()) {
            if a.label() != b.label() {
                a.set_label(&b.label());
            }
            if a.tooltip_text() != b.tooltip_text() {
                a.set_tooltip_text(b.tooltip_text().as_deref());
            }
        } else if let (Some(a), Some(b)) = (a.downcast_ref::<gtk::ProgressBar>(), b.downcast_ref::<gtk::ProgressBar>()) {
            a.set_fraction(b.fraction());
        }
    }
    true
}

/// The whole page, as rows of tiles on twelve columns (`pages::tile_rows`). `chosen` is the card
/// whose own blocks are shown, `own` are rows the avatar adds itself (her behaviour), `said` the
/// last thing that happened on this page (a command's answer).
#[allow(clippy::too_many_arguments)]
pub fn build(blocks: &[Block], chosen: &str, own: &[Row], said: &str, undo: bool, side_open: bool, chars: i32, open: &dyn Fn(&str) -> bool, tell: &Tell) -> gtk::Box {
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
            let widget = match (shown[at].look.as_str(), shown[at].kind.as_str()) {
                ("bar", _) => bar(shown[at], blocks, side_open, tell),
                (_, "cards") => cards(shown[at], chosen, room, tell),
                _ => tile(shown[at], room, open, tell),
            };
            grid.attach(&widget, column, line as i32, i32::from(span), 1);
            column += i32::from(span);
        }
    }
    whole.append(&grid);
    whole
}

/// The one line above a conversation: what it talks to, a few words about it, what is set, a
/// button for each block that lives in the drawer, and the block's own buttons.
fn bar(block: &Block, all: &[Block], side_open: bool, tell: &Tell) -> gtk::Widget {
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    line.add_css_class("abel-headline");
    let title = gtk::Label::new(Some(&block.title));
    title.add_css_class("abel-bar-title");
    line.append(&title);
    let text = gtk::Label::new(Some(&block.text));
    text.add_css_class("abel-row-note");
    text.set_xalign(0.0);
    text.set_hexpand(true);
    text.set_ellipsize(gtk::pango::EllipsizeMode::End);
    line.append(&text);
    if !block.summary.is_empty() {
        let pill = gtk::Label::new(Some(&block.summary));
        pill.add_css_class("abel-pill");
        pill.set_ellipsize(gtk::pango::EllipsizeMode::End);
        pill.set_max_width_chars(40);
        pill.set_valign(gtk::Align::Center);
        line.append(&pill);
    }
    for side in all.iter().filter(|one| one.look == "side") {
        let open = gtk::Button::with_label(&side.title);
        open.add_css_class("act");
        if side_open {
            open.add_css_class("on");
        }
        open.set_focus_on_click(false);
        open.set_valign(gtk::Align::Center);
        let tell = tell.clone();
        open.connect_clicked(move |_| tell(Act::Side));
        line.append(&open);
    }
    for action in block.rows.iter().flat_map(|row| &row.actions) {
        line.append(&button(action, tell));
    }
    line.upcast()
}

/// What stands in the drawer beside a page while it is open there: the blocks that are for it,
/// each with its settings one under the other. None when the page has no such block.
pub fn side(blocks: &[Block], tell: &Tell) -> Option<gtk::Box> {
    let mut found = blocks.iter().filter(|block| block.look == "side").peekable();
    found.peek()?;
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 4);
    whole.add_css_class("abel-side");
    for block in found {
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let title = label(&block.title, "abel-tile-title", 20);
        title.set_hexpand(true);
        head.append(&title);
        let close = gtk::Button::with_label("Close");
        close.add_css_class("act");
        close.set_focus_on_click(false);
        let told = tell.clone();
        close.connect_clicked(move |_| told(Act::Side));
        head.append(&close);
        whole.append(&head);
        if !block.help.is_empty() {
            whole.append(&label(&block.help, "abel-tile-help", 36));
        }
        for one in &block.fields {
            whole.append(&field(one, 72, true, tell));
        }
    }
    Some(whole)
}

/// A block of cards. As a list: one row per thing (a brain) under its heading; a click on a row
/// that has an id chooses it (`Act::Choose`), and nothing is sent for that. As figures ("stats"):
/// a small tile per figure, side by side.
fn cards(block: &Block, chosen: &str, chars: i32, tell: &Tell) -> gtk::Widget {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 4);
    if block.look == "stats" && !block.title.is_empty() {
        whole.add_css_class("abel-tile"); // figures with a title are a tile; bare ones are tiles each
    }
    if !block.title.is_empty() {
        whole.append(&label(&block.title, "abel-tile-title", chars));
    }
    if !block.help.is_empty() {
        whole.append(&label(&block.help, "abel-tile-help", chars));
    }
    if block.look == "stats" {
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 12);
        line.set_homogeneous(true);
        for card in &block.cards {
            let one = gtk::Box::new(gtk::Orientation::Vertical, 2);
            if block.title.is_empty() {
                one.add_css_class("abel-stat");
            }
            one.append(&label(&card.title.to_uppercase(), "abel-stat-label", 30));
            let figure = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            let big = gtk::Label::new(Some(&card.sub));
            big.add_css_class("abel-stat-figure");
            figure.append(&big);
            if let Some(note) = card.badges.first() {
                let note = gtk::Label::new(Some(note));
                note.add_css_class("abel-row-note");
                note.set_valign(gtk::Align::Baseline);
                figure.append(&note);
            }
            one.append(&figure);
            if let Some(stat) = &card.stat {
                let meter = gtk::ProgressBar::new();
                meter.add_css_class("abel-meter");
                meter.set_fraction(f64::from(stat.percent.min(100)) / 100.0);
                one.append(&meter);
            }
            line.append(&one);
        }
        whole.append(&line);
        return whole.upcast();
    }
    for (group, of) in pages::card_groups(&block.cards) {
        if !group.is_empty() {
            whole.append(&label(&group.to_uppercase(), "abel-day", chars));
        }
        for at in of {
            let card = &block.cards[at];
            let one = gtk::Box::new(gtk::Orientation::Horizontal, 14);
            one.add_css_class("abel-brow");
            one.add_css_class(match card.colour.as_str() {
                "green" => "green",
                "blue" => "blue",
                "red" => "red",
                _ => "plain",
            });
            if !card.id.is_empty() && card.id == chosen {
                one.add_css_class("chosen");
            }
            let fixed = |text: &str, class: &str, width: i32| {
                let label = gtk::Label::new(Some(text));
                label.add_css_class(class);
                label.set_xalign(0.0);
                label.set_width_chars(width);
                label.set_max_width_chars(width);
                label.set_ellipsize(gtk::pango::EllipsizeMode::End);
                label
            };
            one.append(&fixed(if card.current { "IN USE" } else { "" }, "abel-inuse", 7));
            one.append(&fixed(&card.title, "abel-card-title", 16));
            one.append(&fixed(&card.sub, "abel-card-sub", 28));
            let facts = gtk::Label::new(Some(&card.badges.join(" · ")));
            facts.add_css_class("abel-row-note");
            facts.set_xalign(0.0);
            facts.set_hexpand(true);
            facts.set_ellipsize(gtk::pango::EllipsizeMode::End);
            one.append(&facts);
            for action in &card.actions {
                one.append(&button(action, tell));
            }
            if !card.id.is_empty() {
                let click = gtk::GestureClick::new();
                let (tell, id) = (tell.clone(), card.id.clone());
                click.connect_released(move |_, _, _, _| tell(Act::Choose { card: id.clone() }));
                one.add_controller(click);
                one.set_cursor_from_name(Some("pointer"));
            }
            whole.append(&one);
        }
    }
    whole.upcast()
}
