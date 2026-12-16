//! A connection of its own to the core, for the desk or for one terminal (see "The desk" in
//! docs/ipc-protocol.md): lines down, lines up, everything on GTK's loop.
//!
//! Lines up are queued and written as the socket takes them. Written at once they could lock up both
//! sides: the core stuck on sending us a flood, we stuck on sending it a long paste.

use std::cell::{Cell, RefCell};
use std::collections::VecDeque;
use std::path::PathBuf;
use std::rc::Rc;

use gtk::prelude::*;
use gtk::{gio, glib};
use gtk4 as gtk;

/// What may wait to be written. More than this is a core that does not read: the line is given up.
const WAITING: usize = 8 * 1024 * 1024;

pub fn socket_path() -> Option<PathBuf> {
    let runtime = std::env::var_os("XDG_RUNTIME_DIR").map(PathBuf::from).filter(|p| p.is_absolute())?;
    Some(runtime.join("abel").join("abel.sock"))
}

pub struct Wire {
    connection: gio::SocketConnection,
    lines: gio::DataInputStream,
    queue: RefCell<VecDeque<String>>,
    waiting: Cell<usize>,
    writing: Cell<bool>,
}

impl Wire {
    /// Connect. None: there is no core.
    pub async fn open() -> Option<Rc<Wire>> {
        let path = socket_path().filter(|path| path.exists())?;
        let connection = gio::SocketClient::new().connect_future(&gio::UnixSocketAddress::new(&path)).await.ok()?;
        let lines = gio::DataInputStream::new(&connection.input_stream());
        Some(Rc::new(Wire { connection, lines, queue: RefCell::default(), waiting: Cell::new(0), writing: Cell::new(false) }))
    }

    /// The next line. None: it is over.
    pub async fn read(&self) -> Option<String> {
        self.lines.read_line_utf8_future(glib::Priority::DEFAULT).await.ok().flatten().map(|line| line.to_string())
    }

    pub fn send(self: &Rc<Self>, line: String) {
        self.waiting.set(self.waiting.get() + line.len());
        if self.waiting.get() > WAITING {
            return self.hang_up();
        }
        self.queue.borrow_mut().push_back(line + "\n");
        if self.writing.replace(true) {
            return;
        }
        let wire = self.clone();
        glib::spawn_future_local(async move {
            loop {
                let Some(line) = wire.queue.borrow_mut().pop_front() else { break };
                wire.waiting.set(wire.waiting.get().saturating_sub(line.len()));
                if wire.connection.output_stream().write_all_future(line.into_bytes(), glib::Priority::DEFAULT).await.is_err() {
                    wire.hang_up();
                    break;
                }
            }
            wire.writing.set(false);
        });
    }

    /// End it: the one who reads is told at once.
    pub fn hang_up(&self) {
        let _ = self.connection.socket().shutdown(true, true);
    }
}
