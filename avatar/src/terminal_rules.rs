//! One terminal's stream, as plain rules: what its lines say, what may go up, what must not.
//! No window code in it, so all of it is unit tested. The lines themselves are in docs/ipc-protocol.md.

use std::time::Duration;

use gtk4::glib;

/// The most that is typed or pasted in one line to the core.
const PIECE: usize = 48 * 1024;

/// What the core says on a terminal's connection.
#[derive(Debug, Clone, PartialEq)]
pub enum Down {
    /// Bytes for the terminal widget.
    Out(Vec<u8>),
    /// Output was skipped; a whole screen follows.
    Gap,
    /// The program has ended (None: nobody knows its code, or the terminal was closed).
    End(Option<i32>),
    /// There is no such stream to be had.
    Refused { code: String, message: String },
}

pub fn down(line: &str) -> Option<Down> {
    let found: serde_json::Value = serde_json::from_str(line).ok()?;
    let found = found.as_object()?;
    if found.get("type").and_then(|kind| kind.as_str()) == Some("error") {
        let text = |key: &str| found.get(key).and_then(|value| value.as_str()).unwrap_or_default().to_string();
        return Some(Down::Refused { code: text("code"), message: text("message") });
    }
    if found.len() != 1 {
        return None;
    }
    if let Some(out) = found.get("out") {
        let out = out.as_str()?;
        let whole = out.len() % 4 == 0 && out.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'+' | b'/' | b'='));
        return whole.then(|| Down::Out(glib::base64_decode(out)));
    }
    if found.get("gap") == Some(&serde_json::Value::Bool(true)) {
        return Some(Down::Gap);
    }
    match found.get("end")? {
        serde_json::Value::Null => Some(Down::End(None)),
        code => Some(Down::End(Some(i32::try_from(code.as_i64()?).ok()?))),
    }
}

/// Columns and rows the core takes.
fn fits(size: (i64, i64)) -> bool {
    (20..=500).contains(&size.0) && (5..=200).contains(&size.1)
}

/// The line that opens a terminal's stream. None: no size for a terminal (the window is not laid out yet, say).
pub fn opening(terminal: &str, size: (i64, i64)) -> Option<String> {
    fits(size).then(|| serde_json::json!({ "type": "terminal_stream", "terminal": terminal, "columns": size.0, "rows": size.1 }).to_string())
}

pub fn size_line(size: (i64, i64)) -> Option<String> {
    fits(size).then(|| serde_json::json!({ "size": [size.0, size.1] }).to_string())
}

/// What was typed or pasted, as lines for the core.
pub fn key_lines(bytes: &[u8]) -> Vec<String> {
    bytes.chunks(PIECE).map(|piece| serde_json::json!({ "in": glib::base64_encode(piece).as_str() }).to_string()).collect()
}

/// Did the terminal widget write this by itself, to answer a program's question ("where is the
/// cursor?")? tmux has answered already: passed on, it would arrive in the owner's shell as typed text.
/// Told by its shape, because an answer can come later than its question. The one answer that is also
/// a key is the cursor's place in the first line, `ESC [1;2R`: Shift+F3.
pub fn is_answer(bytes: &[u8], after_f3: bool) -> bool {
    match bytes {
        [0x1b, b'P' | b']', _, ..] => true, // longer than Alt+P and Alt+]
        [0x1b, b'[', rest @ ..] => match rest.split_last() {
            Some((b'R', inside)) => !after_f3 && !inside.starts_with(b"M"),
            Some((b'c' | b'n' | b't' | b'x' | b'y' | b'{', inside)) => !inside.is_empty() && !inside.starts_with(b"M"), // ESC [M...: the mouse, in the oldest way
            _ => false,
        },
        _ => false,
    }
}

/// Text of more than one line runs as it lands in a shell: it is shown first.
pub fn asks_before_paste(text: &str) -> bool {
    text.contains(['\n', '\r'])
}

/// How long to wait before the stream is opened again, after this many tries without a word from it.
pub fn again_after(tries: u32) -> Duration {
    Duration::from_secs(1 << tries.min(3))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_streams_lines_are_read_and_odd_ones_are_nothing() {
        assert_eq!(down(r#"{"out": "aGkb"}"#), Some(Down::Out(b"hi\x1b".to_vec())));
        assert_eq!(down(r#"{"out": ""}"#), Some(Down::Out(Vec::new())));
        assert_eq!(down(r#"{"gap": true}"#), Some(Down::Gap));
        assert_eq!(down(r#"{"end": 3}"#), Some(Down::End(Some(3))));
        assert_eq!(down(r#"{"end": null}"#), Some(Down::End(None)));
        assert_eq!(down(r#"{"type": "error", "code": "not_found", "message": "gone", "terminal": "t1"}"#), Some(Down::Refused { code: "not_found".into(), message: "gone".into() }));
        for odd in ["", "17", "[]", "{}", r#"{"out": 5}"#, r#"{"out": "a*=="}"#, r#"{"out": "abc"}"#, r#"{"gap": false}"#, r#"{"end": "x"}"#, r#"{"end": 1, "out": ""}"#, r#"{"new": 1}"#] {
            assert_eq!(down(odd), None, "{odd}");
        }
    }

    #[test]
    fn a_size_the_core_refuses_is_not_sent() {
        for bad in [(19, 24), (80, 4), (501, 50), (100, 201), (0, 0), (-1, 30)] {
            assert_eq!((opening("t1", bad), size_line(bad)), (None, None), "{bad:?}");
        }
        assert_eq!(size_line((20, 200)).unwrap(), r#"{"size":[20,200]}"#);
        let opened: serde_json::Value = serde_json::from_str(&opening("t7", (120, 34)).unwrap()).unwrap();
        assert_eq!(opened, serde_json::json!({"type": "terminal_stream", "terminal": "t7", "columns": 120, "rows": 34}));
    }

    #[test]
    fn a_long_paste_goes_in_pieces_and_whole() {
        let long: Vec<u8> = (0..100_000u32).map(|n| (n % 251) as u8).collect();
        let lines = key_lines(&long);
        assert_eq!(lines.len(), 3);
        let back: Vec<u8> = lines.iter().flat_map(|line| glib::base64_decode(serde_json::from_str::<serde_json::Value>(line).unwrap()["in"].as_str().unwrap())).collect();
        assert_eq!(back, long);
        assert!(key_lines(b"").is_empty());
    }

    #[test]
    fn vtes_answers_are_dropped() {
        // Every answer VTE 0.84.3 gave to 31 questions (2026-12-16).
        for answer in ["\x1b[?61;1;21;22;28c", "\x1b[>61;8403;1c", "\x1bP!|7E565445\x1b\\", "\x1b[0n", "\x1b[1;1R", "\x1b[?1;1;1R", "\x1b[?13n", "\x1b[?997;1n", "\x1b[2;1;1;120;120;1;0x",
                       "\x1b[8;34;94t", "\x1b[4;714;846t", "\x1b[9;34;94t", "\x1b]l\x1b\\", "\x1b[1t", "\x1b[3;0;0t", "\x1b]10;rgb:c000/c000/c000\x07", "\x1b]11;rgb:0000/0000/0000\x1b\\",
                       "\x1b]4;1;rgb:c000/0000/0000\x07", "\x1bP1$r0m\x1b\\", "\x1bP1+r544e=787465726D2D323536636F6C6F72\x1b\\", "\x1b[?2026;4$y", "\x1b[4;2$y", "\x1bP>|VTE(8403)\x1b\\",
                       "\x1bP1!~0000\x1b\\", "\x1b[0*{", "\x1b[1;2R"] {
            assert!(is_answer(answer.as_bytes(), false), "{answer:?}");
        }
    }

    #[test]
    fn keys_are_not_answers() {
        let mut keys: Vec<Vec<u8>> = ["", "a", "é", "\r", "\t", "\x03", "\x7f", "\x1b", "\x1b\x1b", "\x1b[", "\x1b]", "\x1bP", "\x1bc", "\x1bn", "\x1b[Z", "\x1bOP", "\x1bOQ", "\x1bOR", "\x1bOS", "\x1b[I", "\x1b[O",
                                      "\x1b[200~echo c\x1b[201~", "\x1b[<0;10;5M", "\x1b[<0;10;5m", "\x1b[<64;1;1M", "\x1b[35;10;5M"].iter().map(|key| key.as_bytes().to_vec()).collect();
        for end in ["A", "B", "C", "D", "H", "F", "P", "Q", "S"] {
            keys.push(format!("\x1b[{end}").into_bytes());
            keys.push(format!("\x1bO{end}").into_bytes());
            keys.extend((2..=8).map(|with| format!("\x1b[1;{with}{end}").into_bytes()));
        }
        for number in [2, 3, 5, 6, 15, 17, 18, 19, 20, 21, 23, 24] {
            keys.push(format!("\x1b[{number}~").into_bytes());
            keys.extend((2..=8).map(|with| format!("\x1b[{number};{with}~").into_bytes()));
        }
        keys.extend((32..=255u8).map(|place| vec![0x1b, b'[', b'M', 32, 33, place])); // the mouse, in the oldest way: any byte can be last
        for key in keys {
            assert!(!is_answer(&key, false), "{:?}", String::from_utf8_lossy(&key));
        }
    }

    #[test]
    fn f3_with_a_modifier_passes_only_right_after_the_key() {
        assert!(!is_answer(b"\x1b[1;2R", true) && is_answer(b"\x1b[1;2R", false));
        assert!(is_answer(b"\x1b[0n", true));
    }

    #[test]
    fn several_lines_are_shown_before_they_are_pasted() {
        assert!(asks_before_paste("a\nb") && asks_before_paste("a\r") && asks_before_paste("ls\n") && !asks_before_paste("ls -la") && !asks_before_paste(""));
    }

    #[test]
    fn it_tries_again_ever_more_slowly() {
        assert_eq!((0..6).map(|tries| again_after(tries).as_secs()).collect::<Vec<_>>(), [1, 2, 4, 8, 8, 8]);
    }
}
