//! The Files page: what an agent changed since it was started, as git tells it. It is asked for when the
//! page is shown and when the agent has finished a turn, never on a timer.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk::{Change, Changes, Desk, Diff, Project, State, Terminal};
use crate::desk_list::{dressed, flat};
use crate::sheet::label;

pub const CSS: &str = "
.abel-files { padding: 18px 22px; }
.abel-file { padding: 6px 12px; }
.abel-outer label.abel-file-path { font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 12.5px; color: #d5dae3; }
.abel-outer label.abel-file-says { color: #b4bac6; font-size: 12.5px; }
.abel-outer label.abel-file-says.more { color: #56d364; }
.abel-outer label.abel-file-says.less { color: #ff8a80; }
.abel-outer label.abel-file-says.plain { color: #8c94a3; }
.abel-outer button.abel-file { border-radius: 8px; padding: 6px 12px; }
.abel-outer button.abel-file:hover { background: rgba(255,255,255,.04); }
.abel-outer button.abel-file.open { background: rgba(255,255,255,.05); }
.abel-cell { min-width: 8px; min-height: 8px; border-radius: 2px; background: #2d333b; }
.abel-cell.more { background: #2ea043; }
.abel-cell.less { background: #da3633; }
.abel-outer textview.abel-diff, .abel-outer textview.abel-diff text { background: #05070a; color: #cfd5de; font-family: 'JetBrainsMono Nerd Font', 'Adwaita Mono', monospace; font-size: 12.5px; }
.abel-outer textview.abel-diff { border-radius: 8px; margin: 2px 0 10px; padding: 6px 0; }
.abel-outer label.abel-diff-note { color: #8c94a3; font-size: 12.5px; margin: 2px 12px 10px; }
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
        (true, Some(added), _) => vec![(format!("+{added}"), "more"), ("new".to_string(), "plain")],
        (true, ..) => vec![("new".to_string(), "more")],
        (_, Some(added), Some(removed)) => vec![(format!("+{added}"), "more"), (format!("−{removed}"), "less")],
        _ => vec![("not text".to_string(), "plain")],
    }
}

/// GitHub's five squares: each side its share of five, rounded down; the rest grey. Empty for what is not text.
pub fn bar(change: &Change) -> Vec<&'static str> {
    let (Some(added), Some(removed)) = (change.added, change.removed) else { return Vec::new() };
    let total = (added + removed).max(1);
    let (more, less) = ((added * 5 / total) as usize, (removed * 5 / total) as usize);
    (0..5).map(|n| if n < more { "more" } else if n < more + less { "less" } else { "none" }).collect()
}

/// How a line of a change is coloured, from its first sign.
pub fn kind(line: &str) -> &'static str {
    match line.chars().next() {
        Some('@') => "hunk",
        Some('+') => "add",
        Some('-') => "del",
        _ => "same",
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
    /// A file's lines: the terminal, the path.
    Diff(String, String),
}

/// The file that is open, and what is known of its lines.
enum Opened {
    Looking,
    Lines(Vec<String>, bool),
    Problem(String),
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
    open: RefCell<Option<(String, Opened)>>,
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
        Rc::new_cyclic(|me| Files { root, inside, chosen: RefCell::default(), told: RefCell::new(Told::Nothing), agents: RefCell::default(), open: RefCell::default(), act: Box::new(act), me: me.clone() })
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
        if !again {
            self.open.take(); // another agent's files
        }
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
        if self.chosen.borrow().as_ref() != Some(&changes.terminal) {
            return;
        }
        let open = self.open.borrow().as_ref().map(|(path, _)| path.clone());
        let again = open.filter(|path| changes.files.iter().any(|one| one.path == *path));
        if again.is_none() {
            self.open.take(); // it is no longer among them
        }
        self.told.replace(Told::Changes(changes.clone()));
        self.draw();
        if let Some(path) = again {
            (self.act)(Act::Diff(changes.terminal, path)); // it may have changed too; its lines stand until the answer
        }
    }

    /// A file's lines came.
    pub fn take_diff(&self, diff: Diff) {
        let ours = self.chosen.borrow().as_ref() == Some(&diff.terminal) && self.open.borrow().as_ref().is_some_and(|(path, _)| *path == diff.path);
        if ours {
            self.open.replace(Some((diff.path, Opened::Lines(diff.lines, diff.more))));
            self.draw();
        }
    }

    /// Whether a file is open: an error about the chosen terminal is then about its lines.
    pub fn diff_failed(&self, why: &str) -> bool {
        let Some(path) = self.open.borrow().as_ref().map(|(path, _)| path.clone()) else { return false };
        self.open.replace(Some((path, Opened::Problem(why.to_string()))));
        self.draw();
        true
    }

    fn toggle(&self, path: &str) {
        let was = self.open.take().map(|(open, _)| open);
        if was.as_deref() != Some(path) {
            let Some(id) = self.chosen() else { return };
            self.open.replace(Some((path.to_string(), Opened::Looking)));
            (self.act)(Act::Diff(id, path.to_string()));
        }
        self.draw();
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
                let open = self.open.borrow();
                let opened = open.as_ref().filter(|(path, _)| *path == change.path).map(|(_, opened)| opened);
                line.append(&crate::icons::icon(if opened.is_some() { "down" } else { "right" }, 14));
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
                let cells = gtk::Box::new(gtk::Orientation::Horizontal, 2);
                cells.set_valign(gtk::Align::Center);
                for colour in bar(change) {
                    let cell = gtk::Box::new(gtk::Orientation::Horizontal, 0);
                    cell.add_css_class("abel-cell");
                    cell.add_css_class(colour);
                    cells.append(&cell);
                }
                line.append(&cells);
                let row = gtk::Button::new();
                row.add_css_class("flat");
                row.add_css_class("abel-file");
                row.set_tooltip_text(Some(if opened.is_some() { "Hide its lines" } else { "Show its lines" }));
                row.set_child(Some(&line));
                let path = change.path.clone();
                press(&row, Box::new(move |files| files.toggle(&path)));
                group.append(&row);
                match opened {
                    Some(Opened::Looking) => group.append(&note("Looking…")),
                    Some(Opened::Problem(why)) => group.append(&note(why)),
                    Some(Opened::Lines(lines, more)) => {
                        row.add_css_class("open");
                        group.append(&lines_view(lines));
                        if *more {
                            group.append(&note("Only the first 3,000 lines are shown."));
                        }
                    }
                    None => {}
                }
            }
            self.inside.append(&group);
        }
    }
}

fn note(words: &str) -> gtk::Label {
    let shown = label(words, "abel-diff-note");
    shown.set_xalign(0.0);
    shown
}

/// A change's lines, each with a line-wide colour as GitHub draws them. Read only; text can be selected and copied.
fn lines_view(lines: &[String]) -> gtk::TextView {
    let buffer = gtk::TextBuffer::new(None);
    for (name, back, fore) in [("add", "rgba(46,160,67,0.16)", "#aff5b4"), ("del", "rgba(218,54,51,0.16)", "#ffc1bd"), ("hunk", "rgba(56,139,253,0.10)", "#8c94a3")] {
        let tag = gtk::TextTag::builder().name(name).paragraph_background(back).foreground(fore).build();
        buffer.tag_table().add(&tag);
    }
    for (n, line) in lines.iter().enumerate() {
        let mut end = buffer.end_iter();
        let shown = if n + 1 < lines.len() { format!("{line}\n") } else { line.clone() };
        match kind(line) {
            "same" => buffer.insert(&mut end, &shown),
            tag => buffer.insert_with_tags_by_name(&mut end, &shown, &[tag]),
        }
    }
    let view = gtk::TextView::with_buffer(&buffer);
    view.set_editable(false);
    view.set_cursor_visible(false);
    view.set_monospace(true);
    view.set_wrap_mode(gtk::WrapMode::None);
    view.set_left_margin(12);
    view.set_right_margin(12);
    view.add_css_class("abel-diff");
    view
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
    fn the_bar_is_five_squares_as_github_draws_it() {
        assert_eq!(bar(&change("a", Some(18), Some(1), false)), ["more", "more", "more", "more", "none"], "as GitHub shows +18 −1");
        assert_eq!(bar(&change("a", Some(1), Some(1), false)), ["more", "more", "less", "less", "none"], "a small change does not fill it");
        assert_eq!(bar(&change("a", Some(0), Some(0), false)), ["none"; 5]);
        assert_eq!(bar(&change("a", Some(9), Some(0), true)), ["more"; 5]);
        assert!(bar(&change("a", None, None, false)).is_empty(), "not text: no bar");
        assert_eq!(says(&change("c", Some(4), Some(0), true)).into_iter().map(|(text, _)| text).collect::<Vec<_>>(), ["+4", "new"]);
    }

    #[test]
    fn a_line_of_a_change_is_coloured_by_its_first_sign() {
        assert_eq!(["@@ -1 +1 @@", "+a", "-b", " c", "+"].map(kind), ["hunk", "add", "del", "same", "add"]);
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

#[cfg(test)]
mod by_hand {
    use std::cell::RefCell;

    use super::*;
    use crate::plan_view::by_hand::{save, wait};

    #[test]
    #[ignore]
    fn by_hand() {
        assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"), "never on the screen that is worked on");
        gtk::init().unwrap();
        let asked: Rc<RefCell<Vec<String>>> = Rc::default();
        let into = asked.clone();
        let files = Files::new(move |act| {
            if let Act::Diff(_, path) = act {
                into.borrow_mut().push(path)
            }
        });
        let frame = gtk::Box::new(gtk::Orientation::Vertical, 0);
        frame.add_css_class("abel-outer");
        frame.add_css_class("abel-app");
        frame.append(&files.root);
        files.root.set_visible(true);
        let window = gtk::Window::builder().default_width(1000).default_height(700).child(&frame).build();
        let css = gtk::CssProvider::new();
        css.load_from_string(&format!("@define-color abel_accent #45e0a0; .abel-app {{ background: #07090c; color: #eceff4; }} {}{}", crate::desk_list::CSS, CSS));
        gtk::style_context_add_provider_for_display(&WidgetExt::display(&window), &css, 900);
        window.present();
        files.agents.replace(vec![("t1".into(), "Claude Code 1".into(), false)]);
        files.chosen.replace(Some("t1".into()));
        let change = |path: &str, added, removed, new| Change { path: path.into(), added: Some(added), removed: Some(removed), new };
        files.take(Changes { terminal: "t1".into(), branch: String::new(), count: 3,
                             files: vec![change("avatar/src/lines.rs", 18, 1, false), change("docs/agents-workspace-design.md", 212, 0, true), change("avatar/src/plan_view.rs", 19, 1, false)] }); // fmt: skip
        files.toggle("avatar/src/lines.rs");
        assert_eq!(*asked.borrow(), ["avatar/src/lines.rs"]);
        let lines = ["@@ -40,6 +40,8 @@ pub fn corners(", "     let dx = to.0 - from.0;", "-    let climb = dx * 0.8;", "+    let climb = (column * 0.6 + dy.abs() * 0.45).min(dx * 0.8);", "+    // each row its own slope", "     points.push(at);"];
        files.take_diff(Diff { terminal: "t1".into(), path: "avatar/src/lines.rs".into(), lines: lines.map(String::from).to_vec(), more: false });
        wait(400);
        if let Ok(folder) = std::env::var("PLAN_SHOTS") {
            save(&frame, &format!("{folder}/files-diff.png"));
        }
        files.toggle("avatar/src/lines.rs");
        assert!(files.open.borrow().is_none(), "a second click folds it");
        window.destroy();
    }
}
