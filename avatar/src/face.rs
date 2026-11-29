//! Blinking.
//!
//! His face is part of the drawn frames, so a blink is made by code: for every frame, a small
//! patch that paints the screen's colour over each eye and draws a thin closed line instead. Showing
//! the patch for a moment is the blink. Like the glitch marks, the patches are made once at start.
//!
//! The eyes are found, not configured pixel by pixel: inside the clip's `eyeRegion`, every dark
//! shape that does not touch the region's edge is part of the face (the screen's dark frame does
//! touch it and is ignored). Shapes above one another belong to one eye (brow above, eye below);
//! the lowest one is the eye that closes.

use crate::clips::Rect;
use crate::glitch::Layer;

const DARK: u32 = 90; // average of the colour channels below this: a dark shape
const SOLID: u8 = 200;
const MIN_SHAPE: usize = 12;
const LID: [u8; 4] = [18, 18, 18, 255];

struct Shape {
    pixels: Vec<(usize, usize)>,
    left: usize,
    right: usize,
    top: usize,
    bottom: usize,
}

/// The dark shapes inside the region that do not touch its edge.
fn shapes(frame: &[u8], width: usize, x0: usize, y0: usize, x1: usize, y1: usize) -> Vec<Shape> {
    let dark = |x: usize, y: usize| {
        let px = &frame[(y * width + x) * 4..(y * width + x) * 4 + 4];
        px[3] >= SOLID && (px[0] as u32 + px[1] as u32 + px[2] as u32) / 3 < DARK
    };
    connected(&dark, x0, y0, x1, y1).into_iter().filter(|s| !s.touches(x0, y0, x1, y1) && s.pixels.len() >= MIN_SHAPE).collect()
}

impl Shape {
    fn touches(&self, x0: usize, y0: usize, x1: usize, y1: usize) -> bool {
        self.left == x0 || self.top == y0 || self.right == x1 - 1 || self.bottom == y1 - 1
    }
}

/// Every group of touching pixels for which `wanted` is true, inside the region.
fn connected(wanted: &dyn Fn(usize, usize) -> bool, x0: usize, y0: usize, x1: usize, y1: usize) -> Vec<Shape> {
    let dark = wanted;
    let (w, h) = (x1 - x0, y1 - y0);
    let mut seen = vec![false; w * h];
    let mut found = Vec::new();
    for sy in y0..y1 {
        for sx in x0..x1 {
            if seen[(sy - y0) * w + (sx - x0)] || !dark(sx, sy) {
                continue;
            }
            seen[(sy - y0) * w + (sx - x0)] = true;
            let mut shape = Shape { pixels: vec![], left: sx, right: sx, top: sy, bottom: sy };
            let mut stack = vec![(sx, sy)];
            while let Some((x, y)) = stack.pop() {
                shape.pixels.push((x, y));
                shape.left = shape.left.min(x);
                shape.right = shape.right.max(x);
                shape.top = shape.top.min(y);
                shape.bottom = shape.bottom.max(y);
                let neighbours = [(x.wrapping_sub(1), y), (x + 1, y), (x, y.wrapping_sub(1)), (x, y + 1)];
                for (nx, ny) in neighbours {
                    if nx >= x0 && nx < x1 && ny >= y0 && ny < y1 && !seen[(ny - y0) * w + (nx - x0)] && dark(nx, ny) {
                        seen[(ny - y0) * w + (nx - x0)] = true;
                        stack.push((nx, ny));
                    }
                }
            }
            found.push(shape);
        }
    }
    found
}

// --- a blank screen to draw on ------------------------------------------------------------------
//
// Newer animations come with his TV screen empty and his tie dark. What is on the screen (his face,
// a loading wheel, the glitches) and whether the tie is lit is then drawn by code, per state,
// instead of being part of the picture.

const BRIGHT: u32 = 232;
/// Darker than this is the tie's own black (its letters are only a little lighter); a letter is at
/// most this many pixels from that black on each side.
const TIE_DARK: u32 = 34;
const TIE_REACH: isize = 12;
/// The upper part of the tie that is its knot, in percent of the tie's height.
const TIE_KNOT_PERCENT: usize = 24;

/// His empty screen in this frame: the box around the largest bright area inside `region` (which
/// is roughly where his head is). None when there is no such area of a sensible size.
pub fn screen_box(frame: &[u8], width: usize, height: usize, region: Rect) -> Option<Rect> {
    if frame.len() < width * height * 4 {
        return None;
    }
    let (x0, y0, x1, y1) = clip_region(region, width, height)?;
    let bright = |x: usize, y: usize| {
        let px = &frame[(y * width + x) * 4..(y * width + x) * 4 + 4];
        px[3] >= SOLID && (px[0] as u32 + px[1] as u32 + px[2] as u32) / 3 >= BRIGHT
    };
    let largest = connected(&bright, x0, y0, x1, y1).into_iter().max_by_key(|s| s.pixels.len())?;
    let (w, h) = (largest.right - largest.left + 1, largest.bottom - largest.top + 1);
    // A real screen is a good part of the head and mostly filled; a highlight on the frame is not.
    (w >= 12 && h >= 8 && largest.pixels.len() * 10 >= w * h * 6).then_some((largest.left as i32, largest.top as i32, w as i32, h as i32))
}

/// Where his tie is when the clip does not say: under his screen, a little to its left (his head
/// sits to the right of his neck in the drawings), about one and a half screens tall.
pub fn tie_below(screen: Rect, width: usize, height: usize) -> Rect {
    let (x, y, w, h) = screen;
    let (width, height) = (width as i32, height as i32);
    let (left, top) = ((x + w * 2 / 100).clamp(0, width), (y + h * 130 / 100).clamp(0, height));
    let (right, bottom) = ((x + w * 80 / 100).clamp(left, width), (y + h * 275 / 100).clamp(top, height));
    (left, top, right - left, bottom - top)
}

/// The lit letters of his tie for this frame: a layer that, drawn over the frame, turns the faint
/// "ON AIR" inside `region` (roughly the tie) into glowing red. The tie is the largest black shape
/// in the region; its letters are everything lighter that has the tie's black on all four sides
/// close by. Grey shading elsewhere (under the collar, at a cuff, on the neck) and the tie's edge
/// against the shirt have it on one side only. The top quarter of the tie is its knot, whose
/// drawn folds are not letters and stay dark.
pub fn tie_light(frame: &[u8], width: usize, height: usize, region: Rect) -> Option<Layer> {
    if frame.len() < width * height * 4 {
        return None;
    }
    let (x0, y0, x1, y1) = clip_region(region, width, height)?;
    let level = |x: usize, y: usize| {
        let px = &frame[(y * width + x) * 4..(y * width + x) * 4 + 4];
        (px[3] >= SOLID).then(|| (px[0] as u32 + px[1] as u32 + px[2] as u32) / 3)
    };
    let (w, h) = (x1 - x0, y1 - y0);
    // The tie itself: the largest dark shape in the region.
    let dark = |x: usize, y: usize| level(x, y).is_some_and(|l| l < TIE_DARK);
    let tie = connected(&dark, x0, y0, x1, y1).into_iter().max_by_key(|shape| shape.pixels.len())?;
    let mut in_tie = vec![false; w * h];
    for &(x, y) in &tie.pixels {
        in_tie[(y - y0) * w + (x - x0)] = true;
    }
    let tie_within = |x: usize, y: usize, dx: isize, dy: isize| {
        (1..=TIE_REACH).any(|step| {
            let (nx, ny) = (x as isize + dx * step, y as isize + dy * step);
            nx >= x0 as isize && ny >= y0 as isize && (nx as usize) < x1 && (ny as usize) < y1 && in_tie[(ny as usize - y0) * w + (nx as usize - x0)]
        })
    };
    let below_knot = tie.top + (tie.bottom - tie.top) * TIE_KNOT_PERCENT / 100;
    let mut pixels = vec![0u8; w * h * 4];
    let mut lit = 0;
    for y in (below_knot + 1).max(y0)..y1 {
        for x in x0..x1 {
            let Some(here) = level(x, y).filter(|l| *l >= TIE_DARK) else { continue };
            if ![(1, 0), (-1, 0), (0, 1), (0, -1)].into_iter().all(|(dx, dy)| tie_within(x, y, dx, dy)) {
                continue; // not inside the tie: shading somewhere else, or the tie's edge
            }
            // The lighter the letter's pixel, the stronger its light, but every part of a letter
            // glows. Red, as "ON AIR" signs are.
            let strength = ((here.saturating_sub(14)) * 255 / 50).clamp(60, 255);
            let at = ((y - y0) * w + (x - x0)) * 4;
            pixels[at..at + 4].copy_from_slice(&[(71 * strength / 255) as u8, (59 * strength / 255) as u8, strength as u8, strength as u8]); // premultiplied blue, green, red, alpha
            lit += 1;
        }
    }
    (lit >= 6).then_some(Layer { x: x0 as i32, y: y0 as i32, width: w as i32, height: h as i32, pixels })
}

/// A face drawing (dark shapes on nothing, premultiplied) with its eyes closed: of the shapes in its
/// upper part, the lowest of each column is an eye and becomes a line; brows and mouth stay.
pub fn closed_eyes(face: &[u8], width: usize, height: usize) -> Vec<u8> {
    let mut closed = face.to_vec();
    if face.len() < width * height * 4 || width == 0 || height == 0 {
        return closed;
    }
    let solid = |x: usize, y: usize| face[(y * width + x) * 4 + 3] >= 110;
    let upper = (height * 62).div_ceil(100).max(1);
    let all = connected(&solid, 0, 0, width, height);
    let in_upper: Vec<Shape> = all.into_iter().filter(|s| s.bottom < upper && s.pixels.len() >= 3).collect();
    for eye in eyes_among(&in_upper) {
        for &(x, y) in &eye.pixels {
            for ny in y.saturating_sub(1)..=(y + 1).min(height - 1) {
                for nx in x.saturating_sub(1)..=(x + 1).min(width - 1) {
                    // Only the eye and its soft edge: a brow resting on the eye keeps its own pixels.
                    if solid(nx, ny) && !eye.pixels.contains(&(nx, ny)) {
                        continue;
                    }
                    closed[(ny * width + nx) * 4..(ny * width + nx) * 4 + 4].fill(0);
                }
            }
        }
        let line = eye.top + (eye.bottom - eye.top) * 6 / 10;
        let thick = if eye.bottom - eye.top >= 4 { 2 } else { 1 };
        for y in line..(line + thick).min(height) {
            for x in eye.left..=eye.right {
                closed[(y * width + x) * 4..(y * width + x) * 4 + 4].copy_from_slice(&LID);
            }
        }
    }
    closed
}

/// The size a face drawing of `face` pixels gets on a screen of `screen` pixels: as large as fits in
/// the middle three quarters of it, keeping its shape.
pub fn face_size(face: (usize, usize), screen: (i32, i32)) -> (usize, usize) {
    if face.0 == 0 || face.1 == 0 {
        return (1, 1);
    }
    let scale = (screen.0.max(1) as f32 * 0.76 / face.0 as f32).min(screen.1.max(1) as f32 * 0.74 / face.1 as f32);
    (((face.0 as f32 * scale).round() as usize).max(1), ((face.1 as f32 * scale).round() as usize).max(1))
}

/// The dots of the loading wheel shown while he thinks: for each of `count` places around a circle,
/// how strong it is drawn at this `step` (255: the head of the wheel, fading behind it).
pub fn wheel(step: u32, count: u32) -> Vec<u8> {
    let count = count.max(1);
    (0..count)
        .map(|place| {
            let behind = (step % count + count - place) % count; // how many places behind the head this one is
            (255 * (count - behind) / count).max(40) as u8
        })
        .collect()
}

/// The patch that closes the eyes of this frame (tight rows of `width * 4` bytes), or None when no
/// eyes are found in `region`.
pub fn blink_patch(frame: &[u8], width: usize, height: usize, region: Rect) -> Option<Layer> {
    if frame.len() < width * height * 4 {
        return None;
    }
    let (x0, y0) = (region.0.max(0) as usize, region.1.max(0) as usize);
    let (x1, y1) = (((region.0 + region.2).max(0) as usize).min(width), ((region.1 + region.3).max(0) as usize).min(height));
    if x1 <= x0 || y1 <= y0 {
        return None;
    }
    let all = shapes(frame, width, x0, y0, x1, y1);
    let eyes = eyes_among(&all);
    if eyes.is_empty() {
        return None;
    }

    let (w, h) = (x1 - x0, y1 - y0);
    let mut covered = vec![false; w * h]; // the eyes and their soft edge, one pixel around
    for eye in &eyes {
        for &(x, y) in &eye.pixels {
            for ny in y.saturating_sub(1).max(y0)..=(y + 1).min(y1 - 1) {
                for nx in x.saturating_sub(1).max(x0)..=(x + 1).min(x1 - 1) {
                    covered[(ny - y0) * w + (nx - x0)] = true;
                }
            }
        }
    }
    let mut pixels = vec![0u8; w * h * 4];
    for y in y0..y1 {
        for x in x0..x1 {
            if !covered[(y - y0) * w + (x - x0)] {
                continue;
            }
            // The screen behind the eye: the nearest light pixel above or below that is not part of
            // an eye (a brow right above the eye is dark, so it is skipped).
            let light = |yy: usize| {
                let px = &frame[(yy * width + x) * 4..(yy * width + x) * 4 + 4];
                px[3] >= SOLID && (px[0] as u32 + px[1] as u32 + px[2] as u32) / 3 >= DARK
            };
            let free = |yy: usize| light(yy) && (yy < y0 || yy >= y1 || !covered[(yy - y0) * w + (x - x0)]);
            let above = (0..y).rev().find(|&yy| free(yy));
            let below = (y + 1..height).find(|&yy| free(yy));
            let source = match (above, below) {
                (Some(a), Some(b)) => Some(if y - a <= b - y { a } else { b }),
                (a, b) => a.or(b),
            };
            if let Some(yy) = source {
                let to = ((y - y0) * w + (x - x0)) * 4;
                pixels[to..to + 4].copy_from_slice(&frame[(yy * width + x) * 4..(yy * width + x) * 4 + 4]);
            }
        }
    }
    for eye in &eyes {
        // The closed eye: a line across the eye's width, a little below its middle.
        let line = eye.top + (eye.bottom - eye.top) * 6 / 10;
        let thick = if eye.bottom - eye.top >= 4 { 2 } else { 1 };
        for y in line..(line + thick).min(y1) {
            for x in eye.left..=eye.right {
                let to = ((y - y0) * w + (x - x0)) * 4;
                pixels[to..to + 4].copy_from_slice(&LID);
            }
        }
    }
    Some(Layer { x: x0 as i32, y: y0 as i32, width: w as i32, height: h as i32, pixels })
}

/// One eye per column of shapes: of the shapes above one another, the lowest is the eye itself.
fn eyes_among(all: &[Shape]) -> Vec<&Shape> {
    let mut eyes: Vec<&Shape> = Vec::new();
    for shape in all {
        let same_column = |other: &&Shape| shape.left <= other.right && other.left <= shape.right;
        match eyes.iter().position(same_column) {
            Some(i) if shape.bottom > eyes[i].bottom => eyes[i] = shape,
            Some(_) => {}
            None => eyes.push(shape),
        }
    }
    eyes
}

fn clip_region(region: Rect, width: usize, height: usize) -> Option<(usize, usize, usize, usize)> {
    let (x0, y0) = (region.0.max(0) as usize, region.1.max(0) as usize);
    let (x1, y1) = (((region.0 + region.2).max(0) as usize).min(width), ((region.1 + region.3).max(0) as usize).min(height));
    (x1 > x0 && y1 > y0).then_some((x0, y0, x1, y1))
}

/// Lift his whole face (eyes, brows, mouth) off the screen, so it can be drawn shifted.
///
/// `face_region` is the screen with its dark edge; `eye_region` holds the eyes and brows only.
/// The frame is repaired to an empty screen. Returns the face with open eyes and the face with
/// closed eyes, both as layers the size of `face_region`. None when no face is found.
pub fn lift_face(frame: &mut [u8], width: usize, height: usize, face_region: Rect, eye_region: Option<Rect>) -> Option<(Layer, Layer)> {
    if frame.len() < width * height * 4 {
        return None;
    }
    let (x0, y0, x1, y1) = clip_region(face_region, width, height)?;
    let all = shapes(frame, width, x0, y0, x1, y1);
    if all.is_empty() {
        return None;
    }
    let (w, h) = (x1 - x0, y1 - y0);
    let spot = |x: usize, y: usize| (y - y0) * w + (x - x0);
    let snapshot = frame.to_vec();
    // The soft edge taken along with each shape. Two pixels: the enlarged head has wider edges, and
    // anything left behind shows as a ghost of the face when the face moves.
    let grow = |shape: &Shape, mask: &mut Vec<bool>| {
        for &(x, y) in &shape.pixels {
            mask[spot(x, y)] = true;
            for ny in y.saturating_sub(FACE_EDGE).max(y0)..=(y + FACE_EDGE).min(y1 - 1) {
                for nx in x.saturating_sub(FACE_EDGE).max(x0)..=(x + FACE_EDGE).min(x1 - 1) {
                    // Only the light ring around the shape: a dark pixel that is not part of it
                    // belongs to something else (the screen's frame) and stays.
                    let px = &snapshot[(ny * width + nx) * 4..(ny * width + nx) * 4 + 4];
                    if (px[0] as u32 + px[1] as u32 + px[2] as u32) / 3 >= DARK {
                        mask[spot(nx, ny)] = true;
                    }
                }
            }
        }
    };
    let mut covered = vec![false; w * h]; // the face with its soft edge, one pixel around
    for shape in &all {
        grow(shape, &mut covered);
    }

    let mut open = vec![0u8; w * h * 4];
    for y in y0..y1 {
        for x in x0..x1 {
            if covered[spot(x, y)] {
                open[spot(x, y) * 4..spot(x, y) * 4 + 4].copy_from_slice(&frame[(y * width + x) * 4..(y * width + x) * 4 + 4]);
            }
        }
    }

    // The same face with the eyes closed: each eye taken out, a line drawn in its place.
    let mut closed = open.clone();
    if let Some((ex0, ey0, ex1, ey1)) = eye_region.and_then(|r| clip_region(r, width, height)) {
        let in_eye_region = shapes(frame, width, ex0.max(x0), ey0.max(y0), ex1.min(x1), ey1.min(y1));
        for eye in eyes_among(&in_eye_region) {
            let mut gone = vec![false; w * h];
            grow(eye, &mut gone);
            for (i, _) in gone.iter().enumerate().filter(|(_, g)| **g) {
                closed[i * 4..i * 4 + 4].fill(0);
            }
            let line = eye.top + (eye.bottom - eye.top) * 6 / 10;
            let thick = if eye.bottom - eye.top >= 4 { 2 } else { 1 };
            for y in line..(line + thick).min(y1) {
                for x in eye.left..=eye.right {
                    closed[spot(x, y) * 4..spot(x, y) * 4 + 4].copy_from_slice(&LID);
                }
            }
        }
    }

    // Repair the screen under the face: the nearest light pixel above or below that is not face.
    let original = snapshot;
    for y in y0..y1 {
        for x in x0..x1 {
            if !covered[spot(x, y)] {
                continue;
            }
            let free = |yy: usize| {
                let px = &original[(yy * width + x) * 4..(yy * width + x) * 4 + 4];
                let light = px[3] >= SOLID && (px[0] as u32 + px[1] as u32 + px[2] as u32) / 3 >= 150;
                light && (yy < y0 || yy >= y1 || !covered[spot(x, yy)])
            };
            let nearest = |ok: &dyn Fn(usize) -> bool| match ((0..y).rev().find(|&yy| ok(yy)), (y + 1..height).find(|&yy| ok(yy))) {
                (Some(a), Some(b)) => Some(if y - a <= b - y { a } else { b }),
                (a, b) => a.or(b),
            };
            // Where the face fills the column from edge to edge, any clearly bright pixel of the
            // column will do (the thin ring around a shape is screen too).
            let bright = |yy: usize| {
                let px = &original[(yy * width + x) * 4..(yy * width + x) * 4 + 4];
                px[3] >= SOLID && (px[0] as u32 + px[1] as u32 + px[2] as u32) / 3 >= 180
            };
            if let Some(yy) = nearest(&free).or_else(|| nearest(&bright)) {
                frame[(y * width + x) * 4..(y * width + x) * 4 + 4].copy_from_slice(&original[(yy * width + x) * 4..(yy * width + x) * 4 + 4]);
            }
        }
    }
    let layer = |pixels: Vec<u8>| Layer { x: x0 as i32, y: y0 as i32, width: w as i32, height: h as i32, pixels };
    Some((layer(open), layer(closed)))
}

const FACE_EDGE: usize = 2;
const OPEN_MIN_MS: u64 = 2200;
const OPEN_SPAN_MS: u32 = 4300;
const CLOSED_MIN_MS: u64 = 110;
const CLOSED_SPAN_MS: u32 = 60;
const DOUBLE_GAP_MS: u64 = 130;

/// Decides when he blinks: eyes open for a few seconds, closed for a tenth of a second, and now
/// and then a quick second blink right after the first.
#[derive(Debug, Default)]
pub struct BlinkClock {
    closed: bool,
    second_blink_due: bool,
}

impl BlinkClock {
    /// Whether the eyes are closed now, and for how many milliseconds. `random(n)` returns a number below `n`.
    pub fn next(&mut self, random: &mut dyn FnMut(u32) -> u32) -> (bool, u64) {
        self.closed = !self.closed;
        if self.closed {
            return (true, CLOSED_MIN_MS + random(CLOSED_SPAN_MS) as u64);
        }
        if self.second_blink_due {
            self.second_blink_due = false;
            return (false, OPEN_MIN_MS + random(OPEN_SPAN_MS) as u64);
        }
        if random(5) == 0 {
            self.second_blink_due = true;
            return (false, DOUBLE_GAP_MS);
        }
        (false, OPEN_MIN_MS + random(OPEN_SPAN_MS) as u64)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const W: [u8; 4] = [235, 235, 235, 255]; // the screen
    const K: [u8; 4] = [10, 10, 10, 255]; // black: eyes, brows, the screen's frame

    /// A picture from rows of characters: '#' black, '.' screen, ' ' transparent.
    fn picture(rows: &[&str]) -> (Vec<u8>, usize, usize) {
        let width = rows[0].len();
        let pixels = rows.iter().flat_map(|row| row.bytes().flat_map(|c| match c { b'#' => K, b'.' => W, _ => [0; 4] })).collect();
        (pixels, width, rows.len())
    }

    fn drawn(layer: &Layer) -> Vec<String> {
        (0..layer.height as usize)
            .map(|y| {
                (0..layer.width as usize)
                    .map(|x| match layer.pixels[(y * layer.width as usize + x) * 4..][..4] {
                        [_, _, _, 0] => ' ',
                        [b, ..] if b < 90 => '#',
                        _ => '.',
                    })
                    .collect()
            })
            .collect()
    }

    const FACE: [&str; 9] = [
        "####################",
        "#..................#",
        "#..####......####..#", // brows
        "#..................#",
        "#..####......####..#", // eyes: five rows tall
        "#..####......####..#",
        "#..####......####..#",
        "#..####......####..#",
        "#..####......####..#",
    ];

    #[test]
    fn each_eye_becomes_a_line_and_the_brows_stay() {
        let mut rows = FACE.to_vec();
        rows.push("#..................#");
        rows.push("####################");
        let (frame, w, h) = picture(&rows);
        let patch = blink_patch(&frame, w, h, (0, 0, w as i32, h as i32)).unwrap();
        let seen = drawn(&patch);
        assert_eq!(seen[2].trim(), ""); // the brows are not touched (nothing is painted over them)
        assert_eq!(&seen[4][2..8], "......"); // the eye is painted over with the screen, edge included
        assert_eq!(&seen[6][3..7], "####"); // the closed line, a little below the middle
        assert_eq!(&seen[7][3..7], "####");
        assert_eq!(&seen[8][3..7], "....");
        assert_eq!(&seen[6][13..17], "####"); // the other eye too
        assert_eq!(seen[0].trim(), ""); // the screen's dark frame touches the region's edge: left alone
    }

    #[test]
    fn the_whole_face_is_lifted_and_the_screen_is_left_empty() {
        let rows = [
            "####################",
            "#..................#",
            "#..####......####..#", // brows: rows 2 to 4
            "#..####......####..#",
            "#..####......####..#",
            "#..................#",
            "#..####......####..#", // eyes: rows 6 to 10
            "#..####......####..#",
            "#..####......####..#",
            "#..####......####..#",
            "#..####......####..#",
            "#..................#",
            "#......######......#", // mouth: rows 12 to 14
            "#......######......#",
            "#......######......#",
            "#..................#",
            "####################",
        ];
        let (mut frame, w, h) = picture(&rows);
        let (open, closed) = lift_face(&mut frame, w, h, (0, 0, w as i32, h as i32), Some((0, 0, w as i32, 12))).unwrap();
        // The screen is empty now; its dark edge is untouched.
        let empty: Vec<&str> = rows.iter().map(|r| if r.starts_with("##") { *r } else { "#..................#" }).collect();
        let after: Vec<String> = frame.chunks(w * 4).map(|row| row.chunks(4).map(|px| if px[0] < 90 { '#' } else { '.' }).collect()).collect();
        assert_eq!(after, empty, "the screen is not empty after lifting the face");
        let (open, closed) = (drawn(&open), drawn(&closed));
        assert_eq!(&open[3][3..7], "####"); // brows, eyes and mouth are all in the lifted face
        assert_eq!(&open[8][3..7], "####");
        assert_eq!(&open[13][7..13], "######");
        assert_eq!(open[0].trim(), ""); // the edge is not part of it
        assert_eq!(&closed[3][3..7], "####"); // closed: brows and mouth as before,
        assert_eq!(&closed[13][7..13], "######");
        assert!(!closed[6].contains('#') && !closed[7].contains('#')); // the eyes gone,
        assert_eq!(&closed[8][3..7], "####"); // a line in their place,
        assert_eq!(&closed[9][3..7], "####");
        assert!(!closed[10].contains('#'));
    }

    #[test]
    fn lifting_a_face_that_is_not_there_changes_nothing() {
        let (original, w, h) = picture(&["####", "#..#", "####"]);
        let mut frame = original.clone();
        assert_eq!(lift_face(&mut frame, w, h, (0, 0, 4, 3), None), None);
        assert_eq!(frame, original);
        assert_eq!(lift_face(&mut frame[..5].to_vec(), w, h, (0, 0, 4, 3), None), None);
        assert_eq!(lift_face(&mut frame, w, h, (10, 10, 4, 4), None), None);
    }

    #[test]
    fn a_shape_cut_by_the_region_is_not_an_eye() {
        // The region ends in the middle of the mouth: the mouth touches its edge and stays as drawn.
        let (frame, w, h) = picture(&["........", ".####...", ".####...", ".####...", "........", "...####.", "...####.", "...####."]);
        let patch = blink_patch(&frame, w, h, (0, 0, 8, 7)).unwrap();
        let seen = drawn(&patch);
        assert_eq!(seen[5].trim(), "");
        assert_eq!(seen[6].trim(), "");
        assert!(seen[2].contains('#') || seen[3].contains('#'));
    }

    /// A frame from rows of characters: '#' black, '.' white screen, 'g' the tie's faint grey, ' ' transparent.
    fn frame(rows: &[&str]) -> (Vec<u8>, usize, usize) {
        let width = rows[0].len();
        let pixels = rows.iter().flat_map(|row| row.bytes().flat_map(|c| match c { b'#' => K, b'.' => [250, 250, 250, 255], b'g' => [60, 60, 60, 255], _ => [0; 4] })).collect();
        (pixels, width, rows.len())
    }

    #[test]
    fn the_empty_screen_is_found_inside_the_head() {
        let rows = [
            "                    ",
            " ################## ",
            " #................# ",
            " #................# ",
            " #................# ",
            " #................# ",
            " #................# ",
            " #................# ",
            " #................# ",
            " #................# ",
            " ################## ",
            "        ####        ",
            "  ................  ", // his white shirt: bright too, but outside the head region
        ];
        let (pixels, w, h) = frame(&rows);
        assert_eq!(screen_box(&pixels, w, h, (0, 0, 20, 11)), Some((2, 2, 16, 8)));
        assert_eq!(screen_box(&pixels, w, h, (0, 0, 20, 2)), None); // no screen in that part
        assert_eq!(screen_box(&pixels[..9], w, h, (0, 0, 20, 11)), None);
        assert_eq!(screen_box(&pixels, w, h, (50, 50, 5, 5)), None);
    }

    #[test]
    fn a_small_highlight_is_not_a_screen() {
        let (pixels, w, h) = frame(&["##########", "#..#######", "##########"]);
        assert_eq!(screen_box(&pixels, w, h, (0, 0, 10, 3)), None);
    }

    #[test]
    fn without_a_named_place_the_tie_is_looked_for_under_the_screen() {
        // The idle pose: screen at (88, 15) 54x40, tie letters around x 100..120, y 78..120.
        let (x, y, w, h) = tie_below((88, 15, 54, 40), 240, 384);
        assert!(x <= 98 && x + w >= 120 && y <= 76 && y + h >= 120, "{:?}", (x, y, w, h));
        assert!(x >= 80 && y >= 55 + 5, "it must stay clear of the screen itself"); // screen ends at row 55
        // At the edges of the frame it is cut, never outside.
        let (x, y, w, h) = tie_below((200, 340, 54, 40), 240, 384);
        assert!(x + w <= 240 && y + h <= 384 && w >= 0 && h >= 0);
        assert_eq!(tie_below((0, 380, 10, 10), 240, 384).3, 0); // nothing below: an empty place, no panic
    }

    #[test]
    fn the_ties_letters_light_up_red_and_its_edge_does_not() {
        let rows = [
            "..........",
            "...####...", // the knot
            "...#gg#...", // a fold drawn on the knot: not a letter
            "...####...",
            ".########.",
            ".##gg####.", // letters: faint grey inside the black tie
            ".##gg#gg#.",
            ".####gg##.",
            ".##gg####.",
            ".##gg####.",
            ".########.",
            "..........",
        ];
        let (pixels, w, h) = frame(&rows);
        let light = tie_light(&pixels, w, h, (0, 0, 10, 12)).unwrap();
        let alpha = |x: usize, y: usize| light.pixels[(y * light.width as usize + x) * 4 + 3];
        let red = |x: usize, y: usize| light.pixels[(y * light.width as usize + x) * 4 + 2];
        assert!(alpha(3, 5) > 100 && red(3, 5) >= alpha(3, 5) / 2); // a letter pixel: lit, and red
        for (x, y) in [(3, 5), (4, 5), (3, 6), (4, 6), (6, 6), (7, 6), (5, 7), (6, 7), (3, 8), (4, 9)] {
            assert!(alpha(x, y) > 0, "every part of a letter glows: {x},{y}");
        }
        assert_eq!(alpha(1, 6), 0); // the black tie itself stays dark
        assert_eq!(alpha(0, 0), 0); // the shirt is not touched
        assert_eq!((alpha(4, 2), alpha(5, 2)), (0, 0)); // the knot stays dark
        // The same grey right at the tie's edge, against the white shirt, is the edge, not a letter.
        let (edge, w2, h2) = frame(&["......", ".g###.", ".g###.", ".g###.", ".g###.", ".g###.", ".g###.", "......"]);
        assert_eq!(tie_light(&edge, w2, h2, (0, 0, 6, 8)), None);
        assert_eq!(tie_light(&pixels[..7], w, h, (0, 0, 10, 12)), None);
    }

    #[test]
    fn grey_shading_beside_the_tie_is_not_lit() {
        let rows = [
            "............",
            ".....#####..",
            ".ggg.#####..", // left: a patch of shading, as under his collar or at a cuff
            ".ggg.#gg##..", // right: the tie with a letter in it
            ".ggg.#gg##..",
            ".....#gg##..",
            ".....#####..",
            "............",
        ];
        let (pixels, w, h) = frame(&rows);
        let light = tie_light(&pixels, w, h, (0, 0, 12, 8)).unwrap();
        let alpha = |x: usize, y: usize| light.pixels[(y * light.width as usize + x) * 4 + 3];
        assert!(alpha(6, 3) > 100 && alpha(7, 5) > 100); // the letter
        for (x, y) in [(1, 2), (2, 3), (3, 4), (2, 2)] {
            assert_eq!(alpha(x, y), 0, "shading at {x},{y}"); // the tie is on one side of it only
        }
        // No tie at all in the region: nothing to light.
        let (plain, w2, h2) = frame(&["ggggg", "ggggg", "ggggg", "ggggg", "ggggg", "ggggg"]);
        assert_eq!(tie_light(&plain, w2, h2, (0, 0, 5, 6)), None);
    }

    /// A face drawing from rows of characters: '#' solid black, ' ' nothing.
    fn drawing(rows: &[&str]) -> (Vec<u8>, usize, usize) {
        let width = rows[0].len();
        let pixels = rows.iter().flat_map(|row| row.bytes().flat_map(|c| if c == b'#' { [0, 0, 0, 255] } else { [0; 4] })).collect();
        (pixels, width, rows.len())
    }

    fn inked(pixels: &[u8], width: usize) -> Vec<String> {
        pixels.chunks(width * 4).map(|row| row.chunks(4).map(|px| if px[3] > 100 { '#' } else { ' ' }).collect()).collect()
    }

    #[test]
    fn a_face_drawing_closes_its_eyes_and_keeps_brows_and_mouth() {
        let rows = [
            " ####    #### ", // brows
            "              ",
            " ####    #### ", // eyes: rows 2 to 5
            " ####    #### ",
            " ####    #### ",
            " ####    #### ",
            "              ",
            "              ",
            "    ######    ", // mouth
            "    ######    ",
        ];
        let (face, w, h) = drawing(&rows);
        let closed = inked(&closed_eyes(&face, w, h), w);
        assert_eq!(closed[0], rows[0]); // brows as drawn
        assert_eq!(closed[8], rows[8]); // mouth as drawn
        assert_eq!(closed[2].trim(), ""); // the eyes are gone,
        assert_eq!(closed[5].trim(), "");
        assert_eq!(closed[3], " ####    #### "); // a line where each was
        assert_eq!(closed_eyes(&face[..5], w, h), face[..5].to_vec()); // odd input comes back unchanged
        assert_eq!(closed_eyes(&[], 0, 0), Vec::<u8>::new());
    }

    #[test]
    fn a_face_fits_the_middle_of_the_screen_and_keeps_its_shape() {
        assert_eq!(face_size((720, 484), (54, 40)), (41, 28)); // limited by the screen's width
        assert_eq!(face_size((720, 484), (200, 40)), (44, 30)); // limited by its height
        let (w, h) = face_size((720, 484), (81, 60));
        assert!((w as f32 / h as f32 - 720.0 / 484.0).abs() < 0.05);
        assert_eq!(face_size((0, 0), (54, 40)), (1, 1));
        assert_eq!(face_size((720, 484), (0, -3)), (1, 1));
    }

    #[test]
    fn the_loading_wheel_turns_one_place_per_step() {
        let at = |step| wheel(step, 8);
        assert_eq!(at(0).len(), 8);
        assert_eq!(at(0)[0], 255); // the head of the wheel
        assert_eq!(at(3)[3], 255);
        assert_eq!(at(11)[3], 255); // and round again
        assert!(at(3)[2] < 255 && at(3)[2] > at(3)[1] && at(3)[1] > at(3)[0]); // fading behind the head
        assert!(at(3).iter().all(|&a| a >= 40)); // every place stays faintly visible
        assert_eq!(wheel(5, 0), vec![255]);
    }

    #[test]
    fn no_eyes_no_patch_and_no_panic_on_bad_input() {
        let (frame, w, h) = picture(&["....", "....", "...."]);
        assert_eq!(blink_patch(&frame, w, h, (0, 0, 4, 3)), None);
        let (speck, w, h) = picture(&["....", ".#..", "...."]);
        assert_eq!(blink_patch(&speck, w, h, (0, 0, 4, 3)), None); // too small to be an eye
        assert_eq!(blink_patch(&frame[..5], 4, 3, (0, 0, 4, 3)), None);
        assert_eq!(blink_patch(&frame, 4, 3, (9, 9, 4, 4)), None);
        assert_eq!(blink_patch(&frame, 4, 3, (-5, -5, 100, 100)), None);
    }

    #[test]
    fn blinks_are_short_and_eyes_are_mostly_open() {
        let mut clock = BlinkClock::default();
        let mut state = 99u32;
        let mut random = move |n: u32| {
            state = state.wrapping_mul(1664525).wrapping_add(1013904223);
            (state >> 8) % n
        };
        let (mut open_ms, mut closed_ms, mut doubles, mut was_closed) = (0u64, 0u64, 0, false);
        for _ in 0..4000 {
            let (closed, ms) = clock.next(&mut random);
            assert_ne!(closed, was_closed, "open and closed take turns");
            was_closed = closed;
            if closed {
                assert!((110..170).contains(&ms));
                closed_ms += ms;
            } else {
                assert!(ms == 130 || (2200..6500).contains(&ms));
                doubles += (ms == 130) as u32;
                open_ms += ms;
            }
        }
        assert!(closed_ms * 20 < open_ms && doubles > 100);
    }
}
