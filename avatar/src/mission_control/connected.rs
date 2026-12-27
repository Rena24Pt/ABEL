//! An explicit offline window, independent of chat and of the replay host.
use super::observer::{Failure, MAX_REPLY, Pull, Session, Target};
use super::*;
use crate::{protocol, wire::Wire};
use std::time::Duration;

const TIMEOUT: Duration = Duration::from_secs(15);

pub(super) fn hello(line: &str) -> bool {
    matches!(protocol::parse(line), Some(protocol::FromCore::Hello { protocol: protocol::VERSION }))
}

struct Host {
    ui: Rc<Mission>,
    refresh: gtk::Button,
    session: RefCell<Session>,
    primary: RefCell<Option<Rc<Wire>>>,
    side: RefCell<Option<Rc<Wire>>>,
    serial: Cell<u64>,
    #[cfg(test)]
    pair: RefCell<Option<Rc<Wire>>>,
}

impl Host {
    fn new(ui: Rc<Mission>, target: Target) -> Rc<Self> {
        let refresh = flat("Refresh", "Read the current pilot evidence");
        refresh.set_widget_name("refresh");
        let guest = label("Simulated guest", "muted");
        guest.set_wrap(false);
        ui.tools.append(&guest);
        ui.tools.append(&refresh);
        let host = Rc::new(Self {
            ui,
            refresh,
            session: RefCell::new(Session::new(target)),
            primary: RefCell::default(),
            side: RefCell::default(),
            serial: Cell::new(0),
            #[cfg(test)]
            pair: RefCell::default(),
        });
        let weak = Rc::downgrade(&host);
        host.refresh.connect_clicked(move |_| {
            if let Some(h) = weak.upgrade() {
                h.load();
            }
        });
        host
    }

    fn render(&self) {
        let record = self.session.borrow().record.clone();
        let text = if record.refreshing {
            if record.view.is_some() { "Refreshing" } else { "Loading" }
        } else if record.unavailable {
            "Unavailable"
        } else if record.disconnected {
            "Disconnected"
        } else {
            "Connected · offline pilot"
        };
        self.ui.source.set_text(text);
        self.refresh.set_label(if record.disconnected { "Reconnect" } else { "Refresh" });
        self.refresh.set_sensitive(!record.refreshing);
        let first = self.ui.record.borrow().view.is_none();
        self.ui.show(record, first);
    }

    fn stop(&self) {
        self.session.borrow_mut().disconnect();
        for socket in [self.side.take(), self.primary.take()].into_iter().flatten() {
            socket.hang_up();
        }
    }

    fn open(self: &Rc<Self>, target: Target) {
        self.stop();
        self.session.borrow_mut().select(target);
        self.load();
    }

    fn load(self: &Rc<Self>) {
        let generation = self.session.borrow_mut().begin();
        let Some(generation) = generation else { return };
        self.render();
        let host = self.clone();
        glib::spawn_future_local(async move {
            let result = glib::future_with_timeout(TIMEOUT, host.fetch(generation)).await;
            if host.session.borrow().generation != generation {
                return;
            }
            if let Some(side) = host.side.take() {
                side.hang_up();
            }
            match result {
                Ok(Ok(record)) => {
                    let published = host.session.borrow_mut().finish(generation, record);
                    if !published {
                        host.stop();
                    }
                }
                Ok(Err(Failure::Unavailable)) => {
                    let mut session = host.session.borrow_mut();
                    session.pending = false;
                    session.record.refreshing = false;
                    session.record.disconnected = false;
                    session.record.unavailable = true;
                }
                _ => host.stop(),
            }
            host.render();
        });
    }

    async fn connect(self: &Rc<Self>, generation: u64) -> Result<Rc<Wire>, Failure> {
        #[cfg(test)]
        {
            let pair = self.pair.borrow().clone();
            if let Some(line) = pair {
                return Ok(line);
            }
        }
        if self.primary.borrow().is_none() {
            let primary = Wire::open().await.ok_or(Failure::Invalid)?;
            if self.session.borrow().generation != generation {
                primary.hang_up();
                return Err(Failure::Invalid);
            }
            self.primary.replace(Some(primary.clone()));
            if !primary.read().await.as_deref().is_some_and(hello) || self.session.borrow().generation != generation {
                return Err(Failure::Invalid);
            }
            // Only the live primary that admitted this side connection may
            // take it down. Never subscribe to chat, desk or terminal updates.
            let weak = Rc::downgrade(self);
            glib::spawn_future_local(async move {
                while primary.read().await.is_some() {}
                let Some(host) = weak.upgrade() else { return };
                let current = host.primary.borrow().as_ref().is_some_and(|p| Rc::ptr_eq(p, &primary));
                if current {
                    host.stop();
                    host.render();
                }
            });
        }
        let side = Wire::open().await.ok_or(Failure::Invalid)?;
        if self.session.borrow().generation != generation {
            side.hang_up();
            return Err(Failure::Invalid);
        }
        self.side.replace(Some(side.clone()));
        Ok(side)
    }

    async fn fetch(self: &Rc<Self>, generation: u64) -> Result<Record, Failure> {
        let mut pull = self.session.borrow().pull();
        let side = self.connect(generation).await?;
        loop {
            let (id, line) = self.request(generation, &pull)?;
            side.send(line);
            let line = side.read_limited(MAX_REPLY).await.ok_or(Failure::Invalid)?;
            let result = self.session.borrow_mut().receive(generation, &mut pull, id, &line)?;
            if let Some(record) = result {
                return Ok(record);
            }
        }
    }

    fn request(&self, generation: u64, pull: &Pull) -> Result<(u64, String), Failure> {
        if self.session.borrow().generation != generation {
            return Err(Failure::Invalid);
        }
        let id = self.serial.get() + 1;
        self.serial.set(id);
        Ok((id, pull.line(id).ok_or(Failure::Invalid)?))
    }
}

#[cfg(all(debug_assertions, feature = "offline-pilot"))]
pub(crate) fn demo() -> std::process::ExitCode {
    use std::process::ExitCode;
    let Some(target) = std::env::args().nth(2).and_then(|run| Target::new(1, run)) else {
        return ExitCode::FAILURE;
    };
    if !crate::wire::socket_path().is_some_and(|p| p.starts_with("/tmp")) {
        return ExitCode::FAILURE;
    }
    let (window, _, ui) = window(true);
    let host = Host::new(ui, target.clone());
    host.open(target);
    window.present();
    while window.is_visible() {
        glib::MainContext::default().iteration(true);
    }
    host.stop();
    ExitCode::SUCCESS
}

#[cfg(test)]
mod transport;
