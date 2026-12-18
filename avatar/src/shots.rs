//! Pictures of the windows on the agents' screen, for the Workspace tab: `grim` against that screen (never the owner's),
//! read from its output and never written to disk, one at a time.

use std::cell::{Cell, RefCell};
use std::ffi::OsStr;
use std::path::Path;
use std::rc::Rc;
use std::time::Duration;

use gtk::prelude::*;
use gtk::{cairo, gio, glib};
use gtk4 as gtk;

/// Bigger than any screen this runs on: a header that says more is not believed.
const MOST: usize = 4096;

/// What a started `grim` hands back: its output, or None when it failed or took too long.
type Capture = Box<dyn Fn(&str, Done)>;
pub type Done = Box<dyn FnOnce(Option<Vec<u8>>)>;

pub struct Shots {
    busy: Rc<Cell<bool>>,
    /// The agents' screen's socket, as the core checked it and sent it with the desk ("" while there is none).
    display: Rc<RefCell<String>>,
    start: Capture,
}

impl Shots {
    pub fn new(start: impl Fn(&str, Done) + 'static) -> Shots {
        Shots { busy: Rc::default(), display: Rc::default(), start: Box::new(start) }
    }

    /// The real one: `grim` on the agents' screen, given up after 2 s.
    pub fn grim() -> Shots {
        let display: Rc<RefCell<String>> = Rc::default();
        let at = display.clone();
        let mut shots = Shots::new(move |capture: &str, done: Done| {
            let display = at.borrow().clone();
            if usable(&display) { run(&display, capture, done) } else { done(None) }
        });
        shots.display = display;
        shots
    }

    pub fn set_display(&self, display: &str) {
        self.display.replace(display.to_string());
    }

    /// A picture is being taken: another would be refused.
    pub fn busy(&self) -> bool {
        self.busy.get()
    }

    /// A picture of the window with this capture identifier. While one is being taken, the answer is None at once.
    pub fn take(&self, capture: &str, done: impl FnOnce(Option<cairo::ImageSurface>) + 'static) {
        if self.busy.replace(true) {
            return done(None);
        }
        let busy = self.busy.clone();
        (self.start)(capture, Box::new(move |bytes: Option<Vec<u8>>| {
            busy.set(false);
            done(bytes.as_deref().and_then(parse_ppm));
        }));
    }
}

fn run(display: &str, capture: &str, done: Done) {
    let launcher = gio::SubprocessLauncher::new(gio::SubprocessFlags::STDOUT_PIPE | gio::SubprocessFlags::STDERR_SILENCE);
    launcher.setenv("WAYLAND_DISPLAY", display, true);
    let argv = ["grim", "-T", capture, "-t", "ppm", "-"].map(OsStr::new);
    let Ok(process) = launcher.spawn(&argv) else { return done(None) };
    let (cancel, fired) = (gio::Cancellable::new(), Rc::new(Cell::new(false)));
    let late = {
        let (process, cancel, fired) = (process.clone(), cancel.clone(), fired.clone());
        glib::timeout_add_local_once(Duration::from_secs(2), move || {
            fired.set(true);
            cancel.cancel();
            process.force_exit();
        })
    };
    process.communicate_async(None, Some(&cancel), move |told| {
        if !fired.get() {
            late.remove();
        }
        done(told.ok().and_then(|(out, _)| out).map(|bytes| bytes.to_vec()));
    });
}

/// Only a socket of that name, and never a link: the folder is open to the agents, and a link could lead to the owner's
/// screen. `grim` is given the full path, so a bare name can never be read against the owner's own runtime folder.
pub fn usable(path: &str) -> bool {
    use std::os::unix::fs::FileTypeExt;
    let path = Path::new(path);
    path.is_absolute()
        && path.file_name().is_some_and(|name| name.to_string_lossy().starts_with("wayland-"))
        && std::fs::symlink_metadata(path).is_ok_and(|meta| meta.file_type().is_socket())
}

/// A binary PPM (P6, 8 bits a colour), as `grim -t ppm` writes it; None for anything else.
pub fn parse_ppm(bytes: &[u8]) -> Option<cairo::ImageSurface> {
    let mut at = 0;
    let mut fields: Vec<&[u8]> = Vec::with_capacity(4);
    while fields.len() < 4 {
        while bytes.get(at).is_some_and(u8::is_ascii_whitespace) {
            at += 1;
        }
        let start = at;
        while bytes.get(at).is_some_and(|byte| !byte.is_ascii_whitespace()) && at - start < 8 {
            at += 1;
        }
        if start == at {
            return None;
        }
        fields.push(&bytes[start..at]);
    }
    if fields[0] != b"P6" || fields[3] != b"255" || !bytes.get(at).is_some_and(u8::is_ascii_whitespace) {
        return None;
    }
    let number = |field: &[u8]| std::str::from_utf8(field).ok()?.parse::<usize>().ok().filter(|n| (1..=MOST).contains(n));
    let (width, height) = (number(fields[1])?, number(fields[2])?);
    let body = bytes.get(at + 1..)?.get(..width * height * 3)?;
    let mut surface = cairo::ImageSurface::create(cairo::Format::Rgb24, width as i32, height as i32).ok()?;
    let stride = surface.stride() as usize;
    {
        let mut data = surface.data().ok()?;
        for (y, row) in body.chunks_exact(width * 3).enumerate() {
            let line = &mut data[y * stride..y * stride + width * 4];
            for (pixel, rgb) in line.as_chunks_mut::<4>().0.iter_mut().zip(row.as_chunks::<3>().0) {
                pixel.copy_from_slice(&(u32::from(rgb[0]) << 16 | u32::from(rgb[1]) << 8 | u32::from(rgb[2])).to_ne_bytes());
            }
        }
    }
    Some(surface)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::rc::Rc;

    #[test]
    fn ppm_is_read_and_anything_else_refused() {
        let two = b"P6\n2 1\n255\n\xff\x00\x00\x00\x00\xff";
        let mut surface = parse_ppm(two).expect("a 2 x 1 picture");
        assert_eq!((surface.width(), surface.height()), (2, 1));
        let stride = surface.stride() as usize;
        let data = surface.data().unwrap();
        assert_eq!(u32::from_ne_bytes(data[0..4].try_into().unwrap()) & 0xffffff, 0xff0000);
        assert_eq!(u32::from_ne_bytes(data[4..8].try_into().unwrap()) & 0xffffff, 0x0000ff);
        assert!(stride >= 8);
        for bad in [&b"P3\n2 1\n255\n1 2 3 4 5 6"[..], b"P6\n2 1\n65535\n\0\0\0\0\0\0\0\0\0\0\0\0", b"P6\n2 1\n255\n\0\0\0", b"P6\n100000 1\n255\n", b"P6\n0 1\n255\n", b"", b"P6\n2"] {
            assert!(parse_ppm(bad).is_none(), "{bad:?}");
        }
    }

    #[test]
    fn one_grim_at_a_time() {
        let started: Rc<RefCell<Vec<(String, Done)>>> = Rc::default();
        let into = started.clone();
        let shots = Shots::new(move |capture: &str, done: Done| into.borrow_mut().push((capture.to_string(), done)));
        let got: Rc<RefCell<Vec<bool>>> = Rc::default();
        let (a, b, c) = (got.clone(), got.clone(), got.clone());
        shots.take("aa", move |picture| a.borrow_mut().push(picture.is_some()));
        shots.take("bb", move |picture| b.borrow_mut().push(picture.is_some()));
        assert_eq!((started.borrow().len(), got.borrow().clone()), (1, vec![false]), "the second is refused at once");
        let (_, done) = started.borrow_mut().pop().unwrap();
        done(Some(b"P6\n1 1\n255\n\x01\x02\x03".to_vec()));
        shots.take("cc", move |picture| c.borrow_mut().push(picture.is_some()));
        assert_eq!((started.borrow().len(), got.borrow().clone()), (1, vec![false, true]));
    }

    #[test]
    fn only_a_real_socket_is_photographed() {
        let folder = std::env::temp_dir().join(format!("abel-shots-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let socket = folder.join("wayland-1");
        let _listener = std::os::unix::net::UnixListener::bind(&socket).unwrap();
        std::os::unix::fs::symlink(&socket, folder.join("wayland-9")).unwrap();
        std::fs::write(folder.join("plain"), "").unwrap();
        let path = |name: &str| folder.join(name).to_string_lossy().into_owned();
        assert!(usable(&path("wayland-1")));
        assert!(!usable(&path("wayland-9")), "a link could lead to the owner's screen");
        assert!(!usable(&path("plain")) && !usable("wayland-1") && !usable(""));
        for name in ["wayland-1", "wayland-9", "plain"] {
            std::fs::remove_file(folder.join(name)).unwrap();
        }
        std::fs::remove_dir(&folder).unwrap();
    }

}
