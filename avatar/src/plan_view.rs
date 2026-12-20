//! The Plan tab: a project's objectives, the one that is chosen, the form to edit one, and the brain's proposal.
//! It asks for the plan when the tab opens and when the stamp in `desk` moves, never on a clock. Nothing in it takes
//! the focus from a terminal: only a click here moves it.

use std::collections::HashMap;
use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};

use gtk::glib;
use gtk::prelude::*;
use gtk4 as gtk;

use crate::agent_card::{text_of, writing};
use crate::desk::{Ask, Desk, Offered, Project, State};
use crate::desk_list::flat;
use crate::lines_view::LinesView;
use crate::menu;
use crate::plan::{self, agent_choices, capital, rows, whom, Edit, Objective, Plan, Scope, Status, Step};
use crate::plan_head::{Head, Press, Under};
use crate::plan_list::ListView;
use crate::plan_panel::{self, Place};
use crate::plan_parts::{column, keep_scroll, line, mark_icon, modest, prose, row};
use crate::plan_picker::Pick;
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
    counter.set_margin_top(6);
    place.append(&counter);
    place.remove_css_class("abel-write");
    if let Some(scroller) = view.parent() {
        scroller.add_css_class("abel-write"); // the frame is round what is written, the counter under it
    }
    buffer.connect_changed(move |buffer| {
        let (status, valid) = instruction_status(&text_of(buffer));
        counter.set_text(&status);
        counter.set_css_classes(&[if valid { "abel-plan-small" } else { "abel-plan-problem" }]);
    });
    (place, view)
}

/// The goal, written over as many lines as it needs; it has no lines of its own.
struct Goal {
    place: gtk::Box,
    view: gtk::TextView,
}

impl Goal {
    fn new() -> Goal {
        let (place, view) = writing("The plan's goal", 78);
        place.set_vexpand(false);
        view.buffer().connect_insert_text(|buffer, at, text| {
            if text.contains(['\r', '\n', '\t']) {
                buffer.stop_signal_emission_by_name("insert-text");
                buffer.insert(at, &text.replace("\r\n", " ").replace(['\r', '\n', '\t'], " "));
            }
        });
        Goal { place, view }
    }

    fn text(&self) -> String {
        text_of(&self.view.buffer())
    }

    fn set_text(&self, words: &str) {
        self.view.buffer().set_text(words);
    }

    fn grab_focus(&self) -> bool {
        self.view.grab_focus()
    }
}

/// Under this width the chosen objective takes the list's place, with a way back.
pub const NARROW: i32 = 760;
/// The chosen objective's place beside the lines or the list.
const PANEL: i32 = 384;
/// Under this the chosen objective goes under the lines, not beside them: the map keeps at least 560 px.
const SIDE: i32 = PANEL + 580;
const KINDS: [&str; 5] = ["build", "fix", "review", "research", "write"];

/// The widest a form or a text is drawn: longer lines are hard to read.
const COLUMN: i32 = 660;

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
    let kind = format!("{} work, for {who}{}", o.kind, if o.needs.is_empty() { String::new() } else { format!(", after {}", o.needs.join(", ")) });
    [o.goal.as_str(), &done, &kind].iter().filter(|part| !part.is_empty()).copied().collect::<Vec<_>>().join("\n")
}

/// What the list shows of the desk: the chosen project's terminals, their state and title. Only a change in it draws the list again.
pub fn seen(desk: &Desk, project: Option<i64>) -> Vec<(String, State, String)> {
    let terminals = desk.projects.iter().filter(|one| Some(one.id) == project).flat_map(|one| &one.terminals);
    terminals.map(|one| (one.id.clone(), one.state, one.title.clone())).collect()
}

/// The place for the chosen objective shows this, unless it already shows the same: then its keyboard and scroll stay.
/// `same`: it is the objective that stood there, with something new in it, and is read on from where it was.
fn put(holder: &gtk::Box, new: &gtk::Box, same: bool) {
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
    let scroll = |one: &gtk::Widget| one.first_child().and_then(|top| top.next_sibling()).and_downcast::<gtk::ScrolledWindow>();
    if let Some(old) = holder.first_child() {
        let (mut was, mut now) = (Vec::new(), Vec::new());
        words(&old, &mut was);
        words(new.upcast_ref(), &mut now);
        if was == now {
            return;
        }
        if let (true, Some(old), Some(new)) = (same, scroll(&old), scroll(new.upcast_ref())) {
            keep_scroll(&new, old.vadjustment().value());
        }
        // The keyboard goes on from the same button: the one with its words, or the one in its place (a link to an
        // objective that has moved on has other words).
        let (mut were, mut are) = (Vec::new(), Vec::new());
        buttons(&old, &mut were);
        buttons(new.upcast_ref(), &mut are);
        let at = were.iter().position(|(_, button)| button.is_focus()).filter(|_| same);
        holder.remove(&old);
        holder.append(new);
        if let Some(at) = at {
            let next = are.iter().find(|(words, _)| *words == were[at].0).or_else(|| are.get(at).filter(|_| are.len() == were.len())).or(are.last());
            next.map(|(_, button)| button.grab_focus());
        }
        return;
    }
    holder.append(new);
}

/// Every button in it that can be pressed, in order, with its words.
fn buttons(widget: &gtk::Widget, out: &mut Vec<(String, gtk::Button)>) {
    fn said(widget: &gtk::Widget) -> String {
        let own = widget.downcast_ref::<gtk::Label>().map(|label| label.label().to_string()).unwrap_or_default();
        std::iter::successors(widget.first_child(), |one| one.next_sibling()).fold(own, |all, one| all + &said(&one))
    }
    if let Some(button) = widget.downcast_ref::<gtk::Button>().filter(|button| button.is_sensitive()) {
        return out.push((said(widget), button.clone()));
    }
    std::iter::successors(widget.first_child(), |one| one.next_sibling()).for_each(|one| buttons(&one, out));
}

struct Position {
    chosen: Option<String>,
    open: bool,
    lines: bool,
    expanded: bool,
    unsaved: Option<(i64, String, String)>,
}

pub struct PlanView {
    pub root: gtk::Box,
    head: Rc<Head>,
    /// Why something was refused, under the header.
    strip: gtk::Label,
    body: gtk::Box,
    positions: RefCell<HashMap<i64, Position>>,
    destination: RefCell<Option<(i64, i64, String)>>,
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
    width: Cell<i32>,
    /// What the list last showed of the desk.
    seen: RefCell<Vec<(String, State, String)>>,
    problem: RefCell<String>,
    waiting: RefCell<Waiting>,
    goal: Goal,
    notes: (gtk::Box, gtk::TextView),
    expanded_project: Cell<Option<i64>>,
    /// The goal and what the owner wants, being edited over the plan: the editor and its problem line.
    editor: RefCell<Option<(gtk::Box, gtk::Label)>>,
    /// The plan as lines, shown in the list's place where there is room for it.
    lines: Rc<LinesView>,
    lines_on: Cell<bool>,
    list: Rc<ListView>,
    /// While a plan is shown: how it is laid out, and the place of the chosen objective with whose it is.
    laid: Cell<Option<Shape>>,
    panel: RefCell<Option<(gtk::Box, Option<String>)>>,
    /// The column of words or fields that is shown, if one is: it follows the width.
    column: glib::WeakRef<gtk::Box>,
    act: Box<dyn Fn(Act)>,
    me: Weak<PlanView>,
}

/// What stands where, for a plan with objectives.
#[derive(Debug, Clone, Copy, PartialEq)]
struct Shape {
    /// The lines, the list, or neither: the chosen objective alone.
    lines: bool,
    list: bool,
    panel: Option<Place>,
}

fn shape(width: i32, lines: bool, open: bool) -> Shape {
    match width {
        ..NARROW => Shape { lines: false, list: !open, panel: open.then_some(Place::Alone) },
        NARROW..SIDE => Shape { lines, list: !lines, panel: Some(if lines { Place::Under } else { Place::Beside }) },
        _ => Shape { lines, list: !lines, panel: Some(Place::Beside) },
    }
}

impl PlanView {
    pub fn new(act: impl Fn(Act) + 'static) -> Rc<PlanView> {
        let root = column(0);
        root.add_css_class("abel-plan");
        root.set_vexpand(true);
        root.set_hexpand(true);
        root.set_visible(false);
        let body = column(0);
        body.set_vexpand(true);
        let strip = prose("", "abel-plan-problem");
        strip.add_css_class("strip");
        strip.set_visible(false);
        let goal = Goal::new();
        let notes = instruction_editor();
        Rc::new_cyclic(|me: &Weak<PlanView>| {
            let weak = me.clone();
            let head = Head::new(move |press, button| {
                if let Some(view) = weak.upgrade() {
                    view.pressed(press, button);
                }
            });
            root.append(&head.root);
            root.append(&strip);
            root.append(&body);
            let chose = |me: &Weak<PlanView>| {
                let weak = me.clone();
                move |key: &str, next: bool| {
                    if let Some(view) = weak.upgrade() {
                        view.chose(key, next);
                    }
                }
            };
            PlanView {
                lines: LinesView::new(chose(me)), list: ListView::new(chose(me)), lines_on: Cell::new(true), laid: Cell::default(), panel: RefCell::default(), column: glib::WeakRef::new(),
                positions: RefCell::default(), destination: RefCell::default(), root, head, strip, body, project: Cell::default(), projects: RefCell::default(), desk: RefCell::default(), plan: RefCell::default(), asked: Cell::new((0, 0, -1)),
                chosen: RefCell::default(), form: RefCell::default(), open: Cell::new(false), width: Cell::new(1000), seen: RefCell::default(), problem: RefCell::default(),
                waiting: RefCell::new(Waiting::Nothing), goal, notes, expanded_project: Cell::default(), editor: RefCell::default(), act: Box::new(act), me: me.clone(),
            }
        }) // fmt: skip
    }

    /// Something in the header.
    fn pressed(&self, press: Press, button: &gtk::Widget) {
        match press {
            Press::Project => self.projects_menu(button),
            Press::More => self.plan_menu(button),
            Press::Pick(Pick::New) => self.manage("create"),
            Press::Pick(Pick::Plan(id)) => {
                let Some(scope) = self.scope().filter(|scope| scope.plan_id != id) else { return };
                if self.leave_form() {
                    self.close_editor();
                    self.select(scope, id);
                }
            }
            Press::Lines(on) => {
                if self.lines_on.replace(on) != on {
                    (self.act)(Act::Remember);
                    self.draw();
                    if !on {
                        self.list.bring_in();
                    }
                }
            }
            Press::Add => self.open_form(""),
            Press::EditGoal => self.edit_goal(),
            Press::Instructions(open) => self.expanded_project.set(self.project.get().filter(|_| open)),
        }
    }

    /// An objective was chosen on the lines or in the list; `next`: with Enter, for its next step.
    fn chose(&self, key: &str, next: bool) {
        self.chosen.replace(Some(key.to_string()));
        self.open.set(true);
        if self.laid.get().is_some_and(|laid| laid.panel.is_some()) {
            self.panel_again();
        } else {
            self.draw(); // narrow: it takes the list's place
        }
        if next {
            self.next_button();
        }
    }

    fn projects_menu(&self, over: &gtk::Widget) {
        let chosen = self.project.get();
        let items = self.projects.borrow().iter().map(|(id, name)| {
            let (weak, id) = (self.me.clone(), *id);
            menu::one(if Some(id) == chosen { "check" } else { "folder" }, name.clone(), move || {
                if let Some(view) = weak.upgrade() {
                    view.go_to_project(id);
                }
            }).into()
        }).collect(); // fmt: skip
        menu::show(over, None, items, || {});
    }

    fn go_to_project(&self, id: i64) {
        if self.project.get() != Some(id) && self.leave_form() {
            self.close_editor();
            self.project.set(Some(id));
            self.plan.take();
            self.chosen.take();
            self.open.set(false);
            self.ask_plan(id);
            self.name_project();
            self.draw();
        }
    }

    /// Everything that can be done with the plan, what takes something away last.
    fn plan_menu(&self, over: &gtk::Widget) {
        let plan = self.plan.borrow().clone();
        let Some(plan) = plan else { return };
        let state = plan.current().map_or("active", |one| one.state.as_str()).to_string();
        let item = |icon, words: &str, action: &'static str| {
            let weak = self.me.clone();
            menu::one(icon, words, move || {
                if let Some(view) = weak.upgrade() {
                    view.manage(action);
                }
            })
        };
        let mut items: Vec<menu::Item> = Vec::new();
        if state == "active" {
            let weak = self.me.clone();
            items.push(menu::one("pen", "Edit goal and instructions…", move || weak.upgrade().into_iter().for_each(|view| view.edit_goal())).into());
        }
        let named = plan.current().is_some();
        if named {
            items.extend([item("plan", "Rename…", "rename").into(), item("copy", "Duplicate…", "duplicate").into(), menu::Item::Line]);
            match state.as_str() {
                "active" => items.extend([item("pause", "Pause", "pause").into(), item("check", "Complete", "complete").into()]),
                "archived" => items.push(item("undo", "Restore", "restore").into()),
                _ => items.push(item("undo", "Resume", "resume").into()),
            }
            if state != "archived" {
                items.push(item("archive", "Archive…", "archive").into());
            }
        }
        items.push(menu::Item::Line);
        if state == "active" {
            let (weak, scope) = (self.me.clone(), plan.scope());
            items.push(menu::one("close", "Clear goal, instructions and objectives…", move || {
                if let Some(view) = weak.upgrade().filter(|view| view.leave_form()) {
                    view.close_editor();
                    view.draw();
                    (view.act)(Act::Clear { scope });
                }
            }).away().into()); // fmt: skip
        }
        if named {
            items.push(item("bin", "Delete plan…", "delete").away().into());
        }
        menu::show(over, None, items, || {});
    }

    /// A change to the plan itself. What needs a name or a yes is asked for first.
    fn manage(&self, action: &'static str) {
        let Some(scope) = self.scope() else { return };
        let name = self.plan.borrow().as_ref().and_then(|plan| plan.current().map(|one| one.name.clone())).unwrap_or_default();
        if !self.leave_form() {
            return;
        }
        self.close_editor();
        self.draw();
        if matches!(action, "create" | "rename" | "duplicate" | "archive" | "delete") {
            (self.act)(Act::Manage { scope, action, name });
        } else {
            self.send(Ask::PlanManage { scope, action, name: String::new(), target: 0, confirm: false }, Waiting::Other);
        }
    }

    fn select(&self, scope: Scope, target: i64) {
        self.send(Ask::PlanManage { scope, action: "select", target, name: String::new(), confirm: false }, Waiting::Plan);
    }

    pub fn show_terminal_plan(&self, project: i64, plan_id: i64, key: &str) {
        if !self.leave_form() { return; }
        self.close_editor();
        self.destination.replace(Some((project, plan_id, key.to_string())));
        self.project.set(Some(project));
        self.name_project();
        self.ask_plan(project);
    }

    /// The width it has.
    pub fn fit(&self, width: i32) {
        let was = self.width.replace(width);
        if was == width || !self.root.is_visible() {
            return;
        }
        if let Some(column) = self.column.upgrade() {
            column.set_margin_end((width - COLUMN).max(0));
        }
        if self.laid.get().is_some() {
            self.draw();
        } else {
            self.head_again(); // what is typed stays as it is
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
            self.name_project();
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
                    self.plan.replace(shown);
                    self.head_again();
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
        let Some(scope) = self.scope().filter(|_| self.leave_form()) else { return };
        let (goal, wants) = self.plan.borrow().as_ref().map(|plan| (plan.goal.clone(), plan.wants.clone())).unwrap_or_default();
        self.close_editor();
        self.goal.set_text(&goal);
        self.notes.1.buffer().set_text(&wants);
        let root = self.page(8);
        root.append(&label("Goal and instructions", "abel-plan-head"));
        let says = label("Goal: what is there when it is done", "abel-plan-small");
        says.add_css_class("abel-plan-field");
        root.append(&says);
        root.append(&self.goal.place);
        let says = label("Instructions: ABEL reads them when she drafts, and every agent gets them with its brief", "abel-plan-small");
        says.set_margin_top(8);
        root.append(&says);
        self.notes.0.set_vexpand(true);
        root.append(&self.notes.0);
        let problem = label("", "abel-plan-problem");
        problem.set_visible(false);
        root.append(&problem);
        let buttons = row(6);
        buttons.add_css_class("abel-plan-acts");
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
        let root = whole(&root);
        root.append(&buttons);
        self.editor.replace(Some((root, problem)));
        self.draw();
        self.goal.grab_focus();
    }

    /// The goal line and the notes go back to being free, for the form of a project without a plan.
    fn close_editor(&self) {
        if self.editor.take().is_some() {
            for widget in [self.goal.place.clone().upcast::<gtk::Widget>(), self.notes.0.clone().upcast()] {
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
            self.plan.take();
            self.form.take();
            self.ask_plan(project);
        }
        self.chosen.replace(Some(key.to_string()));
        self.open.set(true);
        self.name_project();
        self.draw();
        self.list.bring_in();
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
            self.head.unfold(self.expanded_project.get().is_some());
            if let Some(position) = position {
                unsaved = position.unsaved.filter(|(revision, _, _)| *revision == plan.revision);
                self.lines_on.set(position.lines);
                self.chosen.replace(position.chosen);
            }
            self.form.take();
            self.close_editor();
            self.laid.set(None);
            self.waiting.replace(Waiting::Nothing);
        }
        if let Some(key) = jump { self.chosen.replace(Some(key)); self.open.set(true); }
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
        self.head_again();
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

    /// The header's first word: the project, which can be changed where there are others.
    fn name_project(&self) {
        let projects = self.projects.borrow();
        let name = projects.iter().find(|(id, _)| Some(*id) == self.project.get()).map(|(_, name)| name.as_str());
        self.head.name(name, projects.len() > 1);
    }

    /// The header, with what is known now.
    fn head_again(&self) {
        let plan = self.plan.borrow();
        let whole = plan.as_ref().is_some_and(|plan| plan.draft.is_none() && !plan.objectives.is_empty()) && self.form.borrow().is_none() && self.editor.borrow().is_none();
        self.head.take(plan.as_ref(), self.lines_on.get(), if whole { Under::Plan } else { Under::Other }, self.width.get());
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
        self.head_again();
        let form = self.form.borrow().as_ref().map(|form| (form.root.clone(), form.problem.clone())).or_else(|| self.editor.borrow().clone());
        let why = self.problem.borrow().clone();
        plain(&self.strip, if form.is_none() { &why } else { "" });
        if let Some((root, problem)) = &form {
            plain(problem, &why);
            if root.parent().as_ref() == Some(self.body.upcast_ref()) {
                return; // left in place: taken out and put back, what has the keyboard would lose it
            }
        }
        if form.is_none() && self.soft() {
            return;
        }
        let (on_lines, on_list) = (self.lines.has_focus(), self.list.has_focus());
        self.laid.set(None);
        self.panel.take();
        for kept in [self.lines.root.upcast_ref::<gtk::Widget>(), self.list.root.upcast_ref()] {
            if kept.parent().is_some() {
                kept.unparent(); // put back below if it is still shown
            }
        }
        self.draw_all(form.map(|(root, _)| root));
        if on_lines || on_list {
            self.focus_plan();
        }
    }

    /// The keyboard goes to the lines or the list, whichever is there.
    fn focus_plan(&self) {
        match self.laid.get() {
            Some(Shape { lines: true, .. }) => self.lines.focus(),
            Some(Shape { list: true, .. }) => self.list.focus(),
            _ => {}
        }
    }

    /// The plan that is shown, when it has objectives and nothing else stands over it.
    fn shown(&self) -> Option<Plan> {
        self.plan.borrow().clone().filter(|plan| plan.draft.is_none() && !plan.objectives.is_empty() && Some(plan.project) == self.project.get())
    }

    /// It is laid out already as it should be: the lines, the list, a drag and the keyboard keep their place, and only what is new is drawn.
    fn soft(&self) -> bool {
        let now = shape(self.width.get(), self.lines_on.get(), self.open.get());
        let Some(plan) = self.shown().filter(|_| self.laid.get() == Some(now) && self.editor.borrow().is_none()) else { return false };
        self.fill(&plan, now);
        true
    }

    fn fill(&self, plan: &Plan, now: Shape) {
        let desk = self.desk.borrow().clone();
        let chosen = self.chosen.borrow().clone();
        let panel = if now.panel == Some(Place::Beside) { PANEL.min(self.width.get() * 9 / 20) } else { 0 };
        let holder = self.panel.borrow().as_ref().map(|(holder, _)| holder.clone()).filter(|_| panel > 0);
        if let Some(holder) = holder {
            holder.set_size_request(panel, -1);
        }
        if now.lines {
            self.lines.take(plan, &desk);
            self.lines.choose(chosen.as_deref());
        }
        if now.list {
            self.list.take(plan, &desk, self.width.get() - panel);
            self.list.choose(chosen.as_deref());
        }
        self.panel_again();
    }

    pub fn lines_on(&self) -> bool {
        self.lines_on.get()
    }

    pub fn set_lines_on(&self, on: bool) {
        self.lines_on.set(on);
    }

    /// The chosen objective in its place, drawn again.
    fn panel_again(&self) {
        let Some((plan, place)) = self.shown().zip(self.laid.get().and_then(|laid| laid.panel)) else { return };
        let chosen = self.chosen.borrow().clone();
        let Some((holder, was)) = self.panel.borrow().clone() else { return };
        let (weak, plan_id, key) = (self.me.clone(), plan.plan_id, chosen.clone().unwrap_or_default());
        let told = Rc::new(move |press: plan_panel::Press, button: &gtk::Button| {
            if let Some(view) = weak.upgrade() {
                view.on_objective(press, plan_id, &key, button);
            }
        });
        let new = plan_panel::build(&plan, chosen.as_deref(), &self.desk.borrow(), place, told);
        put(&holder, &new, was == chosen);
        self.panel.replace(Some((holder, chosen)));
    }

    /// Something in the chosen objective's panel.
    fn on_objective(&self, press: plan_panel::Press, plan_id: i64, key: &str, button: &gtk::Button) {
        let Some(project) = self.project.get() else { return };
        match press {
            plan_panel::Press::Step(step) => self.step(step, project, plan_id, key, button),
            plan_panel::Press::More(steps) => {
                let mut items: Vec<menu::Item> = Vec::new();
                for (n, step) in steps.iter().enumerate() {
                    let (weak, key, step, over) = (self.me.clone(), key.to_string(), *step, button.clone());
                    let entry = menu::one(icon_of(step), step.word(), move || {
                        if let Some(view) = weak.upgrade() {
                            view.step(step, project, plan_id, &key, &over);
                        }
                    });
                    if n > 0 && step == Step::Edit {
                        items.push(menu::Item::Line);
                    }
                    items.push(if matches!(step, Step::Remove | Step::Cancel) { entry.away().into() } else { entry.into() });
                }
                menu::show(button, None, items, || {});
            }
            plan_panel::Press::Go(to) => {
                let known = self.plan.borrow().as_ref().is_some_and(|plan| plan.plan_id == plan_id && plan.objective(&to).is_some());
                if known {
                    let by_key = button.is_focus(); // a click leaves the keyboard where it is
                    self.chosen.replace(Some(to));
                    self.draw();
                    self.list.bring_in();
                    if by_key {
                        self.focus_plan(); // the link it was on is gone
                    }
                }
            }
            plan_panel::Press::Back => {
                self.open.set(false);
                self.draw();
                self.list.focus();
                self.list.bring_in();
            }
            plan_panel::Press::Tell => {
                let text = self.plan.borrow().as_ref().filter(|plan| plan.plan_id == plan_id)
                    .and_then(|plan| plan.objective(key).map(|o| (o.terminal.clone(), plan::brief(plan, key)))); // fmt: skip
                if let Some((terminal, text)) = text {
                    (self.act)(Act::TellAgent { terminal, text });
                }
            }
        }
    }

    /// Enter on the lines or in the list: the keyboard goes to the chosen objective's next button (it is not pressed).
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
        if let Some(button) = panel.and_then(|(panel, _)| find(panel.upcast_ref())) {
            button.grab_focus();
        }
    }

    /// A column for words and fields, as wide as can be read and no wider than there is room.
    fn page(&self, space: i32) -> gtk::Box {
        let page = column(space);
        page.add_css_class("abel-plan-page");
        page.set_vexpand(true);
        page.set_margin_end((self.width.get() - COLUMN).max(0)); // asked for its width, GTK would give it one by its height
        self.column.set(Some(&page));
        page
    }

    fn draw_all(&self, form: Option<gtk::Box>) {
        while let Some(child) = self.body.first_child() {
            self.body.remove(&child);
        }
        if let Some(root) = form {
            return self.body.append(&root);
        }
        let says = |title: &str, words: &str| {
            let page = self.page(6);
            page.append(&label(title, "abel-empty-title"));
            page.append(&label(words, "abel-empty-text"));
            self.body.append(&page);
        };
        if self.project.get().is_none() {
            return says("No project yet", "Add a project; its plan is made here.");
        }
        let plan = self.plan.borrow().clone();
        let Some(plan) = plan else {
            let page = self.page(6);
            page.append(&label("Looking…", "abel-empty-text"));
            return self.body.append(&page);
        };
        if let Some(draft) = &plan.draft {
            return self.draw_draft(&plan, draft);
        }
        if plan.objectives.is_empty() {
            return match plan.current().and_then(|one| one.tag()) {
                Some("Archived") => says("This plan is empty", "It is archived. Restore it in its menu to add objectives."),
                Some(_) => says("This plan is empty", "Resume it in its menu to add objectives."),
                None => self.draw_none(plan.scope()),
            };
        }
        self.draw_plan(&plan);
    }

    fn draw_none(&self, scope: Scope) {
        let page = self.page(8);
        page.append(&label("What should be there when it is done?", "abel-empty-title"));
        let says = label("A plan splits a goal into objectives you can hand to agents one by one.", "abel-empty-text");
        says.set_margin_bottom(12);
        page.append(&says);
        page.append(&label("Goal", "abel-plan-small"));
        page.append(&self.goal.place);
        let notes = label("Instructions, if there are any: ABEL reads them when she drafts, and every agent gets them with its brief", "abel-plan-small");
        notes.set_margin_top(8);
        page.append(&notes);
        self.notes.0.set_vexpand(false);
        page.append(&self.notes.0);
        let buttons = row(6);
        buttons.set_margin_top(8);
        let (draft, mine) = (flat("Draft it with ABEL", "The local brain proposes; nothing is kept until you accept it"), flat("Write it myself", ""));
        draft.add_css_class("yes");
        self.press(&draft, move |view, _| {
            let Some(notes) = view.instructions() else { return };
            let goal = view.goal.text().trim().to_string();
            if goal.is_empty() {
                view.problem.replace("Say the goal first: what is there when it is done?".into());
                view.draw();
                view.goal.grab_focus();
                return;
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
        page.append(&buttons);
        self.body.append(&whole(&page));
    }

    fn draw_draft(&self, plan: &Plan, draft: &plan::Draft) {
        let scope = plan.scope();
        let page = self.page(8);
        if draft.working {
            page.append(&label("ABEL is drafting a plan", "abel-empty-title"));
            page.append(&label(&draft.goal, "abel-empty-text"));
            let titles = column(6);
            titles.set_margin_top(10);
            for title in &draft.titles {
                let one = row(10);
                one.append(&mark_icon(plan::Mark::Pending, 15));
                one.append(&prose(title, "abel-plan-prose"));
                titles.append(&one);
            }
            if draft.titles.is_empty() {
                titles.append(&label("She is reading the project…", "abel-plan-small"));
            }
            page.append(&titles);
            let stop = flat("Stop", "");
            stop.set_halign(gtk::Align::Start);
            stop.set_margin_top(10);
            self.press(&stop, move |view, _| view.send(Ask::PlanDraftStop(scope), Waiting::Other));
            page.append(&stop);
            return self.body.append(&whole(&page));
        }
        page.append(&label("ABEL's proposal", "abel-empty-title"));
        page.append(&label(&draft.goal, "abel-empty-text"));
        page.append(&label("Read it first. You can change it once it is yours.", "abel-plan-small"));
        if !draft.problem.is_empty() {
            page.append(&label(&draft.problem, "abel-plan-problem"));
        }
        let shown = Plan { objectives: draft.objectives.clone(), ..Default::default() };
        let list = column(20);
        list.set_margin_top(12);
        for (n, depth) in rows(&shown) {
            let o = &shown.objectives[n];
            let one = row(10);
            one.set_margin_start(i32::from(depth) * 26);
            let number = line(&o.key, "abel-plan-key");
            number.set_width_chars(4);
            number.set_valign(gtk::Align::Start);
            number.set_margin_top(2);
            one.append(&number);
            let words = column(3);
            words.set_hexpand(true);
            words.append(&prose(&o.title, "abel-plan-draft-title"));
            let said = read_out(o, &plan.agents);
            let (what, whose) = said.rsplit_once('\n').unwrap_or(("", &said));
            if !what.is_empty() {
                words.append(&prose(what, "abel-plan-prose"));
            }
            words.append(&prose(&capital(whose), "abel-plan-says"));
            one.append(&words);
            list.append(&one);
        }
        page.append(&list);
        let buttons = row(6);
        buttons.add_css_class("abel-plan-acts");
        if !draft.objectives.is_empty() {
            let take = flat("Use this plan", "");
            take.add_css_class("yes");
            self.press(&take, move |view, _| view.send(Ask::PlanAccept { scope }, Waiting::Other));
            buttons.append(&take);
        }
        let away = flat("Discard", "");
        self.press(&away, move |view, _| view.send(Ask::PlanDraftStop(scope), Waiting::Other));
        buttons.append(&away);
        self.body.append(&whole(&page));
        self.body.append(&buttons);
    }

    fn draw_plan(&self, plan: &Plan) {
        let now = shape(self.width.get(), self.lines_on.get(), self.open.get());
        let both = gtk::Box::new(if now.panel == Some(Place::Under) { gtk::Orientation::Vertical } else { gtk::Orientation::Horizontal }, 0);
        both.set_vexpand(true);
        if now.lines {
            both.append(&self.lines.root);
        }
        if now.list {
            both.append(&self.list.root);
        }
        self.laid.set(Some(now));
        if let Some(place) = now.panel {
            let holder = column(0);
            holder.add_css_class("abel-plan-pane");
            match place {
                Place::Beside => {} // its width follows the window's: fill()
                Place::Under => {
                    holder.add_css_class("under");
                    holder.set_size_request(-1, 300);
                    holder.set_vexpand(false); // what is in it scrolls; the lines take the rest
                }
                Place::Alone => holder.add_css_class("alone"),
            }
            holder.set_hexpand(place == Place::Alone);
            both.append(&holder);
            self.panel.replace(Some((holder, None)));
        }
        self.body.append(&both);
        self.fill(plan, now);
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
        let root = self.page(8);
        let question = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        question.add_css_class("abel-plan-note");
        question.set_visible(false);
        let says = prose("Your changes are not saved. Leave them?", "abel-plan-prose");
        says.set_hexpand(true);
        let (leave, stay) = (flat("Leave them", ""), flat("Stay", ""));
        question.append(&says);
        question.append(&leave);
        question.append(&stay);
        root.append(&label(if key.is_empty() { "A new objective" } else { "Edit the objective" }, "abel-plan-head"));
        let field = |name: &str| {
            let field = label(name, "abel-plan-small");
            field.add_css_class("abel-plan-field");
            field
        };
        let title = gtk::Entry::new();
        title.set_text(&o.title);
        title.set_max_length(80);
        root.append(&field("Title: a result somebody can check"));
        root.append(&title);
        let (goal_place, goal) = writing("Goal", 110);
        goal.buffer().set_text(&o.goal);
        root.append(&field("Goal"));
        root.append(&goal_place);
        let (checks_place, checks) = writing("Done when", 92);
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
            let name = label(name, "abel-plan-small");
            name.set_wrap(false);
            line.append(&name);
            line.append(&widget);
        }
        line.add_css_class("abel-plan-field");
        root.append(&line);
        let has_parts = plan.objectives.iter().any(|one| one.parent == key && !key.is_empty());
        let mut parents = vec![String::new()];
        parents.extend(plan.objectives.iter().filter(|one| one.parent.is_empty() && one.key != key && !has_parts).map(|one| one.key.clone()));
        let names: Vec<String> = parents.iter().map(|k| if k.is_empty() { "Nothing: it stands on its own".to_string() } else { format!("{k} {}", plan.objective(k).map_or("", |one| one.title.as_str())) }).collect();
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
        buttons.add_css_class("abel-plan-acts");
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
        let scroller = whole(&root);
        let whole = column(0);
        whole.set_vexpand(true);
        question.set_margin_start(20);
        question.set_margin_end(20);
        question.set_margin_top(12);
        whole.append(&question);
        whole.append(&scroller);
        problem.set_margin_start(20);
        problem.set_margin_bottom(8);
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

/// A page that scrolls where it is higher than its place.
fn whole(page: &gtk::Box) -> gtk::Box {
    modest(page.upcast_ref());
    let scroller = gtk::ScrolledWindow::new();
    scroller.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
    scroller.set_vexpand(true);
    scroller.set_child(Some(page));
    let whole = column(0);
    whole.set_vexpand(true);
    whole.append(&scroller);
    whole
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
    fn what_stands_where_follows_the_width() {
        assert_eq!(shape(1300, true, false), Shape { lines: true, list: false, panel: Some(Place::Beside) });
        assert_eq!(shape(1300, false, true), Shape { lines: false, list: true, panel: Some(Place::Beside) });
        assert_eq!(shape(900, true, false).panel, Some(Place::Under), "the map keeps its width");
        assert_eq!(shape(900, false, false).panel, Some(Place::Beside));
        assert_eq!(shape(600, true, false), Shape { lines: false, list: true, panel: None }, "narrow: only the list");
        assert_eq!(shape(600, true, true), Shape { lines: false, list: false, panel: Some(Place::Alone) });
    }

    #[test]
    fn rows_are_the_lists_order() {
        assert!(rows(&Plan::default()).is_empty());
    }
}

/// The real widget, worked by its own buttons, on a display nobody sees, with pictures of it:
/// `gtk4-broadwayd :7 & GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 PLAN_SHOTS=folder cargo test plan_view::by_hand -- --ignored --nocapture`
/// `gallery` wants menus and the pointer's preview too, so it runs on a headless sway of its own (`WLR_BACKENDS=headless`), with `grim`:
/// `XDG_RUNTIME_DIR=its-folder WAYLAND_DISPLAY=wayland-1 GDK_BACKEND=wayland PLAN_SCREEN=headless PLAN_SHOTS=folder cargo test by_hand::gallery -- --ignored --nocapture`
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

    /// Only on a display nobody works on: Broadway, or a headless compositor that was said to be one.
    fn private() {
        let headless = std::env::var("PLAN_SCREEN").as_deref() == Ok("headless");
        assert!(headless || std::env::var("GDK_BACKEND").as_deref() == Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
    }

    /// The view in a window with the app's own style.
    fn framed(view: &PlanView, width: i32, height: i32) -> (gtk::Window, gtk::Box) {
        let frame = gtk::Box::new(gtk::Orientation::Vertical, 0);
        frame.add_css_class("abel-outer");
        frame.add_css_class("abel-app");
        frame.append(&view.root);
        let window = gtk::Window::builder().decorated(false).default_width(width).default_height(height).child(&frame).build();
        window.add_css_class("abel-app");
        let css = gtk::CssProvider::new();
        css.load_from_string(&[ "@define-color abel_accent #45e08a;", crate::chat::CSS, crate::page_view::CSS, crate::app_window::CSS, crate::desk_list::CSS, crate::menu::CSS,
                                crate::sheet::CSS, crate::agent_card::CSS, crate::plan_parts::CSS, crate::lines_view::CSS].concat()); // fmt: skip
        gtk::style_context_add_provider_for_display(&WidgetExt::display(&window), &css, 900);
        (window, frame)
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
            agent("t1", State::Working, "O3"), agent("t2", State::Waiting, "O4"), agent("t3", State::Done, "O5"), agent("t4", State::Failed, "O6")], ..Default::default() },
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
        private();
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
        wait(300); // on Wayland a popover can only open over a window that is there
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
        let picker = view.head.picker.clone();
        assert_eq!(picker.button.tooltip_text().unwrap().as_str(), "Lab · active · 2/8 (25%) · 1 running");
        assert!(picker.button.grab_focus());
        picker.button.popup();
        wait(80);
        let pop = picker.button.popover().unwrap();
        let row = |name: &str| button(pop.upcast_ref(), name);
        assert!(row("Past").is_none() && row("Second").is_some(), "archived plans are out of the way");
        assert_eq!(picker.archive.label().unwrap(), "Show 1 archived");
        picker.archive.emit_clicked();
        assert!(row("Past").is_some());
        picker.archive.emit_clicked();
        // An agent that moves leaves the open list, and what is typed in it.
        picker.search.set_text("sEc");
        let mut more = named(1);
        more.plans[1].running = 2;
        view.take(more);
        assert!(pop.is_visible() && picker.search.text() == "sEc" && row("Lab").is_none());
        picker.search.emit_by_name::<()>("activate", &[]);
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
        private();
        let view = PlanView::new(|_| {});
        view.root.set_visible(true);
        view.fit(1000);
        view.show(&desk(11), Some("t1"));
        let window = gtk::Window::builder().default_width(1000).default_height(640).child(&view.root).build();
        window.present();
        let root = view.root.upcast_ref::<gtk::Widget>();
        view.take(plan(11));
        let (fold, words, ..) = view.head.parts();
        assert!(!fold.is_visible() && !words.is_visible(), "no instructions: nothing about them");
        let wants = "A B\n".repeat(999) + "café";
        let long = Plan { wants: wants.clone(), ..plan(11) };
        assert!(plan::brief(&long, "O1").contains(&wants));
        view.take(long);
        if let Some(settings) = gtk::Settings::default() {
            settings.set_gtk_enable_animations(false); // open at once, so that it can be measured
        }
        for map in [true, false] {
            view.set_lines_on(map);
            view.draw();
            // Allocate synchronously even when Broadway has no frame clock client.
            root.allocate(1000, 640, -1, None);
            let folded = view.head.root.height();
            assert!(fold.is_visible() && !words.is_visible(), "folded: only the title");
            fold.emit_clicked();
            wait(60);
            root.allocate(1000, 640, -1, None);
            assert!(words.is_visible() && words.is_child_revealed());
            let scroll = words.child().and_downcast::<gtk::ScrolledWindow>().unwrap();
            assert!((1..=184).contains(&scroll.height()), "scroll height {}", scroll.height());
            assert!(scroll.vadjustment().upper() > scroll.vadjustment().page_size());
            assert!(texts(scroll.upcast_ref()).contains(&wants));
            assert!(view.body.height() >= 300, "the map keeps its room: {}", view.body.height());
            fold.emit_clicked();
            wait(60);
            root.allocate(1000, 640, -1, None);
            assert!(!words.is_visible() && view.head.root.height() == folded);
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
        private();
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
        let (window, frame) = framed(&view, 1500, 860);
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
        // The project is chosen in a menu of the header's.
        let project = |name: &str| {
            view.head.parts().4.emit_clicked();
            wait(50);
            button(&root, name).unwrap_or_else(|| panic!("no project {name}")).emit_clicked();
            wait(50);
        };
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
        project("homelab");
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
        assert!(texts(&root).iter().any(|text| text == "Ready for your check"));
        press("Mark done"); // beside the next step, where it is the likely one
        assert!(asked.borrow().last().unwrap().contains(r#""status":"done""#), "{:?}", asked.borrow());
        view.fit(1500);
        // The form: typed text survives a desk and a plan that change meanwhile; a refusal stands above its buttons.
        press("Add objective");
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
        project("homelab");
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
        assert!(texts(&root).iter().any(|text| text == "13 of 40 done") && texts(&root).iter().any(|text| text == "32%"));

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
        assert!(button(&root, "All objectives").is_some());
        picture("lines-1000", 1000);
        // Chosen on the lines: the place beside shows it; Enter takes the keyboard to its next button.
        view.lines.focus();
        (view.lines.chosen)("O5", true);
        assert!(texts(&root).iter().any(|text| text == "Count bytes each way"));
        let next = button(&root, "Show terminal").unwrap();
        assert!(next.has_focus(), "Enter: the keyboard on the next button");
        let mut other = desk(11);
        other.projects[0].terminals[1].state = State::Done;
        other.projects[0].terminals[1].title = "Something else".into();
        view.show(&other, Some("t1"));
        wait(50);
        assert!(button(&root, "Show terminal").unwrap().has_focus(), "another agent that moves leaves the keyboard where it is");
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
        assert!(texts(&root).iter().any(|text| text == "Group packets into flows"));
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

    /// A plan of 22 objectives as they come in real work: long titles, long texts, every state.
    fn realistic() -> Plan {
        let titles = [
            ("Write the design note and agree on the scope of the capture workspace", "research", &[][..], Status::Done),
            ("Read capture files without loading them whole", "build", &["O1"], Status::Done),
            ("Keep captures on this machine when the brain is switched in mid-request", "fix", &["O1"], Status::Done),
            ("Group packets into flows", "build", &["O2"], Status::Done),
            ("Find names in DNS and TLS", "build", &["O2"], Status::InProgress),
            ("Label flows by service", "build", &["O4"], Status::InProgress),
            ("Count bytes each way", "build", &["O4"], Status::InProgress),
            ("Review the parser for memory growth on captures of several gigabytes", "review", &["O2"], Status::Pending),
            ("Spot retransmissions", "build", &["O4"], Status::Blocked),
            ("A timeline that shows every flow", "build", &["O5", "O6", "O7"], Status::Pending),
            ("Search by name, address and port", "build", &["O5"], Status::Pending),
            ("Colour the flows by how unusual they are", "build", &["O7"], Status::Pending),
            ("Mark a packet and write a note on it", "build", &["O10"], Status::Pending),
            ("Export the timeline as SVG", "build", &["O10"], Status::Pending),
            ("Import rules from a folder", "build", &["O3"], Status::Pending),
            ("Match rules against the flows", "build", &["O15", "O4"], Status::Pending),
            ("Show what a rule matched, with the packets around it", "build", &["O16", "O10"], Status::Pending),
            ("Review the rule engine for patterns that never end", "review", &["O16"], Status::Pending),
            ("Write the handbook", "write", &["O13", "O14", "O17"], Status::Pending),
            ("Try it on a capture from the lab network", "research", &["O17", "O11", "O12"], Status::Pending),
            ("A web page for it", "build", &["O1"], Status::Cancelled),
            ("Package it, and check the package on a clean machine", "build", &["O19", "O20", "O18", "O8", "O9"], Status::Pending),
        ];
        let done = |key: &str| key[1..].parse::<usize>().is_ok_and(|n| titles[n - 1].3 == Status::Done);
        let objectives = titles.iter().enumerate().map(|(n, (title, kind, needs, status))| Objective {
            key: format!("O{}", n + 1), title: title.to_string(), kind: kind.to_string(), status: *status, leaf: true,
            agent: if n % 3 == 0 { "codex" } else if n % 3 == 1 { "claude" } else { "" }.into(),
            goal: "Read the file in pieces and keep only what the next step needs. A capture of several gigabytes must open in a few seconds and stay under 300 MB of memory. Keep the parser apart from the window, so that the tests can feed it made-up captures. Say clearly what is wrong with a file that is cut short, and show what could still be read of it.".into(),
            done_when: vec!["A 4 GB sample opens in under five seconds and the memory stays under 300 MB".into(), "A file that is cut short shows what could be read and says where it ends".into(),
                            "The tests feed the parser without a window".into(), "The existing tests pass".into()],
            needs: needs.iter().map(|one| one.to_string()).collect(), waits: needs.iter().filter(|one| !done(one)).map(|one| one.to_string()).collect(),
            terminal: match n { 4 => "t1", 5 => "t2", 6 => "t3", _ => "" }.into(), there: (4..7).contains(&n),
            note: match n { 8 => "The sample with lost packets has not arrived from the lab yet.", 20 => "The desktop window is enough.", _ => "" }.into(), ..Default::default()
        }).collect(); // fmt: skip
        let section = "WORKING RULES\n- Read docs/design.md before you change the parser.\n- Keep the window free: anything over 50 ms goes to a worker.\n- Made-up captures only. Never commit one from the lab.\n\nWHAT TO LEAVE ALONE\nThe file format and the settings stay as they are. Ask before you add a dependency.\n\n";
        let wants: String = section.chars().cycle().take(MAX_INSTRUCTIONS - 1).chain(['.']).collect();
        let summary = |id, name: &str, state: &str, done, of, running| plan::Summary { id, name: name.into(), state: state.into(), done, of, running };
        Plan { agents: agents(), project: 1, plan_id: 1, revision: 7, stamp: 11, objectives, draft: None, wants,
               goal: "See who talked to whom in a capture: a local workspace that opens large files quickly, groups them into flows, names them, and lets me follow one conversation from the first packet to the last without sending anything off this machine".into(),
               plans: vec![summary(1, "Capture workspace", "active", 4, 21, 3), summary(2, "Documentation", "active", 3, 5, 0), summary(3, "Faster start", "paused", 1, 6, 0),
                           summary(4, "Release 0.9, with the signed package and the notes for it", "completed", 12, 12, 0), summary(5, "First sketch", "archived", 2, 9, 0), summary(6, "Old parser", "archived", 7, 7, 0)] } // fmt: skip
    }

    fn realistic_desk() -> Desk {
        let mut desk = desk(11);
        desk.projects[0].terminals = vec![agent("t1", State::Working, "O5"), agent("t2", State::Waiting, "O6"), agent("t3", State::Done, "O7")];
        desk.projects[0].terminals.iter_mut().for_each(|one| one.plan_id = 1);
        desk.projects[0].plan = Some(PlanLine { id: 1, stamp: 11, done: 4, of: 21 });
        desk
    }

    /// Pictures of everything, as the compositor shows it.
    #[test]
    #[ignore]
    fn gallery() {
        private();
        let folder = std::env::var("PLAN_SHOTS").expect("PLAN_SHOTS: where the pictures go");
        let only = std::env::var("PLAN_ONLY").unwrap_or_default();
        let view = PlanView::new(|_| {});
        let (window, _) = framed(&view, 1270, 960);
        view.root.set_visible(true);
        view.show(&realistic_desk(), Some("t1"));
        view.take(realistic());
        window.present();
        wait(500);
        let size = |width: i32, height: i32| {
            window.set_default_size(width, height);
            view.fit(width);
            wait(350);
        };
        let shot = |name: &str| {
            if !name.contains(&only) {
                return;
            }
            wait(260);
            let region = format!("0,0 {}x{}", window.width(), window.height());
            assert!(std::process::Command::new("grim").args(["-g", &region, &format!("{folder}/{name}.png")]).status().unwrap().success());
        };
        let picker = view.head.picker.clone();
        let (fold, _, _, more, project, _) = view.head.parts();
        size(1270, 960);
        shot("01-map-opens");
        view.choose(1, "O3");
        shot("02-map-done-chosen");
        view.choose(1, "O10");
        view.lines.fit_all();
        shot("03-map-waits-chosen");
        let at = {
            let state = view.lines.state.borrow();
            state.screen(state.place(15))
        };
        view.lines.pointed(Some(at));
        shot("04-map-hover");
        view.lines.pointed(None);
        picker.button.popup();
        shot("05-picker");
        picker.archive.emit_clicked();
        shot("06-picker-archived");
        picker.archive.emit_clicked();
        picker.search.set_text("doc");
        shot("07-picker-search");
        picker.search.set_text("sketch");
        shot("08-picker-none");
        picker.button.popdown();
        wait(200);
        more.emit_clicked();
        shot("09-plan-menu");
        button(view.root.upcast_ref(), "Duplicate…").unwrap().ancestor(gtk::Popover::static_type()).and_downcast::<gtk::Popover>().unwrap().popdown();
        wait(200);
        project.emit_clicked();
        shot("10-projects");
        button(view.root.upcast_ref(), "homelab").unwrap().ancestor(gtk::Popover::static_type()).and_downcast::<gtk::Popover>().unwrap().popdown();
        wait(200);
        fold.emit_clicked();
        shot("11-instructions");
        fold.emit_clicked();
        wait(250);
        view.choose(1, "O9");
        shot("12-blocked");
        view.choose(1, "O7");
        shot("13-check");
        view.pressed(Press::Lines(false), view.root.upcast_ref());
        shot("14-list");
        view.choose(1, "O17");
        size(1700, 980);
        shot("15-list-wide");
        view.pressed(Press::Lines(true), view.root.upcast_ref());
        shot("16-map-wide");
        size(900, 900);
        shot("17-map-900");
        view.pressed(Press::Lines(false), view.root.upcast_ref());
        shot("18-list-900");
        size(560, 820);
        shot("19-narrow-objective");
        view.open.set(false);
        view.draw();
        shot("20-narrow-list");
        picker.button.popup();
        shot("21-narrow-picker");
        picker.button.popdown();
        size(1270, 900);
        view.edit_goal();
        shot("22-edit-goal");
        view.close_editor();
        view.open_form("O10");
        shot("23-form");
        view.form.take();
        let mut paused = realistic();
        paused.plans[0].state = "paused".into();
        paused.plans[0].running = 0;
        view.take(paused);
        view.pressed(Press::Lines(true), view.root.upcast_ref());
        shot("24-paused");
        view.take(Plan { plans: realistic().plans, plan_id: 2, project: 1, ..Default::default() });
        shot("25-empty");
        let drawn = realistic();
        view.take(Plan { plans: drawn.plans.clone(), agents: agents(), plan_id: 2, project: 1, draft: Some(Draft { goal: drawn.goal.clone(), objectives: drawn.objectives[..6].to_vec(), ..Default::default() }), ..Default::default() });
        shot("26-proposal");
        window.destroy();
    }
}
