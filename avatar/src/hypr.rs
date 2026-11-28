//! The little the avatar asks Hyprland: where the mouse pointer is.
//!
//! A Wayland program is only told about the pointer while it is over its own window. To look at
//! the pointer anywhere on the desktop, the avatar asks the compositor through Hyprland's own
//! socket (the one `hyprctl` uses). This is read-only: it sends the request `cursorpos` and
//! nothing else, ever.

use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::time::Duration;

use crate::head::parse_cursor;

fn socket() -> Option<PathBuf> {
    let runtime = std::env::var_os("XDG_RUNTIME_DIR")?;
    let instance = std::env::var_os("HYPRLAND_INSTANCE_SIGNATURE")?;
    Some(PathBuf::from(runtime).join("hypr").join(instance).join(".socket.sock"))
}

/// The pointer's position on the whole desktop, or None when Hyprland cannot be asked.
pub fn cursor() -> Option<(i32, i32)> {
    let mut stream = UnixStream::connect(socket()?).ok()?;
    let wait = Some(Duration::from_millis(40)); // never hold up the interface for the compositor
    stream.set_read_timeout(wait).ok()?;
    stream.set_write_timeout(wait).ok()?;
    stream.write_all(b"cursorpos").ok()?;
    let mut answer = [0u8; 64];
    let length = stream.read(&mut answer).ok()?;
    parse_cursor(std::str::from_utf8(&answer[..length]).ok()?)
}
