//! What the avatar asks Hyprland, all of it read-only: where the pointer is (for resizing the chat
//! box by its grip) and which monitor the user is working on (she appears there).
//!
//! A Wayland program is only told about its own windows, so it asks the compositor through
//! Hyprland's own socket (the one `hyprctl` uses). It sends the two requests below and nothing
//! else, ever: it never asks Hyprland to do anything.

use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::time::Duration;

use crate::state::parse_cursor;

const MAX_REPLY_BYTES: u64 = 2 * 1024 * 1024;

fn socket(name: &str) -> Option<PathBuf> {
    let runtime = std::env::var_os("XDG_RUNTIME_DIR")?;
    let instance = std::env::var_os("HYPRLAND_INSTANCE_SIGNATURE")?;
    Some(PathBuf::from(runtime).join("hypr").join(instance).join(name))
}

/// Send one of the read-only requests and return Hyprland's whole answer.
fn ask(request: &'static str, wait_ms: u64) -> Option<String> {
    let mut stream = UnixStream::connect(socket(".socket.sock")?).ok()?;
    let wait = Some(Duration::from_millis(wait_ms)); // never hold up the interface for the compositor
    stream.set_read_timeout(wait).ok()?;
    stream.set_write_timeout(wait).ok()?;
    stream.write_all(request.as_bytes()).ok()?;
    let mut answer = String::new();
    stream.take(MAX_REPLY_BYTES).read_to_string(&mut answer).ok()?;
    Some(answer)
}

/// The pointer's position on the whole desktop, or None when Hyprland cannot be asked.
pub fn cursor() -> Option<(i32, i32)> {
    parse_cursor(&ask("cursorpos", 40)?)
}

/// The name of the monitor the user is working on (for example "DP-2"), or None.
pub fn focused_monitor() -> Option<String> {
    focused_in(&ask("j/monitors", 200)?)
}

/// The focused monitor's name in Hyprland's list of monitors.
pub fn focused_in(json: &str) -> Option<String> {
    let found: serde_json::Value = serde_json::from_str(json).ok()?;
    found.as_array()?.iter().find(|monitor| monitor.get("focused").and_then(serde_json::Value::as_bool) == Some(true))?.get("name")?.as_str().map(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_monitor_in_use_is_the_focused_one() {
        let two = r#"[{"name":"DP-2","focused":false,"x":0},{"name":"HDMI-A-2","focused":true,"x":1920}]"#;
        assert_eq!(focused_in(two), Some("HDMI-A-2".to_string()));
        assert_eq!(focused_in(r#"[{"name":"DP-2","focused":false}]"#), None);
        assert_eq!((focused_in("[]"), focused_in("garbage"), focused_in(r#"{"name":"x"}"#), focused_in(r#"[{"focused":true}]"#)), (None, None, None, None));
    }
}
