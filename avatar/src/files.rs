//! The Files page: what an agent changed since it was started, as git tells it. It is asked for when the
//! page is shown and when the agent has finished a turn, never on a timer.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk::{Change, Changes, Desk, Project, State, Terminal};
use crate::desk_list::{dressed, flat};
use crate::sheet::label;

pub const CSS: &str = "
.abel-files { padding: 18px 22px; }
.abel-file { padding: 6px 12px; }
.abel-outer label.abel-file-path { font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 12.5px; color: #d5dae3; }
.abel-outer label.abel-file-says { color: #b4bac6; font-size: 12.5px; }
.abel-outer label.abel-file-says.more { color: #56d364; }
.abel-outer label.abel-file-says.less { color: #ff8a80; }
";

/// What the page lists of a project: its agents, then one shell for each folder none of those is in (an agent may have been
/// typed into it; what is not committed there is shown). An ended shell is left out.
pub fn listed(project: &Project) -> Vec<&Terminal> {
    let mut found: Vec<&Terminal> = project.terminals.iter().filter(|one| !one.agent.is_empty()).collect();
    for one in project.terminals.iter().filter(|one| one.agent.is_empty() && one.state != State::Ended) {
        if !found.iter().any(|known| known.folder == one.folder) {
            found.push(one);
        }
    }
    found
}

/// The project whose agents are listed: the one of the terminal that is shown, if it has any, else the first that has.
pub fn project<'a>(desk: &'a Desk, shown: Option<&str>) -> Option<&'a Project> {
    let has = |project: &&Project| !listed(project).is_empty();
    shown.and_then(|id| desk.project_of(id)).filter(has).or_else(|| desk.projects.iter().find(has))
}

/// How a file differs, in words and signs, each with its colour's class (green and red, whatever the brain's colour is).
pub fn says(change: &Change) -> Vec<(String, &'static str)> {
    match (change.new, change.added, change.removed) {
        (true, ..) => vec![("new".to_string(), "more")],
        (_, Some(added), Some(removed)) => vec![(format!("+{added}"), "more"), (format!("−{removed}"), "less")],
        _ => vec![("not text".to_string(), "plain")],
    }
}

/// `shell`: a terminal of the owner's, whose folder's changes since the last commit are told.
pub fn summary(changes: &Changes, shell: bool) -> String {
    let place = if shell {
        "Not committed in its folder, yours and any agent's".to_string()
    } else if changes.branch.is_empty() { "In your project's folder since it began, your own changes included".to_string() } else { format!("On {} since it began", changes.branch) };
    match (changes.count, changes.files.len()) {
        (0, _) => format!("{place}: nothing has changed."),
        (1, _) => format!("{place}: 1 file."),
        (count, shown) if shown < count => format!("{place}: {shown} of {count} files shown."),
        (count, _) => format!("{place}: {count} files."),
    }
}

pub enum Act {
    Look(String),
    Folder(String),
}

enum Told {
    Nothing,
    Looking,
    Changes(Changes),
    Problem(String),
}

pub struct Files {
    pub root: gtk::ScrolledWindow,
    inside: gtk::Box,
    chosen: RefCell<Option<String>>,
    told: RefCell<Told>,
    agents: RefCell<Vec<(String, String, bool)>>,
    act: Box<dyn Fn(Act)>,
    me: Weak<Files>,
}

impl Files {
    pub fn new(act: impl Fn(Act) + 'static) -> Rc<Files> {
        let inside = gtk::Box::new(gtk::Orientation::Vertical, 12);
        inside.add_css_class("abel-files");
        let root = gtk::ScrolledWindow::new();
        root.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        root.set_vexpand(true);
        root.set_visible(false);
        root.set_child(Some(&inside));
        Rc::new_cyclic(|me| Files { root, inside, chosen: RefCell::default(), told: RefCell::new(Told::Nothing), agents: RefCell::default(), act: Box::new(act), me: me.clone() })
    }

    /// The page is on the screen: these are the agents, and what is asked about is looked at.
    pub fn show(&self, desk: &Desk, shown: Option<&str>) {
        let found: Vec<&Terminal> = project(desk, shown).map(listed).unwrap_or_default();
        let agents: Vec<(String, String, bool)> = found.iter().map(|one| (one.id.clone(), one.title.clone(), one.agent.is_empty())).collect();
        let was = self.chosen.borrow().clone();
        let there = |id: &str| agents.iter().any(|(one, ..)| one == id);
        let chosen = was.clone().filter(|id| there(id)).or_else(|| shown.filter(|id| there(id)).map(str::to_string)).or_else(|| agents.first().map(|(id, ..)| id.clone()));
        let same = self.agents.replace(agents.clone()) == agents;
        match chosen {
            Some(id) if was.as_ref() != Some(&id) => self.look(&id),
            None => {
                self.chosen.take();
                self.told.replace(Told::Nothing);
                self.draw();
            }
            _ if !same => self.draw(),
            _ => {}
        }
    }

    /// The page comes up: what was read before may be old. `prefer`: the terminal it was left from.
    pub fn opened(&self, prefer: Option<String>) {
        let known = prefer.filter(|id| self.agents.borrow().iter().any(|(one, ..)| one == id)).or_else(|| self.chosen.borrow().clone());
        if let Some(id) = known {
            self.look(&id);
        }
    }

    pub fn look(&self, id: &str) {
        let again = self.chosen.replace(Some(id.to_string())).as_deref() == Some(id);
        if !again || !matches!(*self.told.borrow(), Told::Changes(_)) {
            self.told.replace(Told::Looking); // asked again: what stands there stays until the answer
            self.draw();
        }
        (self.act)(Act::Look(id.to_string()));
    }

    pub fn chosen(&self) -> Option<String> {
        self.chosen.borrow().clone()
    }

    pub fn take(&self, changes: Changes) {
        if self.chosen.borrow().as_ref() == Some(&changes.terminal) {
            self.told.replace(Told::Changes(changes));
            self.draw();
        }
    }

    pub fn failed(&self, why: &str) {
        self.told.replace(Told::Problem(why.to_string()));
        self.draw();
    }

    fn draw(&self) {
        while let Some(child) = self.inside.first_child() {
            self.inside.remove(&child);
        }
        let Some(chosen) = self.chosen.borrow().clone() else {
            self.inside.append(&label("Nothing to show here yet", "abel-empty-title"));
            return self.inside.append(&label("An agent started with + and \"Start an agent\" is listed with what it changed since it began. A terminal of yours, \
                                              with an agent typed into it or not, is listed with what is not committed in its folder: yours and the agent's changes alike.", "abel-empty-text")); // fmt: skip
        };
        let press = |button: &gtk::Button, act: Box<dyn Fn(&Files)>| {
            let weak = self.me.clone();
            button.connect_clicked(move |_| {
                if let Some(files) = weak.upgrade() {
                    act(&files);
                }
            });
        };
        let row = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        for (id, title, _) in self.agents.borrow().iter() {
            let button = flat(title, "");
            if *id == chosen {
                button.add_css_class("on");
            }
            let id = id.clone();
            press(&button, Box::new(move |files| files.look(&id)));
            row.append(&button);
        }
        let agents = gtk::ScrolledWindow::new(); // as many as ran there, beside each other
        agents.set_policy(gtk::PolicyType::Automatic, gtk::PolicyType::Never);
        agents.set_child(Some(&row));
        self.inside.append(&agents);
        let says_all = match &*self.told.borrow() {
            Told::Nothing => String::new(),
            Told::Looking => "Looking…".to_string(),
            Told::Problem(why) => why.clone(),
            Told::Changes(changes) => summary(changes, self.agents.borrow().iter().any(|(id, _, shell)| *shell && *id == changes.terminal)),
        };
        self.inside.append(&label(&says_all, "abel-empty-text"));
        let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        let (again, folder) = (dressed("again", "Look again", ""), dressed("folder", "Open its folder", ""));
        let (one, other) = (chosen.clone(), chosen);
        press(&again, Box::new(move |files| files.look(&one)));
        press(&folder, Box::new(move |files| (files.act)(Act::Folder(other.clone()))));
        buttons.append(&again);
        buttons.append(&folder);
        self.inside.append(&buttons);
        if let Told::Changes(changes) = &*self.told.borrow() {
            let group = gtk::Box::new(gtk::Orientation::Vertical, 0);
            for change in &changes.files {
                let line = gtk::Box::new(gtk::Orientation::Horizontal, 14);
                line.add_css_class("abel-file");
                let path = label(&change.path, "abel-file-path");
                path.set_wrap(false);
                path.set_ellipsize(gtk::pango::EllipsizeMode::Start);
                path.set_max_width_chars(-1);
                path.set_hexpand(true);
                path.set_tooltip_text(Some(&change.path));
                line.append(&path);
                let counts = gtk::Box::new(gtk::Orientation::Horizontal, 7);
                for (text, colour) in says(change) {
                    let count = label(&text, "abel-file-says");
                    count.add_css_class(colour);
                    counts.append(&count);
                }
                line.append(&counts);
                group.append(&line);
            }
            self.inside.append(&group);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn change(path: &str, added: Option<i64>, removed: Option<i64>, new: bool) -> Change {
        Change { path: path.into(), added, removed, new }
    }

    #[test]
    fn files_say_what_is_left_out() {
        let of = |count, branch: &str| summary(&Changes { terminal: "t1".into(), branch: branch.into(), files: vec![change("a", None, None, true); 2], count }, false);
        assert_eq!(of(412, "abel/x"), "On abel/x since it began: 2 of 412 files shown.");
        assert_eq!(of(2, "abel/x"), "On abel/x since it began: 2 files.");
        assert!(of(2, "").contains("your own changes included"));
        assert!(summary(&Changes::default(), false).ends_with("nothing has changed."));
        assert_eq!(summary(&Changes { count: 1, ..Changes::default() }, true), "Not committed in its folder, yours and any agent's: 1 file.");
        assert_eq!([change("a", Some(3), Some(0), false), change("b", None, None, false), change("c", None, None, true)].map(|one| says(&one).into_iter().map(|(text, _)| text).collect::<Vec<_>>().join(" ")), ["+3 −0", "not text", "new"]);
        assert_eq!(says(&change("a", Some(3), Some(1), false)).iter().map(|one| one.1).collect::<Vec<_>>(), ["more", "less"]);
    }

    #[test]
    fn agents_then_one_shell_for_each_other_folder() {
        let one = |id: &str, agent: &str, folder: &str, state| Terminal { id: id.into(), agent: agent.into(), folder: folder.into(), state, ..Default::default() };
        let project = Project { terminals: vec![one("t1", "", "/lab", State::Prompt), one("t2", "claude", "/tree", State::Working), one("t3", "", "/tree", State::Prompt),
                                                one("t4", "", "/lab", State::Working), one("t5", "", "/docs", State::Ended), one("t6", "codex", "/lab2", State::Ended)], ..Default::default() }; // fmt: skip
        let ids: Vec<&str> = listed(&project).iter().map(|one| one.id.as_str()).collect();
        assert_eq!(ids, ["t2", "t6", "t1"]);
    }

    #[test]
    fn the_shown_project_comes_first() {
        let of = |id, terminals: &[(&str, &str)]| Project { id, terminals: terminals.iter().map(|(id, agent)| Terminal { id: (*id).into(), agent: (*agent).into(), ..Default::default() }).collect(), ..Default::default() };
        let desk = Desk { projects: vec![of(1, &[("t1", "")]), of(2, &[("t2", "codex")]), of(3, &[("t3", ""), ("t4", "claude")])], ..Default::default() };
        let one = |shown| project(&desk, shown).map(|project| project.id);
        assert_eq!((one(Some("t3")), one(Some("t1")), one(None)), (Some(3), Some(1), Some(1)), "a shell is listed too");
        assert!(project(&Desk::default(), None).is_none());
    }
}
