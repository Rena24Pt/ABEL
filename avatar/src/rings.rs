//! The five rings under her in the chat window: how full the conversation's context is, and the
//! machine's load. What they say is decided in `panel::vitals`; here they are drawn.
//!
//! A click folds them to five small dots (and back), for when the figures are not wanted.

use std::cell::{Cell, RefCell};
use std::f64::consts::PI;
use std::rc::Rc;

use gtk::prelude::*;
use gtk4 as gtk;

use crate::panel::Vital;

/// A ring's size open, and folded to a dot.
const OPEN: i32 = 38;
const FOLDED: i32 = 11;
const GAP: i32 = 8; // five of them in the window's list
const FULL: (f64, f64, f64) = (1.0, 0.616, 0.584); // nearly full: red, as amber means "you are needed"

pub const CSS: &str = "
.abel-outer button.abel-vitals { background-image: none; background-color: transparent; border: none; box-shadow: none; border-radius: 14px; padding: 6px 2px 5px 2px; min-height: 0; transition: background-color 160ms ease; }
.abel-outer button.abel-vitals:hover { background-color: rgba(255,255,255,0.035); }
.abel-outer button.abel-vitals.folded { padding: 7px 14px; border-radius: 999px; background-color: transparent; }
.abel-outer button.abel-vitals.folded:hover { background-color: rgba(255,255,255,0.04); }
.abel-outer button.abel-vitals label.abel-vital-figure { color: #eceff4; font-family: 'JetBrainsMono Nerd Font', 'JetBrains Mono', 'Adwaita Mono', monospace; font-size: 10.5px; }
.abel-outer button.abel-vitals label.abel-vital-figure.warn { color: #ff9d95; }
.abel-outer button.abel-vitals label.abel-vital-name { color: #8c94a3; font-size: 10.5px; margin-top: 3px; }
";

struct Ring {
    area: gtk::DrawingArea,
    figure: gtk::Label,
    name: gtk::Label,
    whole: gtk::Box,
}

pub struct Rings {
    pub root: gtk::Button,
    row: gtk::Box,
    rings: Vec<Ring>,
    shown: Rc<RefCell<Vec<Vital>>>,
    accent: Rc<Cell<(f32, f32, f32)>>,
    folded: Rc<Cell<bool>>,
}

/// How far round a ring's coloured piece goes, as an angle from the top: nothing for an unknown
/// figure, and a hair at least for one that is known, so that "0%" still reads as measured.
pub fn sweep(share: Option<f64>) -> f64 {
    match share {
        Some(share) if share.is_finite() => share.clamp(0.012, 1.0) * 2.0 * PI,
        _ => 0.0,
    }
}

type Readings = [(Option<f64>, bool); 4];

/// The rings under her on the desktop: four, small, each with its name. They take no clicks.
pub struct Dots {
    pub root: gtk::Box,
    areas: Vec<gtk::DrawingArea>,
    shown: Rc<Cell<Readings>>,
    accent: Rc<Cell<(f32, f32, f32)>>,
}

impl Dots {
    pub fn new(names: [&str; 4]) -> Dots {
        let shown = Rc::new(Cell::new([(None, false); 4]));
        let accent = Rc::new(Cell::new((0.36f32, 0.86f32, 0.6f32)));
        let root = gtk::Box::new(gtk::Orientation::Horizontal, 11);
        root.add_css_class("abel-dots");
        root.set_halign(gtk::Align::Center);
        root.set_can_target(false);
        let mut areas = Vec::new();
        for (index, name) in names.into_iter().enumerate() {
            let area = gtk::DrawingArea::new();
            area.set_content_width(16);
            area.set_content_height(16);
            area.set_halign(gtk::Align::Center);
            let (values, colour) = (shown.clone(), accent.clone());
            area.set_draw_func(move |_, cr, width, height| {
                let (share, warn) = values.get()[index];
                let (cx, cy, radius) = (f64::from(width) / 2.0, f64::from(height) / 2.0, f64::from(width.min(height)) / 2.0 - 2.0);
                cr.set_line_width(2.2);
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.13);
                cr.arc(cx, cy, radius, 0.0, 2.0 * PI);
                let _ = cr.stroke();
                let turn = sweep(share);
                if turn <= 0.0 {
                    return;
                }
                let (r, g, b) = if warn { FULL } else { let (r, g, b) = colour.get(); (f64::from(r), f64::from(g), f64::from(b)) };
                cr.set_line_cap(gtk::cairo::LineCap::Round);
                cr.set_source_rgba(r, g, b, 0.95);
                cr.arc(cx, cy, radius, -PI / 2.0, -PI / 2.0 + turn);
                let _ = cr.stroke();
            });
            let label = gtk::Label::new(Some(name));
            let one = gtk::Box::new(gtk::Orientation::Vertical, 2);
            one.append(&area);
            one.append(&label);
            root.append(&one);
            areas.push(area);
        }
        Dots { root, areas, shown, accent }
    }

    pub fn show(&self, values: [(Option<f64>, bool); 4]) {
        if self.shown.replace(values) != values {
            self.areas.iter().for_each(|area| area.queue_draw());
        }
    }

    pub fn set_accent(&self, rgb: (f32, f32, f32)) {
        if self.accent.replace(rgb) != rgb {
            self.areas.iter().for_each(|area| area.queue_draw());
        }
    }
}

impl Rings {
    /// `on_fold` is told each time the user folds or unfolds them.
    pub fn new(on_fold: impl Fn(bool) + 'static) -> Rc<Rings> {
        let shown: Rc<RefCell<Vec<Vital>>> = Rc::new(RefCell::new(Vec::new()));
        let accent = Rc::new(Cell::new((0.36f32, 0.86f32, 0.6f32)));
        let folded = Rc::new(Cell::new(false));
        let row = gtk::Box::new(gtk::Orientation::Horizontal, GAP);
        let mut rings = Vec::new();
        for index in 0..5 {
            let area = gtk::DrawingArea::new();
            area.set_content_width(OPEN);
            area.set_content_height(OPEN);
            let (values, colour, small) = (shown.clone(), accent.clone(), folded.clone());
            area.set_draw_func(move |_, cr, width, height| {
                let values = values.borrow();
                let vital = values.get(index);
                let side = f64::from(width.min(height));
                let thick = if small.get() { 2.0 } else { 3.0 };
                let (cx, cy, radius) = (f64::from(width) / 2.0, f64::from(height) / 2.0, (side - thick) / 2.0 - 1.0);
                if radius <= 0.0 {
                    return;
                }
                cr.set_line_width(thick);
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.075);
                cr.arc(cx, cy, radius, 0.0, 2.0 * PI);
                let _ = cr.stroke();
                let turn = sweep(vital.and_then(|v| v.share));
                if turn <= 0.0 {
                    return;
                }
                let (r, g, b) = if vital.is_some_and(|v| v.warn) { FULL } else { let (r, g, b) = colour.get(); (f64::from(r), f64::from(g), f64::from(b)) };
                cr.set_line_cap(gtk::cairo::LineCap::Round);
                // Her light first, wide and faint, then the line itself on top of it.
                cr.set_line_width(thick + 5.0);
                cr.set_source_rgba(r, g, b, 0.13);
                cr.arc(cx, cy, radius, -PI / 2.0, -PI / 2.0 + turn);
                let _ = cr.stroke();
                cr.set_line_width(thick);
                cr.set_source_rgba(r, g, b, 0.95);
                cr.arc(cx, cy, radius, -PI / 2.0, -PI / 2.0 + turn);
                let _ = cr.stroke();
            });
            let figure = gtk::Label::new(None);
            figure.add_css_class("abel-vital-figure");
            let over = gtk::Overlay::new();
            over.set_child(Some(&area));
            over.add_overlay(&figure);
            over.set_halign(gtk::Align::Center);
            let name = gtk::Label::new(None);
            name.add_css_class("abel-vital-name");
            let whole = gtk::Box::new(gtk::Orientation::Vertical, 0);
            whole.append(&over);
            whole.append(&name);
            row.append(&whole);
            rings.push(Ring { area, figure, name, whole });
        }
        let root = gtk::Button::new();
        root.add_css_class("abel-vitals");
        root.set_child(Some(&row));
        root.set_halign(gtk::Align::Center);
        root.set_focus_on_click(false);
        root.set_can_focus(false); // the keyboard stays in the entry line
        let me = Rc::new(Rings { root, row, rings, shown, accent, folded });
        let weak = Rc::downgrade(&me);
        me.root.connect_clicked(move |_| {
            let Some(me) = weak.upgrade() else { return };
            me.set_folded(!me.folded.get());
            on_fold(me.folded.get());
        });
        me.set_folded(false);
        me
    }

    /// Open, with figures and names, or folded to five dots.
    pub fn set_folded(&self, folded: bool) {
        self.folded.set(folded);
        let size = if folded { FOLDED } else { OPEN };
        self.row.set_spacing(if folded { 9 } else { GAP });
        for ring in &self.rings {
            ring.area.set_content_width(size);
            ring.area.set_content_height(size);
            ring.figure.set_visible(!folded);
            ring.name.set_visible(!folded);
            ring.area.queue_draw();
        }
        if folded { self.root.add_css_class("folded") } else { self.root.remove_css_class("folded") }
        self.root.set_tooltip_text(folded.then_some("Show the figures"));
        self.tell();
    }

    /// What the rings say now. Nothing is redrawn when nothing changed (the status comes every two seconds).
    pub fn show(&self, vitals: Vec<Vital>) {
        if *self.shown.borrow() == vitals {
            return;
        }
        self.shown.replace(vitals);
        for (ring, vital) in self.rings.iter().zip(self.shown.borrow().iter()) {
            ring.figure.set_text(&vital.short);
            ring.name.set_text(vital.name);
            if vital.warn { ring.figure.add_css_class("warn") } else { ring.figure.remove_css_class("warn") }
            ring.area.queue_draw();
        }
        self.tell();
    }

    /// Each ring says its figure in full to a resting pointer; folded, the row says them all at once.
    fn tell(&self) {
        let shown = self.shown.borrow();
        for (ring, vital) in self.rings.iter().zip(shown.iter()) {
            ring.whole.set_tooltip_text((!self.folded.get()).then_some(vital.full.as_str()));
        }
        if self.folded.get() && !shown.is_empty() {
            self.root.set_tooltip_text(Some(&shown.iter().map(|vital| vital.full.as_str()).collect::<Vec<_>>().join("\n")));
        }
    }

    /// The brain's colour, as the window has it right now (it fades from one to the next).
    pub fn set_accent(&self, colour: (f32, f32, f32)) {
        if self.accent.get() == colour {
            return;
        }
        self.accent.set(colour);
        for ring in &self.rings {
            ring.area.queue_draw();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_ring_goes_round_as_far_as_its_share() {
        assert_eq!(sweep(None), 0.0);
        assert_eq!(sweep(Some(f64::NAN)), 0.0);
        assert!((sweep(Some(0.5)) - PI).abs() < 1e-9);
        assert!((sweep(Some(1.0)) - 2.0 * PI).abs() < 1e-9);
        assert!((sweep(Some(7.0)) - 2.0 * PI).abs() < 1e-9);
        assert!(sweep(Some(0.0)) > 0.0 && sweep(Some(0.0)) < 0.1); // measured and empty: a hair, not nothing
        assert!(sweep(Some(-3.0)) > 0.0);
    }
}
