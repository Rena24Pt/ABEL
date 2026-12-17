//! The command palette (Ctrl+K): a line to type in and a short list of places to jump to: every
//! page, and every setting on the pages the core has described. This file is the rule (what is
//! listed, what a typed text finds, in which order); the window part is in chat.rs.
//!
//! Nothing here is new to the core: the list is built from the pages it already sends.

use crate::pages::{Section, Tab};
use crate::protocol::Block;

/// How many places are offered at once.
pub const SHOWN: usize = 8;

/// One place to jump to.
#[derive(Debug, Clone, PartialEq)]
pub struct Place {
    /// What it is called: a page's title, or a setting's name.
    pub label: String,
    /// Where it is, quieter beside it: "Settings", or "Voice, Listening".
    pub place: String,
    pub tab: Tab,
    /// The setting to bring into view on that page, if it is one.
    pub field: Option<String>,
    /// The folded group it is in, which has to be opened to show it.
    pub fold: Option<String>,
    /// One of the owner's terminals, not a page.
    pub terminal: Option<String>,
}

/// The pages, in the order of the top bar.
pub fn pages() -> Vec<Place> {
    Tab::ALL.into_iter().map(|tab| Place { label: tab.title().to_string(), place: if tab == Tab::Chat { "Your projects" } else { Section::of(tab).label() }.to_string(), tab, field: None, fold: None, terminal: None }).collect()
}

/// The owner's terminals: found by their name, their project or what runs in them.
pub fn terminals(desk: &crate::desk::Desk) -> Vec<Place> {
    let of = |project: &crate::desk::Project| project.terminals.iter().map(|one| Place { label: one.title.clone(), place: format!("{} · {}", project.name, one.says()), tab: Tab::Chat, field: None, fold: None, terminal: Some(one.id.clone()) }).collect::<Vec<_>>();
    desk.projects.iter().flat_map(of).collect()
}

/// The pages whose settings are listed: they are asked for once when the palette first opens.
pub const WITH_SETTINGS: [Tab; 5] = [Tab::Voice, Tab::Behaviour, Tab::Privacy, Tab::Brains, Tab::Models];

/// The settings a page holds, as places. A setting without a name (or without an id) is left out.
pub fn settings(tab: Tab, blocks: &[Block]) -> Vec<Place> {
    let mut places = Vec::new();
    for block in blocks {
        if !block.of.trim().is_empty() {
            continue; // settings of one card (a brain): only the chosen card's are on the page
        }
        for field in &block.fields {
            let (label, id) = (field.label.trim(), field.id.trim());
            if label.is_empty() || id.is_empty() {
                continue;
            }
            let place = if block.title.trim().is_empty() || block.title.trim().eq_ignore_ascii_case(label) { tab.title().to_string() } else { format!("{}, {}", tab.title(), block.title.trim()) };
            places.push(Place { label: label.chars().take(80).collect(), place: place.chars().take(80).collect(), tab, field: Some(id.to_string()), fold: block.folded.then(|| block.title.clone()), terminal: None });
        }
    }
    places
}

/// Which places a typed text finds, best first, at most `SHOWN`: every typed word must be in the
/// name or in where it is (capitals do not matter). A name that begins with the text comes before
/// one that only holds it, and that before one found by its place; pages come before settings.
/// Nothing typed: the pages.
pub fn found(places: &[Place], typed: &str) -> Vec<usize> {
    let typed = typed.trim().to_lowercase();
    let words: Vec<&str> = typed.split_whitespace().collect();
    let mut hits: Vec<(u8, usize)> = Vec::new();
    for (at, place) in places.iter().enumerate() {
        let (label, whole) = (place.label.to_lowercase(), format!("{} {}", place.label, place.place).to_lowercase());
        if words.is_empty() {
            if place.field.is_none() {
                hits.push((0, at));
            }
            continue;
        }
        if !words.iter().all(|word| whole.contains(word)) {
            continue;
        }
        let rank = if label.starts_with(&typed) { 0 } else if words.iter().all(|word| label.contains(word)) { 2 } else { 4 };
        hits.push((rank + u8::from(place.field.is_some()), at));
    }
    hits.sort(); // by rank, then in the order they were listed
    hits.into_iter().take(SHOWN).map(|(_, at)| at).collect()
}

/// How wide the palette is in a window this wide: 560 px, less in a narrow window (16 px clear each side).
pub fn width(window: i32) -> i32 {
    if window <= 0 {
        return 560; // the window has no width yet (it is just being laid out)
    }
    560.min(window - 32).max(200)
}

/// The chosen line after an arrow key: it stops at the ends.
pub fn moved(chosen: usize, down: bool, count: usize) -> usize {
    if count == 0 {
        return 0;
    }
    if down { (chosen + 1).min(count - 1) } else { chosen.saturating_sub(1).min(count - 1) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_palette_fits_a_narrow_window() {
        assert_eq!((width(1400), width(500), width(100)), (560, 468, 200));
        assert_eq!(width(0), 560, "not laid out yet: its width is not known");
    }
    use crate::protocol::Field;

    fn field(id: &str, label: &str) -> Field {
        Field { id: id.to_string(), label: label.to_string(), ..Default::default() }
    }

    fn all() -> Vec<Place> {
        let voice = vec![Block { title: "Listening".into(), fields: vec![field("voice.wake_word", "Listen for her spoken commands"), field("voice.sensitivity", "Microphone sensitivity"), field("", "No id"), field("voice.x", "  ")], ..Default::default() },
                         Block { title: "How she talks".into(), fields: vec![field("voice.sound", "How she talks"), field("voice.volume", "How loud she is")], ..Default::default() }];
        let mut places = pages();
        places.extend(settings(Tab::Voice, &voice));
        places
    }

    fn names(places: &[Place], typed: &str) -> Vec<String> {
        found(places, typed).into_iter().map(|at| places[at].label.clone()).collect()
    }

    #[test]
    fn the_palette_finds_terminals_by_part_of_a_name() {
        use crate::desk::{Desk, Project, Terminal};
        let one = |id: &str, title: &str| Terminal { id: id.into(), title: title.into(), program: "htop".into(), state: crate::desk::State::Running, ..Default::default() };
        let desk = Desk { projects: vec![Project { name: "packet-lab".into(), terminals: vec![one("t1", "router"), one("t2", "shell 2")], ..Default::default() }], ..Default::default() };
        let mut places = terminals(&desk);
        places.extend(pages());
        let ids = |typed: &str| found(&places, typed).into_iter().filter_map(|at| places[at].terminal.clone()).collect::<Vec<_>>();
        assert_eq!((ids("rout"), ids("packet"), ids("htop 2"), ids("voice")), (vec!["t1".to_string()], vec!["t1".to_string(), "t2".to_string()], vec!["t2".to_string()], vec![]));
        assert_eq!(ids("").len(), 2); // nothing typed: they come first
    }

    #[test]
    fn the_pages_are_listed_once_each() {
        let places = pages();
        assert_eq!(places.len(), Tab::ALL.len());
        assert!(places.iter().all(|place| place.field.is_none() && !place.label.is_empty() && !place.place.is_empty()));
        let voice = places.iter().find(|place| place.tab == Tab::Voice).unwrap();
        assert_eq!((voice.label.as_str(), voice.place.as_str()), ("Voice", "Settings"));
        assert_eq!(places.iter().filter(|place| place.tab == Tab::Chat).count(), 1);
    }

    #[test]
    fn a_pages_settings_become_places() {
        let places = all();
        let settings: Vec<&Place> = places.iter().filter(|place| place.field.is_some()).collect();
        assert_eq!(settings.len(), 4); // the two without a name or an id are left out
        assert_eq!((settings[1].label.as_str(), settings[1].place.as_str(), settings[1].field.as_deref()), ("Microphone sensitivity", "Voice, Listening", Some("voice.sensitivity")));
        assert_eq!(settings[2].place, "Voice"); // named like its group: the group is not said twice
        let other = vec![Block { title: "Sampling".into(), folded: true, fields: vec![field("server.top_k", "Top K")], ..Default::default() },
                         Block { title: "haiku".into(), of: "haiku".into(), fields: vec![field("brains.haiku.ask", "Asks")], ..Default::default() }];
        let found = super::settings(Tab::Models, &other);
        assert_eq!(found.len(), 1); // a card's own settings are left out: only the chosen card's are drawn
        assert_eq!((found[0].fold.as_deref(), settings[0].fold.as_deref()), (Some("Sampling"), None));
    }

    #[test]
    fn what_is_typed_finds_pages_first_then_settings() {
        let places = all();
        assert_eq!(names(&places, "").len(), SHOWN); // nothing typed: pages only
        assert!(found(&places, "").iter().all(|&at| places[at].field.is_none()));
        assert_eq!(names(&places, "voi"), ["Voice", "Listen for her spoken commands", "Microphone sensitivity", "How she talks", "How loud she is"]);
        assert_eq!(names(&places, "MICRO sens"), ["Microphone sensitivity"]);
        assert_eq!(names(&places, "listening"), ["Listen for her spoken commands", "Microphone sensitivity"]); // found by where they are
        assert_eq!(names(&places, "how"), ["How she talks", "How loud she is"]);
        assert_eq!(names(&places, "loud how"), ["How loud she is"]);
        assert_eq!(names(&places, "log"), ["Log", "About"]); // the section has that name too
        assert!(names(&places, "zebra").is_empty());
        assert_eq!(names(&places, "settings").len(), 3); // the three pages of that section
    }

    #[test]
    fn the_arrows_stop_at_the_ends() {
        assert_eq!((moved(0, true, 3), moved(2, true, 3), moved(0, false, 3), moved(2, false, 3)), (1, 2, 0, 1));
        assert_eq!((moved(5, true, 0), moved(9, false, 2), moved(9, true, 2)), (0, 1, 1));
    }
}
