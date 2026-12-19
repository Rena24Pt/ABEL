//! What stands over a plan, whatever is under it: which project and which plan, how far along it is, the map or the list,
//! and the goal with the plan's instructions folded beside it. All of it is kept and told what changed, never made
//! again, so that an agent that moves takes neither the keyboard nor the place somebody reads at.

use std::cell::Cell;
use std::rc::Rc;

use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk_list::{dressed, flat, picture, retext};
use crate::icons::icon;
use crate::plan::{percent, Plan};
use crate::plan_parts::{column, line, mark_class, prose, row, Bar};
use crate::plan_picker::{Pick, Picker};

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Press {
    /// Which project: a menu under the button.
    Project,
    Pick(Pick),
    Lines(bool),
    Add,
    /// What can be done with the plan: a menu under the button.
    More,
    EditGoal,
    Instructions(bool),
}

/// How much of the header there is room for.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Room {
    pub bar: bool,
    pub count: bool,
    pub words: bool,
    pub project: bool,
}

pub fn room(width: i32) -> Room {
    Room { bar: width >= 620, count: width >= 480, words: width >= 940, project: width >= 420 }
}

/// What the plan's part of the window is doing.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Under {
    /// Nothing that can be mapped or added to: no plan yet, an empty one, a proposal, a form.
    Other,
    Plan,
}

pub struct Head {
    pub root: gtk::Box,
    project: gtk::Button,
    project_name: gtk::Label,
    project_more: gtk::DrawingArea,
    slash: gtk::Label,
    pub picker: Rc<Picker>,
    tag: gtk::Label,
    progress: gtk::Box,
    bar: Bar,
    count: gtk::Label,
    share: gtk::Label,
    running: gtk::Box,
    runs: Cell<i64>,
    switch: gtk::Box,
    ways: [gtk::Button; 2],
    add: gtk::Button,
    add_small: gtk::Button,
    more: gtk::Button,
    brief: gtk::Box,
    goal: gtk::Label,
    goal_open: Cell<bool>,
    fold: gtk::Button,
    fold_icons: [gtk::DrawingArea; 2],
    words: gtk::Revealer,
    instructions: gtk::Label,
    edit: gtk::Button,
}

impl Head {
    pub fn new(told: impl Fn(Press, &gtk::Widget) + 'static) -> Rc<Head> {
        let told = Rc::new(told);
        let on = |button: &gtk::Button, press: Press| {
            let told = told.clone();
            button.connect_clicked(move |button| told(press, button.upcast_ref()));
        };
        let root = column(0);
        let bar_row = row(4);
        bar_row.add_css_class("abel-plan-bar");

        let project = flat("", "");
        project.add_css_class("abel-plan-project");
        project.set_valign(gtk::Align::Center);
        let face = row(5);
        let project_name = line("", "abel-plan-project-name");
        let project_more = icon("down", 13);
        face.append(&project_name);
        face.append(&project_more);
        project.set_child(Some(&face));
        on(&project, Press::Project);
        let slash = line("/", "abel-plan-slash");
        let pick = told.clone();
        let picker = Picker::new(move |what| pick(Press::Pick(what), gtk::Box::new(gtk::Orientation::Horizontal, 0).upcast_ref()));
        let tag = line("", "abel-plan-tag");
        tag.set_valign(gtk::Align::Center);
        for widget in [project.upcast_ref::<gtk::Widget>(), slash.upcast_ref(), picker.button.upcast_ref(), tag.upcast_ref()] {
            bar_row.append(widget);
        }

        let progress = row(9);
        progress.set_margin_start(12);
        let bar = Bar::new(104);
        let (count, share) = (line("", "abel-plan-count"), line("", "abel-plan-share"));
        count.set_ellipsize(gtk::pango::EllipsizeMode::None);
        share.set_ellipsize(gtk::pango::EllipsizeMode::None);
        let running = row(0);
        running.set_margin_start(5);
        progress.append(&bar.root);
        progress.append(&count);
        progress.append(&share);
        progress.append(&running);
        bar_row.append(&progress);
        let space = row(0);
        space.set_hexpand(true);
        bar_row.append(&space);

        let switch = row(2);
        switch.add_css_class("abel-seg"); // the window's own switch between two ways of showing
        switch.set_valign(gtk::Align::Center);
        let ways = [("Map", "The plan as lines", true), ("List", "The plan as a list", false)].map(|(words, tip, lines)| {
            let button = gtk::Button::with_label(words);
            button.set_tooltip_text(Some(tip));
            button.set_focus_on_click(false);
            on(&button, Press::Lines(lines));
            switch.append(&button);
            button
        });
        let add = dressed("plus", "Add objective", "");
        add.set_valign(gtk::Align::Center);
        add.set_margin_start(6);
        let add_small = picture("plus", "Add objective");
        let more = picture("dots", "Plan options");
        on(&add, Press::Add);
        on(&add_small, Press::Add);
        on(&more, Press::More);
        for widget in [switch.upcast_ref::<gtk::Widget>(), add.upcast_ref(), add_small.upcast_ref(), more.upcast_ref()] {
            bar_row.append(widget);
        }
        root.append(&bar_row);

        let brief = column(0);
        brief.add_css_class("abel-plan-brief");
        let first = row(6);
        let goal = prose("", "abel-plan-goal-text");
        let goal_button = flat("", "Show the whole goal, or two lines of it");
        goal_button.add_css_class("abel-plan-goal");
        goal_button.set_child(Some(&goal));
        goal_button.set_hexpand(true);
        let fold = flat("", "Every agent gets these with its brief");
        fold.add_css_class("abel-plan-fold");
        fold.set_valign(gtk::Align::Start);
        let face = row(5);
        let fold_icons = [icon("right", 14), icon("down", 14)];
        face.append(&fold_icons[0]);
        face.append(&fold_icons[1]);
        face.append(&gtk::Label::new(Some("Instructions")));
        fold.set_child(Some(&face));
        fold.update_property(&[gtk::accessible::Property::Label("Plan instructions")]);
        let edit = picture("pen", "Edit the goal and the instructions");
        edit.set_valign(gtk::Align::Start);
        on(&edit, Press::EditGoal);
        first.append(&goal_button);
        first.append(&fold);
        first.append(&edit);
        brief.append(&first);
        let instructions = prose("", "abel-plan-instructions");
        instructions.set_max_width_chars(96); // a line that can be read
        instructions.set_halign(gtk::Align::Start);
        instructions.set_selectable(true);
        let scroll = gtk::ScrolledWindow::new();
        scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroll.set_propagate_natural_height(true);
        scroll.set_max_content_height(184);
        scroll.add_css_class("abel-plan-words");
        scroll.set_child(Some(&instructions));
        let words = gtk::Revealer::new();
        words.set_transition_type(gtk::RevealerTransitionType::SlideDown);
        words.set_transition_duration(160);
        words.set_child(Some(&scroll));
        words.set_visible(false);
        // Folded away it takes no room and no place in the keyboard's round.
        words.connect_child_revealed_notify(|words| words.set_visible(words.reveals_child() || words.is_child_revealed()));
        brief.append(&words);
        root.append(&brief);

        let head = Rc::new(Head { root, project, project_name, project_more, slash, picker, tag, progress, bar, count, share, running, runs: Cell::new(0), switch, ways, add, add_small, more, brief, goal, goal_open: Cell::new(false), fold, fold_icons, words, instructions, edit });
        let weak = Rc::downgrade(&head);
        goal_button.connect_clicked(move |_| {
            if let Some(head) = weak.upgrade() {
                head.goal_whole(!head.goal_open.get());
            }
        });
        let weak = Rc::downgrade(&head);
        head.fold.connect_clicked(move |button| {
            if let Some(head) = weak.upgrade() {
                let open = !head.words.reveals_child();
                head.unfold(open);
                told(Press::Instructions(open), button.upcast_ref());
            }
        });
        head.goal_whole(false);
        head.unfold(false);
        head
    }

    fn goal_whole(&self, whole: bool) {
        self.goal_open.set(whole);
        self.goal.set_lines(if whole { -1 } else { 2 });
        self.goal.set_ellipsize(if whole { gtk::pango::EllipsizeMode::None } else { gtk::pango::EllipsizeMode::End });
    }

    /// The instructions, open or folded: folded, only their title is there.
    pub fn unfold(&self, open: bool) {
        if open {
            self.words.set_visible(true);
        }
        self.words.set_reveal_child(open);
        if !open && !self.words.is_child_revealed() {
            self.words.set_visible(false);
        }
        self.fold_icons[0].set_visible(!open);
        self.fold_icons[1].set_visible(open);
        mark_class(&self.fold, "open", open);
        self.fold.update_state(&[gtk::accessible::State::Expanded(Some(open))]);
    }

    /// The project it is in; with others, which of them can be chosen.
    pub fn name(&self, project: Option<&str>, others: bool) {
        self.project.set_visible(project.is_some());
        retext(&self.project_name, project.unwrap_or_default());
        self.project_more.set_visible(others);
        self.project.set_can_target(others);
        self.project.set_focusable(others);
        self.project.update_property(&[gtk::accessible::Property::Description(if others { "Choose a project" } else { "" })]);
    }

    /// The plan as it is now (none: it is not here yet), how it is shown, and the room there is.
    pub fn take(&self, plan: Option<&Plan>, lines: bool, under: Under, width: i32) {
        let room = room(width);
        let shown = plan.filter(|_| under == Under::Plan);
        let current = plan.and_then(Plan::current);
        match plan {
            Some(plan) => self.picker.take(&plan.plans, plan.plan_id),
            None => self.picker.button.set_visible(false),
        }
        self.slash.set_visible(current.is_some() && room.project);
        self.project.set_visible(!self.project_name.text().is_empty() && (room.project || current.is_none()));
        let tag = current.and_then(|one| one.tag());
        self.tag.set_visible(tag.is_some() && room.count);
        retext(&self.tag, tag.unwrap_or_default());
        self.more.set_visible(current.is_some() || shown.is_some());

        let (done, of) = plan.map(crate::plan::counts).unwrap_or_default();
        self.progress.set_visible(of > 0 && room.count);
        self.bar.root.set_visible(room.bar);
        self.bar.root.set_content_width(if room.words { 104 } else { 64 });
        self.bar.set(done, of);
        mark_class(&self.bar.root, "still", tag.is_some());
        retext(&self.count, &if room.words { format!("{done} of {of} done") } else { format!("{done} of {of}") });
        retext(&self.share, &format!("{}%", percent(done, of)));
        let runs = current.map_or(0, |one| one.running);
        if self.runs.replace(runs) != runs || self.running.first_child().is_none() {
            while let Some(child) = self.running.first_child() {
                self.running.remove(&child);
            }
            self.running.append(&crate::plan_picker::running(runs, true));
        }
        self.running.set_visible(runs > 0);

        let active = current.is_none_or(|one| one.state == "active");
        self.switch.set_visible(shown.is_some() && width >= crate::plan_view::NARROW);
        for (button, on) in self.ways.iter().zip([lines, !lines]) {
            mark_class(button, "on", on);
            button.update_state(&[gtk::accessible::State::Pressed(if on { gtk::AccessibleTristate::True } else { gtk::AccessibleTristate::False })]);
        }
        self.add.set_visible(shown.is_some() && room.words);
        self.add_small.set_visible(shown.is_some() && !room.words);
        self.add.set_sensitive(active);
        self.add_small.set_sensitive(active);

        self.brief.set_visible(shown.is_some());
        if let Some(plan) = shown {
            retext(&self.goal, if plan.goal.is_empty() { "No goal is written yet." } else { &plan.goal });
            retext(&self.instructions, &plan.wants);
            self.fold.set_visible(!plan.wants.is_empty());
            if plan.wants.is_empty() {
                self.words.set_visible(false);
            } else if self.words.reveals_child() {
                self.words.set_visible(true);
            }
            self.edit.set_sensitive(active);
        }
    }
}

#[cfg(test)]
impl Head {
    /// For the tests that work the real widget.
    pub(crate) fn parts(&self) -> (&gtk::Button, &gtk::Revealer, &gtk::Label, &gtk::Button, &gtk::Button, &gtk::Button) {
        (&self.fold, &self.words, &self.goal, &self.more, &self.project, &self.add)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_narrow_header_gives_up_words_before_the_plan() {
        let all = [360, 440, 540, 700, 1000].map(room);
        assert_eq!(all[4], Room { bar: true, count: true, words: true, project: true });
        assert!(all[3].bar && !all[3].words);
        assert!(!all[2].bar && all[2].count && all[2].project);
        assert!(!all[1].count && all[1].project);
        assert!(!all[0].project);
    }
}
