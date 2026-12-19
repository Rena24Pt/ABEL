//! The chosen objective, beside the map or the list: its number and how it stands over its title, then what it is, what
//! makes it done and what it hangs on, which scroll, and what can be done with it, which does not.

use std::rc::Rc;

use gtk::prelude::*;
use gtk4 as gtk;

use crate::desk::Desk;
use crate::desk_list::{dressed, flat, picture};
use crate::plan::{capital, mark, needed_by, parts, says, steps, whom, Mark, Objective, Plan, Status, Step};
use crate::plan_parts::{column, line, mark_icon, modest, pill, prose, row};

#[derive(Debug, Clone, PartialEq)]
pub enum Press {
    Step(Step),
    /// The other steps: a menu under the button.
    More(Vec<Step>),
    /// Another objective, from a link to it.
    Go(String),
    Back,
    /// The brief as it is now, to the agent on it.
    Tell,
}

pub type Told = Rc<dyn Fn(Press, &gtk::Button)>;

/// Where the panel stands.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Place {
    Beside,
    Under,
    /// In the list's place, with a way back to it.
    Alone,
}

/// What its state needs more words for than its mark has. Its note and what it waits for stand elsewhere.
fn sentence(o: &Objective, shown: Mark, desk: &Desk) -> Option<String> {
    matches!(shown, Mark::Working | Mark::Needs | Mark::Failed | Mark::Nobody).then(|| says(o, desk)).filter(|words| words != shown.word()).map(|words| capital(&words))
}

/// The steps as they are shown: the next one, one more beside it when that is the likely end of it, and the menu's.
pub fn laid(o: &Objective, desk: &Desk) -> (Option<Step>, Option<Step>, Vec<Step>) {
    let (next, mut rest) = steps(o, desk);
    let second = (mark(o, desk) == Mark::Check && rest.first() == Some(&Step::MarkDone)).then(|| rest.remove(0));
    (next, second, rest)
}

/// Why nothing can be pressed, or why there is no next step.
fn why(plan: &Plan, o: &Objective, shown: Mark, able: bool) -> Option<String> {
    match plan.current() {
        Some(current) if !able => return Some(match current.state.as_str() {
            "paused" => "The plan is paused. Resume it to go on.".into(),
            "completed" => "The plan is completed. Resume it to change this.".into(),
            _ => "The plan is archived. Restore it to change this.".into(),
        }),
        _ => {}
    }
    if !o.leaf {
        return Some("It is done when its parts are.".into());
    }
    (shown == Mark::Waits).then(|| format!("It can begin after {}.", o.waits.join(", ")))
}

fn part(title: &str, inside: &impl IsA<gtk::Widget>) -> gtk::Box {
    let part = column(7);
    part.append(&line(title, "abel-plan-section"));
    part.append(inside);
    part
}

/// Another objective, as something to press.
fn link(o: &Objective, desk: &Desk, told: &Told) -> gtk::Button {
    let shown = mark(o, desk);
    let button = flat("", &o.title);
    button.add_css_class("abel-plan-link");
    let face = row(8);
    face.append(&mark_icon(shown, 15));
    face.append(&line(&o.key, "abel-plan-key"));
    let title = line(&o.title, "abel-plan-link-title");
    if shown == Mark::Done {
        title.add_css_class("done");
    }
    title.set_hexpand(true);
    face.append(&title);
    let word = line(&capital(shown.word()), "abel-plan-says");
    word.add_css_class(shown.tone());
    word.set_ellipsize(gtk::pango::EllipsizeMode::None);
    face.append(&word);
    button.set_child(Some(&face));
    button.update_property(&[gtk::accessible::Property::Label(&format!("{} {}, {}", o.key, o.title, shown.word()))]);
    let (told, key) = (told.clone(), o.key.clone());
    button.connect_clicked(move |button| told(Press::Go(key.clone()), button));
    button
}

fn links<'a>(all: impl Iterator<Item = &'a Objective>, desk: &Desk, told: &Told) -> gtk::Box {
    let list = column(3);
    all.for_each(|o| list.append(&link(o, desk, told)));
    list
}

/// The whole panel. Its scrolling part is the second child of what is given back. It asks for no width of its own.
pub fn build(plan: &Plan, chosen: Option<&str>, desk: &Desk, place: Place, told: Told) -> gtk::Box {
    let root = made(plan, chosen, desk, place, told);
    modest(root.upcast_ref());
    root
}

fn made(plan: &Plan, chosen: Option<&str>, desk: &Desk, place: Place, told: Told) -> gtk::Box {
    let root = column(0);
    let Some(o) = chosen.and_then(|key| plan.objective(key)) else {
        let none = prose("Choose an objective to see what it is.", "abel-plan-prose");
        none.add_css_class("abel-plan-inner");
        root.append(&none);
        return root;
    };
    let shown = mark(o, desk);
    let top = column(6);
    top.add_css_class("abel-plan-top");
    if place == Place::Alone {
        let back = dressed("left", "All objectives", "");
        back.set_halign(gtk::Align::Start);
        back.set_margin_bottom(4);
        let told = told.clone();
        back.connect_clicked(move |button| told(Press::Back, button));
        top.append(&back);
    }
    let first = row(8);
    let key = line(&o.key, "abel-plan-key");
    key.set_hexpand(true);
    first.append(&key);
    first.append(&pill(shown));
    top.append(&first);
    top.append(&prose(&o.title, "abel-plan-title"));
    let meta = row(6);
    let fact = |words: &str, says: &str| {
        let fact = line(words, "abel-plan-fact");
        fact.set_tooltip_text(Some(says));
        fact
    };
    if !o.kind.is_empty() {
        meta.append(&fact(&capital(&o.kind), "The kind of work"));
    }
    meta.append(&fact(&capital(&whom(&plan.agents, &o.agent)), "The agent it is for"));
    let (done, of) = parts(plan, &o.key);
    if of > 0 {
        meta.append(&fact(&format!("{done} of {of} parts done"), "Its parts"));
    }
    top.append(&meta);
    root.append(&top);

    let inner = column(18);
    inner.add_css_class("abel-plan-inner");
    if let Some(words) = sentence(o, shown, desk) {
        let words = prose(&words, "abel-plan-says");
        words.add_css_class(shown.tone());
        inner.append(&words);
    }
    if !o.note.is_empty() && matches!(o.status, Status::Blocked | Status::Cancelled | Status::Done) {
        let note = prose(&o.note, "abel-plan-prose");
        note.add_css_class("abel-plan-note");
        inner.append(&note);
    }
    let there = desk.terminal(&o.terminal).is_some_and(|t| t.plan_id == plan.plan_id) && o.there;
    if o.changed && o.status == Status::InProgress && there {
        let note = row(10);
        note.add_css_class("abel-plan-note");
        let words = prose("Changed since it was handed over.", "abel-plan-prose");
        words.set_hexpand(true);
        note.append(&words);
        let tell = flat("Tell the agent", "Opens the composer with the brief as it is now");
        tell.set_valign(gtk::Align::Center);
        let told = told.clone();
        tell.connect_clicked(move |button| told(Press::Tell, button));
        note.append(&tell);
        inner.append(&note);
    }
    if !o.goal.is_empty() {
        inner.append(&part("Description", &prose(&o.goal, "abel-plan-prose")));
    }
    if !o.done_when.is_empty() {
        // Plain points, never boxes or ticks: nobody has said which of them hold.
        let checks = column(6);
        for check in &o.done_when {
            let one = row(10);
            let dot = row(0);
            dot.add_css_class("abel-plan-dot");
            dot.set_valign(gtk::Align::Start);
            one.append(&dot);
            let words = prose(check, "abel-plan-prose");
            words.set_hexpand(true);
            one.append(&words);
            checks.append(&one);
        }
        inner.append(&part("Done when", &checks));
    }
    if let Some(whole) = plan.objective(&o.parent) {
        inner.append(&part("Part of", &links([whole].into_iter(), desk, &told)));
    }
    let own: Vec<&Objective> = plan.objectives.iter().filter(|one| one.parent == o.key).collect();
    if !own.is_empty() {
        inner.append(&part("Parts", &links(own.into_iter(), desk, &told)));
    }
    let needs: Vec<&Objective> = o.needs.iter().filter_map(|key| plan.objective(key)).collect();
    if !needs.is_empty() {
        inner.append(&part("Needs", &links(needs.into_iter(), desk, &told)));
    }
    let after = needed_by(plan, &o.key);
    if !after.is_empty() {
        inner.append(&part("Needed by", &links(after.into_iter(), desk, &told)));
    }
    let scroll = gtk::ScrolledWindow::new();
    scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
    scroll.set_vexpand(true);
    if place == Place::Under {
        scroll.set_min_content_height(120);
    }
    scroll.set_child(Some(&inner));
    root.append(&scroll);

    let acts = row(6);
    acts.add_css_class("abel-plan-acts");
    let able = plan.current().is_none_or(|one| one.state == "active" || (one.state == "paused" && o.status == Status::InProgress));
    let (next, second, rest) = laid(o, desk);
    let step = |step: Step, class: &str| {
        let button = flat(step.word(), "");
        button.add_css_class(class);
        button.set_focus_on_click(true);
        button.set_sensitive(able);
        let told = told.clone();
        button.connect_clicked(move |button| told(Press::Step(step), button));
        acts.append(&button);
    };
    if let Some(next) = next {
        step(next, "yes");
    }
    if let Some(second) = second {
        step(second, "second");
    }
    if let Some(words) = why(plan, o, shown, able) {
        let words = prose(&words, "abel-plan-says");
        words.set_margin_start(if next.is_some() { 6 } else { 0 });
        words.set_hexpand(true);
        acts.append(&words);
    } else {
        let space = row(0);
        space.set_hexpand(true);
        acts.append(&space);
    }
    if !rest.is_empty() {
        let more = picture("dots", "More for this objective");
        more.set_sensitive(able);
        let told = told.clone();
        more.connect_clicked(move |button| told(Press::More(rest.clone()), button));
        acts.append(&more);
    }
    root.append(&acts);
    root
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::desk::{Project, State, Terminal};

    #[test]
    fn the_likely_end_of_a_checked_turn_stands_beside_the_next_step() {
        let desk = |state| Desk { projects: vec![Project { terminals: vec![Terminal { id: "t1".into(), title: "Codex 1".into(), state, ..Default::default() }], ..Default::default() }], ..Default::default() };
        let o = Objective { key: "O1".into(), status: Status::InProgress, terminal: "t1".into(), there: true, leaf: true, ..Default::default() };
        let (next, second, rest) = laid(&o, &desk(State::Done));
        assert_eq!((next, second), (Some(Step::ShowTerminal), Some(Step::MarkDone)));
        assert!(!rest.contains(&Step::MarkDone), "not twice");
        let (_, second, rest) = laid(&o, &desk(State::Working));
        assert!(second.is_none() && rest.contains(&Step::MarkDone));
    }

    #[test]
    fn it_says_why_there_is_nothing_to_press() {
        let plans = |state: &str| vec![crate::plan::Summary { id: 1, state: state.into(), ..Default::default() }];
        let o = Objective { leaf: true, waits: vec!["O3".into(), "O4".into()], ..Default::default() };
        let plan = |state: &str| Plan { plan_id: 1, plans: plans(state), ..Default::default() };
        assert_eq!(why(&plan("active"), &o, Mark::Waits, true).unwrap(), "It can begin after O3, O4.");
        assert_eq!(why(&plan("active"), &o, Mark::Pending, true), None);
        assert!(why(&plan("paused"), &o, Mark::Pending, false).unwrap().contains("Resume"));
        assert!(why(&plan("archived"), &o, Mark::Pending, false).unwrap().contains("Restore"));
        assert!(why(&plan("active"), &Objective::default(), Mark::Pending, true).unwrap().contains("parts"));
    }

    #[test]
    fn only_a_state_with_more_to_say_gets_a_sentence() {
        let o = Objective { status: Status::InProgress, terminal: "starting".into(), leaf: true, ..Default::default() };
        assert_eq!(sentence(&o, Mark::Nobody, &Desk::default()).unwrap(), "Its agent is starting, or never did");
        assert_eq!(sentence(&Objective { terminal: "t9".into(), ..o.clone() }, Mark::Nobody, &Desk::default()), None, "its mark says it all");
        assert_eq!(sentence(&o, Mark::Done, &Desk::default()), None);
    }
}
