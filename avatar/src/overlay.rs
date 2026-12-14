//! ABEL's overlay, as plain rules: when she is on the screen, what the rings under her say, which colour
//! she is. The window itself (main.rs) and her orb (orb.rs) only draw what these say.
//!
//! She is hidden until called. She appears for three things: the user's key, a notice, and a
//! spoken exchange. For the first two she stays until she is put away; for the last she leaves by
//! herself when it is over, unless she was already there to stay.

/// Whether she is on the screen, and whether she stays until put away.
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub struct Shown {
    pub visible: bool,
    pub stays: bool,
}

/// What happened.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Event {
    /// The user's key: there or away.
    Toggle,
    Show,
    Hide,
    /// The chat line was asked for: she is there for it.
    Chat,
    /// Something to tell the user: she stays until it is put away.
    Notice,
    /// She is listening, or answering what was said.
    Voice,
    /// That exchange is over (its text has been up long enough).
    VoiceOver,
}

pub fn after(now: Shown, event: Event) -> Shown {
    match event {
        Event::Toggle if now.visible => Shown::default(),
        Event::Toggle | Event::Show | Event::Chat | Event::Notice => Shown { visible: true, stays: true },
        Event::Hide => Shown::default(),
        Event::Voice => Shown { visible: true, stays: now.visible && now.stays },
        Event::VoiceOver if now.stays => now,
        Event::VoiceOver => Shown::default(),
    }
}

/// Her colour: the brain that answers decides it.
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub enum Colour {
    #[default]
    Green,
    Blue,
    Red,
}

impl Colour {
    /// From the core's word for it. Anything unknown is green, the colour of "on this machine".
    pub fn named(name: &str) -> Colour {
        match name {
            "blue" => Colour::Blue,
            "red" => Colour::Red,
            _ => Colour::Green,
        }
    }

    pub fn rgb(self) -> (f32, f32, f32) {
        match self {
            Colour::Green => (0.30, 0.95, 0.55),
            Colour::Blue => (0.30, 0.62, 1.0),
            Colour::Red => (1.0, 0.27, 0.30),
        }
    }
}

/// A colour part of the way from one to another (`share` 0 is the first, 1 the second).
pub fn mixed(from: (f32, f32, f32), to: (f32, f32, f32), share: f32) -> (f32, f32, f32) {
    let share = if share.is_finite() { share.clamp(0.0, 1.0) } else { 1.0 };
    (from.0 + (to.0 - from.0) * share, from.1 + (to.1 - from.1) * share, from.2 + (to.2 - from.2) * share)
}

/// A colour as `#rrggbb`.
pub fn hex(colour: (f32, f32, f32)) -> String {
    let part = |share: f32| (share.clamp(0.0, 1.0) * 255.0).round() as u8;
    format!("#{:02x}{:02x}{:02x}", part(colour.0), part(colour.1), part(colour.2))
}

/// How loaded the machine is, as the core reports it (each number may be missing).
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub struct Load {
    pub cpu_percent: Option<u64>,
    pub ram_mb: Option<(u64, u64)>,
    pub gpu_percent: Option<u64>,
    pub vram_mb: Option<(u64, u64)>,
}

/// The four small rings under her: what they are called, and how full each is (none: not known).
/// The last is true when the video memory is nearly full, which is the one that stops a model.
pub fn gauges(load: Load) -> [(&'static str, Option<f64>, bool); 4] {
    let percent = |value: Option<u64>| value.map(|p| p.min(100) as f64 / 100.0);
    let part = |pair: Option<(u64, u64)>| pair.filter(|(_, total)| *total > 0).map(|(used, total)| (used as f64 / total as f64).min(1.0));
    let vram = part(load.vram_mb);
    [("CPU", percent(load.cpu_percent), false), ("RAM", part(load.ram_mb), false), ("GPU", percent(load.gpu_percent), false), ("VRAM", vram, vram.is_some_and(|share| share >= 0.92))]
}

/// How far from the screen's edges she is, and how big.
pub const EDGE: i32 = 10;
pub const ORB: i32 = 190;
/// The room the small rings take under the orb.
pub const READOUT: i32 = 38;

#[cfg(test)]
mod tests {
    use super::*;

    const AWAY: Shown = Shown { visible: false, stays: false };
    const STAYING: Shown = Shown { visible: true, stays: true };
    const PASSING: Shown = Shown { visible: true, stays: false };

    #[test]
    fn she_is_hidden_until_called_and_the_key_brings_and_sends_her() {
        assert_eq!(Shown::default(), AWAY);
        assert_eq!(after(AWAY, Event::Toggle), STAYING);
        assert_eq!(after(STAYING, Event::Toggle), AWAY);
        assert_eq!(after(PASSING, Event::Toggle), AWAY); // the key always puts her away when she is there
        assert_eq!((after(AWAY, Event::Show), after(STAYING, Event::Hide), after(AWAY, Event::Chat)), (STAYING, AWAY, STAYING));
    }

    #[test]
    fn after_a_notice_she_stays_until_put_away() {
        let noticed = after(AWAY, Event::Notice);
        assert_eq!(noticed, STAYING);
        assert_eq!(after(noticed, Event::VoiceOver), STAYING); // nothing but the user sends her away
        assert_eq!(after(after(noticed, Event::Voice), Event::VoiceOver), STAYING);
        assert_eq!(after(noticed, Event::Toggle), AWAY);
    }

    #[test]
    fn for_a_spoken_exchange_she_comes_and_goes_by_herself() {
        let listening = after(AWAY, Event::Voice);
        assert_eq!(listening, PASSING);
        assert_eq!(after(listening, Event::Voice), PASSING);
        assert_eq!(after(listening, Event::VoiceOver), AWAY);
        assert_eq!(after(after(listening, Event::Notice), Event::VoiceOver), STAYING); // a notice came meanwhile: she stays
        assert_eq!(after(AWAY, Event::VoiceOver), AWAY);
    }

    #[test]
    fn her_colour_follows_the_brain() {
        assert_eq!((Colour::named("green"), Colour::named("blue"), Colour::named("red")), (Colour::Green, Colour::Blue, Colour::Red));
        assert_eq!((Colour::named(""), Colour::named("purple"), Colour::named("RED")), (Colour::Green, Colour::Green, Colour::Green));
        assert!(Colour::Green.rgb().1 > 0.9 && Colour::Blue.rgb().2 > 0.9 && Colour::Red.rgb().0 > 0.9);
    }

    #[test]
    fn the_rings_under_her_say_how_full_each_is() {
        let all = Load { cpu_percent: Some(7), ram_mb: Some((9318, 31956)), gpu_percent: Some(41), vram_mb: Some((12800, 16303)) };
        let rings = gauges(all);
        assert_eq!(rings.map(|ring| ring.0), ["CPU", "RAM", "GPU", "VRAM"]);
        assert_eq!((rings[0].1, rings[2].1), (Some(0.07), Some(0.41)));
        assert!((rings[1].1.unwrap() - 0.2916).abs() < 0.001 && (rings[3].1.unwrap() - 0.785).abs() < 0.001);
        assert!(rings.iter().all(|ring| !ring.2));
        let full = gauges(Load { vram_mb: Some((15900, 16303)), ram_mb: Some((1, 0)), ..Load::default() });
        assert_eq!((full[0].1, full[1].1, full[2].1), (None, None, None)); // unknown stays unknown: an empty ring
        assert!(full[3].2 && gauges(Load { vram_mb: Some((20000, 16303)), ..Load::default() })[3].1 == Some(1.0));
    }

    #[test]
    fn a_colour_on_its_way_starts_at_the_first_and_ends_at_the_second() {
        let (green, blue) = (Colour::Green.rgb(), Colour::Blue.rgb());
        assert_eq!(mixed(green, blue, 0.0), green);
        assert_eq!(mixed(green, blue, 1.0), blue);
        assert_eq!(mixed(green, blue, 7.0), blue);
        assert_eq!(mixed(green, blue, f32::NAN), blue); // never stuck on the way
        let half = mixed((0.0, 0.0, 1.0), (1.0, 0.0, 0.0), 0.5);
        assert_eq!(hex(half), "#800080");
        assert_eq!(hex((2.0, -1.0, 0.5)), "#ff0080");
    }
}
