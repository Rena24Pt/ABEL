//! ABEL's window: the owner's projects and their terminals at the left, the chosen terminal or a page in
//! the middle, the conversation at the right. An ordinary window, opened with a key and closed without
//! ending anything: the terminals live in the core's tmux, the conversation goes back to the small box.
//!
//! What fits, where the conversation is and which keys it keeps are in app_rules.rs. A key pressed in a
//! terminal goes to its program and nowhere else, except those few.

use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::rc::{Rc, Weak};
use std::time::Duration;

use gtk::prelude::*;
use gtk::{gdk, gio, glib};
use gtk4 as gtk;

use crate::agent_card::{self, AgentCard};
use crate::handoff_card::{self, HandoffCard};
use crate::app_rules::{self as rules, App, Chord, Home, Key, Wish};
use crate::chat::Chat;
use crate::composer::{self, why_send_is_off, Composer};
use crate::desk::{self, Ask, Desk, Message, Other, State};
use crate::desk_link::{self, DeskLink};
use crate::desk_list::{self, dressed, flat, picture, Act, DeskList};
use crate::files::{self, Files};
use crate::workspace_view::{self, WorkspaceView};
use crate::plan_view::{self, PlanView};
use crate::menu::{self, one as one_of, Item};
use crate::navigator::{self, Grouping, Look, Scene};
use crate::orb::Orb;
use crate::pages::{Section, Tab};
use crate::panel;
use crate::sheet::{self, Sheet};
use crate::state::{Remembered, APP_LEAST};
use crate::terminal_view::{self, TerminalView, Told as Screen};

/// Under this height she is drawn half as large in the list.
const LOW: i32 = 640;
/// An agent that got a text and has not begun after this long: something is in the way.
const BEGINS_WITHIN: Duration = Duration::from_secs(10);
const AWAY: &str = "ABEL's core is away. Your terminals go on.";

pub(crate) const CSS: &str = "
.abel-outer label.abel-strip { background-color: #10141b; color: #b4bac6; font-size: 12.5px; padding: 7px 14px; }
.abel-outer label.abel-strip.error { color: #ff9d95; }
window.abel-app { background-color: #07090c; }
.abel-outer.abel-app { border-radius: 0; box-shadow: none; }
.abel-bar { min-height: 47px; padding: 0 10px; box-shadow: inset 0 -1px 0 rgba(255,255,255,0.07); }
.abel-outer label.abel-bar-title { font-size: 14.5px; font-weight: 600; padding: 0 12px 0 8px; }
.abel-bar button.abel-flat { padding: 5px 12px; border-radius: 9px; color: #8c94a3; font-size: 13.5px; }
.abel-bar button.abel-flat:hover { color: #eceff4; background-color: #10141b; }
.abel-bar button.abel-flat.on { color: #eceff4; background-color: #1a1f28; }
.abel-bar button.abel-flat.on .abel-icon { color: @abel_accent; }
.abel-bar button.abel-flat.side { color: #b4bac6; font-size: 13px; padding: 5px 10px; }
.abel-bar button.abel-flat.needs { color: #f0bd6a; }
.abel-pane-head { min-height: 40px; padding: 0 8px 0 16px; background-color: #0b0e13; box-shadow: inset 0 -1px 0 rgba(255,255,255,0.07); }
.abel-outer label.abel-pane-state { color: #8c94a3; font-size: 12.5px; }
.abel-outer label.abel-pane-state.running { color: @abel_accent; }
.abel-outer label.abel-pane-state.waiting { color: #f0bd6a; }
.abel-outer label.abel-pane-state.failed { color: #ff9d95; }
.abel-outer label.abel-pane-name { font-size: 13.5px; font-weight: 600; }
.abel-outer label.abel-pane-says { color: #8c94a3; font-size: 12.5px; }
.abel-screen { padding: 0; border: 1px solid transparent; }
.abel-screen vte-terminal { padding: 8px 10px; }
.abel-screen:focus-within { border-color: alpha(@abel_accent, 0.55); }
.abel-pane-foot { background-color: #10141b; padding: 7px 10px 7px 14px; }
.abel-second { border-left: 1px solid rgba(255,255,255,0.09); }
.abel-talk-side { background-color: #0b0e13; box-shadow: inset 1px 0 0 rgba(255,255,255,0.07); }
.abel-outer label.abel-empty-title { font-size: 18px; font-weight: 600; }
.abel-outer label.abel-empty-text { color: #b4bac6; font-size: 13.5px; }
";

/// What the avatar has to know.
pub enum Told {
    App(App),
    /// Something of it is to be remembered (see `remember`).
    Keep,
    /// She is wanted on the desktop.
    Overlay,
}

/// The place of one terminal.
struct Pane {
    root: gtk::Box,
    head: gtk::Box,
    name: gtk::Label,
    says: gtk::Label,
    /// What it is doing: a shape and a word.
    state: gtk::Box,
    more: gtk::Box,
    body: gtk::Box,
    foot: gtk::Box,
    shown: RefCell<Option<String>>,
    view: RefCell<Option<Rc<TerminalView>>>,
    /// Why it is not to be seen, in the core's words.
    refused: RefCell<Option<String>>,
}

pub struct AppWindow {
    window: gtk::Window,
    chat: Rc<Chat>,
    link: Rc<DeskLink>,
    list: Rc<DeskList>,
    sheet: Rc<Sheet>,
    /// The card for a new agent, while it is open.
    starts: RefCell<Option<Rc<AgentCard>>>,
    handing: RefCell<Option<Rc<HandoffCard>>>,
    composer: Rc<Composer>,
    files: Rc<Files>,
    workspace: Rc<WorkspaceView>,
    plan_view: Rc<PlanView>,
    middle: gtk::Box,
    chooser: gtk::Button,
    title: gtk::Label,
    bar: gtk::Box,
    split: gtk::Button,
    back: gtk::Button,
    away_button: gtk::Button,
    stage: gtk::DrawingArea,
    talk_button: gtk::Button,
    desk_place: gtk::Overlay,
    paper_place: gtk::Overlay,
    pair: gtk::Box,
    panes: [Pane; 2],
    active: Cell<usize>,
    empty: gtk::Box,
    empty_words: gtk::Box,
    talk: gtk::Box,
    elsewhere: gtk::Box,
    desk: RefCell<Desk>,
    /// The core has told of the desk at least once.
    known: Cell<bool>,
    away: Cell<bool>,
    others: RefCell<Vec<Other>>,
    /// How the list is grouped, and what is folded in it.
    look: RefCell<Look>,
    /// The terminal whose line was last brought into sight, and the groups it stood in.
    revealed: RefCell<Option<(String, Vec<String>)>>,
    /// How wide the list was dragged, and the strip that does it.
    list_wanted: Cell<i32>,
    grip: gtk::Box,
    /// Folder -> how many files Files counted there, and what its terminals were doing then.
    changed: RefCell<HashMap<String, (usize, String)>>,
    /// Terminals that ended since they were last looked at.
    news: RefCell<HashSet<String>>,
    /// A project was asked for (those there were before): it gets this terminal when it is there, or a new shell.
    expects: RefCell<Option<(Vec<i64>, Option<String>)>>,
    app: Cell<App>,
    open: Cell<bool>,
    width: Cell<i32>,
    pane_width: Cell<i32>,
    /// Two are really side by side: it was asked for, and there is room.
    split_now: Cell<bool>,
    /// What was up when it was last laid out.
    tab: Cell<Tab>,
    online: Cell<bool>,
    /// What the list says, where the list is not shown.
    strip: gtk::Label,
    wish: Cell<Wish>,
    told: Box<dyn Fn(Told)>,
    me: Weak<AppWindow>,
}

fn words(text: &str, class: &str) -> gtk::Label {
    let label = gtk::Label::new(Some(text)); // plain text
    label.set_xalign(0.0);
    label.set_ellipsize(gtk::pango::EllipsizeMode::End);
    label.add_css_class(class);
    label
}

/// What the terminals in a folder are doing. Once it is something else, what was counted there may be old.
fn doing(desk: &Desk, tree: &str) -> String {
    desk.projects.iter().flat_map(|project| &project.terminals).filter(|one| one.tree == tree).map(|one| format!("{} {:?} {} ", one.id, one.state, one.since)).collect()
}

/// The strip at the list's edge: dragged, it makes the list wider or narrower; pressed twice, as it was at first.
fn grip(app: &Weak<AppWindow>) -> gtk::Box {
    let grip = gtk::Box::new(gtk::Orientation::Vertical, 0);
    grip.add_css_class("abel-list-grip");
    grip.set_halign(gtk::Align::Start);
    grip.set_cursor_from_name(Some("col-resize"));
    grip.set_tooltip_text(Some("Drag to make the list wider or narrower\nPress twice: as it was"));
    let drag = gtk::GestureDrag::new();
    let (weak, handle) = (app.clone(), grip.downgrade());
    drag.connect_drag_update(move |drag, x, _| {
        let (Some(app), Some(handle), Some((from, y))) = (weak.upgrade(), handle.upgrade(), drag.start_point()) else { return };
        handle.add_css_class("drag");
        // Measured in the window, which stays put while the strip itself moves under the pointer.
        if let Some(at) = handle.compute_point(&app.window, &gtk::graphene::Point::new((from + x) as f32, y as f32)) {
            app.pulled(Some(f64::from(at.x())), false);
        }
    });
    let (weak, handle) = (app.clone(), grip.downgrade());
    drag.connect_drag_end(move |_, x, _| {
        handle.upgrade().iter().for_each(|handle| handle.remove_css_class("drag"));
        if let Some(app) = weak.upgrade().filter(|_| x != 0.0) {
            app.pulled(None, true);
        }
    });
    grip.add_controller(drag);
    let twice = gtk::GestureClick::new();
    let weak = app.clone();
    twice.connect_pressed(move |_, presses, _, _| {
        if let Some(app) = weak.upgrade().filter(|_| presses == 2) {
            app.pulled(Some(f64::from(rules::LIST)), true);
        }
    });
    grip.add_controller(twice);
    grip
}

fn empty_out(place: &gtk::Box) {
    while let Some(child) = place.first_child() {
        place.remove(&child);
    }
}

impl Pane {
    fn new() -> Pane {
        let column = |class: &str, way| {
            let place = gtk::Box::new(way, 0);
            place.add_css_class(class);
            place
        };
        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.set_hexpand(true);
        let head = column("abel-pane-head", gtk::Orientation::Horizontal);
        head.set_spacing(10);
        let (name, says) = (words("", "abel-pane-name"), words("", "abel-pane-says"));
        says.set_hexpand(true);
        let state = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        let more = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        more.set_valign(gtk::Align::Center);
        head.append(&name);
        head.append(&says);
        head.append(&state);
        head.append(&more);
        let body = column("abel-screen", gtk::Orientation::Vertical);
        body.set_vexpand(true);
        let foot = column("abel-pane-foot", gtk::Orientation::Horizontal);
        foot.set_spacing(6);
        foot.set_visible(false);
        root.append(&head);
        root.append(&body);
        root.append(&foot);
        Pane { root, head, name, says, state, more, body, foot, shown: RefCell::default(), view: RefCell::default(), refused: RefCell::default() }
    }

    fn shows(&self) -> Option<String> {
        self.shown.borrow().clone()
    }

    fn view(&self) -> Option<Rc<TerminalView>> {
        self.view.borrow().clone()
    }
}

/// What is checked out where this agent works, in words.
fn branch_now(one: &desk::Terminal) -> &str {
    if one.on.is_empty() { "no branch" } else { &one.on }
}

impl AppWindow {
    pub fn new(app: &gtk::Application, chat: Rc<Chat>, orb: &Rc<Orb>, stage: &gtk::DrawingArea, kept: &Remembered, told: impl Fn(Told) + 'static) -> Rc<AppWindow> {
        let css = gtk::CssProvider::new();
        css.load_from_string(&[CSS, desk_list::CSS, sheet::CSS, menu::CSS, agent_card::CSS, handoff_card::CSS, composer::CSS, files::CSS, workspace_view::CSS, crate::plan_parts::CSS, crate::lines_view::CSS].concat());
        if let Some(display) = gdk::Display::default() {
            gtk::style_context_add_provider_for_display(&display, &css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION + 1);
        }
        let window = gtk::Window::builder().application(app).title("ABEL").decorated(false).default_width(kept.app_width).default_height(kept.app_height).build();
        window.add_css_class("abel-app");

        let bar = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        bar.add_css_class("abel-bar");
        let chooser = flat("Projects", "Your projects and the pages");
        let title = words("", "abel-bar-title");
        let space = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        space.set_hexpand(true);
        let split = dressed("split", "Split", "Two terminals side by side (Ctrl+Shift+D)");
        let back = dressed("term", "Terminals", "Back to your terminals (Ctrl+1)");
        let away = dressed("overlay", "Back to overlay", "Close this window, and she is on the desktop");
        let talk_button = dressed("chat", "Chat", "Show the conversation (Ctrl+Shift+B)");
        bar.append(&chooser);
        bar.append(&title);
        bar.append(chat.tabs());
        bar.append(&space);
        for button in [&split, &back, &away, &talk_button] {
            button.add_css_class("side");
            button.set_valign(gtk::Align::Center);
            bar.append(button);
        }
        chooser.set_valign(gtk::Align::Center);

        let panes = [Pane::new(), Pane::new()];
        panes[1].root.add_css_class("abel-second");
        let pair = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        pair.set_homogeneous(true);
        pair.append(&panes[0].root);
        pair.append(&panes[1].root);
        let empty = gtk::Box::new(gtk::Orientation::Vertical, 12);
        empty.set_halign(gtk::Align::Center);
        empty.set_valign(gtk::Align::Center);
        empty.set_hexpand(true);
        empty.set_vexpand(true);
        orb.widget().set_halign(gtk::Align::Center);
        let empty_words = gtk::Box::new(gtk::Orientation::Vertical, 10);
        empty.append(orb.widget());
        empty.append(&empty_words);
        let terminals = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        terminals.append(&empty);
        terminals.append(&pair);
        let desk_place = gtk::Overlay::new(); // the composer lies over the terminals
        desk_place.set_vexpand(true);
        desk_place.set_child(Some(&terminals));
        let ruler = || {
            let ruler = gtk::DrawingArea::new(); // draws nothing: the one widget that says when its size changes
            ruler.set_can_target(false);
            ruler
        };
        let paper_place = gtk::Overlay::new();
        // A page that needs more room than there is moves sideways in here, and never pushes the chat away.
        let paper = gtk::ScrolledWindow::new();
        paper.set_policy(gtk::PolicyType::Automatic, gtk::PolicyType::Never);
        paper.set_child(Some(chat.paper()));
        paper_place.set_child(Some(&paper));
        paper_place.set_vexpand(true);
        paper_place.set_visible(false);
        let paper_ruler = ruler();
        paper_place.add_overlay(&paper_ruler);
        let middle = gtk::Box::new(gtk::Orientation::Vertical, 0);
        middle.set_hexpand(true);
        let strip = words("", "abel-strip");
        strip.set_wrap(true);
        strip.set_ellipsize(gtk::pango::EllipsizeMode::None);
        strip.set_visible(false);
        middle.append(&bar);
        middle.append(&strip);
        middle.append(&desk_place);
        middle.append(&paper_place);

        let elsewhere = gtk::Box::new(gtk::Orientation::Vertical, 10);
        elsewhere.set_vexpand(true);
        elsewhere.set_valign(gtk::Align::Center);
        let away_words = words("The conversation is in the small box", "abel-empty-text");
        away_words.set_ellipsize(gtk::pango::EllipsizeMode::None);
        away_words.set_wrap(true);
        away_words.set_justify(gtk::Justification::Center);
        away_words.set_xalign(0.5);
        let bring = flat("Bring it here", "");
        bring.set_halign(gtk::Align::Center);
        elsewhere.append(&away_words);
        elsewhere.append(&bring);
        let talk = gtk::Box::new(gtk::Orientation::Vertical, 0);
        talk.add_css_class("abel-talk-side");
        let talk_head = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        talk_head.add_css_class("abel-bar");
        let talk_title = words("Chat", "abel-bar-title");
        talk_title.set_hexpand(true);
        let fresh = picture("plus", "A new conversation: this one is forgotten unless it is saved");
        let fold = picture("right", "Fold the conversation away (Ctrl+Shift+B)");
        talk_head.append(&talk_title);
        talk_head.append(&fresh);
        talk_head.append(&fold);
        talk.append(&talk_head);
        talk.append(&elsewhere);
        talk.append(chat.window_seat());

        Rc::new_cyclic(|me: &Weak<AppWindow>| {
            let weak = me.clone();
            let list = DeskList::new(chat.crown(), move |act| {
                if let Some(app) = weak.upgrade() {
                    app.act(act);
                }
            });
            let weak = me.clone();
            let composer = Composer::new(move |act| {
                if let Some(app) = weak.upgrade() {
                    app.composed(act);
                }
            });
            desk_place.add_overlay(&composer.root);
            let weak = me.clone();
            let files = Files::new(move |act| {
                if let Some(app) = weak.upgrade() {
                    match act {
                        files::Act::Look(id) => app.link.ask(&Ask::Files(id)),
                        files::Act::Folder(id) => app.ask(&Ask::Folder(id)),
                        files::Act::Diff(id, path, commit) => app.link.ask(&Ask::Diff(id, path, commit)),
                    }
                }
            });
            middle.append(&files.root);
            let weak = me.clone();
            let workspace = WorkspaceView::new(move |act| {
                if let Some(app) = weak.upgrade() {
                    match act {
                        workspace_view::Act::Focus(window, capture) => app.link.ask(&Ask::WorkspaceFocus(window, capture)),
                        workspace_view::Act::Close(window, capture) => app.link.ask(&Ask::WorkspaceClose(window, capture)),
                        workspace_view::Act::Terminal(id) => app.act(desk_list::Act::Terminal(id)),
                    }
                }
            });
            middle.append(&workspace.root);
            let weak = me.clone();
            let plan_view = PlanView::new(move |act| {
                if let Some(app) = weak.upgrade() {
                    app.planned(act);
                }
            });
            plan_view.set_lines_on(kept.plan_lines);
            middle.append(&plan_view.root);
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 0);
            row.append(&list.root);
            row.append(&middle);
            row.append(&talk);
            let sheet = Sheet::new(&row);
            // A window cannot be made narrower than what it shows needs, and what it shows follows its width:
            // in here the row asks for little, so the window can be pulled to any width. It never scrolls.
            let frame = gtk::ScrolledWindow::new();
            frame.set_policy(gtk::PolicyType::External, gtk::PolicyType::External);
            frame.set_focusable(false); // GTK gives it the focus when what had it is hidden
            frame.set_child(Some(&row));
            if let Some(view) = frame.child().and_downcast::<gtk::Viewport>() {
                view.set_scroll_to_focus(false);
            }
            frame.set_size_request(APP_LEAST.0, APP_LEAST.1);
            let layers = gtk::Overlay::new();
            layers.add_css_class("abel-outer");
            layers.add_css_class("abel-app");
            layers.set_child(Some(&frame));
            let whole = ruler();
            layers.add_overlay(&whole);
            let grip = grip(me);
            layers.add_overlay(&grip);
            layers.add_overlay(chat.scrim());
            layers.add_overlay(&sheet.root);
            window.set_child(Some(&layers));

            let press = |button: &gtk::Button, act: fn(&AppWindow)| {
                let weak = me.clone();
                button.connect_clicked(move |_| {
                    if let Some(app) = weak.upgrade() {
                        act(&app);
                    }
                });
            };
            press(&chooser, |app| {
                let asks = app.chat.asking() && app.chat.home() == Home::Window;
                app.wish(|wish| (wish.list, wish.chat) = if asks { (false, Some(true)) } else { (!wish.list, None) });
            });
            press(&split, AppWindow::toggle_split);
            press(&talk_button, AppWindow::toggle_talk);
            press(&fold, AppWindow::toggle_talk);
            press(&bring, |app| app.chat.bring_here());
            press(&fresh, AppWindow::start_anew);
            press(&back, |app| app.chat.show_tab(Tab::Chat));
            press(&away, |app| {
                app.leave();
                (app.told)(Told::Overlay);
            });
            let weak = me.clone();
            whole.connect_resize(move |_, width, height| {
                let weak = weak.clone();
                // After this pass: what is shown may not change in the middle of placing it.
                glib::idle_add_local_once(move || {
                    if let Some(app) = weak.upgrade() {
                        // In a low window she leaves the room to the projects.
                        let side = if height < LOW { panel::LIST_ORB / 2 } else { panel::LIST_ORB };
                        if app.stage.content_width() != side {
                            app.stage.set_content_width(side);
                            app.stage.set_content_height(side);
                        }
                        app.resized(width);
                    }
                });
            });
            let weak = me.clone();
            paper_ruler.connect_resize(move |_, width, _| {
                let weak = weak.clone();
                glib::idle_add_local_once(move || {
                    if let Some(app) = weak.upgrade() {
                        app.chat.set_paper_width(width);
                    }
                });
            });
            let weak = me.clone();
            window.connect_is_active_notify(move |_| {
                if let Some(app) = weak.upgrade() {
                    app.changed();
                }
            });
            let weak = me.clone();
            window.connect_close_request(move |_| {
                if let Some(app) = weak.upgrade() {
                    app.leave();
                }
                glib::Propagation::Stop // hidden, not destroyed
            });
            let keys = gtk::EventControllerKey::new();
            keys.set_propagation_phase(gtk::PropagationPhase::Capture);
            let weak = me.clone();
            keys.connect_key_pressed(move |_, key, _, modifiers| weak.upgrade().map_or(glib::Propagation::Proceed, |app| app.pressed(key, modifiers)));
            window.add_controller(keys);
            for (at, pane) in panes.iter().enumerate() {
                let weak = me.clone();
                let focus = gtk::EventControllerFocus::new();
                focus.connect_enter(move |_| {
                    if let Some(app) = weak.upgrade() {
                        app.active.set(at);
                    }
                });
                pane.root.add_controller(focus);
            }
            let link = DeskLink::new();
            let weak = me.clone();
            link.on_told(move |told| {
                if let Some(app) = weak.upgrade() {
                    app.heard(told);
                }
            });
            panes[0].shown.replace(kept.terminal.clone());
            AppWindow {
                window, chat, link, list, sheet, starts: RefCell::default(), handing: RefCell::default(), composer, files, workspace, plan_view, middle, chooser, title, bar, split, back, away_button: away, stage: stage.clone(), talk_button, desk_place, paper_place, pair, panes,
                active: Cell::new(0), empty, empty_words, talk, elsewhere, desk: RefCell::default(), known: Cell::new(false), away: Cell::new(false), others: RefCell::default(),
                look: RefCell::new(Look { grouping: Grouping::of(&kept.grouping), hide_ended: kept.hide_ended, turned: kept.folded.iter().cloned().collect(), search: String::new() }), revealed: RefCell::default(),
                list_wanted: Cell::new(kept.list_width), grip, changed: RefCell::default(), news: RefCell::default(), expects: RefCell::default(), app: Cell::new(App::default()), open: Cell::new(false),
                width: Cell::new(kept.app_width), pane_width: Cell::new(terminal_view::width_of(80)), split_now: Cell::new(false), tab: Cell::new(Tab::Chat), online: Cell::new(false), strip, wish: Cell::new(Wish { chat: kept.chat_folded.then_some(false), ..Wish::default() }),
                told: Box::new(told), me: me.clone(),
            }
        })
    }

    // --- opened, closed, looked at -------------------------------------------------------------

    pub fn app(&self) -> App {
        self.app.get()
    }

    /// The window's key, or somebody who wants it open (or closed).
    pub fn key(&self, key: Option<Key>) {
        match key.unwrap_or_else(|| rules::key(self.app.get())) {
            Key::Open => {
                self.open.set(true);
                self.window.present();
                self.changed();
                self.focus_terminal();
            }
            // Hyprland gives no window the focus because it asks for it: the core asks for us.
            Key::Focus => {
                self.window.present();
                self.link.ask(&Ask::WindowGo("app".to_string()));
            }
            Key::Leave => self.leave(),
        }
    }

    fn leave(&self) {
        if self.open.replace(false) {
            (self.told)(Told::Keep);
            self.sheet.close();
            self.window.set_visible(false);
            self.changed();
        }
    }

    /// What the window is may be another: opened, closed, the focus gained or lost.
    fn changed(&self) {
        let open = self.open.get();
        let now = App { open, focused: open && self.window.is_active() };
        let was = self.app.replace(now);
        if now == was {
            return;
        }
        (self.told)(Told::App(now)); // the conversation is moved by this
        if now.open != was.open {
            self.link.watch(now.open);
            if !now.open {
                self.composer.away(); // with the line goes every answer that was still to come
            }
        }
        if now.focused && !was.focused {
            self.link.ask(&Ask::WindowsGet);
        }
        self.lay_out();
    }

    /// What is remembered of it.
    pub fn remember(&self, kept: &mut Remembered) {
        let (width, height) = self.window.default_size();
        if width > 0 && height > 0 {
            (kept.app_width, kept.app_height) = (width, height);
        }
        let look = self.look.borrow();
        kept.folded = look.turned.iter().take(navigator::MOST_FOLDED).cloned().collect();
        (kept.grouping, kept.hide_ended, kept.list_width) = (look.grouping.key().to_string(), look.hide_ended, self.list_wanted.get());
        kept.plan_lines = self.plan_view.lines_on();
        kept.terminal = self.panes[0].shows();
        if self.width.get() >= rules::ROOMY {
            kept.chat_folded = self.wish.get().chat == Some(false);
        }
    }

    /// The core is there, or has gone.
    pub fn online(&self, on: bool) {
        self.online.set(on);
        self.link.online(on);
        self.panes.iter().filter_map(Pane::view).for_each(|view| view.online(on));
    }

    /// Said in the list until the next click; where the list is not shown, under the bar.
    fn note(&self, text: &str, error: bool) {
        self.list.note(text, error);
        desk_list::retext(&self.strip, text);
        if error { self.strip.add_css_class("error") } else { self.strip.remove_css_class("error") }
        self.strip.set_visible(!text.is_empty() && !self.list.root.is_visible());
    }

    /// Ask the core for something the owner clicked: what was said about the last thing goes.
    fn ask(&self, ask: &Ask) {
        self.note(if self.away.get() { AWAY } else { "" }, false);
        self.link.ask(ask);
    }

    // --- what is shown -------------------------------------------------------------------------

    fn wish(&self, change: impl FnOnce(&mut Wish)) {
        let mut wish = self.wish.get();
        change(&mut wish);
        self.wish.set(wish);
        self.lay_out();
    }

    fn resized(&self, width: i32) {
        let class = |width: i32| (width >= rules::NARROW) as u8 + (width >= rules::ROOMY) as u8;
        let was = self.width.replace(width);
        if was == width {
            return;
        }
        if class(was) != class(width) {
            // What was asked for at one width is not what was asked for at another; folded by hand stays folded.
            let mut wish = self.wish.get();
            (wish.list, wish.chat) = (false, wish.chat.filter(|shown| !shown));
            self.wish.set(wish);
        }
        self.lay_out();
    }

    /// Put everything where it belongs: after a change of the width, the page, the terminals or a wish.
    pub fn lay_out(&self) {
        let tab = self.chat.tab();
        let asking = self.chat.asking() && self.chat.home() == Home::Window;
        let wish = Wish { teach: tab == Tab::Courses, asking, ..self.wish.get() };
        let list = self.list_room();
        let shape = rules::layout(self.width.get(), self.pane_width.get(), list, wish);
        let here = self.chat.home() == Home::Window;
        self.split_now.set(shape.split);
        if !shape.split && tab == Tab::Chat && self.active.get() == 1 {
            self.one_of_two(); // no room for both any more
            self.settle_typing();
        }
        if self.tab.replace(tab) != tab && tab == Tab::Chat {
            self.settle_typing(); // back from a page
        }
        // Shown before anything is hidden, so that the focus has somewhere to stay.
        self.list.root.set_visible(shape.list);
        self.list.root.set_hexpand(shape.chooser);
        self.list.root.set_size_request(if shape.chooser { -1 } else { list }, -1);
        self.grip.set_visible(shape.list && !shape.chooser);
        self.grip.set_margin_start(list - 3);
        self.list.set_still(self.chat.less_motion());
        self.chooser.set_visible(shape.chooser);
        self.strip.set_visible(!shape.list && !self.strip.text().is_empty());
        let says = if asking { "She asks you something" } else if self.list.says() { "Projects · 1 new" } else { "Projects" };
        self.chooser.set_label(says);
        if asking { self.chooser.add_css_class("needs") } else { self.chooser.remove_css_class("needs") }
        self.talk.set_visible(shape.chat);
        self.talk.set_hexpand(shape.chooser);
        self.talk.set_size_request(if shape.chooser { -1 } else { rules::CHAT }, -1);
        self.chat.window_seat().set_visible(here);
        self.elsewhere.set_visible(!here);
        self.middle.set_visible(shape.middle);
        self.talk_button.set_visible(!shape.chat);
        self.chat.set_talk(shape.chat && here, if shape.chooser { self.width.get() } else { rules::CHAT });

        let on_page = tab != Tab::Chat;
        let on_files = tab == Tab::Files;
        let on_plan = tab == Tab::Plan;
        let on_workspace = tab == Tab::Workspace;
        self.paper_place.set_visible(on_page && !on_files && !on_plan && !on_workspace);
        let first = self.panes[self.active.get()].shows().or_else(|| self.panes[0].shows());
        if on_files {
            let desk = self.desk.borrow().clone();
            let came = !self.files.root.is_visible();
            self.files.root.set_visible(true);
            self.files.show(&desk, first.as_deref());
            if came {
                self.files.opened(first.clone());
            }
        } else {
            self.files.root.set_visible(false);
            self.files.unpin();
        }
        if on_workspace {
            let came = !self.workspace.root.is_visible();
            self.workspace.root.set_visible(true);
            if came && self.chat.less_motion() { self.workspace.reduced_motion(); }
            self.workspace.show(&self.desk.borrow().clone());
            self.workspace.set_live(self.open.get() && self.window.is_active() && shape.middle);
        } else {
            self.workspace.root.set_visible(false);
            self.workspace.set_live(false);
        }
        if on_plan {
            let desk = self.desk.borrow().clone();
            let came = !self.plan_view.root.is_visible();
            self.plan_view.fit(self.width.get() - if shape.list { list } else { 0 } - if shape.chat { rules::CHAT } else { 0 });
            self.plan_view.root.set_visible(true);
            self.plan_view.show(&desk, first.as_deref());
            if came {
                self.plan_view.opened();
            }
        } else {
            self.plan_view.root.set_visible(false);
        }
        self.desk_place.set_visible(!on_page);
        self.split.set_visible(tab == Tab::Chat && !shape.chooser);
        self.back.set_visible(Section::of(tab) != Section::Chat);
        if wish.split { self.split.add_css_class("on") } else { self.split.remove_css_class("on") }
        self.list.show_page(Section::of(tab));
        let section = Section::of(tab);
        self.title.set_visible(section != Section::Chat);
        desk_list::retext(&self.title, section.label());

        self.fit_bar(tab, self.width.get() - if shape.list { list } else { 0 } - if shape.chat { rules::CHAT } else { 0 });

        let nothing = self.panes[0].shown.borrow().is_none();
        self.empty.set_visible(nothing);
        self.pair.set_visible(!nothing);
        self.panes[1].root.set_visible(shape.split);
        for (at, pane) in self.panes.iter().enumerate() {
            let seen = self.open.get() && shape.middle && !on_page && (at == 0 || shape.split);
            self.fill(at, pane, seen);
        }
        if nothing {
            self.draw_empty();
        }
        if let Some(id) = self.composer.terminal() {
            let seen = self.panes.iter().take(if shape.split { 2 } else { 1 }).any(|pane| pane.shows().as_ref() == Some(&id));
            let one = self.desk.borrow().terminal(&id).cloned().filter(|_| seen);
            self.composer.follow(one.as_ref());
        }
        self.draw_list();
    }

    /// Where the bar has no room for all its words, some are only pictures: first those at the right, then the pages' own.
    fn fit_bar(&self, tab: Tab, room: i32) {
        let words = |button: &gtk::Widget, shown: bool| {
            if let Some(label) = button.first_child().and_then(|face| face.last_child()).filter(|label| label.is::<gtk::Label>()) {
                label.set_visible(shown);
            }
        };
        let right = [&self.split, &self.back, &self.away_button, &self.talk_button];
        let tabs: Vec<gtk::Widget> = std::iter::successors(self.chat.tabs().first_child(), |one| one.next_sibling()).collect();
        right.iter().for_each(|button| words(button.upcast_ref(), true));
        tabs.iter().for_each(|button| words(button, true));
        let fits = || self.bar.measure(gtk::Orientation::Horizontal, -1).1 <= room;
        if fits() {
            return;
        }
        right.iter().for_each(|button| words(button.upcast_ref(), false));
        if !fits() {
            let up = Tab::ALL.iter().position(|one| *one == tab);
            tabs.iter().enumerate().for_each(|(at, button)| words(button, Some(at) == up));
        }
        if !fits() {
            self.title.set_visible(false);
        }
    }

    fn draw_list(&self) {
        self.reveal();
        let (rows, grouping, needs) = (self.scene(navigator::rows), self.look.borrow().grouping, self.desk.borrow().needs().len());
        self.list.draw(rows, grouping, needs);
        self.list.set_away(self.away.get());
    }

    /// All that the list's rows are made of, as it is now.
    fn scene<T>(&self, work: impl Fn(&Scene) -> T) -> T {
        let (desk, others, look) = (self.desk.borrow(), self.others.borrow(), self.look.borrow());
        let chosen: Vec<String> = self.panes.iter().take(if self.wish.get().split { 2 } else { 1 }).filter_map(Pane::shows).collect();
        let changed = self.changed.borrow().iter().filter(|(tree, (_, then))| doing(&desk, tree) == *then).map(|(tree, (many, _))| (tree.clone(), *many)).collect();
        work(&Scene { desk: &desk, others: &others, look: &look, chosen: &chosen, lit: self.chat.tab() == Tab::Chat, changed: &changed, home: &glib::home_dir().to_string_lossy() })
    }

    /// The groups over the terminal that is shown open when another is shown, or when it comes to stand in another group.
    /// What the owner folds over it stays folded, and so does what was folded when the window was opened.
    fn reveal(&self) {
        let Some(id) = self.panes[self.active.get()].shows().or_else(|| self.panes[0].shows()) else { return };
        let way = self.scene(|scene| navigator::way_to(scene, &id));
        if way.is_empty() {
            return; // the core has not told of it yet
        }
        let was = self.revealed.replace(Some((id.clone(), way.clone())));
        let new: Vec<&String> = match &was {
            None => Vec::new(),
            Some((before, over)) => way.iter().filter(|key| *before != id || !over.contains(key)).collect(),
        };
        if was.is_none() || !new.is_empty() {
            new.iter().for_each(|key| self.look.borrow_mut().fold(key, false));
            self.list.bring_in(&id);
        }
    }

    fn list_room(&self) -> i32 {
        rules::list_width(self.list_wanted.get(), self.width.get())
    }

    /// The strip at the list's edge was pulled to here. `done`: let go.
    fn pulled(&self, to: Option<f64>, done: bool) {
        if let Some(to) = to {
            self.list_wanted.set((to.round() as i32).clamp(rules::LIST_LEAST, rules::LIST_MOST));
        }
        let list = self.list_room();
        self.list.root.set_size_request(list, -1);
        self.grip.set_margin_start(list - 3);
        if done {
            self.list_wanted.set(list);
            self.lay_out();
            (self.told)(Told::Keep);
        }
    }

    /// One pane as it should be: a terminal that is seen has a stream, one that is not has none.
    fn fill(&self, at: usize, pane: &Pane, seen: bool) {
        let id = pane.shows();
        let found = id.as_ref().and_then(|id| self.desk.borrow().terminal(id).cloned());
        let wanted = id.clone().filter(|_| seen && found.is_some() && pane.refused.borrow().is_none());
        let has = pane.view().map(|view| view.name().to_string());
        if has != wanted {
            if let Some(old) = pane.view.take() {
                old.close();
            }
            empty_out(&pane.body);
            if let Some(id) = &wanted {
                let (weak, of) = (self.me.clone(), id.clone());
                let view = TerminalView::new(id, self.is_agent(id), move |told| {
                    if let Some(app) = weak.upgrade() {
                        app.screen(at, &of, told);
                    }
                });
                view.online(self.online.get());
                let (weak, of) = (self.me.clone(), id.clone());
                view.on_menu(move |over, place| {
                    if let Some(app) = weak.upgrade() {
                        menu::show(over, Some(place), app.screen_items(at, &of), app.settles());
                    }
                });
                pane.body.append(view.widget());
                pane.view.replace(Some(view));
                self.news.borrow_mut().remove(id);
            }
        }
        if !seen {
            return;
        }
        pane.head.set_visible(found.is_some());
        let Some(one) = found else {
            pane.foot.set_visible(false);
            return if at == 1 { self.draw_choice(pane) } else { empty_out(&pane.body) };
        };
        pane.head.set_tooltip_text(Some(&one.folder));
        let runs = if one.command.trim().is_empty() { one.program.trim() } else { one.command.trim() };
        let folder = desk::short(&one.folder, &glib::home_dir().to_string_lossy());
        desk_list::retext(&pane.says, &match (runs.is_empty(), one.branch.is_empty()) {
            (true, false) => format!("on {}", branch_now(&one)),
            (_, false) => format!("{runs}, on {}", branch_now(&one)),
            (true, _) => folder,
            _ => format!("{runs}, in {folder}"),
        });
        let doing = match one.state { State::Running => "running".to_string(), _ => one.says() };
        let was = pane.state.last_child().and_downcast::<gtk::Label>().map(|label| label.text().to_string());
        if was.as_deref() != Some(&doing) {
            empty_out(&pane.state);
            let label = words(&doing, "abel-pane-state");
            label.add_css_class(one.state.mark());
            pane.state.append(&desk_list::mark(one.state));
            pane.state.append(&label);
        }
        desk_list::retext(&pane.name, &one.title);
        let whose = format!("{} {}", one.id, one.objective);
        if pane.more.first_child().is_none() || pane.more.widget_name() != whose {
            pane.more.set_widget_name(&whose); // whose buttons these are
            empty_out(&pane.more);

            let outside = picture("out", "Open in my own terminal");
            let (weak, id) = (self.me.clone(), one.id.clone());
            outside.connect_clicked(move |_| {
                if let Some(app) = weak.upgrade() {
                    app.ask(&Ask::Outside(id.clone()));
                }
            });
            let more = picture("dots", "More");
            let (weak, id) = (self.me.clone(), one.id.clone());
            more.connect_clicked(move |more| {
                if let Some(app) = weak.upgrade() {
                    menu::show(more, None, app.terminal_items(&id, false), app.settles());
                }
            });
            pane.more.append(&outside);
            pane.more.append(&more);
            let project = self.desk.borrow().project_of(&one.id).map(|project| project.id);
            if let (false, Some(project)) = (one.objective.is_empty(), project) {
                let on = flat(&one.objective, "Its objective, in the plan");
                let (weak, key, plan_id) = (self.me.clone(), one.objective.clone(), one.plan_id);
                on.connect_clicked(move |_| {
                    if let Some(app) = weak.upgrade() {
                        app.open_objective(project, plan_id, &key);
                    }
                });
                pane.more.append(&on); // after the others: the first is the one hidden where it is tight
            }
        }
        // Where it is tight the name comes first; the menu has the same.
        let room = self.width.get() - if self.talk.is_visible() { rules::CHAT } else { 0 } - if self.list.root.is_visible() { self.list_room() } else { 0 };
        if let Some(outside) = pane.more.first_child() {
            outside.set_visible(room / if self.panes[1].root.is_visible() { 2 } else { 1 } >= 480);
            pane.says.set_visible(room / if self.panes[1].root.is_visible() { 2 } else { 1 } >= 400);
        }
        // Under it: what has become of it, and what can be done about that.
        let refused = pane.refused.borrow().clone();
        empty_out(&pane.foot);
        let agent = !one.agent.is_empty();
        pane.foot.set_visible(one.state == State::Ended || refused.is_some() || agent);
        if agent && one.state != State::Ended && refused.is_none() {
            // One row that is always there: the terminal over it never changes its size with the agent's state.
            let says = words(why_send_is_off(&one).unwrap_or("It waits for your next prompt."), "abel-pane-says");
            says.set_hexpand(true);
            let write = dressed("pen", "Write a prompt with ABEL", "");
            write.set_visible(one.reports);
            let (weak, id) = (self.me.clone(), one.id.clone());
            write.connect_clicked(move |_| {
                let Some(app) = weak.upgrade() else { return };
                let Some(one) = app.desk.borrow().terminal(&id).cloned() else { return };
                app.composer.open(&one);
            });
            pane.foot.append(&says);
            pane.foot.append(&write);
        }
        if one.state == State::Ended || refused.is_some() {
            let runs = match one.command.trim() {
                _ if agent => "it goes on with its last conversation if it can".to_string(),
                "" => format!("a shell in {}", one.folder),
                command => command.to_string(),
            };
            let again = if agent { format!("Opened again, {runs}.") } else { format!("Opening it again runs {runs}.") };
            let says = words(&refused.clone().unwrap_or_else(|| format!("It has {}. {again}", one.says())), "abel-pane-says");
            says.set_hexpand(true);
            says.set_tooltip_text(Some(&runs));
            pane.foot.append(&says);
            let (again, close) = (flat("Open again", ""), flat("Close", "Take it off the list"));
            let (weak, id, ended) = (self.me.clone(), one.id.clone(), one.state == State::Ended);
            again.connect_clicked(move |_| {
                let Some(app) = weak.upgrade() else { return };
                app.panes[at].refused.take();
                if ended { app.ask(&Ask::Again(id.clone())) } else { app.lay_out() }
            });
            let (weak, id) = (self.me.clone(), one.id.clone());
            close.connect_clicked(move |_| {
                if let Some(app) = weak.upgrade() {
                    app.close(&id, false);
                }
            });
            pane.foot.append(&again);
            pane.foot.append(&close);
        }
    }

    /// The second place without a terminal: which one?
    fn draw_choice(&self, pane: &Pane) {
        empty_out(&pane.body);
        let place = gtk::Box::new(gtk::Orientation::Vertical, 4);
        place.set_valign(gtk::Align::Center);
        place.set_halign(gtk::Align::Center);
        place.set_vexpand(true);
        place.set_margin_start(16);
        place.set_margin_end(16);
        place.append(&words("Which one beside it?", "abel-empty-title"));
        let choice = |text: &str, tip: &str| {
            let button = flat(text, tip);
            if let Some(label) = button.child().and_downcast::<gtk::Label>() {
                label.set_ellipsize(gtk::pango::EllipsizeMode::End);
            }
            button
        };
        let first = self.panes[0].shows();
        let desk = self.desk.borrow().clone();
        for project in &desk.projects {
            for one in project.terminals.iter().filter(|one| Some(&one.id) != first.as_ref()).take(12) {
                let button = choice(&format!("{} · {}", one.title, project.name), &one.folder);
                let (weak, id) = (self.me.clone(), one.id.clone());
                button.connect_clicked(move |_| {
                    if let Some(app) = weak.upgrade() {
                        app.active.set(1);
                        app.show_terminal(&id);
                    }
                });
                place.append(&button);
            }
        }
        if let Some(project) = first.and_then(|id| desk.project_of(&id).cloned()).filter(|project| project.there) {
            let button = choice(&format!("New shell in {}", project.name), "");
            let weak = self.me.clone();
            button.connect_clicked(move |_| {
                if let Some(app) = weak.upgrade() {
                    app.active.set(1);
                    app.ask(&Ask::New { project: project.id, title: String::new(), command: String::new(), beside: String::new() });
                }
            });
            place.append(&button);
        }
        let scroller = gtk::ScrolledWindow::new(); // thirty projects are more than a window is high
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_vexpand(true);
        scroller.set_child(Some(&place));
        pane.body.append(&scroller);
    }

    /// Nothing to show: she herself, large, and the one thing that can be done.
    fn draw_empty(&self) {
        empty_out(&self.empty_words);
        let projects = self.desk.borrow().projects.clone();
        let (title, says, button) = if !self.known.get() {
            (if self.away.get() { "ABEL's core is away" } else { "One moment" }, if self.away.get() { "Your terminals go on. They are here again when she is." } else { "" }, None)
        } else if projects.is_empty() {
            ("Where are you working?", "A project is a folder. Its terminals stay open when this window is closed.", Some(("Choose a folder".to_string(), Act::ProjectNew)))
        } else {
            let first = projects.iter().find(|project| project.there).map(|project| (format!("New shell in {}", project.name), Act::New(project.id)));
            ("No terminal is open", "Choose a project at the left and press its plus, or start here.", first)
        };
        for (text, class) in [(title, "abel-empty-title"), (says, "abel-empty-text")] {
            let label = words(text, class);
            label.set_xalign(0.5);
            label.set_ellipsize(gtk::pango::EllipsizeMode::None);
            label.set_wrap(true);
            label.set_justify(gtk::Justification::Center);
            label.set_max_width_chars(44);
            label.set_visible(!text.is_empty());
            self.empty_words.append(&label);
        }
        if let Some((label, act)) = button {
            let button = flat(&label, "");
            button.add_css_class("yes");
            button.set_halign(gtk::Align::Center);
            let weak = self.me.clone();
            button.connect_clicked(move |_| {
                if let Some(app) = weak.upgrade() {
                    app.act(act.clone());
                }
            });
            self.empty_words.append(&button);
        }
    }

    // --- what is done --------------------------------------------------------------------------

    fn act(&self, act: Act) {
        self.note(if self.away.get() { AWAY } else { "" }, false); // an error stands until the next click
        match act {
            Act::Terminal(id) => self.show_terminal(&id),
            Act::Fold(group, folded) => self.look_again(|look| look.fold(&group, folded)),
            Act::Search(words) => {
                self.look.borrow_mut().search = words;
                self.draw_list();
            }
            Act::Next => self.next(),
            Act::Plan(project, plan) => self.open_objective(project, plan, ""),
            Act::LookMenu(x, y) => menu::show(&self.list.root, Some((x, y)), self.look_items(), self.settles()),
            Act::PlanMenu(project, plan, x, y) => {
                let items = vec![one_of("plan", "Open in the Plan tab", self.later(move |app| app.open_objective(project, plan, ""))).into()];
                menu::show(&self.list.root, Some((x, y)), items, self.settles());
            }
            Act::TreeMenu(project, tree, x, y) => menu::show(&self.list.root, Some((x, y)), self.tree_items(project, &tree, true), self.settles()),
            Act::TreeAdd(project, tree, x, y) => menu::show(&self.list.root, Some((x, y)), self.tree_items(project, &tree, false), self.settles()),
            Act::New(project) => self.link.ask(&Ask::New { project, title: String::new(), command: String::new(), beside: String::new() }),
            Act::Show(id) => {
                self.list.hush();
                self.show_terminal(&id);
            }
            Act::Add(project, x, y) => {
                let items = vec![
                    one_of("terminal-new", "New shell", self.later(move |app| app.act(Act::New(project)))).into(),
                    one_of("brain", "Start an agent", self.later(move |app| app.agent_asked(project, ""))).into(),
                ];
                menu::show(&self.list.root, Some((x, y)), items, self.settles());
            }
            Act::TerminalMenu(id, x, y) => menu::show(&self.list.root, Some((x, y)), self.terminal_items(&id, true), self.settles()),
            Act::ProjectMenu(id, x, y) => menu::show(&self.list.root, Some((x, y)), self.project_items(id), self.settles()),
            Act::ProjectNew => self.pick_project(None),
            Act::Other(window) => self.link.ask(&Ask::WindowGo(window)),
            Act::OtherHere(window) => self.link.ask(&Ask::WindowHere(window)),
            Act::OtherMenu { id, here, x, y } => {
                let (there, of) = (Ask::WindowGo(id.clone()), Ask::WindowHere(id));
                let words = if here { "Open a terminal here, in its folder" } else { "Open here (its folder is not known)" };
                let items = vec![
                    one_of("out", "Go to that window", self.later(move |app| app.ask(&there))).into(),
                    one_of("terminal-new", words, self.later(move |app| app.ask(&of))).able(here).into(),
                ];
                menu::show(&self.list.root, Some((x, y)), items, self.settles());
            }
            Act::Page(section) => {
                let tab = section.tabs()[0];
                let up = Section::of(self.chat.tab()) == section;
                self.wish_quietly(|wish| (wish.list, wish.chat) = (false, wish.chat.filter(|_| self.width.get() >= rules::NARROW)));
                self.chat.show_tab(if up { Tab::Chat } else { tab }); // pressed again: back to the terminals
                self.lay_out();
            }
        }
    }

    fn new_asked(&self, project: i64) {
        let link = self.link.clone();
        let ask = sheet::Ask {
            title: "A new shell".into(), yes: "Open".into(), no: "Cancel".into(),
            fields: vec![("Name".into(), String::new(), "shell".into()), ("Command to start with (may stay empty)".into(), String::new(), "ssh pve".into())],
            ..Default::default()
        };
        self.sheet.ask(ask, move |typed| {
            let [title, command] = typed.try_into().unwrap_or_default();
            link.ask(&Ask::New { project, title, command, beside: String::new() });
        });
    }

    /// The card for a new agent: the core looks first which there are, and what the folder is. `beside`: a terminal in the
    /// worktree it is to go on in.
    fn agent_asked(&self, project: i64, beside: &str) {
        self.ask(&Ask::AgentCard(project, beside.to_string()));
        if !self.away.get() {
            self.note("Looking at what can be started there…", false);
        }
    }

    fn show_agent_card(&self, card: desk::Card) {
        self.note("", false);
        let project = card.project;
        let kept = self.starting().filter(|old| old.of() == (project, card.beside.as_str())).map(|old| old.kept());
        let Some(name) = self.desk.borrow().projects.iter().find(|one| one.id == project).map(|one| one.name.clone()) else { return };
        let link = self.link.clone();
        let shown = AgentCard::show(&self.sheet, &name, card, kept, move |ask| link.ask(ask));
        self.starts.replace(Some(shown));
        self.handing.take();
    }

    /// The card for handing an objective over. One for the same objective takes the place of the last, and keeps its edited brief.
    fn show_handoff(&self, card: crate::plan::Handoff) {
        let old = self.handing().filter(|old| old.of() == (card.project, card.plan_id, card.key.as_str()));
        let (kept, stale) = (old.as_ref().and_then(|old| old.edited()), old.is_some_and(|old| old.brief() != card.brief));
        let scope = crate::plan::Scope { project: card.project, plan_id: card.plan_id, revision: card.revision, stamp: card.stamp };
        let (key, seen) = (card.key.clone(), card.seen.clone());
        let (link, again) = (self.link.clone(), self.link.clone());
        let asked = key.clone();
        let send = move |chosen: handoff_card::Chosen| {
            link.ask(&Ask::HandoffStart { scope, key: key.clone(), text: chosen.text, agent: chosen.agent, own_branch: chosen.own_branch, start: chosen.start,
                                          terminal: chosen.terminal, sure: chosen.sure, seen: seen.clone() }) // fmt: skip
        };
        let weak = self.me.clone();
        let shown = HandoffCard::show(&self.sheet, card, kept, stale, send, move || {
            let current = weak.upgrade().and_then(|app| app.plan_view.scope())
                .filter(|s| s.project == scope.project && s.plan_id == scope.plan_id).unwrap_or(scope);
            again.ask(&Ask::HandoffCard { scope: current, key: asked.clone() });
        });
        self.handing.replace(Some(shown));
        self.starts.take();
    }

    fn handing(&self) -> Option<Rc<HandoffCard>> {
        self.handing.borrow().clone().filter(|_| self.sheet.is_open())
    }

    /// Handed over: the desk that follows names its terminal as new, and shows it. A text that did not go in is said.
    fn handed(&self, sent: bool, why: &str) {
        if self.handing.take().is_some_and(|card| card.waits()) {
            self.sheet.close();
        }
        if !sent {
            self.note(why, true);
        }
    }

    /// The card for a new agent, if Start was pressed on it and it is still open.
    fn starting(&self) -> Option<Rc<AgentCard>> {
        self.starts.borrow().clone().filter(|card| card.waits() && self.sheet.is_open())
    }

    /// What was pressed in the composer.
    fn composed(&self, act: composer::Act) {
        match act {
            composer::Act::Improve { terminal, number, text } => self.link.ask(&Ask::Improve { terminal, number, text }),
            composer::Act::Stop => self.link.ask(&Ask::ImproveStop),
            composer::Act::Send { terminal, text, helped } => self.link.ask(&Ask::Send { terminal, text, sure: false, helped }),
            composer::Act::Closed => self.settle_typing(),
        }
    }

    /// Something may be half typed in its line: the owner says whether the text goes there all the same.
    fn send_anyway(&self, id: String, says: String) {
        self.composer.failed(&id, "");
        let (link, composer) = (self.link.clone(), self.composer.clone());
        let ask = sheet::Ask { title: "There may be something half typed in its line. Send anyway?".into(), says, yes: "Send anyway".into(), no: "Not yet".into(), careful: true, ..Default::default() };
        self.sheet.ask(ask, move |_| {
            if let Some(draft) = composer.again(&id) {
                link.ask(&Ask::Send { terminal: id, text: draft.text, sure: true, helped: draft.helped });
            }
        });
    }

    /// A text went to an agent. If it does not begin, the owner is told: nothing else would say so.
    fn sent(&self, id: String) {
        self.composer.sent(&id);
        let began = self.desk.borrow().terminal(&id).map(|one| one.since);
        let weak = self.me.clone();
        glib::timeout_add_local_once(BEGINS_WITHIN, move || {
            let Some(app) = weak.upgrade() else { return };
            let stands = app.desk.borrow().terminal(&id).filter(|one| one.state == State::Done && Some(one.since) == began).map(|one| one.title.clone());
            if let Some(title) = stands {
                app.note(&format!("{title} has not begun with your text. Look at its line."), true);
            }
        });
    }

    /// The core has looked: `says` is what stays and what goes.
    fn remove_asked(&self, id: String, says: String) {
        let Some(one) = self.desk.borrow().terminal(&id).cloned() else { return };
        let link = self.link.clone();
        let ask = sheet::Ask { title: format!("Remove the folder of {}?", one.title), says, text: one.folder, yes: "Remove it".into(), no: "Keep it".into(), careful: true, ..Default::default() };
        self.sheet.ask(ask, move |_| link.ask(&Ask::WorktreeRemove { terminal: id, sure: true }));
    }

    fn planned(&self, act: plan_view::Act) {
        match act {
            plan_view::Act::Ask(ask) => self.ask(&ask),
            plan_view::Act::ShowTerminal(id) => self.show_terminal(&id),
            plan_view::Act::HandOver { scope, key } => self.ask(&Ask::HandoffCard { scope, key }),
            plan_view::Act::TellAgent { terminal, text } => {
                self.show_terminal(&terminal);
                let one = self.desk.borrow().terminal(&terminal).cloned();
                if let Some(one) = one {
                    self.composer.open_with(&one, &text);
                }
            }
            plan_view::Act::Remember => (self.told)(Told::Keep),
            plan_view::Act::Manage { scope, action, name } => {
                let (yes, says) = match action {
                    "create" => ("Create", "Start an empty plan in this project."),
                    "rename" => ("Rename", "Change this plan’s name."),
                    "duplicate" => ("Duplicate", "Copy goals, instructions and objectives. Assignments, worktrees and progress stay with the original."),
                    "archive" => ("Archive", "This plan becomes read-only. Restore it from Archived. Agents, files, branches and worktrees stay in place."),
                    "delete" => ("Delete", "Permanently erase the plan, objectives and progress. Files, branches, worktrees and terminal records stay in place."),
                    _ => return,
                };
                let careful = matches!(action, "archive" | "delete");
                let title = if action == "create" { "New plan".into() } else { format!("{yes} “{name}”?") };
                let fields = if careful { vec![] } else {
                    vec![("Plan name".into(), if action == "rename" { name } else { String::new() }, "Up to 60 characters".into())]
                };
                let link = self.link.clone();
                let ask = sheet::Ask { title, says: says.into(), fields, yes: yes.into(), no: "Cancel".into(), careful, ..Default::default() };
                self.sheet.ask(ask, move |fields| link.ask(&Ask::PlanManage {
                    scope, action, name: fields.into_iter().next().unwrap_or_default(), target: 0, confirm: careful,
                }));
            }
            plan_view::Act::Remove { scope, key, title } => {
                let weak = self.me.clone();
                let ask = sheet::Ask {
                    title: format!("Remove {key} · {title}?"),
                    says: "This removes the objective and its links from the plan. Files and branches stay in place.".into(),
                    yes: "Remove".into(), no: "Keep it".into(), careful: true, ..Default::default()
                };
                self.sheet.ask(ask, move |_| {
                    if let Some(app) = weak.upgrade() { app.plan_view.remove(scope, key); }
                });
            }
            plan_view::Act::Clear { scope } => {
                let link = self.link.clone();
                let ask = sheet::Ask { title: "Clear this plan?".into(), says: "This clears the goal, instructions and all objectives. The name and files stay in place. Objective numbers are never reused.".into(),
                                       yes: "Clear plan".into(), no: "Keep it".into(), careful: true, ..Default::default() }; // fmt: skip
                self.sheet.ask(ask, move |_| link.ask(&Ask::PlanClear { scope }));
            }
        }
    }

    /// Open the Plan tab at this objective.
    fn open_objective(&self, project: i64, plan_id: i64, key: &str) {
        self.plan_view.show_terminal_plan(project, plan_id, key);
        self.chat.show_tab(Tab::Plan);
    }

    /// The Files page, on what changed where this terminal is.
    fn show_files(&self, id: &str) {
        self.files.pin(id);
        self.chat.show_tab(Tab::Files);
        self.lay_out();
    }

    /// How the list is looked at is another: drawn so, and remembered.
    fn look_again(&self, change: impl FnOnce(&mut Look)) {
        change(&mut self.look.borrow_mut());
        self.draw_list();
        (self.told)(Told::Keep);
    }

    fn forget(&self, id: i64) {
        let Some(project) = self.desk.borrow().projects.iter().find(|one| one.id == id).cloned() else { return };
        let link = self.link.clone();
        let left = desk::left_behind(&project);
        let more = if left.is_empty() { "" } else { " These folders of its agents stay too, but nothing here will show them any more:" };
        let ask = sheet::Ask { title: format!("Forget {}?", project.name), says: format!("It goes off this list. No file in its folder is touched.{}{more}", plan_view::forget_note(&project)), text: left.join("\n"), yes: "Forget it".into(), no: "Keep it".into(), careful: true, ..Default::default() };
        self.sheet.ask(ask, move |_| link.ask(&Ask::ProjectForget(id)));
    }

    // --- the menus -----------------------------------------------------------------------------

    /// After a menu the typing is where it was.
    fn settles(&self) -> impl Fn() + 'static {
        let weak = self.me.clone();
        move || {
            if let Some(app) = weak.upgrade() {
                app.settle_typing();
            }
        }
    }

    /// Something of this window's, done later.
    fn later(&self, act: impl Fn(&AppWindow) + 'static) -> impl Fn() + 'static {
        let weak = self.me.clone();
        move || {
            if let Some(app) = weak.upgrade() {
                act(&app);
            }
        }
    }

    /// The right button on a terminal: what can be done with it. `listed`: in the list, not at its own head.
    fn terminal_items(&self, id: &str, listed: bool) -> Vec<Item> {
        let desk = self.desk.borrow();
        let Some(one) = desk.terminal(id) else { return Vec::new() };
        let (ended, there) = (one.state == State::Ended, desk.project_of(id).map(|project| project.id));
        let asks = |ask: Ask| self.later(move |app| app.ask(&ask));
        let name = || id.to_string();
        let mut items: Vec<Item> = Vec::new();
        if listed {
            let alone = self.panes[0].shows().as_deref() != Some(id) && self.panes[0].shown.borrow().is_some();
            let of = name();
            items.push(one_of("split", "Open beside this one", self.later(move |app| app.show_beside(&of))).able(alone).into());
        }
        if ended {
            items.push(one_of("again", "Open again", asks(Ask::Again(name()))).into());
        }
        let of = name();
        items.push(one_of("pen", "Rename", self.later(move |app| app.rename(&of))).into());
        let mut places: Vec<Item> = desk.projects.iter().filter(|project| Some(project.id) != there)
            .map(|project| one_of("folder", project.name.clone(), asks(Ask::Move(name(), project.id))).into()).collect();
        if !places.is_empty() {
            places.push(Item::Line);
        }
        let of = name();
        places.push(one_of("plus", "New project", self.later(move |app| app.pick_project(Some(of.clone())))).into());
        items.push(Item::Under("folder", "Move to project".into(), places));
        if one.agent.is_empty() {
            items.push(one_of("copy", "Another one like it", asks(Ask::Like(name()))).into());
        }
        if let Some(project) = desk.project_of(id) {
            let tree = project.trees.iter().find(|tree| tree.id == one.tree);
            if tree.is_some_and(|tree| !tree.main) {
                items.push(Item::Line);
                items.extend(self.new_items(project, &one.tree));
            }
            let about = self.about_items(project, &[one]);
            if !about.is_empty() {
                items.push(Item::Line);
                items.extend(about);
            }
        }
        items.push(Item::Line);
        items.push(one_of("out", "Open in my own terminal", asks(Ask::Outside(name()))).able(!ended).into());
        items.push(one_of("folder", "Open its folder", asks(Ask::Folder(name()))).into());
        items.push(self.copy_item("Copy the folder's path", &one.folder));
        if !one.on.is_empty() {
            items.push(self.copy_item("Copy the branch's name", &one.on));
        }
        items.push(Item::Line);
        if ended && desk.project_of(id).is_some_and(|project| desk::can_remove(project, one)) {
            let of = name();
            items.push(one_of("bin", "Remove its folder", self.later(move |app| app.ask(&Ask::WorktreeRemove { terminal: of.clone(), sure: false }))).away().into());
        }
        let of = name();
        items.push(one_of("close", "Close", self.later(move |app| app.close(&of, false))).away().into());
        items
    }

    fn copy_item(&self, words: &str, text: &str) -> Item {
        let text = text.to_string();
        one_of("copy", words, self.later(move |app| app.window.clipboard().set_text(&text))).into()
    }

    /// What can be started in one of a project's folders. Two agents in one would undo each other's work, so a second one
    /// waits until the first has ended, and only a folder made for an agent takes one.
    fn new_items(&self, project: &desk::Project, tree: &str) -> Vec<Item> {
        let Some(at) = project.trees.iter().find(|one| one.id == tree) else { return Vec::new() };
        let inside = || project.terminals.iter().filter(|one| one.tree == tree);
        let Some(beside) = inside().next().map(|one| one.id.clone()) else { return Vec::new() };
        let (of, main) = (project.id, at.main);
        let shell = Ask::New { project: of, title: String::new(), command: String::new(), beside: if main { String::new() } else { beside.clone() } };
        let mut items: Vec<Item> = vec![one_of("terminal-new", "New shell here", self.later(move |app| app.ask(&shell))).able(at.there).into()];
        if main {
            items.push(one_of("brain", "Start an agent", self.later(move |app| app.agent_asked(of, ""))).able(at.there).into());
        } else if at.made {
            let works = inside().find(|one| !one.agent.is_empty() && one.state != State::Ended);
            let words = works.map_or("Start an agent here".to_string(), |one| format!("Start an agent here ({} is in it)", one.title));
            items.push(one_of("brain", words, self.later(move |app| app.agent_asked(of, &beside))).able(at.there && works.is_none()).into());
        }
        items
    }

    /// Where more is said of what these terminals are for: their files, their objective, its plan.
    fn about_items(&self, project: &desk::Project, inside: &[&desk::Terminal]) -> Vec<Item> {
        let mut items: Vec<Item> = Vec::new();
        if let Some(page) = inside.iter().find_map(|one| files::page_of(project, &one.id)) {
            items.push(one_of("file", "Changed files and commits", self.later(move |app| app.show_files(&page))).into());
        }
        let of = project.id;
        let Some(plan) = inside.iter().map(|one| navigator::plan_of(project, one)).find(|plan| *plan > 0) else { return items };
        if let Some(task) = navigator::task_there(project, inside.first().map_or("", |one| one.tree.as_str()), inside) {
            let key = task.key.clone();
            items.push(one_of("check", format!("Open objective {}", task.key), self.later(move |app| app.open_objective(of, plan, &key))).into());
        }
        let name = project.plans.iter().find(|one| one.id == plan).map_or("", |one| one.name.as_str());
        items.push(one_of("plan", format!("Open plan “{name}”"), self.later(move |app| app.open_objective(of, plan, ""))).into());
        items
    }

    /// The right button on one of a project's folders (`whole`), or its plus.
    fn tree_items(&self, project: i64, tree: &str, whole: bool) -> Vec<Item> {
        let desk = self.desk.borrow();
        let Some(project) = desk.projects.iter().find(|one| one.id == project) else { return Vec::new() };
        let mut items = self.new_items(project, tree);
        let inside: Vec<&desk::Terminal> = project.terminals.iter().filter(|one| one.tree == tree && one.state != State::Ended).collect();
        let (Some(at), Some(first), true) = (project.trees.iter().find(|one| one.id == tree), inside.first(), whole) else { return items };
        let about = self.about_items(project, &inside);
        if !about.is_empty() {
            items.push(Item::Line);
            items.extend(about);
        }
        items.push(Item::Line);
        let folder = Ask::Folder(first.id.clone());
        items.push(one_of("folder", "Open its folder", self.later(move |app| app.ask(&folder))).able(at.there).into());
        items.push(self.copy_item("Copy the folder's path", &at.id));
        if !at.branch.is_empty() {
            items.push(self.copy_item("Copy the branch's name", &at.branch));
        }
        items
    }

    /// How the list is grouped, and what it shows.
    fn look_items(&self) -> Vec<Item> {
        let (now, hidden) = (self.look.borrow().grouping, self.look.borrow().hide_ended);
        let tick = |on: bool| if on { "check" } else { "" };
        let mut items: Vec<Item> = Grouping::ALL.into_iter()
            .map(|one| one_of(tick(one == now), one.says(), self.later(move |app| app.look_again(|look| look.grouping = one))).into()).collect();
        items.push(Item::Line);
        items.push(one_of(tick(!hidden), "Show terminals that have ended", self.later(move |app| app.look_again(|look| look.hide_ended = !hidden))).into());
        items.push(Item::Line);
        for (icon, words, folded) in [("down", "Open every group", false), ("right", "Fold every group", true)] {
            items.push(one_of(icon, words, self.later(move |app| {
                let groups = app.scene(navigator::every);
                app.look_again(|look| groups.iter().for_each(|key| look.fold(key, folded)));
            })).into());
        }
        items
    }

    fn project_items(&self, id: i64) -> Vec<Item> {
        let desk = self.desk.borrow();
        let Some(project) = desk.projects.iter().find(|one| one.id == id) else { return Vec::new() };
        let done = project.terminals.iter().all(|one| one.state == State::Ended);
        let folder = project.folder.clone();
        let branch = project.trees.iter().find(|tree| tree.main).map(|tree| tree.branch.clone()).unwrap_or_default();
        let named = !branch.is_empty();
        vec![
            one_of("terminal-new", "New shell", self.later(move |app| app.act(Act::New(id)))).able(project.there).into(),
            one_of("pen", "New shell with a name or a command", self.later(move |app| app.new_asked(id))).able(project.there).into(),
            one_of("brain", "Start an agent", self.later(move |app| app.agent_asked(id, ""))).able(project.there).into(),
            one_of("plan", "Its plan", self.later(move |app| {
                app.plan_view.choose(id, "");
                app.chat.show_tab(Tab::Plan);
            })).into(),
            Item::Line,
            one_of("copy", "Copy the folder's path", self.later(move |app| app.window.clipboard().set_text(&folder))).into(),
            one_of("copy", "Copy the branch's name", self.later(move |app| app.window.clipboard().set_text(&branch))).able(named).into(),
            Item::Line,
            one_of("bin", if done { "Forget this project" } else { "Forget (close its terminals first)" }, self.later(move |app| app.forget(id))).able(done).away().into(),
        ]
    }

    /// The right button in a terminal's screen.
    fn screen_items(&self, at: usize, id: &str) -> Vec<Item> {
        let selected = self.panes[at].view().and_then(|view| view.selected()).filter(|text| !text.trim().is_empty());
        let (marked, about, of) = (selected.is_some(), selected.unwrap_or_default(), id.to_string());
        let ended = self.desk.borrow().terminal(id).is_none_or(|one| one.state == State::Ended);
        let outside = Ask::Outside(of.clone());
        let on = move |act: fn(&TerminalView)| self.later(move |app| app.panes[at].view().iter().for_each(|view| act(view)));
        let (rename, close) = (of.clone(), of);
        vec![
            // A program in a shell may take the mouse for itself, and VTE then selects only with Shift held.
            one_of("copy", if marked { "Copy" } else if self.is_agent(id) { "Copy (drag to select)" } else { "Copy (drag with Shift held to select)" }, on(TerminalView::copy)).keys("Ctrl+Shift+C").able(marked).into(),
            one_of("paste", "Paste", on(TerminalView::paste_clipboard)).keys("Ctrl+Shift+V").able(!ended).into(),
            one_of("ask", if marked { "Ask ABEL about this" } else { "Ask ABEL about this (select it first)" }, self.later(move |app| app.chat.ask_about(&about))).able(marked).into(),
            Item::Line,
            one_of("split", if self.wish.get().split { "One terminal again" } else { "Split" }, self.later(AppWindow::toggle_split)).keys("Ctrl+Shift+D").into(),
            one_of("out", "Open in my own terminal", self.later(move |app| app.ask(&outside))).able(!ended).into(),
            one_of("pen", "Rename", self.later(move |app| app.rename(&rename))).into(),
            Item::Line,
            one_of("close", "Close", self.later(move |app| app.close(&close, false))).away().into(),
        ]
    }

    /// Show this one in the second place, next to the first.
    fn show_beside(&self, id: &str) {
        if !self.split_now.get() {
            if self.chat.tab() != Tab::Chat {
                self.chat.show_tab(Tab::Chat);
            }
            if !self.wish.get().split {
                self.toggle_split();
            }
            if !self.split_now.get() {
                return; // no room for two, and that was said
            }
        }
        self.active.set(1);
        self.show_terminal(id);
    }

    fn wish_quietly(&self, change: impl FnOnce(&mut Wish)) {
        let mut wish = self.wish.get();
        change(&mut wish);
        self.wish.set(wish);
    }

    /// Show this terminal where the typing was last, and type in it.
    pub fn show_terminal(&self, id: &str) {
        if self.chat.tab() != Tab::Chat {
            self.chat.show_tab(Tab::Chat);
        }
        self.wish_quietly(|wish| wish.list = false);
        self.revealed.replace(Some(Default::default())); // asked for: its line comes into sight wherever it is folded away
        if self.width.get() < rules::NARROW {
            self.wish_quietly(|wish| wish.chat = None);
        }
        let there = self.panes.iter().position(|pane| pane.shows().as_deref() == Some(id));
        let at = rules::place_for(self.split_now.get(), there, self.panes[1].shown.borrow().is_none(), self.active.get());
        self.active.set(at);
        let pane = &self.panes[at];
        if pane.shows().as_deref() != Some(id) {
            pane.refused.take();
            let before = pane.shown.replace(Some(id.to_string()));
            let other = &self.panes[1 - at];
            if other.shows().as_deref() == Some(id) {
                other.refused.take();
                other.shown.replace(before); // never the same one twice
            }
            if self.panes[0].shown.borrow().is_none() {
                self.panes[0].shown.replace(self.panes[1].shown.take()); // never only the second
                self.active.set(0);
            }
            (self.told)(Told::Keep);
        }
        self.lay_out();
        self.focus_terminal();
    }

    fn focus_terminal(&self) {
        let weak = self.me.clone();
        glib::idle_add_local_once(move || {
            let Some(app) = weak.upgrade().filter(|app| !app.sheet.is_open()) else { return };
            let view = app.panes[app.active.get()].view().or_else(|| app.panes[0].view());
            if let Some(view) = view {
                view.focus();
            }
        });
    }

    /// Type in the terminal again, unless something is being written in the conversation.
    fn settle_typing(&self) {
        let weak = self.me.clone();
        glib::idle_add_local_once(move || {
            let Some(app) = weak.upgrade() else { return };
            let writing = gtk::prelude::GtkWindowExt::focus(&app.window).is_some_and(|focused| app.chat.in_talk(&focused)) || app.composer.has_focus() || app.list.finding();
            if !writing && !app.chat.scrim().is_visible() && app.chat.tab() == Tab::Chat {
                app.focus_terminal();
            }
        });
    }

    /// One place is left for two terminals: the one that was typed in stays.
    fn one_of_two(&self) {
        if self.active.replace(0) == 1 && self.panes[1].shown.borrow().is_some() {
            self.panes[0].shown.swap(&self.panes[1].shown);
            self.panes[0].refused.swap(&self.panes[1].refused);
        }
    }

    /// The terminal that has the typing.
    fn typed_in(&self) -> Option<Rc<TerminalView>> {
        self.panes.iter().filter_map(Pane::view).find(|view| view.has_focus())
    }

    fn is_agent(&self, id: &str) -> bool {
        self.desk.borrow().terminal(id).is_some_and(|one| !one.agent.is_empty())
    }

    fn rename(&self, id: &str) {
        let Some(title) = self.desk.borrow().terminal(id).map(|one| one.title.clone()) else { return };
        let (link, id) = (self.link.clone(), id.to_string());
        let ask = sheet::Ask { title: "Rename this terminal".into(), fields: vec![("Name".into(), title, "shell".into())], yes: "Rename".into(), no: "Cancel".into(), ..Default::default() };
        self.sheet.ask(ask, move |typed| link.ask(&Ask::Rename(id, typed.into_iter().next().unwrap_or_default())));
    }

    /// Close a terminal: the core says when something runs in it, and then the owner is asked.
    fn close(&self, id: &str, sure: bool) {
        self.ask(&Ask::Close { terminal: id.to_string(), sure });
    }

    /// `moving`: the terminal that goes there.
    fn pick_project(&self, moving: Option<String>) {
        let dialog = gtk::FileDialog::builder().title("The folder you work in").modal(true).build();
        dialog.set_initial_folder(Some(&gio::File::for_path(glib::home_dir())));
        let weak = self.me.clone();
        dialog.select_folder(Some(&self.window), gio::Cancellable::NONE, move |chosen| {
            let Some(app) = weak.upgrade() else { return };
            match chosen {
                Ok(file) => match file.path().and_then(|path| path.to_str().map(str::to_string)) {
                    Some(path) => app.add_project(path, moving.clone()),
                    None => app.note("That folder's name cannot be read.", true),
                },
                Err(why) if why.matches(gtk::DialogError::Dismissed) || why.matches(gtk::DialogError::Cancelled) => {}
                Err(why) => {
                    eprintln!("abel-avatar: file dialog: {why}");
                    app.note("The file window could not be opened. `abel term` in the folder adds it too.", true);
                }
            }
        });
    }

    fn add_project(&self, folder: String, moving: Option<String>) {
        let known = self.desk.borrow().projects.iter().map(|project| project.id).collect();
        self.expects.replace(Some((known, moving)));
        self.link.ask(&Ask::ProjectNew(folder));
    }

    fn toggle_split(&self) {
        let on = !self.wish.get().split;
        if on && self.width.get() - self.list_room() < 2 * self.pane_width.get() {
            return self.note("This window is too narrow for two terminals of 80 columns.", true);
        }
        if !on {
            self.one_of_two();
        }
        self.wish(|wish| wish.split = on);
        self.focus_terminal();
    }

    fn toggle_talk(&self) {
        let (shown, narrow) = (self.talk.is_visible(), self.width.get() < rules::NARROW);
        let typing = gtk::prelude::GtkWindowExt::focus(&self.window).is_some_and(|focused| self.chat.in_talk(&focused));
        if !shown && self.chat.tab() == Tab::Courses {
            self.chat.show_tab(Tab::Chat); // Teach has the width for itself
        }
        self.wish(|wish| (wish.list, wish.chat) = (false, if shown && narrow { None } else { Some(!shown) })); // narrow: gone back from, not folded
        if shown && typing {
            self.focus_terminal();
        }
        (self.told)(Told::Keep);
    }

    /// Something in the conversation is to be seen; `typing`: and written in.
    pub fn show_talk(&self, typing: bool) {
        if typing && self.chat.tab() == Tab::Courses {
            self.chat.show_tab(Tab::Chat);
        }
        // She asks by herself: on a narrow window the bar says so, and what is typed in stays there.
        let pushed = !typing && self.width.get() < rules::NARROW && self.chat.asking();
        if !pushed && !self.talk.is_visible() {
            self.wish_quietly(|wish| (wish.list, wish.chat) = (false, Some(true)));
        }
        self.lay_out();
        if typing {
            self.chat.focus_line();
        }
    }

    fn start_anew(&self) {
        if !self.chat.has_talk() {
            return self.chat.focus_line();
        }
        let chat = self.chat.clone();
        let ask = sheet::Ask { title: "Start a new conversation?".into(), says: "She forgets this one, unless it is a saved chat.".into(), yes: "Start a new one".into(), no: "Keep this one".into(), careful: true, ..Default::default() };
        self.sheet.ask(ask, move |_| chat.start_anew());
    }

    /// Said in the list, while the conversation is folded away.
    pub fn say(&self, say: crate::bubble::Say) {
        if let Some(text) = say.text.filter(|text| !text.trim().is_empty()) {
            self.list.say(&say.heading.unwrap_or_default(), &text, say.terminal);
            self.lay_out();
        }
    }

    // --- keys ----------------------------------------------------------------------------------

    fn pressed(&self, key: gdk::Key, modifiers: gdk::ModifierType) -> glib::Propagation {
        if self.workspace.desktop.typing() {
            return glib::Propagation::Proceed;
        }
        if self.sheet.is_open() {
            return glib::Propagation::Proceed; // the card has them
        }
        let terminal = self.typed_in();
        match rules::chord(key, modifiers).filter(|chord| !self.chat.scrim().is_visible() || *chord == Chord::Palette) {
            Some(Chord::Palette) => self.chat.toggle_palette(),
            Some(Chord::Next) => self.next(),
            Some(Chord::ChatLine) => {
                let focused = gtk::prelude::GtkWindowExt::focus(&self.window);
                if focused.is_some_and(|focused| self.chat.in_talk(&focused)) {
                    if self.width.get() < rules::NARROW {
                        self.wish(|wish| wish.chat = None);
                    }
                    self.focus_terminal();
                } else {
                    self.show_talk(true);
                }
            }
            Some(Chord::Split) => self.toggle_split(),
            Some(Chord::FoldChat) => self.toggle_talk(),
            Some(Chord::Copy) if terminal.is_some() => terminal.iter().for_each(|view| view.copy()),
            Some(Chord::Paste) if terminal.is_some() => terminal.iter().for_each(|view| view.paste_clipboard()),
            None if rules::pastes_picture(key, modifiers) && terminal.as_ref().is_some_and(|view| view.picture_waits() && self.is_agent(view.name())) => {
                terminal.iter().for_each(|view| view.paste_clipboard());
            }
            _ if terminal.is_some() || self.composer.has_focus() => return glib::Propagation::Proceed, // its program's, whatever it is
            _ => return self.chat.key(key, modifiers, gtk::prelude::GtkWindowExt::focus(&self.window)),
        }
        glib::Propagation::Stop
    }

    /// The terminal that needs the owner: the agent that asks for the longest time, else one that ended since it was looked at.
    fn next(&self) {
        let found = {
            let (desk, news) = (self.desk.borrow(), self.news.borrow());
            let typed_in = self.panes[self.active.get()].shows();
            let asks = desk.needs().into_iter().find(|id| self.chat.tab() != Tab::Chat || Some(*id) != typed_in.as_deref()).map(str::to_string);
            asks.or_else(|| desk.projects.iter().flat_map(|project| &project.terminals).map(|one| one.id.clone()).find(|id| news.contains(id)))
        };
        match found {
            Some(id) => self.show_terminal(&id),
            None => self.note("No agent asks for you, and no terminal has ended since you looked.", false),
        }
    }

    // --- what the core says --------------------------------------------------------------------

    fn heard(&self, told: desk_link::Told) {
        match told {
            desk_link::Told::Away => {
                self.expects.take();
                self.away.set(true);
                let open = self.starts.borrow().clone();
                if let Some(card) = open {
                    card.disconnected();
                }
                if let Some(card) = self.starting() {
                    card.failed("", AWAY);
                }
                self.composer.away();
                self.files.away(AWAY);
                self.note(AWAY, false);
            }
            desk_link::Told::Message(Message::Desk(now)) => return self.take(now),
            desk_link::Told::Message(Message::DeskFiles(changes)) => {
                self.count(&changes);
                return self.files.take(changes);
            }
            desk_link::Told::Message(Message::DeskDiff(diff)) => return self.files.take_diff(diff),
            desk_link::Told::Message(Message::ComposeText { n, text, problem }) => return self.composer.improved(n, &text, &problem),
            desk_link::Told::Message(Message::ComposeSent { terminal, sent, why }) => return if sent { self.sent(terminal) } else { self.composer.failed(&terminal, &why) },
            desk_link::Told::Message(Message::AgentCard(card)) => return self.show_agent_card(card),
            desk_link::Told::Message(Message::AgentWorktrees(reply)) => {
                let open = self.starts.borrow().clone();
                if let Some(card) = open.filter(|_| self.sheet.is_open()) {
                    card.worktrees(reply);
                }
                return;
            }
            desk_link::Told::Message(Message::Oplan(plan)) => return self.plan_view.take(plan),
            desk_link::Told::Message(Message::Handoff(card)) => return self.show_handoff(*card),
            desk_link::Told::Message(Message::Handed { sent, why, .. }) => return self.handed(sent, &why),
            desk_link::Told::Message(Message::Windows { windows }) => {
                self.others.replace(windows);
            }
            desk_link::Told::Message(Message::Error { code, message, terminal, project }) => {
                if let Some(card) = self.handing().filter(|card| card.waits()) {
                    return card.failed(&code, &message);
                }
                if project.is_some_and(|project| self.plan_view.failed(project, &message)) {
                    return;
                }
                self.expects.take();
                let asks = matches!(code.as_str(), "still_running" | "keeps_folder" | "not_sure"); // answers to a click elsewhere
                if let Some(id) = terminal.as_ref().filter(|id| !asks && self.composer.waits(id)) {
                    return if code == "half_typed" { self.send_anyway(id.clone(), message) } else { self.composer.failed(id, &message) };
                }
                if self.chat.tab() == Tab::Files && terminal == self.files.chosen() {
                    if matches!(code.as_str(), "unknown" | "private" | "not_text") && self.files.diff_failed(&message) {
                        return;
                    }
                    if code == "git" {
                        return self.files.failed(&message);
                    }
                }
                if let (true, Some(id)) = (asks, terminal) {
                    if code == "not_sure" {
                        return self.remove_asked(id, message);
                    }
                    let one = self.desk.borrow().terminal(&id).cloned().unwrap_or_default();
                    let program = if matches!(one.state, State::Prompt | State::Ended) { String::new() } else { one.program };
                    let (title, says) = match code.as_str() {
                        "keeps_folder" => (format!("Close {}?", one.title), message),
                        _ => (desk::close_question(&program), "What it has not saved is lost.".to_string()),
                    };
                    let text = if code == "keeps_folder" { one.folder } else { String::new() };
                    let weak = self.me.clone();
                    let ask = sheet::Ask { title, says, text, yes: "Close it".into(), no: "Keep it".into(), careful: true, ..Default::default() };
                    return self.sheet.ask(ask, move |_| {
                        if let Some(app) = weak.upgrade() {
                            app.close(&id, true);
                        }
                    });
                }
                if let Some(card) = self.starting() {
                    return card.failed(&code, &message);
                }
                return self.note(&message, true);
            }
        }
        self.lay_out();
    }

    /// How many files changed in a folder, for its line in the list.
    fn count(&self, changes: &desk::Changes) {
        let found = {
            let desk = self.desk.borrow();
            desk.terminal(&changes.terminal).map(|one| (one.tree.clone(), (changes.count, doing(&desk, &one.tree))))
        };
        self.changed.borrow_mut().extend(found);
        self.draw_list();
    }

    /// The desk as it is now.
    fn take(&self, mut now: Desk) {
        let new = now.new.take();
        let was = self.desk.replace(now.clone());
        self.chat.set_workspace(workspace_view::count(&now));
        if workspace_view::count(&now) == 0 && self.chat.tab() == Tab::Workspace {
            self.chat.show_tab(Tab::Chat); // its last window closed: the tab is no longer listed
        }
        self.known.set(true);
        if !now.away {
            self.look.borrow_mut().prune(&now);
        }
        if self.away.replace(now.away) != now.away {
            self.note(if now.away { "The terminals' server did not answer. They are shown as they were." } else { "" }, false);
        }
        for pane in &self.panes {
            let Some(id) = pane.shows() else { continue };
            match (was.terminal(&id), now.terminal(&id)) {
                (_, None) => {
                    // It was closed: the one beside it, unless that is shown in the other place.
                    let next = desk::after_close(&was, &id).or_else(|| desk::after_close(&now, &id)).filter(|next| now.terminal(next).is_some());
                    let taken = next.as_ref().is_some_and(|next| self.panes.iter().any(|one| one.shows().as_ref() == Some(next)));
                    pane.shown.replace(next.filter(|_| !taken));
                    pane.refused.take();
                    self.settle_typing();
                }
                (Some(before), Some(one)) if before.state == State::Ended && one.state != State::Ended => {
                    pane.refused.take();
                    if let Some(old) = pane.view.take() {
                        old.close(); // it was opened again: a stream of its own
                    }
                }
                _ => {}
            }
        }
        if self.panes[0].shown.borrow().is_none() {
            let other = self.panes[1].shown.take().or_else(|| now.projects.iter().flat_map(|project| &project.terminals).next().map(|one| one.id.clone()));
            self.panes[0].shown.replace(other);
            self.active.set(0);
        }
        for one in now.projects.iter().flat_map(|project| &project.terminals) {
            let ended = one.state == State::Ended && was.terminal(&one.id).is_some_and(|before| before.state != State::Ended);
            let seen = self.panes.iter().any(|pane| pane.view().is_some_and(|view| view.name() == one.id));
            if ended && !seen {
                self.news.borrow_mut().insert(one.id.clone());
            } else if one.state != State::Ended {
                self.news.borrow_mut().remove(&one.id);
            }
        }
        if new.is_some() && self.starting().is_some() {
            self.sheet.close(); // it runs
        }
        self.composer.keep(|id| now.terminal(id).is_some());
        if let Some(id) = self.files.chosen().filter(|_| self.chat.tab() == Tab::Files) {
            let state = |desk: &Desk| desk.terminal(&id).map(|one| one.state);
            if state(&now) == Some(State::Done) && state(&was) != Some(State::Done) {
                self.files.look(&id); // a turn is over: something new may be there
            }
        }
        let over = |id: &String| now.terminal(id).is_none_or(|one| matches!(one.state, State::Working | State::Ended));
        if self.list.about().as_ref().is_some_and(over) {
            self.list.hush(); // it was answered, or is gone
        }
        self.chat.set_terminals(crate::palette::terminals(&now));
        let expected = self.expects.borrow().as_ref().and_then(|(known, _)| now.projects.iter().find(|project| !known.contains(&project.id)).map(|project| project.id));
        if let Some(project) = expected {
            let moving = self.expects.take().and_then(|(_, moving)| moving);
            self.link.ask(&match moving {
                Some(terminal) => Ask::Move(terminal, project),
                None => Ask::New { project, title: String::new(), command: String::new(), beside: String::new() },
            });
        }
        match new {
            Some(id) => self.show_terminal(&id),
            None => self.lay_out(),
        }
    }

    /// What a terminal's screen says of itself.
    fn screen(&self, at: usize, id: &str, told: Screen) {
        match told {
            Screen::Ended(_) | Screen::Away | Screen::Back => {} // the desk says it too, for all of them
            Screen::Refused(why) => {
                let pane = &self.panes[at];
                if pane.shows().as_deref() == Some(id) {
                    pane.refused.replace(Some(why));
                    let weak = self.me.clone();
                    glib::idle_add_local_once(move || {
                        if let Some(app) = weak.upgrade() {
                            app.lay_out();
                        }
                    });
                }
            }
            Screen::Image(_) if !self.is_agent(id) => self.note("A picture can be pasted only into an agent.", true),
            Screen::Image(image) => match desk::image_asks(id, &image) {
                Some(parts) => parts.iter().for_each(|part| self.ask(part)),
                None => self.note("That picture is larger than 5 MB, so it was not taken.", true),
            },
            Screen::AskPaste(text) => {
                let Some(view) = self.panes[at].view() else { return };
                let lines = text.lines().count();
                let says = if lines > 1 { format!("{lines} lines. A shell may run each one as it lands.") } else { "It ends with a new line, so a shell may run it at once.".to_string() };
                let ask = sheet::Ask { title: "Paste this?".into(), says, text: text.clone(), yes: "Paste".into(), no: "Cancel".into(), careful: true, ..Default::default() };
                self.sheet.ask(ask, move |_| view.paste(&text));
            }
        }
    }
}
