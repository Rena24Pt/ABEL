//! The owner's projects and their terminals as the window knows them: what the core says, what a click asks
//! for (the list's rows are in navigator.rs). No window code in it, so all of it is unit tested. The messages
//! are in docs/ipc-protocol.md, "The desk".

use crate::plan::{Mark, Scope, Summary};
use crate::protocol::{IMAGE_PART_BYTES, MAX_IMAGE_BYTES};
use serde::Deserialize;

#[derive(Debug, Clone, Copy, PartialEq, Default, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Prompt,
    Running,
    Ended,
    // An agent's, as its own hooks say.
    Starting,
    Working,
    /// It asks the owner something.
    Waiting,
    /// It waits for the next prompt.
    Done,
    #[serde(rename = "error")]
    Failed,
    /// Also for a word this window does not know.
    #[default]
    #[serde(other)]
    Unknown,
}

impl State {
    pub fn word(self) -> &'static str {
        match self {
            State::Prompt => "at the prompt",
            State::Running => "running",
            State::Ended => "ended",
            State::Starting => "starting",
            State::Working => Mark::Working.word(), // the plan's own words, wherever it says the same
            State::Waiting => Mark::Needs.word(),
            State::Done => "your turn",
            State::Failed => Mark::Failed.word(),
            State::Unknown => "not known",
        }
    }

    /// Its picture (icons.rs), and the class that colours it. Each is another shape.
    pub fn mark(self) -> &'static str {
        match self {
            State::Prompt => "prompt",
            State::Running | State::Working => "running",
            State::Ended => "ended",
            State::Starting => "starting",
            State::Waiting => "waiting",
            State::Done => "done",
            State::Failed => "failed",
            State::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Terminal {
    pub id: String,
    pub title: String,
    pub folder: String,
    pub command: String,
    pub state: State,
    pub program: String,
    pub code: Option<i32>,
    /// Which coding agent it is; empty for a shell.
    pub agent: String,
    /// The branch it was started on, when it works in a folder of its own. Another may be out there by now: see `on`.
    pub branch: String,
    /// The branch that is checked out where an agent works; empty when none is.
    pub on: String,
    /// When its state began.
    pub since: i64,
    /// It tells what it is doing.
    pub reports: bool,
    /// The objective of the plan it is on.
    pub objective: String,
    pub plan_id: i64,
    /// The objective it is on, else the last one it was on.
    pub task: Option<Task>,
    /// Which of its project's `trees` its folder is in.
    pub tree: String,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Task {
    pub key: String,
    pub title: String,
    pub status: String,
}

/// A checkout that a project's terminals are in: the project's own folder, or a worktree beside it.
#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Tree {
    /// Its folder. The branch in it may change.
    pub id: String,
    pub branch: String,
    /// The commit's first characters, where no branch is checked out.
    pub commit: String,
    pub git: bool,
    pub linked: bool,
    pub there: bool,
    /// The project's own folder is in it.
    pub main: bool,
    /// Inside the protected worktree area. Creation and adoption are reported separately by the picker.
    pub made: bool,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Project {
    pub id: i64,
    pub name: String,
    pub folder: String,
    pub there: bool,
    pub terminals: Vec<Terminal>,
    /// None: it has no plan.
    pub plan: Option<PlanLine>,
    /// Its plans in the order they were made.
    pub plans: Vec<Summary>,
    pub trees: Vec<Tree>,
}

/// What the list knows of a project's plan: when it changed, and how far it is.
#[derive(Debug, Clone, Copy, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct PlanLine {
    pub id: i64,
    pub stamp: i64,
    pub done: i64,
    pub of: i64,
}

/// A terminal of the owner's in another window.
#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Other {
    pub id: String,
    pub name: String,
    pub program: String,
    pub workspace: String,
    /// A terminal can be opened in its folder.
    #[serde(default)]
    pub here: bool,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Desk {
    /// tmux did not answer: the states are as they were last seen.
    pub away: bool,
    pub projects: Vec<Project>,
    /// The terminal that was just made, in the answer to that.
    pub new: Option<String>,
    /// The agents' screen and its windows; empty from an older core, or one without it.
    pub workspace: Space,
}

/// The screen where agents' windows appear instead of the owner's.
#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Space {
    /// "on" while it runs.
    pub screen: String,
    /// Newest first.
    pub windows: Vec<AgentWin>,
    /// The agents started outside ABEL that have windows there.
    pub outside: Vec<Outside>,
    /// Its Wayland socket, a full path checked by the core; "" while it is off.
    pub display: String,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct AgentWin {
    pub id: i64,
    /// What `grim -T` takes to photograph it.
    pub capture: String,
    pub focused: bool,
    pub program: String,
    pub title: String,
    pub width: i64,
    pub height: i64,
    /// Its agent's marker: a terminal's id, or "pid:N" for one started outside ABEL; "" when not known whose.
    pub agent: String,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Outside {
    pub agent: String,
    pub name: String,
    pub project: String,
    pub state: String,
    pub ended: bool,
}

/// What an agent changed since it was started.
#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Changes {
    pub terminal: String,
    pub branch: String,
    pub files: Vec<Change>,
    pub count: usize,
    /// The same, one commit at a time, newest first; what is not committed yet first, with `commit` "". Empty from an
    /// older core.
    pub commits: Vec<Group>,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Group {
    pub commit: String,
    pub subject: String,
    pub files: Vec<Change>,
    pub count: usize,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Change {
    pub path: String,
    /// Lines; None when it is not text.
    pub added: Option<i64>,
    pub removed: Option<i64>,
    /// git does not know it yet.
    pub new: bool,
}

/// One file's lines as they changed: git's hunks and lines.
#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Diff {
    pub terminal: String,
    pub path: String,
    pub lines: Vec<String>,
    pub more: bool,
    /// As asked: None for all, "" for what is not committed yet.
    pub commit: Option<String>,
}

/// What can be started in a project, and how.
#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Card {
    pub project: i64,
    pub folder: String,
    pub agents: Vec<Offered>,
    /// A branch and a folder of its own can be made.
    pub own_branch: bool,
    pub repository: bool,
    /// The branch, or the commit, that one would start from.
    pub from: String,
    /// Instruction files that are not in git, so not in its folder.
    pub missing: Vec<String>,
    pub unsaved: i64,
    /// In the commit it starts from: empty folders in a branch of its own until updated there.
    pub submodules: i64,
    /// Why the project's own folder is not free.
    pub taken: String,
    pub room: i64,
    /// What a new branch's name begins with.
    pub under: String,
    /// A terminal in an agent's worktree: the new agent goes on there, on `branch`.
    pub beside: String,
    pub branch: String,
    /// The core's mark of the folder and branch this card shows: sent back with the yes, so that nothing starts elsewhere.
    pub seen: String,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Origin {
    Created,
    Adopted,
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Worktree {
    pub folder: String,
    pub branch: String,
    pub detached: bool,
    pub modified: Option<bool>,
    pub origin: Origin,
    pub terminals: Vec<String>,
    pub why: String,
    pub selection: String,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Worktrees {
    pub project: i64,
    pub agent: String,
    pub request: u64,
    pub items: Vec<Worktree>,
    pub problem: String,
    pub more: usize,
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Offered {
    pub key: String,
    pub name: String,
    /// It takes a first prompt.
    pub prompt: bool,
    /// Why it cannot be started here. Empty: it can.
    pub why: String,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Message {
    Desk(Desk),
    AgentCard(Card),
    AgentWorktrees(Worktrees),
    DeskFiles(Changes),
    DeskDiff(Diff),
    /// `sent`: Enter was pressed after it.
    ComposeSent { terminal: String, sent: bool, #[serde(default)] why: String },
    /// Her answer to question `n`.
    ComposeText { n: u32, #[serde(default)] text: String, #[serde(default)] problem: String },
    Windows { windows: Vec<Other> },
    Oplan(crate::plan::Plan),
    Handoff(Box<crate::plan::Handoff>),
    /// `sent` false: the text stands in the agent's line.
    Handed { project: i64, plan_id: i64, key: String, terminal: String, #[serde(default)] sent: bool, #[serde(default)] why: String },
    Error {
        #[serde(default)]
        code: String,
        #[serde(default)]
        message: String,
        #[serde(default)]
        terminal: Option<String>,
        #[serde(default)]
        project: Option<i64>,
    },
}

pub fn parse(line: &str) -> Option<Message> {
    serde_json::from_str(line).ok()
}

/// What the window asks of the core.
#[derive(Debug, Clone, PartialEq)]
pub enum Ask {
    Watch(bool),
    ProjectNew(String),
    ProjectForget(i64),
    /// `beside`: a terminal whose folder it gets; empty: the project's.
    New { project: i64, title: String, command: String, beside: String },
    Again(String),
    Rename(String, String),
    Move(String, i64),
    /// Another one with the same folder and command.
    Like(String),
    /// Its folder, in the file manager.
    Folder(String),
    Outside(String),
    Close { terminal: String, sure: bool },
    /// What can be started in this project? With a terminal: in the worktree that one is in.
    AgentCard(i64, String),
    AgentWorktrees { project: i64, agent: String, request: u64 },
    StartExisting { project: i64, agent: String, prompt: String, selection: String, adopt: bool },
    /// `title`: what it is for, which names its branch.
    AgentStart { project: i64, agent: String, own_branch: bool, prompt: String, title: String, beside: String, seen: String },
    WorktreeRemove { terminal: String, sure: bool },
    Files(String),
    /// One file of what Files listed: the terminal, the path, and its commit (None: all; "": not committed yet).
    Diff(String, String, Option<String>),
    Send { terminal: String, text: String, sure: bool, helped: bool },
    Improve { terminal: String, number: u32, text: String },
    /// One part of a picture for an agent: see `image_asks`.
    Image { terminal: String, index: usize, last: bool, data: String },
    ImproveStop,
    WindowsGet,
    WindowGo(String),
    WindowHere(String),
    /// A window on the agents' screen, at the owner's click.
    WorkspaceClose(i64, String),
    WorkspaceFocus(i64, String),
    PlanGet(i64),
    /// `wants`: what the owner wants for the whole project ("" for nothing).
    PlanManage { scope: Scope, action: &'static str, name: String, target: i64, confirm: bool },
    PlanGoal { scope: Scope, goal: String, wants: String },
    PlanClear { scope: Scope },
    ObjectiveSave { scope: Scope, objective: crate::plan::Edit },
    ObjectiveDrop { scope: Scope, key: String },
    /// A status word of the protocol's; blocked and cancelled need the note.
    ObjectiveStatus { scope: Scope, key: String, status: &'static str, note: String },
    PlanDraft { scope: Scope, goal: String, notes: String },
    PlanDraftStop(Scope),
    PlanAccept { scope: Scope },
    HandoffCard { scope: Scope, key: String },
    /// `terminal`: a running agent's; else a new `agent`.
    HandoffStart { scope: Scope, key: String, text: String, agent: String, own_branch: bool, start: String, terminal: String, sure: bool, seen: String },
}

/// A picture pasted into an agent's terminal, as the parts that are sent. None when it is empty or too big.
pub fn image_asks(terminal: &str, image: &[u8]) -> Option<Vec<Ask>> {
    if image.is_empty() || image.len() > MAX_IMAGE_BYTES {
        return None;
    }
    let count = image.len().div_ceil(IMAGE_PART_BYTES);
    Some(image.chunks(IMAGE_PART_BYTES).enumerate().map(|(index, piece)| Ask::Image { terminal: terminal.to_string(), index, last: index + 1 == count, data: gtk4::glib::base64_encode(piece).to_string() }).collect())
}

pub fn line(ask: &Ask) -> String {
    use serde_json::json;
    match ask {
        Ask::Watch(on) => json!({ "type": "desk_watch", "on": on }),
        Ask::ProjectNew(folder) => json!({ "type": "project_new", "folder": folder, "name": "" }),
        Ask::ProjectForget(project) => json!({ "type": "project_forget", "project": project }),
        Ask::New { project, title, command, beside } => json!({ "type": "terminal_new", "project": project, "kind": "shell", "title": title, "command": command, "beside": beside }),
        Ask::Again(terminal) => json!({ "type": "terminal_again", "terminal": terminal }),
        Ask::Rename(terminal, title) => json!({ "type": "terminal_rename", "terminal": terminal, "title": title }),
        Ask::Move(terminal, project) => json!({ "type": "terminal_move", "terminal": terminal, "project": project }),
        Ask::Like(terminal) => json!({ "type": "terminal_like", "terminal": terminal }),
        Ask::Folder(terminal) => json!({ "type": "terminal_folder", "terminal": terminal }),
        Ask::Outside(terminal) => json!({ "type": "terminal_outside", "terminal": terminal }),
        Ask::Close { terminal, sure } => json!({ "type": "terminal_close", "terminal": terminal, "sure": sure }),
        Ask::AgentCard(project, beside) => json!({ "type": "agent_card", "project": project, "beside": beside }),
        Ask::AgentWorktrees { project, agent, request } => json!({ "type": "agent_worktrees", "project": project, "agent": agent, "request": request }),
        Ask::StartExisting { project, agent, prompt, selection, adopt } => json!({ "type": "agent_start", "project": project, "agent": agent, "place": "existing",
            "prompt": prompt, "selection": selection, "adopt": adopt }),
        Ask::AgentStart { project, agent, own_branch, prompt, title, beside, seen } => json!({ "type": "agent_start", "project": project, "agent": agent, "prompt": prompt, "title": title, "beside": beside, "seen": seen,
             "place": match (own_branch, beside.is_empty()) { (true, _) => "worktree", (_, true) => "folder", _ => "beside" } }),
        Ask::WorktreeRemove { terminal, sure } => json!({ "type": "worktree_remove", "terminal": terminal, "sure": sure }),
        Ask::Files(terminal) => json!({ "type": "desk_files", "terminal": terminal }),
        Ask::Diff(terminal, path, None) => json!({ "type": "desk_diff", "terminal": terminal, "path": path }),
        Ask::Diff(terminal, path, Some(commit)) => json!({ "type": "desk_diff", "terminal": terminal, "path": path, "commit": commit }),
        Ask::Send { terminal, text, sure, helped } => json!({ "type": "compose_send", "terminal": terminal, "text": text, "sure": sure, "helped": helped }),
        Ask::Improve { terminal, number, text } => json!({ "type": "compose_improve", "terminal": terminal, "n": number, "text": text }),
        Ask::Image { terminal, index, last, data } => json!({ "type": "terminal_image", "terminal": terminal, "index": index, "last": last, "data": data }),
        Ask::ImproveStop => json!({ "type": "compose_stop" }),
        Ask::WindowsGet => json!({ "type": "windows_get" }),
        Ask::WindowHere(window) => json!({ "type": "window_here", "window": window }),
        Ask::WindowGo(window) => json!({ "type": "window_go", "window": window }),
        Ask::WorkspaceFocus(window, capture) => json!({ "type": "workspace_focus", "window": window, "capture": capture }),
        Ask::WorkspaceClose(window, capture) => json!({ "type": "workspace_close", "window": window, "capture": capture }),
        Ask::PlanGet(project) => json!({ "type": "plan_get", "project": project }),
        Ask::PlanManage { scope, action, name, target, confirm } => json!({ "type": "plan_manage", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp, "action": action, "name": name, "target": target, "confirm": confirm }),
        Ask::PlanGoal { scope, goal, wants } => json!({ "type": "plan_goal", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp,  "goal": goal, "wants": wants }),
        Ask::PlanClear { scope } => json!({ "type": "plan_clear", "confirm": true, "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp }),
        Ask::ObjectiveSave { scope, objective } => json!({ "type": "objective_save", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp,  "objective": objective }),
        Ask::ObjectiveDrop { scope, key } => json!({ "type": "objective_drop", "confirm": true, "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp,  "key": key }),
        Ask::ObjectiveStatus { scope, key, status, note } => json!({ "type": "objective_status", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp, "key": key, "status": status, "note": note }),
        Ask::PlanDraft { scope, goal, notes } => json!({ "type": "plan_draft", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp, "goal": goal, "notes": notes }),
        Ask::PlanDraftStop(scope) => json!({ "type": "plan_draft_stop", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp }),
        Ask::PlanAccept { scope } => json!({ "type": "plan_accept", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp }),
        Ask::HandoffCard { scope, key } => json!({ "type": "handoff_card", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp, "key": key }),
        Ask::HandoffStart { scope, key, text, agent, own_branch, start, terminal, sure, seen } => json!({ "type": "handoff_start", "project": scope.project, "plan_id": scope.plan_id, "revision": scope.revision, "stamp": scope.stamp, "key": key,
             "text": text, "agent": agent, "place": if *own_branch { "worktree" } else { "folder" }, "start": start, "terminal": terminal, "sure": sure, "seen": seen }),
    }
    .to_string()
}

impl Terminal {
    /// Its agent is done with an objective, and the owner has not looked yet.
    pub fn to_check(&self) -> bool {
        self.state == State::Done && !self.objective.is_empty()
    }

    /// What it does right now, in a word or two.
    pub fn says(&self) -> String {
        match (self.state, self.code) {
            (State::Running, _) if self.agent.is_empty() && !self.program.trim().is_empty() => self.program.trim().to_string(),
            (State::Ended, Some(code)) if code != 0 => format!("ended, code {code}"),
            _ if self.to_check() => Mark::Check.word().to_string(),
            (state, _) => state.word().to_string(),
        }
    }
}

impl Desk {
    pub fn terminal(&self, id: &str) -> Option<&Terminal> {
        self.projects.iter().flat_map(|project| &project.terminals).find(|terminal| terminal.id == id)
    }

    /// The agents that ask the owner something, the oldest question first.
    pub fn needs(&self) -> Vec<&str> {
        let mut found: Vec<&Terminal> = self.projects.iter().flat_map(|project| &project.terminals).filter(|one| one.state == State::Waiting).collect();
        found.sort_by_key(|one| one.since);
        found.into_iter().map(|one| one.id.as_str()).collect()
    }

    pub fn project_of(&self, terminal: &str) -> Option<&Project> {
        self.projects.iter().find(|project| project.terminals.iter().any(|one| one.id == terminal))
    }
}

/// At most this many characters are sent to an agent at once (compose.py decides; this only says it earlier).
pub const SENT: usize = 8000;

/// Why this text cannot be sent to an agent, if so.
pub fn too_much(text: &str) -> Option<String> {
    let text = text.trim();
    let count = text.chars().count();
    match text.chars().next() {
        Some(first @ ('!' | '/' | '#' | '-')) => Some(format!("A text that begins with {first} is a command to these programs. Begin it with a word.")),
        _ if count > SENT => Some(format!("That is {count} characters; at most {SENT} are sent at once.")),
        _ => None,
    }
}

/// A folder as the owner writes it: from their home on, when it is in there.
pub fn short(folder: &str, home: &str) -> String {
    match folder.strip_prefix(home.trim_end_matches('/')) {
        Some("") => "~".to_string(),
        Some(rest) if rest.starts_with('/') => format!("~{rest}"),
        _ => folder.to_string(),
    }
}

/// What to show when this terminal goes: the one after it in its project, else the one before, else any.
pub fn after_close(desk: &Desk, closed: &str) -> Option<String> {
    let beside = desk.project_of(closed).and_then(|project| {
        let at = project.terminals.iter().position(|one| one.id == closed)?;
        project.terminals.get(at + 1).or_else(|| project.terminals.get(at.checked_sub(1)?))
    });
    beside.or_else(|| desk.projects.iter().flat_map(|project| &project.terminals).find(|one| one.id != closed)).map(|one| one.id.clone())
}

/// Its worktree can be removed from this terminal, once it has ended: from an agent's, else from a shell's where no agent is left.
pub fn can_remove(project: &Project, one: &Terminal) -> bool {
    project.trees.iter().any(|tree| tree.id == one.tree && tree.made && !tree.main)
        && (!one.agent.is_empty() || !project.terminals.iter().any(|other| other.tree == one.tree && !other.agent.is_empty()))
}

/// The folders made for agents that nothing would show any more when this project is forgotten.
pub fn left_behind(project: &Project) -> Vec<String> {
    project.trees.iter().filter(|tree| tree.made && tree.there && !tree.main).map(|tree| tree.id.clone()).collect()
}

/// The question before something that runs is closed. Plain text: a program may be called anything.
pub fn close_question(program: &str) -> String {
    let program: String = program.chars().filter(|c| !c.is_control()).take(40).collect();
    match program.trim() {
        "" => "Something still runs in this terminal. Close it anyway?".to_string(),
        program => format!("{program} still runs in this terminal. Close it anyway?"),
    }
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;

    use super::*;

    fn terminal(id: &str, state: State) -> Terminal {
        Terminal { id: id.into(), title: format!("shell {id}"), state, program: "htop".into(), ..Default::default() }
    }

    fn desk() -> Desk {
        Desk { away: false, new: None, workspace: Default::default(), projects: vec![
            Project { id: 1, name: "lab".into(), folder: "/srv/lab".into(), there: true, terminals: vec![terminal("t1", State::Prompt), terminal("t2", State::Running), terminal("t3", State::Ended)], ..Default::default() },
            Project { id: 2, name: "gone".into(), there: false, ..Default::default() },
            Project { id: 3, name: "web".into(), there: true, terminals: vec![terminal("t9", State::Ended)], ..Default::default() }] }
    }

    #[test]
    fn the_protocols_own_example_is_read() {
        let found = parse(r#"{"type": "desk", "away": false,
 "projects": [{"id": 1, "name": "lab", "folder": "/srv/lab", "there": true, "terminals": [
   {"id": "t7", "kind": "shell", "title": "shell 1", "folder": "/srv/lab", "command": "", "state": "prompt",
    "program": "bash", "started": "2026-12-16T10:00:00+00:00", "ended": null, "code": null}]}],
 "found": [{"id": "t3", "program": "bash"}]}"#);
        let Some(Message::Desk(desk)) = found else { panic!("{found:?}") };
        let shell = desk.terminal("t7").unwrap();
        assert_eq!((desk.projects[0].name.as_str(), desk.projects[0].there, shell.title.as_str(), shell.state, shell.code, desk.new.clone()), ("lab", true, "shell 1", State::Prompt, None, None));
        assert!(matches!(parse(r#"{"type":"desk","projects":[],"new":"t8"}"#), Some(Message::Desk(Desk { new: Some(new), .. })) if new == "t8"));
        assert_eq!(parse(r#"{"type":"windows","windows":[{"id":"0x1","name":"lab","program":"htop","workspace":"3","here":true}]}"#),
                   Some(Message::Windows { windows: vec![Other { id: "0x1".into(), name: "lab".into(), program: "htop".into(), workspace: "3".into(), here: true }] }));
        assert_eq!(parse(r#"{"type":"error","code":"still_running","message":"sleep still runs in it.","terminal":"t7"}"#),
                   Some(Message::Error { code: "still_running".into(), message: "sleep still runs in it.".into(), terminal: Some("t7".into()), project: None }));
        let planned = parse(r#"{"type":"desk","projects":[{"id":1,"plan":{"stamp":11,"done":2,"of":8},"terminals":[{"id":"t7","objective":"O3"}]},{"id":2,"plan":null}]}"#);
        let Some(Message::Desk(planned)) = planned else { panic!("{planned:?}") };
        assert_eq!((planned.projects[0].plan, planned.projects[1].plan, planned.terminal("t7").unwrap().objective.as_str()), (Some(PlanLine { id: 0, stamp: 11, done: 2, of: 8 }), None, "O3"));
    }

    #[test]
    fn a_forgotten_project_names_the_folders_it_leaves() {
        let tree = |id: &str, made, there| Tree { id: id.into(), made, there, main: !made, ..Default::default() };
        let project = Project { trees: vec![tree("/srv/lab", false, true), tree("/w/lab-codex-1", true, true), tree("/w/gone", true, false)], ..Default::default() };
        assert_eq!(left_behind(&project), ["/w/lab-codex-1"]);
    }

    #[test]
    fn a_shell_offers_to_remove_the_folder_only_where_no_agent_is_left() {
        let one = |id: &str, agent: &str, tree: &str| Terminal { id: id.into(), agent: agent.into(), tree: tree.into(), ..Default::default() };
        let (shell, agent, own) = (one("t2", "", "/w/a"), one("t1", "codex", "/w/a"), one("t3", "", "/srv/lab"));
        let trees = vec![Tree { id: "/srv/lab".into(), main: true, ..Default::default() }, Tree { id: "/w/a".into(), made: true, ..Default::default() }];
        let mut project = Project { trees, terminals: vec![agent.clone(), shell.clone(), own.clone()], ..Default::default() };
        assert_eq!([&agent, &shell, &own].map(|one| can_remove(&project, one)), [true, false, false]);
        project.terminals.remove(0);
        assert!(can_remove(&project, &shell) && !can_remove(&project, &own));
    }

    #[test]
    fn the_answers_about_an_agent_are_read() {
        assert_eq!(parse(r#"{"type":"compose_sent","terminal":"t7","sent":false,"why":"x"}"#), Some(Message::ComposeSent { terminal: "t7".into(), sent: false, why: "x".into() }));
        assert_eq!(parse(r#"{"type":"compose_text","n":4,"text":"b","problem":""}"#), Some(Message::ComposeText { n: 4, text: "b".into(), problem: String::new() }));
        let files = parse(r#"{"type":"desk_files","terminal":"t7","branch":"abel/x","files":[{"path":"a","added":1,"removed":null,"new":false}],"count":9}"#);
        assert!(matches!(files, Some(Message::DeskFiles(Changes { count: 9, files, .. })) if files[0].added == Some(1) && files[0].removed.is_none()));
        let diff = parse(r#"{"type":"desk_diff","terminal":"t7","path":"a","lines":["+x"],"more":true}"#);
        assert_eq!(diff, Some(Message::DeskDiff(Diff { terminal: "t7".into(), path: "a".into(), lines: vec!["+x".into()], more: true, commit: None })));
        let grouped = parse(r#"{"type":"desk_files","terminal":"t7","files":[],"count":0,"commits":[{"commit":"","subject":"","files":[{"path":"a","added":1,"removed":0,"new":true}],"count":1}]}"#);
        assert!(matches!(grouped, Some(Message::DeskFiles(Changes { commits, .. })) if commits[0].files[0].new && commits[0].commit.is_empty()));
        let card = parse(r#"{"type":"agent_card","project":1,"folder":"/x","agents":[{"key":"codex","name":"Codex","prompt":true,"why":""}],"own_branch":true,"repository":true,"from":"main","missing":[],"unsaved":0,"taken":"","room":3}"#);
        assert!(matches!(card, Some(Message::AgentCard(Card { room: 3, own_branch: true, agents, .. })) if agents[0].prompt));
        let listed = parse(r#"{"type":"agent_worktrees","project":1,"agent":"codex","request":3,"items":[{"branch":"abel/ci","folder":"/x/CI work","origin":"unknown","modified":true,"detached":false,"terminals":[],"why":"","selection":"0123456789abcdef0123456789abcdef"}],"problem":"","more":0}"#);
        assert!(matches!(listed, Some(Message::AgentWorktrees(Worktrees { request: 3, items, .. }))
            if items[0].folder == "/x/CI work" && items[0].origin == Origin::Unknown && items[0].modified == Some(true)));
    }

    #[test]
    fn an_unknown_word_is_not_known() {
        let found = parse(r#"{"type":"desk","later":1,"projects":[{"id":1,"terminals":[{"id":"t1","state":"dreaming","agent":"x"},{"id":"t2","state":"ended","code":3}]}]}"#);
        let Some(Message::Desk(desk)) = found else { panic!("{found:?}") };
        assert_eq!((desk.terminal("t1").unwrap().state, desk.terminal("t2").unwrap().says()), (State::Unknown, "ended, code 3".to_string()));
        for odd in ["", "7", "{}", r#"{"type":"hello"}"#, r#"{"type":"desk","projects":5}"#] {
            assert_eq!(parse(odd), None, "{odd}");
        }
    }

    #[test]
    fn a_picture_for_an_agent_goes_in_parts() {
        let parts = image_asks("t7", &vec![7u8; IMAGE_PART_BYTES * 2]).unwrap();
        let ends: Vec<_> = parts.iter().map(|part| matches!(part, Ask::Image { last: true, .. })).collect();
        assert_eq!(ends, [false, true]);
        assert!(parts.iter().all(|part| line(part).len() < 64 * 1024));
        assert!(image_asks("t7", &[]).is_none() && image_asks("t7", &vec![0u8; MAX_IMAGE_BYTES + 1]).is_none());
    }

    #[test]
    fn every_ask_is_the_line_the_core_takes() {
        let t = || "t7".to_string();
        for (ask, wanted) in [
            (Ask::AgentWorktrees { project: 2, agent: "codex".into(), request: 9 }, r#"{"type":"agent_worktrees","project":2,"agent":"codex","request":9}"#),
            (Ask::StartExisting { project: 2, agent: "codex".into(), prompt: "go".into(), selection: "a".repeat(32), adopt: true },
             r#"{"type":"agent_start","project":2,"agent":"codex","place":"existing","prompt":"go","selection":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","adopt":true}"#),
            (Ask::Watch(true), r#"{"type":"desk_watch","on":true}"#),
            (Ask::ProjectNew("/srv/a \"b\"".into()), r#"{"type":"project_new","folder":"/srv/a \"b\"","name":""}"#), (Ask::ProjectForget(2), r#"{"type":"project_forget","project":2}"#),
            (Ask::New { project: 1, title: "box".into(), command: "ssh pve".into(), beside: String::new() }, r#"{"type":"terminal_new","project":1,"kind":"shell","title":"box","command":"ssh pve","beside":""}"#),
            (Ask::Again(t()), r#"{"type":"terminal_again","terminal":"t7"}"#), (Ask::Rename(t(), "x".into()), r#"{"type":"terminal_rename","terminal":"t7","title":"x"}"#),
            (Ask::Outside(t()), r#"{"type":"terminal_outside","terminal":"t7"}"#), (Ask::Close { terminal: t(), sure: true }, r#"{"type":"terminal_close","terminal":"t7","sure":true}"#),
            (Ask::Move(t(), 2), r#"{"type":"terminal_move","terminal":"t7","project":2}"#), (Ask::Like(t()), r#"{"type":"terminal_like","terminal":"t7"}"#),
            (Ask::Folder(t()), r#"{"type":"terminal_folder","terminal":"t7"}"#),
            (Ask::Files(t()), r#"{"type":"desk_files","terminal":"t7"}"#), (Ask::Diff(t(), "a b".into(), None), r#"{"type":"desk_diff","terminal":"t7","path":"a b"}"#),
            (Ask::Diff(t(), "a".into(), Some(String::new())), r#"{"type":"desk_diff","terminal":"t7","path":"a","commit":""}"#), (Ask::ImproveStop, r#"{"type":"compose_stop"}"#),
            (Ask::Send { terminal: t(), text: "a".into(), sure: false, helped: true }, r#"{"type":"compose_send","terminal":"t7","text":"a","sure":false,"helped":true}"#),
            (Ask::Improve { terminal: t(), number: 4, text: "a".into() }, r#"{"type":"compose_improve","terminal":"t7","n":4,"text":"a"}"#),
            (Ask::Image { terminal: t(), index: 1, last: true, data: "aGk=".into() }, r#"{"type":"terminal_image","terminal":"t7","index":1,"last":true,"data":"aGk="}"#),
            (Ask::AgentCard(2, t()), r#"{"type":"agent_card","project":2,"beside":"t7"}"#), (Ask::WorktreeRemove { terminal: t(), sure: false }, r#"{"type":"worktree_remove","terminal":"t7","sure":false}"#),
            (Ask::AgentStart { project: 2, agent: "codex".into(), own_branch: true, prompt: "a\nb".into(), title: "dark mode".into(), beside: String::new(), seen: "ab.cd".into() }, r#"{"type":"agent_start","project":2,"agent":"codex","place":"worktree","prompt":"a\nb","title":"dark mode","beside":"","seen":"ab.cd"}"#),
            (Ask::AgentStart { project: 2, agent: "codex".into(), own_branch: false, prompt: String::new(), title: String::new(), beside: t(), seen: String::new() }, r#"{"type":"agent_start","project":2,"agent":"codex","place":"beside","prompt":"","title":"","beside":"t7","seen":""}"#),
            (Ask::WindowsGet, r#"{"type":"windows_get"}"#), (Ask::WindowGo("0x1".into()), r#"{"type":"window_go","window":"0x1"}"#),
            (Ask::WindowHere("0x1".into()), r#"{"type":"window_here","window":"0x1"}"#), (Ask::WorkspaceClose(9, "abcd".into()), r#"{"type":"workspace_close","window":9,"capture":"abcd"}"#),
            (Ask::PlanGet(1), r#"{"type":"plan_get","project":1}"#), (Ask::PlanClear { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 } }, r#"{"type":"plan_clear","confirm":true,"project":1,"plan_id":9,"revision":4,"stamp":6}"#),
            (Ask::PlanGoal { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 }, goal: "g".into(), wants: "w".into() }, r#"{"type":"plan_goal","project":1,"plan_id":9,"revision":4,"stamp":6,"goal":"g","wants":"w"}"#),
            (Ask::ObjectiveSave { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 }, objective: crate::plan::Edit { title: "t".into(), done_when: vec!["c".into()], kind: "build".into(), ..Default::default() } },
             r#"{"type":"objective_save","project":1,"plan_id":9,"revision":4,"stamp":6,"objective":{"key":"","title":"t","goal":"","done_when":["c"],"needs":[],"parent":"","kind":"build","agent":""}}"#),
            (Ask::ObjectiveDrop { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 }, key: "O2".into() }, r#"{"type":"objective_drop","confirm":true,"project":1,"plan_id":9,"revision":4,"stamp":6,"key":"O2"}"#),
            (Ask::ObjectiveStatus { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 }, key: "O2".into(), status: "blocked", note: "n".into() }, r#"{"type":"objective_status","project":1,"plan_id":9,"revision":4,"stamp":6,"key":"O2","status":"blocked","note":"n"}"#),
            (Ask::PlanDraft { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 }, goal: "g".into(), notes: "".into() }, r#"{"type":"plan_draft","project":1,"plan_id":9,"revision":4,"stamp":6,"goal":"g","notes":""}"#),
            (Ask::PlanDraftStop(Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 }), r#"{"type":"plan_draft_stop","project":1,"plan_id":9,"revision":4,"stamp":6}"#), (Ask::PlanAccept { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 } }, r#"{"type":"plan_accept","project":1,"plan_id":9,"revision":4,"stamp":6}"#),
            (Ask::HandoffCard { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 }, key: "O2".into() }, r#"{"type":"handoff_card","project":1,"plan_id":9,"revision":4,"stamp":6,"key":"O2"}"#),
            (Ask::HandoffStart { scope: Scope { project: 1, plan_id: 9, revision: 4, stamp: 6 }, key: "O2".into(), text: "b".into(), agent: "codex".into(), own_branch: true, start: "".into(), terminal: "".into(), sure: false, seen: "ab.cd".into() },
             r#"{"type":"handoff_start","project":1,"plan_id":9,"revision":4,"stamp":6,"key":"O2","text":"b","agent":"codex","place":"worktree","start":"","terminal":"","sure":false,"seen":"ab.cd"}"#),
        ] {
            let same = |text: &str| serde_json::from_str::<serde_json::Value>(text).unwrap();
            assert_eq!(same(&line(&ask)), same(wanted));
            assert!(!line(&ask).contains('\n'));
        }
    }

    #[test]
    fn every_state_has_words_and_a_shape_of_its_own() {
        let agents = ["starting", "working", "waiting", "done", "error", "unknown", "ended"].map(|word| serde_json::from_str::<State>(&format!("\"{word}\"")).unwrap());
        for part in [State::word, State::mark] {
            let all: HashSet<&str> = agents.iter().map(|state| part(*state)).collect();
            assert_eq!(all.len(), agents.len());
        }
        assert!(agents.iter().all(|state| crate::icons::known(state.mark())));
        let silent = Terminal { agent: "agy".into(), program: "Antigravity".into(), state: State::Running, ..Default::default() };
        assert_eq!(silent.says(), "running"); // its name is its title already
    }

    fn asking(id: &str, since: i64) -> Terminal {
        Terminal { agent: "codex".into(), since, ..terminal(id, State::Waiting) }
    }

    #[test]
    fn the_oldest_question_comes_first() {
        let desk = Desk { projects: vec![Project { id: 1, terminals: vec![asking("t1", 30), terminal("t2", State::Working), asking("t3", 10)], ..Default::default() },
                                         Project { id: 2, terminals: vec![asking("t4", 20)], ..Default::default() }], ..Default::default() };
        assert_eq!(desk.needs(), ["t3", "t4", "t1"]);
        assert!(super::tests::desk().needs().is_empty());
    }

    #[test]
    fn an_agent_is_said_in_the_plans_words() {
        let on = |state, objective: &str| Terminal { objective: objective.into(), agent: "codex".into(), ..terminal("t1", state) }.says();
        assert_eq!((on(State::Done, "O3"), on(State::Done, "")), ("ready for your check".to_string(), "your turn".to_string()));
        assert_eq!((on(State::Working, "O3"), on(State::Waiting, ""), on(State::Failed, "")), ("at work".to_string(), "needs you".to_string(), "stopped with an error".to_string()));
    }

    #[test]
    fn the_folders_and_plans_of_a_project_are_read() {
        let found = parse(r#"{"type":"desk","projects":[{"id":1,"trees":[{"id":"/srv/lab","branch":"","commit":"0a1b2c3d","git":true,"linked":false,"there":true,"main":true}],
            "plans":[{"id":4,"name":"Main","state":"active","done":1,"of":3,"running":2}],"terminals":[{"id":"t7","tree":"/srv/lab","task":{"key":"O1","title":"Read","status":"done"}},{"id":"t8","task":null}]}]}"#);
        let Some(Message::Desk(desk)) = found else { panic!("{found:?}") };
        let project = &desk.projects[0];
        assert!(project.trees[0].main && project.trees[0].commit == "0a1b2c3d" && project.plans[0].running == 2);
        assert_eq!((project.terminals[0].task.as_ref().map(|task| task.title.as_str()), &project.terminals[1].task), (Some("Read"), &None));
        let card = parse(r#"{"type":"agent_card","project":1,"agents":[],"beside":"t7","branch":"abel/x"}"#);
        assert!(matches!(card, Some(Message::AgentCard(Card { beside, branch, .. })) if beside == "t7" && branch == "abel/x"));
    }

    #[test]
    fn after_closing_the_neighbour_is_next() {
        let one = |closed| after_close(&desk(), closed);
        assert_eq!((one("t1"), one("t3"), one("t9"), one("t77")), (Some("t2".into()), Some("t2".into()), Some("t1".into()), Some("t1".into())));
        let alone = Desk { projects: vec![Project { id: 3, terminals: vec![terminal("t9", State::Ended)], ..Default::default() }], ..Default::default() };
        assert_eq!((after_close(&alone, "t9"), after_close(&Desk::default(), "t1")), (None, None));
    }

    #[test]
    fn a_folder_is_said_from_home_on() {
        let one = |folder| short(folder, "/h/me");
        assert_eq!((one("/h/me"), one("/h/me/lab"), one("/h/mel"), one("/srv")), ("~".to_string(), "~/lab".to_string(), "/h/mel".to_string(), "/srv".to_string()));
    }

    #[test]
    fn the_question_before_closing_names_the_program() {
        assert_eq!(close_question("sleep"), "sleep still runs in this terminal. Close it anyway?");
        assert_eq!((close_question(" \n"), close_question("<b>x\u{1b}")), ("Something still runs in this terminal. Close it anyway?".to_string(), "<b>x still runs in this terminal. Close it anyway?".to_string()));
        assert!(close_question(&"x".repeat(500)).len() < 100);
    }
}
