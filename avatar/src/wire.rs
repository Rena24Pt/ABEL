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
    pending: RefCell<Vec<u8>>,
    queue: RefCell<VecDeque<Vec<u8>>>,
    waiting: Cell<usize>,
    writing: Cell<bool>,
}

impl Wire {
    /// Connect. None: there is no core.
    pub async fn open() -> Option<Rc<Wire>> {
        let path = socket_path().filter(|path| path.exists())?;
        let connection = gio::SocketClient::new().connect_future(&gio::UnixSocketAddress::new(&path)).await.ok()?;
        let pending = RefCell::default();
        Some(Rc::new(Wire {
            connection,
            pending,
            queue: RefCell::default(),
            waiting: Cell::new(0),
            writing: Cell::new(false),
        }))
    }

    /// The next line. None: it is over.
    pub async fn read(&self) -> Option<String> {
        let mut bytes = self.pending.take();
        let mut start = 0;
        loop {
            if let Some(end) = bytes[start..].iter().position(|&b| b == b'\n').map(|i| i + start) {
                if end > WAITING {
                    return None;
                }
                self.pending.replace(bytes.split_off(end + 1));
                bytes.pop();
                return String::from_utf8(bytes).ok();
            }
            if bytes.len() > WAITING {
                return None;
            }
            start = bytes.len();
            let chunk = self
                .connection
                .input_stream()
                .read_bytes_future(65536, glib::Priority::DEFAULT)
                .await
                .ok()?;
            if chunk.is_empty() {
                return None;
            }
            bytes.extend_from_slice(&chunk);
        }
    }

    pub fn send(self: &Rc<Self>, line: String) {
        self.write((line + "\n").into_bytes());
    }

    pub async fn exact(&self, len: usize) -> Option<Vec<u8>> {
        if len > WAITING {
            return None;
        }
        let mut data = Vec::with_capacity(len);
        while data.len() < len {
            let bytes = self
                .connection
                .input_stream()
                .read_bytes_future(len - data.len(), glib::Priority::DEFAULT)
                .await
                .ok()?;
            if bytes.is_empty() {
                return None;
            }
            data.extend_from_slice(&bytes);
        }
        Some(data)
    }

    pub fn write(self: &Rc<Self>, line: Vec<u8>) {
        self.waiting.set(self.waiting.get() + line.len());
        if self.waiting.get() > WAITING {
            return self.hang_up();
        }
        self.queue.borrow_mut().push_back(line);
        if self.writing.replace(true) {
            return;
        }
        let wire = self.clone();
        glib::spawn_future_local(async move {
            loop {
                let Some(line) = wire.queue.borrow_mut().pop_front() else { break };
                wire.waiting.set(wire.waiting.get().saturating_sub(line.len()));
                let write = wire.connection.output_stream().write_all_future(line, glib::Priority::DEFAULT);
                if !matches!(
                    glib::future_with_timeout(std::time::Duration::from_secs(10), write).await,
                    Ok(Ok((_, _, None)))
                ) {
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
