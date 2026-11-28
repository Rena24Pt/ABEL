//! The messages between the avatar and the core (see `docs/ipc-protocol.md`, version 1).
//!
//! One JSON object per line. The avatar shows what the core sends and passes on what the user
//! typed or clicked; it decides nothing. Everything here is plain data and is unit tested.

use serde::{Deserialize, Serialize};

/// The protocol version this avatar speaks.
pub const VERSION: u32 = 1;
/// The longest text the core accepts in one message.
pub const MAX_TEXT_CHARS: usize = 4000;

/// A tool call that really ran, as the core recorded it.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Action {
    pub tool: String,
    pub outcome: String,
    #[serde(default)]
    pub error_code: Option<String>,
}

/// What the core sends.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum FromCore {
    Hello {
        protocol: u32,
    },
    State {
        value: String,
    },
    AssistantMessage {
        text: String,
        #[serde(default)]
        source: String,
        #[serde(default)]
        actions: Vec<Action>,
        #[serde(default)]
        cost_usd: Option<f64>,
    },
    ConfirmRequest {
        id: String,
        #[serde(default)]
        action: String,
        #[serde(default)]
        level: String,
        summary: String,
        #[serde(default)]
        details: Vec<(String, String)>,
    },
    Error {
        code: String,
        message: String,
    },
    ResetDone,
}

/// Read one line from the core. None for anything this avatar does not understand: it is skipped,
/// never guessed at.
pub fn parse(line: &str) -> Option<FromCore> {
    serde_json::from_str(line).ok()
}

/// What the avatar sends.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum ToCore {
    UserMessage { text: String },
    ConfirmResponse { id: String, approved: bool },
    Reset,
}

impl ToCore {
    /// The message as one line, newline included. JSON escapes line breaks inside texts, so a
    /// message is always exactly one line.
    pub fn line(&self) -> String {
        let mut line = serde_json::to_string(self).unwrap_or_default();
        line.push('\n');
        line
    }
}

/// What the user typed in the chat box, turned into what to do with it.
#[derive(Debug, PartialEq)]
pub enum Typed {
    /// Send this to the core.
    Send(ToCore),
    /// Do not send; tell the user this instead.
    Notice(&'static str),
    /// Nothing was typed.
    Nothing,
}

pub fn typed(input: &str) -> Typed {
    let text = input.trim();
    if text.is_empty() {
        return Typed::Nothing;
    }
    if text == "/reset" {
        return Typed::Send(ToCore::Reset);
    }
    if text.starts_with('/') {
        // The dev terminal's commands are not part of the protocol yet. Sending them on would hand
        // "/cloud ..." to the model as if it were a question.
        return Typed::Notice("Commands other than /reset only work in the terminal for now.");
    }
    if text.chars().count() > MAX_TEXT_CHARS {
        return Typed::Notice("That message is too long.");
    }
    Typed::Send(ToCore::UserMessage { text: text.to_string() })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_message_of_the_core_is_understood() {
        assert_eq!(parse(r#"{"type": "hello", "protocol": 1, "state": "idle"}"#), Some(FromCore::Hello { protocol: 1 }));
        assert_eq!(parse(r#"{"type": "state", "value": "thinking"}"#), Some(FromCore::State { value: "thinking".into() }));
        assert_eq!(parse(r#"{"type": "reset_done"}"#), Some(FromCore::ResetDone));
        assert_eq!(
            parse(r#"{"type": "error", "code": "llm_unavailable", "message": "Down.", "request_id": "r1"}"#),
            Some(FromCore::Error { code: "llm_unavailable".into(), message: "Down.".into() })
        );
        let answer = parse(
            r#"{"type": "assistant_message", "text": "16 GB\nfree", "request_id": "r1", "source": "local",
                "actions": [{"tool": "system_status", "outcome": "ok", "error_code": null},
                            {"tool": "read_file", "outcome": "error", "error_code": "denied_path"}], "cost_usd": null}"#,
        );
        let Some(FromCore::AssistantMessage { text, source, actions, cost_usd }) = answer else { panic!("{answer:?}") };
        assert_eq!((text.as_str(), source.as_str(), cost_usd), ("16 GB\nfree", "local", None));
        assert_eq!(actions[1], Action { tool: "read_file".into(), outcome: "error".into(), error_code: Some("denied_path".into()) });
    }

    #[test]
    fn a_confirmation_request_keeps_every_detail_as_sent() {
        let request = parse(
            r#"{"type": "confirm_request", "id": "c1", "action": "add_note", "level": "change", "summary": "Save this note?",
                "details": [["File", "~/Notes/notes.md"], ["Note", "<b>dentist</b>\non Monday"]]}"#,
        );
        let Some(FromCore::ConfirmRequest { id, level, summary, details, .. }) = request else { panic!("{request:?}") };
        assert_eq!((id.as_str(), level.as_str(), summary.as_str()), ("c1", "change", "Save this note?"));
        assert_eq!(details[1], ("Note".to_string(), "<b>dentist</b>\non Monday".to_string())); // text, never markup
    }

    #[test]
    fn what_is_not_understood_is_skipped() {
        for bad in ["", "not json", "[1, 2]", r#"{"type": "launch"}"#, r#"{"type": "state"}"#, r#"{"type": "confirm_request", "summary": "x"}"#, r#"{"value": "idle"}"#] {
            assert_eq!(parse(bad), None, "{bad}");
        }
    }

    #[test]
    fn messages_to_the_core_are_single_lines_in_the_protocols_shape() {
        let said = ToCore::UserMessage { text: "two\nlines \"quoted\"".into() }.line();
        assert_eq!(said, "{\"type\":\"user_message\",\"text\":\"two\\nlines \\\"quoted\\\"\"}\n");
        assert_eq!(said.matches('\n').count(), 1);
        assert_eq!(ToCore::ConfirmResponse { id: "c1".into(), approved: true }.line(), "{\"type\":\"confirm_response\",\"id\":\"c1\",\"approved\":true}\n");
        assert_eq!(ToCore::ConfirmResponse { id: "c1".into(), approved: false }.line(), "{\"type\":\"confirm_response\",\"id\":\"c1\",\"approved\":false}\n");
        assert_eq!(ToCore::Reset.line(), "{\"type\":\"reset\"}\n");
    }

    #[test]
    fn typed_text_becomes_a_message_and_commands_stay_here() {
        assert_eq!(typed("  where is my config?  "), Typed::Send(ToCore::UserMessage { text: "where is my config?".into() }));
        assert_eq!(typed("   "), Typed::Nothing);
        assert_eq!(typed("/reset"), Typed::Send(ToCore::Reset));
        assert!(matches!(typed("/cloud delete everything"), Typed::Notice(_)));
        assert!(matches!(typed("/brain venice"), Typed::Notice(_)));
        assert!(matches!(typed(&"x".repeat(4001)), Typed::Notice(_)));
        assert!(matches!(typed(&"é".repeat(4000)), Typed::Send(_))); // counted in characters, like the core does
    }
}
