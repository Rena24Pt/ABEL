//! A project's plan drawn as lines of light (the owner's choice "C" of 2026-12-17): stations for objectives, a line
//! for each chain of them, and the agents as trains on the track into what they work on. Where everything runs is
//! decided in `lines.rs`; this file draws it and holds what the pointer and the keys do. The standing picture is drawn
//! once into a buffer; only trains and lights are drawn again, 30 times a second, and only while an agent works.

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::f64::consts::TAU;
use std::rc::{Rc, Weak};
use std::time::{Duration, Instant};

use gtk::prelude::*;
use gtk::{cairo, glib};
use gtk4 as gtk;

use crate::desk::Desk;
use crate::lines::{self, Laid, Track};
use crate::plan::{mark, who, Mark, Plan, Status};

pub const CSS: &str = "
.abel-lines { color: @abel_accent; }
.abel-lines:focus-visible { outline: 2px solid alpha(@abel_accent, 0.6); outline-offset: -3px; }
.abel-lines-keys button { min-width: 30px; min-height: 30px; padding: 0 8px; border: none; border-radius: 9px; background-image: none; background-color: rgba(20, 24, 29, 0.9); box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.08); color: #b4bac6; }
.abel-lines-keys button label { color: #b4bac6; }
.abel-lines-keys button:hover { background-color: rgba(34, 39, 46, 0.95); }
";

type Rgb = (f64, f64, f64);
/// The lines' own hues: none of them amber, which is for "you are needed", or red.
const HUES: [Rgb; 6] = [(0.38, 0.78, 1.0), (0.75, 0.63, 1.0), (0.35, 0.86, 0.80), (0.81, 0.86, 0.47), (1.0, 0.55, 0.74), (0.67, 0.76, 0.92)];
const AMBER: Rgb = (0.94, 0.74, 0.42);
const WHITE: Rgb = (1.0, 1.0, 1.0);
const NIGHT: Rgb = (0.027, 0.035, 0.047);
/// Seconds the stations take to glide to new places.
const GLIDE: f64 = 0.42;

/// Between two columns and two rows, at full size.
pub const GAP: (f64, f64) = (118.0, 86.0);

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Fill {
    White,
    Ring,
    Accent,
    Amber,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Sign {
    Plain,
    Tick,
    Cross,
    /// A ring with a gap: nobody is on it.
    Gap,
    Bar,
    Slash,
}

/// Where the train of the agent on it stands.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Train {
    /// On the track into its station, while it works.
    Travels,
    /// Before the station, in amber: it waits for the owner.
    Waits,
    /// In the station: its turn has ended, the owner checks the work.
    Arrived,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Look {
    pub fill: Fill,
    pub sign: Sign,
    pub train: Option<Train>,
}

pub fn look(mark: Mark) -> Look {
    let (fill, sign, train) = match mark {
        Mark::Done => (Fill::White, Sign::Plain, None),
        Mark::Pending | Mark::Waits => (Fill::Ring, Sign::Plain, None),
        Mark::Working => (Fill::Accent, Sign::Plain, Some(Train::Travels)),
        Mark::Mine => (Fill::Accent, Sign::Plain, None), // the owner does it: no train
        Mark::Needs => (Fill::Amber, Sign::Plain, Some(Train::Waits)),
        Mark::Check => (Fill::Accent, Sign::Tick, Some(Train::Arrived)),
        Mark::Failed => (Fill::Ring, Sign::Cross, None),
        Mark::Nobody => (Fill::Ring, Sign::Gap, None),
        Mark::Blocked => (Fill::Ring, Sign::Bar, None),
        Mark::Cancelled => (Fill::Ring, Sign::Slash, None),
    };
    Look { fill, sign, train }
}

/// A track glows when both its ends are done, or its end is under way; the last ones, when all of it is.
pub fn known(track: &Track, status: &[Status]) -> bool {
    status[track.from] == Status::Done
        && match track.to {
            Some(to) => matches!(status[to], Status::Done | Status::InProgress),
            None => status.iter().all(|one| matches!(one, Status::Done | Status::Cancelled)),
        }
}

/// What is on screen: a place in the plan at `(x, y) + k * place`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct View {
    pub x: f64,
    pub y: f64,
    pub k: f64,
}

/// All of it when it fits at 75% or more; else at full size around `focus`. True: all of it.
pub fn first_view(laid: &Laid, size: (f64, f64), focus: usize) -> (View, bool) {
    let (left, top, right, bottom) = bounds(laid);
    if (size.0 / (right - left)).min(size.1 / (bottom - top)) >= 0.75 {
        return (all_of(laid, size), true);
    }
    let (column, row) = laid.stations.get(focus).copied().unwrap_or((0, 0));
    (View { x: size.0 / 2.0 - column as f64 * GAP.0, y: size.1 / 2.0 - f64::from(row) * GAP.1, k: 1.0 }, false)
}

/// All of it in view, small as it must be (to 40%).
pub fn all_of(laid: &Laid, size: (f64, f64)) -> View {
    let (left, top, right, bottom) = bounds(laid);
    let k = (size.0 / (right - left)).min(size.1 / (bottom - top)).clamp(0.4, 1.25);
    View { x: (size.0 - (right - left) * k) / 2.0 - left * k, y: (size.1 - (bottom - top) * k) / 2.0 - top * k, k }
}

/// What there is to see, with room for the names under the stations and the goal's words.
pub fn bounds(laid: &Laid) -> (f64, f64, f64, f64) {
    let rows = laid.stations.iter().map(|s| s.1).chain([0]);
    let (high, low) = (rows.clone().min().unwrap_or(0), rows.max().unwrap_or(0));
    (-70.0, f64::from(high) * GAP.1 - 40.0, laid.goal as f64 * GAP.0 + 110.0, f64::from(low) * GAP.1 + 80.0)
}

/// When the next picture is due: only while it is seen, in the window being used, and something moves.
pub fn pace(seen: bool, used: bool, less: bool, working: bool, gliding: bool) -> Option<Duration> {
    (seen && used && !less && (working || gliding)).then_some(Duration::from_millis(33))
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Key {
    Left,
    Right,
    Up,
    Down,
}

/// Where an arrow key leads: along a line, or to the nearest station on another row.
pub fn next(laid: &Laid, from: Option<usize>, key: Key) -> Option<usize> {
    let Some(from) = from.filter(|&v| v < laid.stations.len()) else {
        return (0..laid.stations.len()).min_by_key(|&v| (laid.stations[v].0, laid.stations[v].1.abs(), v));
    };
    let own = laid.line_of[from];
    let (column, row) = laid.stations[from];
    let along = |ends: Vec<(usize, usize)>| ends.iter().find(|(_, line)| *line == own).or(ends.first()).map(|(v, _)| *v);
    match key {
        Key::Right => along(laid.tracks.iter().filter(|t| t.from == from).filter_map(|t| t.to.map(|to| (to, t.line))).collect()),
        Key::Left => along(laid.tracks.iter().filter(|t| t.to == Some(from)).map(|t| (t.from, t.line)).collect()),
        Key::Up | Key::Down => (0..laid.stations.len())
            .filter(|&v| if key == Key::Up { laid.stations[v].1 < row } else { laid.stations[v].1 > row })
            .min_by_key(|&v| (laid.stations[v].0.abs_diff(column), (laid.stations[v].1 - row).abs(), v)),
    }
}

fn mix(a: Rgb, b: Rgb, t: f64) -> Rgb {
    (a.0 + (b.0 - a.0) * t, a.1 + (b.1 - a.1) * t, a.2 + (b.2 - a.2) * t)
}

fn ink(cr: &cairo::Context, colour: Rgb, alpha: f64) {
    cr.set_source_rgba(colour.0, colour.1, colour.2, alpha);
}

fn ease(t: f64) -> f64 {
    1.0 - (1.0 - t.clamp(0.0, 1.0)).powi(3)
}

/// A path with its corners rounded.
fn trace(cr: &cairo::Context, corners: &[(f64, f64)], radius: f64) {
    cr.move_to(corners[0].0, corners[0].1);
    for i in 1..corners.len() - 1 {
        let (a, b, c) = (corners[i - 1], corners[i], corners[i + 1]);
        let (l1, l2) = ((b.0 - a.0).hypot(b.1 - a.1), (c.0 - b.0).hypot(c.1 - b.1));
        let r = radius.min(l1 / 2.0).min(l2 / 2.0);
        if r < 0.5 {
            cr.line_to(b.0, b.1);
            continue;
        }
        let into = (b.0 - (b.0 - a.0) / l1 * r, b.1 - (b.1 - a.1) / l1 * r);
        let out = (b.0 + (c.0 - b.0) / l2 * r, b.1 + (c.1 - b.1) / l2 * r);
        cr.line_to(into.0, into.1);
        cr.curve_to(b.0, b.1, b.0, b.1, out.0, out.1);
    }
    let last = corners[corners.len() - 1];
    cr.line_to(last.0, last.1);
}

fn round_rect(cr: &cairo::Context, x: f64, y: f64, w: f64, h: f64, r: f64) {
    cr.new_sub_path();
    cr.arc(x + w - r, y + r, r, -TAU / 4.0, 0.0);
    cr.arc(x + w - r, y + h - r, r, 0.0, TAU / 4.0);
    cr.arc(x + r, y + h - r, r, TAU / 4.0, TAU / 2.0);
    cr.arc(x + r, y + r, r, TAU / 2.0, TAU * 0.75);
    cr.close_path();
}

fn glow(cr: &cairo::Context, (x, y): (f64, f64), radius: f64, colour: Rgb, alpha: f64) {
    let light = cairo::RadialGradient::new(x, y, 0.0, x, y, radius);
    light.add_color_stop_rgba(0.0, colour.0, colour.1, colour.2, alpha);
    light.add_color_stop_rgba(1.0, colour.0, colour.1, colour.2, 0.0);
    let _ = cr.set_source(&light);
    cr.arc(x, y, radius, 0.0, TAU);
    let _ = cr.fill();
}

#[derive(PartialEq)]
struct Station {
    key: String,
    /// Its number, title and who is on it, as written under it.
    name: String,
    look: Look,
    status: Status,
}

pub(crate) struct State {
    plan_id: i64,
    positions: HashMap<i64, (View, bool, bool)>,
    stations: Vec<Station>,
    needs: Vec<Vec<usize>>,
    pub(crate) laid: Laid,
    goal: String,
    /// Where each station was before the last change, while they glide.
    was: HashMap<String, (f64, f64)>,
    glide: f64,
    pub(crate) view: View,
    /// The owner moved or zoomed it: it stays where they put it.
    own: bool,
    /// "Show everything": all of it, whatever the size.
    all: bool,
    pub(crate) size: (f64, f64),
    pub(crate) chosen: Option<usize>,
    hover: Option<usize>,
    /// The view when a drag began, and whether it has moved yet.
    /// The view when it was pressed, whether it moved since, and where it was pressed.
    drag: Option<(View, bool, (f64, f64))>,
    pointer: (f64, f64),
    pub(crate) time: f64,
    /// Goes up with anything that changes the standing picture.
    pub(crate) drawn: u64,
}

impl State {
    pub(crate) fn place(&self, v: usize) -> (f64, f64) {
        let (c, r) = self.laid.stations[v];
        let to = (c as f64 * GAP.0, f64::from(r) * GAP.1);
        match self.was.get(&self.stations[v].key) {
            Some(&from) if self.glide < GLIDE => {
                let t = ease(self.glide / GLIDE);
                (from.0 + (to.0 - from.0) * t, from.1 + (to.1 - from.1) * t)
            }
            _ => to,
        }
    }

    pub(crate) fn screen(&self, (x, y): (f64, f64)) -> (f64, f64) {
        (self.view.x + x * self.view.k, self.view.y + y * self.view.k)
    }

    fn goal_place(&self) -> (f64, f64) {
        (self.laid.goal as f64 * GAP.0, 0.0)
    }

    /// The corners of a track on screen, where its stations are now.
    fn track(&self, track: &Track) -> Vec<(f64, f64)> {
        let to = track.to.map_or(self.goal_place(), |v| self.place(v));
        lines::corners(self.place(track.from), to, track.early, GAP.0).into_iter().map(|p| self.screen(p)).collect()
    }

    /// The track a train comes in on: along its own line where there is one; for a first station, a stretch before it.
    fn way_in(&self, v: usize) -> Vec<(f64, f64)> {
        let laid = &self.laid;
        let own = laid.tracks.iter().filter(|t| t.to == Some(v)).find(|t| t.line == laid.line_of[v]).or_else(|| laid.tracks.iter().find(|t| t.to == Some(v)));
        match own {
            Some(track) => self.track(track),
            None => {
                let at = self.place(v);
                vec![self.screen((at.0 - GAP.0 * 0.8, at.1)), self.screen(at)]
            }
        }
    }

    fn radius(&self) -> f64 {
        (if self.stations.len() < 12 { 11.0 } else { 9.0 }) * self.view.k.clamp(0.6, 1.4)
    }

    fn pick(&self, at: (f64, f64)) -> Option<usize> {
        let reach = self.radius() + 8.0;
        (0..self.stations.len()).map(|v| (v, self.screen(self.place(v)))).filter(|(_, p)| (p.0 - at.0).hypot(p.1 - at.1) <= reach).map(|(v, _)| v).next()
    }

    fn working(&self) -> bool {
        self.stations.iter().any(|s| s.look.train == Some(Train::Travels))
    }

    pub(crate) fn focus(&self) -> usize {
        let by = |want: fn(&Station) -> bool| self.stations.iter().position(want);
        by(|s| s.status == Status::InProgress).or_else(|| by(|s| s.look.fill == Fill::Ring && s.status == Status::Pending)).unwrap_or(0)
    }

    /// The view nobody has moved: all of it if that was asked for, else as it first opens.
    fn settle(&mut self) {
        if self.size.0 <= 0.0 || self.stations.is_empty() {
            return;
        }
        if self.all {
            self.view = all_of(&self.laid, self.size);
        } else if !self.own {
            self.view = first_view(&self.laid, self.size, self.focus()).0;
        }
    }

    /// Brings a station into view if it is not.
    fn bring_in(&mut self, v: usize) {
        if self.size.0 <= 0.0 {
            return; // not on screen yet: it opens as it should when it gets its size
        }
        let (x, y) = self.screen(self.place(v));
        let margin = 70.0;
        if x < margin || x > self.size.0 - margin || y < margin || y > self.size.1 - margin {
            let at = self.place(v);
            self.view = View { x: self.size.0 / 2.0 - at.0 * self.view.k, y: self.size.1 / 2.0 - at.1 * self.view.k, ..self.view };
            (self.own, self.all) = (true, false);
        }
    }
}

pub struct LinesView {
    pub root: gtk::Overlay,
    area: gtk::DrawingArea,
    pub(crate) state: RefCell<State>,
    /// The standing picture, the `drawn` it shows, and its scale.
    still: RefCell<Option<(cairo::ImageSurface, u64, i32)>>,
    pub(crate) clock: RefCell<Option<glib::SourceId>>,
    last: Cell<Option<Instant>>,
    watch: RefCell<Option<(gtk::Window, glib::SignalHandlerId)>>,
    /// An objective was chosen here; true: with Enter, for its next step.
    pub(crate) chosen: Choice,
    me: Weak<LinesView>,
}

impl LinesView {
    pub fn new(chosen: impl Fn(&str, bool) + 'static) -> Rc<LinesView> {
        let area = gtk::DrawingArea::new();
        area.add_css_class("abel-lines");
        area.set_hexpand(true);
        area.set_vexpand(true);
        area.set_focusable(true);
        area.update_property(&[gtk::accessible::Property::Label("The plan as lines"), gtk::accessible::Property::Description("Arrow keys go from objective to objective, Enter for its next step, plus and minus zoom, 0 shows everything")]);
        let root = gtk::Overlay::new();
        root.set_child(Some(&area));
        root.set_hexpand(true);
        root.set_vexpand(true);
        let keys = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        keys.add_css_class("abel-lines-keys");
        keys.set_halign(gtk::Align::End);
        keys.set_valign(gtk::Align::End);
        keys.set_margin_end(10);
        keys.set_margin_bottom(10);
        let (nearer, further, whole) = (gtk::Button::new(), gtk::Button::new(), gtk::Button::with_label("Show everything"));
        nearer.set_child(Some(&crate::icons::icon("plus", 14)));
        further.set_child(Some(&crate::icons::icon("minus", 14)));
        nearer.set_tooltip_text(Some("Nearer"));
        further.set_tooltip_text(Some("Further away"));
        for key in [&nearer, &further, &whole] {
            key.set_focus_on_click(false);
            keys.append(key);
        }
        root.add_overlay(&keys);
        let state = State {
            plan_id: 0, positions: HashMap::new(),
            stations: Vec::new(), needs: Vec::new(), laid: Laid::default(), goal: String::new(), was: HashMap::new(), glide: GLIDE, view: View { x: 0.0, y: 0.0, k: 1.0 },
            own: false, all: false, size: (0.0, 0.0), chosen: None, hover: None, drag: None, pointer: (0.0, 0.0), time: 0.0, drawn: 0,
        }; // fmt: skip
        let view = Rc::new_cyclic(|me| LinesView {
            root, area, state: RefCell::new(state), still: RefCell::new(None), clock: RefCell::new(None), last: Cell::new(None), watch: RefCell::new(None), chosen: Box::new(chosen), me: me.clone(),
        }); // fmt: skip
        let weak = view.me.clone();
        nearer.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|view| view.zoom_by(1.3, None)));
        let weak = view.me.clone();
        further.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|view| view.zoom_by(1.0 / 1.3, None)));
        let weak = view.me.clone();
        whole.connect_clicked(move |_| weak.upgrade().into_iter().for_each(|view| view.fit_all()));
        let weak = view.me.clone();
        view.area.set_draw_func(move |_, cr, width, height| {
            if let Some(view) = weak.upgrade() {
                view.paint(cr, f64::from(width), f64::from(height));
            }
        });
        let weak = view.me.clone();
        view.area.connect_resize(move |_, width, height| weak.upgrade().into_iter().for_each(|view| view.resized((f64::from(width), f64::from(height)))));
        let weak = view.me.clone();
        view.area.connect_map(move |area| {
            let Some(view) = weak.upgrade() else { return };
            if let Some(window) = area.root().and_downcast::<gtk::Window>() {
                let weak = weak.clone();
                let told = window.connect_is_active_notify(move |_| weak.upgrade().into_iter().for_each(|view| view.tick()));
                view.unwatch(Some((window, told)));
            }
            view.tick();
        });
        let weak = view.me.clone();
        view.area.connect_unmap(move |_| {
            if let Some(view) = weak.upgrade() {
                view.unwatch(None);
                view.rest();
            }
        });
        if let Some(settings) = gtk::Settings::default() {
            let weak = view.me.clone();
            settings.connect_gtk_enable_animations_notify(move |_| weak.upgrade().into_iter().for_each(|view| view.tick()));
        }
        view.pointer_and_keys();
        view
    }

    /// The plan as it is now. Stations that move glide to their new places; the chosen one stays chosen.
    pub fn take(&self, plan: &Plan, desk: &Desk) {
        {
            let mut state = self.state.borrow_mut();
            let state = &mut *state;
            if plan.plan_id != state.plan_id {
                state.positions.insert(state.plan_id, (state.view, state.own, state.all));
                state.plan_id = plan.plan_id;
                (state.view, state.own, state.all) = state.positions.remove(&plan.plan_id).unwrap_or((state.view, false, false));
                state.chosen = None;
                state.hover = None;
                state.drag = None;
                state.stations.clear();
            }
            let chosen = state.chosen.map(|v| state.stations[v].key.clone());
            let needs = lines::needs_of(&plan.objectives);
            let keys: Vec<&str> = plan.objectives.iter().map(|o| o.key.as_str()).collect();
            let moved = needs != state.needs || keys != state.stations.iter().map(|s| s.key.as_str()).collect::<Vec<_>>();
            if moved {
                let was: HashMap<String, (f64, f64)> = (0..state.stations.len()).map(|v| (state.stations[v].key.clone(), state.place(v))).collect();
                state.laid = lines::lay_out(&needs);
                state.needs = needs;
                state.glide = if was.is_empty() || less_motion() { GLIDE } else { 0.0 };
                state.was = was;
            }
            let stations: Vec<Station> = plan.objectives.iter().map(|o| {
                let shown = mark(o, desk);
                let mut name = format!("{}  {}", o.key, o.title);
                if let Some(agent) = who(o, desk) {
                    name.push_str(&format!(" · {agent}"));
                }
                Station { key: o.key.clone(), name, look: look(shown), status: o.status }
            }).collect(); // fmt: skip
            if moved || stations != state.stations || plan.goal != state.goal {
                state.stations = stations;
                state.goal = plan.goal.clone();
                state.chosen = chosen.and_then(|key| state.stations.iter().position(|s| s.key == key));
                if moved {
                    state.hover = None;
                    state.settle();
                }
                state.drawn += 1;
            } // else nothing new: the standing picture stays
        }
        self.tick();
    }

    /// Chosen in the list beside it, or nothing.
    pub fn choose(&self, key: Option<&str>) {
        {
            let mut state = self.state.borrow_mut();
            let at = key.and_then(|key| state.stations.iter().position(|s| s.key == key));
            if state.chosen == at {
                return;
            }
            state.chosen = at;
            if let Some(v) = at {
                state.bring_in(v);
            }
            state.drawn += 1;
        }
        self.area.queue_draw();
    }

    pub fn focus(&self) {
        self.area.grab_focus();
    }

    pub fn has_focus(&self) -> bool {
        self.area.has_focus()
    }

    fn pointer_and_keys(&self) {
        let drag = gtk::GestureDrag::new();
        drag.set_button(gtk::gdk::BUTTON_PRIMARY);
        let weak = self.me.clone();
        drag.connect_drag_begin(move |_, x, y| weak.upgrade().into_iter().for_each(|view| view.pressed((x, y))));
        let weak = self.me.clone();
        drag.connect_drag_update(move |_, dx, dy| weak.upgrade().into_iter().for_each(|view| view.dragged(dx, dy)));
        let weak = self.me.clone();
        drag.connect_drag_end(move |_, _, _| weak.upgrade().into_iter().for_each(|view| view.released()));
        self.area.add_controller(drag);

        let motion = gtk::EventControllerMotion::new();
        let weak = self.me.clone();
        motion.connect_motion(move |_, x, y| weak.upgrade().into_iter().for_each(|view| view.pointed(Some((x, y)))));
        let weak = self.me.clone();
        motion.connect_leave(move |_| weak.upgrade().into_iter().for_each(|view| view.pointed(None)));
        self.area.add_controller(motion);

        let wheel = gtk::EventControllerScroll::new(gtk::EventControllerScrollFlags::VERTICAL);
        let weak = self.me.clone();
        wheel.connect_scroll(move |_, _, dy| {
            if let Some(view) = weak.upgrade() {
                let at = view.state.borrow().pointer;
                view.zoom_by(1.15f64.powf(-dy.clamp(-3.0, 3.0)), Some(at));
            }
            glib::Propagation::Stop
        });
        self.area.add_controller(wheel);

        let keys = gtk::EventControllerKey::new();
        let weak = self.me.clone();
        keys.connect_key_pressed(move |_, key, _, held| {
            use gtk::gdk::{Key as K, ModifierType};
            let Some(view) = weak.upgrade() else { return glib::Propagation::Proceed };
            if held.intersects(ModifierType::CONTROL_MASK | ModifierType::ALT_MASK | ModifierType::SUPER_MASK) {
                return glib::Propagation::Proceed;
            }
            let arrow = match key {
                K::Left | K::KP_Left => Some(Key::Left),
                K::Right | K::KP_Right => Some(Key::Right),
                K::Up | K::KP_Up => Some(Key::Up),
                K::Down | K::KP_Down => Some(Key::Down),
                _ => None,
            };
            if let Some(arrow) = arrow {
                let to = {
                    let state = view.state.borrow();
                    next(&state.laid, state.chosen, arrow)
                };
                if let Some(v) = to {
                    view.chose(v, false);
                }
                return glib::Propagation::Stop;
            }
            match key {
                K::Return | K::KP_Enter | K::space => {
                    let chosen = view.state.borrow().chosen;
                    if let Some(v) = chosen {
                        view.chose(v, true);
                    }
                }
                K::plus | K::equal | K::KP_Add => view.zoom_by(1.3, None),
                K::minus | K::KP_Subtract => view.zoom_by(1.0 / 1.3, None),
                K::_0 | K::KP_0 => view.fit_all(),
                _ => return glib::Propagation::Proceed,
            }
            glib::Propagation::Stop
        });
        self.area.add_controller(keys);
    }

    pub(crate) fn pressed(&self, at: (f64, f64)) {
        self.area.grab_focus();
        let mut state = self.state.borrow_mut();
        state.drag = Some((state.view, false, at));
    }

    pub(crate) fn dragged(&self, dx: f64, dy: f64) {
        {
            let mut state = self.state.borrow_mut();
            let Some((was, moved, at)) = state.drag else { return };
            if !moved && dx.abs() + dy.abs() < 4.0 {
                return;
            }
            state.drag = Some((was, true, at));
            state.view = View { x: was.x + dx, y: was.y + dy, ..was };
            (state.own, state.all) = (true, false);
            state.drawn += 1;
        }
        self.area.queue_draw();
    }

    /// A press that did not move is a click: on a station it chooses it.
    pub(crate) fn released(&self) {
        let clicked = {
            let mut state = self.state.borrow_mut();
            let was = state.drag.take();
            was.filter(|(_, moved, _)| !moved).and_then(|(_, _, at)| state.pick(at))
        };
        if let Some(v) = clicked {
            self.chose(v, false);
        }
    }

    /// The pointer is here, or (None) has left.
    pub(crate) fn pointed(&self, at: Option<(f64, f64)>) {
        let over = {
            let mut state = self.state.borrow_mut();
            if let Some(at) = at {
                state.pointer = at;
            }
            let over = at.and_then(|at| state.pick(at));
            if std::mem::replace(&mut state.hover, over) == over {
                return;
            }
            state.drawn += 1;
            over
        };
        self.area.set_cursor_from_name(Some(if over.is_some() { "pointer" } else { "grab" }));
        self.area.queue_draw();
    }

    /// Chosen here: the owner sees it beside the picture.
    fn chose(&self, v: usize, next_step: bool) {
        let key = {
            let mut state = self.state.borrow_mut();
            state.chosen = Some(v);
            state.bring_in(v);
            state.drawn += 1;
            state.stations[v].key.clone()
        };
        self.area.queue_draw();
        (self.chosen)(&key, next_step);
    }

    pub(crate) fn zoom_by(&self, factor: f64, at: Option<(f64, f64)>) {
        {
            let mut state = self.state.borrow_mut();
            let at = at.unwrap_or((state.size.0 / 2.0, state.size.1 / 2.0));
            let k = (state.view.k * factor).clamp(0.4, 2.0);
            let by = k / state.view.k;
            state.view = View { x: at.0 - (at.0 - state.view.x) * by, y: at.1 - (at.1 - state.view.y) * by, k };
            (state.own, state.all) = (true, false);
            state.drawn += 1;
        }
        self.area.queue_draw();
    }

    pub(crate) fn fit_all(&self) {
        {
            let mut state = self.state.borrow_mut();
            (state.own, state.all) = (false, true);
            state.settle();
            state.drawn += 1;
        }
        self.area.queue_draw();
    }

    fn resized(&self, size: (f64, f64)) {
        {
            let mut state = self.state.borrow_mut();
            let was = std::mem::replace(&mut state.size, size);
            if state.own {
                state.view.x += (size.0 - was.0) / 2.0; // what was in the middle stays there
                state.view.y += (size.1 - was.1) / 2.0;
            } else {
                state.settle();
            }
            state.drawn += 1;
        }
        self.area.queue_draw();
    }

    fn unwatch(&self, now: Option<(gtk::Window, glib::SignalHandlerId)>) {
        if let Some((window, told)) = self.watch.replace(now) {
            window.disconnect(told);
        }
    }

    fn rest(&self) {
        if let Some(clock) = self.clock.take() {
            clock.remove();
        }
        self.last.set(None);
    }

    /// Move time on, have it drawn, and see when the next picture is due.
    fn tick(&self) {
        if let Some(clock) = self.clock.take() {
            clock.remove(); // and `last` stays: the time since it is what moves things on
        }
        if !self.area.is_mapped() {
            return;
        }
        let used = self.watch.borrow().as_ref().is_some_and(|(window, _)| window.is_active());
        let (working, gliding) = {
            let mut state = self.state.borrow_mut();
            let now = Instant::now();
            let seconds = self.last.replace(Some(now)).map_or(0.0, |last| now.duration_since(last).as_secs_f64().min(0.1));
            if pace(true, used, less_motion(), true, true).is_none() {
                state.glide = GLIDE; // all of it where it goes, at once
            } else {
                state.time += seconds;
                if state.glide < GLIDE {
                    state.glide += seconds;
                    state.drawn += 1;
                }
            }
            (state.working(), state.glide < GLIDE)
        };
        self.area.queue_draw();
        if let Some(due) = pace(true, used, less_motion(), working, gliding) {
            let weak = self.me.clone();
            let clock = glib::timeout_add_local_once(due, move || {
                if let Some(view) = weak.upgrade() {
                    view.clock.take(); // it has fired: removing it again would be an error
                    view.tick();
                }
            });
            self.clock.replace(Some(clock));
        } else {
            self.last.set(None);
        }
    }

    pub(crate) fn paint(&self, cr: &cairo::Context, width: f64, height: f64) {
        let scale = self.area.scale_factor();
        let state = self.state.borrow();
        let (w, h) = ((width * f64::from(scale)).ceil() as i32, (height * f64::from(scale)).ceil() as i32);
        let kept = self.still.take();
        let fits = kept.as_ref().is_some_and(|(surface, _, at)| *at == scale && (surface.width(), surface.height()) == (w, h));
        if fits && kept.as_ref().is_some_and(|(_, drawn, _)| *drawn == state.drawn) {
            self.still.replace(kept);
        } else {
            // The same size: its memory is drawn over again, not taken anew.
            let surface = match kept {
                Some((surface, _, _)) if fits => Ok(surface),
                _ => cairo::ImageSurface::create(cairo::Format::ARgb32, w, h),
            };
            if let Ok(surface) = surface {
                surface.set_device_scale(f64::from(scale), f64::from(scale));
                if let Ok(still) = cairo::Context::new(&surface) {
                    still.set_operator(cairo::Operator::Clear);
                    let _ = still.paint();
                    still.set_operator(cairo::Operator::Over);
                    self.paint_still(&still, &state, (width, height));
                }
                surface.flush();
                self.still.replace(Some((surface, state.drawn, scale)));
            }
        }
        if let Some((surface, _, _)) = self.still.borrow().as_ref() {
            let _ = cr.set_source_surface(surface, 0.0, 0.0);
            let _ = cr.paint();
        }
        self.paint_moving(cr, &state);
    }

    fn accent(&self) -> Rgb {
        let colour = self.area.color();
        (f64::from(colour.red()), f64::from(colour.green()), f64::from(colour.blue()))
    }

    /// What stands still: tracks, stations, names and the goal.
    fn paint_still(&self, cr: &cairo::Context, state: &State, size: (f64, f64)) {
        let k = state.view.k;
        let accent = self.accent();
        cr.set_line_cap(cairo::LineCap::Round);
        cr.set_line_join(cairo::LineJoin::Round);
        // A faint grid of dots, as on a map.
        ink(cr, (0.47, 0.55, 0.67), 0.13);
        let step = 26.0;
        let (mut x, offset) = (state.view.x.rem_euclid(step), state.view.y.rem_euclid(step));
        while x < size.0 {
            let mut y = offset;
            while y < size.1 {
                cr.rectangle(x, y, 1.2, 1.2);
                y += step;
            }
            x += step;
        }
        let _ = cr.fill();
        let status: Vec<Status> = state.stations.iter().map(|s| s.status).collect();
        for track in &state.laid.tracks {
            let corners = state.track(track);
            let hue = HUES[track.line % HUES.len()];
            let stroke = |colour: Rgb, alpha: f64, width: f64| {
                trace(cr, &corners, 16.0 * k);
                ink(cr, colour, alpha);
                cr.set_line_width(width * k);
                let _ = cr.stroke();
            };
            stroke(NIGHT, 1.0, 11.0);
            if known(track, &status) {
                stroke(hue, 0.13, 17.0);
                stroke(hue, 0.22, 10.0);
                stroke(hue, 1.0, 5.0);
                stroke(WHITE, 0.55, 1.3);
            } else {
                stroke(mix((0.086, 0.106, 0.137), hue, 0.36), 1.0, 5.0);
            }
        }
        let r = state.radius();
        for (v, station) in state.stations.iter().enumerate() {
            let p = state.screen(state.place(v));
            let hue = HUES[state.laid.line_of[v] % HUES.len()];
            let dot = |radius: f64, colour: Rgb, alpha: f64| {
                ink(cr, colour, alpha);
                cr.arc(p.0, p.1, radius, 0.0, TAU);
                let _ = cr.fill();
            };
            let ring = |radius: f64, colour: Rgb, alpha: f64, width: f64, from: f64, to: f64| {
                ink(cr, colour, alpha);
                cr.set_line_width(width);
                cr.new_sub_path();
                cr.arc(p.0, p.1, radius, from, to);
                let _ = cr.stroke();
            };
            dot(r + 3.0, NIGHT, 1.0);
            let grey = mix((0.47, 0.53, 0.62), hue, 0.35);
            match station.look.fill {
                Fill::White => dot(r, WHITE, 1.0),
                Fill::Accent => dot(r, accent, 1.0),
                Fill::Amber => dot(r, AMBER, 1.0),
                Fill::Ring => {
                    dot(r, (0.047, 0.063, 0.086), 1.0);
                    if station.look.sign == Sign::Gap {
                        ring(r - 0.5, grey, 1.0, 2.2, TAU * 0.1, TAU * 0.9);
                    } else {
                        ring(r - 0.5, grey, 1.0, 2.2, 0.0, TAU);
                    }
                }
            }
            let line = |a: (f64, f64), b: (f64, f64), colour: Rgb| {
                ink(cr, colour, 1.0);
                cr.set_line_width(2.0);
                cr.move_to(p.0 + a.0 * r, p.1 + a.1 * r);
                cr.line_to(p.0 + b.0 * r, p.1 + b.1 * r);
                let _ = cr.stroke();
            };
            match station.look.sign {
                Sign::Tick => {
                    ink(cr, NIGHT, 1.0);
                    cr.set_line_width(2.2);
                    cr.move_to(p.0 - 0.45 * r, p.1);
                    cr.line_to(p.0 - 0.1 * r, p.1 + 0.35 * r);
                    cr.line_to(p.0 + 0.5 * r, p.1 - 0.35 * r);
                    let _ = cr.stroke();
                }
                Sign::Cross => {
                    line((-0.4, -0.4), (0.4, 0.4), (0.85, 0.87, 0.9));
                    line((-0.4, 0.4), (0.4, -0.4), (0.85, 0.87, 0.9));
                }
                Sign::Bar => line((-0.45, 0.0), (0.45, 0.0), (0.85, 0.87, 0.9)),
                Sign::Slash => line((-0.45, 0.45), (0.45, -0.45), grey),
                Sign::Plain | Sign::Gap => {}
            }
            if station.look.fill == Fill::Amber {
                ring(r + 5.0, AMBER, 1.0, 2.0, 0.0, TAU);
            }
            if state.chosen == Some(v) {
                ring(r + 9.0, WHITE, 0.55, 1.0, 0.0, TAU);
            } else if state.hover == Some(v) {
                ring(r + 9.0, WHITE, 0.3, 1.0, 0.0, TAU);
            }
        }
        // The goal: the last station.
        let g = state.screen(state.goal_place());
        let done = status.iter().filter(|s| **s == Status::Done).count() as f64 / status.len().max(1) as f64;
        glow(cr, g, 56.0 * k, mix((0.41, 0.48, 0.59), accent, done), 0.25 + 0.3 * done);
        ink(cr, NIGHT, 1.0);
        cr.arc(g.0, g.1, 15.0 * k.clamp(0.6, 1.4), 0.0, TAU);
        let _ = cr.fill();
        ink(cr, WHITE, 1.0);
        cr.set_line_width(3.0);
        cr.arc(g.0, g.1, 12.0 * k.clamp(0.6, 1.4), 0.0, TAU);
        let _ = cr.stroke();
        cr.arc(g.0, g.1, 5.0 * k.clamp(0.6, 1.4), 0.0, TAU);
        let _ = cr.fill();
        // Names: whole or not at all, never over another; the chosen, the pointed at and those worked on first.
        let mut taken: Vec<(f64, f64, f64, f64)> = (0..state.stations.len()).map(|v| state.screen(state.place(v))).map(|p| (p.0 - r, p.1 - r, p.0 + r, p.1 + r)).collect();
        let mut order: Vec<usize> = (0..state.stations.len()).collect();
        let must = |v: usize| state.chosen == Some(v) || state.hover == Some(v) || state.stations[v].look.train.is_some();
        order.sort_by_key(|&v| (!must(v), state.laid.stations[v].0, v));
        let goal_words = if state.goal.is_empty() { "The goal".to_string() } else { state.goal.clone() };
        name(cr, &goal_words, (g.0, g.1 + 15.0 * k.clamp(0.6, 1.4) + 6.0), 150.0, 3, true, WHITE, &mut taken);
        for v in order {
            if k >= 0.75 || must(v) {
                station_name(cr, state, v, must(v), &mut taken);
            }
        }
    }

    /// What moves: lights along the known tracks, and the trains.
    fn paint_moving(&self, cr: &cairo::Context, state: &State) {
        let (k, accent, still) = (state.view.k, self.accent(), less_motion() || !state.working());
        cr.set_line_cap(cairo::LineCap::Round);
        if state.working() {
            let status: Vec<Status> = state.stations.iter().map(|s| s.status).collect();
            for (n, track) in state.laid.tracks.iter().enumerate().filter(|(_, t)| known(t, &status)) {
                let corners = state.track(track);
                let hue = mix(HUES[track.line % HUES.len()], WHITE, 0.6);
                let head = if still { 0.5 } else { (state.time * 0.28 + n as f64 * 0.37).rem_euclid(1.0) };
                let points: Vec<(f64, f64)> = (0..7).map(|q| lines::along(&corners, (head - q as f64 * 0.025).max(0.0)).0).collect();
                for (width, alpha) in [(7.0, 0.25), (2.4, 0.9)] {
                    cr.move_to(points[0].0, points[0].1);
                    for p in &points[1..] {
                        cr.line_to(p.0, p.1);
                    }
                    ink(cr, hue, alpha);
                    cr.set_line_width(width * k);
                    let _ = cr.stroke();
                }
            }
        }
        for (v, station) in state.stations.iter().enumerate() {
            let Some(train) = station.look.train else { continue };
            let colour = if train == Train::Waits { AMBER } else { accent };
            let p = state.screen(state.place(v));
            glow(cr, p, 40.0 * k, colour, if still { 0.5 } else { 0.5 + 0.15 * (state.time * 2.2).sin() });
            let way = state.way_in(v);
            let part = match train {
                Train::Travels if still => 0.6,
                Train::Travels => 0.25 + 0.6 * (0.5 - 0.5 * (state.time * 0.5).cos()),
                Train::Waits => 0.72,
                Train::Arrived => 1.0,
            };
            let ((x, y), direction) = lines::along(&way, part);
            let s = k.clamp(0.6, 1.4);
            cr.save().ok();
            cr.translate(x, y);
            cr.rotate(direction);
            if train == Train::Arrived {
                cr.translate(-25.0 * s, 0.0); // its nose at the station
            }
            ink(cr, NIGHT, 1.0);
            round_rect(cr, -25.0 * s, -10.0 * s, 50.0 * s, 20.0 * s, 9.0 * s);
            let _ = cr.fill();
            ink(cr, colour, 1.0);
            round_rect(cr, -22.0 * s, -7.0 * s, 44.0 * s, 14.0 * s, 7.0 * s);
            let _ = cr.fill();
            ink(cr, (0.027, 0.07, 0.043), 1.0);
            for q in [-13.0, -3.0, 7.0] {
                cr.rectangle(q * s, -3.0 * s, 6.0 * s, 6.0 * s);
            }
            let _ = cr.fill();
            cr.restore().ok();
        }
        // A train must not hide where it is: its station's name again, over it, at the very same place
        // (a name that must be shown is drawn whatever is near, so `taken` changes nothing here).
        let mut taken = Vec::new();
        for v in (0..state.stations.len()).filter(|&v| state.stations[v].look.train.is_some()) {
            station_name(cr, state, v, true, &mut taken);
        }
    }
}

/// A station's name under it, in the colour of its state.
fn station_name(cr: &cairo::Context, state: &State, v: usize, must: bool, taken: &mut Vec<(f64, f64, f64, f64)>) {
    let (k, r) = (state.view.k, state.radius());
    let p = state.screen(state.place(v));
    let colour = if state.stations[v].look.fill == Fill::Amber { mix(AMBER, WHITE, 0.25) } else if state.stations[v].look.fill == Fill::Ring { (0.72, 0.76, 0.82) } else { (0.93, 0.94, 0.96) };
    name(cr, &state.stations[v].name, (p.0, p.1 + r + 6.0), (GAP.0 - 14.0).min(GAP.0 * k + 20.0), 4, must, colour, taken);
}

fn less_motion() -> bool {
    !gtk::Settings::default().is_some_and(|settings| settings.is_gtk_enable_animations())
}

/// Words under a place, in lines no wider than `width`, at most `most` of them, with a dark outline; not written at all
/// where they would run over what is there already, unless they `must` be read.
#[allow(clippy::too_many_arguments)]
fn name(cr: &cairo::Context, text: &str, (x, top): (f64, f64), width: f64, most: usize, must: bool, colour: Rgb, taken: &mut Vec<(f64, f64, f64, f64)>) {
    const LINE: f64 = 15.0;
    let measure = |line: &str| crate::sky::advance(&crate::sky::text_line(cr, line, must, 12.5));
    let lines = crate::sky::wrapped(text, width, measure);
    if (lines.len() > most || lines.iter().any(|line| measure(line) > width + 40.0))
        && !must {
            return; // whole or not at all
        }
    let lines: Vec<String> = lines.into_iter().take(most).collect();
    let wide = lines.iter().map(|line| measure(line)).fold(0.0, f64::max);
    let place = (x - wide / 2.0 - 3.0, top, x + wide / 2.0 + 3.0, top + lines.len() as f64 * LINE + 4.0);
    let over = |b: &(f64, f64, f64, f64)| place.0 < b.2 && b.0 < place.2 && place.1 < b.3 && b.1 < place.3;
    if !must && taken.iter().any(over) {
        return;
    }
    taken.push(place);
    cr.set_line_join(cairo::LineJoin::Round);
    for (n, line) in lines.iter().enumerate() {
        let layout = crate::sky::text_line(cr, line, must, 12.5);
        let (lx, ly) = (x - crate::sky::advance(&layout) / 2.0, top + 12.0 + n as f64 * LINE);
        crate::sky::outline_at(cr, &layout, lx, ly);
        ink(cr, NIGHT, 0.9);
        cr.set_line_width(4.0);
        let _ = cr.stroke();
        ink(cr, colour, 1.0);
        crate::sky::ink_at(cr, &layout, lx, ly);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lines::lay_out;

    fn mockup() -> Laid {
        lay_out(&[vec![], vec![0], vec![1], vec![1], vec![2], vec![2], vec![4, 5], vec![3, 6]])
    }

    #[test]
    fn every_mark_has_its_station_and_its_train() {
        use Fill::*;
        use Sign::*;
        let all = [
            (Mark::Done, White, Plain, None), (Mark::Pending, Ring, Plain, None), (Mark::Waits, Ring, Plain, None), (Mark::Working, Accent, Plain, Some(Train::Travels)),
            (Mark::Mine, Accent, Plain, None), (Mark::Needs, Amber, Plain, Some(Train::Waits)), (Mark::Check, Accent, Tick, Some(Train::Arrived)),
            (Mark::Failed, Ring, Cross, None), (Mark::Nobody, Ring, Gap, None), (Mark::Blocked, Ring, Bar, None), (Mark::Cancelled, Ring, Slash, None),
        ]; // fmt: skip
        for (mark, fill, sign, train) in all {
            assert_eq!(look(mark), Look { fill, sign, train }, "{mark:?}");
        }
    }

    #[test]
    fn known_track_and_track_ahead() {
        use Status::*;
        let laid = mockup();
        // As in the mockup: O1 and O2 done, O3 and O4 under way.
        let status = [Done, Done, InProgress, InProgress, Pending, Pending, Pending, Pending];
        let lit = |from: usize, to: Option<usize>| known(laid.tracks.iter().find(|t| t.from == from && t.to == to).unwrap(), &status);
        assert!(lit(0, Some(1)) && lit(1, Some(2)) && lit(1, Some(3)));
        assert!(!lit(2, Some(4)) && !lit(2, Some(5)) && !lit(3, Some(7)) && !lit(7, None));
        let all = [Done; 8];
        assert!(laid.tracks.iter().all(|t| known(t, &all)));
    }

    #[test]
    fn it_opens_on_all_of_a_small_plan_and_on_the_work_of_a_big_one() {
        let (view, whole) = first_view(&mockup(), (1000.0, 600.0), 0);
        assert!(whole && view.k >= 0.75 && view.k <= 1.25, "{view:?}");
        // The goal and O1 are both inside.
        for x in [0.0, 6.0 * GAP.0] {
            let seen = view.x + view.k * x;
            assert!(seen > 0.0 && seen < 1000.0, "{x}: {seen}");
        }
        let chain: Vec<Vec<usize>> = (0..40).map(|n| if n == 0 { vec![] } else { vec![n - 1] }).collect();
        let long = lay_out(&chain);
        let (view, whole) = first_view(&long, (1000.0, 600.0), 30);
        assert!(!whole && view.k == 1.0);
        let at = (view.x + 30.0 * GAP.0, view.y + f64::from(long.stations[30].1) * GAP.1);
        assert!((at.0 - 500.0).abs() < 1.0 && (at.1 - 300.0).abs() < 60.0, "the work is in the middle: {at:?}");
    }

    #[test]
    fn it_moves_only_while_an_agent_works_or_stations_glide() {
        assert_eq!(pace(true, true, false, true, false), Some(Duration::from_millis(33)));
        assert_eq!(pace(true, true, false, false, true), Some(Duration::from_millis(33)));
        assert_eq!(pace(true, true, false, false, false), None, "nobody works: the picture stands");
        for (seen, used, less) in [(false, true, false), (true, false, false), (true, true, true)] {
            assert_eq!(pace(seen, used, less, true, true), None);
        }
    }

    #[test]
    fn the_arrow_keys_follow_the_lines() {
        let laid = mockup();
        assert_eq!(next(&laid, None, Key::Right), Some(0), "nothing chosen: the first station");
        assert_eq!(next(&laid, Some(1), Key::Right), Some(2), "along its own line");
        assert_eq!(next(&laid, Some(2), Key::Left), Some(1));
        assert_eq!(next(&laid, Some(3), Key::Left), Some(1), "back along the line it came from");
        assert_eq!(next(&laid, Some(3), Key::Right), Some(7));
        assert_eq!(next(&laid, Some(7), Key::Right), None, "after the last: nothing");
        let (up, down) = if laid.stations[3].1 < 0 { (3, 5) } else { (5, 3) };
        assert_eq!((next(&laid, Some(2), Key::Up), next(&laid, Some(2), Key::Down)), (Some(up), Some(down)), "the nearest on the row above, and below");
        assert_eq!(next(&laid, Some(up), Key::Up), None);
    }
}

type Choice = Box<dyn Fn(&str, bool)>;
