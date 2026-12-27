//! Native presentation of known public evidence. No interpretation of terminal text.
use super::{Mission, state::*};
use crate::icons::icon;
use gtk::prelude::*;
use gtk4 as gtk;
use std::rc::Rc;

pub fn column(gap: i32) -> gtk::Box {
    gtk::Box::new(gtk::Orientation::Vertical, gap)
}
pub fn row(gap: i32) -> gtk::Box {
    gtk::Box::new(gtk::Orientation::Horizontal, gap)
}
pub fn label(text: &str, class: &str) -> gtk::Label {
    let l = gtk::Label::new(Some(text));
    l.set_wrap(true);
    l.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    l.set_xalign(0.);
    for name in class.split_whitespace() {
        l.add_css_class(name);
    }
    l
}

fn clock(ms: u64) -> String {
    let t = ms / 1000;
    format!("{:02}:{:02}:{:02}", t / 3600 % 24, t / 60 % 60, t % 60)
}

fn actor(id: &str) -> &str {
    match id {
        OWNER => "Owner",
        "core" => "Core",
        _ => ROLES.iter().find(|r| r.0 == id).map_or(id, |r| r.1),
    }
}

fn action(op: &str) -> &str {
    match op {
        "create" => "Request Run",
        "start" => "Start with checks",
        "correct" => "Correction",
        "verify" => "Checks",
        "review" => "Review",
        "accept" => "Final acceptance",
        "observe" => "Worker observation",
        "capture" => "Snapshot capture",
        "deliver" => "Delivery",
        "settle" => "Settlement",
        "thread" => "Worker thread",
        "turn" => "Worker turn",
        "protect" => "Protect workspace",
        _ => op,
    }
}

fn outcome<'a>(record: &Record, e: &'a Evidence) -> (&'a str, &'static str) {
    match e.outcome.as_str() {
        "failed" => ("Checks failed", "bad"),
        "pass" => ("Checks passed", "good"),
        "revised" => ("Revised", "good"),
        "changes" => ("Changes needed", "bad"),
        "clean" if record.reviewed() => ("Clean review", "good"),
        "clean" => ("Review not current", "warn"),
        "incomplete" => ("Interrupted", "warn"),
        "late" => ("Late result", "warn"),
        _ => (&e.outcome, "muted"),
    }
}

pub struct Layout<'a> {
    pub ui: &'a Rc<Mission>,
    pub record: &'a Record,
    pub v: &'a View,
    pub place: &'a Place,
    pub compact: bool,
}

impl Layout<'_> {
    fn link(&self, key: &str, text: &str, page: Page) -> gtk::Button {
        let b = self.ui.button(key, text, page);
        b.add_css_class("link");
        b.set_halign(gtk::Align::Start);
        if let Some(l) = b.child().and_downcast::<gtk::Label>() {
            l.set_wrap(true);
            l.set_wrap_mode(gtk::pango::WrapMode::WordChar);
        }
        b
    }

    pub fn overview(&self, main: &gtk::Box) {
        let v = self.v;
        let summary = column(8);
        let head = if self.compact { column(4) } else { row(12) };
        let title = label("Fix signed input handling", "title");
        title.set_hexpand(true);
        head.append(&title);
        let status = self.record.status();
        head.append(&label(status, if status == "Accepted by owner" { "good strong" } else { "warn strong" }));
        summary.append(&head);
        let policy = if v.policy == "step" { "Step-confirmed" } else { "Run-scoped" };
        let b = &v.budget;
        let revision = v.revision.as_ref().map_or("unavailable", |r| &r[..10]);
        let line = row(8);
        let meta = label(&format!("{policy}    ·    Corrections  {}/2    ·    Revision", b.corrections), "muted");
        line.append(&meta);
        line.append(&label(revision, "mono"));
        summary.append(&line);
        let limits = row(5);
        let sep = if self.compact { "\n" } else { "    ·    " };
        let text = format!(
            "Active left  {}    ·    Owner wait left  {}{sep}Deadline  day {}  {} UTC",
            clock(b.active_left_ms),
            clock(b.wait_left_ms),
            b.deadline / 86_400_000 + 1,
            clock(b.deadline)
        );
        let times = label(&text, "muted");
        times.set_hexpand(true);
        let info = self.ui.button("budget", "", Page::Budget);
        info.set_child(Some(&icon("info", 16)));
        info.set_tooltip_text(Some("How the 90-minute active allowance works"));
        info.update_property(&[gtk::accessible::Property::Label("Explain time allowances")]);
        limits.append(&info);
        limits.append(&times);
        summary.append(&limits);
        main.append(&summary);

        let progress = column(8);
        progress.append(&label("Run progress", "section"));
        let grid = gtk::Grid::builder().column_homogeneous(true).row_spacing(4).build();
        let cols = if self.compact { 3 } else { 6 };
        for (i, name) in STEPS.iter().enumerate() {
            let current = self.record.complete() && v.current_step() == Some(i) && (i != 5 || self.record.reviewed());
            let selected = self.place.page == Page::Step(i);
            let jobs = self.record.step_jobs(i);
            let (result, tone) = if i == 5 && v.acceptance.is_some() {
                if self.record.accepted() {
                    ("Accepted", "good")
                } else if v.acceptance_current || v.checkout_busy() {
                    ("Unverified", "warn")
                } else {
                    ("Historical", "warn")
                }
            } else if let Some(e) = Record::supported_result(&jobs) {
                outcome(self.record, e)
            } else if !jobs.is_empty() {
                ("Review unclear", "warn")
            } else if current && v.decision.is_some() {
                ("Awaiting owner", "warn")
            } else if current {
                ("Ready", "good")
            } else {
                ("No result", "muted")
            };
            let button = self.ui.button(&format!("step-{i}"), "", Page::Step(i));
            button.add_css_class("milestone");
            if selected {
                button.add_css_class("selected");
            }
            let cell = column(5);
            let track = row(0);
            let symbol = ["file", "pen", "search", "again", "shield", "check"][i];
            for side in 0..2 {
                let rule = gtk::Separator::new(gtk::Orientation::Horizontal);
                rule.set_valign(gtk::Align::Center);
                rule.set_hexpand(true);
                if (side == 0 && i % cols == 0) || (side == 1 && i % cols == cols - 1) {
                    rule.set_opacity(0.);
                }
                track.append(&rule);
                if side == 0 {
                    let mark = row(0);
                    mark.add_css_class("mark");
                    mark.add_css_class(if current { "current" } else { tone });
                    mark.append(&icon(symbol, 18));
                    track.append(&mark);
                }
            }
            cell.append(&track);
            for (s, style) in [(*name, "strong"), (result, tone)] {
                let l = label(s, style);
                l.set_xalign(0.5);
                l.set_justify(gtk::Justification::Center);
                cell.append(&l);
            }
            if current {
                let l = label("Current", "good small");
                l.set_xalign(0.5);
                cell.append(&l);
            }
            button.set_child(Some(&cell));
            button.set_valign(gtk::Align::Start);
            button.update_property(&[gtk::accessible::Property::Label(&format!(
                "{name}, {result}{}{}",
                if current { ", current" } else { "" },
                if selected { ", selected" } else { "" }
            ))]);
            grid.attach(&button, (i % cols) as i32, (i / cols) as i32, 1, 1);
        }
        progress.append(&grid);
        main.append(&progress);

        let callout = if self.compact { column(10) } else { row(16) };
        callout.add_css_class("notice");
        let (heading, explanation, caption, page) = self.notice();
        let words = column(5);
        words.set_hexpand(true);
        words.append(&label(heading, "section"));
        words.append(&label(&explanation, "muted"));
        callout.append(&words);
        let (caption, page) = if self.place.page == page {
            if let Some(key) = &v.snapshot
                && page != Page::Snapshot(key.clone())
            {
                ("Inspect snapshot", Page::Snapshot(key.clone()))
            } else if page == Page::Owners {
                ("Inspect activity", Page::Activity)
            } else {
                ("Owner intents", Page::Owners)
            }
        } else {
            (caption, page)
        };
        let inspect = self.ui.button("inspect", caption, page);
        inspect.add_css_class("inspect");
        inspect.set_valign(gtk::Align::Center);
        inspect.set_halign(gtk::Align::Start);
        callout.append(&inspect);
        main.append(&callout);
    }

    fn notice(&self) -> (&'static str, String, &'static str, Page) {
        let v = self.v;
        if !self.record.complete() {
            return (
                "Activity unavailable",
                format!(
                    "Last verified event {}. Resume from that cursor before relying on this view.",
                    self.record.cursor()
                ),
                "Inspect activity",
                Page::Activity,
            );
        }
        if v.cancelled || v.stage == "cancelling" {
            return (
                "Cancellation recorded",
                if v.stage == "cancelled" && v.cancelled {
                    "The shutdown fence is complete."
                } else {
                    "Work may still be running. Shutdown has not been confirmed."
                }
                .into(),
                "Inspect activity",
                Page::Activity,
            );
        }
        if v.audit_pending {
            return (
                "Audit pending",
                "The audit export is outstanding. Check the last recorded actions.".into(),
                "Inspect activity",
                Page::Activity,
            );
        }
        if v.checkout_busy() {
            return (
                "Checkout busy",
                "The pilot cannot verify this revision while the checkout is locked. Refresh after release.".into(),
                "Inspect activity",
                Page::Activity,
            );
        }
        if v.exception && v.history.iter().any(|e| e.outcome == "incomplete") {
            return (
                "Review interrupted",
                "The partial result cannot clear a finding. A fresh review needs a separate owner decision.".into(),
                "Inspect activity",
                Page::Role(2),
            );
        }
        if v.hold.is_some() || v.exception || v.stage == "held" || v.acceptance.is_some() && !v.acceptance_current {
            let reason = v.hold.as_deref().unwrap_or(if v.exception {
                "Interrupted work requires a separate decision"
            } else {
                "Unknown reason"
            });
            return (
                "Run needs inspection",
                format!("{}. Previous results remain in history.", reason.replace('_', " ")),
                "Inspect activity",
                Page::Activity,
            );
        }
        if v.snapshot.is_some() && !v.evidence_current {
            return (
                "Evidence is stale",
                "Earlier results cannot establish the state of this candidate.".into(),
                "Inspect history",
                Page::Snapshots,
            );
        }
        if self.record.missing_history() {
            return (
                "Evidence is incomplete",
                "A result or its snapshot is unavailable. Inspect the records that remain.".into(),
                "Inspect history",
                Page::Activity,
            );
        }
        let negative = self.record.result(1, "review").is_some_and(|e| e.example.is_some());
        match v.stage.as_str() {
            "requested" => (
                "Start decision required",
                "The owner decides whether to start the worker and fixed checks.".into(),
                "Inspect request",
                Page::Owners,
            ),
            "correct" if negative => (
                "Review 1 found a sign error",
                format!(
                    "Doubling -7 kept its sign and gave -14. Twice its magnitude is 14. {}",
                    if v.decision.is_some() {
                        "Correction 2 needs owner approval."
                    } else {
                        "The scoped grant covers Correction 2."
                    }
                ),
                "Open review",
                Page::Step(2),
            ),
            "correct" => (
                "The magnitude check failed",
                "The initial candidate needs a correction before review.".into(),
                "Inspect checks",
                Page::Tests,
            ),
            "verify" => (
                "Checks are next",
                "This candidate needs fresh verification before independent review.".into(),
                "Inspect snapshot",
                Page::Snapshots,
            ),
            "review" if v.checks.as_deref() == Some("pass") => (
                "Checks passed",
                if negative {
                    "The reviewer still needs to confirm the negative-input fix."
                } else {
                    "Independent review is still required."
                }
                .into(),
                "Inspect tests",
                Page::Tests,
            ),
            "awaiting_owner" if self.record.reviewed() => (
                "Final decision required",
                "Review 2 cleared both findings. Only the owner can accept this revision.".into(),
                "Open review",
                Page::Step(4),
            ),
            "accepted" if self.record.accepted() => (
                "Owner accepted this revision",
                "The final receipt applies to the recorded snapshot only.".into(),
                "Inspect receipt",
                Page::Step(5),
            ),
            _ => (
                "Check the recorded state",
                format!("Stage {}. No further outcome is confirmed.", v.stage),
                "Inspect activity",
                Page::Activity,
            ),
        }
    }

    pub fn agents(&self, rail: &gtk::Box) {
        rail.append(&label("Assignments only. Process status is unavailable.", "muted"));
        for (i, (id, name, symbol)) in ROLES.iter().enumerate() {
            let button = self.ui.button(&format!("rail-role-{i}"), "", Page::Role(i));
            button.add_css_class("role");
            if self.place.page == Page::Role(i) {
                button.add_css_class("on");
            }
            let face = row(10);
            face.append(&icon(symbol, 20));
            let words = column(5);
            words.set_hexpand(true);
            words.append(&label(name, "strong"));
            let last = self.v.history.iter().filter(|e| e.actor == *id).max_by_key(|e| e.job);
            if self.v.actor.as_deref() == Some(*id) {
                words.append(&label(&format!("Assigned · {}", action(&self.v.stage)), "good"));
            }
            if let Some(e) = last {
                let (s, c) = outcome(self.record, e);
                words.append(&label(&format!("Job {}  ·  {s}", e.job), c));
            } else if let Some(e) = self.record.events.iter().rev().find(|e| e.actor == *id) {
                words.append(&label(&format!("{}  ·  {}", action(&e.operation), e.kind), "muted"));
            } else {
                words.append(&label("No action recorded", "muted"));
            }
            face.append(&words);
            face.append(&icon("right", 16));
            button.set_child(Some(&face));
            rail.append(&button);
        }
        rail.append(&gtk::Separator::new(gtk::Orientation::Horizontal));
        let n = self.record.owner_count();
        let owners = self.link("rail-owners", &format!("Owner intents  ·  {n}"), Page::Owners);
        rail.append(&owners);
        let extra_review =
            self.record.events.iter().any(|e| {
                e.actor == OWNER && e.kind == "decision" && e.exception && self.record.operation(e) == "review"
            });
        let policy = if extra_review && self.v.policy == "step" {
            "Step-confirmed usually takes seven owner intents. This Run includes an extra review decision."
        } else if extra_review {
            "Run-scoped usually takes three owner intents. This Run includes an extra review decision."
        } else if self.v.policy == "step" {
            "Step-confirmed records seven owner intents, including each correction and review."
        } else {
            "Run-scoped records three owner intents. The grant covers eligible follow-ups."
        };
        rail.append(&label(policy, "muted"));
        for event in self.record.events.iter().filter(|e| e.actor == OWNER) {
            let item = row(8);
            item.append(&label(&format!("#{:02}", event.sequence), "mono muted"));
            item.append(&label(action(self.record.operation(event)), ""));
            rail.append(&item);
        }
        if self.v.acceptance.is_none() && !self.v.cancelled && self.v.stage != "closed" {
            rail.append(&label("Final acceptance pending", "warn"));
        }
    }

    pub fn heading(&self) -> String {
        match &self.place.page {
            Page::Activity => "Run activity · UTC".into(),
            Page::Findings => "Recorded findings".into(),
            Page::Tests => "Check results".into(),
            Page::Snapshots => "Candidate snapshots".into(),
            Page::Owners => "Owner intents".into(),
            Page::Budget => "Time allowances".into(),
            Page::Step(i) => STEPS[*i].into(),
            Page::Role(i) => format!("{} · public activity", ROLES[*i].1),
            Page::Snapshot(_) => "Snapshot evidence".into(),
            Page::Finding(id) => format!("Finding · {id}"),
            Page::Job(n) => format!("Job {n}"),
            Page::Event(_) => "Event evidence".into(),
        }
    }

    fn event_action<'a>(&'a self, e: &'a Event) -> &'a str {
        let target = self.record.operation(e);
        if e.kind != "dispatch" {
            return action(target);
        }
        match e.operation.as_str() {
            "deliver" => match target {
                "review" => "Send review request",
                "verify" => "Send check request",
                "correct" => "Send correction request",
                _ => "Send request",
            },
            "review" => "Run review",
            "verify" => "Run checks",
            "correct" => "Run correction",
            _ => action(target),
        }
    }

    fn event(&self, list: &gtk::Box, e: &Event) {
        let button = self.ui.button(&format!("event-{}", e.id), "", Page::Event(e.id.clone()));
        button.add_css_class("record");
        let face = row(10);
        face.append(&label(&format!("#{}", e.sequence), "mono muted"));
        face.append(&label(&clock(e.at), "mono muted"));
        let words = label(&format!("{}   ·   {}", actor(&e.actor), self.event_action(e)), "");
        words.set_hexpand(true);
        face.append(&words);
        let kind = if e.exception {
            "Exception"
        } else if e.operation == "deliver" && e.kind == "outcome" {
            "Delivery outcome"
        } else {
            &e.kind
        };
        face.append(&label(kind, "muted"));
        face.append(&icon("right", 14));
        button.set_child(Some(&face));
        list.append(&button);
    }

    fn job_link(&self, list: &gtk::Box, e: &Evidence) {
        let button = self.ui.button(&format!("job-{}", e.job), "", Page::Job(e.job));
        button.add_css_class("record");
        let face = row(10);
        let title = label(&format!("Job {}   ·   {}", e.job, actor(&e.actor)), "strong");
        title.set_hexpand(true);
        face.append(&title);
        face.append(&label(&e.snapshot[..8], "mono muted"));
        let (text, tone) = outcome(self.record, e);
        face.append(&label(text, tone));
        face.append(&icon("right", 14));
        button.set_child(Some(&face));
        list.append(&button);
    }

    fn provenance(&self, list: &gtk::Box, key: &str) {
        let current = self.record.complete() && self.v.snapshot.as_deref() == Some(key) && self.v.evidence_current;
        list.append(&label(
            if current { "Current snapshot" } else { "Historical snapshot · not current evidence" },
            if current { "good" } else { "warn" },
        ));
    }

    fn job(&self, list: &gtk::Box, e: &Evidence) {
        self.provenance(list, &e.snapshot);
        let (text, tone) = outcome(self.record, e);
        list.append(&label(&format!("{}   ·   Job {}   ·   {text}", actor(&e.actor), e.job), tone));
        if let Some([x, got, want]) = e.example {
            list.append(&label(&format!("Signed input {x} produced {got}. Expected {want} from twice the magnitude. This is a static review example, outside the two assertions."),""));
        }
        list.append(&label(&format!("Evidence  {}", e.id), "mono muted"));
        let source = if e.operation == "correct" { "Open input snapshot" } else { "Open snapshot" };
        let b = self.link(
            &format!("source-{}", e.job),
            &format!("{source}  {}", &e.snapshot[..8]),
            Page::Snapshot(e.snapshot.clone()),
        );
        if e.operation == "review" {
            b.update_property(&[gtk::accessible::Property::Label(&format!(
                "Open input snapshot {} for job {}",
                e.snapshot, e.job
            ))]);
        }
        list.append(&b);
        if e.example.is_some()
            && self.record.result(1, "review") == Some(e)
            && self.record.result(1, "correct").is_some_and(|job| job.snapshot == e.snapshot)
        {
            list.append(&self.link("fix", "Follow Correction 2", Page::Step(3)));
        }
    }

    pub fn evidence(&self, list: &gtk::Box) {
        let v = self.v;
        match &self.place.page {
            Page::Activity | Page::Owners | Page::Role(_) => {
                let filter = match self.place.page {
                    Page::Role(i) => Some(ROLES[i].0),
                    Page::Owners => Some(OWNER),
                    _ => None,
                };
                for e in &self.record.events {
                    if filter.is_none_or(|id| e.actor == id) {
                        self.event(list, e);
                    }
                }
                if let Page::Role(i) = self.place.page {
                    for e in v.ordered_jobs() {
                        if e.actor == ROLES[i].0 {
                            self.job_link(list, e);
                        }
                    }
                }
            }
            Page::Tests => {
                for e in &v.history {
                    if e.operation == "verify" {
                        self.job_link(list, e);
                    }
                }
            }
            Page::Findings => {
                for (id, state) in v.findings.iter().rev() {
                    let b = self.ui.button(&format!("finding-{id}"), "", Page::Finding(id.clone()));
                    b.add_css_class("record");
                    let face = row(12);
                    let fixed = state == "fixed";
                    face.append(&icon(if fixed { "check" } else { "waiting" }, 18));
                    let text = match id.as_str() {
                        "negative" => "Negative input keeps the wrong sign",
                        "magnitude" => "Positive input was not doubled",
                        _ => id,
                    };
                    let description = label(text, "strong");
                    description.set_hexpand(true);
                    face.append(&description);
                    face.append(&label(state, if fixed { "good" } else { "bad" }));
                    face.append(&icon("right", 16));
                    b.set_child(Some(&face));
                    list.append(&b);
                }
            }
            Page::Finding(key) => {
                if let Some((_, state)) = v.findings.iter().find(|f| f.0 == *key) {
                    list.append(&label(&format!("Latest disposition · {state}"), "strong"));
                }
                // The two fixed D templates, checked against the recording.
                let source = match key.as_str() {
                    "negative" => self.record.result(1, "review").filter(|e| e.example.is_some()),
                    "magnitude" => self.record.result(0, "verify").filter(|e| e.outcome == "failed"),
                    _ => None,
                };
                if let Some(e) = source {
                    self.job(list, e);
                } else {
                    list.append(&label("No linked evidence available.", "muted"));
                }
            }
            Page::Snapshots => {
                for (i, slot) in self.record.snapshots.iter().enumerate() {
                    if let Some((id, _)) = slot {
                        let current = if self.record.complete() && v.evidence_current && v.snapshot.as_ref() == Some(id)
                        {
                            "Current"
                        } else {
                            "Historical"
                        };
                        let b = self.link(
                            &format!("snapshot-{i}"),
                            &format!("{}   ·   {}   ·   {current}", STEPS[[0, 1, 3][i]], &id[..10]),
                            Page::Snapshot(id.clone()),
                        );
                        list.append(&b);
                    }
                }
            }
            Page::Snapshot(id) => {
                self.provenance(list, id);
                list.append(&label(&format!("Snapshot  {id}"), "mono"));
                if let Some((_, Some(tree))) = self.record.snapshots.iter().flatten().find(|s| s.0 == *id) {
                    list.append(&label(&format!("Revision  {tree}"), "mono muted"));
                }
                list.append(&label("Linked jobs use this snapshot as input. View v1 has no file diff.", "muted"));
                for e in v.ordered_jobs() {
                    if e.snapshot == *id {
                        self.job_link(list, e);
                    }
                }
            }
            Page::Step(5) => {
                if let Some(id) = &v.acceptance {
                    list.append(&label(
                        if self.record.accepted() {
                            "Current owner receipt"
                        } else if v.acceptance_current || v.checkout_busy() {
                            "Receipt recorded · current status unverified"
                        } else {
                            "Historical receipt · no current acceptance"
                        },
                        "strong",
                    ));
                    list.append(&label(id, "mono"));
                    if self.record.accepted()
                        && let Some(key) = &v.snapshot
                    {
                        list.append(&self.link(
                            "accepted-snapshot",
                            "Open accepted snapshot",
                            Page::Snapshot(key.clone()),
                        ));
                    }
                } else {
                    list.append(&label("No acceptance recorded. A passing check cannot accept a Run.", "muted"));
                }
            }
            Page::Step(i) => {
                let jobs = self.record.step_jobs(*i);
                if v.current_step().is_some_and(|current| current > *i) {
                    list.append(&label("Historical step", "warn"));
                }
                // Keep the correction and its input link in place when the
                // revised candidate's check arrives.
                for (index, e) in jobs.iter().filter(|e| e.operation == "correct" || !matches!(*i, 1 | 3)).enumerate() {
                    if index > 0 {
                        list.append(&gtk::Separator::new(gtk::Orientation::Horizontal));
                    }
                    self.job(list, e);
                }
                if matches!(*i, 1 | 3) {
                    let n = if *i == 1 { 1 } else { 2 };
                    if let Some(key) = self.record.snapshot(n) {
                        list.append(&self.link(
                            "revised-snapshot",
                            &format!("Open revised snapshot  {}", &key[..8]),
                            Page::Snapshot(key.into()),
                        ));
                    }
                    for e in jobs.iter().filter(|e| e.operation == "verify") {
                        self.job_link(list, e);
                    }
                }
                if *i == 3 && self.record.result(2, "review").is_some() {
                    list.append(&self.link("review-fix", "Inspect Review 2", Page::Step(4)));
                }
            }
            Page::Event(id) => {
                if let Some(e) = self.record.events.iter().find(|e| e.id == *id) {
                    list.append(&label(
                        &format!(
                            "{}   ·   {} UTC   ·   {}",
                            if e.sequence < v.version { "Historical event" } else { "Latest event" },
                            clock(e.at),
                            actor(&e.actor)
                        ),
                        "strong",
                    ));
                    list.append(&label(&format!("{}  ·  {}  ·  {}", e.kind, e.operation, self.event_action(e)), ""));
                    list.append(&label(&format!("Event #{}  {}", e.sequence, e.id), "mono muted"));
                    if e.kind == "outcome" {
                        list.append(&label(
                            "View v1 records this outcome event without its result or job ID.",
                            "muted",
                        ));
                    }
                    if let Some(effect) = &e.effect {
                        list.append(&label(&format!("Effect  {effect}"), "mono muted"));
                        for related in &self.record.events {
                            if related.id != e.id && related.effect == e.effect {
                                self.event(list, related);
                            }
                        }
                    }
                }
            }
            Page::Job(n) => {
                if let Some(e) = v.job(*n) {
                    self.job(list, e);
                }
            }
            Page::Budget => {
                list.append(&label("The Run has 90 active minutes across the worker, checks, corrections and reviews. Each attempt has a 15-minute limit. Time keeps counting while shutdown is uncertain.",""));
                list.append(&label("Owner wait has a separate eight-hour allowance. The deadline is the earlier of the active attempt limit and the 24-hour Run expiry. Times reflect the pilot clock.","muted"));
            }
        }
        if list.first_child().is_none() {
            list.append(&label("No public evidence available.", "muted"));
        }
    }
}
