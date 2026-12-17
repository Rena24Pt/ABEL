//! The picker: choosing from a menu the core sent instead of typing a command's arguments.
//!
//! Pressing Enter on `/model` gets a menu back (see `protocol::Menu`). This is the state behind what
//! the chat box then draws: the menus opened so far (one level per step), the row the user is on,
//! and what a key does. There is no GTK here, so all of it is unit tested.
//!
//! The avatar still decides nothing: a row is a command line the core wrote, and choosing it sends
//! that line back.

use crate::protocol::{Menu, MenuItem, Step};

/// The keys the picker cares about. Back is the Left arrow or Backspace; Close is Esc.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Key {
    Up,
    Down,
    Enter,
    Back,
    Close,
}

/// What the chat box has to do after a key or a click.
#[derive(Debug, Clone, PartialEq)]
pub enum Action {
    /// Nothing changed.
    None,
    /// Draw the picker again (another row, another level).
    Redraw,
    /// Ask the core for the menu of this partial command.
    Ask(String),
    /// Run this complete command. The picker has closed.
    Run(String),
    /// Put this in the entry line for the user to finish. The picker has closed.
    Fill(String),
    /// The picker has closed and nothing else is to be done.
    Closed,
}

#[derive(Default)]
pub struct Picker {
    levels: Vec<(Menu, usize)>,
    waiting: Option<String>,
}

impl Picker {
    pub fn new() -> Self {
        Self::default()
    }

    /// The avatar just asked the core for this command's menu.
    pub fn expect(&mut self, typed: &str) {
        self.waiting = Some(typed.to_string());
    }

    /// Is this the answer to the latest thing asked? A menu that comes late (the user typed on, or
    /// closed the chat) or was never asked for must not open over what they are doing.
    pub fn accepts(&self, menu: &Menu) -> bool {
        self.waiting.as_deref() == Some(menu.typed.as_str())
    }

    /// Show this menu as the next level. One without rows is not shown.
    pub fn open(&mut self, menu: Menu) {
        self.waiting = None;
        if menu.items.is_empty() {
            return;
        }
        // "keep it" and the like lead back to a menu that is open below: go back to it, fresh, rather than stack it again
        if let Some(at) = self.levels.iter().position(|(open, _)| open.typed == menu.typed) {
            self.levels.truncate(at);
        }
        self.levels.push((menu, 0));
    }

    pub fn is_open(&self) -> bool {
        !self.levels.is_empty()
    }

    pub fn title(&self) -> &str {
        self.levels.last().map_or("", |(menu, _)| menu.title.as_str())
    }

    pub fn note(&self) -> &str {
        self.levels.last().map_or("", |(menu, _)| menu.note.as_str())
    }

    pub fn items(&self) -> &[MenuItem] {
        self.levels.last().map_or(&[], |(menu, _)| menu.items.as_slice())
    }

    pub fn chosen(&self) -> usize {
        self.levels.last().map_or(0, |(_, chosen)| *chosen)
    }

    /// Forget everything, including a menu that was asked for and has not come yet.
    pub fn close(&mut self) {
        self.levels.clear();
        self.waiting = None;
    }

    pub fn key(&mut self, key: Key) -> Action {
        let rows = self.items().len();
        if rows == 0 {
            return Action::None;
        }
        match key {
            Key::Down | Key::Up => {
                let step = if key == Key::Down { 1 } else { rows - 1 };
                if let Some((_, chosen)) = self.levels.last_mut() {
                    *chosen = (*chosen + step) % rows;
                }
                Action::Redraw
            }
            Key::Enter => match self.items()[self.chosen()].step() {
                Step::Run(text) => {
                    self.close();
                    Action::Run(text)
                }
                Step::Fill(text) => {
                    self.close();
                    Action::Fill(text)
                }
                Step::More(text) => {
                    self.expect(&text);
                    Action::Ask(text)
                }
                Step::Nothing => Action::None,
            },
            Key::Back => {
                self.levels.pop();
                self.waiting = None;
                if self.is_open() { Action::Redraw } else { Action::Closed }
            }
            Key::Close => {
                self.close();
                Action::Closed
            }
        }
    }

    /// A click on a row: choose it, then as Enter. A click that is on no row does nothing.
    pub fn click(&mut self, index: usize) -> Action {
        if index >= self.items().len() {
            return Action::None;
        }
        if let Some((_, chosen)) = self.levels.last_mut() {
            *chosen = index;
        }
        self.key(Key::Enter)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(label: &str, step: Step) -> MenuItem {
        let (run, more, fill) = match step {
            Step::Run(text) => (Some(text), None, None),
            Step::More(text) => (None, Some(text), None),
            Step::Fill(text) => (None, None, Some(text)),
            Step::Nothing => (None, None, None),
        };
        MenuItem { label: label.into(), detail: String::new(), run, more, fill }
    }

    fn menu(typed: &str, rows: &[(&str, Step)]) -> Menu {
        Menu { typed: typed.into(), title: typed.to_uppercase(), note: String::new(), items: rows.iter().map(|(l, s)| item(l, s.clone())).collect() }
    }

    fn three() -> Menu {
        menu("/a", &[("run", Step::Run("/a x".into())), ("more", Step::More("/a b".into())), ("fill", Step::Fill("/a c ".into()))])
    }

    fn opened(m: Menu) -> Picker {
        let mut p = Picker::new();
        p.expect(&m.typed.clone());
        assert!(p.accepts(&m));
        p.open(m);
        p
    }

    #[test]
    fn a_late_or_unasked_menu_is_not_accepted() {
        let mut p = Picker::new();
        assert!(!p.accepts(&menu("/model", &[]))); // nothing was asked
        p.expect("/model");
        p.expect("/brain"); // the user went on to something else
        assert!(!p.accepts(&menu("/model", &[])) && p.accepts(&menu("/brain", &[])));
        p.close(); // the chat was closed meanwhile
        assert!(!p.accepts(&menu("/brain", &[])));
        p.expect("/rest");
        p.open(menu("/rest", &[("x", Step::Run("/rest on".into()))]));
        assert!(!p.accepts(&menu("/rest", &[]))); // answered once: a second copy is not wanted
    }

    #[test]
    fn arrows_wrap_and_enter_does_what_the_row_says() {
        let mut p = opened(three());
        assert!(p.is_open() && p.chosen() == 0 && p.title() == "/A" && p.items().len() == 3);
        assert_eq!((p.key(Key::Down), p.chosen()), (Action::Redraw, 1));
        p.key(Key::Down);
        assert_eq!((p.key(Key::Down), p.chosen()), (Action::Redraw, 0)); // past the last row: the first
        assert_eq!((p.key(Key::Up), p.chosen()), (Action::Redraw, 2)); // above the first: the last
        assert_eq!(p.key(Key::Enter), Action::Fill("/a c ".into()));
        assert!(!p.is_open());

        let mut p = opened(three());
        assert_eq!(p.key(Key::Enter), Action::Run("/a x".into()));
        assert!(!p.is_open() && p.items().is_empty());

        let mut p = opened(three());
        p.key(Key::Down);
        assert_eq!(p.key(Key::Enter), Action::Ask("/a b".into()));
        assert!(p.is_open() && p.title() == "/A"); // it stays as it is until the next menu comes
        assert!(p.accepts(&menu("/a b", &[])) && !p.accepts(&menu("/a", &[])));
    }

    #[test]
    fn going_back_to_a_menu_that_is_open_further_down_does_not_stack_it() {
        let mut p = opened(menu("/memory", &[("1: a fact", Step::More("/memory choose 1".into()))]));
        for _ in 0..3 {
            p.expect("/memory choose 1");
            p.open(menu("/memory choose 1", &[("keep it", Step::More("/memory".into()))]));
            p.expect("/memory");
            p.open(menu("/memory", &[("1: a fact", Step::More("/memory choose 1".into()))]));
        }
        assert_eq!(p.levels.len(), 1, "keep it goes back, it does not add a level");
    }

    #[test]
    fn back_goes_up_one_level_and_out_at_the_top() {
        let mut p = opened(three());
        p.key(Key::Down);
        p.key(Key::Enter);
        p.open(menu("/a b", &[("deep", Step::Run("/a b c".into()))]));
        assert_eq!((p.title(), p.chosen()), ("/A B", 0));
        assert_eq!(p.key(Key::Back), Action::Redraw);
        assert_eq!((p.title(), p.chosen()), ("/A", 1)); // back on the row that led there
        assert_eq!(p.key(Key::Back), Action::Closed);
        assert!(!p.is_open());
        let mut p = opened(three());
        p.key(Key::Down);
        p.key(Key::Enter);
        p.open(menu("/a b", &[("deep", Step::Run("/a b c".into()))]));
        assert_eq!(p.key(Key::Close), Action::Closed); // Esc leaves from any depth
        assert!(!p.is_open() && !p.accepts(&menu("/a b", &[])));
    }

    #[test]
    fn going_back_before_the_next_menu_arrives_cancels_it() {
        let mut p = opened(three());
        p.key(Key::Down);
        assert_eq!(p.key(Key::Enter), Action::Ask("/a b".into()));
        assert_eq!(p.key(Key::Back), Action::Closed); // the user changed their mind before the answer came
        assert!(!p.accepts(&menu("/a b", &[("late", Step::Run("/a b c".into()))])));
    }

    #[test]
    fn an_empty_menu_and_a_row_that_is_nothing_do_nothing() {
        let mut p = Picker::new();
        p.expect("/x");
        p.open(menu("/x", &[]));
        assert!(!p.is_open());
        assert_eq!(p.key(Key::Enter), Action::None); // keys with nothing open
        assert_eq!(p.key(Key::Down), Action::None);
        assert_eq!(p.key(Key::Back), Action::None);
        let mut p = opened(menu("/y", &[("broken", Step::Nothing)]));
        assert_eq!(p.key(Key::Enter), Action::None);
        assert!(p.is_open());
        assert_eq!((p.key(Key::Down), p.chosen()), (Action::Redraw, 0)); // one row: it stays on it
    }

    #[test]
    fn a_click_chooses_and_enters_and_a_click_outside_the_list_is_ignored() {
        let mut p = opened(three());
        assert_eq!(p.click(9), Action::None);
        assert!(p.is_open() && p.chosen() == 0);
        assert_eq!(p.click(2), Action::Fill("/a c ".into()));
        let mut p = opened(three());
        assert_eq!(p.click(1), Action::Ask("/a b".into()));
        assert_eq!(p.chosen(), 1);
    }

    #[test]
    fn the_note_of_the_open_menu_is_shown() {
        let mut m = three();
        m.note = "29 more: type the name instead".into();
        let p = opened(m);
        assert_eq!(p.note(), "29 more: type the name instead");
        assert_eq!((Picker::new().title(), Picker::new().note()), ("", ""));
    }
}
