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
            let touches_edge = shape.left == x0 || shape.top == y0 || shape.right == x1 - 1 || shape.bottom == y1 - 1;
            if !touches_edge && shape.pixels.len() >= MIN_SHAPE {
                found.push(shape);
            }
        }
    }
    found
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
