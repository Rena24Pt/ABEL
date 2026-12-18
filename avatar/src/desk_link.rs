//! The desk's connection to the core. It exists beside the conversation's: the chat says when the core
//! is there (`online`), and the window when it is looked at (`watch`).

use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};
use std::time::Duration;

use gtk4::glib;

use crate::desk::{self, Ask, Message};
use crate::wire::Wire;

type Handler = Box<dyn Fn(Told)>;

// Events are immediately matched by the sole listener and never queued.
#[allow(clippy::large_enum_variant)]
pub enum Told {
    Message(Message),
    /// The core is gone: what is shown is as it was.
    Away,
}

pub struct DeskLink {
    on: RefCell<Option<Handler>>,
    wire: RefCell<Option<Rc<Wire>>>,
    online: Cell<bool>,
    watched: Cell<bool>,
    running: Cell<bool>,
    /// Asked while the connection was being made: sent when it is there, told as away when it fails.
    pending: RefCell<Vec<String>>,
    me: Weak<DeskLink>,
}

/// The most asks kept while the connection is made (a moment's worth of clicks).
const MOST_PENDING: usize = 16;

impl DeskLink {
    pub fn new() -> Rc<DeskLink> {
        Rc::new_cyclic(|me| DeskLink {
            on: RefCell::default(), wire: RefCell::default(), online: Cell::new(false), watched: Cell::new(false), running: Cell::new(false),
            pending: RefCell::default(), me: me.clone(),
        })
    }

    pub fn on_told(&self, handler: impl Fn(Told) + 'static) {
        self.on.replace(Some(Box::new(handler)));
    }

    fn tell(&self, what: Told) {
        if let Some(handler) = self.on.borrow().as_ref() {
            handler(what);
        }
    }

    /// The conversation's connection is there, or has gone.
    pub fn online(&self, on: bool) {
        self.online.set(on);
        if on { self.start() } else { self.stop() }
    }

    /// The window is on the screen, or not: only then is the desk looked at.
    pub fn watch(&self, on: bool) {
        self.watched.set(on);
        if on { self.start() } else { self.stop() }
    }

    /// What cannot be asked now is told as "away"; only while the connection is being made does an ask wait for it.
    pub fn ask(&self, ask: &Ask) {
        let wire = self.wire.borrow().clone();
        match wire {
            Some(wire) => wire.send(desk::line(ask)),
            None if self.running.get() && self.online.get() && self.watched.get() && self.pending.borrow().len() < MOST_PENDING => {
                self.pending.borrow_mut().push(desk::line(ask));
            }
            None => self.tell(Told::Away),
        }
    }

    /// The connection could not be made: what waited for it is told as away.
    fn fail_pending(&self) {
        let waited = std::mem::take(&mut *self.pending.borrow_mut());
        if !waited.is_empty() {
            self.tell(Told::Away);
        }
    }

    fn stop(&self) {
        if let Some(wire) = self.wire.take() {
            wire.hang_up();
        }
        if !self.online.get() {
            self.tell(Told::Away);
        }
    }

    fn start(&self) {
        if !self.online.get() || !self.watched.get() || self.running.replace(true) {
            return;
        }
        let weak = self.me.clone();
        glib::spawn_future_local(async move {
            loop {
                let wanted = || weak.upgrade().filter(|link| link.online.get() && link.watched.get());
                let wire = if wanted().is_some() { Wire::open().await } else { None };
                let Some(link) = wanted() else {
                    if let Some(wire) = wire {
                        wire.hang_up();
                    }
                    break;
                };
                let mut ours = false; // hung up here (the window was put away): no pause before the next try
                if let Some(wire) = wire {
                    link.wire.replace(Some(wire.clone()));
                    wire.send(desk::line(&Ask::Watch(true)));
                    wire.send(desk::line(&Ask::WindowsGet));
                    let waited = std::mem::take(&mut *link.pending.borrow_mut());
                    for line in waited {
                        wire.send(line);
                    }
                    drop(link);
                    while let Some(line) = wire.read().await {
                        let (Some(link), Some(message)) = (weak.upgrade(), desk::parse(&line)) else { continue };
                        link.tell(Told::Message(message));
                    }
                    let Some(link) = weak.upgrade() else { break };
                    let mine = link.wire.borrow().as_ref().is_some_and(|now| Rc::ptr_eq(now, &wire));
                    if mine {
                        link.wire.take(); // it closed by itself: the core is gone, or the desk failed
                        link.tell(Told::Away);
                    }
                    ours = !mine;
                } else {
                    link.fail_pending();
                }
                if !ours {
                    glib::timeout_future(Duration::from_secs(1)).await;
                }
            }
            if let Some(link) = weak.upgrade() {
                link.fail_pending();
                link.running.set(false);
                link.start(); // it was wanted again in the meantime
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Read;
    use std::os::unix::net::{UnixListener, UnixStream};
    use std::time::Instant;

    /// Run with XDG_RUNTIME_DIR set to an empty scratch folder of its own: a stand-in core listens there.
    #[test]
    #[ignore]
    fn closing_and_opening_the_window_at_once_is_not_away() {
        let folder = crate::wire::socket_path().unwrap();
        std::fs::create_dir_all(folder.parent().unwrap()).unwrap();
        let _ = std::fs::remove_file(&folder); // a stand-in socket from an earlier run (a file, never a folder)
        let core = UnixListener::bind(&folder).unwrap();
        core.set_nonblocking(true).unwrap();
        let context = glib::MainContext::default();
        let away = Rc::new(Cell::new(0));
        let link = DeskLink::new();
        link.on_told({
            let away = away.clone();
            move |told| if matches!(told, Told::Away) { away.set(away.get() + 1) }
        });
        let mut conns: Vec<UnixStream> = Vec::new();
        let run = |until: &dyn Fn(&[UnixStream]) -> bool, conns: &mut Vec<UnixStream>| {
            let end = Instant::now() + Duration::from_secs(3);
            while !until(conns) && Instant::now() < end {
                context.iteration(false);
                if let Ok((stream, _)) = core.accept() {
                    stream.set_nonblocking(true).unwrap();
                    conns.push(stream);
                }
            }
        };
        link.online(true);
        link.watch(true);
        run(&|conns| !conns.is_empty(), &mut conns);
        assert_eq!(conns.len(), 1);
        let end = Instant::now() + Duration::from_secs(2);
        while link.wire.borrow().is_none() && Instant::now() < end {
            context.iteration(false);
        }
        assert!(link.wire.borrow().is_some(), "connected");
        link.watch(false);
        link.watch(true); // opened again at once
        link.ask(&Ask::WindowsGet);
        assert_eq!(away.get(), 0, "the core is not away: the window was only closed and opened");
        run(&|conns| conns.len() == 2, &mut conns);
        let mut said = String::new();
        let end = Instant::now() + Duration::from_secs(2);
        while said.matches("windows_get").count() < 2 && Instant::now() < end {
            context.iteration(false);
            let mut piece = [0u8; 4096];
            if let Some(Ok(n)) = conns.last_mut().map(|conn| conn.read(&mut piece)) {
                said.push_str(&String::from_utf8_lossy(&piece[..n]));
            }
        }
        assert_eq!(said.matches("windows_get").count(), 2, "the ask made while it opened went too: {said}");
        let _ = std::fs::remove_file(&folder);
    }
}
