//! What Mr. Kiri knows about the desktop, and where on it he can be.
//!
//! The facts come from Hyprland (the lists of windows and monitors, and its stream of events);
//! this file only reads what Hyprland printed and does arithmetic on it, so all of it is unit
//! tested. Of a window he keeps its place, size and class, never its title: a title is what the
//! user is reading or writing, and he has no use for it.
//!
//! His places ("spots"):
//! - on a window: standing on its top edge, when there is room above it for him;
//! - on the floor: the bottom-right corner of a monitor.
//!
//! The rules, as the owner described them: when a window opens he goes to stand on it; when it is
//! too big for that and is not a floating window, he goes to the other monitor; he can be sent
//! away from where he is ("not here"), and he does not come back to a window he was sent away from.

use serde::Deserialize;

/// A rectangle on the whole desktop: x, y, width, height.
pub type Area = (i32, i32, i32, i32);

#[derive(Debug, Clone, PartialEq)]
pub struct Window {
    /// Hyprland's id for the window, without the "0x" in front.
    pub address: String,
    pub class: String,
    pub area: Area,
    pub floating: bool,
    pub fullscreen: bool,
    pub workspace: i64,
    /// Mapped and not hidden (a hidden window is, for example, the unseen one of a group).
    pub shown: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Monitor {
    pub name: String,
    pub area: Area,
    /// Room taken by bars at the left, top, right and bottom.
    pub reserved: (i32, i32, i32, i32),
    pub workspace: i64,
    /// The special ("scratchpad") workspace shown on top, if one is open.
    pub special: Option<i64>,
    /// The monitor the user is working on.
    pub focused: bool,
}

#[derive(Deserialize)]
struct RawWorkspace {
    #[serde(default)]
    id: Option<i64>,
}

#[derive(Deserialize)]
struct RawWindow {
    address: String,
    #[serde(default)]
    class: String,
    at: (i32, i32),
    size: (i32, i32),
    #[serde(default)]
    floating: bool,
    #[serde(default)]
    fullscreen: serde_json::Value,
    workspace: RawWorkspace,
    #[serde(default)]
    mapped: bool,
    #[serde(default)]
    hidden: bool,
}

#[derive(Deserialize)]
struct RawMonitor {
    name: String,
    x: i32,
    y: i32,
    width: i32,
    height: i32,
    #[serde(default)]
    reserved: Option<(i32, i32, i32, i32)>,
    #[serde(rename = "activeWorkspace")]
    active: RawWorkspace,
    #[serde(rename = "specialWorkspace", default)]
    special: Option<RawWorkspace>,
    #[serde(default)]
    focused: bool,
}

fn plain(text: &str, most: usize) -> String {
    text.chars().filter(|c| !c.is_control()).take(most).collect()
}

/// The windows from `hyprctl clients -j`. Anything unreadable gives an empty list.
pub fn parse_windows(json: &str) -> Vec<Window> {
    let raw: Vec<RawWindow> = serde_json::from_str(json).unwrap_or_default();
    raw.into_iter()
        .filter(|w| w.size.0 > 0 && w.size.1 > 0)
        .map(|w| Window {
            address: plain(w.address.trim_start_matches("0x"), 32),
            class: plain(&w.class, 80),
            area: (w.at.0, w.at.1, w.size.0, w.size.1),
            floating: w.floating,
            // Older versions print true or false, newer ones a number (0: not fullscreen).
            fullscreen: w.fullscreen.as_bool().unwrap_or_else(|| w.fullscreen.as_i64().unwrap_or(0) != 0),
            workspace: w.workspace.id.unwrap_or(0),
            shown: w.mapped && !w.hidden,
        })
        .collect()
}

/// The monitors from `hyprctl monitors -j`.
pub fn parse_monitors(json: &str) -> Vec<Monitor> {
    let raw: Vec<RawMonitor> = serde_json::from_str(json).unwrap_or_default();
    raw.into_iter()
        .filter(|m| m.width > 0 && m.height > 0)
        .map(|m| Monitor {
            name: plain(&m.name, 32),
            area: (m.x, m.y, m.width, m.height),
            reserved: m.reserved.unwrap_or((0, 0, 0, 0)),
            workspace: m.active.id.unwrap_or(0),
            special: m.special.and_then(|s| s.id).filter(|id| *id != 0),
            focused: m.focused,
        })
        .collect()
}

/// Something Hyprland reported that matters to him.
#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    /// A window opened (its address).
    Opened(String),
    Closed(String),
    /// Something else changed the layout: a workspace switch, a window moved, floated or went
    /// fullscreen, a monitor came or went. He looks at the desktop again.
    Changed,
}

/// One line of Hyprland's event stream, e.g. `openwindow>>55d0c0a1b2c0,2,kitty,~`.
pub fn parse_event(line: &str) -> Option<Event> {
    let (name, data) = line.trim_end().split_once(">>")?;
    let address = || {
        let first = data.split(',').next().unwrap_or("");
        let clean = first.trim_start_matches("0x");
        (!clean.is_empty() && clean.len() <= 32 && clean.bytes().all(|b| b.is_ascii_hexdigit())).then(|| clean.to_string())
    };
    match name {
        "openwindow" => address().map(Event::Opened),
        "closewindow" => address().map(Event::Closed),
        "workspace" | "workspacev2" | "focusedmon" | "focusedmonv2" | "movewindow" | "movewindowv2" | "changefloatingmode" | "fullscreen"
        | "monitoradded" | "monitoraddedv2" | "monitorremoved" | "monitorremovedv2" | "activespecial" | "activespecialv2" | "moveworkspace"
        | "moveworkspacev2" => Some(Event::Changed),
        _ => None, // focus changes, titles and the rest: none of his business
    }
}

/// Is this line of Hyprland's event stream something the user did (changed focus, switched
/// workspace, opened or closed a window)? Things programs do by themselves, like a video player
/// changing its window's title, are not a sign that anyone is there.
pub fn is_user_action(line: &str) -> bool {
    let name = line.split_once(">>").map_or("", |(name, _)| name);
    matches!(
        name,
        "activewindow" | "activewindowv2" | "workspace" | "workspacev2" | "focusedmon" | "focusedmonv2" | "openwindow" | "closewindow" | "movewindow"
            | "movewindowv2" | "changefloatingmode" | "fullscreen" | "activespecial" | "activespecialv2" | "submap" | "activelayout" | "togglegroup"
            | "moveintogroup" | "moveoutofgroup" | "pin"
    )
}

/// Which monitor holds most of this area.
pub fn monitor_of(area: Area, monitors: &[Monitor]) -> Option<&Monitor> {
    let centre = (area.0 + area.2 / 2, area.1 + area.3 / 2);
    monitors.iter().find(|m| centre.0 >= m.area.0 && centre.0 < m.area.0 + m.area.2 && centre.1 >= m.area.1 && centre.1 < m.area.1 + m.area.3)
}

/// Can the user see this window right now: shown, and on the workspace its monitor displays.
pub fn on_screen(window: &Window, monitors: &[Monitor]) -> bool {
    window.shown && monitor_of(window.area, monitors).is_some_and(|m| m.workspace == window.workspace || m.special == Some(window.workspace))
}

/// His body, measured in his picture: the picture's size, and where the visible figure is inside
/// it (so that his feet, not the picture's empty edge, stand on a window).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Body {
    pub size: (i32, i32),
    /// The visible figure inside the picture: x, y, width, height.
    pub figure: Area,
}

impl Body {
    fn feet(self) -> i32 {
        self.figure.1 + self.figure.3
    }
}

/// A place for him: the monitor, and his picture's top-left corner on it.
#[derive(Debug, Clone, PartialEq)]
pub struct Spot {
    pub monitor: String,
    pub x: i32,
    pub y: i32,
    /// The window he stands on, if he stands on one.
    pub on: Option<String>,
}

const EDGE_INSET: i32 = 24;

/// Where he stands on top of `window`, or None when there is no room above it for him (a window
/// that fills the screen, or one whose top is behind a bar) or the window cannot be seen.
pub fn perch(window: &Window, monitors: &[Monitor], body: Body) -> Option<Spot> {
    if window.fullscreen || !on_screen(window, monitors) {
        return None;
    }
    let monitor = monitor_of(window.area, monitors)?;
    let (wx, wy, ww, _) = window.area;
    // His feet on the window's top edge: the figure's lowest row sits at the window's first row.
    let y = wy - body.feet();
    let head = y + body.figure.1;
    if head < monitor.area.1 + monitor.reserved.1 {
        return None; // his head would be behind the bar, or off the top of the screen
    }
    // Towards the right end of the edge, like sitting on a corner, and never hanging off either side.
    let figure_right = body.figure.0 + body.figure.2;
    let wanted = wx + ww - EDGE_INSET - figure_right;
    let x = wanted.max(wx - body.figure.0).min(wx + ww - figure_right).max(wx - body.figure.0);
    if ww < body.figure.2 {
        return None; // narrower than he is
    }
    Some(Spot { monitor: monitor.name.clone(), x: x - monitor.area.0, y: y - monitor.area.1, on: Some(window.address.clone()) })
}

/// His place on the floor of a monitor: the bottom-right corner, above a bar if there is one.
pub fn floor(monitor: &Monitor, body: Body, margin: i32) -> Spot {
    let (_, _, width, height) = monitor.area;
    let x = width - monitor.reserved.2 - margin - body.size.0;
    let y = height - monitor.reserved.3 - margin - body.size.1;
    Spot { monitor: monitor.name.clone(), x: x.max(0), y: y.max(0), on: None }
}

/// The three places on a monitor's floor: the right corner (his usual one), the middle, the left corner.
pub fn floor_spots(monitor: &Monitor, body: Body, margin: i32) -> [Spot; 3] {
    let right = floor(monitor, body, margin);
    let left = Spot { x: (monitor.reserved.0 + margin).min(right.x), ..right.clone() };
    let middle = Spot { x: (left.x + right.x) / 2, ..right.clone() };
    [right, middle, left]
}

/// Everywhere he could be right now: on every window he can stand on (never one he was sent away
/// from), and on the floor of every monitor.
pub fn wander_spots(windows: &[Window], monitors: &[Monitor], body: Body, unwanted: &[String], margin: i32) -> Vec<Spot> {
    let on_windows = windows.iter().filter(|w| !unwanted.contains(&w.address)).filter_map(|w| perch(w, monitors, body));
    on_windows.chain(monitors.iter().flat_map(|m| floor_spots(m, body, margin))).collect()
}

/// Where he wanders to next: any spot but his own, picked at random. A spot on the monitor the user
/// is working on is three times as likely as one elsewhere, and a window twice as likely as a
/// piece of floor: he likes company and a seat. `random(n)` returns a number below `n`.
pub fn pick_wander(spots: &[Spot], here: &Spot, monitors: &[Monitor], random: &mut dyn FnMut(u32) -> u32) -> Option<Spot> {
    let focused = monitors.iter().find(|m| m.focused).map(|m| m.name.as_str());
    let weight = |spot: &Spot| (if Some(spot.monitor.as_str()) == focused { 3 } else { 1 }) * (if spot.on.is_some() { 2 } else { 1 });
    let others: Vec<&Spot> = spots.iter().filter(|s| *s != here).collect();
    let total: u32 = others.iter().map(|s| weight(s)).sum();
    if total == 0 {
        return None;
    }
    let mut ticket = random(total);
    for spot in others {
        if ticket < weight(spot) {
            return Some(spot.clone());
        }
        ticket -= weight(spot);
    }
    None
}

/// The farthest he walks; anything longer is a teleport.
pub const WALK_MAX: i32 = 900;
const WALK_MIN: i32 = 12;

/// Can he simply walk from `here` to `to`? Only along one level: the same monitor, the same height,
/// and either both on the floor or both on the same window. Returns how far, in pixels (negative:
/// to the left).
pub fn walk(here: &Spot, to: &Spot) -> Option<i32> {
    let distance = to.x - here.x;
    let level = here.monitor == to.monitor && here.y == to.y && here.on == to.on;
    (level && distance.abs() >= WALK_MIN && distance.abs() <= WALK_MAX).then_some(distance)
}

/// Is a fullscreen window showing on this monitor? Then he gets out of the way entirely.
pub fn fullscreen_on(monitor: &str, windows: &[Window], monitors: &[Monitor]) -> bool {
    windows.iter().any(|w| w.fullscreen && on_screen(w, monitors) && monitor_of(w.area, monitors).is_some_and(|m| m.name == monitor))
}

/// Keeps track of whether the user is there, from what the avatar can see: the mouse pointer
/// moving, and things happening on the desktop. Times are in milliseconds from any fixed start.
#[derive(Debug, Default)]
pub struct Presence {
    pointer: Option<(i32, i32)>,
    last_sign: u64,
}

impl Presence {
    /// The pointer is here now. Returns true when that is a sign of life (it moved).
    pub fn pointer_at(&mut self, pointer: (i32, i32), now: u64) -> bool {
        let moved = self.pointer.is_some_and(|before| before != pointer);
        self.pointer = Some(pointer);
        if moved || self.last_sign == 0 {
            self.last_sign = now.max(1);
        }
        moved
    }

    /// Something happened on the desktop (a window opened, the focus changed, ...).
    pub fn something_happened(&mut self, now: u64) {
        self.last_sign = now.max(1);
    }

    /// Has there been no sign of the user for `quiet` milliseconds?
    pub fn away(&self, now: u64, quiet: u64) -> bool {
        self.last_sign != 0 && now.saturating_sub(self.last_sign) >= quiet
    }
}

/// Where he goes when `opened` appears, if anywhere: onto it when he can stand there; to another
/// monitor's floor when the window is too big to stand on, is not floating, and has landed on the
/// monitor he is on (it took his place). Windows he was sent away from are left alone.
pub fn after_open(opened: &Window, monitors: &[Monitor], body: Body, here: &Spot, unwanted: &[String], margin: i32) -> Option<Spot> {
    if unwanted.contains(&opened.address) || !on_screen(opened, monitors) {
        return None;
    }
    if let Some(spot) = perch(opened, monitors, body) {
        return Some(spot);
    }
    let its_monitor = monitor_of(opened.area, monitors)?;
    if opened.floating || its_monitor.name != here.monitor {
        return None;
    }
    monitors.iter().find(|m| m.name != here.monitor).map(|other| floor(other, body, margin))
}

/// What became of the place he is in.
#[derive(Debug, Clone, PartialEq)]
pub enum Standing {
    /// Still fine.
    Same,
    /// The window he stands on moved or was resized: his place on it is now here.
    Shifted(Spot),
    /// The window is gone, hidden, too big now, or his monitor was unplugged.
    Lost,
}

pub fn standing(here: &Spot, windows: &[Window], monitors: &[Monitor], body: Body) -> Standing {
    if !monitors.iter().any(|m| m.name == here.monitor) {
        return Standing::Lost;
    }
    let Some(address) = here.on.as_ref() else { return Standing::Same };
    match windows.iter().find(|w| &w.address == address).and_then(|w| perch(w, monitors, body)) {
        Some(now) if &now == here => Standing::Same,
        Some(now) => Standing::Shifted(now),
        None => Standing::Lost,
    }
}

/// Where he goes when he is told "not here": the first of these that is not where he is now:
/// another window he can stand on (never one he was sent away from), the floor of another
/// monitor, the floor of his own.
pub fn away(here: &Spot, windows: &[Window], monitors: &[Monitor], body: Body, unwanted: &[String], margin: i32) -> Option<Spot> {
    let on_windows = windows.iter().filter(|w| !unwanted.contains(&w.address) && here.on.as_ref() != Some(&w.address)).filter_map(|w| perch(w, monitors, body));
    let other_floors = monitors.iter().filter(|m| m.name != here.monitor).map(|m| floor(m, body, margin));
    let own_floor = monitors.iter().filter(|m| m.name == here.monitor).map(|m| floor(m, body, margin));
    on_windows.chain(other_floors).chain(own_floor).find(|spot| spot != here)
}

#[cfg(test)]
mod tests {
    use super::*;

    const BODY: Body = Body { size: (240, 384), figure: (62, 8, 110, 355) }; // his idle picture
    const MARGIN: i32 = 24;

    fn monitors() -> Vec<Monitor> {
        vec![
            Monitor { name: "DP-2".into(), area: (0, 0, 1920, 1080), reserved: (0, 24, 0, 0), workspace: 2, special: None, focused: false },
            Monitor { name: "HDMI-A-2".into(), area: (1920, 0, 1920, 1080), reserved: (0, 24, 0, 0), workspace: 11, special: None, focused: true },
        ]
    }

    fn window(address: &str, area: Area, floating: bool, workspace: i64) -> Window {
        Window { address: address.into(), class: "app".into(), area, floating, fullscreen: false, workspace, shown: true }
    }

    fn tiled(address: &str, workspace: i64) -> Window {
        let x = if workspace >= 10 { 1942 } else { 22 };
        window(address, (x, 46, 1876, 1012), false, workspace)
    }

    fn floor_of(name: &str) -> Spot {
        floor(monitors().iter().find(|m| m.name == name).unwrap(), BODY, MARGIN)
    }

    #[test]
    fn hyprlands_lists_are_read_and_titles_are_not_kept() {
        let windows = parse_windows(
            r#"[{"address": "0x55d0c0a1b2c0", "mapped": true, "hidden": false, "at": [22, 46], "size": [1876, 1012],
                 "workspace": {"id": 2, "name": "2"}, "floating": false, "monitor": 1, "class": "kitty",
                 "title": "secret-plans.txt - editor", "fullscreen": 0, "pid": 4242},
                {"address": "0xabc", "mapped": true, "hidden": true, "at": [0, 0], "size": [10, 10], "workspace": {"id": 3}, "floating": true, "fullscreen": true},
                {"address": "0xdef", "mapped": true, "at": [0, 0], "size": [0, 0], "workspace": {"id": 3}}]"#,
        );
        assert_eq!(windows.len(), 2); // the one without a size is no window to stand on
        assert_eq!(windows[0], Window { address: "55d0c0a1b2c0".into(), class: "kitty".into(), area: (22, 46, 1876, 1012), floating: false, fullscreen: false, workspace: 2, shown: true });
        assert!(windows[1].fullscreen && windows[1].floating && !windows[1].shown);
        assert!(!format!("{windows:?}").contains("secret"));

        let found = parse_monitors(
            r#"[{"id": 0, "name": "HDMI-A-2", "x": 1920, "y": 0, "width": 1920, "height": 1080, "reserved": [0, 24, 0, 0],
                 "activeWorkspace": {"id": 11, "name": "11"}, "specialWorkspace": {"address": "", "name": ""}, "focused": true},
                {"id": 1, "name": "DP-2", "x": 0, "y": 0, "width": 1920, "height": 1080,
                 "activeWorkspace": {"id": 2}, "specialWorkspace": {"id": -98, "name": "special:magic"}}]"#,
        );
        assert_eq!(found[0], Monitor { name: "HDMI-A-2".into(), area: (1920, 0, 1920, 1080), reserved: (0, 24, 0, 0), workspace: 11, special: None, focused: true });
        assert_eq!((found[1].reserved, found[1].special, found[1].focused), ((0, 0, 0, 0), Some(-98), false));
        for bad in ["", "not json", "{}", r#"[{"address": 5}]"#] {
            assert!(parse_windows(bad).is_empty() && parse_monitors(bad).is_empty(), "{bad}");
        }
    }

    #[test]
    fn events_that_matter_are_recognised() {
        assert_eq!(parse_event("openwindow>>55d0c0a1b2c0,2,kitty,my secret title\n"), Some(Event::Opened("55d0c0a1b2c0".into())));
        assert_eq!(parse_event("closewindow>>55d0c0a1b2c0"), Some(Event::Closed("55d0c0a1b2c0".into())));
        for line in ["workspacev2>>3,3", "movewindowv2>>55d0,3,3", "changefloatingmode>>55d0,1", "fullscreen>>1", "monitorremoved>>DP-2", "focusedmonv2>>DP-2,2"] {
            assert_eq!(parse_event(line), Some(Event::Changed), "{line}");
        }
        for line in ["activewindow>>kitty,some title", "activewindowv2>>55d0", "windowtitle>>55d0", "openwindow>>", "openwindow>>not-hex,2,x,y", "garbage", ""] {
            assert_eq!(parse_event(line), None, "{line}");
        }
    }

    #[test]
    fn only_what_the_user_does_counts_as_a_sign_of_life() {
        for line in ["activewindowv2>>55d0", "workspacev2>>3,3", "openwindow>>55d0,2,kitty,x", "closewindow>>55d0", "fullscreen>>1", "focusedmon>>DP-2,2"] {
            assert!(is_user_action(line), "{line}");
        }
        // A player updating its title, a program asking for attention, the screen list changing: not the user.
        for line in ["windowtitle>>55d0", "windowtitlev2>>55d0,Song 2 of 12", "urgent>>55d0", "monitoradded>>DP-3", "configreloaded>>", "garbage", ""] {
            assert!(!is_user_action(line), "{line}");
        }
    }

    #[test]
    fn he_stands_on_the_top_edge_of_a_floating_window_near_its_right_end() {
        let dolphin = window("f1", (400, 500, 900, 500), true, 2);
        let spot = perch(&dolphin, &monitors(), BODY).unwrap();
        assert_eq!(spot.monitor, "DP-2");
        assert_eq!(spot.y + 8 + 355, 500); // his feet are on the window's top edge
        assert_eq!(spot.x + 62 + 110, 400 + 900 - 24); // a little in from the window's right end
        assert_eq!(spot.on.as_deref(), Some("f1"));
    }

    #[test]
    fn places_are_given_on_the_windows_own_monitor() {
        let on_second = window("f2", (1920 + 300, 600, 800, 300), true, 11);
        let spot = perch(&on_second, &monitors(), BODY).unwrap();
        assert_eq!(spot.monitor, "HDMI-A-2");
        assert_eq!(spot.x + 62 + 110, 300 + 800 - 24); // counted from that monitor's own corner
    }

    #[test]
    fn there_is_no_standing_on_a_window_without_room_above_it() {
        let all = monitors();
        assert_eq!(perch(&tiled("t1", 2), &all, BODY), None); // fills the screen
        assert_eq!(perch(&window("f", (100, 378, 600, 300), true, 2), &all, BODY), None); // his head would be one pixel behind the bar
        assert!(perch(&window("f", (100, 379, 600, 300), true, 2), &all, BODY).is_some()); // just enough room
        assert_eq!(perch(&window("f", (100, 600, 80, 300), true, 2), &all, BODY), None); // narrower than he is
        let mut full = window("f", (0, 0, 1920, 1080), true, 2);
        full.fullscreen = true;
        assert_eq!(perch(&full, &all, BODY), None);
    }

    #[test]
    fn windows_the_user_cannot_see_are_not_places() {
        let all = monitors();
        assert_eq!(perch(&window("f", (400, 500, 900, 500), true, 7), &all, BODY), None); // on a workspace that is not shown
        let mut hidden = window("f", (400, 500, 900, 500), true, 2);
        hidden.shown = false;
        assert_eq!(perch(&hidden, &all, BODY), None);
        assert_eq!(perch(&window("f", (9000, 500, 900, 500), true, 2), &all, BODY), None); // on no monitor at all
        let mut with_special = monitors();
        with_special[0].special = Some(-98);
        assert!(perch(&window("f", (400, 500, 900, 500), true, -98), &with_special, BODY).is_some()); // an open scratchpad counts
    }

    #[test]
    fn a_small_window_keeps_him_inside_its_edges() {
        let narrow = window("f", (500, 600, 120, 300), true, 2);
        let spot = perch(&narrow, &monitors(), BODY).unwrap();
        let (left, right) = (spot.x + 62, spot.x + 62 + 110);
        assert!(left >= 500 && right <= 620, "{left}..{right}");
    }

    #[test]
    fn the_floor_is_the_bottom_right_corner_above_a_bar() {
        assert_eq!(floor_of("DP-2"), Spot { monitor: "DP-2".into(), x: 1920 - 24 - 240, y: 1080 - 24 - 384, on: None });
        let docked = Monitor { name: "X".into(), area: (0, 0, 1920, 1080), reserved: (0, 24, 60, 70), workspace: 1, special: None, focused: false };
        assert_eq!(floor(&docked, BODY, 24), Spot { monitor: "X".into(), x: 1920 - 60 - 24 - 240, y: 1080 - 70 - 24 - 384, on: None });
        let tiny = Monitor { name: "T".into(), area: (0, 0, 200, 200), reserved: (0, 0, 0, 0), workspace: 1, special: None, focused: false };
        assert_eq!((floor(&tiny, BODY, 24).x, floor(&tiny, BODY, 24).y), (0, 0));
    }

    fn dice(seed: u32) -> impl FnMut(u32) -> u32 {
        let mut state = seed;
        move |n: u32| {
            state = state.wrapping_mul(1664525).wrapping_add(1013904223);
            (state >> 8) % n.max(1)
        }
    }

    #[test]
    fn a_monitors_floor_has_three_places() {
        let [right, middle, left] = floor_spots(&monitors()[0], BODY, MARGIN);
        assert_eq!(right, floor_of("DP-2"));
        assert_eq!((left.x, left.y), (24, right.y));
        assert_eq!(middle.x, (24 + right.x) / 2);
        assert!(left.x < middle.x && middle.x < right.x);
    }

    #[test]
    fn he_can_wander_to_windows_and_floors_but_not_where_he_is_or_was_sent_from() {
        let all = monitors();
        let (a, b) = (window("a", (400, 500, 900, 500), true, 2), window("b", (2300, 600, 700, 400), true, 11));
        let spots = wander_spots(&[a.clone(), b.clone(), tiled("t", 2)], &all, BODY, &["b".into()], MARGIN);
        assert_eq!(spots.len(), 1 + 6); // one window he may stand on, three floor places on each monitor
        assert!(spots.iter().all(|s| s.on.as_deref() != Some("b") && s.on.as_deref() != Some("t")));
        let here = floor_of("DP-2");
        for seed in 0..200 {
            let to = pick_wander(&spots, &here, &all, &mut dice(seed)).unwrap();
            assert_ne!(to, here);
        }
        assert_eq!(pick_wander(std::slice::from_ref(&here), &here, &all, &mut dice(1)), None); // nowhere else to go
        assert_eq!(pick_wander(&[], &here, &all, &mut dice(1)), None);
    }

    #[test]
    fn he_prefers_the_monitor_in_use_and_a_window_to_the_floor() {
        let all = monitors(); // HDMI-A-2 is the one in use
        let a = window("a", (400, 500, 900, 500), true, 2); // a window on the other monitor
        let spots = wander_spots(&[a], &all, BODY, &[], MARGIN);
        let here = Spot { monitor: "nowhere".into(), x: 0, y: 0, on: None };
        let (mut in_use, mut on_window) = (0, 0);
        for seed in 0..3000 {
            let to = pick_wander(&spots, &here, &all, &mut dice(seed)).unwrap();
            in_use += (to.monitor == "HDMI-A-2") as u32;
            on_window += to.on.is_some() as u32;
        }
        // Weights: 3 floor places in use (3 each), 3 elsewhere (1 each), 1 window elsewhere (2): 9, 3 and 2 of 14.
        assert!((1700..2150).contains(&in_use), "{in_use}");
        assert!((330..530).contains(&on_window), "{on_window}");
    }

    #[test]
    fn he_walks_only_short_level_stretches() {
        let [right, middle, left] = floor_spots(&monitors()[0], BODY, MARGIN);
        assert_eq!(walk(&right, &middle), Some(middle.x - right.x)); // to the left: negative
        assert!(walk(&right, &middle).unwrap() < 0 && walk(&left, &middle).unwrap() > 0);
        assert_eq!(walk(&right, &left), None); // across the whole screen: too far, a teleport
        assert_eq!(walk(&right, &right), None);
        assert_eq!(walk(&right, &floor_of("HDMI-A-2")), None); // another monitor
        let on_a = Spot { monitor: "DP-2".into(), x: right.x - 200, y: right.y, on: Some("a".into()) };
        assert_eq!(walk(&right, &on_a), None); // from the floor onto a window, even at the same height
        let further = Spot { x: on_a.x - 300, ..on_a.clone() };
        assert_eq!(walk(&on_a, &further), Some(-300)); // along the same window's edge
        assert_eq!(walk(&right, &Spot { y: right.y - 50, x: right.x - 100, ..right.clone() }), None); // another height
    }

    #[test]
    fn a_fullscreen_window_counts_only_where_and_when_it_is_shown() {
        let all = monitors();
        let mut game = window("g", (1920, 0, 1920, 1080), false, 11);
        game.fullscreen = true;
        assert!(fullscreen_on("HDMI-A-2", &[game.clone()], &all));
        assert!(!fullscreen_on("DP-2", &[game.clone()], &all));
        let mut elsewhere = game.clone();
        elsewhere.workspace = 14; // fullscreen on a workspace that is not shown
        assert!(!fullscreen_on("HDMI-A-2", &[elsewhere], &all));
        assert!(!fullscreen_on("HDMI-A-2", &[tiled("t", 11)], &all));
    }

    #[test]
    fn the_user_is_away_after_a_quiet_while_and_back_at_any_sign() {
        let mut presence = Presence::default();
        assert!(!presence.away(1_000_000, 300_000)); // nothing known yet: not "away"
        assert!(!presence.pointer_at((10, 10), 1_000)); // the first look is not a movement
        assert!(!presence.away(200_000, 300_000));
        assert!(!presence.pointer_at((10, 10), 250_000)); // still there, not moving
        assert!(presence.away(301_000, 300_000));
        assert!(presence.pointer_at((11, 10), 400_000)); // it moved: a sign of life
        assert!(!presence.away(401_000, 300_000));
        assert!(presence.away(700_000, 300_000));
        presence.something_happened(700_500); // a window opened: someone is there
        assert!(!presence.away(701_000, 300_000));
        assert!(!presence.away(0, 300_000)); // a clock that went backwards does not panic or fake an absence
    }

    #[test]
    fn a_new_window_he_can_stand_on_gets_him() {
        let dolphin = window("f1", (400, 500, 900, 500), true, 2);
        let spot = after_open(&dolphin, &monitors(), BODY, &floor_of("HDMI-A-2"), &[], MARGIN).unwrap();
        assert_eq!(spot.on.as_deref(), Some("f1"));
    }

    #[test]
    fn a_big_tiled_window_on_his_monitor_sends_him_to_the_other_one() {
        let spot = after_open(&tiled("t1", 2), &monitors(), BODY, &floor_of("DP-2"), &[], MARGIN).unwrap();
        assert_eq!(spot, floor_of("HDMI-A-2"));
    }

    #[test]
    fn a_big_tiled_window_elsewhere_does_not_move_him() {
        assert_eq!(after_open(&tiled("t1", 2), &monitors(), BODY, &floor_of("HDMI-A-2"), &[], MARGIN), None);
    }

    #[test]
    fn with_one_monitor_a_big_window_leaves_him_where_he_is() {
        let one = vec![monitors().remove(0)];
        assert_eq!(after_open(&tiled("t1", 2), &one, BODY, &floor_of("DP-2"), &[], MARGIN), None);
    }

    #[test]
    fn windows_he_was_sent_away_from_and_unseen_ones_are_ignored() {
        let dolphin = window("f1", (400, 500, 900, 500), true, 2);
        assert_eq!(after_open(&dolphin, &monitors(), BODY, &floor_of("DP-2"), &["f1".into()], MARGIN), None);
        assert_eq!(after_open(&window("f9", (400, 500, 900, 500), true, 5), &monitors(), BODY, &floor_of("DP-2"), &[], MARGIN), None);
        // A floating window with no room above it (a tall dialog) is not "too big and tiled": he stays.
        assert_eq!(after_open(&window("f3", (100, 60, 600, 900), true, 2), &monitors(), BODY, &floor_of("DP-2"), &[], MARGIN), None);
    }

    #[test]
    fn his_place_is_checked_against_what_the_desktop_looks_like_now() {
        let all = monitors();
        let dolphin = window("f1", (400, 500, 900, 500), true, 2);
        let here = perch(&dolphin, &all, BODY).unwrap();
        assert_eq!(standing(&here, &[dolphin.clone()], &all, BODY), Standing::Same);

        let moved = window("f1", (300, 620, 900, 380), true, 2);
        let Standing::Shifted(now) = standing(&here, &[moved], &all, BODY) else { panic!("expected a shift") };
        assert_eq!((now.x, now.y), (here.x - 100, here.y + 120));

        assert_eq!(standing(&here, &[], &all, BODY), Standing::Lost); // closed
        assert_eq!(standing(&here, &[window("f1", (400, 500, 900, 500), true, 9)], &all, BODY), Standing::Lost); // moved to another workspace
        assert_eq!(standing(&here, &[window("f1", (22, 46, 1876, 1012), false, 2)], &all, BODY), Standing::Lost); // tiled: too big now
        assert_eq!(standing(&floor_of("DP-2"), &[], &all, BODY), Standing::Same); // the floor does not go away
        assert_eq!(standing(&floor_of("DP-2"), &[], &all[1..], BODY), Standing::Lost); // unless its monitor does
    }

    #[test]
    fn sent_away_he_picks_another_window_then_another_monitor_then_his_own_floor() {
        let all = monitors();
        let (a, b) = (window("a", (400, 500, 900, 500), true, 2), window("b", (2300, 600, 700, 400), true, 11));
        let on_a = perch(&a, &all, BODY).unwrap();
        // Another window he can stand on comes first.
        assert_eq!(away(&on_a, &[a.clone(), b.clone()], &all, BODY, &["a".into()], MARGIN).unwrap().on.as_deref(), Some("b"));
        // No other window: the other monitor's floor.
        assert_eq!(away(&on_a, &[a.clone()], &all, BODY, &["a".into()], MARGIN), Some(floor_of("HDMI-A-2")));
        // From a floor: the other monitor's floor, never a window he was sent away from.
        assert_eq!(away(&floor_of("DP-2"), &[a.clone()], &all, BODY, &["a".into()], MARGIN), Some(floor_of("HDMI-A-2")));
        // One monitor, standing on a window: down to the floor.
        let one = vec![all[0].clone()];
        assert_eq!(away(&on_a, &[a.clone()], &one, BODY, &["a".into()], MARGIN), Some(floor_of("DP-2")));
        // One monitor and already on its floor: nowhere else to go.
        assert_eq!(away(&floor_of("DP-2"), &[], &one, BODY, &[], MARGIN), None);
    }
}
