//! A project's plan as the window knows it: what the core says (docs/ipc-protocol.md, "A project's plan"), what each
//! objective shows (a mark, its words, the one next button and the rest in a menu), and the order of the rows. No
//! window code in it, so all of it is unit tested.

use std::collections::{HashMap, HashSet};

use serde::{Deserialize, Serialize};

use crate::desk::{Desk, Offered, State};

#[derive(Debug, Clone, Copy, PartialEq, Default, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Status {
    Pending,
    InProgress,
    Done,
    Blocked,
    Cancelled,
    /// A word this window does not know: shown as not begun, with no button.
    #[default]
    #[serde(other)]
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Objective {
    pub key: String,
    pub title: String,
    pub goal: String,
    pub done_when: Vec<String>,
    pub needs: Vec<String>,
    pub parent: String,
    pub kind: String,
    pub agent: String,
    pub status: Status,
    pub note: String,
    pub terminal: String,
    pub branch: String,
    /// It has no parts: it can be handed over.
    pub leaf: bool,
    /// What it needs that is not done.
    pub waits: Vec<String>,
    /// Edited since it was handed over.
    pub changed: bool,
    /// Its terminal is still on the list.
    pub there: bool,
}

/// What the window sends to save one: `key` empty for a new one.
#[derive(Debug, Clone, PartialEq, Default, Serialize)]
pub struct Edit {
    pub key: String,
    pub title: String,
    pub goal: String,
    pub done_when: Vec<String>,
    pub needs: Vec<String>,
    pub parent: String,
    pub kind: String,
    pub agent: String,
}

/// A proposal of the brain's, while it is written and once it came.
#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Draft {
    pub goal: String,
    pub working: bool,
    pub titles: Vec<String>,
    pub objectives: Vec<Objective>,
    pub problem: String,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Summary {
    pub id: i64,
    pub name: String,
    pub state: String,
    pub done: i64,
    pub of: i64,
    pub running: i64,
}

impl Summary {
    /// Work can go on in it.
    pub fn living(&self) -> bool {
        matches!(self.state.as_str(), "active" | "paused")
    }

    pub fn caption(&self) -> String {
        format!("{} · {}", self.name, self.details())
    }

    pub fn details(&self) -> String {
        format!("{} · {}/{} ({}%) · {} running", self.state, self.done, self.of, percent(self.done, self.of), self.running)
    }

    /// Its state's picture in icons.rs: a shape of its own for each, so that none is told by its colour alone.
    pub fn icon(&self) -> &'static str {
        match self.state.as_str() {
            "active" => "dot",
            "paused" => "pause",
            "completed" => "check",
            _ => "archive",
        }
    }

    /// Its state in words, where that is worth saying: an active plan is the usual one.
    pub fn tag(&self) -> Option<&'static str> {
        match self.state.as_str() {
            "active" => None,
            "paused" => Some("Paused"),
            "completed" => Some("Completed"),
            _ => Some("Archived"),
        }
    }
}

pub fn percent(done: i64, of: i64) -> i64 {
    (100 * done).checked_div(of).unwrap_or(0)
}

/// How many objectives are done, of how many: those without parts that are not cancelled.
pub fn counts(plan: &Plan) -> (i64, i64) {
    let leaves = || plan.objectives.iter().filter(|o| o.leaf && o.status != Status::Cancelled);
    (leaves().filter(|o| o.status == Status::Done).count() as i64, leaves().count() as i64)
}

/// What cannot begin before this one is done.
pub fn needed_by<'a>(plan: &'a Plan, key: &str) -> Vec<&'a Objective> {
    plan.objectives.iter().filter(|o| o.needs.iter().any(|need| need == key)).collect()
}

/// The plan's parts of this one, as (done, all that are not cancelled).
pub fn parts(plan: &Plan, key: &str) -> (usize, usize) {
    let parts = || plan.objectives.iter().filter(|o| o.parent == key && o.status != Status::Cancelled);
    (parts().filter(|o| o.status == Status::Done).count(), parts().count())
}

/// A sentence's first letter.
pub fn capital(words: &str) -> String {
    let mut letters = words.chars();
    letters.next().map_or_else(String::new, |first| first.to_uppercase().chain(letters).collect())
}

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Scope {
    pub project: i64,
    pub plan_id: i64,
    pub revision: i64,
    pub stamp: i64,
}

impl Plan {
    pub fn scope(&self) -> Scope {
        Scope { project: self.project, plan_id: self.plan_id, revision: self.revision, stamp: self.stamp }
    }

    pub fn current(&self) -> Option<&Summary> {
        self.plans.iter().find(|p| p.id == self.plan_id)
    }
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Plan {
    pub plans: Vec<Summary>,
    pub plan_id: i64,
    pub project: i64,
    pub goal: String,
    /// What the owner wants for the whole project: ABEL drafts with it, and every brief carries it.
    pub wants: String,
    pub revision: i64,
    pub stamp: i64,
    pub objectives: Vec<Objective>,
    pub draft: Option<Draft>,
    /// The agents an objective can be for.
    pub agents: Vec<Offered>,
}

/// The one this is for: by its key, or by its name as it could be typed once.
fn agent_of<'a>(agents: &'a [Offered], agent: &str) -> Option<&'a Offered> {
    let agent = agent.trim().to_lowercase();
    agents.iter().find(|one| one.key.to_lowercase() == agent || one.name.to_lowercase() == agent)
}

/// Whom an objective is for, in words.
pub fn whom(agents: &[Offered], agent: &str) -> String {
    match agent_of(agents, agent) {
        _ if agent.trim().is_empty() => "any agent".to_string(),
        Some(one) => one.name.clone(),
        None => agent.to_string(),
    }
}

/// The agents to choose from, each as it is saved and as it is shown, and which is chosen now. One that is not known stays in the list: saving
/// something else of the objective must not change it.
pub fn agent_choices(agents: &[Offered], agent: &str) -> (Vec<(String, String)>, usize) {
    let mut choices = vec![(String::new(), "any agent".to_string())];
    choices.extend(agents.iter().map(|one| (one.key.clone(), if one.prompt { one.name.clone() } else { format!("{} (cannot be handed work yet)", one.name) })));
    if agent.trim().is_empty() {
        return (choices, 0);
    }
    let key = agent_of(agents, agent).map(|one| one.key.clone());
    let at = key.and_then(|key| choices.iter().position(|(one, _)| *one == key)).unwrap_or_else(|| {
        choices.push((agent.to_string(), format!("{agent} (not known)")));
        choices.len() - 1
    });
    (choices, at)
}

impl Plan {
    pub fn objective(&self, key: &str) -> Option<&Objective> {
        self.objectives.iter().find(|o| o.key == key)
    }
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Running {
    pub terminal: String,
    pub title: String,
    /// Why it cannot take this one. Empty: it can.
    pub why: String,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Start {
    /// Empty: what is checked out.
    pub branch: String,
    pub says: String,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Checked {
    pub says: String,
    pub ok: bool,
}

/// The card for a hand-off: all an agent card has, and the brief.
#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Handoff {
    pub plan_id: i64,
    pub stamp: i64,
    pub project: i64,
    pub key: String,
    pub revision: i64,
    pub objective: Objective,
    pub brief: String,
    pub folder: String,
    pub agents: Vec<Offered>,
    pub own_branch: bool,
    pub repository: bool,
    pub from: String,
    pub missing: Vec<String>,
    pub unsaved: i64,
    pub submodules: i64,
    pub taken: String,
    pub room: i64,
    pub running: Vec<Running>,
    pub starts: Vec<Start>,
    pub notes: Vec<String>,
    pub checks: Vec<Checked>,
    /// As in the agent card.
    pub seen: String,
}

/// The brief an agent is given, as the core makes it (handoff.py): for telling an agent that its objective changed.
pub fn brief(plan: &Plan, key: &str) -> String {
    let Some(o) = plan.objective(key) else { return String::new() };
    let mut parts = vec![format!("Objective {}: {}", o.key, o.title)];
    if !o.goal.is_empty() {
        parts.push(o.goal.clone());
    }
    parts.push(format!("It is done when:\n{}", o.done_when.iter().map(|check| format!("- {check}")).collect::<Vec<_>>().join("\n")));
    let mut keys: Vec<&String> = o.needs.iter().collect();
    if let Some(whole) = plan.objective(&o.parent) {
        keys.extend(whole.needs.iter());
    }
    let mut seen = HashSet::new();
    let done: Vec<String> = keys.into_iter().filter(|key| seen.insert(*key)).filter_map(|key| plan.objective(key))
        .map(|d| format!("- {} {}{}", d.key, d.title, if d.branch.is_empty() { String::new() } else { format!(" (branch {})", d.branch) })).collect();
    if !done.is_empty() {
        parts.push(format!("Done before this:\n{}", done.join("\n")));
    }
    if !plan.goal.is_empty() {
        parts.push(format!("It is a part of this goal: {}", plan.goal));
    }
    if !plan.wants.is_empty() {
        parts.push(format!("What the owner wants for the whole project:\n{}", plan.wants));
    }
    parts.join("\n\n")
}

/// What an objective shows. Each has a shape of its own: none is told by its colour alone.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Mark {
    Pending,
    Waits,
    Working,
    /// Its agent asks the owner something: amber, the one colour for "you are needed".
    Needs,
    /// Its agent is done and waits: the owner checks the work.
    Check,
    Failed,
    Nobody,
    Mine,
    Done,
    Blocked,
    Cancelled,
}

impl Mark {
    pub fn word(self) -> &'static str {
        match self {
            Mark::Pending => "not begun",
            Mark::Waits => "waits",
            Mark::Working => "at work",
            Mark::Needs => "needs you",
            Mark::Check => "ready for your check",
            Mark::Failed => "stopped with an error",
            Mark::Nobody => "nobody on it",
            Mark::Mine => "you are on it",
            Mark::Done => "done",
            Mark::Blocked => "blocked",
            Mark::Cancelled => "cancelled",
        }
    }

    /// The style class that colours it: amber only for "you are needed", red for what stands still, the accent for what is under way.
    pub fn tone(self) -> &'static str {
        match self {
            Mark::Needs => "needs",
            Mark::Working | Mark::Check | Mark::Mine => "work",
            Mark::Failed | Mark::Blocked => "stop",
            Mark::Done => "done",
            Mark::Pending | Mark::Waits | Mark::Nobody | Mark::Cancelled => "plain",
        }
    }

    /// Its picture in icons.rs.
    pub fn icon(self) -> &'static str {
        match self {
            Mark::Pending => "o-pending",
            Mark::Waits => "o-waits",
            Mark::Working => "running",
            Mark::Needs => "waiting",
            Mark::Check => "done",
            Mark::Failed => "failed",
            Mark::Nobody => "ended",
            Mark::Mine => "o-mine",
            Mark::Done => "check",
            Mark::Blocked => "o-blocked",
            Mark::Cancelled => "o-cancelled",
        }
    }
}

/// What the owner can do with an objective.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Step {
    HandOver,
    ShowTerminal,
    MarkDone,
    /// A text to its agent, in the composer.
    TellAgent,
    /// Pending again, with nobody on it.
    TakeBack,
    DoItMyself,
    Block,
    Cancel,
    OpenAgain,
    Edit,
    Remove,
}

impl Step {
    pub fn word(self) -> &'static str {
        match self {
            Step::HandOver => "Hand over",
            Step::ShowTerminal => "Show terminal",
            Step::MarkDone => "Mark done",
            Step::TellAgent => "Tell the agent",
            Step::TakeBack => "Take it back",
            Step::DoItMyself => "I do this myself",
            Step::Block => "Blocked…",
            Step::Cancel => "Cancel…",
            Step::OpenAgain => "Open again",
            Step::Edit => "Edit",
            Step::Remove => "Remove",
        }
    }
}

/// Its agent's terminal, while it is on the list and has not ended.
fn agent<'a>(objective: &Objective, desk: &'a Desk) -> Option<&'a crate::desk::Terminal> {
    desk.terminal(&objective.terminal).filter(|row| objective.there && row.state != State::Ended)
}

/// The name of the agent on it, while there is one.
pub fn who(objective: &Objective, desk: &Desk) -> Option<String> {
    agent(objective, desk).map(|row| row.title.clone())
}

pub fn mark(objective: &Objective, desk: &Desk) -> Mark {
    match objective.status {
        Status::Pending if !objective.waits.is_empty() => Mark::Waits,
        Status::Pending | Status::Unknown => Mark::Pending,
        Status::Done => Mark::Done,
        Status::Blocked => Mark::Blocked,
        Status::Cancelled => Mark::Cancelled,
        Status::InProgress if objective.terminal.is_empty() => Mark::Mine,
        Status::InProgress => match agent(objective, desk).map(|row| row.state) {
            None => Mark::Nobody,
            Some(State::Waiting) => Mark::Needs,
            Some(State::Done) => Mark::Check,
            Some(State::Failed) => Mark::Failed,
            Some(_) => Mark::Working,
        },
    }
}

/// The terminal of a hand-off whose new agent is on its way (objectives.py): its folder may take a while to make.
const STARTING: &str = "starting";

pub fn says(objective: &Objective, desk: &Desk) -> String {
    let who = || agent(objective, desk).map(|row| row.title.clone()).unwrap_or_default();
    let with_note = |word: &str| if objective.note.is_empty() { word.to_string() } else { format!("{word}: {}", objective.note) };
    match mark(objective, desk) {
        Mark::Waits => format!("waits for {}", objective.waits.join(", ")),
        Mark::Working => format!("{} works on it", who()),
        Mark::Needs => format!("{} needs you", who()),
        Mark::Failed => format!("{} stopped with an error", who()),
        Mark::Blocked => with_note("blocked"),
        Mark::Cancelled => with_note("cancelled"),
        Mark::Nobody if objective.terminal == STARTING => "its agent is starting, or never did".to_string(),
        other => other.word().to_string(),
    }
}

/// The one next button, and the menu.
pub fn steps(objective: &Objective, desk: &Desk) -> (Option<Step>, Vec<Step>) {
    use Step::*;
    if objective.status == Status::Unknown {
        return (None, vec![]);
    }
    if !objective.leaf {
        return (None, vec![Edit]); // its status is worked out from its parts
    }
    match mark(objective, desk) {
        Mark::Pending => (Some(HandOver), vec![DoItMyself, Block, Cancel, Edit, Remove]),
        Mark::Waits => (None, vec![Block, Cancel, Edit, Remove]),
        Mark::Working | Mark::Needs => (Some(ShowTerminal), vec![MarkDone, TakeBack, Block, Cancel, Edit]),
        Mark::Check => (Some(ShowTerminal), vec![MarkDone, TellAgent, TakeBack, Block, Cancel, Edit]),
        Mark::Failed => (Some(ShowTerminal), vec![TakeBack, MarkDone, Block, Cancel, Edit]),
        Mark::Nobody => (Some(TakeBack), vec![MarkDone, Block, Cancel, Edit]),
        Mark::Mine => (Some(MarkDone), vec![TakeBack, Block, Cancel, Edit]),
        Mark::Blocked => (Some(OpenAgain), vec![Cancel, Edit, Remove]),
        Mark::Done | Mark::Cancelled => (Some(OpenAgain), vec![Edit, Remove]),
    }
}

/// The rows of the list: each after what it needs, a part (1) under its whole (0). Ties keep the plan's own order.
pub fn rows(plan: &Plan) -> Vec<(usize, u8)> {
    let place: HashMap<&str, usize> = plan.objectives.iter().enumerate().map(|(n, o)| (o.key.as_str(), n)).collect();
    let top = |key: &str| -> Option<usize> {
        let n = *place.get(key)?;
        let parent = plan.objectives[n].parent.as_str();
        if parent.is_empty() { Some(n) } else { place.get(parent).copied() }
    };
    let ordered = |members: Vec<usize>, of: &dyn Fn(&str) -> Option<usize>| -> Vec<usize> {
        // Kahn's order among `members`: a need outside them does not hold one back.
        let inside: HashSet<usize> = members.iter().copied().collect();
        let mut needs: HashMap<usize, HashSet<usize>> = HashMap::new();
        for &n in &members {
            let o = &plan.objectives[n];
            let mut keys: Vec<&str> = o.needs.iter().map(String::as_str).collect();
            if o.parent.is_empty() {
                for part in plan.objectives.iter().filter(|p| p.parent == o.key) {
                    keys.extend(part.needs.iter().map(String::as_str));
                }
            }
            needs.insert(n, keys.into_iter().filter_map(of).filter(|m| *m != n && inside.contains(m)).collect());
        }
        let (mut out, mut left) = (Vec::new(), members);
        while !left.is_empty() {
            let at = left.iter().position(|n| needs[n].iter().all(|m| out.contains(m))).unwrap_or(0); // a circle: as stored
            out.push(left.remove(at));
        }
        out
    };
    let tops: Vec<usize> = (0..plan.objectives.len()).filter(|&n| plan.objectives[n].parent.is_empty() || !place.contains_key(plan.objectives[n].parent.as_str())).collect();
    let mut out = Vec::new();
    for n in ordered(tops, &top) {
        out.push((n, 0));
        let key = plan.objectives[n].key.as_str();
        let parts: Vec<usize> = (0..plan.objectives.len()).filter(|&m| plan.objectives[m].parent == key).collect();
        out.extend(ordered(parts, &|k: &str| place.get(k).copied()).into_iter().map(|m| (m, 1)));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::desk::{parse, Message, Project, Terminal};

    fn example(starts: &str) -> String {
        let doc = include_str!("../../docs/ipc-protocol.md");
        let at = doc.find(starts).unwrap_or_else(|| panic!("{starts}"));
        let rest = &doc[at..];
        rest[..rest.find("\n```").unwrap()].split("\n{\"type\": \"handed\"").next().unwrap().to_string()
    }

    #[test]
    fn selector_percentages_for_partial_complete_and_all_cancelled_plans() {
        for (done, of, percent) in [(1, 2, 50), (1, 1, 100), (0, 0, 0)] {
            let summary = Summary { done, of, ..Default::default() };
            assert!(summary.details().contains(&format!("{done}/{of} ({percent}%)")));
        }
    }

    #[test]
    fn every_state_of_a_plan_has_a_picture_and_only_the_usual_one_no_words() {
        let of = |state: &str| Summary { state: state.into(), ..Default::default() };
        let states = ["active", "paused", "completed", "archived"];
        assert_eq!(states.iter().map(|state| of(state).icon()).collect::<HashSet<_>>().len(), 4);
        assert!(states.iter().all(|state| crate::icons::known(of(state).icon())));
        assert_eq!(states.map(|state| of(state).tag()), [None, Some("Paused"), Some("Completed"), Some("Archived")]);
    }

    #[test]
    fn what_is_counted_and_what_waits_behind_an_objective() {
        let one = |key: &str, status, parent: &str, needs: &[&str], leaf| Objective { status, leaf, ..Objective { parent: parent.into(), ..o(key, needs, "") } };
        let plan = Plan { objectives: vec![one("O1", Status::Done, "", &[], true), one("O2", Status::Pending, "", &["O1"], false), one("O3", Status::Done, "O2", &[], true),
                                           one("O4", Status::Pending, "O2", &["O1", "O3"], true), one("O5", Status::Cancelled, "O2", &[], true)], ..Default::default() }; // fmt: skip
        assert_eq!((counts(&plan), parts(&plan, "O2"), parts(&plan, "O1")), ((2, 3), (1, 2), (0, 0)));
        assert_eq!(needed_by(&plan, "O1").iter().map(|o| o.key.as_str()).collect::<Vec<_>>(), ["O2", "O4"]);
        assert_eq!((percent(2, 22), percent(0, 0), capital("not begun"), capital("")), (9, 0, "Not begun".into(), String::new()));
    }

    #[test]
    fn same_key_and_revision_in_different_plans() {
        let plans = vec![
            Summary { id: 8, name: "One".into(), state: "active".into(), done: 1, of: 4, running: 2 },
            Summary { id: 9, name: "Two".into(), state: "paused".into(), ..Default::default() },
        ];
        let a = Plan { plans, project: 4, plan_id: 8, revision: 1, stamp: 3, wants: "First".into(),
            objectives: vec![Objective { key: "O1".into(), ..Default::default() }], ..Default::default() };
        let b = Plan { plan_id: 9, wants: "Second".into(), ..a.clone() };
        assert_eq!(a.current().unwrap().caption(), "One · active · 1/4 (25%) · 2 running");
        assert_eq!(b.current().unwrap().caption(), "Two · paused · 0/0 (0%) · 0 running");
        assert!(brief(&a, "O1").contains("First") && !brief(&b, "O1").contains("First"));
        assert_ne!(a.scope(), b.scope());
        let select = crate::desk::Ask::PlanManage { scope: a.scope(), action: "select", target: 9, name: String::new(), confirm: false };
        let wire: serde_json::Value = serde_json::from_str(&crate::desk::line(&select)).unwrap();
        assert_eq!(wire, serde_json::json!({"type":"plan_manage","project":4,"plan_id":8,"revision":1,"stamp":3,
                                            "action":"select","target":9,"name":"","confirm":false}));
    }

    #[test]
    fn an_agent_is_chosen_by_name_and_saved_by_key() {
        let one = |key: &str, name: &str, prompt| Offered { key: key.into(), name: name.into(), prompt, ..Default::default() };
        let agents = [one("claude", "Claude Code", true), one("codex", "Codex", true), one("agy", "Antigravity", false)];
        let (all, at) = agent_choices(&agents, "");
        assert_eq!((at, all.iter().map(|(key, _)| key.as_str()).collect::<Vec<_>>()), (0, vec!["", "claude", "codex", "agy"]));
        assert_eq!((all[1].1.as_str(), all[3].1.as_str()), ("Claude Code", "Antigravity (cannot be handed work yet)"));
        for typed in ["claude", "Claude Code", " claude code "] {
            assert_eq!((agent_choices(&agents, typed).1, whom(&agents, typed)), (1, "Claude Code".to_string()), "{typed}");
        }
        let (all, at) = agent_choices(&agents, "other");
        assert_eq!((all[at].clone(), whom(&agents, "other"), whom(&agents, "")), (("other".into(), "other (not known)".into()), "other".into(), "any agent".into()));
    }

    #[test]
    fn the_protocols_own_examples_are_read() {
        let Some(Message::Oplan(plan)) = parse(&example("{\"type\": \"oplan\"")) else { panic!("oplan") };
        let o = &plan.objectives[0];
        assert_eq!(plan.wants, "Only Python.");
        assert_eq!((plan.agents[0].key.as_str(), plan.agents[0].prompt), ("codex", true));
        assert_eq!((plan.revision, plan.stamp, o.key.as_str(), o.status, o.terminal.as_str(), o.leaf, o.there, plan.draft.clone()), (6, 11, "O3", Status::InProgress, "t7", true, true, None));
        let Some(Message::Handoff(card)) = parse(&example("{\"type\": \"handoff\"")) else { panic!("handoff") };
        assert_eq!((card.key.as_str(), card.starts[0].branch.as_str(), card.starts[1].branch.as_str(), card.running[0].terminal.as_str(), card.room), ("O5", "abel/o3-find-names", "", "t7", 2));
        assert!(!card.checks[1].ok && card.brief.starts_with("Objective O5"));
        let handed = parse(r#"{"type": "handed", "project": 1, "plan_id": 3, "key": "O5", "terminal": "t8", "sent": true, "why": ""}"#);
        assert_eq!(handed, Some(Message::Handed { project: 1, plan_id: 3, key: "O5".into(), terminal: "t8".into(), sent: true, why: String::new() }));
        let draft = parse(r#"{"type":"oplan","project":1,"objectives":[],"draft":{"goal":"g","working":true,"titles":["a"],"objectives":[],"problem":""}}"#);
        assert!(matches!(draft, Some(Message::Oplan(Plan { draft: Some(Draft { working: true, .. }), .. }))));
    }

    fn desk_with(state: State, ended: bool) -> Desk {
        let row = Terminal { id: "t7".into(), title: "Claude Code 1".into(), agent: "claude".into(), state: if ended { State::Ended } else { state }, ..Default::default() };
        Desk { projects: vec![Project { id: 1, terminals: vec![row], ..Default::default() }], ..Default::default() }
    }

    fn on(status: Status, terminal: &str) -> Objective {
        Objective { key: "O1".into(), status, terminal: terminal.into(), there: !terminal.is_empty(), leaf: true, ..Default::default() }
    }

    #[test]
    fn every_line_of_the_table() {
        use Step::*;
        let busy = desk_with(State::Working, false);
        let waits = Objective { waits: vec!["O3".into()], ..on(Status::Pending, "") };
        let cases: Vec<(Objective, Desk, Mark, &str, Option<Step>)> = vec![
            (on(Status::Pending, ""), busy.clone(), Mark::Pending, "not begun", Some(HandOver)),
            (waits, busy.clone(), Mark::Waits, "waits for O3", None),
            (on(Status::InProgress, "t7"), desk_with(State::Starting, false), Mark::Working, "Claude Code 1 works on it", Some(ShowTerminal)),
            (on(Status::InProgress, "t7"), busy.clone(), Mark::Working, "Claude Code 1 works on it", Some(ShowTerminal)),
            (on(Status::InProgress, "t7"), desk_with(State::Unknown, false), Mark::Working, "Claude Code 1 works on it", Some(ShowTerminal)),
            (on(Status::InProgress, "t7"), desk_with(State::Waiting, false), Mark::Needs, "Claude Code 1 needs you", Some(ShowTerminal)),
            (on(Status::InProgress, "t7"), desk_with(State::Done, false), Mark::Check, "ready for your check", Some(ShowTerminal)),
            (on(Status::InProgress, "t7"), desk_with(State::Failed, false), Mark::Failed, "Claude Code 1 stopped with an error", Some(ShowTerminal)),
            (on(Status::InProgress, "t7"), desk_with(State::Working, true), Mark::Nobody, "nobody on it", Some(TakeBack)),
            (Objective { there: false, ..on(Status::InProgress, "t7") }, busy.clone(), Mark::Nobody, "nobody on it", Some(TakeBack)),
            (on(Status::InProgress, "t9"), busy.clone(), Mark::Nobody, "nobody on it", Some(TakeBack)),
            (on(Status::InProgress, "starting"), busy.clone(), Mark::Nobody, "its agent is starting, or never did", Some(TakeBack)),
            (on(Status::InProgress, ""), busy.clone(), Mark::Mine, "you are on it", Some(MarkDone)),
            (on(Status::Done, ""), busy.clone(), Mark::Done, "done", Some(OpenAgain)),
            (Objective { note: "no cable".into(), ..on(Status::Blocked, "") }, busy.clone(), Mark::Blocked, "blocked: no cable", Some(OpenAgain)),
            (Objective { note: "not needed".into(), ..on(Status::Cancelled, "") }, busy.clone(), Mark::Cancelled, "cancelled: not needed", Some(OpenAgain)),
        ];
        for (o, desk, wanted, words, next) in cases {
            assert_eq!((mark(&o, &desk), says(&o, &desk).as_str(), steps(&o, &desk).0), (wanted, words, next), "{o:?}");
        }
        assert_eq!(steps(&on(Status::InProgress, "t7"), &desk_with(State::Done, false)).1[0], MarkDone);
    }

    #[test]
    fn the_brief_is_the_cores() {
        let plan = Plan { goal: "See who talked to whom in a capture".into(), objectives: vec![
            Objective { key: "O3".into(), title: "Find names in DNS and TLS".into(), branch: "abel/packet-lab-names".into(), ..Default::default() },
            Objective { key: "O5".into(), title: "Draw the timeline".into(), goal: "One bar for each flow, in the order the flows began.".into(), needs: vec!["O3".into()],
                        done_when: vec!["every flow of a sample capture has one bar".into(), "the names found in O3 label the bars".into()], ..Default::default() }], ..Default::default() };
        // letter for letter as core/tests/test_handoff.py::test_the_brief_is_whole
        assert_eq!(brief(&plan, "O5"), "Objective O5: Draw the timeline\n\nOne bar for each flow, in the order the flows began.\n\nIt is done when:\n- every flow of a sample capture has one bar\n- the names found in O3 label the bars\n\nDone before this:\n- O3 Find names in DNS and TLS (branch abel/packet-lab-names)\n\nIt is a part of this goal: See who talked to whom in a capture");
        assert_eq!(brief(&plan, "O9"), "");
        let wanted = Plan { wants: "Only Python.\nNo cloud.".into(), ..plan };
        assert!(brief(&wanted, "O5").ends_with("It is a part of this goal: See who talked to whom in a capture\n\nWhat the owner wants for the whole project:\nOnly Python.\nNo cloud."));
    }

    #[test]
    fn every_mark_has_words_and_a_shape_of_its_own() {
        let all = [Mark::Pending, Mark::Waits, Mark::Working, Mark::Needs, Mark::Check, Mark::Failed, Mark::Nobody, Mark::Mine, Mark::Done, Mark::Blocked, Mark::Cancelled];
        for part in [Mark::word, Mark::icon] {
            assert_eq!(all.iter().map(|m| part(*m)).collect::<HashSet<_>>().len(), all.len());
        }
        assert!(all.iter().all(|m| crate::icons::known(m.icon())), "a mark without a picture");
    }

    #[test]
    fn an_unknown_status_is_pending_without_a_button() {
        let found = parse(r#"{"type":"oplan","project":1,"objectives":[{"key":"O1","status":"finished","leaf":true}]}"#);
        let Some(Message::Oplan(plan)) = found else { panic!("{found:?}") };
        let o = &plan.objectives[0];
        assert_eq!((o.status, mark(o, &Desk::default()), steps(o, &Desk::default())), (Status::Unknown, Mark::Pending, (None, vec![])));
        let whole = Objective { leaf: false, ..on(Status::Pending, "") };
        assert_eq!(steps(&whole, &Desk::default()), (None, vec![Step::Edit]));
    }

    fn o(key: &str, needs: &[&str], parent: &str) -> Objective {
        Objective { key: key.into(), needs: needs.iter().map(|n| n.to_string()).collect(), parent: parent.into(), ..Default::default() }
    }

    #[test]
    fn rows_come_after_what_they_need_and_parts_under_their_whole() {
        // stored out of order: O4 needs O2's part O3; O2's parts need each other backwards
        let plan = Plan { objectives: vec![o("O4", &["O3"], ""), o("O5", &["O6"], "O2"), o("O2", &[], ""), o("O6", &[], "O2"), o("O1", &[], ""), o("O3", &[], "O2")], ..Default::default() };
        let keys: Vec<(&str, u8)> = rows(&plan).into_iter().map(|(n, depth)| (plan.objectives[n].key.as_str(), depth)).collect();
        assert_eq!(keys, [("O2", 0), ("O6", 1), ("O5", 1), ("O3", 1), ("O4", 0), ("O1", 0)]);
        let circle = Plan { objectives: vec![o("O1", &["O2"], ""), o("O2", &["O1"], "")], ..Default::default() };
        assert_eq!(rows(&circle).len(), 2);
        assert_eq!(rows(&Plan::default()), []);
    }
}
