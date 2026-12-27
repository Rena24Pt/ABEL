//! Offline Mission Control. Only the test preview knows about recordings.
#[cfg(test)]
mod by_hand;
pub(crate) mod connected;
mod observer;
mod state;
#[cfg(test)]
mod tests;
mod view;

use gtk::prelude::*;
use gtk::{gdk, glib};
use gtk4 as gtk;
use std::cell::{Cell, RefCell};
use std::rc::Rc;

use crate::desk_list::{flat, picture};
use state::{Page, Place, Record};
use view::{column, label, row};

const CSS: &str = include_str!("mission.css");

struct Mission {
    root: gtk::Box,
    header: gtk::Box,
    source: gtk::Label,
    project: gtk::Label,
    run: gtk::Label,
    tools: gtk::Box,
    agents: gtk::Button,
    rail: gtk::ScrolledWindow,
    main: gtk::ScrolledWindow,
    list: gtk::ScrolledWindow,
    entries: gtk::Button,
    keys: gtk::EventControllerKey,
    record: RefCell<Record>,
    place: RefCell<Place>,
    back: RefCell<Vec<Place>>,
    narrow: Cell<bool>,
    compact: Cell<bool>,
    drawer: Cell<bool>,
    restoring: Cell<bool>,
    generation: Cell<u64>,
}

fn scroll() -> gtk::ScrolledWindow {
    gtk::ScrolledWindow::builder().hscrollbar_policy(gtk::PolicyType::Never).vexpand(true).build()
}

impl Mission {
    fn new() -> Rc<Self> {
        let root = column(0);
        root.add_css_class("mission");
        root.set_vexpand(true);
        let header = row(12);
        header.add_css_class("mc-head");
        let project = label("", "strong");
        project.set_wrap(false);
        let run = label("", "mono strong");
        run.set_hexpand(true);
        let title = row(10);
        title.append(&crate::icons::icon("folder", 18));
        title.append(&project);
        title.append(&run);
        let source = label("", "strong");
        title.append(&source);
        let agents = flat("Agents", "Show assignments and public activity");
        agents.set_widget_name("agents");
        title.append(&agents);
        header.append(&title);
        let tools = row(6);
        header.append(&tools);
        root.append(&header);

        let ruler = gtk::DrawingArea::new();
        ruler.set_content_height(1);
        root.append(&ruler);
        let body = row(0);
        root.append(&body);
        let main = scroll();
        main.set_hexpand(true);
        let rail = scroll();
        rail.add_css_class("mc-rail");
        body.append(&main);
        body.append(&rail);
        let list = scroll();
        list.set_min_content_height(205);
        let entries = flat("", "Follow the latest activity");
        entries.add_css_class("on");
        entries.set_widget_name("new");
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        root.add_controller(keys.clone());
        let this = Rc::new(Self {
            root,
            header,
            source,
            project,
            run,
            tools,
            agents,
            rail,
            main,
            list,
            entries,
            keys,
            record: RefCell::default(),
            place: RefCell::new(Place::new(Page::Activity, 0)),
            back: RefCell::default(),
            narrow: Cell::new(true),
            compact: Cell::new(true),
            drawer: Cell::new(false),
            restoring: Cell::new(false),
            generation: Cell::new(0),
        });
        let weak = Rc::downgrade(&this);
        ruler.connect_resize(move |_, w, _| {
            let weak = weak.clone();
            glib::idle_add_local_once(move || {
                if let Some(this) = weak.upgrade() {
                    let narrow = w < 1100;
                    // Reflow before the enlarged one-line toolbar hits its
                    // minimum width, otherwise it prevents further shrinking.
                    let compact = w < 1024;
                    if (narrow, compact) != (this.narrow.get(), this.compact.get()) {
                        this.narrow.set(narrow);
                        this.compact.set(compact);
                        this.drawer.set(false);
                        this.render(None);
                    }
                }
            });
        });
        let weak = Rc::downgrade(&this);
        this.keys.connect_key_pressed(move |_, key, _, _| {
            if key == gdk::Key::Escape
                && let Some(this) = weak.upgrade()
            {
                if this.drawer.get() {
                    this.toggle(false);
                } else if !this.back.borrow().is_empty() {
                    this.go_back();
                } else {
                    return glib::Propagation::Proceed;
                }
                return glib::Propagation::Stop;
            }
            glib::Propagation::Proceed
        });
        let weak = Rc::downgrade(&this);
        this.agents.connect_clicked(move |_| {
            if let Some(this) = weak.upgrade() {
                this.toggle(true)
            }
        });
        let weak = Rc::downgrade(&this);
        this.entries.connect_clicked(move |_| {
            if let Some(this) = weak.upgrade() {
                this.latest()
            }
        });
        let weak = Rc::downgrade(&this);
        this.list.vadjustment().connect_value_changed(move |a| {
            let Some(this) = weak.upgrade() else { return };
            if this.restoring.get() {
                return;
            }
            let cursor = this.record.borrow().cursor();
            this.place.borrow_mut().scrolled(
                a.value().round() as i32,
                a.value() + a.page_size() >= a.upper() - 2.,
                cursor,
            );
            this.unseen();
        });
        let weak = Rc::downgrade(&this);
        this.main.vadjustment().connect_value_changed(move |a| {
            if let Some(this) = weak.upgrade()
                && !this.restoring.get()
                && !this.drawer.get()
            {
                this.place.borrow_mut().main_scroll = a.value().round() as i32;
            }
        });
        this
    }

    fn unseen(&self) {
        let n = self.place.borrow().unseen(self.record.borrow().cursor());
        self.entries.set_visible(n > 0);
        self.entries.set_label(&format!("{n} new"));
    }

    fn toggle(&self, open: bool) {
        self.drawer.set(open);
        self.main.set_visible(!open);
        self.rail.set_visible(open || !self.narrow.get());
        self.rail.set_hexpand(open);
        self.rail.set_width_request(if open { -1 } else { 304 });
        self.header.set_sensitive(!open);
        if open {
            self.focus("close-agents");
        } else {
            self.agents.grab_focus();
        }
    }

    fn focus(&self, name: &str) {
        fn find(w: &gtk::Widget, name: &str) -> bool {
            if w.widget_name() == name && w.is_visible() {
                return w.grab_focus();
            }
            let mut child = w.first_child();
            while let Some(c) = child {
                if find(&c, name) {
                    return true;
                }
                child = c.next_sibling();
            }
            false
        }
        if !name.is_empty() {
            find(self.root.upcast_ref(), name);
        }
    }

    fn show(self: &Rc<Self>, record: Record, reset: bool) {
        if reset {
            self.back.borrow_mut().clear();
            self.drawer.set(false);
            let page = if record.result(1, "review").is_some_and(|e| e.example.is_some()) {
                Page::Findings
            } else {
                Page::Activity
            };
            self.place.replace(Place::new(page, record.cursor()));
        }
        self.record.replace(record);
        self.render(None);
    }

    fn visit(self: &Rc<Self>, page: Page, origin: &str) {
        let mut old = self.place.borrow().clone();
        if old.page == page && !self.drawer.get() {
            return;
        }
        old.focus = origin.to_owned();
        let mut next = Place::new(page.clone(), self.record.borrow().cursor());
        let tab = matches!(page, Page::Activity | Page::Findings | Page::Tests | Page::Snapshots);
        if !tab {
            next.tab = old.tab.clone();
        }
        {
            let mut stack = self.back.borrow_mut();
            if stack.len() == 64 {
                stack.remove(0);
            }
            stack.push(old);
        }
        self.drawer.set(false);
        self.place.replace(next);
        self.render(Some(if tab { format!("{page:?}") } else { "back".into() }));
    }

    fn go_back(self: &Rc<Self>) {
        let old = self.back.borrow_mut().pop();
        if let Some(place) = old {
            let focus = place.focus.clone();
            self.place.replace(place);
            self.drawer.set(self.narrow.get() && focus.starts_with("rail-"));
            self.render(Some(focus));
        }
    }

    fn latest(self: &Rc<Self>) {
        let p = Place::new(Page::Activity, self.record.borrow().cursor());
        self.back.borrow_mut().clear();
        self.place.replace(p);
        self.drawer.set(false);
        self.render(Some("Activity".into()));
    }

    fn button(self: &Rc<Self>, name: &str, text: &str, page: Page) -> gtk::Button {
        let b = flat(text, "");
        b.set_widget_name(name);
        b.set_focus_on_click(true);
        let weak = Rc::downgrade(self);
        b.connect_clicked(move |b| {
            if let Some(this) = weak.upgrade() {
                this.visit(page.clone(), &b.widget_name());
            }
        });
        b
    }

    fn render(self: &Rc<Self>, focus: Option<String>) {
        let focus = focus.or_else(|| self.root.root()?.focus().map(|w| w.widget_name().to_string()));
        let record = self.record.borrow().clone();
        let place = self.place.borrow().clone();
        let generation = self.generation.get() + 1;
        self.generation.set(generation);
        self.restoring.set(true);
        let narrow = self.narrow.get();
        let compact = self.compact.get();
        let open = self.drawer.get();
        self.header.set_orientation(if compact { gtk::Orientation::Vertical } else { gtk::Orientation::Horizontal });
        self.header.set_sensitive(!open);
        self.agents.set_visible(narrow);
        self.source.set_wrap(compact);
        self.main.set_visible(!open);
        self.rail.set_visible(!narrow || open);
        self.rail.set_hexpand(open);
        self.rail.set_width_request(if open { -1 } else { 304 });
        for w in [self.entries.upcast_ref::<gtk::Widget>(), self.list.upcast_ref()] {
            if let Some(parent) = w.parent().and_downcast::<gtk::Box>() {
                parent.remove(w);
            }
        }
        let main = column(16);
        main.add_css_class("mc-main");
        self.main.set_child(Some(&main));
        self.project.set_text("Project / Run");
        self.run.set_text("");
        self.run.set_tooltip_text(None);
        let Some(v) = &record.view else {
            main.append(&label(record.status(), "title"));
            self.rail.set_child(gtk::Widget::NONE);
            self.agents.set_sensitive(false);
            self.restoring.set(false);
            return;
        };
        self.agents.set_sensitive(true);
        self.project.set_text(&format!("Project {}   /   Run", v.project));
        self.run.set_text(&v.run[..8]);
        self.run.set_tooltip_text(Some(&v.run));
        let layout = view::Layout { ui: self, record: &record, v, place: &place, compact };
        layout.overview(&main);
        let tabs = row(3);
        for (page, text) in [
            (Page::Activity, format!("Activity  {}", record.cursor())),
            (Page::Findings, format!("Findings  {}", v.findings.len())),
            (Page::Tests, format!("Tests  {}", v.history.iter().filter(|e| e.operation == "verify").count())),
            (Page::Snapshots, "Snapshot".to_string()),
        ] {
            let b = self.button(&format!("{page:?}"), &text, page.clone());
            if let Some(l) = b.child().and_downcast::<gtk::Label>() {
                l.set_wrap(true);
                l.set_justify(gtk::Justification::Center);
            }
            b.add_css_class("tab");
            if page == place.tab {
                b.add_css_class("chosen");
            }
            tabs.append(&b);
        }
        tabs.add_css_class("tabs");
        main.append(&tabs);
        let nav = row(6);
        let detail = place.page != place.tab;
        if !self.back.borrow().is_empty() {
            let b = crate::desk_list::dressed("left", "Back", "Back (Escape)");
            b.set_widget_name("back");
            let weak = Rc::downgrade(self);
            b.connect_clicked(move |_| {
                if let Some(this) = weak.upgrade() {
                    this.go_back()
                }
            });
            nav.append(&b);
        }
        let heading = label(&layout.heading(), "strong");
        heading.set_hexpand(true);
        nav.append(&heading);
        nav.append(&self.entries);
        self.unseen();
        if detail || place.page != Page::Activity {
            let b = crate::desk_list::dressed("down", "Latest", "Return to the latest activity");
            b.set_widget_name("latest");
            let weak = Rc::downgrade(self);
            b.connect_clicked(move |_| {
                if let Some(this) = weak.upgrade() {
                    this.latest()
                }
            });
            nav.append(&b);
        }
        main.append(&nav);
        let items = column(5);
        layout.evidence(&items);
        self.list.set_child(Some(&items));
        main.append(&self.list);

        let agents = column(12);
        agents.add_css_class("mc-agents");
        let head = row(8);
        let title = label("Agents", "section");
        title.set_hexpand(true);
        head.append(&title);
        if narrow {
            let close = picture("close", "Close Agents (Escape)");
            close.set_widget_name("close-agents");
            let weak = Rc::downgrade(self);
            close.connect_clicked(move |_| {
                if let Some(this) = weak.upgrade() {
                    this.toggle(false)
                }
            });
            head.append(&close);
        }
        agents.append(&head);
        layout.agents(&agents);
        self.rail.set_child(Some(&agents));

        // Wait for allocation before restoring the old viewport. Ignore stale
        // callbacks if the reader moved again during that allocation.
        let weak = Rc::downgrade(self);
        let restore_main = focus.as_deref() != Some("back");
        self.root.add_tick_callback(move |_, _| {
            let weak = weak.clone();
            let focus = focus.clone();
            let place = place.clone();
            glib::idle_add_local_once(move || {
                let Some(this) = weak.upgrade() else { return };
                if generation != this.generation.get() {
                    return;
                }
                if let Some(key) = focus {
                    this.focus(&key);
                }
                let a = this.list.vadjustment();
                a.set_value(if place.following { a.upper() - a.page_size() } else { f64::from(place.scroll) });
                if restore_main {
                    this.main.vadjustment().set_value(f64::from(place.main_scroll));
                }
                this.restoring.set(false);
            });
            glib::ControlFlow::Break
        });
    }
}

fn window(interactive: bool) -> (gtk::Window, gtk::Box, Rc<Mission>) {
    if !interactive {
        assert_eq!(std::env::var("MC_SCREEN").as_deref(), Ok("headless"), "use a private test display");
    }
    gtk::init().unwrap();
    let frame = column(0);
    frame.add_css_class("abel-outer");
    frame.add_css_class("abel-app");
    let window = gtk::Window::builder()
        .title("Offline Mission Control")
        .default_width(1240)
        .default_height(900)
        .decorated(interactive)
        .build();
    window.add_css_class("abel-app");
    let css = gtk::CssProvider::new();
    css.connect_parsing_error(|_, _, e| eprintln!("Style error {e}"));
    css.load_from_string(
        &["@define-color abel_accent #48e494;", crate::chat::CSS, crate::app_window::CSS, crate::desk_list::CSS, CSS]
            .concat(),
    );
    gtk::style_context_add_provider_for_display(&WidgetExt::display(&window), &css, 900);
    let ui = Mission::new();
    frame.append(&ui.root);
    if interactive {
        window.set_child(Some(&frame));
    } else {
        // Keep the frame at a known logical size even on a tiling compositor.
        let viewport = scroll();
        viewport.set_hscrollbar_policy(gtk::PolicyType::External);
        viewport.set_vscrollbar_policy(gtk::PolicyType::External);
        viewport.set_child(Some(&frame));
        viewport.set_halign(gtk::Align::Start);
        viewport.set_valign(gtk::Align::Start);
        viewport.set_size_request(1240, 900);
        window.set_child(Some(&viewport));
    }
    (window, frame, ui)
}
