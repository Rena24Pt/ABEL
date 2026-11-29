//! What the avatar asks Hyprland, all of it read-only: where the mouse pointer is, which windows
//! and monitors there are, and what is happening (a window opened, a workspace changed).
//!
//! A Wayland program is only told about its own windows. To look at the pointer anywhere on the
//! desktop, or to know where other windows are, the avatar asks the compositor through Hyprland's
//! own sockets (the ones `hyprctl` uses). It sends the three requests below and nothing else, ever:
//! it never asks Hyprland to do anything.

use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::time::Duration;

use gtk::prelude::*;
use gtk::{gio, glib};
use gtk4 as gtk;

use crate::head::parse_cursor;
use crate::world::{self, Event, Monitor, Window};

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

/// The windows there are now (empty when Hyprland cannot be asked).
pub fn windows() -> Vec<Window> {
    ask("j/clients", 200).map(|json| world::parse_windows(&json)).unwrap_or_default()
}

pub fn monitors() -> Vec<Monitor> {
    ask("j/monitors", 200).map(|json| world::parse_monitors(&json)).unwrap_or_default()
}

/// Call `on_event` for everything Hyprland reports, for as long as the program runs: with the event
/// when it is one that matters to him (None for the rest), and whether it is something the user
/// did (a sign that someone is there). Reading is asynchronous on GTK's event loop: nothing runs
/// while nothing happens.
pub fn listen(on_event: impl Fn(Option<Event>, bool) + 'static) {
    let Some(path) = socket(".socket2.sock") else { return };
    gio::SocketClient::new().connect_async(&gio::UnixSocketAddress::new(&path), gio::Cancellable::NONE, move |result| {
        let Ok(connection) = result else { return };
        // The stream keeps the connection open for as long as it is being read.
        let lines = gio::DataInputStream::new(&connection.input_stream());
        read_next(lines, std::rc::Rc::new(on_event));
    });
}

fn read_next(lines: gio::DataInputStream, on_event: std::rc::Rc<dyn Fn(Option<Event>, bool)>) {
    let stream = lines.clone();
    lines.read_line_utf8_async(glib::Priority::DEFAULT, gio::Cancellable::NONE, move |result| {
        // When Hyprland ends, the stream ends, and so does this.
        if let Ok(Some(line)) = result {
            on_event(world::parse_event(&line), world::is_user_action(&line));
            read_next(stream, on_event);
        }
    });
}
