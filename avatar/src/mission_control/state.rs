//! The public pilot projection only. No GTK, clock, file access or dispatch.
use serde::{Deserialize, Deserializer};

pub const STEPS: [&str; 6] = ["Initial work", "Correction 1", "Review 1", "Correction 2", "Review 2", "Acceptance"];
pub const OWNER: &str = "fixture_owner";
pub const ROLES: [(&str, &str, &str); 3] = [
    ("private_worker", "Worker", "pen"),
    ("local_checks", "Checks", "act"),
    ("private_reviewer", "Independent reviewer", "shield"),
];

// A missing nullable field is a truncated projection. Require explicit null.
fn nullable<'de, D: Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    Option::deserialize(d)
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Event {
    pub sequence: usize,
    pub id: String,
    pub at: u64,
    pub actor: String,
    pub kind: String,
    pub operation: String,
    #[serde(deserialize_with = "nullable")]
    pub effect: Option<String>,
    pub exception: bool,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Evidence {
    pub job: usize,
    pub role: String,
    pub actor: String,
    pub operation: String,
    pub id: String,
    pub snapshot: String,
    pub outcome: String,
    #[serde(deserialize_with = "Option::deserialize")]
    pub example: Option<[i32; 3]>,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Budget {
    pub corrections: usize,
    pub checks: usize,
    pub reviews: usize,
    pub active_left_ms: u64,
    pub wait_left_ms: u64,
    pub deadline: u64,
    occupied: usize,
    reserved_units: usize,
    paid_overage: usize,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct View {
    schema_version: u8,
    pub project: u64,
    pub run: String,
    pub version: usize,
    pub cursor: usize,
    pub events: Vec<Event>,
    pub policy: String,
    pub stage: String,
    #[serde(deserialize_with = "nullable")]
    pub actor: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub decision: Option<String>,
    pub exception: bool,
    #[serde(deserialize_with = "nullable")]
    pub hold: Option<String>,
    pub cancelled: bool,
    pub audit_pending: bool,
    #[serde(deserialize_with = "nullable")]
    pub revision: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub snapshot: Option<String>,
    #[serde(deserialize_with = "nullable")]
    pub checks: Option<String>,
    pub findings: Vec<(String, String)>,
    pub budget: Budget,
    pub history: Vec<Evidence>,
    #[serde(deserialize_with = "nullable")]
    pub acceptance: Option<String>,
    pub acceptance_current: bool,
    pub evidence_current: bool,
}

fn token(s: &str) -> bool {
    (1..=64).contains(&s.len()) && s.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
}

fn id(s: &str) -> bool {
    s.len() == 32 && s.bytes().all(|c| c.is_ascii_hexdigit())
}

// Only position() is obscured by a temporary checkout lock. Preserve
// the exact prior position, including any decision and exception, across
// repeated holds. All other fields still use the full summary comparison.
#[derive(Clone, Debug, PartialEq)]
struct Position {
    stage: String,
    actor: Option<String>,
    decision: Option<String>,
    hold: Option<String>,
    exception: bool,
    evidence_current: bool,
    acceptance_current: bool,
}

impl View {
    pub fn checkout_busy(&self) -> bool {
        self.hold.as_deref() == Some("git_busy")
    }

    // On a cold load there may be no prior position to compare. Match only
    // the positions returned under Pilot._current, including direct()'s
    // separate owner decision after an interrupted review.
    fn checks_checkout(&self) -> bool {
        if self.final_stage() {
            return self.final_evidence();
        }
        if self.cancelled || self.acceptance.is_some() {
            return false;
        }
        if self.stage == "held" {
            return matches!(self.hold.as_deref(), Some("human" | "exhausted"))
                && !self.evidence_current
                && self.actor.is_none()
                && self.decision.is_none()
                && !self.exception;
        }
        let last = self.history.iter().max_by_key(|e| e.job).map(|e| e.outcome.as_str());
        let role = match (self.stage.as_str(), last) {
            ("verify", None | Some("revised")) => ROLES[1].0,
            ("correct", Some("failed" | "changes")) => ROLES[0].0,
            ("review", Some("pass" | "incomplete")) => ROLES[2].0,
            _ => return false,
        };
        let owner = self.exception || (self.policy == "step" && self.stage != "verify");
        self.evidence_current
            && self.hold.is_none()
            && self.exception == (last == Some("incomplete"))
            && self.actor.as_deref() == Some(if owner { OWNER } else { role })
            && self.decision.as_deref() == owner.then_some(self.stage.as_str())
    }

    fn mask_checkout(&mut self) -> Result<Position, &'static str> {
        if !self.checks_checkout() {
            return Err("Invalid checkout transition");
        }
        Ok(Position {
            stage: std::mem::replace(&mut self.stage, "held".into()),
            actor: self.actor.take(),
            decision: self.decision.take(),
            hold: self.hold.replace("git_busy".into()),
            exception: std::mem::take(&mut self.exception),
            evidence_current: std::mem::take(&mut self.evidence_current),
            acceptance_current: std::mem::take(&mut self.acceptance_current),
        })
    }

    #[cfg(test)]
    pub fn parse(line: &str) -> Result<Self, &'static str> {
        if line.len() > 65536 {
            return Err("Oversized view");
        }
        let view: Self = serde_json::from_str(line).map_err(|_| "Malformed view")?;
        view.validate()?;
        Ok(view)
    }

    pub(super) fn validate(&self) -> Result<(), &'static str> {
        let b = &self.budget;
        if self.schema_version != 1
            || !matches!(self.policy.as_str(), "step" | "scoped")
            || self.project == 0
            || self.project >= 1 << 53
            || !id(&self.run)
            || !(1..=256).contains(&self.version)
            || self.cursor > self.version
            || self.events.len() > 32
            || self.cursor < self.events.len()
            || self.history.len() > 8
            || self.findings.len() > 16
            || !token(&self.stage)
            || self.actor.as_deref().is_some_and(|s| !token(s))
            || self.hold.as_deref().is_some_and(|s| !token(s))
            || self.checkout_busy()
                && (self.stage != "held"
                    || self.actor.is_some()
                    || self.decision.is_some()
                    || self.exception
                    || self.cancelled
                    || self.evidence_current
                    || self.acceptance_current
                    || self.snapshot.is_none()
                    || self.revision.is_none())
            || self.decision.as_deref().is_some_and(|s| {
                !matches!(s, "start" | "correct" | "review" | "retry" | "accept" | "reject" | "changes" | "cancel")
            })
            || self.snapshot.as_deref().is_some_and(|s| !id(s))
            || self
                .revision
                .as_deref()
                .is_some_and(|s| self.snapshot.is_none() || s.len() != 64 || !s.bytes().all(|c| c.is_ascii_hexdigit()))
            || self.checks.as_deref().is_some_and(|s| !token(s))
            || self.acceptance.as_deref().is_some_and(|s| !id(s))
            || self.acceptance_current != (self.stage == "accepted")
            || self.acceptance.is_some() && self.evidence_current && !self.acceptance_current
            || self.final_stage() && !self.final_evidence()
            || self.stage == "cancelled" && !self.cancelled
            || self.evidence_current && self.snapshot.is_none()
            || b.corrections > 2
            || b.checks > 3
            || b.reviews > 3
            || b.occupied > 9
            || b.reserved_units > 9
            || b.paid_overage != 0
            || b.active_left_ms > 5_400_000
            || b.wait_left_ms > 28_800_000
            || b.deadline == 0
            || b.deadline >= 1 << 53
        {
            return Err("Unsupported or inconsistent pilot view");
        }
        for (i, e) in self.events.iter().enumerate() {
            if e.sequence != self.cursor - self.events.len() + i + 1
                || !id(&e.id)
                || e.at == 0
                || e.at >= 1 << 53
                || !token(&e.actor)
                || !token(&e.kind)
                || !token(&e.operation)
                || e.effect.as_deref().is_some_and(|s| !id(s))
                || self.events[..i].iter().any(|old| old.id == e.id)
            {
                return Err("Invalid event page");
            }
        }
        for (i, e) in self.history.iter().enumerate() {
            let role = match e.operation.as_str() {
                "verify" => ("verifier", ROLES[1].0, b.checks),
                "correct" => ("worker", ROLES[0].0, b.corrections),
                "review" => ("reviewer", ROLES[2].0, b.reviews),
                _ => return Err("Unknown job"),
            };
            if !(2..=9).contains(&e.job)
                || e.role != role.0
                || (e.actor != role.1 && e.actor != "unknown")
                || !matches!(
                    (e.operation.as_str(), e.outcome.as_str()),
                    ("verify", "pass" | "failed")
                        | ("review", "changes" | "clean" | "incomplete")
                        | ("correct", "revised")
                        | (_, "late" | "human")
                )
                || self.history.iter().filter(|j| j.operation == e.operation).count() > role.2
                || !id(&e.id)
                || !id(&e.snapshot)
                || !token(&e.outcome)
                || self.history[..i].iter().any(|old| old.id == e.id || old.job == e.job)
                || e.example != (e.outcome == "changes").then_some([-7, -14, 14])
            {
                return Err("Invalid evidence");
            }
        }
        for (i, (key, state)) in self.findings.iter().enumerate() {
            if !token(key) || !token(state) || self.findings[..i].iter().any(|f| f.0 == *key) {
                return Err("Invalid finding");
            }
        }
        Ok(())
    }

    fn final_stage(&self) -> bool {
        matches!(self.stage.as_str(), "awaiting_owner" | "accepted")
    }

    // Mirror the public part of Pilot._final for this bounded exercise. Job
    // ordinals are stable even if the history rows arrive in a different order.
    fn final_evidence(&self) -> bool {
        let b = &self.budget;
        if self.exception
            || self.cancelled
            || self.hold.is_some()
            || !self.evidence_current
            || self.revision.is_none()
            || self.checks.as_deref() != Some("pass")
            || b.corrections != 2
            || b.checks != 3
            || !(2..=3).contains(&b.reviews)
            || self.history.len() != b.corrections + b.checks + b.reviews
            || self.findings.len() != 2
            || !["negative", "magnitude"]
                .into_iter()
                .all(|id| self.findings.iter().any(|(key, s)| key == id && s == "fixed"))
        {
            return false;
        }
        let mut jobs = self.ordered_jobs();
        if !jobs.last().is_some_and(|e| e.outcome == "clean") || jobs.iter().any(|e| e.actor == "unknown") {
            return false;
        }
        // An interrupted review may be retried on the same candidate.
        if jobs.windows(2).any(|pair| {
            pair[0].outcome == "incomplete" && (pair[1].operation != "review" || pair[1].snapshot != pair[0].snapshot)
        }) {
            return false;
        }
        jobs.retain(|e| e.outcome != "incomplete");
        let [initial, edit1, check1, review1, edit2, check2, review2] = jobs.as_slice() else { return false };
        if !jobs
            .iter()
            .map(|e| e.outcome.as_str())
            .eq(["failed", "revised", "pass", "changes", "revised", "pass", "clean"])
            || initial.snapshot != edit1.snapshot
            || check1.snapshot != review1.snapshot
            || check1.snapshot != edit2.snapshot
            || check2.snapshot != review2.snapshot
            || Some(&check2.snapshot) != self.snapshot.as_ref()
            || initial.snapshot == check1.snapshot
            || initial.snapshot == check2.snapshot
            || check1.snapshot == check2.snapshot
        {
            return false;
        }
        match self.stage.as_str() {
            "awaiting_owner" => {
                !self.acceptance_current
                    && self.acceptance.is_none()
                    && self.actor.as_deref() == Some(OWNER)
                    && self.decision.as_deref() == Some("accept")
            }
            "accepted" => {
                self.acceptance_current && self.acceptance.is_some() && self.actor.is_none() && self.decision.is_none()
            }
            _ => false,
        }
    }

    // Check the public event sequence separately. View v1 has no event-to-job
    // key. A summary can precede its final page, so absence is conclusive only
    // at the verified end of the stream.
    fn final_activity<'a>(&self, mut events: impl Iterator<Item = &'a Event>) -> bool {
        if !self.final_stage() && self.acceptance.is_none() {
            return !events.any(|e| e.operation == "accept");
        }
        let mut accepted = false;
        let mut reviews = 0;
        let mut reviewed = false;
        for e in events {
            match e.operation.as_str() {
                "accept" => {
                    if accepted
                        || self.acceptance.is_none()
                        || e.actor != OWNER
                        || e.kind != "decision"
                        || e.exception
                        || e.effect.is_some()
                        || !reviewed
                    {
                        return false;
                    }
                    accepted = true;
                }
                "retire" if accepted && !self.final_stage() && e.actor == "core" => continue,
                "reject" | "changes" | "cancel" | "retire" => return false,
                // Core can report retirement as a capture outcome. The
                // held summary preserves the receipt as history in that case.
                "capture" if reviewed && self.final_stage() => return false,
                // Unrelated observations may share a timestamp with the
                // decision. Further work or a second choice conflicts with it.
                _ if reviewed
                    && (e.actor == OWNER
                        || matches!(e.kind.as_str(), "dispatch" | "decision")
                        || matches!(e.operation.as_str(), "verify" | "correct" | "review")) =>
                {
                    return false;
                }
                "review" if e.actor == "core" && e.kind == "outcome" => {
                    reviews += 1;
                    if reviews > self.budget.reviews || (reviews == self.budget.reviews && e.exception) {
                        return false;
                    }
                    reviewed = reviews == self.budget.reviews;
                }
                _ => {}
            }
        }
        self.cursor < self.version || (reviewed && accepted == self.acceptance.is_some())
    }

    pub fn current_step(&self) -> Option<usize> {
        let n = self.budget.corrections;
        match self.stage.as_str() {
            "requested" | "thread" | "turn" => Some(0),
            "verify" | "capture" => Some([0, 1, 3][n]),
            "correct" => [1, 3].get(n).copied(),
            "review" => [None, Some(2), Some(4)][n],
            "awaiting_owner" | "accepted" => Some(5),
            _ => None,
        }
    }

    pub fn job(&self, n: usize) -> Option<&Evidence> {
        self.history.iter().find(|e| e.job == n)
    }

    pub fn ordered_jobs(&self) -> Vec<&Evidence> {
        let mut jobs: Vec<_> = self.history.iter().collect();
        jobs.sort_unstable_by_key(|e| e.job);
        jobs
    }
}

#[derive(Clone, Debug, Default)]
pub struct Record {
    pub view: Option<View>,
    before_busy: Option<Position>,
    pub events: Vec<Event>,
    // At capture, the charged correction count identifies the candidate.
    // A correction evidence row refers to its input, never to its output.
    pub snapshots: [Option<(String, Option<String>)>; 3],
    pub disconnected: bool,
    pub refreshing: bool,
    pub unavailable: bool,
}

impl Record {
    pub fn cursor(&self) -> usize {
        self.events.len()
    }

    // Reject the whole page before touching any visible state. A reconnect
    // resumes at cursor(), including when a newer summary spans many pages.
    pub fn receive(&mut self, mut page: View) -> Result<(), &'static str> {
        page.validate()?;
        let after = page.cursor - page.events.len();
        if after > self.cursor() {
            return Err("Gap in activity");
        }
        let overlap = (self.cursor() - after).min(page.events.len());
        if self.events[after..after + overlap] != page.events[..overlap]
            || page.events[overlap..].iter().any(|e| self.events.iter().any(|old| old.id == e.id))
        {
            return Err("Conflicting activity");
        }
        let events = std::mem::take(&mut page.events);
        let mut before_busy = None;
        if let Some(old) = &self.view {
            if (page.project, &page.run, &page.policy) != (old.project, &old.run, &old.policy) {
                return Err("Wrong Run");
            }
            if page.version < old.version || page.cursor < old.cursor {
                return Err("Stale page");
            }
            if old.history.iter().any(|e| page.job(e.job) != Some(e))
                || old.acceptance.is_some() && old.acceptance != page.acceptance
                || old.acceptance.is_some()
                    && !old.acceptance_current
                    && (page.acceptance_current || page.checkout_busy())
                    && !(old.checkout_busy() && page.version == old.version)
                || old.cancelled && !page.cancelled
                || old.stage == "cancelled" && page.stage != "cancelled"
                || page.budget.corrections < old.budget.corrections
                || page.budget.checks < old.budget.checks
                || page.budget.reviews < old.budget.reviews
            {
                return Err("Evidence changed");
            }
            if page.version == old.version {
                // Job IDs and finding keys are unique. Retain the reader's
                // order when the same summary accompanies a different slice.
                if page.history.len() != old.history.len()
                    || page.findings.len() != old.findings.len()
                    || !page.findings.iter().all(|f| old.findings.contains(f))
                {
                    return Err("Conflicting evidence");
                }
                page.history.clone_from(&old.history);
                page.findings.clone_from(&old.findings);
                let mut same = page.clone();
                same.cursor = old.cursor;
                // timing() charges either one live interval or owner wait.
                // Neither the fixed deadline nor any authority can move here.
                let b = &mut same.budget;
                if b.active_left_ms < old.budget.active_left_ms
                    && !page.checkout_busy()
                    && !old.checkout_busy()
                    && matches!(same.stage.as_str(), "thread" | "turn" | "sending" | "held" | "cancelling")
                {
                    b.active_left_ms = old.budget.active_left_ms;
                } else if b.wait_left_ms < old.budget.wait_left_ms
                    && !matches!(same.stage.as_str(), "thread" | "turn" | "sending" | "cancelled")
                {
                    b.wait_left_ms = old.budget.wait_left_ms;
                }
                let mut expected = old.clone();
                if page.checkout_busy() {
                    before_busy =
                        if old.checkout_busy() { self.before_busy.clone() } else { Some(expected.mask_checkout()?) };
                } else if old.checkout_busy() {
                    let position = same.mask_checkout()?;
                    if self.cursor() != 0 || self.before_busy.as_ref().is_some_and(|prior| prior != &position) {
                        return Err("Checkout needs a consistent reread");
                    }
                }
                if same != expected {
                    return Err("Conflicting version");
                }
            }
        }
        if events.is_empty() && page.cursor < page.version {
            return Err("Missing events");
        }
        if !page.final_activity(self.events.iter().chain(&events[overlap..])) {
            return Err("Inconsistent final activity");
        }
        // A cold read only includes the latest tree hash. Recover earlier
        // IDs from the contiguous job inputs, never infer a missing hash.
        let mut snapshots = self.snapshots.clone();
        let mut pin = |index: usize, key: &String, tree: Option<&String>| {
            if index >= snapshots.len()
                || snapshots.iter().enumerate().any(|(i, slot)| {
                    slot.as_ref().is_some_and(|(k, t)| {
                        if i == index {
                            k != key || t.as_ref().zip(tree).is_some_and(|(a, b)| a != b)
                        } else {
                            k == key
                        }
                    })
                })
            {
                return Err("Conflicting snapshot");
            }
            if tree.is_some() || snapshots[index].is_none() {
                snapshots[index] = Some((key.clone(), tree.cloned()));
            }
            Ok(())
        };
        let mut candidate = 0;
        for (ordinal, e) in (2..).zip(page.ordered_jobs()) {
            if e.job != ordinal {
                break;
            }
            pin(candidate, &e.snapshot, None)?;
            if e.outcome == "revised" {
                candidate += 1;
            }
        }
        if page.evidence_current
            && let (Some(s), Some(r)) = (&page.snapshot, &page.revision)
        {
            pin(page.budget.corrections, s, Some(r))?;
        }
        self.snapshots = snapshots;
        self.before_busy = before_busy;
        self.events.extend(events.into_iter().skip(overlap));
        self.view = Some(page);
        self.disconnected = false;
        self.refreshing = false;
        self.unavailable = false;
        Ok(())
    }

    pub fn owner_count(&self) -> usize {
        self.events.iter().filter(|e| e.actor == OWNER).count()
    }

    pub fn operation<'a>(&'a self, event: &'a Event) -> &'a str {
        if event.operation == "deliver" && event.effect.is_some() {
            let mut jobs = self
                .events
                .iter()
                .filter(|e| e.effect == event.effect && e.kind == "dispatch" && e.operation != "deliver");
            if let Some(job) = jobs.next()
                && jobs.next().is_none()
                && job.actor == "core"
                && matches!(job.operation.as_str(), "verify" | "correct" | "review")
            {
                return &job.operation;
            }
        }
        &event.operation
    }

    pub fn snapshot(&self, n: usize) -> Option<&str> {
        self.snapshots.get(n)?.as_ref().map(|(key, _)| key.as_str())
    }

    fn attempts(&self, candidate: usize, op: &str) -> Vec<&Evidence> {
        let (Some(key), Some(view)) = (self.snapshot(candidate), &self.view) else { return vec![] };
        view.ordered_jobs().into_iter().filter(|e| e.snapshot == key && e.operation == op).collect()
    }

    pub fn result(&self, candidate: usize, op: &str) -> Option<&Evidence> {
        Self::supported_result(&self.attempts(candidate, op))
    }

    // Checks complete their correction step. A second review supersedes
    // only an interruption on that exact input. Keep all jobs inspectable.
    pub fn supported_result<'a>(jobs: &[&'a Evidence]) -> Option<&'a Evidence> {
        match jobs {
            [one] => Some(one),
            [edit, check] if edit.operation == "correct" && check.operation == "verify" => Some(check),
            [first, retry]
                if first.outcome == "incomplete"
                    && first.snapshot == retry.snapshot
                    && first.job < retry.job
                    && matches!(retry.outcome.as_str(), "changes" | "clean") =>
            {
                Some(retry)
            }
            _ => None,
        }
    }

    pub fn step_jobs(&self, step: usize) -> Vec<&Evidence> {
        match step {
            0 => vec![self.result(0, "verify")],
            1 => vec![self.result(0, "correct"), self.result(1, "verify")],
            2 => return self.attempts(1, "review"),
            3 => vec![self.result(1, "correct"), self.result(2, "verify")],
            4 => return self.attempts(2, "review"),
            _ => vec![],
        }
        .into_iter()
        .flatten()
        .collect()
    }

    pub fn complete(&self) -> bool {
        !self.disconnected
            && !self.refreshing
            && !self.unavailable
            && self.view.as_ref().is_some_and(|v| self.cursor() == v.version)
    }

    pub fn reviewed(&self) -> bool {
        self.complete()
            && !self.missing_history()
            && self
                .view
                .as_ref()
                .is_some_and(|v| !v.audit_pending && v.final_evidence() && v.final_activity(self.events.iter()))
    }

    pub fn accepted(&self) -> bool {
        self.reviewed() && self.view.as_ref().is_some_and(|v| v.acceptance_current)
    }

    pub fn missing_history(&self) -> bool {
        let Some(v) = &self.view else { return false };
        let b = &v.budget;
        // A dispatched job can legitimately lack a result. Don't synthesize
        // missing rows, even if a later page has a passing summary.
        b.checks + b.reviews + b.corrections > v.history.len()
            || v.history.iter().any(|e| !self.snapshots.iter().flatten().any(|s| s.0 == e.snapshot))
    }

    pub fn status(&self) -> &'static str {
        if self.refreshing {
            return if self.view.is_none() { "Loading Run" } else { "Refreshing · incomplete activity" };
        }
        if self.unavailable {
            return if self.view.is_none() { "Run unavailable" } else { "Unavailable · last known state" };
        }
        if self.disconnected && self.view.is_none() {
            return "Disconnected";
        }
        let Some(v) = &self.view else { return "No Run recorded" };
        if self.disconnected {
            return "Disconnected · last known state";
        }
        if self.cursor() < v.version {
            return "Incomplete activity";
        }
        if v.stage == "cancelled" && v.cancelled {
            return "Cancelled · shutdown confirmed";
        }
        if v.cancelled || v.stage == "cancelling" {
            return "Cancellation pending · shutdown unconfirmed";
        }
        if v.audit_pending {
            return "Audit pending";
        }
        if v.checkout_busy() {
            return "Verification paused";
        }
        if v.acceptance.is_some() && !v.acceptance_current {
            return "Historical acceptance";
        }
        if v.stage == "closed" {
            return "Closed";
        }
        if v.hold.is_some() || v.stage == "held" {
            return "On hold";
        }
        if v.exception && v.history.iter().any(|e| e.outcome == "incomplete") {
            return "Review interrupted";
        }
        if v.exception {
            return "Exception · owner decision needed";
        }
        if v.snapshot.is_some() && !v.evidence_current {
            return "Evidence not current";
        }
        if self.missing_history() {
            return "Incomplete evidence";
        }
        match v.stage.as_str() {
            "accepted" if self.accepted() => "Accepted by owner",
            "awaiting_owner" if self.reviewed() => "Awaiting acceptance",
            "accepted" | "awaiting_owner" => "Final evidence unverified",
            "requested" => "Awaiting start",
            "verify" => "Ready for checks",
            "correct" if v.decision.is_some() => "Awaiting correction approval",
            "correct" => "Correction needed",
            "review" if v.decision.is_some() => "Awaiting review approval",
            "review" => "Review needed",
            "pending" => "Pending dispatch",
            "thread" | "turn" => "Worker assigned",
            _ => "Unknown state",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Page {
    Activity,
    Findings,
    Tests,
    Snapshots,
    Owners,
    Budget,
    Step(usize),
    Event(String),
    Job(usize),
    Snapshot(String),
    Role(usize),
    Finding(String),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Place {
    pub page: Page,
    pub tab: Page,
    pub focus: String,
    pub scroll: i32,
    pub main_scroll: i32,
    pub following: bool,
    pub seen: usize,
}

impl Place {
    pub fn new(page: Page, cursor: usize) -> Self {
        Self {
            tab: page.clone(),
            following: page == Page::Activity,
            page,
            focus: String::new(),
            scroll: 0,
            main_scroll: 0,
            seen: cursor,
        }
    }

    pub fn scrolled(&mut self, offset: i32, bottom: bool, cursor: usize) {
        self.scroll = offset;
        self.following = self.page == Page::Activity && bottom;
        if self.following {
            self.seen = cursor;
        }
    }

    pub fn unseen(&self, cursor: usize) -> usize {
        if self.page == Page::Activity && !self.following { cursor.saturating_sub(self.seen) } else { 0 }
    }
}
