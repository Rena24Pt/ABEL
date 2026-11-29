//! Mr. Kiri's body on the desktop.
//!
//! A transparent window on the compositor's overlay layer. It shows things only; it never acts
//! on the system (all of that lives in the core).
//!
//! - Full body: he stands in a screen corner, sways now and then, blinks, his glitch marks twitch.
//! - Head mode: only his head (the TV), a little bigger. Drag it anywhere and it stays there; his
//!   face looks toward the mouse pointer. A right click on him switches between the two.
//! - A left click opens and closes the chat box (`chat.rs`), which talks to the core.
//! - His icon in the bar's tray hides him and brings him back (`tray.rs`); a middle click there, or
//!   `/monitor` in the chat box, moves him to the next monitor.
//!
//! ```text
//! cargo run --release                      # looks for ./assets or ../assets
//! cargo run --release -- --assets PATH
//! cargo run --release -- --head            # start in head mode
//! cargo run --release -- --clip walk       # preview one clip, playing in a loop
//! cargo run --release -- --chat            # start with the chat box open
//! cargo run --release -- --say "hello"     # send this once the core is connected
//! cargo run --release -- --type "/lo"      # put this in the chat entry without sending it
//! ```

mod chat;
mod clips;
mod face;
mod glitch;
mod head;
mod hypr;
mod protocol;
mod sprite;
mod text;
mod tray;
mod world;

use std::cell::{Cell, RefCell};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::rc::Rc;
use std::time::Duration;

use gtk::prelude::*;
use gtk::{cairo, gdk, glib};
use gtk4 as gtk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

use clips::{Clip, Rect};
use head::Remembered;
use sprite::{Face, Frame, Mark, SpriteView};

const APP_ID: &str = "dev.kiri.Avatar";
const MARGIN: i32 = 24;
/// Pixels fainter than this (0 to 255) are not part of the click area.
const ALPHA_THRESHOLD: u8 = 24;
/// While idle he plays his sway once, then stands still for a random time in this range (ms).
const IDLE_REST_MS: (u32, u32) = (7_000, 16_000);
/// Head mode: how much bigger the head is than in the full-body picture.
const HEAD_SCALE: f32 = 1.5;
/// Head mode: the farthest his face shifts toward the pointer, in pixels.
const LOOK_REACH: i32 = 5;
/// Head mode: how often the pointer's position is asked for (ms). Ten times a second looks alive
/// and costs next to nothing; nothing is drawn unless the face actually has to move.
const POINTER_POLL_MS: u64 = 100;

struct Options {
    assets: PathBuf,
    preview: Option<String>,
    head: bool,
    chat: bool,
    say: Option<String>,
    type_first: Option<String>,
}

fn main() -> ExitCode {
    let options = match arguments(std::env::args().skip(1).collect()) {
        Ok(found) => Rc::new(found),
        Err(message) => {
            eprintln!("kiri-avatar: {message}");
            return ExitCode::from(2);
        }
    };
    // Draw with the CPU unless the user chose a renderer. The window is small and changes a few
    // times a second, which costs almost nothing, while a GPU renderer would take video memory away
    // from the local model. Measured numbers are in docs/DECISIONS.md.
    if std::env::var_os("GSK_RENDERER").is_none() {
        // SAFETY: nothing else is running yet; GTK has not been started and there are no threads.
        unsafe { std::env::set_var("GSK_RENDERER", "cairo") };
    }

    let failed = Rc::new(Cell::new(false));
    let app = gtk::Application::builder().application_id(APP_ID).build();
    let running: Rc<RefCell<Option<Rc<Avatar>>>> = Rc::new(RefCell::new(None));
    app.connect_activate({
        let failed = failed.clone();
        move |app| {
            // Started a second time while he is already running: that just brings him back if hidden.
            if let Some(running) = running.borrow().as_ref() {
                running.set_hidden(false);
                return;
            }
            match Avatar::start(app, &options) {
                Ok(avatar) => drop(running.replace(Some(avatar))),
                Err(message) => {
                    eprintln!("kiri-avatar: {message}");
                    failed.set(true);
                    app.quit();
                }
            }
        }
    });
    // Our own arguments were handled above; GTK gets none.
    let code = app.run_with_args::<&str>(&[]);
    if failed.get() { ExitCode::from(1) } else { ExitCode::from(code.get()) }
}

/// The command line: `--assets PATH` (else `$KIRI_ASSETS`, else `./assets` or `../assets`),
/// `--clip NAME` to preview one clip, `--head` to start in head mode.
fn arguments(args: Vec<String>) -> Result<Options, String> {
    let usage = "usage: kiri-avatar [--assets PATH] [--clip NAME] [--head] [--chat] [--say TEXT] [--type TEXT]";
    let (mut chosen, mut preview, mut head) = (std::env::var_os("KIRI_ASSETS").map(PathBuf::from), None, false);
    let (mut chat, mut say, mut type_first) = (false, None, None);
    let mut rest = args.into_iter();
    while let Some(flag) = rest.next() {
        match flag.as_str() {
            "--head" => head = true,
            "--chat" => chat = true,
            "--say" => say = Some(rest.next().ok_or(usage)?),
            "--type" => type_first = Some(rest.next().ok_or(usage)?),
            "--assets" => chosen = Some(PathBuf::from(rest.next().ok_or(usage)?)),
            "--clip" => preview = Some(rest.next().ok_or(usage)?),
            _ => return Err(usage.into()),
        }
    }
    Ok(Options { assets: assets_dir(chosen)?, preview, head, chat, say, type_first })
}

fn assets_dir(chosen: Option<PathBuf>) -> Result<PathBuf, String> {
    let candidates = match chosen {
        Some(path) => vec![path],
        None => vec![PathBuf::from("assets"), PathBuf::from("../assets")],
    };
    candidates
        .into_iter()
        .find(|dir| dir.join("sprites/clips.json").is_file())
        .ok_or_else(|| "cannot find assets/sprites/clips.json; pass --assets PATH".to_string())
}

/// Where the avatar keeps what it remembers (head mode and where the head is pinned).
fn memory_file() -> Option<PathBuf> {
    let state = std::env::var_os("XDG_STATE_HOME").map(PathBuf::from).filter(|p| p.is_absolute());
    let state = state.or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".local/state")))?;
    Some(state.join("kiri").join("avatar.json"))
}

// --- pictures ------------------------------------------------------------------------------

/// A sprite strip as plain pixels: premultiplied BGRA, the format the CPU renderer draws as is.
struct Strip {
    clip: Clip,
    pixels: Vec<u8>,
    stride: usize,
}

fn load_strip(sprites: &Path, name: &str) -> Result<Strip, String> {
    let json = std::fs::read_to_string(sprites.join("clips.json")).map_err(|e| format!("cannot read clips.json: {e}"))?;
    let all = clips::parse(&json)?;
    let names = all.iter().map(|c| c.name.as_str()).collect::<Vec<_>>().join(", ");
    let clip = all.into_iter().find(|c| c.name == name).ok_or(format!("clips.json has no clip called {name:?} (it has: {names})"))?;
    let texture = gdk::Texture::from_filename(sprites.join(format!("{}.png", clip.name))).map_err(|e| format!("cannot load {}.png: {e}", clip.name))?;
    if (texture.width(), texture.height()) != clip.sheet_size() {
        return Err(format!("{}.png is {}x{}, but clips.json describes {:?}", clip.name, texture.width(), texture.height(), clip.sheet_size()));
    }
    let (width, height) = clip.sheet_size();
    let stride = width as usize * 4;
    let mut pixels = vec![0u8; stride * height as usize];
    texture.download(&mut pixels, stride);
    Ok(Strip { clip, pixels, stride })
}

fn texture_of(pixels: Vec<u8>, width: i32, height: i32) -> gdk::Texture {
    let format = gdk::MemoryFormat::B8g8r8a8Premultiplied;
    gdk::MemoryTexture::new(width, height, format, &glib::Bytes::from_owned(pixels), width as usize * 4).upcast()
}

fn mark_of(layer: glitch::Layer) -> Mark {
    Mark { x: layer.x, y: layer.y, texture: texture_of(layer.pixels, layer.width, layer.height) }
}

/// Every frame of a clip, cut out of its strip, with the glitch marks lifted and the blink patch made.
fn body_frames(strip: &Strip) -> Result<Vec<Frame>, String> {
    let clip = &strip.clip;
    (0..clip.count)
        .map(|index| {
            let mut frame = clips::frame_pixels(&strip.pixels, strip.stride, clip, index)?;
            let (w, h) = (clip.cell_width as i32, clip.cell_height as i32);
            let marks = match clip.glitch_region {
                Some([x, y, rw, rh]) => glitch::split(&mut frame, w as usize, h as usize, (x, y, rw, rh)),
                None => [None, None],
            };
            // The patch that closes his eyes in this frame (made after the marks are lifted: no colour in it).
            let blink = clip.eye_region.and_then(|[x, y, rw, rh]| face::blink_patch(&frame, w as usize, h as usize, (x, y, rw, rh)));
            Some(Frame { body: texture_of(frame, w, h), marks: marks.map(|m| m.map(mark_of)), blink: blink.map(mark_of), face: None })
        })
        .collect::<Option<Vec<_>>>()
        .ok_or_else(|| "the sprite strip is smaller than clips.json says".to_string())
}

/// Head mode's one picture: his head from the clip's first frame, enlarged, with the glitch marks
/// and the face lifted off so they can move. Returns it with a one-frame "clip" of its size.
fn head_frame(strip: &Strip) -> Result<(Clip, Frame), String> {
    let clip = &strip.clip;
    let region = clip.head_region.map(|[x, y, w, h]| (x, y, w, h)).ok_or("this clip has no headRegion in clips.json, so there is no head mode")?;
    let small = clips::frame_pixels(&strip.pixels, strip.stride, clip, 0).and_then(|frame| head::crop(&frame, clip.cell_width as usize, region));
    let small = small.ok_or("the headRegion does not fit in the frame")?;
    let (mut pixels, w, h) = head::enlarge(&small, region.2 as usize, region.3 as usize, HEAD_SCALE);
    let placed = |r: Option<[i32; 4]>| r.and_then(|[x, y, rw, rh]| head::place((x, y, rw, rh), region, HEAD_SCALE, (w, h)));
    let marks = match placed(clip.glitch_region) {
        Some(area) => glitch::split(&mut pixels, w, h, area),
        None => [None, None],
    };
    let face = placed(clip.face_region).and_then(|area| face::lift_face(&mut pixels, w, h, area, placed(clip.eye_region)));
    let face = face.map(|(open, closed)| Face {
        x: open.x,
        y: open.y,
        open: texture_of(open.pixels, open.width, open.height),
        closed: texture_of(closed.pixels, closed.width, closed.height),
    });
    let one = Clip {
        name: "head".into(), count: 1, fps: 1.0, cell_width: w as u32, cell_height: h as u32, columns: 1, rows: 1, looped: false,
        glitch_region: None, eye_region: None, head_region: None, face_region: None,
    };
    Ok((one, Frame { body: texture_of(pixels, w as i32, h as i32), marks: marks.map(|m| m.map(mark_of)), blink: None, face }))
}

// --- the avatar ------------------------------------------------------------------------------

/// (the pointer, the head's top-left corner) on the whole desktop at the start of a drag.
type DragStart = ((i32, i32), (i32, i32));

/// A monitor: GDK's object for it, its connector name ("DP-2"), and its corner and size on the desktop.
struct Screen {
    monitor: gdk::Monitor,
    name: String,
    area: (i32, i32, i32, i32),
}

fn screens() -> Vec<Screen> {
    let Some(display) = gdk::Display::default() else { return Vec::new() };
    let list = display.monitors();
    (0..list.n_items())
        .filter_map(|i| list.item(i).and_downcast::<gdk::Monitor>())
        .map(|monitor| {
            let g = monitor.geometry();
            Screen { name: monitor.connector().map(|c| c.to_string()).unwrap_or_default(), area: (g.x(), g.y(), g.width(), g.height()), monitor }
        })
        .collect()
}

struct Avatar {
    options: Rc<Options>,
    window: gtk::ApplicationWindow,
    view: SpriteView,
    /// The chat box and the connection to the core. None while a clip is only being previewed.
    chat: Option<Rc<chat::Chat>>,
    /// The part of the window that takes the mouse; everything else lets clicks through.
    click_area: Cell<Option<Rect>>,
    /// How big he is right now (full body or head), known the moment the mode changes: the widget
    /// itself only learns its new size at the next layout.
    size: Cell<(i32, i32)>,
    remembered: RefCell<Remembered>,
    head_mode: Cell<bool>,
    /// The tray icon is there, so hiding him is safe: there is a way to bring him back.
    has_tray: Cell<bool>,
    pointer_timer: RefCell<Option<glib::SourceId>>,
    /// While the head is dragged: where the pointer and the head were when the drag began.
    drag_from: Cell<Option<DragStart>>,
}

impl Avatar {
    fn start(app: &gtk::Application, options: &Rc<Options>) -> Result<Rc<Avatar>, String> {
        if !gtk4_layer_shell::is_supported() {
            return Err("this compositor has no layer-shell support (Hyprland, Sway and others have it)".into());
        }
        let window = gtk::ApplicationWindow::builder().application(app).decorated(false).resizable(false).build();
        window.add_css_class("kiri-avatar");
        let css = gtk::CssProvider::new();
        css.load_from_string("window.kiri-avatar { background: none; }");
        gtk::style_context_add_provider_for_display(&gdk::Display::default().ok_or("no display")?, &css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);

        // Layer shell: the Wayland way to be "part of the desktop" (like a bar or a dock) instead of a
        // normal window. The overlay layer is above every window; anchors and margins say where.
        window.init_layer_shell();
        window.set_namespace(Some("kiri-avatar"));
        window.set_layer(Layer::Overlay);
        window.set_keyboard_mode(KeyboardMode::None); // he never takes the keyboard; only the chat box does

        let remembered = memory_file().and_then(|path| std::fs::read_to_string(path).ok()).map(|json| Remembered::parse(&json)).unwrap_or_default();
        let view = SpriteView::new();
        window.set_child(Some(&view));
        let chat_size = (remembered.chat_width, remembered.chat_height);
        let chat = options.preview.is_none().then(|| chat::Chat::new(app, options.say.clone(), options.type_first.clone(), chat_size));
        let wants_head = options.preview.is_none() && (options.head || remembered.head_mode);
        let starts_hidden = remembered.hidden && options.preview.is_none() && !options.chat && options.say.is_none();
        let avatar = Rc::new(Avatar {
            options: options.clone(),
            window,
            view,
            chat,
            click_area: Cell::new(None),
            size: Cell::new((0, 0)),
            remembered: RefCell::new(remembered),
            head_mode: Cell::new(false),
            has_tray: Cell::new(false),
            pointer_timer: RefCell::new(None),
            drag_from: Cell::new(None),
        });
        avatar.apply_monitor();

        if wants_head {
            // A clip without a head region cannot do head mode: fall back to the full body.
            if let Err(message) = avatar.show_head() {
                eprintln!("kiri-avatar: {message}");
                avatar.show_body()?;
            }
        } else {
            avatar.show_body()?;
        }
        avatar.connect_mouse();
        if let Some(chat) = avatar.chat.as_ref() {
            let weak = Rc::downgrade(&avatar);
            chat.on_body(move |what| {
                if let Some(avatar) = weak.upgrade() {
                    avatar.body_command(what);
                }
            });
        }

        // The input region is the part of the window that receives the mouse. Everything outside it is
        // click-through: the windows underneath get those clicks as if he were not there.
        let weak = Rc::downgrade(&avatar);
        avatar.window.connect_realize(move |window| {
            let (Some(avatar), Some(surface)) = (weak.upgrade(), window.surface()) else { return };
            avatar.apply_click_area();
            let weak = Rc::downgrade(&avatar);
            surface.connect_layout(move |_, _, _| {
                if let Some(avatar) = weak.upgrade() {
                    avatar.apply_click_area(); // GTK may reset it when the size is set
                }
            });
        });

        // His icon in the bar's tray: a click hides him or brings him back.
        if options.preview.is_none() {
            let weak = Rc::downgrade(&avatar);
            let icons = tray_icons(&options.assets.join("sprites"));
            let state = {
                let weak = weak.clone();
                move || {
                    let avatar = weak.upgrade();
                    tray::MenuState {
                        hidden: avatar.as_ref().is_some_and(|a| !a.window.is_visible()),
                        head: avatar.as_ref().is_some_and(|a| a.head_mode.get()),
                        chat_open: avatar.as_ref().and_then(|a| a.chat.as_ref().map(|c| c.is_open())).unwrap_or(false),
                    }
                }
            };
            avatar.has_tray.set(tray::install(app, icons, state, move |click| {
                let Some(avatar) = weak.upgrade() else { return };
                match click {
                    tray::Click::Toggle => avatar.set_hidden(avatar.window.is_visible()),
                    tray::Click::NextMonitor => avatar.next_monitor(),
                    tray::Click::Shape => avatar.body_command(if avatar.head_mode.get() { chat::Body::Whole } else { chat::Body::Head }),
                    tray::Click::Chat => {
                        if !avatar.window.is_visible() {
                            avatar.set_hidden(false); // the chat box belongs next to him
                        }
                        avatar.toggle_chat();
                    }
                }
            }));
        }
        // Hidden last time: stay hidden, but only when the tray icon is there to bring him back.
        if !(starts_hidden && avatar.has_tray.get()) {
            avatar.window.present();
        }
        if options.chat {
            avatar.toggle_chat();
        }
        // The window keeps the avatar alive: it is dropped when the window is destroyed.
        let keep = avatar.clone();
        avatar.window.connect_destroy(move |_| {
            if let Some(timer) = keep.pointer_timer.take() {
                timer.remove();
            }
        });
        Ok(avatar)
    }

    // --- hiding, monitors ------------------------------------------------------------------------

    /// Hide him (the chat box too) or bring him back. Nothing of him is drawn while he is hidden.
    fn set_hidden(self: &Rc<Self>, hidden: bool) {
        if hidden && !self.has_tray.get() {
            if let Some(chat) = self.chat.as_ref() {
                chat.close(); // no tray to come back from: the most he does is close the chat box
            }
            return;
        }
        if hidden {
            if let Some(chat) = self.chat.as_ref() {
                chat.close();
            }
            self.window.set_visible(false);
        } else {
            self.window.present();
        }
        self.remembered.borrow_mut().hidden = hidden;
        self.remember();
    }

    /// Which of the monitors he is on, if that can be told.
    fn screen_index(&self, all: &[Screen]) -> Option<usize> {
        let wanted = self.remembered.borrow().monitor.clone();
        if let Some(found) = wanted.and_then(|name| all.iter().position(|s| s.name == name)) {
            return Some(found);
        }
        let surface = self.window.surface()?;
        let here = gdk::Display::default()?.monitor_at_surface(&surface)?;
        all.iter().position(|s| s.monitor == here)
    }

    /// The monitor he is on: its corner on the whole desktop and its size.
    fn monitor(&self) -> Option<(i32, i32, i32, i32)> {
        let all = screens();
        self.screen_index(&all).map(|i| all[i].area)
    }

    /// Put his window (and the chat box) on the remembered monitor, if it is connected.
    fn apply_monitor(&self) {
        let all = screens();
        let wanted = self.remembered.borrow().monitor.clone();
        let Some(screen) = wanted.and_then(|name| all.iter().find(|s| s.name == name)) else { return };
        self.window.set_monitor(Some(&screen.monitor));
        if let Some(chat) = self.chat.as_ref() {
            chat.window().set_monitor(Some(&screen.monitor));
        }
    }

    fn move_to_screen(&self, screen: &Screen) {
        self.remembered.borrow_mut().monitor = Some(screen.name.clone());
        self.apply_monitor();
    }

    /// Move him to the next monitor (with one monitor, nothing changes).
    fn next_monitor(self: &Rc<Self>) {
        let all = screens();
        let Some(next) = head::next_monitor(self.screen_index(&all), all.len()) else { return };
        self.drag_from.set(None);
        self.move_to_screen(&all[next]);
        if self.head_mode.get() {
            self.place_head(self.head_position(), self.size.get()); // the same spot, kept on the new screen
        }
        self.place_chat();
        self.remember();
    }

    /// Something typed in the chat box (or done to it) that concerns his body.
    fn body_command(self: &Rc<Self>, what: chat::Body) {
        let switched = match what {
            chat::Body::Hide => return self.set_hidden(true),
            chat::Body::NextMonitor => return self.next_monitor(),
            chat::Body::Resized(width, height) => {
                let mut remembered = self.remembered.borrow_mut();
                (remembered.chat_width, remembered.chat_height) = (width, height);
                Ok(())
            }
            chat::Body::Head if !self.head_mode.get() => self.show_head(),
            chat::Body::Whole if self.head_mode.get() => self.show_body(),
            chat::Body::Head | chat::Body::Whole => Ok(()),
        };
        match switched {
            Ok(()) => self.remember(),
            Err(message) => eprintln!("kiri-avatar: {message}"),
        }
    }

    // --- the chat box ------------------------------------------------------------------------------

    /// Put the chat box next to him: beside the full body, under (or above) the head.
    fn place_chat(&self) {
        let Some(chat) = self.chat.as_ref() else { return };
        let (own_width, own_height) = self.size.get();
        if !self.head_mode.get() {
            chat.place(chat::Place::Corner { right: MARGIN + own_width + 8, bottom: MARGIN });
            return;
        }
        let (x, y) = self.head_position();
        let (width, height) = self.monitor().map_or((1920, 1080), |(_, _, w, h)| (w, h));
        let left = x.min(width - chat.width() - 24).max(0);
        if y > height / 2 {
            chat.place(chat::Place::Above { left, bottom: height - y + 8 });
        } else {
            chat.place(chat::Place::Below { left, top: y + own_height + 8 });
        }
    }

    fn toggle_chat(&self) {
        if let Some(chat) = self.chat.as_ref() {
            self.place_chat();
            chat.toggle();
        }
    }

    // --- his two shapes ------------------------------------------------------------------------------

    fn apply_click_area(&self) {
        let Some(surface) = self.window.surface() else { return };
        let region = match self.click_area.get() {
            Some((x, y, w, h)) => cairo::Region::create_rectangle(&cairo::RectangleInt::new(x, y, w, h)),
            None => cairo::Region::create(),
        };
        surface.set_input_region(Some(&region));
    }

    fn anchor(&self, corner: [(Edge, bool, i32); 4]) {
        for (edge, on, margin) in corner {
            self.window.set_anchor(edge, on);
            self.window.set_margin(edge, margin);
        }
    }

    /// Full body, standing in the bottom-right corner.
    fn show_body(self: &Rc<Self>) -> Result<(), String> {
        let name = self.options.preview.as_deref().unwrap_or("idle");
        let strip = load_strip(&self.options.assets.join("sprites"), name)?;
        let frames = body_frames(&strip)?;
        self.click_area.set(clips::opaque_bounds(&strip.pixels, strip.stride, &strip.clip, ALPHA_THRESHOLD));
        if let Some(timer) = self.pointer_timer.take() {
            timer.remove();
        }
        self.head_mode.set(false);
        self.size.set((strip.clip.cell_width as i32, strip.clip.cell_height as i32));
        self.window.set_exclusive_zone(0); // he stands on top of a dock or bar at that edge, not behind it
        self.anchor([(Edge::Top, false, 0), (Edge::Left, false, 0), (Edge::Bottom, true, MARGIN), (Edge::Right, true, MARGIN)]);
        self.window.set_default_size(self.size.get().0, self.size.get().1);
        // A previewed clip just loops; idle stands still between plays.
        self.view.play(strip.clip, frames, self.options.preview.is_none().then_some(IDLE_REST_MS));
        self.apply_click_area();
        self.place_chat();
        Ok(())
    }

    /// Only his head, where the user pinned it, looking at the pointer.
    fn show_head(self: &Rc<Self>) -> Result<(), String> {
        let strip = load_strip(&self.options.assets.join("sprites"), "idle")?;
        let (clip, frame) = head_frame(&strip)?;
        let size = (clip.cell_width as i32, clip.cell_height as i32);
        self.click_area.set(Some((0, 0, size.0, size.1)));
        self.head_mode.set(true);
        self.size.set(size);
        // -1: bars and docks do not push him around, so his margins are his real place on the monitor.
        self.window.set_exclusive_zone(-1);
        self.place_head(self.head_position(), size);
        self.window.set_default_size(size.0, size.1);
        self.view.play(clip, vec![frame], None);
        self.apply_click_area();
        self.place_chat();

        if self.pointer_timer.borrow().is_none() {
            let weak = Rc::downgrade(self);
            let timer = glib::timeout_add_local(Duration::from_millis(POINTER_POLL_MS), move || {
                let Some(avatar) = weak.upgrade() else { return glib::ControlFlow::Break };
                avatar.look_at_pointer();
                glib::ControlFlow::Continue
            });
            self.pointer_timer.replace(Some(timer));
        }
        Ok(())
    }

    fn head_position(&self) -> (i32, i32) {
        let remembered = self.remembered.borrow();
        (remembered.head_x, remembered.head_y)
    }

    /// Put the head's top-left corner at `position` on its monitor (kept fully on screen).
    fn place_head(&self, position: (i32, i32), size: (i32, i32)) -> (i32, i32) {
        let position = match self.monitor() {
            Some((_, _, width, height)) => head::keep_on_screen(position, size, (width, height)),
            None => (position.0.max(0), position.1.max(0)), // not on screen yet: checked again on the first drag
        };
        self.anchor([(Edge::Bottom, false, 0), (Edge::Right, false, 0), (Edge::Top, true, position.1), (Edge::Left, true, position.0)]);
        let mut remembered = self.remembered.borrow_mut();
        (remembered.head_x, remembered.head_y) = position;
        position
    }

    fn look_at_pointer(&self) {
        if !self.head_mode.get() || !self.view.is_mapped() || self.drag_from.get().is_some() {
            return;
        }
        let (Some(pointer), Some((monitor_x, monitor_y, _, _))) = (hypr::cursor(), self.monitor()) else { return };
        let ((x, y), (width, height)) = (self.head_position(), self.size.get());
        let centre = (monitor_x + x + width / 2, monitor_y + y + height / 2);
        self.view.set_look(head::look((pointer.0 - centre.0) as f64, (pointer.1 - centre.1) as f64, LOOK_REACH));
    }

    fn remember(&self) {
        let json = {
            let mut remembered = self.remembered.borrow_mut();
            remembered.head_mode = self.head_mode.get();
            remembered.to_json()
        };
        let Some(path) = memory_file() else { return };
        // His own small state file; if it cannot be written he simply starts in the default place next time.
        if let Some(folder) = path.parent() {
            let _ = std::fs::create_dir_all(folder);
        }
        let _ = std::fs::write(path, json);
    }

    fn connect_mouse(self: &Rc<Self>) {
        // Right click: switch between the full body and the head.
        let switch = gtk::GestureClick::new();
        switch.set_button(gdk::BUTTON_SECONDARY);
        let weak = Rc::downgrade(self);
        switch.connect_pressed(move |_, _, _, _| {
            let Some(avatar) = weak.upgrade() else { return };
            if avatar.options.preview.is_none() {
                avatar.body_command(if avatar.head_mode.get() { chat::Body::Whole } else { chat::Body::Head });
            }
        });
        self.view.add_controller(switch);

        // Dragging the head. The window moves under the pointer while it is dragged, so distances
        // reported relative to the window are useless; the pointer's place on the desktop is asked
        // instead. Released over another monitor, he moves over to it.
        let drag = gtk::GestureDrag::new();
        drag.set_button(gdk::BUTTON_PRIMARY);
        let weak = Rc::downgrade(self);
        drag.connect_drag_begin(move |_, _, _| {
            let Some(avatar) = weak.upgrade() else { return };
            if avatar.head_mode.get() {
                let ((x, y), origin) = (avatar.head_position(), avatar.monitor().map_or((0, 0), |(mx, my, _, _)| (mx, my)));
                avatar.drag_from.set(hypr::cursor().map(|pointer| (pointer, (origin.0 + x, origin.1 + y))));
                avatar.view.set_look((0, 0));
            }
        });
        let weak = Rc::downgrade(self);
        drag.connect_drag_update(move |_, _, _| {
            let Some(avatar) = weak.upgrade() else { return };
            let (Some((from_pointer, from_head)), Some(pointer)) = (avatar.drag_from.get(), hypr::cursor()) else { return };
            // While the button is held he stays on his monitor and stops at its edge. Moving a window
            // to another monitor makes the compositor take it away and give it back, and doing that
            // in the middle of a drag leaves it gone for good; the hop happens on release instead.
            let (origin_x, origin_y) = avatar.monitor().map_or((0, 0), |(mx, my, _, _)| (mx, my));
            let wanted = (from_head.0 + pointer.0 - from_pointer.0 - origin_x, from_head.1 + pointer.1 - from_pointer.1 - origin_y);
            avatar.place_head(wanted, avatar.size.get());
            avatar.place_chat(); // an open chat box comes along
        });
        let finish = |avatar: &Rc<Avatar>, click: bool| {
            let Some((_, from_head)) = avatar.drag_from.take() else {
                if click {
                    avatar.toggle_chat(); // the full body cannot be dragged: a click opens or closes the chat box
                }
                return;
            };
            let origin = avatar.monitor().map_or((0, 0), |(mx, my, _, _)| (mx, my));
            let (x, y) = avatar.head_position();
            let moved = (origin.0 + x, origin.1 + y) != from_head;
            // Released over another monitor: he goes there, to where the pointer is. Done from the
            // event loop, once the drag is completely over.
            let all = screens();
            let areas: Vec<_> = all.iter().map(|s| s.area).collect();
            let target = hypr::cursor().and_then(|pointer| head::monitor_at(pointer, &areas).map(|i| (i, pointer)));
            if let Some((index, pointer)) = target.filter(|&(i, _)| moved && Some(i) != avatar.screen_index(&all)) {
                let (name, area, avatar) = (all[index].name.clone(), areas[index], avatar.clone());
                glib::idle_add_local_once(move || {
                    let Some(screen) = screens().into_iter().find(|s| s.name == name) else { return };
                    avatar.move_to_screen(&screen);
                    let (width, height) = avatar.size.get();
                    avatar.place_head((pointer.0 - area.0 - width / 2, pointer.1 - area.1 - height / 2), (width, height));
                    avatar.place_chat();
                    avatar.remember();
                });
            } else if moved {
                avatar.remember(); // pinned: this is where he is next time too
            } else if click {
                avatar.toggle_chat();
            }
        };
        let weak = Rc::downgrade(self);
        drag.connect_drag_end(move |_, dx, dy| {
            if let Some(avatar) = weak.upgrade() {
                finish(&avatar, dx.abs() < 4.0 && dy.abs() < 4.0);
            }
        });
        // A drag can also be cancelled (the compositor takes the pointer away): he stays where he got to.
        let weak = Rc::downgrade(self);
        drag.connect_cancel(move |_, _| {
            if let Some(avatar) = weak.upgrade() {
                finish(&avatar, false);
            }
        });
        self.view.add_controller(drag);
    }
}

/// His head as tray icons (two sizes, for ordinary and dense screens). Empty when it cannot be made.
fn tray_icons(sprites: &Path) -> Vec<tray::Icon> {
    let Ok(strip) = load_strip(sprites, "idle") else { return Vec::new() };
    let clip = &strip.clip;
    let Some(frame) = clips::frame_pixels(&strip.pixels, strip.stride, clip, 0) else { return Vec::new() };
    let whole = (0, 0, clip.cell_width as i32, clip.cell_height as i32);
    let region = clip.head_region.map_or(whole, |[x, y, w, h]| (x, y, w, h));
    let Some(head) = head::crop(&frame, clip.cell_width as usize, region) else { return Vec::new() };
    [24usize, 48].into_iter().map(|size| (size as i32, size as i32, head::tray_icon(&head, region.2 as usize, region.3 as usize, size))).collect()
}
