//! The small box and the pages, as plain arithmetic and rules with no window code in it, so all of it
//! is unit tested: what the box shows and when it puts itself away, the column of a page, and what the
//! rings under her say.

/// The drawer's width: it is only there while a page's own settings stand in it.
pub const SIDE_WIDTH: i32 = 340;

/// How wide the direct chat is, at most: a column to read in.
pub const COLUMN: i32 = 780;
/// The room a page keeps free on each side (its own padding).
pub const PAD: i32 = 28;
/// How big her orb is in the window's list, and where there is nothing else to show.
pub const LIST_ORB: i32 = 144;
pub const CROWN_ORB: i32 = 190;

/// Tiles stand side by side from this width on, else one below the other.
pub const TILES: i32 = 1050;

/// How far the reading column stands in from each side of a panel this wide, beyond the panel's own
/// padding: it is centred, and never narrower than the panel allows.
pub fn column_margin(panel_width: i32) -> i32 {
    ((panel_width - 2 * PAD - COLUMN) / 2).max(0)
}

/// How many of its newest entries the box shows: it is for short exchanges, and the whole
/// conversation is in the window.
pub const SMALL_ENTRIES: usize = 6;

/// Is entry `index` of `count` shown, in the box (`small`) or in the window?
pub fn entry_shown(small: bool, index: usize, count: usize) -> bool {
    !small || index + SMALL_ENTRIES >= count
}

/// What keeps the small panel open.
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub struct Held {
    /// A confirmation waits for an answer (hiding would count as "no").
    pub question_open: bool,
    /// A picker or the key field is open.
    pub choosing: bool,
    /// Something is typed and not sent.
    pub draft: bool,
    /// She is thinking, asking, listening or speaking.
    pub busy: bool,
    /// The pointer is on the panel.
    pub pointer_on_it: bool,
}

/// May the box put itself away now?
pub fn may_hide(held: Held) -> bool {
    held == Held::default()
}

/// How long the small panel stays after the last thing that happened in it, in seconds: a short
/// while when it only showed something by itself, longer when the user is using it, and in both
/// cases more for a longer text to read (up to a minute more).
pub fn stays_seconds(newest_chars: usize, used: bool) -> u64 {
    let base = if used { 45 } else { 12 };
    base + (newest_chars as u64 / 20).min(60)
}

/// What the core reports while something watches (the full panel, or her overlay).
#[derive(Clone, PartialEq, Debug, Default, serde::Deserialize)]
#[serde(default)]
pub struct Status {
    pub brain: Option<String>,
    pub model: Option<String>,
    pub gpu_used_mb: Option<u64>,
    pub gpu_total_mb: Option<u64>,
    pub resting: bool,
    pub cpu_percent: Option<u64>,
    pub gpu_percent: Option<u64>,
    pub ram_used_mb: Option<u64>,
    pub ram_total_mb: Option<u64>,
}

impl Status {
    /// The machine's load, for the overlay's readout.
    pub fn load(&self) -> crate::overlay::Load {
        crate::overlay::Load { cpu_percent: self.cpu_percent, ram_mb: self.ram_used_mb.zip(self.ram_total_mb), gpu_percent: self.gpu_percent,
                               vram_mb: self.gpu_used_mb.zip(self.gpu_total_mb) }
    }
}

/// One ring under her: how full something is, in a word and in full.
#[derive(Clone, PartialEq, Debug)]
pub struct Vital {
    pub name: &'static str,
    /// What stands inside the ring: "20%", "12.5".
    pub short: String,
    /// What the pointer resting on it says: "RAM 9.1 of 31.2 GB".
    pub full: String,
    /// How full, 0.0 to 1.0; None while the figure is not known (an empty ring).
    pub share: Option<f64>,
    /// Drawn in amber: nearly full.
    pub warn: bool,
}

/// On a question's card: does this detail fit on one line beside its name, in a box this wide?
/// One with several lines, or longer than the line, keeps lines of its own.
pub fn fits_beside(name: &str, value: &str, width: i32) -> bool {
    let room = ((width - 44 - 110).max(0) as f32 / 7.4) as usize; // about how many characters fit beside the name
    name.chars().count() <= 12 && !value.contains('\n') && value.chars().count() <= room
}

const GPU_NEARLY_FULL: f64 = 0.92;
const CONTEXT_NEARLY_FULL: f64 = 0.8;

fn thousands(n: u64) -> String {
    if n >= 1000 { format!("{:.1}k", n as f64 / 1000.0) } else { n.to_string() }
}

/// The five rings, always the same five in the same order, so nothing jumps when a figure comes or
/// goes: the conversation's share of the model's context, then the machine. A figure that is not
/// known (or makes no sense) is an empty ring; nothing here can fail on odd numbers.
pub fn vitals(status: &Status, context: Option<(u64, u64)>) -> Vec<Vital> {
    let share = |used: u64, total: u64| (used as f64 / total as f64).clamp(0.0, 1.0);
    let unknown = |name: &'static str, what: &str| Vital { name, short: "–".to_string(), full: format!("{what}: not known yet"), share: None, warn: false };
    let percent = |name: &'static str, what: &str, value: Option<u64>| match value {
        Some(value) => Vital { name, short: format!("{}%", value.min(100)), full: format!("{what} {}%", value.min(100)), share: Some(share(value.min(100), 100)), warn: false },
        None => unknown(name, what),
    };
    let memory = |name: &'static str, what: &str, sizes: Option<(u64, u64)>, nearly: f64| match sizes {
        Some((used, total)) if total > 0 => {
            let full = share(used, total);
            let gigabytes = |megabytes: u64| megabytes as f64 / 1024.0;
            Vital { name, short: format!("{:.1}", gigabytes(used.min(total))), full: format!("{what} {:.1} of {:.1} GB", gigabytes(used.min(total)), gigabytes(total)), share: Some(full), warn: full > nearly }
        }
        _ => unknown(name, what),
    };
    let context = match context {
        Some((used, size)) if size > 0 => {
            let full = share(used, size);
            Vital { name: "Context", short: format!("{}%", (full * 100.0).round() as u64), full: format!("Context {} of {} tokens", thousands(used), thousands(size)), share: Some(full), warn: full > CONTEXT_NEARLY_FULL }
        }
        _ => unknown("Context", "Context"),
    };
    vec![
        context,
        percent("CPU", "Processor", status.cpu_percent),
        memory("RAM", "Memory", status.ram_used_mb.zip(status.ram_total_mb), 2.0),
        percent("GPU", "Graphics card", status.gpu_percent),
        memory("VRAM", "Video memory", status.gpu_used_mb.zip(status.gpu_total_mb), GPU_NEARLY_FULL),
    ]
}

/// What the top bar says beside the brain's name: the model that answers, or that she rests.
pub fn runs_on(status: &Status) -> Option<String> {
    if status.resting {
        return Some("resting".to_string());
    }
    status.model.as_ref().map(|model| model.trim().to_string()).filter(|model| !model.is_empty())
}

/// The small line under an answer: which model wrote it, how long it took, how fast it wrote, and
/// where it ran. Only what is known is said; nothing known, nothing shown.
pub fn facts_line(model: Option<&str>, seconds: Option<f64>, tokens_out: Option<u32>, source: &str) -> String {
    let seconds = seconds.filter(|s| s.is_finite() && *s >= 0.0);
    let mut parts: Vec<String> = Vec::new();
    if let Some(model) = model.map(str::trim).filter(|model| !model.is_empty()) {
        parts.push(model.to_string());
    }
    if let Some(s) = seconds {
        parts.push(if s < 10.0 { format!("{s:.1} s") } else { format!("{s:.0} s") });
    }
    if let (Some(s), Some(tokens)) = (seconds.filter(|s| *s > 0.2), tokens_out.filter(|tokens| *tokens > 0)) {
        parts.push(format!("{:.0} tok/s", f64::from(tokens) / s));
    }
    if !source.is_empty() {
        parts.push(source.to_string());
    }
    parts.join("   ")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_small_size_shows_only_the_newest_entries() {
        assert!((0..40).all(|index| entry_shown(false, index, 40)));
        let shown: Vec<usize> = (0..40).filter(|&index| entry_shown(true, index, 40)).collect();
        assert_eq!(shown, (34..40).collect::<Vec<_>>());
        assert!((0..3).all(|index| entry_shown(true, index, 3))); // fewer than the limit: all of them
    }

    #[test]
    fn only_an_idle_small_panel_hides_itself() {
        let idle = Held::default();
        assert!(may_hide(idle));
        for held in [
            Held { question_open: true, ..idle },
            Held { choosing: true, ..idle },
            Held { draft: true, ..idle },
            Held { busy: true, ..idle },
            Held { pointer_on_it: true, ..idle },
        ] {
            assert!(!may_hide(held), "{held:?}");
        }
    }

    #[test]
    fn it_stays_longer_when_used_and_for_longer_texts() {
        assert_eq!(stays_seconds(22, false), 13); // "Claude Code is done": gone in a moment
        assert_eq!(stays_seconds(0, true), 45);
        assert_eq!(stays_seconds(600, true), 75);
        assert_eq!(stays_seconds(1_000_000, false), 72); // never more than a minute extra
        assert!(stays_seconds(200, true) > stays_seconds(200, false));
    }

    #[test]
    fn a_short_detail_sits_beside_its_name_and_a_long_one_does_not() {
        assert!(fits_beside("tunnel", "Home VPN", 380));
        assert!(!fits_beside("task", &"word ".repeat(30), 380)); // longer than the line
        assert!(fits_beside("task", &"word ".repeat(30), 1500)); // the full panel has the room
        assert!(!fits_beside("sends", "one\ntwo", 1500)); // several lines
        assert!(!fits_beside("a very long name of a detail", "x", 1500));
        assert!(!fits_beside("x", "y", 0) && !fits_beside("x", "y", -500)); // no room: never a panic
    }

    #[test]
    fn the_rings() {
        let full = Status { brain: Some("local".into()), model: Some("qwen4".into()), gpu_used_mb: Some(12_800), gpu_total_mb: Some(16_300),
                            cpu_percent: Some(7), gpu_percent: Some(41), ram_used_mb: Some(9_318), ram_total_mb: Some(31_900), resting: false };
        let rings = vitals(&full, Some((9_100, 32_000)));
        assert_eq!(rings.iter().map(|r| r.name).collect::<Vec<_>>(), ["Context", "CPU", "RAM", "GPU", "VRAM"]);
        assert_eq!(rings.iter().map(|r| r.short.as_str()).collect::<Vec<_>>(), ["28%", "7%", "9.1", "41%", "12.5"]);
        assert_eq!(rings[0].full, "Context 9.1k of 32.0k tokens");
        assert_eq!((rings[1].full.as_str(), rings[1].share), ("Processor 7%", Some(0.07)));
        assert_eq!(rings[2].full, "Memory 9.1 of 31.2 GB");
        assert_eq!(rings[4].full, "Video memory 12.5 of 15.9 GB");
        assert!((rings[4].share.unwrap() - 12_800.0 / 16_300.0).abs() < 1e-9);
        assert!(rings.iter().all(|r| !r.warn));

        let nearly = Status { gpu_used_mb: Some(15_700), gpu_total_mb: Some(16_300), ram_used_mb: Some(31_800), ..full.clone() };
        let warned: Vec<&str> = vitals(&nearly, Some((30_000, 32_000))).iter().filter(|r| r.warn).map(|r| r.name).collect();
        assert_eq!(warned, ["Context", "VRAM"]); // full memory is the system's business, not a warning of hers

        // Always five: what is not known, or makes no sense, is an empty ring. Nothing runs past its end.
        for (status, context) in [(Status::default(), None), (Status { gpu_used_mb: Some(5), ram_used_mb: Some(5), ..Status::default() }, None),
                                  (Status { gpu_used_mb: Some(5), gpu_total_mb: Some(0), ram_used_mb: Some(1), ram_total_mb: Some(0), ..Status::default() }, Some((5, 0)))] {
            let rings = vitals(&status, context);
            assert_eq!(rings.len(), 5);
            assert!(rings.iter().all(|r| r.share.is_none() && r.short == "–" && !r.warn && r.full.ends_with("not known yet")));
        }
        let over = vitals(&Status { gpu_used_mb: Some(u64::MAX), gpu_total_mb: Some(1), cpu_percent: Some(9000), ..Status::default() }, Some((u64::MAX, 1)));
        assert!(over.iter().all(|r| r.share.is_none_or(|share| (0.0..=1.0).contains(&share))));
        assert_eq!((over[1].short.as_str(), over[4].short.as_str(), over[0].short.as_str()), ("100%", "0.0", "100%"));
    }

    #[test]
    fn what_she_runs_on() {
        let status = Status { model: Some(" qwen4 ".into()), ..Status::default() };
        assert_eq!(runs_on(&status).as_deref(), Some("qwen4"));
        assert_eq!(runs_on(&Status { resting: true, ..status.clone() }).as_deref(), Some("resting"));
        assert_eq!(runs_on(&Status { model: Some("  ".into()), ..Status::default() }), None);
        assert_eq!(runs_on(&Status::default()), None);
    }

    #[test]
    fn the_facts_line_shows_only_what_is_known() {
        assert_eq!(facts_line(Some("Inkling 2 Mini"), Some(5.2), Some(369), "local"), "Inkling 2 Mini   5.2 s   71 tok/s   local");
        assert_eq!(facts_line(Some("Inkling 2 Mini"), Some(5.2), None, "local"), "Inkling 2 Mini   5.2 s   local");
        assert_eq!(facts_line(None, Some(0.1), Some(40), "cloud"), "0.1 s   cloud"); // too short a time to make a speed of
        assert_eq!(facts_line(None, None, Some(40), ""), "");
        assert_eq!(facts_line(None, None, None, ""), "");
        assert_eq!(facts_line(Some(""), Some(f64::NAN), Some(3), "local"), "local");
        assert_eq!(facts_line(None, Some(-2.0), None, ""), "");
        assert_eq!(facts_line(None, Some(75.0), Some(0), ""), "75 s");
    }

    #[test]
    fn the_reading_column_is_centred_and_never_wider_than_the_panel() {
        assert_eq!(column_margin(COLUMN + 2 * PAD), 0);
        assert_eq!(column_margin(COLUMN + 2 * PAD + 200), 100);
        assert_eq!(column_margin(600), 0); // a narrow panel: its padding is all the room there is
        assert_eq!(column_margin(0), 0);
    }
}
