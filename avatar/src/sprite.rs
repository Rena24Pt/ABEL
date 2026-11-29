//! The widget that draws Mr. Kiri's body: one frame of a sprite strip at a time.
//!
//! Every frame is its own small texture, made once at start. An animation step swaps which one is
//! shown: one small redraw, no new memory. (One big texture for the whole strip looked simpler but
//! cost about 4% of a CPU core with the CPU renderer, which reprocessed the entire strip for every
//! frame.)
//!
//! Timing is done with timers that sleep until the next thing has to happen, never with the
//! display's frame clock:
//! - the clip plays at its own rate (8 fps for idle);
//! - with a rest range, he plays the clip once, then stands still on its first frame for a random
//!   pause before the next play, so he is not in constant motion;
//! - the glitch marks (see `glitch.rs`) twitch in short bursts with calm pauses between them.

use std::cell::{Cell, RefCell};
use std::time::Duration;

use gtk::glib;
use gtk::prelude::*;
use gtk::subclass::prelude::*;
use gtk::{gdk, graphene};
use gtk4 as gtk;

use crate::clips::Clip;
use crate::face::BlinkClock;
use crate::glitch::{self, GlitchClock, Tear, Twitch};

/// A glitch layer of one frame, ready to draw: its place in the frame and its texture.
#[derive(Clone)]
pub struct Mark {
    pub x: i32,
    pub y: i32,
    pub texture: gdk::Texture,
}

/// His face lifted off the screen (head mode): drawn shifted toward the pointer, open or closed.
#[derive(Clone)]
pub struct Face {
    pub x: i32,
    pub y: i32,
    pub open: gdk::Texture,
    pub closed: gdk::Texture,
}

/// One frame: the body, the glitch marks lifted out of it (red, cyan) and the patch that closes
/// his eyes, where the frame has them. With a lifted `face`, the body's screen is empty and the
/// face is drawn on top instead of the blink patch. Copying a frame copies no pixels: the textures
/// are shared.
#[derive(Clone)]
pub struct Frame {
    pub body: gdk::Texture,
    pub marks: [Option<Mark>; 2],
    pub blink: Option<Mark>,
    pub face: Option<Face>,
    /// His empty screen in this frame (x, y, width, height), when the art comes blank: what is on
    /// it is drawn by code.
    pub screen: Option<(i32, i32, i32, i32)>,
    /// The lit letters of his tie for this frame, drawn when the tie is on.
    pub tie: Option<Mark>,
}

/// A face for the empty screen, already at the right size: with the eyes open and closed.
#[derive(Clone)]
pub struct Expression {
    pub open: gdk::Texture,
    pub closed: gdk::Texture,
}

fn random_below(n: u32) -> u32 {
    glib::random_int_range(0, n.max(1) as i32) as u32
}

mod imp {
    use super::*;

    #[derive(Default)]
    pub struct SpriteView {
        pub frames: RefCell<Vec<Frame>>,
        pub clip: RefCell<Option<Clip>>,
        pub frame: Cell<u32>,
        /// Milliseconds he stands still between two plays of the clip: (shortest, longest).
        pub rest_ms: Cell<Option<(u32, u32)>>,
        pub twitch: Cell<Twitch>,
        pub glitch_clock: RefCell<GlitchClock>,
        // A timer id is taken out of its cell before the timer ends, so a finished timer is never removed twice.
        pub frame_timer: RefCell<Option<glib::SourceId>>,
        /// Called once when a clip played with `play_once` reaches its last frame.
        pub on_end: RefCell<Option<Box<dyn FnOnce()>>>,
        pub glitch_timer: RefCell<Option<glib::SourceId>>,
        /// Asleep: he stands still on his first frame with his eyes closed and his screen dimmed
        /// (this rectangle of the picture). Nothing ticks and nothing is redrawn while he sleeps.
        pub asleep: Cell<Option<(i32, i32, i32, i32)>>,
        pub is_asleep: Cell<bool>,
        /// Drawn facing left (the pictures face right).
        pub mirrored: Cell<bool>,
        /// What is drawn on an empty screen: his face now, whether the tie is lit, and the loading wheel.
        pub expression: RefCell<Option<Expression>>,
        pub tie_on: Cell<bool>,
        pub thinking: Cell<bool>,
        /// The microphone is open: his screen shows a microphone instead of his face.
        pub listening: Cell<bool>,
        pub wheel_step: Cell<u32>,
        pub wheel_timer: RefCell<Option<glib::SourceId>>,
        /// During a teleport: how his picture is torn right now. None the rest of the time.
        pub tear: RefCell<Option<Tear>>,
        /// Between vanishing and appearing: nothing of him is drawn.
        pub gone: Cell<bool>,
        pub teleport_timer: RefCell<Option<glib::SourceId>>,
        pub eyes_closed: Cell<bool>,
        /// How far the lifted face is shifted (toward the pointer).
        pub look: Cell<(i32, i32)>,
        pub blink_clock: RefCell<BlinkClock>,
        pub blink_timer: RefCell<Option<glib::SourceId>>,
    }

    #[glib::object_subclass]
    impl ObjectSubclass for SpriteView {
        const NAME: &'static str = "KiriSpriteView";
        type Type = super::SpriteView;
        type ParentType = gtk::Widget;
    }

    impl ObjectImpl for SpriteView {
        fn dispose(&self) {
            for timer in [self.frame_timer.take(), self.glitch_timer.take(), self.blink_timer.take(), self.teleport_timer.take(), self.wheel_timer.take()].into_iter().flatten() {
                timer.remove();
            }
        }
    }

    impl WidgetImpl for SpriteView {
        fn measure(&self, orientation: gtk::Orientation, _for_size: i32) -> (i32, i32, i32, i32) {
            let size = match (self.clip.borrow().as_ref(), orientation) {
                (Some(clip), gtk::Orientation::Horizontal) => clip.cell_width as i32,
                (Some(clip), _) => clip.cell_height as i32,
                (None, _) => 0,
            };
            (size, size, -1, -1)
        }

        fn snapshot(&self, snapshot: &gtk::Snapshot) {
            let frames = self.frames.borrow();
            let asleep = self.is_asleep.get();
            let Some(frame) = frames.get(if asleep { 0 } else { self.frame.get() as usize }) else {
                return;
            };
            if self.mirrored.get() {
                // Flip the drawing about its vertical middle: he faces the other way.
                snapshot.translate(&graphene::Point::new(frame.body.width() as f32, 0.0));
                snapshot.scale(-1.0, 1.0);
            }
            if self.gone.get() {
                return;
            }
            if let Some(tear) = self.tear.borrow().as_ref() {
                // A teleport: his body in strips pushed sideways, some already missing, with bars
                // in his two glitch colours across him.
                let (width, height) = (frame.body.width() as f32, frame.body.height() as f32);
                for band in tear.bands.iter().filter(|b| b.shown) {
                    snapshot.push_clip(&graphene::Rect::new(-64.0, band.y as f32, width + 128.0, band.height as f32));
                    snapshot.append_texture(&frame.body, &graphene::Rect::new(band.dx as f32, 0.0, width, height));
                    snapshot.pop();
                }
                for bar in &tear.bars {
                    let colour = if bar.colour == glitch::RED { gdk::RGBA::new(0.886, 0.227, 0.282, 0.95) } else { gdk::RGBA::new(0.184, 0.722, 0.722, 0.95) };
                    snapshot.append_color(&colour, &graphene::Rect::new(bar.x as f32, bar.y as f32, bar.width as f32, bar.height as f32));
                }
                return;
            }
            let draw = |texture: &gdk::Texture, x: i32, y: i32| {
                let bounds = graphene::Rect::new(x as f32, y as f32, texture.width() as f32, texture.height() as f32);
                snapshot.append_texture(texture, &bounds);
            };
            draw(&frame.body, 0, 0);
            let eyes_closed = asleep || self.eyes_closed.get();
            if let Some(light) = frame.tie.as_ref().filter(|_| self.tie_on.get() && !asleep) {
                draw(&light.texture, light.x, light.y);
            }
            if let Some((sx, sy, sw, sh)) = frame.screen {
                // An empty screen: everything on it is drawn here.
                let (sx, sy, sw, sh) = (sx as f32, sy as f32, sw as f32, sh as f32);
                let ink = |alpha: f32| gdk::RGBA::new(0.07, 0.07, 0.08, alpha);
                if self.listening.get() && !asleep {
                    // A microphone, drawn in his own ink: a capsule, the holder under it, a stem and a
                    // foot; and a red dot, as on a recorder.
                    let u = sw.min(sh);
                    let (cx, top) = (sx + sw / 2.0, sy + sh * 0.14);
                    let (body_w, body_h) = ((u * 0.22).max(4.0).round(), (u * 0.40).max(7.0).round());
                    let line = (u * 0.055).max(1.0).round();
                    let rect = |x: f32, y: f32, w: f32, h: f32, colour: &gdk::RGBA| snapshot.append_color(colour, &graphene::Rect::new(x.round(), y.round(), w.max(1.0), h.max(1.0)));
                    let dark = ink(1.0);
                    rect(cx - body_w / 2.0, top + line, body_w, body_h - 2.0 * line, &dark); // the capsule,
                    rect(cx - body_w / 2.0 + line, top, body_w - 2.0 * line, body_h, &dark); // with its corners taken off
                    let (arm, arm_top, arm_bottom) = (body_w / 2.0 + line * 1.6, top + body_h * 0.50, top + body_h + line);
                    rect(cx - arm - line / 2.0, arm_top, line, arm_bottom - arm_top, &dark); // the holder: two sides
                    rect(cx + arm - line / 2.0, arm_top, line, arm_bottom - arm_top, &dark);
                    rect(cx - arm - line / 2.0, arm_bottom, 2.0 * arm + line, line, &dark); // and its bottom
                    rect(cx - line / 2.0, arm_bottom + line, line, u * 0.12, &dark); // the stem
                    rect(cx - body_w * 0.55, arm_bottom + line + u * 0.12, body_w * 1.1, line, &dark); // the foot
                    let dot = (u * 0.11).max(2.0).round();
                    rect(sx + sw - dot * 2.2, sy + dot * 1.1, dot, dot, &gdk::RGBA::new(0.89, 0.18, 0.27, 1.0));
                } else if self.thinking.get() && !asleep {
                    // The loading wheel: eight dots in a circle, the brightest one going round.
                    let strengths = crate::face::wheel(self.wheel_step.get(), 8);
                    let (radius, dot) = (sw.min(sh) * 0.30, (sw.min(sh) * 0.11).max(2.0));
                    for (place, strength) in strengths.iter().enumerate() {
                        let angle = place as f32 * std::f32::consts::TAU / 8.0 - std::f32::consts::FRAC_PI_2;
                        let (x, y) = (sx + sw / 2.0 + radius * angle.cos() - dot / 2.0, sy + sh / 2.0 + radius * angle.sin() - dot / 2.0);
                        snapshot.append_color(&ink(*strength as f32 / 255.0), &graphene::Rect::new(x.round(), y.round(), dot.round(), dot.round()));
                    }
                } else if let Some(expression) = self.expression.borrow().as_ref() {
                    let face = if eyes_closed { &expression.closed } else { &expression.open };
                    let (dx, dy) = if asleep { (0, 0) } else { self.look.get() };
                    let x = sx + (sw - face.width() as f32) / 2.0 + dx as f32;
                    let y = sy + (sh - face.height() as f32) / 2.0 + dy as f32;
                    snapshot.append_texture(face, &graphene::Rect::new(x.round(), y.round(), face.width() as f32, face.height() as f32));
                }
                // His glitch: the cyan bar on his left cheek, the red one on his right, and stray
                // pixels, placed by the screen's size and moved by the same twitches as before.
                let twitch = if asleep { Twitch::REST } else { self.twitch.get() };
                let colours = [gdk::RGBA::new(0.89, 0.18, 0.27, 1.0), gdk::RGBA::new(0.12, 0.70, 0.72, 1.0)];
                let bar = (sh * 0.10).max(2.0).round();
                let dotted = (sh * 0.06).max(1.0).round();
                // (which colour, x, y, width, height), in parts of the screen's width and height
                let marks: [(usize, f32, f32, f32, f32); 7] = [
                    (glitch::CYAN, -0.24, 0.58, 0.40, bar),
                    (glitch::RED, 0.80, 0.55, 0.42, bar),
                    (glitch::CYAN, -0.26, 0.40, 0.05, dotted),
                    (glitch::CYAN, -0.18, 0.46, 0.04, dotted),
                    (glitch::RED, 1.10, 0.30, 0.05, dotted),
                    (glitch::RED, 1.04, 0.80, 0.05, dotted),
                    (glitch::RED, -0.10, 0.82, 0.06, dotted),
                ];
                for (colour, x, y, width, height) in marks {
                    if twitch.visible[colour] {
                        let rect = graphene::Rect::new((sx + sw * x).round() + twitch.dx[colour] as f32, (sy + sh * y).round() + twitch.dy[colour] as f32, (sw * width).max(1.0).round(), height);
                        snapshot.append_color(&colours[colour], &rect);
                    }
                }
                if asleep {
                    snapshot.append_color(&gdk::RGBA::new(0.0, 0.0, 0.0, 0.5), &graphene::Rect::new(sx, sy, sw, sh)); // the screen turned down
                }
                return;
            }
            if let Some(face) = frame.face.as_ref() {
                let (dx, dy) = if asleep { (0, 0) } else { self.look.get() };
                draw(if eyes_closed { &face.closed } else { &face.open }, face.x + dx, face.y + dy);
            } else if let Some(patch) = frame.blink.as_ref().filter(|_| eyes_closed) {
                draw(&patch.texture, patch.x, patch.y);
            }
            let twitch = if asleep { Twitch::REST } else { self.twitch.get() };
            for (layer, mark) in frame.marks.iter().enumerate() {
                if let Some(mark) = mark.as_ref().filter(|_| twitch.visible[layer]) {
                    draw(&mark.texture, mark.x + twitch.dx[layer], mark.y + twitch.dy[layer]);
                }
            }
            if let Some((x, y, w, h)) = self.asleep.get().filter(|_| asleep) {
                // His screen turned down, like a TV on standby.
                snapshot.append_color(&gdk::RGBA::new(0.0, 0.0, 0.0, 0.5), &graphene::Rect::new(x as f32, y as f32, w as f32, h as f32));
            }
        }
    }
}

glib::wrapper! {
    pub struct SpriteView(ObjectSubclass<imp::SpriteView>)
        @extends gtk::Widget,
        @implements gtk::Accessible, gtk::Buildable, gtk::ConstraintTarget;
}

impl SpriteView {
    pub fn new() -> Self {
        glib::Object::new()
    }

    /// Show `clip` from its first frame. `frames` holds one entry per frame, in order.
    ///
    /// With `rest_ms`, he plays the clip once, stands still for a random time in that range, and
    /// repeats. Without it, a looping clip loops and a one-shot clip stops on its last frame.
    pub fn play(&self, clip: Clip, frames: Vec<Frame>, rest_ms: Option<(u32, u32)>) {
        let imp = self.imp();
        for timer in [imp.frame_timer.take(), imp.glitch_timer.take(), imp.blink_timer.take(), imp.teleport_timer.take()].into_iter().flatten() {
            timer.remove();
        }
        imp.on_end.replace(None); // whoever waited for the clip before this one is not called
        imp.tear.replace(None);
        imp.gone.set(false);
        imp.is_asleep.set(false);
        let has_marks = frames.iter().any(|f| f.marks.iter().any(Option::is_some) || f.screen.is_some());
        let has_eyes = frames.iter().any(|f| f.blink.is_some() || f.face.is_some() || f.screen.is_some());
        imp.eyes_closed.set(false);
        imp.look.set((0, 0));
        imp.blink_clock.replace(BlinkClock::default());
        imp.frame.set(0);
        imp.twitch.set(Twitch::REST);
        imp.rest_ms.set(rest_ms);
        imp.frames.replace(frames);
        imp.clip.replace(Some(clip));
        self.queue_resize();
        self.start_frames();
        if has_marks {
            self.schedule_glitch(1000);
        }
        if has_eyes {
            self.schedule_blink(2500);
        }
    }

    /// Play `clip` once from its first frame to its last, then call `then`. If something else is
    /// played before it ends, `then` is never called.
    pub fn play_once(&self, mut clip: Clip, frames: Vec<Frame>, then: impl FnOnce() + 'static) {
        clip.looped = false;
        let single = clip.count < 2;
        self.play(clip, frames, None);
        self.imp().on_end.replace(Some(Box::new(then)));
        if single {
            // Nothing to run through: over at once (from the event loop, as every other ending is).
            let weak = self.downgrade();
            glib::idle_add_local_once(move || {
                let ended = weak.upgrade().and_then(|view| view.imp().on_end.take());
                if let Some(then) = ended {
                    then();
                }
            });
        }
    }

    /// Between a teleport's two halves he is not drawn: said again after his picture was changed
    /// while he was gone (playing a clip makes him visible).
    pub fn stay_gone(&self) {
        self.imp().gone.set(true);
        self.queue_draw();
    }

    /// In `delay_ms`, open or close his eyes, then schedule the next change.
    fn schedule_blink(&self, delay_ms: u64) {
        let weak = self.downgrade();
        let timer = glib::timeout_add_local_once(Duration::from_millis(delay_ms), move || {
            let Some(view) = weak.upgrade() else { return };
            let imp = view.imp();
            imp.blink_timer.take();
            let (closed, lasts_ms) = imp.blink_clock.borrow_mut().next(&mut random_below);
            imp.eyes_closed.set(closed);
            view.redraw();
            view.schedule_blink(lasts_ms);
        });
        self.imp().blink_timer.replace(Some(timer));
    }

    /// Fall asleep or wake up. `screen` is the rectangle of his picture that is his TV screen (it is
    /// dimmed while he sleeps). Asleep, every timer of his is stopped: he costs nothing at all.
    pub fn set_asleep(&self, asleep: bool, screen: Option<(i32, i32, i32, i32)>) {
        let imp = self.imp();
        if imp.is_asleep.replace(asleep) == asleep {
            return;
        }
        imp.asleep.set(screen);
        for timer in [imp.frame_timer.take(), imp.glitch_timer.take(), imp.blink_timer.take()].into_iter().flatten() {
            timer.remove();
        }
        if !asleep {
            // Awake again: his sway, his glitches and his blinking start over.
            let (has_marks, has_eyes) = {
                let frames = imp.frames.borrow();
                (frames.iter().any(|f| f.marks.iter().any(Option::is_some) || f.screen.is_some()), frames.iter().any(|f| f.blink.is_some() || f.face.is_some() || f.screen.is_some()))
            };
            imp.frame.set(0);
            imp.twitch.set(Twitch::REST);
            imp.eyes_closed.set(false);
            self.start_frames();
            if has_marks {
                self.schedule_glitch(600);
            }
            if has_eyes {
                self.schedule_blink(1800);
            }
        }
        self.queue_draw();
    }

    /// The face shown on an empty screen (None: none).
    pub fn set_expression(&self, expression: Option<Expression>) {
        self.imp().expression.replace(expression);
        self.redraw();
    }

    /// Light his tie's "ON AIR", or turn it off.
    pub fn set_tie(&self, on: bool) {
        if self.imp().tie_on.replace(on) != on {
            self.redraw();
        }
    }

    /// Show a microphone on his screen instead of his face (he is listening), or stop.
    pub fn set_listening(&self, listening: bool) {
        if self.imp().listening.replace(listening) != listening {
            self.redraw();
        }
    }

    /// Show the loading wheel on his screen instead of his face (he is thinking), or stop.
    pub fn set_thinking(&self, thinking: bool) {
        let imp = self.imp();
        if imp.thinking.replace(thinking) == thinking {
            return;
        }
        if let Some(timer) = imp.wheel_timer.take() {
            timer.remove();
        }
        if thinking {
            let weak = self.downgrade();
            let timer = glib::timeout_add_local(Duration::from_millis(110), move || {
                let Some(view) = weak.upgrade() else { return glib::ControlFlow::Break };
                let imp = view.imp();
                imp.wheel_step.set(imp.wheel_step.get().wrapping_add(1));
                view.redraw();
                glib::ControlFlow::Continue
            });
            imp.wheel_timer.replace(Some(timer));
        }
        self.redraw();
    }

    /// Draw him facing left (true) or right, the way the pictures are (false).
    pub fn set_mirrored(&self, mirrored: bool) {
        if self.imp().mirrored.replace(mirrored) != mirrored {
            self.queue_draw();
        }
    }

    /// Vanish in a big glitch, then call `then` (he is gone, and stays gone until `appear`).
    pub fn vanish(&self, then: impl FnOnce() + 'static) {
        self.run_teleport(true, then);
    }

    /// Come back out of a glitch, then call `then`.
    pub fn appear(&self, then: impl FnOnce() + 'static) {
        self.run_teleport(false, then);
    }

    fn run_teleport(&self, vanishing: bool, then: impl FnOnce() + 'static) {
        let imp = self.imp();
        if let Some(timer) = imp.teleport_timer.take() {
            timer.remove();
        }
        imp.gone.set(false);
        let (width, height) = imp.clip.borrow().as_ref().map_or((0, 0), |c| (c.cell_width as i32, c.cell_height as i32));
        let weak = self.downgrade();
        let mut step = 0;
        let mut then = Some(then);
        let timer = glib::timeout_add_local(Duration::from_millis(glitch::TELEPORT_STEP_MS), move || {
            let Some(view) = weak.upgrade() else { return glib::ControlFlow::Break };
            let imp = view.imp();
            step += 1;
            if step > glitch::TELEPORT_STEPS {
                imp.teleport_timer.take();
                imp.tear.replace(None);
                imp.gone.set(vanishing);
                view.queue_draw();
                if let Some(then) = then.take() {
                    then();
                }
                return glib::ControlFlow::Break;
            }
            let along = step as f32 / glitch::TELEPORT_STEPS as f32;
            let gone = if vanishing { along } else { 1.0 - along };
            imp.tear.replace(Some(glitch::tear(width, height, gone, &mut random_below)));
            view.queue_draw();
            glib::ControlFlow::Continue
        });
        imp.teleport_timer.replace(Some(timer));
    }

    /// Shift the lifted face by this much (head mode: toward the pointer).
    pub fn set_look(&self, look: (i32, i32)) {
        if self.imp().look.replace(look) != look {
            self.redraw();
        }
    }

    fn redraw(&self) {
        if self.is_mapped() {
            self.queue_draw(); // hidden (for example behind a fullscreen game): no drawing
        }
    }

    /// Run through the clip's frames at its own rate.
    fn start_frames(&self) {
        let imp = self.imp();
        let Some((interval, count)) = imp.clip.borrow().as_ref().map(|c| (Duration::from_millis(c.frame_ms()), c.count)) else {
            return;
        };
        if count < 2 {
            return;
        }
        let weak = self.downgrade();
        let timer = glib::timeout_add_local(interval, move || {
            let Some(view) = weak.upgrade() else {
                return glib::ControlFlow::Break;
            };
            let imp = view.imp();
            let current = imp.frame.get();
            let next = imp.clip.borrow().as_ref().map_or(current, |c| c.next_frame(current));
            let wrapped = next < current;
            if next != current {
                imp.frame.set(next);
                view.redraw();
            }
            match imp.rest_ms.get() {
                // Back on the first frame after one play: stand still for a while.
                Some((shortest, longest)) if wrapped || next == current => {
                    imp.frame_timer.take();
                    if next != 0 {
                        imp.frame.set(0);
                        view.redraw();
                    }
                    let pause = shortest + random_below(longest.saturating_sub(shortest) + 1);
                    let weak = view.downgrade();
                    let rest = glib::timeout_add_local_once(Duration::from_millis(pause as u64), move || {
                        if let Some(view) = weak.upgrade() {
                            view.imp().frame_timer.take();
                            view.start_frames();
                        }
                    });
                    imp.frame_timer.replace(Some(rest));
                    glib::ControlFlow::Break
                }
                // A one-shot clip reached its last frame: the timer ends, nothing wakes up any more.
                None if next == current => {
                    imp.frame_timer.take();
                    let ended = imp.on_end.take();
                    if let Some(then) = ended {
                        then();
                    }
                    glib::ControlFlow::Break
                }
                _ => glib::ControlFlow::Continue,
            }
        });
        imp.frame_timer.replace(Some(timer));
    }

    /// In `delay_ms`, give the glitch marks their next look, then schedule the one after it.
    fn schedule_glitch(&self, delay_ms: u64) {
        let weak = self.downgrade();
        let timer = glib::timeout_add_local_once(Duration::from_millis(delay_ms), move || {
            let Some(view) = weak.upgrade() else { return };
            let imp = view.imp();
            imp.glitch_timer.take();
            let (twitch, lasts_ms) = imp.glitch_clock.borrow_mut().next(&mut random_below);
            if imp.twitch.replace(twitch) != twitch {
                view.redraw();
            }
            view.schedule_glitch(lasts_ms);
        });
        self.imp().glitch_timer.replace(Some(timer));
    }
}
