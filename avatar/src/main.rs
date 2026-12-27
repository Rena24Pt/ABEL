//! ABEL on the desktop: an orb in a top corner of the screen that is hidden until called.
//!
//! She appears for the user's key (`abel show`), for a notice, and for a spoken exchange; she is put
//! away with the key. The rules for that are in overlay.rs. What is on the screen then:
//!
//! - **the orb** (orb.rs), coloured by the brain that answers, pulsing with each spoken word;
//! - **four small rings** under it: processor, memory, graphics load and video memory;
//! - **a card** (bubble.rs) for a notice, for what she heard and answered, and for a yes-or-no;
//! - **the chat box** (chat.rs), only when asked for (`abel chat`).
//!
//! Beside all that there is an ordinary window (app_window.rs, `abel app`), with the owner's terminals,
//! the conversation and the pages. While it has the focus, the overlay is not on the screen.
//!
//! The overlay never takes the keyboard and never takes a click: its surface has no keyboard
//! interactivity and an empty input region, so the windows under it behave as if it were not
//! there. Only the chat box takes the keyboard, and only when the user opens it; the card takes
//! clicks only while it shows two buttons.
//!
//! Like everything in the avatar, this only shows: it decides nothing and does nothing on the system.

mod agent_card;
mod app_rules;
mod app_window;
mod bubble;
mod chat;
mod composer;
mod desk;
mod desk_link;
mod desk_list;
mod figures;
mod files;
mod galaxy;
mod hypr;
mod icons;
mod listen;
mod menu;
mod meter;
#[cfg(any(test, all(debug_assertions, feature = "offline-pilot")))]
mod mission_control;
mod navigator;
mod orb;
mod overlay;
mod page_view;
mod pages;
mod palette;
mod panel;
mod picker;
mod plan;
mod handoff_card;
mod plan_head;
mod plan_list;
mod plan_panel;
mod plan_parts;
mod plan_picker;
mod plan_view;
mod points;
mod protocol;
mod rings;
mod sheet;
mod shots;
mod sky;
mod splat;
mod state;
mod steps;
mod lesson;
mod lines;
mod lines_view;
mod map;
mod map_view;
mod workspace_view;
mod live_desktop;
mod teach;
mod terminal_rules;
mod terminal_view;
mod text;
mod wire;

use std::cell::{Cell, RefCell};
use std::process::ExitCode;
use std::rc::Rc;
use std::time::Duration;

use gtk::prelude::*;
use gtk::{cairo, gdk, glib};
use gtk4 as gtk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

use overlay::{Event, Shown};

const APP_ID: &str = "dev.abel.avatar";
const USAGE: &str = "usage: abel-avatar [--show] [--chat] [--say TEXT] [--type TEXT] [--app] [--page NAME]";
/// How long her "trouble" look lasts after something went wrong.
const TROUBLE_FOR: Duration = Duration::from_secs(6);

const CSS: &str = "
window.abel-overlay { background: none; }
.abel-dots { background-color: rgba(7, 9, 12, 0.80); border-radius: 15px; padding: 5px 13px 4px 13px; }
.abel-dots label { color: #8b93a2; font-family: 'Adwaita Sans', Inter, sans-serif; font-size: 8px; font-weight: 500; }
";

struct Options {
    show: bool,
    chat: bool,
    app: bool,
    say: Option<String>,
    type_first: Option<String>,
    page: Option<String>,
}

fn arguments(args: Vec<String>) -> Result<Options, String> {
    let mut options = Options { show: false, chat: false, app: false, say: None, type_first: None, page: None };
    let mut rest = args.into_iter();
    while let Some(flag) = rest.next() {
        match flag.as_str() {
            "--show" => options.show = true,
            "--chat" => options.chat = true,
            "--app" => options.app = true,
            "--say" => options.say = Some(rest.next().ok_or(USAGE)?),
            "--type" => options.type_first = Some(rest.next().ok_or(USAGE)?),
            "--page" => options.page = Some(rest.next().ok_or(USAGE)?),
            // From when she was a drawn character with picture files: her service may still pass
            // it. Taken and not used.
            "--assets" => drop(rest.next().ok_or(USAGE)?),
            _ => return Err(USAGE.to_string()),
        }
    }
    Ok(options)
}

struct Abel {
    window: gtk::ApplicationWindow,
    orb: Rc<orb::Orb>,
    readout: rings::Dots,
    chat: Rc<chat::Chat>,
    app: Rc<app_window::AppWindow>,
    bubble: Rc<bubble::Bubble>,
    shown: Cell<Shown>,
    /// She is on the screen right now.
    up: Cell<bool>,
    remembered: RefCell<state::Remembered>,
    mood: Cell<chat::Mood>,
    /// The pill at the bottom of the screen while the microphone is open for a request.
    pill: Rc<listen::Pill>,
    /// The microphone was opened and nothing has been heard yet.
    unheard: Cell<bool>,
    trouble: RefCell<Option<glib::SourceId>>,
    /// What she goes back to when the trouble has been shown: what she did last beside it.
    otherwise: Cell<orb::Mood>,
    /// She is drifting apart: the overlay is hidden when this ends.
    leaving: RefCell<Option<glib::SourceId>>,
    /// The desktop's own setting allows animations (read once, before ours is laid over it).
    system_moves: bool,
    /// She is in the app window too, in its list and where there is nothing else to show; what `orb` is told, they show.
    _inside: [Rc<orb::Orb>; 2],
}

/// What her figure does when her mood changes. None: trouble is still showing, and the request that
/// failed being over (the core says so at once) does not end it.
fn figure_for(mood: chat::Mood, troubled: bool) -> Option<orb::Mood> {
    match mood {
        chat::Mood::Idle if troubled => None,
        chat::Mood::Thinking => Some(orb::Mood::Thinking),
        chat::Mood::Listening => Some(orb::Mood::Listening),
        chat::Mood::Talking => Some(orb::Mood::Speaking),
        chat::Mood::Trouble | chat::Mood::NoSignal => Some(orb::Mood::Trouble),
        _ => Some(orb::Mood::Calm), // waiting for a yes or no too: it is the user's turn
    }
}

/// What the words under her say: while trouble still shows, not "Here when you need me".
fn words_for(mood: chat::Mood, troubled: bool) -> chat::Mood {
    if mood == chat::Mood::Idle && troubled { chat::Mood::Trouble } else { mood }
}

impl Abel {
    fn start(app: &gtk::Application, options: &Options) -> Rc<Abel> {
        let css = gtk::CssProvider::new();
        css.load_from_string(CSS);
        if let Some(display) = gdk::Display::default() {
            gtk::style_context_add_provider_for_display(&display, &css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
        }
        let window = gtk::ApplicationWindow::builder().application(app).decorated(false).resizable(false).build();
        window.add_css_class("abel-overlay");
        window.init_layer_shell();
        window.set_namespace(Some("abel-overlay"));
        window.set_layer(Layer::Overlay);
        window.set_keyboard_mode(KeyboardMode::None); // she never takes the keyboard
        window.set_exclusive_zone(-1);

        let orb = orb::Orb::new(overlay::ORB);
        orb.set_shaded();
        let readout = rings::Dots::new(overlay::gauges(overlay::Load::default()).map(|ring| ring.0));
        readout.root.set_visible(false);
        let column = gtk::Box::new(gtk::Orientation::Vertical, 0);
        column.append(orb.widget());
        column.append(&readout.root);
        window.set_child(Some(&column));

        let remembered = state::load();
        let chat = chat::Chat::new(app, options.say.clone(), options.type_first.clone(), (remembered.chat_width, remembered.chat_height));
        chat.set_zoom(remembered.zoom);
        chat.set_vitals_folded(remembered.vitals_folded);
        teach::set_plan_width(remembered.plan_width);
        let bubble = bubble::Bubble::new(app);
        // In the app window she is there too: in the list, and large where there is nothing else to show.
        let small = orb.another(panel::LIST_ORB);
        chat.stage().append(small.widget());
        let inside = orb.another(panel::CROWN_ORB);
        let system_moves = gtk::Settings::default().is_none_or(|settings| settings.is_gtk_enable_animations());

        let abel = Rc::new_cyclic(|me: &std::rc::Weak<Abel>| {
            let weak = me.clone();
            let window_of_hers = app_window::AppWindow::new(app, chat.clone(), &inside, small.widget(), &remembered, move |told| {
                if let Some(abel) = weak.upgrade() {
                    abel.app_told(told);
                }
            });
            Abel {
            window, orb, readout, chat, app: window_of_hers, bubble,
            shown: Cell::new(Shown::default()),
            up: Cell::new(false),
            remembered: RefCell::new(remembered),
            mood: Cell::new(chat::Mood::Idle),
            pill: listen::Pill::new(app),
            unheard: Cell::new(false),
            trouble: RefCell::new(None),
            otherwise: Cell::new(orb::Mood::Calm),
            leaving: RefCell::new(None),
            system_moves,
            _inside: [inside, small],
            }
        });
        abel.apply_motion();
        abel.chat.set_corner(abel.remembered.borrow().corner_left);

        let weak = Rc::downgrade(&abel);
        abel.chat.on_body(move |what| {
            if let Some(abel) = weak.upgrade() {
                abel.told(what);
            }
        });
        let weak = Rc::downgrade(&abel.chat);
        abel.bubble.on_answer(move |id, approved| {
            if let Some(chat) = weak.upgrade() {
                chat.answer_from_bubble(id, approved);
            }
        });
        let weak = Rc::downgrade(&abel);
        abel.bubble.on_open(move |id| {
            if let Some(abel) = weak.upgrade() {
                abel.open_at(id);
            }
        });
        let weak = Rc::downgrade(&abel);
        abel.bubble.on_gone(move || {
            if let Some(abel) = weak.upgrade() {
                abel.happened(Event::VoiceOver); // what was said has been up long enough
            }
        });
        // The surface takes no input at all, from the moment it exists and every time it is shown.
        let weak = Rc::downgrade(&abel);
        abel.window.connect_map(move |_| {
            if let Some(abel) = weak.upgrade() {
                abel.click_through();
            }
        });

        if let Some(page) = options.page.clone() {
            // For looking at a page without a key press: the window opens on it.
            let (chat, app) = (abel.chat.clone(), abel.app.clone());
            glib::timeout_add_local_once(Duration::from_millis(1500), move || {
                app.key(Some(app_rules::Key::Open));
                if page == "map" {
                    // The knowledge map is a view of the teaching workspace, not a page of its own.
                    chat.show_tab(pages::Tab::Courses);
                    chat.show_map(true);
                } else if let Some(tab) = pages::Tab::ALL.into_iter().find(|tab| tab.name() == page) {
                    chat.show_tab(tab);
                }
            });
        }
        if options.app {
            abel.app.key(Some(app_rules::Key::Open));
        }
        if options.show {
            abel.happened(Event::Show);
        }
        if options.chat || options.say.is_some() {
            abel.happened(Event::Chat);
        }
        abel
    }

    /// Something happened that decides whether she is on the screen (see overlay.rs).
    fn happened(self: &Rc<Self>, event: Event) {
        let app = self.app.app();
        if app.focused && event == Event::Chat {
            return self.app.show_talk(true); // the line to type in is right there
        }
        if app.focused && matches!(event, Event::Notice | Event::Voice) {
            return; // the window is looked at: it is said there
        }
        self.shown.set(overlay::after(self.shown.get(), event));
        self.appear();
        if event == Event::Chat {
            self.place_chat();
            self.chat.open(); // the one time she takes the keyboard: the user asked for the line to type in
        }
    }

    /// The app, with this terminal in it.
    fn open_at(&self, id: &str) {
        let app = self.app.app();
        if !app.focused {
            self.app.key(Some(if app.open { app_rules::Key::Focus } else { app_rules::Key::Open }));
        }
        self.app.show_terminal(id);
    }

    /// She is on the screen when she was called for and the window has not the focus.
    fn appear(self: &Rc<Self>) {
        let now = app_rules::overlay_shows(self.shown.get(), self.app.app());
        if self.up.replace(now) == now {
            return;
        }
        if now {
            self.place();
            self.orb.arrive();
            self.window.present();
            self.click_through();
            self.chat.watch_for_overlay(true);
        } else {
            self.leave();
            self.bubble.hide();
            if !self.shown.get().visible && self.chat.is_open() && !self.chat.asking() {
                self.chat.close(); // put away with her (a question still open stays: closing it would be a "no")
            }
            self.chat.watch_for_overlay(false);
            self.readout.root.set_visible(false);
        }
    }

    /// The app window says what became of it.
    fn app_told(self: &Rc<Self>, told: app_window::Told) {
        match told {
            app_window::Told::App(app) => {
                if app.focused && !self.shown.get().stays {
                    self.shown.set(Shown::default()); // she was there for a spoken exchange: that goes on in the window
                }
                self.appear();
                self.chat.set_app(app);
            }
            app_window::Told::Keep => {
                let mut remembered = self.remembered.borrow_mut();
                self.app.remember(&mut remembered);
                state::save(&remembered);
            }
            app_window::Told::Overlay => self.happened(Event::Show),
        }
    }

    /// Her points drift apart, then the overlay is hidden.
    fn leave(self: &Rc<Self>) {
        let wait = self.orb.leave();
        if wait.is_zero() {
            self.window.set_visible(false);
            return;
        }
        let weak = Rc::downgrade(self);
        let timer = glib::timeout_add_local_once(wait, move || {
            if let Some(abel) = weak.upgrade() {
                abel.leaving.take();
                abel.window.set_visible(false);
            }
        });
        self.leaving.replace(Some(timer));
    }

    /// If she is still drifting apart, that is over now: she is hidden.
    fn gone_now(&self) {
        if let Some(timer) = self.leaving.take() {
            timer.remove();
            self.window.set_visible(false);
        }
    }

    fn click_through(&self) {
        if let Some(surface) = self.window.surface() {
            surface.set_input_region(Some(&cairo::Region::create()));
        }
    }

    /// The monitor the user is working on (else the first one), and its size.
    fn monitor(&self) -> Option<(gdk::Monitor, (i32, i32))> {
        let list = gdk::Display::default()?.monitors();
        let all: Vec<gdk::Monitor> = (0..list.n_items()).filter_map(|i| list.item(i).and_downcast::<gdk::Monitor>()).collect();
        let focused = hypr::focused_monitor();
        let found = all.iter().find(|monitor| monitor.connector().map(|name| name.to_string()) == focused).or(all.first())?.clone();
        let area = found.geometry();
        Some((found, (area.width(), area.height())))
    }

    /// Put her in her corner of the monitor in use (while hidden: a surface's monitor is never
    /// changed while it is shown or dragged).
    fn place(&self) {
        self.gone_now(); // called back while she was leaving: hidden first, so that her monitor may change
        let left = self.remembered.borrow().corner_left;
        if let Some((monitor, _)) = self.monitor()
            && !self.window.is_visible() {
                self.window.set_monitor(Some(&monitor));
                self.bubble.window().set_monitor(Some(&monitor));
                if !self.chat.is_open() {
                    self.chat.window().set_monitor(Some(&monitor));
                }
            }
        for (edge, on) in [(Edge::Top, true), (Edge::Left, left), (Edge::Right, !left), (Edge::Bottom, false)] {
            self.window.set_anchor(edge, on);
            self.window.set_margin(edge, if on { overlay::EDGE } else { 0 });
        }
    }

    /// How far down her card and her chat box start: under the orb and the readout.
    fn below_her(&self) -> i32 {
        overlay::EDGE + overlay::ORB + overlay::READOUT + 4 // the readout's room is kept whether or not its numbers are in yet
    }

    /// The card goes under her, in her corner.
    fn place_bubble(&self) {
        let left = self.remembered.borrow().corner_left;
        let width = self.monitor().map_or(1920, |(_, size)| size.0);
        let at = if left { overlay::EDGE } else { width - bubble::WIDTH - overlay::EDGE - 4 };
        let under_orb = if left { overlay::EDGE + overlay::ORB / 2 - at } else { width - overlay::EDGE - overlay::ORB / 2 - at };
        self.bubble.put(at.max(0), self.below_her(), under_orb.clamp(24, bubble::WIDTH - 24));
    }

    /// The chat box goes under her too (the card gives way to it).
    fn place_chat(&self) {
        let (left, top) = (self.remembered.borrow().corner_left, self.below_her());
        self.chat.place(if left { chat::Place::Below { left: overlay::EDGE, top } } else { chat::Place::TopRight { right: overlay::EDGE, top } });
    }

    /// Something the chat box (which holds the connection to the core) tells her.
    /// Less motion or full motion, as remembered: fades and slides off or on, she standing still or not.
    fn apply_motion(&self) {
        let less = self.remembered.borrow().less_motion;
        if let Some(settings) = gtk::Settings::default() {
            settings.set_gtk_enable_animations(self.system_moves && !less);
        }
        self.orb.set_still(less || !self.system_moves);
        self.chat.set_less_motion(less, !self.system_moves);
    }

    fn told(self: &Rc<Self>, what: chat::Body) {
        match what {
            chat::Body::Motion => {
                {
                    let mut remembered = self.remembered.borrow_mut();
                    remembered.less_motion = !remembered.less_motion;
                    state::save(&remembered);
                }
                self.apply_motion();
            }
            chat::Body::Overlay(event) => self.happened(event),
            chat::Body::Hide => self.happened(Event::Hide),
            chat::Body::Corner => {
                // The corner changes while she is away for a moment (never while shown).
                let was = self.shown.get();
                self.happened(Event::Hide);
                let left = {
                    let mut remembered = self.remembered.borrow_mut();
                    remembered.corner_left = !remembered.corner_left;
                    state::save(&remembered);
                    remembered.corner_left
                };
                self.chat.set_corner(left);
                if was.visible {
                    self.happened(Event::Show);
                    self.place_chat();
                }
            }
            chat::Body::Level(value, over) => {
                self.pill.level(value, over);
                self.orb.set_level(if over { 0.0 } else { value });
            }
            chat::Body::Words => self.pill.words(&self.chat.words()),
            chat::Body::Heard => self.unheard.set(false),
            chat::Body::Colour(colour) => {
                self.pill.set_colour(colour);
                self.orb.set_colour(colour);
                self.readout.set_accent(colour.rgb());
            }
            chat::Body::Word => self.orb.pulse(),
            chat::Body::Typing => self.orb.nudge(),
            chat::Body::Load(load) => {
                let rings = overlay::gauges(load);
                self.readout.show(rings.map(|ring| (ring.1, ring.2)));
                self.readout.root.set_visible(rings.iter().any(|ring| ring.1.is_some()) && self.up.get());
            }
            chat::Body::Notice => self.happened(Event::Notice),
            chat::Body::Bubble => {
                let Some(say) = self.chat.take_said() else { return };
                if self.chat.is_open() {
                    return; // the chat is open: it is said there
                }
                if self.app.app().focused {
                    return self.app.say(say);
                }
                if !self.shown.get().visible {
                    self.happened(if say.stay { Event::Notice } else { Event::Voice });
                }
                self.place_bubble();
                self.bubble.say(say);
            }
            chat::Body::Shown(open) => {
                if open {
                    self.bubble.hide(); // the chat box takes over
                }
            }
            chat::Body::Panel => {
                self.place();
                self.place_chat();
                self.app.lay_out(); // the conversation came or went
            }
            chat::Body::Online(on) => self.app.online(on),
            chat::Body::App(key) => self.app.key(key),
            chat::Body::Tab => self.app.lay_out(),
            chat::Body::Talk(typing) => self.app.show_talk(typing),
            chat::Body::Terminal(id) => self.open_at(&id),
            chat::Body::Resized(width, height) => {
                let mut remembered = self.remembered.borrow_mut();
                (remembered.chat_width, remembered.chat_height) = (width, height);
                state::save(&remembered);
            }
            chat::Body::Zoom(percent) => {
                let mut remembered = self.remembered.borrow_mut();
                remembered.zoom = percent;
                state::save(&remembered);
            }
            chat::Body::Vitals(folded) => {
                let mut remembered = self.remembered.borrow_mut();
                remembered.vitals_folded = folded;
                state::save(&remembered);
            }
            chat::Body::PlanWidth(width) => {
                let mut remembered = self.remembered.borrow_mut();
                remembered.plan_width = width;
                state::save(&remembered);
            }
            chat::Body::Mood(mood) => {
                if mood == chat::Mood::Listening {
                    self.happened(Event::Voice); // she is there while she listens
                    self.unheard.set(true);
                }
                // The microphone is open: the pill at the bottom of the screen says so and follows the
                // user's voice (appearing alone looks the same as "Abel, appear"). It stays while she
                // thinks about what she heard and goes when her answer starts, or when she heard nothing.
                let now = listen::after(self.pill.phase(), mood);
                self.pill.show(now, self.monitor().map(|(monitor, _)| monitor).as_ref());
                // (Not judged by the pill: it already reads THINKING when the microphone closes, heard or not.)
                if mood == chat::Mood::Idle && self.unheard.replace(false) {
                    self.happened(Event::VoiceOver); // nothing was said: she goes as she came
                }
                self.mood.set(mood);
                self.app.lay_out(); // she asks something, or no longer does
                let troubled = self.trouble.borrow().is_some();
                self.chat.say_mood(words_for(mood, troubled));
                let Some(look) = figure_for(mood, troubled) else {
                    self.otherwise.set(orb::Mood::Calm);
                    return;
                };
                self.orb.set_mood(look);
                if mood != chat::Mood::Trouble {
                    self.otherwise.set(look);
                }
                if let Some(timer) = self.trouble.take() {
                    timer.remove();
                }
                if mood == chat::Mood::Trouble {
                    // Trouble shows for a while, then she is as she was.
                    let weak = Rc::downgrade(self);
                    let timer = glib::timeout_add_local_once(TROUBLE_FOR, move || {
                        if let Some(abel) = weak.upgrade() {
                            abel.trouble.take();
                            abel.orb.set_mood(abel.otherwise.get());
                            abel.chat.say_mood(abel.mood.get());
                        }
                    });
                    self.trouble.replace(Some(timer));
                }
            }
            chat::Body::Greeting | chat::Body::Answered(_) | chat::Body::Face(_) | chat::Body::Code(_, _) => {}
        }
    }
}

fn main() -> ExitCode {
    #[cfg(all(debug_assertions, feature = "offline-pilot"))]
    if std::env::args().nth(1).as_deref() == Some("--offline-pilot") {
        return mission_control::connected::demo();
    }
    let options = match arguments(std::env::args().skip(1).collect()) {
        Ok(found) => Rc::new(found),
        Err(message) => {
            eprintln!("abel-avatar: {message}");
            return ExitCode::from(2);
        }
    };
    // Draw with the CPU unless the user chose a renderer: a GPU renderer would take video memory
    // away from the local model, and with that memory full it cannot even start.
    if std::env::var_os("GSK_RENDERER").is_none() {
        // SAFETY: nothing else is running yet; GTK has not been started and there are no threads.
        unsafe { std::env::set_var("GSK_RENDERER", "cairo") };
    }
    let app = gtk::Application::builder().application_id(APP_ID).build();
    let running: Rc<RefCell<Option<Rc<Abel>>>> = Rc::new(RefCell::new(None));
    app.connect_activate(move |app| {
        // Started a second time while she is already running: that shows her.
        if let Some(running) = running.borrow().as_ref() {
            running.happened(Event::Show);
            return;
        }
        let abel = Abel::start(app, &options);
        running.replace(Some(abel));
    });
    // Our own arguments were handled above; GTK gets none.
    ExitCode::from(app.run_with_args::<&str>(&[]).get())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trouble_stays_for_its_time_when_the_request_ends_and_gives_way_to_anything_else() {
        assert_eq!(figure_for(chat::Mood::Trouble, false), Some(orb::Mood::Trouble));
        assert_eq!(figure_for(chat::Mood::Idle, true), None); // the core says idle right after an error
        assert_eq!(figure_for(chat::Mood::Idle, false), Some(orb::Mood::Calm));
        assert_eq!(figure_for(chat::Mood::Thinking, true), Some(orb::Mood::Thinking));
        assert_eq!(figure_for(chat::Mood::Listening, true), Some(orb::Mood::Listening));
        assert_eq!(figure_for(chat::Mood::Asking, false), Some(orb::Mood::Calm)); // the user's turn, not hers
    }

    #[test]
    fn the_words_under_her_say_trouble_as_long_as_she_shows_it() {
        assert_eq!(words_for(chat::Mood::Idle, true), chat::Mood::Trouble); // sunk after a failed request
        assert_eq!((words_for(chat::Mood::Idle, false), words_for(chat::Mood::Thinking, true)), (chat::Mood::Idle, chat::Mood::Thinking));
    }

    #[test]
    fn the_options_are_few_and_anything_else_is_refused() {
        let found = arguments(vec!["--show".into(), "--say".into(), "hello".into(), "--page".into(), "log".into()]).ok().unwrap();
        assert!(found.show && !found.chat && !found.app && found.say.as_deref() == Some("hello") && found.page.as_deref() == Some("log") && found.type_first.is_none());
        assert!(arguments(vec!["--head".into()]).is_err() && arguments(vec!["--say".into()]).is_err());
        assert!(arguments(Vec::new()).is_ok_and(|none| !none.show && !none.chat));
        assert!(arguments(vec!["--assets".into(), "/somewhere/assets".into()]).is_ok()); // the old service line still starts her
        assert!(arguments(vec!["--assets".into()]).is_err());
    }
}
