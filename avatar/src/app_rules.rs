//! The app window's rules, without a widget: who is on the screen when, where the conversation is, which
//! parts fit a width, and the few keys the window keeps for itself while a terminal has the typing.

use gtk4::gdk::{self, ModifierType};

use crate::overlay::Shown;

/// The window: is it there, and has it the focus?
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct App {
    pub open: bool,
    pub focused: bool,
}

/// Her overlay: she was called for, and the owner is not looking at the window (she is in there too).
pub fn overlay_shows(shown: Shown, app: App) -> bool {
    shown.visible && !app.focused
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Home {
    Box,
    Window,
}

/// There is one conversation. It is in the small box while that is open, else in the window.
pub fn home(box_open: bool, app: App) -> Home {
    if box_open || !app.open { Home::Box } else { Home::Window }
}

/// What asking for the window comes to.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Key {
    Open,
    Leave,
    /// It is open somewhere else: go there.
    Focus,
}

pub fn key(app: App) -> Key {
    match app {
        App { open: false, .. } => Key::Open,
        App { focused: true, .. } => Key::Leave,
        _ => Key::Focus,
    }
}

/// The list's width until it is dragged, and what it can be dragged to.
pub const LIST: i32 = 288;
pub const LIST_LEAST: i32 = 240;
pub const LIST_MOST: i32 = 460;
/// The conversation's beside the rest.
pub const CHAT: i32 = 340;
/// Under this only one thing is shown at a time; up to `ROOMY` the conversation is folded until asked for.
pub const NARROW: i32 = 760;
pub const ROOMY: i32 = 1181;
/// From here on the conversation may stay beside two terminals.
pub const WIDE: i32 = 1500;

/// What the owner asked for.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Wish {
    /// The conversation shown or folded by hand; None: as the width says.
    pub chat: Option<bool>,
    /// On a narrow window: the list, in place of the rest.
    pub list: bool,
    pub split: bool,
    /// Teach has a conversation of its own and needs the width.
    pub teach: bool,
    /// She waits for a yes or no: her question is never folded away.
    pub asking: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Layout {
    pub list: bool,
    pub middle: bool,
    pub chat: bool,
    /// The button that brings the list, where there is no room for it.
    pub chooser: bool,
    pub split: bool,
}

/// The list as wide as it was dragged, as far as a window this wide has the room for it.
pub fn list_width(wanted: i32, width: i32) -> i32 {
    wanted.clamp(LIST_LEAST, LIST_MOST).min((width - 480).max(LIST_LEAST))
}

/// What is shown at this width; `pane` is what a terminal of 80 columns needs, `list` how wide the list is.
pub fn layout(width: i32, pane: i32, list: i32, wish: Wish) -> Layout {
    if width < NARROW {
        // One thing at a time. A question does not take the place of a terminal that is typed in: the bar says it.
        let shown = wish.list;
        let chat = !shown && !wish.teach && wish.chat == Some(true);
        return Layout { list: shown, middle: !shown && !chat, chat, chooser: true, split: false };
    }
    let split = wish.split && !wish.teach && width - list >= 2 * pane;
    let room = !split || (width >= WIDE && width - list - CHAT >= 2 * pane);
    let chat = wish.asking || (!wish.teach && room && wish.chat.unwrap_or(width >= ROOMY));
    Layout { list: true, middle: true, chat, chooser: false, split }
}

/// Which of the two places a terminal goes to that was chosen. `split`: both are really on the screen;
/// `there`: the place that shows it already; `free`: the second one is empty; `active`: typed in last.
pub fn place_for(split: bool, there: Option<usize>, free: bool, active: usize) -> usize {
    if !split { 0 } else { there.unwrap_or(if free { 1 } else { active }) }
}

/// The keys a terminal's program never sees.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Chord {
    Palette,
    /// The next terminal that has something for the owner.
    Next,
    ChatLine,
    Split,
    FoldChat,
    Copy,
    Paste,
}

/// Ctrl+V: the agents' own key for a picture. They cannot see the owner's clipboard, so the window takes it when one is there.
pub fn pastes_picture(key: gdk::Key, modifiers: ModifierType) -> bool {
    let held = modifiers & (ModifierType::CONTROL_MASK | ModifierType::SHIFT_MASK | ModifierType::ALT_MASK | ModifierType::SUPER_MASK);
    key.to_lower() == gdk::Key::v && held == ModifierType::CONTROL_MASK
}

pub fn chord(key: gdk::Key, modifiers: ModifierType) -> Option<Chord> {
    let held = modifiers & (ModifierType::CONTROL_MASK | ModifierType::SHIFT_MASK | ModifierType::ALT_MASK | ModifierType::SUPER_MASK);
    if held != ModifierType::CONTROL_MASK | ModifierType::SHIFT_MASK {
        return None;
    }
    match key.to_lower() {
        gdk::Key::k => Some(Chord::Palette),
        gdk::Key::j => Some(Chord::Next),
        gdk::Key::space => Some(Chord::ChatLine),
        gdk::Key::d => Some(Chord::Split),
        gdk::Key::b => Some(Chord::FoldChat),
        gdk::Key::c => Some(Chord::Copy),
        gdk::Key::v => Some(Chord::Paste),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_chosen_terminal_never_goes_where_it_is_not_seen() {
        assert_eq!((place_for(false, Some(1), false, 1), place_for(false, None, true, 1)), (0, 0));
        assert_eq!((place_for(true, Some(0), false, 1), place_for(true, None, true, 0), place_for(true, None, false, 1)), (0, 1, 1));
    }

    const CLOSED: App = App { open: false, focused: false };
    const BESIDE: App = App { open: true, focused: false };
    const IN_IT: App = App { open: true, focused: true };
    const PANE: i32 = 740;

    #[test]
    fn the_overlay_hides_only_while_the_app_has_the_focus() {
        for shown in [Shown { visible: true, stays: true }, Shown { visible: true, stays: false }] {
            assert!(overlay_shows(shown, CLOSED) && overlay_shows(shown, BESIDE) && !overlay_shows(shown, IN_IT));
        }
        assert!([CLOSED, BESIDE, IN_IT].iter().all(|app| !overlay_shows(Shown::default(), *app)));
    }

    #[test]
    fn the_conversation_is_in_one_place() {
        for app in [CLOSED, BESIDE, IN_IT] {
            assert_eq!(home(true, app), Home::Box);
        }
        assert_eq!((home(false, CLOSED), home(false, BESIDE), home(false, IN_IT)), (Home::Box, Home::Window, Home::Window));
    }

    #[test]
    fn the_key_opens_goes_there_and_leaves() {
        assert_eq!((key(CLOSED), key(BESIDE), key(IN_IT)), (Key::Open, Key::Focus, Key::Leave));
    }

    fn shown(width: i32, wish: Wish) -> String {
        let it = layout(width, PANE, LIST, wish);
        [(it.list, "list"), (it.middle, "middle"), (it.chat, "chat"), (it.chooser, "chooser"), (it.split, "split")].iter().filter(|part| part.0).map(|part| part.1).collect::<Vec<_>>().join(" ")
    }

    #[test]
    fn what_fits_a_width() {
        let none = Wish::default();
        let chat = Wish { chat: Some(true), ..none };
        let folded = Wish { chat: Some(false), ..none };
        for (width, wish, wanted) in [
            (500, none, "middle chooser"), (759, none, "middle chooser"), (759, chat, "chat chooser"), (500, Wish { list: true, ..chat }, "list chooser"),
            (760, none, "list middle"), (1180, none, "list middle"), (760, chat, "list middle chat"),
            (1181, none, "list middle chat"), (1499, none, "list middle chat"), (1500, folded, "list middle"),
            (0, none, "middle chooser"),
        ] {
            assert_eq!(shown(width, wish), wanted, "{width} {wish:?}");
        }
    }

    #[test]
    fn two_terminals_only_where_both_keep_80_columns() {
        let split = Wish { split: true, ..Wish::default() };
        for (width, wanted) in [(759, "middle chooser"), (1181, "list middle chat"), (1499, "list middle chat"), (LIST + 2 * PANE, "list middle split"), (1900, "list middle split"), (LIST + CHAT + 2 * PANE, "list middle chat split")] {
            assert_eq!(shown(width, split), wanted, "{width}");
        }
    }

    #[test]
    fn the_list_is_as_wide_as_it_was_dragged_where_there_is_room() {
        assert_eq!([(288, 1440), (900, 1440), (10, 1440), (460, 900), (460, 760), (460, 0)].map(|(wanted, width)| list_width(wanted, width)), [288, 460, 240, 420, 280, 240]);
        let split = Wish { split: true, ..Wish::default() };
        assert!(layout(300 + 2 * PANE, PANE, 300, split).split && !layout(300 + 2 * PANE, PANE, 301, split).split);
    }

    #[test]
    fn teach_folds_the_chat_and_a_question_is_never_folded_away() {
        let teach = Wish { teach: true, chat: Some(true), split: true, ..Wish::default() };
        assert_eq!((shown(1900, teach), shown(500, teach)), ("list middle".to_string(), "middle chooser".to_string()));
        for wish in [teach, Wish { chat: Some(false), ..Wish::default() }] {
            assert_eq!(shown(900, Wish { asking: true, ..wish }), "list middle chat");
            assert_eq!(shown(500, Wish { asking: true, ..wish }), "middle chooser"); // the bar says it there
        }
    }

    #[test]
    fn only_the_seven_chords_are_taken_from_a_terminal() {
        let both = ModifierType::CONTROL_MASK | ModifierType::SHIFT_MASK;
        let taken: Vec<Chord> = ('a'..='z').chain('A'..='Z').map(String::from).chain(["space", "Tab", "Return", "Up", "0", "plus"].map(String::from)).filter_map(gdk::Key::from_name).filter_map(|key| chord(key, both)).collect();
        assert_eq!(taken.len(), 13); // space, and six letters in both cases
        assert_eq!((chord(gdk::Key::K, both), chord(gdk::Key::space, both)), (Some(Chord::Palette), Some(Chord::ChatLine)));
        assert!(pastes_picture(gdk::Key::V, ModifierType::CONTROL_MASK | ModifierType::LOCK_MASK));
        assert!(!pastes_picture(gdk::Key::v, both) && !pastes_picture(gdk::Key::v, ModifierType::empty()) && !pastes_picture(gdk::Key::c, ModifierType::CONTROL_MASK));
        assert_eq!(chord(gdk::Key::K, both | ModifierType::LOCK_MASK), Some(Chord::Palette)); // Caps Lock changes nothing
        for (key, modifiers) in [(gdk::Key::c, ModifierType::CONTROL_MASK), (gdk::Key::k, ModifierType::CONTROL_MASK), (gdk::Key::T, both), (gdk::Key::_1, ModifierType::ALT_MASK), (gdk::Key::Escape, both),
                                 (gdk::Key::Escape, ModifierType::empty()), (gdk::Key::Tab, ModifierType::empty()), (gdk::Key::K, ModifierType::SHIFT_MASK), (gdk::Key::K, both | ModifierType::ALT_MASK)] {
            assert_eq!(chord(key, modifiers), None, "{key:?}");
        }
    }
}
