//! The knowledge map: every course's steps and the records kept about them as points, each course a
//! galaxy whose steps stand on one arm, from what comes first in to what builds on it.
//!
//! This file is the map's rules and has no window in it: what the core sends, and the points and links
//! made from it. Where they stand is in `galaxy.rs`, the drawing in `map_view.rs`.

use std::collections::HashMap;

use serde::Deserialize;

use crate::galaxy::{self, P3};

// --- what the core sends ---------------------------------------------------------------------------------------

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Part {
    #[serde(default)]
    pub at: u64,
    #[serde(default)]
    pub of: u64,
    #[serde(default)]
    pub course: Option<Course>,
    #[serde(default)]
    pub problem: String,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Course {
    pub id: u64,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub open: bool,
    #[serde(default)]
    pub units: bool,
    #[serde(default)]
    pub steps: Vec<Step>,
    #[serde(default)]
    pub records: Vec<Record>,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Step {
    pub key: String,
    #[serde(default)]
    pub parent: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub stamp: String,
    #[serde(default)]
    pub needs: Vec<String>,
    #[serde(default)]
    pub places: Vec<Place>,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Place {
    #[serde(default)]
    pub file: String,
    #[serde(default)]
    pub heading: String,
    /// The file's number when the core knows where it was read from: the chip then opens it. 0: it cannot.
    #[serde(default)]
    pub open: u64,
}

#[derive(Debug, Clone, Default, Deserialize, PartialEq)]
pub struct Record {
    pub id: u64,
    #[serde(default)]
    pub step: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub repaired: bool,
    #[serde(default)]
    pub day: String,
    #[serde(default)]
    pub members: Vec<u64>,
}

impl Record {
    /// A point of its own on the map (a chain is a line through others).
    fn is_point(&self) -> bool {
        self.kind == "proposition" || self.kind == "confusion"
    }
}

// --- the points and the links ------------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    /// A step of a plan (a unit is a step with steps of its own).
    Step,
    /// Something the owner showed they understand.
    Statement,
    /// A wrong idea on record.
    Confusion,
}

/// How a point looks, on top of its group's colour.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Look {
    Bright,
    Dim,
    /// A confusion still open, or a step waiting for a repair: an amber ring.
    Repair,
    /// The step being taught now: it glows.
    Current,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    /// From a step to the step that builds on it.
    Needs,
    /// From a statement to the next one in a chain of reasoning.
    Chain,
    /// A record and its step: no direction.
    Record,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Node {
    /// Its lasting name: the points are made anew with every answer of the core.
    pub id: String,
    pub kind: Kind,
    pub look: Look,
    pub course: usize,
    pub group: usize,
    /// For a record: its step's point.
    pub step: Option<usize>,
    pub label: String,
    /// The step's key (a record's: its step's), for the commands of the side panel.
    pub key: String,
    pub record: u64,
    pub state: String,
    pub day: String,
    pub places: Vec<Place>,
    /// A step of the plan itself, not of one of its units: it stands on the arm.
    pub star: bool,
    /// Where it is in its course's galaxy, and how far along the arm (what goes round a star: as far as that).
    pub place: P3,
    pub along: f64,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Edge {
    /// What comes first (for a record link: the record).
    pub from: usize,
    /// What builds on it (for a record link: its step).
    pub to: usize,
    pub link: Link,
}

/// Points that belong together: a unit, or a whole course whose plan has no units.
#[derive(Debug, Clone, PartialEq)]
pub struct Group {
    pub course: usize,
    pub name: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Chain {
    pub name: String,
    pub course: usize,
    pub group: usize,
    /// Its statements' points, the base first.
    pub nodes: Vec<usize>,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Graph {
    pub courses: Vec<(u64, String)>,
    pub nodes: Vec<Node>,
    pub edges: Vec<Edge>,
    pub groups: Vec<Group>,
    pub chains: Vec<Chain>,
}

/// Levels of a plan: a step with nothing under it is in the first, and every other one is a level
/// after the last step it builds on, so that every arrow points onwards. Within a row the steps
/// stand under the middle of what they build on, which keeps the lines from crossing more than they
/// must. For each key, in the order given: its row, and its place in the row counted from the row's
/// middle (0 is the middle; a row of two has -0.5 and 0.5).
pub fn rows(keys: &[&str], needs: &HashMap<&str, Vec<&str>>) -> Vec<(usize, f64)> {
    let at: HashMap<&str, usize> = keys.iter().enumerate().map(|(n, key)| (*key, n)).collect();
    let under: Vec<Vec<usize>> = keys.iter().map(|key| needs.get(key).map_or(Vec::new(), |list| list.iter().filter_map(|need| at.get(need).copied()).collect())).collect();
    let mut row = vec![0usize; keys.len()];
    for _ in 0..keys.len() {
        // Until nothing moves any more: at most as many rounds as there are steps (a plan has no circles).
        let mut moved = false;
        for n in 0..keys.len() {
            let wanted = under[n].iter().filter(|&&need| need != n).map(|&need| row[need] + 1).max().unwrap_or(0);
            if wanted > row[n] && wanted < keys.len() {
                row[n] = wanted;
                moved = true;
            }
        }
        if !moved {
            break;
        }
    }
    let deepest = row.iter().copied().max().unwrap_or(0);
    let mut lines: Vec<Vec<usize>> = (0..=deepest).map(|line| (0..keys.len()).filter(|&n| row[n] == line).collect()).collect();
    let mut over: Vec<Vec<usize>> = vec![Vec::new(); keys.len()];
    for (n, list) in under.iter().enumerate() {
        for &need in list {
            over[need].push(n);
        }
    }
    let mut place = vec![0.0f64; keys.len()];
    let settle = |line: &Vec<usize>, place: &mut Vec<f64>| {
        for (slot, &n) in line.iter().enumerate() {
            place[n] = slot as f64 - (line.len() as f64 - 1.0) / 2.0;
        }
    };
    lines.iter().for_each(|line| settle(line, &mut place));
    for sweep in 0..6 {
        // Downwards by what each builds on, then upwards by what builds on each, a few times.
        let down = sweep % 2 == 0;
        let order: Vec<usize> = if down { (1..lines.len()).collect() } else { (0..lines.len().saturating_sub(1)).rev().collect() };
        for line in order {
            let middle = |n: usize| {
                let others = if down { &under[n] } else { &over[n] };
                if others.is_empty() { place[n] } else { others.iter().map(|&o| place[o]).sum::<f64>() / others.len() as f64 }
            };
            let mut sorted: Vec<(f64, usize)> = lines[line].iter().map(|&n| (middle(n), n)).collect();
            sorted.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal).then(a.1.cmp(&b.1)));
            lines[line] = sorted.into_iter().map(|(_, n)| n).collect();
            settle(&lines[line], &mut place);
        }
    }
    (0..keys.len()).map(|n| (row[n], place[n])).collect()
}

fn look_of_step(state: &str) -> Look {
    match state {
        "checked" | "known" | "assumed" => Look::Bright,
        "teaching" => Look::Current,
        "to repair" => Look::Repair,
        _ => Look::Dim,
    }
}

impl Graph {
    /// The map of these courses.
    pub fn build(courses: &[Course]) -> Graph {
        let mut graph = Graph::default();
        for (at, course) in courses.iter().enumerate() {
            graph.courses.push((course.id, course.title.clone()));
            let tops: Vec<&Step> = course.steps.iter().filter(|step| step.parent.is_empty()).collect();
            let grouped = course.units || course.steps.iter().any(|step| !step.parent.is_empty());
            // Along the arm by level: what nothing else is needed for comes first, at the rim.
            let keys: Vec<&str> = tops.iter().map(|step| step.key.as_str()).collect();
            let needs: HashMap<&str, Vec<&str>> = tops.iter().map(|step| (step.key.as_str(), step.needs.iter().map(String::as_str).collect())).collect();
            let found = rows(&keys, &needs);
            let mut order: Vec<usize> = (0..tops.len()).collect();
            order.sort_by(|&a, &b| found[a].0.cmp(&found[b].0).then(found[a].1.total_cmp(&found[b].1)).then(a.cmp(&b)));
            let star_of: HashMap<&str, galaxy::Star> = order.iter().zip(galaxy::arm(tops.len())).map(|(&n, star)| (keys[n], star)).collect();
            let kept = |step: &str| course.records.iter().filter(|record| record.step == step && record.is_point()).count();
            let mut group_of: HashMap<&str, usize> = HashMap::new();
            for top in tops.iter().filter(|_| grouped) {
                group_of.insert(top.key.as_str(), graph.groups.len());
                graph.groups.push(Group { course: at, name: top.title.clone() });
            }
            let whole = graph.groups.len();
            if !grouped || tops.is_empty() {
                graph.groups.push(Group { course: at, name: course.title.clone() });
            }
            let mut step_at: HashMap<&str, usize> = HashMap::new();
            let mut round: HashMap<&str, usize> = HashMap::new(); // how many of a unit's own steps have a place already
            for step in &course.steps {
                let top = if step.parent.is_empty() { step.key.as_str() } else { step.parent.as_str() };
                let group = group_of.get(top).copied().unwrap_or(whole.min(graph.groups.len() - 1));
                let star = star_of.get(top).copied().unwrap_or(galaxy::Star { place: (0.0, 0.0, 0.0), along: 1.0 });
                let place = if step.parent.is_empty() {
                    star.place
                } else {
                    let nth = round.entry(top).or_default();
                    *nth += 1;
                    galaxy::orbit(star.place, galaxy::planets_from(kept(top)), 0.0115, *nth - 1, course.steps.iter().filter(|one| one.parent == step.parent).count())
                };
                step_at.insert(step.key.as_str(), graph.nodes.len());
                graph.nodes.push(Node {
                    id: format!("{}:s:{}", course.id, step.key), kind: Kind::Step, look: look_of_step(&step.state), course: at, group, step: None,
                    label: step.title.clone(), key: step.key.clone(), record: 0, state: step.state.clone(), day: step.stamp.clone(), places: step.places.clone(),
                    star: step.parent.is_empty(), place, along: star.along,
                });
            }
            for step in &course.steps {
                let to = step_at[step.key.as_str()];
                for need in &step.needs {
                    if let Some(&from) = step_at.get(need.as_str()) {
                        graph.edges.push(Edge { from, to, link: Link::Needs });
                    }
                }
            }
            let mut moons: HashMap<usize, usize> = HashMap::new();
            let mut record_at: HashMap<u64, usize> = HashMap::new();
            for record in course.records.iter().filter(|record| record.is_point()) {
                let Some(&step) = step_at.get(record.step.as_str()) else { continue };
                let confusion = record.kind == "confusion";
                let nth = moons.entry(step).or_default();
                *nth += 1;
                let (base, gap) = if graph.nodes[step].star { (galaxy::MOONS, 0.007) } else { (0.010, 0.003) };
                let place = galaxy::orbit(graph.nodes[step].place, base, gap, *nth - 1, kept(&record.step));
                record_at.insert(record.id, graph.nodes.len());
                graph.edges.push(Edge { from: graph.nodes.len(), to: step, link: Link::Record });
                graph.nodes.push(Node {
                    id: format!("{}:r:{}", course.id, record.id), kind: if confusion { Kind::Confusion } else { Kind::Statement },
                    look: if confusion && !record.repaired { Look::Repair } else { Look::Bright }, course: at, group: graph.nodes[step].group, step: Some(step),
                    label: record.text.clone(), key: record.step.clone(), record: record.id, state: if confusion && record.repaired { "repaired".to_string() } else { String::new() },
                    day: record.day.clone(), places: Vec::new(), star: false, place, along: graph.nodes[step].along,
                });
            }
            for record in course.records.iter().filter(|record| record.kind == "chain") {
                let nodes: Vec<usize> = record.members.iter().filter_map(|id| record_at.get(id).copied()).collect();
                if nodes.len() < 2 {
                    continue;
                }
                for pair in nodes.windows(2) {
                    graph.edges.push(Edge { from: pair[0], to: pair[1], link: Link::Chain });
                }
                graph.chains.push(Chain { name: record.text.clone(), course: at, group: graph.nodes[nodes[0]].group, nodes });
            }
        }
        graph
    }

    pub fn shown(&self, at: usize, only: Option<usize>) -> bool {
        self.nodes.get(at).is_some_and(|node| only.is_none_or(|course| node.course == course))
    }

    /// The points whose words hold what was typed (case ignored); none for less than two letters.
    pub fn found(&self, typed: &str, only: Option<usize>) -> Vec<usize> {
        let typed = typed.trim().to_lowercase();
        if typed.chars().count() < 2 {
            return Vec::new();
        }
        self.nodes.iter().enumerate().filter(|(at, node)| self.shown(*at, only) && node.label.to_lowercase().contains(&typed)).map(|(at, _)| at).collect()
    }

    /// Whether anything is on record yet: without it the map shows the plan only, dim, and says so.
    pub fn bare(&self) -> bool {
        self.nodes.iter().all(|node| node.kind == Kind::Step && node.look == Look::Dim)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn step(key: &str, parent: &str, state: &str, needs: &[&str]) -> Step {
        Step { key: key.into(), parent: parent.into(), title: key.to_uppercase(), state: state.into(), needs: needs.iter().map(|n| n.to_string()).collect(), ..Step::default() }
    }

    fn record(id: u64, step: &str, kind: &str, members: &[u64]) -> Record {
        Record { id, step: step.into(), kind: kind.into(), text: format!("{kind} {id}"), members: members.to_vec(), ..Record::default() }
    }

    fn course() -> Course {
        Course {
            id: 3, title: "Kerberos".into(), open: true, units: false,
            steps: vec![step("keys", "", "checked", &[]), step("tickets", "", "teaching", &["keys"]), step("exchanges", "", "to repair", &["tickets", "gone"])],
            records: vec![record(1, "keys", "proposition", &[]), record(2, "keys", "proposition", &[]), record(3, "keys", "chain", &[1, 2, 99]),
                          record(4, "tickets", "confusion", &[]), record(5, "nowhere", "proposition", &[]), record(6, "keys", "chain", &[1])],
        }
    }

    #[test]
    fn the_core_s_message_is_read() {
        let part: Part = serde_json::from_str(r#"{"type": "map", "at": 1, "of": 2, "problem": "", "course": {"id": 3, "title": "A", "open": true, "units": false,
            "steps": [{"key": "a", "parent": "", "title": "A", "state": "checked", "stamp": "2026-12-14", "needs": [], "places": [{"file": "f.md", "heading": "H"}]}],
            "records": [{"id": 7, "step": "a", "kind": "chain", "text": "Why", "repaired": false, "day": "2026-12-14", "members": [5, 6]}]}}"#).unwrap();
        let got = part.course.unwrap();
        assert_eq!((part.at, part.of, got.steps[0].places[0].heading.as_str(), got.records[0].members.clone()), (1, 2, "H", vec![5, 6]));
        assert_eq!(serde_json::from_str::<Part>(r#"{"type": "map", "at": 0, "of": 0, "course": null}"#).unwrap().course, None);
    }

    #[test]
    fn steps_records_and_chains_become_points_and_links_with_a_direction() {
        let graph = Graph::build(&[course()]);
        let ids: Vec<&str> = graph.nodes.iter().map(|n| n.id.as_str()).collect();
        assert_eq!(ids, ["3:s:keys", "3:s:tickets", "3:s:exchanges", "3:r:1", "3:r:2", "3:r:4"]); // a record of no step is left out
        assert_eq!(graph.nodes.iter().map(|n| n.look).collect::<Vec<_>>(), [Look::Bright, Look::Current, Look::Repair, Look::Bright, Look::Bright, Look::Repair]);
        let needs: Vec<(usize, usize)> = graph.edges.iter().filter(|e| e.link == Link::Needs).map(|e| (e.from, e.to)).collect();
        assert_eq!(needs, [(0, 1), (1, 2)]); // from the base to what builds on it; a need that is no step is dropped
        let chain: Vec<(usize, usize)> = graph.edges.iter().filter(|e| e.link == Link::Chain).map(|e| (e.from, e.to)).collect();
        assert_eq!((chain, graph.chains.len(), graph.chains[0].nodes.clone()), (vec![(3, 4)], 1, vec![3, 4])); // a chain of one is none
        assert_eq!((graph.groups.len(), graph.groups[0].name.as_str()), (1, "Kerberos")); // no units: the course is the group
        assert!(!graph.bare());
    }

    #[test]
    fn a_course_with_units_has_a_group_for_each_and_the_bare_plan_says_so() {
        let plan = Course { id: 1, units: true, steps: vec![step("a", "", "", &[]), step("b", "", "", &["a"]), step("b.one", "b", "", &[]), step("b.two", "b", "", &["b.one"])], ..Course::default() };
        let graph = Graph::build(&[plan, Course { id: 2, title: "Empty".into(), ..Course::default() }]);
        assert_eq!(graph.groups.iter().map(|g| (g.course, g.name.as_str())).collect::<Vec<_>>(), [(0, "A"), (0, "B"), (1, "Empty")]);
        assert_eq!(graph.nodes.iter().map(|n| n.group).collect::<Vec<_>>(), [0, 1, 1, 1]);
        assert!(graph.bare());
    }

    #[test]
    fn a_plan_is_read_level_by_level() {
        let needs: HashMap<&str, Vec<&str>> = [("a", vec![]), ("b", vec![]), ("c", vec!["a"]), ("d", vec!["b", "c"]), ("e", vec!["a", "gone", "e"]), ("f", vec!["d"])].into_iter().collect();
        let found = rows(&["a", "b", "c", "d", "e", "f"], &needs);
        assert_eq!(found.iter().map(|one| one.0).collect::<Vec<_>>(), [0, 0, 1, 2, 1, 3]); // a row below the lowest it builds on
        assert_eq!((found[0].1 + found[1].1, found[5].1), (0.0, 0.0)); // a row is centred; one alone is in the middle
        assert!(rows(&[], &HashMap::new()).is_empty());
    }

    #[test]
    fn what_comes_first_is_further_out() {
        // Given backwards: the order on the arm is the plan's, not the list's.
        let plan = Course { id: 1, steps: vec![step("d", "", "", &["b", "c"]), step("c", "", "", &["a"]), step("b", "", "", &["a"]), step("a", "", "", &[])], ..Course::default() };
        let graph = Graph::build(&[plan]);
        for edge in &graph.edges {
            assert!(graph.nodes[edge.from].along < graph.nodes[edge.to].along);
        }
        assert!(graph.nodes[3].place.0.hypot(graph.nodes[3].place.2) > 0.9);
    }

    #[test]
    fn what_belongs_to_a_star_goes_round_it() {
        let mut records: Vec<Record> = (0..30).map(|n| record(n, "b", "proposition", &[])).collect();
        records.push(record(50, "b.one", "confusion", &[]));
        let plan = Course { id: 1, units: true, steps: vec![step("a", "", "", &[]), step("b", "", "", &["a"]), step("b.one", "b", "", &[]), step("b.two", "b", "", &[]), step("lost", "nowhere", "", &[])], records, ..Course::default() };
        let graph = Graph::build(&[plan]);
        let far = |a: usize, b: usize| (graph.nodes[a].place.0 - graph.nodes[b].place.0).hypot(graph.nodes[a].place.2 - graph.nodes[b].place.2);
        let at = |id: &str| graph.nodes.iter().position(|node| node.id == id).unwrap();
        let (unit, one) = (at("1:s:b"), at("1:s:b.one"));
        let furthest = (0..30).map(|n| far(unit, at(&format!("1:r:{n}")))).fold(0.0, f64::max);
        assert!(graph.nodes[unit].star && !graph.nodes[one].star && graph.nodes[one].along == graph.nodes[unit].along);
        assert!(furthest < far(unit, one) && far(unit, one) < 0.11); // the records within, the steps outside them
        assert!(far(one, at("1:r:50")) < 0.02 && far(one, at("1:s:b.two")) > 0.03);
    }

    #[test]
    fn a_new_course_moves_none_of_those_there() {
        let other = Course { id: 8, title: "Other".into(), steps: vec![step("x", "", "", &[])], ..Course::default() };
        let (one, two) = (Graph::build(&[course()]), Graph::build(&[course(), other]));
        assert!(one.nodes.iter().zip(&two.nodes).all(|(was, now)| was == now));
        // One course alone: the others are neither shown nor found.
        assert_eq!((two.shown(0, Some(0)), two.shown(0, Some(1)), two.shown(0, None), two.shown(99, None)), (true, false, true, false));
        assert_eq!(two.found("ICK", None), [1]);
        assert_eq!((two.found("x", None), two.found("ticket", Some(1)), two.found("t", None)), (vec![], vec![], vec![]));
    }
}
