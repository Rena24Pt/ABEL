//! The Plan tab: a project's objectives, the one that is chosen, the form to edit one, and the brain's proposal.
//! It asks for the plan when the tab opens and when the stamp in `desk` moves, never on a clock. Nothing in it takes
//! the focus from a terminal: only a click here moves it.

use std::collections::HashMap;
use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};

use gtk::prelude::*;
use gtk4 as gtk;

use crate::agent_card::{text_of, writing};
use crate::desk::{Ask, Desk, Offered, Project, State};
use crate::desk_list::{dressed, flat, picture};
use crate::icons::icon;
use crate::lines_view::LinesView;
use crate::menu;
use crate::plan::{self, agent_choices, mark, rows, says, steps, whom, Edit, Mark, Objective, Plan, Scope, Status, Step};
use crate::sheet::label;

const MAX_INSTRUCTIONS: usize = 4000; // objectives.py: MAX_WANTS

fn instruction_status(text: &str) -> (String, bool) {
    use gtk::glib::{Unichar, UnicodeType::*};

    let count = text.chars().count();
    let mut status = format!("{count} / {MAX_INSTRUCTIONS} characters");
    // Match the core's str.isprintable(), with newlines allowed between paragraphs.
    let invalid = text.chars().find(|&c| {
        c != '\n' && c != ' ' && matches!(c.unicode_type(),
            Control | Format | Unassigned | PrivateUse | Surrogate | LineSeparator | ParagraphSeparator | SpaceSeparator)
    });
    if let Some(c) = invalid {
        status.push_str(&format!(" · Invalid character U+{:04X}", c as u32));
    }
    if count > MAX_INSTRUCTIONS {
        status.push_str(&format!(" · {} over the limit", count - MAX_INSTRUCTIONS));
    }
    (status, invalid.is_none() && count <= MAX_INSTRUCTIONS)
}

fn instruction_editor() -> (gtk::Box, gtk::TextView) {
    let (place, view) = writing("Plan instructions", 90);
    place.set_vexpand(false);
    let buffer = view.buffer();
    buffer.connect_insert_text(|buffer, at, text| {
        if text.contains(['\r', '\t']) {
            buffer.stop_signal_emission_by_name("insert-text");
            buffer.insert(at, &text.replace("\r\n", "\n").replace('\r', "\n").replace('\t', " "));
        }
    });
    let counter = label(&instruction_status("").0, "abel-plan-small");
    view.update_relation(&[gtk::accessible::Relation::DescribedBy(&[counter.upcast_ref()])]);
    place.append(&counter);
    buffer.connect_changed(move |buffer| {
        let (status, valid) = instruction_status(&text_of(buffer));
        counter.set_text(&status);
        counter.set_css_classes(&[if valid { "abel-plan-small" } else { "abel-plan-problem" }]);
    });
    (place, view)
}

fn instruction_preview(text: &str) -> String {
    // Pango limits lines per paragraph. Only the preview may lose paragraph breaks.
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Under this width the chosen objective takes the list's place, with a way back.
pub const NARROW: i32 = 760;
/// The chosen objective's place beside the lines.
const PANEL: i32 = 380;
/// Under this the chosen objective goes under the lines, not beside them: the map keeps at least 560 px.
const SIDE: i32 = PANEL + 580;
const KINDS: [&str; 5] = ["build", "fix", "review", "research", "write"];

pub const CSS: &str = "
.abel-plan { padding: 14px 20px; }
.abel-plan-list { min-width: 300px; }
.abel-plan button.abel-plan-row { padding: 5px 10px; min-height: 28px; border-radius: 8px; }
.abel-plan button.abel-plan-row.on { background-color: rgba(255,255,255,0.07); }
.abel-outer label.abel-plan-key { color: #9aa1ad; font-size: 12.5px; font-feature-settings: 'tnum'; }
.abel-plan dropdown > button { background-image: none; background-color: #171b23; color: #eceff4; border: none; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); min-height: 32px; }
.abel-plan dropdown label { color: #eceff4; }
.abel-plan checkbutton check { background-image: none; -gtk-icon-source: none; background-color: #171b23; border: 1px solid rgba(255,255,255,0.28); border-radius: 5px; min-width: 16px; min-height: 16px; color: #04140a; }
.abel-plan checkbutton check:checked { background-color: @abel_accent; border-color: @abel_accent; -gtk-icon-source: -gtk-icontheme('object-select-symbolic'); }
.abel-plan checkbutton { color: #d5dae3; padding: 3px 0; }
.abel-outer label.abel-plan-who { color: #b4bac6; font-size: 12px; }
.abel-outer label.abel-plan-head { font-size: 16px; font-weight: 600; }
.abel-outer label.abel-plan-small { color: #b4bac6; font-size: 12.5px; }
.abel-outer label.abel-plan-problem { color: #ff8a80; }
.abel-plan-one { padding: 4px 6px 12px 22px; }
.abel-plan .abel-icon.needs, .abel-outer label.abel-plan-who.needs { color: #f0bd6a; }
.abel-plan .abel-icon.check { color: @abel_accent; }
.abel-plan-note { background-color: rgba(255,255,255,0.05); border-radius: 9px; padding: 8px 12px; }
.abel-plan entry { background-color: #171b23; color: #eceff4; border: none; border-radius: 9px; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.09); min-height: 32px; padding: 0 10px; }
";

/// What is typed in the form.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Fields {
    pub title: String,
    pub goal: String,
    /// One a line.
    pub checks: String,
    pub kind: String,
    pub agent: String,
    pub parent: String,
    pub needs: Vec<String>,
}

/// The form's text as the core takes it; or why it is not sent.
pub fn form_ask(scope: Scope, key: &str, fields: &Fields) -> Result<Ask, String> {
    let title = fields.title.trim();
    if title.is_empty() {
        return Err("An objective needs a title.".into());
    }
    let checks: Vec<String> = fields.checks.lines().map(str::trim).filter(|line| !line.is_empty()).map(str::to_string).collect();
    if checks.is_empty() {
        return Err("Write at least one check you can make yourself, one a line.".into());
    }
    if checks.len() > 6 {
        return Err("At most six checks: what is more belongs to another objective.".into());
    }
    let kind = if fields.kind.is_empty() { "build" } else { fields.kind.as_str() };
    let objective = Edit { key: key.into(), title: title.into(), goal: fields.goal.trim().into(), done_when: checks, needs: fields.needs.clone(),
                           parent: fields.parent.clone(), kind: kind.into(), agent: fields.agent.trim().into() }; // fmt: skip
    Ok(Ask::ObjectiveSave { scope, objective })
}

/// After `dropped` went: the one below it in the list, else the one above, else none.
pub fn after_drop(before: &Plan, dropped: &str, after: &Plan) -> Option<String> {
    let order: Vec<&str> = rows(before).into_iter().map(|(n, _)| before.objectives[n].key.as_str()).collect();
    let at = order.iter().position(|key| *key == dropped)?;
    let left = |key: &&&str| after.objective(key).is_some();
    order[at + 1..].iter().find(left).or_else(|| order[..at].iter().rev().find(left)).map(|key| key.to_string())
}

/// Said when a project is forgotten.
pub fn forget_note(project: &Project) -> &'static str {
    if project.plan.is_some() { " All its plans and their progress go too." } else { "" }
}

/// A step that only changes the status.
pub fn status_ask(step: Step, scope: Scope, key: &str, note: &str) -> Option<Ask> {
    let status = match step {
        Step::MarkDone => "done",
        Step::TakeBack | Step::OpenAgain => "pending",
        Step::DoItMyself => "in-progress",
        Step::Block => "blocked",
        Step::Cancel => "cancelled",
        _ => return None,
    };
    Some(Ask::ObjectiveStatus { scope, key: key.into(), status, note: note.into() })
}

/// "2 of 8 done": the objectives without parts that are not cancelled.
pub fn progress(plan: &Plan) -> String {
    let leaves: Vec<&Objective> = plan.objectives.iter().filter(|o| o.leaf && o.status != Status::Cancelled).collect();
    format!("{} of {} done", leaves.iter().filter(|o| o.status == Status::Done).count(), leaves.len())
}

/// The project shown: the one chosen before while it is there, else the shown terminal's, else the first.
pub fn project_of(desk: &Desk, shown: Option<&str>, was: Option<i64>) -> Option<i64> {
    was.filter(|id| desk.projects.iter().any(|project| project.id == *id))
        .or_else(|| shown.and_then(|id| desk.project_of(id)).map(|project| project.id))
        .or_else(|| desk.projects.first().map(|project| project.id))
}

pub enum Act {
    Ask(Ask),
    ShowTerminal(String),
    HandOver { scope: Scope, key: String },
    TellAgent { terminal: String, text: String },
    /// Throw the plan away: asked first.
    Clear { scope: Scope },
    Remove { scope: Scope, key: String, title: String },
    Manage { scope: Scope, action: &'static str, name: String },
    /// Something to remember changed (lines or list).
    Remember,
}

/// What was asked, so that its answer is read right.
enum Waiting {
    Nothing,
    Plan,
    Begin,
    Save(Vec<String>),
    Drop(Box<Plan>, String),
    /// The goal and what is wanted, as sent: the save's own answer carries them.
    Goal(String, String),
    Other,
}

struct Form {
    root: gtk::Box,
    key: String,
    title: gtk::Entry,
    goal: gtk::TextView,
    checks: gtk::TextView,
    kind: gtk::DropDown,
    agent: gtk::DropDown,
    agents: Vec<(String, String)>,
    parent: gtk::DropDown,
    parents: Vec<String>,
    needs: Vec<(String, gtk::CheckButton)>,
    problem: gtk::Label,
    question: gtk::Box,
    saved: Fields,
}

impl Form {
    fn fields(&self) -> Fields {
        Fields {
            title: self.title.text().to_string(),
            goal: text_of(&self.goal.buffer()),
            checks: text_of(&self.checks.buffer()),
            kind: KINDS.get(self.kind.selected() as usize).unwrap_or(&"build").to_string(),
            agent: self.agents.get(self.agent.selected() as usize).map(|(key, _)| key.clone()).unwrap_or_default(),
            parent: self.parents.get(self.parent.selected() as usize).cloned().unwrap_or_default(),
            needs: self.needs.iter().filter(|(_, tick)| tick.is_active()).map(|(key, _)| key.clone()).collect(),
        }
    }
}

/// What a proposal says of one objective under its title: its goal, what makes it done, and its kind and agent.
pub fn read_out(o: &Objective, agents: &[Offered]) -> String {
    let who = whom(agents, &o.agent);
    let done = format!("Done when: {}.", o.done_when.join("; "));
    let kind = format!("{} work, for {who}", o.kind);
    [o.goal.as_str(), &done, &kind].iter().filter(|part| !part.is_empty()).copied().collect::<Vec<_>>().join("\n")
}

/// What the list shows of the desk: the chosen project's terminals, their state and title. Only a change in it draws the list again.
pub fn seen(desk: &Desk, project: Option<i64>) -> Vec<(String, State, String)> {
    let terminals = desk.projects.iter().filter(|one| Some(one.id) == project).flat_map(|one| &one.terminals);
    terminals.map(|one| (one.id.clone(), one.state, one.title.clone())).collect()
}

/// The panel beside the lines shows this, unless it already shows the same: then its keyboard and scroll stay.
fn put(panel: &gtk::ScrolledWindow, new: &impl IsA<gtk::Widget>) {
    fn words(widget: &gtk::Widget, out: &mut Vec<String>) {
        if let Some(label) = widget.downcast_ref::<gtk::Label>() {
            out.push(label.label().to_string());
        }
        out.push(format!("{}{}{:?}", widget.type_().name(), widget.is_sensitive(), widget.css_classes()));
        let mut child = widget.first_child();
        while let Some(one) = child {
            words(&one, out);
            child = one.next_sibling();
        }
    }
    let (mut was, mut now) = (Vec::new(), Vec::new());
    if let Some(child) = panel.child() {
        let shown = child.downcast_ref::<gtk::Viewport>().and_then(|viewport| viewport.child()).unwrap_or(child);
        words(&shown, &mut was);
    }
    words(new.upcast_ref(), &mut now);
    if was.is_empty() || was != now {
        panel.set_child(Some(new));
    }
}

struct Position {
    chosen: Option<String>,
    open: bool,
    lines: bool,
    expanded: bool,
    unsaved: Option<(i64, String, String)>,
}

pub struct PlanView {
    selector: gtk::MenuButton,
    positions: RefCell<HashMap<i64, Position>>,
    destination: RefCell<Option<(i64, i64, String)>>,
    pub root: gtk::Box,
    chooser: gtk::Box,
    body: gtk::Box,
    project: Cell<Option<i64>>,
    projects: RefCell<Vec<(i64, String)>>,
    desk: RefCell<Desk>,
    plan: RefCell<Option<Plan>>,
    /// The project and stamp last asked for.
    asked: Cell<(i64, i64, i64)>,
    chosen: RefCell<Option<String>>,
    form: RefCell<Option<Form>>,
    /// Where it is narrow: the objective is open in place of the list.
    open: Cell<bool>,
    narrow: Cell<bool>,
    width: Cell<i32>,
    /// What the list last showed of the desk.
    seen: RefCell<Vec<(String, State, String)>>,
    problem: RefCell<String>,
    waiting: RefCell<Waiting>,
    goal: gtk::Entry,
    notes: (gtk::Box, gtk::TextView),
    expanded_project: Cell<Option<i64>>,
    /// The goal and what the owner wants, being edited over the plan: the editor and its problem line.
    editor: RefCell<Option<(gtk::Box, gtk::Label)>>,
    /// The plan as lines, shown in the list's place where there is room for it.
    lines: Rc<LinesView>,
    lines_on: Cell<bool>,
    /// While the lines are shown: the head above them and the chosen objective beside them, drawn again on their own.
    top: RefCell<Option<gtk::Box>>,
    panel: RefCell<Option<gtk::ScrolledWindow>>,
    act: Box<dyn Fn(Act)>,
    me: Weak<PlanView>,
}

impl PlanView {
    pub fn new(act: impl Fn(Act) + 'static) -> Rc<PlanView> {
        let root = gtk::Box::new(gtk::Orientation::Vertical, 12);
        root.add_css_class("abel-plan");
        root.set_vexpand(true);
        root.set_hexpand(true);
        root.set_visible(false);
        let chooser = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        let places = gtk::ScrolledWindow::new();
        places.set_policy(gtk::PolicyType::Automatic, gtk::PolicyType::Never);
        places.set_child(Some(&chooser));
        let body = gtk::Box::new(gtk::Orientation::Vertical, 10);
        body.set_vexpand(true);
        let header = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        places.set_hexpand(true);
        header.append(&places);
        let selector = gtk::MenuButton::new();
        selector.set_visible(false);
        selector.set_hexpand(true);
        header.append(&selector);
        root.append(&header);
        root.append(&body);
        let goal = gtk::Entry::new();
        goal.set_placeholder_text(Some("The goal, in a sentence"));
        let notes = instruction_editor();
        Rc::new_cyclic(|me: &Weak<PlanView>| PlanView {
            lines: {
                let weak = me.clone();
                LinesView::new(move |key, next| {
                    if let Some(view) = weak.upgrade() {
                        view.chosen.replace(Some(key.to_string()));
                        view.open.set(true);
                        view.panel_again();
                        if next {
                            view.next_button();
                        }
                    }
                })
            },
            lines_on: Cell::new(true), top: RefCell::default(), panel: RefCell::default(),
            selector, positions: RefCell::default(), destination: RefCell::default(), root, chooser, body, project: Cell::default(), projects: RefCell::default(), desk: RefCell::default(), plan: RefCell::default(), asked: Cell::new((0, 0, -1)),
            chosen: RefCell::default(), form: RefCell::default(), open: Cell::new(false), narrow: Cell::new(false), width: Cell::new(1000), seen: RefCell::default(), problem: RefCell::default(),
            waiting: RefCell::new(Waiting::Nothing), goal, notes, expanded_project: Cell::default(), editor: RefCell::default(), act: Box::new(act), me: me.clone(),
        }) // fmt: skip
    }

    fn selector(&self, plan: &Plan) {
        let Some(current) = plan.current() else { return };
        let scope = plan.scope();
        let caption = current.caption();
        let face = gtk::Label::new(Some(&format!("{caption}  ▾")));
        face.set_ellipsize(gtk::pango::EllipsizeMode::End);
        face.set_max_width_chars(46);
        self.selector.set_child(Some(&face));
        self.selector.set_tooltip_text(Some(&caption));
        self.selector.update_property(&[gtk::accessible::Property::Label(&format!("Choose plan, {caption}"))]);
        self.selector.set_visible(true);

        let popup = gtk::Popover::new();
        let body = gtk::Box::new(gtk::Orientation::Vertical, 6);
        let search = gtk::SearchEntry::new();
        search.set_placeholder_text(Some("Find a plan"));
        search.update_property(&[gtk::accessible::Property::Label("Find a plan")]);
        body.append(&search);
        let archived = gtk::CheckButton::with_label("Show archived plans");
        archived.set_visible(plan.plans.iter().any(|p| p.state == "archived"));
        body.append(&archived);
        let list = gtk::Box::new(gtk::Orientation::Vertical, 2);
        let scroll = gtk::ScrolledWindow::new();
        scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroll.set_propagate_natural_height(true);
        scroll.set_max_content_height(210);
        scroll.set_child(Some(&list));
        body.append(&scroll);
        let mut rows = Vec::new();
        for p in &plan.plans {
            let id = p.id;
            let row = flat("", &p.caption());
            let words = label(&format!("{}  ·  P{id}\n{}", p.name, p.details()), "abel-plan-small");
            words.set_max_width_chars(36);
            row.set_child(Some(&words));
            row.update_property(&[gtk::accessible::Property::Label(&p.caption())]);
            if id == plan.plan_id { row.add_css_class("on"); }
            let hidden = p.state == "archived" && id != plan.plan_id;
            row.set_visible(!hidden);
            self.press(&row, move |view, _| {
                view.selector.popdown();
                if scope.plan_id != id && view.scope() == Some(scope) && view.leave_form() {
                    view.close_editor();
                    view.select(scope, id);
                }
            });
            list.append(&row);
            rows.push((row, p.name.to_lowercase(), hidden));
        }
        let query = search.downgrade();
        let toggle = archived.downgrade();
        let filter = Rc::new(move || {
            let (Some(search), Some(archived)) = (query.upgrade(), toggle.upgrade()) else { return };
            let query = search.text().to_lowercase();
            for (row, name, hidden) in &rows {
                row.set_visible((!*hidden || archived.is_active()) && name.contains(query.trim()));
            }
        });
        let changed = filter.clone();
        search.connect_changed(move |_| changed());
        archived.connect_toggled(move |_| filter());
        search.connect_activate(move |_| {
            let mut child = list.first_child();
            while let Some(row) = child {
                if row.is_visible() {
                    if let Ok(button) = row.downcast::<gtk::Button>() { button.emit_clicked(); }
                    break;
                }
                child = row.next_sibling();
            }
        });
        popup.connect_show(move |_| { search.grab_focus(); });
        let mut actions = vec![("New", "create"), ("Rename", "rename"), ("Duplicate", "duplicate")];
        match current.state.as_str() {
            "archived" => actions.push(("Restore", "restore")),
            "active" => actions.extend([("Pause", "pause"), ("Complete", "complete")]),
            _ => actions.push(("Resume", "resume")),
        }
        if current.state != "archived" { actions.push(("Archive", "archive")); }
        actions.push(("Delete", "delete"));
        for group in actions.chunks(3) {
            let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 3);
            for &(word, action) in group {
                let button = flat(word, &format!("{word} plan"));
                let name = current.name.clone();
                self.press(&button, move |view, _| {
                    view.selector.popdown();
                    if view.scope() != Some(scope) || !view.leave_form() { return; }
                    view.close_editor();
                    view.draw();
                    if matches!(action, "create" | "rename" | "duplicate" | "archive" | "delete") {
                        (view.act)(Act::Manage { scope, action, name: name.clone() });
                    } else {
                        view.send(Ask::PlanManage { scope, action, name: String::new(), target: 0, confirm: false }, Waiting::Other);
                    }
                });
                buttons.append(&button);
            }
            body.append(&buttons);
        }
        popup.set_child(Some(&body));
        self.selector.set_popover(Some(&popup));
    }

    fn select(&self, scope: Scope, target: i64) {
        self.send(Ask::PlanManage { scope, action: "select", target, name: String::new(), confirm: false }, Waiting::Plan);
    }

    pub fn show_terminal_plan(&self, project: i64, plan_id: i64, key: &str) {
        if !self.leave_form() { return; }
        self.close_editor();
        self.destination.replace(Some((project, plan_id, key.to_string())));
        self.project.set(Some(project));
        self.draw_chooser();
        self.ask_plan(project);
    }

    /// The width it has.
    pub fn fit(&self, width: i32) {
        let moved = (self.width.replace(width) - width).abs() > 40;
        if (self.narrow.replace(width < NARROW) != (width < NARROW) || moved) && self.root.is_visible() {
            self.draw();
        }
    }

    /// The tab is on the screen, or the desk changed while it is.
    pub fn show(&self, desk: &Desk, shown: Option<&str>) {
        self.desk.replace(desk.clone());
        let projects: Vec<(i64, String)> = desk.projects.iter().map(|project| (project.id, project.name.clone())).collect();
        let changed = self.projects.replace(projects.clone()) != projects;
        let was = self.project.get();
        let now = project_of(desk, shown, was);
        if now != was {
            self.project.set(now);
            self.selector.set_visible(false);
            self.plan.take();
            self.chosen.take();
            self.form.take();
            self.close_editor();
        }
        let (plan_id, stamp) = now.and_then(|id| desk.projects.iter().find(|project| project.id == id)).and_then(|project| project.plan).map_or((0, 0), |line| (line.id, line.stamp));
        match now {
            Some(id) if self.asked.get() != (id, plan_id, stamp) => {
                self.asked.set((id, plan_id, stamp));
                self.ask_plan(id);
            }
            _ => {}
        }
        if changed || now != was {
            self.draw_chooser();
        }
        // Drawn again only for what it shows: a rebuild takes the keyboard from what is typed in it, and scrolls the list back.
        let seen = seen(desk, now);
        let moved = *self.seen.borrow() != seen;
        self.seen.replace(seen);
        let listed = self.form.borrow().is_none() && self.editor.borrow().is_none() && self.plan.borrow().as_ref().is_some_and(|plan| plan.draft.is_none() && !plan.objectives.is_empty());
        if moved {
            let mut shown = self.plan.borrow().clone();
            if let Some(plan) = shown.as_mut() {
                let mut update = false;
                for summary in &mut plan.plans {
                    let running = desk.projects.iter().filter(|p| p.id == plan.project).flat_map(|p| &p.terminals)
                        .filter(|t| t.plan_id == summary.id && t.state != State::Ended).count() as i64;
                    update |= summary.running != running;
                    summary.running = running;
                }
                if update {
                    self.selector(plan);
                    self.plan.replace(shown);
                }
            }
        }
        if changed || now != was || (moved && listed) {
            self.draw();
        }
    }

    /// The tab comes up: what was read before may be old.
    pub fn opened(&self) {
        if let Some(id) = self.project.get() {
            self.ask_plan(id);
        }
    }

    fn instructions(&self) -> Option<String> {
        let text = text_of(&self.notes.1.buffer());
        if !instruction_status(&text).1 {
            self.notes.1.grab_focus();
            return None;
        }
        Some(text.trim().to_string())
    }

    /// Edit the goal and what the owner wants, in place of the plan.
    pub fn edit_goal(&self) {
        let Some(scope) = self.scope() else { return };
        let (goal, wants) = self.plan.borrow().as_ref().map(|plan| (plan.goal.clone(), plan.wants.clone())).unwrap_or_default();
        self.close_editor();
        self.goal.set_text(&goal);
        self.notes.1.buffer().set_text(&wants);
        let root = gtk::Box::new(gtk::Orientation::Vertical, 10);
        root.set_vexpand(true);
        root.append(&label("The goal, and what you want", "abel-plan-head"));
        root.append(&self.goal);
        root.append(&label("ABEL reads it when she drafts, and every agent gets it with its brief.", "abel-plan-small"));
        root.append(&self.notes.0);
        let problem = label("", "abel-plan-problem");
        problem.set_visible(false);
        root.append(&problem);
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        let (save, cancel) = (flat("Save", ""), flat("Cancel", ""));
        save.add_css_class("yes");
        self.press(&save, move |view, _| {
            let Some(wants) = view.instructions() else { return };
            let goal = view.goal.text().trim().to_string();
            view.send(Ask::PlanGoal { scope, goal: goal.clone(), wants: wants.clone() }, Waiting::Goal(goal, wants));
        });
        self.press(&cancel, |view, _| {
            view.close_editor();
            view.problem.borrow_mut().clear();
            view.draw();
        });
        buttons.append(&save);
        buttons.append(&cancel);
        root.append(&buttons);
        self.editor.replace(Some((root, problem)));
        self.draw();
        self.goal.grab_focus();
    }

    /// The goal line and the notes go back to being free, for the form of a project without a plan.
    fn close_editor(&self) {
        if self.editor.take().is_some() {
            for widget in [self.goal.clone().upcast::<gtk::Widget>(), self.notes.0.clone().upcast()] {
                if widget.parent().is_some() {
                    widget.unparent();
                }
            }
        }
    }

    /// Open this objective (from a terminal's head).
    pub fn choose(&self, project: i64, key: &str) {
        if self.project.get() != Some(project) {
            self.close_editor(); // like the form: what is typed stays only within its own project
        }
        if self.project.replace(Some(project)) != Some(project) {
            self.selector.set_visible(false);
            self.plan.take();
            self.form.take();
            self.ask_plan(project);
        }
        self.chosen.replace(Some(key.to_string()));
        self.open.set(true);
        self.draw_chooser();
        self.draw();
    }

    fn ask_plan(&self, project: i64) {
        if matches!(*self.waiting.borrow(), Waiting::Nothing) {
            self.waiting.replace(Waiting::Plan);
        }
        (self.act)(Act::Ask(Ask::PlanGet(project)));
    }

    pub fn remove(&self, scope: Scope, key: String) {
        let before = self.plan.borrow().clone();
        if let Some(plan) = before.filter(|p| p.scope() == scope) {
            self.send(Ask::ObjectiveDrop { scope, key: key.clone() }, Waiting::Drop(Box::new(plan), key));
        }
    }

    pub fn scope(&self) -> Option<Scope> {
        self.plan.borrow().as_ref().map(Plan::scope)
    }

    fn send(&self, ask: Ask, waiting: Waiting) {
        self.waiting.replace(waiting);
        self.problem.borrow_mut().clear();
        (self.act)(Act::Ask(ask));
    }

    pub fn take(&self, plan: Plan) {
        if Some(plan.project) != self.project.get() {
            return;
        }
        let mut jump = None;
        let destination = self.destination.take();
        if let Some((project, id, key)) = destination.filter(|d| d.0 == plan.project) {
            if id != plan.plan_id {
                self.destination.replace(Some((project, id, key)));
                return self.select(plan.scope(), id);
            }
            jump = Some(key);
        }
        let mut unsaved = None;
        let old = self.scope();
        let switched = old.is_some_and(|s| s.plan_id != plan.plan_id);
        if switched {
            let previous = old.unwrap().plan_id;
            let typed = self.plan.borrow().as_ref().filter(|p| p.objectives.is_empty() && p.draft.is_none())
                .map(|p| (p.revision, self.goal.text().to_string(), text_of(&self.notes.1.buffer())));
            self.positions.borrow_mut().insert(previous, Position {
                unsaved: typed,
                chosen: self.chosen.take(), lines: self.lines_on.get(), open: self.open.get(), expanded: self.expanded_project.get().is_some(),
            });
            let position = self.positions.borrow_mut().remove(&plan.plan_id);
            self.open.set(position.as_ref().is_some_and(|p| p.open));
            self.expanded_project.set(position.as_ref().is_some_and(|p| p.expanded).then_some(plan.project));
            if let Some(position) = position {
                unsaved = position.unsaved.filter(|(revision, _, _)| *revision == plan.revision);
                self.lines_on.set(position.lines);
                self.chosen.replace(position.chosen);
            }
            self.form.take();
            self.close_editor();
            self.top.take();
            self.waiting.replace(Waiting::Nothing);
        }
        if let Some(key) = jump { self.chosen.replace(Some(key)); self.open.set(true); }
        self.selector(&plan);
        let waiting = self.waiting.replace(Waiting::Nothing);
        // shortcut: an answer is known as the save's by its words (the core trims them as Rust does); one it changed otherwise leaves the editor open
        let pending = matches!(&waiting, Waiting::Goal(goal, wants) if (goal, wants) != (&plan.goal, &plan.wants));
        let saved = !pending && matches!(waiting, Waiting::Goal(..) | Waiting::Other);
        let begin = matches!(waiting, Waiting::Begin);
        match waiting {
            Waiting::Save(before) => {
                let new = plan.objectives.iter().map(|o| o.key.clone()).find(|key| !before.contains(key));
                let key = self.form.take().map(|form| form.key).filter(|key| !key.is_empty());
                self.chosen.replace(new.or(key));
            }
            Waiting::Drop(before, key) => {
                self.chosen.replace(after_drop(&before, &key, &plan));
            }
            still @ Waiting::Goal(..) if pending => {
                self.waiting.replace(still);
            }
            _ => {}
        }
        let known = self.chosen.borrow().as_ref().is_some_and(|key| plan.objective(key).is_some());
        if !known {
            self.chosen.replace(rows(&plan).first().map(|(n, _)| plan.objectives[*n].key.clone()));
        }
        let words = unsaved.map_or_else(|| (plan.goal.clone(), plan.wants.clone()), |(_, goal, wants)| (goal, wants));
        let changed = switched || self.plan.borrow().as_ref().is_none_or(|was| (&was.goal, &was.wants) != (&words.0, &words.1));
        self.plan.replace(Some(plan));
        if changed && self.editor.borrow().is_none() {
            // The boxes show what is kept, so a plan begun again cannot clear it unseen; what is typed stays while it is unchanged.
            self.goal.set_text(&words.0);
            self.notes.1.buffer().set_text(&words.1);
        }
        if begin { return self.open_form(""); }
        if self.form.borrow().is_some() {
            return; // what is typed in it stays where it is; its revision says whether the plan moved meanwhile
        }
        if self.editor.borrow().is_some() {
            if !saved {
                return; // the same for the goal and what the owner wants: only their own save closes them
            }
            self.close_editor();
        }
        self.problem.borrow_mut().clear();
        self.draw();
    }

    /// The core refused what this tab asked for. False: it was not this tab's.
    pub fn failed(&self, project: i64, why: &str) -> bool {
        if Some(project) != self.project.get() || matches!(*self.waiting.borrow(), Waiting::Nothing) {
            return false;
        }
        self.waiting.replace(Waiting::Nothing);
        self.destination.take();
        self.problem.replace(why.to_string());
        self.draw();
        true
    }

    fn press(&self, button: &gtk::Button, act: impl Fn(&PlanView, &gtk::Button) + 'static) {
        let weak = self.me.clone();
        button.connect_clicked(move |button| {
            if let Some(view) = weak.upgrade() {
                act(&view, button);
            }
        });
    }

    fn draw_chooser(&self) {
        while let Some(child) = self.chooser.first_child() {
            self.chooser.remove(&child);
        }
        let chosen = self.project.get();
        for (id, name) in self.projects.borrow().iter() {
            let button = flat(name, "");
            if Some(*id) == chosen {
                button.add_css_class("on");
            }
            let id = *id;
            self.press(&button, move |view, _| {
                if view.project.get() != Some(id) && view.leave_form() {
                    view.close_editor();
                    view.project.set(Some(id));
                    view.selector.set_visible(false);
                    view.plan.take();
                    view.chosen.take();
                    view.open.set(false);
                    view.ask_plan(id);
                    view.draw_chooser();
                    view.draw();
                }
            });
            self.chooser.append(&button);
        }
    }

    /// May what the form shows go? Asks when something typed is not saved.
    fn leave_form(&self) -> bool {
        let kept = self.plan.borrow().as_ref().map(|plan| (plan.goal.clone(), plan.wants.clone())).unwrap_or_default();
        let typed = (self.goal.text().trim().to_string(), text_of(&self.notes.1.buffer()).trim().to_string());
        if self.editor.borrow().is_some() && typed != (kept.0.trim().to_string(), kept.1.trim().to_string()) {
            self.problem.replace("Save or cancel what you changed first.".into());
            self.draw();
            return false;
        }
        let unsaved = self.form.borrow().as_ref().filter(|form| form.fields() != form.saved).map(|form| form.question.clone());
        if let Some(question) = unsaved {
            question.set_visible(true);
            return false;
        }
        self.form.take();
        true
    }

    fn draw(&self) {
        let form = self.form.borrow().as_ref().map(|form| (form.root.clone(), form.problem.clone())).or_else(|| self.editor.borrow().clone());
        if let Some((root, problem)) = form.as_ref().filter(|(root, _)| root.parent().as_ref() == Some(self.body.upcast_ref())) {
            let why = self.problem.borrow().clone();
            plain(problem, &why);
            return root.set_visible(true); // left in place: taken out and put back, what has the keyboard would lose it
        }
        if form.is_none() && self.soft() {
            return;
        }
        let kept = self.lines.has_focus();
        self.top.take();
        self.panel.take();
        if self.lines.root.parent().is_some() {
            self.lines.root.unparent(); // put back below if they are still shown
        }
        self.draw_all(form);
        if kept && self.lines.root.parent().is_some() {
            self.lines.focus();
        }
    }

    /// The lines are on screen already: they keep their place, a drag and the keyboard; the head and the chosen one are new.
    fn soft(&self) -> bool {
        let (top, panel) = (self.top.borrow().clone(), self.panel.borrow().clone());
        let (Some(top), Some(panel), Some(project)) = (top, panel, self.project.get()) else { return false };
        let plan = self.plan.borrow().clone();
        let Some(plan) = plan.filter(|plan| plan.draft.is_none() && !plan.objectives.is_empty() && plan.project == project) else { return false };
        if top.parent().as_ref() != Some(self.body.upcast_ref()) || self.editor.borrow().is_some() || !self.lines_shown() {
            return false;
        }
        let under = self.lines.root.parent().and_downcast::<gtk::Box>().is_some_and(|both| both.orientation() == gtk::Orientation::Vertical);
        if under != (self.width.get() < SIDE) {
            return false; // the chosen one moves beside the lines or under them: drawn whole
        }
        while let Some(child) = top.first_child() {
            top.remove(&child);
        }
        self.fill_top(&top, project, &plan);
        let desk = self.desk.borrow().clone();
        self.lines.take(&plan, &desk);
        self.lines.choose(self.chosen.borrow().as_deref());
        put(&panel, &self.objective(project, &plan));
        true
    }

    /// Lines in the list's place: chosen, and room for them.
    fn lines_shown(&self) -> bool {
        self.lines_on.get() && self.width.get() >= NARROW
    }

    pub fn lines_on(&self) -> bool {
        self.lines_on.get()
    }

    pub fn set_lines_on(&self, on: bool) {
        self.lines_on.set(on);
    }

    /// The chosen objective beside the lines, drawn again.
    fn panel_again(&self) {
        let panel = self.panel.borrow().clone();
        let plan = self.plan.borrow().clone();
        if let (Some(panel), Some(plan), Some(project)) = (panel, plan, self.project.get()) {
            put(&panel, &self.objective(project, &plan));
        }
    }

    /// Enter on the lines: the keyboard goes to the chosen objective's next button (it is not pressed).
    fn next_button(&self) {
        fn find(widget: &gtk::Widget) -> Option<gtk::Widget> {
            if widget.is::<gtk::Button>() && widget.has_css_class("yes") {
                return Some(widget.clone());
            }
            let mut child = widget.first_child();
            while let Some(one) = child {
                if let Some(found) = find(&one) {
                    return Some(found);
                }
                child = one.next_sibling();
            }
            None
        }
        let panel = self.panel.borrow().clone();
        if let Some(button) = panel.and_then(|panel| find(panel.upcast_ref())) {
            button.grab_focus();
        }
    }

    fn draw_all(&self, form: Option<(gtk::Box, gtk::Label)>) {
        while let Some(child) = self.body.first_child() {
            self.body.remove(&child);
        }
        let Some(project) = self.project.get() else {
            self.body.append(&label("No project yet", "abel-empty-title"));
            return self.body.append(&label("Add a project; its plan is made here.", "abel-empty-text"));
        };
        if let Some((root, problem)) = form {
            let why = self.problem.borrow().clone();
            plain(&problem, &why);
            return self.body.append(&root);
        }
        let plan = self.plan.borrow().clone();
        let Some(plan) = plan else { return self.body.append(&label("Looking…", "abel-empty-text")) };
        if let Some(draft) = &plan.draft {
            return self.draw_draft(project, &plan, draft);
        }
        if plan.objectives.is_empty() {
            if plan.current().is_some_and(|p| p.state != "active") {
                self.problem_line();
                return self.body.append(&label("This plan is empty. Resume or restore it in the plan menu to add objectives.", "abel-empty-text"));
            }
            return self.draw_none(plan.scope());
        }
        self.draw_plan(project, &plan);
    }

    fn problem_line(&self) {
        let problem = self.problem.borrow().clone();
        if !problem.is_empty() {
            self.body.append(&label(&problem, "abel-plan-problem"));
        }
    }

    fn draw_none(&self, scope: Scope) {
        self.body.append(&label("A plan splits a goal into objectives you can hand to agents one by one.", "abel-empty-text"));
        self.body.append(&self.goal);
        self.body.append(&label("Optional instructions for this plan. ABEL reads them when drafting and includes them in every brief.", "abel-plan-small"));
        self.body.append(&self.notes.0);
        self.problem_line();
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        let (draft, mine) = (flat("Draft it with ABEL", "The local brain proposes; nothing is kept until you accept it"), flat("Write it myself", ""));
        draft.add_css_class("yes");
        self.press(&draft, move |view, _| {
            let Some(notes) = view.instructions() else { return };
            let goal = view.goal.text().trim().to_string();
            if goal.is_empty() {
                view.problem.replace("Say the goal first: what is there when it is done?".into());
                return view.draw();
            }
            view.send(Ask::PlanDraft { scope, goal, notes }, Waiting::Other);
        });
        self.press(&mine, move |view, _| {
            let Some(wants) = view.instructions() else { return };
            let goal = view.goal.text().trim().to_string();
            if !goal.is_empty() || !wants.is_empty() {
                return view.send(Ask::PlanGoal { scope, goal, wants }, Waiting::Begin);
            }
            view.open_form("");
        });
        buttons.append(&draft);
        buttons.append(&mine);
        self.body.append(&buttons);
    }

    fn draw_draft(&self, _project: i64, plan: &Plan, draft: &plan::Draft) {
        let scope = plan.scope();
        if draft.working {
            self.body.append(&label(&format!("ABEL drafts a plan for: {}", draft.goal), "abel-plan-head"));
            let says = if draft.titles.is_empty() { "She is reading the project…".to_string() } else { draft.titles.iter().map(|title| format!("· {title}")).collect::<Vec<_>>().join("\n") };
            self.body.append(&label(&says, "abel-empty-text"));
            let stop = flat("Stop", "");
            self.press(&stop, move |view, _| view.send(Ask::PlanDraftStop(scope), Waiting::Other));
            return self.body.append(&stop);
        }
        self.body.append(&label("ABEL's proposal", "abel-plan-head"));
        self.body.append(&label(&format!("For: {}. Read it; you can change it once it is yours.", draft.goal), "abel-plan-small"));
        if !draft.problem.is_empty() {
            self.body.append(&label(&draft.problem, "abel-plan-problem"));
        }
        let shown = Plan { objectives: draft.objectives.clone(), ..Default::default() };
        let list = gtk::Box::new(gtk::Orientation::Vertical, 6);
        for (n, depth) in rows(&shown) {
            let o = &shown.objectives[n];
            let line = gtk::Box::new(gtk::Orientation::Horizontal, 10);
            line.set_margin_start(if depth > 0 { 26 } else { 4 });
            let number = label(&o.key, "abel-plan-key");
            number.set_width_chars(4);
            line.append(&number);
            let words = gtk::Box::new(gtk::Orientation::Vertical, 2);
            words.set_hexpand(true);
            words.append(&label(&o.title, "abel-empty-text"));
            words.append(&label(&read_out(o, &plan.agents), "abel-plan-small"));
            line.append(&words);
            if !o.needs.is_empty() {
                let after = label(&format!("after {}", o.needs.join(", ")), "abel-plan-small");
                after.set_wrap(false);
                after.set_valign(gtk::Align::Start);
                line.append(&after);
            }
            number.set_valign(gtk::Align::Start);
            list.append(&line);
        }
        let scroller = gtk::ScrolledWindow::new();
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_vexpand(true);
        scroller.set_propagate_natural_height(true);
        scroller.set_child(Some(&list));
        self.body.append(&scroller);
        self.problem_line();
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        if !draft.objectives.is_empty() {
            let take = flat("Use this plan", "");
            take.add_css_class("yes");
            self.press(&take, move |view, _| view.send(Ask::PlanAccept { scope }, Waiting::Other));
            buttons.append(&take);
        }
        let away = flat("Discard", "");
        self.press(&away, move |view, _| view.send(Ask::PlanDraftStop(scope), Waiting::Other));
        buttons.append(&away);
        self.body.append(&buttons);
    }

    fn draw_plan(&self, project: i64, plan: &Plan) {
        let top = gtk::Box::new(gtk::Orientation::Vertical, 10);
        top.set_vexpand(false);
        self.fill_top(&top, project, plan);
        self.body.append(&top);
        let narrow = self.narrow.get();
        let both = gtk::Box::new(gtk::Orientation::Horizontal, 16);
        both.set_vexpand(true);
        if self.lines_shown() {
            if self.lines.root.parent().is_some() {
                self.lines.root.unparent();
            }
            both.append(&self.lines.root);
            let one = gtk::ScrolledWindow::new();
            one.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
            if self.width.get() < SIDE {
                both.set_orientation(gtk::Orientation::Vertical);
                one.set_propagate_natural_height(true);
                one.set_max_content_height(240);
            } else {
                one.set_size_request(PANEL, -1);
            }
            one.set_child(Some(&self.objective(project, plan)));
            both.append(&one);
            self.body.append(&both);
            let desk = self.desk.borrow().clone();
            self.lines.take(plan, &desk);
            self.lines.choose(self.chosen.borrow().as_deref());
            self.top.replace(Some(top));
            self.panel.replace(Some(one));
            return;
        }
        if !narrow || !self.open.get() {
            let list = gtk::ScrolledWindow::new();
            list.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
            list.add_css_class("abel-plan-list");
            list.set_hexpand(narrow);
            if !narrow {
                list.set_size_request((self.width.get() * 2 / 5).clamp(320, 560), -1); // titles keep their words where there is room
            }
            list.set_child(Some(&self.list(plan)));
            both.append(&list);
        }
        if !narrow || self.open.get() {
            let one = gtk::ScrolledWindow::new();
            one.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
            one.set_hexpand(true);
            one.set_child(Some(&self.objective(project, plan)));
            both.append(&one);
        }
        self.body.append(&both);
    }

    /// The goal, how far along it is, the buttons for the whole plan, what the owner wants, and a problem.
    fn fill_top(&self, top: &gtk::Box, project: i64, plan: &Plan) {
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let goal = label(if plan.goal.is_empty() { "No goal written" } else { &plan.goal }, "abel-plan-head");
        goal.set_hexpand(true);
        head.append(&goal);
        head.append(&label(&progress(plan), "abel-plan-small"));
        if self.width.get() >= NARROW {
            let switch = gtk::Box::new(gtk::Orientation::Horizontal, 2);
            for (words, on) in [("Map", true), ("List", false)] {
                let button = flat(words, if on { "The plan as lines" } else { "The plan as a list" });
                if self.lines_on.get() == on {
                    button.add_css_class("on");
                }
                self.press(&button, move |view, _| {
                    if view.lines_on.replace(on) != on {
                        (view.act)(Act::Remember);
                        view.top.take();
                        view.draw();
                    }
                });
                switch.append(&button);
            }
            head.append(&switch);
        }
        let active = plan.current().is_none_or(|p| p.state == "active");
        let add = dressed("plus", "Add an objective", "");
        add.set_sensitive(active);
        self.press(&add, |view, _| view.open_form(""));
        head.append(&add);
        let more = picture("dots", "The plan");
        more.set_sensitive(active);
        let scope = plan.scope();
        self.press(&more, move |view, button| {
            let (edit, weak) = (view.me.clone(), view.me.clone());
            menu::show(button, None, vec![
                menu::one("pen", "The goal, and what you want…", move || { if let Some(view) = edit.upgrade() { view.edit_goal() } }).into(),
                menu::one("bin", "Clear objectives and instructions…", move || { if let Some(view) = weak.upgrade() { (view.act)(Act::Clear { scope }) } }).away().into(),
            ], || {}); // fmt: skip
        });
        head.append(&more);
        top.append(&head);
        if !plan.wants.is_empty() {
            let section = gtk::Expander::new(Some("Plan instructions"));
            section.set_vexpand(false);
            section.set_expanded(self.expanded_project.get() == Some(project));
            let weak = self.me.clone();
            section.connect_expanded_notify(move |section| {
                if let Some(view) = weak.upgrade() {
                    view.expanded_project.set(section.is_expanded().then_some(project));
                }
            });
            let full = label(&plan.wants, "abel-plan-small");
            full.set_selectable(true);
            let scroll = gtk::ScrolledWindow::new();
            scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
            scroll.set_propagate_natural_height(true);
            scroll.set_max_content_height(144);
            scroll.set_vexpand(false);
            scroll.set_child(Some(&full));
            section.set_child(Some(&scroll));
            top.append(&section);

            let preview = label(&instruction_preview(&plan.wants), "abel-plan-small");
            preview.set_lines(3);
            preview.set_ellipsize(gtk::pango::EllipsizeMode::End);
            section.bind_property("expanded", &preview, "visible").invert_boolean().sync_create().build();
            top.append(&preview);
        }
        let problem = self.problem.borrow().clone();
        if !problem.is_empty() {
            top.append(&label(&problem, "abel-plan-problem"));
        }
    }

    fn list(&self, plan: &Plan) -> gtk::Box {
        let list = gtk::Box::new(gtk::Orientation::Vertical, 2);
        let desk = self.desk.borrow().clone();
        let chosen = self.chosen.borrow().clone();
        for (n, depth) in rows(plan) {
            let o = &plan.objectives[n];
            let shown = mark(o, &desk);
            let face = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            face.set_margin_start(if depth > 0 { 22 } else { 0 });
            let picture = icon(shown.icon(), 16);
            picture.add_css_class(class(shown));
            face.append(&picture);
            let number = label(&o.key, "abel-plan-key");
            number.set_width_chars(4);
            face.append(&number);
            let title = label(&o.title, "abel-empty-text");
            title.set_wrap(false);
            title.set_ellipsize(gtk::pango::EllipsizeMode::End);
            title.set_hexpand(true);
            face.append(&title);
            let who = label(&says(o, &desk), "abel-plan-who");
            who.set_wrap(false);
            who.set_ellipsize(gtk::pango::EllipsizeMode::End);
            who.set_max_width_chars(22);
            who.add_css_class(class(shown));
            face.append(&who);
            let row = flat("", "");
            row.set_child(Some(&face));
            row.add_css_class("abel-plan-row");
            row.set_focus_on_click(true);
            row.update_property(&[gtk::accessible::Property::Label(&format!("{} {}, {}", o.key, o.title, says(o, &desk)))]);
            if chosen.as_deref() == Some(o.key.as_str()) {
                row.add_css_class("on");
            }
            let key = o.key.clone();
            self.press(&row, move |view, _| {
                view.chosen.replace(Some(key.clone()));
                view.open.set(true);
                view.draw();
            });
            list.append(&row);
        }
        list
    }

    fn objective(&self, project: i64, plan: &Plan) -> gtk::Box {
        let place = gtk::Box::new(gtk::Orientation::Vertical, 10);
        place.add_css_class("abel-plan-one");
        let Some(o) = self.chosen.borrow().as_ref().and_then(|key| plan.objective(key)).cloned() else {
            place.append(&label("Choose an objective on the left.", "abel-empty-text"));
            return place;
        };
        let desk = self.desk.borrow().clone();
        if self.narrow.get() {
            let back = dressed("left", "All objectives", "");
            self.press(&back, |view, _| {
                view.open.set(false);
                view.draw();
            });
            place.append(&back);
        }
        let shown = mark(&o, &desk);
        let head = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let picture = icon(shown.icon(), 18);
        picture.add_css_class(class(shown));
        head.append(&picture);
        head.append(&label(&format!("{}  {}", o.key, o.title), "abel-plan-head"));
        place.append(&head);
        let state = label(&says(&o, &desk), "abel-plan-who");
        state.add_css_class(class(shown));
        place.append(&state);
        if !o.goal.is_empty() {
            place.append(&label(&o.goal, "abel-empty-text"));
        }
        place.append(&label(&format!("It is done when:\n{}", o.done_when.iter().map(|check| format!("· {check}")).collect::<Vec<_>>().join("\n")), "abel-empty-text"));
        if !o.needs.is_empty() {
            let needs: Vec<String> = o.needs.iter().map(|key| match plan.objective(key) {
                Some(n) => format!("· {} {}: {}", n.key, n.title, mark(n, &desk).word()),
                None => format!("· {key}"),
            }).collect(); // fmt: skip
            place.append(&label(&format!("It needs:\n{}", needs.join("\n")), "abel-empty-text"));
        }
        if let Some(whole) = plan.objective(&o.parent) {
            place.append(&label(&format!("A part of {} {}", whole.key, whole.title), "abel-plan-small"));
        }
        if !o.kind.is_empty() || !o.agent.is_empty() {
            let who = whom(&plan.agents, &o.agent);
            place.append(&label(&format!("{} work, for {who}", o.kind), "abel-plan-small"));
        }
        if !o.note.is_empty() && matches!(o.status, Status::Blocked | Status::Cancelled | Status::Done) {
            let note = label(&o.note, "abel-empty-text");
            note.add_css_class("abel-plan-note");
            place.append(&note);
        }
        let there = desk.terminal(&o.terminal).is_some_and(|t| t.plan_id == plan.plan_id) && o.there;
        if o.changed && o.status == Status::InProgress && there {
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 10);
            row.add_css_class("abel-plan-note");
            let words = label("Changed since it was handed over.", "abel-empty-text");
            words.set_hexpand(true);
            row.append(&words);
            let tell = flat("Tell the agent", "Opens the composer with the brief as it is now");
            let (terminal, key, plan_id) = (o.terminal.clone(), o.key.clone(), plan.plan_id);
            self.press(&tell, move |view, _| {
                let text = view.plan.borrow().as_ref().filter(|plan| plan.plan_id == plan_id
                    && plan.objective(&key).is_some_and(|o| o.terminal == terminal)).map(|plan| plan::brief(plan, &key));
                let Some(text) = text else { return };
                (view.act)(Act::TellAgent { terminal: terminal.clone(), text });
            });
            row.append(&tell);
            place.append(&row);
        }
        let plan_id = plan.plan_id;
        let (next, rest) = steps(&o, &desk);
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        if let Some(step) = next {
            let button = flat(step.word(), "");
            button.add_css_class("yes");
            button.set_focus_on_click(true);
            let key = o.key.clone();
            self.press(&button, move |view, button| view.step(step, project, plan_id, &key, button));
            buttons.append(&button);
        }
        if !rest.is_empty() {
            let more = dressed("dots", "More", "");
            let key = o.key.clone();
            self.press(&more, move |view, button| {
                let items = rest.iter().map(|step| {
                    let (weak, key, step, over) = (view.me.clone(), key.clone(), *step, button.clone());
                    let entry = menu::one(icon_of(step), step.word(), move || {
                        if let Some(view) = weak.upgrade() {
                            view.step(step, project, plan_id, &key, &over);
                        }
                    });
                    if matches!(step, Step::Remove | Step::Cancel) { entry.away().into() } else { entry.into() }
                }).collect(); // fmt: skip
                menu::show(button, None, items, || {});
            });
            buttons.append(&more);
        }
        buttons.set_sensitive(plan.current().is_none_or(|p| p.state == "active" || (p.state == "paused" && o.status == Status::InProgress)));
        place.append(&buttons);
        place
    }

    fn step(&self, step: Step, project: i64, plan_id: i64, key: &str, over: &gtk::Button) {
        let plan = self.plan.borrow().clone();
        let Some(plan) = plan else { return };
        let Some(o) = plan.objective(key).cloned() else { return };
        let scope = plan.scope();
        if project != scope.project || plan_id != scope.plan_id { return; }
        match step {
            Step::HandOver => (self.act)(Act::HandOver { scope, key: key.into() }),
            Step::ShowTerminal => (self.act)(Act::ShowTerminal(o.terminal)),
            Step::TellAgent => (self.act)(Act::TellAgent { terminal: o.terminal, text: plan::brief(&plan, key) }),
            Step::Edit => self.open_form(key),
            Step::Remove => (self.act)(Act::Remove { scope, key: key.into(), title: o.title }),
            Step::Block | Step::Cancel => {
                let (weak, key) = (self.me.clone(), key.to_string());
                menu::ask(over, if step == Step::Block { "What is it blocked by?" } else { "Why is it cancelled?" }, move |note| {
                    if let Some(view) = weak.upgrade()
                        && let Some(ask) = status_ask(step, scope, &key, note) {
                            view.send(ask, Waiting::Other);
                        }
                });
            }
            _ => {
                if let Some(ask) = status_ask(step, scope, key, "") {
                    self.send(ask, Waiting::Other);
                }
            }
        }
    }

    /// The form for this objective, or for a new one (`key` empty), in the objective's place.
    fn open_form(&self, key: &str) {
        let plan = self.plan.borrow().clone().unwrap_or_default();
        let o = plan.objective(key).cloned().unwrap_or_else(|| Objective { kind: "build".into(), ..Default::default() });
        let root = gtk::Box::new(gtk::Orientation::Vertical, 8);
        root.add_css_class("abel-plan-one");
        let question = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        question.add_css_class("abel-plan-note");
        question.set_visible(false);
        let says = label("Your changes are not saved. Leave them?", "abel-empty-text");
        says.set_hexpand(true);
        let (leave, stay) = (flat("Leave them", ""), flat("Stay", ""));
        question.append(&says);
        question.append(&leave);
        question.append(&stay);
        root.append(&label(if key.is_empty() { "A new objective" } else { "Edit the objective" }, "abel-plan-head"));
        let field = |name: &str| label(name, "abel-plan-small");
        let title = gtk::Entry::new();
        title.set_text(&o.title);
        title.set_max_length(80);
        root.append(&field("Title: a result somebody can check"));
        root.append(&title);
        let (goal_place, goal) = writing("Goal", 70);
        goal.buffer().set_text(&o.goal);
        root.append(&field("Goal"));
        root.append(&goal_place);
        let (checks_place, checks) = writing("Done when", 70);
        checks.buffer().set_text(&o.done_when.join("\n"));
        root.append(&field("It is done when: one check a line, at most six"));
        root.append(&checks_place);
        let kind = gtk::DropDown::from_strings(&KINDS);
        kind.set_selected(KINDS.iter().position(|one| *one == o.kind).unwrap_or(0) as u32);
        let (agents, at) = agent_choices(&plan.agents, &o.agent);
        let agent = gtk::DropDown::from_strings(&agents.iter().map(|(_, name)| name.as_str()).collect::<Vec<_>>());
        agent.set_selected(at as u32);
        agent.update_property(&[gtk::accessible::Property::Label("The agent it is for")]);
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        for (name, widget) in [("Kind", kind.clone().upcast::<gtk::Widget>()), ("Agent", agent.clone().upcast())] {
            let name = field(name);
            name.set_wrap(false);
            line.append(&name);
            line.append(&widget);
        }
        root.append(&line);
        let has_parts = plan.objectives.iter().any(|one| one.parent == key && !key.is_empty());
        let mut parents = vec![String::new()];
        parents.extend(plan.objectives.iter().filter(|one| one.parent.is_empty() && one.key != key && !has_parts).map(|one| one.key.clone()));
        let names: Vec<String> = parents.iter().map(|k| if k.is_empty() { "no whole: it stands on its own".to_string() } else { format!("a part of {k} {}", plan.objective(k).map_or("", |one| one.title.as_str())) }).collect();
        let parent = gtk::DropDown::from_strings(&names.iter().map(String::as_str).collect::<Vec<_>>());
        parent.set_selected(parents.iter().position(|k| *k == o.parent).unwrap_or(0) as u32);
        root.append(&field("Part of"));
        root.append(&parent);
        let mut needs = Vec::new();
        let others: Vec<&Objective> = plan.objectives.iter().filter(|one| one.key != key).collect();
        if !others.is_empty() {
            root.append(&field("It needs the result of"));
            for one in others {
                let tick = gtk::CheckButton::with_label(&format!("{} {}", one.key, one.title));
                tick.set_active(o.needs.contains(&one.key));
                root.append(&tick);
                needs.push((one.key.clone(), tick));
            }
        }
        // Under what scrolls: the refusal and the buttons stay in sight.
        let problem = label("", "abel-plan-problem");
        problem.set_visible(false);
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 6);
        let (save, away) = (flat("Save", ""), flat("Discard", ""));
        save.add_css_class("yes");
        buttons.append(&save);
        buttons.append(&away);
        if !key.is_empty() && o.leaf && o.status != Status::InProgress && !has_parts {
            let remove = flat("Remove", "");
            remove.add_css_class("away");
            let key = key.to_string();
            let scope = plan.scope();
            self.press(&remove, move |view, button| {
                if view.scope() != Some(scope) { return; }
                view.form.take();
                view.step(Step::Remove, scope.project, scope.plan_id, &key, button);
                view.draw();
            });
            buttons.append(&remove);
        }
        let scroller = gtk::ScrolledWindow::new();
        scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroller.set_vexpand(true);
        scroller.set_child(Some(&root));
        let whole = gtk::Box::new(gtk::Orientation::Vertical, 8);
        whole.set_vexpand(true);
        question.set_margin_start(22);
        whole.append(&question);
        whole.append(&scroller);
        problem.set_margin_start(22);
        buttons.set_margin_start(22);
        whole.append(&problem);
        whole.append(&buttons);
        let form = Form { root: whole, key: key.to_string(), title, goal, checks, kind, agent, agents, parent, parents, needs, problem, question, saved: Fields::default() };
        let saved = form.fields();
        self.form.replace(Some(Form { saved, ..form }));
        let scope = plan.scope();
        self.press(&save, move |view, _| {
            let asked = view.form.borrow().as_ref().map(|form| form_ask(scope, &form.key, &form.fields()));
            match asked {
                Some(Ok(ask)) => {
                    let before = view.plan.borrow().as_ref().map(|plan| plan.objectives.iter().map(|o| o.key.clone()).collect()).unwrap_or_default();
                    view.send(ask, Waiting::Save(before));
                }
                Some(Err(why)) => {
                    view.problem.replace(why);
                    view.draw();
                }
                None => {}
            }
        });
        let close = |view: &PlanView, _: &gtk::Button| {
            view.form.take();
            view.problem.borrow_mut().clear();
            view.draw();
        };
        self.press(&away, close);
        self.press(&leave, close);
        self.press(&stay, |view, _| {
            let question = view.form.borrow().as_ref().map(|form| form.question.clone());
            if let Some(question) = question {
                question.set_visible(false);
            }
        });
        self.problem.borrow_mut().clear();
        self.draw();
        let title = self.form.borrow().as_ref().map(|form| form.title.clone());
        if let Some(title) = title {
            title.grab_focus(); // the owner pressed Edit or Add: the typing goes here
        }
    }
}

fn plain(label: &gtk::Label, text: &str) {
    label.set_text(text);
    label.set_visible(!text.is_empty());
}

/// The class that colours a mark: amber only for "you are needed".
fn class(mark: Mark) -> &'static str {
    match mark {
        Mark::Needs => "needs",
        Mark::Check => "check",
        _ => "plain",
    }
}

fn icon_of(step: Step) -> &'static str {
    match step {
        Step::MarkDone => "check",
        Step::TakeBack | Step::OpenAgain => "undo",
        Step::DoItMyself => "pen",
        Step::Block => "o-blocked",
        Step::Cancel => "o-cancelled",
        Step::Edit => "pen",
        Step::Remove => "bin",
        Step::TellAgent => "send",
        Step::ShowTerminal => "term",
        Step::HandOver => "send",
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn project_instructions() {
        for text in ["", "Short", "Multiple\n\nparagraphs"] {
            assert!(instruction_status(text).1);
        }
        assert_eq!(instruction_preview("Multiple\n\nparagraphs"), "Multiple paragraphs");
        let text = "é".repeat(MAX_INSTRUCTIONS);
        assert_eq!(instruction_status(&text), ("4000 / 4000 characters".into(), true));
        let (message, valid) = instruction_status(&(text + "x"));
        assert!(!valid && message.contains("1 over the limit"));
        let (message, valid) = instruction_status("bad\u{200b}");
        assert!(!valid && message.contains("U+200B"));
    }

    #[test]
    fn a_proposal_is_read_whole_before_it_is_taken() {
        let o = Objective { goal: "Each flow gets a bar.".into(), done_when: vec!["a capture shows it".into(), "the tests pass".into()], kind: "build".into(), ..Default::default() };
        assert_eq!(read_out(&o, &[]), "Each flow gets a bar.\nDone when: a capture shows it; the tests pass.\nbuild work, for any agent");
        assert_eq!(read_out(&Objective { goal: String::new(), agent: "codex".into(), ..o }, &[Offered { key: "codex".into(), name: "Codex".into(), ..Default::default() }]), "Done when: a capture shows it; the tests pass.\nbuild work, for Codex");
    }

    #[test]
    fn only_this_projects_terminals_are_seen() {
        use crate::desk::{Project, Terminal};
        let one = |id: &str, state| Terminal { id: id.into(), title: format!("Codex {id}"), state, ..Default::default() };
        let desk = |mine, other| Desk { projects: vec![Project { id: 1, terminals: vec![one("t1", mine)], ..Default::default() },
                                                       Project { id: 2, terminals: vec![one("t2", other)], ..Default::default() }], ..Default::default() }; // fmt: skip
        let before = seen(&desk(State::Working, State::Working), Some(1));
        assert_eq!(before, vec![("t1".to_string(), State::Working, "Codex t1".to_string())]);
        assert_eq!(seen(&desk(State::Working, State::Done), Some(1)), before, "another project's agent");
        assert_ne!(seen(&desk(State::Done, State::Working), Some(1)), before);
        assert!(seen(&desk(State::Done, State::Working), None).is_empty());
    }

    use super::*;
    use crate::desk::PlanLine;
    use crate::plan::Objective;

    fn o(key: &str, parent: &str, status: Status, leaf: bool) -> Objective {
        Objective { key: key.into(), title: format!("Do {key}"), parent: parent.into(), status, leaf, ..Default::default() }
    }

    #[test]
    fn the_form_becomes_the_line_the_core_takes() {
        let typed = Fields { title: "  Find names ".into(), goal: "In DNS\nand TLS".into(), checks: " it lists them \n\n  each once\n".into(), kind: "build".into(), needs: vec!["O1".into()], ..Default::default() };
        let Ok(Ask::ObjectiveSave { scope: Scope { project: 2, revision: 5, .. }, objective }) = form_ask(Scope { project: 2, revision: 5, ..Default::default() }, "O3", &typed) else { panic!() };
        assert_eq!((objective.key.as_str(), objective.title.as_str(), objective.goal.as_str(), objective.done_when.clone(), objective.needs.clone()),
                   ("O3", "Find names", "In DNS\nand TLS", vec!["it lists them".to_string(), "each once".to_string()], vec!["O1".to_string()]));
        assert!(form_ask(Scope { project: 2, revision: 5, ..Default::default() }, "", &Fields { title: " ".into(), ..typed.clone() }).unwrap_err().contains("title"));
        assert!(form_ask(Scope { project: 2, revision: 5, ..Default::default() }, "", &Fields { checks: " \n ".into(), ..typed.clone() }).unwrap_err().contains("check"));
        assert!(form_ask(Scope { project: 2, revision: 5, ..Default::default() }, "", &Fields { checks: "a\nb\nc\nd\ne\nf\ng".into(), ..typed.clone() }).unwrap_err().contains("six"));
        assert!(form_ask(Scope { project: 2, revision: 5, ..Default::default() }, "", &Fields { kind: String::new(), ..typed }).is_ok_and(|ask| crate::desk::line(&ask).contains("\"kind\":\"build\"")));
    }

    #[test]
    fn after_a_drop_the_next_one_is_chosen() {
        let plan = |keys: &[&str]| Plan { objectives: keys.iter().map(|key| o(key, "", Status::Pending, true)).collect(), ..Default::default() };
        let before = plan(&["O1", "O2", "O3"]);
        assert_eq!(after_drop(&before, "O2", &plan(&["O1", "O3"])), Some("O3".into()));
        assert_eq!(after_drop(&before, "O3", &plan(&["O1", "O2"])), Some("O2".into()));
        assert_eq!(after_drop(&plan(&["O1"]), "O1", &plan(&[])), None);
    }

    #[test]
    fn forgetting_says_that_the_plan_goes_too() {
        let with = Project { plan: Some(PlanLine { id: 0, stamp: 3, done: 0, of: 2 }), ..Default::default() };
        assert!(forget_note(&with).contains("plan"));
        assert_eq!(forget_note(&Project::default()), "");
    }

    #[test]
    fn steps_that_change_the_status() {
        let line = |step, note| status_ask(step, Scope { project: 1, ..Default::default() }, "O2", note).map(|ask| crate::desk::line(&ask));
        assert!(line(Step::MarkDone, "").unwrap().contains("\"status\":\"done\""));
        assert!(line(Step::TakeBack, "").unwrap().contains("\"status\":\"pending\"") && line(Step::OpenAgain, "").unwrap().contains("\"status\":\"pending\""));
        assert!(line(Step::DoItMyself, "").unwrap().contains("\"status\":\"in-progress\""));
        assert!(line(Step::Block, "no cable").unwrap().contains("\"note\":\"no cable\"") && line(Step::Cancel, "x").unwrap().contains("cancelled"));
        assert!([Step::HandOver, Step::ShowTerminal, Step::TellAgent, Step::Edit, Step::Remove].iter().all(|step| line(*step, "").is_none()));
    }

    #[test]
    fn progress_counts_leaves_that_are_not_cancelled() {
        let plan = Plan { objectives: vec![o("O1", "", Status::Done, false), o("O2", "O1", Status::Done, true), o("O3", "O1", Status::Cancelled, true), o("O4", "", Status::Pending, true)], ..Default::default() };
        assert_eq!(progress(&plan), "1 of 2 done");
    }

    #[test]
    fn rows_are_the_lists_order() {
        assert!(rows(&Plan::default()).is_empty());
    }
}

/// The real widget, worked by its own buttons, on a display nobody sees, with pictures of it:
/// `gtk4-broadwayd :7 & GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 PLAN_SHOTS=folder cargo test plan_view::by_hand -- --ignored --nocapture`
#[cfg(test)]
pub(crate) mod by_hand {
    use std::time::{Duration, Instant};

    use gtk::glib;

    use super::*;
    use crate::desk::{PlanLine, State, Terminal};
    use crate::plan::Draft;

    pub(crate) fn wait(ms: u64) {
        let (until, turning) = (Instant::now() + Duration::from_millis(ms), glib::MainContext::default());
        while Instant::now() < until {
            if !turning.iteration(false) {
                std::thread::sleep(Duration::from_millis(1));
            }
        }
    }

    pub(crate) fn texts(widget: &gtk::Widget) -> Vec<String> {
        let mut found = widget.downcast_ref::<gtk::Label>().map(|label| vec![label.text().to_string()]).unwrap_or_default();
        let mut child = widget.first_child();
        while let Some(one) = child {
            found.extend(texts(&one));
            child = one.next_sibling();
        }
        found
    }

    /// The innermost button with these words: a button holds its menu, whose buttons come first.
    pub(crate) fn button(widget: &gtk::Widget, words: &str) -> Option<gtk::Button> {
        let mut child = widget.first_child();
        while let Some(one) = child {
            if let Some(found) = button(&one, words) {
                return Some(found);
            }
            child = one.next_sibling();
        }
        widget.downcast_ref::<gtk::Button>().filter(|button| button.is_visible() && texts(widget).iter().any(|text| text == words)).cloned()
    }

    fn of<T: IsA<gtk::Widget>>(widget: &gtk::Widget) -> Vec<T> {
        let mut found: Vec<T> = widget.clone().downcast::<T>().into_iter().collect();
        let mut child = widget.first_child();
        while let Some(one) = child {
            found.extend(of::<T>(&one));
            child = one.next_sibling();
        }
        found
    }

    /// A picture of the widget as it is drawn, through cairo: no screen is read.
    pub(crate) fn save(widget: &impl IsA<gtk::Widget>, path: &str) {
        let paintable = gtk::WidgetPaintable::new(Some(widget));
        let renderer = gtk::gsk::CairoRenderer::new();
        renderer.realize_for_display(&WidgetExt::display(widget)).unwrap();
        let snapshot = gtk::Snapshot::new();
        paintable.snapshot(&snapshot, f64::from(widget.width()), f64::from(widget.height()));
        renderer.render_texture(snapshot.to_node().unwrap(), None).save_to_png(path).unwrap();
        renderer.unrealize();
    }

    fn agent(id: &str, state: State, objective: &str) -> Terminal {
        Terminal { id: id.into(), title: format!("Codex {}", &id[1..]), agent: "codex".into(), state, objective: objective.into(), ..Default::default() }
    }

    fn desk(stamp: i64) -> Desk {
        Desk { projects: vec![Project { id: 1, name: "packet-lab".into(), there: true, plan: Some(PlanLine { id: 0, stamp, done: 1, of: 9 }), folder: String::new(), terminals: vec![
            agent("t1", State::Working, "O3"), agent("t2", State::Waiting, "O4"), agent("t3", State::Done, "O5"), agent("t4", State::Failed, "O6")] },
            Project { id: 2, name: "homelab".into(), there: true, ..Default::default() }], ..Default::default() } // fmt: skip
    }

    fn one(key: &str, title: &str, status: Status, terminal: &str, needs: &[&str], parent: &str) -> Objective {
        Objective { key: key.into(), title: title.into(), goal: format!("What {title} means, said in a sentence or two so the agent knows where it ends."), kind: "build".into(),
                    done_when: vec!["a sample capture shows it".into(), "the tests pass".into()], needs: needs.iter().map(|n| n.to_string()).collect(), parent: parent.into(),
                    status, terminal: terminal.into(), there: !terminal.is_empty(), leaf: true, ..Default::default() } // fmt: skip
    }

    fn agents() -> Vec<Offered> {
        let one = |key: &str, name: &str, prompt| Offered { key: key.into(), name: name.into(), prompt, ..Default::default() };
        vec![one("claude", "Claude Code", true), one("codex", "Codex", true), one("agy", "Antigravity", false)]
    }

    fn plan(stamp: i64) -> Plan {
        let mut objectives = vec![
            one("O1", "Read a capture file", Status::Done, "", &[], ""),
            one("O2", "Group packets into flows", Status::Pending, "", &["O1"], ""),
            one("O3", "Find names in DNS and TLS", Status::InProgress, "t1", &["O1"], ""),
            one("O4", "Label flows by service", Status::InProgress, "t2", &["O1"], ""),
            one("O5", "Count bytes each way", Status::InProgress, "t3", &["O1"], ""),
            one("O6", "Spot retransmissions", Status::InProgress, "t4", &["O1"], ""),
            one("O7", "Read pcapng too", Status::InProgress, "t9", &["O1"], ""),
            one("O8", "Write the README", Status::InProgress, "", &[], ""),
            one("O9", "The timeline", Status::Pending, "", &[], ""),
            one("O10", "Draw one bar per flow", Status::Pending, "", &["O3"], "O9"),
            one("O11", "Export the timeline as SVG", Status::Blocked, "", &[], "O9"),
            one("O12", "A web page for it", Status::Cancelled, "", &[], ""),
        ];
        objectives[8].leaf = false;
        objectives[9].waits = vec!["O3".into()];
        objectives[1].waits = vec![];
        objectives[2].changed = true;
        objectives[10].note = "no cable to the lab switch".into();
        objectives[11].note = "the owner has one already".into();
        Plan { agents: agents(), plan_id: 0, plans: vec![], project: 1, goal: "See who talked to whom in a capture".into(), revision: 7, stamp, objectives, draft: None, wants: String::new() }
    }

    #[test]
    #[ignore]
    fn selector_keyboard_and_return() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"));
        gtk::init().unwrap();
        let asked = Rc::new(RefCell::new(Vec::new()));
        let sent = asked.clone();
        let view = PlanView::new(move |act| {
            if let Act::Ask(ask) = act { sent.borrow_mut().push(ask); }
        });
        view.root.set_visible(true);
        view.fit(540);
        view.show(&desk(11), None);
        let window = gtk::Window::builder().default_width(540).default_height(640).child(&view.root).build();
        window.present();
        let named = |id| Plan {
            plan_id: id,
            plans: vec![
                plan::Summary { id: 1, name: "Lab".into(), state: "active".into(), done: 2, of: 8, running: 1 },
                plan::Summary { id: 2, name: "Second".into(), state: "active".into(), ..Default::default() },
                plan::Summary { id: 3, name: "Past".into(), state: "archived".into(), ..Default::default() },
            ],
            ..plan(11)
        };
        view.take(named(1));
        view.choose(1, "O3");
        assert_eq!(view.selector.tooltip_text().unwrap().as_str(), "Lab · active · 2/8 (25%) · 1 running");
        assert!(view.selector.grab_focus());
        view.selector.popup();
        wait(80);
        let pop = view.selector.popover().unwrap();
        let search = of::<gtk::SearchEntry>(pop.upcast_ref()).pop().unwrap();
        assert!(search.grab_focus());
        let past = of::<gtk::Button>(pop.upcast_ref()).into_iter().find(|row| row.tooltip_text().is_some_and(|s| s.starts_with("Past"))).unwrap();
        assert!(!past.is_visible());
        of::<gtk::CheckButton>(pop.upcast_ref())[0].set_active(true);
        assert!(past.is_visible());
        search.set_text("sEc");
        search.emit_by_name::<()>("activate", &[]);
        assert!(matches!(asked.borrow().last(), Some(Ask::PlanManage { action: "select", target: 2, scope: Scope { plan_id: 1, stamp: 11, .. }, .. })));
        view.take(named(2));
        view.choose(1, "O1");
        view.take(named(1));
        assert_eq!(view.chosen.borrow().as_deref(), Some("O3"));
        view.show_terminal_plan(1, 2, "O2");
        view.take(named(1));
        view.take(named(2));
        assert_eq!(view.chosen.borrow().as_deref(), Some("O2"));
        window.close();
    }

    #[test]
    #[ignore]
    fn instructions_layout() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"));
        gtk::init().unwrap();
        let view = PlanView::new(|_| {});
        view.root.set_visible(true);
        view.fit(1000);
        view.show(&desk(11), Some("t1"));
        let window = gtk::Window::builder().default_width(1000).default_height(640).child(&view.root).build();
        window.present();
        let root = view.root.upcast_ref::<gtk::Widget>();
        view.take(plan(11));
        assert!(of::<gtk::Expander>(root).is_empty());
        let wants = "A B\n".repeat(999) + "café";
        let long = Plan { wants: wants.clone(), ..plan(11) };
        assert!(plan::brief(&long, "O1").contains(&wants));
        view.take(long);
        for map in [true, false] {
            view.set_lines_on(map);
            view.draw();
            // Allocate synchronously even when Broadway has no frame clock client.
            root.allocate(1000, 640, -1, None);
            let section = of::<gtk::Expander>(root).pop().unwrap();
            let preview = section.next_sibling().and_downcast::<gtk::Label>().unwrap();
            assert!(preview.is_visible() && preview.height() > 0 && preview.layout().line_count() <= 3);
            assert!(section.grab_focus());
            assert!(section.activate());
            root.allocate(1000, 640, -1, None);
            assert!(section.is_expanded() && !preview.is_visible());
            let scroll = section.child().and_downcast::<gtk::ScrolledWindow>().unwrap();
            assert!((1..=144).contains(&scroll.height()), "scroll height {}", scroll.height());
            assert!(scroll.vadjustment().upper() > scroll.vadjustment().page_size());
            assert!(texts(scroll.upcast_ref()).contains(&wants));
            assert!(view.body.last_child().unwrap().height() >= 300);
            assert!(window.height() <= 640);
            section.set_expanded(false);
        }
        view.edit_goal();
        let buffer = view.notes.1.buffer();
        assert_eq!(text_of(&buffer), wants);
        buffer.set_text("A\tB\r\nC");
        assert_eq!(text_of(&buffer), "A B\nC");
        assert!(texts(root).contains(&"5 / 4000 characters".to_string()));
        buffer.set_text(&"x".repeat(4001));
        button(root, "Save").unwrap().emit_clicked();
        assert!(matches!(*view.waiting.borrow(), Waiting::Nothing));
        window.close();
    }

    #[test]
    #[ignore]
    fn by_hand() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let asked: Rc<RefCell<Vec<String>>> = Rc::default();
        let into = asked.clone();
        let view = PlanView::new(move |act| into.borrow_mut().push(match act {
            Act::Ask(ask) => crate::desk::line(&ask),
            Act::ShowTerminal(id) => format!("show {id}"),
            Act::HandOver { key, .. } => format!("hand {key}"),
            Act::TellAgent { terminal, text } => format!("tell {terminal} {}", text.len()),
            Act::Remove { .. } | Act::Manage { .. } | Act::Clear { .. } => "clear".into(),
            Act::Remember => "remember".into(),
        })); // fmt: skip
        let frame = gtk::Box::new(gtk::Orientation::Vertical, 0);
        frame.add_css_class("abel-outer");
        frame.add_css_class("abel-app");
        frame.append(&view.root);
        let window = gtk::Window::builder().default_width(1500).default_height(860).child(&frame).build();
        let css = gtk::CssProvider::new();
        css.load_from_string(&format!("@define-color abel_accent #45e0a0; .abel-app {{ background: #07090c; color: #eceff4; }} {}{}{}{}{}{}{}{}", crate::chat::CSS, crate::app_window::CSS,
                                      crate::desk_list::CSS, crate::menu::CSS, crate::sheet::CSS, crate::agent_card::CSS, CSS, crate::lines_view::CSS)); // fmt: skip
        gtk::style_context_add_provider_for_display(&WidgetExt::display(&window), &css, 900);
        window.present();
        view.root.set_visible(true);
        let shots = std::env::var("PLAN_SHOTS").ok();
        let picture = |name: &str, width: i32| {
            view.fit(width);
            window.set_default_size(width, 860);
            frame.set_size_request(width, 860);
            wait(400);
            if let Some(folder) = &shots {
                save(&frame, &format!("{folder}/{name}.png"));
            }
        };
        view.set_lines_on(false); // the list first; the lines at the end
        let root: gtk::Widget = view.root.clone().upcast();
        let press = |words: &str| button(&root, words).unwrap_or_else(|| panic!("no button {words}: {:?}", texts(&root))).emit_clicked();

        // No plan: it asks once, and the two ways in.
        view.show(&Desk { projects: vec![Project { id: 1, name: "packet-lab".into(), there: true, ..Default::default() }], ..Default::default() }, None);
        assert_eq!(asked.borrow().as_slice(), [r#"{"project":1,"type":"plan_get"}"#]);
        view.take(Plan { project: 1, ..Default::default() });
        picture("none-1000", 1000);
        // A goal kept without objectives: its words come back into the boxes, so "Write it myself" cannot clear what is wanted.
        view.take(Plan { project: 1, goal: "Kept goal".into(), wants: "Kept wants".into(), revision: 1, ..Default::default() });
        assert_eq!((view.goal.text().as_str(), text_of(&view.notes.1.buffer()).as_str()), ("Kept goal", "Kept wants"));
        view.goal.set_text("");
        view.notes.1.buffer().set_text("");
        press("Draft it with ABEL");
        assert!(texts(&root).iter().any(|text| text.starts_with("Say the goal first")), "an empty goal is said, not sent");
        view.goal.set_text("See who talked to whom");
        press("Draft it with ABEL");
        assert!(asked.borrow().last().unwrap().contains("plan_draft"));
        // Drafting, then a proposal.
        view.take(Plan { project: 1, draft: Some(Draft { goal: "See who talked to whom".into(), working: true, titles: vec!["Read a capture file".into(), "Group packets into flows".into()], ..Default::default() }), ..Default::default() });
        picture("drafting-1000", 1000);
        let proposal = Plan { draft: Some(Draft { goal: "See who talked to whom".into(), objectives: plan(1).objectives.into_iter().map(|o| Objective { status: Status::Pending, terminal: String::new(), ..o }).collect(), ..Default::default() }), ..Plan { project: 1, ..Default::default() } };
        view.take(proposal);
        picture("proposal-1000", 1000);
        press("Use this plan");
        assert!(asked.borrow().last().unwrap().contains("plan_accept"));

        // A plan, with every mark, at three widths. The stamp moves: asked again, once.
        let before = asked.borrow().len();
        view.show(&desk(11), Some("t1"));
        view.show(&desk(11), Some("t1"));
        assert_eq!(asked.borrow().len(), before + 1);
        view.take(Plan { wants: "Only Python, and no cloud.\nThe owner checks every merge.".into(), ..plan(11) });
        for width in [1500, 1000] {
            picture(&format!("plan-{width}"), width);
        }
        assert!(texts(&root).iter().any(|text| text.starts_with("Only Python, and no cloud.")), "what the owner wants stands under the goal");
        // The goal and what the owner wants, edited in place; a desk that moves meanwhile leaves what is typed alone.
        view.edit_goal();
        assert_eq!((view.goal.text().as_str(), text_of(&view.notes.1.buffer()).as_str()), ("See who talked to whom in a capture", "Only Python, and no cloud.\nThe owner checks every merge."));
        view.notes.1.buffer().set_text("Only Rust.");
        view.notes.1.grab_focus();
        wait(50);
        let mut moved = desk(11);
        moved.projects[0].terminals[0].state = State::Waiting;
        view.show(&moved, Some("t1"));
        view.take(Plan { wants: "Only Python, and no cloud.\nThe owner checks every merge.".into(), ..plan(11) });
        wait(50);
        assert!(view.notes.1.has_focus() && text_of(&view.notes.1.buffer()) == "Only Rust.", "an answer meanwhile keeps the editor and its keyboard");
        picture("goal-edit-1000", 1000);
        // What is typed stays: an objective chosen from a terminal's head, another project asked for.
        view.choose(1, "O3");
        press("homelab");
        assert!(button(&root, "Save").is_some() && text_of(&view.notes.1.buffer()) == "Only Rust." && view.project.get() == Some(1), "typed words are not dropped");
        assert!(texts(&root).iter().any(|text| text.starts_with("Save or cancel")), "and it says why");
        press("Save");
        assert_eq!(asked.borrow().last().unwrap(), r#"{"goal":"See who talked to whom in a capture","plan_id":0,"project":1,"revision":7,"stamp":11,"type":"plan_goal","wants":"Only Rust."}"#);
        view.take(Plan { wants: "Only Rust.".into(), ..plan(11) });
        assert!(button(&root, "Save").is_none() && texts(&root).iter().any(|text| text == "Only Rust."), "saved: the plan again");
        // Saved while a plan asked for earlier is on its way: that answer is not the save's, and a refusal after it is shown.
        view.edit_goal();
        view.notes.1.buffer().set_text("Only Rust.\tTabbed");
        view.opened();
        press("Save");
        view.take(Plan { wants: "Only Rust.".into(), ..plan(11) });
        assert!(button(&root, "Save").is_some(), "an answer that is not the save's leaves the editor open");
        assert!(view.failed(1, "What you want is plain text, at most 4000 characters."));
        assert!(texts(&root).iter().any(|text| text.starts_with("What you want is plain text")));
        press("Cancel");
        assert!(button(&root, "Save").is_none());
        // Chosen: the one with the changed brief.
        press("Find names in DNS and TLS");
        picture("chosen-1500", 1500);
        press("Tell the agent");
        assert!(asked.borrow().last().unwrap().starts_with("tell t1"));
        // Narrow: the objective takes the list's place, and comes back.
        picture("narrow-open-620", 620);
        press("All objectives");
        picture("narrow-list-620", 620);
        press("Count bytes each way");
        assert!(texts(&root).iter().any(|text| text == "ready for your check"));
        press("More");
        wait(200);
        assert!(button(&root, "Mark done").unwrap().ancestor(gtk::Popover::static_type()).is_some());
        press("Mark done");
        assert!(asked.borrow().last().unwrap().contains(r#""status":"done""#), "{:?}", asked.borrow());
        view.fit(1500);
        // The form: typed text survives a desk and a plan that change meanwhile; a refusal stands above its buttons.
        press("Add an objective");
        let entry = of::<gtk::Entry>(&root).into_iter().find(|entry| WidgetExt::is_visible(entry)).unwrap();
        entry.set_text("Check the timestamps");
        entry.grab_focus();
        let mut working = desk(12);
        working.projects[0].terminals[0].state = State::Waiting;
        view.show(&working, Some("t1"));
        view.take(plan(12));
        wait(50);
        assert!(entry.has_focus() || entry.first_child().is_some_and(|text| text.has_focus()), "typing goes on in the form while agents move");
        assert_eq!(of::<gtk::Entry>(&root).into_iter().find(|entry| WidgetExt::is_visible(entry)).unwrap().text(), "Check the timestamps");
        press("Save");
        assert!(texts(&root).iter().any(|text| text.starts_with("Write at least one check")));
        let views = of::<gtk::TextView>(&root);
        views[1].buffer().set_text("every packet is in order\nnone is from the future");
        let whose = of::<gtk::DropDown>(&root).into_iter().find(|list| list.model().is_some_and(|names| names.n_items() == 4)).expect("the list of agents");
        assert_eq!(whose.selected(), 0, "any agent, until one is chosen");
        whose.set_selected(1);
        press("Save");
        assert!(asked.borrow().last().unwrap().contains("objective_save") && asked.borrow().last().unwrap().contains(r#""agent":"claude""#), "{:?}", asked.borrow().last());
        entry.grab_focus();
        assert!(view.failed(1, "O13 needs itself, its whole or one of its parts."));
        wait(50);
        assert!(entry.has_focus() || entry.first_child().is_some_and(|text| text.has_focus()), "a refusal keeps the keyboard where it was");
        picture("form-refused-1000", 1000);
        // Leaving with changes not saved asks first.
        press("homelab");
        assert!(button(&root, "Leave them").is_some());
        press("Stay");
        press("Discard");
        // A desk that moved elsewhere does not draw the list again: what has the keyboard keeps it.
        let row = button(&root, "Read a capture file").unwrap();
        row.grab_focus();
        let mut elsewhere = desk(12);
        elsewhere.projects[1].terminals.push(agent("t8", State::Working, ""));
        view.show(&elsewhere, Some("t1"));
        assert!(row.has_focus() && row.parent().is_some());
        // Forty objectives.
        let many = Plan { objectives: (1..=40).map(|n| one(&format!("O{n}"), &format!("Objective number {n} of the plan"), if n % 3 == 0 { Status::Done } else { Status::Pending }, "", if n > 1 { &["O1"] } else { &[] }, "")).collect(), stamp: 13, ..plan(13) };
        view.take(many);
        picture("forty-1500", 1500);
        let began = Instant::now();
        for _ in 0..20 {
            view.show(&desk(13), Some("t1")); // a desk that changed elsewhere: the list is drawn again
            wait(0);
        }
        eprintln!("a desk with forty objectives shown: {:.1} ms", began.elapsed().as_secs_f64() * 1000.0 / 20.0);
        assert_eq!(progress(view.plan.borrow().as_ref().unwrap()), "13 of 40 done");

        // The lines: the switch is remembered, the picture takes the list's place, the chosen one stands beside it.
        press("Map");
        assert_eq!(asked.borrow().last().unwrap(), "remember");
        assert!(view.lines_on() && view.lines.root.parent().is_some());
        view.take(plan(11));
        for width in [1640, 1500, 1000, 760] {
            picture(&format!("lines-{width}"), width);
        }
        let side = |width: i32| {
            picture(&format!("lines-{width}"), width);
            view.lines.root.parent().and_downcast::<gtk::Box>().map(|both| both.orientation())
        };
        assert_eq!(side(1000), Some(gtk::Orientation::Horizontal), "room enough: beside it");
        assert_eq!(side(900), Some(gtk::Orientation::Vertical), "less: the chosen one under the lines, the map keeps its width");
        picture("lines-620", 620);
        assert!(view.lines.root.parent().is_none(), "under 760 only the list");
        assert!(button(&root, "All objectives").is_some() || button(&root, "Find names in DNS and TLS").is_some());
        picture("lines-1000", 1000);
        // Chosen on the lines: the place beside shows it; Enter takes the keyboard to its next button.
        view.lines.focus();
        (view.lines.chosen)("O5", true);
        assert!(texts(&root).iter().any(|text| text.contains("O5  Count bytes each way")));
        let next = button(&root, "Show terminal").unwrap();
        assert!(next.has_focus(), "Enter: the keyboard on the next button");
        let mut other = desk(11);
        other.projects[0].terminals[1].state = State::Done;
        other.projects[0].terminals[1].title = "Something else".into();
        view.show(&other, Some("t1"));
        wait(50);
        assert!(button(&root, "Show terminal").unwrap() == next && next.has_focus(), "another agent that moves leaves the panel as it is");
        // A desk that moves while the lines have the keyboard: they keep it, and stay where they are.
        view.lines.focus();
        wait(50);
        let mut moved = desk(11);
        moved.projects[0].terminals[1].state = State::Working;
        view.show(&moved, Some("t1"));
        wait(50);
        assert!(view.lines.has_focus(), "a desk that moves leaves the lines and their keyboard alone");
        picture("lines-moved-1000", 1000);
        // One objective, and the goal.
        view.take(Plan { objectives: plan(11).objectives.into_iter().take(1).collect(), stamp: 12, ..plan(12) });
        picture("lines-one-1000", 1000);
        // Forty objectives: it opens where the work is, at full size.
        view.take(Plan { objectives: (1..=40).map(|n| one(&format!("O{n}"), &format!("Objective number {n} of the plan"), if n < 14 { Status::Done } else if n == 14 { Status::InProgress } else { Status::Pending }, if n == 14 { "t1" } else { "" }, if n > 1 { &[][..] } else { &[] }, "")).enumerate().map(|(i, mut o)| { if i > 0 { o.needs = vec![format!("O{}", if i % 4 == 0 { i / 2 } else { i })]; } o }).collect(), stamp: 14, ..plan(14) });
        picture("lines-forty-1640", 1640);
        {
            let state = view.lines.state.borrow();
            let x = state.view.x + 5.0 * crate::lines_view::GAP.0 * state.view.k;
            assert!(x > 0.0 && x < state.size.0 && state.view.k >= 0.75, "the work is in view, large enough to read: {x} {:?}", state.view);
        }

        // A hand-off, filmed: O3's train travels, waits for the owner in amber, arrives.
        view.take(plan(11));
        for (n, state) in [State::Working, State::Waiting, State::Done].into_iter().enumerate() {
            let mut now = desk(11);
            now.projects[0].terminals[0].state = state;
            view.show(&now, Some("t1"));
            picture(&format!("lines-train-{}", n + 1), 1000);
        }
        view.show(&desk(11), Some("t1"));
        let lines = view.lines.clone();
        let at = |key: &str| {
            let state = lines.state.borrow();
            let v = view.plan.borrow().as_ref().unwrap().objectives.iter().position(|o| o.key == key).unwrap();
            state.screen(state.place(v))
        };
        // Choosing with the pointer, and the core answers in the middle of the click.
        lines.pressed(at("O2"));
        lines.pointed(Some((30.0, 30.0))); // where the press was counts, not where the pointer went after
        view.take(plan(11));
        lines.released();
        assert_eq!(view.chosen.borrow().as_deref(), Some("O2"));
        assert!(texts(&root).iter().any(|text| text.contains("O2  Group packets into flows")));
        // Dragging, with an answer in the middle: the drag goes on from where it began.
        lines.pressed((30.0, 30.0));
        let began = lines.state.borrow().view;
        lines.dragged(60.0, 10.0);
        view.take(plan(11));
        view.show(&moved, Some("t1"));
        lines.dragged(90.0, 20.0);
        lines.released();
        let after = lines.state.borrow().view;
        assert!((after.x - began.x - 90.0).abs() < 1e-6 && (after.y - began.y - 20.0).abs() < 1e-6, "{began:?} {after:?}");
        assert_eq!(view.chosen.borrow().as_deref(), Some("O2"), "a drag chooses nothing");
        // Zooming, with an answer in the middle: it stays as zoomed.
        lines.zoom_by(1.3, Some(at("O3")));
        let zoomed = lines.state.borrow().view;
        view.take(plan(11));
        assert_eq!(lines.state.borrow().view, zoomed);
        // Less motion: one still picture, no clock.
        if let Some(settings) = gtk::Settings::default() {
            settings.set_gtk_enable_animations(false);
            lines.fit_all();
            picture("lines-still-1000", 1000);
            assert!(lines.clock.borrow().is_none(), "with less motion nothing runs");
            settings.set_gtk_enable_animations(true);
        }
        // A desk that brings nothing new leaves the standing picture as it is.
        let same = view.plan.borrow().clone().unwrap();
        lines.take(&same, &desk(11));
        let drawn = lines.state.borrow().drawn;
        lines.take(&same, &desk(11));
        assert_eq!(lines.state.borrow().drawn, drawn, "nothing new, nothing drawn again");
        // What one moving picture costs, three trains on it (the standing picture is kept).
        let surface = gtk::cairo::ImageSurface::create(gtk::cairo::Format::ARgb32, 1204, 750).unwrap();
        let cr = gtk::cairo::Context::new(&surface).unwrap();
        lines.paint(&cr, 1204.0, 750.0);
        let began = Instant::now();
        for _ in 0..60 {
            lines.state.borrow_mut().time += 0.033;
            lines.paint(&cr, 1204.0, 750.0);
        }
        eprintln!("a moving picture of the lines: {:.2} ms", began.elapsed().as_secs_f64() * 1000.0 / 60.0);
        window.destroy();
    }
}
