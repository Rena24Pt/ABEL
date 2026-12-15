//! The knowledge map on screen: one drawing we make ourselves with cairo (no web view), the list
//! beside it (courses, or chains of reasoning), the search field, and the panel of the chosen point.
//!
//! What a point is and where it goes is decided in `map.rs`; this file draws that and passes on
//! what the owner does. Every button is one of the core's `/course` commands. While nothing moves
//! nothing is worked out: the frame clock is asked for only while the layout settles or the view glides.

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::f64::consts::TAU;
use std::rc::Rc;

use gtk::cairo;
use gtk::glib;
use gtk::prelude::*;
use gtk4 as gtk;

use crate::map::{arrow, hsl, labelled, Course, Graph, Kind, Link, Look, Part, Places, View};
use crate::pages::Kind as ButtonKind;
use crate::teach::{label, run, sure_as, Act, Tell};

pub const CSS: &str = "
.abel-map-side { padding: 6px 12px 14px 16px; }
.abel-map-panel { padding: 10px 18px 16px 18px; box-shadow: inset 1px 0 0 rgba(255, 255, 255, 0.06); }
.abel-teach .abel-map-list button { background-image: none; background-color: transparent; border: none; outline: none; box-shadow: none; border-radius: 8px; padding: 6px 9px; min-height: 0; transition: background-color 150ms ease; }
.abel-teach .abel-map-list button:hover { background-color: rgba(255, 255, 255, 0.045); }
.abel-teach .abel-map-list button.on { background-color: rgba(255, 255, 255, 0.08); }
.abel-map-list button label.abel-map-line { color: #b4bac6; font-size: 12.5px; }
.abel-map-list button.on label.abel-map-line { color: #eceff4; }
.abel-outer label.abel-map-title { color: #eceff4; font-size: 16px; font-weight: 650; }
.abel-outer label.abel-map-text { color: #b4bac6; font-size: 13.5px; }
.abel-outer label.abel-map-chip { color: #b4bac6; font-size: 12px; background-color: rgba(255, 255, 255, 0.05); border-radius: 999px; padding: 3px 10px; }
.abel-teach button.abel-place { padding: 0; margin: 0; min-height: 0; min-width: 0; background: none; border: none; box-shadow: none; }
.abel-teach button.abel-place:hover label { color: @abel_accent; }
.abel-map-card { background-color: rgba(12, 15, 19, 0.92); border-radius: 14px; padding: 10px 18px; box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.07); }
.abel-map-said { background-color: rgba(12, 15, 19, 0.92); border-radius: 10px; padding: 6px 12px; }
.abel-map-legend { background-color: rgba(10, 13, 16, 0.86); border-radius: 999px; padding: 4px 14px; }
.abel-teach .abel-map-keys button { min-width: 30px; min-height: 30px; padding: 0; border: none; border-radius: 9px; background-image: none; background-color: rgba(20, 24, 29, 0.9); box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.08); color: #b4bac6; font-size: 15px; -gtk-icon-size: 14px; transition: color 150ms ease, background-color 150ms ease; }
.abel-teach .abel-map-keys button label { color: #b4bac6; }
.abel-teach .abel-map-keys button:hover { background-color: rgba(34, 39, 46, 0.95); color: #eceff4; }
.abel-teach .abel-map-keys button:hover label { color: #eceff4; }
";

const SIDE: i32 = 248;
const PANEL: i32 = 320;
/// How long the view glides to a place, in millionths of a second.
const GLIDE: i64 = 420_000;
const FONT: &str = "Adwaita Sans";

enum Drag {
    None,
    Pan { x: f64, y: f64 },
    Point { at: usize, moved: bool },
}

struct State {
    graph: Graph,
    courses: Vec<Course>,
    coming: Vec<Course>,
    places: Places,
    view: View,
    /// The view glides: from, to, and when it began (frame time).
    glide: Option<(View, View, Option<i64>)>,
    only: Option<usize>,
    hover: Option<usize>,
    /// The chosen point, by its lasting name (the points are made anew with every answer of the core).
    chosen: Option<String>,
    lit: Vec<usize>,
    typed: String,
    found: Vec<usize>,
    chains: bool,
    drag: Drag,
    pointer: (f64, f64),
    size: (f64, f64),
    glow: Option<cairo::ImageSurface>,
    accent: (f64, f64, f64),
    fitted: bool,
    still: bool,
    moved: bool,
    /// The owner has not moved the view yet: when the layout comes to rest, everything is put in view once more.
    untouched: bool,
}

pub struct MapView {
    pub root: gtk::Box,
    area: gtk::DrawingArea,
    list: gtk::Box,
    heading: gtk::Label,
    count: gtk::Label,
    panel: gtk::Box,
    card: gtk::Box,
    card_words: gtk::Label,
    said: gtk::Label,
    search: gtk::Entry,
    state: RefCell<State>,
    ticking: Cell<bool>,
    /// What is said over the map is a problem of the core's: gone with its next good answer.
    troubled: Cell<bool>,
    tell: Tell,
    me: RefCell<std::rc::Weak<MapView>>,
}

fn state_words(state: &str) -> &'static str {
    match state {
        "checked" => "checked in a lesson",
        "known" => "known",
        "assumed" => "taken as known",
        "to teach" => "to be taught",
        "to repair" => "to repair",
        "teaching" => "being taught now",
        "skipped" => "skipped",
        _ => "not reached yet",
    }
}

fn rounded(cr: &cairo::Context, x: f64, y: f64, w: f64, h: f64, r: f64) {
    cr.new_sub_path();
    cr.arc(x + w - r, y + r, r, -TAU / 4.0, 0.0);
    cr.arc(x + w - r, y + h - r, r, 0.0, TAU / 4.0);
    cr.arc(x + r, y + h - r, r, TAU / 4.0, TAU / 2.0);
    cr.arc(x + r, y + r, r, TAU / 2.0, TAU * 0.75);
    cr.close_path();
}

/// The view that shows these corners in a map of this size, clear of the legend along its top.
fn fitted(bounds: (f64, f64, f64, f64), size: (f64, f64), closest: f64) -> View {
    // The legend along the top, and room for the note that lies along the bottom of a plan with nothing on record yet.
    const TOP: f64 = 44.0;
    let size = (size.0, size.1 - 70.0);
    // Room at the sides for the names, which reach further out than their points.
    let bounds = (bounds.0 - 170.0, bounds.1, bounds.2 + 170.0, bounds.3);
    let mut view = View::fit(bounds, size.0.max(200.0), (size.1 - TOP).max(200.0), closest);
    view.y += TOP;
    view
}

/// Words cut to what a point's label may take.
fn short(text: &str, chars: usize) -> String {
    if text.chars().count() <= chars {
        return text.to_string();
    }
    let cut: String = text.chars().take(chars.saturating_sub(1)).collect();
    format!("{}…", cut.trim_end())
}

impl MapView {
    pub fn new(tell: Tell) -> Rc<MapView> {
        let root = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        root.add_css_class("abel-teach");
        root.add_css_class("abel-page");
        root.set_vexpand(true);
        root.set_hexpand(true);
        root.set_visible(false);

        // The list beside the map.
        let side = gtk::Box::new(gtk::Orientation::Vertical, 8);
        side.add_css_class("abel-map-side");
        side.set_size_request(SIDE, -1);
        side.set_hexpand(false);
        let back = crate::page_view::plain_button("Back to the course", ButtonKind::Quiet, Some("go-previous-symbolic"));
        back.set_halign(gtk::Align::Start);
        side.append(&back);
        let heading = label("Knowledge map", "abel-teach-name", 24);
        let count = label("", "abel-teach-dim", 28);
        side.append(&heading);
        side.append(&count);
        let search = gtk::Entry::new();
        search.set_placeholder_text(Some("Search the map…"));
        search.set_icon_from_icon_name(gtk::EntryIconPosition::Primary, Some("system-search-symbolic"));
        let list = gtk::Box::new(gtk::Orientation::Vertical, 2);
        list.add_css_class("abel-map-list");
        let scroller = crate::teach::scrolled(&list);
        scroller.set_vexpand(true);
        root.append(&side);

        // The map itself, with what lies over it.
        let area = gtk::DrawingArea::new();
        area.set_hexpand(true);
        area.set_vexpand(true);
        let over = gtk::Overlay::new();
        over.set_child(Some(&area));
        over.set_hexpand(true);
        let legend = gtk::Label::new(None);
        legend.set_markup("<span foreground='#dfe6ee'>●</span> known or checked   <span foreground='#56606d'>●</span> to be taught   <span foreground='#e6b450'>◯</span> confusion, to repair   <span foreground='#ffffff'>◉</span> the current step   → builds on");
        legend.add_css_class("abel-teach-dim");
        legend.add_css_class("abel-map-legend");
        legend.set_halign(gtk::Align::Start);
        legend.set_valign(gtk::Align::Start);
        legend.set_margin_start(14);
        legend.set_margin_top(10);
        legend.set_can_target(false);
        over.add_overlay(&legend);
        let said = label("", "abel-teach-warn", 70);
        said.add_css_class("abel-map-said");
        said.set_halign(gtk::Align::Center);
        said.set_valign(gtk::Align::Start);
        said.set_margin_top(46);
        said.set_visible(false);
        said.set_can_target(false);
        over.add_overlay(&said);
        let card = gtk::Box::new(gtk::Orientation::Vertical, 8);
        card.add_css_class("abel-map-card");
        card.set_halign(gtk::Align::Center);
        card.set_valign(gtk::Align::End); // under the map, never over it
        card.set_margin_bottom(14);
        card.set_size_request(560, -1);
        card.set_can_target(false);
        let card_title = label("The map grows with your lessons", "abel-map-title", 40);
        card_title.set_xalign(0.5);
        let card_words = label("", "abel-map-text", 80);
        card_words.set_xalign(0.5);
        card_words.set_justify(gtk::Justification::Center);
        card.append(&card_title);
        card.append(&card_words);
        card.set_visible(false);
        over.add_overlay(&card);
        let keys = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        keys.add_css_class("abel-map-keys");
        keys.set_halign(gtk::Align::End);
        keys.set_valign(gtk::Align::End);
        keys.set_margin_end(14);
        keys.set_margin_bottom(12);
        let nearer = gtk::Button::with_label("+");
        nearer.set_tooltip_text(Some("Nearer"));
        let further = gtk::Button::with_label("−");
        further.set_tooltip_text(Some("Further away"));
        let whole = gtk::Button::from_icon_name("view-fullscreen-symbolic");
        whole.set_tooltip_text(Some("Show everything"));
        for key in [&nearer, &further, &whole] {
            key.set_focus_on_click(false);
            keys.append(key);
        }
        over.add_overlay(&keys);
        root.append(&over);

        let panel = gtk::Box::new(gtk::Orientation::Vertical, 10);
        panel.add_css_class("abel-map-panel");
        panel.set_size_request(PANEL, -1);
        panel.set_hexpand(false);
        panel.set_visible(false);
        root.append(&panel);

        let state = State {
            graph: Graph::default(), courses: Vec::new(), coming: Vec::new(), places: crate::state::map_places(), view: View::default(), glide: None, only: None,
            hover: None, chosen: None, lit: Vec::new(), typed: String::new(), found: Vec::new(), chains: false, drag: Drag::None, pointer: (0.0, 0.0),
            size: (0.0, 0.0), glow: None, accent: (0.27, 0.88, 0.63), fitted: false, still: false, moved: false, untouched: true,
        };
        let map = Rc::new(MapView {
            root, area, list, heading, count, panel, card, card_words, said, search, state: RefCell::new(state), ticking: Cell::new(false), troubled: Cell::new(false), tell, me: RefCell::new(std::rc::Weak::new()),
        });
        *map.me.borrow_mut() = Rc::downgrade(&map);

        // Courses or chains.
        let kinds = {
            let weak = Rc::downgrade(&map);
            crate::teach::segment(&[("courses", "Courses"), ("chains", "Chains")], "courses", move |which| {
                if let Some(map) = weak.upgrade() {
                    map.state.borrow_mut().chains = which == "chains";
                    map.state.borrow_mut().lit.clear();
                    map.lists();
                    map.area.queue_draw();
                }
            })
        };
        side.append(&kinds);
        side.append(&map.search);
        side.append(&scroller);

        let tell = map.tell.clone();
        back.connect_clicked(move |_| tell(Act::Map(false)));
        let weak = Rc::downgrade(&map);
        map.search.connect_changed(move |entry| {
            if let Some(map) = weak.upgrade() {
                map.sought(entry.text().as_str());
            }
        });
        let weak = Rc::downgrade(&map);
        nearer.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|map| map.zoom_by(1.3, None)));
        let weak = Rc::downgrade(&map);
        further.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|map| map.zoom_by(1.0 / 1.3, None)));
        let weak = Rc::downgrade(&map);
        whole.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|map| map.fit(None, 3.2)));

        let weak = Rc::downgrade(&map);
        map.area.set_draw_func(move |_, cr, width, height| {
            if let Some(map) = weak.upgrade() {
                map.draw(cr, f64::from(width), f64::from(height));
            }
        });
        let weak = Rc::downgrade(&map);
        map.area.connect_resize(move |_, width, height| {
            if let Some(map) = weak.upgrade() {
                let first = {
                    let mut state = map.state.borrow_mut();
                    state.size = (f64::from(width), f64::from(height));
                    state.glow = None;
                    !state.fitted && !state.graph.nodes.is_empty()
                };
                if first {
                    map.fit_now();
                }
            }
        });

        let drag = gtk::GestureDrag::new();
        let weak = Rc::downgrade(&map);
        drag.connect_drag_begin(move |_, x, y| {
            let Some(map) = weak.upgrade() else { return };
            let mut state = map.state.borrow_mut();
            let (px, py) = state.view.place(x, y);
            let reach = 9.0 / state.view.k + 3.0;
            state.glide = None;
            state.untouched = false;
            state.drag = match state.graph.at(px, py, reach, state.only) {
                Some(at) => Drag::Point { at, moved: false },
                None => Drag::Pan { x: state.view.x, y: state.view.y },
            };
        });
        let weak = Rc::downgrade(&map);
        drag.connect_drag_update(move |gesture, dx, dy| {
            let Some(map) = weak.upgrade() else { return };
            let Some((sx, sy)) = gesture.start_point() else { return };
            let wake = {
                let mut state = map.state.borrow_mut();
                match state.drag {
                    Drag::Pan { x, y } => {
                        (state.view.x, state.view.y) = (x + dx, y + dy);
                        state.glow = None;
                        false
                    }
                    Drag::Point { at, moved } => {
                        if !moved && dx.abs() + dy.abs() < 4.0 {
                            false
                        } else {
                            let (px, py) = state.view.place(sx + dx, sy + dy);
                            if let Some(node) = state.graph.nodes.get_mut(at) {
                                (node.x, node.y) = (px, py);
                            }
                            state.drag = Drag::Point { at, moved: true };
                            state.graph.wake(0.25);
                            state.moved = true;
                            true
                        }
                    }
                    Drag::None => false,
                }
            };
            if wake {
                map.run();
            }
            map.area.queue_draw();
        });
        let weak = Rc::downgrade(&map);
        drag.connect_drag_end(move |_, _, _| {
            let Some(map) = weak.upgrade() else { return };
            // Taken out first: what is borrowed in a `match` stays borrowed for all of it.
            let was = std::mem::replace(&mut map.state.borrow_mut().drag, Drag::None);
            let pressed = match was {
                Drag::Point { at, moved: false } => Some(Some(at)),
                Drag::Pan { x, y } => {
                    let state = map.state.borrow();
                    ((state.view.x - x).abs() + (state.view.y - y).abs() < 3.0).then_some(None) // a click on nothing: nothing is chosen
                }
                _ => None,
            };
            if let Some(at) = pressed {
                map.choose(at);
            }
        });
        map.area.add_controller(drag);

        let motion = gtk::EventControllerMotion::new();
        let weak = Rc::downgrade(&map);
        motion.connect_motion(move |_, x, y| {
            let Some(map) = weak.upgrade() else { return };
            let changed = {
                let mut state = map.state.borrow_mut();
                state.pointer = (x, y);
                if !matches!(state.drag, Drag::None) {
                    return;
                }
                let (px, py) = state.view.place(x, y);
                let over = state.graph.at(px, py, 9.0 / state.view.k + 3.0, state.only);
                (std::mem::replace(&mut state.hover, over) != over).then_some(over.is_some())
            };
            if let Some(on_point) = changed {
                map.area.set_cursor_from_name(Some(if on_point { "pointer" } else { "grab" }));
                map.area.queue_draw();
            }
        });
        let weak = Rc::downgrade(&map);
        motion.connect_leave(move |_| {
            if let Some(map) = weak.upgrade() {
                if map.state.borrow_mut().hover.take().is_some() {
                    map.area.queue_draw();
                }
            }
        });
        map.area.add_controller(motion);

        let wheel = gtk::EventControllerScroll::new(gtk::EventControllerScrollFlags::VERTICAL);
        let weak = Rc::downgrade(&map);
        wheel.connect_scroll(move |_, _, dy| {
            if let Some(map) = weak.upgrade() {
                let at = map.state.borrow().pointer;
                map.zoom_by(if dy < 0.0 { 1.15 } else { 1.0 / 1.15 }, Some(at));
            }
            glib::Propagation::Stop
        });
        map.area.add_controller(wheel);
        map.lists();
        map
    }

    pub fn shown(&self) -> bool {
        self.root.is_visible()
    }

    /// On screen or away. Going away, where the points are is written down.
    pub fn show(&self, shown: bool) {
        self.root.set_visible(shown);
        if shown {
            self.said.set_visible(false);
            self.run();
        } else {
            self.keep();
        }
    }

    /// The brain's colour: what is lit, and the chosen point's ring.
    pub fn set_accent(&self, rgb: (f32, f32, f32)) {
        let rgb = (f64::from(rgb.0), f64::from(rgb.1), f64::from(rgb.2));
        if std::mem::replace(&mut self.state.borrow_mut().accent, rgb) != rgb && self.shown() {
            self.area.queue_draw();
        }
    }

    /// What a button pressed here answered (a refusal, mostly), over the map; empty takes it away.
    pub fn say(&self, text: &str) {
        self.said.set_text(text);
        self.said.set_visible(!text.is_empty());
    }

    /// One course of the map, as the core sends them; with the last, the map is made anew. Points
    /// that were there keep their places. When the core could not read them, the map stays as it is and says so.
    pub fn part(&self, part: Part) {
        if !part.problem.is_empty() {
            self.troubled.set(true);
            self.say(&part.problem);
            return;
        }
        if self.troubled.replace(false) {
            self.say("");
        }
        let done = {
            let mut state = self.state.borrow_mut();
            if part.at <= 1 {
                state.coming.clear();
            }
            if let Some(course) = part.course {
                state.coming.push(course);
            }
            part.at >= part.of
        };
        if !done {
            return;
        }
        let (first, has_size) = {
            let mut state = self.state.borrow_mut();
            let mut places = std::mem::take(&mut state.places);
            places.extend(state.graph.places());
            let courses = std::mem::take(&mut state.coming);
            let only = state.only.and_then(|was| state.courses.get(was).map(|course| course.id)).and_then(|id| courses.iter().position(|course| course.id == id));
            let heat = state.graph.heat;
            state.graph = Graph::build(&courses, &places);
            state.graph.wake(heat); // an answer that comes while it settles does not freeze it half laid out
            state.drag = Drag::None; // it holds a point by its number, and the numbers are new
            state.places = places;
            state.courses = courses;
            state.only = only;
            state.hover = None;
            state.lit.clear();
            state.glow = None;
            state.still = false;
            let typed = state.typed.clone();
            state.found = state.graph.found(&typed, state.only);
            (!state.fitted, state.size.0 > 0.0)
        };
        self.lists();
        self.details();
        let bare = self.state.borrow().graph.bare();
        let none = self.state.borrow().courses.is_empty();
        self.card.set_visible(bare);
        self.card_words.set_text(if none {
            "There is no course yet. A course's plan is its first points here."
        } else {
            "What you check in lessons, and what she keeps about what you understand, becomes points here. For now: the plan, clockwise from the top, the basics innermost."
        });
        if first && has_size {
            self.fit_now();
        }
        self.run();
        self.area.queue_draw();
    }

    /// Where the points are, written down (only when something moved since).
    pub fn keep(&self) {
        let mut state = self.state.borrow_mut();
        if state.moved && !state.graph.nodes.is_empty() {
            state.moved = false;
            crate::state::keep_map_places(&state.graph.places());
        }
    }

    fn less_motion(&self) -> bool {
        !gtk::Settings::default().is_some_and(|settings| settings.is_gtk_enable_animations())
    }

    /// Work the layout out while it moves, a frame at a time; with less motion, all at once.
    fn run(&self) {
        if !self.shown() || self.ticking.get() {
            return;
        }
        if self.less_motion() {
            {
                let mut state = self.state.borrow_mut();
                let mut turns = 0;
                while !state.graph.still() && turns < 600 {
                    let only = state.only;
                    state.graph.tick(only, None);
                    turns += 1;
                }
                if let Some((_, to, _)) = state.glide.take() {
                    state.view = to;
                }
                state.moved |= turns > 0;
                state.glow = None;
                state.still = true;
            }
            self.keep();
            self.area.queue_draw();
            return;
        }
        {
            let state = self.state.borrow();
            if state.graph.still() && state.glide.is_none() {
                return;
            }
        }
        self.ticking.set(true);
        let weak = self.me.borrow().clone();
        self.area.add_tick_callback(move |_, clock| {
            let Some(map) = weak.upgrade() else { return glib::ControlFlow::Break };
            let on = {
                let mut state = map.state.borrow_mut();
                let now = clock.frame_time();
                if !state.graph.still() {
                    let (only, held) = (state.only, if let Drag::Point { at, moved: true } = state.drag { Some(at) } else { None });
                    state.graph.tick(only, held);
                    state.moved = true;
                    state.glow = None;
                }
                if let Some((from, to, began)) = state.glide {
                    let began = began.unwrap_or(now);
                    let part = (now - began) as f64 / GLIDE as f64;
                    state.view = from.towards(to, part);
                    state.glide = if part >= 1.0 { None } else { Some((from, to, Some(began))) };
                    state.glow = None;
                }
                // Come to rest for the first time, and the owner has not looked elsewhere: all of it in view.
                if state.graph.still() && state.glide.is_none() && state.untouched && !state.still {
                    if let Some(bounds) = state.graph.bounds(state.only, None) {
                        let (from, to) = (state.view, fitted(bounds, state.size, 3.2));
                        if (from.k - to.k).abs() > 0.01 || (from.x - to.x).abs() > 4.0 || (from.y - to.y).abs() > 4.0 {
                            state.glide = Some((from, to, None));
                        }
                    }
                    state.still = true;
                }
                map.shown() && (!state.graph.still() || state.glide.is_some())
            };
            map.area.queue_draw();
            if on {
                return glib::ControlFlow::Continue;
            }
            map.ticking.set(false);
            map.keep();
            glib::ControlFlow::Break
        });
    }

    fn glide_to(&self, to: View) {
        {
            let mut state = self.state.borrow_mut();
            let from = state.view;
            state.glide = Some((from, to, None));
        }
        self.run();
    }

    /// Show everything (or these points) whole.
    fn fit(&self, these: Option<Vec<usize>>, closest: f64) {
        let to = {
            let state = self.state.borrow();
            let Some(bounds) = state.graph.bounds(state.only, these.as_deref()) else { return };
            fitted(bounds, state.size, closest)
        };
        self.glide_to(to);
    }

    /// The first look at a map: everything in view at once, no glide.
    fn fit_now(&self) {
        let mut state = self.state.borrow_mut();
        // A map that still settles from scratch is looked at where its points will be: around their groups.
        let Some(bounds) = state.graph.bounds(state.only, None) else { return };
        state.view = fitted(bounds, state.size, 3.2);
        state.fitted = true;
        state.glow = None;
    }

    fn zoom_by(&self, factor: f64, at: Option<(f64, f64)>) {
        {
            let mut state = self.state.borrow_mut();
            let (x, y) = at.unwrap_or((state.size.0 / 2.0, state.size.1 / 2.0));
            state.glide = None;
            state.untouched = false;
            state.view = state.view.zoomed(factor, x, y);
            state.glow = None;
        }
        self.area.queue_draw();
    }

    fn sought(&self, typed: &str) {
        let found = {
            let mut state = self.state.borrow_mut();
            state.typed = typed.trim().to_string();
            state.found = state.graph.found(typed, state.only);
            state.found.clone()
        };
        if !found.is_empty() {
            self.fit(Some(found.into_iter().take(400).collect()), 1.9);
        }
        self.area.queue_draw();
    }

    fn choose(&self, at: Option<usize>) {
        {
            let mut state = self.state.borrow_mut();
            state.chosen = at.and_then(|at| state.graph.nodes.get(at).map(|node| node.id.clone()));
        }
        self.say("");
        self.details();
        self.area.queue_draw();
    }

    /// The list beside the map: the courses (one can be shown alone), or the chains of reasoning.
    fn lists(&self) {
        while let Some(child) = self.list.first_child() {
            self.list.remove(&child);
        }
        let state = self.state.borrow();
        let points = state.graph.nodes.iter().filter(|node| state.only.is_none_or(|only| node.course == only)).count();
        self.heading.set_text(&state.only.and_then(|only| state.graph.courses.get(only)).map_or("Knowledge map".to_string(), |(_, title)| title.clone()));
        self.count.set_text(&format!("{} points", crate::teach::grouped(points as u64)));
        let line = |title: &str, under: &str, on: bool| {
            let button = gtk::Button::new();
            button.set_focus_on_click(false);
            if on {
                button.add_css_class("on");
            }
            let words = gtk::Box::new(gtk::Orientation::Vertical, 0);
            let name = label(title, "abel-map-line", 26);
            name.set_wrap(false);
            name.set_ellipsize(gtk::pango::EllipsizeMode::End);
            words.append(&name);
            words.append(&label(under, "abel-teach-small", 30));
            button.set_child(Some(&words));
            button.set_tooltip_text(Some(title));
            button
        };
        if state.chains {
            if state.graph.chains.is_empty() {
                self.list.append(&label("No chains yet. When the statements of a check build on each other, she keeps them as a chain of reasoning.", "abel-teach-small", 30));
            }
            for (at, chain) in state.graph.chains.iter().enumerate() {
                if state.only.is_some_and(|only| chain.course != only) {
                    continue;
                }
                let group = state.graph.groups.get(chain.group).map_or("", |group| group.name.as_str());
                let button = line(&chain.name, &format!("{} statements, {group}", chain.nodes.len()), state.lit == chain.nodes);
                let weak = self.me.borrow().clone();
                button.connect_clicked(move |_| {
                    let Some(map) = weak.upgrade() else { return };
                    let nodes = map.state.borrow().graph.chains.get(at).map(|chain| chain.nodes.clone()).unwrap_or_default();
                    map.state.borrow_mut().lit = nodes.clone();
                    crate::teach::soon({
                        let map = map.clone();
                        move || map.lists()
                    });
                    map.fit(Some(nodes), 1.9);
                    map.area.queue_draw();
                });
                self.list.append(&button);
            }
            return;
        }
        let of = |course: Option<usize>| {
            let mine = || state.graph.nodes.iter().filter(move |node| course.is_none_or(|course| node.course == course));
            format!("{} steps, {} on record", mine().filter(|node| node.kind == Kind::Step).count(), mine().filter(|node| node.kind != Kind::Step).count())
        };
        let mut rows = vec![(None, "All courses".to_string())];
        rows.extend(state.graph.courses.iter().enumerate().map(|(at, (_, title))| (Some(at), title.clone())));
        for (course, title) in rows {
            if course.is_none() && state.graph.courses.len() < 2 {
                continue;
            }
            let button = line(&title, &of(course), state.only == course);
            let weak = self.me.borrow().clone();
            button.connect_clicked(move |_| {
                let Some(map) = weak.upgrade() else { return };
                {
                    let mut state = map.state.borrow_mut();
                    state.only = course;
                    state.untouched = true;
                    state.still = false;
                    state.lit.clear();
                    state.glow = None;
                    state.graph.wake(0.3);
                    let typed = state.typed.clone();
                    state.found = state.graph.found(&typed, course);
                }
                crate::teach::soon({
                    let map = map.clone();
                    move || map.lists()
                });
                map.fit(None, 3.2);
            });
            self.list.append(&button);
        }
    }

    /// The panel of the chosen point: what it is, where it belongs, and what can be done with it.
    fn details(&self) {
        while let Some(child) = self.panel.first_child() {
            self.panel.remove(&child);
        }
        let state = self.state.borrow();
        let found = state.chosen.as_ref().and_then(|id| state.graph.nodes.iter().position(|node| &node.id == id));
        let Some(at) = found else {
            self.panel.set_visible(false);
            return;
        };
        let node = &state.graph.nodes[at];
        let course = state.courses.get(node.course);
        let group = state.graph.groups.get(node.group).map_or("", |group| group.name.as_str());
        let course_title = course.map_or("", |course| course.title.as_str());
        let top = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let place = label(&if group == course_title { course_title.to_string() } else { format!("{course_title}   {group}") }, "abel-teach-dim", 30);
        place.set_hexpand(true);
        top.append(&place);
        let close = crate::page_view::plain_button("", ButtonKind::Quiet, Some("window-close-symbolic"));
        close.set_tooltip_text(Some("Close"));
        let weak = self.me.borrow().clone();
        close.connect_clicked(move |_| {
            if let Some(map) = weak.upgrade() {
                crate::teach::soon(move || map.choose(None));
            }
        });
        top.append(&close);
        self.panel.append(&top);
        self.panel.append(&label(&node.label, "abel-map-title", 30));
        let what = match node.kind {
            Kind::Step => format!("A step of the plan, {}{}", state_words(&node.state), if node.day.is_empty() { String::new() } else { format!(". Last checked {}", node.day) }),
            Kind::Statement => format!("Something you showed you understand{}", if node.day.is_empty() { String::new() } else { format!(", kept {}", node.day) }),
            Kind::Confusion => format!("A confusion on record, {}{}", if node.look == Look::Repair { "still to repair" } else { "repaired" }, if node.day.is_empty() { String::new() } else { format!(", found {}", node.day) }),
        };
        self.panel.append(&label(&what, "abel-teach-dim", 38));
        let step = node.step.and_then(|step| state.graph.nodes.get(step));
        if let Some(step) = step {
            self.panel.append(&label(&format!("From the step: {}", step.label), "abel-map-text", 38));
        }
        let builds: Vec<&str> = state.graph.edges.iter().filter(|edge| edge.to == at && edge.link != Link::Record).filter_map(|edge| state.graph.nodes.get(edge.from)).map(|n| n.label.as_str()).collect();
        if !builds.is_empty() {
            self.panel.append(&label(&format!("Builds on: {}", builds.iter().map(|title| short(title, 60)).collect::<Vec<_>>().join("; ")), "abel-map-text", 38));
        }
        let places = step.map_or(&node.places, |step| &step.places);
        if !places.is_empty() {
            let chips = gtk::Box::new(gtk::Orientation::Vertical, 6);
            for place in places.iter().take(6) {
                let chip = label(&short(&if place.heading.is_empty() { place.file.clone() } else { format!("{} › {}", place.file, place.heading) }, 44), "abel-map-chip", 44);
                chip.set_halign(gtk::Align::Start);
                chip.set_tooltip_text(Some(&format!("In your material: {}{}", place.file, if place.heading.is_empty() { String::new() } else { format!(", under \"{}\"", place.heading) })));
                chips.append(&crate::teach::place_chip(chip, course.map_or(0, |course| course.id), &place.file, place.open, &self.tell));
            }
            self.panel.append(&chips);
        }
        let buttons = gtk::Box::new(gtk::Orientation::Vertical, 6);
        buttons.set_margin_top(6);
        let add = |button: gtk::Button| {
            button.set_halign(gtk::Align::Start);
            buttons.append(&button);
        };
        let key = &node.key;
        let checked = step.map_or(node.state.as_str(), |step| step.state.as_str()) == "checked";
        match course {
            Some(course) if !course.open => {
                add(run("Open this course", ButtonKind::Secondary, None, format!("/course open {}", course.id), &self.tell));
                self.panel.append(&label("Its lessons and marks are for the open course: open it to go on from this point.", "abel-teach-small", 38));
            }
            Some(_) if node.kind == Kind::Step => {
                let go = run("Continue here", ButtonKind::Primary, None, format!("/course lesson {key}"), &self.tell);
                go.set_tooltip_text(Some("A lesson that starts at this step, when the steps it builds on are behind you"));
                add(go);
                let practise = run("Practice this", ButtonKind::Secondary, None, format!("/course practice {key}"), &self.tell);
                practise.set_sensitive(checked);
                practise.set_tooltip_text(Some(if checked { "A problem on this step: nothing new is taught" } else { "Practice is for a step that was checked in a lesson" }));
                add(practise);
                if matches!(node.state.as_str(), "checked" | "known" | "assumed") {
                    add(run("Teach me this", ButtonKind::Quiet, None, format!("/course mark {key} teach"), &self.tell));
                } else {
                    add(run("I know this", ButtonKind::Quiet, None, format!("/course mark {key} known"), &self.tell));
                }
            }
            Some(_) => {
                let practise = run("Practice its step", ButtonKind::Secondary, None, format!("/course practice {key}"), &self.tell);
                practise.set_sensitive(checked);
                practise.set_tooltip_text(Some(if checked { "A problem on the step this belongs to" } else { "Practice is for a step that was checked in a lesson" }));
                add(practise);
                add(sure_as("Forget this record", &format!("/course forget {}", node.record), "danger", &self.tell));
            }
            None => {}
        }
        self.panel.append(&buttons);
        for (number, chain) in state.graph.chains.iter().enumerate().filter(|(_, chain)| chain.nodes.contains(&at)) {
            let place = chain.nodes.iter().position(|&one| one == at).unwrap_or(0) + 1;
            self.panel.append(&label(&format!("Statement {place} of {} in the chain \"{}\".", chain.nodes.len(), chain.name), "abel-teach-small", 38));
            let show = crate::page_view::plain_button("Show the chain", ButtonKind::Secondary, None);
            show.set_halign(gtk::Align::Start);
            let weak = self.me.borrow().clone();
            show.connect_clicked(move |_| {
                let Some(map) = weak.upgrade() else { return };
                let nodes = map.state.borrow().graph.chains.get(number).map(|chain| chain.nodes.clone()).unwrap_or_default();
                map.state.borrow_mut().lit = nodes.clone();
                map.fit(Some(nodes), 1.9);
                map.area.queue_draw();
            });
            self.panel.append(&show);
        }
        self.panel.set_visible(true);
    }

    fn draw(&self, cr: &cairo::Context, width: f64, height: f64) {
        let mut state = self.state.borrow_mut();
        state.size = (width, height);
        let view = state.view;
        let only = state.only;
        let bare = state.graph.bare();
        // The glows: once, small, and stretched (which softens them); made anew only when something moved.
        if state.glow.is_none() {
            let (gw, gh) = ((width / 4.0).ceil().max(1.0) as i32, (height / 4.0).ceil().max(1.0) as i32);
            if let Ok(surface) = cairo::ImageSurface::create(cairo::Format::ARgb32, gw, gh) {
                if let Ok(small) = cairo::Context::new(&surface) {
                    small.set_operator(cairo::Operator::Add);
                    for (at, group) in state.graph.groups.iter().enumerate() {
                        let Some((x, y, reach)) = state.graph.glow(at, only) else { continue };
                        let (sx, sy, r) = ((x * view.k + view.x) / 4.0, (y * view.k + view.y) / 4.0, (reach * 1.35 + 40.0) * view.k / 4.0);
                        if sx + r < 0.0 || sy + r < 0.0 || sx - r > f64::from(gw) || sy - r > f64::from(gh) {
                            continue;
                        }
                        let strength = if bare { 0.10 } else { 0.26 };
                        let (red, green, blue) = hsl(group.hue, 0.7, 0.5);
                        let glow = cairo::RadialGradient::new(sx, sy, 0.0, sx, sy, r);
                        glow.add_color_stop_rgba(0.0, red, green, blue, strength);
                        glow.add_color_stop_rgba(0.55, red, green, blue, strength * 0.42);
                        glow.add_color_stop_rgba(1.0, red, green, blue, 0.0);
                        let _ = small.set_source(&glow);
                        small.arc(sx, sy, r, 0.0, TAU);
                        let _ = small.fill();
                    }
                }
                state.glow = Some(surface);
            }
        }
        if let Some(glow) = &state.glow {
            let _ = cr.save();
            cr.scale(4.0, 4.0);
            let _ = cr.set_source_surface(glow, 0.0, 0.0);
            cr.source().set_filter(cairo::Filter::Bilinear);
            let _ = cr.paint();
            let _ = cr.restore();
        }
        let graph = &state.graph;
        let lit: HashSet<usize> = state.lit.iter().copied().collect();
        let found: HashSet<usize> = state.found.iter().copied().collect();
        let seeking = state.typed.chars().count() >= 2;
        let chosen = state.chosen.as_ref().and_then(|id| graph.nodes.iter().position(|node| &node.id == id));
        let dimmed = |at: usize| (!lit.is_empty() && !lit.contains(&at)) || (seeking && !found.contains(&at));
        let on_screen = |x: f64, y: f64, pad: f64| x > -pad && y > -pad && x < width + pad && y < height + pad;
        let to_screen = |x: f64, y: f64| (x * view.k + view.x, y * view.k + view.y);
        let size_of = |at: usize| graph.nodes[at].radius() * view.k.sqrt() * if Some(at) == state.hover || Some(at) == chosen { 1.5 } else { 1.0 };
        let shown = |at: usize| only.is_none_or(|only| graph.nodes[at].course == only);
        let accent = state.accent;

        // Links first, under the points. An arrow points at what builds on the other end.
        for edge in &graph.edges {
            if !shown(edge.from) || !shown(edge.to) {
                continue;
            }
            let on = lit.contains(&edge.from) && lit.contains(&edge.to) && edge.link != Link::Needs;
            let touches = Some(edge.from) == state.hover || Some(edge.to) == state.hover || Some(edge.from) == chosen || Some(edge.to) == chosen;
            if edge.link == Link::Record && view.k < 0.3 && !touches {
                continue;
            }
            let (x1, y1) = to_screen(graph.nodes[edge.from].x, graph.nodes[edge.from].y);
            let (x2, y2) = to_screen(graph.nodes[edge.to].x, graph.nodes[edge.to].y);
            if !on_screen(x1, y1, 40.0) && !on_screen(x2, y2, 40.0) {
                continue;
            }
            let faded = !on && (dimmed(edge.from) || dimmed(edge.to));
            let (alpha, wide) = match (on, faded, edge.link) {
                (true, _, _) => (1.0, 2.0),
                (_, true, _) => (0.03, 0.8),
                // A long line from one unit to another is faint until one of its ends is asked about: the rows
                // already say what comes first, and forty of them at full strength hide everything else.
                (_, _, Link::Needs) if graph.nodes[edge.from].home != graph.nodes[edge.to].home => (if touches { 0.8 } else { 0.10 }, if touches { 1.4 } else { 1.0 }),
                (_, _, Link::Needs) => (if touches { 0.55 } else { 0.22 }, 1.0),
                (_, _, Link::Chain) => (if touches { 0.6 } else { 0.30 }, 1.0),
                (_, _, Link::Record) => (if touches { 0.25 } else { 0.07 }, 0.7),
            };
            if on {
                cr.set_source_rgba(accent.0, accent.1, accent.2, 1.0);
            } else {
                cr.set_source_rgba(1.0, 1.0, 1.0, alpha);
            }
            cr.set_line_width(wide);
            cr.move_to(x1, y1);
            cr.line_to(x2, y2);
            let _ = cr.stroke();
            // The head: on every link with a direction, once it is large enough to be read.
            if edge.link != Link::Record && !faded && (edge.link == Link::Needs || view.k > 0.5 || on || touches) {
                let head = if on { 8.0 } else { (4.5 + view.k * 1.6).min(8.0) };
                if let Some([tip, left, right]) = arrow(x1, y1, x2, y2, size_of(edge.to) + 2.5, head) {
                    if on {
                        cr.set_source_rgba(accent.0, accent.1, accent.2, 1.0);
                    } else {
                        cr.set_source_rgba(1.0, 1.0, 1.0, (alpha * 2.2).min(0.85));
                    }
                    cr.move_to(tip.0, tip.1);
                    cr.line_to(left.0, left.1);
                    cr.line_to(right.0, right.1);
                    cr.close_path();
                    let _ = cr.fill();
                }
            }
        }

        for (at, node) in graph.nodes.iter().enumerate() {
            if !shown(at) {
                continue;
            }
            let (x, y) = to_screen(node.x, node.y);
            if !on_screen(x, y, 30.0) {
                continue;
            }
            let (r, dim) = (size_of(at), dimmed(at));
            let hue = graph.groups.get(node.group).map_or(0.0, |group| group.hue);
            let look = if bare { Look::Dim } else { node.look };
            if look == Look::Current {
                let halo = cairo::RadialGradient::new(x, y, 0.0, x, y, r * 4.5);
                halo.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.55);
                halo.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0);
                let _ = cr.set_source(&halo);
                cr.arc(x, y, r * 4.5, 0.0, TAU);
                let _ = cr.fill();
            }
            let bright = matches!(look, Look::Bright | Look::Current);
            let (red, green, blue) = if look == Look::Current { (1.0, 1.0, 1.0) } else { hsl(hue, if bright { 0.62 } else { 0.30 }, if bright { if node.kind == Kind::Step { 0.76 } else { 0.66 } } else if node.unit { 0.50 } else { 0.40 }) };
            cr.set_source_rgba(red, green, blue, if dim { 0.12 } else if bright { 1.0 } else { 0.8 });
            cr.arc(x, y, r, 0.0, TAU);
            let _ = cr.fill();
            if look == Look::Repair {
                cr.set_source_rgba(0.90, 0.71, 0.31, if dim { 0.2 } else { 1.0 });
                cr.set_line_width(1.4);
                cr.arc(x, y, r + 2.0, 0.0, TAU);
                let _ = cr.stroke();
            }
            if Some(at) == chosen {
                cr.set_source_rgba(accent.0, accent.1, accent.2, 1.0);
                cr.set_line_width(1.6);
                cr.arc(x, y, r + 4.0, 0.0, TAU);
                let _ = cr.stroke();
            }
        }

        // Words: a group's name always; a point's by how near the view is, or when it is asked about.
        cr.select_font_face(FONT, cairo::FontSlant::Normal, cairo::FontWeight::Bold);
        cr.set_font_size((11.0 + view.k * 4.0).clamp(9.5, 15.0));
        // A name that would run into one already written is left out until the view is nearer; the
        // group of the point under the pointer or chosen is written first, so it is never the one left out.
        let wanted = state.hover.or(chosen).and_then(|at| graph.nodes.get(at)).map(|node| node.group);
        let mut taken: Vec<(f64, f64, f64, f64)> = Vec::new();
        let mut order: Vec<usize> = (0..graph.groups.len()).collect();
        order.sort_by_key(|&at| Some(at) != wanted);
        for at in order {
            let group = &graph.groups[at];
            if only.is_some_and(|only| group.course != only) || (graph.groups.iter().filter(|g| g.course == group.course).count() == 1 && only.is_some()) {
                continue;
            }
            let Some((x, y, reach)) = graph.glow(at, only) else { continue };
            let (sx, sy) = to_screen(x, y - reach - 14.0);
            if !on_screen(sx, sy, 120.0) {
                continue;
            }
            let name = short(&group.name, if view.k < 0.9 && Some(at) != wanted { 24 } else { 40 });
            let wide = cr.text_extents(&name).map_or(0.0, |extents| extents.width());
            let rect = (sx - wide / 2.0 - 6.0, sy - 14.0, sx + wide / 2.0 + 6.0, sy + 5.0);
            if taken.iter().any(|other| rect.0 < other.2 && other.0 < rect.2 && rect.1 < other.3 && other.1 < rect.3) {
                continue;
            }
            taken.push(rect);
            let (red, green, blue) = hsl(group.hue, 0.45, 0.8);
            cr.set_source_rgba(red, green, blue, if view.k > 1.6 { 0.35 } else { 0.8 });
            cr.move_to(sx - wide / 2.0, sy);
            let _ = cr.show_text(&name);
        }
        cr.select_font_face(FONT, cairo::FontSlant::Normal, cairo::FontWeight::Normal);
        cr.set_font_size(12.0);
        let mut written = 0;
        for (at, node) in graph.nodes.iter().enumerate() {
            if !shown(at) {
                continue;
            }
            let asked = Some(at) == state.hover || Some(at) == chosen || lit.contains(&at) || (seeking && found.contains(&at) && view.k > 0.7);
            if !asked && (dimmed(at) || !labelled(node.kind, view.k) || written > 400) {
                continue;
            }
            let (x, y) = to_screen(node.x, node.y);
            if !on_screen(x, y, 100.0) {
                continue;
            }
            written += 1;
            // A statement of the chain that is lit says which place it has in it: 1 is the base.
            let place = state.lit.iter().position(|&one| one == at).map_or(String::new(), |place| format!("{}  ", place + 1));
            let words = format!("{place}{}", short(&node.label, if asked { 80 } else { 44 }));
            let wide = cr.text_extents(&words).map_or(0.0, |extents| extents.width());
            let lift = size_of(at) + if asked { 12.0 } else { 6.0 };
            if asked {
                // Kept inside the map's edges, on a plate of its own so that it can be read over anything.
                let left = (x - wide / 2.0 - 7.0).clamp(4.0, (width - wide - 18.0).max(4.0));
                cr.set_source_rgba(0.04, 0.05, 0.06, 0.92);
                rounded(cr, left, y - lift - 15.0, wide + 14.0, 21.0, 7.0);
                let _ = cr.fill();
                cr.set_source_rgba(0.93, 0.95, 0.96, 1.0);
                cr.move_to(left + 7.0, y - lift);
            } else {
                if node.kind == Kind::Step {
                    cr.set_source_rgba(0.86, 0.89, 0.92, 0.85);
                } else {
                    cr.set_source_rgba(0.67, 0.70, 0.75, 0.75);
                }
                cr.move_to(x - wide / 2.0, y - lift);
            }
            let _ = cr.show_text(&words);
        }
    }
}
