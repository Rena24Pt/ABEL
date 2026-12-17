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
use crate::protocol::{Block, Card, Field, PageAction, Row};

/// What the user did on a page.
#[derive(Debug, Clone, PartialEq)]
pub enum Act {
    /// Send this command line, as if typed.
    Run(String),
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
.abel-page { padding: 22px 0 36px 0; animation: abel-in 160ms ease-out; }
.abel-outer label.abel-page-title { color: #eceff4; font-size: 15px; font-weight: 600; margin-top: 12px; }
.abel-outer label.abel-page-text { color: #b4bac6; font-size: 13px; }
.abel-outer label.abel-page-text.warn, .abel-page-row.warn label.abel-row-text { color: #e9b866; }
.abel-outer label.abel-page-text.dim, .abel-page-row.dim label.abel-row-text { color: #8c94a3; }
.abel-group { background-color: #10141b; border-radius: 13px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.07); margin-top: 8px; }
.abel-group > .abel-page-row, .abel-group > .abel-field, .abel-group > .abel-brow-line { border-top: 1px solid rgba(255,255,255,0.07); }
.abel-group > .abel-page-row:first-child, .abel-group > .abel-field:first-child, .abel-group > .abel-brow-line:first-child { border-top-color: transparent; }
.abel-page-row, .abel-field { padding: 11px 16px; }
.abel-group > .abel-chips-row { padding: 13px 16px; }
button.abel-press { background: none; border: none; box-shadow: none; border-radius: 13px; padding: 10px 6px 10px 16px; min-height: 30px; color: #eceff4; outline: none; }
button.abel-press:hover { background-color: rgba(255,255,255,0.03); }
button.abel-press:focus-visible { box-shadow: inset 0 0 0 2px alpha(@abel_accent, 0.7); }
.abel-page-row.pressed { padding: 0 8px 0 0; }
.abel-page .abel-icon, .abel-index .abel-icon { color: #8c94a3; }
.abel-page button.act .abel-icon, .abel-side button.act .abel-icon, .abel-index button.act .abel-icon { color: inherit; }
.abel-event-icon { background-color: #1a1f28; border-radius: 8px; min-width: 28px; min-height: 28px; }
.abel-event-icon .abel-icon { color: #b4bac6; }
.abel-event-icon.green .abel-icon { color: @abel_accent; }
.abel-event-icon.bad .abel-icon { color: #ff9d95; }
.abel-outer label.abel-row-text { color: #dfe3ea; font-size: 13.5px; }
.abel-outer label.abel-row-note { color: #8c94a3; font-size: 12px; }
.abel-page button.act, .abel-side button.act, .abel-index button.act { background-image: none; background-color: rgba(255,255,255,0.045); color: #eceff4; border: none; border-radius: 9px; padding: 0 13px; min-height: 28px; font-size: 12.5px; font-weight: 500; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.10); outline: none; transition: background-color 150ms ease, color 150ms ease, box-shadow 150ms ease; }
.abel-page button.act:active, .abel-side button.act:active, .abel-index button.act:active { background-color: rgba(255,255,255,0.03); }
.abel-page button.act:focus-visible, .abel-side button.act:focus-visible, .abel-index button.act:focus-visible { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.7), 0 0 0 3px alpha(@abel_accent, 0.18); }
.abel-page button.act:disabled, .abel-side button.act:disabled, .abel-index button.act:disabled { opacity: 0.38; }
.abel-page button.act.only { padding: 0 7px; }
.abel-page button.act.lg { min-height: 38px; padding: 0 18px; font-size: 14px; border-radius: 11px; }
.abel-page button.act.primary, .abel-side button.act.primary, .abel-index button.act.primary { background-color: @abel_accent; color: #04120b; font-weight: 600; box-shadow: 0 0 18px -8px @abel_accent; }
.abel-page button.act.primary:hover, .abel-side button.act.primary:hover, .abel-index button.act.primary:hover { background-color: shade(@abel_accent, 1.14); color: #04120b; box-shadow: 0 0 22px -5px @abel_accent; }
.abel-page button.act.primary:active, .abel-side button.act.primary:active, .abel-index button.act.primary:active { background-color: shade(@abel_accent, 0.84); box-shadow: none; }
.abel-page button.act.quiet, .abel-side button.act.quiet, .abel-index button.act.quiet { background-color: transparent; color: #b4bac6; box-shadow: none; padding: 0 9px; }
.abel-page button.act.quiet:hover, .abel-side button.act.quiet:hover, .abel-index button.act.quiet:hover { background-color: rgba(255,255,255,0.06); color: #eceff4; }
.abel-page button.act.danger, .abel-side button.act.danger, .abel-index button.act.danger { background-color: transparent; color: #8c94a3; box-shadow: none; padding: 0 9px; }
.abel-page button.act.danger:hover, .abel-side button.act.danger:hover, .abel-index button.act.danger:hover { background-color: alpha(#ff6b6b, 0.13); color: #ff6b6b; }
.abel-page button.act.danger.sure, .abel-side button.act.danger.sure, .abel-index button.act.danger.sure { background-color: alpha(#ff6b6b, 0.18); color: #ff6b6b; box-shadow: inset 0 0 0 1px alpha(#ff6b6b, 0.45); }
.abel-page button.pick { background-image: none; background-color: rgba(255,255,255,0.045); color: #b4bac6; border: none; border-radius: 9px; padding: 3px 12px; min-height: 0; font-size: 12px; box-shadow: none; transition: background-color 140ms ease, color 140ms ease; }
.abel-page .abel-icon.abel-asks, .abel-side .abel-icon.abel-asks { color: #f0bd6a; }
.abel-page entry image, .abel-panel entry.abel-filter image { color: #8c94a3; -gtk-icon-size: 14px; margin-right: 6px; }
.abel-page entry image:hover { color: @abel_accent; }
.abel-saved .abel-icon { color: @abel_accent; }
.abel-outer .abel-page button.act label, .abel-outer .abel-side button.act label, .abel-outer .abel-index button.act label, .abel-outer .abel-page button.pick label, .abel-outer .abel-page button.abel-fchip label, .abel-outer .abel-seg button label, .abel-outer .abel-chip button label, .abel-outer .abel-page dropdown > button label { color: inherit; }
.abel-page button.act:hover, .abel-side button.act:hover, .abel-index button.act:hover { background-color: rgba(255,255,255,0.075); color: #eceff4; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.18); }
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
.abel-outer label.abel-tile-help { color: #8c94a3; font-size: 12.5px; margin-bottom: 6px; }
.abel-outer label.abel-badge { font-size: 11px; color: #8c94a3; }
.abel-outer label.abel-badge.amber { color: #c79d57; }
.abel-outer label.abel-badge.accent { color: @abel_accent; }
.abel-outer label.abel-badge.help { font-size: 10px; font-weight: 600; color: #8c94a3; border-radius: 999px; min-width: 15px; min-height: 15px; padding: 0; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.12); transition: color 140ms ease, box-shadow 140ms ease; }
.abel-outer label.abel-badge.help:hover { color: @abel_accent; box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.45); }
.abel-seg { background-color: rgba(255,255,255,0.035); border: none; border-radius: 10px; padding: 3px; }
.abel-seg button { background: none; border: none; box-shadow: none; border-radius: 7px; color: #8c94a3; font-size: 12.5px; padding: 3px 12px; min-height: 0; transition: background-color 150ms, color 150ms; }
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
button.abel-brow { background: none; border: none; box-shadow: none; border-radius: 10px; padding: 8px 11px; min-height: 30px; color: #b4bac6; outline: none; }
button.abel-brow:hover { background-color: #10141b; }
.abel-group button.abel-brow { border-radius: 13px; padding: 9px 16px; }
.abel-group button.abel-brow:hover { background-color: rgba(255,255,255,0.03); }
button.abel-brow.chosen { background-color: #1a1f28; }
button.abel-brow:focus-visible { box-shadow: inset 0 0 0 2px alpha(@abel_accent, 0.7); }
.abel-page .abel-icon.abel-brain-dot, .abel-index .abel-icon.abel-brain-dot { color: #8c94a3; }
.abel-outer .abel-icon.abel-brain-dot.green { color: #4df28c; }
.abel-outer .abel-icon.abel-brain-dot.blue { color: #6cb6ff; }
.abel-outer .abel-icon.abel-brain-dot.red { color: #ff7d74; }
.abel-outer label.abel-inuse { font-size: 12px; color: @abel_accent; background-color: alpha(@abel_accent, 0.12); border-radius: 6px; padding: 1px 8px; }
.abel-outer label.abel-headname { font-size: 19px; font-weight: 600; }
.abel-index { background-color: #07090c; box-shadow: inset -1px 0 0 rgba(255,255,255,0.07); padding: 16px 12px 16px 12px; }
.abel-index label.abel-day { margin-left: 11px; }
.abel-outer label.abel-card-title { color: #eceff4; font-size: 13.5px; font-weight: 600; }
.abel-outer label.abel-card-sub { color: #8c94a3; font-size: 12.5px; }
.abel-outer label.abel-day { color: #8c94a3; font-size: 12.5px; font-weight: 600; margin-top: 10px; margin-bottom: 3px; }
.abel-stat { padding: 13px 16px; border-left: 1px solid transparent; border-top: 1px solid transparent; }
.abel-stat.beside { border-left-color: rgba(255,255,255,0.07); }
.abel-stat.below { border-top-color: rgba(255,255,255,0.07); }
.abel-outer label.abel-stat-label { color: #8c94a3; font-size: 12px; }
.abel-outer label.abel-stat-figure { color: #eceff4; font-size: 19px; font-weight: 600; }
.abel-page progressbar.abel-meter { margin-top: 6px; }
.abel-page progressbar.abel-meter trough { background-color: rgba(255,255,255,0.09); border: none; border-radius: 2px; min-height: 3px; }
.abel-page progressbar.abel-meter progress { background-color: @abel_accent; border: none; border-radius: 2px; min-height: 3px; }
.abel-page button.abel-fchip, .abel-studio button.abel-fchip { background-image: none; background-color: rgba(255,255,255,0.04); color: #8c94a3; border: none; border-radius: 999px; padding: 3px 13px; min-height: 0; font-size: 12.5px; box-shadow: none; transition: background-color 140ms ease, color 140ms ease; }
.abel-page button.abel-fchip:hover { color: #eceff4; }
.abel-page button.abel-fchip.on { color: @abel_accent; background-color: alpha(@abel_accent, 0.14); }
.abel-timeline .abel-page-row { padding: 8px 14px; }
.abel-timeline .abel-page-row:hover { background-color: rgba(255,255,255,0.02); }
.abel-outer label.abel-row-when { color: #8c94a3; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 11.5px; }
.abel-outer label.abel-row-result { color: #8c94a3; font-size: 12px; }
.abel-outer .abel-timeline .abel-page-row.warn label.abel-row-text { color: #eceff4; }
.abel-outer .abel-page-row.warn label.abel-row-result { color: #ff9d95; }
.abel-outer label.abel-row-more { color: #8c94a3; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 11.5px; padding: 2px 0 2px 0; }
.abel-outer label.abel-mark { font-size: 9px; }
.abel-outer label.abel-mark.green { color: #4df28c; }
.abel-outer label.abel-mark.blue { color: #4d9eff; }
.abel-outer label.abel-mark.violet { color: #b48cff; }
.abel-outer label.abel-mark.white { color: #eceff4; }
.abel-outer label.abel-mark.amber { color: #ff9d95; }
.abel-outer label.abel-mark.off { color: #8c94a3; }
.abel-outer .abel-page label.abel-key { color: #b4bac6; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 11px; background-color: rgba(255,255,255,0.06); border: none; border-radius: 6px; padding: 1px 7px; }
.abel-headline { padding: 2px 0 12px 0; box-shadow: inset 0 -1px 0 rgba(255,255,255,0.045); }
.abel-outer label.abel-bar-title { color: #eceff4; font-size: 14px; font-weight: 600; }
.abel-outer label.abel-pill { color: #8c94a3; font-size: 12px; background-color: rgba(255,255,255,0.04); border: none; border-radius: 999px; padding: 1px 10px; }
.abel-page button.act.on { color: @abel_accent; background-color: alpha(@abel_accent, 0.14); }
.abel-side { padding: 4px 4px 8px 4px; }
.abel-side .abel-field { padding: 10px 0; }
.abel-chips { padding: 0; }
.abel-chips flowboxchild { padding: 0; min-width: 0; }
.abel-chip { background-color: rgba(255,255,255,0.05); border: none; border-radius: 8px; padding: 2px 2px 2px 10px; }
.abel-chip label { color: #dfe3ea; font-size: 12.5px; }
.abel-chip button { background: none; border: none; box-shadow: none; color: #8c94a3; padding: 0 6px; min-height: 0; min-width: 0; }
.abel-chip button { border-radius: 5px; transition: background-color 140ms ease, color 140ms ease; }
.abel-chip button:hover { color: #ff6b6b; background-color: alpha(#ff6b6b, 0.16); }
.abel-page entry.abel-chip-add { border-radius: 999px; min-height: 22px; font-size: 12.5px; padding: 0 11px; }
.abel-fold > title { color: #8c94a3; }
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
    let face = gtk::Box::new(gtk::Orientation::Horizontal, 7);
    face.set_halign(gtk::Align::Center);
    if let Some(icon) = icon {
        face.append(&if crate::icons::known(icon) { crate::icons::icon(icon, 15).upcast::<gtk::Widget>() } else { gtk::Image::from_icon_name(icon).upcast() });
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
            return ask_for(button, &action, &tell); // it needs something typed after it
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

/// The rest of a command, typed beside the button that begins it.
fn ask_for(over: &impl IsA<gtk::Widget>, action: &PageAction, tell: &Tell) {
    let (action, tell) = (action.clone(), tell.clone());
    crate::menu::ask(over, &action.label.clone(), move |typed| {
        if let Some(line) = pages::line_for(&action, typed) {
            tell(Act::Run(line));
        }
    });
}

/// Actions as a menu, at a button or where the right button was pressed.
fn menu_of(over: &gtk::Widget, at: Option<(f64, f64)>, actions: &[PageAction], tell: &Tell) {
    let mut items = Vec::new();
    for action in actions {
        let danger = pages::kind_of(action) == pages::Kind::Danger;
        if danger && !items.is_empty() {
            items.push(crate::menu::Item::Line);
        }
        let icon = match pages::icon_of(action) {
            Some(icon) => icon,
            None if action.label.starts_with("Move") => "folder",
            None => "pen",
        };
        let (of, tell, over) = (action.clone(), tell.clone(), over.downgrade());
        let mut entry = crate::menu::one(icon, action.label.clone(), move || {
            if !of.run.ends_with(' ') {
                return tell(Act::Run(of.run.clone()));
            }
            let (over, of, tell) = (over.clone(), of.clone(), tell.clone());
            // Once the menu has gone: two of them at once on one widget would close each other.
            glib::idle_add_local_once(move || {
                if let Some(over) = over.upgrade() {
                    ask_for(&over, &of, &tell);
                }
            });
        });
        (entry.away, entry.sure) = (danger, action.sure);
        items.push(entry.into());
    }
    crate::menu::show(over, at, items, || {});
}

/// The button of a menu of actions.
fn more(actions: &[PageAction], tip: &str, tell: &Tell) -> gtk::Button {
    let more = crate::desk_list::picture("dots", tip);
    let (actions, tell) = (actions.to_vec(), tell.clone());
    more.connect_clicked(move |more| menu_of(more.upcast_ref(), None, &actions, &tell));
    more
}

/// The small shape that stands for a brain, in its colour.
fn dot(colour: &str) -> gtk::DrawingArea {
    let dot = crate::icons::icon("dot", 18);
    dot.add_css_class("abel-brain-dot");
    if matches!(colour, "green" | "blue" | "red") {
        dot.add_css_class(colour);
    }
    dot
}

/// Choices side by side, the one that holds marked. The others are pressed; that one does nothing.
fn choices(actions: &[PageAction], tell: &Tell) -> gtk::Box {
    let group = gtk::Box::new(gtk::Orientation::Horizontal, 2);
    group.add_css_class("abel-seg");
    group.set_valign(gtk::Align::Center);
    for action in actions {
        let pick = gtk::Button::with_label(&action.label);
        pick.set_focus_on_click(false);
        if action.on {
            pick.add_css_class("on");
        } else {
            let (tell, line) = (tell.clone(), action.run.clone());
            pick.connect_clicked(move |_| tell(Act::Run(line.clone())));
        }
        group.append(&pick);
    }
    group
}

fn row(row: &Row, chars: i32, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 0);
    whole.add_css_class("abel-page-row");
    if !row.tone.is_empty() {
        whole.add_css_class(if row.tone == "warn" { "warn" } else { "dim" });
    }
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 12);
    let timed = !row.when.is_empty();
    if crate::icons::known(&row.icon) {
        let icon = crate::icons::icon(&row.icon, 16);
        if timed {
            // An event: its picture on a small square, in the colour of how it went.
            let square = gtk::CenterBox::new();
            square.add_css_class("abel-event-icon");
            square.add_css_class(if row.tone == "warn" { "bad" } else { row.mark.as_str() });
            square.set_valign(gtk::Align::Center);
            square.set_center_widget(Some(&icon));
            line.append(&square);
        } else {
            line.append(&icon);
        }
    }
    if !row.mark.is_empty() && !crate::icons::known(&row.icon) {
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
    let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
    words.set_hexpand(true);
    words.set_valign(gtk::Align::Center);
    if !row.text.is_empty() {
        words.append(&label(&row.text, "abel-row-text", chars));
    }
    if !row.note.is_empty() {
        words.append(&label(&row.note, "abel-row-note", chars));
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
    if timed {
        let when = gtk::Label::new(Some(&row.when));
        when.add_css_class("abel-row-when");
        line.append(&when);
    }
    if let Some(press) = &row.press {
        // The row itself is what is pressed; the rest of what it can do is in its menu.
        let open = gtk::Button::new();
        open.add_css_class("abel-press");
        open.set_focus_on_click(false);
        open.set_hexpand(true);
        open.set_child(Some(&line));
        open.set_tooltip_text(Some(&press.label));
        let (telling, run) = (tell.clone(), press.run.clone());
        open.connect_clicked(move |_| telling(Act::Run(run.clone())));
        let (telling, actions) = (tell.clone(), row.actions.clone());
        crate::menu::wanted(&open, move |open, x, y| menu_of(open, Some((x, y)), &actions, &telling));
        let both = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        both.append(&open);
        both.append(&more(&row.actions, "More", tell));
        whole.add_css_class("pressed");
        whole.append(&both);
        return whole;
    }
    if row.actions.iter().any(|action| action.on) {
        line.append(&choices(&row.actions, tell));
    } else {
        for action in &row.actions {
            line.append(&button(action, tell));
        }
    }
    whole.append(&line);
    if !row.more.is_empty() {
        let more = label(&row.more, "abel-row-more", chars);
        more.set_visible(false);
        more.set_margin_start(if timed { 40 } else { 0 });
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
    let named = !field.label.trim().eq_ignore_ascii_case(group.trim()); // a setting named like its group does not say the name twice
    if named {
        name.append(&label(&field.label, "abel-row-text", chars / 2));
    }
    for one in &field.badges {
        match one.as_str() {
            "asks_first" => {
                // A small shield, not words on every row: what it means is said under the pointer.
                let shield = crate::icons::icon("shield", 15);
                shield.add_css_class("abel-asks");
                shield.set_can_target(true); // its tooltip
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
        let note = label(&line, "abel-row-note", chars * 6 / 10);
        if named { words.append(&note) } else { name.prepend(&note) } // with no name, its marks stand after the note, not on a line alone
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
            // The wheel over a slider scrolls the page, as it does everywhere else on it: a setting is changed by a drag or the keys.
            let wheel = gtk::EventControllerScroll::new(gtk::EventControllerScrollFlags::VERTICAL);
            wheel.set_propagation_phase(gtk::PropagationPhase::Capture);
            wheel.connect_scroll(|wheel, _, dy| {
                let page = wheel.widget().and_then(|scale| scale.ancestor(gtk::ScrolledWindow::static_type())).and_downcast::<gtk::ScrolledWindow>();
                if let Some(page) = page {
                    let along = page.vadjustment();
                    let by = if wheel.unit() == gtk::gdk::ScrollUnit::Wheel { along.page_size().powf(2.0 / 3.0) } else { 1.0 }; // as GTK scrolls a page
                    along.set_value(along.value() + dy * by);
                }
                glib::Propagation::Stop
            });
            scale.add_controller(wheel);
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
                let remove = gtk::Button::new();
                remove.set_child(Some(&crate::icons::icon("close", 12)));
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
pub const COLUMN: i32 = 820;
/// How wide the list beside a page is, and from where on there is room for it.
pub const INDEX: i32 = 270;
pub const INDEX_FROM: i32 = 720;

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

/// What stands inside one block: its text, and in one panel its fields, rows and entry line.
fn contents(block: &Block, chars: i32, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 2);
    if !block.text.is_empty() {
        let text = label(&block.text, "abel-page-text", chars);
        if !block.tone.is_empty() {
            text.add_css_class(if block.tone == "warn" { "warn" } else { "dim" });
        }
        whole.append(&text);
    }
    let page = gtk::Box::new(gtk::Orientation::Vertical, 0);
    page.add_css_class("abel-group");
    for one in &block.fields {
        // With little width a line to type in goes under its name; a switch or a few buttons still fit beside it.
        let under = chars < 66 && !matches!(pages::control_of(one), Control::Switch | Control::Segment);
        page.append(&field(one, &block.title, chars, under, tell));
    }
    if block.look == "chips" {
        let all: Vec<PageAction> = block.rows.iter().flat_map(|row| row.actions.clone()).collect();
        let chips = chips(&all, chars, tell);
        chips.add_css_class("abel-chips-row");
        page.append(&chips);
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
    if page.first_child().is_some() {
        whole.append(&page);
    }
    whole
}

/// A group's heading: its title, and its help as one short line, or behind a "?" when it is longer.
fn heading(into: &gtk::Box, title: &str, help: &str, chars: i32) -> Option<gtk::Box> {
    let (line, more) = pages::short_help(help, "", 2 * pages::HELP_LINE);
    let mut named = None;
    if !title.is_empty() {
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        head.append(&label(title, "abel-tile-title", chars));
        if !more.is_empty() {
            head.append(&badge("?", "help", &more));
        }
        into.append(&head);
        named = Some(head);
    } else if !more.is_empty() {
        into.append(&label(&more, "abel-tile-help", chars)); // no title to hang a "?" on: said in full
    }
    if !line.is_empty() {
        into.append(&label(&line, "abel-tile-help", chars));
    }
    named
}

/// One block as a tile: its title, a line of help, and what is in it (closed to one line when
/// the block comes folded).
fn tile(block: &Block, chars: i32, open: &dyn Fn(&str) -> bool, tell: &Tell) -> gtk::Widget {
    match block.look.as_str() {
        "filters" => {
            let all: Vec<PageAction> = block.rows.iter().flat_map(|row| row.actions.clone()).collect();
            return chips(&all, chars, tell).upcast();
        }
        "tools" => {
            let whole = gtk::Box::new(gtk::Orientation::Vertical, 8);
            let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            block.rows.iter().flat_map(|row| &row.actions).for_each(|action| line.append(&button(action, tell)));
            whole.append(&line);
            if !block.text.is_empty() {
                whole.append(&label(&block.text, "abel-page-text", chars));
            }
            return whole.upcast();
        }
        "timeline" => {
            // A day of events: a heading and its lines, on the page itself.
            let day = gtk::Box::new(gtk::Orientation::Vertical, 2);
            day.add_css_class("abel-timeline");
            day.append(&label(&block.title, "abel-day", chars));
            let group = gtk::Box::new(gtk::Orientation::Vertical, 0);
            group.add_css_class("abel-group");
            block.rows.iter().for_each(|one| group.append(&row(one, chars, tell)));
            day.append(&group);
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
    if let Some(head) = heading(&tile, &block.title, &block.help, chars) {
        if crate::icons::known(&block.icon) {
            head.prepend(&crate::icons::icon(&block.icon, 16));
        }
        if !block.summary.is_empty() {
            head.append(&badge(&block.summary, "", "")); // how many are in it
        }
        if !block.menu.is_empty() {
            if let Some(last) = head.last_child() {
                last.set_hexpand(true);
                last.set_halign(gtk::Align::Start);
            }
            head.append(&more(&block.menu, "What can be done with this folder", tell));
        }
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
/// last thing that happened on this page (a command's answer), `apart`: its list stands beside it (`index`).
#[allow(clippy::too_many_arguments)]
pub fn build(blocks: &[Block], chosen: &str, own: &[Row], said: &str, undo: bool, side_open: bool, column: bool, apart: bool, chars: i32, open: &dyn Fn(&str) -> bool, tell: &Tell) -> gtk::Box {
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 8);
    whole.add_css_class("abel-page");
    if !said.is_empty() {
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let words = label(said, "abel-page-said", chars - 12);
        line.append(&words);
        if undo {
            line.add_css_class("abel-saved");
            line.prepend(&crate::icons::icon("check", 14));
            let back = plain_button("Undo", pages::Kind::Quiet, Some("undo"));
            let tell = tell.clone();
            back.connect_clicked(move |_| tell(Act::Undo));
            line.append(&back);
        }
        whole.append(&line);
    }
    let own_block = Block { title: "On the desktop".to_string(), rows: own.to_vec(), layout: "minor".to_string(), ..Default::default() };
    // Under the chosen one's own heading its settings need no second name.
    let named: Vec<Block> = blocks.iter().cloned().map(|block| if apart && !chosen.is_empty() && block.of == chosen { Block { title: "Settings".to_string(), ..block } } else { block }).collect();
    let mut shown: Vec<&Block> = pages::shown_blocks(blocks, chosen).into_iter().map(|at| &named[at]).collect();
    if !own.is_empty() {
        shown.push(&own_block);
    }
    if apart {
        shown.retain(|block| !listed(block));
    }
    if let Some(card) = blocks.iter().filter(|block| listed(block)).flat_map(|block| &block.cards).find(|card| card.id == chosen).filter(|_| apart) {
        whole.append(&chosen_head(card, chars, tell));
    }
    let layouts: Vec<&str> = shown.iter().map(|block| block.layout.as_str()).collect();
    let grid = gtk::Grid::new();
    grid.set_column_homogeneous(true);
    grid.set_column_spacing(44);
    grid.set_row_spacing(26);
    let unit = if column { 12 } else { 1 }; // in one column the eleven gaps between twelve would only take room
    for (line, row) in pages::tile_rows(&layouts, column).into_iter().enumerate() {
        let mut column = 0;
        for (at, span) in row {
            let room = (chars * i32::from(span) / 12 - 6).max(24);
            let widget = match (shown[at].look.as_str(), shown[at].kind.as_str()) {
                ("bar", _) => bar(shown[at], blocks, side_open, tell),
                (_, "cards") => cards(shown[at], chosen, room, tell),
                _ => tile(shown[at], room, open, tell),
            };
            grid.attach(&widget, column, line as i32, i32::from(span) / unit, 1);
            column += i32::from(span) / unit;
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
        // All of them in one panel, with lines between.
        let line = gtk::Grid::new();
        line.add_css_class("abel-group");
        line.set_column_homogeneous(true);
        let across = if chars < 84 { 2.min(block.cards.len().max(1) as i32) } else { block.cards.len().max(1) as i32 };
        for (at, card) in (0..).zip(&block.cards) {
            let one = gtk::Box::new(gtk::Orientation::Vertical, 2);
            one.add_css_class("abel-stat");
            if at % across > 0 {
                one.add_css_class("beside");
            }
            if at >= across {
                one.add_css_class("below");
            }
            one.append(&label(&card.title, "abel-stat-label", 30));
            let figure = gtk::Box::new(gtk::Orientation::Vertical, 0);
            let big = gtk::Label::new(Some(&card.sub));
            big.add_css_class("abel-stat-figure");
            big.set_xalign(0.0);
            figure.append(&big);
            if let Some(note) = card.badges.first() {
                let note = gtk::Label::new(Some(note));
                note.add_css_class("abel-row-note");
                note.set_xalign(0.0);
                note.set_wrap(true);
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
        let panel = gtk::Box::new(gtk::Orientation::Vertical, 0);
        panel.add_css_class("abel-group");
        for at in of {
            let line = gtk::Box::new(gtk::Orientation::Vertical, 0);
            line.add_css_class("abel-brow-line");
            line.append(&brow(&block.cards[at], chosen, tell));
            panel.append(&line);
        }
        whole.append(&panel);
    }
    for action in block.rows.iter().flat_map(|row| &row.actions) {
        let button = button(action, tell);
        button.set_halign(gtk::Align::Start);
        button.set_margin_top(6);
        whole.append(&button);
    }
    whole.upcast()
}

/// One of several (a brain) as a line to press: its colour, its name, what it runs on, and whether it is in use.
fn brow(card: &Card, chosen: &str, tell: &Tell) -> gtk::Button {
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    line.append(&dot(&card.colour));
    let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
    words.set_hexpand(true);
    for (text, class) in [(&card.title, "abel-card-title"), (&card.sub, "abel-card-sub")] {
        let label = gtk::Label::new(Some(text));
        label.add_css_class(class);
        label.set_xalign(0.0);
        label.set_ellipsize(gtk::pango::EllipsizeMode::End);
        words.append(&label);
    }
    line.append(&words);
    if card.current {
        line.append(&badge("in use", "abel-inuse", ""));
    }
    let button = gtk::Button::new();
    button.add_css_class("abel-brow");
    button.set_focus_on_click(false);
    button.set_child(Some(&line));
    if card.id == chosen {
        button.add_css_class("chosen");
    }
    let (tell, id) = (tell.clone(), card.id.clone());
    button.connect_clicked(move |_| tell(Act::Choose { card: id.clone() }));
    button
}

/// A block that is a list to choose from, with the chosen one's own blocks after it.
fn listed(block: &Block) -> bool {
    block.kind == "cards" && block.look == "list"
}

/// The list of a page that has one, to stand beside it. None: the page has none.
pub fn index(blocks: &[Block], chosen: &str, tell: &Tell) -> Option<gtk::Box> {
    let block = blocks.iter().find(|block| listed(block))?;
    let whole = gtk::Box::new(gtk::Orientation::Vertical, 2);
    for (group, of) in pages::card_groups(&block.cards) {
        whole.append(&label(&group, "abel-day", 20));
        of.into_iter().for_each(|at| whole.append(&brow(&block.cards[at], chosen, tell)));
    }
    for action in block.rows.iter().flat_map(|row| &row.actions) {
        let button = button(action, tell);
        button.set_halign(gtk::Align::Start);
        button.set_margin_top(12);
        button.set_margin_start(8);
        whole.append(&button);
    }
    Some(whole)
}

/// Over the settings of the chosen one: which it is, a few words about it, and the button that puts it to use.
fn chosen_head(card: &Card, chars: i32, tell: &Tell) -> gtk::Box {
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    line.set_margin_bottom(14);
    let words = gtk::Box::new(gtk::Orientation::Vertical, 1);
    words.set_hexpand(true);
    let name = gtk::Box::new(gtk::Orientation::Horizontal, 6);
    name.append(&dot(&card.colour));
    name.append(&label(&card.title, "abel-headname", chars));
    words.append(&name);
    words.append(&label(&std::iter::once(&card.sub).chain(&card.badges).map(String::as_str).collect::<Vec<_>>().join(", "), "abel-card-sub", chars));
    line.append(&words);
    if card.current {
        line.append(&badge("in use", "abel-inuse", ""));
    }
    card.actions.iter().for_each(|action| line.append(&button(action, tell)));
    line
}

#[cfg(test)]
mod by_hand {
    use super::*;

    fn children(widget: &gtk::Widget) -> Vec<gtk::Widget> {
        let mut all = Vec::new();
        let mut next = widget.first_child();
        while let Some(one) = next {
            next = one.next_sibling();
            all.push(one);
        }
        all
    }

    fn wheels(widget: &gtk::Widget) -> usize {
        let own = widget.observe_controllers().into_iter().filter_map(Result::ok).filter(|one| one.is::<gtk::EventControllerScroll>()).count();
        own + children(widget).iter().filter(|child| !child.is::<gtk::Popover>()).map(wheels).sum::<usize>() // its open list scrolls itself
    }

    /// GTK is started once in a process, on one thread: the checks run one after another in this one test.
    #[test]
    #[ignore]
    fn by_hand() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        the_wheel_over_a_slider_scrolls_the_page_and_a_drop_down_never_takes_it();
        a_setting_named_like_its_group_keeps_its_shield_beside_its_words();
    }

    fn the_wheel_over_a_slider_scrolls_the_page_and_a_drop_down_never_takes_it() {
        // Item 57, settled by looking: GTK's drop-down has no scroll handler at all, so the wheel goes past it to the page.
        assert_eq!(wheels(gtk::DropDown::from_strings(&["a", "b"]).upcast_ref()), 0);
        let tell: Tell = Rc::new(|_| {});
        let one = Field { id: "voice.rate".into(), label: "Rate".into(), kind: "number".into(), control: "slider".into(), min: Some(0.0), max: Some(10.0), step: Some(1.0), value: 5.into(), ..Field::default() };
        let page = gtk::ScrolledWindow::new();
        let whole = field(&one, "Voice", 60, false, &tell);
        whole.set_size_request(-1, 3000);
        page.set_child(Some(&whole));
        let window = gtk::Window::builder().default_width(600).default_height(300).child(&page).build();
        window.present();
        let context = glib::MainContext::default();
        for _ in 0..50 {
            context.iteration(false);
        }
        let scale = {
            fn find(widget: &gtk::Widget) -> Option<gtk::Scale> {
                widget.downcast_ref::<gtk::Scale>().cloned().or_else(|| children(widget).iter().find_map(find))
            }
            find(whole.upcast_ref()).expect("a slider")
        };
        let ours = scale.observe_controllers().into_iter().filter_map(Result::ok).filter_map(|one| one.downcast::<gtk::EventControllerScroll>().ok())
            .find(|one| one.propagation_phase() == gtk::PropagationPhase::Capture).expect("a wheel handler of our own, before the slider's");
        let _: bool = ours.emit_by_name("scroll", &[&0.0f64, &1.0f64]);
        assert_eq!(scale.value(), 5.0, "the setting is not changed by the wheel");
        assert!(page.vadjustment().value() > 0.0, "the page moved instead");
        window.destroy();
    }

    fn a_setting_named_like_its_group_keeps_its_shield_beside_its_words() {
        let tell: Tell = Rc::new(|_| {});
        let one = Field { id: "voice.engine".into(), label: "Voice".into(), kind: "choice".into(), help: "How answers are said.".into(), badges: vec!["asks_first".into()], ..Field::default() };
        let whole = field(&one, "Voice", 60, false, &tell);
        let head = children(whole.upcast_ref())[0].clone();
        let words = children(&head)[0].clone();
        let lines = children(&words);
        assert_eq!(lines.len(), 1, "one line: the note, then the shield");
        let row = children(&lines[0]);
        assert!(row.len() == 2 && row[0].downcast_ref::<gtk::Label>().is_some_and(|note| note.text().starts_with("How answers are said")), "{row:?}");
    }
}
