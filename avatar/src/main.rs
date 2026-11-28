//! Mr. Kiri's body on the desktop.
//!
//! Step 1 of the avatar: a transparent window on the compositor's overlay layer that plays the
//! idle animation and lets clicks through everywhere except on the character. It shows things
//! only; it never acts on the system (all of that lives in the core).
//!
//!     cargo run --release                      # looks for ./assets or ../assets
//!     cargo run --release -- --assets PATH
//!     cargo run --release -- --clip walk       # preview one clip, playing in a loop

mod clips;
mod face;
mod glitch;
mod sprite;

use std::path::{Path, PathBuf};
use std::process::ExitCode;

use gtk::prelude::*;
use gtk::{cairo, gdk, glib};
use gtk4 as gtk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

const APP_ID: &str = "dev.kiri.Avatar";
const MARGIN: i32 = 24;
/// Pixels fainter than this (0 to 255) are not part of the click area.
const ALPHA_THRESHOLD: u8 = 24;
/// While idle he plays his sway once, then stands still for a random time in this range (ms).
const IDLE_REST_MS: (u32, u32) = (7_000, 16_000);

fn main() -> ExitCode {
    let (assets, preview) = match arguments(std::env::args().skip(1).collect()) {
        Ok(found) => found,
        Err(message) => {
            eprintln!("kiri-avatar: {message}");
            return ExitCode::from(2);
        }
    };
    // Draw with the CPU unless the user chose a renderer. The window is small and changes 8 times
    // a second, which costs almost nothing, while a GPU renderer would take video memory away from
    // the local model. Measured numbers are in docs/DECISIONS.md.
    if std::env::var_os("GSK_RENDERER").is_none() {
        // SAFETY: nothing else is running yet; GTK has not been started and there are no threads.
        unsafe { std::env::set_var("GSK_RENDERER", "cairo") };
    }

    let app = gtk::Application::builder().application_id(APP_ID).build();
    app.connect_activate(move |app| {
        if let Err(message) = build(app, &assets, preview.as_deref()) {
            eprintln!("kiri-avatar: {message}");
            app.quit();
        }
    });
    // Our own arguments were handled above; GTK gets none.
    let code = app.run_with_args::<&str>(&[]);
    ExitCode::from(code.get())
}

/// The command line: where the assets are (`--assets PATH`, else `$KIRI_ASSETS`, else `./assets` or
/// `../assets`), and the clip to preview (`--clip NAME`), if any.
fn arguments(args: Vec<String>) -> Result<(PathBuf, Option<String>), String> {
    let usage = "usage: kiri-avatar [--assets PATH] [--clip NAME]";
    let (mut chosen, mut preview) = (std::env::var_os("KIRI_ASSETS").map(PathBuf::from), None);
    let mut rest = args.into_iter();
    while let Some(flag) = rest.next() {
        let value = rest.next().ok_or(usage)?;
        match flag.as_str() {
            "--assets" => chosen = Some(PathBuf::from(value)),
            "--clip" => preview = Some(value),
            _ => return Err(usage.into()),
        }
    }
    Ok((assets_dir(chosen)?, preview))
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

fn build(app: &gtk::Application, assets: &Path, preview: Option<&str>) -> Result<(), String> {
    if !gtk4_layer_shell::is_supported() {
        return Err("this compositor has no layer-shell support (Hyprland, Sway and others have it)".into());
    }
    let sprites = assets.join("sprites");
    let json = std::fs::read_to_string(sprites.join("clips.json")).map_err(|e| format!("cannot read clips.json: {e}"))?;
    let wanted = preview.unwrap_or("idle");
    let all = clips::parse(&json)?;
    let names = all.iter().map(|c| c.name.as_str()).collect::<Vec<_>>().join(", ");
    let idle = all.into_iter().find(|c| c.name == wanted).ok_or(format!("clips.json has no clip called {wanted:?} (it has: {names})"))?;
    let texture = gdk::Texture::from_filename(sprites.join(format!("{}.png", idle.name)))
        .map_err(|e| format!("cannot load {}.png: {e}", idle.name))?;
    if (texture.width(), texture.height()) != idle.sheet_size() {
        return Err(format!("{}.png is {}x{}, but clips.json describes {:?}", idle.name, texture.width(), texture.height(), idle.sheet_size()));
    }
    // Read the strip's pixels once: for the click area, and to cut it into one small texture per frame.
    let (width, height) = idle.sheet_size();
    let stride = width as usize * 4;
    let mut pixels = vec![0u8; stride * height as usize];
    texture.download(&mut pixels, stride);
    drop(texture);
    let click_area = clips::opaque_bounds(&pixels, stride, &idle, ALPHA_THRESHOLD);
    // `download` gives premultiplied BGRA, the format the CPU renderer draws without converting.
    let texture_of = |pixels: Vec<u8>, w: i32, h: i32| {
        let format = gdk::MemoryFormat::B8g8r8a8Premultiplied;
        gdk::MemoryTexture::new(w, h, format, &glib::Bytes::from_owned(pixels), w as usize * 4).upcast::<gdk::Texture>()
    };
    let frames = (0..idle.count)
        .map(|index| {
            let mut frame = clips::frame_pixels(&pixels, stride, &idle, index)?;
            let (w, h) = (idle.cell_width as i32, idle.cell_height as i32);
            // Lift the glitch marks out of the frame, so they can twitch on their own.
            let marks = match idle.glitch_region {
                Some([x, y, rw, rh]) => glitch::split(&mut frame, w as usize, h as usize, (x, y, rw, rh)),
                None => [None, None],
            };
            let mark = |l: glitch::Layer| sprite::Mark { x: l.x, y: l.y, texture: texture_of(l.pixels, l.width, l.height) };
            let marks = marks.map(|layer| layer.map(mark));
            // The patch that closes his eyes in this frame (made after the marks are lifted: no colour in it).
            let blink = idle.eye_region.and_then(|[x, y, rw, rh]| face::blink_patch(&frame, w as usize, h as usize, (x, y, rw, rh))).map(mark);
            Some(sprite::Frame { body: texture_of(frame, w, h), marks, blink })
        })
        .collect::<Option<Vec<_>>>()
        .ok_or("the sprite strip is smaller than clips.json says")?;
    drop(pixels);

    let window = gtk::ApplicationWindow::builder().application(app).decorated(false).resizable(false).build();
    window.add_css_class("kiri-avatar");
    let css = gtk::CssProvider::new();
    css.load_from_string("window.kiri-avatar { background: none; }");
    gtk::style_context_add_provider_for_display(&gdk::Display::default().ok_or("no display")?, &css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);

    // Layer shell: the Wayland way to be "part of the desktop" (like a bar or a dock) instead of a
    // normal window. The overlay layer is above every window; the anchors pin us to a screen corner.
    window.init_layer_shell();
    window.set_namespace(Some("kiri-avatar"));
    window.set_layer(Layer::Overlay);
    window.set_anchor(Edge::Bottom, true);
    window.set_anchor(Edge::Right, true);
    window.set_margin(Edge::Bottom, MARGIN);
    window.set_margin(Edge::Right, MARGIN);
    window.set_keyboard_mode(KeyboardMode::None); // he never takes the keyboard until a chat box asks for it

    let view = sprite::SpriteView::new();
    // A previewed clip just loops; idle stands still between plays.
    view.play(idle, frames, preview.is_none().then_some(IDLE_REST_MS));
    let click = gtk::GestureClick::new();
    click.connect_pressed(|_, _, _, _| println!("clicked"));
    view.add_controller(click);
    window.set_child(Some(&view));

    // The input region is the part of the window that receives the mouse. Everything outside it is
    // click-through: the windows underneath get those clicks as if he were not there.
    window.connect_realize(move |window| {
        let Some(surface) = window.surface() else { return };
        let region = click_area.map(|(x, y, w, h)| cairo::Region::create_rectangle(&cairo::RectangleInt::new(x, y, w, h)));
        let apply = move |surface: &gdk::Surface| surface.set_input_region(Some(region.as_ref().unwrap_or(&cairo::Region::create())));
        apply(&surface);
        surface.connect_layout(move |surface, _, _| apply(surface)); // GTK may reset it when the size is set
    });
    window.present();
    Ok(())
}
