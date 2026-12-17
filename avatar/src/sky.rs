//! The knowledge map's picture: the galaxies as `galaxy.rs` places them, lit by what is known. It knows
//! nothing of the window (that is `map_view.rs`).
//!
//! The lights are added up by hand in one picture the size of the map, the widest glows in one eight times
//! smaller that GTK stretches (at half the size the dust was blurred); discs, rings and lines are GTK's own nodes. Discs, rings and lines are
//! GTK's own nodes, and a name is a small picture that is made once.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::f64::consts::TAU;

use gtk4::prelude::*;
use gtk4::{cairo, gdk, glib, graphene, gsk, pango, Snapshot};

use crate::galaxy::{self, Eye, Grain, Named, P3};
use crate::map::{Graph, Kind, Link, Look, Node};
use crate::splat::{Picture, Stamp};

type Rgb = (f64, f64, f64);

/// How many units of the widget one pixel of the lights is wide, and one of the wide glows.
const SOFT: f64 = 1.0;
const WIDE: f64 = 8.0;
const GROUND: (u8, u8, u8) = (7, 9, 12);
const WHITE: Rgb = (1.0, 1.0, 1.0);
const AMBER: Rgb = (0.90, 0.71, 0.31);
/// What is still ahead: cold and far away.
const COLD: Rgb = (0.36, 0.44, 0.75);
const DUST: Rgb = (0.56, 0.65, 0.82);
pub const FONT: &str = "Adwaita Sans";
/// How large everything is drawn at this many pixels to a galaxy's radius.
const USUAL: f64 = 420.0;
/// From here on what goes round a star has names too, without being asked about.
pub const NEAR: f64 = USUAL * 2.6;
/// Several galaxies smaller than this have their own names only, and of what goes round their stars only what matters is drawn.
const TINY: f64 = 230.0;
/// No more names than this are looked at for one picture (what is asked about comes on top), and no more than this
/// many are drawn anew for it: the rest come with the next ones.
const NAMES: usize = 150;
const NEW_NAMES: usize = 8;

fn mix(a: Rgb, b: Rgb, part: f64) -> Rgb {
    (a.0 + (b.0 - a.0) * part, a.1 + (b.1 - a.1) * part, a.2 + (b.2 - a.2) * part)
}

/// What is worked out once for a map: the dust with the star each grain belongs to, and the orbits.
#[derive(Default)]
pub struct Sky {
    dust: Vec<Vec<(Grain, Option<usize>)>>,
    orbits: Vec<(usize, f64)>,
}

impl Sky {
    pub fn of(graph: &Graph) -> Sky {
        let dust = graph.courses.iter().enumerate().map(|(course, (id, _))| {
            let mut stars: Vec<(usize, f64)> = graph.nodes.iter().enumerate().filter(|(_, node)| node.star && node.course == course).map(|(at, node)| (at, node.along)).collect();
            stars.sort_by(|a, b| a.1.total_cmp(&b.1));
            let along: Vec<f64> = stars.iter().map(|star| star.1).collect();
            galaxy::dust(*id, along.len(), galaxy::share(graph.courses.len())).into_iter().map(|grain| (grain, (grain.along <= 1.0).then(|| galaxy::nearest(grain.along, &along)).flatten().map(|n| stars[n].0))).collect()
        }).collect();
        let star_of: HashMap<usize, usize> = graph.nodes.iter().enumerate().filter(|(_, node)| node.star).map(|(at, node)| (node.group, at)).collect();
        let mut found: BTreeMap<(usize, u64), ()> = BTreeMap::new();
        for node in graph.nodes.iter().filter(|node| !node.star) {
            // A record goes round its step, a unit's step round its unit.
            let Some(of) = node.step.filter(|&step| graph.nodes[step].star).or_else(|| (node.kind == Kind::Step).then(|| star_of.get(&node.group).copied()).flatten()) else { continue };
            let star = graph.nodes[of].place;
            found.insert((of, ((node.place.0 - star.0).hypot(node.place.2 - star.2) * 10_000.0).round() as u64), ());
        }
        Sky { dust, orbits: found.into_keys().map(|(of, far)| (of, far as f64 / 10_000.0)).collect() }
    }
}

/// What is to be seen, and how.
pub struct Scene<'a> {
    pub graph: &'a Graph,
    pub sky: &'a Sky,
    pub eye: Eye,
    pub size: (f64, f64),
    /// One course alone.
    pub only: Option<usize>,
    pub hover: Option<usize>,
    pub chosen: Option<usize>,
    /// The statements of the chain that is picked, the base first.
    pub chain: &'a [usize],
    /// What a search found, while there is one.
    pub found: Option<&'a [usize]>,
    pub accent: Rgb,
    /// Seconds, for what glimmers and travels.
    pub time: f64,
    /// How far the light has come along the arms, 0 to 1.
    pub arrived: f64,
    /// Steps that became known just now, and how far each has lit up.
    pub fresh: &'a HashMap<usize, f64>,
    /// What lies over the map: no name is written under it.
    pub taken: &'a [(f64, f64, f64, f64)],
}

/// Where a point is drawn.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Spot {
    pub x: f64,
    pub y: f64,
    pub r: f64,
    pub near: f64,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Hit {
    Point(usize),
    /// The middle of a course's galaxy.
    Core(usize),
}

fn scale_of(eye: &Eye) -> f64 {
    (eye.k / USUAL).sqrt().clamp(0.6, 3.2)
}

fn size_of(node: &Node) -> f64 {
    match (node.star, node.kind, node.look) {
        (true, _, Look::Current) => 8.0,
        (true, _, Look::Dim) => 4.0,
        (true, ..) => 6.0,
        (_, Kind::Step, Look::Current) => 4.0,
        (_, Kind::Step, Look::Dim) => 2.2,
        (_, Kind::Step, _) => 2.8,
        _ => 1.7,
    }
}

/// Whether the galaxies are so small that each is looked at as a whole.
fn tiny(graph: &Graph, eye: &Eye, only: Option<usize>) -> bool {
    only.is_none() && graph.courses.len() > 1 && eye.k <= TINY
}

/// Where each point is drawn; none for a course that is not shown, nor for what is too small to matter, unless it is to be kept (`keep`).
pub fn spots(graph: &Graph, eye: &Eye, only: Option<usize>, keep: impl Fn(usize) -> bool) -> Vec<Option<Spot>> {
    let (scale, tiny) = (scale_of(eye), tiny(graph, eye, only));
    graph.nodes.iter().enumerate().map(|(at, node)| {
        (graph.shown(at, only) && (!tiny || node.star || matches!(node.look, Look::Repair | Look::Current) || keep(at))).then(|| {
            let (x, y, near) = eye.project(galaxy::centre(node.course), node.place);
            Spot { x, y, r: size_of(node) * near * scale, near }
        })
    }).collect()
}

/// What is at this place of the map: the nearest point, else the middle of a galaxy.
pub fn pick(graph: &Graph, eye: &Eye, only: Option<usize>, keep: impl Fn(usize) -> bool, at: (f64, f64)) -> Option<Hit> {
    let mut best: Option<(usize, f64)> = None;
    for (n, spot) in spots(graph, eye, only, keep).iter().enumerate() {
        let Some(spot) = spot else { continue };
        let far = (spot.x - at.0).hypot(spot.y - at.1) - spot.r;
        if far <= 7.0 && best.is_none_or(|(_, least)| far < least) {
            best = Some((n, far));
        }
    }
    best.map(|(n, _)| Hit::Point(n)).or_else(|| {
        (0..graph.courses.len()).filter(|course| only.is_none_or(|only| only == *course)).find(|&course| {
            let (x, y, _) = eye.project(galaxy::centre(course), (0.0, 0.0, 0.0));
            (x - at.0).hypot(y - at.1) < eye.k * 0.09 + 6.0
        }).map(Hit::Core)
    })
}

/// How strongly each point shines: 1 for what is known once the light has come that far, 0 for what is ahead.
fn lights(scene: &Scene) -> Vec<f64> {
    let graph = scene.graph;
    let mut furthest = vec![0.0f64; graph.courses.len()];
    for node in graph.nodes.iter().filter(|node| node.look != Look::Dim) {
        furthest[node.course] = furthest[node.course].max(node.along);
    }
    graph.nodes.iter().enumerate().map(|(at, node)| {
        if node.look == Look::Dim {
            return 0.0;
        }
        let front = scene.arrived * (furthest[node.course] + 0.06);
        ((front - node.along) / 0.05).clamp(0.0, 1.0) * scene.fresh.get(&at).copied().unwrap_or(1.0)
    }).collect()
}

/// Paints, and keeps what is the same from one picture to the next.
pub struct Painter {
    glow: Stamp,
    dot: Stamp,
    /// Names as pictures, by their words and their look.
    names: HashMap<(String, Look, bool), (gdk::MemoryTexture, f64, f64)>,
    scale: f64,
    sides: HashMap<String, usize>,
}

impl Painter {
    pub fn new() -> Painter {
        Painter { glow: Stamp::glow(), dot: Stamp::dot(), names: HashMap::new(), scale: 1.0, sides: HashMap::new() }
    }

    /// `scale`: how many pixels of the screen a unit of the widget is. Whether names are still to come: then another
    /// picture is needed.
    pub fn paint(&mut self, to: &Snapshot, scene: &Scene, scale: i32) -> bool {
        let (wide, high) = ((scene.size.0 / SOFT).ceil() as usize, (scene.size.1 / SOFT).ceil() as usize);
        if wide == 0 || high == 0 {
            return false;
        }
        let keep = |at: usize| Some(at) == scene.hover || Some(at) == scene.chosen || scene.chain.contains(&at) || is_found(scene, at);
        let (spots, shine) = (spots(scene.graph, &scene.eye, scene.only, keep), lights(scene));
        let mut picture = self.wide_lights(scene, &spots, &shine).stretched((WIDE / SOFT) as usize, wide, high);
        self.far_lights(&mut picture, scene, &spots, &shine);
        self.near_lights(&mut picture, scene, &spots, &shine);
        to.append_scaled_texture(&texture(picture.pixels, wide, high), gsk::ScalingFilter::Linear, &graphene::Rect::new(0.0, 0.0, (wide as f64 * SOFT) as f32, (high as f64 * SOFT) as f32));
        lines(to, scene, &spots);
        bodies(to, scene, &spots, &shine);
        self.words(to, scene, &spots, f64::from(scale.max(1)))
    }

    /// The ground and the wide glows, smaller still: stretched they are as soft, and cost a tenth.
    fn wide_lights(&self, scene: &Scene, spots: &[Option<Spot>], shine: &[f64]) -> Picture {
        let mut picture = Picture::new((scene.size.0 / WIDE).ceil() as usize + 2, (scene.size.1 / WIDE).ceil() as usize + 2, GROUND);
        let (k, quiet) = (scene.eye.k / WIDE, if reading(scene) { 0.35 } else { 1.0 });
        let mut add = |x: f64, y: f64, radius: f64, colour: Rgb, strength: f64| picture.add(&self.glow, (x / WIDE, y / WIDE), radius, colour, strength * quiet);
        for course in shown_courses(scene) {
            let known = known_part(scene.graph, course) * scene.arrived;
            let (x, y, _) = scene.eye.project(galaxy::centre(course), (0.0, 0.0, 0.0));
            add(x, y, k * 0.55, mix(COLD, scene.accent, known), 0.12 + 0.2 * known);
            add(x, y, k * 0.17, mix((0.75, 0.80, 0.92), WHITE, known), 0.3 + 0.35 * known);
        }
        for (at, node) in scene.graph.nodes.iter().enumerate().filter(|(_, node)| node.star) {
            let Some(spot) = spots[at] else { continue };
            // Not all of one green: each star leans a little towards blue, or not.
            let colour = mix(scene.accent, (0.35, 0.82, 1.0), 0.25 + 0.25 * (node.along * 40.0).sin());
            add(spot.x, spot.y, k * 0.26 * spot.near, COLD, 0.08 * (1.0 - shine[at]));
            add(spot.x, spot.y, k * 0.30 * spot.near, colour, 0.16 * shine[at]);
        }
        picture
    }

    /// The dust, and specks far behind it.
    fn far_lights(&self, picture: &mut Picture, scene: &Scene, spots: &[Option<Spot>], shine: &[f64]) {
        // One smaller than a pixel would come and go as it moves: it is drawn larger and fainter.
        let mut add = |x: f64, y: f64, radius: f64, colour: Rgb, strength: f64| {
            let (radius, least) = (radius / SOFT, 1.4);
            picture.add(&self.dot, (x / SOFT, y / SOFT), radius.max(least), colour, strength * (radius / least).powi(2).min(1.0));
        };
        for (n, speck) in galaxy::dust(u64::MAX >> 30, 1, 240).iter().enumerate() {
            let place = ((n as f64 * 0.618_034).fract() * scene.size.0, (speck.phase * 7.0 + n as f64 * 0.381_966).fract() * scene.size.1);
            add(place.0, place.1, 2.0, DUST, 0.2 + 0.6 * speck.phase);
        }
        // Close up what goes round a star matters, not the dust.
        let (size, quiet) = (scale_of(&scene.eye), if reading(scene) { 0.12 } else { (NEAR * 0.6 / scene.eye.k).clamp(0.45, 1.0) });
        for course in shown_courses(scene) {
            let centre = galaxy::centre(course);
            for (grain, star) in scene.sky.dust.get(course).into_iter().flatten() {
                let (x, y, near) = scene.eye.project(centre, grain.place);
                let glimmer = 0.72 + 0.28 * (scene.time * 0.8 + grain.phase * TAU).sin();
                let light = star.filter(|&star| spots[star].is_some()).map_or(0.0, |star| shine[star]);
                let (colour, radius, strength) = if grain.along == galaxy::CORE {
                    (mix((0.78, 0.84, 0.94), WHITE, 0.4), grain.size * 2.7, 0.6)
                } else if light > 0.0 {
                    let colour = if grain.size > 1.3 { mix(scene.accent, WHITE, 0.7) } else { mix(scene.accent, (0.5, 1.0, 0.9), grain.phase * 0.7) };
                    (mix(DUST, colour, light), grain.size.min(1.2) * (2.0 + 2.4 * light), 0.35 + 0.6 * light)
                } else {
                    (DUST, grain.size * 2.0, if grain.along == galaxy::FIELD { 0.22 } else { 0.42 })
                };
                add(x, y, radius * near * size, colour, strength * glimmer * quiet);
            }
        }
    }

    /// The stars, what goes round them, and the lights that travel along the lines of the point asked about.
    fn near_lights(&self, picture: &mut Picture, scene: &Scene, spots: &[Option<Spot>], shine: &[f64]) {
        for (at, node) in scene.graph.nodes.iter().enumerate() {
            let Some(spot) = spots[at] else { continue };
            let quiet = if aside(scene, at) { 0.12 } else { 1.0 };
            let colour = colour_of(node, scene.accent);
            let wide = if !node.star { 2.6 } else if node.look == Look::Current { 6.0 } else { 4.2 };
            let place = (spot.x / SOFT, spot.y / SOFT);
            picture.add(&self.glow, place, spot.r * 2.0 / SOFT, COLD, 0.5 * quiet * (1.0 - shine[at]));
            picture.add(&self.glow, place, spot.r * wide * (0.6 + 0.4 * shine[at]) / SOFT, mix(colour, WHITE, 0.15), 0.95 * quiet * shine[at]);
            // Lit up just now: a burst that goes as it spreads.
            if let Some(&part) = scene.fresh.get(&at).filter(|part| **part > 0.0 && **part < 1.0) {
                picture.add(&self.glow, place, spot.r * (4.0 + 12.0 * part) / SOFT, WHITE, 1.0 - part);
            }
        }
        for (from, to, ahead) in links_of(scene) {
            let (x, y) = arc(scene, from, to, (scene.time * 0.35 + 0.6).fract());
            picture.add(&self.glow, (x / SOFT, y / SOFT), 10.0 / SOFT, if ahead { scene.accent } else { WHITE }, 0.95);
        }
    }

    /// The courses' names and then the points', each whole or not at all. Whether some are still to be made.
    fn words(&mut self, to: &Snapshot, scene: &Scene, spots: &[Option<Spot>], scale: f64) -> bool {
        if self.scale != scale {
            self.names.clear();
            self.scale = scale;
        }
        let graph = scene.graph;
        let (tiny, linked) = (tiny(graph, &scene.eye, scene.only), links_of(scene).iter().flat_map(|link| [link.0, link.1]).collect::<Vec<usize>>());
        // Which points would have a name: rank, whether it must be there, the point.
        let mut wanted: Vec<(f64, bool, usize)> = Vec::new();
        for (at, node) in graph.nodes.iter().enumerate() {
            let Some(spot) = spots[at] else { continue };
            if out_of_view(scene, spot.x, spot.y) {
                continue;
            }
            let asked = Some(at) == scene.hover || Some(at) == scene.chosen || scene.chain.contains(&at);
            let (sought, aside) = (is_found(scene, at), aside(scene, at));
            let plain = !aside && if node.star { !tiny } else { scene.eye.k > NEAR };
            // A statement close up may be a paragraph: that much is written only when it is asked for.
            if !asked && (!(sought || plain) || node.label.len() > 400) {
                continue;
            }
            let rank = 2.0 * f64::from(u8::from(sought) * 4 + u8::from(linked.contains(&at)) * 2 + u8::from(node.look != Look::Dim)) + spot.near + if node.star { 2.0 } else { 0.0 };
            let rank = if Some(at) == scene.hover { 99.0 } else if Some(at) == scene.chosen { 98.0 } else { rank };
            wanted.push((rank, asked || (node.look == Look::Current && !aside), at));
        }
        wanted.sort_by(|a, b| b.1.cmp(&a.1).then(b.0.total_cmp(&a.0)).then(a.2.cmp(&b.2)));
        let musts = wanted.iter().filter(|one| one.1).count();
        wanted.truncate(musts + NAMES);

        let (mut texts, mut all, mut made): (Vec<(String, Look, bool)>, Vec<Named>, usize) = (Vec::new(), Vec::new(), 0);
        let mut more = false;
        let mut want = |painter: &mut Painter, text: String, look: Look, must: bool, (x, y, reach, rank): (f64, f64, f64, f64)| {
            let key = (text, look, must);
            if !painter.names.contains_key(&key) {
                if !must && made >= NEW_NAMES {
                    more = true;
                    return;
                }
                made += 1;
                let Some(name) = plate(&key.0, look, must, scale) else { return };
                painter.names.insert(key.clone(), name);
            }
            let (_, wide, high) = painter.names[&key];
            if must || high <= 70.0 {
                let side = painter.sides.get(&key.0).copied();
                all.push(Named { x, y, reach, wide, high, rank: rank + if side.is_some() { 1.0 } else { 0.0 }, must, side });
            }
            texts.push(key);
        };
        for course in shown_courses(scene) {
            let (x, y, _) = scene.eye.project(galaxy::centre(course), (0.0, 0.0, 0.0));
            if out_of_view(scene, x, y) {
                continue; // its name would stick to the edge
            }
            want(self, graph.courses[course].1.clone(), Look::Current, true, (x, y, scene.eye.k * 0.05 + 4.0, 0.0));
        }
        for (rank, must, at) in wanted {
            let (Some(spot), node) = (spots[at], &graph.nodes[at]) else { continue };
            // A statement of the picked chain has its number there (1 is the base): they stand close together, so the
            // words are in the list, and here for the one that is asked about.
            let place = scene.chain.iter().position(|&one| one == at).map(|place| place + 1);
            let text = match place {
                Some(place) if Some(at) == scene.hover || Some(at) == scene.chosen => format!("{place}. {}", node.label),
                Some(place) => place.to_string(),
                None => node.label.clone(),
            };
            want(self, text, node.look, must, (spot.x, spot.y, spot.r + if node.look == Look::Repair { 9.0 } else { 5.0 }, rank));
        }
        let written = galaxy::names(&all, scene.size, scene.taken);
        self.sides = written.iter().map(|one| (texts[one.of].0.clone(), one.side)).collect();
        for one in written.iter().rev() {
            let (name, wide, high) = &self.names[&texts[one.of]];
            let whole = |at: f64| ((at * scale).round() / scale) as f32;
            to.append_texture(name, &graphene::Rect::new(whole(one.x), whole(one.y), *wide as f32, *high as f32));
        }
        // What this picture did not need goes, once there are many.
        if self.names.len() > 800 {
            let used: HashSet<&(String, Look, bool)> = texts.iter().collect();
            self.names.retain(|key, _| used.contains(key));
        }
        more
    }
}

fn out_of_view(scene: &Scene, x: f64, y: f64) -> bool {
    x < -20.0 || y < -20.0 || x > scene.size.0 + 20.0 || y > scene.size.1 + 20.0
}

fn shown_courses(scene: &Scene) -> impl Iterator<Item = usize> {
    let only = scene.only;
    (0..scene.graph.courses.len()).filter(move |course| only.is_none_or(|only| only == *course))
}

/// How much of a course's plan is known, 0 to 1.
fn known_part(graph: &Graph, course: usize) -> f64 {
    let steps = || graph.nodes.iter().filter(|node| node.course == course && node.kind == Kind::Step);
    steps().filter(|node| node.look != Look::Dim).count() as f64 / steps().count().max(1) as f64
}

/// Whether a search or a chain is being looked at: all else steps back.
fn reading(scene: &Scene) -> bool {
    scene.found.is_some() || !scene.chain.is_empty()
}

/// What was found is in the order of the points.
fn is_found(scene: &Scene, at: usize) -> bool {
    scene.found.is_some_and(|found| found.binary_search(&at).is_ok())
}

fn aside(scene: &Scene, at: usize) -> bool {
    (scene.found.is_some() && !is_found(scene, at)) || (!scene.chain.is_empty() && !scene.chain.contains(&at))
}

fn colour_of(node: &Node, accent: Rgb) -> Rgb {
    match node.look {
        Look::Repair => AMBER,
        Look::Current => WHITE,
        _ => accent,
    }
}

/// The links of the point under the pointer, else of the chosen one: from, to, and whether it leads onwards from that point.
fn links_of(scene: &Scene) -> Vec<(usize, usize, bool)> {
    let Some(at) = scene.hover.or(scene.chosen) else { return Vec::new() };
    scene.graph.edges.iter().filter(|edge| edge.link != Link::Record && (edge.from == at || edge.to == at)).map(|edge| (edge.from, edge.to, edge.from == at)).collect()
}

/// A place on the line between two points, which rises out of the plane on its way (0: at the first, 1: at the second).
fn arc(scene: &Scene, from: usize, to: usize, part: f64) -> (f64, f64) {
    let (a, b) = (&scene.graph.nodes[from], &scene.graph.nodes[to]);
    let far = (a.place.0 - b.place.0).hypot(a.place.2 - b.place.2);
    let rest = 1.0 - part;
    let on = |a: f64, middle: f64, b: f64| rest * rest * a + 2.0 * rest * part * middle + part * part * b;
    let half = |a: f64, b: f64| (a + b) / 2.0;
    let place: P3 = (on(a.place.0, half(a.place.0, b.place.0), b.place.0), on(a.place.1, half(a.place.1, b.place.1) + far * 0.35, b.place.1), on(a.place.2, half(a.place.2, b.place.2), b.place.2));
    let (x, y, _) = scene.eye.project(galaxy::centre(a.course), place);
    (x, y)
}

fn ink(colour: Rgb, alpha: f64) -> gdk::RGBA {
    gdk::RGBA::new(colour.0 as f32, colour.1 as f32, colour.2 as f32, alpha as f32)
}

/// A picture (blue, green, red, alpha) as GTK takes it.
fn texture(pixels: impl AsRef<[u8]> + Send + 'static, wide: usize, high: usize) -> gdk::MemoryTexture {
    gdk::MemoryTexture::new(wide as i32, high as i32, gdk::MemoryFormat::B8g8r8a8Premultiplied, &glib::Bytes::from_owned(pixels), wide * 4)
}

/// A line through these places.
fn line(to: &Snapshot, places: impl Iterator<Item = (f64, f64)>, wide: f32, colour: gdk::RGBA) {
    let path = gsk::PathBuilder::new();
    for (n, (x, y)) in places.enumerate() {
        if n == 0 { path.move_to(x as f32, y as f32) } else { path.line_to(x as f32, y as f32) }
    }
    let stroke = gsk::Stroke::new(wide);
    stroke.set_line_join(gsk::LineJoin::Round);
    to.append_stroke(&path.to_path(), &stroke, &colour);
}

/// Orbits, the links of the point that is asked about, and the picked chain.
fn lines(to: &Snapshot, scene: &Scene, spots: &[Option<Spot>]) {
    let eye = &scene.eye;
    let orbit = |of: usize, far: f64, alpha: f64| {
        let node = &scene.graph.nodes[of];
        let round = (0..=48).map(|n| {
            let (sin, cos) = (f64::from(n) / 48.0 * TAU).sin_cos();
            let (x, y, _) = eye.project(galaxy::centre(node.course), (node.place.0 + far * cos, node.place.1, node.place.2 + far * sin));
            (x, y)
        });
        line(to, round, 1.0, ink(WHITE, alpha));
    };
    let room = NEAR * 0.1;
    let there = |at: usize| spots[at].is_some_and(|spot| !aside(scene, at) && spot.x > -room && spot.y > -room && spot.x < scene.size.0 + room && spot.y < scene.size.1 + room);
    for &(of, far) in &scene.sky.orbits {
        let asked = Some(of) == scene.hover || Some(of) == scene.chosen || scene.graph.nodes[of].look == Look::Current;
        if there(of) && (asked || eye.k > NEAR * 0.6) {
            orbit(of, far, if asked { 0.16 } else { 0.07 });
        }
    }
    // The step being taught has orbits whatever goes round it: it is not known by its colour alone.
    for (at, node) in scene.graph.nodes.iter().enumerate().filter(|(at, node)| node.look == Look::Current && there(*at)) {
        let far = if node.star { 1.0 } else { 0.3 };
        orbit(at, 0.036 * far, 0.3);
        orbit(at, 0.046 * far, 0.18);
    }
    for (from, on, onwards) in links_of(scene) {
        let (colour, way): (_, Vec<(f64, f64)>) = (ink(if onwards { scene.accent } else { WHITE }, 0.6), (0..=28).map(|n| arc(scene, from, on, f64::from(n) / 28.0)).collect());
        line(to, way.iter().copied(), 1.5, colour);
        // Which way it leads is told by more than its colour and the light on it: an arrowhead before the point it leads to.
        let end = way[28];
        let room = spots[on].map_or(0.0, |spot| spot.r) + 5.0;
        if let Some(&tip) = way[..28].iter().rev().find(|at| (at.0 - end.0).hypot(at.1 - end.1) > room) {
            let long = (end.0 - tip.0).hypot(end.1 - tip.1);
            let (x, y) = ((end.0 - tip.0) / long * 7.0, (end.1 - tip.1) / long * 7.0);
            line(to, [(tip.0 - x - y * 0.6, tip.1 - y + x * 0.6), tip, (tip.0 - x + y * 0.6, tip.1 - y - x * 0.6)].into_iter(), 1.8, colour);
        }
    }
    if scene.chain.len() > 1 {
        line(to, scene.chain.iter().filter_map(|&at| spots.get(at).copied().flatten()).map(|spot| (spot.x, spot.y)), 2.0, ink(scene.accent, 0.95));
    }
}

/// The points themselves: filled when known, a ring when ahead, an amber ring round what is to repair.
fn bodies(to: &Snapshot, scene: &Scene, spots: &[Option<Spot>], shine: &[f64]) {
    let round = |x: f64, y: f64, r: f64| gsk::RoundedRect::from_rect(graphene::Rect::new((x - r) as f32, (y - r) as f32, (r * 2.0) as f32, (r * 2.0) as f32), r as f32);
    let disc = |x: f64, y: f64, r: f64, colour: gdk::RGBA| {
        let round = round(x, y, r);
        to.push_rounded_clip(&round);
        to.append_color(&colour, round.bounds());
        to.pop();
    };
    let ring = |x: f64, y: f64, r: f64, wide: f32, colour: gdk::RGBA| to.append_border(&round(x, y, r + f64::from(wide) / 2.0), &[wide; 4], &[colour; 4]);
    for (at, node) in scene.graph.nodes.iter().enumerate() {
        let Some(Spot { x, y, r, .. }) = spots[at] else { continue };
        if x < -40.0 || y < -40.0 || x > scene.size.0 + 40.0 || y > scene.size.1 + 40.0 {
            continue;
        }
        let quiet = if aside(scene, at) { 0.12 } else { 1.0 };
        if shine[at] > 0.5 {
            disc(x, y, (r * 0.55).max(1.0), ink(if node.kind == Kind::Step { WHITE } else { mix(colour_of(node, scene.accent), WHITE, 0.6) }, quiet));
        } else {
            ring(x, y, r.max(1.2), if node.star { 1.3 } else { 0.9 }, ink((0.63, 0.69, 0.80), 0.75 * quiet));
        }
        if node.look == Look::Repair {
            let far = if node.star { r + 4.0 + (scene.time * 3.0).sin() } else { r + 1.5 };
            ring(x, y, far, if node.star { 1.8 } else { 1.2 }, ink(AMBER, 0.95 * quiet));
        }
        if Some(at) == scene.chosen {
            ring(x, y, r + 9.0, 1.0, ink(WHITE, 0.6));
        }
    }
}

/// Words in lines no wider than this; a word wider than a whole line is broken where it reaches the edge.
pub fn wrapped(text: &str, width: f64, measure: impl Fn(&str) -> f64) -> Vec<String> {
    let mut lines: Vec<String> = Vec::new();
    for word in text.split_whitespace() {
        match lines.last_mut() {
            Some(line) if measure(&format!("{line} {word}")) <= width => {
                line.push(' ');
                line.push_str(word);
            }
            _ => {
                let mut rest = word;
                while measure(rest) > width {
                    // The longest start that fits, at least one letter.
                    let cut = rest.char_indices().skip(1).map(|(at, _)| at).take_while(|&at| measure(&rest[..at]) <= width).last()
                        .unwrap_or_else(|| rest.char_indices().nth(1).map_or(rest.len(), |(at, _)| at));
                    lines.push(rest[..cut].to_string());
                    rest = &rest[cut..];
                }
                if !rest.is_empty() {
                    lines.push(rest.to_string());
                }
            }
        }
    }
    lines
}

/// One line of text laid out by Pango: letters a font lacks (other scripts, emoji) come from one that has
/// them, which cairo's own text cannot do. Drawn with `ink_at`/`outline_at`, measured with `advance`.
pub fn text_line(cr: &cairo::Context, text: &str, bold: bool, size: f64) -> pango::Layout {
    let layout = pangocairo::functions::create_layout(cr);
    let mut font = pango::FontDescription::from_string(FONT);
    font.set_weight(if bold { pango::Weight::Bold } else { pango::Weight::Normal });
    font.set_absolute_size(size * f64::from(pango::SCALE));
    layout.set_font_description(Some(&font));
    layout.set_text(text);
    layout
}

/// How far the line reaches across.
pub fn advance(layout: &pango::Layout) -> f64 {
    f64::from(layout.extents().1.width()) / f64::from(pango::SCALE)
}

/// Where the top of the line goes for its baseline to sit at `y`, as cairo's own text is placed.
fn top_for(layout: &pango::Layout, x: f64, y: f64, cr: &cairo::Context) {
    cr.move_to(x, y - f64::from(layout.baseline()) / f64::from(pango::SCALE));
}

/// Fill the line with the current colour, its baseline at `y`.
pub fn ink_at(cr: &cairo::Context, layout: &pango::Layout, x: f64, y: f64) {
    top_for(layout, x, y, cr);
    pangocairo::functions::show_layout(cr, layout);
}

/// The line's outline as the current path (for a stroke under it), its baseline at `y`.
pub fn outline_at(cr: &cairo::Context, layout: &pango::Layout, x: f64, y: f64) {
    top_for(layout, x, y, cr);
    pangocairo::functions::layout_path(cr, layout);
}

/// A name as a picture of its own, and its size: on a plate when it must be read, else with a dark outline.
fn plate(text: &str, look: Look, must: bool, scale: f64) -> Option<(gdk::MemoryTexture, f64, f64)> {
    const LINE: f64 = 16.0;
    let ink = |cr: &cairo::Context, colour: Rgb, alpha: f64| cr.set_source_rgba(colour.0, colour.1, colour.2, alpha);
    let size = if must { 13.0 } else { 12.5 };
    let probe = cairo::Context::new(cairo::ImageSurface::create(cairo::Format::ARgb32, 1, 1).ok()?).ok()?;
    let measure = |text: &str| advance(&text_line(&probe, text, must, size));
    let lines = wrapped(text, if text.chars().count() > 90 { 300.0 } else { 160.0 }, measure);
    let (across, down) = if must { (7.0, 4.0) } else { (3.0, 2.0) };
    let (wide, high) = (lines.iter().map(|line| measure(line)).fold(0.0, f64::max) + across * 2.0, lines.len() as f64 * LINE + down * 2.0);
    let (across_pixels, down_pixels) = ((wide * scale).ceil() as usize, (high * scale).ceil() as usize);
    let surface = cairo::ImageSurface::create(cairo::Format::ARgb32, across_pixels as i32, down_pixels as i32).ok()?;
    surface.set_device_scale(scale, scale);
    let cr = cairo::Context::new(&surface).ok()?;
    if must {
        let r = 6.0;
        for (x, y, turn) in [(wide - r, r, 0.75), (wide - r, high - r, 0.0), (r, high - r, 0.25), (r, r, 0.5)] {
            cr.arc(x, y, r, turn * TAU, (turn + 0.25) * TAU);
        }
        ink(&cr, (0.024, 0.031, 0.043), 0.86);
        let _ = cr.fill();
    }
    let colour = match look {
        Look::Repair => mix(AMBER, WHITE, 0.25),
        Look::Dim if !must => (0.66, 0.70, 0.76),
        _ => (0.93, 0.94, 0.96),
    };
    cr.set_line_join(cairo::LineJoin::Round);
    for (n, line) in lines.iter().enumerate() {
        let layout = text_line(&cr, line, must, size);
        let (x, y) = ((wide - advance(&layout)) / 2.0, down + n as f64 * LINE + 12.0);
        if !must {
            outline_at(&cr, &layout, x, y);
            ink(&cr, (0.02, 0.027, 0.04), 0.85);
            cr.set_line_width(4.0);
            let _ = cr.stroke();
        }
        ink(&cr, colour, 1.0);
        ink_at(&cr, &layout, x, y);
    }
    drop(cr);
    Some((texture(surface.take_data().ok()?, across_pixels, down_pixels), across_pixels as f64 / scale, down_pixels as f64 / scale))
}

/// Where the keys lead from a point.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Go {
    Back,
    On,
    /// To what it builds on.
    Base,
    /// To what builds on it.
    Over,
    /// Into what goes round a star: its unit's first step, else its first record.
    In,
}

/// The point a key leads to: along the arm (what goes round a star: among its like), or along a link.
pub fn next(graph: &Graph, from: Option<usize>, go: Go, only: Option<usize>) -> Option<usize> {
    let Some(node) = from.and_then(|at| graph.nodes.get(at)) else {
        // Nothing is chosen yet: where the owner is, else where it all begins.
        let stars = || (0..graph.nodes.len()).filter(|&at| graph.shown(at, only) && graph.nodes[at].star);
        return stars().find(|&at| graph.nodes[at].look == Look::Current).or_else(|| stars().min_by(|&a, &b| graph.nodes[a].course.cmp(&graph.nodes[b].course).then(graph.nodes[a].along.total_cmp(&graph.nodes[b].along))));
    };
    let from = from?;
    let mut like: Vec<usize> = (0..graph.nodes.len()).filter(|&at| {
        let other = &graph.nodes[at];
        other.course == node.course && other.star == node.star && (node.star || (other.group == node.group && other.kind == node.kind && other.step == node.step))
    }).collect();
    like.sort_by(|&a, &b| graph.nodes[a].along.total_cmp(&graph.nodes[b].along));
    let at = like.iter().position(|&one| one == from)?;
    let link = |found: fn(&crate::map::Edge, usize) -> Option<usize>| graph.edges.iter().filter(|edge| edge.link != Link::Record).find_map(|edge| found(edge, from));
    match go {
        Go::Back => at.checked_sub(1).map(|at| like[at]),
        Go::On => like.get(at + 1).copied(),
        // A record leads to its step, a unit's first step to its unit.
        Go::Base => link(|edge, from| (edge.to == from).then_some(edge.from)).or(node.step).or_else(|| {
            (!node.star).then(|| graph.nodes.iter().position(|other| other.star && other.course == node.course && other.group == node.group)).flatten()
        }),
        Go::Over => link(|edge, from| (edge.from == from).then_some(edge.to)),
        Go::In => (0..graph.nodes.len())
            .filter(|&at| graph.shown(at, only))
            .filter(|&at| {
                let other = &graph.nodes[at];
                other.step == Some(from) || (node.star && !other.star && other.kind == Kind::Step && other.course == node.course && other.group == node.group)
            })
            .min_by(|&a, &b| (graph.nodes[a].kind != Kind::Step).cmp(&(graph.nodes[b].kind != Kind::Step)).then(graph.nodes[a].along.total_cmp(&graph.nodes[b].along))),
    }
}

/// The places to have in view: the whole of each galaxy shown, or only these points.
pub fn outline(graph: &Graph, eye: &Eye, only: Option<usize>, these: Option<&[usize]>) -> Vec<(f64, f64)> {
    match these {
        Some(these) => these.iter().filter_map(|&at| graph.nodes.get(at)).map(|node| {
            let (x, y, _) = eye.flat(galaxy::centre(node.course), node.place);
            (x, y)
        }).collect(),
        None => (0..graph.courses.len()).filter(|course| only.is_none_or(|only| only == *course)).flat_map(|course| eye.rim(galaxy::centre(course))).collect(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_in_other_scripts_get_letters_from_a_font_that_has_them() {
        let cr = cairo::Context::new(cairo::ImageSurface::create(cairo::Format::ARgb32, 1, 1).unwrap()).unwrap();
        let (short, long) = (text_line(&cr, "Subnets", false, 12.5), text_line(&cr, "Subnets and routing", false, 12.5));
        assert!(advance(&short) > 20.0 && advance(&long) > advance(&short) && advance(&text_line(&cr, "Subnets", true, 13.0)) > advance(&short));
        // Hebrew is never in the sans font itself: a box unless Pango finds another (where one is installed).
        let hebrew = std::process::Command::new("fc-list").arg(":lang=he").output().is_ok_and(|out| !out.stdout.is_empty());
        if hebrew {
            assert_eq!(text_line(&cr, "רשתות", false, 12.5).unknown_glyphs_count(), 0);
        }
    }
    use crate::map::{Course, Record, Step};

    fn step(key: &str, title: &str, parent: &str, state: &str, needs: &[&str]) -> Step {
        Step { key: key.into(), parent: parent.into(), title: title.into(), state: state.into(), needs: needs.iter().map(|one| one.to_string()).collect(), ..Step::default() }
    }

    fn small() -> Graph {
        let record = |id: u64, kind: &str, step: &str, members: &[u64]| Record { id, step: step.into(), kind: kind.into(), text: format!("{kind} {id}"), members: members.to_vec(), ..Record::default() };
        let one = Course { id: 1, title: "One".into(), steps: vec![step("a", "A", "", "known", &[]), step("b", "B", "", "teaching", &["a"]), step("c", "C", "", "", &["b"]), step("b.1", "B one", "b", "", &[]), step("b.2", "B two", "b", "", &["b.1"])],
                           records: vec![record(1, "proposition", "a", &[]), record(2, "proposition", "a", &[]), record(3, "chain", "a", &[1, 2])], ..Course::default() };
        Graph::build(&[one, Course { id: 2, title: "Two".into(), steps: vec![step("x", "X", "", "", &[])], ..Course::default() }])
    }

    fn at(graph: &Graph, id: &str) -> usize {
        graph.nodes.iter().position(|node| node.id == id).unwrap()
    }

    #[test]
    fn the_nearest_of_two_points_is_the_one_pointed_at() {
        let graph = small();
        let eye = Eye { k: 500.0, x: 600.0, y: 400.0, ..Eye::default() };
        let spots = spots(&graph, &eye, None, |_| false);
        for (n, spot) in spots.iter().enumerate() {
            let spot = spot.unwrap();
            assert_eq!(pick(&graph, &eye, None, |_| false, (spot.x, spot.y)), Some(Hit::Point(n)));
        }
        let other = spots[at(&graph, "2:s:x")].unwrap();
        assert_eq!(pick(&graph, &eye, Some(0), |_| false, (other.x, other.y)), None); // the other course is not there to be clicked
        assert_eq!(pick(&graph, &eye, None, |_| false, (600.0, 400.0)), Some(Hit::Core(0)));
        assert_eq!(pick(&graph, &eye, Some(1), |_| false, (600.0, 400.0)), None);
        // Two small galaxies: what goes round their stars is not drawn, nor clicked, unless it is asked about.
        let (far, record) = (Eye { k: 150.0, ..eye }, at(&graph, "1:r:1"));
        assert!(super::spots(&graph, &far, None, |_| false)[record].is_none() && super::spots(&graph, &far, None, |at| at == record)[record].is_some());
        assert!(super::spots(&graph, &far, Some(0), |_| false)[record].is_some() && super::spots(&graph, &far, None, |_| false)[at(&graph, "1:s:a")].is_some());
    }

    #[test]
    fn the_keys_go_along_the_arm_and_along_the_links() {
        let graph = small();
        let go = |from: &str, go: Go| next(&graph, Some(at(&graph, from)), go, None).map(|to| graph.nodes[to].id.clone());
        assert_eq!((go("1:s:a", Go::On), go("1:s:b", Go::Back), go("1:s:a", Go::Back), go("1:s:c", Go::On)), (Some("1:s:b".into()), Some("1:s:a".into()), None, None));
        assert_eq!((go("1:s:b", Go::Base), go("1:s:b", Go::Over), go("1:s:a", Go::Base)), (Some("1:s:a".into()), Some("1:s:c".into()), None));
        assert_eq!((go("1:s:b.1", Go::On), go("1:s:b.1", Go::Base), go("1:s:b.2", Go::Base)), (Some("1:s:b.2".into()), Some("1:s:b".into()), Some("1:s:b.1".into())));
        assert_eq!((go("1:r:1", Go::On), go("1:r:1", Go::Base)), (Some("1:r:2".into()), Some("1:s:a".into())));
        assert_eq!(next(&graph, None, Go::On, None), Some(at(&graph, "1:s:b"))); // nothing chosen: where the owner is
        assert_eq!(next(&graph, None, Go::On, Some(1)), Some(at(&graph, "2:s:x")));
        assert_eq!(next(&Graph::default(), None, Go::On, None), None);
        assert_eq!(next(&graph, Some(999), Go::Back, None), Some(at(&graph, "1:s:b")));
        // Into what goes round a star: its unit's first step, or its first record; nothing round it, nowhere.
        assert_eq!((go("1:s:b", Go::In), go("1:s:a", Go::In), go("1:s:c", Go::In)), (Some("1:s:b.1".into()), Some("1:r:1".into()), None));
        assert_eq!(go("1:s:c", Go::Over), None);
        assert_eq!(go("1:r:1", Go::In), None);
    }

    #[test]
    fn the_light_comes_from_the_rim_and_only_to_what_is_known() {
        let graph = small();
        let (sky, fresh) = (Sky::of(&graph), HashMap::from([(0usize, 0.25)]));
        let shine = |arrived: f64, fresh: &HashMap<usize, f64>| lights(&Scene { graph: &graph, sky: &sky, eye: Eye::default(), size: (10.0, 10.0), only: None, hover: None, chosen: None, chain: &[], found: None, accent: WHITE, time: 0.0, arrived, fresh, taken: &[] });
        let none = HashMap::new();
        assert!(shine(0.0, &none).iter().all(|light| *light == 0.0));
        let (a, b, c) = (at(&graph, "1:s:a"), at(&graph, "1:s:b"), at(&graph, "1:s:c"));
        let half = shine(0.5, &none);
        assert!(half[a] == 1.0 && half[b] < 1.0);
        let all = shine(1.0, &none);
        assert_eq!((all[a], all[b], all[c]), (1.0, 1.0, 0.0));
        assert_eq!(shine(1.0, &fresh)[a], 0.25);
    }

    #[test]
    fn a_name_is_wrapped_and_a_word_too_long_for_a_line_is_broken() {
        let measure = |text: &str| text.chars().count() as f64;
        assert_eq!(wrapped("Network access and management", 14.0, measure), ["Network access", "and management"]);
        assert_eq!(wrapped("Elektrizitätswirtschafts now", 10.0, measure), ["Elektrizit", "ätswirtsch", "afts now"]);
        assert!(wrapped(&"w".repeat(140), 30.0, measure).iter().all(|line| line.chars().count() <= 30));
        assert!(wrapped("  ", 10.0, measure).is_empty());
    }

    /// Not a check: pictures of made-up courses, to be looked at.
    /// `SKY=/some/folder cargo test sky::tests::pictures -- --ignored` (GTK draws them off screen: no window is opened)
    #[test]
    #[ignore]
    fn pictures() {
        let Ok(folder) = std::env::var("SKY") else { return };
        gtk4::init().unwrap();
        let renderer = gsk::GLRenderer::new();
        renderer.realize_for_display(&gdk::Display::default().unwrap()).unwrap();
        const TITLES: [&str; 28] = ["The OSI reference model", "Networking appliances, applications and functions", "Copper cabling, connectors", "Fiber optics, transceivers", "Wireless media: 802.11", "Network topologies, architectures", "Common ports I: file transfer", "Common ports II: web, email", "Common ports III: network services", "Traffic types: unicast, multicast", "IPv4 addressing, CIDR", "Switching: VLANs, 802.1Q", "Routing technologies", "Network services: DHCP, DNS", "Wireless devices, channels", "Physical installations", "Network access and management", "Network monitoring: SNMP", "Organizational processes", "Security fundamentals", "Identity and access management", "Network-based attacks", "Social engineering", "Security features and defence", "Network tools and commands", "Troubleshooting cabling", "Troubleshooting network services", "Troubleshooting performance"];
        let course = |id: u64, title: &str, many: usize, known: usize, parts: usize| {
            let key = |n: usize| format!("k{n}");
            let state = |n: usize| if n == 9 && known > 9 { "to repair" } else if n < known { "checked" } else if n == known && known > 0 { "teaching" } else { "" };
            let mut steps: Vec<Step> = (0..many).map(|n| { let need = [key(n.saturating_sub(1)), key(n.saturating_sub(3))]; step(&key(n), TITLES[n % 28], "", state(n), &if n == 0 { vec![] } else { vec![need[0].as_str(), need[1].as_str()] }) }).collect();
            for n in 0..many { for part in 0..parts { steps.push(step(&format!("{}.{part}", key(n)), &format!("Part {} of it", part + 1), &key(n), if n < known || (n == known && part < 2) { "checked" } else { "" }, &[])); } }
            let mut records: Vec<Record> = (0..known * 3).map(|n| Record { id: n as u64 + 1, step: key(n / 3), kind: if n % 7 == 5 { "confusion" } else { "proposition" }.into(), repaired: n % 2 == 0, text: format!("Statement {n}: each frame is forwarded only on the port where its address was last seen."), ..Record::default() }).collect();
            if known > 3 { records.extend((901..=902).map(|id| Record { id, step: key(1), kind: "proposition".into(), text: format!("Statement {id} of the same step, one line of reasoning."), ..Record::default() })); records.push(Record { id: 900, step: key(1), kind: "chain".into(), text: "Why a switch forwards".into(), members: vec![4, 5, 901, 902], ..Record::default() }); }
            Course { id, title: title.into(), units: parts > 0, open: true, steps, records }
        };
        let one = |known: usize| vec![course(3, "Pass Network+", 28, known, 0)];
        let green = (0.31, 0.94, 0.55);
        let none = HashMap::new();
        type Look<'a> = (&'a str, Vec<Course>, (f64, f64), &'a dyn Fn(&Graph, &mut Scene));
        let sets: Vec<Look> = vec![
            ("one", one(0), (1245.0, 785.0), &|_, _| {}), ("half", one(12), (1245.0, 785.0), &|_, _| {}), ("near", one(25), (1640.0, 1000.0), &|_, _| {}), ("narrow", one(12), (620.0, 700.0), &|_, _| {}),
            ("arriving", one(25), (1245.0, 785.0), &|_, scene| scene.arrived = 0.45),
            ("chosen", one(12), (1245.0, 785.0), &|_, scene| scene.chosen = Some(12)), ("hover", one(12), (1245.0, 785.0), &|_, scene| scene.hover = Some(3)),
            ("units", vec![course(4, "Networks", 12, 5, 8)], (1245.0, 785.0), &|_, _| {}),
            ("close", vec![course(4, "Networks", 12, 5, 8)], (1245.0, 785.0), &|graph, scene| { let (x, y, _) = scene.eye.project((0.0, 0.0), graph.nodes[5].place); scene.eye = scene.eye.zoomed(4.5, (x, y)); (scene.eye.x, scene.eye.y) = (scene.eye.x + 620.0 - x, scene.eye.y + 390.0 - y); }),
            ("three", vec![course(1, "Networks", 12, 5, 8), course(2, "Algorithms", 10, 10, 0), course(5, "Backups", 5, 1, 0)], (1245.0, 785.0), &|_, _| {}),
            ("eight", (1..9).map(|id| course(id, "A course", 10, id as usize, 0)).collect(), (1245.0, 785.0), &|_, _| {}),
            ("chain", one(12), (1245.0, 785.0), &|graph, scene| scene.chain = Vec::leak(graph.chains[0].nodes.clone())), ("search", one(12), (1245.0, 785.0), &|graph, scene| scene.found = Some(Vec::leak(graph.found("network", None)))),
            ("blue", one(12), (1245.0, 785.0), &|_, scene| scene.accent = (0.35, 0.65, 1.0)), ("red", one(12), (1245.0, 785.0), &|_, scene| scene.accent = (1.0, 0.35, 0.35)),
            ("single", vec![course(1, "Tiny", 1, 1, 0)], (1245.0, 785.0), &|_, _| {}), ("empty", vec![], (1245.0, 785.0), &|_, _| {}),
        ];
        for (name, courses, size, change) in sets {
            let graph = Graph::build(&courses);
            let sky = Sky::of(&graph);
            let eye = Eye::default();
            let eye = eye.fitted(&outline(&graph, &eye, None, None), size, 900.0);
            let mut scene = Scene { graph: &graph, sky: &sky, eye, size, only: None, hover: None, chosen: None, chain: &[], found: None, accent: green, time: 1.0, arrived: 1.0, fresh: &none, taken: &[] };
            change(&graph, &mut scene);
            let mut painter = Painter::new();
            while painter.paint(&Snapshot::new(), &scene, 1) {} // until every name is there
            let snapshot = Snapshot::new();
            painter.paint(&snapshot, &scene, 1);
            let bounds = graphene::Rect::new(0.0, 0.0, size.0 as f32, size.1 as f32);
            renderer.render_texture(snapshot.to_node().unwrap(), Some(&bounds)).save_to_png(format!("{folder}/{name}.png")).unwrap();
        }
        renderer.unrealize();
    }

    /// Not a check: what a picture costs with GTK's own share, off screen. `cargo test --release sky::tests::cost -- --ignored --nocapture`
    #[test]
    #[ignore]
    fn cost() {
        if gtk4::init().is_err() { return; }
        let spent = || { let line = std::fs::read_to_string("/proc/self/stat").unwrap(); let all: Vec<f64> = line.rsplit(')').next().unwrap().split_whitespace().skip(11).take(2).map(|one| one.parse().unwrap()).collect(); (all[0] + all[1]) * 10.0 };
        let steps: Vec<Step> = (0..28).map(|n| step(&format!("k{n}"), "Some step of it", "", if n < 25 { "checked" } else { "" }, &[])).collect();
        let graph = Graph::build(&[Course { id: 3, title: "One".into(), steps, ..Course::default() }]);
        let (sky, none, size) = (Sky::of(&graph), HashMap::new(), (1640.0, 1000.0));
        let eye = Eye::default().fitted(&outline(&graph, &Eye::default(), None, None), size, 900.0);
        let mut painter = Painter::new();
        let bounds = graphene::Rect::new(0.0, 0.0, 1640.0, 1000.0);
        let renderers: [gsk::Renderer; 2] = [gsk::GLRenderer::new().upcast(), gsk::CairoRenderer::new().upcast()];
        for renderer in renderers {
            if renderer.realize_for_display(&gdk::Display::default().unwrap()).is_err() { continue; }
            for how in ["all", "the picture alone"] {
                let mut began = 0.0;
                for n in 0..330 {
                    if n == 30 { began = spent(); }
                    let turn = f64::from(n) * 0.001;
                    let scene = Scene { graph: &graph, sky: &sky, eye: Eye { yaw: turn, ..eye }, size, only: None, hover: None, chosen: None, chain: &[], found: None, accent: (0.3, 0.9, 0.5), time: turn, arrived: 1.0, fresh: &none, taken: &[] };
                    let snapshot = Snapshot::new();
                    painter.paint(&snapshot, &scene, 1);
                    let node = snapshot.to_node().unwrap();
                    if how == "all" { std::hint::black_box(renderer.render_texture(&node, Some(&bounds))); }
                }
                println!("{} {how}: {:.2} ms of CPU a picture", renderer.type_(), (spent() - began) / 300.0);
            }
            renderer.unrealize();
        }
    }

    /// Not a check: how long the longest picture of a search with hundreds of hits takes, and how many until all names are there.
    #[test]
    #[ignore]
    fn crowd() {
        gtk4::init().unwrap();
        let records = (0..400u64).map(|id| Record { id, step: format!("k{}", id % 28), kind: "proposition".into(), text: format!("Statement {id}: the frame is forwarded only on the port where the address was last seen."), ..Record::default() }).collect();
        let graph = Graph::build(&[Course { id: 3, title: "One".into(), steps: (0..28).map(|n| step(&format!("k{n}"), &format!("The step {n}"), "", "checked", &[])).collect(), records, ..Course::default() }]);
        let (sky, none, size, found) = (Sky::of(&graph), HashMap::new(), (1640.0, 1000.0), graph.found("th", None));
        let eye = Eye::default().fitted(&outline(&graph, &Eye::default(), None, None), size, 900.0);
        let scene = Scene { graph: &graph, sky: &sky, eye, size, only: None, hover: None, chosen: None, chain: &[], found: Some(&found), accent: WHITE, time: 0.0, arrived: 1.0, fresh: &none, taken: &[] };
        let (mut painter, mut times) = (Painter::new(), Vec::new());
        loop {
            let began = std::time::Instant::now();
            let more = painter.paint(&Snapshot::new(), &scene, 1);
            times.push(began.elapsed().as_secs_f64() * 1000.0);
            if !more { break; }
        }
        println!("{} hits: {} pictures, the longest {:.1} ms, the last {:.1} ms", found.len(), times.len(), times.iter().copied().fold(0.0, f64::max), times[times.len() - 1]);
        assert!(times.len() < 30);
    }

    #[test]
    fn every_grain_has_its_star_and_every_planet_its_orbit() {
        let graph = small();
        let sky = Sky::of(&graph);
        assert_eq!(sky.dust.len(), 2);
        assert!(sky.dust[0].iter().all(|(grain, star)| (grain.along <= 1.0) == star.is_some() && star.is_none_or(|star| graph.nodes[star].course == 0 && graph.nodes[star].star)));
        let (a, b) = (at(&graph, "1:s:a"), at(&graph, "1:s:b"));
        assert_eq!(sky.orbits.iter().map(|one| one.0).collect::<Vec<_>>(), [a, b]); // two records on one ring, two steps on one ring
        assert!(Sky::of(&Graph::default()).dust.is_empty());
    }
}
