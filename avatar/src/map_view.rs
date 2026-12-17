//! The knowledge map on screen: the galaxies, turned and flown into with the pointer or the keys, the
//! list beside them (courses, or chains of reasoning), the search field, and the panel of the chosen point.
//!
//! Where a point is, is decided in `galaxy.rs`, and the picture is painted in `sky.rs`; this file holds
//! what the owner does and the clock. Every button is one of the core's `/course` commands. The clock
//! runs only while the map is on screen, in the window that is being used.

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::rc::Rc;
use std::time::{Duration, Instant};

use gtk::glib;
use gtk::prelude::*;
use gtk::subclass::prelude::ObjectSubclassIsExt;
use gtk4 as gtk;

use crate::galaxy::{self, Eye};
use crate::map::{Course, Graph, Kind, Link, Look, Part};
use crate::sky::{self, Go, Hit, Painter, Scene, Sky};
use crate::pages::Kind as ButtonKind;
use crate::teach::{label, run, sure_as, Act, Tell};

pub const CSS: &str = "
.abel-map-side { padding: 6px 12px 14px 16px; }
.abel-teach .abel-map-sky:focus-visible { outline: 2px solid alpha(@abel_accent, 0.6); outline-offset: -3px; }
.abel-map-panel { padding: 10px 18px 16px 18px; box-shadow: inset 1px 0 0 rgba(255, 255, 255, 0.06); }
.abel-teach .abel-map-list button { background-image: none; background-color: transparent; border: none; outline: none; box-shadow: none; border-radius: 8px; padding: 6px 9px; min-height: 0; transition: background-color 150ms ease; }
.abel-teach .abel-map-list button:hover { background-color: rgba(255, 255, 255, 0.045); }
.abel-teach .abel-map-list button.on { background-color: rgba(255, 255, 255, 0.08); }
.abel-map-chain { padding: 2px 9px 8px 9px; }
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
/// Seconds: the view glides to a place, the light comes in along the arms, a step lights up.
const GLIDE: f64 = 0.42;
const ARRIVE: f64 = 2.2;
const LIGHT_UP: f64 = 0.9;
/// How fast it turns by itself, in radians a second.
const TURN: f64 = 0.018;
/// Nearer than this many times the view of all of it, it turns about what is looked at, so that it does not drift away.
const FAR_ENOUGH: f64 = 1.25;
/// The legend along the top, and the buttons along the bottom.
const TOP: f64 = 44.0;
const BOTTOM: f64 = 24.0;
const CARD: f64 = 84.0;
/// The nearest a view of everything, and one of a few points, comes.
const WHOLE: f64 = 900.0;
const CLOSE: f64 = 1150.0;
/// The statements of a chain go round one step, close together.
const CHAIN: f64 = 2800.0;
/// A place of a galaxy: the galaxy's middle, and the place in it.
type At = ((f64, f64), galaxy::P3);

/// What the pointer is doing to the map: where the view was, and what was pressed.
#[derive(Clone, Copy)]
enum Drag {
    None,
    Turn { was: Eye, on: Option<Hit>, about: Option<At>, moved: bool },
    Move { was: Eye },
}

/// All that goes by itself, in seconds: only `pass` moves it, so that nothing jumps after a rest.
#[derive(Default)]
struct Motion {
    time: f64,
    arrived: f64,
    glide: Option<(Eye, Eye, f64)>,
    /// Steps that became known with the core's last answer (by name), and for how long they have lit up.
    fresh: Vec<(String, f64)>,
}

impl Motion {
    fn pass(&mut self, seconds: f64, eye: &mut Eye) {
        self.time += seconds;
        if let Some((from, to, spent)) = self.glide {
            let spent = spent + seconds;
            *eye = from.towards(to, spent / GLIDE);
            self.glide = (spent < GLIDE).then_some((from, to, spent));
        }
        if self.arrived < ARRIVE {
            self.arrived += seconds;
        } else {
            self.fresh.iter_mut().for_each(|one| one.1 += seconds);
            self.fresh.retain(|one| one.1 < LIGHT_UP);
        }
    }

    /// Everything where it was going to (the light has come in, the view is there).
    fn end(&mut self, eye: &mut Eye) {
        if let Some((_, to, _)) = self.glide.take() {
            *eye = to;
        }
        self.arrived = ARRIVE;
        self.fresh.clear();
    }

    fn light(&self) -> f64 {
        1.0 - (1.0 - (self.arrived / ARRIVE).min(1.0)).powi(3)
    }

    fn busy(&self) -> bool {
        self.glide.is_some() || self.arrived < ARRIVE || !self.fresh.is_empty()
    }
}

/// When the next picture is due: never while it cannot be seen, is not being used, or is to stand still.
/// A picture costs about 4 ms with GTK's CPU renderer, so there are 30 a second only while something is on its way,
/// 15 while a light runs along the links of a point, and 12 while all it does is turn, by about a pixel each.
fn pace(seen: bool, used: bool, less: bool, busy: bool, asked: bool) -> Option<Duration> {
    (seen && used && !less).then(|| Duration::from_millis(if busy { 33 } else if asked { 66 } else { 83 }))
}

struct State {
    graph: Graph,
    sky: Sky,
    courses: Vec<Course>,
    coming: Vec<Course>,
    eye: Eye,
    motion: Motion,
    only: Option<usize>,
    hover: Option<Hit>,
    /// The chosen point, by its lasting name (the points are made anew with every answer of the core).
    chosen: Option<String>,
    lit: Vec<usize>,
    typed: String,
    found: Vec<usize>,
    chains: bool,
    drag: Drag,
    pointer: (f64, f64),
    size: (f64, f64),
    accent: (f64, f64, f64),
    /// There was a first look at it.
    fitted: bool,
    /// The owner looks at all of it, and it stays whole when the window or the plan changes.
    whole: bool,
}

impl State {
    fn chosen_at(&self) -> Option<usize> {
        self.chosen.as_ref().and_then(|id| self.graph.nodes.iter().position(|node| &node.id == id))
    }

    /// Points that are drawn and clicked however small they are.
    fn kept(&self, at: usize) -> bool {
        self.lit.contains(&at) || (self.seeking() && self.found.binary_search(&at).is_ok()) || self.graph.nodes.get(at).is_some_and(|node| self.chosen.as_ref() == Some(&node.id))
    }

    fn pick(&self, at: (f64, f64)) -> Option<Hit> {
        sky::pick(&self.graph, &self.eye, self.only, |at| self.kept(at), at)
    }

    /// What a drag turns the map about: nothing in particular while all of it is in view; close up the chosen
    /// point, else the one nearest to the middle of the map, so that what is looked at does not fly off.
    fn looked_at(&self) -> Option<At> {
        if self.eye.k <= self.fitted(None).k * FAR_ENOUGH {
            return None;
        }
        let spots = sky::spots(&self.graph, &self.eye, self.only, |at| self.kept(at));
        let off = |at: usize| spots[at].map(|spot| (spot.x - self.size.0 / 2.0).hypot(spot.y - self.size.1 / 2.0));
        let chosen = self.chosen_at().filter(|&at| spots[at].is_some_and(|spot| spot.x >= 0.0 && spot.y >= 0.0 && spot.x <= self.size.0 && spot.y <= self.size.1));
        let at = chosen.or_else(|| (0..spots.len()).filter_map(|at| off(at).map(|off| (at, off))).min_by(|a, b| a.1.total_cmp(&b.1)).map(|one| one.0))?;
        Some((galaxy::centre(self.graph.nodes[at].course), self.graph.nodes[at].place))
    }

    fn seeking(&self) -> bool {
        self.typed.chars().count() >= 2
    }

    /// The view that shows all of it (or these points), clear of what lies along its edges.
    fn fitted(&self, these: Option<&[usize]>) -> Eye {
        let bottom = if self.graph.bare() { CARD } else { BOTTOM };
        let spots = sky::outline(&self.graph, &self.eye, self.only, these);
        let eye = self.eye.fitted(&spots, (self.size.0, self.size.1 - TOP - bottom), match these { None => WHOLE, Some(these) if these == self.lit => CHAIN, _ => CLOSE });
        if spots.is_empty() { eye } else { Eye { y: eye.y + TOP, ..eye } }
    }

    /// Whether it turns by itself: not while something is looked at or held.
    fn turns(&self) -> bool {
        self.hover.is_none() && self.chosen.is_none() && self.lit.is_empty() && !self.seeking() && matches!(self.drag, Drag::None)
    }

    fn glide(&mut self, to: Eye) {
        self.motion.glide = Some((self.eye, to, 0.0));
    }

    /// A point that would be off the map or at its very edge is brought in.
    fn bring_in(&mut self, at: usize) {
        let Some(node) = self.graph.nodes.get(at) else { return };
        let eye = self.motion.glide.map_or(self.eye, |glide| glide.1);
        let (x, y, _) = eye.project(galaxy::centre(node.course), node.place);
        let within = |at: f64, from: f64, to: f64| at.clamp(from, to.max(from));
        let (nx, ny) = (within(x, 90.0, self.size.0 - 90.0), within(y, TOP + 30.0, self.size.1 - 70.0));
        if (nx, ny) != (x, y) {
            self.glide(Eye { x: eye.x + nx - x, y: eye.y + ny - y, ..eye });
        }
    }
}

/// A drawing area that is drawn with GTK's own nodes instead of cairo.
mod canvas {
    use super::*;
    use gtk::subclass::prelude::*;

    type Draw = Box<dyn Fn(&gtk::Snapshot)>;

    #[derive(Default)]
    pub struct Canvas {
        pub draw: RefCell<Option<Draw>>,
    }

    #[glib::object_subclass]
    impl ObjectSubclass for Canvas {
        const NAME: &'static str = "AbelCanvas";
        type Type = super::Canvas;
        type ParentType = gtk::DrawingArea;
    }

    impl ObjectImpl for Canvas {}
    impl DrawingAreaImpl for Canvas {}

    impl WidgetImpl for Canvas {
        fn snapshot(&self, to: &gtk::Snapshot) {
            if let Some(draw) = self.draw.borrow().as_ref() {
                draw(to);
            }
        }
    }
}

glib::wrapper! {
    pub struct Canvas(ObjectSubclass<canvas::Canvas>) @extends gtk::DrawingArea, gtk::Widget, @implements gtk::Accessible, gtk::Buildable, gtk::ConstraintTarget;
}

pub struct MapView {
    pub root: gtk::Box,
    area: Canvas,
    /// What lies over the map, where no name may be written; the legend is the first.
    over: [gtk::Widget; 2],
    /// How wide the legend is: hidden it has no width.
    legend: Cell<i32>,
    list: gtk::Box,
    heading: gtk::Label,
    count: gtk::Label,
    panel: gtk::Box,
    card: gtk::Box,
    card_words: gtk::Label,
    said: gtk::Label,
    search: gtk::Entry,
    state: RefCell<State>,
    painter: RefCell<Painter>,
    clock: RefCell<Option<glib::SourceId>>,
    /// When the last picture was made; none after a rest.
    last: Cell<Option<Instant>>,
    /// Tells when the window is used or left: kept while the map is in it.
    watch: RefCell<Option<(gtk::Window, glib::SignalHandlerId)>>,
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

/// Words cut to what a point's label may take.
fn short(text: &str, chars: usize) -> String {
    if text.chars().count() <= chars {
        return text.to_string();
    }
    let cut: String = text.chars().take(chars.saturating_sub(1)).collect();
    format!("{}…", cut.trim_end())
}

/// What the numbers on the map say: the picked chain's statements, the base first.
fn statements(graph: &Graph, nodes: &[usize], chars: i32) -> gtk::Box {
    let all = gtk::Box::new(gtk::Orientation::Vertical, 5);
    all.add_css_class("abel-map-chain");
    for (n, node) in nodes.iter().filter_map(|&at| graph.nodes.get(at)).enumerate() {
        all.append(&label(&format!("{}. {}", n + 1, short(&node.label, 160)), "abel-teach-small", chars));
    }
    all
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
        let back = crate::page_view::plain_button("Back to the course", ButtonKind::Quiet, Some("left"));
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
        let area: Canvas = glib::Object::new();
        area.set_hexpand(true);
        area.set_vexpand(true);
        area.set_focusable(true);
        area.set_overflow(gtk::Overflow::Hidden); // GTK's nodes are not cut at the edge by themselves
        area.add_css_class("abel-map-sky");
        area.update_property(&[gtk::accessible::Property::Label("Knowledge map"), gtk::accessible::Property::Description("Arrow keys go from step to step, Enter goes into what circles a step, plus and minus zoom, 0 shows everything")]);
        let over = gtk::Overlay::new();
        over.set_child(Some(&area));
        over.set_hexpand(true);
        let legend = gtk::Label::new(None);
        legend.set_markup("<span foreground='#ffffff'>●</span> you know this   <span foreground='#a0b0cc'>○</span> still ahead   <span foreground='#e6b450'>◎</span> to repair   <span foreground='#ffffff'>◉</span> you are here   drag to turn, Shift to move");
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
        let (nearer, further) = (gtk::Button::new(), gtk::Button::new());
        nearer.set_child(Some(&crate::icons::icon("plus", 14)));
        further.set_child(Some(&crate::icons::icon("minus", 14)));
        nearer.set_tooltip_text(Some("Nearer"));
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
            graph: Graph::default(), sky: Sky::default(), courses: Vec::new(), coming: Vec::new(), eye: Eye::default(), motion: Motion::default(), only: None,
            hover: None, chosen: None, lit: Vec::new(), typed: String::new(), found: Vec::new(), chains: false, drag: Drag::None, pointer: (0.0, 0.0),
            size: (0.0, 0.0), accent: (0.27, 0.88, 0.63), fitted: false, whole: true,
        };
        let map = Rc::new(MapView {
            over: [legend.upcast(), keys.upcast()], legend: Cell::new(0), root, area, list, heading, count, panel, card, card_words, said, search, state: RefCell::new(state), painter: RefCell::new(Painter::new()), clock: RefCell::new(None), last: Cell::new(None), watch: RefCell::new(None), troubled: Cell::new(false), tell, me: RefCell::new(std::rc::Weak::new()),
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
                    map.tick();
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
        whole.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|map| map.fit(None)));

        let weak = Rc::downgrade(&map);
        map.area.imp().draw.replace(Some(Box::new(move |to| weak.upgrade().into_iter().for_each(|map| map.draw(to)))));
        let weak = Rc::downgrade(&map);
        map.area.connect_resize(move |_, width, height| {
            if let Some(map) = weak.upgrade() {
                map.resized((f64::from(width), f64::from(height)));
            }
        });
        let weak = Rc::downgrade(&map);
        map.area.connect_map(move |area| {
            let Some(map) = weak.upgrade() else { return };
            if let Some(window) = area.root().and_downcast::<gtk::Window>() {
                let weak = weak.clone();
                let told = window.connect_is_active_notify(move |_| weak.upgrade().into_iter().for_each(|map| map.tick()));
                map.unwatch(Some((window, told)));
            }
            map.tick();
        });
        let weak = Rc::downgrade(&map);
        map.area.connect_unmap(move |_| {
            if let Some(map) = weak.upgrade() {
                map.unwatch(None);
                map.rest();
            }
        });
        if let Some(settings) = gtk::Settings::default() {
            let weak = Rc::downgrade(&map);
            settings.connect_gtk_enable_animations_notify(move |_| weak.upgrade().into_iter().for_each(|map| map.tick()));
        }
        map.pointer_and_keys();
        map.lists();
        map
    }

    /// Drag turns, with Shift or the middle button it moves; the wheel zooms; a click chooses; the keys do all of it too.
    fn pointer_and_keys(self: &Rc<Self>) {
        let drag = gtk::GestureDrag::new();
        drag.set_button(0);
        let weak = Rc::downgrade(self);
        drag.connect_drag_begin(move |gesture, x, y| {
            let shift = gesture.current_event_state().contains(gtk::gdk::ModifierType::SHIFT_MASK);
            weak.upgrade().into_iter().for_each(|map| map.pressed(gesture.current_button(), shift, (x, y)));
        });
        let weak = Rc::downgrade(self);
        drag.connect_drag_update(move |_, dx, dy| weak.upgrade().into_iter().for_each(|map| map.dragged(dx, dy)));
        let weak = Rc::downgrade(self);
        drag.connect_drag_end(move |_, _, _| weak.upgrade().into_iter().for_each(|map| map.released()));
        self.area.add_controller(drag);

        let motion = gtk::EventControllerMotion::new();
        let weak = Rc::downgrade(self);
        motion.connect_motion(move |_, x, y| {
            if let Some(map) = weak.upgrade() {
                map.pointed((x, y));
            }
        });
        let weak = Rc::downgrade(self);
        motion.connect_leave(move |_| {
            let Some(map) = weak.upgrade() else { return };
            let was = map.state.borrow_mut().hover.take();
            if was.is_some() {
                map.tick();
            }
        });
        self.area.add_controller(motion);

        let wheel = gtk::EventControllerScroll::new(gtk::EventControllerScrollFlags::VERTICAL);
        let weak = Rc::downgrade(self);
        wheel.connect_scroll(move |_, _, dy| {
            if let Some(map) = weak.upgrade() {
                let at = map.state.borrow().pointer;
                map.zoom_by(1.15f64.powf(-dy.clamp(-3.0, 3.0)), Some(at));
            }
            glib::Propagation::Stop
        });
        self.area.add_controller(wheel);

        let keys = gtk::EventControllerKey::new();
        let weak = Rc::downgrade(self);
        keys.connect_key_pressed(move |_, key, _, held| {
            use gtk::gdk::{Key, ModifierType};
            let Some(map) = weak.upgrade() else { return glib::Propagation::Proceed };
            if held.intersects(ModifierType::CONTROL_MASK | ModifierType::ALT_MASK | ModifierType::SUPER_MASK) {
                return glib::Propagation::Proceed;
            }
            match key {
                Key::Left | Key::KP_Left => map.go(Go::Back),
                Key::Right | Key::KP_Right => map.go(Go::On),
                Key::Up | Key::KP_Up => map.go(Go::Base),
                Key::Down | Key::KP_Down => map.go(Go::Over),
                Key::Return | Key::KP_Enter => map.go(Go::In),
                Key::plus | Key::equal | Key::KP_Add => map.zoom_by(1.3, None),
                Key::minus | Key::KP_Subtract => map.zoom_by(1.0 / 1.3, None),
                Key::_0 | Key::KP_0 => map.fit(None),
                _ => return glib::Propagation::Proceed,
            }
            glib::Propagation::Stop
        });
        self.area.add_controller(keys);
    }

    fn pressed(&self, button: u32, shift: bool, at: (f64, f64)) {
        self.area.grab_focus();
        let mut state = self.state.borrow_mut();
        state.motion.glide = None;
        state.drag = match button {
            gtk::gdk::BUTTON_PRIMARY if !shift => Drag::Turn { was: state.eye, on: state.pick(at), about: state.looked_at(), moved: false },
            gtk::gdk::BUTTON_PRIMARY | gtk::gdk::BUTTON_MIDDLE => Drag::Move { was: state.eye },
            _ => Drag::None,
        };
    }

    fn dragged(&self, dx: f64, dy: f64) {
        {
            let mut state = self.state.borrow_mut();
            let drag = state.drag;
            match drag {
                Drag::Turn { was, on, about, moved } if moved || dx.abs() + dy.abs() >= 4.0 => {
                    state.eye = was.turned(dx, dy, about);
                    state.drag = Drag::Turn { was, on, about, moved: true };
                }
                Drag::Move { was } => {
                    state.eye = Eye { x: was.x + dx, y: was.y + dy, ..was };
                    state.whole = false;
                }
                _ => return,
            }
        }
        self.tick();
    }

    fn released(&self) {
        let (was, several) = {
            let mut state = self.state.borrow_mut();
            (std::mem::replace(&mut state.drag, Drag::None), state.only.is_none() && state.graph.courses.len() > 1)
        };
        match was {
            Drag::Turn { on: Some(Hit::Point(at)), moved: false, .. } => self.choose(Some(at)),
            Drag::Turn { on: Some(Hit::Core(course)), moved: false, .. } if several => self.alone(Some(course)),
            Drag::Turn { moved: false, .. } => self.choose(None), // a click on nothing: nothing is chosen
            Drag::Turn { .. } => {
                // Seen more from above it is higher: what was whole is whole again.
                let mut state = self.state.borrow_mut();
                if state.whole {
                    let to = state.fitted(None);
                    state.glide(to);
                }
                drop(state);
                self.tick();
            }
            _ => self.tick(),
        }
    }

    fn pointed(&self, at: (f64, f64)) {
        let over = {
            let mut state = self.state.borrow_mut();
            state.pointer = at;
            if !matches!(state.drag, Drag::None) {
                return;
            }
            let several = state.only.is_none() && state.graph.courses.len() > 1;
            let over = state.pick(at).filter(|hit| several || matches!(hit, Hit::Point(_)));
            if std::mem::replace(&mut state.hover, over) == over {
                return;
            }
            over
        };
        self.area.set_cursor_from_name(Some(if over.is_some() { "pointer" } else { "grab" }));
        self.tick();
    }

    fn go(&self, go: Go) {
        let to = {
            let state = self.state.borrow();
            sky::next(&state.graph, state.chosen_at(), go, state.only)
        };
        if to.is_some() {
            self.state.borrow_mut().hover = None; // the keys lead now, wherever the pointer was left
            self.choose(to);
        }
    }

    pub fn shown(&self) -> bool {
        self.root.is_visible()
    }

    /// On screen or away. Each time it opens, the light comes in from the rim.
    pub fn show(&self, shown: bool) {
        if shown {
            self.said.set_visible(false);
            self.state.borrow_mut().motion.arrived = 0.0;
        }
        self.root.set_visible(shown);
    }

    /// The brain's colour: what is lit, and the chosen point's ring.
    pub fn set_accent(&self, rgb: (f32, f32, f32)) {
        let rgb = (f64::from(rgb.0), f64::from(rgb.1), f64::from(rgb.2));
        if std::mem::replace(&mut self.state.borrow_mut().accent, rgb) != rgb && self.shown() {
            self.tick();
        }
    }

    /// What a button pressed here answered (a refusal, mostly), over the map; empty takes it away.
    pub fn say(&self, text: &str) {
        self.said.set_text(text);
        self.said.set_visible(!text.is_empty());
    }

    /// One course of the map, as the core sends them; with the last, the map is made anew, and what
    /// became known since the last one lights up. The view and the choice stay. When the core could not read them, the map stays as it is and says so.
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
        {
            let mut state = self.state.borrow_mut();
            let courses = std::mem::take(&mut state.coming);
            let only = state.only.and_then(|was| state.courses.get(was).map(|course| course.id)).and_then(|id| courses.iter().position(|course| course.id == id));
            let before: HashMap<&str, Look> = state.graph.nodes.iter().map(|node| (node.id.as_str(), node.look)).collect();
            let graph = Graph::build(&courses);
            let dim = |id: &str| before.get(id) == Some(&Look::Dim) || before.get(id) == Some(&Look::Current);
            let fresh: Vec<(String, f64)> = graph.nodes.iter().filter(|node| node.kind == Kind::Step && node.look == Look::Bright && dim(&node.id)).map(|node| (node.id.clone(), 0.0)).collect();
            state.motion.fresh.extend(fresh);
            let chain: Vec<String> = state.lit.iter().filter_map(|&at| state.graph.nodes.get(at)).map(|node| node.id.clone()).collect();
            if graph.courses != state.graph.courses || graph.nodes.len() != state.graph.nodes.len() {
                state.sky = Sky::of(&graph);
            } else if graph.nodes.iter().zip(&state.graph.nodes).any(|(now, was)| now.id != was.id || now.along != was.along || now.place != was.place) {
                state.sky = Sky::of(&graph);
            }
            let lit: Vec<usize> = chain.iter().filter_map(|id| graph.nodes.iter().position(|node| &node.id == id)).collect();
            state.lit = if lit.len() == chain.len() { lit } else { Vec::new() };
            let moved = only != state.only || courses.len() != state.courses.len();
            // A course that was there is gone or stands elsewhere: what was looked at is no longer in that place.
            let displaced = state.courses.iter().enumerate().any(|(at, was)| courses.get(at).map(|course| course.id) != Some(was.id));
            let place = |graph: &Graph, at: usize| (graph.nodes[at].course, graph.nodes[at].place);
            let chosen_was = state.chosen_at().map(|at| place(&state.graph, at));
            if let Drag::Turn { was, on, about, moved } = state.drag {
                // The same point again: the numbers are new.
                let on = match on {
                    Some(Hit::Point(at)) => graph.nodes.iter().position(|node| node.id == state.graph.nodes[at].id).map(Hit::Point),
                    Some(Hit::Core(at)) => graph.courses.iter().position(|course| course.0 == state.graph.courses[at].0).map(Hit::Core),
                    None => None,
                };
                state.drag = Drag::Turn { was, on, about, moved: moved || on.is_none() };
            }
            if displaced {
                state.whole = true;
                state.drag = Drag::None;
            }
            state.graph = graph;
            state.courses = courses;
            state.only = only;
            state.hover = None; // a point by its number, and the numbers are new
            let chosen = state.chosen_at();
            if chosen.is_none() {
                state.chosen = None; // it was forgotten, or its course is gone
            }
            let typed = state.typed.clone();
            state.found = state.graph.found(&typed, state.only);
            if state.size.0 > 0.0 {
                if !state.fitted {
                    state.eye = state.fitted(None);
                    state.fitted = !state.graph.courses.is_empty();
                } else if (moved || displaced) && state.whole {
                    let to = state.fitted(None);
                    state.glide(to);
                } else if let Some(at) = chosen.filter(|&at| chosen_was != Some(place(&state.graph, at)) && matches!(state.drag, Drag::None)) {
                    state.bring_in(at);
                }
            }
        }
        self.lists();
        self.details();
        let bare = self.state.borrow().graph.bare();
        let none = self.state.borrow().courses.is_empty();
        self.card.set_visible(bare);
        self.card_words.set_text(if none {
            "There is no course yet. A course's plan is its first points here."
        } else {
            "What you check in lessons, and what she keeps about what you understand, becomes points here. For now: the plan, from the basics at the outer end of the arm in to the middle."
        });
        self.tick();
    }

    fn less_motion(&self) -> bool {
        !gtk::Settings::default().is_some_and(|settings| settings.is_gtk_enable_animations())
    }

    fn unwatch(&self, now: Option<(gtk::Window, glib::SignalHandlerId)>) {
        let was = self.watch.replace(now);
        if let Some((window, told)) = was {
            window.disconnect(told);
        }
    }

    fn rest(&self) {
        let clock = self.clock.take();
        if let Some(clock) = clock {
            clock.remove();
        }
        self.last.set(None);
    }

    /// Move everything to now, have it drawn, and see when the next picture is due.
    fn tick(&self) {
        let clock = self.clock.take();
        if let Some(clock) = clock {
            clock.remove();
        }
        if !self.area.is_mapped() {
            return;
        }
        let used = self.watch.borrow().as_ref().is_some_and(|(window, _)| window.is_active());
        let (busy, asked) = {
            let mut state = self.state.borrow_mut();
            let state = &mut *state;
            if pace(true, used, self.less_motion(), true, false).is_none() {
                state.motion.end(&mut state.eye);
                self.last.set(None);
            } else if !state.courses.is_empty() {
                let now = Instant::now();
                // A picture that came late does not make it jump.
                let seconds = self.last.replace(Some(now)).map_or(0.0, |last| now.duration_since(last).as_secs_f64().min(0.1));
                state.motion.pass(seconds, &mut state.eye);
                if state.motion.glide.is_none() && state.turns() {
                    let about = state.looked_at();
                    state.eye = state.eye.turned(-TURN * seconds / galaxy::TURNING, 0.0, about);
                }
            }
            (state.motion.busy() || !matches!(state.drag, Drag::None), state.hover.is_some() || state.chosen.is_some())
        };
        self.area.queue_draw();
        if let Some(due) = pace(true, used, self.less_motion(), busy, asked).filter(|_| !self.state.borrow().courses.is_empty()) {
            let weak = self.me.borrow().clone();
            let clock = glib::timeout_add_local_once(due, move || {
                if let Some(map) = weak.upgrade() {
                    map.clock.take(); // it has fired: GLib has let go of it, and removing it again would be an error
                    map.tick();
                }
            });
            self.clock.replace(Some(clock));
        }
    }

    /// The map got another size: all of it stays in view, or what was in the middle stays there.
    fn resized(&self, size: (f64, f64)) {
        {
            let mut state = self.state.borrow_mut();
            let was = std::mem::replace(&mut state.size, size);
            if !state.fitted {
                state.eye = state.fitted(None);
                state.fitted = !state.graph.courses.is_empty();
            } else if state.whole {
                let to = state.fitted(None);
                state.glide(to);
            } else {
                let by = ((size.0 - was.0) / 2.0, (size.1 - was.1) / 2.0);
                let eye = state.eye;
                state.motion.glide = None;
                state.eye = Eye { x: eye.x + by.0, y: eye.y + by.1, ..eye };
                if let Some(at) = state.chosen_at() {
                    state.bring_in(at);
                }
            }
        }
        // Not from within GTK's own layout.
        let weak = self.me.borrow().clone();
        glib::idle_add_local_once(move || {
            let Some(map) = weak.upgrade() else { return };
            // A legend wider than the map would run over the panel beside it.
            let legend = &map.over[0];
            map.legend.set(map.legend.get().max(legend.measure(gtk::Orientation::Horizontal, -1).1));
            legend.set_visible(f64::from(map.legend.get()) + 28.0 <= size.0);
            map.tick();
        });
    }

    /// Show everything, or these points.
    fn fit(&self, these: Option<Vec<usize>>) {
        {
            let mut state = self.state.borrow_mut();
            let to = state.fitted(these.as_deref());
            state.whole = these.is_none();
            state.glide(to);
        }
        self.tick();
    }

    fn zoom_by(&self, factor: f64, at: Option<(f64, f64)>) {
        {
            let mut state = self.state.borrow_mut();
            if !matches!(state.drag, Drag::None) {
                return; // the drag goes on from the view it began with
            }
            let at = at.unwrap_or((state.size.0 / 2.0, state.size.1 / 2.0));
            state.motion.glide = None;
            state.whole = false;
            state.eye = state.eye.zoomed(factor, at);
        }
        self.tick();
    }

    /// One course alone, or all of them.
    fn alone(&self, course: Option<usize>) {
        {
            let mut state = self.state.borrow_mut();
            state.only = course;
            state.hover = None;
            state.lit.clear();
            let typed = state.typed.clone();
            state.found = state.graph.found(&typed, course);
            let gone = state.chosen_at().is_some_and(|at| !state.graph.shown(at, course));
            if gone {
                state.chosen = None;
            }
        }
        self.details();
        // The list's own button may be what was pressed: the list is made anew after its click.
        let weak = self.me.borrow().clone();
        crate::teach::soon(move || weak.upgrade().into_iter().for_each(|map| map.lists()));
        self.fit(None);
    }

    /// A chain of reasoning: its statements lit, joined and numbered.
    fn pick_chain(&self, at: usize) {
        let nodes = {
            let mut state = self.state.borrow_mut();
            let nodes = state.graph.chains.get(at).map(|chain| chain.nodes.clone()).unwrap_or_default();
            state.lit = nodes.clone();
            nodes
        };
        let weak = self.me.borrow().clone();
        crate::teach::soon(move || {
            if let Some(map) = weak.upgrade() {
                map.lists();
                map.details();
            }
        });
        self.fit(Some(nodes));
    }

    fn sought(&self, typed: &str) {
        let found = {
            let mut state = self.state.borrow_mut();
            state.typed = typed.trim().to_string();
            state.found = state.graph.found(typed, state.only);
            state.found.clone()
        };
        if !found.is_empty() {
            self.fit(Some(found));
        }
        self.tick();
    }

    fn choose(&self, at: Option<usize>) {
        {
            let mut state = self.state.borrow_mut();
            state.chosen = at.and_then(|at| state.graph.nodes.get(at).map(|node| node.id.clone()));
            if at.is_none() {
                state.lit.clear();
            }
            if let Some(at) = at {
                state.bring_in(at);
            }
        }
        self.say("");
        self.details();
        self.lists();
        self.tick();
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
                    weak.upgrade().into_iter().for_each(|map| map.pick_chain(at));
                });
                self.list.append(&button);
                if state.lit == chain.nodes {
                    self.list.append(&statements(&state.graph, &chain.nodes, 30));
                }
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
                weak.upgrade().into_iter().for_each(|map| map.alone(course));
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
        let close = crate::page_view::plain_button("", ButtonKind::Quiet, Some("close"));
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
        let linked = |lead: &str, other: fn(&crate::map::Edge, usize) -> Option<usize>| {
            let titles: Vec<String> = state.graph.edges.iter().filter(|edge| edge.link != Link::Record).filter_map(|edge| other(edge, at)).filter_map(|one| state.graph.nodes.get(one)).map(|node| short(&node.label, 60)).collect();
            if !titles.is_empty() {
                self.panel.append(&label(&format!("{lead}: {}", titles.join("; ")), "abel-map-text", 38));
            }
        };
        linked("Builds on", |edge, at| (edge.to == at).then_some(edge.from));
        linked("Opens the way to", |edge, at| (edge.from == at).then_some(edge.to));
        let places = step.map_or(&node.places, |step| &step.places);
        if !places.is_empty() {
            let chips = gtk::Box::new(gtk::Orientation::Vertical, 6);
            for place in places.iter().take(6) {
                let chip = label(&short(&if place.heading.is_empty() { place.file.clone() } else { format!("{} › {}", place.file, place.heading) }, 44), "abel-map-chip", 44);
                chip.set_halign(gtk::Align::Start);
                chip.set_tooltip_text(Some(&format!("In your material: {}{}", place.file, if place.heading.is_empty() { String::new() } else { format!(", under \"{}\"", place.heading) })));
                chips.append(&crate::teach::place_chip(chip, course.map_or(0, |course| course.id), &place.file, &place.heading, place.open, &self.tell));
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
                weak.upgrade().into_iter().for_each(|map| map.pick_chain(number));
            });
            if state.lit == chain.nodes {
                self.panel.append(&statements(&state.graph, &chain.nodes, 38));
            } else {
                self.panel.append(&show);
            }
        }
        self.panel.set_visible(true);
    }

    fn draw(&self, to: &gtk::Snapshot) {
        let state = self.state.borrow();
        let point = |hit: Option<Hit>| if let Some(Hit::Point(at)) = hit { Some(at) } else { None };
        let fresh: HashMap<usize, f64> = state.motion.fresh.iter().filter_map(|(id, spent)| state.graph.nodes.iter().position(|node| &node.id == id).map(|at| (at, (spent / LIGHT_UP).min(1.0)))).collect();
        let taken: Vec<(f64, f64, f64, f64)> = self.over.iter().filter(|one| one.is_visible()).filter_map(|one| one.compute_bounds(&self.area)).map(|at| {
            let (x, y) = (f64::from(at.x()), f64::from(at.y()));
            (x, y, x + f64::from(at.width()), y + f64::from(at.height()))
        }).collect();
        let scene = Scene {
            graph: &state.graph, sky: &state.sky, eye: state.eye, size: state.size, only: state.only, hover: point(state.hover), chosen: state.chosen_at(), chain: &state.lit,
            found: state.seeking().then_some(&state.found[..]), accent: state.accent, time: state.motion.time, arrived: state.motion.light(), fresh: &fresh, taken: &taken,
        };
        if self.painter.borrow_mut().paint(to, &scene, self.area.scale_factor()) {
            let area = self.area.clone();
            glib::idle_add_local_once(move || area.queue_draw());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn it_moves_only_where_it_is_seen_and_used() {
        let every = |busy: bool, asked: bool| pace(true, true, false, busy, asked).map(|due| due.as_millis());
        assert_eq!((every(false, false), every(false, true), every(true, true)), (Some(83), Some(66), Some(33)));
        for (seen, used, less) in [(false, true, false), (true, false, false), (true, true, true)] {
            assert_eq!((pace(seen, used, less, true, true), pace(seen, used, less, false, false)), (None, None));
        }
    }

    #[test]
    fn the_light_comes_in_first_and_then_what_is_new() {
        let (mut eye, there) = (Eye::default(), Eye { k: 900.0, ..Eye::default() });
        let mut motion = Motion { glide: Some((eye, there, 0.0)), fresh: vec![("1:s:a".into(), 0.0)], ..Motion::default() };
        assert!(motion.busy() && motion.light() == 0.0);
        motion.pass(0.2, &mut eye);
        assert!(eye.k > 400.0 && eye.k < 900.0 && motion.fresh[0].1 == 0.0);
        for _ in 0..21 {
            motion.pass(0.1, &mut eye);
        }
        assert!(eye == there && motion.glide.is_none() && motion.light() == 1.0);
        motion.pass(0.5, &mut eye);
        assert!(motion.fresh[0].1 > 0.0 && motion.busy());
        motion.pass(0.5, &mut eye);
        assert!(!motion.busy());
        // With less motion all of it is there at once.
        let mut still = Motion { glide: Some((Eye::default(), there, 0.0)), fresh: vec![("1:s:a".into(), 0.0)], ..Motion::default() };
        still.end(&mut eye);
        assert!(eye == there && !still.busy() && still.light() == 1.0);
    }

    fn plan(id: u64, steps: usize, known: usize) -> Course {
        const TITLES: [&str; 12] = ["Counting steps", "Binary search", "Recursion", "Divide and conquer", "Heaps", "Merge sort", "Quicksort", "Graphs", "Breadth-first search", "Shortest paths", "Hash tables", "Dynamic programming"];
        let course = serde_json::json!({
            "id": id, "title": if id == 1 { "Algorithms" } else { "Backups" }, "open": id == 1, "units": false,
            "steps": (0..steps).map(|n| serde_json::json!({
                "key": format!("k{n}"), "title": TITLES[n % 12], "state": if n == 1 && known > 1 { "to repair" } else if n < known { "checked" } else if n == known && known > 0 { "teaching" } else { "" },
                "needs": if n > 0 { vec![format!("k{}", n - 1), format!("k{}", n / 2)] } else { Vec::new() },
            })).collect::<Vec<_>>(),
            "records": [{"id": 1, "step": "k0", "kind": "proposition", "text": "Doubling the input doubles the steps of a linear scan."}, {"id": 2, "step": "k1", "kind": "proposition", "text": "Each look halves what is left."},
                        {"id": 4, "step": "k1", "kind": "confusion", "text": "Took an unsorted list for a sorted one."}, {"id": 3, "step": "k1", "kind": "chain", "text": "Why halving is fast", "members": [1, 2]}],
        });
        serde_json::from_value(course).unwrap()
    }

    /// The real widget in a real window, worked by its own handlers, on a display nobody sees:
    /// `gtk4-broadwayd :7 & GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 cargo test map_view::tests::by_hand -- --ignored --nocapture`
    #[test]
    #[ignore]
    fn by_hand() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let map = MapView::new(Rc::new(|_| {}));
        let window = gtk::Window::builder().default_width(1500).default_height(860).child(&map.root).build();
        window.present();
        let wait = |ms: u64| {
            let (until, turning) = (Instant::now() + Duration::from_millis(ms), glib::MainContext::default());
            while Instant::now() < until { if !turning.iteration(false) { std::thread::sleep(Duration::from_millis(1)); } }
        };
        let answer = |known: usize| {
            for at in 1..=2 { map.part(Part { at, of: 2, course: Some(plan(at as u64, 12, if at == 1 { known } else { 3 })), ..Part::default() }); }
        };
        map.show(true);
        wait(300);
        answer(4);
        wait(2600);
        // Until the window has its size and nothing glides any more.
        let settle = || {
            let mut quiet = 0;
            while quiet < 5 { wait(100); quiet = if map.state.borrow().motion.glide.is_some() { 0 } else { quiet + 1 }; }
        };
        let eye = || map.state.borrow().eye;
        let place = |at: usize| { let state = map.state.borrow(); let spot = sky::spots(&state.graph, &state.eye, state.only, |_| true)[at].unwrap(); (spot.x, spot.y) };
        println!("size {:?} active {} k {:.0} arrived {:.2} clock {}", map.state.borrow().size, window.is_active(), eye().k, map.state.borrow().motion.light(), map.clock.borrow().is_some());
        assert!(map.state.borrow().size.0 > 500.0 && map.state.borrow().fitted && map.state.borrow().motion.light() == 1.0);
        // Turned, with an answer in the middle of it: the view stays and nothing is chosen by it.
        map.pressed(1, false, place(2));
        map.dragged(60.0, 10.0);
        let turned = eye();
        answer(5);
        map.dragged(80.0, 10.0);
        map.released();
        assert!(eye().yaw < turned.yaw && map.state.borrow().chosen.is_none());
        // Moved, with Shift and an answer; then zoomed at a star, which stays where it is.
        map.pressed(1, true, (300.0, 300.0));
        map.dragged(-40.0, 25.0);
        answer(5);
        let before = eye();
        map.dragged(-50.0, 25.0);
        map.released();
        assert!((eye().x - before.x + 10.0).abs() < 1e-9 && !map.state.borrow().whole);
        let star = place(4);
        map.zoom_by(2.0, Some(star));
        assert!((place(4).0 - star.0).abs() < 1.0);
        // Clicked: chosen, with its panel; an answer keeps the choice and the view; a click on nothing lets go.
        map.pressed(1, false, place(4));
        map.dragged(1.0, 1.0);
        map.released();
        assert!(map.state.borrow().chosen.as_deref() == Some("1:s:k4") && map.panel.is_visible());
        settle();
        let before = eye();
        answer(6);
        wait(100);
        assert!(map.state.borrow().chosen.as_deref() == Some("1:s:k4") && eye() == before && map.panel.is_visible());
        map.pressed(3, false, (5.0, 400.0));
        map.released();
        assert!(map.state.borrow().chosen.is_some()); // the other button does nothing
        map.go(Go::On);
        map.go(Go::Over);
        assert_eq!(map.state.borrow().chosen.as_deref(), Some("1:s:k6"));
        map.fit(None);
        settle();
        map.pressed(1, false, (5.0, 400.0));
        map.released();
        assert!(map.state.borrow().chosen.is_none() && !map.panel.is_visible());
        settle();
        // A galaxy's middle, with two on screen: that course alone, all of it in view. Then both again.
        let core = { let state = map.state.borrow(); let (x, y, _) = state.eye.project(galaxy::centre(1), (0.0, 0.0, 0.0)); (x, y) };
        map.pointed(core);
        map.pressed(1, false, core);
        map.released();
        settle();
        let one = eye().k;
        assert!(map.state.borrow().only == Some(1) && one > before.k * 0.5);
        map.alone(None);
        settle();
        assert!(eye().k < one);
        map.pick_chain(0);
        settle();
        assert_eq!(map.state.borrow().lit.len(), 2);
        answer(6);
        assert_eq!(map.state.borrow().lit.len(), 2);
        map.choose(None);
        map.search.set_text("sort");
        settle();
        assert_eq!(map.state.borrow().found.len(), 6); // two steps and a confusion, in each course
        map.search.set_text("");
        map.fit(None);
        window.set_default_size(800, 600);
        settle();
        let state_is = || { let state = map.state.borrow(); (state.size, state.eye, state.fitted(None)) };
        let (size, is, fits) = state_is();
        println!("size {size:?} k {:.1}, fits {:.1}", is.k, fits.k);
        assert!((is.k - fits.k).abs() < 1.0);
        // Turned until it is seen from above: it is whole again once it is let go.
        map.pressed(1, false, (300.0, 200.0));
        map.dragged(0.0, 130.0);
        map.released();
        settle();
        let (_, is, fits) = state_is();
        assert!((is.k - fits.k).abs() < 1.0 && map.state.borrow().turns());
        // Close up it turns too, about what is in the middle, which stays there.
        map.zoom_by(4.0, None);
        let middle = { let state = map.state.borrow(); let at = state.looked_at().unwrap(); state.eye.project(at.0, at.1) };
        wait(600);
        let now = { let state = map.state.borrow(); let at = state.looked_at().unwrap(); (state.eye.project(at.0, at.1), state.eye.yaw) };
        assert!(map.state.borrow().turns() && now.1 != is.yaw && (now.0 .0 - middle.0).hypot(now.0 .1 - middle.1) < 40.0);
        map.fit(None);
        settle();
        // Close up, a drag turns about the chosen star; the wheel waits until it is let go.
        map.alone(Some(0));
        map.choose(Some(4));
        map.zoom_by(5.0, Some(place(4)));
        settle();
        let star = place(4);
        map.pressed(1, false, (20.0, 400.0));
        map.dragged(40.0, 12.0);
        let k = eye().k;
        map.zoom_by(1.5, None);
        assert!(eye().k == k && (place(4).0 - star.0).hypot(place(4).1 - star.1) < 0.01);
        map.released();
        // The keys lead, not the pointer that was left somewhere.
        map.pointed(place(4));
        map.go(Go::On);
        assert!(map.state.borrow().hover.is_none() && map.state.borrow().chosen.as_deref() == Some("1:s:k5"));
        // An answer between the press and the click does not swallow it.
        settle();
        map.pressed(1, false, place(5));
        answer(7);
        map.released();
        assert_eq!(map.state.borrow().chosen.as_deref(), Some("1:s:k5"));
        // The course that is looked at goes: the rest is in view, nothing is chosen, and it turns again.
        map.part(Part { at: 1, of: 1, course: Some(plan(2, 12, 3)), ..Part::default() });
        settle();
        let (_, is, fits) = state_is();
        assert!((is.k - fits.k).abs() < 1.0 && (is.x - fits.x).abs() < 1.0 && map.state.borrow().chosen.is_none() && map.state.borrow().turns());
        answer(6);
        map.alone(None);
        settle();
        // A legend that does not fit stays away, however often the size changes.
        for wide in [740, 720, 700] {
            window.set_default_size(wide, 600);
            settle();
            assert_eq!(map.over[0].is_visible(), f64::from(map.legend.get()) + 28.0 <= map.state.borrow().size.0);
        }
        window.set_default_size(800, 600);
        settle();
        // Away and back: the clock rests, and the light comes in again.
        map.show(false);
        wait(50);
        assert!(map.clock.borrow().is_none() && map.watch.borrow().is_none());
        map.show(true);
        wait(150);
        assert!(map.watch.borrow().is_some() && (!window.is_active() || map.state.borrow().motion.light() < 1.0));
        // No course left, and one that has no steps.
        map.part(Part { at: 0, of: 0, ..Part::default() });
        wait(100);
        map.part(Part { at: 1, of: 1, course: Some(plan(9, 0, 0)), ..Part::default() });
        wait(100);
        map.go(Go::On);
        map.part(Part { problem: "The records could not be read".into(), ..Part::default() });
        answer(4);
        wait(2500);
        if let Ok(folder) = std::env::var("SKY") {
            window.add_css_class("abel-outer");
            let css = gtk::CssProvider::new();
            css.load_from_string(&format!("@define-color abel_accent #45e0a0; .abel-teach {{ background: #07090c; }} {} {} {}", crate::page_view::CSS, crate::teach::CSS, CSS));
            gtk::style_context_add_provider_for_display(&gtk::prelude::WidgetExt::display(&window), &css, 900);
            window.maximize();
            map.alone(Some(0));
            let here = map.state.borrow().graph.nodes.iter().position(|node| node.look == Look::Current);
            map.choose(here);
            let paintable = gtk::WidgetPaintable::new(Some(&map.root));
            settle();
            let (wide, high) = (map.root.width(), map.root.height());
            let renderer = gtk::gsk::CairoRenderer::new();
            renderer.realize_for_display(&gtk::prelude::WidgetExt::display(&window)).unwrap();
            let snapshot = gtk::Snapshot::new();
            paintable.snapshot(&snapshot, f64::from(wide), f64::from(high));
            renderer.render_texture(snapshot.to_node().unwrap(), None).save_to_png(format!("{folder}/window.png")).unwrap();
            renderer.unrealize();
        }
        window.destroy();
    }
}
