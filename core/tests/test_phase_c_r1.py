"""Independent review R1. Every change below is confined to the synthetic lab."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from abel_core import git_state, gitbox
from abel_core.desk_store import DeskError
from abel_core.run_storage import MAX_FILE
from phase_c_lab import Pilot, WORKER, pilot, receiver  # noqa: F401
from test_runs import cancel, refused, send


def approved(p, *, report=False):
    m = p.capture(recipients=(WORKER,)) if report else p.d.snapshot(
        p.run, ("source",), recipients=(WORKER,))
    selection = p.packet_for(m) if report else p.packet_for(m, WORKER, "work", "source")
    brief, mark = p.d.proposal(p.run, selection)
    return m, selection, mark, p.d.approve(p.run, selection, mark)


def mutate(p, fault):
    path = {"base": p.repo / "refs/heads/main", "tip": p.repo / "refs/heads" / p.ref,
            "generation": p.private / "current", "index": p.own / "index",
            "work": p.top / "source", "report": p.report}[fault]
    old = path.read_bytes()
    path.write_bytes(b"1" * 40 + b"\n" if fault in ("base", "tip") else b"changed")
    return lambda: path.write_bytes(old)


@pytest.mark.parametrize("fault", ["base", "tip", "generation", "index", "work", "report"])
def test_c01_late_failure_preserves_prior_authority(pilot, fault):
    p = pilot
    m, _, _, effect = approved(p)
    undo = []

    def late(stage):
        if stage == "manifest_uncommitted":
            undo.append(mutate(p, fault))

    p.d.checkpoint = late
    with pytest.raises(DeskError):
        if fault == "report":
            p.capture(recipients=(WORKER,))
        else:
            p.d.snapshot(p.run, ("source",), recipients=(WORKER,))
    undo[0]()
    p.restart()
    inv = p.d.inventory(p.run)
    assert list(inv["artifacts"]) == [m["id"]]
    assert inv["artifacts"][m["id"]]["status"] == "captured"
    assert len(inv["orphans"]) == 1
    assert inv["deliveries"][0]["state"] == "pending"
    p.d.deliver(effect, WORKER, receiver(WORKER, []))


def test_c01_lost_ack_is_not_recorded_as_capture_failure(pilot):
    p = pilot

    def fail(stage):
        if stage == "manifest":
            raise OSError("simulated lost ack")

    p.d.checkpoint = fail
    with refused("capture_committed"):
        p.d.snapshot(p.run, ("source",))
    p.restart()
    inv = p.d.inventory(p.run)
    assert len(inv["artifacts"]) == 1 and not inv["orphans"]
    assert not any("problem" in json.loads(e["metadata"]) for e in p.d.inspect(p.run)["events"])


@pytest.mark.parametrize("fault", ["too_large", "archive", "collision", "unsupported_path",
                                   "missing", "mode", "invalid_ref", "malformed", "symlink"])
def test_c02_restoration_never_restores_authority(pilot, fault):
    p = pilot
    m, selection, _, effect = approved(p)
    source = p.top / "source"
    if fault in ("too_large", "archive"):
        old = source.read_bytes()
        source.write_bytes(b"x" * (MAX_FILE + 1) if fault == "too_large" else b"PK\x03\x04bad")
        restore = lambda: source.write_bytes(old)
    elif fault in ("collision", "unsupported_path"):
        path = p.top / ("Source" if fault == "collision" else ".gitattributes")
        path.write_text("extra")
        restore = lambda: path.rename(p.home / "extra")
    elif fault == "mode":
        old = source.stat().st_mode
        source.chmod(0o4644)
        restore = lambda: source.chmod(old)
    elif fault in ("missing", "symlink"):
        saved = p.home / "saved"
        source.rename(saved)
        if fault == "symlink":
            source.symlink_to(saved)
        restore = lambda: saved.replace(source)
    else:
        path = p.repo / "refs/heads/main" if fault == "invalid_ref" else p.private / "current"
        old = path.read_bytes()
        path.write_bytes(b"invalid")
        restore = lambda: path.write_bytes(old)
    inv = p.d.inventory(p.run)
    assert inv["artifacts"][m["id"]]["status"] != "captured"
    restore()
    p.restart()
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "held"
    with refused("not_pending"):
        p.d.deliver(effect, WORKER, pytest.fail)
    with pytest.raises(DeskError):
        p.d.proposal(p.run, selection)
    fresh, _, _, new = approved(p)
    assert fresh["id"] != m["id"] and new != effect
    p.d.deliver(new, WORKER, receiver(WORKER, []))


@pytest.mark.parametrize("fault", ["base", "generation"])
def test_c03_dispatch_audit_drift(tmp_path, monkeypatch, fault):
    p = Pilot(tmp_path, start=False)
    with p.d:
        p.d.protect(p.run, p.base)
        flush = p.d.flush
        changes = []

        def flushing(run):
            flush(run)
            if not changes and p.d.inspect(run)["effects"][0]["state"] == "sending":
                changes.append(mutate(p, fault))

        monkeypatch.setattr(p.d, "flush", flushing)
        with pytest.raises(DeskError):
            send(p.d, p.run)
        assert changes and not p.calls
        changes[0]()
        assert p.d.inspect(p.run)["effects"][0]["state"] == "submission_uncertain"
    with p.open(grants={p.grant}):
        assert not p.calls


@pytest.mark.parametrize("fault", ["pointer", "missing", "conflict", "after_audit"])
def test_c03_background_report_cannot_downgrade_managed_run(pilot, fault):
    p = pilot
    m, _, _, effect = approved(p, report=True)
    assert m["validation"] == "background"
    if fault in ("pointer", "after_audit"):
        if fault == "pointer":
            (p.private / "current").rename(p.private / "saved")
    else:
        def damage(db):
            if fault == "missing":
                db.execute("DROP TRIGGER immutable_managed_holds_DELETE")
                db.execute("DELETE FROM managed_holds")
            else:
                db.execute("DROP TRIGGER immutable_managed_holds_UPDATE")
                db.execute("UPDATE managed_holds SET fingerprint='changed'")
        p.d._do(damage)
    p.restart()
    if fault == "after_audit":
        def damage_on_flush(stage):
            if stage == "dispatch_audited":
                mutate(p, "generation")
        p.d.checkpoint = damage_on_flush
    else:
        assert p.d.inventory(p.run)["protection"] == "quarantine"
    calls = []
    with pytest.raises(DeskError):
        p.d.deliver(effect, WORKER, receiver(WORKER, calls))
    assert calls == []


def test_c03_worker_callback_has_no_locks_and_stop_survives_damage(tmp_path):
    p = Pilot(tmp_path, start=False)
    with p.d:
        p.d.protect(p.run, p.base)
        fake = p.d.send

        def receive(ticket):
            assert not p.d._mutex._is_owned()
            with git_state.exclusive(gitbox.Layout(p.top, p.repo, p.own)):
                return fake(ticket)

        p.d.send = receive
        send(p.d, p.run)
        send(p.d, p.run)
        mutate(p, "generation")
        cancel(p.d, p.run)
        assert [t.operation for t in p.calls] == ["thread", "turn", "stop"]


def test_c04_explicit_retry_for_proven_unsent_contention_only(pilot):
    p = pilot
    _, selection, mark, effect = approved(p)
    lock = p.own / "index.lock"
    lock.touch()
    with refused("git_busy"):
        p.d.deliver(effect, WORKER, pytest.fail)
    lock.rename(p.home / "retained-lock")
    p.restart()
    assert p.approve(selection) == effect
    with refused("not_pending"):
        p.d.deliver(effect, WORKER, pytest.fail)
    assert p.d.retry(effect, mark) == effect
    calls = []
    p.d.deliver(effect, WORKER, receiver(WORKER, calls))
    with pytest.raises(DeskError):
        p.d.retry(effect, mark)
    assert len(calls) == 1


@pytest.mark.parametrize("fault", ["malformed", "missing_fields", "size", "forged", "missing_row"])
def test_inventory_checks_immutable_authority_per_entry(pilot, fault):
    p = pilot
    m, _, _, _ = approved(p, report=True)
    other = p.capture()
    key = m["id"]

    def damage(db):
        if fault == "missing_row":
            db.execute("DROP TRIGGER immutable_artifacts_DELETE")
            db.execute("DELETE FROM artifacts WHERE id=?", (key,))
            return
        db.execute("DROP TRIGGER immutable_artifacts_UPDATE")
        if fault == "size":
            db.execute("UPDATE artifacts SET size=size+1 WHERE id=?", (key,))
        elif fault == "forged":
            from abel_core.run_state import digest, encode
            changed = dict(m, provenance="other")
            db.execute("UPDATE artifacts SET manifest=?,fingerprint=? WHERE id=?",
                       (encode(changed), digest(changed), key))
        else:
            db.execute("UPDATE artifacts SET manifest=? WHERE id=?", ("{" if fault == "malformed" else "{}", key))
    p.d._do(damage)
    inv = p.d.inventory(p.run)
    assert inv["artifacts"][key]["status"] == "corrupt"
    assert inv["artifacts"][other["id"]]["status"] == "background"
    assert inv["deliveries"][0]["state"] == "held"
    p.restart()
    assert p.d.inventory(p.run)["artifacts"][key]["status"] == "corrupt"


def test_c02_symlink_during_delivery_retires_authority(pilot):
    p = pilot
    m, selection, _, effect = approved(p)
    source = p.top / "source"
    saved = p.home / "saved"
    source.rename(saved)
    source.symlink_to(saved)
    with pytest.raises(DeskError):
        p.d.deliver(effect, WORKER, pytest.fail)
    saved.replace(source)
    p.restart()
    assert p.d.inventory(p.run)["artifacts"][m["id"]]["status"] != "captured"
    with pytest.raises(DeskError):
        p.d.proposal(p.run, selection)


def test_c02_bad_packet_cannot_retire_a_healthy_candidate(pilot):
    p = pilot
    m, selection, _, effect = approved(p)
    wrong = selection.items[0].model_copy(update={"name": "other"})
    with refused("unavailable"):
        p.d.proposal(p.run, selection.model_copy(update={"items": (wrong,)}))
    assert p.d.inventory(p.run)["artifacts"][m["id"]]["status"] == "captured"
    p.d.deliver(effect, WORKER, receiver(WORKER, []))


@pytest.mark.parametrize("reason", ["wrong", "after_sending", "expired", "revoked", "other_pending", "changed"])
def test_c04_no_retry_outside_proven_window(pilot, reason):
    p = pilot
    _, selection, mark, effect = approved(p)
    lock = p.own / "index.lock"
    if reason == "after_sending":
        def block(stage):
            if stage == "dispatch_audited":
                lock.touch()
        p.d.checkpoint = block
    elif reason != "wrong":
        lock.touch()
    with pytest.raises(DeskError):
        p.d.deliver(effect, WORKER, None if reason == "wrong" else pytest.fail)
    if lock.exists():
        lock.rename(p.home / "retained-lock")
    if reason == "expired":
        p.now = selection.expires
    elif reason == "revoked":
        p.restart(grants=set())
    elif reason == "other_pending":
        p.approve(selection.model_copy(update={"expires": selection.expires - 1}))
    elif reason == "changed":
        mutate(p, "work")
    with pytest.raises(DeskError):
        p.d.retry(effect, mark)
    with refused("not_pending"):
        p.d.deliver(effect, WORKER, pytest.fail)


def test_c04_receipt_cannot_be_reset_by_damaged_delivery_row(pilot):
    p = pilot
    _, _, _, effect = approved(p)
    calls = []
    p.d.deliver(effect, WORKER, receiver(WORKER, calls))
    p.d._do(lambda db: db.execute("UPDATE deliveries SET state='pending',epoch=NULL,receipt=NULL"))
    with pytest.raises(DeskError):
        p.d.deliver(effect, WORKER, receiver(WORKER, calls))
    assert len(calls) == 1


@pytest.mark.parametrize("damage", ["removed", "fingerprint"])
def test_missing_or_damaged_delivery_cannot_mint_another_effect(pilot, damage):
    p = pilot
    _, selection, mark, effect = approved(p, report=True)
    p.d.deliver(effect, WORKER, receiver(WORKER, []))
    if damage == "removed":
        p.d._do(lambda db: db.execute("DELETE FROM deliveries"))
    else:
        p.d._do(lambda db: db.execute("UPDATE deliveries SET fingerprint='broken'"))
    with refused("corrupt"):
        p.d.approve(p.run, selection, mark)
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "corrupt"


def test_failed_report_approval_cannot_leave_live_authority(pilot):
    p = pilot
    m = p.capture(recipients=(WORKER,))
    selection = p.packet_for(m)
    _, shown = p.d.proposal(p.run, selection)
    undo = []

    def change(stage):
        if stage == "approved_uncommitted":
            undo.append(mutate(p, "generation"))

    p.d.checkpoint = change
    with pytest.raises(DeskError):
        p.d.approve(p.run, selection, shown)
    undo[0]()
    p.restart()
    assert not p.d.inventory(p.run)["deliveries"]


def test_bad_delivery_json_does_not_hide_corrupt_artifact(pilot):
    p = pilot
    m, _, _, effect = approved(p, report=True)
    p.d._do(lambda db: db.execute("UPDATE deliveries SET binding='{'"))
    (p.d._vault(p.run).path / m["id"]).write_bytes(b"bad")
    inv = p.d.inventory(p.run)
    assert inv["artifacts"][m["id"]]["status"] == "corrupt"
    assert inv["deliveries"][0]["state"] == "corrupt"
    with pytest.raises(DeskError):
        p.d.deliver(effect, WORKER, pytest.fail)


def test_managed_report_read_requires_live_association(pilot):
    p = pilot
    _, _, _, effect = approved(p, report=True)
    def actor(tag, packet, brief, take):
        mutate(p, "generation")
        take("report/report.txt")
        pytest.fail("A lost hold exposed a report")
    with refused("submission_uncertain"):
        p.d.deliver(effect, WORKER, actor)


def test_c03_only_imported_phase_b_worker_can_deliver_without_a_checkout(tmp_path):
    from abel_core.permissions import Policy
    from abel_core.run_artifacts import ArtifactRuns
    from abel_core.run_storage import sha
    from adapter_lab import Lab
    from test_runs import observe

    p = Lab(tmp_path / "desk")
    t = p.turn()
    p.emit(t, 1, "executing")
    p.emit(t, 2, "completed")
    p.d.exited(t, p.target(t), 0)
    observe(p.d, t, "writers_gone", p.target(t))
    grant = p.d.inspect(t.run)["grant_digest"]
    p.d.close()

    def reopen():
        return ArtifactRuns(p.path, lambda: p.now, pytest.fail, adapters=p.routes, cutover=p.cutover,
                            grants={grant}, policy=Policy.default(tmp_path))

    with reopen() as d:
        (tmp_path / "inputs").mkdir()
        path = tmp_path / "inputs" / "report.txt"
        path.write_bytes(b"selected background")
        m = d.report(t.run, path.name, sha(path.read_bytes()), recipients=(WORKER,))
        selection = Pilot.packet_for(p, m)
        _, mark = d.proposal(t.run, selection)
        effect = d.approve(t.run, selection, mark)
    with reopen() as d:
        assert d.inventory(t.run)["protection"] == "report_only"
        calls = []
        d.deliver(effect, WORKER, receiver(WORKER, calls))
        assert calls[0][1] == {"report/report.txt": b"selected background"}
        with refused("quarantine"):
            d.snapshot(t.run, ("source",))


def die(path, fault, run, grant, changed):
    from abel_core.permissions import Policy
    from abel_core.run_artifacts import ArtifactRuns
    from abel_core.run_evidence import Cutover, CONSUMERS
    from abel_core.run_resources import DAY
    from adapter_lab import adapter

    def checkpoint(stage):
        if stage == fault:
            if changed:
                Path(changed).write_bytes(b"1" * 40 + b"\n")
            os._exit(77)

    def unexpected(*args):
        os._exit(78)

    cutover = Cutover(boundary=DAY, joined=CONSUMERS, legacy_stopped=True, outstanding=0)
    with ArtifactRuns(path / "desk", lambda: DAY + 100, unexpected, adapters=(adapter(),),
                      cutover=cutover, grants={grant}, policy=Policy.default(path), checkpoint=checkpoint) as d:
        if fault == "worker_audited":
            send(d, run)
        elif fault.startswith("retr"):
            row, = d.inventory(run)["deliveries"]
            d.retry(row["id"], row["fingerprint"])
        else:
            d.snapshot(run, ("source",), recipients=(WORKER,))


@pytest.mark.parametrize("stage,damage", [
    ("before_manifest", None),
    *(("manifest_uncommitted", name) for name in ("base", "tip", "generation", "index", "work")),
    ("manifest", "work"), ("worker_audited", None), ("retried_uncommitted", None),
    ("retried", None), ("retry_audited", None),
])
def test_r1_death(tmp_path, stage, damage):
    worker = stage == "worker_audited"
    p = Pilot(tmp_path, start=not worker)
    if worker:
        p.d.protect(p.run, p.base)
    else:
        m, selection, mark, effect = approved(p)
        if stage.startswith("retr"):
            lock = p.own / "index.lock"
            lock.touch()
            with refused("git_busy"):
                p.d.deliver(effect, WORKER, pytest.fail)
            lock.rename(p.home / "retained-lock")
    p.d.close()
    changed = {"base": p.repo / "refs/heads/main", "tip": p.repo / "refs/heads" / p.ref,
               "generation": p.private / "current", "index": p.own / "index", "work": p.top / "source"}.get(damage)
    if changed:
        before = changed.read_bytes()
    result = subprocess.run([sys.executable, "-c",
                             "import sys; from pathlib import Path; from test_phase_c_r1 import die; "
                             "die(Path.cwd(), *sys.argv[1:])", stage, p.run, p.grant, str(changed or "")],
                            cwd=p.home, env=dict(os.environ, PYTHONPATH=str(Path(__file__).parent)), timeout=15)
    assert result.returncode == 77
    if changed and stage != "manifest":
        assert changed.read_bytes() != before
        changed.write_bytes(before)
    count = len(p.calls)
    with p.open(grants={p.grant}) as d:
        assert len(p.calls) == count
        inv = d.inventory(p.run)
        if worker:
            assert d.inspect(p.run)["effects"][0]["state"] == "submission_uncertain"
            assert not p.calls
        elif stage == "manifest":
            prior = inv["artifacts"].pop(m["id"])
            assert prior["status"] == "superseded"
            current, = inv["artifacts"].values()
            assert current["status"] == "stale_candidate"
            assert inv["deliveries"][0]["state"] == "held"
            changed.write_bytes(before)
            with pytest.raises(DeskError):
                d.proposal(p.run, p.packet_for(current["manifest"], WORKER, "work", "source"))
        else:
            assert list(inv["artifacts"]) == [m["id"]]
            assert inv["artifacts"][m["id"]]["status"] == "captured"
            assert len(inv["orphans"]) == (0 if stage.startswith("retr") else 1)
            if stage == "retried_uncommitted":
                assert inv["deliveries"][0]["state"] == "held"
                d.retry(effect, mark)
            else:
                assert inv["deliveries"][0]["state"] == "pending"
            calls = []
            d.deliver(effect, WORKER, receiver(WORKER, calls))
            assert len(calls) == 1
        d.flush(p.run)
        assert not d.inspect(p.run)["audit_pending"]


def test_c01_commit_return_lost_before_caller_sets_flag(pilot, monkeypatch):
    p = pilot
    transition = p.d._transition
    crossed = []

    def watch(stage):
        if stage == "manifest_uncommitted":
            crossed.append(True)

    def ambiguous(write):
        result = transition(write)
        if crossed:
            crossed.clear()
            raise DeskError("io_error", "Lost return from SQLite")
        return result

    monkeypatch.setattr(p.d, "_transition", ambiguous)
    p.d.checkpoint = watch
    with refused("capture_committed"):
        p.d.snapshot(p.run, ("source",))
    p.restart()
    assert len(p.d.inventory(p.run)["artifacts"]) == 1
    assert not any("problem" in json.loads(e["metadata"]) for e in p.d.inspect(p.run)["events"])


def test_quota_cannot_ignore_lost_or_malformed_metadata(pilot):
    p = pilot
    m = p.capture()
    p.d._do(lambda db: db.execute("DROP TRIGGER immutable_artifacts_UPDATE"))
    p.d._do(lambda db: db.execute("UPDATE artifacts SET size='invalid'"))
    assert p.d.inventory(p.run)["artifacts"][m["id"]]["status"] == "corrupt"
    with refused("corrupt"):
        p.capture()


def test_recovery_does_not_replace_a_receipt_with_uncertainty(pilot):
    p = pilot
    _, _, _, effect = approved(p, report=True)
    p.d.deliver(effect, WORKER, receiver(WORKER, []))
    p.d._do(lambda db: db.execute("UPDATE deliveries SET state='sending'"))
    p.restart()
    row, = p.d.inventory(p.run)["deliveries"]
    assert row["state"] == "corrupt"
    outcomes = [json.loads(e["metadata"]).get("delivery") for e in p.d.inspect(p.run)["events"]]
    assert [v for v in outcomes if v] == ["received"]


def test_c03_candidate_must_still_match_at_the_read_boundary(pilot):
    p = pilot
    m, _, _, effect = approved(p)
    def actor(tag, packet, brief, take):
        mutate(p, "work")
        take("work/source")
        pytest.fail("Released stale bytes")

    with refused("submission_uncertain"):
        p.d.deliver(effect, WORKER, actor)
    assert p.d.inventory(p.run)["artifacts"][m["id"]]["status"] == "stale_candidate"


@pytest.mark.parametrize("damage", ["symlink", "directory", "group_write"])
def test_c02_unsafe_entries_are_not_temporary_contention(pilot, damage):
    p = pilot
    m, _, mark, effect = approved(p)
    lock = p.own / "index.lock"
    if damage == "symlink":
        lock.symlink_to(p.top / "source")
    elif damage == "directory":
        lock.mkdir()
    else:
        (p.top / "source").chmod(0o664)
    with pytest.raises(DeskError) as error:
        p.d.deliver(effect, WORKER, receiver(WORKER, []))
    assert error.value.code != "git_busy"
    if damage == "group_write":
        (p.top / "source").chmod(0o600)
    else:
        lock.rename(p.home / "retained-lock")
    p.restart()
    assert p.d.inventory(p.run)["artifacts"][m["id"]]["status"] != "captured"
    with pytest.raises(DeskError):
        p.d.retry(effect, mark)
