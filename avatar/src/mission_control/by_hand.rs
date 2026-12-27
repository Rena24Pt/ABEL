//! No application, connection or timer. The interactive test exits on window close.
use super::*;
use crate::plan_view::by_hand::{button, save, texts, wait};
use std::path::PathBuf;

pub(super) fn pages(scoped: bool) -> Vec<state::View> {
    let source = if scoped { include_str!("scoped.jsonl") } else { include_str!("step.jsonl") };
    source.lines().map(|line| state::View::parse(line).expect("recorded View v1")).collect()
}

struct Host {
    window: gtk::Window,
    frame: gtk::Box,
    ui: Rc<Mission>,
    recordings: [Vec<state::View>; 2],
    scoped: Cell<bool>,
    index: Cell<usize>,
    choices: [gtk::Button; 2],
    next: gtk::Button,
    prev: gtk::Button,
    reset: gtk::Button,
    counter: gtk::Label,
}

impl Host {
    fn new(interactive: bool) -> Rc<Self> {
        Self::with_recordings(interactive, [pages(false), pages(true)])
    }

    fn with_recordings(interactive: bool, recordings: [Vec<state::View>; 2]) -> Rc<Self> {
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
            &[
                "@define-color abel_accent #48e494;",
                crate::chat::CSS,
                crate::app_window::CSS,
                crate::desk_list::CSS,
                CSS,
            ]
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
        let choices = [flat("Step", "Step-confirmed replay"), flat("Scoped", "Run-scoped replay")];
        let reset = picture("again", "Reset to the first recorded view");
        let prev = picture("left", "Previous recorded view");
        let next = crate::desk_list::dressed("right", "Next", "Next recorded view");
        next.set_focus_on_click(true);
        let counter = label("", "muted");
        counter.set_wrap(false);
        let simulation = label("Simulated guest", "muted");
        simulation.set_wrap(false);
        ui.tools.append(&simulation);
        for b in &choices {
            b.set_widget_name(&b.label().unwrap());
            b.add_css_class("policy");
            ui.tools.append(b);
        }
        ui.tools.append(&reset);
        ui.tools.append(&prev);
        ui.tools.append(&counter);
        ui.tools.append(&next);
        let host = Rc::new(Self {
            window,
            frame,
            ui,
            choices,
            prev,
            next,
            counter,
            reset,
            recordings,
            scoped: Cell::new(false),
            index: Cell::new(0),
        });
        for (i, b) in host.choices.iter().enumerate() {
            let weak = Rc::downgrade(&host);
            b.connect_clicked(move |_| {
                if let Some(h) = weak.upgrade() {
                    h.open(i == 1)
                }
            });
        }
        for (key, b, delta) in [("reset", &host.reset, 0), ("previous", &host.prev, -1), ("next", &host.next, 1)] {
            b.set_widget_name(key);
            let weak = Rc::downgrade(&host);
            b.connect_clicked(move |_| {
                if let Some(h) = weak.upgrade() {
                    let n = if delta == 0 { 0 } else { h.index.get().saturating_add_signed(delta) };
                    h.seek(n, delta <= 0);
                }
            });
        }
        host.open(false);
        host.window.present();
        host
    }

    fn open(&self, scoped: bool) {
        self.scoped.set(scoped);
        let pages = &self.recordings[usize::from(scoped)];
        let first = pages.iter().position(|v| v.history.iter().any(|e| e.example.is_some())).unwrap_or(0);
        self.seek(first, true);
    }

    fn seek(&self, n: usize, reset: bool) {
        let pages = &self.recordings[usize::from(self.scoped.get())];
        if n >= pages.len() {
            return;
        }
        let mut r = if reset { Record::default() } else { self.ui.record.borrow().clone() };
        let first = if reset { 0 } else { self.index.get() + 1 };
        for p in &pages[first..=n] {
            r.receive(p.clone()).expect("verified replay");
        }
        self.index.set(n);
        self.prev.set_sensitive(n > 0);
        self.next.set_sensitive(n + 1 < pages.len());
        self.counter.set_text(&format!("{} / {}", n + 1, pages.len()));
        for (i, b) in self.choices.iter().enumerate() {
            if i == usize::from(self.scoped.get()) {
                b.add_css_class("on");
            } else {
                b.remove_css_class("on");
            }
        }
        self.ui.show(r, reset);
    }

    fn resize(&self, w: i32) {
        self.window.child().unwrap().set_size_request(w, 900);
        wait(180);
        assert_eq!(self.frame.width(), w);
        assert_eq!(self.ui.project.layout().line_count(), 1);
        assert_eq!(self.ui.run.layout().line_count(), 1);
        let adj = self.ui.main.hadjustment();
        assert!(adj.upper() <= adj.page_size() + 1., "page overflow at {w}");
    }

    fn capture(&self, name: &str) {
        if let Some(folder) = std::env::var_os("MC_SHOTS") {
            let path = PathBuf::from(folder).join(format!("{name}.png"));
            assert!(!path.exists());
            save(&self.frame, path.to_str().unwrap());
        }
    }

    fn click(&self, name: &str) {
        button(self.frame.upcast_ref(), name).unwrap_or_else(|| panic!("Missing {name}")).emit_clicked();
        wait(100);
    }

    fn escape(&self) {
        assert!(
            self.ui.keys.emit_by_name::<bool>("key-pressed", &[&gdk::Key::Escape, &0u32, &gdk::ModifierType::empty()])
        );
        wait(100);
    }
}

#[test]
#[ignore = "interactive preview, close the window to finish"]
fn preview() {
    assert_eq!(std::env::var("MC_PREVIEW").as_deref(), Ok("1"), "launch this interactive preview explicitly");
    let host = Host::new(true);
    let context = glib::MainContext::default();
    while host.window.is_visible() {
        context.iteration(true);
    }
}

#[test]
#[ignore = "private display only, run alone"]
fn sizes() {
    let h = Host::new(false);
    wait(200);
    for (font, size) in [("Adwaita Sans 10", "normal"), ("Adwaita Sans 14", "large")] {
        gtk::Settings::default().unwrap().set_gtk_font_name(Some(font));
        h.resize(1240);
        h.capture(&format!("wide-{size}"));
        assert!(h.ui.rail.is_visible());
        h.resize(600);
        h.capture(&format!("narrow-{size}"));
        assert!(h.ui.agents.is_visible() && !h.ui.rail.is_visible());
        h.ui.agents.emit_activate();
        wait(350);
        assert!(h.ui.drawer.get() && h.ui.rail.is_visible());
        h.capture(&format!("agents-{size}"));
        assert_eq!(h.ui.root.root().unwrap().focus().unwrap().widget_name(), "close-agents");
        h.escape();
        // Check the window's keyboard target even on a headless output with no seat.
        assert!(h.ui.agents.is_focus());
    }
    h.window.close();
}

#[test]
#[ignore = "private display only, run alone"]
fn inspect() {
    let h = Host::new(false);
    wait(250);
    h.click("Open review");
    assert_eq!(h.ui.place.borrow().page, Page::Step(2));
    h.capture("review");
    let source = h.ui.record.borrow().snapshot(1).unwrap().to_string();
    h.click(&format!("Open snapshot  {}", &source[..8]));
    h.capture("snapshot");
    assert_eq!(h.ui.place.borrow().page, Page::Snapshot(source));
    h.escape();
    assert_eq!(h.ui.place.borrow().page, Page::Step(2));
    assert_eq!(h.ui.root.root().unwrap().focus().unwrap().widget_name(), "source-5");
    h.next.emit_clicked();
    wait(150);
    assert_eq!(h.ui.root.root().unwrap().focus().unwrap().widget_name(), "source-5");
    assert!(texts(h.frame.upcast_ref()).iter().any(|s| s.starts_with("Historical snapshot")));
    h.click("Follow Correction 2");
    let target = h.ui.record.borrow().snapshot(2).unwrap().to_string();
    h.click(&format!("Open revised snapshot  {}", &target[..8]));
    assert_eq!(h.ui.place.borrow().page, Page::Snapshot(target));
    h.click("Back");
    h.next.emit_clicked();
    h.next.emit_clicked();
    wait(150);
    h.click("Inspect Review 2");
    assert_eq!(h.ui.record.borrow().status(), "Awaiting acceptance");
    h.next.emit_clicked();
    wait(150);
    h.click("Inspect receipt");
    h.capture("acceptance");
    assert!(texts(h.frame.upcast_ref()).iter().any(|s| s == "Current owner receipt"));
    h.click("Latest");
    h.click("Independent reviewer");
    assert_eq!(h.ui.place.borrow().page, Page::Role(2));
    h.click("Back");
    h.click("Scoped");
    assert_eq!(h.ui.record.borrow().owner_count(), 2);
    h.capture("scoped");
    h.window.close();
}

#[test]
#[ignore = "private display only, run alone"]
fn activity() {
    let h = Host::new(false);
    wait(200);
    h.click("Activity  41");
    let a = h.ui.list.vadjustment();
    assert!(a.value() > 0.);
    a.set_value(40.);
    wait(100);
    // Choose a unique row using its exact event ID, even with repeated times.
    let id = h.ui.record.borrow().events[1].id.clone();
    h.ui.focus(&format!("event-{id}"));
    let target = h.ui.root.root().unwrap().focus().unwrap().downcast::<gtk::Button>().unwrap();
    assert_eq!(target.widget_name(), format!("event-{id}"));
    target.emit_activate();
    wait(350);
    assert_eq!(h.ui.place.borrow().page, Page::Event(id.clone()));
    h.escape();
    assert_eq!(h.ui.root.root().unwrap().focus().unwrap().widget_name(), format!("event-{id}"));
    assert!((a.value() - 40.).abs() < 1.);
    h.next.emit_clicked();
    wait(150);
    assert_eq!(h.ui.entries.label().as_deref(), Some("8 new"));
    assert!((a.value() - 40.).abs() < 1.);
    h.capture("unread");
    h.ui.entries.emit_clicked();
    wait(150);
    assert!(a.value() + a.page_size() >= a.upper() - 2.);
    h.window.close();
}

#[test]
#[ignore = "private display only, run alone"]
fn policies() {
    let h = Host::new(false);
    wait(200);
    for (policy, total) in [("Step", 7), ("Scoped", 3)] {
        h.click(policy);
        h.reset.emit_clicked();
        wait(100);
        assert_eq!(h.ui.record.borrow().cursor(), 1);
        assert!(!h.prev.is_sensitive());
        assert!(h.ui.back.borrow().is_empty());
        for _ in 1..=8 {
            h.next.emit_clicked();
            wait(80);
            assert!(!h.ui.record.borrow().accepted());
        }
        assert_eq!(h.ui.record.borrow().status(), "Awaiting acceptance");
        assert_eq!(h.ui.record.borrow().owner_count(), total - 1);
        h.next.emit_clicked();
        wait(100);
        assert!(!h.next.is_sensitive());
        assert!(h.ui.record.borrow().accepted());
        assert_eq!(h.ui.record.borrow().owner_count(), total);
        h.prev.emit_clicked();
        wait(100);
        assert!(!h.ui.record.borrow().accepted());
    }
    h.window.close();
}

#[test]
#[ignore = "private display only, run alone"]
fn partial() {
    let h = Host::new(false);
    wait(200);
    h.resize(600);
    let mut r = h.ui.record.borrow().clone();
    let has = |words: &str| texts(h.frame.upcast_ref()).iter().any(|s| s == words);
    h.ui.show(Record::default(), true);
    wait(100);
    assert!(has("No Run recorded"));
    assert!(!has("Negative input keeps the wrong sign"));
    r.disconnected = true;
    h.ui.show(r.clone(), true);
    wait(100);
    assert!(has("Disconnected · last known state"));
    r.disconnected = false;
    let v = r.view.as_mut().unwrap();
    v.stage = "held".into();
    v.hold = Some("x".repeat(64));
    v.evidence_current = false;
    h.ui.show(r, true);
    wait(150);
    assert!(has("On hold"));
    let adj = h.ui.main.hadjustment();
    assert!(adj.upper() <= adj.page_size() + 1.);
    h.window.close();
}

#[test]
#[ignore = "private display only, run alone"]
fn r1_final_evidence() {
    let h = Host::new(false);
    wait(200);
    let mut failures = Vec::new();
    for scoped in [false, true] {
        for fault in ["early", "exception", "incomplete"] {
            let mut input = pages(scoped);
            match fault {
                "early" => {
                    input[1].events[0].operation = "accept".into();
                    input[9].events[0].operation = "start".into();
                }
                "exception" => input[9].exception = true,
                _ => {
                    input.truncate(9);
                    let v = &mut input[8];
                    v.findings.iter_mut().find(|f| f.0 == "negative").unwrap().1 = "open".into();
                    v.history.iter_mut().find(|e| e.job == 8).unwrap().outcome = "incomplete".into();
                }
            }
            let mut r = Record::default();
            let mut rejected = false;
            for page in input {
                let old = r.clone();
                if r.receive(page).is_err() {
                    assert_eq!(r.events, old.events);
                    assert_eq!(r.view, old.view);
                    assert_eq!(r.snapshots, old.snapshots);
                    rejected = true;
                }
            }
            h.ui.show(r.clone(), true);
            h.click("Acceptance");
            let words = texts(h.frame.upcast_ref());
            // A refused final page can leave the prior, valid awaiting-owner view on screen.
            let positive = words
                .iter()
                .filter(|s| {
                    matches!(
                        s.as_str(),
                        "Accepted"
                            | "Accepted by owner"
                            | "Owner accepted this revision"
                            | "Current owner receipt"
                            | "Open accepted snapshot"
                    ) || fault == "incomplete"
                        && (s.contains("cleared both")
                            || s.contains("Clean review")
                            || s.as_str() == "Awaiting acceptance")
                })
                .collect::<Vec<_>>();
            if !rejected || r.accepted() || !positive.is_empty() {
                failures.push(format!("scoped={scoped} {fault}: {} {positive:?}", r.status()));
            }
        }

        let mut r = Record::default();
        for page in pages(scoped) {
            r.receive(page).unwrap();
        }
        for status in ["Accepted by owner", "Disconnected · last known state", "Audit pending", "Historical acceptance"]
        {
            r.disconnected = status.starts_with("Disconnected");
            let v = r.view.as_mut().unwrap();
            v.audit_pending = status == "Audit pending";
            if status == "Historical acceptance" {
                v.stage = "held".into();
                v.hold = Some("stale_candidate".into());
                v.acceptance_current = false;
                v.evidence_current = false;
            }
            h.ui.show(r.clone(), true);
            h.click("Acceptance");
            let words = texts(h.frame.upcast_ref());
            assert!(words.iter().any(|s| s == status));
            for claim in [
                "Accepted",
                "Owner accepted this revision",
                "Current owner receipt",
                "Open accepted snapshot",
                "Clean review",
            ] {
                assert_eq!(words.iter().any(|s| s == claim), status == "Accepted by owner", "{claim} in {status}");
            }
        }
    }
    h.window.close();
    assert!(failures.is_empty(), "{failures:?}");
}

fn event_row(h: &Host, event: &state::Event) -> gtk::Button {
    let name = format!("event-{}", event.id);
    let mut child = h.ui.list.child().unwrap().first_child().unwrap().first_child();
    while let Some(w) = child {
        if w.widget_name() == name {
            return w.downcast().unwrap();
        }
        child = w.next_sibling();
    }
    panic!("missing {name}");
}

#[test]
#[ignore = "private display only, run alone"]
fn r1_dispatches() {
    let h = Host::new(false);
    wait(200);
    let mut failures = Vec::new();
    for scoped in [false, true] {
        h.open(scoped);
        let r = h.ui.record.borrow().clone();
        h.click(&format!("Activity  {}", r.cursor()));
        if !scoped {
            h.capture("activity");
        }
        for (op, delivery, job) in [
            ("review", "Send review request", "Run review"),
            ("verify", "Send check request", "Run checks"),
            ("correct", "Send correction request", "Run correction"),
        ] {
            let run = r.events.iter().find(|e| e.operation == op && e.kind == "dispatch").unwrap();
            let send = r
                .events
                .iter()
                .find(|e| e.operation == "deliver" && e.kind == "dispatch" && e.effect == run.effect)
                .unwrap();
            assert_eq!(send.at, run.at);
            for (event, expected) in [(send, delivery), (run, job)] {
                let row = texts(event_row(&h, event).upcast_ref()).join(" ");
                if !row.contains(expected)
                    || !row.contains(&format!("#{}", event.sequence))
                    || !row.contains("dispatch")
                {
                    failures.push(format!("scoped={scoped} #{} {row}", event.sequence));
                }
            }
        }
        let run = r.events.iter().find(|e| e.operation == "review" && e.kind == "dispatch").unwrap();
        let send = r
            .events
            .iter()
            .find(|e| e.operation == "deliver" && e.kind == "dispatch" && e.effect == run.effect)
            .unwrap();
        let effect = send.effect.as_ref().unwrap();
        for event in [send, run] {
            event_row(&h, event).emit_clicked();
            wait(100);
            let details = texts(h.ui.list.upcast_ref());
            assert!(details.contains(&format!("Event #{}  {}", event.sequence, event.id)));
            assert!(details.contains(&format!("Effect  {effect}")));
            assert!(details.iter().any(|s| s.starts_with(&format!("dispatch  ·  {}  ·", event.operation))));
            h.escape();
        }
        let intents = texts(h.ui.rail.upcast_ref());
        assert_eq!(intents.iter().any(|s| s == "Review"), !scoped);
        if scoped {
            gtk::Settings::default().unwrap().set_gtk_font_name(Some("Adwaita Sans 14"));
            h.resize(600);
            // Bring the pair into the same frame at enlarged text.
            let a = h.ui.main.vadjustment();
            a.set_value(a.upper() - a.page_size());
            wait(100);
            h.capture("activity-narrow-large");
        }
        for missing in [true, false] {
            let mut changed = r.clone();
            if missing {
                changed.events.iter_mut().find(|e| e.id == run.id).unwrap().effect = None;
            } else {
                changed.events.iter_mut().find(|e| e.kind == "dispatch" && e.operation == "correct").unwrap().effect =
                    send.effect.clone();
            }
            h.ui.show(changed, false);
            wait(100);
            let row = texts(event_row(&h, send).upcast_ref()).join(" ");
            assert!(row.contains("Send request") && !row.contains("review"), "{row}");
        }
    }
    h.window.close();
    assert!(failures.is_empty(), "{failures:?}");
}

#[test]
#[ignore = "private display only, run alone"]
fn r1_correction_focus() {
    let h = Host::new(false);
    wait(200);
    let mut failures = Vec::new();
    for (width, font) in [(1240, "Adwaita Sans 10"), (600, "Adwaita Sans 14")] {
        gtk::Settings::default().unwrap().set_gtk_font_name(Some(font));
        h.resize(width);
        for (index, step, job) in [(6, 3, 6), (3, 1, 3)] {
            h.open(false);
            if index == 6 {
                h.next.emit_clicked();
            } else {
                h.seek(index, true);
            }
            wait(100);
            h.click(state::STEPS[step]);
            let key = format!("source-{job}");
            h.ui.focus(&key);
            wait(200);
            let target = || h.ui.root.root().unwrap().focus().unwrap();
            assert_eq!(target().widget_name(), key);
            let a = h.ui.main.vadjustment();
            let scroll = || (a.value().round(), h.ui.list.vadjustment().value().round());
            if width == 600 {
                // Exercise both an interior reading position and the bottom edge.
                a.set_value(if step == 1 { 100. } else { a.upper() - a.page_size() });
                wait(100);
                assert!(scroll().0 > 0.);
            }
            let before = scroll();
            h.capture(&format!("correction-{job}-{width}-before"));
            h.next.emit_clicked();
            wait(200);
            h.capture(&format!("correction-{job}-{width}-after"));
            assert_eq!(h.ui.place.borrow().page, Page::Step(step));
            if target().widget_name() != key {
                failures.push(format!("{width} {key} became {}", target().widget_name()));
                continue;
            }
            // A shorter notice can shrink the available scroll range.
            let expected = (before.0.min((a.upper() - a.page_size()).round()), before.1);
            assert_eq!(scroll(), expected);
            let input = h.ui.record.borrow().view.as_ref().unwrap().job(job).unwrap().snapshot.clone();
            let revised = h.ui.record.borrow().snapshot(step.div_ceil(2)).unwrap().to_string();
            let links = texts(h.ui.list.upcast_ref());
            assert!(links.contains(&format!("Open input snapshot  {}", &input[..8])));
            assert!(links.contains(&format!("Open revised snapshot  {}", &revised[..8])));
            target().downcast::<gtk::Button>().unwrap().emit_activate();
            wait(350);
            assert_eq!(h.ui.place.borrow().page, Page::Snapshot(input));
            h.escape();
            assert_eq!(target().widget_name(), key);
            assert_eq!(scroll(), expected);
            h.seek(index, true);
            h.click(state::STEPS[step]);
            assert!(h.next.grab_focus());
            h.next.emit_clicked();
            wait(150);
            assert!(h.next.is_focus());
        }
    }
    h.window.close();
    assert!(failures.is_empty(), "{failures:?}");
}

fn retry_review(job: usize, step: usize, outcome: &str) {
    let recordings = [false, true].map(|scoped| {
        let mut pages = tests::retry_pages(scoped, job);
        for page in &mut pages {
            page.history.reverse();
        }
        pages
    });
    let h = Host::with_recordings(false, recordings);
    wait(200);
    let focus = || h.ui.root.root().unwrap().focus().unwrap();
    let details = || texts(h.ui.list.upcast_ref()).join("\n");
    let title = state::STEPS[step];
    let milestone = || texts(button(h.frame.upcast_ref(), title).unwrap().upcast_ref());
    for (width, font) in [(1240, "Adwaita Sans 10"), (600, "Adwaita Sans 14")] {
        gtk::Settings::default().unwrap().set_gtk_font_name(Some(font));
        h.resize(width);
        for (scoped, policy) in [(false, "step"), (true, "scoped")] {
            let case = format!("{policy}-{job}-{width}");
            h.open(scoped);
            let input = &h.recordings[usize::from(scoped)];
            let interrupted = input.iter().position(|v| v.exception).unwrap();
            h.seek(interrupted, true);
            h.click(title);
            assert!(milestone().iter().any(|s| s == "Interrupted"));
            assert!(details().contains("Interrupted"));
            assert!(!details().contains(outcome));
            let key = format!("source-{job}");
            h.ui.focus(&key);
            wait(120);
            assert_eq!(focus().widget_name(), key);
            h.next.emit_clicked();
            wait(180);
            assert!(milestone().iter().any(|s| s == outcome), "{case} after retry");
            assert_eq!(focus().widget_name(), key);
            if job == 5 {
                assert!(texts(h.frame.upcast_ref()).iter().any(|s| s == "Review 1 found a sign error"));
                assert!(details().contains("-7 produced -14"));
                h.capture(&format!("{case}-changes"));
                h.seek(input.len() - 2, false);
                wait(160);
            }
            for accepted in [false, true] {
                if accepted {
                    h.next.emit_clicked();
                    wait(150);
                }
                assert_eq!(h.ui.record.borrow().accepted(), accepted);
                assert_eq!(h.ui.place.borrow().page, Page::Step(step));
                let a = h.ui.main.vadjustment();
                a.set_value(a.upper() - a.page_size());
                wait(100);
                h.capture(&format!("{case}-{}", if accepted { "accepted" } else { "pending" }));
                let rows = details();
                assert!(milestone().iter().any(|s| s == outcome), "{case} accepted={accepted}");
                assert!(rows.contains("Historical step"));
                assert!(rows.contains(if job == 5 { "Historical snapshot" } else { "Current snapshot" }));
                assert!(rows.find("Interrupted").unwrap() < rows.find(outcome).unwrap());
                for n in [job, job + 1] {
                    let evidence = input.last().unwrap().job(n).unwrap();
                    assert!(rows.contains(&format!("Job {n}")) && rows.contains(&evidence.id));
                    let source = format!("source-{n}");
                    h.ui.focus(&source);
                    assert_eq!(focus().widget_name(), source);
                    focus().downcast::<gtk::Button>().unwrap().emit_activate();
                    wait(350);
                    assert_eq!(h.ui.place.borrow().page, Page::Snapshot(evidence.snapshot.clone()));
                    let linked = details();
                    assert!(linked.find("Interrupted").unwrap() < linked.find(outcome).unwrap());
                    h.escape();
                    assert_eq!(focus().widget_name(), source);
                }
                h.click("Findings  2");
                h.click("Negative input keeps the wrong sign");
                let review = input.last().unwrap().job(if job == 5 { 6 } else { 5 }).unwrap();
                assert!(details().contains(&review.id) && details().contains("-7 produced -14"));
                h.click("Follow Correction 2");
                assert_eq!(h.ui.place.borrow().page, Page::Step(3));
                assert!(details().contains(&format!("Open input snapshot  {}", &review.snapshot[..8])));
                h.escape();
                assert_eq!(focus().widget_name(), "fix");
                h.escape();
                h.escape();
                assert_eq!(h.ui.place.borrow().page, Page::Step(step));
            }
            let rail = texts(h.ui.rail.upcast_ref()).join(" ");
            assert!(rail.contains(if scoped { "Owner intents  ·  4" } else { "Owner intents  ·  8" }));
            assert!(rail.contains("extra review decision"));
        }
    }
    h.window.close();
}

#[test]
#[ignore = "private display only, run alone"]
fn r2_first_review() {
    retry_review(5, 2, "Changes needed");
}

#[test]
#[ignore = "private display only, run alone"]
fn r2_final_review() {
    retry_review(8, 4, "Clean review");
}
