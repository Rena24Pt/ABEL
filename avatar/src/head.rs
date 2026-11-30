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

/// The chat box's size limits: its width, and the height of its list of messages.
pub const CHAT_WIDTH: (i32, i32) = (300, 720);
pub const CHAT_HEIGHT: (i32, i32) = (140, 800);

/// A chat box size kept inside the limits.
pub fn chat_size(width: i32, height: i32) -> (i32, i32) {
    (width.clamp(CHAT_WIDTH.0, CHAT_WIDTH.1), height.clamp(CHAT_HEIGHT.0, CHAT_HEIGHT.1))
}

/// Which monitor comes after `current` when there are `count` of them (wrapping around).
pub fn next_monitor(current: Option<usize>, count: usize) -> Option<usize> {
    (count > 0).then(|| current.map_or(0, |i| (i + 1) % count))
}

/// Which of the monitors (each: corner x, y, width, height on the desktop) holds this point.
pub fn monitor_at(point: (i32, i32), monitors: &[(i32, i32, i32, i32)]) -> Option<usize> {
    monitors.iter().position(|&(x, y, w, h)| point.0 >= x && point.0 < x + w && point.1 >= y && point.1 < y + h)
}

/// A picture made smaller: every new pixel is the average of the block of old pixels it covers.
/// The pixels are premultiplied, so averaging is correct at the edges too.
pub fn shrink(pixels: &[u8], width: usize, height: usize, new_width: usize, new_height: usize) -> Vec<u8> {
    let (new_width, new_height) = (new_width.max(1), new_height.max(1));
    let mut out = vec![0u8; new_width * new_height * 4];
    if width == 0 || height == 0 || pixels.len() < width * height * 4 {
        return out;
    }
    for y in 0..new_height {
        let (y0, y1) = (y * height / new_height, ((y + 1) * height / new_height).max(y * height / new_height + 1).min(height));
        for x in 0..new_width {
            let (x0, x1) = (x * width / new_width, ((x + 1) * width / new_width).max(x * width / new_width + 1).min(width));
            let mut sum = [0u32; 4];
            for yy in y0..y1 {
                for xx in x0..x1 {
                    for (c, total) in sum.iter_mut().enumerate() {
                        *total += pixels[(yy * width + xx) * 4 + c] as u32;
                    }
                }
            }
            let count = ((y1 - y0) * (x1 - x0)) as u32;
            out[(y * new_width + x) * 4..(y * new_width + x) * 4 + 4].copy_from_slice(&sum.map(|total| (total / count) as u8));
        }
    }
    out
}

/// A square tray icon made from a picture (premultiplied BGRA, tight rows): the picture shrunk to
/// fit, centred, on a transparent background. The result is what the tray protocol wants: one
/// pixel after another as alpha, red, green, blue, with the colour not scaled by the alpha.
pub fn tray_icon(pixels: &[u8], width: usize, height: usize, size: usize) -> Vec<u8> {
    let mut icon = vec![0u8; size * size * 4];
    if width == 0 || height == 0 || size == 0 || pixels.len() < width * height * 4 {
        return icon;
    }
    let scale = (size as f32 / width as f32).min(size as f32 / height as f32);
    let (new_w, new_h) = (((width as f32 * scale) as usize).clamp(1, size), ((height as f32 * scale) as usize).clamp(1, size));
    let (left, top) = ((size - new_w) / 2, (size - new_h) / 2);
    for y in 0..new_h {
        // Every output pixel is the average of the block of input pixels it covers.
        let (y0, y1) = (y * height / new_h, ((y + 1) * height / new_h).max(y * height / new_h + 1).min(height));
        for x in 0..new_w {
            let (x0, x1) = (x * width / new_w, ((x + 1) * width / new_w).max(x * width / new_w + 1).min(width));
            let mut sum = [0u32; 4];
            for yy in y0..y1 {
                for xx in x0..x1 {
                    for (c, total) in sum.iter_mut().enumerate() {
                        *total += pixels[(yy * width + xx) * 4 + c] as u32;
                    }
                }
            }
            let count = ((y1 - y0) * (x1 - x0)) as u32;
            let [b, g, r, a] = sum.map(|total| total / count);
            let plain = |c: u32| (c * 255).checked_div(a).unwrap_or(0).min(255) as u8;
            let at = ((top + y) * size + left + x) * 4;
            icon[at..at + 4].copy_from_slice(&[a as u8, plain(r), plain(g), plain(b)]);
        }
    }
    icon
}

/// What the avatar remembers between runs.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Remembered {
    /// Only the head is shown.
    pub head_mode: bool,
    /// Where the head is pinned: its top-left corner on the monitor.
    pub head_x: i32,
    pub head_y: i32,
    /// He is hidden (only his tray icon shows).
    pub hidden: bool,
    /// The monitor he is on, by its connector name (for example "DP-2"). None: wherever the compositor puts him.
    pub monitor: Option<String>,
    /// The chat box: its width and the height of its message list.
    pub chat_width: i32,
    pub chat_height: i32,
    /// Do not disturb: he does not wander or ask for attention.
    pub quiet: bool,
    /// Where along the floor the user put his full body (his picture's left edge on the monitor).
    pub body_x: Option<i32>,
    /// The panel had its full size when the user last chose a size themselves.
    pub panel_full: bool,
}

impl Default for Remembered {
    fn default() -> Self {
        Remembered { head_mode: false, head_x: 40, head_y: 40, hidden: false, monitor: None, chat_width: 380, chat_height: 340, quiet: false, body_x: None, panel_full: false }
    }
}

impl Remembered {
    /// Read what was saved. Anything unreadable or odd means "nothing remembered", never an error.
    pub fn parse(json: &str) -> Remembered {
        let mut found: Remembered = serde_json::from_str(json).unwrap_or_default();
        let sane = |v: i32| (-100_000..=100_000).contains(&v);
        if !sane(found.head_x) || !sane(found.head_y) || !found.body_x.is_none_or(sane) {
            return Remembered::default();
        }
        (found.chat_width, found.chat_height) = chat_size(found.chat_width, found.chat_height);
        // A connector name is short and plain; anything else is not one.
        if found.monitor.as_ref().is_some_and(|m| m.is_empty() || m.len() > 32 || !m.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')) {
            found.monitor = None;
        }
        found
    }

    pub fn to_json(&self) -> String {
        serde_json::to_string(self).unwrap_or_default()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_old_memory_file_reads_with_the_panel_small() {
        assert!(!Remembered::parse(r#"{"head_mode": true, "chat_width": 400}"#).panel_full); // written before the panel existed
        let full = Remembered { panel_full: true, ..Remembered::default() };
        assert!(Remembered::parse(&full.to_json()).panel_full);
        assert!(!Remembered::parse(r#"{"panel_full": "yes"}"#).panel_full); // odd: nothing remembered
    }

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
    fn the_chat_box_size_stays_inside_its_limits() {
        assert_eq!(chat_size(380, 340), (380, 340));
        assert_eq!(chat_size(10, 10), (300, 140));
        assert_eq!(chat_size(5000, 5000), (720, 800));
        assert_eq!(chat_size(-50, i32::MAX), (300, 800));
    }

    #[test]
    fn monitors_are_found_by_point_and_taken_in_turn() {
        let two = [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)];
        assert_eq!(monitor_at((10, 10), &two), Some(0));
        assert_eq!(monitor_at((1920, 500), &two), Some(1)); // the first pixel of the second one
        assert_eq!(monitor_at((1919, 1079), &two), Some(0));
        assert_eq!(monitor_at((5000, 10), &two), None);
        assert_eq!(monitor_at((10, -1), &two), None);
        assert_eq!((next_monitor(Some(0), 2), next_monitor(Some(1), 2), next_monitor(None, 2)), (Some(1), Some(0), Some(0)));
        assert_eq!((next_monitor(Some(0), 1), next_monitor(Some(3), 0)), (Some(0), None));
    }

    #[test]
    fn the_tray_icon_is_the_picture_shrunk_centred_and_in_the_trays_pixel_order() {
        // A 4x2 picture: left half opaque red, right half half-transparent blue (premultiplied BGRA).
        let red = [0, 0, 255, 255];
        let blue = [128, 0, 0, 128];
        let pixels: Vec<u8> = [red, red, blue, blue, red, red, blue, blue].concat();
        let icon = tray_icon(&pixels, 4, 2, 4);
        assert_eq!(icon.len(), 4 * 4 * 4);
        let px = |x: usize, y: usize| icon[(y * 4 + x) * 4..(y * 4 + x) * 4 + 4].to_vec();
        assert_eq!(px(0, 0), [0, 0, 0, 0]); // above the picture: transparent (4x2 sits in the middle rows)
        assert_eq!(px(0, 1), [255, 255, 0, 0]); // alpha, red, green, blue
        assert_eq!(px(3, 2), [128, 0, 0, 255]); // half transparent, its colour at full strength
        assert_eq!(px(3, 3), [0, 0, 0, 0]);
    }

    #[test]
    fn shrinking_averages_blocks_of_pixels() {
        // 4x2: left half black and solid, right half nothing.
        let pixels: Vec<u8> = [[0, 0, 0, 255], [0, 0, 0, 255], [0, 0, 0, 0], [0, 0, 0, 0]].concat().repeat(2);
        assert_eq!(shrink(&pixels, 4, 2, 2, 1), [0, 0, 0, 255, 0, 0, 0, 0]);
        assert_eq!(shrink(&pixels, 4, 2, 1, 1), [0, 0, 0, 127]); // half covered
        assert_eq!(shrink(&pixels, 4, 2, 4, 2), pixels); // the same size: unchanged
        assert_eq!(shrink(&[1, 2, 3], 4, 2, 2, 1), vec![0; 8]); // too short: empty, no panic
        assert_eq!(shrink(&pixels, 4, 2, 0, 0).len(), 4);
    }

    #[test]
    fn the_tray_icon_never_panics_on_odd_input() {
        assert_eq!(tray_icon(&[], 0, 0, 8), vec![0; 256]);
        assert_eq!(tray_icon(&[1, 2, 3], 4, 4, 8), vec![0; 256]);
        assert_eq!(tray_icon(&[9, 9, 9, 255], 1, 1, 0), Vec::<u8>::new());
        let tall: Vec<u8> = [10, 20, 30, 255].repeat(300);
        assert_eq!(tray_icon(&tall, 3, 100, 16).len(), 16 * 16 * 4);
        assert_eq!(tray_icon(&[10, 20, 30, 255], 1, 1, 32).iter().filter(|&&b| b == 255).count() > 0, true); // a tiny picture is still shown
    }

    #[test]
    fn what_is_remembered_survives_saving_and_bad_files_mean_defaults() {
        let state = Remembered { head_mode: true, head_x: 300, head_y: 120, hidden: true, monitor: Some("HDMI-A-2".into()), chat_width: 500, chat_height: 420, quiet: true, panel_full: false, body_x: Some(640) };
        assert_eq!(Remembered::parse(&state.to_json()), state);
        // A file from before these settings existed still reads, with the defaults for the new ones.
        assert_eq!(Remembered::parse(r#"{"head_mode": true, "head_x": 5, "head_y": 6}"#), Remembered { head_mode: true, head_x: 5, head_y: 6, ..Remembered::default() });
        assert_eq!(Remembered::parse(r#"{"chat_width": 5, "chat_height": 99999}"#).chat_width, 300);
        assert_eq!(Remembered::parse(r#"{"chat_width": 5, "chat_height": 99999}"#).chat_height, 800);
        for odd in [r#"{"monitor": ""}"#, r#"{"monitor": "../../x"}"#, r#"{"monitor": "a b"}"#] {
            assert_eq!(Remembered::parse(odd).monitor, None, "{odd}");
        }
        assert_eq!(Remembered::parse(r#"{"head_x": 7}"#), Remembered { head_x: 7, ..Remembered::default() });
        for bad in ["", "not json", "[1]", r#"{"head_x": "left"}"#, r#"{"head_x": 99999999, "head_y": 0}"#] {
            assert_eq!(Remembered::parse(bad), Remembered::default(), "{bad}");
        }
    }
}
