//! Where a plan's lines run, as on an underground map: a column for how far along each objective is, a line for each
//! chain of objectives that build on each other, and the rows chosen so that tracks cross and meet as little as
//! possible. No window code: `lines_view.rs` draws it.

use std::collections::HashMap;

use crate::plan::Objective;

#[derive(Debug, Clone, PartialEq, Default)]
pub struct Laid {
    /// For each objective: its column, and its row (0 is the middle).
    pub stations: Vec<(usize, i32)>,
    /// For each objective: the line it is on.
    pub line_of: Vec<usize>,
    pub tracks: Vec<Track>,
    /// The column of the goal, in row 0.
    pub goal: usize,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Track {
    pub from: usize,
    /// None: the goal.
    pub to: Option<usize>,
    pub line: usize,
    /// It changes rows at once; else just before its end.
    pub early: bool,
}

/// What each objective needs, as places in the list. One with parts stands after its parts, as if it needed them, and
/// its parts need what it needs.
pub fn needs_of(objectives: &[Objective]) -> Vec<Vec<usize>> {
    let place: HashMap<&str, usize> = objectives.iter().enumerate().map(|(n, o)| (o.key.as_str(), n)).collect();
    let keys = |o: &Objective| o.needs.iter().filter_map(|key| place.get(key.as_str()).copied()).collect::<Vec<_>>();
    objectives
        .iter()
        .enumerate()
        .map(|(n, o)| {
            let mut needs = keys(o);
            if let Some(whole) = place.get(o.parent.as_str()) {
                needs.extend(keys(&objectives[*whole]));
            }
            needs.extend(objectives.iter().enumerate().filter(|(_, part)| part.parent == o.key).map(|(m, _)| m));
            let mut seen = Vec::new();
            needs.retain(|&m| m != n && !seen.contains(&m) && {
                seen.push(m);
                true
            });
            needs
        })
        .collect()
}

/// Needs before what needs them (a loop, which the core never sends, ends where it closes).
/// The needs without those that cannot be drawn: on a missing objective, or closing a loop (the core refuses both, but a
/// panic in the window would take it down).
fn untangled(needs: &[Vec<usize>]) -> Vec<Vec<usize>> {
    fn visit(v: usize, needs: &mut [Vec<usize>], state: &mut [u8]) {
        state[v] = 1; // on the way
        for u in std::mem::take(&mut needs[v]) {
            if u < state.len() && state[u] != 1 {
                if state[u] == 0 {
                    visit(u, needs, state);
                }
                needs[v].push(u);
            }
        }
        state[v] = 2;
    }
    let mut needs = needs.to_vec();
    let mut state = vec![0u8; needs.len()];
    for v in 0..needs.len() {
        if state[v] == 0 {
            visit(v, &mut needs, &mut state);
        }
    }
    needs
}

fn order(needs: &[Vec<usize>]) -> Vec<usize> {
    fn visit(v: usize, needs: &[Vec<usize>], seen: &mut [bool], out: &mut Vec<usize>) {
        if seen[v] {
            return;
        }
        seen[v] = true;
        let mut own = needs[v].clone();
        own.sort_unstable();
        for u in own {
            visit(u, needs, seen, out);
        }
        out.push(v);
    }
    let (mut seen, mut out) = (vec![false; needs.len()], Vec::new());
    for v in 0..needs.len() {
        visit(v, needs, &mut seen, &mut out);
    }
    out
}

/// Each need that another need already implies is dropped.
fn reduce(needs: &[Vec<usize>], order: &[usize]) -> Vec<Vec<usize>> {
    let n = needs.len();
    let mut behind = vec![vec![false; n]; n];
    for &v in order {
        for &u in &needs[v] {
            behind[v][u] = true;
            for w in 0..n {
                if behind[u][w] {
                    behind[v][w] = true;
                }
            }
        }
    }
    needs.iter().map(|own| own.iter().copied().filter(|&u| !own.iter().any(|&w| w != u && behind[w][u])).collect()).collect()
}

struct Layout<'a> {
    col: &'a [usize],
    lanes: &'a [Vec<usize>],
    lane: &'a [usize],
    /// Tracks between lines, and from each end to the goal (None).
    links: &'a [(usize, Option<usize>)],
    goal: usize,
}

impl Layout<'_> {
    fn ends(&self, (u, v): (usize, Option<usize>), row: &[i32]) -> (usize, i32, usize, i32) {
        (self.col[u], row[self.lane[u]], v.map_or(self.goal, |v| self.col[v]), v.map_or(0, |v| row[self.lane[v]]))
    }

    /// What a reader would trip over, and whether each link changes rows at once. `grid` is scratch, kept between tries.
    fn cost(&self, row: &[i32], grid: &mut Grid) -> (f64, Vec<bool>) {
        grid.clear();
        for (l, stations) in self.lanes.iter().enumerate() {
            for &v in stations {
                let cell = grid.cell(self.col[v], row[l]);
                grid.stations[cell] += 1;
                grid.lanes[cell] |= Grid::bit(l);
            }
        }
        let mut bad = 200.0 * grid.stations.iter().map(|&many| many.saturating_sub(1) as usize).sum::<usize>() as f64;
        if grid.stations[grid.cell(self.goal, 0)] > 0 {
            bad += 200.0;
        }
        for (l, stations) in self.lanes.iter().enumerate() {
            for c in self.col[stations[0]]..self.col[*stations.last().unwrap()] {
                let cell = grid.cell(c, row[l]);
                grid.along[cell] = l as i16; // the stretch from this column to the next
            }
            for pair in stations.windows(2) {
                for c in self.col[pair[0]] + 1..self.col[pair[1]] {
                    let cell = grid.cell(c, row[l]);
                    if grid.stations[cell] > 0 && grid.lanes[cell] & Grid::bit(l) == 0 {
                        bad += 80.0; // a station on a line that is not its own
                    }
                }
            }
        }
        let (mut climbed, mut early, mut turns) = (0.0, Vec::new(), Vec::new());
        for &(u, v) in self.links {
            let (cu, ru, cv, rv) = self.ends((u, v), row);
            climbed += (rv - ru).abs() as f64;
            let met = |r: i32, own: Option<usize>| {
                let own = own.map_or(-2, |l| l as i16);
                (cu + 1..cv).map(|c| grid.cell(c, r)).map(|cell| usize::from(grid.stations[cell] > 0) + usize::from(grid.along[cell] >= 0 && grid.along[cell] != own)).sum::<usize>()
            };
            let (late, soon) = (met(ru, Some(self.lane[u])), met(rv, v.map(|v| self.lane[v])));
            bad += 40.0 * late.min(soon) as f64;
            early.push(soon < late);
            turns.push(if soon < late { (cu, ru, rv) } else { (cv - 1, ru, rv) });
        }
        for (i, &(c, a, b)) in turns.iter().enumerate() {
            for &(c2, a2, b2) in &turns[..i] {
                if c == c2 && (a - a2) * (b - b2) < 0 {
                    bad += 12.0; // two tracks cross between two columns
                }
            }
            bad += 8.0 * (a.min(b) + 1..a.max(b)).filter(|&r| grid.along[grid.cell(c, r)] >= 0).count() as f64; // a line crossed on the way
        }
        (bad + climbed + 0.3 * row.iter().map(|r| r.abs() as f64).sum::<f64>(), early)
    }
}

/// Every column and every row a line can be put on, one cell each.
struct Grid {
    rows: usize,
    span: i32,
    stations: Vec<u8>,
    /// Which lines have a station there.
    lanes: Vec<u64>,
    /// The line that runs on from there to the next column; -1 none.
    along: Vec<i16>,
}

impl Grid {
    fn new(columns: usize, span: i32) -> Grid {
        let rows = 2 * span as usize + 1;
        Grid { rows, span, stations: vec![0; columns * rows], lanes: vec![0; columns * rows], along: vec![-1; columns * rows] }
    }

    fn clear(&mut self) {
        self.stations.fill(0);
        self.lanes.fill(0);
        self.along.fill(-1);
    }

    fn cell(&self, column: usize, row: i32) -> usize {
        column * self.rows + (row + self.span) as usize
    }

    fn bit(lane: usize) -> u64 {
        1 << lane.min(63) // shortcut: lines past the 64th share a bit; a plan has at most 40 objectives
    }
}

pub fn lay_out(needs: &[Vec<usize>]) -> Laid {
    let n = needs.len();
    if n == 0 {
        return Laid::default();
    }
    let needs = untangled(needs);
    let order = order(&needs);
    let needs = reduce(&needs, &order);
    let opens: Vec<Vec<usize>> = (0..n).map(|u| (0..n).filter(|&v| needs[v].contains(&u)).collect()).collect();
    let mut col = vec![0; n];
    for &v in &order {
        col[v] = needs[v].iter().map(|&u| col[u] + 1).max().unwrap_or(0);
    }
    let goal = col.iter().max().unwrap() + 1;
    let mut ahead = vec![1; n]; // the longest way still ahead
    for &v in order.iter().rev() {
        ahead[v] = 1 + opens[v].iter().map(|&w| ahead[w]).max().unwrap_or(0);
    }
    // Lines: each goes on with the line of one it needs, the one with the longest way behind it whose line does not go on yet.
    let (mut next, mut lane, mut behind, mut lanes) = (vec![None; n], vec![0; n], vec![0; n], Vec::<Vec<usize>>::new());
    let mut by: Vec<usize> = (0..n).collect();
    by.sort_by_key(|&v| (col[v], std::cmp::Reverse(ahead[v]), v));
    for v in by {
        match needs[v].iter().copied().filter(|&u| next[u].is_none()).max_by_key(|&u| (behind[u], std::cmp::Reverse(u))) {
            Some(u) => {
                next[u] = Some(v);
                lane[v] = lane[u];
                lanes[lane[v]].push(v);
                behind[v] = behind[u] + 1;
            }
            None => {
                lane[v] = lanes.len();
                lanes.push(vec![v]);
                behind[v] = 1;
            }
        }
    }
    let mut links: Vec<(usize, Option<usize>)> = Vec::new();
    for v in 0..n {
        links.extend(needs[v].iter().filter(|&&u| lane[u] != lane[v]).map(|&u| (u, Some(v))));
    }
    links.extend((0..n).filter(|&u| opens[u].is_empty()).map(|u| (u, None)));
    let layout = Layout { col: &col, lanes: &lanes, lane: &lane, links: &links, goal };
    // Rows: the longest line in the middle, the others beside it in turn; then every other row and every swap, while it gains.
    let mut longest: Vec<usize> = (0..lanes.len()).collect();
    longest.sort_by_key(|&l| (std::cmp::Reverse(lanes[l].len()), l));
    let mut row = vec![0; lanes.len()];
    for (i, &l) in longest.iter().enumerate() {
        row[l] = ((i + 1) / 2) as i32 * if i % 2 == 1 { 1 } else { -1 };
    }
    let high = lanes.len().min(7) as i32;
    let mut grid = Grid::new(goal + 1, high.max(lanes.len() as i32 / 2 + 1)); // the rows tried, and those the lines begin on
    let mut best = layout.cost(&row, &mut grid).0;
    for _ in 0..12 {
        let was = best;
        for l in 0..lanes.len() {
            for r in -high..=high {
                if r != row[l] {
                    let mut tried = row.clone();
                    tried[l] = r;
                    let cost = layout.cost(&tried, &mut grid).0;
                    if cost < best - 1e-9 {
                        (best, row) = (cost, tried);
                    }
                }
            }
            for m in 0..l {
                let mut tried = row.clone();
                tried.swap(l, m);
                let cost = layout.cost(&tried, &mut grid).0;
                if cost < best - 1e-9 {
                    (best, row) = (cost, tried);
                }
            }
        }
        if best == was {
            break;
        }
    }
    let early = layout.cost(&row, &mut grid).1;
    let mut tracks: Vec<Track> = lanes.iter().enumerate().flat_map(|(l, stations)| stations.windows(2).map(move |pair| Track { from: pair[0], to: Some(pair[1]), line: l, early: false })).collect();
    for (&(u, v), early) in links.iter().zip(early) {
        let line = match v {
            Some(v) if lanes[lane[v]][0] == v => lane[v], // a line that leaves here
            _ => lane[u],                                 // one that ends, in another or at the goal
        };
        tracks.push(Track { from: u, to: v, line, early });
    }
    Laid { stations: (0..n).map(|v| (col[v], row[lane[v]])).collect(), line_of: lane, tracks, goal }
}

/// The corners of a track between two places, `column` apart for a column (drawn with a radius of 16); places, not
/// stations, so that while stations glide their tracks go with them.
pub fn corners(a: (f64, f64), b: (f64, f64), early: bool, column: f64) -> Vec<(f64, f64)> {
    if (a.1 - b.1).abs() < 0.5 {
        return vec![a, b];
    }
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    // The diagonal's run grows more slowly than its climb, so each row has its own slope: lines into one station from one side
    // fan in, never lie on each other.
    let climb = (column * 0.6 + dy.abs() * 0.45).min(dx * 0.8);
    let lead = if early { (column * 0.22).min((dx - climb) / 2.0) } else { (column * 0.07).max(dx - climb - column * 0.22) };
    vec![a, (a.0 + lead, a.1), (a.0 + lead + climb, b.1), b]
}

/// A place on a path, `part` of the way along it, and the direction it runs there (radians).
pub fn along(path: &[(f64, f64)], part: f64) -> ((f64, f64), f64) {
    let lengths: Vec<f64> = path.windows(2).map(|p| (p[1].0 - p[0].0).hypot(p[1].1 - p[0].1)).collect();
    let mut left = part.clamp(0.0, 1.0) * lengths.iter().sum::<f64>();
    for (i, &length) in lengths.iter().enumerate() {
        if left <= length || i + 1 == lengths.len() {
            let (a, b) = (path[i], path[i + 1]);
            let k = if length > 0.0 { (left / length).min(1.0) } else { 0.0 };
            return ((a.0 + (b.0 - a.0) * k, a.1 + (b.1 - a.1) * k), (b.1 - a.1).atan2(b.0 - a.0));
        }
        left -= length;
    }
    (path.first().copied().unwrap_or_default(), 0.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The mockup's plan (`abel-map-2.html`): O1..O8.
    fn mockup() -> Vec<Vec<usize>> {
        vec![vec![], vec![0], vec![1], vec![1], vec![2], vec![2], vec![4, 5], vec![3, 6]]
    }

    fn row(laid: &Laid, n: usize) -> i32 {
        laid.stations[n].1
    }

    #[test]
    fn two_lines_into_one_station_from_one_side_never_lie_on_each_other() {
        let slope = |path: Vec<(f64, f64)>| {
            let last = path.windows(2).filter(|p| (p[1].1 - p[0].1).abs() > 0.5).last().unwrap().to_vec();
            (last[1].1 - last[0].1) / (last[1].0 - last[0].0)
        };
        for early in [false, true] {
            let at = (5.0 * 118.0, 0.0);
            let slopes: Vec<f64> = (1..=4).map(|rows| slope(corners((0.0, f64::from(rows) * 86.0), at, early, 118.0))).collect();
            for (n, a) in slopes.iter().enumerate() {
                assert!(slopes[n + 1..].iter().all(|b| (a - b).abs() > 0.1), "early {early}: {slopes:?}");
            }
        }
    }

    #[test]
    fn a_loop_or_a_stray_need_is_dropped_not_a_crash() {
        for needs in [vec![vec![1], vec![0]], vec![vec![0]], vec![vec![], vec![2, 0], vec![1]], vec![vec![7]]] {
            let laid = lay_out(&needs);
            assert_eq!(laid.stations.len(), needs.len(), "{needs:?}");
        }
    }

    #[test]
    fn the_mockups_plan_comes_out_as_drawn() {
        let laid = lay_out(&mockup());
        assert!([0, 1, 2, 4, 6, 7].iter().all(|&n| row(&laid, n) == 0), "{:?}", laid.stations);
        assert!(row(&laid, 3) != 0 && row(&laid, 5) != 0 && row(&laid, 3).signum() != row(&laid, 5).signum(), "{:?}", laid.stations);
        assert_eq!(laid.stations.iter().map(|s| s.0).collect::<Vec<_>>(), [0, 1, 2, 2, 3, 3, 4, 5]);
        assert_eq!(laid.goal, 6);
        // O4's line leaves O2 and joins at O8; O6's leaves O3 and joins at O7: each in its own colour.
        let line = |from: usize, to: Option<usize>| laid.tracks.iter().find(|t| t.from == from && t.to == to).unwrap_or_else(|| panic!("{from}->{to:?}")).line;
        assert_eq!((line(1, Some(3)), line(3, Some(7))), (laid.line_of[3], laid.line_of[3]));
        assert_eq!((line(2, Some(5)), line(5, Some(6))), (laid.line_of[5], laid.line_of[5]));
        assert_eq!(line(7, None), laid.line_of[0]);
        assert!(laid.line_of[3] != laid.line_of[0] && laid.line_of[5] != laid.line_of[0] && laid.line_of[3] != laid.line_of[5]);
    }

    fn objective(key: &str, needs: &[&str], parent: &str) -> Objective {
        Objective { key: key.into(), needs: needs.iter().map(|n| n.to_string()).collect(), parent: parent.into(), ..Default::default() }
    }

    #[test]
    fn a_split_objective_stands_after_its_parts() {
        let plan = [objective("O1", &[], ""), objective("O2", &["O1"], ""), objective("O3", &[], "O2"), objective("O4", &["O3"], "O2"), objective("O5", &["O2"], "")];
        let needs = needs_of(&plan);
        assert_eq!(needs[2], [0], "a part needs what its whole needs");
        assert_eq!(needs[1], [0, 2, 3], "the whole needs its parts");
        let laid = lay_out(&needs);
        let col = |n: usize| laid.stations[n].0;
        assert!(col(1) > col(3) && col(3) > col(2) && col(2) > col(0) && col(4) > col(1), "{:?}", laid.stations);
        assert!(!laid.tracks.iter().any(|t| t.from == 0 && t.to == Some(1)), "O1 to O2 is implied by the parts");
    }

    /// Plans as the trial made them: each needs up to three of the few before it.
    pub(super) fn random_plans(count: usize) -> Vec<Vec<Vec<usize>>> {
        let mut seed: u64 = 1;
        let mut next = |below: usize| {
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            ((seed >> 33) as usize) % below.max(1)
        };
        (0..count)
            .map(|_| {
                let n = 1 + next(40);
                let width = [2, 3, 5][next(3)];
                (0..n)
                    .map(|v| {
                        let mut needs: Vec<usize> = Vec::new();
                        for _ in 0..[0, 1, 1, 1, 2, 2, 3][next(7)].min(v) {
                            let low = v.saturating_sub(width * 2);
                            let u = low + next(v - low);
                            if !needs.contains(&u) {
                                needs.push(u);
                            }
                        }
                        needs
                    })
                    .collect()
            })
            .collect()
    }

    #[test]
    fn no_two_stations_share_a_place() {
        for needs in random_plans(1000) {
            let laid = lay_out(&needs);
            let mut places: Vec<(usize, i32)> = laid.stations.clone();
            places.sort();
            places.dedup();
            assert_eq!(places.len(), needs.len(), "{needs:?}");
            assert!(!laid.stations.contains(&(laid.goal, 0)));
            for (v, own) in needs.iter().enumerate() {
                assert!(own.iter().all(|&u| laid.stations[u].0 < laid.stations[v].0), "{needs:?}");
            }
        }
    }

    #[test]
    fn the_same_plan_gives_the_same_picture() {
        for needs in random_plans(20) {
            assert_eq!(lay_out(&needs), lay_out(&needs));
        }
    }

    #[test]
    fn a_need_that_is_implied_has_no_track() {
        let laid = lay_out(&[vec![], vec![0], vec![0, 1]]);
        assert!(!laid.tracks.iter().any(|t| t.from == 0 && t.to == Some(2)));
        assert_eq!(laid.tracks.len(), 3, "{:?}", laid.tracks);
    }

    #[test]
    fn every_end_runs_to_the_goal() {
        for needs in random_plans(100) {
            let laid = lay_out(&needs);
            for v in 0..needs.len() {
                let needed = needs.iter().any(|own| own.contains(&v));
                assert_eq!(laid.tracks.iter().any(|t| t.from == v && t.to.is_none()), !needed, "{v} in {needs:?}");
            }
            for v in 0..needs.len() {
                assert!(laid.tracks.iter().any(|t| t.from == v), "every station has a way out");
            }
        }
    }

    #[test]
    fn one_objective_is_a_line_to_the_goal() {
        let laid = lay_out(&[vec![]]);
        assert_eq!((laid.stations.as_slice(), laid.goal), (&[(0, 0)][..], 1));
        assert_eq!(laid.tracks, [Track { from: 0, to: None, line: 0, early: false }]);
        assert_eq!(lay_out(&[]), Laid::default());
    }

    #[test]
    fn a_place_on_a_track_is_on_it() {
        let corners = [(0.0, 0.0), (10.0, 0.0), (20.0, 10.0), (30.0, 10.0)];
        assert_eq!(along(&corners, 0.0).0, (0.0, 0.0));
        assert_eq!(along(&corners, 1.0).0, (30.0, 10.0));
        let ((x, y), direction) = along(&corners, 0.5);
        assert!((x - 15.0).abs() < 1e-6 && (y - 5.0).abs() < 1e-6 && (direction - std::f64::consts::FRAC_PI_4).abs() < 1e-6, "{x} {y} {direction}");
        // A real track: it begins at its station and ends at the next, and turns on the way.
        let laid = lay_out(&mockup());
        let track = laid.tracks.iter().find(|t| t.from == 1 && t.to == Some(3)).unwrap();
        let at = |v: usize| (laid.stations[v].0 as f64 * 118.0, f64::from(laid.stations[v].1) * 86.0);
        let corners = super::corners(at(track.from), at(3), track.early, 118.0);
        assert_eq!((corners[0], *corners.last().unwrap()), ((118.0, 0.0), (236.0, 86.0 * row(&laid, 3) as f64)));
        assert!(corners.len() == 4);
    }
}

#[cfg(test)]
mod timing {
    /// `cargo test --release lines::timing -- --ignored --nocapture`
    #[test]
    #[ignore]
    fn the_slowest_of_a_thousand() {
        let (mut worst, mut sizes) = (std::time::Duration::ZERO, (0, 0));
        for needs in super::tests::random_plans(1000) {
            let began = std::time::Instant::now();
            let laid = super::lay_out(&needs);
            if began.elapsed() > worst {
                worst = began.elapsed();
                sizes = (needs.len(), laid.line_of.iter().max().map_or(0, |l| l + 1));
            }
        }
        eprintln!("slowest {worst:?}: {} objectives on {} lines", sizes.0, sizes.1);
    }
}
