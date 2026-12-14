//! How she got there: the steps of one answer, as the chat window keeps and words them.
//!
//! The core tells each step while she works: a piece of her thinking, or a tool that just ran.
//! This module puts them together (pure rules, no widgets): pieces of thinking that follow one
//! another are one thought, a tool step ends it. What is kept is bounded: so many characters of
//! thinking per answer, and the window keeps the trails of the newest answers only (`KEPT`).
//! Nothing of it is written anywhere.

/// Characters of thinking kept for one answer; the rest is cut with a note.
pub const MAX_CHARS: usize = 8000;
/// Answers whose steps stay in the window; an older answer loses its fold.
pub const KEPT: usize = 20;
/// Characters of the newest thought shown on the live card while she works.
pub const LIVE_CHARS: usize = 420;

#[derive(Debug, Clone, PartialEq)]
pub enum Step {
    Thought { text: String, seconds: f64 },
    Tool { tool: String, about: String, ok: bool, ms: u64 },
}

/// The steps of one request, in order.
#[derive(Debug, Default)]
pub struct Trail {
    steps: Vec<Step>,
    chars: usize,
    cut: bool,
    started: Option<f64>,
    latest: f64,
    thought_from: f64,
}

impl Trail {
    /// A piece of thinking, at `now` (seconds on any steady clock). `cut`: the core stopped sending.
    pub fn thought(&mut self, piece: &str, cut: bool, now: f64) {
        self.seen(now);
        self.cut |= cut;
        let room = MAX_CHARS.saturating_sub(self.chars);
        let piece: String = piece.chars().take(room).collect();
        if piece.chars().count() < room.min(1) && !matches!(self.steps.last(), Some(Step::Thought { .. })) {
            return; // nothing to add and no thought to go on with
        }
        self.cut |= room == 0;
        self.chars += piece.chars().count();
        match self.steps.last_mut() {
            Some(Step::Thought { text, seconds }) => {
                text.push_str(&piece);
                *seconds = (now - self.thought_from).max(0.0);
            }
            _ if piece.is_empty() => {}
            _ => {
                self.thought_from = now;
                self.steps.push(Step::Thought { text: piece, seconds: 0.0 });
            }
        }
    }

    pub fn tool(&mut self, tool: &str, about: &str, ok: bool, ms: u64, now: f64) {
        self.seen(now);
        self.steps.push(Step::Tool { tool: tool.chars().take(60).collect(), about: about.chars().take(200).collect(), ok, ms });
    }

    fn seen(&mut self, now: f64) {
        self.started.get_or_insert(now);
        self.latest = self.latest.max(now);
    }

    pub fn is_empty(&self) -> bool {
        self.steps.is_empty()
    }

    pub fn steps(&self) -> &[Step] {
        &self.steps
    }

    pub fn was_cut(&self) -> bool {
        self.cut
    }

    pub fn has_tools(&self) -> bool {
        self.steps.iter().any(|step| matches!(step, Step::Tool { .. }))
    }

    /// From the first step to `now`.
    pub fn seconds(&self, now: f64) -> f64 {
        self.started.map_or(0.0, |started| (now - started).max(0.0))
    }

    /// Beside the fold's title under a finished answer: "4 s, 3 steps".
    pub fn summary(&self) -> String {
        let count = self.steps.len();
        format!("{}, {count} step{}", span(self.seconds(self.latest)), if count == 1 { "" } else { "s" })
    }

    /// The live card while she works: its heading and the end of the newest thought.
    pub fn live(&self, now: f64) -> (String, String) {
        let heading = match self.steps.last() {
            Some(Step::Tool { tool, .. }) => format!("Working… {}, after {}", span(self.seconds(now)), tool),
            _ => format!("Thinking… {}", span(self.seconds(now))),
        };
        let newest = self.steps.iter().rev().find_map(|step| match step {
            Step::Thought { text, .. } => Some(text.as_str()),
            Step::Tool { .. } => None,
        });
        (heading, newest.map(tail).unwrap_or_default())
    }
}

/// The end of a text, cut at a word where one is near, with a mark that there was more.
pub fn tail(text: &str) -> String {
    let count = text.chars().count();
    if count <= LIVE_CHARS {
        return text.trim().to_string();
    }
    let end: String = text.chars().skip(count - LIVE_CHARS).collect();
    let from = end.char_indices().take(40).find(|(_, c)| c.is_whitespace()).map_or(0, |(at, _)| at);
    format!("… {}", end[from..].trim())
}

/// What is shown of an answer while it is written: `said` so far and one more piece, or nothing
/// again when the core takes it back (it was a sentence before a tool call). Never more than `limit` bytes.
pub fn said_with(said: &str, piece: &str, reset: bool, limit: usize) -> String {
    if reset {
        return String::new();
    }
    let mut all = said.to_string();
    if all.len() + piece.len() <= limit {
        all.push_str(piece);
    }
    all
}

/// A stretch of time in a few characters: "0.4 s", "4 s", "1 min 5 s".
pub fn span(seconds: f64) -> String {
    let seconds = if seconds.is_finite() { seconds.max(0.0) } else { 0.0 };
    if seconds < 0.95 {
        format!("{seconds:.1} s")
    } else if seconds < 59.5 {
        format!("{seconds:.0} s")
    } else {
        let whole = seconds.round() as u64;
        format!("{} min {} s", whole / 60, whole % 60)
    }
}

/// One step as a heading for the timeline: ("Thought, 2 s", its text) or ("read_file   path: ~/a   250 ms", "").
pub fn worded(step: &Step) -> (String, String, bool) {
    match step {
        // (A thought that came in one piece has no length worth saying.)
        Step::Thought { text, seconds } if *seconds < 0.05 => ("Thought".to_string(), text.trim().to_string(), true),
        Step::Thought { text, seconds } => (format!("Thought, {}", span(*seconds)), text.trim().to_string(), true),
        Step::Tool { tool, about, ok, ms } => {
            let mut parts = vec![tool.clone()];
            if !about.is_empty() {
                parts.push(about.clone());
            }
            parts.push(if *ms < 1000 { format!("{ms} ms") } else { span(*ms as f64 / 1000.0) });
            if !ok {
                parts.push("did not work".to_string());
            }
            (parts.join("   "), String::new(), *ok)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pieces_of_thinking_are_one_thought_until_a_tool_runs() {
        let mut trail = Trail::default();
        assert!(trail.is_empty());
        trail.thought("Let me ", false, 10.0);
        trail.thought("look.", false, 11.5);
        trail.tool("read_file", "path: ~/a", true, 250, 12.0);
        trail.thought("Found it.", false, 13.0);
        assert_eq!(
            trail.steps(),
            &[
                Step::Thought { text: "Let me look.".into(), seconds: 1.5 },
                Step::Tool { tool: "read_file".into(), about: "path: ~/a".into(), ok: true, ms: 250 },
                Step::Thought { text: "Found it.".into(), seconds: 0.0 },
            ]
        );
        assert_eq!(trail.summary(), "3 s, 3 steps");
        assert!(trail.has_tools() && !trail.was_cut());
    }

    #[test]
    fn thinking_is_kept_up_to_the_limit_and_says_when_it_was_cut() {
        let mut trail = Trail::default();
        trail.thought(&"x".repeat(MAX_CHARS + 500), false, 0.0);
        trail.thought("more", false, 1.0);
        let Step::Thought { text, .. } = &trail.steps()[0] else { panic!() };
        assert_eq!(text.chars().count(), MAX_CHARS);
        assert!(trail.was_cut());
        let mut told = Trail::default();
        told.thought("abc", true, 0.0); // the core said so itself
        assert!(told.was_cut());
        let mut empty = Trail::default();
        empty.thought("", false, 0.0);
        assert!(empty.is_empty() && empty.summary().ends_with("0 steps"));
    }

    #[test]
    fn the_live_card_shows_the_time_and_the_end_of_the_newest_thought() {
        let mut trail = Trail::default();
        trail.thought("short thought", false, 5.0);
        assert_eq!(trail.live(8.2), ("Thinking… 3 s".to_string(), "short thought".to_string()));
        trail.tool("list_apps", "", false, 40, 9.0);
        let (heading, text) = trail.live(9.0);
        assert_eq!(heading, "Working… 4 s, after list_apps");
        assert_eq!(text, "short thought");
        let long = "word ".repeat(400);
        let shown = tail(&long);
        assert!(shown.starts_with("… word") && shown.chars().count() <= LIVE_CHARS + 2);
    }

    #[test]
    fn times_and_steps_are_worded_plainly() {
        assert_eq!((span(0.42), span(4.4), span(75.0), span(f64::NAN)), ("0.4 s".into(), "4 s".into(), "1 min 15 s".into(), "0.0 s".into()));
        let thought = worded(&Step::Thought { text: " why \n".into(), seconds: 2.0 });
        assert_eq!(thought, ("Thought, 2 s".to_string(), "why".to_string(), true));
        let failed = worded(&Step::Tool { tool: "git_push".into(), about: "repo: ~/p".into(), ok: false, ms: 1200 });
        assert_eq!(failed, ("git_push   repo: ~/p   1 s   did not work".to_string(), String::new(), false));
        assert_eq!(worded(&Step::Tool { tool: "list_apps".into(), about: String::new(), ok: true, ms: 30 }).0, "list_apps   30 ms");
        assert_eq!(worded(&Step::Thought { text: "x".into(), seconds: 0.0 }).0, "Thought");
    }

    #[test]
    fn an_answer_grows_piece_by_piece_and_can_be_taken_back() {
        let said = said_with("", "Hel", false, 100);
        let said = said_with(&said, "lo.", false, 100);
        assert_eq!(said, "Hello.");
        assert_eq!(said_with(&said, " More", false, 8), "Hello."); // past the limit: left as it is
        assert_eq!(said_with(&said, "", true, 100), "");
    }
}
