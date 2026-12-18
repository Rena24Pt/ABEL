//! The Workspace tab: the windows agents opened on their own screen, as live pictures beside what each agent is doing.
//! Pictures are taken only while the tab is on screen (see `set_live`), one `grim` at a time, never written to disk.

use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet, VecDeque};
use std::rc::{Rc, Weak};


use gtk::prelude::*;
use gtk::{cairo, glib};
use gtk4 as gtk;

use crate::desk::{AgentWin, Desk, State};
use crate::shots::Shots;

pub const CSS: &str = "
.abel-ws { padding: 18px 22px; }
.abel-outer label.abel-ws-head { color: #b4bac6; font-size: 12.5px; margin-bottom: 6px; }
.abel-ws-card { border-radius: 12px; padding: 12px 14px; margin-bottom: 14px; background: rgba(255,255,255,.035); border: 1px solid rgba(255,255,255,.06); }
.abel-ws-card.needs { border-color: #f5b041; }
.abel-ws-dot { min-width: 10px; min-height: 10px; border-radius: 3px; }
.abel-ws-dot.c0 { background: #6fd3ff; } .abel-ws-dot.c1 { background: #c79bff; } .abel-ws-dot.c2 { background: #9be27a; }
.abel-ws-dot.c3 { background: #7fdbca; } .abel-ws-dot.c4 { background: #f7a8d8; } .abel-ws-dot.c5 { background: #a0b4ff; }
.abel-outer label.abel-ws-name { color: #eceff4; font-weight: 600; }
.abel-outer label.abel-ws-quiet { color: #8c94a3; font-size: 12.5px; }
.abel-outer label.abel-ws-chip { color: #cfd5de; font-size: 12px; padding: 1px 8px; border-radius: 9px; background: rgba(255,255,255,.06); }
.abel-outer label.abel-ws-state.needs { color: #f5b041; }
.abel-ws-picture { background: #05070a; border-radius: 8px; }
.abel-outer button.abel-ws-small { padding: 2px; border-radius: 6px; }
.abel-ws-closer { background: rgba(3,4,6,.92); }
";

/// Each agent's windows, and what is known of it.
#[derive(Debug, Clone, PartialEq)]
pub struct Card {
    pub agent: String,
    pub name: String,
    pub project: String,
    pub objective: String,
    /// It asks the owner something: first, in amber.
    pub needs: bool,
    pub working: bool,
    pub ended: bool,
    /// One of ABEL's terminals.
    pub terminal: Option<String>,
    pub colour: usize,
    /// Newest first: the first is the big picture.
    pub windows: Vec<AgentWin>,
}

impl Card {
    fn state(&self) -> &'static str {
        if self.needs {
            "Needs you"
        } else if self.working {
            "Working"
        } else if self.ended {
            "It ended"
        } else if self.agent.is_empty() {
            ""
        } else {
            "Idle"
        }
    }
}

/// One of six colours, the same for every window of one agent.
pub fn colour(agent: &str) -> usize {
    agent.bytes().map(usize::from).sum::<usize>() % 6
}

/// How many windows the tab shows; 0: it is not listed.
pub fn count(desk: &Desk) -> usize {
    desk.workspace.windows.len()
}

/// The cards in the order that matters: the agent that needs the owner, those at work, the rest, those that ended, and
/// the windows nobody is known to have opened. Within each, the newest window first.
pub fn cards(desk: &Desk) -> Vec<Card> {
    let mut found: Vec<Card> = Vec::new();
    for window in &desk.workspace.windows {
        if let Some(card) = found.iter_mut().find(|card| card.agent == window.agent) {
            card.windows.push(window.clone());
            continue;
        }
        let mut card = Card { agent: window.agent.clone(), name: String::new(), project: String::new(), objective: String::new(), needs: false, working: false,
                              ended: false, terminal: None, colour: colour(&window.agent), windows: vec![window.clone()] };  // fmt: skip
        if window.agent.is_empty() {
            card.name = "Not known whose".into();
        } else if let Some(outside) = desk.workspace.outside.iter().find(|one| one.agent == window.agent) {
            card.name = if outside.name.is_empty() { "An agent".into() } else { outside.name.clone() };
            card.project = outside.project.clone();
            (card.needs, card.working, card.ended) = (outside.state == "waiting", outside.state == "working", outside.ended);
        } else if let Some((project, terminal)) = desk.projects.iter().find_map(|project| project.terminals.iter().find(|one| one.id == window.agent).map(|one| (project, one))) {
            card.name = terminal.title.clone();
            card.project = project.name.clone();
            card.objective = terminal.objective.clone();
            card.terminal = Some(terminal.id.clone());
            (card.needs, card.ended) = (terminal.state == State::Waiting, terminal.state == State::Ended);
            card.working = matches!(terminal.state, State::Working | State::Starting | State::Running);
        } else {
            (card.name, card.ended) = (window.agent.clone(), true); // its terminal has gone from the list
        }
        found.push(card);
    }
    for card in &mut found {
        card.windows.sort_by_key(|a| std::cmp::Reverse(a.id));
    }
    let rank = |card: &Card| if card.agent.is_empty() { 4 } else if card.needs { 0 } else if card.working { 1 } else if card.ended { 3 } else { 2 };
    found.sort_by(|a, b| rank(a).cmp(&rank(b)).then(b.windows[0].id.cmp(&a.windows[0].id)));
    found
}

pub enum Act {
    Close(i64, String),
    Focus(i64, String),
    Terminal(String),
}

pub struct WorkspaceView {
    pub root: gtk::Overlay,
    list: gtk::Box,
    closer: gtk::Box,
    closer_area: gtk::DrawingArea,
    shown: RefCell<Vec<Card>>,
    /// The window each agent's big picture shows, when the owner chose one of its small ones.
    chosen: RefCell<HashMap<String, i64>>,
    pictures: Rc<RefCell<HashMap<String, cairo::ImageSurface>>>,
    failed: Rc<RefCell<HashSet<String>>>,
    areas: RefCell<Vec<(String, gtk::DrawingArea)>>,
    looking: Rc<RefCell<Option<String>>>,
    shots: Shots,
    pub desktop: Rc<crate::live_desktop::Desktop>,
    overview: gtk::ToggleButton,
    picker: gtk::MenuButton,
    visible: Cell<bool>,
    generation: Cell<u64>,
    queue: RefCell<VecDeque<String>>,
    act: Rc<dyn Fn(Act)>,
}

impl WorkspaceView {
    pub fn new(act: impl Fn(Act) + 'static) -> Rc<WorkspaceView> {
        WorkspaceView::with(act, Shots::grim())
    }

    fn with(act: impl Fn(Act) + 'static, shots: Shots) -> Rc<WorkspaceView> {
        let list = gtk::Box::new(gtk::Orientation::Vertical, 0);
        list.add_css_class("abel-ws");
        let scroller = gtk::ScrolledWindow::builder().child(&list).hscrollbar_policy(gtk::PolicyType::Never).vexpand(true).hexpand(true).build();
        let root = gtk::Overlay::new();
        let desktop = crate::live_desktop::Desktop::new();
        let body = gtk::Box::new(gtk::Orientation::Vertical, 8);
        body.add_css_class("abel-ws");
        let overview = gtk::ToggleButton::with_label("Window list");
        overview.set_halign(gtk::Align::Start);
        let picker = gtk::MenuButton::builder().hexpand(true).label("Guest windows").build();
        let tools = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        tools.append(&overview);
        tools.append(&picker);
        body.append(&tools);
        body.append(&desktop.root);
        body.append(&scroller);
        scroller.set_visible(false);
        root.set_child(Some(&body));
        root.set_visible(false);
        let closer = gtk::Box::new(gtk::Orientation::Vertical, 0);
        closer.add_css_class("abel-ws-closer");
        closer.set_visible(false);
        closer.set_focusable(true);
        let closer_area = gtk::DrawingArea::new();
        closer_area.set_vexpand(true);
        closer_area.set_hexpand(true);
        closer_area.set_margin_top(24);
        closer_area.set_margin_bottom(24);
        closer_area.set_margin_start(24);
        closer_area.set_margin_end(24);
        closer.append(&closer_area);
        root.add_overlay(&closer);
        let pictures: Rc<RefCell<HashMap<String, cairo::ImageSurface>>> = Rc::default();
        let failed: Rc<RefCell<HashSet<String>>> = Rc::default();
        let looking: Rc<RefCell<Option<String>>> = Rc::default();
        {
            let (pictures, failed, looking) = (pictures.clone(), failed.clone(), looking.clone());
            closer_area.set_draw_func(move |_, cr, w, h| {
                let capture = looking.borrow().clone().unwrap_or_default();
                draw(cr, w, h, pictures.borrow().get(&capture), failed.borrow().contains(&capture));
            });
        }
        let view = Rc::new(WorkspaceView {
            root, list, closer: closer.clone(), closer_area, shown: RefCell::default(), chosen: RefCell::default(), pictures, failed,
            areas: RefCell::default(), looking, shots, desktop, picker, overview: overview.clone(), visible: Cell::new(false), generation: Cell::new(0), queue: RefCell::default(), act: Rc::new(act),
        });  // fmt: skip
        let weak = Rc::downgrade(&view);
        overview.connect_toggled(move |button| {
            let Some(view) = weak.upgrade() else { return };
            let on = button.is_active();
            button.set_label(if on { "Back to desktop" } else { "Window list" });
            view.desktop.root.set_visible(!on);
            scroller.set_visible(on);
            view.set_live(view.visible.get());
            if on && view.visible.get() { view.look_once(); }
        });
        let weak = Rc::downgrade(&view);
        let click = gtk::GestureClick::new();
        click.connect_released(move |_, _, _, _| {
            if let Some(view) = weak.upgrade() {
                view.close_look();
            }
        });
        closer.add_controller(click);
        let weak = Rc::downgrade(&view);
        let keys = gtk::EventControllerKey::new();
        keys.connect_key_pressed(move |_, key, _, _| {
            if key != gtk::gdk::Key::Escape {
                return glib::Propagation::Proceed;
            }
            if let Some(view) = weak.upgrade() {
                view.close_look();
            }
            glib::Propagation::Stop
        });
        closer.add_controller(keys);
        view
    }

    /// The desk as it is now: the cards are made again only when something on them changed.
    pub fn show(self: &Rc<Self>, desk: &Desk) {
        self.shots.set_display(&desk.workspace.display);
        let now = cards(desk);
        if *self.shown.borrow() == now {
            return;
        }
        // Pictures and choices of windows that are gone go with them: a capture is never used again.
        let captures: HashSet<&str> = now.iter().flat_map(|card| card.windows.iter().map(|one| one.capture.as_str())).collect();
        self.pictures.borrow_mut().retain(|capture, _| captures.contains(capture.as_str()));
        self.failed.borrow_mut().retain(|capture| captures.contains(capture.as_str()));
        self.chosen.borrow_mut().retain(|agent, _| now.iter().any(|card| card.agent == *agent));
        let menu = gtk::Popover::new();
        let choices = gtk::Box::new(gtk::Orientation::Vertical, 3);
        self.picker.set_label("Guest windows");
        for card in &now {
            for win in &card.windows {
                let title = format!("{} · {} · {}", card.name, card.project, win.program);
                if win.focused {
                    self.picker.set_label(&format!("Guest · {}", title.chars().take(48).collect::<String>()));
                }
                let button = gtk::Button::with_label(&format!("{}  #{}", title.chars().take(48).collect::<String>(), win.id));
                button.set_tooltip_text(Some(&win.title));
                let (weak, id, key) = (Rc::downgrade(self), win.id, win.capture.clone());
                button.connect_clicked(move |_| {
                    if let Some(view) = weak.upgrade() {
                        view.picker.popdown();
                        view.overview.set_active(false);
                        (view.act)(Act::Focus(id, key.clone()));
                    }
                });
                choices.append(&button);
            }
        }
        let scroll = gtk::ScrolledWindow::builder().child(&choices).propagate_natural_height(true).max_content_height(360)
            .hscrollbar_policy(gtk::PolicyType::Never).build();
        menu.set_child(Some(&scroll));
        self.picker.set_popover(Some(&menu));
        self.shown.replace(now);
        self.build();
    }

    pub fn reduced_motion(&self) {
        self.overview.set_active(true);
    }

    pub fn set_live(self: &Rc<Self>, live: bool) {
        let was_live = self.visible.replace(live);
        if live && !was_live && self.overview.is_active() {
            self.look_once();
        }
        if !live || !self.overview.is_active() {
            self.generation.set(self.generation.get().wrapping_add(1));
            self.queue.borrow_mut().clear();
            self.pictures.borrow_mut().clear();
            self.close_look();
        }
        let capture = if live && !self.overview.is_active() {
            self.shown.borrow().iter().flat_map(|card| &card.windows).max_by_key(|win| (win.focused, win.id)).map(|w| w.capture.clone())
        } else { None };
        self.desktop.display(capture.as_deref().unwrap_or_default());
    }

    /// One explicit batch of snapshots.
    pub fn look_once(self: &Rc<Self>) {
        let all: Vec<String> = self.shown.borrow().iter().flat_map(|card| card.windows.iter().map(|one| one.capture.clone())).collect();
        self.queue.replace(all.into());
        self.next(true);
    }

    fn next(self: &Rc<Self>, chain: bool) {
        let generation = self.generation.get();
        if self.shots.busy() {
            return; // the picture being taken carries on with the queue, or the next tick does
        }
        let Some(capture) = self.queue.borrow_mut().pop_front() else { return };
        let weak: Weak<WorkspaceView> = Rc::downgrade(self);
        let key = capture.clone();
        self.shots.take(&capture, move |picture| {
            let Some(view) = weak.upgrade() else { return };
            if generation != view.generation.get() || !view.shown.borrow().iter().flat_map(|c| &c.windows).any(|w| w.capture == key) {
                if view.visible.get() && view.overview.is_active() { view.next(true); }
                return;
            }
            match picture {
                Some(picture) => {
                    view.failed.borrow_mut().remove(&key);
                    let mut cache = view.pictures.borrow_mut();
                    let cost = |p: &cairo::ImageSurface| p.stride() as usize * p.height() as usize;
                    cache.remove(&key);
                    if cache.values().map(cost).sum::<usize>() + cost(&picture) <= 64 * 1024 * 1024 {
                        cache.insert(key.clone(), picture);
                    } else {
                        view.failed.borrow_mut().insert(key.clone());
                    }
                }
                None => {
                    view.failed.borrow_mut().insert(key.clone());
                }
            }
            let areas: Vec<gtk::DrawingArea> = view.areas.borrow().iter().filter(|(one, _)| *one == key).map(|(_, area)| area.clone()).collect();
            areas.iter().for_each(|area| area.queue_draw());
            if view.looking.borrow().as_deref() == Some(key.as_str()) {
                view.closer_area.queue_draw();
            }
            if chain {
                view.next(true);
            }
        });
    }

    fn big<'a>(&self, card: &'a Card) -> Option<&'a AgentWin> {
        let chosen = self.chosen.borrow().get(&card.agent).copied();
        card.windows.iter().find(|one| Some(one.id) == chosen).or(card.windows.first())
    }

    fn look_closer(&self, capture: &str) {
        self.looking.replace(Some(capture.to_string()));
        self.closer.set_visible(true);
        self.closer.grab_focus();
        self.closer_area.queue_draw();
    }

    fn close_look(&self) {
        self.looking.replace(None);
        self.closer.set_visible(false);
    }

    fn area(&self, capture: &str, width: i32, height: i32) -> gtk::DrawingArea {
        let area = gtk::DrawingArea::new();
        area.add_css_class("abel-ws-picture");
        area.set_content_width(width);
        area.set_content_height(height);
        let (pictures, failed, key) = (self.pictures.clone(), self.failed.clone(), capture.to_string());
        area.set_draw_func(move |_, cr, w, h| draw(cr, w, h, pictures.borrow().get(&key), failed.borrow().contains(&key)));
        self.areas.borrow_mut().push((capture.to_string(), area.clone()));
        area
    }

    fn build(self: &Rc<Self>) {
        while let Some(child) = self.list.first_child() {
            self.list.remove(&child);
        }
        self.areas.borrow_mut().clear();
        let head = label("Snapshots · choose Look again to refresh", "abel-ws-head");
        self.list.append(&head);
        let shown = self.shown.borrow().clone();
        for card in &shown {
            self.list.append(&self.card(card));
        }
    }

    fn card(self: &Rc<Self>, card: &Card) -> gtk::Box {
        let root = gtk::Box::new(gtk::Orientation::Vertical, 8);
        root.add_css_class("abel-ws-card");
        if card.needs {
            root.add_css_class("needs");
        }
        let top = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let dot = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        dot.add_css_class("abel-ws-dot");
        dot.add_css_class(&format!("c{}", card.colour));
        dot.set_valign(gtk::Align::Center);
        top.append(&dot);
        top.append(&label(&card.name, "abel-ws-name"));
        if !card.project.is_empty() {
            top.append(&label(&card.project, "abel-ws-quiet"));
        }
        if !card.objective.is_empty() {
            top.append(&label(&card.objective, "abel-ws-chip"));
        }
        let state = label(card.state(), "abel-ws-state");
        state.add_css_class("abel-ws-quiet");
        if card.needs {
            state.add_css_class("needs");
        }
        state.set_hexpand(true);
        state.set_xalign(1.0);
        top.append(&state);
        root.append(&top);
        let Some(big) = self.big(card).cloned() else { return root };
        let picture = self.area(&big.capture, 480, 270);
        picture.set_hexpand(true);
        root.append(&picture);
        root.append(&label(&format!("{} · {}", big.title, big.program), "abel-ws-quiet"));
        if card.windows.len() > 1 {
            let smalls = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            for one in card.windows.iter().filter(|one| one.id != big.id) {
                let button = gtk::Button::new();
                button.add_css_class("flat");
                button.add_css_class("abel-ws-small");
                button.set_child(Some(&self.area(&one.capture, 160, 90)));
                button.set_tooltip_text(Some(&format!("{} · {}", one.title, one.program)));
                let (weak, agent, id) = (Rc::downgrade(self), card.agent.clone(), one.id);
                button.connect_clicked(move |_| {
                    if let Some(view) = weak.upgrade() {
                        view.chosen.borrow_mut().insert(agent.clone(), id);
                        view.build();
                    }
                });
                smalls.append(&button);
            }
            root.append(&smalls);
        }
        if card.agent.starts_with("pid:") {
            root.append(&label("Started outside ABEL: ABEL shows only its windows and what its hooks say.", "abel-ws-quiet"));
        }
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        let closer = crate::desk_list::dressed("search", "Look closer", "This picture, as large as the tab (Esc goes back)");
        let (weak, capture) = (Rc::downgrade(self), big.capture.clone());
        closer.connect_clicked(move |_| {
            if let Some(view) = weak.upgrade() {
                view.look_closer(&capture);
            }
        });
        buttons.append(&closer);
        let again = crate::desk_list::dressed("again", "Look again", "New pictures of every window now");
        let weak = Rc::downgrade(self);
        again.connect_clicked(move |_| {
            if let Some(view) = weak.upgrade() {
                view.look_once();
            }
        });
        buttons.append(&again);
        let ids: Vec<_> = card.windows.iter().filter(|w| card.ended || w.id == big.id).map(|w| (w.id, w.capture.clone())).collect();
        let close = crate::desk_list::dressed("close", if card.ended && ids.len() > 1 { "Close all" } else { "Close this window" }, "Asks the window to close, as its own close button would");
        let act = self.act.clone();
        close.connect_clicked(move |_| ids.iter().for_each(|(id, capture)| act(Act::Close(*id, capture.clone()))));
        buttons.append(&close);
        if let Some(terminal) = card.terminal.clone() {
            let open = crate::desk_list::dressed("term", "Its terminal", "");
            let act = self.act.clone();
            open.connect_clicked(move |_| act(Act::Terminal(terminal.clone())));
            buttons.append(&open);
        }
        root.append(&buttons);
        root
    }
}

fn label(text: &str, class: &str) -> gtk::Label {
    let label = gtk::Label::new(Some(text));
    label.add_css_class(class);
    label.set_xalign(0.0);
    label.set_wrap(true);
    label
}

/// A picture scaled to fit, keeping its shape; words when there is none yet.
fn draw(cr: &cairo::Context, w: i32, h: i32, picture: Option<&cairo::ImageSurface>, failed: bool) {
    let (w, h) = (f64::from(w), f64::from(h));
    let Some(picture) = picture.filter(|one| one.width() > 0 && one.height() > 0) else {
        cr.set_source_rgb(0.55, 0.58, 0.64);
        cr.set_font_size(13.0);
        let words = if failed { "No picture" } else { "…" };
        let extents = cr.text_extents(words).ok();
        let width = extents.map_or(0.0, |one| one.width());
        cr.move_to((w - width) / 2.0, h / 2.0);
        let _ = cr.show_text(words);
        return;
    };
    let scale = (w / f64::from(picture.width())).min(h / f64::from(picture.height()));
    let (pw, ph) = (f64::from(picture.width()) * scale, f64::from(picture.height()) * scale);
    let _ = cr.save();
    cr.translate((w - pw) / 2.0, (h - ph) / 2.0);
    cr.scale(scale, scale);
    if cr.set_source_surface(picture, 0.0, 0.0).is_ok() {
        cr.source().set_filter(cairo::Filter::Bilinear);
        let _ = cr.paint();
    }
    let _ = cr.restore();
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::desk::{AgentWin, Desk, Outside, Project, Space, State, Terminal};
    use std::cell::RefCell;
    use std::rc::Rc;

    fn window(id: i64, agent: &str) -> AgentWin {
        AgentWin { id, focused: false, capture: format!("{id:032x}"), program: "chromium".into(), title: format!("w{id}"), width: 1920, height: 1050, agent: agent.into() }
    }

    fn desk(windows: Vec<AgentWin>) -> Desk {
        let agent = |id: &str, state| Terminal { id: id.into(), title: format!("Claude Code {id}"), agent: "claude".into(), state, objective: "O1 · the tab".into(), ..Default::default() };
        Desk {
            projects: vec![Project { id: 1, name: "lab".into(), terminals: vec![agent("t1", State::Working), agent("t2", State::Waiting), agent("t3", State::Ended)], ..Default::default() }],
            workspace: Space { screen: "on".into(), display: String::new(), windows, outside: vec![Outside { agent: "pid:77".into(), name: "Codex".into(), project: "home".into(), state: "working".into(), ended: false }] },
            ..Default::default()
        }
    }

    #[test]
    fn cards_come_in_the_order_that_matters() {
        let shown = cards(&desk(vec![window(9, "t3"), window(8, "pid:77"), window(7, "t1"), window(6, "t2"), window(5, ""), window(4, "t1")]));
        let order: Vec<(&str, &str)> = shown.iter().map(|card| (card.agent.as_str(), card.name.as_str())).collect();
        assert_eq!(order, [("t2", "Claude Code t2"), ("pid:77", "Codex"), ("t1", "Claude Code t1"), ("t3", "Claude Code t3"), ("", "Not known whose")]);
        assert_eq!((shown[0].needs, shown[3].ended, shown[1].terminal.as_deref(), shown[2].terminal.as_deref()), (true, true, None, Some("t1")));
        assert_eq!((shown[2].project.as_str(), shown[2].objective.as_str(), shown[1].project.as_str()), ("lab", "O1 · the tab", "home"));
        assert!(shown.iter().all(|card| card.colour < 6) && shown[2].colour == colour("t1"));
    }

    #[test]
    fn the_newest_window_is_the_big_picture() {
        let shown = cards(&desk(vec![window(4, "t1"), window(7, "t1"), window(5, "t1")]));
        assert_eq!(shown[0].windows.iter().map(|one| one.id).collect::<Vec<_>>(), [7, 5, 4]);
    }

    /// The tab off screen (`GDK_BACKEND=broadway`), with made-up pictures; saved where `PLAN_SHOTS` says.
    #[test]
    #[ignore]
    fn by_hand() {
        use crate::plan_view::by_hand::{save, wait};
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let picture = |w: usize, h: usize, tint: u8| {
            let mut bytes = format!("P6\n{w} {h}\n255\n").into_bytes();
            for y in 0..h {
                for x in 0..w {
                    let top = y < h / 12;
                    bytes.extend([if top { 40 } else { (x * 255 / w) as u8 / 3 + tint }, if top { 44 } else { 60 + (y * 120 / h) as u8 }, if top { 52 } else { 90 }]);
                }
            }
            bytes
        };
        let shots = crate::shots::Shots::new(move |capture: &str, done: crate::shots::Done| {
            let tint = capture.bytes().last().unwrap_or(0) % 60;
            done(if capture.ends_with('6') { None } else { Some(picture(480, 270, tint)) })
        });
        let asked: Rc<RefCell<Vec<i64>>> = Rc::default();
        let into = asked.clone();
        let view = WorkspaceView::with(move |act| if let Act::Close(id, _) = act { into.borrow_mut().push(id) }, shots);
        let frame = gtk::Box::new(gtk::Orientation::Vertical, 0);
        frame.add_css_class("abel-outer");
        frame.add_css_class("abel-app");
        frame.append(&view.root);
        view.root.set_visible(true);
        view.root.set_vexpand(true);
        let shown = gtk::Window::builder().default_width(1500).default_height(1300).child(&frame).build();
        let css = gtk::CssProvider::new();
        css.load_from_string(&format!("@define-color abel_accent #45e0a0; .abel-app {{ background: #07090c; color: #eceff4; }} {}{CSS}", crate::desk_list::CSS));
        gtk::style_context_add_provider_for_display(&WidgetExt::display(&shown), &css, 900);
        shown.present();
        view.show(&desk(vec![window(9, "t1"), window(8, "pid:77"), window(7, "t2"), window(6, "t2"), window(5, "t1"), window(4, "")]));
        view.look_once();
        wait(500);
        if let Ok(folder) = std::env::var("PLAN_SHOTS") {
            save(&frame, &format!("{folder}/workspace-1500.png"));
            shown.set_default_size(1000, 1300);
            wait(400);
            save(&frame, &format!("{folder}/workspace-1000.png"));
        }
        shown.destroy();
    }

    /// What the tab costs with three windows of 1936 x 1096 on a timer, `grim` left out (measured apart): CPU of this process.
    #[test]
    #[ignore]
    fn costs() {
        use crate::plan_view::by_hand::wait;
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let (w, h) = (1936, 1096);
        let mut bytes = format!("P6\n{w} {h}\n255\n").into_bytes();
        bytes.extend((0..w * h * 3).map(|n| (n % 251) as u8));
        let shots = crate::shots::Shots::new(move |_: &str, done: crate::shots::Done| done(Some(bytes.clone())));
        let view = WorkspaceView::with(|_| (), shots);
        view.root.set_visible(true);
        let shown = gtk::Window::builder().default_width(1000).default_height(1300).child(&view.root).build();
        shown.present();
        view.show(&desk(vec![window(9, "t1"), window(8, "pid:77"), window(7, "t2")]));
        wait(500);
        let cpu = || {
            let stat = std::fs::read_to_string("/proc/self/stat").unwrap();
            let parts: Vec<u64> = stat.rsplit(')').next().unwrap().split_whitespace().skip(11).take(2).map(|one| one.parse().unwrap()).collect();
            parts[0] + parts[1]
        };
        let before = cpu();
        view.set_live(true);
        wait(10_000);
        view.set_live(false);
        println!("tab with three windows: {} ticks of 10 ms in 10 s", cpu() - before);
        shown.destroy();
    }

    fn held() -> (Rc<WorkspaceView>, Rc<RefCell<Vec<crate::shots::Done>>>) {
        let held: Rc<RefCell<Vec<crate::shots::Done>>> = Rc::default();
        let into = held.clone();
        let shots = crate::shots::Shots::new(move |_: &str, done: crate::shots::Done| into.borrow_mut().push(done));
        (WorkspaceView::with(|_| (), shots), held)
    }

    /// Off screen (`GDK_BACKEND=broadway`), like `by_hand`.
    #[test]
    #[ignore]
    fn pictures_of_windows_that_are_gone_are_dropped() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let (view, held) = held();
        view.show(&desk(vec![window(9, "t1"), window(8, "t2")]));
        view.look_once();
        let first = held.borrow_mut().remove(0);
        first(Some(b"P6\n1 1\n255\n\x01\x02\x03".to_vec()));
        let second = held.borrow_mut().remove(0);
        second(None);
        assert_eq!((view.pictures.borrow().len(), view.failed.borrow().len()), (1, 1));
        view.show(&desk(vec![window(7, "t1")]));
        assert_eq!((view.pictures.borrow().len(), view.failed.borrow().len()), (0, 0));
    }

    /// Off screen (`GDK_BACKEND=broadway`), like `by_hand`.
    #[test]
    #[ignore]
    fn a_picture_refused_while_another_is_taken_is_not_a_failed_one() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let (view, held) = held();
        view.show(&desk(vec![window(9, "t1"), window(8, "t2")]));
        view.look_once();
        view.next(false); // the timer, while the first picture is being taken
        assert_eq!((held.borrow().len(), view.failed.borrow().len(), view.queue.borrow().len()), (1, 0, 1));
        view.set_live(false);
        let late = held.borrow_mut().remove(0);
        late(None);
        assert!(held.borrow().is_empty() && view.failed.borrow().is_empty() && view.queue.borrow().is_empty());
    }

    #[test]
    fn the_tab_is_listed_only_with_windows() {
        assert_eq!(count(&desk(vec![])), 0);
        assert_eq!(count(&desk(vec![window(1, "t1"), window(2, "")])), 2);
        assert_eq!(count(&Desk::default()), 0, "an older core says nothing of it");
    }
}
