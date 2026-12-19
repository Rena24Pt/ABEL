//! The window's small pictures: lines of one weight on a field of 24 by 24, drawn in the colour the text
//! around them has (so a style sheet colours them, hovered and chosen too).

use gtk::gsk;
use gtk::prelude::*;
use gtk4 as gtk;

/// Name and path, as an SVG has it.
const PATHS: [(&str, &str); 65] = [
    ("term", "M4 5h16v14H4z M7.5 9.5l3 2.5-3 2.5 M12.5 15h4"),
    ("teach", "M3 8l9-4 9 4-9 4z M7 10v5c3 2.5 7 2.5 10 0v-5 M21 8v5"),
    ("library", "M5 4v16 M9 4v16 M13 4l5 15.5"),
    ("model", "M7 7h10v10H7z M10 3v4 M14 3v4 M10 17v4 M14 17v4 M3 10h4 M3 14h4 M17 10h4 M17 14h4"),
    ("set", "M4 7h9 M17 7h3 M4 17h3 M11 17h9 M15 5v4 M9 15v4"),
    ("act", "M3 12h4l3-7 4 14 3-7h4"),
    ("log", "M5 6h14 M5 12h14 M5 18h9"),
    ("file", "M6 3h8l4 4v14H6z M14 3v4h4"),
    ("plus", "M12 5v14 M5 12h14"),
    ("minus", "M5 12h14"),
    ("out", "M14 4h6v6 M20 4l-9 9 M18 14v6H4V6h6"),
    ("overlay", "M4 5h16v14H4z M13 13h5v4h-5z"),
    ("send", "M12 19V5 M6 11l6-6 6 6"),
    ("close", "M6 6l12 12 M18 6L6 18"),
    ("check", "M5 12.5l4.5 4.5L19 7"),
    ("down", "M6 9l6 6 6-6"),
    ("right", "M9 6l6 6-6 6"),
    ("left", "M15 6l-6 6 6 6"),
    ("split", "M4 5h16v14H4z M12 5v14"),
    ("dots", "M5 12h1.5 M11.2 12h1.5 M17.5 12h1.5"),
    ("pen", "M4 20l1-4L16 5l3 3L8 19z"),
    ("folder", "M3 6h7l2 2h9v11H3z"),
    ("copy", "M9 9h11v11H9z M5 15H4V4h11v1"),
    ("ask", "M12 17v.5 M9 9a3 3 0 1 1 4 3c-.8.4-1 1-1 2"),
    ("cloud", "M7 18a4 4 0 0 1 0-8 5 5 0 0 1 10-1 4.5 4.5 0 0 1 0 9z"),
    ("shield", "M12 3l7 3v5c0 5-3 8-7 10-4-2-7-5-7-10V6z"),
    ("voice", "M12 4a3 3 0 0 1 3 3v4a3 3 0 0 1-6 0V7a3 3 0 0 1 3-3 M6 11a6 6 0 0 0 12 0 M12 17v3"),
    ("server", "M4 5h16v6H4z M4 13h16v6H4z M8 8h.5 M8 16h.5"),
    ("chat", "M4 5h16v11H9l-5 4z"),
    ("hub", "M12 4v10 M8 10l4 4 4-4 M5 19h14"),
    ("star", "M12 4v5 M12 15v5 M4 12h5 M15 12h5"),
    ("search", "M11 5a6 6 0 1 1 0 12 6 6 0 0 1 0-12 M15.5 15.5L20 20"),
    ("again", "M20 12a8 8 0 1 1-2.5-5.8 M20 3v4h-4"),
    ("bin", "M5 7h14 M9 7V4h6v3 M7 7l1 13h8l1-13"),
    ("undo", "M9 6L4 11l5 5 M4 11h10a5 5 0 0 1 5 5v2"),
    ("info", "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18 M12 11v5.5 M12 7.5v.5"),
    ("memory", "M6 4h12v16l-6-4-6 4z"),
    ("app", "M4 4h7v7H4z M13 4h7v7h-7z M4 13h7v7H4z M13 13h7v7h-7z"),
    ("brain", "M8 8h8v8H8z M12 3v5 M12 16v5 M3 12h5 M16 12h5"),
    // The coding agents, each with a sign of ABEL's own (none is its maker's).
    ("a-claude", "M12 4v5 M12 15v5 M5.1 8l4.3 2.5 M14.6 13.5l4.3 2.5 M5.1 16l4.3-2.5 M14.6 10.5l4.3-2.5"),
    ("a-codex", "M9 7l-5 5 5 5 M15 7l5 5-5 5 M13.4 6l-2.8 12"),
    ("a-agy", "M3.5 18c2-15 15-15 17 0 M8.5 18c1-7 6-7 7 0"),
    ("clock", "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18 M12 7v5l3.5 2"),
    ("git", "M7 8a2 2 0 1 0 0-4 2 2 0 0 0 0 4 M7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4 M17 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4 M7 8v8 M17 10c0 3-4 3-10 5"),
    ("link", "M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1 M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1"),
    ("paste", "M6 5h12v16H6z M9 3h6v4H9z"),
    ("terminal-new", "M4 5h16v14H4z M12 9v6 M9 12h6"),
    ("running", "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10"),
    ("prompt", "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10"),
    ("ended", "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10"),
    ("starting", "M12 7a5 5 0 1 1-5 5"),
    ("waiting", "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17 M12 7.8v4.8 M12 16v.3"),
    ("done", "M12 6a6 6 0 1 0 0 12 6 6 0 0 0 0-12 M12 10.9a1.1 1.1 0 1 0 0 2.2 1.1 1.1 0 0 0 0-2.2"),
    ("failed", "M7.5 7.5l9 9 M16.5 7.5l-9 9"),
    ("unknown", "M12 17v.5 M9 9a3 3 0 1 1 4 3c-.8.4-1 1-1 2"),
    ("dot", "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10"),
    ("pause", "M9 6v12 M15 6v12"),
    ("archive", "M4 5h16v4H4z M6 9v10h12V9 M10 13h4"),
    ("fit", "M4 9V4h5 M15 4h5v5 M20 15v5h-5 M9 20H4v-5"),
    ("plan", "M7 5a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M7 15a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M7 9v6 M11 7h9 M11 17h9 M14 12h6"),
    // An objective's marks (plan.rs): the others are the terminals' own.
    ("o-pending", "M12 6a6 6 0 1 0 0 12 6 6 0 0 0 0-12"),
    ("o-waits", "M8 4h8 M8 20h8 M9 4c0 5 6 5 6 8s-6 3-6 8 M15 4c0 5-6 5-6 8s6 3 6 8"),
    ("o-mine", "M12 4a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7 M5 20c1-4 4-6 7-6s6 2 7 6"),
    ("o-blocked", "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16 M8 12h8"),
    ("o-cancelled", "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16 M6.5 17.5l11-11"),
];

fn path(name: &str) -> Option<gsk::Path> {
    PATHS.iter().find(|(known, _)| *known == name).and_then(|(_, path)| gsk::Path::parse(path).ok())
}

pub fn known(name: &str) -> bool {
    PATHS.iter().any(|(known, _)| *known == name)
}

/// The picture of this name, `size` wide. The states of a terminal differ in shape, not only in colour:
/// full while something runs, a ring at the prompt, a broken ring once it has ended; an agent that starts, asks, waits
/// for its next prompt or failed has one each.
pub fn icon(name: &str, size: i32) -> gtk::DrawingArea {
    let area = gtk::DrawingArea::new();
    area.set_content_width(size);
    area.set_content_height(size);
    area.set_halign(gtk::Align::Center);
    area.set_valign(gtk::Align::Center);
    area.set_can_target(false); // what it stands on is what is pressed
    area.add_css_class("abel-icon");
    let (path, full, broken) = (path(name), matches!(name, "running" | "dot"), name == "ended");
    area.set_draw_func(move |area, cr, width, height| {
        let Some(path) = &path else { return };
        let (colour, side) = (area.color(), f64::from(width.min(height)));
        cr.translate((f64::from(width) - side) / 2.0, (f64::from(height) - side) / 2.0);
        cr.scale(side / 24.0, side / 24.0);
        cr.set_source_rgba(f64::from(colour.red()), f64::from(colour.green()), f64::from(colour.blue()), f64::from(colour.alpha()));
        cr.set_line_width(if size < 14 { 2.6 } else { 1.6 });
        cr.set_line_cap(gtk::cairo::LineCap::Round);
        cr.set_line_join(gtk::cairo::LineJoin::Round);
        if broken {
            cr.set_dash(&[0.4, 4.85], 0.0);
        }
        path.to_cairo(cr);
        let _ = if full { cr.fill() } else { cr.stroke() };
    });
    area
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_picture_can_be_drawn_and_stays_in_its_field() {
        for (name, text) in PATHS {
            let path = path(name).unwrap_or_else(|| panic!("{name}: {text}"));
            let bounds = path.bounds().unwrap_or_else(|| panic!("{name} is empty"));
            assert!(bounds.x() >= 2.0 && bounds.y() >= 2.0 && bounds.x() + bounds.width() <= 22.0 && bounds.y() + bounds.height() <= 22.0, "{name}: {bounds:?}");
            assert_eq!(PATHS.iter().filter(|(other, _)| *other == name).count(), 1, "{name}");
        }
    }

    #[test]
    fn the_core_names_only_pictures_that_are_here() {
        let core = include_str!("../../core/src/abel_core/pages.py");
        let names = core.split_once("\nICONS = (").and_then(|(_, rest)| rest.split_once(')')).map(|(names, _)| names).expect("ICONS");
        assert!(names.split(',').all(|name| known(name.trim().trim_matches('"'))), "{names}");
    }

    #[test]
    fn the_window_draws_its_own_signs_not_letters() {
        assert!(known("plus") && known("minus") && known("close"));
        for (file, text) in [("map_view", include_str!("map_view.rs")), ("lines_view", include_str!("lines_view.rs")), ("page_view", include_str!("page_view.rs"))] {
            for glyph in ["with_label(\"+\")", "with_label(\"−\")", "with_label(\"×\")"] {
                assert!(!text.contains(glyph), "{file} still writes {glyph}");
            }
        }
    }
}
