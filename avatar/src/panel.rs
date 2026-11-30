//! The panel: the chat box at its two sizes, and where Mr. Kiri is meanwhile.
//!
//! The chat box is the panel. Small, it is the box beside him that it always was, and he sits on its
//! top edge. Full, it fills most of the monitor: his studio on the left (he is inside), the chat wide
//! on the right. This file is the part of that which is plain arithmetic and rules, with no window
//! code in it, so all of it is unit tested: which size a request leads to, where the full size goes
//! on a monitor, where he is, and what the readouts under him say.

#![allow(dead_code)] // the window starts using this in the next commit

/// Room for his 240-pixel picture and a margin.
pub const STUDIO_WIDTH: i32 = 264;
/// The full size is never smaller than this (a smaller monitor gets the small size only) ...
pub const FULL_MIN: (i32, i32) = (1000, 620);
/// ... and never larger than this, however large the monitor.
pub const FULL_MAX: (i32, i32) = (1500, 950);
/// Kept free around the full size on every side.
const EDGE: i32 = 24;

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Size {
    Closed,
    Small,
    Full,
}

/// Something that asks for the panel.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Request {
    /// The key (`kiri panel`): it means "the panel", so it opens the full size and closes it again.
    Toggle,
    Open,
    Close,
    /// Small to full and back (the corner button, Ctrl+M).
    Switch,
    /// Something needs the user (a confirmation card, a notice, listening): it shows where they are.
    Needed,
    /// The Escape key, when no picker or card took it first.
    Escape,
}

/// Where the full panel goes on a monitor of this size: (left, top, width, height), centred;
/// 78% of the width and 80% of the height, within FULL_MIN and FULL_MAX, never larger than the
/// monitor less the free edge. Sizes are rounded to the nearest pixel.
pub fn full_area(monitor: (i32, i32)) -> (i32, i32, i32, i32) {
    let side = |length: i32, share: f64, least: i32, most: i32| {
        let wanted = (f64::from(length.max(0)) * share).round() as i32;
        wanted.clamp(least, most).min((length - 2 * EDGE).max(1))
    };
    let (width, height) = (side(monitor.0, 0.78, FULL_MIN.0, FULL_MAX.0), side(monitor.1, 0.80, FULL_MIN.1, FULL_MAX.1));
    ((monitor.0 - width) / 2, (monitor.1 - height) / 2, width, height)
}

/// Whether the full size fits at all on a monitor of this size.
pub fn full_fits(monitor: (i32, i32)) -> bool {
    monitor.0 - 2 * EDGE >= FULL_MIN.0 && monitor.1 - 2 * EDGE >= FULL_MIN.1
}

/// The studio shows him standing when his picture fits above the readouts, else seated.
pub fn stands_in_studio(panel_height: i32, readouts_height: i32, figure: i32) -> bool {
    panel_height - readouts_height >= figure
}

/// The size a request leads to, from the size the panel has now. Where the full size does not fit,
/// the key opens and closes the small one, and nothing leads to the full size.
pub fn next_size(now: Size, request: Request, full_fits: bool) -> Size {
    use Request::*;
    use Size::*;
    let wanted = match (request, now) {
        (Close | Escape, _) => Closed,
        (Toggle, Full) => Closed,
        (Toggle, Small) if !full_fits => Closed,
        (Toggle | Open, _) => Full,
        (Switch, Small) => Full,
        (Switch, Full) => Small,
        (Switch, Closed) => Closed,
        (Needed, Closed) => Small,
        (Needed, open) => open,
    };
    if wanted == Full && !full_fits { Small } else { wanted }
}

/// Where he is while the panel has a size.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Place {
    /// On the desktop, as without a panel (the small panel is then beside him, or by his head).
    Desktop,
    /// Seated on the small panel's top edge.
    OnPanel,
    /// Inside the full panel.
    Studio,
}

/// What matters about him for that.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Him {
    pub head_mode: bool,
    pub hidden: bool,
    /// There is room above the small panel for his seated figure.
    pub room_above: bool,
}

/// At full size he is in the studio whatever else (hidden or as a head, he is shown there all the
/// same and goes back as he was). On the small panel he sits when he is a full, visible body and
/// there is room.
pub fn place_for(size: Size, him: Him) -> Place {
    match size {
        Size::Full => Place::Studio,
        Size::Small if !him.head_mode && !him.hidden && him.room_above => Place::OnPanel,
        _ => Place::Desktop,
    }
}

/// What the core reports while a full panel watches.
#[derive(Clone, PartialEq, Debug, Default)]
pub struct Status {
    pub brain: Option<String>,
    pub model: Option<String>,
    pub gpu_used_mb: Option<u64>,
    pub gpu_total_mb: Option<u64>,
    pub resting: bool,
}

/// One line under him in the studio.
#[derive(Clone, PartialEq, Debug)]
pub struct Readout {
    pub label: &'static str,
    pub value: String,
    /// How full, 0.0 to 1.0, when the line has a bar.
    pub bar: Option<f64>,
    /// Drawn in red: nearly full, or resting.
    pub warn: bool,
}

const GPU_NEARLY_FULL: f64 = 0.92;
const CONTEXT_NEARLY_FULL: f64 = 0.8;

fn thousands(n: u64) -> String {
    if n >= 1000 { format!("{:.1}K", n as f64 / 1000.0) } else { n.to_string() }
}

/// The readout lines, top to bottom, from what is known. A line whose numbers are missing is left
/// out; nothing here can fail on odd numbers.
pub fn readouts(status: &Status, context: Option<(u64, u64)>, elsewhere: &str) -> Vec<Readout> {
    let mut lines = Vec::new();
    let brain = match (&status.brain, &status.model) {
        _ if status.resting => "resting".to_string(),
        (Some(brain), Some(model)) => format!("{brain} · {model}"),
        (Some(brain), None) => brain.clone(),
        (None, Some(model)) => model.clone(),
        (None, None) => String::new(),
    };
    if !brain.is_empty() {
        lines.push(Readout { label: "BRAIN", value: brain, bar: None, warn: status.resting });
    }
    if let (Some(used), Some(total)) = (status.gpu_used_mb, status.gpu_total_mb)
        && total > 0
    {
        let full = (used as f64 / total as f64).clamp(0.0, 1.0);
        lines.push(Readout { label: "GPU", value: format!("{:.1} / {:.1} GB", used as f64 / 1024.0, total as f64 / 1024.0), bar: Some(full), warn: full > GPU_NEARLY_FULL });
    }
    if let Some((used, size)) = context
        && size > 0
    {
        let full = (used as f64 / size as f64).clamp(0.0, 1.0);
        lines.push(Readout { label: "CTX", value: format!("{} / {}", thousands(used), thousands(size)), bar: Some(full), warn: full > CONTEXT_NEARLY_FULL });
    }
    if !elsewhere.trim().is_empty() {
        lines.push(Readout { label: "ELSEWHERE", value: elsewhere.trim().to_string(), bar: None, warn: false });
    }
    lines
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_full_size_is_centred_and_within_its_limits() {
        assert_eq!(full_area((2560, 1440)), (530, 245, 1500, 950)); // capped by FULL_MAX
        assert_eq!(full_area((1920, 1080)), (211, 108, 1498, 864)); // 78% and 80%
        assert_eq!(full_area((1280, 720)), (140, 50, 1000, 620)); // lifted to FULL_MIN
        for monitor in [(1100, 700), (1048, 668), (3440, 1440), (1000, 3000), (640, 480), (1, 1), (0, 0)] {
            let (left, top, width, height) = full_area(monitor);
            assert!(width >= 1 && height >= 1, "{monitor:?}");
            if full_fits(monitor) {
                assert!(left >= EDGE && top >= EDGE && left + width <= monitor.0 - EDGE && top + height <= monitor.1 - EDGE, "{monitor:?}");
                assert!(width >= FULL_MIN.0 && height >= FULL_MIN.1 && width <= FULL_MAX.0 && height <= FULL_MAX.1, "{monitor:?}");
            }
        }
    }

    #[test]
    fn a_monitor_too_small_gets_the_small_size_only() {
        assert!(full_fits((1280, 720)) && full_fits((1048, 668)));
        assert!(!full_fits((1024, 600)) && !full_fits((800, 1200)) && !full_fits((1047, 900)) && !full_fits((1920, 667)));
    }

    #[test]
    fn every_request_from_every_size() {
        use Request::*;
        use Size::*;
        let table = [
            (Toggle, [Full, Full, Closed]), // from Closed, Small, Full
            (Open, [Full, Full, Full]),
            (Close, [Closed, Closed, Closed]),
            (Switch, [Closed, Full, Small]),
            (Needed, [Small, Small, Full]),
            (Escape, [Closed, Closed, Closed]),
        ];
        for (request, results) in table {
            for (now, wanted) in [Closed, Small, Full].into_iter().zip(results) {
                assert_eq!(next_size(now, request, true), wanted, "{request:?} from {now:?}");
            }
        }
        // Where the full size does not fit, nothing leads to it, and the key opens and closes the small one.
        for request in [Toggle, Open, Close, Switch, Needed, Escape] {
            for now in [Closed, Small] {
                assert_ne!(next_size(now, request, false), Full, "{request:?} from {now:?}");
            }
        }
        assert_eq!((next_size(Closed, Toggle, false), next_size(Small, Toggle, false)), (Small, Closed));
        assert_eq!((next_size(Closed, Open, false), next_size(Small, Switch, false)), (Small, Small));
    }

    #[test]
    fn where_he_is() {
        let him = |head_mode, hidden, room_above| Him { head_mode, hidden, room_above };
        assert_eq!(place_for(Size::Small, him(false, false, true)), Place::OnPanel);
        for other in [him(true, false, true), him(false, true, true), him(false, false, false)] {
            assert_eq!(place_for(Size::Small, other), Place::Desktop, "{other:?}");
        }
        for anyone in [him(false, false, true), him(true, false, false), him(false, true, false), him(true, true, true)] {
            assert_eq!(place_for(Size::Full, anyone), Place::Studio, "{anyone:?}"); // hidden or as a head: in the studio all the same
            assert_eq!(place_for(Size::Closed, anyone), Place::Desktop);
        }
    }

    #[test]
    fn he_stands_in_the_studio_when_he_fits() {
        assert!(stands_in_studio(864, 120, 384) && stands_in_studio(504, 120, 384));
        assert!(!stands_in_studio(620, 260, 384) && !stands_in_studio(503, 120, 384));
    }

    #[test]
    fn the_readouts() {
        let full = Status { brain: Some("local".into()), model: Some("inkling-2-mini".into()), gpu_used_mb: Some(12_800), gpu_total_mb: Some(16_300), resting: false };
        let lines = readouts(&full, Some((9_100, 32_000)), "Claude Code is working in demo");
        assert_eq!(lines.iter().map(|l| l.label).collect::<Vec<_>>(), ["BRAIN", "GPU", "CTX", "ELSEWHERE"]);
        assert_eq!(lines[0], Readout { label: "BRAIN", value: "local · inkling-2-mini".into(), bar: None, warn: false });
        assert_eq!((lines[1].value.as_str(), lines[1].warn), ("12.5 / 15.9 GB", false));
        assert!((lines[1].bar.unwrap() - 12_800.0 / 16_300.0).abs() < 1e-9);
        assert_eq!((lines[2].value.as_str(), lines[2].warn), ("9.1K / 32.0K", false));
        assert_eq!(lines[3].value, "Claude Code is working in demo");

        let nearly = Status { gpu_used_mb: Some(15_700), gpu_total_mb: Some(16_300), ..full.clone() };
        assert!(readouts(&nearly, Some((30_000, 32_000)), "")[1].warn && readouts(&nearly, Some((30_000, 32_000)), "")[2].warn);
        let resting = Status { resting: true, ..full.clone() };
        assert_eq!((readouts(&resting, None, "")[0].value.as_str(), readouts(&resting, None, "")[0].warn), ("resting", true));
        let no_model = Status { model: None, ..full.clone() };
        assert_eq!(readouts(&no_model, None, "")[0].value, "local");

        // Missing or odd numbers leave the line out; nothing panics.
        let labels = |status: &Status, context| readouts(status, context, "  ").iter().map(|l| l.label).collect::<Vec<_>>();
        assert_eq!(labels(&Status::default(), None), Vec::<&str>::new());
        assert_eq!(labels(&Status { gpu_used_mb: Some(5), ..Status::default() }, None), Vec::<&str>::new());
        assert_eq!(labels(&Status { gpu_used_mb: Some(5), gpu_total_mb: Some(0), ..Status::default() }, Some((5, 0))), Vec::<&str>::new());
        let over = readouts(&Status { gpu_used_mb: Some(u64::MAX), gpu_total_mb: Some(1), ..Status::default() }, Some((u64::MAX, 1)), "");
        assert_eq!((over[0].bar, over[1].bar), (Some(1.0), Some(1.0)));
        let odd = Status { brain: Some("<b>far</b> & co".into()), ..Status::default() };
        assert_eq!(readouts(&odd, Some((999, 1000)), "")[0].value, "<b>far</b> & co"); // shown as it is: the labels draw plain text
        assert_eq!(readouts(&odd, Some((999, 1000)), "")[1].value, "999 / 1.0K");
    }
}
