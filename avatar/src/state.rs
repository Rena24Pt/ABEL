//! The little the avatar remembers between runs (the chat box's size, which corner she is in),
//! and two small helpers that have no better home.

use std::path::PathBuf;

/// The chat box's size limits: its width, and the height of its list of messages.
pub const CHAT_WIDTH: (i32, i32) = (300, 720);
pub const CHAT_HEIGHT: (i32, i32) = (140, 800);

/// A chat box size kept inside the limits.
pub fn chat_size(width: i32, height: i32) -> (i32, i32) {
    (width.clamp(CHAT_WIDTH.0, CHAT_WIDTH.1), height.clamp(CHAT_HEIGHT.0, CHAT_HEIGHT.1))
}

/// Hyprland's answer to "where is the pointer": "x, y".
pub fn parse_cursor(text: &str) -> Option<(i32, i32)> {
    let (x, y) = text.trim().split_once(',')?;
    Some((x.trim().parse().ok()?, y.trim().parse().ok()?))
}

#[derive(Debug, Clone, PartialEq)]
pub struct Remembered {
    pub chat_width: i32,
    pub chat_height: i32,
    /// She is in the top-left corner (else the top-right one).
    pub corner_left: bool,
    /// How large the conversation's text is, in percent.
    pub zoom: i32,
    /// The rings under her in the chat window are folded to dots.
    pub vitals_folded: bool,
    /// Less motion: no fades, a still figure, no pulses.
    pub less_motion: bool,
    /// How wide the plan column of the Teach section is.
    pub plan_width: i32,
    /// The app window: its size, the projects that are folded (-1: "In other windows"), the terminal
    /// that was shown last, and whether the conversation was folded away.
    pub app_width: i32,
    pub app_height: i32,
    pub folded: Vec<i64>,
    pub terminal: Option<String>,
    pub chat_folded: bool,
}

/// The app window's size when it is opened for the first time, and the least it can be.
pub const APP: (i32, i32) = (1440, 900);
pub const APP_LEAST: (i32, i32) = (420, 360);

/// The conversation's text size, in percent: its limits, and the step of one key press or scroll notch.
pub const ZOOM: (i32, i32) = (70, 220);
pub const ZOOM_STEP: i32 = 10;

/// The zoom after `steps` presses (negative: smaller); 0 steps keeps it, inside the limits.
pub fn zoomed(now: i32, steps: i32) -> i32 {
    (now.clamp(ZOOM.0, ZOOM.1) + steps.clamp(-20, 20) * ZOOM_STEP).clamp(ZOOM.0, ZOOM.1)
}

impl Default for Remembered {
    fn default() -> Self {
        Remembered { chat_width: 380, chat_height: 340, corner_left: false, zoom: 100, vitals_folded: false, less_motion: false, plan_width: crate::teach::PLAN,
                     app_width: APP.0, app_height: APP.1, folded: Vec::new(), terminal: None, chat_folded: false }
    }
}

impl Remembered {
    /// Read what was saved. Anything missing or odd is the default: an old file (from when she was
    /// a drawn character, with many more fields) reads fine.
    pub fn parse(json: &str) -> Remembered {
        let found: serde_json::Value = serde_json::from_str(json).unwrap_or(serde_json::Value::Null);
        let usual = Remembered::default();
        let number = |key: &str, usual: i32| found.get(key).and_then(serde_json::Value::as_i64).and_then(|n| i32::try_from(n).ok()).unwrap_or(usual);
        let (chat_width, chat_height) = chat_size(number("chat_width", usual.chat_width), number("chat_height", usual.chat_height));
        Remembered { chat_width, chat_height, corner_left: found.get("corner_left").and_then(serde_json::Value::as_bool).unwrap_or(false), zoom: zoomed(number("zoom", usual.zoom), 0),
                     vitals_folded: found.get("vitals_folded").and_then(serde_json::Value::as_bool).unwrap_or(false),
                     less_motion: found.get("less_motion").and_then(serde_json::Value::as_bool).unwrap_or(false),
                     plan_width: crate::teach::plan_width(number("plan_width", usual.plan_width) as f64, 0.0),
                     app_width: number("app_width", usual.app_width).clamp(APP_LEAST.0, 8000), app_height: number("app_height", usual.app_height).clamp(APP_LEAST.1, 8000),
                     folded: found.get("folded").and_then(serde_json::Value::as_array).map(|all| all.iter().filter_map(serde_json::Value::as_i64).take(200).collect()).unwrap_or_default(),
                     terminal: found.get("terminal").and_then(serde_json::Value::as_str).filter(|id| id.len() <= 20).map(str::to_string),
                     chat_folded: found.get("chat_folded").and_then(serde_json::Value::as_bool).unwrap_or(false) }
    }

    pub fn to_json(&self) -> String {
        serde_json::json!({ "chat_width": self.chat_width, "chat_height": self.chat_height, "corner_left": self.corner_left, "zoom": self.zoom, "vitals_folded": self.vitals_folded, "less_motion": self.less_motion, "plan_width": self.plan_width,
                            "app_width": self.app_width, "app_height": self.app_height, "folded": self.folded, "terminal": self.terminal, "chat_folded": self.chat_folded }).to_string()
    }
}

/// Where it is kept.
pub fn file() -> Option<PathBuf> {
    let state = std::env::var_os("XDG_STATE_HOME").map(PathBuf::from).filter(|p| p.is_absolute());
    let state = state.or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".local/state")))?;
    Some(state.join("abel").join("avatar.json"))
}

pub fn load() -> Remembered {
    file().and_then(|path| std::fs::read_to_string(path).ok()).map(|json| Remembered::parse(&json)).unwrap_or_default()
}

/// Her own small state file; if it cannot be written she simply starts with the defaults next time.
pub fn save(remembered: &Remembered) {
    let Some(path) = file() else { return };
    if let Some(folder) = path.parent() {
        let _ = std::fs::create_dir_all(folder);
    }
    let _ = std::fs::write(path, remembered.to_json());
}

/// Where the knowledge map's points were left: a file of its own beside her small state.
pub fn map_file() -> Option<PathBuf> {
    // "4": the places of the earlier layouts are not this one's (rings, from a fixed edge) and are left unread.
    file().map(|path| path.with_file_name("map4.json"))
}

/// The most places kept, and the largest file read back.
pub const MAP_PLACES: usize = 20_000;
const MAP_BYTES: u64 = 4 * 1024 * 1024;

/// What was written down, read back: anything odd in it is simply left out.
pub fn places_from(json: &str) -> crate::map::Places {
    let found: serde_json::Value = serde_json::from_str(json).unwrap_or(serde_json::Value::Null);
    let Some(listed) = found.as_object() else { return crate::map::Places::new() };
    listed.iter().take(MAP_PLACES).filter_map(|(id, place)| {
        let (x, y) = (place.get(0)?.as_f64()?, place.get(1)?.as_f64()?);
        (id.len() <= 120 && x.is_finite() && y.is_finite() && x.abs() < 1e6 && y.abs() < 1e6).then(|| (id.clone(), (x, y)))
    }).collect()
}

pub fn places_json(places: &crate::map::Places) -> String {
    let listed: serde_json::Map<String, serde_json::Value> = places.iter().take(MAP_PLACES).map(|(id, (x, y))| (id.clone(), serde_json::json!([x, y]))).collect();
    serde_json::Value::Object(listed).to_string()
}

pub fn map_places() -> crate::map::Places {
    let Some(path) = map_file() else { return crate::map::Places::new() };
    match std::fs::metadata(&path) {
        Ok(about) if about.is_file() && about.len() <= MAP_BYTES => std::fs::read_to_string(path).map(|json| places_from(&json)).unwrap_or_default(),
        _ => crate::map::Places::new(),
    }
}

/// If it cannot be written the map simply settles anew next time.
pub fn keep_map_places(places: &crate::map::Places) {
    let Some(path) = map_file() else { return };
    if let Some(folder) = path.parent() {
        let _ = std::fs::create_dir_all(folder);
    }
    let _ = std::fs::write(path, places_json(places));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_map_s_places_survive_a_round_trip_and_odd_files() {
        let mut places = crate::map::Places::new();
        places.insert("3:s:keys".to_string(), (12.5, -40.0));
        places.insert("3:r:7".to_string(), (0.0, 1.0));
        assert_eq!(places_from(&places_json(&places)), places);
        assert!(places_from("not json").is_empty() && places_from("[1, 2]").is_empty());
        let odd = r#"{"a": [1, 2], "b": [1], "c": "x", "d": [1e9, 0], "e": [null, 2], "f": [3, 4, 5]}"#;
        let mut kept: Vec<String> = places_from(odd).into_keys().collect();
        kept.sort();
        assert_eq!(kept, ["a", "f"]);
    }

    #[test]
    fn what_is_remembered_survives_a_round_trip_and_odd_files() {
        let mine = Remembered { chat_width: 500, chat_height: 300, corner_left: true, zoom: 130, vitals_folded: true, less_motion: true, plan_width: 500, app_width: 1800, app_height: 1000, folded: vec![3, -1], terminal: Some("t7".to_string()), chat_folded: true };
        assert_eq!(Remembered::parse(&mine.to_json()), mine);
        assert_eq!(Remembered::parse("not json"), Remembered::default());
        assert_eq!(Remembered::parse(r#"{"chat_width": 99999, "chat_height": -4, "corner_left": "yes"}"#), Remembered { chat_width: CHAT_WIDTH.1, chat_height: CHAT_HEIGHT.0, corner_left: false, zoom: 100, ..Default::default() });
        assert_eq!(Remembered::parse(r#"{"zoom": 5000}"#).zoom, ZOOM.1);
        assert_eq!((Remembered::parse(r#"{"plan_width": 9000}"#).plan_width, Remembered::parse(r#"{"plan_width": -3}"#).plan_width), (720, crate::teach::PLAN - 60));
        let odd = Remembered::parse(r#"{"app_width": 3, "app_height": 1000000, "folded": [1, "x"], "terminal": 7}"#);
        assert_eq!((odd.app_width, odd.app_height, odd.folded, odd.terminal), (APP_LEAST.0, 8000, vec![1], None));
        // A file from when she was a drawn character: its other fields are simply not hers any more.
        let old = r#"{"head_mode":true,"head_x":40,"hidden":true,"monitor":"DP-2","chat_width":420,"chat_height":360,"quiet":true,"body_x":900}"#;
        assert_eq!(Remembered::parse(old), Remembered { chat_width: 420, chat_height: 360, corner_left: false, zoom: 100, ..Default::default() });
    }

    #[test]
    fn zoom_moves_in_steps_and_stays_inside_its_limits() {
        assert_eq!((zoomed(100, 1), zoomed(100, -1), zoomed(100, 0), zoomed(100, 3)), (110, 90, 100, 130));
        assert_eq!((zoomed(ZOOM.1, 1), zoomed(ZOOM.0, -1), zoomed(100, 999), zoomed(100, -999)), (ZOOM.1, ZOOM.0, ZOOM.1, ZOOM.0));
        assert_eq!((zoomed(-40, 0), zoomed(100_000, 0)), (ZOOM.0, ZOOM.1));
    }

    #[test]
    fn the_pointer_is_read_from_hyprlands_answer() {
        assert_eq!(parse_cursor("1200, 340\n"), Some((1200, 340)));
        assert_eq!(parse_cursor("-5,7"), Some((-5, 7)));
        assert_eq!((parse_cursor("nowhere"), parse_cursor("1,"), parse_cursor("")), (None, None, None));
    }
}
