use super::{by_hand::pages, state::*};

// Only regression tests use these histories. Run the same assertions on
// fresh public LabE pages when supplied, without shipping another recording.
pub(super) fn retry_pages(scoped: bool, job: usize) -> Vec<View> {
    let policy = if scoped { "scoped" } else { "step" };
    if let Ok(data) = std::env::var(format!("MC_R2_{policy}_{job}")) {
        assert!(data.len() <= 65536 && data.lines().count() == 11);
        return data.lines().map(|line| View::parse(line).unwrap()).collect();
    }

    // Split the ordinary review transition into an interruption and a new
    // owner-authorised attempt. The original verdict belongs to the latter.
    let mut input = pages(scoped);
    let i = input.iter().position(|v| v.job(job).is_some()).unwrap();
    let mut interrupted = input[i].clone();
    interrupted.stage = "review".into();
    interrupted.actor = Some(OWNER.into());
    interrupted.decision = Some("review".into());
    interrupted.exception = true;
    interrupted.findings.clone_from(&input[i - 1].findings);
    let mut attempt = interrupted.job(job).unwrap().clone();
    attempt.outcome = "incomplete".into();
    attempt.example = None;
    attempt.id = "a".repeat(32);
    interrupted.history.retain(|e| e.job != job);
    interrupted.history.push(attempt.clone());
    let extra = interrupted.events.len();
    for (n, event) in interrupted.events.iter_mut().enumerate() {
        event.id = format!("{n:032x}");
        event.effect = Some("b".repeat(32));
    }
    let choice = input[i].events.iter_mut().find(|e| e.kind == "decision").unwrap();
    choice.actor = OWNER.into();
    choice.exception = true;
    for page in &mut input[i..] {
        for e in &mut page.history {
            if e.job >= job {
                e.job += 1;
            }
        }
        page.history.push(attempt.clone());
        page.history.sort_unstable_by_key(|e| e.job);
        page.budget.reviews += 1;
        page.budget.wait_left_ms -= 15000;
        page.cursor += extra;
        page.version += extra;
        for e in &mut page.events {
            e.sequence += extra;
            e.at += 15000;
        }
    }
    input.insert(i, interrupted);
    input
}

#[test]
fn captures() {
    for scoped in [false, true] {
        let mut r = Record::default();
        for v in pages(scoped) {
            r.receive(v).unwrap();
        }
        assert_eq!(r.owner_count(), if scoped { 3 } else { 7 });
        assert_eq!(r.status(), "Accepted by owner");
    }
}

fn through(count: usize) -> Record {
    let mut r = Record::default();
    for p in pages(false).into_iter().take(count) {
        r.receive(p).unwrap();
    }
    r
}

#[test]
fn intent_totals_and_final_decision_are_independent_of_inspection() {
    for scoped in [false, true] {
        let mut r = Record::default();
        for p in pages(scoped) {
            let last = p.stage == "accepted";
            let step = p.current_step();
            r.receive(p).unwrap();
            let intents: Vec<_> = r.events.iter().filter(|e| e.actor == OWNER).map(|e| r.operation(e)).collect();
            let expected = if scoped {
                vec!["create", "start", "accept"]
            } else {
                vec!["create", "start", "correct", "review", "correct", "review", "accept"]
            };
            assert_eq!(intents, expected[..intents.len()]);
            assert_eq!(r.accepted(), last);
            if step == Some(5) && !last {
                assert_eq!(r.status(), "Awaiting acceptance");
                assert_eq!(r.owner_count(), expected.len() - 1);
            }
            for i in 0..6 {
                let _ = r.step_jobs(i);
            }
            assert_eq!(r.owner_count(), intents.len());
        }
    }
}

#[test]
fn review_and_fix_keep_exact_sources_even_if_history_is_reordered() {
    let mut r = through(6);
    let source = r.snapshot(1).unwrap().to_string();
    let review = r.result(1, "review").unwrap().clone();
    assert_eq!(review.example, Some([-7, -14, 14]));
    assert_eq!(review.snapshot, source);
    assert_eq!(r.view.as_ref().unwrap().current_step(), Some(3));
    assert!(r.step_jobs(3).is_empty());
    for mut p in pages(false).into_iter().skip(6) {
        p.history.reverse();
        r.receive(p).unwrap();
    }
    assert_eq!(r.step_jobs(2), [&review]);
    assert_eq!(r.step_jobs(3)[0].snapshot, source);
    assert_eq!(r.step_jobs(3)[1].snapshot, r.snapshot(2).unwrap());
    assert_eq!(r.step_jobs(4)[0].outcome, "clean");
    assert_ne!(r.snapshot(2), Some(source.as_str()));
    assert_eq!(r.view.as_ref().unwrap().findings[1].1, "fixed");
}

#[test]
fn malformed_or_unbounded_views_are_rejected() {
    let raw = include_str!("step.jsonl").lines().next().unwrap();
    assert!(View::parse("{").is_err());
    assert!(View::parse(&raw.repeat(200)).is_err());
    for (field, val) in [
        ("schema_version", serde_json::json!(2)),
        ("project", serde_json::json!(0)),
        ("policy", serde_json::json!("unbounded")),
        ("run", serde_json::json!("path/to/project")),
        ("stage", serde_json::json!("<b>working</b>")),
        ("actor", serde_json::json!("a".repeat(65))),
        ("decision", serde_json::json!("invented")),
        ("extra", serde_json::json!(0)),
        ("acceptance_current", serde_json::json!(true)),
        ("cursor", serde_json::json!(0)),
    ] {
        let mut data: serde_json::Value = serde_json::from_str(raw).unwrap();
        data[field] = val;
        assert!(View::parse(&data.to_string()).is_err(), "{field}");
    }
    assert!(View::parse(&raw.replace("\"acceptance\":null,", "")).is_err());
    let mut page = pages(false)[1].clone();
    page.events[1].sequence += 1;
    assert!(Record::default().receive(page).is_err());
}

#[test]
fn stale_mixed_and_conflicting_updates_are_atomic() {
    let mut r = through(6);
    let good = pages(false)[6].clone();
    let mut bad = vec![pages(false)[0].clone(), pages(true)[6].clone(), pages(false)[7].clone()];
    for change in 0..8 {
        let mut p = good.clone();
        match change {
            0 => p.project += 1,
            1 => p.policy = "scoped".into(),
            2 => p.run = "a".repeat(32),
            3 => p.events[0].id = r.events[0].id.clone(),
            4 => p.history[0].snapshot = p.snapshot.clone().unwrap(),
            5 => p.history[0].actor = "private_reviewer".into(),
            6 => p.history[0].outcome = "clean".into(),
            _ => p.snapshot = r.view.as_ref().unwrap().snapshot.clone(),
        }
        bad.push(p);
    }
    let old = r.clone();
    for p in bad {
        assert!(r.receive(p).is_err());
        assert_eq!(r.view, old.view);
        assert_eq!(r.events, old.events);
        assert_eq!(r.snapshots, old.snapshots);
    }
    r.receive(good.clone()).unwrap();
    r.receive(good).unwrap();
    assert_eq!(r.cursor(), 49);
}

#[test]
fn reconnect_uses_verified_cursor_including_overlap_and_partial_page() {
    let mut r = through(5);
    let mut p = pages(false)[5].clone();
    let last = p.events.split_off(2);
    p.cursor -= last.len();
    r.receive(p.clone()).unwrap();
    assert_eq!(r.status(), "Incomplete activity");
    let after = r.cursor();
    r.disconnected = true;
    assert!(r.status().starts_with("Disconnected"));
    assert!(r.receive(pages(false)[6].clone()).is_err());
    assert!(r.disconnected);
    assert_eq!(r.cursor(), after);
    let mut conflict = p.clone();
    conflict.events[0].actor = "unknown".into();
    assert!(r.receive(conflict).is_err());
    let mut tail = p.clone();
    tail.cursor = tail.version;
    tail.events = last;
    r.receive(tail).unwrap();
    assert!(!r.disconnected);
    r.receive(pages(false)[5].clone()).unwrap();
    assert_eq!(r.events, through(6).events);
    assert!(r.receive(p).is_err());
    assert_eq!(r.cursor(), 41);
}

#[test]
fn a_pass_a_missing_review_or_a_forged_receipt_cannot_accept() {
    let mut r = through(9);
    assert!(!r.accepted());
    for fault in 0..4 {
        let mut p = pages(false)[9].clone();
        match fault {
            0 => p.acceptance = None,
            1 => p.events[0].operation = "verify".into(),
            2 => p.history.retain(|e| e.job != 8),
            _ => p.findings[0].1 = "open".into(),
        }
        assert!(r.receive(p).is_err());
        assert!(!r.accepted());
    }
    r.receive(pages(false)[9].clone()).unwrap();
    r.disconnected = true;
    assert!(!r.accepted());
    r.disconnected = false;
    let mut stale = pages(false)[9].clone();
    stale.version += 1;
    stale.cursor += 1;
    stale.events[0].sequence = stale.cursor;
    stale.events[0].id = "a".repeat(32);
    stale.events[0].operation = "retire".into();
    stale.events[0].actor = "core".into();
    stale.stage = "held".into();
    stale.hold = Some("stale_candidate".into());
    stale.acceptance_current = false;
    stale.evidence_current = false;
    r.receive(stale).unwrap();
    assert!(!r.accepted());
    assert_eq!(r.status(), "Historical acceptance");
    let mut revived = pages(false)[9].clone();
    revived.version += 2;
    revived.cursor += 2;
    revived.events[0].sequence = revived.cursor;
    revived.events[0].id = "b".repeat(32);
    assert!(r.receive(revived).is_err());
    assert_eq!(r.status(), "Historical acceptance");
}

#[test]
fn cancellation_waits_for_the_fence_and_missing_data_stays_unknown() {
    let mut r = Record::default();
    assert_eq!(r.status(), "No Run recorded");
    r.receive(pages(false)[0].clone()).unwrap();
    let v = r.view.as_mut().unwrap();
    v.cancelled = true;
    v.stage = "cancelling".into();
    v.hold = Some("manual_reconciliation".into());
    assert_eq!(r.status(), "Cancellation pending · shutdown unconfirmed");
    r.view.as_mut().unwrap().stage = "cancelled".into();
    assert_eq!(r.status(), "Cancelled · shutdown confirmed");
    let mut r = through(6);
    for (stage, expected) in [("held", "On hold"), ("unreported", "Unknown state")] {
        r.view.as_mut().unwrap().stage = stage.into();
        assert_eq!(r.status(), expected);
    }
    r.view.as_mut().unwrap().audit_pending = true;
    assert_eq!(r.status(), "Audit pending");
    let mut r = through(6);
    r.view.as_mut().unwrap().evidence_current = false;
    assert_eq!(r.status(), "Evidence not current");
    let mut r = through(6);
    r.view.as_mut().unwrap().history.remove(0);
    assert_eq!(r.status(), "Incomplete evidence");
    assert!(r.step_jobs(0).is_empty());
    let mut r = through(6);
    let v = r.view.as_mut().unwrap();
    v.exception = true;
    v.history[3].outcome = "incomplete".into();
    v.history[3].example = None;
    assert_eq!(r.status(), "Review interrupted");
}

#[test]
fn activity_follows_until_scrolled_then_counts_only_unseen_events() {
    let mut place = Place::new(Page::Activity, 41);
    assert_eq!(place.unseen(49), 0);
    place.scrolled(123, false, 41);
    let saved = place.clone();
    assert_eq!(place.unseen(49), 8);
    assert_eq!(saved.scroll, 123);
    place.scrolled(400, true, 49);
    assert_eq!(place.unseen(54), 0);
    assert_eq!(saved.unseen(54), 13);
}

#[test]
fn r1_refuse_contradictory_final_pages_without_advancing() {
    for scoped in [false, true] {
        let input = pages(scoped);
        let reject = |i: usize, fault: &str, change: &dyn Fn(&mut View)| {
            let mut r = Record::default();
            for p in &input[..i] {
                r.receive(p.clone()).unwrap();
            }
            let old = r.clone();
            let mut page = input[i].clone();
            change(&mut page);
            assert!(r.receive(page).is_err(), "scoped={scoped} {fault}");
            assert_eq!(r.view, old.view);
            assert_eq!(r.events, old.events);
            assert_eq!(r.snapshots, old.snapshots);
            assert!(!r.accepted());
        };
        reject(1, "early accept", &|p| p.events[0].operation = "accept".into());
        reject(8, "open finding", &|p| p.findings[1].1 = "open".into());
        reject(8, "missing finding", &|p| p.findings.truncate(1));
        reject(8, "failed checks", &|p| p.checks = Some("failed".into()));
        reject(8, "missing decision", &|p| p.decision = None);
        reject(8, "interrupted", &|p| p.history.last_mut().unwrap().outcome = "incomplete".into());
        reject(8, "wrong snapshot", &|p| p.history.last_mut().unwrap().snapshot = "f".repeat(32));
        reject(8, "missing review outcome", &|p| p.events.last_mut().unwrap().operation = "deliver".into());
        reject(8, "review exception", &|p| p.events.last_mut().unwrap().exception = true);
        reject(9, "exception", &|p| p.exception = true);
        reject(9, "non-owner", &|p| p.events[0].actor = "core".into());
        reject(9, "decision exception", &|p| p.events[0].exception = true);
        reject(9, "missing accept", &|p| p.events[0].operation = "start".into());
        for operation in ["accept", "reject", "retire", "capture"] {
            reject(9, operation, &|p| {
                let mut extra = p.events[0].clone();
                extra.id = "e".repeat(32);
                extra.sequence += 1;
                extra.operation = operation.into();
                if matches!(operation, "retire" | "capture") {
                    extra.actor = "core".into();
                    extra.kind = "outcome".into();
                }
                p.events.push(extra);
                p.version += 1;
                p.cursor += 1;
            });
        }
    }
}

#[test]
fn r1_interrupted_review_keeps_the_owner_exception() {
    for scoped in [false, true] {
        let input = pages(scoped);
        let mut r = Record::default();
        for p in &input[..8] {
            r.receive(p.clone()).unwrap();
        }
        let mut interrupted = input[8].clone();
        interrupted.stage = "review".into();
        interrupted.decision = Some("review".into());
        interrupted.exception = true;
        interrupted.findings.clone_from(&input[7].findings);
        interrupted.history.iter_mut().find(|e| e.job == 8).unwrap().outcome = "incomplete".into();
        r.receive(interrupted).unwrap();
        assert_eq!(r.status(), "Review interrupted");
        assert_eq!(r.step_jobs(4)[0].outcome, "incomplete");
        assert!(!r.reviewed());
        assert!(!r.accepted());
    }
}

#[test]
fn r1_final_reconnect_uses_event_sequence_and_keeps_noncurrent_states() {
    for scoped in [false, true] {
        let mut input = pages(scoped);
        let mut last = input.pop().unwrap();
        let review = input.pop().unwrap();
        let mut r = Record::default();
        for p in input {
            r.receive(p).unwrap();
        }
        // Even with a complete final summary, moving the genuine owner event
        // just before the review outcome must fail on sequence alone.
        let mut reversed = last.clone();
        reversed.events = review.events.clone();
        let mut result = reversed.events.pop().unwrap();
        let mut decision = last.events[0].clone();
        std::mem::swap(&mut decision.sequence, &mut result.sequence);
        decision.at = result.at;
        reversed.events.extend([decision, result]);
        assert!(r.receive(reversed).is_err());
        assert_eq!(r.status(), if scoped { "Review needed" } else { "Awaiting review approval" });

        // The current summary can arrive before the acceptance event. Include
        // an overlap, reordered job rows and an extra observation at the same time.
        let mut extra = last.events[0].clone();
        extra.id = "d".repeat(32);
        extra.kind = "outcome".into();
        extra.actor = "core".into();
        extra.operation = "observe".into();
        last.events[0].sequence += 1;
        last.events[0].at = review.events.last().unwrap().at;
        extra.at = last.events[0].at;
        last.events.insert(0, extra);
        last.cursor += 1;
        last.version += 1;
        last.history.reverse();
        last.findings.reverse();
        let mut partial = last.clone();
        partial.events = review.events;
        partial.cursor = review.cursor;
        r.receive(partial.clone()).unwrap();
        assert_eq!(r.status(), "Incomplete activity");
        assert!(!r.accepted());
        r.disconnected = true;
        last.events.insert(0, partial.events.last().unwrap().clone());
        last.history.reverse();
        last.findings.reverse();
        r.receive(last.clone()).unwrap();
        r.receive(last).unwrap();
        assert!(r.accepted());
        r.view.as_mut().unwrap().audit_pending = true;
        assert_eq!(r.status(), "Audit pending");
        assert!(!r.accepted());
    }
}

#[test]
fn r1_delivery_target_needs_a_unique_dispatch() {
    let mut r = through(6);
    let send = r.events.iter().find(|e| e.operation == "deliver" && r.operation(e) == "review").unwrap().clone();
    let mut conflict = r
        .events
        .iter()
        .find(|e| e.effect == send.effect && e.operation == "review" && e.kind == "dispatch")
        .unwrap()
        .clone();
    for op in ["correct", "unknown"] {
        conflict.operation = op.into();
        r.events.push(conflict.clone());
        assert_eq!(r.operation(&send), "deliver");
        r.events.pop();
    }
    r.events.retain(|e| e.kind != "dispatch");
    assert_eq!(r.operation(&send), "deliver");
}

#[test]
fn r2_retry_preserves_attempts_and_the_exact_verdict() {
    for scoped in [false, true] {
        for (job, candidate, verdict) in [(5, 1, "changes"), (8, 2, "clean")] {
            let mut r = Record::default();
            for mut page in retry_pages(scoped, job) {
                assert_eq!(page.policy == "scoped", scoped);
                page.history.reverse();
                let accepted = page.stage == "accepted";
                let retry = page.job(job + 1).cloned();
                let first = page.job(job).cloned();
                r.receive(page).unwrap();
                assert_eq!(r.accepted(), accepted);
                let Some(first) = first else { continue };
                let jobs = r.step_jobs(2 * candidate);
                assert_eq!(Some(first.snapshot.as_str()), r.snapshot(candidate));
                assert_eq!(first.outcome, "incomplete");
                let Some(retry) = retry else {
                    assert_eq!(r.status(), "Review interrupted");
                    assert_eq!(jobs, [&first]);
                    assert!(!r.reviewed());
                    continue;
                };
                assert_eq!(retry.outcome, verdict);
                assert_eq!(retry.snapshot, first.snapshot);
                assert_ne!(retry.id, first.id);
                assert_eq!(jobs, [&first, &retry]);
                assert_eq!(r.result(candidate, "review"), Some(&retry));
                if job == 5 {
                    assert_eq!(retry.example, Some([-7, -14, 14]));
                    if let Some(fix) = r.result(1, "correct") {
                        assert_eq!(fix.snapshot, retry.snapshot);
                    }
                }
            }
            assert!(r.accepted());
            assert_eq!(r.owner_count(), if scoped { 4 } else { 8 });
            r.disconnected = true;
            assert!(!r.reviewed() && !r.accepted());
            r.disconnected = false;
            r.view.as_mut().unwrap().audit_pending = true;
            assert!(!r.reviewed() && !r.accepted());
            let v = r.view.as_mut().unwrap();
            v.audit_pending = false;
            v.acceptance_current = false;
            v.evidence_current = false;
            v.stage = "held".into();
            assert_eq!(r.status(), "Historical acceptance");
            assert!(!r.reviewed() && !r.accepted());
            assert_eq!(r.step_jobs(2 * candidate).len(), 2);
        }
    }
}

#[test]
fn r2_distinguish_conflicts_and_unrelated_snapshots() {
    for (scoped, job, candidate) in [(false, 5, 1), (false, 8, 2), (true, 5, 1), (true, 8, 2)] {
        let mut r = Record::default();
        for page in retry_pages(scoped, job) {
            r.receive(page).unwrap();
        }
        let mut conflict = r.clone();
        let first = conflict.view.as_mut().unwrap().history.iter_mut().find(|e| e.job == job).unwrap();
        first.outcome = if job == 5 { "clean" } else { "changes" }.into();
        first.example = (job == 8).then_some([-7, -14, 14]);
        assert!(conflict.result(candidate, "review").is_none());
        assert!(!conflict.reviewed() && !conflict.accepted());
        assert_eq!(conflict.step_jobs(2 * candidate).len(), 2);

        let unrelated = r.snapshot(0).unwrap().to_string();
        let v = r.view.as_mut().unwrap();
        v.history.iter_mut().find(|e| e.job == job + 1).unwrap().snapshot = unrelated;
        assert_eq!(r.step_jobs(2 * candidate), [r.view.as_ref().unwrap().job(job).unwrap()]);
        assert_eq!(r.result(candidate, "review").unwrap().outcome, "incomplete");
        assert!(!r.reviewed() && !r.accepted());
    }
}

#[test]
fn same_version_clock_only_refresh_preserves_proof() {
    for active in [false, true] {
        let mut r = through(10);
        if active {
            let mut worker = pages(false)[0].clone();
            worker.stage = "thread".into();
            worker.decision = None;
            worker.actor = Some("private_worker".into());
            r = Record::default();
            r.receive(worker).unwrap();
        }
        let mut page = r.view.clone().unwrap();
        if active {
            page.budget.active_left_ms -= 100;
        } else {
            page.budget.wait_left_ms -= 100;
        }
        let old_events = r.events.clone();
        r.receive(page.clone()).unwrap();
        assert_eq!(r.events, old_events);
        assert_eq!(r.accepted(), !active);
        for change in 0..7 {
            let mut bad = page.clone();
            match change {
                0 => bad.budget.deadline += 1,
                1 => bad.budget.wait_left_ms += 1,
                2 => bad.budget.active_left_ms += 1,
                3 => bad.acceptance = Some("1".repeat(32)),
                4 => bad.audit_pending = true,
                5 if active => bad.budget.wait_left_ms -= 1,
                5 => bad.budget.active_left_ms -= 1,
                _ if active => bad.actor = None,
                _ => bad.history[0].id = "f".repeat(32),
            }
            assert!(r.receive(bad).is_err());
            assert_eq!(r.view.as_ref(), Some(&page));
        }
    }
}

#[test]
fn cold_load_recovers_exact_inputs_without_inventing_revisions() {
    for scoped in [false, true] {
        for input in [pages(scoped), retry_pages(scoped, 5), retry_pages(scoped, 8)] {
            let mut r = Record::default();
            let mut last = input.last().unwrap().clone();
            let events = input.iter().flat_map(|v| v.events.clone()).collect::<Vec<_>>();
            for chunk in events.chunks(32) {
                last.events = chunk.to_vec();
                last.cursor = chunk.last().unwrap().sequence;
                r.receive(last.clone()).unwrap();
                assert_eq!(r.accepted(), last.cursor == last.version);
            }
            for n in 0..3 {
                let key = input.iter().find(|p| p.evidence_current && p.budget.corrections == n).unwrap();
                assert_eq!(r.snapshot(n), key.snapshot.as_deref());
            }
            assert_eq!(
                r.step_jobs(2).len(),
                1 + usize::from(input.len() == 11 && last.job(5).unwrap().outcome == "incomplete")
            );
        }
    }
}

mod observation {
    use super::*;
    use crate::mission_control::observer::{Failure, Pull, Session, Target};

    fn target() -> Target {
        Target::new(1, pages(false)[0].run.clone()).unwrap()
    }

    fn reply(request: u64, index: usize, after: usize) -> String {
        let pages: Vec<serde_json::Value> =
            include_str!("step.jsonl").lines().map(|l| serde_json::from_str(l).unwrap()).collect();
        let mut v = pages[index].clone();
        let events: Vec<_> =
            pages[..=index].iter().flat_map(|p| p["events"].as_array().unwrap()).skip(after).take(32).collect();
        v["cursor"] = (after + events.len()).into();
        v["events"] = serde_json::json!(events);
        serde_json::json!({"type":"run_view","request":request,"view":v}).to_string()
    }

    fn busy(request: u64, index: usize, after: usize) -> String {
        let mut r: serde_json::Value = serde_json::from_str(&reply(request, index, after)).unwrap();
        let v = &mut r["view"];
        v["stage"] = "held".into();
        v["hold"] = "git_busy".into();
        v["actor"] = serde_json::Value::Null;
        v["decision"] = serde_json::Value::Null;
        v["exception"] = false.into();
        v["acceptance_current"] = false.into();
        v["evidence_current"] = false.into();
        r.to_string()
    }

    fn check_contention(index: usize, cold: bool) {
        let current = through(index + 1);
        let held = if cold {
            let mut p = Pull::new(target(), Record::default());
            assert!(p.receive(1, &busy(1, index, 0)).unwrap().is_none());
            p.receive(2, &busy(2, index, 32)).unwrap().unwrap()
        } else {
            let mut p = Pull::new(target(), current.clone());
            p.receive(1, &busy(1, index, current.cursor())).unwrap().unwrap()
        };
        assert_eq!(held.events, current.events);
        assert!(!held.reviewed() && !held.accepted());
        let mut p = Pull::new(target(), held);
        assert_eq!(p.after(), 0);
        assert!(p.receive(3, &reply(3, index, 0)).unwrap().is_none());
        let restored = p.receive(4, &reply(4, index, 32)).unwrap().unwrap();
        assert_eq!(restored.events, current.events);
        assert_eq!(restored.view, current.view);
        assert_eq!(restored.accepted(), index == 9);
    }

    #[test]
    fn r1_finding_contention() {
        check_contention(5, false);
    }

    #[test]
    fn r1_accepted_contention() {
        check_contention(9, false);
    }

    #[test]
    fn r1_finding_cold_release() {
        check_contention(5, true);
    }

    #[test]
    fn r1_accepted_cold_release() {
        check_contention(9, true);
    }

    #[test]
    fn r1_checkout_preserves_authority_and_immutable_evidence() {
        for index in [5, 9] {
            let current = through(index + 1);
            let mut p = Pull::new(target(), current.clone());
            let held = p.receive(1, &busy(1, index, p.after())).unwrap().unwrap();
            let mut p = Pull::new(target(), held.clone());
            p.receive(2, &busy(2, index, 0)).unwrap();
            let repeated = p.receive(3, &busy(3, index, 32)).unwrap().unwrap();
            let mask = busy(4, index, current.cursor());
            for (record, line) in [(current, mask), (repeated, reply(4, index, 0))] {
                let mut raw: serde_json::Value = serde_json::from_str(&line).unwrap();
                for (field, value) in [
                    ("revision", "c".repeat(64).into()),
                    ("acceptance", "d".repeat(32).into()),
                    ("hold", "settlement_pending".into()),
                    ("actor", "private_reviewer".into()),
                    ("decision", "reject".into()),
                    ("exception", true.into()),
                ] {
                    let mut bad = raw.clone();
                    bad["view"][field] = value;
                    assert!(Pull::new(target(), record.clone()).receive(4, &bad.to_string()).is_err(), "{field}");
                }
                raw["view"]["budget"]["deadline"] = 1.into();
                assert!(Pull::new(target(), record).receive(4, &raw.to_string()).is_err());
            }
        }
    }

    #[test]
    fn r1_cold_release_cannot_supply_a_different_owner_action() {
        let mut p = Pull::new(target(), Record::default());
        p.receive(1, &busy(1, 5, 0)).unwrap();
        let held = p.receive(2, &busy(2, 5, 32)).unwrap().unwrap();
        let mut p = Pull::new(target(), held);
        let forged = reply(3, 5, 0).replace("\"decision\":\"correct\"", "\"decision\":\"accept\"");
        assert!(p.receive(3, &forged).is_err());
    }

    #[test]
    fn r1_mixed_verification_restarts_only_once() {
        let mut p = Pull::new(target(), Record::default());
        assert!(p.receive(1, &busy(1, 9, 0)).unwrap().is_none());
        assert!(p.receive(2, &reply(2, 9, 32)).unwrap().is_none());
        assert_eq!(p.after(), 0);
        assert!(p.receive(3, &reply(3, 9, 0)).unwrap().is_none());
        assert!(p.receive(4, &busy(4, 9, 32)).is_err());
    }

    #[test]
    fn r1_checkout_cannot_revive_a_retired_receipt() {
        let mut p = Pull::new(target(), through(10));
        let held = p.receive(1, &busy(1, 9, 60)).unwrap().unwrap();
        let mut p = Pull::new(target(), held);
        for after in [0, 32] {
            let mut raw: serde_json::Value = serde_json::from_str(&busy(2, 9, after)).unwrap();
            let v = &mut raw["view"];
            v["hold"] = "stale_candidate".into();
            v["version"] = 62.into();
            if after == 0 {
                assert!(p.receive(2, &raw.to_string()).unwrap().is_none());
                continue;
            }
            v["cursor"] = 62.into();
            for n in 61..=62 {
                v["events"].as_array_mut().unwrap().push(serde_json::json!({
                    "sequence":n,"id":format!("{n:032x}"),"at":86400100,"actor":"core","kind":"outcome",
                    "operation":"capture","effect":null,"exception":false
                }));
            }
            let retired = p.receive(2, &raw.to_string()).unwrap().unwrap();
            assert_eq!(retired.status(), "Historical acceptance");
            for line in [busy(3, 9, 60), reply(3, 9, 60)] {
                let mut revived: serde_json::Value = serde_json::from_str(&line).unwrap();
                revived["view"]["version"] = 62.into();
                revived["view"]["cursor"] = 62.into();
                assert!(Pull::new(target(), retired.clone()).receive(3, &revived.to_string()).is_err());
            }
        }
    }

    #[test]
    fn r1_conflicting_overlap_cannot_raise_the_floor() {
        let mut s = Session::new(target());
        let generation = s.begin().unwrap();
        let mut first = s.pull();
        s.receive(generation, &mut first, 1, &reply(1, 8, 0)).unwrap();
        s.disconnect();
        let again = s.begin().unwrap();
        let mut second = s.pull();
        let bad = reply(2, 9, 0).replace(&pages(false)[0].events[0].id, &"f".repeat(32));
        assert!(s.receive(again, &mut second, 2, &bad).is_err());
        s.disconnect();
        let fresh = s.begin().unwrap();
        let mut third = s.pull();
        assert!(s.receive(fresh, &mut third, 3, &reply(3, 8, 0)).unwrap().is_none());
        let full = s.receive(fresh, &mut third, 4, &reply(4, 8, 32)).unwrap().unwrap();
        assert!(s.finish(fresh, full));
        assert!(s.record.reviewed() && !s.record.accepted());
    }

    #[test]
    fn r1_interruption_keeps_the_floor_without_publishing_a_page() {
        for index in [8, 9] {
            let mut s = Session::new(target());
            let generation = s.begin().unwrap();
            let mut first = s.pull();
            assert!(s.receive(generation, &mut first, 1, &reply(1, 8, 0)).unwrap().is_none());
            s.disconnect(); // same teardown on timeout and EOF
            for id in 2..5 {
                let next = s.begin().unwrap();
                let mut pull = s.pull();
                assert!(s.receive(next, &mut pull, id, &reply(id, 5, 0)).is_err());
                assert!(!s.finish(next, through(6)));
                s.disconnect();
                assert!(s.record.view.is_none() && s.record.events.is_empty());
            }
            let next = s.begin().unwrap();
            let mut pull = s.pull();
            assert!(s.receive(generation, &mut first, 5, &reply(5, 9, 32)).is_err());
            assert!(s.receive(next, &mut pull, 6, &reply(6, index, 0)).unwrap().is_none());
            let full = s.receive(next, &mut pull, 7, &reply(7, index, 32)).unwrap().unwrap();
            assert!(s.finish(next, full));
            assert!(s.record.reviewed());
            assert_eq!(s.record.accepted(), index == 9);
        }
    }

    #[test]
    fn r1_only_a_new_selection_resets_the_floor() {
        for project in [1, 2] {
            let mut s = Session::new(target());
            let generation = s.begin().unwrap();
            let mut first = s.pull();
            // Even a gap that starts recovery survives losing the connection.
            assert!(s.receive(generation, &mut first, 1, &reply(1, 9, 32)).unwrap().is_none());
            s.disconnect();
            let again = s.begin().unwrap();
            let mut second = s.pull();
            assert!(s.receive(again, &mut second, 2, &reply(2, 8, 0)).is_err());
            s.select(Target::new(project, target().run).unwrap());
            let fresh = s.begin().unwrap();
            let mut third = s.pull();
            assert!(s.receive(again, &mut second, 3, &reply(3, 9, 0)).is_err());
            let raw = reply(4, 0, 0).replace("\"project\":1", &format!("\"project\":{project}"));
            let record = s.receive(fresh, &mut third, 4, &raw).unwrap().unwrap();
            assert!(s.finish(fresh, record));
            assert_eq!(s.record.cursor(), 1);
        }
    }

    #[test]
    fn one_version_per_refresh_bounded_recovery() {
        let mut p = Pull::new(target(), Record::default());
        let first = reply(1, 8, 0);
        assert!(p.receive(1, &first).unwrap().is_none());
        assert_eq!(p.after(), 32);
        assert!(p.receive(2, &reply(2, 9, 32)).unwrap().is_none());
        assert_eq!(p.after(), 0);
        assert!(p.receive(3, &reply(3, 9, 0)).unwrap().is_none());
        let full = p.receive(4, &reply(4, 9, 32)).unwrap().unwrap();
        assert!(full.accepted());
        let mut p = Pull::new(target(), full);
        assert_eq!(p.after(), 60);
        let cursor = r#"{"type":"run_error","request":5,"code":"cursor"}"#;
        assert!(p.receive(5, cursor).unwrap().is_none());
        assert_eq!(p.after(), 0);
        assert!(p.receive(6, &reply(6, 9, 0)).unwrap().is_none());
        assert!(p.receive(7, &reply(7, 9, 32)).unwrap().unwrap().accepted());
        let mut p = Pull::new(target(), through(5));
        assert!(p.receive(5, cursor).unwrap().is_none());
        assert!(p.receive(6, &cursor.replace('5', "6")).is_err());
    }

    #[test]
    fn recovery_never_forgets_newer_evidence_or_prefixes() {
        let mut p = Pull::new(target(), Record::default());
        assert!(p.receive(1, &reply(1, 8, 0)).unwrap().is_none());
        assert!(p.receive(2, &reply(2, 9, 32)).unwrap().is_none());
        assert!(p.receive(3, &reply(3, 8, 0)).is_err());

        let mut p = Pull::new(target(), Record::default());
        p.receive(1, &reply(1, 8, 0)).unwrap();
        p.receive(2, &reply(2, 9, 32)).unwrap();
        let other = reply(3, 9, 0).replace(&pages(false)[0].events[0].id, &"f".repeat(32));
        assert!(p.receive(3, &other).is_err());
    }

    #[test]
    fn gap_retries_once_and_immutable_overlap_is_checked() {
        let mut p = Pull::new(target(), through(5));
        assert!(p.receive(1, &reply(1, 9, 38)).unwrap().is_none());
        assert_eq!(p.after(), 0);
        assert!(p.receive(2, &reply(2, 9, 38)).is_err());
        let mut p = Pull::new(target(), through(5));
        assert!(p.receive(1, &reply(1, 9, 34)).unwrap().unwrap().accepted());
        let mut p = Pull::new(target(), through(5));
        let bad = reply(1, 9, 34).replace(&through(5).events[35].id, &"a".repeat(32));
        assert!(p.receive(1, &bad).is_err());
    }

    #[test]
    fn a_gap_cannot_roll_the_observation_back() {
        let mut p = Pull::new(target(), Record::default());
        // A missing first page is recoverable. The core already reported
        // version 60, so a replay of version 59 cannot be current.
        assert!(p.receive(1, &reply(1, 9, 32)).unwrap().is_none());
        assert_eq!(p.after(), 0);
        assert!(p.receive(2, &reply(2, 8, 0)).is_err());
    }

    #[test]
    fn audit_export_needs_a_full_consistent_refresh() {
        let mut record = through(10);
        record.view.as_mut().unwrap().audit_pending = true;
        let mut p = Pull::new(target(), record);
        assert_eq!(p.after(), 0);
        assert!(p.receive(1, &reply(1, 9, 0)).unwrap().is_none());
        assert!(p.receive(2, &reply(2, 9, 32)).unwrap().unwrap().accepted());
    }

    #[test]
    fn strict_correlated_pages_only() {
        let good = reply(1, 0, 0);
        for bad in [
            good.replace("\"request\":1", "\"request\":true"),
            good.replace("\"request\":1", "\"request\":2"),
            good.replace("\"request\":1", "\"request\":1,\"request\":1"),
            good.replace("\"project\":1", "\"project\":2"),
            good.replace("\"version\":1", "\"version\":257"),
            good.replace("\"view\":", "\"challenge\":null,\"view\":"),
            good.replace(&target().run, &"a".repeat(32)),
            good.clone() + &" ".repeat(65536),
            r#"{"type":"run_error","request":1,"code":"unknown"}"#.into(),
            "[]".into(),
        ] {
            assert!(Pull::new(target(), Record::default()).receive(1, &bad).is_err());
        }
        let mut p = Pull::new(target(), through(5));
        assert_eq!(
            p.receive(1, r#"{"type":"run_error","request":1,"code":"unavailable"}"#).unwrap_err(),
            Failure::Unavailable
        );
        assert!(Target::new(0, target().run).is_none());
        assert!(Target::new(1, "wrong".into()).is_none());
        assert!(Target::new(1 << 53, target().run).is_none());
    }
}

#[test]
fn generation_and_selection_retire_outstanding_requests() {
    use super::observer::{Session, Target};
    let t = Target::new(1, pages(false)[0].run.clone()).unwrap();
    let mut s = Session::new(t.clone());
    s.record = through(10);
    let old = s.begin().unwrap();
    assert!(s.begin().is_none());
    assert!(!s.record.accepted());
    s.disconnect();
    assert!(s.record.disconnected && !s.record.accepted());
    let current = s.begin().unwrap();
    assert!(!s.finish(old, through(10)));
    assert!(s.finish(current, through(10)));
    assert!(s.record.accepted());

    for target in [t.clone(), Target::new(2, t.run.clone()).unwrap()] {
        let late = s.begin().unwrap();
        s.select(target);
        assert!(s.record.view.is_none());
        assert!(!s.finish(late, through(10)));
        assert!(s.record.view.is_none());
    }
}

#[test]
fn observation_requires_a_matching_primary() {
    use super::connected::hello;
    assert!(hello(r#"{"type":"hello","protocol":29,"state":"idle","commands":[]}"#));
    for raw in [r#"{"type":"hello","protocol":28}"#, r#"{"type":"hello","protocol":"29"}"#, r#"{"type":"desk"}"#] {
        assert!(!hello(raw));
    }
}
