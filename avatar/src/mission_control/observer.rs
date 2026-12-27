//! One pull at a time. Never publish the working copy before the final page.
use super::state::{Record, View};
use serde::{Deserialize, Serialize};

pub(super) const MAX_REPLY: usize = 65536;

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct Target {
    project: u64,
    pub run: String,
}

impl Target {
    pub fn new(project: u64, run: String) -> Option<Self> {
        ((1..1 << 53).contains(&project)
            && run.len() == 32
            && run.bytes().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()))
        .then_some(Self { project, run })
    }
}

#[derive(Serialize)]
struct Request<'a> {
    r#type: &'static str,
    schema_version: u8,
    project: u64,
    run: &'a str,
    request: u64,
    after: usize,
}

#[derive(Debug, Deserialize)]
#[serde(tag = "type", deny_unknown_fields, rename_all = "snake_case")]
enum Reply {
    RunView { request: u64, view: Box<View> },
    RunError { request: u64, code: Code },
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Code {
    Cursor,
    Unavailable,
}

#[derive(Debug, PartialEq)]
pub(super) enum Failure {
    Invalid,
    Unavailable,
}

pub(super) struct Pull {
    target: Target,
    original: Record,
    staged: Record,
    minimum: usize,
    version: Option<usize>,
    restarted: bool,
}

impl Pull {
    pub fn new(target: Target, original: Record) -> Self {
        let minimum = original.view.as_ref().map_or(0, |v| v.version);
        let mut pull = Self { target, staged: original.clone(), original, minimum, version: None, restarted: false };
        if pull.original.view.as_ref().is_some_and(|v| v.audit_pending || v.checkout_busy()) {
            pull.rewind();
        }
        pull
    }

    pub fn after(&self) -> usize {
        self.staged.cursor()
    }

    pub fn line(&self, request: u64) -> Option<String> {
        if !(1..1 << 53).contains(&request) {
            return None;
        }
        serde_json::to_string(&Request {
            r#type: "run_observe",
            schema_version: 1,
            project: self.target.project,
            run: &self.target.run,
            request,
            after: self.after(),
        })
        .ok()
    }

    fn restart(&mut self) -> Result<Option<Record>, Failure> {
        if self.restarted {
            return Err(Failure::Invalid);
        }
        self.restarted = true;
        self.original = self.prefix().clone();
        self.rewind();
        Ok(None)
    }

    fn prefix(&self) -> &Record {
        if self.staged.cursor() >= self.original.cursor() { &self.staged } else { &self.original }
    }

    fn rewind(&mut self) {
        self.version = None;
        // Re-read from zero without forgetting a single previously verified
        // event, job, receipt or snapshot. Compare the prefix as it arrives.
        self.staged.events.clear();
        if let Some(v) = &mut self.staged.view {
            v.cursor = 0;
        }
    }

    pub fn receive(&mut self, expected: u64, line: &str) -> Result<Option<Record>, Failure> {
        if line.len() > MAX_REPLY {
            return Err(Failure::Invalid);
        }
        let page = match serde_json::from_str(line).map_err(|_| Failure::Invalid)? {
            Reply::RunView { request, view } if request == expected => *view,
            Reply::RunError { request, code } if request == expected => {
                return match code {
                    Code::Cursor => self.restart(),
                    Code::Unavailable => Err(Failure::Unavailable),
                };
            }
            _ => return Err(Failure::Invalid),
        };
        page.validate().map_err(|_| Failure::Invalid)?;
        if self.target.project != page.project || self.target.run != page.run {
            return Err(Failure::Invalid);
        }
        if page.version < self.minimum {
            return Err(Failure::Invalid);
        }
        if page.events.iter().any(|e| self.original.events.get(e.sequence - 1).is_some_and(|old| old != e)) {
            return Err(Failure::Invalid);
        }
        if page.cursor - page.events.len() > self.after() || page.cursor != page.version.min(self.after() + 32) {
            // Even a page beyond a gap rules out every older version.
            self.minimum = page.version;
            return self.restart();
        }
        // A checkout lease can change between pages without a new event.
        // Do not splice a masked summary into a verified pass or vice versa.
        if self.version == Some(page.version)
            && self.staged.view.as_ref().is_some_and(|v| v.checkout_busy() != page.checkout_busy())
        {
            return self.restart();
        }
        // An audit export can catch up without a Run event. Only allow the
        // change from pending after rewinding, before rechecking every event.
        if self.after() == 0
            && !page.audit_pending
            && let Some(v) = &mut self.staged.view
        {
            v.audit_pending = false;
        }
        let version = page.version;
        self.staged.receive(page).map_err(|_| Failure::Invalid)?;
        self.minimum = version;
        if self.version.replace(version).is_some_and(|v| v != version) {
            // Retain even the newer prefix and summary as a lower bound.
            return self.restart();
        }
        Ok(self.staged.complete().then(|| self.staged.clone()))
    }
}

/// Identity includes the enclosing lab. Re-selecting even identical public
/// IDs in another context discards evidence. A reconnect keeps the same lab.
pub(super) struct Session {
    pub target: Target,
    pub record: Record,
    pub generation: u64,
    pub pending: bool,
    // These belong to the selected lab, even if a timeout drops the fetch
    // future between two pages. Only record is ever handed to the widget.
    minimum: usize,
    incomplete: Option<Record>,
}

impl Session {
    pub fn new(target: Target) -> Self {
        Self { target, record: Record::default(), generation: 0, pending: false, minimum: 0, incomplete: None }
    }

    pub fn select(&mut self, target: Target) {
        self.disconnect();
        self.target = target;
        self.record = Record::default();
        self.minimum = 0;
        self.incomplete = None;
    }

    pub fn pull(&self) -> Pull {
        let prior = self.incomplete.as_ref().unwrap_or(&self.record);
        let mut pull = Pull::new(self.target.clone(), prior.clone());
        pull.minimum = pull.minimum.max(self.minimum);
        if self.incomplete.is_some() {
            pull.rewind();
        }
        pull
    }

    pub fn receive(
        &mut self,
        generation: u64,
        pull: &mut Pull,
        request: u64,
        line: &str,
    ) -> Result<Option<Record>, Failure> {
        if !self.pending || generation != self.generation || pull.target != self.target {
            return Err(Failure::Invalid);
        }
        let result = pull.receive(request, line);
        // Save the floor synchronously before the next socket read. A gap
        // may raise it even when the one recovery pass has been spent.
        self.minimum = self.minimum.max(pull.minimum);
        if let Ok(None) = result {
            self.incomplete = Some(pull.prefix().clone());
        }
        result
    }

    pub fn begin(&mut self) -> Option<u64> {
        if self.pending {
            return None;
        }
        self.pending = true;
        self.generation += 1;
        self.record.refreshing = true;
        self.record.unavailable = false;
        Some(self.generation)
    }

    pub fn finish(&mut self, generation: u64, mut record: Record) -> bool {
        if !self.pending || generation != self.generation || !record.complete() {
            return false;
        }
        let Some(v) = &record.view else { return false };
        if v.version < self.minimum || v.project != self.target.project || v.run != self.target.run {
            return false;
        }
        self.minimum = v.version;
        self.incomplete = None;
        self.pending = false;
        record.refreshing = false;
        record.unavailable = false;
        record.disconnected = false;
        self.record = record;
        true
    }

    pub fn disconnect(&mut self) {
        self.generation += 1;
        self.pending = false;
        self.record.refreshing = false;
        self.record.unavailable = false;
        self.record.disconnected = true;
    }
}
