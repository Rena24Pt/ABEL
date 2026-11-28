//! The widget that draws Mr. Kiri's body: one frame of a sprite strip at a time.
//!
//! Every frame is its own small texture, made once at start. An animation step swaps which one is
//! shown: one small redraw, no new memory. (One big texture for the whole strip looked simpler but
//! cost about 4% of a CPU core with the CPU renderer, which reprocessed the entire strip for every
//! frame.) A timer advances the frame at the clip's own rate (8 fps for idle); nothing runs
//! between frames.

use std::cell::{Cell, RefCell};
use std::time::Duration;

use gtk::glib;
use gtk::prelude::*;
use gtk::subclass::prelude::*;
use gtk::{gdk, graphene};
use gtk4 as gtk;

use crate::clips::Clip;

mod imp {
    use super::*;

    #[derive(Default)]
    pub struct SpriteView {
        pub frames: RefCell<Vec<gdk::Texture>>,
        pub clip: RefCell<Option<Clip>>,
        pub frame: Cell<u32>,
        pub timer: RefCell<Option<glib::SourceId>>,
    }

    #[glib::object_subclass]
    impl ObjectSubclass for SpriteView {
        const NAME: &'static str = "KiriSpriteView";
        type Type = super::SpriteView;
        type ParentType = gtk::Widget;
    }

    impl ObjectImpl for SpriteView {
        fn dispose(&self) {
            if let Some(timer) = self.timer.take() {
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
            if let Some(texture) = frames.get(self.frame.get() as usize) {
                let bounds = graphene::Rect::new(0.0, 0.0, texture.width() as f32, texture.height() as f32);
                snapshot.append_texture(texture, &bounds);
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

    /// Start playing `clip` from its first frame. `frames` holds one texture per frame, in order.
    pub fn play(&self, clip: Clip, frames: Vec<gdk::Texture>) {
        let imp = self.imp();
        if let Some(timer) = imp.timer.take() {
            timer.remove();
        }
        let (interval, count) = (Duration::from_millis(clip.frame_ms()), frames.len());
        imp.frame.set(0);
        imp.frames.replace(frames);
        imp.clip.replace(Some(clip));
        self.queue_resize();
        if count > 1 {
            let weak = self.downgrade();
            let timer = glib::timeout_add_local(interval, move || {
                let Some(view) = weak.upgrade() else {
                    return glib::ControlFlow::Break;
                };
                let imp = view.imp();
                let next = imp.clip.borrow().as_ref().map(|c| c.next_frame(imp.frame.get()));
                match next {
                    Some(next) if next != imp.frame.get() => {
                        imp.frame.set(next);
                        if view.is_mapped() {
                            view.queue_draw(); // hidden (for example behind a fullscreen game): no drawing
                        }
                        glib::ControlFlow::Continue
                    }
                    // A one-shot clip reached its last frame: the timer ends, nothing wakes up any more.
                    _ => {
                        imp.timer.take();
                        glib::ControlFlow::Break
                    }
                }
            });
            imp.timer.replace(Some(timer));
        }
    }
}
