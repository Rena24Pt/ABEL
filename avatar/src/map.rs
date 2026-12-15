//! The knowledge map: every course's steps and the records kept about them as points, grouped by
//! unit, with arrows from what comes first to what builds on it.
//!
//! This file is the map's rules and has no window in it: what the core sends, the points and links
//! made from it, where they settle (a force layout stepped a frame at a time until it is still), and
//! the view onto it. The drawing is in `map_view.rs`.

use std::collections::HashMap;

use serde::Deserialize;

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
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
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
    /// Stable between starts: where its place is remembered under.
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
    /// A step that is taught through steps of its own: drawn larger, the middle of its group.
    pub unit: bool,
    /// Where it is pulled to: its unit's place, or (in a plan without units) its own place in the rows.
    pub home: (f64, f64),
    pub x: f64,
    pub y: f64,
    pub vx: f64,
    pub vy: f64,
}

impl Node {
    pub fn radius(&self) -> f64 {
        match (self.kind, self.unit) {
            (Kind::Step, true) => 7.5,
            (Kind::Step, false) => 5.2,
            _ => 2.6,
        }
    }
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
    pub hue: f64,
    /// Where its points are pulled to.
    pub x: f64,
    pub y: f64,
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
    /// How much the layout still moves: 1 at the start, cooling to nothing.
    pub heat: f64,
}

pub type Places = HashMap<String, (f64, f64)>;

/// Under this the layout counts as still, and nothing is worked out any more.
pub const STILL: f64 = 0.02;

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

/// Where each step of a plan stands, from its level and its place in it (see `rows`). It reads
/// like text: what comes first is on the left, each level a column `across` to the right of the one
/// before, its steps `down` apart one under the other; every other column stands half a step lower,
/// so that names side by side do not run into each other. How tall a column may be (a longer level
/// is broken into columns of its own) and into how many bands the columns wrap, one under the
/// other, is chosen so that the whole is about as wide to its height as a window is: a plan fills
/// the map instead of a strip of it.
pub fn spots(found: &[(usize, f64)], across: f64, down: f64) -> Vec<(f64, f64)> {
    const SHAPE: f64 = 1.7;
    let deepest = found.iter().map(|one| one.0).max().unwrap_or(0);
    let levels: Vec<Vec<usize>> = (0..=deepest)
        .map(|level| {
            let mut here: Vec<usize> = (0..found.len()).filter(|&n| found[n].0 == level).collect();
            here.sort_by(|&a, &b| found[a].1.partial_cmp(&found[b].1).unwrap_or(std::cmp::Ordering::Equal).then(a.cmp(&b)));
            here
        })
        .filter(|here| !here.is_empty())
        .collect();
    let columns_of = |most: usize| -> Vec<Vec<usize>> {
        levels.iter().flat_map(|here| {
            let parts = here.len().div_ceil(most);
            here.chunks(here.len().div_ceil(parts)).map(<[usize]>::to_vec).collect::<Vec<_>>()
        }).collect()
    };
    let band_high = |tallest: usize| (tallest as f64 + 0.5) * down + down * 0.9;
    let mut best: Option<(f64, usize, usize)> = None;
    for most in 2..=10usize {
        let columns = columns_of(most);
        for bands in 1..=6usize {
            let each = columns.len().div_ceil(bands);
            let high: f64 = columns.chunks(each.max(1)).map(|band| band_high(band.iter().map(Vec::len).max().unwrap_or(1))).sum();
            let off = ((each as f64 * across) / high / SHAPE).ln().abs() + bands as f64 * 0.02; // of two as good, the one with fewer bands
            if best.is_none_or(|(least, _, _)| off < least - 1e-9) {
                best = Some((off, most, bands));
            }
        }
    }
    let mut spot = vec![(0.0, 0.0); found.len()];
    let Some((_, most, bands)) = best else { return spot };
    let columns = columns_of(most);
    let each = columns.len().div_ceil(bands).max(1);
    let mut y = 0.0;
    for band in columns.chunks(each) {
        let tallest = band.iter().map(Vec::len).max().unwrap_or(1);
        let middle = y + (tallest as f64 - 1.0) * down / 2.0;
        for (nth, column) in band.iter().enumerate() {
            let x = (nth as f64 - (band.len() as f64 - 1.0) / 2.0) * across;
            let lower = if nth % 2 == 1 { down * 0.5 } else { 0.0 };
            for (place, &n) in column.iter().enumerate() {
                spot[n] = (x, middle + (place as f64 - (column.len() as f64 - 1.0) / 2.0) * down + lower);
            }
        }
        y += band_high(tallest);
    }
    spot
}

fn look_of_step(state: &str) -> Look {
    match state {
        "checked" | "known" | "assumed" => Look::Bright,
        "teaching" => Look::Current,
        "to repair" => Look::Repair,
        _ => Look::Dim,
    }
}

/// A number between 0 and 1 from a whole number: the same every time, so a map starts the same way.
fn scatter(seed: u64) -> f64 {
    let mut x = seed.wrapping_mul(0x9E37_79B9_7F4A_7C15).wrapping_add(0xD1B5_4A32_D192_ED03);
    x ^= x >> 31;
    x = x.wrapping_mul(0xBF58_476D_1CE4_E5B9);
    x ^= x >> 29;
    (x % 10_000) as f64 / 10_000.0
}

impl Graph {
    /// The map of these courses. A point whose place is remembered starts there; the others start
    /// near their group, and the layout is warm only when some had no place.
    pub fn build(courses: &[Course], remembered: &Places) -> Graph {
        let mut graph = Graph::default();
        // Each course's plan in rows, the basics on top; the courses stand side by side.
        struct Laid<'a> {
            grouped: bool,
            tops: Vec<&'a Step>,
            spot: Vec<(f64, f64)>,
            wide: f64,
            high: f64,
        }
        let laid: Vec<Laid> = courses.iter().map(|course| {
            let tops: Vec<&Step> = course.steps.iter().filter(|step| step.parent.is_empty()).collect();
            let grouped = course.units || course.steps.iter().any(|step| !step.parent.is_empty());
            let keys: Vec<&str> = tops.iter().map(|step| step.key.as_str()).collect();
            let needs: HashMap<&str, Vec<&str>> = tops.iter().map(|step| (step.key.as_str(), step.needs.iter().map(String::as_str).collect())).collect();
            // A unit needs room for its own steps and records; a plain step only for its records.
            let (across, down) = if grouped { (300.0, 230.0) } else { (150.0, 110.0) };
            let found = rows(&keys, &needs);
            let spot = spots(&found, across, down);
            let wide = spot.iter().map(|s| s.0.abs()).fold(0.0, f64::max) * 2.0 + across;
            let top = spot.iter().map(|s| s.1).fold(f64::MAX, f64::min).min(0.0);
            let high = spot.iter().map(|s| s.1).fold(0.0, f64::max) - top + down;
            Laid { grouped, tops, spot, wide: wide.max(360.0), high: high.max(300.0) }
        }).collect();
        let all_wide: f64 = laid.iter().map(|one| one.wide).sum::<f64>() + 260.0 * laid.len().saturating_sub(1) as f64;
        let mut left = -all_wide / 2.0;
        for (at, course) in courses.iter().enumerate() {
            graph.courses.push((course.id, course.title.clone()));
            let one = &laid[at];
            let (cx, cy) = (left + one.wide / 2.0, -one.high / 2.0);
            left += one.wide + 260.0;
            let (tops, grouped) = (&one.tops, one.grouped);
            let mut group_of: HashMap<&str, usize> = HashMap::new();
            let mut home_of: HashMap<&str, (f64, f64)> = HashMap::new();
            for (n, top) in tops.iter().enumerate() {
                let home = (cx + one.spot[n].0, cy + one.spot[n].1);
                home_of.insert(top.key.as_str(), home);
                if grouped {
                    group_of.insert(top.key.as_str(), graph.groups.len());
                    graph.groups.push(Group { course: at, name: top.title.clone(), hue: (at as f64 * 97.0 + n as f64 * 137.5) % 360.0, x: home.0, y: home.1 });
                }
            }
            let whole = graph.groups.len();
            if !grouped || tops.is_empty() {
                graph.groups.push(Group { course: at, name: course.title.clone(), hue: (at as f64 * 97.0 + 30.0) % 360.0, x: cx, y: cy + one.high / 2.0 });
            }
            let mut step_at: HashMap<&str, usize> = HashMap::new();
            for step in &course.steps {
                let top = if step.parent.is_empty() { step.key.as_str() } else { step.parent.as_str() };
                let group = group_of.get(top).copied().unwrap_or(whole.min(graph.groups.len() - 1));
                step_at.insert(step.key.as_str(), graph.nodes.len());
                graph.nodes.push(Node {
                    id: format!("{}:s:{}", course.id, step.key), kind: Kind::Step, look: look_of_step(&step.state), course: at, group, step: None,
                    label: step.title.clone(), key: step.key.clone(), record: 0, state: step.state.clone(), day: step.stamp.clone(), places: step.places.clone(),
                    unit: grouped && step.parent.is_empty(), home: home_of.get(top).copied().unwrap_or((graph.groups[group].x, graph.groups[group].y)), x: 0.0, y: 0.0, vx: 0.0, vy: 0.0,
                });
            }
            for step in &course.steps {
                let to = step_at[step.key.as_str()];
                for need in &step.needs {
                    if let Some(&from) = step_at.get(need.as_str()) {
                        graph.edges.push(Edge { from, to, link: Link::Needs });
                    }
                }
                // A unit is the base of its own steps' group: its first step hangs on it.
                if !step.parent.is_empty() && step.needs.iter().all(|need| !step_at.contains_key(need.as_str()) || course.steps.iter().any(|s| &s.key == need && s.parent != step.parent)) {
                    if let Some(&unit) = step_at.get(step.parent.as_str()) {
                        graph.edges.push(Edge { from: unit, to, link: Link::Record });
                    }
                }
            }
            let mut record_at: HashMap<u64, usize> = HashMap::new();
            for record in course.records.iter().filter(|record| record.kind == "proposition" || record.kind == "confusion") {
                let Some(&step) = step_at.get(record.step.as_str()) else { continue };
                let confusion = record.kind == "confusion";
                record_at.insert(record.id, graph.nodes.len());
                graph.edges.push(Edge { from: graph.nodes.len(), to: step, link: Link::Record });
                graph.nodes.push(Node {
                    id: format!("{}:r:{}", course.id, record.id), kind: if confusion { Kind::Confusion } else { Kind::Statement },
                    look: if confusion && !record.repaired { Look::Repair } else { Look::Bright }, course: at, group: graph.nodes[step].group, step: Some(step),
                    label: record.text.clone(), key: record.step.clone(), record: record.id, state: if confusion && record.repaired { "repaired".to_string() } else { String::new() },
                    day: record.day.clone(), places: Vec::new(), unit: false, home: graph.nodes[step].home, x: 0.0, y: 0.0, vx: 0.0, vy: 0.0,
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
        let mut new = 0;
        for at in 0..graph.nodes.len() {
            if let Some(&(x, y)) = remembered.get(&graph.nodes[at].id) {
                (graph.nodes[at].x, graph.nodes[at].y) = (x, y);
                continue;
            }
            new += 1;
            // Beside its step when that has a place, else somewhere in its group.
            let (near_x, near_y, reach) = match graph.nodes[at].step {
                Some(step) if remembered.contains_key(&graph.nodes[step].id) => (graph.nodes[step].x, graph.nodes[step].y, 26.0),
                _ => (graph.nodes[at].home.0, graph.nodes[at].home.1, if graph.nodes[at].kind == Kind::Step && graph.nodes[at].key.contains('.') { 110.0 } else { 60.0 }),
            };
            graph.nodes[at].x = near_x + (scatter(at as u64 * 2 + 1) - 0.5) * reach;
            graph.nodes[at].y = near_y + (scatter(at as u64 * 2 + 2) - 0.5) * reach;
        }
        graph.heat = if new == 0 { 0.0 } else if new == graph.nodes.len() { 1.0 } else { 0.35 };
        graph
    }

    pub fn still(&self) -> bool {
        self.heat <= STILL
    }

    /// Warm it up again (a point was dragged, a course was chosen).
    pub fn wake(&mut self, heat: f64) {
        self.heat = self.heat.max(heat);
    }

    fn shown(&self, node: &Node, only: Option<usize>) -> bool {
        only.is_none_or(|course| node.course == course)
    }

    /// One step of the layout: points push each other apart (only near ones are looked at, through
    /// a grid), links pull like springs, and each point is pulled towards its group. `held` is the
    /// point under the pointer's drag: it stays where it was put.
    pub fn tick(&mut self, only: Option<usize>, held: Option<usize>) {
        const CELL: f64 = 70.0;
        let mut grid: HashMap<(i32, i32), Vec<u32>> = HashMap::new();
        for (at, node) in self.nodes.iter().enumerate() {
            if self.shown(node, only) {
                grid.entry(((node.x / CELL).floor() as i32, (node.y / CELL).floor() as i32)).or_default().push(at as u32);
            }
        }
        for at in 0..self.nodes.len() {
            if !self.shown(&self.nodes[at], only) {
                continue;
            }
            let (x, y, step) = (self.nodes[at].x, self.nodes[at].y, self.nodes[at].kind == Kind::Step);
            let (gx, gy) = ((x / CELL).floor() as i32, (y / CELL).floor() as i32);
            let (mut fx, mut fy) = (0.0, 0.0);
            for dx in -1..=1 {
                for dy in -1..=1 {
                    let Some(near) = grid.get(&(gx + dx, gy + dy)) else { continue };
                    for &other in near {
                        let other = other as usize;
                        if other == at {
                            continue;
                        }
                        let (ex, ey) = (x - self.nodes[other].x, y - self.nodes[other].y);
                        let far = ex * ex + ey * ey + 0.01;
                        if far > CELL * CELL {
                            continue;
                        }
                        let push = if step && self.nodes[other].kind == Kind::Step { 260.0 } else { 70.0 } / far;
                        fx += ex * push;
                        fy += ey * push;
                    }
                }
            }
            // Towards its own place: this is what keeps the rows in rows, whatever the links pull at.
            let home = self.nodes[at].home;
            let pull = if step { 0.03 } else { 0.004 };
            self.nodes[at].vx += fx + (home.0 - x) * pull;
            self.nodes[at].vy += fy + (home.1 - y) * pull;
        }
        for edge in 0..self.edges.len() {
            let Edge { from, to, link } = self.edges[edge];
            if !self.shown(&self.nodes[from], only) || !self.shown(&self.nodes[to], only) {
                continue;
            }
            let (length, strength) = match link {
                Link::Record => (20.0, 0.09),
                Link::Chain => (24.0, 0.05),
                Link::Needs => (58.0, 0.05),
            };
            // Two steps that each have a place of their own are held there: the line between them only shows the order.
            if link == Link::Needs && self.nodes[from].home != self.nodes[to].home {
                continue;
            }
            let (ex, ey) = (self.nodes[to].x - self.nodes[from].x, self.nodes[to].y - self.nodes[from].y);
            let far = (ex * ex + ey * ey).sqrt() + 0.01;
            let pull = (far - length) / far * strength;
            self.nodes[from].vx += ex * pull;
            self.nodes[from].vy += ey * pull;
            self.nodes[to].vx -= ex * pull;
            self.nodes[to].vy -= ey * pull;
        }
        for (at, node) in self.nodes.iter_mut().enumerate() {
            if Some(at) == held {
                (node.vx, node.vy) = (0.0, 0.0);
                continue;
            }
            node.vx *= 0.62;
            node.vy *= 0.62;
            // Never a jump: a point moves a little at a time, however hard it is pushed.
            let speed = (node.vx * node.vx + node.vy * node.vy).sqrt();
            let slow = if speed > 40.0 { 40.0 / speed } else { 1.0 };
            node.x += node.vx * slow * self.heat;
            node.y += node.vy * slow * self.heat;
        }
        self.heat *= 0.985;
    }

    /// The corners of what is shown (or of these points only): left, top, right, bottom.
    pub fn bounds(&self, only: Option<usize>, these: Option<&[usize]>) -> Option<(f64, f64, f64, f64)> {
        let mut found: Option<(f64, f64, f64, f64)> = None;
        for (at, node) in self.nodes.iter().enumerate() {
            if !self.shown(node, only) || these.is_some_and(|these| !these.contains(&at)) {
                continue;
            }
            found = Some(match found {
                None => (node.x, node.y, node.x, node.y),
                Some((l, t, r, b)) => (l.min(node.x), t.min(node.y), r.max(node.x), b.max(node.y)),
            });
        }
        found
    }

    /// The point at this place of the map, within `reach`: the nearest one.
    pub fn at(&self, x: f64, y: f64, reach: f64, only: Option<usize>) -> Option<usize> {
        let mut best: Option<(usize, f64)> = None;
        for (at, node) in self.nodes.iter().enumerate() {
            if !self.shown(node, only) {
                continue;
            }
            let far = (node.x - x).powi(2) + (node.y - y).powi(2);
            if far <= reach * reach && best.is_none_or(|(_, least)| far < least) {
                best = Some((at, far));
            }
        }
        best.map(|(at, _)| at)
    }

    /// The points whose words hold what was typed (case ignored); none for less than two letters.
    pub fn found(&self, typed: &str, only: Option<usize>) -> Vec<usize> {
        let typed = typed.trim().to_lowercase();
        if typed.chars().count() < 2 {
            return Vec::new();
        }
        self.nodes.iter().enumerate().filter(|(_, node)| self.shown(node, only) && node.label.to_lowercase().contains(&typed)).map(|(at, _)| at).collect()
    }

    /// Where each point is: remembered, so that the map opens as it was left.
    pub fn places(&self) -> Places {
        self.nodes.iter().map(|node| (node.id.clone(), ((node.x * 10.0).round() / 10.0, (node.y * 10.0).round() / 10.0))).collect()
    }

    /// The middle of a group's points and how far they reach from it: where its glow goes.
    pub fn glow(&self, group: usize, only: Option<usize>) -> Option<(f64, f64, f64)> {
        let mine: Vec<&Node> = self.nodes.iter().filter(|node| node.group == group && self.shown(node, only)).collect();
        if mine.is_empty() {
            return None;
        }
        let (x, y) = (mine.iter().map(|n| n.x).sum::<f64>() / mine.len() as f64, mine.iter().map(|n| n.y).sum::<f64>() / mine.len() as f64);
        let reach = mine.iter().map(|n| ((n.x - x).powi(2) + (n.y - y).powi(2)).sqrt()).fold(0.0, f64::max);
        Some((x, y, reach))
    }

    /// Whether anything is on record yet: without it the map shows the plan only, dim, and says so.
    pub fn bare(&self) -> bool {
        self.nodes.iter().all(|node| node.kind == Kind::Step && node.look == Look::Dim)
    }
}

// --- the view onto it ---------------------------------------------------------------------------------------------

/// Which part of the map is on screen: a map place (x, y) is drawn at (x * k + self.x, y * k + self.y).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct View {
    pub x: f64,
    pub y: f64,
    pub k: f64,
}

pub const ZOOM: (f64, f64) = (0.12, 6.0);

impl Default for View {
    fn default() -> View {
        View { x: 0.0, y: 0.0, k: 0.5 }
    }
}

impl View {
    /// The view that shows these corners whole in a window of this size, no closer than `closest`.
    pub fn fit(bounds: (f64, f64, f64, f64), width: f64, height: f64, closest: f64) -> View {
        let (l, t, r, b) = bounds;
        let k = (width / (r - l + 260.0)).min(height / (b - t + 260.0)).clamp(ZOOM.0, closest);
        View { k, x: width / 2.0 - (l + r) / 2.0 * k, y: height / 2.0 - (t + b) / 2.0 * k }
    }

    /// Nearer or further, with the place under the pointer staying under it.
    pub fn zoomed(self, factor: f64, at_x: f64, at_y: f64) -> View {
        let k = (self.k * factor).clamp(ZOOM.0, ZOOM.1);
        View { k, x: at_x - (at_x - self.x) * k / self.k, y: at_y - (at_y - self.y) * k / self.k }
    }

    /// The map place under a place of the window.
    pub fn place(self, x: f64, y: f64) -> (f64, f64) {
        ((x - self.x) / self.k, (y - self.y) / self.k)
    }

    /// A step of the way from here to there (0 = here, 1 = there), easing out.
    pub fn towards(self, there: View, part: f64) -> View {
        let ease = 1.0 - (1.0 - part.clamp(0.0, 1.0)).powi(3);
        View { x: self.x + (there.x - self.x) * ease, y: self.y + (there.y - self.y) * ease, k: self.k + (there.k - self.k) * ease }
    }
}

/// Which words are written at this zoom: a group's name always, a step's from the middle on, a
/// record's only close up. A point under the pointer, chosen, found or lit always has its words.
pub fn labelled(kind: Kind, zoom: f64) -> bool {
    match kind {
        Kind::Step => zoom > 1.15,
        _ => zoom > 2.6,
    }
}

/// A colour of the group's hue as red, green and blue (0 to 1).
pub fn hsl(hue: f64, saturation: f64, light: f64) -> (f64, f64, f64) {
    let c = (1.0 - (2.0 * light - 1.0).abs()) * saturation;
    let h = (hue.rem_euclid(360.0)) / 60.0;
    let x = c * (1.0 - (h % 2.0 - 1.0).abs());
    let (r, g, b) = match h as u32 {
        0 => (c, x, 0.0),
        1 => (x, c, 0.0),
        2 => (0.0, c, x),
        3 => (0.0, x, c),
        4 => (x, 0.0, c),
        _ => (c, 0.0, x),
    };
    let m = light - c / 2.0;
    (r + m, g + m, b + m)
}

/// The two back corners of an arrowhead whose tip is `back` short of the end of the line from
/// (x1, y1) to (x2, y2): the tip, then the corners. None for a line too short to carry one.
pub fn arrow(x1: f64, y1: f64, x2: f64, y2: f64, back: f64, size: f64) -> Option<[(f64, f64); 3]> {
    let (dx, dy) = (x2 - x1, y2 - y1);
    let far = (dx * dx + dy * dy).sqrt();
    if far < back + size * 1.5 {
        return None;
    }
    let (ux, uy) = (dx / far, dy / far);
    let (tx, ty) = (x2 - ux * back, y2 - uy * back);
    let (bx, by) = (tx - ux * size, ty - uy * size);
    Some([(tx, ty), (bx - uy * size * 0.5, by + ux * size * 0.5), (bx + uy * size * 0.5, by - ux * size * 0.5)])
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
        let graph = Graph::build(&[course()], &Places::new());
        let ids: Vec<&str> = graph.nodes.iter().map(|n| n.id.as_str()).collect();
        assert_eq!(ids, ["3:s:keys", "3:s:tickets", "3:s:exchanges", "3:r:1", "3:r:2", "3:r:4"]); // a record of no step is left out
        assert_eq!(graph.nodes.iter().map(|n| n.look).collect::<Vec<_>>(), [Look::Bright, Look::Current, Look::Repair, Look::Bright, Look::Bright, Look::Repair]);
        let needs: Vec<(usize, usize)> = graph.edges.iter().filter(|e| e.link == Link::Needs).map(|e| (e.from, e.to)).collect();
        assert_eq!(needs, [(0, 1), (1, 2)]); // from the base to what builds on it; a need that is no step is dropped
        let chain: Vec<(usize, usize)> = graph.edges.iter().filter(|e| e.link == Link::Chain).map(|e| (e.from, e.to)).collect();
        assert_eq!((chain, graph.chains.len(), graph.chains[0].nodes.clone()), (vec![(3, 4)], 1, vec![3, 4])); // a chain of one is none
        assert_eq!((graph.groups.len(), graph.groups[0].name.as_str(), graph.heat), (1, "Kerberos", 1.0)); // no units: the course is the group
        assert!(!graph.bare());
    }

    #[test]
    fn a_course_with_units_has_a_group_for_each_and_the_bare_plan_says_so() {
        let plan = Course { id: 1, units: true, steps: vec![step("a", "", "", &[]), step("b", "", "", &["a"]), step("b.one", "b", "", &[]), step("b.two", "b", "", &["b.one"])], ..Course::default() };
        let graph = Graph::build(&[plan, Course { id: 2, title: "Empty".into(), ..Course::default() }], &Places::new());
        assert_eq!(graph.groups.iter().map(|g| (g.course, g.name.as_str())).collect::<Vec<_>>(), [(0, "A"), (0, "B"), (1, "Empty")]);
        assert_eq!(graph.nodes.iter().map(|n| n.group).collect::<Vec<_>>(), [0, 1, 1, 1]);
        assert!(graph.edges.contains(&Edge { from: 1, to: 2, link: Link::Record })); // the unit holds its first step
        assert!(graph.bare());
    }

    #[test]
    fn a_plan_stands_in_rows_with_every_arrow_pointing_down() {
        let needs: HashMap<&str, Vec<&str>> = [("a", vec![]), ("b", vec![]), ("c", vec!["a"]), ("d", vec!["b", "c"]), ("e", vec!["a", "gone", "e"]), ("f", vec!["d"])].into_iter().collect();
        let found = rows(&["a", "b", "c", "d", "e", "f"], &needs);
        assert_eq!(found.iter().map(|one| one.0).collect::<Vec<_>>(), [0, 0, 1, 2, 1, 3]); // a row below the lowest it builds on
        assert_eq!((found[0].1 + found[1].1, found[5].1), (0.0, 0.0)); // a row is centred; one alone is in the middle
        let plan = Course { id: 1, units: true, steps: vec![step("a", "", "", &[]), step("b", "", "", &["a"]), step("c", "", "", &["a"]), step("d", "", "", &["b", "c"])], ..Course::default() };
        let graph = Graph::build(&[plan], &Places::new());
        for edge in graph.edges.iter().filter(|edge| edge.link == Link::Needs) {
            assert!(graph.nodes[edge.from].home.0 < graph.nodes[edge.to].home.0, "{edge:?}"); // what comes first is on the left
        }
        assert!(graph.nodes[1].home.0 == graph.nodes[2].home.0 && graph.nodes[1].home.1 < graph.nodes[2].home.1); // one level: one under the other
        // A long level is broken into columns, and the next level is to the right of all of them; no two share a place.
        let wide: Vec<(usize, f64)> = (0..14).map(|n| (0, n as f64 - 6.5)).chain([(1, 0.0)]).collect();
        let found = spots(&wide, 100.0, 100.0);
        let columns: std::collections::BTreeSet<i64> = found[..14].iter().map(|one| one.0.round() as i64).collect();
        assert!(columns.len() >= 2 && found[..14].iter().all(|one| one.0 < found[14].0), "{found:?}");
        assert!((0..15).all(|a| (a + 1..15).all(|b| found[a] != found[b])));
        // A plan that is one long line wraps into bands, like text, in place of a strip.
        let line: Vec<(usize, f64)> = (0..12).map(|n| (n, 0.0)).collect();
        let found = spots(&line, 100.0, 100.0);
        assert!(found[0].0 < found[1].0 && found[11].1 > found[0].1 + 150.0 && found[6].0 == found[0].0, "{found:?}"); // the second band starts under the first
        assert!(graph.nodes[0].unit && graph.nodes[0].radius() > 5.2);
        assert!(rows(&[], &HashMap::new()).is_empty());
    }

    #[test]
    fn the_layout_cools_to_a_standstill_and_keeps_points_apart() {
        let mut graph = Graph::build(&[course()], &Places::new());
        let mut steps = 0;
        while !graph.still() && steps < 2000 {
            graph.tick(None, None);
            steps += 1;
        }
        assert!(graph.still() && steps < 400, "{steps}");
        for a in 0..graph.nodes.len() {
            for b in a + 1..graph.nodes.len() {
                let far = ((graph.nodes[a].x - graph.nodes[b].x).powi(2) + (graph.nodes[a].y - graph.nodes[b].y).powi(2)).sqrt();
                assert!(far > 3.0 && far < 600.0, "{a} {b} {far}");
            }
        }
        let before = graph.places();
        graph.tick(None, None); // still: nothing moves any more to speak of
        assert!(graph.nodes.iter().all(|n| (before[&n.id].0 - n.x).abs() < 0.5));
        graph.wake(0.3);
        assert!(!graph.still());
    }

    #[test]
    fn a_remembered_map_opens_where_it_was_and_only_new_points_move() {
        let mut first = Graph::build(&[course()], &Places::new());
        for _ in 0..300 {
            first.tick(None, None);
        }
        let places = first.places();
        let again = Graph::build(&[course()], &places);
        assert!(again.still() && again.nodes.iter().all(|n| (places[&n.id].0 - n.x).abs() < 0.06));
        let mut more = course();
        more.records.push(record(9, "tickets", "proposition", &[]));
        let grown = Graph::build(&[more], &places);
        let (new, its_step) = (grown.nodes.last().unwrap(), &grown.nodes[1]);
        assert!(!grown.still() && grown.heat < 1.0);
        assert!((new.x - its_step.x).abs() <= 13.0 && (new.y - its_step.y).abs() <= 13.0); // it starts beside its step
    }

    #[test]
    fn a_held_point_stays_put_and_one_course_can_be_shown_alone() {
        let mut graph = Graph::build(&[course(), Course { id: 8, title: "Other".into(), steps: vec![step("x", "", "", &[])], ..Course::default() }], &Places::new());
        (graph.nodes[0].x, graph.nodes[0].y) = (500.0, 500.0);
        let other = graph.nodes.len() - 1;
        let was = (graph.nodes[other].x, graph.nodes[other].y);
        graph.tick(Some(0), Some(0));
        assert_eq!((graph.nodes[0].x, graph.nodes[0].y, graph.nodes[other].x, graph.nodes[other].y), (500.0, 500.0, was.0, was.1));
        assert_eq!(graph.at(500.0, 500.0, 5.0, Some(0)), Some(0));
        assert_eq!(graph.at(was.0, was.1, 5.0, Some(0)), None); // the other course's point is not there to be clicked
        assert_eq!(graph.found("ICK", None), [1]);
        assert_eq!((graph.found("x", None), graph.found("ticket", Some(1))), (vec![], vec![]));
        assert_eq!(graph.bounds(Some(1), None), Some((was.0, was.1, was.0, was.1)));
    }

    #[test]
    fn the_view_fits_zooms_about_the_pointer_and_eases() {
        let view = View::fit((-100.0, -50.0, 300.0, 150.0), 1000.0, 600.0, 3.2);
        assert!((view.k - 1.3043).abs() < 0.001);
        let (x, y) = view.place(500.0, 300.0);
        assert!((x - 100.0).abs() < 0.01 && (y - 50.0).abs() < 0.01); // the middle of the corners is the middle of the window
        assert_eq!(View::fit((0.0, 0.0, 1.0, 1.0), 1000.0, 600.0, 1.9).k, 1.9); // never closer than asked
        let near = view.zoomed(1.15, 200.0, 100.0);
        let (before, after) = (view.place(200.0, 100.0), near.place(200.0, 100.0));
        assert!((before.0 - after.0).abs() < 1e-9 && (before.1 - after.1).abs() < 1e-9 && near.k > view.k);
        assert_eq!(view.zoomed(1000.0, 0.0, 0.0).k, ZOOM.1);
        let there = View { x: 10.0, y: 20.0, k: 2.0 };
        assert_eq!((view.towards(there, 0.0), view.towards(there, 1.0)), (view, there));
        assert!(labelled(Kind::Step, 1.2) && !labelled(Kind::Step, 1.0) && !labelled(Kind::Statement, 1.2) && labelled(Kind::Confusion, 3.0));
    }

    #[test]
    fn an_arrow_points_at_what_builds_on_the_base_and_short_lines_carry_none() {
        let [tip, left, right] = arrow(0.0, 0.0, 100.0, 0.0, 6.0, 8.0).unwrap();
        assert_eq!((tip, left, right), ((94.0, 0.0), (86.0, 4.0), (86.0, -4.0)));
        assert_eq!(arrow(0.0, 0.0, 10.0, 0.0, 6.0, 8.0), None);
        let (r, g, b) = hsl(120.0, 1.0, 0.5);
        assert!(r.abs() < 1e-9 && (g - 1.0).abs() < 1e-9 && b.abs() < 1e-9);
    }
}
