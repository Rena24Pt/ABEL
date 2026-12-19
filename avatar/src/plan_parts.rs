//! The small pieces the Plan tab is made of, and its style: the header, the list and the chosen objective take them from
//! here, so that a mark, a bar or a heading is the same wherever it stands.

use std::cell::Cell;
use std::rc::Rc;

use gtk::prelude::*;
use gtk4 as gtk;

use crate::icons::icon;
use crate::plan::{capital, Mark};

pub const CSS: &str = "
.abel-plan-bar { min-height: 47px; padding: 0 10px 0 12px; box-shadow: inset 0 -1px 0 rgba(255,255,255,0.07); }
.abel-plan-bar button.abel-flat { padding: 4px 8px; }
.abel-plan-bar button.abel-flat.abel-picture { padding: 4px 7px; }
.abel-plan-bar button.abel-plan-project { color: #8c94a3; font-size: 13.5px; }
.abel-plan-bar button.abel-plan-project:hover { color: #eceff4; }
.abel-plan-bar button.abel-plan-project .abel-icon { color: #7d8594; }
.abel-outer label.abel-plan-slash { color: #4a515e; font-size: 14px; padding: 0 1px; }
menubutton.abel-plan-pick > button { background: none; border: none; box-shadow: none; outline: none; border-radius: 8px; padding: 4px 8px; min-height: 22px; color: #eceff4; }
menubutton.abel-plan-pick > button:hover { background-color: rgba(255,255,255,0.07); }
menubutton.abel-plan-pick > button:checked { background-color: #1a1f28; }
menubutton.abel-plan-pick > button:focus-visible { outline: 2px solid alpha(@abel_accent, 0.8); outline-offset: -2px; }
menubutton.abel-plan-pick .abel-icon.chevron { color: #8c94a3; }
.abel-outer label.abel-plan-name { font-size: 14.5px; font-weight: 600; }
.abel-outer .abel-plan-state { color: #8c94a3; }
.abel-outer .abel-plan-state.active { color: @abel_accent; }
.abel-outer .abel-plan-state.completed { color: #eceff4; }
.abel-outer label.abel-plan-tag { color: #b4bac6; font-size: 11.5px; padding: 1px 7px; border-radius: 6px; background-color: rgba(255,255,255,0.07); }
.abel-plan-progress { color: @abel_accent; }
.abel-plan-progress.still { color: #8c94a3; }
.abel-outer label.abel-plan-count { color: #b4bac6; font-size: 12.5px; font-feature-settings: 'tnum'; }
.abel-outer label.abel-plan-share { color: #7d8594; font-size: 12.5px; font-feature-settings: 'tnum'; }
.abel-outer .abel-plan-running, .abel-outer .abel-plan-running label { color: @abel_accent; font-size: 12.5px; }

.abel-plan-brief { padding: 7px 10px 7px 12px; box-shadow: inset 0 -1px 0 rgba(255,255,255,0.045); }
.abel-plan-brief button.abel-plan-goal { padding: 3px 8px; border-radius: 8px; }
.abel-plan-brief button.abel-plan-goal:hover { background-color: rgba(255,255,255,0.035); }
.abel-outer .abel-plan-goal label { color: #b4bac6; font-size: 13.5px; line-height: 1.4; }
.abel-plan-brief button.abel-plan-fold { color: #8c94a3; font-size: 12.5px; }
.abel-plan-brief button.abel-plan-fold:hover, .abel-plan-brief button.abel-plan-fold.open { color: #eceff4; }
.abel-plan-words { background-color: #0b0e13; border-radius: 10px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.07); margin: 6px 0 4px 8px; }
.abel-outer label.abel-plan-instructions { color: #c3c9d4; font-size: 13px; line-height: 1.5; padding: 12px 16px 14px 16px; }

.abel-plan-pane { box-shadow: inset 1px 0 0 rgba(255,255,255,0.07); }
.abel-plan-pane.under { box-shadow: inset 0 1px 0 rgba(255,255,255,0.07); }
.abel-plan-pane.alone { box-shadow: none; }
.abel-plan-top { padding: 14px 20px 12px 20px; box-shadow: inset 0 -1px 0 rgba(255,255,255,0.045); }
.abel-plan-inner { padding: 14px 20px 22px 20px; }
.abel-plan-acts { padding: 10px 16px 10px 20px; box-shadow: inset 0 1px 0 rgba(255,255,255,0.07); }
.abel-plan-acts button.abel-flat { padding: 5px 12px; }
.abel-plan-acts button.abel-flat.second { background-color: rgba(255,255,255,0.06); color: #eceff4; }
.abel-plan-acts button.abel-flat.second:hover { background-color: rgba(255,255,255,0.11); }
.abel-outer label.abel-plan-key { color: #8c94a3; font-size: 12.5px; font-feature-settings: 'tnum'; }
.abel-outer label.abel-plan-title { font-size: 15.5px; font-weight: 600; line-height: 1.3; }
.abel-outer label.abel-plan-fact { color: #b4bac6; font-size: 12px; padding: 2px 8px; border-radius: 6px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.10); }
.abel-outer label.abel-plan-section { color: #8c94a3; font-size: 12px; font-weight: 600; }
.abel-outer label.abel-plan-prose { color: #c3c9d4; font-size: 13.5px; line-height: 1.5; }
.abel-plan-dot { background-color: #4a515e; border-radius: 3px; min-width: 5px; min-height: 5px; margin-top: 8px; }
.abel-plan-pill { border-radius: 999px; padding: 2px 10px 2px 7px; background-color: rgba(255,255,255,0.06); }
.abel-outer .abel-plan-pill label { font-size: 12px; font-weight: 500; }
.abel-outer .abel-plan-pill, .abel-outer .abel-plan-pill label { color: #b4bac6; }
.abel-outer .abel-plan-pill.done, .abel-outer .abel-plan-pill.done label { color: #eceff4; }
.abel-plan-pill.work { background-color: alpha(@abel_accent, 0.12); }
.abel-outer .abel-plan-pill.work, .abel-outer .abel-plan-pill.work label { color: @abel_accent; }
.abel-plan-pill.needs { background-color: rgba(240,189,106,0.13); }
.abel-outer .abel-plan-pill.needs, .abel-outer .abel-plan-pill.needs label { color: #f0bd6a; }
.abel-plan-pill.stop { background-color: rgba(255,157,149,0.12); }
.abel-outer .abel-plan-pill.stop, .abel-outer .abel-plan-pill.stop label { color: #ff9d95; }
.abel-plan-note { background-color: rgba(255,255,255,0.045); border-radius: 9px; padding: 8px 12px; }

.abel-outer .abel-plan-mark { color: #8c94a3; }
.abel-outer .abel-plan-mark.done { color: #eceff4; }
.abel-outer .abel-plan-mark.work { color: @abel_accent; }
.abel-outer .abel-plan-mark.needs { color: #f0bd6a; }
.abel-outer .abel-plan-mark.stop { color: #ff9d95; }
.abel-outer label.abel-plan-says { color: #8c94a3; font-size: 12.5px; }
.abel-outer label.abel-plan-says.work { color: @abel_accent; }
.abel-outer label.abel-plan-says.needs { color: #f0bd6a; }
.abel-outer label.abel-plan-says.stop { color: #ff9d95; }
.abel-plan button.abel-plan-link { padding: 6px 9px; border-radius: 8px; background-color: rgba(255,255,255,0.03); }
.abel-plan button.abel-plan-link:hover { background-color: rgba(255,255,255,0.08); }
.abel-outer label.abel-plan-link-title { color: #d5dae3; font-size: 13px; }
.abel-outer label.abel-plan-link-title.done { color: #9aa1ad; }

.abel-plan-list { padding: 6px 10px 14px 10px; }
.abel-plan-columns { padding: 8px 22px 6px 22px; }
.abel-outer label.abel-plan-column { color: #7d8594; font-size: 12px; }
.abel-plan button.abel-plan-row { padding: 5px 12px; min-height: 26px; border-radius: 8px; }
.abel-plan button.abel-plan-row:hover { background-color: rgba(255,255,255,0.04); }
.abel-plan button.abel-plan-row.on { background-color: #1a1f28; box-shadow: inset 2px 0 0 @abel_accent; }
.abel-outer label.abel-plan-row-title { color: #eceff4; font-size: 13.5px; }
.abel-outer label.abel-plan-row-title.done { color: #9aa1ad; }
.abel-outer label.abel-plan-draft-title { color: #eceff4; font-size: 14px; font-weight: 600; }
.abel-outer label.abel-plan-row-title.whole { font-weight: 600; }
.abel-outer label.abel-plan-needs { color: #b4bac6; font-size: 12.5px; font-feature-settings: 'tnum'; }

.abel-plan-page { padding: 22px 20px; }
.abel-outer label.abel-plan-head { font-size: 16px; font-weight: 600; }
.abel-outer label.abel-plan-small { color: #b4bac6; font-size: 12.5px; }
.abel-outer label.abel-plan-problem { color: #ff9d95; font-size: 13px; }
.abel-outer label.abel-plan-problem.strip { background-color: #1c1214; padding: 8px 20px; }
.abel-plan entry { background-color: #171b23; color: #eceff4; border: none; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); min-height: 32px; padding: 0 10px; outline: none; }
.abel-plan entry selection, .abel-plan textview selection, popover.abel-plan-plans entry selection { background-color: alpha(@abel_accent, 0.28); color: #eceff4; }
.abel-plan entry:focus-within { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.6); }
.abel-plan dropdown > button { background-image: none; background-color: #171b23; color: #eceff4; border: none; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); min-height: 32px; padding: 0 10px; }
.abel-plan dropdown label { color: #eceff4; font-size: 13px; font-weight: 400; }
.abel-plan checkbutton check { background-image: none; -gtk-icon-source: none; background-color: #171b23; border: 1px solid rgba(255,255,255,0.28); border-radius: 5px; min-width: 16px; min-height: 16px; color: #04140a; }
.abel-plan checkbutton check:checked { background-color: @abel_accent; border-color: @abel_accent; -gtk-icon-source: -gtk-icontheme('object-select-symbolic'); }
.abel-plan checkbutton { color: #d5dae3; padding: 3px 0; border-spacing: 9px; }
.abel-outer .abel-plan checkbutton label { font-size: 13px; }
.abel-plan-field { margin-top: 8px; }

popover.abel-plan-plans contents { padding: 6px; }
popover.abel-plan-plans entry { min-height: 30px; font-size: 13px; margin-bottom: 2px; }
popover.abel-plan-plans entry image { color: #8c94a3; -gtk-icon-size: 14px; }
popover.abel-plan-plans button.abel-flat.abel-plan-choice { padding: 7px 10px; border-radius: 8px; }
popover.abel-plan-plans button.abel-flat.abel-plan-choice.first { background-color: rgba(255,255,255,0.04); }
popover.abel-plan-plans button.abel-flat.abel-plan-choice:hover { background-color: rgba(255,255,255,0.07); }
popover.abel-plan-plans button.abel-flat.abel-plan-choice.on { background-color: #202631; }
popover.abel-plan-plans label.abel-plan-choice-name { color: #d5dae3; font-size: 13.5px; }
popover.abel-plan-plans .on label.abel-plan-choice-name { color: #eceff4; font-weight: 600; }
popover.abel-plan-plans label.abel-plan-count { color: #8c94a3; font-size: 12px; }
popover.abel-plan-plans label.abel-plan-none { color: #8c94a3; font-size: 13px; padding: 10px; }
popover.abel-plan-plans .abel-icon.chosen { color: @abel_accent; }
popover.abel-plan-plans scrolledwindow undershoot, popover.abel-plan-plans scrolledwindow overshoot { background: none; box-shadow: none; }
";

/// One line of plain text, cut at its end where there is no room.
pub fn line(words: &str, class: &str) -> gtk::Label {
    let label = gtk::Label::new(Some(words));
    label.set_xalign(0.0);
    label.set_ellipsize(gtk::pango::EllipsizeMode::End);
    label.add_css_class(class);
    label
}

/// Plain text over as many lines as it needs, as wide as its place.
pub fn prose(words: &str, class: &str) -> gtk::Label {
    let label = crate::sheet::label(words, class);
    label.set_max_width_chars(-1);
    label
}

/// Its labels ask for no more than a narrow column, whatever is in them: their place says how wide they are.
pub fn modest(widget: &gtk::Widget) {
    if let Some(label) = widget.downcast_ref::<gtk::Label>()
        && (label.wraps() || label.ellipsize() != gtk::pango::EllipsizeMode::None) {
            label.set_max_width_chars(24);
        }
    let mut child = widget.first_child();
    while let Some(one) = child {
        modest(&one);
        child = one.next_sibling();
    }
}

pub fn row(space: i32) -> gtk::Box {
    gtk::Box::new(gtk::Orientation::Horizontal, space)
}

pub fn column(space: i32) -> gtk::Box {
    gtk::Box::new(gtk::Orientation::Vertical, space)
}

pub fn mark_icon(mark: Mark, size: i32) -> gtk::DrawingArea {
    let picture = icon(mark.icon(), size);
    picture.add_css_class("abel-plan-mark");
    picture.add_css_class(mark.tone());
    picture
}

/// How an objective stands: its mark and its word, in its colour.
pub fn pill(mark: Mark) -> gtk::Box {
    let pill = row(6);
    pill.add_css_class("abel-plan-pill");
    pill.add_css_class(mark.tone());
    pill.set_valign(gtk::Align::Center);
    pill.append(&icon(mark.icon(), 14));
    pill.append(&gtk::Label::new(Some(&capital(mark.word()))));
    pill
}

/// A thin line that fills as objectives are done.
#[derive(Clone)]
pub struct Bar {
    pub root: gtk::DrawingArea,
    share: Rc<Cell<f64>>,
}

impl Bar {
    pub fn new(width: i32) -> Bar {
        let root = gtk::DrawingArea::new();
        root.add_css_class("abel-plan-progress");
        root.set_content_width(width);
        root.set_content_height(4);
        root.set_valign(gtk::Align::Center);
        let share: Rc<Cell<f64>> = Rc::default();
        let shown = share.clone();
        root.set_draw_func(move |area, cr, width, height| {
            let (colour, wide, high) = (area.color(), f64::from(width), f64::from(height));
            let stroke = |to: f64, r: f64, g: f64, b: f64, alpha: f64| {
                cr.set_source_rgba(r, g, b, alpha);
                cr.set_line_width(high);
                cr.set_line_cap(gtk::cairo::LineCap::Round);
                cr.move_to(high / 2.0, high / 2.0);
                cr.line_to(to.max(high / 2.0), high / 2.0);
                let _ = cr.stroke();
            };
            stroke(wide - high / 2.0, 1.0, 1.0, 1.0, 0.11);
            if shown.get() > 0.0 {
                stroke((wide * shown.get()).min(wide - high / 2.0), f64::from(colour.red()), f64::from(colour.green()), f64::from(colour.blue()), 1.0);
            }
        });
        Bar { root, share }
    }

    pub fn set(&self, done: i64, of: i64) {
        let share = if of > 0 { (done as f64 / of as f64).clamp(0.0, 1.0) } else { 0.0 };
        if self.share.replace(share) != share {
            self.root.queue_draw();
        }
    }
}

/// `class` is on the widget, or not.
pub fn mark_class(widget: &impl IsA<gtk::Widget>, class: &str, on: bool) {
    if on { widget.add_css_class(class) } else { widget.remove_css_class(class) }
}

/// The scroll goes back to where it was once the new contents have their height.
pub fn keep_scroll(scroller: &gtk::ScrolledWindow, value: f64) {
    if value <= 0.0 {
        return;
    }
    let due = Cell::new(true);
    scroller.vadjustment().connect_changed(move |at| {
        if due.get() && at.upper() > at.page_size() && at.page_size() > 0.0 {
            due.set(false);
            at.set_value(value);
        }
    });
}
