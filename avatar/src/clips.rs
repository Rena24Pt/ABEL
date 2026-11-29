//! Sprite strips: what `assets/sprites/clips.json` says, and the arithmetic on top of it.
//!
//! Nothing here touches the screen, so all of it is covered by unit tests (`cargo test`).

use serde::Deserialize;

/// One animation: a grid of equally sized frames in a single PNG (`<name>.png`).
#[derive(Debug, Clone, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Clip {
    pub name: String,
    /// How many frames the clip has (the grid may have unused cells at the end).
    pub count: u32,
    pub fps: f32,
    pub cell_width: u32,
    pub cell_height: u32,
    pub columns: u32,
    pub rows: u32,
    #[serde(rename = "loop", default)]
    pub looped: bool,
    /// Where, inside a frame, the coloured glitch marks on the head are: `[x, y, width, height]`.
    /// It must cover the head in every frame of the clip and stay clear of other colour (the tie).
    /// Without it the frames are shown as drawn.
    #[serde(default)]
    pub glitch_region: Option<[i32; 4]>,
    /// Where his eyes (and brows) are, `[x, y, width, height]`: it must hold them in every frame
    /// with a little room around, and must not hold the whole mouth. Lets him blink.
    #[serde(default)]
    pub eye_region: Option<[i32; 4]>,
    /// His head (the TV) in the first frame, with a little room around: what head mode shows.
    #[serde(default)]
    pub head_region: Option<[i32; 4]>,
    /// The screen of the TV in the first frame, edge included: everything dark inside it that does
    /// not touch the edge is his face, which head mode turns toward the pointer.
    #[serde(default)]
    pub face_region: Option<[i32; 4]>,
    /// The frames have an empty screen and a dark tie: his face, the glitches, a loading wheel and
    /// the tie's light are drawn by code. `headRegion` says where to look for the screen.
    #[serde(default)]
    pub blank: bool,
    /// Roughly where his tie is, in every frame: the faint letters inside it can be lit.
    #[serde(default)]
    pub tie_region: Option<[i32; 4]>,
    /// A sitting clip: how far up from the bottom of a frame his seat is, as a part of its height.
    /// That line is put level with the edge he sits on, so that his legs hang over it.
    #[serde(default)]
    pub seat_pivot_y: Option<f32>,
}

#[derive(Deserialize)]
struct ClipFile {
    clips: Vec<Clip>,
}

/// A rectangle in pixels: x, y, width, height.
pub type Rect = (i32, i32, i32, i32);

const MAX_CELL: u32 = 2048;
const MAX_FRAMES: u32 = 512;
const MAX_FPS: f32 = 60.0;

/// Read and check the clips file. Every clip must be drawable; a bad file is an error, not a guess.
pub fn parse(json: &str) -> Result<Vec<Clip>, String> {
    let file: ClipFile = serde_json::from_str(json).map_err(|e| format!("clips.json is not valid: {e}"))?;
    for clip in &file.clips {
        clip.check()?;
    }
    Ok(file.clips)
}

impl Clip {
    fn check(&self) -> Result<(), String> {
        let bad = |why: &str| Err(format!("clip {:?}: {why}", self.name));
        if self.name.is_empty() || !self.name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-') {
            // The name becomes a file name (<name>.png): no slashes, no dots.
            return bad("the name may only have letters, digits, - and _");
        }
        if self.count == 0 || self.count > MAX_FRAMES {
            return bad("the frame count must be between 1 and 512");
        }
        if !(self.fps > 0.0 && self.fps <= MAX_FPS) {
            return bad("fps must be above 0 and at most 60");
        }
        if self.cell_width == 0 || self.cell_height == 0 || self.cell_width > MAX_CELL || self.cell_height > MAX_CELL {
            return bad("the frame size must be between 1 and 2048 pixels");
        }
        if self.columns == 0 || self.rows == 0 || self.columns.saturating_mul(self.rows) < self.count {
            return bad("the grid has fewer cells than frames");
        }
        if self.seat_pivot_y.is_some_and(|seat| !(seat > 0.0 && seat < 1.0)) {
            return bad("seatPivotY must be between 0 and 1");
        }
        if self.columns > MAX_FRAMES || self.rows > MAX_FRAMES {
            return bad("the grid is too large");
        }
        for region in [self.glitch_region, self.eye_region, self.head_region, self.face_region, self.tie_region].into_iter().flatten() {
            let [x, y, w, h] = region;
            let inside = x >= 0 && y >= 0 && w > 0 && h > 0 && x.saturating_add(w) <= self.cell_width as i32 && y.saturating_add(h) <= self.cell_height as i32;
            if !inside {
                return bad("a region (glitch, eye, head, face, tie) must lie inside a frame");
            }
        }
        Ok(())
    }

    /// The row of a frame (from its top) where he sits, for a sitting clip.
    pub fn seat_line(&self) -> Option<i32> {
        self.seat_pivot_y.map(|seat| (self.cell_height as f32 * (1.0 - seat)).round() as i32)
    }

    /// The size the PNG must have: (width, height).
    pub fn sheet_size(&self) -> (i32, i32) {
        ((self.columns * self.cell_width) as i32, (self.rows * self.cell_height) as i32)
    }

    /// Where frame `index` sits in the PNG. Frames run left to right, then top to bottom.
    pub fn frame_rect(&self, index: u32) -> Rect {
        let index = index.min(self.count - 1);
        let (column, row) = (index % self.columns, index / self.columns);
        ((column * self.cell_width) as i32, (row * self.cell_height) as i32, self.cell_width as i32, self.cell_height as i32)
    }

    /// The frame after `index`: wraps around for a looping clip, stays on the last frame otherwise.
    pub fn next_frame(&self, index: u32) -> u32 {
        if index + 1 < self.count {
            index + 1
        } else if self.looped {
            0
        } else {
            self.count - 1
        }
    }

    /// Milliseconds one frame stays on screen.
    pub fn frame_ms(&self) -> u64 {
        (1000.0 / self.fps).round().max(1.0) as u64
    }
}

/// The smallest rectangle, inside one frame, that holds every visible pixel of every frame.
///
/// `pixels` is the whole sheet, 4 bytes per pixel with alpha last, `stride` bytes per row. This is
/// the part of the window that takes clicks; everything outside it lets clicks through.
pub fn opaque_bounds(pixels: &[u8], stride: usize, clip: &Clip, threshold: u8) -> Option<Rect> {
    let (sheet_w, sheet_h) = clip.sheet_size();
    let (cell_w, cell_h) = (clip.cell_width as usize, clip.cell_height as usize);
    let (mut left, mut top, mut right, mut bottom) = (usize::MAX, usize::MAX, 0usize, 0usize);
    let mut found = false;
    for y in 0..sheet_h as usize {
        let row = pixels.get(y * stride..y * stride + sheet_w as usize * 4)?;
        for x in 0..sheet_w as usize {
            let frame = (y / cell_h) * clip.columns as usize + x / cell_w;
            if row[x * 4 + 3] > threshold && frame < clip.count as usize {
                let (fx, fy) = (x % cell_w, y % cell_h);
                left = left.min(fx);
                right = right.max(fx);
                top = top.min(fy);
                bottom = bottom.max(fy);
                found = true;
            }
        }
    }
    found.then(|| (left as i32, top as i32, (right - left + 1) as i32, (bottom - top + 1) as i32))
}

/// The pixels of frame `index` alone, cut out of the sheet: rows of exactly `cell_width * 4` bytes.
///
/// Each frame becomes its own small image, so showing a frame never touches the rest of the strip.
pub fn frame_pixels(pixels: &[u8], stride: usize, clip: &Clip, index: u32) -> Option<Vec<u8>> {
    let (x, y, w, h) = clip.frame_rect(index);
    let (x, y, row_bytes) = (x as usize, y as usize, w as usize * 4);
    let mut out = Vec::with_capacity(row_bytes * h as usize);
    for row in 0..h as usize {
        let start = (y + row) * stride + x * 4;
        out.extend_from_slice(pixels.get(start..start + row_bytes)?);
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn clip(json: &str) -> Result<Vec<Clip>, String> {
        parse(&format!(r#"{{"clips": [{json}]}}"#))
    }

    const IDLE: &str = r#"{"name": "idle", "count": 16, "fps": 8, "cellWidth": 240, "cellHeight": 384,
                           "columns": 16, "rows": 1, "pivotX": 0.5, "pivotY": 0.05, "loop": true, "madeBy": "x"}"#;

    #[test]
    fn the_real_clips_file_is_valid() {
        let clips = parse(include_str!("../../assets/sprites/clips.json")).unwrap();
        let idle = clips.iter().find(|c| c.name == "idle").expect("an idle clip");
        assert!(idle.looped && idle.count > 1);
    }

    #[test]
    fn a_clip_is_read_and_unknown_fields_are_ignored() {
        let idle = &clip(IDLE).unwrap()[0];
        assert_eq!((idle.count, idle.fps, idle.cell_width, idle.cell_height, idle.looped), (16, 8.0, 240, 384, true));
        assert_eq!(idle.sheet_size(), (3840, 384));
        assert_eq!(idle.frame_ms(), 125);
    }

    #[test]
    fn frames_run_left_to_right_then_down() {
        let grid = &clip(r#"{"name": "g", "count": 5, "fps": 10, "cellWidth": 10, "cellHeight": 20, "columns": 3, "rows": 2}"#).unwrap()[0];
        assert_eq!(grid.frame_rect(0), (0, 0, 10, 20));
        assert_eq!(grid.frame_rect(2), (20, 0, 10, 20));
        assert_eq!(grid.frame_rect(3), (0, 20, 10, 20));
        assert_eq!(grid.frame_rect(99), grid.frame_rect(4)); // never outside the clip
    }

    #[test]
    fn a_looping_clip_wraps_and_a_one_shot_clip_stops_on_its_last_frame() {
        let looping = &clip(IDLE).unwrap()[0];
        assert_eq!((looping.next_frame(0), looping.next_frame(15)), (1, 0));
        let once = &clip(r#"{"name": "wave", "count": 3, "fps": 10, "cellWidth": 1, "cellHeight": 1, "columns": 3, "rows": 1}"#).unwrap()[0];
        assert_eq!((once.next_frame(1), once.next_frame(2), once.next_frame(7)), (2, 2, 2));
    }

    #[test]
    fn the_glitch_region_is_optional_and_must_fit_in_a_frame() {
        let with = |region: &str| clip(&format!(r#"{{"name": "a", "count": 1, "fps": 8, "cellWidth": 10, "cellHeight": 10, "columns": 1, "rows": 1, "glitchRegion": {region}}}"#));
        assert_eq!(with("[2, 3, 4, 5]").unwrap()[0].glitch_region, Some([2, 3, 4, 5]));
        assert_eq!(clip(IDLE).unwrap()[0].glitch_region, None);
        let eyes = |region: &str| clip(&format!(r#"{{"name": "a", "count": 1, "fps": 8, "cellWidth": 10, "cellHeight": 10, "columns": 1, "rows": 1, "eyeRegion": {region}}}"#));
        assert_eq!(eyes("[1, 1, 8, 4]").unwrap()[0].eye_region, Some([1, 1, 8, 4]));
        assert!(eyes("[1, 1, 80, 4]").is_err());
        for bad in ["[8, 0, 4, 4]", "[0, 8, 4, 4]", "[-1, 0, 4, 4]", "[0, 0, 0, 4]", "[0, 0, 2147483647, 2147483647]", "[1, 2, 3]", "\"head\""] {
            assert!(with(bad).is_err(), "accepted: {bad}");
        }
    }

    #[test]
    fn a_sitting_clip_says_where_his_seat_is() {
        let json = |seat: &str| format!(r#"{{"clips": [{{"name": "sit", "count": 14, "fps": 6, "cellWidth": 240, "cellHeight": 384, "columns": 14, "rows": 1, "loop": true, "seatPivotY": {seat}}}]}}"#);
        assert_eq!(parse(&json("0.4343")).unwrap()[0].seat_line(), Some(217)); // 43% up from the bottom
        assert!(parse(&json("1.2")).unwrap_err().contains("seatPivotY"));
        assert!(parse(&json("0")).unwrap_err().contains("seatPivotY"));
        assert!(parse(&json("-0.5")).is_err());
    }

    #[test]
    fn a_blank_clip_says_so_and_names_its_tie() {
        let blank = &clip(r#"{"name": "stand", "count": 1, "fps": 1, "cellWidth": 240, "cellHeight": 384, "columns": 1, "rows": 1,
                             "blank": true, "headRegion": [78, 2, 88, 62], "tieRegion": [98, 76, 22, 44]}"#).unwrap()[0];
        assert!(blank.blank && blank.tie_region == Some([98, 76, 22, 44]));
        assert!(!clip(IDLE).unwrap()[0].blank);
        assert!(clip(r#"{"name": "a", "count": 1, "fps": 1, "cellWidth": 10, "cellHeight": 10, "columns": 1, "rows": 1, "tieRegion": [5, 5, 9, 9]}"#).is_err());
        let real = parse(include_str!("../../assets/sprites/clips.json")).unwrap();
        // The real clips: every one drawn blank says where his head is; the walk has its face painted in;
        // the sitting one names its seat.
        for name in ["idle", "wave", "talk_gesture", "think_start", "think", "grab_start", "grab", "grab_end", "sit_down", "sit"] {
            assert!(real.iter().any(|c| c.name == name && c.blank && c.head_region.is_some()), "{name}");
        }
        assert!(real.iter().any(|c| c.name == "walk" && !c.blank));
        assert_eq!(real.iter().find(|c| c.name == "sit").and_then(|c| c.seat_line()), Some(217));
    }

    #[test]
    fn bad_files_are_refused() {
        for bad in [
            r#"{"name": "", "count": 1, "fps": 8, "cellWidth": 1, "cellHeight": 1, "columns": 1, "rows": 1}"#,
            r#"{"name": "../../etc/passwd", "count": 1, "fps": 8, "cellWidth": 1, "cellHeight": 1, "columns": 1, "rows": 1}"#,
            r#"{"name": "a", "count": 0, "fps": 8, "cellWidth": 1, "cellHeight": 1, "columns": 1, "rows": 1}"#,
            r#"{"name": "a", "count": 4, "fps": 8, "cellWidth": 1, "cellHeight": 1, "columns": 3, "rows": 1}"#,
            r#"{"name": "a", "count": 1, "fps": 0, "cellWidth": 1, "cellHeight": 1, "columns": 1, "rows": 1}"#,
            r#"{"name": "a", "count": 1, "fps": 1000, "cellWidth": 1, "cellHeight": 1, "columns": 1, "rows": 1}"#,
            r#"{"name": "a", "count": 1, "fps": 8, "cellWidth": 0, "cellHeight": 1, "columns": 1, "rows": 1}"#,
            r#"{"name": "a", "count": 1, "fps": 8, "cellWidth": 99999, "cellHeight": 1, "columns": 1, "rows": 1}"#,
            r#"{"name": "a", "count": 1, "fps": 8, "cellWidth": 1, "cellHeight": 1, "columns": 4000000000, "rows": 4000000000}"#,
            r#"{"name": "a", "count": -1, "fps": 8, "cellWidth": 1, "cellHeight": 1, "columns": 1, "rows": 1}"#,
            r#"{"name": "a"}"#,
        ] {
            assert!(clip(bad).is_err(), "accepted: {bad}");
        }
        assert!(parse("not json").is_err());
    }

    #[test]
    fn the_click_area_covers_the_visible_pixels_of_every_frame() {
        // Two frames of 4x3 pixels side by side. Frame 0 has a dot at (1,1), frame 1 at (2,2).
        let two = &clip(r#"{"name": "t", "count": 2, "fps": 8, "cellWidth": 4, "cellHeight": 3, "columns": 2, "rows": 1}"#).unwrap()[0];
        let stride = 8 * 4 + 4; // rows may have padding
        let mut pixels = vec![0u8; stride * 3];
        pixels[stride + 4 + 3] = 255; // sheet (1,1): frame 0
        pixels[2 * stride + (4 + 2) * 4 + 3] = 255; // sheet (6,2): frame 1 at (2,2)
        pixels[3] = 5; // nearly invisible: under the threshold
        assert_eq!(opaque_bounds(&pixels, stride, two, 16), Some((1, 1, 2, 2)));
        assert_eq!(opaque_bounds(&vec![0u8; stride * 3], stride, two, 16), None);
        assert_eq!(opaque_bounds(&pixels[..10], stride, two, 16), None); // too short: no panic
    }

    #[test]
    fn a_frame_is_cut_out_of_the_sheet_row_by_row() {
        // A 2x2 grid of 2x1-pixel frames; every pixel's first byte says which sheet pixel it was.
        let grid = &clip(r#"{"name": "t", "count": 4, "fps": 8, "cellWidth": 2, "cellHeight": 1, "columns": 2, "rows": 2}"#).unwrap()[0];
        let stride = 4 * 4 + 3; // with padding
        let mut pixels = vec![0u8; stride * 2];
        for (i, at) in [(0, 0), (1, 4), (2, 8), (3, 12), (4, stride), (5, stride + 4), (6, stride + 8), (7, stride + 12)] {
            pixels[at] = i as u8 + 1;
        }
        let first_bytes = |index| frame_pixels(&pixels, stride, grid, index).unwrap().iter().step_by(4).copied().collect::<Vec<u8>>();
        assert_eq!(first_bytes(0), [1, 2]);
        assert_eq!(first_bytes(1), [3, 4]);
        assert_eq!(first_bytes(2), [5, 6]);
        assert_eq!(first_bytes(3), [7, 8]);
        assert_eq!(frame_pixels(&pixels[..stride], stride, grid, 3), None); // too short: no panic
    }

    #[test]
    fn unused_cells_at_the_end_of_the_grid_do_not_count() {
        let one = &clip(r#"{"name": "t", "count": 1, "fps": 8, "cellWidth": 2, "cellHeight": 1, "columns": 2, "rows": 1}"#).unwrap()[0];
        let pixels = [0, 0, 0, 0, 0, 0, 0, 255, /* second cell, not a frame: */ 0, 0, 0, 255, 0, 0, 0, 0];
        assert_eq!(opaque_bounds(&pixels, 16, one, 16), Some((1, 0, 1, 1)));
    }
}
