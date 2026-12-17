//! The knowledge map as a galaxy: where a course's steps stand on its arm, what goes round them, the
//! dust between them, the eye that looks at it, and which names have room. No window code in it, so all
//! of it is unit tested; the drawing is in `sky.rs`.
//!
//! A galaxy lies flat, with its middle at 0 and its rim at 1: x to the right, y up out of the plane, z
//! towards the eye. A course's arm winds from the rim, where nothing is needed yet, in to the middle.

use std::f64::consts::TAU;

pub type P3 = (f64, f64, f64);

/// The same number between 0 and 1 for the same whole number: so a map looks the same every time.
fn scatter(seed: u64) -> f64 {
    let mut x = seed.wrapping_mul(0x9E37_79B9_7F4A_7C15).wrapping_add(0xD1B5_4A32_D192_ED03);
    x ^= x >> 31;
    x = x.wrapping_mul(0xBF58_476D_1CE4_E5B9);
    x ^= x >> 29;
    (x % 10_000) as f64 / 10_000.0
}

// --- the arm, and what goes round its stars ----------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Star {
    pub place: P3,
    /// How far along the arm: 0 at the rim, 1 at its inner end.
    pub along: f64,
}

/// Where the arm is after this part of its length, for an arm that goes round `turns` times.
struct Arm {
    points: Vec<(f64, f64)>,
    length: Vec<f64>,
}

impl Arm {
    fn of(steps: usize) -> Arm {
        const PARTS: usize = 600;
        let turns = if steps > 12 { 2.3 } else { 1.35 };
        let points: Vec<(f64, f64)> = (0..=PARTS).map(|n| {
            let part = n as f64 / PARTS as f64;
            let (round, far) = (part * TAU * turns, 1.0 - 0.74 * part);
            (far * round.cos(), far * round.sin())
        }).collect();
        let mut length = vec![0.0];
        for two in points.windows(2) {
            length.push(length[length.len() - 1] + (two[1].0 - two[0].0).hypot(two[1].1 - two[0].1));
        }
        Arm { points, length }
    }

    fn at(&self, part: f64) -> (f64, f64) {
        let wanted = part.clamp(0.0, 1.0) * self.length[self.length.len() - 1];
        self.points[self.length.partition_point(|&one| one < wanted).min(self.points.len() - 1)]
    }
}

/// The places of a course's steps, in their order: equally far apart along the arm, each a little beside it.
pub fn arm(steps: usize) -> Vec<Star> {
    let arm = Arm::of(steps);
    (0..steps).map(|n| {
        let along = (n as f64 + 0.15) / (steps as f64 + 0.6);
        let (x, z) = arm.at(along);
        let beside = |nth: u64| scatter(n as u64 * 3 + nth) - 0.5;
        Star { place: (x + beside(0) * 0.03, beside(1) * 0.08, z + beside(2) * 0.03), along }
    }).collect()
}

/// How far the records of a step go round it.
pub const MOONS: f64 = 0.026;

/// How far out a unit's own steps begin, when it has this many records of its own.
pub fn planets_from(records: usize) -> f64 {
    (MOONS + 0.007 * (records.div_ceil(12) as f64) + 0.005).max(0.05)
}

/// The place of the `nth` of `many` that go round `of`, in rings from `base` out, each `gap` beyond the last.
pub fn orbit(of: P3, base: f64, gap: f64, nth: usize, many: usize) -> P3 {
    let room = if base < 0.04 { 12 } else { 8 };
    let (ring, slot) = (nth / room, nth % room);
    let turn = slot as f64 / room.min(many - ring * room) as f64 * TAU + ring as f64 * 0.4;
    let far = base + ring as f64 * gap;
    (of.0 + far * turn.cos(), of.1, of.2 + far * turn.sin())
}

/// The middle of the `nth` course's galaxy, in rows of two: a new course moves none of those there.
pub fn centre(nth: usize) -> (f64, f64) {
    ((nth % 2) as f64 * 2.9, (nth / 2) as f64 * 1.9)
}

// --- the dust ----------------------------------------------------------------------------------------------------

/// The most grains in the whole map.
pub const GRAINS: usize = 3500;
/// `along` of a grain that is not of the arm: one around the galaxy, and one of its middle.
pub const FIELD: f64 = 2.0;
pub const CORE: f64 = 3.0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Grain {
    pub place: P3,
    pub along: f64,
    /// About 0.4 to 1.5.
    pub size: f64,
    /// Where it is in its glimmer, 0 to 1.
    pub phase: f64,
}

/// How many grains each of so many galaxies gets.
pub fn share(courses: usize) -> usize {
    GRAINS / courses.max(1)
}

/// The dust of a galaxy with so many steps: two thirds along its arm, a fifth around it, the rest in the middle.
pub fn dust(course: u64, steps: usize, grains: usize) -> Vec<Grain> {
    let arm = Arm::of(steps);
    let mut seed = course.wrapping_mul(1 << 24);
    let mut next = || {
        seed += 1;
        scatter(seed)
    };
    (0..grains).map(|n| {
        let part = n as f64 / grains as f64;
        let (size, phase) = (0.4 + next() * 1.1, next());
        // Thicker in the middle than at the edges, as the sum of three is.
        let mut soft = || (next() + next() + next()) / 1.5 - 1.0;
        let (a, b, c) = (soft(), soft(), soft());
        if part < 0.66 {
            let along = (part / 0.66 + next() * 0.01).min(0.999);
            let (x, z) = arm.at(along);
            Grain { place: (x + a * 0.085, b * 0.05, z + c * 0.085), along, size, phase }
        } else {
            let (far, turn) = (next(), next() * TAU);
            let core = part >= 0.86;
            let far = if core { far.powf(1.7) * 0.16 } else { far.sqrt() * 1.25 };
            Grain { place: (far * turn.cos(), b * if core { 0.05 } else { 0.07 }, far * turn.sin()), along: if core { CORE } else { FIELD }, size, phase }
        }
    }).collect()
}

/// Which of the stars (how far along each is) stands nearest to a place on the arm: its dust is lit when the star is.
pub fn nearest(along: f64, stars: &[f64]) -> Option<usize> {
    (0..stars.len()).min_by(|&a, &b| (stars[a] - along).abs().total_cmp(&(stars[b] - along).abs()))
}

// --- the eye -----------------------------------------------------------------------------------------------------

/// A galaxy is drawn this much wider than it is: a window is wider than it is high.
const WIDE: f64 = 1.28;
/// How far away the eye is: what is nearer is larger.
const FAR: f64 = 4.2;
/// From nearly above to nearly along the plane.
pub const TILT: (f64, f64) = (0.2, 1.5);
pub const ZOOM: (f64, f64) = (30.0, 6000.0);

/// How far a pixel of a drag turns it.
pub const TURNING: f64 = 0.006;

/// How the map is looked at. (x, y) is where the first galaxy's middle is on the widget, k how many pixels its radius is.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Eye {
    pub yaw: f64,
    pub tilt: f64,
    pub k: f64,
    pub x: f64,
    pub y: f64,
}

impl Default for Eye {
    fn default() -> Eye {
        Eye { yaw: 0.5, tilt: 0.85, k: 400.0, x: 0.0, y: 0.0 }
    }
}

impl Eye {
    /// A place as it is seen, in radii from the first galaxy's middle, and how near it is (1: as near as the middle).
    pub fn flat(&self, centre: (f64, f64), p: P3) -> (f64, f64, f64) {
        let ((sin, cos), (up, flat)) = (self.yaw.sin_cos(), self.tilt.sin_cos());
        let (x, z) = (p.0 * cos - p.2 * sin, p.0 * sin + p.2 * cos);
        let near = FAR / (FAR - (z * up + p.1 * flat));
        (centre.0 + x * WIDE * near, centre.1 + (z * flat - p.1 * up) * near, near)
    }

    /// The same on the widget.
    pub fn project(&self, centre: (f64, f64), p: P3) -> (f64, f64, f64) {
        let (x, y, near) = self.flat(centre, p);
        (self.x + x * self.k, self.y + y * self.k, near)
    }

    /// The edge of a galaxy, for `fitted`: it is round, so this holds whatever way it is turned.
    pub fn rim(&self, centre: (f64, f64)) -> Vec<(f64, f64)> {
        (0..32).map(|n| {
            let (z, x) = (f64::from(n) / 32.0 * TAU).sin_cos();
            let (x, y, _) = self.flat(centre, (x * 1.06, 0.0, z * 1.06));
            (x, y)
        }).collect()
    }

    /// Looking the same way, with these places (as `flat` gives them) whole in view, no nearer than `closest`.
    pub fn fitted(self, spots: &[(f64, f64)], size: (f64, f64), closest: f64) -> Eye {
        let Some(first) = spots.first() else { return self };
        let (l, t, r, b) = spots.iter().fold((first.0, first.1, first.0, first.1), |(l, t, r, b), (x, y)| (l.min(*x), t.min(*y), r.max(*x), b.max(*y)));
        // Room for the names beside and under the outermost ones.
        let (wide, high) = ((size.0 - 130.0).max(60.0), (size.1 - 110.0).max(60.0));
        let k = (wide / (r - l).max(1e-9)).min(high / (b - t).max(1e-9)).clamp(ZOOM.0, closest);
        Eye { k, x: size.0 / 2.0 - (l + r) / 2.0 * k, y: size.1 / 2.0 - (t + b) / 2.0 * k, ..self }
    }

    /// Turned by a drag of so many pixels: each galaxy about its own middle, and all of it moved so that the
    /// place `about` (in the galaxy with that middle) stays where it was on the widget.
    pub fn turned(self, dx: f64, dy: f64, about: Option<((f64, f64), P3)>) -> Eye {
        let eye = Eye { yaw: self.yaw - dx * TURNING, tilt: (self.tilt - dy * 0.005).clamp(TILT.0, TILT.1), ..self };
        let Some((centre, place)) = about else { return eye };
        let (was, is) = (self.project(centre, place), eye.project(centre, place));
        Eye { x: eye.x + was.0 - is.0, y: eye.y + was.1 - is.1, ..eye }
    }

    /// Nearer or further, with what is under the pointer staying under it.
    pub fn zoomed(self, factor: f64, at: (f64, f64)) -> Eye {
        let k = (self.k * factor).clamp(ZOOM.0, ZOOM.1);
        Eye { k, x: at.0 - (at.0 - self.x) * k / self.k, y: at.1 - (at.1 - self.y) * k / self.k, ..self }
    }

    /// A part of the way from here to there (0 to 1), easing out, round the shorter way.
    pub fn towards(self, there: Eye, part: f64) -> Eye {
        let ease = 1.0 - (1.0 - part.clamp(0.0, 1.0)).powi(3);
        let mix = |a: f64, b: f64| a + (b - a) * ease;
        let round = (there.yaw - self.yaw + TAU / 2.0).rem_euclid(TAU) - TAU / 2.0;
        Eye { yaw: self.yaw + round * ease, tilt: mix(self.tilt, there.tilt), k: mix(self.k, there.k), x: mix(self.x, there.x), y: mix(self.y, there.y) }
    }
}

// --- the names ---------------------------------------------------------------------------------------------------

/// A point that would like its name written.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Named {
    pub x: f64,
    pub y: f64,
    /// How far from the point its name begins.
    pub reach: f64,
    pub wide: f64,
    pub high: f64,
    /// Those with more come first.
    pub rank: f64,
    /// Written in any case: what the owner asks about, and where they are.
    pub must: bool,
    /// The side it was on in the last picture: tried first, so that names do not jump about while all of it turns.
    pub side: Option<usize>,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Written {
    pub of: usize,
    /// Under its point, right, left or above; from 4 on the same further away.
    pub side: usize,
    pub x: f64,
    pub y: f64,
}

/// Which names are written, and where each begins: under its point, or right, left or above, whichever is
/// free. None lies over another or over what is `taken` (left, top, right, bottom): one that must be there goes
/// further from its point instead, and only where that has no room either is it written over others.
pub fn names(all: &[Named], size: (f64, f64), taken: &[(f64, f64, f64, f64)]) -> Vec<Written> {
    let mut order: Vec<usize> = (0..all.len()).collect();
    order.sort_by(|&a, &b| all[b].must.cmp(&all[a].must).then(all[b].rank.total_cmp(&all[a].rank)).then(a.cmp(&b)));
    let mut taken = taken.to_vec();
    let mut written = Vec::new();
    for of in order {
        let Named { x, y, reach, wide, high, must, side, .. } = all[of];
        let place = |side: usize| {
            let reach = reach + (side / 4) as f64 * 16.0;
            [(x - wide / 2.0, y + reach), (x + reach, y - high / 2.0), (x - reach - wide, y - high / 2.0), (x - wide / 2.0, y - reach - high)][side % 4]
        };
        let free = |&(l, t): &(f64, f64)| {
            l >= 2.0 && t >= 2.0 && l + wide <= size.0 - 2.0 && t + high <= size.1 - 2.0
                && !taken.iter().any(|other| l < other.2 + 4.0 && other.0 < l + wide + 4.0 && t < other.3 + 1.0 && other.1 < t + high + 1.0)
        };
        let Some((side, at)) = side.into_iter().chain(0..if must { 32 } else { 4 }).map(|side| (side, place(side))).find(|one| free(&one.1)).or(must.then(|| {
            let under = place(0);
            (0, (under.0.clamp(2.0, (size.0 - wide - 2.0).max(2.0)), under.1.clamp(2.0, (size.1 - high - 2.0).max(2.0))))
        })) else { continue };
        taken.push((at.0, at.1, at.0 + wide, at.1 + high));
        written.push(Written { of, side, x: at.0, y: at.1 });
    }
    written
}

#[cfg(test)]
mod tests {
    use super::*;

    const SIZE: (f64, f64) = (1640.0, 1000.0);

    fn out(p: P3) -> f64 {
        p.0.hypot(p.2)
    }

    fn apart(a: P3, b: P3) -> f64 {
        (a.0 - b.0).hypot(a.2 - b.2)
    }

    #[test]
    fn steps_stand_equally_far_apart_on_the_arm() {
        assert!(arm(0).is_empty());
        for n in [1usize, 2, 12, 13, 28, 40] {
            let stars = arm(n);
            assert_eq!(stars.len(), n);
            let gaps: Vec<f64> = stars.windows(2).map(|two| apart(two[0].place, two[1].place)).collect();
            let mean = gaps.iter().sum::<f64>() / gaps.len().max(1) as f64;
            assert!(n < 5 || gaps.iter().all(|gap| (gap / mean - 1.0).abs() < 0.3), "{n}: {gaps:?}"); // a chord, and each stands a little beside the arm
            assert!(stars.windows(2).all(|two| two[0].along < two[1].along) && stars.iter().all(|one| (0.0..1.0).contains(&one.along)));
            assert!(out(stars[0].place) > 0.9 && stars.iter().all(|one| out(one.place) > 0.23 && out(one.place) < 1.04));
            assert!(n < 2 || out(stars[0].place) > out(stars[n - 1].place));
        }
        // Nor do two windings come near each other.
        let stars = arm(40);
        assert!((0..40).all(|a| (a + 1..40).all(|b| apart(stars[a].place, stars[b].place) > 0.12)));
    }

    #[test]
    fn nothing_stands_in_the_core() {
        for n in [1usize, 8, 40] {
            let last = arm(n).pop().unwrap().place;
            let planets = (0..40).map(|nth| orbit(last, planets_from(60), 0.0115, nth, 40));
            let moons = (0..60).map(|nth| orbit(last, MOONS, 0.007, nth, 60));
            for place in planets.chain(moons) {
                assert!(out(place) > 0.12, "{n}: {place:?}");
            }
        }
    }

    #[test]
    fn what_goes_round_a_star_has_places_of_its_own() {
        for many in [1usize, 2, 8, 9, 40] {
            let all: Vec<P3> = (0..many).map(|nth| orbit((0.5, 0.0, 0.0), 0.05, 0.0115, nth, many)).collect();
            assert!(all.iter().all(|one| (0.049..0.11).contains(&apart(*one, (0.5, 0.0, 0.0)))));
            assert!((0..many).all(|a| (a + 1..many).all(|b| apart(all[a], all[b]) > 0.008)), "{many}");
        }
    }

    #[test]
    fn the_same_course_has_the_same_dust_and_all_of_it_has_a_limit() {
        assert_eq!(dust(3, 12, 400), dust(3, 12, 400));
        assert_ne!(dust(3, 12, 400), dust(4, 12, 400));
        for courses in [1usize, 3, 30] {
            let all: usize = (0..courses).map(|id| dust(id as u64, 20, share(courses)).len()).sum();
            assert!(all <= GRAINS && all > GRAINS * 9 / 10, "{courses}: {all}");
        }
        let grains = dust(1, 28, 3500);
        assert!(grains.iter().any(|one| one.along < 1.0) && grains.iter().any(|one| one.along == CORE) && grains.iter().any(|one| one.along == FIELD));
        assert!(grains.iter().all(|one| out(one.place) < 1.35 && one.place.1.abs() < 0.25));
        assert!(grains.iter().filter(|one| one.along == CORE).all(|one| out(one.place) < 0.17));
    }

    #[test]
    fn the_dust_lies_along_the_arm_its_stars_stand_on() {
        for steps in [3usize, 12, 13, 40] {
            let (stars, grains) = (arm(steps), dust(1, steps, 3500));
            for star in &stars {
                let near: Vec<&Grain> = grains.iter().filter(|one| one.along < 1.0 && (one.along - star.along).abs() < 0.01).collect();
                assert!(near.len() > 10 && near.iter().all(|one| apart(one.place, star.place) < 0.25), "{steps}");
            }
        }
    }

    #[test]
    fn a_grain_belongs_to_the_star_next_to_it() {
        let stars = [0.1, 0.2, 0.3];
        assert_eq!([0.0, 0.14, 0.16, 0.24, 0.26, 0.9].map(|along| nearest(along, &stars)), [0, 0, 1, 1, 2, 2].map(Some));
        assert_eq!(nearest(0.5, &[]), None);
    }

    #[test]
    fn what_is_under_the_pointer_stays_there_when_zooming() {
        let eye = Eye::default().fitted(&Eye::default().rim((0.0, 0.0)), SIZE, 900.0);
        let star = (0.4, 0.02, -0.3);
        let (x, y, _) = eye.project((0.0, 0.0), star);
        for factor in [1.15, 0.6, 3.0] {
            let (nx, ny, _) = eye.zoomed(factor, (x, y)).project((0.0, 0.0), star);
            assert!((nx - x).abs() < 1e-6 && (ny - y).abs() < 1e-6);
        }
        assert_eq!((eye.zoomed(1e9, (0.0, 0.0)).k, eye.zoomed(1e-9, (0.0, 0.0)).k), (ZOOM.1, ZOOM.0));
    }

    #[test]
    fn the_eye_never_goes_over_the_top_and_turns_the_shorter_way() {
        let eye = Eye::default();
        assert_eq!((eye.turned(0.0, 1e6, None).tilt, eye.turned(0.0, -1e6, None).tilt), (TILT.0, TILT.1));
        assert!(eye.turned(100.0, 0.0, None).yaw < eye.yaw);
        // Close up, what is looked at stays where it is.
        let (near, about) = (Eye { k: 1169.0, ..eye }, ((2.9, 0.0), (0.7, 0.02, -0.6)));
        let (was, is) = (near.project(about.0, about.1), near.turned(40.0, 130.0, Some(about)).project(about.0, about.1));
        assert!((was.0 - is.0).hypot(was.1 - is.1) < 1e-9);
        let (from, to) = (Eye { yaw: 0.1, ..eye }, Eye { yaw: 6.2, k: 800.0, ..eye });
        assert!(from.towards(to, 0.5).yaw < 0.1);
        let there = from.towards(to, 1.0);
        assert!((there.yaw.sin() - to.yaw.sin()).abs() < 1e-9 && there.k == 800.0 && from.towards(to, 0.0) == from);
    }

    #[test]
    fn all_of_it_is_in_view_whatever_way_it_is_turned() {
        for size in [(600.0, 500.0), SIZE] {
            for courses in [1usize, 2, 4] {
                let centres: Vec<(f64, f64)> = (0..courses).map(centre).collect();
                let eye = Eye::default();
                let eye = eye.fitted(&centres.iter().flat_map(|one| eye.rim(*one)).collect::<Vec<_>>(), size, 900.0);
                for yaw in 0..12 {
                    let eye = Eye { yaw: f64::from(yaw) * 0.5, ..eye };
                    for place in arm(40).iter().map(|star| star.place) {
                        assert!(centres.iter().all(|one| { let (x, y, _) = eye.project(*one, place); x > 10.0 && y > 10.0 && x < size.0 - 10.0 && y < size.1 - 10.0 }));
                    }
                }
            }
        }
        assert!(Eye::default().fitted(&[(0.2, 0.1)], SIZE, 1200.0).k == 1200.0); // one point: no nearer than asked
        assert_eq!(Eye::default().fitted(&[], SIZE, 900.0), Eye::default());
    }

    #[test]
    fn galaxies_have_a_place_of_their_own_from_the_first_on() {
        assert_eq!((centre(0), centre(1).1, centre(2).0), ((0.0, 0.0), 0.0, 0.0));
        let all: Vec<(f64, f64)> = (0..7).map(centre).collect();
        assert!((0..7).all(|a| (a + 1..7).all(|b| (all[a].0 - all[b].0).hypot(all[a].1 - all[b].1) > 1.8)));
    }

    fn named(x: f64, y: f64, rank: f64, must: bool) -> Named {
        Named { x, y, reach: 6.0, wide: 110.0, high: 32.0, rank, must, side: None }
    }

    #[test]
    fn names_never_lie_over_each_other() {
        let size = (700.0, 500.0);
        let eye = Eye::default().fitted(&Eye::default().rim((0.0, 0.0)), size, 900.0);
        let all: Vec<Named> = arm(28).iter().enumerate().map(|(n, star)| { let (x, y, near) = eye.project((0.0, 0.0), star.place); named(x, y, near, n == 5 || n == 20) }).collect();
        let written = names(&all, size, &[]);
        assert!(written.iter().any(|one| one.of == 5) && written.iter().any(|one| one.of == 20) && written.len() > 8);
        let meets = |a: &Written, b: &Written| a.x < b.x + 110.0 && b.x < a.x + 110.0 && a.y < b.y + 32.0 && b.y < a.y + 32.0;
        for (n, a) in written.iter().enumerate() {
            assert!(written[n + 1..].iter().all(|b| !meets(a, b)), "{a:?}");
            assert!(a.x >= 0.0 && a.y >= 0.0 && a.x + 110.0 <= size.0 && a.y + 32.0 <= size.1);
        }
    }

    #[test]
    fn a_name_that_has_no_room_is_left_out_unless_it_must_be_there() {
        let crowd = [named(200.0, 200.0, 1.0, false), named(202.0, 201.0, 3.0, false), named(201.0, 202.0, 2.0, false), named(203.0, 199.0, 0.5, false), named(199.0, 203.0, 0.4, false), named(200.0, 201.0, 0.1, true)];
        let of: Vec<usize> = names(&crowd, (400.0, 400.0), &[]).iter().map(|one| one.of).collect();
        assert_eq!(of[0], 5); // first, whatever its rank
        assert!(of.len() < 6 && of[1] == 1);
        // One that was on the left stays there while there is room.
        assert_eq!(names(&[Named { side: Some(2), ..crowd[1] }], (400.0, 400.0), &[])[0].side, 2);
        // Eight that must all be there, on one spot: none covers another.
        let numbers: Vec<Named> = (0..8).map(|n| Named { wide: 24.0, high: 24.0, ..named(200.0 + f64::from(n), 200.0, 1.0, true) }).collect();
        let written = names(&numbers, (400.0, 400.0), &[]);
        assert!(written.len() == 8 && written.iter().enumerate().all(|(n, a)| written[..n].iter().all(|b| (a.x - b.x).abs() >= 24.0 || (a.y - b.y).abs() >= 24.0)));
        let at_the_edge = names(&[named(2.0, 2.0, 1.0, true)], (400.0, 400.0), &[]);
        assert!(at_the_edge[0].x >= 0.0 && at_the_edge[0].y >= 0.0);
        assert!(names(&[named(200.0, 200.0, 1.0, false)], (400.0, 400.0), &[(0.0, 0.0, 400.0, 400.0)]).is_empty()); // something else is there
    }
}
