//! The desk's connection to the core. It exists beside the conversation's: the chat says when the core
//! is there (`online`), and the window when it is looked at (`watch`).

use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};
use std::time::Duration;

use gtk4::glib;

use crate::desk::{self, Ask, Message};
use crate::wire::Wire;

pub enum Told {
    Message(Message),
    /// The core is gone: what is shown is as it was.
    Away,
}

pub struct DeskLink {
    on: RefCell<Option<Box<dyn Fn(Told)>>>,
    wire: RefCell<Option<Rc<Wire>>>,
    online: Cell<bool>,
    watched: Cell<bool>,
    running: Cell<bool>,
    me: Weak<DeskLink>,
}

impl DeskLink {
    pub fn new() -> Rc<DeskLink> {
        Rc::new_cyclic(|me| DeskLink { on: RefCell::default(), wire: RefCell::default(), online: Cell::new(false), watched: Cell::new(false), running: Cell::new(false), me: me.clone() })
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

    /// Nothing is kept for later: what cannot be asked now is told as "away".
    pub fn ask(&self, ask: &Ask) {
        let wire = self.wire.borrow().clone();
        match wire {
            Some(wire) => wire.send(desk::line(ask)),
            None => self.tell(Told::Away),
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
                if let Some(wire) = wire {
                    link.wire.replace(Some(wire.clone()));
                    wire.send(desk::line(&Ask::Watch(true)));
                    wire.send(desk::line(&Ask::WindowsGet));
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
                }
                glib::timeout_future(Duration::from_secs(1)).await;
            }
            if let Some(link) = weak.upgrade() {
                link.running.set(false);
                link.start(); // it was wanted again in the meantime
            }
        });
    }
}
