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
    /// Choose a place for this setting in the file window (a folder, or a file).
    Pick { field: String, folder: bool },
}

pub type Tell = Rc<dyn Fn(Act)>;

pub const CSS: &str = "
.abel-tabs { padding: 2px 0 10px 0; }
.abel-tabs button { background: none; border: none; box-shadow: none; border-radius: 0; color: #808897; font-size: 12.5px; padding: 0; margin: 0 11px; min-height: 28px; transition: color 140ms ease; }
.abel-outer .abel-tabs button label { color: inherit; }
.abel-tabs button:hover { color: #b4bac6; }
.abel-tabs button.shown { color: #eceff4; }
.abel-page { padding: 14px 44px 26px 44px; animation: abel-in 160ms ease-out; }
.abel-page.column { padding: 14px 0 26px 0; }
.abel-outer label.abel-page-title { color: #eceff4; font-size: 15px; font-weight: 600; margin-top: 12px; }
.abel-outer label.abel-page-text { color: #b4bac6; font-size: 13px; }
.abel-outer label.abel-page-text.warn, .abel-page-row.warn label.abel-row-text { color: #e9b866; }
.abel-outer label.abel-page-text.dim, .abel-page-row.dim label.abel-row-text { color: #7d8594; }
.abel-page-row { padding: 9px 0; box-shadow: inset 0 1px 0 rgba(255,255,255,0.045); }
.abel-outer label.abel-row-text { color: #dfe3ea; font-size: 13.5px; }
.abel-outer label.abel-row-note { color: #808897; font-size: 12px; }
.abel-page button.act, .abel-side button.act { background-image: none; background-color: rgba(255,255,255,0.045); color: #eceff4; border: none; border-radius: 9px; padding: 0 13px; min-height: 28px; font-size: 12.5px; font-weight: 500; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.10); outline: none; transition: background-color 150ms ease, color 150ms ease, box-shadow 150ms ease; }
.abel-page button.act:active, .abel-side button.act:active { background-color: rgba(255,255,255,0.03); }
.abel-page button.act:focus-visible, .abel-side button.act:focus-visible { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.7), 0 0 0 3px alpha(@abel_accent, 0.18); }
.abel-page button.act:disabled, .abel-side button.act:disabled { opacity: 0.38; }
.abel-page button.act image, .abel-side button.act image { -gtk-icon-size: 14px; margin-right: 6px; }
.abel-page button.act.only image { margin-right: 0; }
.abel-page button.act.only { padding: 0 7px; }
.abel-page button.act.lg { min-height: 38px; padding: 0 18px; font-size: 14px; border-radius: 11px; }
.abel-page button.act.primary, .abel-side button.act.primary { background-color: @abel_accent; color: #04120b; font-weight: 600; box-shadow: 0 0 18px -8px @abel_accent; }
.abel-page button.act.primary:hover, .abel-side button.act.primary:hover { background-color: shade(@abel_accent, 1.14); color: #04120b; box-shadow: 0 0 22px -5px @abel_accent; }
.abel-page button.act.primary:active, .abel-side button.act.primary:active { background-color: shade(@abel_accent, 0.84); box-shadow: none; }
.abel-page button.act.quiet, .abel-side button.act.quiet { background-color: transparent; color: #b4bac6; box-shadow: none; padding: 0 9px; }
.abel-page button.act.quiet:hover, .abel-side button.act.quiet:hover { background-color: rgba(255,255,255,0.06); color: #eceff4; }
.abel-page button.act.danger, .abel-side button.act.danger { background-color: transparent; color: #7d8594; box-shadow: none; padding: 0 9px; }
.abel-page button.act.danger:hover, .abel-side button.act.danger:hover { background-color: alpha(#ff6b6b, 0.13); color: #ff6b6b; }
.abel-page button.act.danger.sure, .abel-side button.act.danger.sure { background-color: alpha(#ff6b6b, 0.18); color: #ff6b6b; box-shadow: inset 0 0 0 1px alpha(#ff6b6b, 0.45); }
.abel-page button.pick { background-image: none; background-color: rgba(255,255,255,0.045); color: #b4bac6; border: none; border-radius: 9px; padding: 3px 12px; min-height: 0; font-size: 12px; box-shadow: none; transition: background-color 140ms ease, color 140ms ease; }
.abel-outer image.abel-asks { color: #c79d57; -gtk-icon-size: 13px; opacity: 0.9; }
.abel-page entry image, .abel-panel entry.abel-filter image { color: #7d8594; -gtk-icon-size: 14px; margin-right: 6px; }
.abel-page entry image:hover { color: @abel_accent; }
.abel-saved image { color: @abel_accent; -gtk-icon-size: 13px; }
.abel-outer .abel-page button.act label, .abel-outer .abel-side button.act label, .abel-outer .abel-page button.pick label, .abel-outer .abel-page button.abel-fchip label, .abel-outer .abel-seg button label, .abel-outer .abel-chip button label, .abel-outer .abel-page dropdown > button label { color: inherit; }
.abel-page button.act:hover, .abel-side button.act:hover { background-color: rgba(255,255,255,0.075); color: #eceff4; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.18); }
.abel-page button.pick:hover { background-color: rgba(255,255,255,0.085); color: #eceff4; }
.abel-page button.sure { color: #e9b866; background-color: alpha(#e9b866, 0.1); }
.abel-page button.pick.on { color: @abel_accent; background-color: alpha(@abel_accent, 0.13); }
.abel-page entry, .abel-side entry, .abel-page textview, .abel-panel entry.abel-filter { background-color: rgba(255,255,255,0.04); color: #eceff4; border: none; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.05); border-radius: 9px; padding: 0 10px; min-height: 30px; font-size: 13px; outline: none; transition: box-shadow 160ms ease; }
.abel-page entry:focus-within, .abel-side entry:focus-within, .abel-panel entry.abel-filter:focus-within { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.5), 0 0 14px -6px @abel_accent; }
.abel-page textview text { background: none; color: #eceff4; }
.abel-page entry.bad { box-shadow: inset 0 0 0 1px alpha(#e9b866, 0.7); }
.abel-page dropdown > button { background-image: none; background-color: rgba(255,255,255,0.045); color: #b4bac6; border: none; border-radius: 9px; padding: 2px 10px; min-height: 0; font-size: 12px; box-shadow: none; }
.abel-fold { padding: 0; }
.abel-tile { background: none; border: none; padding: 0; }
.abel-outer label.abel-tile-title { color: #eceff4; font-size: 15px; font-weight: 600; margin-bottom: 2px; }
.abel-outer label.abel-tile-help { color: #808897; font-size: 12.5px; margin-bottom: 6px; }
.abel-tile .abel-page-row { padding: 9px 0; }
.abel-field { padding: 11px 0; box-shadow: inset 0 1px 0 rgba(255,255,255,0.045); }
.abel-tile > box > .abel-field:first-child, .abel-tile > box > .abel-page-row:first-child { box-shadow: none; }
.abel-outer label.abel-badge { font-size: 11px; color: #808897; }
.abel-outer label.abel-badge.amber { color: #c79d57; }
.abel-outer label.abel-badge.accent { color: @abel_accent; }
.abel-outer label.abel-badge.help { font-size: 10px; font-weight: 600; color: #808897; border-radius: 999px; min-width: 15px; min-height: 15px; padding: 0; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.12); transition: color 140ms ease, box-shadow 140ms ease; }
.abel-outer label.abel-badge.help:hover { color: @abel_accent; box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.45); }
.abel-seg { background-color: rgba(255,255,255,0.035); border: none; border-radius: 10px; padding: 3px; }
.abel-seg button { background: none; border: none; box-shadow: none; border-radius: 7px; color: #7d8594; font-size: 12.5px; padding: 3px 12px; min-height: 0; transition: background-color 150ms, color 150ms; }
.abel-seg button:hover { color: #eceff4; }
.abel-seg button.on { background-color: alpha(@abel_accent, 0.15); color: @abel_accent; }
.abel-page button.abel-pick { background-image: none; background-color: rgba(255,255,255,0.03); border: none; border-radius: 12px; padding: 10px 13px; box-shadow: none; transition: box-shadow 180ms, background-color 180ms; }
.abel-page button.abel-pick:hover { background-color: rgba(255,255,255,0.055); }
.abel-page button.abel-pick.on { background-color: alpha(@abel_accent, 0.1); box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.45), 0 0 22px -10px @abel_accent; }
.abel-outer label.abel-pick-title { color: #eceff4; font-size: 13.5px; font-weight: 600; }
.abel-outer label.abel-row-note.out { color: #c79d57; }
.abel-page switch, .abel-side switch { background-color: rgba(255,255,255,0.1); border: none; border-radius: 999px; min-width: 36px; min-height: 20px; transition: background-color 180ms; }
.abel-page switch:checked, .abel-side switch:checked { background-color: alpha(@abel_accent, 0.42); box-shadow: 0 0 14px -5px @abel_accent; }
.abel-page switch image, .abel-side switch image { color: transparent; }
.abel-page switch slider, .abel-side switch slider { background-color: #8b93a3; border: none; box-shadow: none; border-radius: 999px; min-width: 16px; min-height: 16px; margin: 2px; }
.abel-page switch:checked slider, .abel-side switch:checked slider { background-color: #f2f5f9; }
.abel-page scale, .abel-side scale { padding: 6px 0; min-height: 0; }
.abel-page scale trough, .abel-side scale trough { background-color: rgba(255,255,255,0.09); border: none; border-radius: 2px; min-height: 3px; }
.abel-page scale highlight, .abel-side scale highlight { background-color: @abel_accent; border: none; border-radius: 2px; min-width: 3px; min-height: 3px; }
.abel-page scale slider, .abel-side scale slider { background-color: #f2f5f9; border: none; box-shadow: 0 0 0 3px alpha(@abel_accent, 0.28); border-radius: 999px; min-width: 11px; min-height: 11px; margin: -4px; }
.abel-outer label.abel-slider-value { color: #b4bac6; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 12px; }
.abel-page scale.abel-meter-mark { padding: 11px 0; }
.abel-page scale.abel-meter-mark trough, .abel-page scale.abel-meter-mark highlight { background: none; }
.abel-page scale.abel-meter-mark slider { background-color: #f2f5f9; border: none; box-shadow: none; border-radius: 3px; min-width: 4px; min-height: 20px; margin: -9px -3px; }
.abel-meter-level { color: @abel_accent; }
.abel-saved { background-color: alpha(@abel_accent, 0.08); border: none; border-radius: 10px; padding: 4px 12px; }
.abel-brow { background-color: transparent; border: none; border-radius: 11px; padding: 9px 12px; margin: 0 -12px; transition: background-color 150ms; }
.abel-brow:hover { background-color: rgba(255,255,255,0.035); }
.abel-brow.chosen { background-color: rgba(255,255,255,0.05); }
.abel-brow.green.chosen { box-shadow: inset 2px 0 0 #4df28c; }
.abel-brow.blue.chosen { box-shadow: inset 2px 0 0 #4d9eff; }
.abel-brow.red.chosen { box-shadow: inset 2px 0 0 #ff4d57; }
.abel-brow.plain.chosen { box-shadow: inset 2px 0 0 #7d8594; }
.abel-outer label.abel-inuse { font-size: 11px; }
.abel-outer .abel-brow.green label.abel-inuse { color: #4df28c; }
.abel-outer .abel-brow.blue label.abel-inuse { color: #4d9eff; }
.abel-outer .abel-brow.red label.abel-inuse { color: #ff4d57; }
.abel-outer label.abel-card-title { color: #eceff4; font-size: 13.5px; font-weight: 600; }
.abel-outer label.abel-card-sub { color: #7d8594; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 12px; }
.abel-outer label.abel-day { color: #7d8594; font-size: 12px; font-weight: 600; margin-top: 10px; margin-bottom: 2px; }
.abel-stat { background-color: rgba(255,255,255,0.028); border: none; border-radius: 14px; padding: 13px 16px; }
.abel-outer label.abel-stat-label { color: #7d8594; font-size: 12px; }
.abel-outer label.abel-stat-figure { color: #eceff4; font-size: 22px; font-weight: 600; }
.abel-page progressbar.abel-meter { margin-top: 6px; }
.abel-page progressbar.abel-meter trough { background-color: rgba(255,255,255,0.09); border: none; border-radius: 2px; min-height: 3px; }
.abel-page progressbar.abel-meter progress { background-color: @abel_accent; border: none; border-radius: 2px; min-height: 3px; }
.abel-page button.abel-fchip, .abel-studio button.abel-fchip { background-image: none; background-color: rgba(255,255,255,0.04); color: #7d8594; border: none; border-radius: 999px; padding: 3px 13px; min-height: 0; font-size: 12.5px; box-shadow: none; transition: background-color 140ms ease, color 140ms ease; }
.abel-page button.abel-fchip:hover { color: #eceff4; }
.abel-page button.abel-fchip.on { color: @abel_accent; background-color: alpha(@abel_accent, 0.14); }
.abel-timeline .abel-page-row { padding: 6px 10px; margin: 0 -10px; box-shadow: none; border-radius: 9px; }
.abel-timeline .abel-page-row:hover { background-color: rgba(255,255,255,0.035); }
.abel-outer label.abel-row-when { color: #808897; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 11.5px; }
.abel-outer label.abel-row-result { color: #7d8594; font-size: 12px; }
.abel-outer .abel-page-row.warn label.abel-row-result { color: #e9b866; }
.abel-outer label.abel-row-more { color: #7d8594; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 11.5px; padding: 2px 0 2px 0; }
.abel-outer label.abel-mark { font-size: 9px; }
.abel-outer label.abel-mark.green { color: #4df28c; }
.abel-outer label.abel-mark.blue { color: #4d9eff; }
.abel-outer label.abel-mark.violet { color: #b48cff; }
.abel-outer label.abel-mark.white { color: #eceff4; }
.abel-outer label.abel-mark.amber { color: #e9b866; }
.abel-outer label.abel-mark.off { color: #808897; }
.abel-outer .abel-page label.abel-key { color: #b4bac6; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 11px; background-color: rgba(255,255,255,0.06); border: none; border-radius: 6px; padding: 1px 7px; }
.abel-headline { padding: 2px 0 12px 0; box-shadow: inset 0 -1px 0 rgba(255,255,255,0.045); }
.abel-outer label.abel-bar-title { color: #eceff4; font-size: 14px; font-weight: 600; }
.abel-outer label.abel-pill { color: #7d8594; font-size: 12px; background-color: rgba(255,255,255,0.04); border: none; border-radius: 999px; padding: 1px 10px; }
.abel-page button.act.on { color: @abel_accent; background-color: alpha(@abel_accent, 0.14); }
.abel-side { padding: 4px 4px 8px 4px; }
.abel-side .abel-field { padding: 10px 0; }
.abel-chips { padding: 0; }
.abel-chips flowboxchild { padding: 0; min-width: 0; }
.abel-chip { background-color: rgba(255,255,255,0.05); border: none; border-radius: 8px; padding: 2px 2px 2px 10px; }
.abel-chip label { color: #dfe3ea; font-size: 12.5px; }
.abel-chip button { background: none; border: none; box-shadow: none; color: #808897; padding: 0 6px; min-height: 0; min-width: 0; }
.abel-chip button { border-radius: 5px; transition: background-color 140ms ease, color 140ms ease; }
.abel-chip button:hover { color: #ff6b6b; background-color: alpha(#ff6b6b, 0.16); }
.abel-page entry.abel-chip-add { border-radius: 999px; min-height: 22px; font-size: 12.5px; padding: 0 11px; }
.abel-fold > title { color: #7d8594; }
.abel-outer label.abel-fold-title { color: #eceff4; font-size: 15px; font-weight: 600; }
.abel-outer label.abel-page-said { color: @abel_accent; font-size: 12.5px; padding: 3px 0; }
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

/// A button's face: a picture (when it has one) and its words.
fn dress(button: &gtk::Button, words: &str, icon: Option<&str>) {
    let face = gtk::Box::new(gtk::Orientation::Horizontal, 0);
    face.set_halign(gtk::Align::Center);
    if let Some(icon) = icon {
        face.append(&gtk::Image::from_icon_name(icon));
    }
    if words.is_empty() {
        button.add_css_class("only");
    } else {
        button.remove_css_class("only");
        face.append(&gtk::Label::new(Some(words)));
    }
    button.set_child(Some(&face));
}

/// One of the window's buttons: its kind as a class (`pages::Kind`), its picture, its words.
pub fn plain_button(words: &str, kind: pages::Kind, icon: Option<&str>) -> gtk::Button {
    let button = gtk::Button::new();
    button.add_css_class("act");
    button.add_css_class(kind.class());
    button.set_focus_on_click(false);
    button.set_valign(gtk::Align::Center);
    dress(&button, words, icon);
    button
}

pub fn button(action: &PageAction, tell: &Tell) -> gtk::Button {
    let button = plain_button(&action.label, pages::kind_of(action), pages::icon_of(action));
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
            dress(button, "Sure?", None);
            let (weak, was) = (button.downgrade(), action.clone());
            glib::timeout_add_local_once(Duration::from_secs(3), move || {
                if let Some(button) = weak.upgrade() {
                    button.remove_css_class("sure");
                    dress(&button, &was.label, pages::icon_of(&was));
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
fn field(field: &Field, group: &str, chars: i32, narrow: bool, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 6);
    whole.add_css_class("abel-field");
    whole.set_widget_name(&format!("{ROW}{}", field.id)); // so the palette can bring it into view
    let head = gtk::Box::new(gtk::Orientation::Horizontal, 12);
    let words = gtk::Box::new(gtk::Orientation::Vertical, 1);
    words.set_hexpand(true);
    words.set_valign(gtk::Align::Center);
    let name = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    if !field.label.trim().eq_ignore_ascii_case(group.trim()) {
        name.append(&label(&field.label, "abel-row-text", chars / 2)); // a setting named like its group does not say the name twice
    }
    for one in &field.badges {
        match one.as_str() {
            "asks_first" => {
                // A small shield, not words on every row: what it means is said under the pointer.
                let shield = gtk::Image::from_icon_name("security-medium-symbolic");
                shield.add_css_class("abel-asks");
                shield.set_valign(gtk::Align::Center);
                shield.set_tooltip_text(Some(if field.asks.is_empty() { "A change here asks first." } else { &field.asks }));
                name.append(&shield);
            }
            "restart" => name.append(&badge("after a restart", "", "Takes effect when the voice service restarts.")),
            _ => {}
        }
    }
    if field.unset {
        name.append(&badge("default", "", "Nothing is set here: the default holds. Change it to set a value of your own."));
    }
    // One short line under the name; whatever is longer waits behind the "?".
    let (line, more) = pages::short_help(&field.help, &field.explain, pages::HELP_LINE);
    if !more.is_empty() {
        name.append(&badge("?", "help", &more));
    }
    words.append(&name);
    if !line.is_empty() {
        words.append(&label(&line, "abel-row-note", chars * 6 / 10));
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
                entry.remove_css_class(UNSENT);
                if typed(entry.text().as_str()) { entry.remove_css_class("bad") } else { entry.add_css_class("bad") }
            });
            let on_enter = apply_it.clone();
            entry.connect_activate(move |entry| on_enter(entry));
            // What is typed and not sent is marked on the field itself, so that leaving the page can send it
            // (`settle`). A change that asks first is never sent that way: it says "Not saved" and keeps the text.
            let asks = !pages::saves_itself(field);
            let mark = gtk::Label::new(Some("Not saved"));
            mark.add_css_class("abel-badge");
            mark.add_css_class("amber");
            mark.set_tooltip_text(Some("A change here asks first: press Enter, or the button, to ask."));
            mark.set_visible(false);
            if asks {
                entry.add_css_class(ASKS);
                place.append(&mark);
            }
            let shown = now.clone();
            entry.connect_changed(move |entry| {
                let unsent = entry.text().as_str() != shown;
                if unsent { entry.add_css_class(UNSENT) } else { entry.remove_css_class(UNSENT) }
                mark.set_visible(asks && unsent);
            });
            let place_of = field.choose == "folder" || field.choose == "file";
            if place_of {
                // One control for a place on this machine: its folder picture opens the file window, or the path is typed.
                entry.set_icon_from_icon_name(gtk::EntryIconPosition::Primary, Some("folder-symbolic"));
                entry.set_icon_tooltip_text(gtk::EntryIconPosition::Primary, Some("Choose it in the file window"));
                let (tell, id, folder) = (tell.clone(), field.id.clone(), field.choose == "folder");
                entry.connect_icon_press(move |_, _| tell(Act::Pick { field: id.clone(), folder }));
            }
            place.append(&entry);
            if pages::saves_itself(field) {
                // Sent on Enter, and when the field is left with something new in it: no button beside it.
                // (Looked at a moment later: a field that went away with its page is not sent.)
                let (was, focus) = (Rc::new(std::cell::RefCell::new(now.clone())), gtk::EventControllerFocus::new());
                let (from, apply) = (entry.downgrade(), apply_it.clone());
                focus.connect_leave(move |_| {
                    let (from, apply, was) = (from.clone(), apply.clone(), was.clone());
                    glib::idle_add_local_once(move || {
                        let Some(entry) = from.upgrade() else { return };
                        if entry.is_mapped() && entry.text().as_str() != was.borrow().as_str() {
                            was.replace(entry.text().to_string());
                            apply(&entry);
                        }
                    });
                });
                entry.add_controller(focus);
            } else if !place_of {
                // A change that asks first is sent only on purpose: Enter, or this button.
                let ask = plain_button("Ask to change", pages::Kind::Secondary, None);
                let from = entry.downgrade();
                ask.connect_clicked(move |_| {
                    if let Some(entry) = from.upgrade() {
                        apply_it(&entry);
                    }
                });
                place.append(&ask);
            }
        }
        Control::Secret => place.append(&label(&now, "abel-row-note", 30)), // a key's state, or a kind not known here: shown, not changed
    }
    if field.resets && !field.unset {
        // Handed back: the default holds again. An ordinary change, sent like any other.
        let reset = plain_button("Reset", pages::Kind::Quiet, None);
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
/// A setting's whole row is named by this and its id.
pub const ROW: &str = "row:";

/// How wide a page of settings is: one column to read down.
pub const COLUMN: i32 = 720;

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

/// A field whose text was typed and not sent yet; and one whose change asks first.
const UNSENT: &str = "unsent";
const ASKS: &str = "asks";

/// Before a page goes away (another page, a smaller or closed window): every typed field that saves
/// itself is sent, exactly as when it is left. A field that asks first is not: its text is returned,
/// to be put back with its "Not saved" mark when the page is shown again.
pub fn settle(root: &impl IsA<gtk::Widget>) -> Vec<(String, String)> {
    let mut found = Vec::new();
    text_fields(root.as_ref(), &mut found);
    let mut kept = Vec::new();
    for (id, widget) in found {
        let Some(entry) = widget.downcast_ref::<gtk::Entry>() else { continue };
        if !entry.has_css_class(UNSENT) {
            continue;
        }
        if entry.has_css_class(ASKS) {
            kept.push((id, entry.text().to_string()));
        } else {
            entry.emit_activate();
        }
    }
    kept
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
        page.append(&field(one, &block.title, chars, false, tell));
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
        let add = plain_button(&entry.label, pages::kind_of(&entry), pages::icon_of(&entry));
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

/// A group's heading: its title, and its help as one short line, or behind a "?" when it is longer.
fn heading(into: &gtk::Box, title: &str, help: &str, chars: i32) {
    let (line, more) = pages::short_help(help, "", 2 * pages::HELP_LINE);
    if !title.is_empty() {
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        head.append(&label(title, "abel-tile-title", chars));
        if !more.is_empty() {
            head.append(&badge("?", "help", &more));
        }
        into.append(&head);
    } else if !more.is_empty() {
        into.append(&label(&more, "abel-tile-help", chars)); // no title to hang a "?" on: said in full
    }
    if !line.is_empty() {
        into.append(&label(&line, "abel-tile-help", chars));
    }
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
            day.append(&label(&block.title, "abel-day", chars));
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
    heading(&tile, &block.title, &block.help, chars);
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
#[allow(clippy::too_many_arguments)]
pub fn build(blocks: &[Block], chosen: &str, own: &[Row], said: &str, undo: bool, side_open: bool, column: bool, chars: i32, open: &dyn Fn(&str) -> bool, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 8);
    whole.add_css_class("abel-page");
    if !said.is_empty() {
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let words = label(said, "abel-page-said", chars - 12);
        line.append(&words);
        if undo {
            line.add_css_class("abel-saved");
            line.prepend(&gtk::Image::from_icon_name("object-select-symbolic"));
            let back = plain_button("Undo", pages::Kind::Quiet, Some("edit-undo-symbolic"));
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
    grid.set_column_spacing(44);
    grid.set_row_spacing(30);
    if column {
        whole.add_css_class("column"); // its side margins are set by the window, which knows its width
    }
    for (line, row) in pages::tile_rows(&layouts, column).into_iter().enumerate() {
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
        let open = plain_button(&side.title, pages::Kind::Secondary, None);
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
        let close = plain_button("Close", pages::Kind::Quiet, None);
        close.set_focus_on_click(false);
        let told = tell.clone();
        close.connect_clicked(move |_| told(Act::Side));
        head.append(&close);
        whole.append(&head);
        if !block.help.is_empty() {
            whole.append(&label(&block.help, "abel-tile-help", 36));
        }
        for one in &block.fields {
            whole.append(&field(one, "", 72, true, tell));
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
    heading(&whole, &block.title, &block.help, chars);
    if block.look == "stats" {
        let line = gtk::Grid::new();
        line.set_column_homogeneous(true);
        line.set_column_spacing(12);
        line.set_row_spacing(12);
        let across = if chars < 110 { 2 } else { block.cards.len().max(1) as i32 };
        for (at, card) in (0..).zip(&block.cards) {
            let one = gtk::Box::new(gtk::Orientation::Vertical, 2);
            if block.title.is_empty() {
                one.add_css_class("abel-stat");
            }
            one.append(&label(&card.title, "abel-stat-label", 30));
            let figure = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            let big = gtk::Label::new(Some(&card.sub));
            big.add_css_class("abel-stat-figure");
            figure.append(&big);
            if let Some(note) = card.badges.first() {
                let note = gtk::Label::new(Some(note));
                note.add_css_class("abel-row-note");
                note.set_valign(gtk::Align::Baseline);
                note.set_tooltip_text(Some(&note.text()));
                note.set_ellipsize(gtk::pango::EllipsizeMode::End);
                figure.append(&note);
            }
            one.append(&figure);
            if let Some(stat) = &card.stat {
                let meter = gtk::ProgressBar::new();
                meter.add_css_class("abel-meter");
                meter.set_fraction(f64::from(stat.percent.min(100)) / 100.0);
                one.append(&meter);
            }
            line.attach(&one, at % across, at / across, 1, 1);
        }
        whole.append(&line);
        return whole.upcast();
    }
    for (group, of) in pages::card_groups(&block.cards) {
        if !group.is_empty() {
            whole.append(&label(&group, "abel-day", chars));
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
            one.append(&fixed(if card.current { "in use" } else { "" }, "abel-inuse", 7));
            one.append(&fixed(&card.title, "abel-card-title", 16));
            one.append(&fixed(&card.sub, "abel-card-sub", 28));
            let facts = gtk::Label::new(Some(&card.badges.join("   ")));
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
