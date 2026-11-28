//! Head mode: only his head (the TV), a little bigger, somewhere the user put it, with the face
//! looking toward the mouse pointer.
//!
//! There is no separate art for it. The head is cut out of the first idle frame and enlarged, and
//! the face is lifted off the screen (see `face.rs`) so it can shift a few pixels toward the
//! pointer. This file holds the arithmetic; all of it is unit tested.

use serde::{Deserialize, Serialize};

use crate::clips::Rect;

/// Cut `region` out of a picture with tight rows of `width * 4` bytes.
pub fn crop(pixels: &[u8], width: usize, region: Rect) -> Option<Vec<u8>> {
    let (x, y, w, h) = (usize::try_from(region.0).ok()?, usize::try_from(region.1).ok()?, usize::try_from(region.2).ok()?, usize::try_from(region.3).ok()?);
    if x + w > width {
        return None;
    }
    let mut out = Vec::with_capacity(w * h * 4);
    for row in y..y + h {
        out.extend_from_slice(pixels.get((row * width + x) * 4..(row * width + x + w) * 4)?);
    }
    Some(out)
}

/// Enlarge a picture smoothly (bilinear). Returns the new pixels with their width and height.
///
/// The pixels are premultiplied (colour already scaled by coverage), so mixing neighbours is
/// correct at the edges too: no light or dark fringe appears.
pub fn enlarge(pixels: &[u8], width: usize, height: usize, factor: f32) -> (Vec<u8>, usize, usize) {
    let (new_w, new_h) = (((width as f32 * factor).round() as usize).max(1), ((height as f32 * factor).round() as usize).max(1));
    if width == 0 || height == 0 || pixels.len() < width * height * 4 {
        return (vec![0; new_w * new_h * 4], new_w, new_h);
    }
    let mut out = vec![0u8; new_w * new_h * 4];
    for y in 0..new_h {
        // The centre of this output pixel, in input coordinates.
        let fy = ((y as f32 + 0.5) / factor - 0.5).clamp(0.0, (height - 1) as f32);
        let (y0, ty) = (fy.floor() as usize, fy.fract());
        let y1 = (y0 + 1).min(height - 1);
        for x in 0..new_w {
            let fx = ((x as f32 + 0.5) / factor - 0.5).clamp(0.0, (width - 1) as f32);
            let (x0, tx) = (fx.floor() as usize, fx.fract());
            let x1 = (x0 + 1).min(width - 1);
            for c in 0..4 {
                let at = |xx: usize, yy: usize| pixels[(yy * width + xx) * 4 + c] as f32;
                let top = at(x0, y0) * (1.0 - tx) + at(x1, y0) * tx;
                let bottom = at(x0, y1) * (1.0 - tx) + at(x1, y1) * tx;
                out[(y * new_w + x) * 4 + c] = (top * (1.0 - ty) + bottom * ty).round() as u8;
            }
        }
    }
    (out, new_w, new_h)
}

/// A rectangle given in frame coordinates, as it lies in the enlarged head picture: moved by the
/// head's corner, scaled, and cut to the picture. None when nothing of it is left.
pub fn place(region: Rect, head: Rect, factor: f32, size: (usize, usize)) -> Option<Rect> {
    let scale = |v: i32| (v as f32 * factor).round() as i32;
    let (x0, y0) = (scale(region.0 - head.0).max(0), scale(region.1 - head.1).max(0));
    let (x1, y1) = (scale(region.0 + region.2 - head.0).min(size.0 as i32), scale(region.1 + region.3 - head.1).min(size.1 as i32));
    (x1 > x0 && y1 > y0).then_some((x0, y0, x1 - x0, y1 - y0))
}

/// How far the face shifts to look at a pointer that is (`dx`, `dy`) pixels away from the head's
/// centre. Nearby the face follows closely; far away it stops at `reach` pixels.
pub fn look(dx: f64, dy: f64, reach: i32) -> (i32, i32) {
    let distance = (dx * dx + dy * dy).sqrt();
    if distance < 1.0 {
        return (0, 0);
    }
    let amount = reach as f64 * (distance / 250.0).tanh(); // most of the way at a hand's width, all of it far off
    ((dx / distance * amount).round() as i32, (dy / distance * amount).round() as i32)
}

/// "x, y" as Hyprland prints the pointer position.
pub fn parse_cursor(text: &str) -> Option<(i32, i32)> {
    let (x, y) = text.trim().split_once(',')?;
    Some((x.trim().parse().ok()?, y.trim().parse().ok()?))
}

/// Keep the head fully on its monitor: `position` is its top-left corner on a monitor of `screen` size.
pub fn keep_on_screen(position: (i32, i32), size: (i32, i32), screen: (i32, i32)) -> (i32, i32) {
    (position.0.clamp(0, (screen.0 - size.0).max(0)), position.1.clamp(0, (screen.1 - size.1).max(0)))
}

/// What the avatar remembers between runs.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Remembered {
    /// Only the head is shown.
    pub head_mode: bool,
    /// Where the head is pinned: its top-left corner on the monitor.
    pub head_x: i32,
    pub head_y: i32,
}

impl Default for Remembered {
    fn default() -> Self {
        Remembered { head_mode: false, head_x: 40, head_y: 40 }
    }
}

impl Remembered {
    /// Read what was saved. Anything unreadable or odd means "nothing remembered", never an error.
    pub fn parse(json: &str) -> Remembered {
        let found: Remembered = serde_json::from_str(json).unwrap_or_default();
        let sane = |v: i32| (-100_000..=100_000).contains(&v);
        if sane(found.head_x) && sane(found.head_y) { found } else { Remembered::default() }
    }

    pub fn to_json(self) -> String {
        serde_json::to_string(&self).unwrap_or_default()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_region_is_cut_out_row_by_row() {
        // 3x2 picture, each pixel's first byte is its number.
        let pixels: Vec<u8> = (1..=6u8).flat_map(|n| [n, 0, 0, 255]).collect();
        let firsts = |v: Vec<u8>| v.iter().step_by(4).copied().collect::<Vec<u8>>();
        assert_eq!(firsts(crop(&pixels, 3, (1, 0, 2, 2)).unwrap()), [2, 3, 5, 6]);
        assert_eq!(firsts(crop(&pixels, 3, (0, 1, 3, 1)).unwrap()), [4, 5, 6]);
        assert_eq!(crop(&pixels, 3, (2, 0, 2, 1)), None); // sticks out on the right
        assert_eq!(crop(&pixels, 3, (0, 1, 3, 2)), None); // sticks out below
        assert_eq!(crop(&pixels, 3, (-1, 0, 1, 1)), None);
    }

    #[test]
    fn enlarging_keeps_flat_colour_flat_and_blends_between_pixels() {
        let flat: Vec<u8> = [10, 20, 30, 255].repeat(4);
        let (big, w, h) = enlarge(&flat, 2, 2, 1.5);
        assert_eq!((w, h), (3, 3));
        assert!(big.chunks(4).all(|px| px == [10, 20, 30, 255]));

        let two = [0, 0, 0, 255, 200, 200, 200, 255]; // black, then light grey
        let (big, w, _) = enlarge(&two, 2, 1, 2.0);
        let greys: Vec<u8> = big.chunks(4).map(|px| px[0]).collect();
        assert_eq!(w, 4);
        assert!(greys[0] == 0 && greys[3] == 200 && greys[1] > 0 && greys[1] < greys[2] && greys[2] < 200, "{greys:?}");
    }

    #[test]
    fn enlarging_does_not_panic_on_a_short_or_empty_picture() {
        assert_eq!(enlarge(&[1, 2, 3], 2, 2, 1.5).1, 3);
        assert_eq!(enlarge(&[], 0, 0, 1.5), (vec![0; 4], 1, 1));
    }

    #[test]
    fn regions_follow_the_head_into_the_enlarged_picture() {
        let head = (50, 10, 100, 60);
        assert_eq!(place((60, 20, 20, 10), head, 1.5, (150, 90)), Some((15, 15, 30, 15)));
        assert_eq!(place((40, 0, 30, 30), head, 2.0, (200, 120)), Some((0, 0, 40, 40))); // cut at the head's corner
        assert_eq!(place((140, 60, 40, 40), head, 1.0, (100, 60)), Some((90, 50, 10, 10))); // cut at the far corner
        assert_eq!(place((300, 300, 10, 10), head, 1.5, (150, 90)), None);
    }

    #[test]
    fn the_face_looks_toward_the_pointer_and_never_too_far() {
        assert_eq!(look(0.0, 0.0, 5), (0, 0));
        assert_eq!(look(2000.0, 0.0, 5), (5, 0));
        assert_eq!(look(-2000.0, 0.0, 5), (-5, 0));
        assert_eq!(look(0.0, 3000.0, 5), (0, 5));
        let (x, y) = look(1500.0, -1500.0, 5);
        assert_eq!((x, y), (4, -4)); // diagonally: the same reach, split over both directions
        let near = look(60.0, 0.0, 5);
        assert!(near.0 >= 1 && near.0 < 5, "{near:?}"); // close by: a small glance
        for step in 0..200 {
            let (x, y) = look(step as f64 * 17.0 - 1700.0, step as f64 * 9.0 - 900.0, 5);
            assert!(x.abs() <= 5 && y.abs() <= 5);
        }
    }

    #[test]
    fn the_pointer_position_is_read_as_hyprland_prints_it() {
        assert_eq!(parse_cursor("2536, 1013\n"), Some((2536, 1013)));
        assert_eq!(parse_cursor("-5,7"), Some((-5, 7)));
        for bad in ["", "12", "a, b", "1, 2, 3", "unknown request"] {
            assert_eq!(parse_cursor(bad), None, "{bad}");
        }
    }

    #[test]
    fn the_head_stays_on_its_monitor() {
        assert_eq!(keep_on_screen((-30, 500), (160, 90), (1920, 1080)), (0, 500));
        assert_eq!(keep_on_screen((1900, 1070), (160, 90), (1920, 1080)), (1760, 990));
        assert_eq!(keep_on_screen((5, 5), (300, 300), (200, 200)), (0, 0)); // a monitor smaller than the head
    }

    #[test]
    fn what_is_remembered_survives_saving_and_bad_files_mean_defaults() {
        let state = Remembered { head_mode: true, head_x: 300, head_y: 120 };
        assert_eq!(Remembered::parse(&state.to_json()), state);
        assert_eq!(Remembered::parse(r#"{"head_x": 7}"#), Remembered { head_x: 7, ..Remembered::default() });
        for bad in ["", "not json", "[1]", r#"{"head_x": "left"}"#, r#"{"head_x": 99999999, "head_y": 0}"#] {
            assert_eq!(Remembered::parse(bad), Remembered::default(), "{bad}");
        }
    }
}
