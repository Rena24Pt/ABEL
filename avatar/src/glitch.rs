//! The glitch marks on Mr. Kiri's head (the cyan and red bars on his cheeks, the stray pixels).
//!
//! In the drawn frames they are part of the picture, so they could only move with his head. At
//! start, each frame is split: the coloured marks are lifted into two small layers (red, cyan) and
//! the frame underneath is repaired. The layers are then drawn back on top, usually exactly where
//! they were, and now and then, for a fraction of a second, shifted or missing: a twitch.
//!
//! Everything here works on plain pixel buffers and numbers, so it is unit tested.

use crate::clips::Rect;

/// Index of the red layer and of the cyan layer.
pub const RED: usize = 0;
pub const CYAN: usize = 1;

/// How much redder (or more cyan) than grey a pixel must be to count as a glitch mark. The rest of
/// the character is drawn in greys, where the three colour channels are nearly equal.
const CHROMA: i32 = 30;
/// A fainter tint is enough for a pixel that touches a mark: that is the mark's soft edge.
const EDGE_CHROMA: i32 = 10;
const EDGE_STEPS: usize = 3;
const MIN_ALPHA: u8 = 40;

/// A small picture cut out of a frame: where it sits in the frame, and its own pixels.
#[derive(Debug, PartialEq)]
pub struct Layer {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
    /// `width * height * 4` bytes, same pixel format as the frame.
    pub pixels: Vec<u8>,
}

fn kind_of(px: &[u8], chroma: i32) -> Option<usize> {
    // Pixels are blue, green, red, alpha.
    let (b, g, r, a) = (px[0] as i32, px[1] as i32, px[2] as i32, px[3]);
    if a < MIN_ALPHA {
        None
    } else if r - g.max(b) > chroma {
        Some(RED)
    } else if g.min(b) - r > chroma {
        Some(CYAN)
    } else {
        None
    }
}

/// Lift the glitch marks inside `region` out of `frame` (tight rows of `width * 4` bytes).
///
/// Returns the red and the cyan layer (None when the frame has no such pixels). In `frame`, every
/// lifted pixel is replaced by the nearest pixel above or below it that is not a mark: the bars are
/// wide and flat, so what is right above and below them is what they cover.
pub fn split(frame: &mut [u8], width: usize, height: usize, region: Rect) -> [Option<Layer>; 2] {
    if frame.len() < width * height * 4 {
        return [None, None];
    }
    let (x0, y0) = (region.0.max(0) as usize, region.1.max(0) as usize);
    let (x1, y1) = (((region.0 + region.2).max(0) as usize).min(width), ((region.1 + region.3).max(0) as usize).min(height));
    let at = |x: usize, y: usize| (y * width + x) * 4;

    let mut kinds: Vec<Option<usize>> = vec![None; width * height];
    for y in y0..y1 {
        for x in x0..x1 {
            kinds[y * width + x] = kind_of(&frame[at(x, y)..at(x, y) + 4], CHROMA);
        }
    }
    // Take the soft edges along: faintly tinted pixels that touch a mark of the same colour. Without
    // this a pale ghost of each bar stays behind when the bar moves.
    for _ in 0..EDGE_STEPS {
        let before = kinds.clone();
        for y in y0..y1 {
            for x in x0..x1 {
                if before[y * width + x].is_some() {
                    continue;
                }
                let Some(kind) = kind_of(&frame[at(x, y)..at(x, y) + 4], EDGE_CHROMA) else {
                    continue;
                };
                let touches = (y.saturating_sub(1)..=(y + 1).min(height - 1))
                    .any(|ny| (x.saturating_sub(1)..=(x + 1).min(width - 1)).any(|nx| before[ny * width + nx] == Some(kind)));
                if touches {
                    kinds[y * width + x] = Some(kind);
                }
            }
        }
    }

    let layers = [RED, CYAN].map(|kind| {
        let marks = || (y0..y1).flat_map(|y| (x0..x1).map(move |x| (x, y))).filter(|&(x, y)| kinds[y * width + x] == Some(kind));
        let (left, right) = (marks().map(|p| p.0).min()?, marks().map(|p| p.0).max()?);
        let (top, bottom) = (marks().map(|p| p.1).min()?, marks().map(|p| p.1).max()?);
        let (w, h) = (right - left + 1, bottom - top + 1);
        let mut pixels = vec![0u8; w * h * 4];
        for (x, y) in marks() {
            let to = ((y - top) * w + (x - left)) * 4;
            pixels[to..to + 4].copy_from_slice(&frame[at(x, y)..at(x, y) + 4]);
        }
        Some(Layer { x: left as i32, y: top as i32, width: w as i32, height: h as i32, pixels })
    });

    // Repair the frame under the lifted marks.
    for y in y0..y1 {
        for x in x0..x1 {
            if kinds[y * width + x].is_none() {
                continue;
            }
            let free = |yy: usize| kinds[yy * width + x].is_none();
            let above = (0..y).rev().find(|&yy| free(yy));
            let below = (y + 1..height).find(|&yy| free(yy));
            let source = match (above, below) {
                (Some(a), Some(b)) => Some(if y - a <= b - y { a } else { b }),
                (a, b) => a.or(b),
            };
            let replacement: [u8; 4] = source.map_or([0; 4], |yy| frame[at(x, yy)..at(x, yy) + 4].try_into().unwrap());
            frame[at(x, y)..at(x, y) + 4].copy_from_slice(&replacement);
        }
    }
    layers
}

/// How the two layers are drawn right now.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Twitch {
    pub dx: [i32; 2],
    pub dy: [i32; 2],
    pub visible: [bool; 2],
}

impl Twitch {
    /// Everything where the artist drew it.
    pub const REST: Twitch = Twitch { dx: [0, 0], dy: [0, 0], visible: [true, true] };
}

impl Default for Twitch {
    fn default() -> Self {
        Twitch::REST
    }
}

pub const MAX_SHIFT_X: i32 = 4;
pub const MAX_SHIFT_Y: i32 = 1;
const CALM_MIN_MS: u64 = 300;
const CALM_SPAN_MS: u32 = 1100;
const STEP_MIN_MS: u64 = 50;
const STEP_SPAN_MS: u32 = 70;

/// Decides when the marks twitch: calm for about a second (0.3 to 1.4 s), then a burst of one to four quick
/// displaced steps, then calm again. Between bursts nothing runs.
#[derive(Debug, Default)]
pub struct GlitchClock {
    steps_left: u32,
}

impl GlitchClock {
    /// The next look of the layers, and how many milliseconds it lasts. `random(n)` must return a
    /// number below `n`.
    pub fn next(&mut self, random: &mut dyn FnMut(u32) -> u32) -> (Twitch, u64) {
        if self.steps_left == 0 {
            self.steps_left = 2 + random(4); // a burst: 1 to 4 displaced steps, then the step back to rest
        }
        self.steps_left -= 1;
        if self.steps_left == 0 {
            return (Twitch::REST, CALM_MIN_MS + random(CALM_SPAN_MS) as u64);
        }
        let mut twitch = Twitch::REST;
        for layer in [RED, CYAN] {
            twitch.dx[layer] = random(2 * MAX_SHIFT_X as u32 + 1) as i32 - MAX_SHIFT_X;
            twitch.dy[layer] = random(2 * MAX_SHIFT_Y as u32 + 1) as i32 - MAX_SHIFT_Y;
            twitch.visible[layer] = random(6) != 0;
        }
        (twitch, STEP_MIN_MS + random(STEP_SPAN_MS) as u64)
    }
}

// --- the teleport ---------------------------------------------------------------------------------

/// One horizontal strip of his picture during a teleport: its rows, how far it is pushed sideways,
/// and whether it is still there.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Band {
    pub y: i32,
    pub height: i32,
    pub dx: i32,
    pub shown: bool,
}

/// A coloured bar of the glitch, like the marks on his cheeks but bigger: its rectangle and which
/// of his two colours it has (`RED` or `CYAN`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Bar {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
    pub colour: usize,
}

/// How his picture looks at one moment of a teleport.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Tear {
    pub bands: Vec<Band>,
    pub bars: Vec<Bar>,
}

/// How many steps a teleport's vanishing (or appearing) takes, and how long each lasts.
pub const TELEPORT_STEPS: u32 = 9;
pub const TELEPORT_STEP_MS: u64 = 34;

/// His picture torn into strips for one step of a teleport. `gone` runs from 0.0 (all of him is
/// there, barely disturbed) to 1.0 (nothing is left): the further along, the more strips are
/// missing, the further the rest are pushed, and the more coloured bars cross him.
pub fn tear(width: i32, height: i32, gone: f32, random: &mut dyn FnMut(u32) -> u32) -> Tear {
    let gone = gone.clamp(0.0, 1.0);
    if width <= 0 || height <= 0 {
        return Tear::default();
    }
    let reach = (6.0 + 54.0 * gone) as u32; // how far a strip can be pushed
    let mut bands = Vec::new();
    let mut y = 0;
    while y < height {
        let band_height = (5 + random(22) as i32).min(height - y);
        let shown = random(1000) as f32 >= gone * 1000.0;
        let dx = random(2 * reach + 1) as i32 - reach as i32;
        bands.push(Band { y, height: band_height, dx, shown });
        y += band_height;
    }
    let count = (2.0 + 10.0 * (1.0 - (2.0 * gone - 1.0).abs())) as u32; // most in the middle of the teleport
    let bars = (0..count)
        .map(|_| {
            let bar_width = 18 + random((width / 2).max(1) as u32) as i32;
            Bar {
                x: random((width - bar_width / 2).max(1) as u32) as i32 - bar_width / 4,
                y: random(height as u32) as i32,
                width: bar_width,
                height: 2 + random(5) as i32,
                colour: if random(2) == 0 { RED } else { CYAN },
            }
        })
        .collect();
    Tear { bands, bars }
}

#[cfg(test)]
mod tests {
    use super::*;

    const GREY: [u8; 4] = [200, 200, 200, 255];
    const DARK: [u8; 4] = [30, 30, 30, 255];
    const RED_PX: [u8; 4] = [40, 30, 220, 255]; // blue, green, red, alpha
    const CYAN_PX: [u8; 4] = [190, 180, 20, 255];
    const CLEAR: [u8; 4] = [0, 0, 0, 0];

    fn image(rows: &[&[[u8; 4]]]) -> Vec<u8> {
        rows.iter().flat_map(|row| row.iter().flatten().copied()).collect()
    }

    fn pixel(frame: &[u8], width: usize, x: usize, y: usize) -> [u8; 4] {
        frame[(y * width + x) * 4..(y * width + x) * 4 + 4].try_into().unwrap()
    }

    #[test]
    fn marks_are_lifted_into_their_own_layers() {
        let mut frame = image(&[
            &[GREY, GREY, GREY, GREY],
            &[GREY, RED_PX, RED_PX, CYAN_PX],
            &[GREY, GREY, GREY, GREY],
        ]);
        let [red, cyan] = split(&mut frame, 4, 3, (0, 0, 4, 3));
        assert_eq!(red, Some(Layer { x: 1, y: 1, width: 2, height: 1, pixels: [RED_PX, RED_PX].concat() }));
        assert_eq!(cyan, Some(Layer { x: 3, y: 1, width: 1, height: 1, pixels: CYAN_PX.to_vec() }));
    }

    #[test]
    fn the_frame_is_repaired_from_above_and_below() {
        // A red bar across a light screen, a dark bezel and the empty space beside the head.
        let mut frame = image(&[
            &[GREY, DARK, CLEAR],
            &[RED_PX, RED_PX, RED_PX],
            &[RED_PX, RED_PX, RED_PX],
            &[GREY, DARK, CLEAR],
        ]);
        split(&mut frame, 3, 4, (0, 0, 3, 4));
        for y in 0..4 {
            assert_eq!([pixel(&frame, 3, 0, y), pixel(&frame, 3, 1, y), pixel(&frame, 3, 2, y)], [GREY, DARK, CLEAR], "row {y}");
        }
    }

    #[test]
    fn a_mark_at_the_edge_of_the_frame_is_repaired_from_the_one_side_there_is() {
        let mut frame = image(&[&[RED_PX], &[DARK]]);
        split(&mut frame, 1, 2, (0, 0, 1, 2));
        assert_eq!(pixel(&frame, 1, 0, 0), DARK);
        let mut only = image(&[&[RED_PX]]);
        split(&mut only, 1, 1, (0, 0, 1, 1));
        assert_eq!(pixel(&only, 1, 0, 0), CLEAR); // nothing to copy from: transparent
    }

    #[test]
    fn colour_outside_the_region_is_left_alone() {
        // The red letters on his tie are not glitch marks.
        let original = image(&[&[GREY, RED_PX], &[RED_PX, GREY]]);
        let mut frame = original.clone();
        let [red, cyan] = split(&mut frame, 2, 2, (0, 0, 2, 1));
        assert_eq!(red.map(|l| (l.x, l.y, l.width, l.height)), Some((1, 0, 1, 1)));
        assert_eq!(cyan, None);
        assert_eq!(pixel(&frame, 2, 0, 1), RED_PX);
        assert_eq!(pixel(&frame, 2, 1, 0), GREY); // repaired from below, which is not a mark of the region
    }

    #[test]
    fn the_soft_edge_of_a_mark_goes_with_it() {
        let pink = [185, 185, 205, 255]; // a faint red tint: not a mark by itself
        let mut frame = image(&[&[GREY, pink, RED_PX, pink, pink, GREY, pink]]);
        let [red, _] = split(&mut frame, 7, 1, (0, 0, 7, 1));
        let red = red.unwrap();
        assert_eq!((red.x, red.width), (1, 4)); // both neighbours and the one next to them, not the far one
        let mut alone = image(&[&[GREY, pink, pink, GREY]]);
        assert_eq!(split(&mut alone, 4, 1, (0, 0, 4, 1)), [None, None]); // a faint tint with no mark near it stays
    }

    #[test]
    fn greys_and_faint_pixels_are_not_marks() {
        let faint_red = [5, 5, 30, 30]; // almost transparent
        let warm_grey = [190, 200, 215, 255];
        let original = image(&[&[GREY, DARK, faint_red, warm_grey]]);
        let mut frame = original.clone();
        assert_eq!(split(&mut frame, 4, 1, (0, 0, 4, 1)), [None, None]);
        assert_eq!(frame, original);
    }

    #[test]
    fn a_region_reaching_outside_the_frame_or_a_short_buffer_does_not_panic() {
        let mut frame = image(&[&[RED_PX, GREY]]);
        let [red, _] = split(&mut frame, 2, 1, (-5, -5, 100, 100));
        assert!(red.is_some());
        assert_eq!(split(&mut [0u8; 3], 2, 1, (0, 0, 2, 1)), [None, None]);
    }

    fn dice(seed: u32) -> impl FnMut(u32) -> u32 {
        let mut state = seed;
        move |n: u32| {
            state = state.wrapping_mul(1664525).wrapping_add(1013904223);
            (state >> 8) % n.max(1)
        }
    }

    #[test]
    fn a_torn_picture_is_still_the_whole_picture_cut_into_strips() {
        for step in 0..=10 {
            let torn = tear(240, 384, step as f32 / 10.0, &mut dice(step + 1));
            let mut y = 0;
            for band in &torn.bands {
                assert_eq!(band.y, y, "strips follow one another without gaps or overlaps");
                assert!(band.height >= 1 && band.dx.abs() <= 60);
                y += band.height;
            }
            assert_eq!(y, 384);
            assert!(torn.bars.iter().all(|b| b.width > 0 && b.height > 0 && b.y >= 0 && b.y < 384 && (b.colour == RED || b.colour == CYAN)));
        }
    }

    #[test]
    fn the_further_the_teleport_the_less_of_him_is_left() {
        let shown = |gone: f32| (0..40).map(|seed| tear(240, 384, gone, &mut dice(seed)).bands.iter().filter(|b| b.shown).map(|b| b.height).sum::<i32>()).sum::<i32>();
        let (start, middle, end) = (shown(0.0), shown(0.5), shown(1.0));
        assert_eq!(start, 40 * 384); // nothing missing yet
        assert!(middle < start * 7 / 10 && middle > start * 3 / 10, "{middle}");
        assert_eq!(end, 0); // gone
        let push = |gone: f32| (0..40).flat_map(|seed| tear(240, 384, gone, &mut dice(seed)).bands).map(|b| b.dx.abs()).max().unwrap();
        assert!(push(0.0) <= 6 && push(1.0) > 30);
    }

    #[test]
    fn the_coloured_bars_peak_in_the_middle_and_odd_sizes_do_not_panic() {
        let bars = |gone: f32| tear(240, 384, gone, &mut dice(7)).bars.len();
        assert!(bars(0.5) > bars(0.0) && bars(0.5) > bars(1.0) && bars(0.0) >= 2);
        assert_eq!(tear(0, 384, 0.5, &mut dice(1)), Tear::default());
        assert_eq!(tear(240, -3, 0.5, &mut dice(1)), Tear::default());
        assert!(!tear(1, 1, 0.5, &mut dice(1)).bands.is_empty());
        assert_eq!(tear(240, 384, 7.0, &mut dice(3)).bands.iter().filter(|b| b.shown).count(), 0); // more than "all gone" is all gone
    }

    /// A scripted "random" source: returns the given numbers, each kept below `n`.
    fn scripted(values: Vec<u32>) -> impl FnMut(u32) -> u32 {
        let mut values = values.into_iter().cycle();
        move |n| values.next().unwrap() % n
    }

    #[test]
    fn a_burst_ends_at_rest_and_is_followed_by_a_calm_pause() {
        let mut clock = GlitchClock::default();
        let mut random = scripted(vec![1, 7, 2, 3, 8, 0, 1]); // burst of 3: two displaced steps, then rest
        let (first, first_ms) = clock.next(&mut random);
        let (second, _) = clock.next(&mut random);
        let (third, calm_ms) = clock.next(&mut random);
        assert_ne!(first, Twitch::REST);
        assert_ne!(second, Twitch::REST);
        assert_eq!(third, Twitch::REST);
        assert!(first_ms < 150 && calm_ms >= 300, "{first_ms} {calm_ms}");
    }

    #[test]
    fn twitches_stay_small_and_the_clock_always_comes_back_to_rest() {
        let mut clock = GlitchClock::default();
        let mut state = 12345u32;
        let mut random = move |n: u32| {
            state = state.wrapping_mul(1664525).wrapping_add(1013904223);
            (state >> 8) % n
        };
        let (mut rests, mut since_rest, mut hidden) = (0, 0, 0);
        for _ in 0..5000 {
            let (twitch, ms) = clock.next(&mut random);
            assert!(twitch.dx.iter().all(|d| d.abs() <= MAX_SHIFT_X) && twitch.dy.iter().all(|d| d.abs() <= MAX_SHIFT_Y));
            assert!((50..=1400).contains(&ms));
            hidden += twitch.visible.iter().filter(|v| !**v).count();
            if twitch == Twitch::REST && ms >= 300 {
                rests += 1;
                since_rest = 0;
            } else {
                since_rest += 1;
                assert!(since_rest <= 4, "a burst never lasts more than four steps");
            }
        }
        assert!(rests > 1000 && hidden > 0);
    }
}
