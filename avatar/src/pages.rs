//! The panel's pages, as plain logic: which tabs there are, which page is shown, what a late answer
//! does, what a button sends and what a changed field becomes. The widgets are in page_view.rs.
//!
//! The core describes every page (protocol.rs: `Block`, `Row`, `Field`, `Action`); the avatar only
//! draws it. A button never does anything here: it becomes a command line, sent as if typed.

use serde_json::Value;

use crate::protocol::{self, Field, PageAction as Action, Row};

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Tab {
    Chat,
    Chats,
    Memory,
    Brains,
    Models,
    Voice,
    Behaviour,
    Privacy,
    Log,
    About,
}

impl Tab {
    pub const ALL: [Tab; 10] = [Tab::Chat, Tab::Chats, Tab::Memory, Tab::Brains, Tab::Models, Tab::Voice, Tab::Behaviour, Tab::Privacy, Tab::Log, Tab::About];

    /// The page's name for the core (the chat is not a page: it is the conversation itself).
    pub fn name(self) -> &'static str {
        match self {
            Tab::Chat => "chat",
            Tab::Chats => "chats",
            Tab::Memory => "memory",
            Tab::Brains => "brains",
            Tab::Models => "models",
            Tab::Voice => "voice",
            Tab::Behaviour => "behaviour",
            Tab::Privacy => "privacy",
            Tab::Log => "log",
            Tab::About => "about",
        }
    }

    /// As written on the tab.
    pub fn label(self) -> String {
        self.name().to_uppercase()
    }

    /// Ctrl+1 … Ctrl+9 are the first nine, Ctrl+0 the tenth.
    pub fn from_key(digit: u32) -> Option<Tab> {
        match digit {
            1..=9 => Some(Tab::ALL[digit as usize - 1]),
            0 => Some(Tab::ALL[9]),
            _ => None,
        }
    }

    /// The tab beside this one (Ctrl+Tab, and back with Shift), going round at the ends.
    pub fn next(self, back: bool) -> Tab {
        let at = Tab::ALL.iter().position(|tab| *tab == self).unwrap_or(0);
        Tab::ALL[(at + if back { Tab::ALL.len() - 1 } else { 1 }) % Tab::ALL.len()]
    }

    /// Pages that have a filter line at the top.
    pub fn filtered(self) -> bool {
        matches!(self, Tab::Memory | Tab::Log)
    }
}

/// Is a page that just arrived drawn? Only at the full size, and only when it is for the tab that
/// is shown now: an answer that comes after the user moved on is dropped.
pub fn accepts(shown: Tab, full: bool, page: &str) -> bool {
    full && shown != Tab::Chat && shown.name() == page
}

/// The command line a button sends: its own line, or for an entry its line and what was typed
/// (one line, trimmed, within the protocol's limit). None when an entry is empty or the line is not a command.
pub fn line_for(action: &Action, typed: &str) -> Option<String> {
    if !action.run.starts_with('/') {
        return None;
    }
    if !action.run.ends_with(' ') {
        return Some(action.run.clone());
    }
    let typed = typed.lines().next().unwrap_or("").trim();
    if typed.is_empty() {
        return None;
    }
    Some(format!("{}{}", action.run, typed).chars().take(protocol::MAX_TEXT_CHARS).collect())
}

/// A field's value as text to show and to edit: a list has one item per line.
pub fn value_text(field: &Field) -> String {
    match &field.value {
        Value::String(text) => text.clone(),
        Value::Bool(on) => if *on { "on" } else { "off" }.to_string(),
        Value::Number(number) => number.to_string(),
        Value::Array(items) => items.iter().map(|item| item.as_str().map_or_else(|| item.to_string(), str::to_string)).collect::<Vec<_>>().join("\n"),
        Value::Null => String::new(),
        other => other.to_string(),
    }
}

/// What to send for a change the user made to a field, or None when it is not a value of that
/// kind. A key is never sent this way: it goes through the masked field only.
pub fn change(field: &Field, input: &str) -> Option<Value> {
    let input = input.trim();
    match field.kind.as_str() {
        "switch" => match input {
            "on" | "true" => Some(Value::Bool(true)),
            "off" | "false" => Some(Value::Bool(false)),
            _ => None,
        },
        "number" => {
            if let Ok(whole) = input.parse::<i64>() {
                return Some(Value::from(whole));
            }
            input.parse::<f64>().ok().filter(|number| number.is_finite()).and_then(|number| serde_json::Number::from_f64(number).map(Value::Number))
        }
        "choice" => field.choices.iter().any(|choice| choice == input).then(|| Value::String(input.to_string())),
        "text" => Some(Value::String(input.lines().next().unwrap_or("").trim().to_string())),
        "list" | "folders" => Some(Value::Array(input.lines().map(str::trim).filter(|line| !line.is_empty()).map(|line| Value::String(line.to_string())).collect())),
        _ => None, // a secret, or a kind this avatar does not know
    }
}

/// The avatar's own rows on the behaviour page: what is decided here, not in the core. Their
/// buttons are his body commands, which the chat box already knows.
/// Only what is safe to do while he stands in the panel's studio has a button; his shape and his
/// monitor are changed on the desktop (right click, the tray), and the timings are start options.
pub fn own_behaviour(quiet: bool, head: bool, timings: (u64, u64, u64)) -> Vec<Row> {
    let row = |text: &str, note: String, actions: Vec<Action>, tone: &str| Row { text: text.to_string(), note, actions, tone: tone.to_string() };
    let minutes = |seconds: u64| if seconds.is_multiple_of(60) { format!("{} min", seconds / 60) } else { format!("{seconds} s") };
    let toggle = Action { label: if quiet { "Turn off" } else { "Turn on" }.to_string(), run: "/quiet".to_string(), sure: false };
    vec![
        row("Do not disturb", if quiet { "on: he does not come over for attention" } else { "off: left alone for long, he comes over" }.to_string(), vec![toggle], ""),
        row("Shape", format!("{}; a right click on him, or the tray menu, changes it", if head { "only his head" } else { "his whole body" }), vec![], "dim"),
        row("Timings", format!("naps after {} without you, wanders about every {}, asks for attention after {}", minutes(timings.0), minutes(timings.1), minutes(timings.2)), vec![], "dim"),
    ]
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::{parse, FromCore};

    #[test]
    fn there_are_ten_tabs_each_with_its_own_name() {
        let names: std::collections::HashSet<_> = Tab::ALL.iter().map(|tab| tab.name()).collect();
        assert_eq!((Tab::ALL.len(), names.len()), (10, 10));
        assert_eq!((Tab::Chat.label(), Tab::About.label()), ("CHAT".to_string(), "ABOUT".to_string()));
        assert!(Tab::Memory.filtered() && Tab::Log.filtered() && !Tab::Chats.filtered());
    }

    #[test]
    fn the_number_keys_and_tab_reach_every_tab() {
        assert_eq!((Tab::from_key(1), Tab::from_key(9), Tab::from_key(0), Tab::from_key(10)), (Some(Tab::Chat), Some(Tab::Log), Some(Tab::About), None));
        assert_eq!((Tab::Chat.next(false), Tab::About.next(false), Tab::Chat.next(true), Tab::Chats.next(true)), (Tab::Chats, Tab::Chat, Tab::About, Tab::Chat));
        let mut tab = Tab::Chat;
        for _ in 0..10 {
            tab = tab.next(false);
        }
        assert_eq!(tab, Tab::Chat);
    }

    #[test]
    fn a_page_is_drawn_only_at_full_size_and_for_the_tab_that_is_shown() {
        assert!(accepts(Tab::Memory, true, "memory"));
        assert!(!accepts(Tab::Memory, false, "memory")); // the small size has no pages
        assert!(!accepts(Tab::Log, true, "memory")); // the user moved on: a late answer is dropped
        assert!(!accepts(Tab::Chat, true, "chat") && !accepts(Tab::Chat, true, "memory"));
    }

    #[test]
    fn a_button_sends_its_line_and_an_entry_its_line_with_what_was_typed() {
        let action = |run: &str| Action { label: "x".into(), run: run.into(), sure: false };
        assert_eq!(line_for(&action("/memory forget 3"), "ignored"), Some("/memory forget 3".to_string()));
        assert_eq!(line_for(&action("/memory add "), "  likes tea  "), Some("/memory add likes tea".to_string()));
        assert_eq!(line_for(&action("/memory add "), "   "), None);
        assert_eq!(line_for(&action("/memory add "), "one\n/reset"), Some("/memory add one".to_string())); // one line only
        assert_eq!(line_for(&action("rm -rf"), ""), None); // not a command of his: never sent
        assert_eq!(line_for(&action(""), "x"), None);
        assert_eq!(line_for(&action("/folder add "), &"n".repeat(9000)).unwrap().chars().count(), protocol::MAX_TEXT_CHARS);
    }

    #[test]
    fn a_changed_field_becomes_a_value_of_its_kind_or_nothing() {
        let field = |kind: &str, choices: &[&str]| Field { kind: kind.into(), choices: choices.iter().map(|c| c.to_string()).collect(), ..Default::default() };
        assert_eq!((change(&field("switch", &[]), "on"), change(&field("switch", &[]), "off"), change(&field("switch", &[]), "maybe")), (Some(Value::Bool(true)), Some(Value::Bool(false)), None));
        assert_eq!((change(&field("number", &[]), "12"), change(&field("number", &[]), "0.4")), (Some(Value::from(12)), Some(Value::from(0.4))));
        assert_eq!((change(&field("number", &[]), "twelve"), change(&field("number", &[]), "inf"), change(&field("number", &[]), "NaN")), (None, None, None));
        assert_eq!((change(&field("choice", &["always", "never"]), "never"), change(&field("choice", &["always", "never"]), "sometimes")), (Some(Value::from("never")), None));
        assert_eq!(change(&field("text", &[]), " sir \nsecond"), Some(Value::from("sir")));
        assert_eq!(change(&field("folders", &[]), "~/a\n\n  ~/b  \n"), Some(serde_json::json!(["~/a", "~/b"])));
        assert_eq!(change(&field("list", &[]), ""), Some(serde_json::json!([])));
        assert_eq!((change(&field("secret", &[]), "sk-something"), change(&field("unheard-of", &[]), "x")), (None, None)); // a key never goes this way
    }

    #[test]
    fn a_fields_value_is_shown_as_text() {
        let field = |value: Value| Field { value, ..Default::default() };
        assert_eq!(value_text(&field(serde_json::json!(["~/a", "~/b"]))), "~/a\n~/b");
        assert_eq!((value_text(&field(Value::Bool(true))), value_text(&field(Value::from(0.4))), value_text(&field(Value::Null))), ("on".to_string(), "0.4".to_string(), String::new()));
        assert_eq!(value_text(&field(Value::from("stored, sealed"))), "stored, sealed");
    }

    #[test]
    fn a_page_message_is_read_whatever_is_missing_or_unknown() {
        let line = r#"{"type":"page","page":"memory","blocks":[{"kind":"rows","title":"Facts","rows":[{"text":"/reset","note":"n","actions":[{"label":"Forget","run":"/memory forget 3","sure":true}]}],"entry":{"label":"Add","run":"/memory add "}},{"kind":"hologram","surprise":1},{}]}"#;
        let Some(FromCore::Page { page, blocks }) = parse(line) else { panic!("not read") };
        assert_eq!((page.as_str(), blocks.len()), ("memory", 3));
        assert_eq!(blocks[0].rows[0].actions, vec![Action { label: "Forget".into(), run: "/memory forget 3".into(), sure: true }]);
        assert_eq!(blocks[0].entry.as_ref().map(|entry| entry.run.as_str()), Some("/memory add "));
        // A row whose text looks like a command has no button for it: buttons come from `actions` only.
        assert_eq!(blocks[0].rows[0].text, "/reset");
        assert_eq!((blocks[1].kind.as_str(), blocks[2].kind.as_str(), blocks[2].rows.len()), ("hologram", "", 0));
        let long = format!(r#"{{"type":"page","page":"log","blocks":[{{"kind":"text","text":"{}"}}]}}"#, "x".repeat(10_000));
        assert!(matches!(parse(&long), Some(FromCore::Page { .. })));
        assert_eq!(parse(r#"{"type":"page","page":"log","blocks":"no"}"#), None);
    }

    #[test]
    fn his_own_behaviour_rows_offer_the_opposite_of_what_is() {
        let runs = |rows: Vec<Row>| rows.iter().flat_map(|row| row.actions.iter().map(|action| action.run.clone())).collect::<Vec<_>>();
        // Nothing that would move or reshape him while he stands in the studio has a button.
        assert_eq!(runs(own_behaviour(false, false, (300, 390, 2400))), ["/quiet"]);
        assert_eq!((own_behaviour(true, false, (1, 1, 1))[0].actions[0].label.as_str(), own_behaviour(false, false, (1, 1, 1))[0].actions[0].label.as_str()), ("Turn off", "Turn on"));
        assert!(own_behaviour(false, true, (300, 390, 2400))[1].note.starts_with("only his head"));
        assert_eq!(own_behaviour(false, false, (300, 45, 2400))[2].note, "naps after 5 min without you, wanders about every 45 s, asks for attention after 40 min");
    }

    #[test]
    fn the_requests_are_written_as_the_core_reads_them() {
        use crate::protocol::ToCore;
        assert_eq!(ToCore::PageGet { page: "log".into(), filter: String::new() }.line(), "{\"type\":\"page_get\",\"page\":\"log\"}\n");
        assert_eq!(ToCore::PageGet { page: "log".into(), filter: "cloud".into() }.line(), "{\"type\":\"page_get\",\"page\":\"log\",\"filter\":\"cloud\"}\n");
        assert_eq!(ToCore::SettingsSet { field: "voice.volume".into(), value: Value::from(0.4) }.line(), "{\"type\":\"settings_set\",\"field\":\"voice.volume\",\"value\":0.4}\n");
    }
}
