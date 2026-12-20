//! The window's small menus: beside a button, or where the right button (or the Menu key) was pressed.

use std::rc::Rc;

use gtk::{gdk, glib, graphene};
use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk_list::flat;
use crate::icons::icon;

pub const CSS: &str = "
popover.abel-menu contents { background-color: #151a22; color: #b4bac6; border-radius: 12px; box-shadow: 0 0 0 1px rgba(255,255,255,0.10), 0 12px 32px rgba(0,0,0,0.6); padding: 5px; font-family: 'Adwaita Sans', Inter, sans-serif; }
popover.abel-menu label { color: inherit; font-size: 13px; }
popover.abel-menu button.abel-flat { padding: 4px 10px; min-height: 24px; }
popover.abel-menu button.abel-flat.away { color: #ff9d95; }
popover.abel-menu button.abel-flat.away:hover { background-color: #2c1b1e; color: #ffb3ad; }
popover.abel-menu label.abel-menu-keys { color: #8c94a3; font-size: 12px; }
popover.abel-menu separator { background-color: rgba(255,255,255,0.08); min-height: 1px; margin: 5px 8px; }
popover.abel-menu entry { background-color: #07090c; color: #eceff4; border: none; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.12); min-height: 32px; padding: 0 10px; outline: none; }
popover.abel-menu entry:focus-within { box-shadow: inset 0 0 0 1px alpha(@abel_accent, 0.6); }
";

pub type Do = Rc<dyn Fn()>;

pub struct Entry {
    pub icon: &'static str,
    pub text: String,
    /// The keys that do the same.
    pub keys: &'static str,
    pub able: bool,
    /// It takes something away.
    pub away: bool,
    /// Pressed twice before it is done.
    pub sure: bool,
    pub act: Do,
}

pub enum Item {
    One(Entry),
    /// More of them, beside this line.
    Under(&'static str, String, Vec<Item>),
    Line,
}

pub fn one(icon: &'static str, text: impl Into<String>, act: impl Fn() + 'static) -> Entry {
    Entry { icon, text: text.into(), keys: "", able: true, away: false, sure: false, act: Rc::new(act) }
}

impl Entry {
    pub fn keys(self, keys: &'static str) -> Entry {
        Entry { keys, ..self }
    }

    pub fn able(self, able: bool) -> Entry {
        Entry { able, ..self }
    }

    pub fn away(self) -> Entry {
        Entry { away: true, ..self }
    }
}

impl From<Entry> for Item {
    fn from(entry: Entry) -> Item {
        Item::One(entry)
    }
}

pub fn popover() -> gtk::Popover {
    let popover = gtk::Popover::new();
    popover.set_has_arrow(false);
    popover.add_css_class("abel-menu");
    popover
}

/// What stands in a menu. `root`: the popover that closes once something was chosen, with all beside it.
pub fn fill(root: &gtk::Popover, items: Vec<Item>) -> gtk::Box {
    let list = gtk::Box::new(gtk::Orientation::Vertical, 1);
    for item in items {
        match item {
            Item::Line => list.append(&gtk::Separator::new(gtk::Orientation::Horizontal)),
            Item::One(entry) => {
                let button = line(entry.icon, &entry.text, entry.keys);
                button.set_sensitive(entry.able);
                if entry.away {
                    button.add_css_class("away");
                }
                let (weak, act, sure) = (root.downgrade(), entry.act, entry.sure);
                button.connect_clicked(move |button| {
                    if sure && !button.has_css_class("sure") {
                        button.add_css_class("sure");
                        button.set_child(Some(&face("bin", "Sure? Press again", "")));
                        return;
                    }
                    // The one it stands in first (a menu beside another), then the whole.
                    if let Some(own) = button.ancestor(gtk::Popover::static_type()).and_downcast::<gtk::Popover>() {
                        own.popdown();
                    }
                    if let Some(root) = weak.upgrade() {
                        root.popdown();
                    }
                    act();
                });
                list.append(&button);
            }
            Item::Under(icon, text, items) => {
                let button = line(icon, &text, "");
                if let Some(face) = button.child().and_downcast::<gtk::Box>() {
                    face.append(&crate::icons::icon("right", 14));
                }
                let beside = popover();
                beside.set_position(gtk::PositionType::Right);
                let inside = fill(root, items);
                beside.set_child(Some(&inside));
                under(&button, &beside);
                button.connect_clicked(move |_| {
                    beside.popup();
                    first(&inside);
                });
                list.append(&button);
            }
        }
    }
    list
}

fn face(picture: &str, text: &str, keys: &str) -> gtk::Box {
    let face = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    face.append(&icon(picture, 16));
    let words = gtk::Label::new(Some(text)); // plain text
    words.set_xalign(0.0);
    words.set_hexpand(true);
    words.set_ellipsize(gtk::pango::EllipsizeMode::End);
    words.set_max_width_chars(34);
    face.append(&words);
    if !keys.is_empty() {
        let keys = gtk::Label::new(Some(keys));
        keys.add_css_class("abel-menu-keys");
        face.append(&keys);
    }
    face
}

fn line(picture: &str, text: &str, keys: &str) -> gtk::Button {
    let button = flat("", "");
    button.set_child(Some(&face(picture, text, keys)));
    button
}

/// A popover belongs to its widget until that goes.
fn under(widget: &impl IsA<gtk::Widget>, popover: &gtk::Popover) {
    popover.set_parent(widget);
    let weak = popover.downgrade();
    widget.connect_destroy(move |_| {
        if let Some(popover) = weak.upgrade() {
            popover.unparent();
        }
    });
}

/// How much higher a menu of this height has to open, where it fits neither under the pointer nor over it: GTK turns it over
/// but does not move it, and its last lines would be out of reach.
fn raised(at: f64, menu: f64, window: f64) -> f64 {
    if at + menu <= window || at >= menu { 0.0 } else { at - (window - menu).max(0.0) }
}

/// Open at `at` in this widget, or under it. `closed` is told when it is gone, whatever was chosen.
fn open(over: &impl IsA<gtk::Widget>, at: Option<(f64, f64)>, popover: &gtk::Popover, closed: impl Fn() + 'static) {
    popover.set_parent(over);
    popover.set_position(gtk::PositionType::Bottom);
    if let Some((x, y)) = at {
        popover.set_halign(gtk::Align::Start); // its corner at the pointer, not its middle
        // its content and the edge round it: a popover that is not shown yet measures nothing
        let tall = popover.child().map_or(0.0, |list| list.measure(gtk::Orientation::Vertical, -1).1 as f64 + 12.0);
        let y = y - over.root().and_then(|root| Some((root.height(), over.compute_point(&root, &graphene::Point::new(0.0, y as f32))?.y())))
            .map_or(0.0, |(height, at)| raised(at as f64, tall, height as f64));
        popover.set_pointing_to(Some(&gdk::Rectangle::new(x as i32, y as i32, 1, 1)));
    }
    let (over, told) = (over.clone().upcast::<gtk::Widget>(), over.has_tooltip());
    over.set_has_tooltip(false); // it would stand over the menu
    let back = over.downgrade();
    popover.connect_closed(move |popover| {
        if let Some(over) = back.upgrade().filter(|_| told) {
            over.set_has_tooltip(true);
        }
        closed();
        let popover = popover.clone();
        glib::idle_add_local_once(move || {
            if popover.parent().is_some() {
                popover.unparent();
            }
        });
    });
    let weak = popover.downgrade();
    over.connect_destroy(move |_| {
        if let Some(popover) = weak.upgrade().filter(|popover| popover.parent().is_some()) {
            popover.unparent();
        }
    });
    calm(popover);
    popover.popup();
}

/// A popover that opens lights its last entry, as if the pointer stood on it, until the pointer moves: in a plan's menu
/// that is the one that deletes. Put right once it is on screen.
pub fn calm(popover: &gtk::Popover) {
    fn out(widget: &gtk::Widget, at: Option<&gtk::Widget>) {
        if widget.state_flags().contains(gtk::StateFlags::PRELIGHT) && !at.is_some_and(|at| at == widget || at.is_ancestor(widget)) {
            widget.unset_state_flags(gtk::StateFlags::PRELIGHT);
        }
        let mut child = widget.first_child();
        while let Some(one) = child {
            out(&one, at);
            child = one.next_sibling();
        }
    }
    popover.connect_map(|popover| {
        let frames = std::cell::Cell::new(0);
        popover.add_tick_callback(move |popover, _| {
            let pointer = WidgetExt::display(popover).default_seat().and_then(|seat| seat.pointer());
            let place = popover.surface().zip(pointer).and_then(|(surface, pointer)| surface.device_position(&pointer));
            let (dx, dy) = popover.surface_transform();
            let at = place.and_then(|(x, y, _)| popover.pick(x - dx, y - dy, gtk::PickFlags::DEFAULT));
            out(popover.upcast_ref(), at.as_ref());
            frames.set(frames.get() + 1);
            if frames.get() < 4 { glib::ControlFlow::Continue } else { glib::ControlFlow::Break }
        });
    });
}

pub fn show(over: &impl IsA<gtk::Widget>, at: Option<(f64, f64)>, items: Vec<Item>, closed: impl Fn() + 'static) {
    let popover = popover();
    let list = fill(&popover, items);
    popover.set_child(Some(&list));
    open(over, at, &popover, closed);
    first(&list);
}

/// The first entry has the keyboard when a menu opens. Left to itself it was the last: the one that closes or deletes.
fn first(list: &gtk::Box) {
    let mut one = list.first_child();
    while let Some(entry) = one {
        if entry.is::<gtk::Button>() && entry.is_sensitive() {
            entry.grab_focus();
            return;
        }
        one = entry.next_sibling();
    }
}

/// A line to type, right where it was asked for. Enter, or the button, sends it; Escape leaves.
pub fn ask(over: &impl IsA<gtk::Widget>, label: &str, done: impl Fn(&str) + 'static) {
    let popover = popover();
    let row = gtk::Box::new(gtk::Orientation::Horizontal, 6);
    let entry = gtk::Entry::new();
    entry.set_placeholder_text(Some(label));
    entry.set_width_chars(26);
    let yes = flat("OK", "");
    yes.add_css_class("yes");
    row.append(&entry);
    row.append(&yes);
    popover.set_child(Some(&row));
    let (weak, typed) = (popover.downgrade(), entry.clone());
    let send = Rc::new(move || {
        let text = typed.text();
        if text.trim().is_empty() {
            return;
        }
        if let Some(popover) = weak.upgrade() {
            popover.popdown();
        }
        done(text.trim());
    });
    let again = send.clone();
    entry.connect_activate(move |_| again());
    yes.connect_clicked(move |_| send());
    popover.set_halign(gtk::Align::Start); // its edge at the button's
    open(over, None, &popover, || {});
    entry.grab_focus();
}

/// Tell where in `widget` a menu is wanted: the right button, the Menu key, or Shift+F10.
pub fn wanted(widget: &impl IsA<gtk::Widget>, told: impl Fn(&gtk::Widget, f64, f64) + 'static) {
    let told = Rc::new(told);
    let press = gtk::GestureClick::new();
    press.set_button(gdk::BUTTON_SECONDARY);
    let tell = told.clone();
    press.connect_pressed(move |press, _, x, y| {
        press.set_state(gtk::EventSequenceState::Claimed);
        if let Some(widget) = press.widget() {
            tell(&widget, x, y);
        }
    });
    widget.add_controller(press);
    let keys = gtk::EventControllerKey::new();
    keys.connect_key_pressed(move |keys, key, _, held| {
        if key != gdk::Key::Menu && !(key == gdk::Key::F10 && held.contains(gdk::ModifierType::SHIFT_MASK)) {
            return glib::Propagation::Proceed;
        }
        if let Some(widget) = keys.widget() {
            told(&widget, 24.0, f64::from(widget.height()));
        }
        glib::Propagation::Stop
    });
    widget.add_controller(keys);
}

/// A place in one widget, as it is in another around it.
pub fn place_in(widget: &gtk::Widget, around: &impl IsA<gtk::Widget>, x: f64, y: f64) -> (f64, f64) {
    let point = widget.compute_point(around, &graphene::Point::new(x as f32, y as f32));
    point.map_or((x, y), |point| (f64::from(point.x()), f64::from(point.y())))
}

#[cfg(test)]
mod tests {
    use super::raised;

    #[test]
    fn a_long_menu_stays_in_the_window() {
        assert_eq!(raised(100.0, 500.0, 800.0), 0.0, "it fits under the pointer");
        assert_eq!(raised(600.0, 500.0, 800.0), 0.0, "it fits over it");
        assert_eq!(raised(405.0, 520.0, 800.0), 125.0, "neither: up to where it ends with the window");
        assert_eq!(raised(405.0, 900.0, 800.0), 405.0, "longer than the window: from its top");
    }
}
