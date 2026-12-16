//! The owner's projects and their terminals as the window knows them: what the core says, the rows the
//! list shows, what a click asks for. No window code in it, so all of it is unit tested. The messages
//! are in docs/ipc-protocol.md, "The desk".

use std::collections::HashSet;

use serde::Deserialize;

#[derive(Debug, Clone, Copy, PartialEq, Default, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Prompt,
    Ended,
    /// Also for a word this window does not know: it asks before closing.
    #[default]
    #[serde(other)]
    Running,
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
}

#[derive(Debug, Clone, PartialEq, Default, Deserialize)]
#[serde(default)]
pub struct Project {
    pub id: i64,
    pub name: String,
    pub folder: String,
    pub there: bool,
    pub terminals: Vec<Terminal>,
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
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Message {
    Desk(Desk),
    Windows { windows: Vec<Other> },
    Error {
        #[serde(default)]
        code: String,
        #[serde(default)]
        message: String,
        #[serde(default)]
        terminal: Option<String>,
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
    New { project: i64, title: String, command: String },
    Again(String),
    Rename(String, String),
    Move(String, i64),
    /// Another one with the same folder and command.
    Like(String),
    /// Its folder, in the file manager.
    Folder(String),
    Outside(String),
    Close { terminal: String, sure: bool },
    WindowsGet,
    WindowGo(String),
    WindowHere(String),
}

pub fn line(ask: &Ask) -> String {
    use serde_json::json;
    match ask {
        Ask::Watch(on) => json!({ "type": "desk_watch", "on": on }),
        Ask::ProjectNew(folder) => json!({ "type": "project_new", "folder": folder, "name": "" }),
        Ask::ProjectForget(project) => json!({ "type": "project_forget", "project": project }),
        Ask::New { project, title, command } => json!({ "type": "terminal_new", "project": project, "kind": "shell", "title": title, "command": command }),
        Ask::Again(terminal) => json!({ "type": "terminal_again", "terminal": terminal }),
        Ask::Rename(terminal, title) => json!({ "type": "terminal_rename", "terminal": terminal, "title": title }),
        Ask::Move(terminal, project) => json!({ "type": "terminal_move", "terminal": terminal, "project": project }),
        Ask::Like(terminal) => json!({ "type": "terminal_like", "terminal": terminal }),
        Ask::Folder(terminal) => json!({ "type": "terminal_folder", "terminal": terminal }),
        Ask::Outside(terminal) => json!({ "type": "terminal_outside", "terminal": terminal }),
        Ask::Close { terminal, sure } => json!({ "type": "terminal_close", "terminal": terminal, "sure": sure }),
        Ask::WindowsGet => json!({ "type": "windows_get" }),
        Ask::WindowHere(window) => json!({ "type": "window_here", "window": window }),
        Ask::WindowGo(window) => json!({ "type": "window_go", "window": window }),
    }
    .to_string()
}

/// One line of the list.
#[derive(Debug, Clone, PartialEq)]
pub enum Row {
    /// `says` stands at its right: how many run while it is folded, or that its folder is gone.
    /// `done`: nothing of it runs, so it may be taken off the list.
    Project { id: i64, name: String, folder: String, folded: bool, there: bool, says: String, done: bool },
    Shell { id: String, title: String, says: String, state: State },
    OtherHead { folded: bool, count: usize },
    Other { id: String, name: String, says: String, here: bool },
}

/// The folded mark of the group "In other windows", beside the projects' own numbers.
pub const OTHERS: i64 = -1;

impl Terminal {
    /// What it does right now, in a word or two.
    pub fn says(&self) -> String {
        match self.state {
            State::Prompt => "at the prompt".to_string(),
            State::Running if self.program.trim().is_empty() => "running".to_string(),
            State::Running => self.program.trim().to_string(),
            State::Ended => match self.code {
                Some(code) if code != 0 => format!("ended, code {code}"),
                _ => "ended".to_string(),
            },
        }
    }
}

impl Desk {
    pub fn terminal(&self, id: &str) -> Option<&Terminal> {
        self.projects.iter().flat_map(|project| &project.terminals).find(|terminal| terminal.id == id)
    }

    pub fn project_of(&self, terminal: &str) -> Option<&Project> {
        self.projects.iter().find(|project| project.terminals.iter().any(|one| one.id == terminal))
    }
}

pub fn rows(desk: &Desk, others: &[Other], folded: &HashSet<i64>) -> Vec<Row> {
    let mut rows = Vec::new();
    for project in &desk.projects {
        let closed = folded.contains(&project.id);
        let running = project.terminals.iter().filter(|terminal| terminal.state != State::Ended).count();
        let says = match () {
            () if !project.there => "folder gone".to_string(),
            () if closed && running > 0 => running.to_string(),
            () => String::new(),
        };
        rows.push(Row::Project { id: project.id, name: project.name.clone(), folder: project.folder.clone(), folded: closed, there: project.there, says, done: running == 0 });
        if !closed {
            rows.extend(project.terminals.iter().map(|terminal| Row::Shell { id: terminal.id.clone(), title: terminal.title.clone(), says: terminal.says(), state: terminal.state }));
        }
    }
    if !others.is_empty() {
        let closed = folded.contains(&OTHERS);
        rows.push(Row::OtherHead { folded: closed, count: others.len() });
        if !closed {
            rows.extend(others.iter().map(|other| {
                let place = if other.workspace.is_empty() { String::new() } else { format!(" · workspace {}", other.workspace) };
                Row::Other { id: other.id.clone(), name: other.name.clone(), says: format!("{}{place}", other.program), here: other.here }
            }));
        }
    }
    rows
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
    use super::*;

    fn terminal(id: &str, state: State) -> Terminal {
        Terminal { id: id.into(), title: format!("shell {id}"), state, program: "htop".into(), ..Default::default() }
    }

    fn desk() -> Desk {
        Desk { away: false, new: None, projects: vec![
            Project { id: 1, name: "lab".into(), folder: "/srv/lab".into(), there: true, terminals: vec![terminal("t1", State::Prompt), terminal("t2", State::Running), terminal("t3", State::Ended)] },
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
                   Some(Message::Error { code: "still_running".into(), message: "sleep still runs in it.".into(), terminal: Some("t7".into()) }));
    }

    #[test]
    fn an_unknown_state_or_field_does_not_lose_the_rest() {
        let found = parse(r#"{"type":"desk","later":1,"projects":[{"id":1,"terminals":[{"id":"t1","state":"dreaming","agent":"x"},{"id":"t2","state":"ended","code":3}]}]}"#);
        let Some(Message::Desk(desk)) = found else { panic!("{found:?}") };
        assert_eq!((desk.terminal("t1").unwrap().state, desk.terminal("t2").unwrap().says()), (State::Running, "ended, code 3".to_string()));
        for odd in ["", "7", "{}", r#"{"type":"hello"}"#, r#"{"type":"desk","projects":5}"#] {
            assert_eq!(parse(odd), None, "{odd}");
        }
    }

    #[test]
    fn every_ask_is_the_line_the_core_takes() {
        let t = || "t7".to_string();
        for (ask, wanted) in [
            (Ask::Watch(true), r#"{"type":"desk_watch","on":true}"#),
            (Ask::ProjectNew("/srv/a \"b\"".into()), r#"{"type":"project_new","folder":"/srv/a \"b\"","name":""}"#), (Ask::ProjectForget(2), r#"{"type":"project_forget","project":2}"#),
            (Ask::New { project: 1, title: "box".into(), command: "ssh pve".into() }, r#"{"type":"terminal_new","project":1,"kind":"shell","title":"box","command":"ssh pve"}"#),
            (Ask::Again(t()), r#"{"type":"terminal_again","terminal":"t7"}"#), (Ask::Rename(t(), "x".into()), r#"{"type":"terminal_rename","terminal":"t7","title":"x"}"#),
            (Ask::Outside(t()), r#"{"type":"terminal_outside","terminal":"t7"}"#), (Ask::Close { terminal: t(), sure: true }, r#"{"type":"terminal_close","terminal":"t7","sure":true}"#),
            (Ask::Move(t(), 2), r#"{"type":"terminal_move","terminal":"t7","project":2}"#), (Ask::Like(t()), r#"{"type":"terminal_like","terminal":"t7"}"#),
            (Ask::Folder(t()), r#"{"type":"terminal_folder","terminal":"t7"}"#),
            (Ask::WindowsGet, r#"{"type":"windows_get"}"#), (Ask::WindowGo("0x1".into()), r#"{"type":"window_go","window":"0x1"}"#),
            (Ask::WindowHere("0x1".into()), r#"{"type":"window_here","window":"0x1"}"#),
        ] {
            let same = |text: &str| serde_json::from_str::<serde_json::Value>(text).unwrap();
            assert_eq!(same(&line(&ask)), same(wanted));
            assert!(!line(&ask).contains('\n'));
        }
    }

    #[test]
    fn rows_are_folded_and_counted() {
        let others = [Other { id: "0x1".into(), name: "notes".into(), program: "vim".into(), workspace: "3".into(), here: true }];
        let open = rows(&desk(), &others, &HashSet::new());
        assert_eq!(open.len(), 9);
        assert!(matches!(&open[1], Row::Shell { says, .. } if says == "at the prompt") && matches!(&open[2], Row::Shell { says, .. } if says == "htop"));
        assert!(matches!(&open[8], Row::Other { says, here: true, .. } if says == "vim · workspace 3"));
        let folded = rows(&desk(), &others, &HashSet::from([1, 3, OTHERS]));
        assert_eq!(folded.len(), 4);
        assert!(matches!(&folded[0], Row::Project { says, folded: true, .. } if says == "2")); // what runs, also while folded
        assert!(matches!(&folded[2], Row::Project { says, .. } if says.is_empty())); // nothing runs there
        assert!(matches!(&folded[3], Row::OtherHead { folded: true, count: 1 }));
        assert_eq!(rows(&Desk::default(), &[], &HashSet::new()), []);
    }

    #[test]
    fn a_folder_that_is_gone_is_said() {
        assert!(matches!(&rows(&desk(), &[], &HashSet::new())[4], Row::Project { says, there: false, done: true, .. } if says == "folder gone"));
    }

    #[test]
    fn after_closing_the_neighbour_is_next() {
        let one = |closed| after_close(&desk(), closed);
        assert_eq!((one("t1"), one("t3"), one("t9"), one("t77")), (Some("t2".into()), Some("t2".into()), Some("t1".into()), Some("t1".into())));
        let alone = Desk { projects: vec![Project { id: 3, terminals: vec![terminal("t9", State::Ended)], ..Default::default() }], ..Default::default() };
        assert_eq!((after_close(&alone, "t9"), after_close(&Desk::default(), "t1")), (None, None));
    }

    #[test]
    fn only_a_project_where_nothing_runs_is_forgotten() {
        let done: Vec<(i64, bool)> = rows(&desk(), &[], &HashSet::new()).into_iter().filter_map(|row| match row { Row::Project { id, done, .. } => Some((id, done)), _ => None }).collect();
        assert_eq!(done, [(1, false), (2, true), (3, true)]);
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
