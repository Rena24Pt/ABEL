//! The list at the left as rows: which groups the owner's terminals stand in, what a group says of those in it, what is
//! folded away and what a search leaves. Groups are only a way of looking: nothing on the disk is moved, no agent notices.
//! No window code in it, so all of it is unit tested; desk_list.rs draws what comes out.

use std::collections::{BTreeSet, HashMap};

use crate::desk::{short, Desk, Other, Project, State, Task, Terminal, Tree};
use crate::plan::Summary;

/// What stands between a project and its terminals.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Grouping {
    Flat,
    #[default]
    Tree,
    /// Its plans, and in each the worktrees.
    Plan,
}

impl Grouping {
    pub const ALL: [Grouping; 3] = [Grouping::Flat, Grouping::Tree, Grouping::Plan];

    /// As it is kept in her state file.
    pub fn key(self) -> &'static str {
        match self {
            Grouping::Flat => "none",
            Grouping::Tree => "worktree",
            Grouping::Plan => "plan",
        }
    }

    pub fn of(key: &str) -> Grouping {
        Grouping::ALL.into_iter().find(|one| one.key() == key).unwrap_or_default()
    }

    pub fn word(self) -> &'static str {
        match self {
            Grouping::Flat => "Projects",
            Grouping::Tree => "Worktrees",
            Grouping::Plan => "Plans",
        }
    }

    /// Its picture in icons.rs.
    pub fn icon(self) -> &'static str {
        match self {
            Grouping::Flat => "term",
            Grouping::Tree => "git",
            Grouping::Plan => "plan",
        }
    }

    pub fn says(self) -> &'static str {
        match self {
            Grouping::Flat => "Terminals right under their project",
            Grouping::Tree => "By worktree and branch",
            Grouping::Plan => "By plan, then worktree",
        }
    }
}

/// At most so many folded groups are remembered.
pub const MOST_FOLDED: usize = 400;
/// The group "In other windows".
pub const OTHERS: &str = "others";
const ENDED: &str = "/ended";

/// How the owner looks at the list.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Look {
    pub grouping: Grouping,
    pub hide_ended: bool,
    /// The groups that are not as they are at first: open, but for the ended ones, which are folded at first.
    pub turned: BTreeSet<String>,
    /// While something is looked for, every group is open. Not remembered.
    pub search: String,
}

impl Look {
    pub fn folded(&self, key: &str) -> bool {
        self.search.trim().is_empty() && self.turned.contains(key) != key.ends_with(ENDED)
    }

    pub fn fold(&mut self, key: &str, folded: bool) {
        if folded == key.ends_with(ENDED) { self.turned.remove(key); } else { self.turned.insert(key.to_string()); }
    }

    /// Groups of projects, plans and folders that are no longer there are forgotten.
    pub fn prune(&mut self, desk: &Desk) {
        self.turned.retain(|key| {
            let mut parts = key.splitn(2, '/');
            let Some(project) = parts.next().and_then(|one| one.strip_prefix('p')).and_then(|id| id.parse::<i64>().ok()) else { return key == OTHERS };
            let Some(project) = desk.projects.iter().find(|one| one.id == project) else { return false };
            let rest = parts.next().unwrap_or_default();
            let (plan, tree) = match rest.split_once("tree:") {
                Some((plan, tree)) => (plan.trim_end_matches('/'), Some(tree)),
                None => (rest, None),
            };
            let plan = plan.strip_prefix("plan").and_then(|id| id.parse::<i64>().ok());
            plan.is_none_or(|id| id == 0 || project.plans.iter().any(|one| one.id == id)) && tree.is_none_or(|id| project.trees.iter().any(|one| one.id == id))
        });
    }
}

/// What the terminals of a group come to.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Tally {
    /// Agents that have not ended, and how many of those are at work.
    pub agents: usize,
    pub working: usize,
    /// They ask the owner something.
    pub needs: usize,
    /// Done with an objective: the owner's check waits.
    pub checks: usize,
    pub failed: usize,
    pub shells: usize,
}

impl Tally {
    fn of<'a>(all: impl IntoIterator<Item = &'a Terminal>) -> Tally {
        let mut tally = Tally::default();
        for one in all.into_iter().filter(|one| one.state != State::Ended) {
            if one.agent.is_empty() {
                tally.shells += 1;
                continue;
            }
            tally.agents += 1;
            match one.state {
                State::Waiting => tally.needs += 1,
                State::Failed => tally.failed += 1,
                State::Done if one.to_check() => tally.checks += 1,
                State::Working | State::Starting | State::Running => tally.working += 1,
                _ => {}
            }
        }
        tally
    }

    /// In words, for the tip and for who cannot see the marks.
    pub fn says(&self) -> String {
        let some = |many: usize, one: &str, more: &str| (many > 0).then(|| format!("{many} {}", if many == 1 { one } else { more }));
        [some(self.agents, "agent", "agents"), some(self.working, "at work", "at work"), some(self.needs, "needs you", "need you"), some(self.failed, "stopped with an error", "stopped with an error"),
         some(self.checks, "ready for your check", "ready for your check"), some(self.shells, "shell", "shells")].into_iter().flatten().collect::<Vec<_>>().join(", ") // fmt: skip
    }
}

/// What every group's line has.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Group {
    /// What it is remembered by.
    pub key: String,
    pub depth: usize,
    pub folded: bool,
    pub tally: Tally,
    /// A terminal that is shown beside is folded away in it.
    pub holds: bool,
    pub tip: String,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Row {
    /// `branch`: of its own folder, where no line of that folder says it. `done`: nothing runs, so it may be forgotten.
    Project { group: Group, id: i64, name: String, branch: String, there: bool },
    /// `id` 0: the terminals that are in no plan. `open`: nothing can be folded, a press opens the plan.
    Plan { group: Group, project: i64, id: i64, name: String, summary: Summary, open: bool },
    /// `terminal`: one of those in it, by which the core knows the folder. `key`: the objective that `title` names.
    Tree { group: Group, project: i64, id: String, title: String, key: String, detail: String, main: bool, git: bool, there: bool, changed: Option<usize>, terminal: String },
    Ended { group: Group, count: usize },
    /// `slim`: one line. `about`: what the groups over it do not say: its objective, else its branch.
    Session { depth: usize, id: String, title: String, agent: String, says: String, about: String, state: State, check: bool, slim: bool, chosen: bool, tip: String },
    OthersHead { group: Group, count: usize },
    Other { id: String, name: String, says: String, here: bool },
    /// Nothing is called what was looked for.
    Nothing,
}

impl Row {
    /// The same line keeps this whatever happens in it.
    pub fn key(&self) -> String {
        match self {
            Row::Session { id, .. } => format!("shell-{id}"),
            Row::Other { id, .. } => format!("other-{id}"),
            Row::Nothing => "nothing".to_string(),
            _ => self.group().map(|group| format!("group-{}", group.key)).unwrap_or_default(),
        }
    }

    pub fn group(&self) -> Option<&Group> {
        match self {
            Row::Project { group, .. } | Row::Plan { group, .. } | Row::Tree { group, .. } | Row::Ended { group, .. } | Row::OthersHead { group, .. } => Some(group),
            _ => None,
        }
    }

    pub fn depth(&self) -> usize {
        match self {
            Row::Session { depth, .. } => *depth,
            Row::Other { .. } => 1,
            _ => self.group().map_or(0, |group| group.depth),
        }
    }
}

/// All that the rows are made of.
pub struct Scene<'a> {
    pub desk: &'a Desk,
    pub others: &'a [Other],
    pub look: &'a Look,
    /// The terminals that are shown beside, and whether they are what is looked at (a page may be up in their place).
    pub chosen: &'a [String],
    pub lit: bool,
    /// Folder -> how many files changed in it, where the Files page has just said so.
    pub changed: &'a HashMap<String, usize>,
    pub home: &'a str,
}

fn holds_all(words: &str, search: &str) -> bool {
    let words = words.to_lowercase();
    search.to_lowercase().split_whitespace().all(|one| words.contains(one))
}

fn tree_of<'a>(project: &'a Project, one: &Terminal) -> Option<&'a Tree> {
    project.trees.iter().find(|tree| tree.id == one.tree)
}

/// What is checked out there, in words; "" when that is not known.
fn branch_of(tree: &Tree) -> String {
    match (tree.branch.is_empty(), tree.commit.is_empty()) {
        (false, _) => tree.branch.clone(),
        (_, false) => format!("detached at {}", tree.commit),
        _ => String::new(),
    }
}

/// The plan a terminal belongs to: its own, else that of the agent whose folder it is in. 0: none.
pub fn plan_of(project: &Project, one: &Terminal) -> i64 {
    let known = |id: i64| project.plans.iter().any(|plan| plan.id == id);
    if known(one.plan_id) {
        return one.plan_id;
    }
    if tree_of(project, one).is_none_or(|tree| tree.main) {
        return 0;
    }
    project.terminals.iter().rev().find(|other| other.tree == one.tree && known(other.plan_id)).map_or(0, |other| other.plan_id)
}

/// The objective a worktree is for: the one that is worked on there, else the last that was.
fn task_of<'a>(inside: &[&'a Terminal]) -> Option<&'a Task> {
    let tasks = || inside.iter().rev().filter_map(|one| one.task.as_ref());
    tasks().find(|task| task.status == "in-progress").or_else(|| tasks().next())
}

/// The same for what runs in a worktree now; with only shells left in it, it is still for what its agents were there for.
pub fn task_there<'a>(project: &'a Project, tree: &str, live: &[&'a Terminal]) -> Option<&'a Task> {
    let own = !project.trees.iter().any(|one| one.id == tree && one.main); // many work in the project's folder
    task_of(live).or_else(|| task_of(&project.terminals.iter().filter(|one| own && !tree.is_empty() && one.tree == tree).collect::<Vec<_>>()))
}

/// What a group over a terminal already says of it.
#[derive(Clone, Copy, Default)]
struct Said<'a> {
    branch: bool,
    task: Option<&'a Task>,
}

impl Scene<'_> {
    fn searching(&self) -> bool {
        !self.look.search.trim().is_empty()
    }

    fn group(&self, key: String, depth: usize, inside: &[&Terminal], tip: String) -> Group {
        let folded = self.look.folded(&key);
        let (tally, holds) = (Tally::of(inside.iter().copied()), folded && self.lit && inside.iter().any(|one| self.chosen.contains(&one.id)));
        let tip = [tip, tally.says()].into_iter().filter(|one| !one.is_empty()).collect::<Vec<_>>().join("\n");
        Group { key, depth, folded, tally, holds, tip }
    }

    fn session(&self, project: &Project, one: &Terminal, depth: usize, said: Said) -> Row {
        let tree = tree_of(project, one);
        let main = tree.is_none_or(|tree| tree.main);
        let branch = tree.map(branch_of).filter(|branch| !branch.is_empty()).unwrap_or_else(|| one.branch.clone()); // what is out now, not when it began
        let task = one.task.as_ref();
        let about = match task {
            Some(task) if said.task.map(|said| &said.key) != Some(&task.key) => format!("{} {}", task.key, task.title),
            None if !main && !said.branch => branch.clone(),
            _ => String::new(),
        };
        let agent = !one.agent.is_empty();
        // A shell at its prompt says so by its mark; a program in it by its name.
        let quiet = !agent && matches!(one.state, State::Prompt) || one.state == State::Ended && one.code.unwrap_or(0) == 0;
        let plan = project.plans.iter().find(|plan| plan.id == plan_of(project, one));
        let mut tip = vec![format!("{}: {}", one.title, one.says())];
        tip.extend(task.map(|task| format!("{} {}", task.key, task.title)));
        tip.extend(plan.map(|plan| format!("Plan: {}", plan.name)));
        if !branch.is_empty() {
            tip.push(format!("Branch: {branch}"));
        }
        tip.push(short(&one.folder, self.home));
        tip.push("Right-click for more".to_string());
        Row::Session { depth, id: one.id.clone(), title: one.title.clone(), agent: one.agent.clone(), says: if quiet { String::new() } else { one.says() }, about, state: one.state,
                       check: one.to_check(), slim: !agent || one.state == State::Ended, chosen: self.lit && self.chosen.contains(&one.id), tip: tip.join("\n") } // fmt: skip
    }

    /// Does what is looked for stand in this terminal's line, or in the groups over it?
    fn fits(&self, project: &Project, one: &Terminal) -> bool {
        if !self.searching() {
            return true;
        }
        let plan = project.plans.iter().find(|plan| plan.id == plan_of(project, one)).map_or("", |plan| plan.name.as_str());
        let tree = tree_of(project, one).map(branch_of).unwrap_or_default();
        let task = one.task.as_ref().map(|task| format!("{} {}", task.key, task.title)).unwrap_or_default();
        holds_all(&[&project.name, plan, &tree, &one.branch, &task, &one.title, &one.program, &one.command, &one.says()].map(String::from).join("\n"), &self.look.search)
    }

    /// The terminals under their worktrees, or without those where they would say nothing: all are in one folder.
    fn trees(&self, project: &Project, inside: &[&Terminal], depth: usize, under: &str) -> Vec<Row> {
        let mut folders: Vec<(&Tree, Vec<&Terminal>)> = Vec::new();
        for one in inside {
            let Some(tree) = tree_of(project, one) else { continue };
            match folders.iter_mut().find(|(known, _)| known.id == tree.id) {
                Some((_, all)) => all.push(one),
                None => folders.push((tree, vec![one])),
            }
        }
        if self.look.grouping == Grouping::Flat || folders.len() < 2 {
            return inside.iter().map(|one| self.session(project, one, depth, Said::default())).collect();
        }
        folders.sort_by_key(|(tree, _)| !tree.main); // the project's own first; the others in the order they were made
        let named = |tree: &Tree, all: &[&Terminal]| -> (String, Option<Task>) {
            let task = task_there(project, &tree.id, all).filter(|_| !tree.main).cloned();
            let title = match &task {
                _ if tree.main => "Project folder".to_string(),
                Some(task) => task.title.clone(),
                None if !branch_of(tree).is_empty() => branch_of(tree),
                None => tree.id.rsplit('/').next().unwrap_or_default().to_string(),
            };
            (title, task)
        };
        let titles: Vec<String> = folders.iter().map(|(tree, all)| named(tree, all).0).collect();
        let mut rows = Vec::new();
        for (tree, all) in folders {
            let ((title, task), branch) = (named(tree, &all), branch_of(tree));
            let twice = titles.iter().filter(|one| **one == title).count() > 1;
            let detail = match () {
                () if !tree.there => "folder gone".to_string(),
                () if tree.main || twice && branch != title => branch.clone(),
                () => String::new(),
            };
            let changed = self.changed.get(&tree.id).copied().filter(|many| *many > 0);
            let mut tip = vec![task.as_ref().map_or(title.clone(), |task| format!("{} {}", task.key, task.title))];
            if !branch.is_empty() {
                tip.push(format!("Branch: {branch}"));
            }
            tip.push(short(&tree.id, self.home));
            if !tree.there {
                tip.push("This folder is not there any more.".to_string());
            } else if !tree.git {
                tip.push("Not in a git repository".to_string());
            }
            tip.extend(changed.map(|many| format!("{many} changed {}, as Files last showed", if many == 1 { "file" } else { "files" })));
            let group = self.group(format!("{under}/tree:{}", tree.id), depth, &all, tip.join("\n"));
            let open = !group.folded;
            let by = all.iter().find(|one| !one.branch.is_empty()).unwrap_or(&all[0]);
            rows.push(Row::Tree { group, project: project.id, id: tree.id.clone(), title, key: task.as_ref().map(|task| task.key.clone()).unwrap_or_default(), detail, main: tree.main, git: tree.git, there: tree.there, changed, terminal: by.id.clone() });
            if open {
                rows.extend(all.iter().map(|one| self.session(project, one, depth + 1, Said { branch: true, task: task.as_ref() })));
            }
        }
        // A folder the core has not told of: never left out.
        rows.extend(inside.iter().filter(|one| tree_of(project, one).is_none()).map(|one| self.session(project, one, depth, Said::default())));
        rows
    }

    fn plans(&self, project: &Project, inside: &[&Terminal], under: &str) -> Vec<Row> {
        let mut groups: Vec<(Option<&Summary>, Vec<&Terminal>)> = Vec::new();
        let mut plans: Vec<&Summary> = project.plans.iter().collect();
        plans.sort_by_key(|plan| !plan.living());
        for plan in plans {
            let all: Vec<&Terminal> = inside.iter().copied().filter(|one| plan_of(project, one) == plan.id).collect();
            let wanted = if self.searching() { holds_all(&format!("{}\n{}", project.name, plan.name), &self.look.search) } else { plan.living() && plan.of > 0 };
            if !all.is_empty() || wanted {
                groups.push((Some(plan), all));
            }
        }
        let alone: Vec<&Terminal> = inside.iter().copied().filter(|one| plan_of(project, one) == 0).collect();
        if groups.is_empty() {
            return self.trees(project, &alone, 1, under);
        }
        if !alone.is_empty() {
            groups.push((None, alone));
        }
        let only = groups.len() == 1; // one plan and nothing beside it: its name, and no step to the right
        let mut rows = Vec::new();
        for (plan, all) in groups {
            let summary = plan.cloned().unwrap_or_default();
            let key = format!("{under}/plan{}", summary.id);
            let tip = if plan.is_some() { summary.caption() } else { "Terminals that are in no plan".to_string() };
            let mut group = self.group(key.clone(), 1, &all, tip);
            let open = only || all.is_empty();
            if open {
                (group.folded, group.holds) = (false, false);
            }
            let folded = group.folded;
            rows.push(Row::Plan { group, project: project.id, id: summary.id, name: if plan.is_some() { summary.name.clone() } else { "Without a plan".to_string() }, summary, open });
            if !folded {
                rows.extend(self.trees(project, &all, if only { 1 } else { 2 }, &key));
            }
        }
        rows
    }

    fn project(&self, project: &Project) -> Vec<Row> {
        let key = format!("p{}", project.id);
        let found: Vec<&Terminal> = project.terminals.iter().filter(|one| self.fits(project, one)).collect();
        let (ended, inside): (Vec<&Terminal>, Vec<&Terminal>) = found.iter().partition(|one| one.state == State::Ended);
        let mut under = match self.look.grouping {
            Grouping::Plan => self.plans(project, &inside, &key),
            _ => self.trees(project, &inside, 1, &key),
        };
        let shown: Vec<&Terminal> = ended.into_iter().filter(|one| !self.look.hide_ended || self.searching() || self.chosen.contains(&one.id)).collect();
        if !shown.is_empty() {
            let group = self.group(format!("{key}{ENDED}"), 1, &shown, "Terminals that have ended. They can be opened again.".to_string());
            let open = !group.folded;
            under.push(Row::Ended { group, count: shown.len() });
            if open {
                under.extend(shown.iter().map(|one| self.session(project, one, 2, Said::default())));
            }
        }
        if self.searching() && under.is_empty() && !holds_all(&project.name, &self.look.search) {
            return under;
        }
        let own = project.trees.iter().find(|tree| tree.main);
        let said = under.iter().any(|row| matches!(row, Row::Tree { main: true, .. }));
        let branch = own.map(branch_of).unwrap_or_default();
        let mut tip = vec![short(&project.folder, self.home)];
        if !branch.is_empty() {
            tip.push(format!("Branch: {branch}"));
        }
        if !project.there {
            tip.push("This folder is not there any more.".to_string());
        }
        let group = self.group(key, 0, &found, tip.join("\n"));
        if group.folded {
            under.clear();
        }
        let head = Row::Project { id: project.id, name: project.name.clone(), branch: if said && !group.folded { String::new() } else { branch }, there: project.there, group };
        std::iter::once(head).chain(under).collect()
    }
}

pub fn rows(scene: &Scene) -> Vec<Row> {
    let mut rows: Vec<Row> = scene.desk.projects.iter().flat_map(|project| scene.project(project)).collect();
    let others: Vec<&Other> = scene.others.iter().filter(|one| !scene.searching() || holds_all(&format!("{}\n{}", one.name, one.program), &scene.look.search)).collect();
    if !others.is_empty() {
        let group = scene.group(OTHERS.to_string(), 0, &[], "Your terminals outside this window".to_string());
        let folded = group.folded;
        rows.push(Row::OthersHead { group, count: others.len() });
        if !folded {
            rows.extend(others.iter().map(|other| {
                let place = if other.workspace.is_empty() { String::new() } else { format!(" · workspace {}", other.workspace) };
                Row::Other { id: other.id.clone(), name: other.name.clone(), says: format!("{}{place}", other.program), here: other.here }
            }));
        }
    }
    if rows.is_empty() && scene.searching() {
        rows.push(Row::Nothing);
    }
    rows
}

/// The same with every group open and nothing looked for.
fn all_open(scene: &Scene) -> Vec<Row> {
    let mut look = Look { turned: BTreeSet::new(), search: String::new(), ..scene.look.clone() };
    look.turned.extend(scene.desk.projects.iter().map(|project| format!("p{}{ENDED}", project.id)));
    rows(&Scene { look: &look, ..*scene })
}

/// The groups a terminal stands in, the outermost first.
pub fn way_to(scene: &Scene, terminal: &str) -> Vec<String> {
    let all = all_open(scene);
    let Some(at) = all.iter().position(|row| matches!(row, Row::Session { id, .. } if id == terminal)) else { return Vec::new() };
    let (mut way, mut depth) = (Vec::new(), all[at].depth());
    for row in all[..at].iter().rev() {
        if let Some(group) = row.group().filter(|group| group.depth < depth) {
            depth = group.depth;
            way.insert(0, group.key.clone());
        }
    }
    way
}

/// Every group that can be folded, for folding and opening all of them; the ended ones stay as they are.
pub fn every(scene: &Scene) -> Vec<String> {
    let all = all_open(scene);
    all.iter().filter(|row| !matches!(row, Row::Ended { .. } | Row::Plan { open: true, .. })).filter_map(|row| row.group().map(|group| group.key.clone())).collect()
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    pub(crate) fn tree(id: &str, branch: &str, main: bool) -> Tree {
        Tree { id: id.into(), branch: branch.into(), commit: String::new(), git: true, linked: !main, there: true, main, made: !main }
    }

    pub(crate) fn plan(id: i64, name: &str, state: &str, done: i64, of: i64) -> Summary {
        Summary { id, name: name.into(), state: state.into(), done, of, running: 0 }
    }

    pub(crate) fn shell(id: &str, at: &str) -> Terminal {
        Terminal { id: id.into(), title: format!("shell {id}"), state: State::Prompt, folder: at.into(), tree: at.into(), ..Default::default() }
    }

    pub(crate) fn agent(id: &str, at: &str, state: State, plan: i64, task: Option<(&str, &str, &str)>) -> Terminal {
        let branch = if at.starts_with("/w/") { format!("abel/{}", &at[3..]) } else { String::new() };
        let task = task.map(|(key, title, status)| Task { key: key.into(), title: title.into(), status: status.into() });
        Terminal { agent: "claude".into(), title: format!("Claude Code {id}"), state, branch, plan_id: plan, objective: task.as_ref().filter(|one| one.status == "in-progress").map(|one| one.key.clone()).unwrap_or_default(), task, ..shell(id, at) }
    }

    /// Two plans with an O1 each, three worktrees, a shell in one of them and one in the project's folder, and two that ended.
    pub(crate) fn lab() -> Project {
        Project { id: 1, name: "packet-lab".into(), folder: "/srv/lab".into(), there: true, plan: None,
            trees: vec![tree("/srv/lab", "trunk", true), tree("/w/names", "abel/names", false), tree("/w/docs", "abel/docs", false), tree("/w/old", "abel/old", false)],
            plans: vec![plan(4, "Capture", "active", 1, 3), plan(5, "Docs", "paused", 0, 2), plan(6, "Sketch", "archived", 0, 9), plan(7, "Later", "active", 0, 4)],
            terminals: vec![shell("t1", "/srv/lab"), agent("t2", "/w/names", State::Working, 4, Some(("O1", "Find names", "in-progress"))),
                agent("t3", "/w/docs", State::Waiting, 5, Some(("O1", "Write the guide", "in-progress"))), shell("t4", "/w/names"),
                agent("t5", "/w/old", State::Ended, 4, Some(("O2", "Read files", "done"))), Terminal { state: State::Ended, code: Some(2), ..shell("t6", "/srv/lab") }] } // fmt: skip
    }

    fn desk(projects: Vec<Project>) -> Desk {
        Desk { projects, ..Default::default() }
    }

    struct Stage {
        desk: Desk,
        look: Look,
        chosen: Vec<String>,
        others: Vec<Other>,
    }

    impl Stage {
        fn new(projects: Vec<Project>, grouping: Grouping) -> Stage {
            Stage { desk: desk(projects), look: Look { grouping, ..Default::default() }, chosen: Vec::new(), others: Vec::new() }
        }

        fn with<T>(&self, work: impl Fn(&Scene) -> T) -> T {
            work(&Scene { desk: &self.desk, others: &self.others, look: &self.look, chosen: &self.chosen, lit: true, changed: &HashMap::new(), home: "/h" })
        }

        fn rows(&self) -> Vec<Row> {
            self.with(rows)
        }

        /// The rows as the owner would read them, two spaces for each step.
        fn drawn(&self) -> Vec<String> {
            self.rows().iter().map(|row| {
                let join = |parts: &[&str]| parts.iter().filter(|one| !one.is_empty()).copied().collect::<Vec<_>>().join(" | ");
                let words = match row {
                    Row::Project { name, branch, .. } => join(&[name, branch]),
                    Row::Plan { name, open, .. } => join(&[&format!("[{name}]"), if *open { "opens" } else { "" }]),
                    Row::Tree { title, key, detail, .. } => join(&[&format!("<{title}>"), key, detail]),
                    Row::Ended { count, .. } => format!("{count} ended"),
                    Row::Session { id, says, about, .. } => join(&[id, says, about]),
                    Row::OthersHead { count, .. } => format!("{count} elsewhere"),
                    Row::Other { name, .. } => name.clone(),
                    Row::Nothing => "nothing".into(),
                };
                format!("{}{}{words}", "  ".repeat(row.depth()), if row.group().is_some_and(|group| group.folded) { "+" } else { "" })
            }).collect() // fmt: skip
        }
    }

    #[test]
    fn flat_is_as_it_was_and_says_what_no_group_says() {
        assert_eq!(Stage::new(vec![lab()], Grouping::Flat).drawn(), ["packet-lab | trunk", "  t1", "  t2 | at work | O1 Find names", "  t3 | needs you | O1 Write the guide", "  t4 | abel/names", "  +2 ended"]);
    }

    #[test]
    fn worktrees_have_the_objectives_name_and_the_project_folder_is_first() {
        assert_eq!(Stage::new(vec![lab()], Grouping::Tree).drawn(), ["packet-lab", "  <Project folder> | trunk", "    t1", "  <Find names> | O1", "    t2 | at work", "    t4", "  <Write the guide> | O1", "    t3 | needs you", "  +2 ended"]);
    }

    #[test]
    fn plans_keep_their_own_objectives_and_the_rest_stands_apart() {
        // t4 is only a shell, but in the folder of the first plan's agent; "Later" has nobody on it yet and opens; "Sketch" is archived.
        assert_eq!(Stage::new(vec![lab()], Grouping::Plan).drawn(), ["packet-lab | trunk", "  [Capture]", "    t2 | at work | O1 Find names", "    t4 | abel/names", "  [Docs]", "    t3 | needs you | O1 Write the guide",
            "  [Later] | opens", "  [Without a plan]", "    t1", "  +2 ended"]); // fmt: skip
        let mut busy = lab();
        busy.trees.push(tree("/w/flows", "abel/flows", false));
        busy.terminals.push(agent("t7", "/w/flows", State::Done, 4, Some(("O3", "Group flows", "in-progress"))));
        busy.terminals.push(agent("t8", "/srv/lab", State::Done, 6, None));
        let drawn = Stage::new(vec![busy], Grouping::Plan).drawn();
        assert_eq!(drawn[1..7], ["  [Capture]", "    <Find names> | O1", "      t2 | at work", "      t4", "    <Group flows> | O3", "      t7 | ready for your check"]);
        assert_eq!(drawn[10..12], ["  [Sketch]", "    t8 | your turn"], "an archived plan is there while an agent of it is, and last");
    }

    #[test]
    fn one_group_is_no_group() {
        let one = |project: Project, grouping| Stage::new(vec![project], grouping).drawn();
        let plain = || Project { trees: vec![tree("/srv/lab", "trunk", true)], terminals: vec![shell("t1", "/srv/lab"), agent("t2", "/srv/lab", State::Done, 0, None)], plans: vec![plan(4, "Main", "active", 0, 0)], ..lab() };
        for grouping in Grouping::ALL {
            assert_eq!(one(plain(), grouping), ["packet-lab | trunk", "  t1", "  t2 | your turn"], "{grouping:?}");
        }
        let only = || Project { terminals: vec![agent("t2", "/w/names", State::Working, 4, Some(("O1", "Find names", "in-progress")))], plans: vec![plan(4, "Main", "active", 0, 3)], ..lab() };
        assert_eq!(one(only(), Grouping::Tree), ["packet-lab | trunk", "  t2 | at work | O1 Find names"]);
        assert_eq!(one(only(), Grouping::Plan), ["packet-lab | trunk", "  [Main] | opens", "  t2 | at work | O1 Find names"]);
    }

    #[test]
    fn odd_folders_are_said_and_never_lost() {
        let mut project = lab();
        project.trees = vec![Tree { git: false, branch: String::new(), ..tree("/srv/lab", "", true) }, Tree { branch: String::new(), commit: "0a1b2c3d".into(), ..tree("/w/names", "", false) },
                             Tree { there: false, git: false, branch: String::new(), ..tree("/w/docs", "", false) }, Tree { git: false, ..tree("/srv/notes", "", false) }];
        project.terminals = vec![shell("t1", "/srv/lab"), shell("t2", "/w/names"), agent("t3", "/w/docs", State::Unknown, 0, None), shell("t4", "/srv/notes"), shell("t5", "/not/told")];
        let drawn = Stage::new(vec![project.clone()], Grouping::Tree).drawn();
        assert_eq!(drawn, ["packet-lab", "  <Project folder>", "    t1", "  <detached at 0a1b2c3d>", "    t2", "  <docs> | folder gone", "    t3 | not known", "  <notes>", "    t4", "  t5"]);
        let rows = Stage::new(vec![project], Grouping::Tree).rows();
        assert!(matches!(&rows[7], Row::Tree { group, .. } if group.tip.contains("Not in a git repository")) && matches!(&rows[5], Row::Tree { there: false, .. }));
    }

    #[test]
    fn two_folders_for_one_objective_are_told_apart() {
        let again = Project { terminals: vec![agent("t1", "/w/names", State::Failed, 4, Some(("O1", "Find names", "done"))), agent("t2", "/w/docs", State::Working, 4, Some(("O1", "Find names", "in-progress")))], ..lab() };
        let drawn = Stage::new(vec![again], Grouping::Tree).drawn();
        assert_eq!((drawn[1].as_str(), drawn[3].as_str()), ("  <Find names> | O1 | abel/names", "  <Find names> | O1 | abel/docs"));
    }

    #[test]
    fn a_worktree_keeps_its_objectives_name_when_its_agent_has_ended() {
        let mut project = lab();
        project.terminals[1].state = State::Ended; // the agent in /w/names; a shell is left there
        let drawn = Stage::new(vec![project.clone()], Grouping::Tree).drawn();
        assert!(drawn.contains(&"  <Find names> | O1".to_string()), "{drawn:?}");
        project.terminals[0] = Terminal { tree: "/srv/lab".into(), ..project.terminals[0].clone() };
        assert!(task_there(&project, "/srv/lab", &[]).is_none()); // many work there
    }

    #[test]
    fn a_folded_group_says_what_is_in_it() {
        let mut stage = Stage::new(vec![lab()], Grouping::Tree);
        stage.look.fold("p1/tree:/w/docs", true);
        let wanted = Tally { agents: 1, needs: 1, ..Default::default() };
        assert!(matches!(&stage.rows()[6], Row::Tree { group: Group { folded: true, tally, holds: false, .. }, .. } if *tally == wanted));
        stage.chosen = vec!["t3".into()];
        assert!(matches!(&stage.rows()[6], Row::Tree { group: Group { holds: true, .. }, .. }));
        stage.look.fold("p1", true);
        let rows = stage.rows();
        let Row::Project { group, branch, .. } = &rows[0] else { panic!() };
        assert_eq!((rows.len(), branch.as_str(), group.tally), (1, "trunk", Tally { agents: 2, working: 1, needs: 1, shells: 2, ..Default::default() }));
        assert!(group.tip.ends_with("2 agents, 1 at work, 1 needs you, 2 shells"), "{}", group.tip);
    }

    #[test]
    fn ended_ones_are_folded_at_first_and_can_be_hidden() {
        let mut stage = Stage::new(vec![lab()], Grouping::Tree);
        stage.look.fold("p1/ended", false);
        assert_eq!(stage.drawn()[8..], ["  2 ended", "    t5 | O2 Read files", "    t6 | ended, code 2"]);
        stage.look.hide_ended = true;
        assert_eq!(stage.drawn().len(), 8);
        stage.chosen = vec!["t5".into()];
        assert_eq!(stage.drawn()[8..], ["  1 ended", "    t5 | O2 Read files"], "what is shown beside is never hidden");
    }

    #[test]
    fn the_way_to_a_terminal() {
        let mut stage = Stage::new(vec![lab()], Grouping::Tree);
        let way = |stage: &Stage, id: &str| stage.with(|scene| way_to(scene, id));
        assert_eq!((way(&stage, "t3"), way(&stage, "t5")), (vec!["p1".to_string(), "p1/tree:/w/docs".into()], vec!["p1".to_string(), "p1/ended".into()]));
        assert!(way(&stage, "t99").is_empty());
        for key in stage.with(every) {
            stage.look.fold(&key, true);
        }
        assert_eq!(stage.drawn(), ["+packet-lab | trunk"]);
        for key in way(&stage, "t3") {
            stage.look.fold(&key, false);
        }
        assert_eq!(stage.drawn(), ["packet-lab", "  +<Project folder> | trunk", "  +<Find names> | O1", "  <Write the guide> | O1", "    t3 | needs you", "  +2 ended"]);
        stage.look.grouping = Grouping::Plan;
        assert_eq!(way(&stage, "t3"), ["p1", "p1/plan5"]);
        assert_eq!(way(&stage, "t1"), ["p1", "p1/plan0"]);
    }

    #[test]
    fn a_search_opens_what_it_finds() {
        let web = Project { id: 2, name: "homepage".into(), there: true, trees: vec![tree("/srv/web", "main", true)], terminals: vec![shell("t20", "/srv/web")], ..Default::default() };
        let mut stage = Stage::new(vec![lab(), web], Grouping::Tree);
        stage.look.fold("p1", true);
        stage.others = vec![Other { id: "0x1".into(), name: "notes".into(), program: "vim".into(), ..Default::default() }];
        let mut found = |words: &str| {
            stage.look.search = words.into();
            stage.drawn()
        };
        assert_eq!(found("GUIDE"), ["packet-lab | trunk", "  t3 | needs you | O1 Write the guide"]);
        assert_eq!(found("read files"), ["packet-lab | trunk", "  1 ended", "    t5 | O2 Read files"]);
        assert_eq!(found("needs you lab"), ["packet-lab | trunk", "  t3 | needs you | O1 Write the guide"]);
        assert_eq!(found("home"), ["homepage | main", "  t20"]);
        assert_eq!(found("vim"), ["1 elsewhere", "  notes"]);
        assert_eq!(found("no such thing"), ["nothing"]);
        assert_eq!(found("  ").first().map(String::as_str), Some("+packet-lab | trunk"));
    }

    #[test]
    fn what_is_gone_is_forgotten() {
        let mut look = Look::default();
        let kept = ["others", "p1", "p1/ended", "p1/plan0", "p1/plan4", "p1/plan4/tree:/w/names", "p1/tree:/srv/lab"];
        look.turned = kept.iter().chain(&["p9", "p1/plan44", "p1/tree:/w/gone", "p1/plan44/tree:/w/names", "odd", "px"]).map(|one| one.to_string()).collect();
        look.prune(&desk(vec![lab()]));
        assert_eq!(look.turned.into_iter().collect::<Vec<_>>(), kept);
    }

    #[test]
    fn every_row_has_a_key_of_its_own() {
        let mut twice = lab();
        twice.id = 2;
        twice.terminals.iter_mut().for_each(|one| one.id.push('0'));
        for grouping in Grouping::ALL {
            let mut stage = Stage::new(vec![lab(), twice.clone()], grouping);
            (1..3).for_each(|id| stage.look.fold(&format!("p{id}/ended"), false));
            let keys: BTreeSet<String> = stage.rows().iter().map(Row::key).collect();
            assert_eq!(keys.len(), stage.rows().len());
        }
        assert!(Grouping::ALL.into_iter().all(|one| Grouping::of(one.key()) == one) && Grouping::of("odd") == Grouping::Tree);
    }
}
