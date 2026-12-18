//! Live guest display. Only the focused guest canvas can send input.
use crate::wire::Wire;
use glib::translate::IntoGlib;
use gtk::{cairo, glib, prelude::*};
use gtk4 as gtk;
use std::cell::{Cell, RefCell};
use std::rc::Rc;

const W: usize = 1280;
const H: usize = 720;

fn fit(w: i32, h: i32) -> (f64, f64, f64) {
    let k = (w as f64 / W as f64).min(h as f64 / H as f64);
    (k, (w as f64 - W as f64 * k) / 2., (h as f64 - H as f64 * k) / 2.)
}

fn point(w: i32, h: i32, x: f64, y: f64) -> Option<(u16, u16)> {
    let (k, left, top) = fit(w, h);
    let (x, y) = ((x - left) / k, (y - top) / k);
    ((0.0..W as f64).contains(&x) && (0.0..H as f64).contains(&y)).then_some((x as u16, y as u16))
}

pub struct Desktop {
    pub root: gtk::Box,
    area: gtk::DrawingArea,
    status: gtk::Label,
    switch: gtk::Button,
    wire: RefCell<Option<Rc<Wire>>>,
    picture: RefCell<Option<cairo::ImageSurface>>,
    generation: Cell<u64>,
    capture: RefCell<String>,
    control: Cell<bool>,
    buttons: Cell<u8>,
    last: Cell<(u16, u16)>,
}

impl Desktop {
    pub fn new() -> Rc<Self> {
        let root = gtk::Box::new(gtk::Orientation::Vertical, 8);
        let bar = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let area = gtk::DrawingArea::builder().hexpand(true).vexpand(true).focusable(true).build();
        area.add_css_class("abel-ws-picture");
        let status = gtk::Label::builder()
            .hexpand(true)
            .xalign(0.)
            .ellipsize(gtk::pango::EllipsizeMode::End)
            .build();
        let switch = gtk::Button::with_label("Take control");
        switch.set_focus_on_click(false);
        switch.set_sensitive(false);
        let retry = gtk::Button::with_label("Reconnect");
        bar.append(&status);
        bar.append(&retry);
        bar.append(&switch);
        root.append(&bar);
        root.append(&area);
        let me = Rc::new(Self {
            root,
            area,
            switch,
            status,
            wire: RefCell::default(),
            generation: Cell::new(0),
            control: Cell::new(false),
            picture: RefCell::default(),
            capture: RefCell::default(),
            buttons: Cell::new(0),
            last: Cell::default(),
        });
        let weak = Rc::downgrade(&me);
        me.area.set_draw_func(move |_, cr, w, h| {
            let Some(view) = weak.upgrade() else { return };
            let (k, left, top) = fit(w, h);
            cr.translate(left, top);
            cr.scale(k, k);
            if let Some(frame) = view.picture.borrow().as_ref() {
                let _ = cr.set_source_surface(frame, 0., 0.);
                let _ = cr.paint();
            }
        });
        let weak = Rc::downgrade(&me);
        me.switch.connect_clicked(move |_| {
            if let Some(view) = weak.upgrade() {
                view.start(!view.control.get());
            }
        });
        let weak = Rc::downgrade(&me);
        retry.connect_clicked(move |_| {
            if let Some(view) = weak.upgrade() {
                view.start(false);
            }
        });
        let focus = gtk::EventControllerFocus::new();
        let weak = Rc::downgrade(&me);
        focus.connect_leave(move |_| {
            if let Some(view) = weak.upgrade().filter(|v| v.control.get()) {
                view.start(false);
            }
        });
        me.area.add_controller(focus);
        let keys = gtk::EventControllerKey::new();
        let weak = Rc::downgrade(&me);
        keys.connect_key_pressed(move |_, key, _, mods| {
            let Some(view) = weak.upgrade().filter(|v| v.control.get()) else {
                return glib::Propagation::Proceed;
            };
            if key == gtk::gdk::Key::Escape && mods.contains(gtk::gdk::ModifierType::CONTROL_MASK) {
                view.start(false);
            } else {
                view.key(key.into_glib(), true);
            }
            glib::Propagation::Stop
        });
        let weak = Rc::downgrade(&me);
        keys.connect_key_released(move |_, key, _, _| {
            if let Some(view) = weak.upgrade() {
                view.key(key.into_glib(), false);
            }
        });
        me.area.add_controller(keys);
        let motion = gtk::EventControllerMotion::new();
        let weak = Rc::downgrade(&me);
        motion.connect_motion(move |_, x, y| {
            if let Some(view) = weak.upgrade() {
                view.pointer(x, y, 0, false);
            }
        });
        me.area.add_controller(motion);
        let click = gtk::GestureClick::new();
        click.set_button(0);
        let weak = Rc::downgrade(&me);
        click.connect_pressed(move |g, _, x, y| {
            if let Some(view) = weak.upgrade() {
                view.pointer(x, y, g.current_button(), true);
            }
        });
        let weak = Rc::downgrade(&me);
        click.connect_released(move |g, _, x, y| {
            if let Some(view) = weak.upgrade() {
                view.pointer(x, y, g.current_button(), false);
            }
        });
        me.area.add_controller(click);
        let scroll = gtk::EventControllerScroll::new(gtk::EventControllerScrollFlags::VERTICAL | gtk::EventControllerScrollFlags::DISCRETE);
        let weak = Rc::downgrade(&me);
        scroll.connect_scroll(move |_, _, dy| {
            let Some(view) = weak.upgrade().filter(|v| v.control.get()) else {
                return glib::Propagation::Proceed;
            };
            view.mouse(view.buttons.get() | if dy < 0. { 8 } else { 16 });
            view.mouse(view.buttons.get());
            glib::Propagation::Stop
        });
        me.area.add_controller(scroll);
        me
    }

    pub fn typing(&self) -> bool {
        self.control.get() && self.area.has_focus()
    }

    fn send(&self, bytes: Vec<u8>) {
        if self.typing()
            && let Some(wire) = self.wire.borrow().as_ref()
        {
            wire.write(bytes);
        }
    }

    fn key(&self, key: u32, down: bool) {
        let mut msg = vec![4, down as u8, 0, 0];
        msg.extend_from_slice(&key.to_be_bytes());
        self.send(msg);
    }

    fn pointer(&self, x: f64, y: f64, button: u32, down: bool) {
        if !self.typing() {
            return;
        }
        if let Some(pos) = point(self.area.width(), self.area.height(), x, y) {
            self.last.set(pos);
        } else if down || button == 0 {
            return;
        }
        if (1..=3).contains(&button) {
            let bit = 1 << (button - 1);
            self.buttons.set(if down { self.buttons.get() | bit } else { self.buttons.get() & !bit });
        }
        self.mouse(self.buttons.get());
    }

    fn mouse(&self, mask: u8) {
        let (x, y) = self.last.get();
        let [a, b] = x.to_be_bytes();
        let [c, d] = y.to_be_bytes();
        self.send(vec![5, mask, a, b, c, d, 0, 0]);
    }

    pub fn display(self: &Rc<Self>, capture: &str) {
        if *self.capture.borrow() == capture {
            return;
        }
        self.capture.replace(capture.to_owned());
        self.start(false);
    }

    fn stop(&self) {
        self.generation.set(self.generation.get().wrapping_add(1));
        self.control.set(false);
        self.buttons.set(0);
        let old = self.wire.take();
        if let Some(wire) = old {
            wire.hang_up();
        }
        self.picture.take();
        self.area.queue_draw();
        self.switch.set_label("Take control");
        self.switch.set_sensitive(false);
        self.status.set_text("Disconnected · control released");
    }

    fn start(self: &Rc<Self>, control: bool) {
        self.stop();
        let capture = self.capture.borrow().clone();
        if capture.is_empty() {
            return;
        }
        self.status.set_text("Connecting to the agents’ desktop…");
        let generation = self.generation.get();
        let weak = Rc::downgrade(self);
        glib::spawn_future_local(async move {
            let current = || weak.upgrade().filter(|view| view.generation.get() == generation);
            let Some(wire) = Wire::open().await else {
                if let Some(view) = current() {
                    view.stop();
                }
                return;
            };
            let Some(view) = current() else { return };
            view.wire.replace(Some(wire.clone()));
            drop(view);
            wire.send(serde_json::json!({"type":"workspace_stream", "control":control, "capture":capture}).to_string());
            let ok = glib::future_with_timeout(std::time::Duration::from_secs(8), wire.exact(4)).await;
            if matches!(ok, Ok(Some(ref status)) if status == if control { b"USE!" } else { b"VIEW" }) {
                while let Some(header) = wire.exact(8).await {
                    let mut fields = header.as_chunks::<2>().0.iter().map(|b| u16::from_be_bytes(*b) as usize);
                    let (x, y, w, h) = (
                        fields.next().unwrap(),
                        fields.next().unwrap(),
                        fields.next().unwrap(),
                        fields.next().unwrap(),
                    );
                    if w == 0 || h == 0 || x + w > W || y + h > H {
                        break;
                    }
                    let Some(data) = wire.exact(w * h * 4).await else { break };
                    let Some(view) = current() else { break };
                    if view.picture.borrow().is_none() {
                        view.picture
                            .replace(cairo::ImageSurface::create(cairo::Format::Rgb24, W as i32, H as i32).ok());
                        view.switch.set_sensitive(true);
                        if control {
                            if !view.area.grab_focus() {
                                break;
                            }
                            view.control.set(true);
                            view.switch.set_label("Hand back");
                            view.status.set_text("Control · guest sees your input · Ctrl+Esc releases");
                        } else {
                            view.status.set_text("Watching · input off");
                        }
                    }
                    {
                        let mut picture = view.picture.borrow_mut();
                        let Some(picture) = picture.as_mut() else { break };
                        let Ok(mut pixels) = picture.data() else { break };
                        for (row, part) in data.chunks_exact(w * 4).enumerate() {
                            let at = ((y + row) * W + x) * 4;
                            pixels[at..at + part.len()].copy_from_slice(part);
                        }
                    }
                    view.area.queue_draw();
                }
            }
            wire.hang_up();
            if let Some(view) = current() {
                view.stop();
            }
        });
    }
}

#[test]
fn guest_coordinates_exclude_letterboxing() {
    assert_eq!(point(640, 480, 320., 240.), Some((640, 360)));
    assert_eq!(point(640, 480, 1., 59.), None);
    assert_eq!(point(640, 480, 640., 240.), None);
}

/// Run against the private headless bridge fixture only.
#[test]
#[ignore]
fn guest_control_switch() {
    use crate::plan_view::by_hand::wait;
    assert_eq!(std::env::var("GDK_BACKEND").as_deref(), Ok("broadway"));
    let capture = std::env::var("ABEL_TEST_CAPTURE").unwrap();
    gtk::init().unwrap();
    let view = Desktop::new();
    let window = gtk::Window::builder().default_width(800).default_height(600).child(&view.root).build();
    window.present();
    view.display(&capture);
    wait(1300);
    assert!(view.switch.is_sensitive() && !view.control.get(), "{}", view.status.text());
    view.switch.emit_clicked();
    wait(1200);
    assert!(view.control.get(), "{}", view.status.text());
    let controllers = view.area.observe_controllers();
    let click = (0..controllers.n_items())
        .find_map(|i| controllers.item(i)?.downcast::<gtk::GestureClick>().ok())
        .unwrap();
    for signal in ["pressed", "released"] {
        click.emit_by_name::<()>(signal, &[&1i32, &200.0, &200.0]);
    }
    view.pointer(200., 200., 1, true);
    view.pointer(200., 200., 1, false);
    view.key(97, true);
    view.key(97, false);
    wait(400);
    view.switch.emit_clicked();
    assert!(!view.control.get());
    wait(1000);
    assert!(view.switch.is_sensitive() && !view.control.get());
    view.display("");
    assert!(view.picture.borrow().is_none() && view.wire.borrow().is_none());
    window.destroy();
}
