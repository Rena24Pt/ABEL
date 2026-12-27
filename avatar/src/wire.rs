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
    connection: gio::IOStream,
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
        Some(Self::new(connection.upcast()))
    }

    fn new(connection: gio::IOStream) -> Rc<Wire> {
        Rc::new(Wire {
            connection,
            pending: RefCell::default(),
            queue: RefCell::default(),
            waiting: Cell::new(0),
            writing: Cell::new(false),
        })
    }

    #[cfg(test)]
    pub fn paired(socket: std::fs::File) -> Rc<Wire> {
        let input = gio::ReadInputStream::new(socket.try_clone().unwrap());
        let output = gio::WriteOutputStream::new(socket);
        Self::new(gio::SimpleIOStream::new(&input, &output).upcast())
    }

    /// The next line. None: it is over.
    pub async fn read(&self) -> Option<String> {
        self.read_limited(WAITING).await
    }

    pub async fn read_limited(&self, limit: usize) -> Option<String> {
        let mut bytes = self.pending.take();
        let mut start = 0;
        loop {
            if let Some(end) = bytes[start..].iter().position(|&b| b == b'\n').map(|i| i + start) {
                if end > limit {
                    return None;
                }
                self.pending.replace(bytes.split_off(end + 1));
                bytes.pop();
                return String::from_utf8(bytes).ok();
            }
            if bytes.len() > limit {
                return None;
            }
            start = bytes.len();
            let chunk = self.connection.input_stream().read_bytes_future(65536, glib::Priority::DEFAULT).await.ok()?;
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
        if let Some(connection) = self.connection.downcast_ref::<gio::SocketConnection>() {
            let _ = connection.socket().shutdown(true, true);
        }
    }
}

#[cfg(test)]
#[test]
fn bounded_lines_preserve_buffered_frames_and_reject_truncation() {
    glib::MainContext::new().block_on(async {
        for (data, expected) in
            [(&b"one\ntwo\n"[..], Some("two")), (b"one\nlong\n", None), (b"one\ntwo", None), (b"one\n\xff\n", None)]
        {
            let input = gio::ReadInputStream::new(data);
            let output = gio::WriteOutputStream::new(std::io::sink());
            let wire = Wire::new(gio::SimpleIOStream::new(&input, &output).upcast());
            assert_eq!(wire.read_limited(3).await.as_deref(), Some("one"));
            assert_eq!(wire.read_limited(3).await.as_deref(), expected);
        }
    });
}
