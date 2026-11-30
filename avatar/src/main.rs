//! Mr. Kiri's body on the desktop.
//!
//! A transparent window on the compositor's overlay layer. It shows things only; it never acts
//! on the system (all of that lives in the core).
//!
//! - Full body: he stands in a screen corner, sways now and then, blinks, his glitch marks twitch.
//! - Head mode: only his head (the TV), a little bigger. Drag it anywhere and it stays there; his
//!   face looks toward the mouse pointer. A right click on him switches between the two.
//! - A left click opens and closes the chat box (`chat.rs`), which talks to the core.
//! - He has a life of his own (`world.rs`): he stands on windows that open, wanders now and then
//!   (on foot for a short level stretch, by glitch teleport otherwise), naps when nobody is there,
//!   and gets out of the way of a fullscreen window.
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
//! cargo run --release -- --nap-after 120   # nap after two minutes without a sign of the user (default: 5 minutes)
//! cargo run --release -- --wander-every 60 # wander every one to two minutes (default: every 4 to 9 minutes)
//! ```

mod bubble;
mod chat;
mod clips;
mod face;
mod glitch;
mod head;
mod hypr;
mod panel;
mod page_view;
mod pages;
mod picker;
mod protocol;
mod sprite;
mod text;
mod tray;
mod world;

use std::cell::{Cell, RefCell};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::rc::Rc;
use std::time::{Duration, Instant};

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
/// A window that just opened is looked at this long after Hyprland announced it (ms): by then it
/// has its place and size.
const SETTLE_MS: u64 = 400;
/// While he stands on a window, its place is checked this often (ms): dragging or resizing a window
/// is not announced by Hyprland.
const WATCH_MS: u64 = 700;
/// He does not move by himself again within this long of his last move (ms).
const COOLDOWN_MS: u128 = 1500;
/// He wanders to another place after a random time in this range (ms), when he may.
const WANDER_MS: (u32, u32) = (4 * 60_000, 9 * 60_000);
/// The most moves he makes by himself in an hour.
const MOVES_PER_HOUR: usize = 8;
/// With no sign of the user for this long (ms), he takes a nap.
const NAP_AFTER_MS: u64 = 5 * 60_000;
/// How often he looks whether the user is there (ms): one tiny question to Hyprland about the pointer.
const PRESENCE_MS: u64 = 1000;
/// Walking: pixels per second, and how often his window is moved along (ms).
const WALK_SPEED: f64 = 150.0;
const WALK_TICK_MS: u64 = 33;
/// Without contact for this long (ms) he asks for attention.
const ATTENTION_AFTER_MS: u64 = 40 * 60_000;
/// Put somewhere by the user, he stays there this long before wandering again.
const PINNED_FOR: Duration = Duration::from_secs(20 * 60);
/// After being noticed (a bid answered), he looks pleased this long.
const PLEASED_FOR: Duration = Duration::from_secs(5);
/// A screen-area picker is taken to be closed after this long, even if its closing was not seen.
const PICKER_AT_MOST: Duration = Duration::from_secs(90);
/// He keeps the expression of an answer this long.
const FACE_FOR: Duration = Duration::from_secs(8);
/// An answer at least this long (characters) gets hand gestures.
const LONG_ANSWER: usize = 240;
/// The animations kept in memory for good: the two he rests in. The others are loaded when they
/// play and let go afterwards (each is 3 to 7 MB of pictures).
const KEPT_ART: [&str; 2] = ["idle", "sit"];
/// Dragged at least this far (pixels), he is being carried; less is a click.
const CARRY_AFTER: i32 = 6;
/// Woken, he sleeps this much longer before his screen comes back up (ms).
const WAKE_MS: u64 = 2500;
/// After the last thing between him and the user, his tie stays lit this long.
const BUSY_FOR: Duration = Duration::from_secs(20);
/// After something went wrong, he looks annoyed this long.
const TROUBLE_FOR: Duration = Duration::from_secs(6);
/// A window that moved less than this many pixels takes him along without a teleport.
const CARRY_PIXELS: i32 = 120;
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
    /// Open the full panel on this page at start (for looking at it).
    page: Option<String>,
    /// With no sign of the user for this long (ms), he takes a nap.
    nap_after_ms: u64,
    /// He wanders after a random time in this range (ms).
    wander_ms: (u32, u32),
    /// Without contact for this long (ms), he asks for attention.
    attention_ms: u64,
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
    let usage = "usage: kiri-avatar [--assets PATH] [--clip NAME] [--head] [--chat] [--say TEXT] [--type TEXT] [--nap-after SECONDS] [--wander-every SECONDS] [--attention-after SECONDS]";
    let (mut chosen, mut preview, mut head) = (std::env::var_os("KIRI_ASSETS").map(PathBuf::from), None, false);
    let (mut chat, mut say, mut type_first) = (false, None, None);
    let (mut nap_after_ms, mut wander_ms, mut attention_ms) = (NAP_AFTER_MS, WANDER_MS, ATTENTION_AFTER_MS);
    let mut page = None;
    let seconds = |text: Option<String>| text.and_then(|t| t.parse::<u32>().ok()).filter(|s| (1..=86_400).contains(s)).ok_or(usage);
    let mut rest = args.into_iter();
    while let Some(flag) = rest.next() {
        match flag.as_str() {
            "--head" => head = true,
            "--chat" => chat = true,
            "--say" => say = Some(rest.next().ok_or(usage)?),
            "--type" => type_first = Some(rest.next().ok_or(usage)?),
            "--page" => page = Some(rest.next().ok_or(usage)?),
            "--nap-after" => nap_after_ms = seconds(rest.next())? as u64 * 1000,
            "--attention-after" => attention_ms = seconds(rest.next())? as u64 * 1000,
            "--wander-every" => {
                let least = seconds(rest.next())? * 1000;
                wander_ms = (least, least * 2); // between that long and twice that long
            }
            "--assets" => chosen = Some(PathBuf::from(rest.next().ok_or(usage)?)),
            "--clip" => preview = Some(rest.next().ok_or(usage)?),
            _ => return Err(usage.into()),
        }
    }
    Ok(Options { assets: assets_dir(chosen)?, preview, head, chat, say, type_first, page, nap_after_ms, wander_ms, attention_ms })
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

/// Hand memory that was freed back to the system. Loading an animation takes three copies of its
/// pictures for a moment (the file, the strip, the frames); without this the two spare ones would
/// stay with the process for good.
fn give_back_memory() {
    #[cfg(all(target_os = "linux", target_env = "gnu"))]
    {
        unsafe extern "C" {
            fn malloc_trim(pad: usize) -> i32;
        }
        // SAFETY: a plain C library call with no pointers; it only releases free heap pages.
        unsafe {
            malloc_trim(0);
        }
    }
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
            if clip.blank {
                // An empty screen and a dark tie: find them; what goes on them is drawn later, by code.
                let head = clip.head_region.map_or((0, 0, w, h / 3), |[x, y, rw, rh]| (x, y, rw, rh));
                let screen = face::screen_box(&frame, w as usize, h as usize, head);
                // The tie: where the clip says, else under the screen found in this frame.
                let tie_at = clip.tie_region.map(|[x, y, rw, rh]| (x, y, rw, rh)).or(screen.map(|s| face::tie_below(s, w as usize, h as usize)));
                let tie = tie_at.and_then(|at| face::tie_light(&frame, w as usize, h as usize, at)).map(mark_of);
                return Some(Frame { body: texture_of(frame, w, h), marks: [None, None], blink: None, face: None, screen, tie });
            }
            let marks = match clip.glitch_region {
                Some([x, y, rw, rh]) => glitch::split(&mut frame, w as usize, h as usize, (x, y, rw, rh)),
                None => [None, None],
            };
            // The patch that closes his eyes in this frame (made after the marks are lifted: no colour in it).
            let blink = clip.eye_region.and_then(|[x, y, rw, rh]| face::blink_patch(&frame, w as usize, h as usize, (x, y, rw, rh)));
            Some(Frame { body: texture_of(frame, w, h), marks: marks.map(|m| m.map(mark_of)), blink: blink.map(mark_of), face: None, screen: None, tie: None })
        })
        .collect::<Option<Vec<_>>>()
        .ok_or_else(|| "the sprite strip is smaller than clips.json says".to_string())
}

/// Head mode's one picture: his head from the clip's first frame, enlarged, with the glitch marks
/// and the face lifted off so they can move. Returns it with a one-frame "clip" of its size.
fn head_frame(strip: &Strip) -> Result<(Clip, Frame, Option<Rect>), String> {
    let clip = &strip.clip;
    let region = clip.head_region.map(|[x, y, w, h]| (x, y, w, h)).ok_or("this clip has no headRegion in clips.json, so there is no head mode")?;
    let small = clips::frame_pixels(&strip.pixels, strip.stride, clip, 0).and_then(|frame| head::crop(&frame, clip.cell_width as usize, region));
    let small = small.ok_or("the headRegion does not fit in the frame")?;
    let (mut pixels, w, h) = head::enlarge(&small, region.2 as usize, region.3 as usize, HEAD_SCALE);
    let one = Clip {
        name: "head".into(), count: 1, fps: 1.0, cell_width: w as u32, cell_height: h as u32, columns: 1, rows: 1, looped: false,
        glitch_region: None, eye_region: None, head_region: None, face_region: None, blank: clip.blank, tie_region: None, seat_pivot_y: None,
    };
    if clip.blank {
        // An empty screen: nothing to lift off it. Find it; his face is drawn on it by code.
        let screen = face::screen_box(&pixels, w, h, (0, 0, w as i32, h as i32));
        return Ok((one, Frame { body: texture_of(pixels, w as i32, h as i32), marks: [None, None], blink: None, face: None, screen, tie: None }, screen));
    }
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
    let screen = placed(clip.face_region);
    Ok((one, Frame { body: texture_of(pixels, w as i32, h as i32), marks: marks.map(|m| m.map(mark_of)), blink: None, face, screen: None, tie: None }, screen))
}

/// Head mode's picture when his head has a clip of its own (`head`, drawn blank): its first frame
/// as it is, the screen found in it, and the part of it that takes the mouse (the head itself;
/// the room beside it is for the glitch marks).
fn own_head(strip: &Strip) -> Option<(Clip, Frame, Option<Rect>, Rect)> {
    let clip = &strip.clip;
    let (w, h) = (clip.cell_width as i32, clip.cell_height as i32);
    let pixels = clips::frame_pixels(&strip.pixels, strip.stride, clip, 0)?;
    let screen = face::screen_box(&pixels, w as usize, h as usize, (0, 0, w, h))?;
    let area = clips::opaque_bounds(&strip.pixels, strip.stride, clip, ALPHA_THRESHOLD).unwrap_or((0, 0, w, h));
    let one = Clip { count: 1, columns: 1, rows: 1, looped: false, ..clip.clone() };
    Some((one, Frame { body: texture_of(pixels, w, h), marks: [None, None], blink: None, face: None, screen: Some(screen), tie: None }, Some(screen), area))
}

// --- the avatar ------------------------------------------------------------------------------

/// One animation, ready to play: loaded and cut up once, then kept (copying it copies no pixels).
#[derive(Clone)]
struct Art {
    clip: Clip,
    frames: Vec<Frame>,
    /// The visible figure inside a frame.
    figure: Option<Rect>,
}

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
    /// His speech bubble (notices and spoken exchanges while the chat box is closed).
    bubble: Option<Rc<bubble::Bubble>>,
    /// Something to say once he has arrived where he is going.
    to_say: RefCell<Option<bubble::Say>>,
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
    /// He is inside the full panel: his picture is on its stage, and nothing moves him about.
    in_studio: Cell<bool>,
    /// His full body's measurements, once its picture is loaded.
    body: Cell<Option<world::Body>>,
    /// Where his full body is: on a window, or on a monitor's floor. None when Hyprland cannot
    /// be asked (then he simply stands in the bottom-right corner).
    spot: RefCell<Option<world::Spot>>,
    /// Windows he was sent away from ("not here"): he does not go back to them.
    unwanted: RefCell<Vec<String>>,
    /// In the middle of a teleport.
    moving: Cell<bool>,
    last_move: Cell<Option<Instant>>,
    watch_timer: RefCell<Option<glib::SourceId>>,
    check_queued: Cell<bool>,
    /// The animations loaded so far, by name.
    art: RefCell<Vec<(String, Art)>>,
    /// His TV screen inside his picture as it is now (dimmed while he naps).
    screen: Cell<Option<Rect>>,
    /// Is the user there? (the pointer moving, things happening on the desktop)
    presence: RefCell<world::Presence>,
    started: Instant,
    asleep: Cell<bool>,
    /// Out of the way because a fullscreen window is on his monitor (not the same as hidden by the user).
    tucked: Cell<bool>,
    /// When he last moved by himself, for the hourly limit.
    moves: RefCell<Vec<Instant>>,
    walk_timer: RefCell<Option<glib::SourceId>>,
    /// Waking up: he stays asleep a moment longer, so the user sees that he was.
    waking: Cell<bool>,
    /// What he is doing, as the chat box reports it; it decides his face and his tie.
    mood: Cell<chat::Mood>,
    /// Until when he counts as busy with the user (tie lit) after the last thing that happened.
    active_until: Cell<Option<Instant>>,
    trouble_until: Cell<Option<Instant>>,
    /// The size of his empty screen right now, when his picture has one.
    screen_size: Cell<Option<(i32, i32)>>,
    /// Faces already scaled for a screen size, by name.
    faces: RefCell<Vec<FaceKey>>,
    /// His wish for company (see `world::Attention`).
    attention: RefCell<world::Attention>,
    pleased_until: Cell<Option<Instant>>,
    /// Put somewhere by the user: he does not wander off before then.
    pinned_until: Cell<Option<Instant>>,
    /// While the full body is dragged: where his picture's corner is on the monitor right now.
    drag_at: Cell<(i32, i32)>,
    /// In the user's hand right now (dragged far enough to count).
    held: Cell<bool>,
    /// Coding agents elsewhere on this PC: (how many are working, how many wait for the user).
    code: Cell<(u32, u32)>,
    /// The expression that came with his last answer, and until when he keeps it.
    said_with: Cell<Option<(&'static str, Instant)>>,
    /// Counts the one-shot animations started: one that was overtaken knows it and does nothing more.
    scene: Cell<u32>,
    /// A one-shot animation is playing; when it ends he settles by himself.
    acting: Cell<bool>,
    /// Wave once he has arrived (a teleport is under way).
    wave_on_arrival: Cell<bool>,
    /// How many screen-area pickers are open (one per monitor), and when the last one opened:
    /// while there are any, every click goes through him.
    pickers: Cell<(u32, Option<Instant>)>,
}

type FaceKey = ((String, (i32, i32)), sprite::Expression);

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
        let bubble = options.preview.is_none().then(|| bubble::Bubble::new(app));
        if let (Some(bubble), Some(chat)) = (bubble.as_ref(), chat.as_ref()) {
            let weak = Rc::downgrade(chat);
            bubble.on_answer(move |id, approved| {
                if let Some(chat) = weak.upgrade() {
                    chat.answer_from_bubble(id, approved);
                }
            });
        }
        let wants_head = options.preview.is_none() && (options.head || remembered.head_mode);
        let starts_hidden = remembered.hidden && options.preview.is_none() && !options.chat && options.say.is_none();
        let avatar = Rc::new(Avatar {
            options: options.clone(),
            window,
            view,
            chat,
            bubble,
            to_say: RefCell::new(None),
            click_area: Cell::new(None),
            size: Cell::new((0, 0)),
            remembered: RefCell::new(remembered),
            head_mode: Cell::new(false),
            has_tray: Cell::new(false),
            pointer_timer: RefCell::new(None),
            drag_from: Cell::new(None),
            in_studio: Cell::new(false),
            body: Cell::new(None),
            spot: RefCell::new(None),
            unwanted: RefCell::new(Vec::new()),
            moving: Cell::new(false),
            last_move: Cell::new(None),
            watch_timer: RefCell::new(None),
            check_queued: Cell::new(false),
            art: RefCell::new(Vec::new()),
            screen: Cell::new(None),
            presence: RefCell::new(world::Presence::default()),
            started: Instant::now(),
            asleep: Cell::new(false),
            tucked: Cell::new(false),
            moves: RefCell::new(Vec::new()),
            walk_timer: RefCell::new(None),
            waking: Cell::new(false),
            mood: Cell::new(chat::Mood::NoSignal),
            active_until: Cell::new(None),
            trouble_until: Cell::new(None),
            screen_size: Cell::new(None),
            faces: RefCell::new(Vec::new()),
            attention: RefCell::new(world::Attention::default()),
            pleased_until: Cell::new(None),
            pinned_until: Cell::new(None),
            drag_at: Cell::new((0, 0)),
            held: Cell::new(false),
            said_with: Cell::new(None),
            code: Cell::new((0, 0)),
            scene: Cell::new(0),
            acting: Cell::new(false),
            wave_on_arrival: Cell::new(false),
            pickers: Cell::new((0, None)),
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
            let weak_too = Rc::downgrade(&avatar);
            chat.on_behaviour(move || {
                let Some(avatar) = weak_too.upgrade() else { return (false, false, (0, 0, 0)) };
                let options = &avatar.options;
                (avatar.remembered.borrow().quiet, avatar.head_mode.get(), (options.nap_after_ms / 1000, u64::from(options.wander_ms.0) / 1000, options.attention_ms / 1000))
            });
            if let Some(page) = avatar.options.page.clone() {
                // For looking at a page without a key press: the full panel opens on it.
                let chat = chat.clone();
                glib::timeout_add_local_once(Duration::from_millis(1500), move || {
                    chat.request(panel::Request::Open);
                    if let Some(tab) = pages::Tab::ALL.into_iter().find(|tab| tab.name() == page) {
                        chat.show_tab(tab);
                    }
                });
            }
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

        // What happens on the desktop: a window opens, a workspace changes (see `world.rs`).
        if options.preview.is_none() {
            let weak = Rc::downgrade(&avatar);
            hypr::listen(move |event, by_the_user| {
                let Some(avatar) = weak.upgrade() else { return };
                if by_the_user {
                    avatar.sign_of_life(); // someone is using the desktop
                }
                if let Some(event) = event {
                    avatar.desktop_changed(event);
                }
            });
            // A life of his own: wandering now and then, napping when nobody is there.
            avatar.schedule_wander();
            let weak = Rc::downgrade(&avatar);
            glib::timeout_add_local(Duration::from_millis(PRESENCE_MS), move || {
                let Some(avatar) = weak.upgrade() else { return glib::ControlFlow::Break };
                avatar.look_for_the_user();
                glib::ControlFlow::Continue
            });
        }

        // His icon in the bar's tray: a click hides him or brings him back.
        if options.preview.is_none() {
            let weak = Rc::downgrade(&avatar);
            let icons = tray_icons(&options.assets.join("sprites"));
            let state = {
                let weak = weak.clone();
                move || {
                    let avatar = weak.upgrade();
                    tray::MenuState {
                        hidden: avatar.as_ref().is_some_and(|a| !a.shown()),
                        head: avatar.as_ref().is_some_and(|a| a.head_mode.get()),
                        chat_open: avatar.as_ref().and_then(|a| a.chat.as_ref().map(|c| c.is_open())).unwrap_or(false),
                        quiet: avatar.as_ref().is_some_and(|a| a.remembered.borrow().quiet),
                    }
                }
            };
            avatar.has_tray.set(tray::install(app, icons, state, move |click| {
                let Some(avatar) = weak.upgrade() else { return };
                match click {
                    tray::Click::Toggle => avatar.set_hidden(avatar.shown()),
                    tray::Click::NextMonitor => avatar.next_monitor(),
                    tray::Click::Away => avatar.send_away(),
                    tray::Click::Quiet => avatar.body_command(chat::Body::Quiet),
                    tray::Click::Shape => avatar.body_command(if avatar.head_mode.get() { chat::Body::Whole } else { chat::Body::Head }),
                    tray::Click::Chat => {
                        if !avatar.shown() {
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
            avatar.greet(); // hello
        }
        if options.chat {
            avatar.toggle_chat();
        }
        // The window keeps the avatar alive: it is dropped when the window is destroyed.
        let keep = avatar.clone();
        avatar.window.connect_destroy(move |_| {
            for timer in [keep.pointer_timer.take(), keep.watch_timer.take(), keep.walk_timer.take()].into_iter().flatten() {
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
        } else if self.in_studio.get() {
            // He is in the panel, seen there: his own (empty) window stays away.
        } else {
            self.tucked.set(false); // asked for by name: he comes even over a fullscreen window
            self.window.present();
            self.greet();
            self.queue_check(); // the desktop may have changed while he was away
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
        if let Some(bubble) = self.bubble.as_ref() {
            bubble.window().set_monitor(Some(&screen.monitor));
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
        if !self.head_mode.get() {
            // The full body goes to that monitor's floor, with a teleport.
            let floor = hypr::monitors().into_iter().find(|m| m.name == all[next].name).zip(self.body.get()).map(|(m, body)| world::floor(&m, body, MARGIN));
            if let Some(floor) = floor {
                return self.teleport(floor);
            }
        }
        self.move_to_screen(&all[next]);
        if self.head_mode.get() {
            self.place_head(self.head_position(), self.size.get()); // the same spot, kept on the new screen
        }
        self.place_chat();
        self.remember();
    }

    // --- living on the desktop (the full body) ------------------------------------------------------

    /// The floor of the monitor he is on (or, failing that, of any monitor).
    fn home(&self) -> Option<world::Spot> {
        let (monitors, body) = (hypr::monitors(), self.body.get()?);
        let (wanted, put_at) = (self.remembered.borrow().monitor.clone(), self.remembered.borrow().body_x);
        let monitor = monitors.iter().find(|m| Some(&m.name) == wanted.as_ref()).or(monitors.first())?;
        let corner = world::floor(monitor, body, MARGIN);
        // Where the user last put him along the floor, if they did.
        Some(match put_at {
            Some(x) => world::Spot { x: x.clamp(0, (monitor.area.2 - body.size.0).max(0)), ..corner },
            None => corner,
        })
    }

    /// Put his full body at a spot: on its monitor, at its place. No effect, no questions.
    fn place_body(self: &Rc<Self>, spot: &world::Spot) {
        let on_window = spot.on.is_some();
        self.spot.replace(Some(spot.clone()));
        if self.head_mode.get() {
            return; // the head is pinned by the user; the body's place is only kept for later
        }
        let elsewhere = self.remembered.borrow().monitor.as_deref() != Some(spot.monitor.as_str());
        if let Some(screen) = screens().into_iter().find(|s| elsewhere && s.name == spot.monitor) {
            self.move_to_screen(&screen);
        }
        // -1: bars and docks do not push him around, so his margins are his real place on the monitor.
        self.window.set_exclusive_zone(-1);
        self.anchor([(Edge::Bottom, false, 0), (Edge::Right, false, 0), (Edge::Top, true, self.top_of(spot)), (Edge::Left, true, spot.x.max(0))]);
        self.place_chat();

        // On a window: keep an eye on it. On the floor: nothing to watch, nothing runs.
        if on_window && self.watch_timer.borrow().is_none() {
            let weak = Rc::downgrade(self);
            let timer = glib::timeout_add_local(Duration::from_millis(WATCH_MS), move || {
                let Some(avatar) = weak.upgrade() else { return glib::ControlFlow::Break };
                avatar.check_standing();
                glib::ControlFlow::Continue
            });
            self.watch_timer.replace(Some(timer));
        } else if !on_window && let Some(timer) = self.watch_timer.take() {
            timer.remove();
        }
    }

    /// Go to a spot the way he travels: vanish in a big glitch, reappear there.
    fn teleport(self: &Rc<Self>, to: world::Spot) {
        if self.in_studio.get() {
            return; // in the full panel he stays where he is, whoever calls
        }
        self.last_move.set(Some(Instant::now()));
        if let Some(timer) = self.walk_timer.take() {
            timer.remove(); // a walk under way is cut short
            self.view.set_mirrored(false);
            self.settle();
        }
        if self.head_mode.get() || !self.window.is_visible() || self.moving.get() {
            self.place_body(&to); // nobody is watching: just be there
            if !self.head_mode.get() && !self.moving.get() {
                self.settle();
            }
            self.remember();
            return;
        }
        self.moving.set(true);
        let avatar = self.clone();
        let leave = move || {
            let gone = avatar.clone();
            avatar.view.vanish(move || {
                gone.place_body(&to);
                gone.remember();
                // His picture for the new place while nobody sees him: on a window he arrives
                // standing and then sits down.
                let sits = gone.seated();
                match gone.pose("idle").filter(|_| sits) {
                    Some(art) => {
                        gone.cut();
                        gone.view.play(art.clip, art.frames, Some(IDLE_REST_MS));
                        gone.refresh_look();
                    }
                    None => gone.settle(),
                }
                gone.view.stay_gone();
                // A moment for the compositor to move the window, so he does not appear at the old place first.
                let again = gone.clone();
                glib::timeout_add_local_once(Duration::from_millis(130), move || {
                    if again.in_studio.get() {
                        return; // the full panel opened meanwhile: he appears in there instead
                    }
                    let done = again.clone();
                    again.view.appear(move || {
                        done.moving.set(false);
                        if done.seated() {
                            done.act(vec![("sit_down", false)]);
                        } else if done.wave_on_arrival.take() {
                            done.greet();
                        }
                    });
                });
            });
        };
        // From a seat he stands up first (the sitting-down pictures, backwards).
        match self.pose("sit_down").filter(|_| self.seated() && !self.asleep.get()) {
            Some(mut art) => {
                art.frames.reverse();
                self.cut();
                self.view.play_once(art.clip, art.frames, leave);
                self.refresh_look();
            }
            None => leave(),
        }
    }

    // --- what he is doing with his body -------------------------------------------------------------

    /// How far below his standing place his picture is put when he sits: the seat of the sitting
    /// pictures comes level with where his feet would stand, and his legs hang over the edge.
    fn seat_drop(&self) -> i32 {
        self.body.get().and_then(|body| Some((body.feet() - body.sits?.0).max(0))).unwrap_or(0)
    }

    /// On a window's edge he sits (when there are pictures of him sitting).
    fn seated(&self) -> bool {
        !self.head_mode.get() && self.spot.borrow().as_ref().is_some_and(|spot| spot.on.is_some()) && self.seat_drop() > 0
    }

    /// His picture's top edge on the monitor for a spot.
    fn top_of(&self, spot: &world::Spot) -> i32 {
        self.body.get().map_or(spot.y.max(0), |body| world::picture_top(spot, body))
    }

    /// An animation for his full body as it is now (same picture size), with the mouse area set to
    /// its figure. None when it is missing or drawn at another size.
    fn pose(&self, name: &str) -> Option<Art> {
        let art = self.art(name).ok()?;
        if self.head_mode.get() || (art.clip.cell_width as i32, art.clip.cell_height as i32) != self.size.get() {
            return None;
        }
        // Not while a mouse button holds him: the area under the pointer stays his until it is let go.
        if self.drag_from.get().is_none() && art.figure.is_some() && self.click_area.replace(art.figure) != art.figure {
            self.apply_click_area();
        }
        Some(art)
    }

    /// Whatever one-shot animation was playing is over: it will not settle him when it ends.
    fn cut(&self) {
        self.scene.set(self.scene.get().wrapping_add(1));
        self.acting.set(false);
    }

    /// The animation he rests in, by what he is doing: hanging in the user's hand, sitting on a
    /// window, hand on chin while he thinks, or simply standing. Standing and sitting play once and
    /// then hold still for a while, so that he is not in constant motion.
    fn settle(self: &Rc<Self>) {
        if self.head_mode.get() || self.options.preview.is_some() {
            return;
        }
        self.cut();
        let (name, rest) = if self.held.get() {
            ("grab", None)
        } else if self.seated() {
            ("sit", Some(IDLE_REST_MS))
        } else if self.mood.get() == chat::Mood::Thinking {
            ("think", None)
        } else {
            ("idle", Some(IDLE_REST_MS))
        };
        let found = self.pose(name).map(|art| (art, rest)).or_else(|| self.pose("idle").map(|art| (art, Some(IDLE_REST_MS))));
        if let Some((art, rest)) = found {
            self.view.play(art.clip, art.frames, rest);
        }
        if self.asleep.get() {
            self.view.set_asleep(true, self.screen.get());
        }
        self.refresh_look();
        // The pictures of the gesture that just ended are let go once the event loop is idle.
        glib::idle_add_local_once(give_back_memory);
    }

    /// May he make a gesture right now? Only standing on the floor, seen and awake.
    fn can_act(&self) -> bool {
        self.options.preview.is_none()
            && !self.head_mode.get()
            && self.shown()
            && !self.moving.get()
            && !self.asleep.get()
            && !self.held.get()
            && !self.seated()
    }

    /// Play one-shot animations one after another (true: backwards), then settle. Whatever plays
    /// next in their place ends the chain.
    fn act(self: &Rc<Self>, mut clips: Vec<(&'static str, bool)>) {
        if clips.is_empty() {
            return self.settle();
        }
        let (name, backwards) = clips.remove(0);
        let Some(mut art) = self.pose(name) else { return self.act(clips) };
        if backwards {
            art.frames.reverse();
        }
        self.cut();
        self.acting.set(true);
        let scene = self.scene.get();
        let weak = Rc::downgrade(self);
        self.view.play_once(art.clip, art.frames, move || {
            let Some(avatar) = weak.upgrade() else { return };
            if avatar.scene.get() == scene {
                avatar.act(clips);
            }
        });
        self.refresh_look();
    }

    /// A wave: when he appears, when the user says hello, when he wants attention.
    fn greet(self: &Rc<Self>) {
        if self.can_act() && !self.acting.get() {
            self.act(vec![("wave", false)]);
        }
    }

    /// May he move by himself right now? Not as a head, not when hidden, not in the middle of a
    /// teleport, and not while the user has the chat box open: he stays put when spoken to.
    fn may_wander(&self) -> bool {
        // Resting (a game is running) he keeps still: nothing of him should move at the edge of the user's eye.
        self.may_follow()
            && self.mood.get() != chat::Mood::Resting
            && !self.remembered.borrow().quiet
            && !self.pinned_until.get().is_some_and(|until| until > Instant::now())
    }

    /// May he go to a window the user just opened or made floating? That is the user's doing, not
    /// a whim of his, so it also happens when he was put somewhere by hand or told to be quiet.
    fn may_follow(&self) -> bool {
        self.options.preview.is_none()
            && !self.in_studio.get()
            && !self.head_mode.get()
            && !self.moving.get()
            && !self.asleep.get()
            && self.drag_from.get().is_none()
            && self.window.is_visible()
            && !self.chat.as_ref().is_some_and(|chat| chat.is_open())
    }

    fn desktop_changed(self: &Rc<Self>, event: world::Event) {
        match event {
            world::Event::Opened(address) | world::Event::Floated(address) => {
                let weak = Rc::downgrade(self);
                glib::timeout_add_local_once(Duration::from_millis(SETTLE_MS), move || {
                    if let Some(avatar) = weak.upgrade() {
                        avatar.window_opened(&address);
                    }
                });
            }
            world::Event::Picker(opened) => {
                let (open, _) = self.pickers.get();
                let now = if opened { open + 1 } else { open.saturating_sub(1) };
                self.pickers.set((now, (now > 0).then(Instant::now)));
                self.apply_click_area();
                if opened {
                    // Should its closing ever be missed, he takes the mouse again by himself.
                    let weak = Rc::downgrade(self);
                    glib::timeout_add_local_once(PICKER_AT_MOST + Duration::from_millis(200), move || {
                        if let Some(avatar) = weak.upgrade() {
                            avatar.apply_click_area();
                        }
                    });
                }
            }
            world::Event::Closed(_) | world::Event::Changed => self.queue_check(),
        }
    }

    /// A window opened: go and stand on it, or make room for it (see `world::after_open`).
    fn window_opened(self: &Rc<Self>, address: &str) {
        let rested = self.last_move.get().is_none_or(|at| at.elapsed().as_millis() >= COOLDOWN_MS);
        let (Some(body), Some(here)) = (self.body.get(), self.spot.borrow().clone()) else { return };
        if !self.may_follow() || !rested {
            return;
        }
        let (windows, monitors) = (hypr::windows(), hypr::monitors());
        let Some(opened) = windows.iter().find(|w| w.address == address) else { return };
        if let Some(to) = world::after_open(opened, &monitors, body, &here, &self.unwanted.borrow(), MARGIN).filter(|to| *to != here) {
            self.teleport(to);
        }
    }

    /// Look at the desktop again shortly (several events in a row count as one).
    fn queue_check(self: &Rc<Self>) {
        if self.check_queued.replace(true) {
            return;
        }
        let weak = Rc::downgrade(self);
        glib::timeout_add_local_once(Duration::from_millis(SETTLE_MS), move || {
            if let Some(avatar) = weak.upgrade() {
                avatar.check_queued.set(false);
                avatar.check_fullscreen();
                avatar.check_standing();
            }
        });
    }

    /// Is his place still there? A window that moved a little carries him along; one that is gone,
    /// hidden or too big now sends him back to the floor.
    fn check_standing(self: &Rc<Self>) {
        let (Some(body), Some(here)) = (self.body.get(), self.spot.borrow().clone()) else { return };
        if self.options.preview.is_some() || self.moving.get() || self.head_mode.get() || self.drag_from.get().is_some() {
            return;
        }
        let (windows, monitors) = (hypr::windows(), hypr::monitors());
        if monitors.is_empty() {
            return; // Hyprland did not answer: no reason to believe anything changed
        }
        match world::standing(&here, &windows, &monitors, body) {
            world::Standing::Same => {}
            world::Standing::Shifted(now) => {
                let carried = now.monitor == here.monitor && (now.x - here.x).abs() + (now.y - here.y).abs() <= CARRY_PIXELS;
                if carried { self.place_body(&now) } else { self.go(now) }
            }
            world::Standing::Lost => {
                let floor = monitors.iter().find(|m| m.name == here.monitor).or(monitors.first()).map(|m| world::floor(m, body, MARGIN));
                if let Some(floor) = floor {
                    self.teleport(floor);
                }
            }
        }
    }

    /// Go to a spot: on foot when it is a short stretch on the same level, by teleport otherwise.
    fn go(self: &Rc<Self>, to: world::Spot) {
        if self.in_studio.get() {
            return;
        }
        let on_foot = self.spot.borrow().as_ref().and_then(|here| world::walk(here, &to));
        let on_the_floor = to.on.is_none() && self.spot.borrow().as_ref().is_some_and(|here| here.on.is_none());
        match on_foot {
            Some(distance) if on_the_floor && !self.held.get() && self.window.is_visible() && !self.asleep.get() && !self.head_mode.get() && !self.moving.get() => self.walk(to, distance),
            _ => self.teleport(to),
        }
    }

    /// Walk `distance` pixels along his level to `to` (negative: to the left).
    fn walk(self: &Rc<Self>, to: world::Spot, distance: i32) {
        let (Ok(art), Some(from)) = (self.art("walk"), self.spot.borrow().clone()) else { return self.teleport(to) };
        if (art.clip.cell_width as i32, art.clip.cell_height as i32) != self.size.get() {
            return self.teleport(to); // a walk drawn at another size would not line up with where he stands
        }
        self.moving.set(true);
        self.last_move.set(Some(Instant::now()));
        self.cut();
        self.view.set_mirrored(distance < 0); // the pictures face right
        self.view.play(art.clip, art.frames, None);
        let (began, seconds) = (Instant::now(), distance.abs() as f64 / WALK_SPEED);
        let weak = Rc::downgrade(self);
        let timer = glib::timeout_add_local(Duration::from_millis(WALK_TICK_MS), move || {
            let Some(avatar) = weak.upgrade() else { return glib::ControlFlow::Break };
            let along = (began.elapsed().as_secs_f64() / seconds).min(1.0);
            avatar.window.set_margin(Edge::Left, (from.x as f64 + distance as f64 * along).round().max(0.0) as i32);
            if along < 1.0 {
                return glib::ControlFlow::Continue;
            }
            avatar.walk_timer.take();
            avatar.view.set_mirrored(false);
            avatar.place_body(&to);
            avatar.moving.set(false);
            avatar.settle();
            glib::ControlFlow::Break
        });
        self.walk_timer.replace(Some(timer));
    }

    fn schedule_wander(self: &Rc<Self>) {
        let (least, most) = self.options.wander_ms;
        let wait = least + glib::random_int_range(0, (most - least).max(1) as i32) as u32;
        let weak = Rc::downgrade(self);
        glib::timeout_add_local_once(Duration::from_millis(wait as u64), move || {
            if let Some(avatar) = weak.upgrade() {
                avatar.wander();
                avatar.schedule_wander();
            }
        });
    }

    /// Pick another place and go there, if this is a good moment and he has not moved too much lately.
    fn wander(self: &Rc<Self>) {
        let (Some(body), Some(here)) = (self.body.get(), self.spot.borrow().clone()) else { return };
        let recent = {
            let mut moves = self.moves.borrow_mut();
            moves.retain(|at| at.elapsed() < Duration::from_secs(3600));
            moves.len()
        };
        if !self.may_wander() || recent >= MOVES_PER_HOUR {
            return;
        }
        let (windows, monitors) = (hypr::windows(), hypr::monitors());
        let spots = world::wander_spots(&windows, &monitors, body, &self.unwanted.borrow(), MARGIN);
        let mut random = |n: u32| glib::random_int_range(0, n.max(1) as i32) as u32;
        if let Some(to) = world::pick_wander(&spots, &here, &monitors, &mut random) {
            self.moves.borrow_mut().push(Instant::now());
            self.go(to);
        }
    }

    fn now(&self) -> u64 {
        self.started.elapsed().as_millis() as u64
    }

    /// Someone is using the desktop: remember when, and wake him if he was napping.
    fn sign_of_life(self: &Rc<Self>) {
        self.presence.borrow_mut().something_happened(self.now());
        self.wake();
    }

    /// Once a second: has the pointer moved? Asleep, that wakes him; with no sign of the user for
    /// long enough, he takes a nap.
    fn look_for_the_user(self: &Rc<Self>) {
        if !self.shown() {
            return;
        }
        let now = self.now();
        let moved = hypr::cursor().is_some_and(|pointer| self.presence.borrow_mut().pointer_at(pointer, now));
        // His wish for company: asked for only while the user is there and he may move about.
        let here = !self.presence.borrow().away(now, 120_000);
        let changed = self.attention.borrow_mut().tick(now, self.options.attention_ms, here && self.may_wander());
        match changed {
            Some(world::Feeling::Bidding(_)) => {
                self.come_to_the_user();
                // A wave to be noticed: now, or once he has arrived.
                if self.moving.get() { self.wave_on_arrival.set(true) } else { self.greet() }
                self.refresh_look();
            }
            Some(_) => self.refresh_look(),
            None => {}
        }
        if moved {
            self.wake();
        } else if !self.asleep.get() && !self.moving.get() && self.presence.borrow().away(now, self.options.nap_after_ms) && !self.chat.as_ref().is_some_and(|chat| chat.is_open()) {
            self.asleep.set(true);
            self.view.set_asleep(true, self.screen.get());
        }
    }

    /// The user is back. He stays asleep for a moment more (so that he is seen sleeping, not just
    /// found awake), then his screen comes back up and his eyes open.
    fn wake(self: &Rc<Self>) {
        if !self.asleep.get() || self.waking.replace(true) {
            return;
        }
        let weak = Rc::downgrade(self);
        glib::timeout_add_local_once(Duration::from_millis(WAKE_MS), move || {
            let Some(avatar) = weak.upgrade() else { return };
            avatar.waking.set(false);
            if avatar.asleep.replace(false) {
                avatar.view.set_asleep(false, avatar.screen.get());
                avatar.refresh_look();
            }
        });
    }

    // --- his face and his tie (pictures with an empty screen) -----------------------------------------

    /// A face from `assets/faces`, scaled for his screen as it is now, with its closed-eyes version.
    fn expression(&self, name: &str) -> Option<sprite::Expression> {
        let screen = self.screen_size.get()?;
        if let Some((_, known)) = self.faces.borrow().iter().find(|((n, s), _)| n == name && *s == screen) {
            return Some(known.clone());
        }
        let texture = gdk::Texture::from_filename(self.options.assets.join("faces").join(format!("{name}.png"))).ok()?;
        let (width, height) = (texture.width() as usize, texture.height() as usize);
        let mut pixels = vec![0u8; width * height * 4];
        texture.download(&mut pixels, width * 4);
        let (w, h) = face::face_size((width, height), screen);
        let open = head::shrink(&pixels, width, height, w, h);
        let closed = face::closed_eyes(&open, w, h);
        let made = sprite::Expression { open: texture_of(open, w as i32, h as i32), closed: texture_of(closed, w as i32, h as i32) };
        self.faces.borrow_mut().push(((name.to_string(), screen), made.clone()));
        Some(made)
    }

    /// Show what he is doing: the loading wheel while he thinks, a face for his mood otherwise, and
    /// the tie lit while he is busy with the user and dark when he is left to himself.
    fn refresh_look(self: &Rc<Self>) {
        let now = Instant::now();
        let mood = self.mood.get();
        let chat_open = self.chat.as_ref().is_some_and(|chat| chat.is_open());
        let busy = chat_open || matches!(mood, chat::Mood::Thinking | chat::Mood::Asking | chat::Mood::Listening | chat::Mood::Talking) || self.active_until.get().is_some_and(|until| until > now);
        let feeling = self.attention.borrow().feeling;
        let bidding = matches!(feeling, world::Feeling::Bidding(_));
        let name = match mood {
            _ if self.trouble_until.get().is_some_and(|until| until > now) => "annoyed",
            chat::Mood::Asking => "curious",
            _ if self.said_with.get().is_some_and(|(_, until)| until > now) => self.said_with.get().map_or("smirk", |(face, _)| face),
            _ if self.pleased_until.get().is_some_and(|until| until > now) => "playful",
            _ if bidding => "curious", // looking over at the user
            _ if self.code.get().1 > 0 => "curious", // an agent elsewhere waits for the user's OK
            _ if matches!(feeling, world::Feeling::Sulking(_)) && !busy => "bored",
            chat::Mood::NoSignal => "tired",
            chat::Mood::Resting => "bored", // off duty while the user plays
            chat::Mood::Listening => "curious",
            _ => "smirk",
        };
        self.view.set_thinking(mood == chat::Mood::Thinking);
        self.view.set_listening(mood == chat::Mood::Listening);
        let at_work_elsewhere = self.code.get() != (0, 0); // he is "on air" while an agent of the user's is busy
        self.view.set_tie((busy || bidding || at_work_elsewhere) && !matches!(mood, chat::Mood::NoSignal | chat::Mood::Resting));
        self.view.set_expression(self.expression(name).or_else(|| self.expression("neutral")));
    }

    fn refresh_in(self: &Rc<Self>, after: Duration) {
        let weak = Rc::downgrade(self);
        glib::timeout_add_local_once(after + Duration::from_millis(100), move || {
            if let Some(avatar) = weak.upgrade() {
                avatar.refresh_look();
            }
        });
    }

    /// Something just happened between him and the user: he stays "on air" for a while after it.
    fn stay_busy(self: &Rc<Self>) {
        self.active_until.set(Some(Instant::now() + BUSY_FOR));
        self.refresh_in(BUSY_FOR);
    }

    /// The user did something with him: he is content again, and pleased if he had been asking.
    fn contact(self: &Rc<Self>) {
        let was_asking = !matches!(self.attention.borrow().feeling, world::Feeling::Content);
        self.attention.borrow_mut().contact(self.now());
        if was_asking {
            self.pleased_until.set(Some(Instant::now() + PLEASED_FOR));
            self.refresh_in(PLEASED_FOR);
        }
        self.refresh_look();
    }

    /// Go to the monitor the user is working on (a corner of its floor), if he is somewhere else.
    fn come_to_the_user(self: &Rc<Self>) {
        let (Some(body), Some(here)) = (self.body.get(), self.spot.borrow().clone()) else { return };
        if self.head_mode.get() || !self.window.is_visible() || self.moving.get() {
            return;
        }
        let monitors = hypr::monitors();
        if let Some(theirs) = monitors.iter().find(|m| m.focused).filter(|m| m.name != here.monitor) {
            self.teleport(world::floor(theirs, body, MARGIN));
        }
    }

    /// A fullscreen window on his monitor: he gets out of the way, and comes back when it ends.
    fn check_fullscreen(self: &Rc<Self>) {
        let name = self.remembered.borrow().monitor.clone().or_else(|| self.spot.borrow().as_ref().map(|s| s.monitor.clone()));
        let (Some(name), monitors) = (name, hypr::monitors()) else { return };
        if monitors.is_empty() || self.options.preview.is_some() {
            return;
        }
        let tucked = world::fullscreen_on(&name, &hypr::windows(), &monitors);
        if self.tucked.replace(tucked) == tucked || self.remembered.borrow().hidden {
            return;
        }
        if tucked {
            if let Some(chat) = self.chat.as_ref() {
                chat.close();
            }
            self.window.set_visible(false);
        } else {
            self.window.present();
        }
    }

    /// An animation by name, loaded and cut up the first time it is asked for.
    fn art(&self, name: &str) -> Result<Art, String> {
        if let Some((_, art)) = self.art.borrow().iter().find(|(known, _)| known == name) {
            return Ok(art.clone());
        }
        let strip = load_strip(&self.options.assets.join("sprites"), name)?;
        let art = Art { frames: body_frames(&strip)?, figure: clips::opaque_bounds(&strip.pixels, strip.stride, &strip.clip, ALPHA_THRESHOLD), clip: strip.clip };
        if KEPT_ART.contains(&name) || self.options.preview.is_some() {
            self.art.borrow_mut().push((name.to_string(), art.clone()));
        }
        Ok(art)
    }

    /// "Not here": he goes somewhere else, and remembers not to come back to this window.
    fn send_away(self: &Rc<Self>) {
        let (Some(body), Some(here)) = (self.body.get(), self.spot.borrow().clone()) else { return };
        if self.head_mode.get() || self.options.preview.is_some() {
            return;
        }
        if let Some(address) = here.on.clone() {
            let mut unwanted = self.unwanted.borrow_mut();
            if !unwanted.contains(&address) {
                unwanted.push(address);
            }
            if unwanted.len() > 200 {
                unwanted.remove(0);
            }
        }
        let to = world::away(&here, &hypr::windows(), &hypr::monitors(), body, &self.unwanted.borrow(), MARGIN);
        if let Some(to) = to {
            self.teleport(to);
        }
    }

    /// The full panel is about to open: it opens on the monitor the user is working on, so he goes
    /// there at once (no effect: the next thing seen is him entering the panel) and tells the panel
    /// how big that monitor is.
    fn summoned(self: &Rc<Self>) {
        if self.drag_from.get().is_some() {
            return self.place_chat(); // never a monitor change while he is being dragged
        }
        let (monitors, all) = (hypr::monitors(), screens());
        if let Some(theirs) = monitors.iter().find(|m| m.focused)
            && let Some(screen) = all.iter().find(|s| s.name == theirs.name)
            && self.remembered.borrow().monitor.as_deref() != Some(screen.name.as_str())
        {
            match self.body.get().filter(|_| !self.head_mode.get()) {
                Some(body) => self.place_body(&world::floor(theirs, body, MARGIN)),
                None => self.move_to_screen(screen),
            }
            self.remember();
        }
        self.place_chat();
    }

    /// Can he be seen: in his own window, or inside the full panel?
    fn shown(&self) -> bool {
        self.in_studio.get() || self.window.is_visible()
    }

    /// The panel changed its size: at full size he is inside it, otherwise on the desktop.
    fn panel_changed(self: &Rc<Self>, size: panel::Size) {
        let inside = size == panel::Size::Full;
        let Some(chat) = self.chat.clone() else { return };
        if inside == self.in_studio.replace(inside) {
            return;
        }
        if inside {
            if let Some(timer) = self.walk_timer.take() {
                timer.remove();
                self.view.set_mirrored(false);
            }
            // Whatever move was under way ends here (its own ending is dropped by the effect below),
            // and he is nowhere in particular on the desktop: he comes back to the floor.
            self.moving.set(false);
            self.wave_on_arrival.set(false);
            let home = self.home();
            if home.is_some() && !self.head_mode.get() {
                self.spot.replace(home);
            }
            // Out of the desktop in his glitch, and into the studio.
            let me = self.clone();
            self.view.vanish(move || {
                if !me.in_studio.get() {
                    return; // the panel was closed again meanwhile: he never left
                }
                me.window.set_child(gtk::Widget::NONE);
                me.window.set_visible(false);
                me.view.set_halign(gtk::Align::Center);
                me.view.set_valign(gtk::Align::End);
                me.view.set_vexpand(true);
                chat.studio().append(&me.view);
                me.settle(); // standing, whatever he was doing outside
                me.view.appear(|| {});
            });
            return;
        }
        // Back onto the desktop: his picture into his own window, on the floor, as he was before.
        if self.view.parent().is_some_and(|parent| parent == *chat.studio().upcast_ref::<gtk::Widget>()) {
            chat.studio().remove(&self.view);
            self.view.set_halign(gtk::Align::Fill);
            self.view.set_valign(gtk::Align::Fill);
            self.view.set_vexpand(false);
            self.window.set_child(Some(&self.view));
        }
        self.window.set_visible(!self.remembered.borrow().hidden);
        if !self.head_mode.get()
            && let Some(home) = self.home()
        {
            self.place_body(&home);
        }
        self.view.appear(|| {});
        self.settle();
    }

    /// Something typed in the chat box (or done to it) that concerns his body.
    fn body_command(self: &Rc<Self>, what: chat::Body) {
        let switched = match what {
            chat::Body::Summon => return self.summoned(),
            chat::Body::Panel(size) => {
                self.panel_changed(size);
                return self.refresh_look();
            }
            chat::Body::Away => return self.send_away(),
            chat::Body::Hide => return self.set_hidden(true),
            chat::Body::NextMonitor => return self.next_monitor(),
            chat::Body::Resized(width, height) => {
                let mut remembered = self.remembered.borrow_mut();
                (remembered.chat_width, remembered.chat_height) = (width, height);
                Ok(())
            }
            chat::Body::Mood(chat::Mood::Trouble) => {
                self.trouble_until.set(Some(Instant::now() + TROUBLE_FOR));
                self.refresh_in(TROUBLE_FOR);
                return self.refresh_look();
            }
            chat::Body::Quiet => {
                let quiet = !self.remembered.borrow().quiet;
                self.remembered.borrow_mut().quiet = quiet;
                self.attention.borrow_mut().contact(self.now());
                self.refresh_look();
                Ok(())
            }
            chat::Body::Mood(chat::Mood::Listening) => {
                // The microphone is open (push-to-talk, or his name was said): he shows himself where
                // the user is, with the chat box open, and a microphone on his screen.
                self.mood.set(chat::Mood::Listening);
                if !self.shown() && !self.tucked.get() {
                    self.set_hidden(false);
                }
                self.wake();
                self.contact();
                self.come_to_the_user(); // what is heard and his answer appear in his speech bubble
                return self.refresh_look();
            }
            chat::Body::Mood(chat::Mood::Asking) => {
                self.mood.set(chat::Mood::Asking);
                self.come_to_the_user(); // he needs a yes or a no: the question appears where the user is
                return self.refresh_look();
            }
            chat::Body::Mood(mood) => {
                let was = self.mood.replace(mood);
                if matches!(was, chat::Mood::Thinking | chat::Mood::Asking) {
                    self.stay_busy(); // an answer just came: he stays "on air" a little
                }
                let thinks = mood == chat::Mood::Thinking;
                if thinks && was != chat::Mood::Thinking && self.can_act() {
                    return self.act(vec![("think_start", false)]); // hand to his chin, then he stays so
                }
                if !thinks && was == chat::Mood::Thinking && !self.acting.get() && self.can_act() {
                    return self.settle(); // the hand comes down
                }
                if mood == chat::Mood::Talking && was != chat::Mood::Talking && self.can_act() && !self.acting.get() {
                    return self.act(vec![("talk_gesture", false)]); // saying it aloud: he talks with his hands
                }
                return self.refresh_look();
            }
            chat::Body::Greeting => return self.greet(),
            chat::Body::Code(working, waiting) => {
                self.code.set((working, waiting));
                return self.refresh_look();
            }
            chat::Body::Notice => {
                // Something to tell the user: he shows himself, wakes, lights his tie, and (unless
                // told not to disturb) comes to the monitor in use and waves.
                if !self.shown() && !self.tucked.get() {
                    self.set_hidden(false);
                }
                self.wake();
                self.contact();
                self.stay_busy();
                self.said_with.set(Some(("curious", Instant::now() + FACE_FOR)));
                self.refresh_in(FACE_FOR);
                if !self.remembered.borrow().quiet {
                    self.come_to_the_user();
                    if self.moving.get() { self.wave_on_arrival.set(true) } else { self.greet() }
                }
                return self.refresh_look();
            }
            chat::Body::Face(face) => {
                self.said_with.set(Some((face, Instant::now() + FACE_FOR)));
                self.refresh_in(FACE_FOR);
                return self.refresh_look();
            }
            chat::Body::Answered(length) => {
                if length >= LONG_ANSWER && self.can_act() {
                    self.act(vec![("talk_gesture", false)]); // a long answer: he talks with his hands
                }
                return;
            }
            chat::Body::Bubble => {
                if let Some(say) = self.chat.as_ref().and_then(|chat| chat.take_said()) {
                    self.say(say);
                }
                return;
            }
            chat::Body::Shown(open) => {
                if open {
                    self.to_say.take();
                    if let Some(bubble) = self.bubble.as_ref() {
                        bubble.hide(); // the chat box takes over
                    }
                    self.contact();
                } else {
                    self.stay_busy();
                }
                return self.refresh_look();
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
    /// His visible figure on his monitor (left, top, width, height): what the speech bubble points at.
    fn figure_on_screen(&self) -> Option<(i32, i32, i32, i32)> {
        if self.head_mode.get() {
            let ((x, y), (width, height)) = (self.head_position(), self.size.get());
            return Some((x, y, width, height));
        }
        let (spot, body) = (self.spot.borrow().clone()?, self.body.get()?);
        let top = self.top_of(&spot) + if self.seated() { body.sits.map_or(body.figure.1, |(_, head)| head) } else { body.figure.1 };
        Some((spot.x + body.figure.0, top, body.figure.2, body.figure.3))
    }

    /// The speech bubble follows him: over his head when there is room, else under him.
    fn place_bubble(&self) {
        let (Some(bubble), Some(him), Some((_, _, width, height))) = (self.bubble.as_ref(), self.figure_on_screen(), self.monitor()) else { return };
        let (left, side, tail) = bubble::place(him, (width, height));
        bubble.put(left, side, tail);
    }

    /// Say this in the speech bubble; on his way somewhere, once he has arrived.
    fn say(self: &Rc<Self>, say: bubble::Say) {
        if self.bubble.is_none() {
            return;
        }
        if self.in_studio.get() || self.chat.as_ref().is_some_and(|chat| chat.is_open()) {
            return; // the chat is open: it is said there
        }
        if !self.window.is_visible() {
            // Nobody to point at (hidden, or tucked away under a fullscreen window): the chat box
            // shows it, as it holds the notice or the question already.
            if let Some(chat) = self.chat.as_ref() {
                self.place_chat();
                chat.show_without_focus();
            }
            return;
        }
        if self.moving.get() {
            if let Some(bubble) = self.bubble.as_ref() {
                bubble.hide(); // what it showed is over: nothing old stays up while he is on his way
            }
            if self.to_say.replace(Some(say)).is_none() {
                let (weak, mut tries) = (Rc::downgrade(self), 0);
                glib::timeout_add_local(Duration::from_millis(150), move || {
                    let Some(avatar) = weak.upgrade() else { return glib::ControlFlow::Break };
                    tries += 1;
                    if avatar.moving.get() && tries < 40 {
                        return glib::ControlFlow::Continue;
                    }
                    if let Some(say) = avatar.to_say.take() {
                        avatar.say_now(say);
                    }
                    glib::ControlFlow::Break
                });
            }
            return;
        }
        self.to_say.take();
        self.say_now(say);
    }

    fn say_now(&self, say: bubble::Say) {
        let Some(bubble) = self.bubble.as_ref() else { return };
        if self.in_studio.get() || self.chat.as_ref().is_some_and(|chat| chat.is_open()) {
            return;
        }
        self.place_bubble();
        bubble.say(say);
    }

    fn place_chat(&self) {
        self.place_bubble(); // wherever the chat box is put again, he has moved
        let Some(chat) = self.chat.as_ref() else { return };
        if let Some((_, _, width, height)) = self.monitor() {
            chat.set_monitor((width, height));
        }
        let (own_width, own_height) = self.size.get();
        if !self.head_mode.get() {
            // Beside his full body, its lower edge level with his: on his left when there is room, else on his right.
            let Some((spot, (width, height))) = self.spot.borrow().clone().zip(self.monitor().map(|(_, _, w, h)| (w, h))) else {
                chat.place(chat::Place::Corner { right: MARGIN + own_width + 8, bottom: MARGIN });
                return;
            };
            let bottom = (height - (self.top_of(&spot) + own_height)).max(0);
            if spot.x >= chat.width() + 8 {
                chat.place(chat::Place::Corner { right: width - spot.x + 8, bottom });
            } else {
                chat.place(chat::Place::Above { left: spot.x.max(0) + own_width + 8, bottom });
            }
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
        if let Some(chat) = self.chat.as_ref().filter(|_| !self.in_studio.get()) {
            self.place_chat();
            chat.toggle();
        }
    }

    // --- his two shapes ------------------------------------------------------------------------------

    fn apply_click_area(&self) {
        let Some(surface) = self.window.surface() else { return };
        // While the user is choosing an area of the screen, nothing of him takes the mouse.
        let (open, since) = self.pickers.get();
        let picking = open > 0 && since.is_some_and(|at| at.elapsed() < PICKER_AT_MOST);
        if open > 0 && !picking {
            self.pickers.set((0, None));
        }
        let region = match self.click_area.get().filter(|_| !picking) {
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

    /// Full body: where he last stood, or on the floor of his monitor.
    fn show_body(self: &Rc<Self>) -> Result<(), String> {
        let name = self.options.preview.as_deref().unwrap_or("idle");
        let Art { clip, frames, figure } = self.art(name)?;
        self.cut();
        self.held.set(false);
        self.screen_size.set(frames.first().and_then(|f| f.screen).map(|(_, _, w, h)| (w, h)));
        if let Some(screen) = frames.first().and_then(|f| f.screen) {
            self.screen.set(Some(screen));
        }
        self.click_area.set(figure);
        self.screen.set(clip.face_region.map(|[x, y, w, h]| (x, y, w, h)));
        self.asleep.set(false);
        if let Some(timer) = self.pointer_timer.take() {
            timer.remove();
        }
        self.head_mode.set(false);
        let size = (clip.cell_width as i32, clip.cell_height as i32);
        self.size.set(size);
        // With pictures of him sitting (at this size, with a seat line), he sits on windows: his seat
        // on the window's top edge, his legs hanging over it.
        let sits = self.art("sit").ok().filter(|sit| (sit.clip.cell_width as i32, sit.clip.cell_height as i32) == size);
        let sits = sits.and_then(|sit| Some((sit.clip.seat_line()?, sit.figure?.1)));
        self.body.set(Some(world::Body { size, figure: self.click_area.get().unwrap_or((0, 0, size.0, size.1)), sits }));
        let spot = if self.options.preview.is_some() { None } else { self.spot.borrow().clone().or_else(|| self.home()) };
        match spot {
            Some(spot) => self.place_body(&spot),
            None => {
                // A preview, or Hyprland cannot be asked: simply the bottom-right corner.
                self.window.set_exclusive_zone(0);
                self.anchor([(Edge::Top, false, 0), (Edge::Left, false, 0), (Edge::Bottom, true, MARGIN), (Edge::Right, true, MARGIN)]);
            }
        }
        self.window.set_default_size(size.0, size.1);
        // A previewed clip just loops; otherwise he takes the pose that fits where he is.
        if self.options.preview.is_some() {
            self.view.play(clip, frames, None);
            self.refresh_look();
        } else {
            self.settle();
        }
        self.apply_click_area();
        self.place_chat();
        self.queue_check(); // the place he remembers may be gone by now
        Ok(())
    }

    /// Only his head, where the user pinned it, looking at the pointer.
    fn show_head(self: &Rc<Self>) -> Result<(), String> {
        // His head has a picture of its own (seen from the front, screen empty); without one it is
        // cut out of the standing picture and enlarged.
        let sprites = self.options.assets.join("sprites");
        let own = load_strip(&sprites, "head").ok().filter(|strip| strip.clip.blank).and_then(|strip| own_head(&strip));
        let (clip, frame, screen, area) = match own {
            Some(found) => found,
            None => {
                let (clip, frame, screen) = head_frame(&load_strip(&sprites, "idle")?)?;
                let size = (0, 0, clip.cell_width as i32, clip.cell_height as i32);
                (clip, frame, screen, size)
            }
        };
        self.cut();
        self.held.set(false);
        self.screen.set(screen);
        self.screen_size.set(frame.screen.map(|(_, _, w, h)| (w, h)));
        self.asleep.set(false);
        let size = (clip.cell_width as i32, clip.cell_height as i32);
        self.click_area.set(Some(area));
        self.head_mode.set(true);
        self.size.set(size);
        // -1: bars and docks do not push him around, so his margins are his real place on the monitor.
        self.window.set_exclusive_zone(-1);
        self.place_head(self.head_position(), size);
        self.window.set_default_size(size.0, size.1);
        self.view.play(clip, vec![frame], None);
        self.refresh_look();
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
        if !self.head_mode.get() || !self.view.is_mapped() || self.drag_from.get().is_some() || self.asleep.get() {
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
            if avatar.options.preview.is_none() && !avatar.in_studio.get() {
                avatar.body_command(if avatar.head_mode.get() { chat::Body::Whole } else { chat::Body::Head });
            }
        });
        self.view.add_controller(switch);

        // Dragging him: the head, or the full body. The window moves under the pointer while it is
        // dragged, so distances reported relative to the window are useless; the pointer's place on
        // the desktop is asked instead. Released over another monitor, he moves over to it.
        let drag = gtk::GestureDrag::new();
        drag.set_button(gdk::BUTTON_PRIMARY);
        let weak = Rc::downgrade(self);
        drag.connect_drag_begin(move |_, _, _| {
            let Some(avatar) = weak.upgrade() else { return };
            if avatar.options.preview.is_some() || avatar.moving.get() || avatar.in_studio.get() {
                return;
            }
            let origin = avatar.monitor().map_or((0, 0), |(mx, my, _, _)| (mx, my));
            let at = if avatar.head_mode.get() { Some(avatar.head_position()) } else { avatar.spot.borrow().as_ref().map(|s| (s.x.max(0), avatar.top_of(s))) };
            let Some((x, y)) = at else { return };
            avatar.drag_at.set((x, y));
            avatar.drag_from.set(hypr::cursor().map(|pointer| (pointer, (origin.0 + x, origin.1 + y))));
            avatar.view.set_look((0, 0));
        });
        let weak = Rc::downgrade(self);
        drag.connect_drag_update(move |_, _, _| {
            let Some(avatar) = weak.upgrade() else { return };
            let (Some((from_pointer, from_corner)), Some(pointer)) = (avatar.drag_from.get(), hypr::cursor()) else { return };
            // While the button is held he stays on his monitor and stops at its edge. Moving a window
            // to another monitor makes the compositor take it away and give it back, and doing that
            // in the middle of a drag leaves it gone for good; the hop happens on release instead.
            let (origin_x, origin_y, width, height) = avatar.monitor().unwrap_or((0, 0, 1920, 1080));
            let wanted = (from_corner.0 + pointer.0 - from_pointer.0 - origin_x, from_corner.1 + pointer.1 - from_pointer.1 - origin_y);
            if avatar.head_mode.get() {
                avatar.place_head(wanted, avatar.size.get());
                avatar.place_chat(); // an open chat box comes along
            } else {
                // The full body in the user's hand: anywhere on the monitor, also in mid-air.
                let at = head::keep_on_screen(wanted, avatar.size.get(), (width, height));
                let far = (pointer.0 - from_pointer.0).abs().max((pointer.1 - from_pointer.1).abs());
                if far >= CARRY_AFTER && !avatar.held.replace(true) {
                    avatar.act(vec![("grab_start", false)]); // lifted: he crosses his arms, then hangs there
                }
                avatar.drag_at.set(at);
                avatar.window.set_margin(Edge::Left, at.0);
                avatar.window.set_margin(Edge::Top, at.1);
            }
        });
        let finish = |avatar: &Rc<Avatar>, click: bool| {
            let Some((_, from_corner)) = avatar.drag_from.take() else {
                if click {
                    avatar.toggle_chat();
                }
                return;
            };
            let origin = avatar.monitor().map_or((0, 0), |(mx, my, _, _)| (mx, my));
            let at = if avatar.head_mode.get() { avatar.head_position() } else { avatar.drag_at.get() };
            let moved = (origin.0 + at.0, origin.1 + at.1) != from_corner;
            if !moved && avatar.held.replace(false) {
                avatar.settle(); // picked up and brought back to the very same place
            }
            if !moved {
                if click {
                    avatar.toggle_chat(); // a click, not a drag: open or close the chat box
                }
                return;
            }
            avatar.contact();
            // Released over another monitor: he goes there, to where the pointer is. Done from the
            // event loop, once the drag is completely over.
            let all = screens();
            let areas: Vec<_> = all.iter().map(|s| s.area).collect();
            let target = hypr::cursor().and_then(|pointer| head::monitor_at(pointer, &areas).map(|i| (i, pointer)));
            let elsewhere = target.filter(|&(i, _)| Some(i) != avatar.screen_index(&all));
            let (width, height) = avatar.size.get();
            let landing = elsewhere.map(|(index, pointer)| (all[index].name.clone(), (pointer.0 - areas[index].0 - width / 2, pointer.1 - areas[index].1 - height / 2)));
            let avatar = avatar.clone();
            glib::idle_add_local_once(move || {
                let at = match landing {
                    Some((name, at)) => {
                        let Some(screen) = screens().into_iter().find(|s| s.name == name) else { return };
                        avatar.move_to_screen(&screen);
                        at
                    }
                    None => at,
                };
                if avatar.head_mode.get() {
                    avatar.place_head(at, (width, height));
                    avatar.place_chat();
                } else {
                    avatar.put_down(at);
                }
                avatar.remember(); // this is where he is next time too
            });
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

    /// The user let go of his full body with his picture's corner at `at` on his monitor: he lands
    /// on a window's top edge close under his feet, or on the floor straight below, and stays there
    /// for a good while before he wanders again.
    fn put_down(self: &Rc<Self>, at: (i32, i32)) {
        let Some(body) = self.body.get() else { return };
        let (windows, monitors) = (hypr::windows(), hypr::monitors());
        let name = self.remembered.borrow().monitor.clone().or_else(|| self.spot.borrow().as_ref().map(|s| s.monitor.clone()));
        let Some(monitor) = monitors.iter().find(|m| Some(&m.name) == name.as_ref()).or(monitors.first()) else { return };
        let spot = world::drop_spot(at.0, at.1, monitor, &windows, &monitors, body, MARGIN);
        self.remembered.borrow_mut().body_x = spot.on.is_none().then_some(spot.x);
        self.pinned_until.set(Some(Instant::now() + PINNED_FOR));
        self.place_body(&spot);
        // Set down: his arms uncross; on a window's edge he then sits down.
        let was_held = self.held.replace(false);
        match (was_held, self.seated()) {
            (true, true) => self.act(vec![("grab_end", false), ("sit_down", false)]),
            (true, false) => self.act(vec![("grab_end", false)]),
            (false, _) => self.settle(),
        }
    }
}

/// His head as tray icons (two sizes, for ordinary and dense screens). Empty when it cannot be made.
fn tray_icons(sprites: &Path) -> Vec<tray::Icon> {
    let Ok(strip) = load_strip(sprites, "head").or_else(|_| load_strip(sprites, "idle")) else { return Vec::new() };
    let clip = &strip.clip;
    let Some(frame) = clips::frame_pixels(&strip.pixels, strip.stride, clip, 0) else { return Vec::new() };
    let whole = (0, 0, clip.cell_width as i32, clip.cell_height as i32);
    let region = clip.head_region.map_or(whole, |[x, y, w, h]| (x, y, w, h));
    let Some(head) = head::crop(&frame, clip.cell_width as usize, region) else { return Vec::new() };
    [24usize, 48].into_iter().map(|size| (size as i32, size as i32, head::tray_icon(&head, region.2 as usize, region.3 as usize, size))).collect()
}
