"""Crash the writer at real boundaries. The synthetic channel counter is outside SQLite."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from abel_core import git_state, run_checks as checks, run_review, run_sandbox
from abel_core.run_state import digest
from abel_core.run_snapshot import _layout
from abel_core.audit import AuditError
from abel_core.desk_store import DeskError
from abel_core.permissions import Policy
from abel_core.run_evidence import CONSUMERS, Cutover
from abel_core.run_resources import DAY
from adapter_lab import adapter
from phase_d_lab import Offline, offline
from test_runs import cancel, refused, token

FAULTS = ("sending_uncommitted", "sending", "dispatch_audited", "consumed", "edited", "returned",
          "evidence_synced", "result_uncommitted", "result", "result_audited")


def child(path, grant, effect, fault):
    def record(point):
        if point == "consumed":
            with (path / "counter").open("xb") as file:
                file.write(effect.encode())
                file.flush()
                os.fsync(file.fileno())
        if point == fault:
            os._exit(77)

    p = Offline.__new__(Offline)
    p.path = path / "desk"
    p.now = DAY + 100
    p.policy = Policy.default(path)
    p.routes = (adapter(), adapter("headless"))
    p.cutover = Cutover(boundary=DAY, joined=CONSUMERS, legacy_stopped=True, outstanding=0)
    with p.open(grants={grant}, checkpoint=record):
        p.d.perform(effect)


@pytest.mark.parametrize("fault", FAULTS)
def test_death(tmp_path, fault):
    p = Offline(tmp_path)
    with p.d:
        p.freeze()
        assert p.do("verify") == "failed"
        step = p.step("correct")
        effect = p.approve(step)
    result = subprocess.run([sys.executable, "-c",
                             "from pathlib import Path; import sys; from test_phase_d_recovery import child; "
                             "child(Path.cwd(), *sys.argv[1:])", p.grant, effect, fault],
                            cwd=tmp_path, env=dict(os.environ, PYTHONPATH=str(Path(__file__).parent)),
                            timeout=25)
    assert result.returncode == 77
    dispatched = fault != "sending_uncommitted"
    received = fault in ("result", "result_audited")
    calls = []
    for _ in range(2):
        with p.open(grants={p.grant}, checkpoint=lambda s: calls.append(s) if s == "consumed" else None):
            inv = p.d.inventory(p.run)
            row = inv["deliveries"][-1]
            assert row["id"] == effect
            assert row["state"] == ("received" if received else "uncertain" if dispatched else "pending")
            state = p.d.inspect(p.run)
            assert state["corrections"] == int(dispatched)
            if dispatched:
                with pytest.raises(DeskError):
                    p.d.perform(effect)
            if dispatched and not received:
                assert any(r["kind"] == "slot" and r["state"] == "reserved" for r in state["reservations"])
                with refused("unresolved"):
                    p.freeze()
                with refused("unresolved"):
                    p.do("correct")
            if received:
                assert state["attempt"] == 3 and inv["accounts"][-1]["status"] == "revised"
            p.d.flush(p.run)
            assert not p.d.inspect(p.run)["audit_pending"]
            with sqlite3.connect(p.d.path) as db:
                assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                assert not db.execute("PRAGMA foreign_key_check").fetchall()
    assert not calls
    counter = tmp_path / "counter"
    if FAULTS.index(fault) >= FAULTS.index("consumed"):
        assert counter.read_text() == effect
    else:
        assert not counter.exists()


def correction(p):
    p.freeze()
    assert p.do("verify") == "failed"
    step = p.step("correct")
    return step, p.approve(step)


@pytest.mark.parametrize("damage", ["delivery", "counter", "receipt", "lost_slot"])
def test_damage_cannot_mint_new_authority(offline, damage):
    p = offline
    step, effect = correction(p)
    def damage_row(point):
        if point == "dispatch_audited":
            with sqlite3.connect(p.d.path) as db:
                if damage == "delivery":
                    db.execute("UPDATE deliveries SET state='held',reason='git_busy' WHERE id=?", (effect,))
                elif damage == "counter":
                    db.execute("UPDATE runs SET corrections=0")
                elif damage == "receipt":
                    db.execute("UPDATE deliveries SET state='received',receipt='{}' WHERE id=?", (effect,))
                else:
                    db.execute("UPDATE run_reservations SET state='released' WHERE attempt=3 AND kind='slot'")
    p.d.checkpoint = damage_row
    with pytest.raises(DeskError):
        p.d.perform(effect)
    for _ in range(2):
        p.restart()
        with pytest.raises(DeskError):
            p.do("correct")
        with pytest.raises(DeskError):
            p.d.confirm_step(step, p.shown, token(), retry=effect)
        if damage in ("delivery", "receipt"):
            assert p.d.inventory(p.run)["deliveries"][-1]["state"] == "corrupt"
            with sqlite3.connect(p.d.path) as db:
                state = db.execute("SELECT state FROM deliveries WHERE id=?", (effect,)).fetchone()[0]
                assert state == ("held" if damage == "delivery" else "received")


def test_only_proven_unsent_contention_can_retry(offline):
    p = offline
    step, effect = correction(p)
    with git_state.exclusive(_layout(p.top.parent.parent)):
        with refused("git_busy"):
            p.d.perform(effect)
    assert p.d.inspect(p.run)["corrections"] == 0
    p.restart()
    with refused("unresolved"):
        p.do("correct")
    assert p.d.confirm_step(step, p.shown, token(), retry=effect)["effect"] == effect
    assert p.d.perform(effect) == "revised"
    assert p.d.inspect(p.run)["corrections"] == 1
    repeat = p.d.confirm_step(step, p.shown, token(), retry=effect)
    assert repeat["code"] == "already_decided"
    with pytest.raises(DeskError):
        p.d.perform(repeat["effect"])


@pytest.mark.parametrize("when", ["before", "dispatch", "returned", "audit", "preflight", "drift"])
def test_fences(offline, when, monkeypatch):
    p = offline
    step, effect = correction(p)
    consumed = []
    original = p.d.flush
    def checkpoint(stage):
        if stage == "consumed":
            consumed.append(effect)
        if (when, stage) in (("dispatch", "dispatch_audited"), ("returned", "returned")):
            cancel(p.d, p.run)
        if when == "drift" and stage == "dispatch_audited":
            (p.top / "task.py").write_text("different\n")
        if when == "audit" and stage == "sending":
            def failed(run):
                raise AuditError("injected audit storage failure")
            monkeypatch.setattr(p.d, "flush", failed)
    p.d.checkpoint = checkpoint
    if when == "before":
        cancel(p.d, p.run)
    if when == "preflight":
        def fail(*args):
            raise DeskError("isolation", "Missing sandbox")
        monkeypatch.setattr(run_sandbox, "execute", fail)
    if when == "returned":
        assert p.d.perform(effect) == "late"
    else:
        with pytest.raises(AuditError if when == "audit" else DeskError):
            p.d.perform(effect)
    monkeypatch.setattr(p.d, "flush", original)
    p.restart()
    assert consumed == ([effect] if when == "returned" else [])
    state = p.d.inspect(p.run)
    assert state["corrections"] == int(when not in ("before", "preflight"))
    assert state["attempt"] == 1
    if when in ("before", "returned", "dispatch"):
        assert state["cancel_requested"]
    if when in ("audit", "drift", "dispatch"):
        assert p.d.inventory(p.run)["deliveries"][-1]["state"] == "uncertain"
    with pytest.raises(DeskError):
        p.d.perform(effect)
    with pytest.raises(DeskError):
        p.d.confirm_step(step, p.shown, token(), retry=effect)


def simulated_reply(program, data, runtime, cancelled):
    """Canned bytes for R1 transaction tests only. Never run any guest code here."""
    sample = dict(exited=True, problem=None, simulated=True)
    if program == b'print("ready")':
        return b"ready\n", sample
    request = json.loads(data)
    if program in (checks.BASE, checks.BAD, checks.PARTIAL, checks.GOOD):
        x = request["x"]
        values = {checks.BASE: x, checks.BAD: x + 1, checks.PARTIAL: x * 2, checks.GOOD: abs(x) * 2}
        reply = dict(nonce=request["nonce"], value=values[program])
    else:
        brief = request["brief"]
        if program == run_review.WORK:
            edit = checks.PARTIAL if brief["findings"][0]["id"] == "magnitude" else checks.GOOD
            reply = dict(binding=brief["binding"], preimage=brief["source"], replacement=edit.decode())
        else:
            assert program == run_review.REVIEW
            issues = []
            if request["files"]["work/task.py"] == checks.PARTIAL.decode():
                issues.append(dict(id="negative", severity="major", path="task.py", line=4,
                                   evidence=brief["source"], reproduction=["negative"],
                                   correction="Use the magnitude for negative inputs."))
            reply = dict(binding=brief["binding"], history=brief["history"], reviewer="private_reviewer",
                         covered=["task.py"], omissions=[], findings=issues,
                         verdict="changes" if issues else "clean",
                         dispositions=[dict(id=f["id"], state="fixed") for f in brief["prior"]])
    return json.dumps(reply).encode() + b"\n", sample


@pytest.fixture(params=["simulated", "isolated"])
def r1_guest(request, monkeypatch):
    # Separate runs. Failure of the isolated case must never select the simulation.
    if request.param == "simulated":
        monkeypatch.setattr(run_sandbox, "execute", simulated_reply)


@pytest.mark.parametrize("damage", ["prerequisite", "report"])
def test_r1_freeze_retires_authority(tmp_path, r1_guest, damage, monkeypatch):
    p = Offline(tmp_path, source=checks.GOOD)
    with p.d:
        p.freeze()
        assert p.do("verify") == "pass"
        if damage == "prerequisite":
            assert p.do("review") == "clean"
            assert p.status()["stage"] == "awaiting_owner"
            reason = "profile_changed"
            with monkeypatch.context() as context:
                context.setattr(p.d, "prerequisite", digest("changed"))
                with refused(reason):
                    p.d.freeze(p.run)
        else:
            reason = "corrupt"
            event = p.d.inspect(p.run)["events"][-1]
            path = p.d._vault(p.run).path / json.loads(event["metadata"])["evidence"]["id"]
            original = path.read_bytes()
            try:
                path.write_bytes(b"bad")
                with refused(reason):
                    p.d.freeze(p.run)
            finally:
                path.write_bytes(original)
    with p.open(grants={p.grant}):
        with pytest.raises(DeskError):
            if damage == "prerequisite":
                p.status()
            else:
                p.d.preview_step(p.step("review"))
        inv = p.d.inventory(p.run)
        assert inv["artifacts"][p.artifact]["status"] == reason
        assert inv["accounts"][0]["status"] == "pass"


def final_pass(p):
    first = p.freeze()
    assert p.do("verify") == "failed"
    assert p.do("correct") == "revised"
    p.freeze()
    assert p.do("verify") == "pass"
    assert p.do("review") == "changes"
    assert p.do("correct") == "revised"
    p.freeze()
    assert p.do("verify") == "pass"
    return first


@pytest.mark.parametrize("damage", ["first_snapshot", "new_report", "correction_report", "cancelled_report"])
def test_r1_result_commit_rechecks_bytes(tmp_path, r1_guest, damage):
    chain = damage == "first_snapshot"
    edit = damage == "correction_report"
    p = Offline(tmp_path, source=checks.BASE if chain or edit else checks.GOOD)
    with p.d:
        if chain:
            first = final_pass(p)
        else:
            p.freeze()
            assert p.do("verify") == ("failed" if edit else "pass")
        step = p.step("correct" if edit else "review")
        effect = p.approve(step)
        vault = p.d._vault(p.run).path
        before = set(vault.iterdir())
        saved = {}

        def damage_file(stage):
            if stage == "returned" and damage == "cancelled_report":
                cancel(p.d, p.run)
            if stage == "result_uncommitted":
                new, = set(vault.iterdir()) - before
                path = vault / first if chain else new
                saved[path] = path.read_bytes()
                path.write_bytes(b"bad")

        p.d.checkpoint = damage_file
        try:
            with refused("corrupt"):
                p.d.perform(effect)
        finally:
            for path, data in saved.items():
                path.write_bytes(data)
        assert len(saved) == 1
    for _ in range(2):
        with p.open(grants={p.grant}):
            with pytest.raises(DeskError):
                p.status()
            inv = p.d.inventory(p.run)
            assert inv["artifacts"][p.artifact]["status"] == "corrupt"
            assert inv["deliveries"][-1]["state"] == "uncertain"
            assert len(inv["orphans"]) == 1
            assert inv["accounts"][-1]["status"] == ("failed" if edit else "pass")
            state = p.d.inspect(p.run)
            assert state["corrections"] == (2 if chain else int(edit))
            assert any(r["kind"] == "slot" and r["state"] == "reserved" for r in state["reservations"])
            with pytest.raises(DeskError):
                p.d.confirm_step(step, p.shown, token(), retry=effect)
            with pytest.raises(DeskError):
                p.d.perform(effect)


def two_conflicts(p):
    p.freeze()
    step = p.step("verify")
    effect = p.approve(step)
    decisions = []
    for _ in range(2):
        with git_state.exclusive(_layout(p.top.parent.parent)):
            with refused("git_busy"):
                p.d.perform(effect)
        p.restart()
        row = p.d.inventory(p.run)["deliveries"][-1]
        assert row["id"] == effect and row["state"] == "held" and row["epoch"] is None
        assert p.d.inspect(p.run)["corrections"] == 0
        wire, card = p.d.preview_step(step, retry=effect)
        assert wire == p.wire and card != p.shown
        if decisions:
            previous, request, reply = decisions[0]
            assert previous != card
            assert p.d.confirm_step(step, previous, request, retry=effect) == reply
            for stale in (previous, p.shown):
                duplicate = p.d.confirm_step(step, stale, token(), retry=effect)
                assert duplicate["code"] == "already_decided"
            with refused("conflict"):
                p.d.confirm_step(step, card, request, retry=effect)
            assert p.d.inventory(p.run)["deliveries"][-1]["state"] == "held"
        request = token()
        reply = p.d.confirm_step(step, card, request, retry=effect)
        assert reply == dict(code="ok", run=p.run, effect=effect)
        decisions.append((card, request, reply))
        assert p.d.confirm_step(step, card, token(), retry=effect)["code"] == "already_decided"
    p.restart()
    for card, request, reply in decisions:
        assert p.d.confirm_step(step, card, request, retry=effect) == reply
    row, = p.d.inventory(p.run)["deliveries"]
    assert row["state"] == "pending" and row["epoch"] is None and row["fingerprint"] == p.shown
    events = p.d.inspect(p.run)["events"]
    holds = [e["id"] for e in events if json.loads(e["metadata"]).get("unsent_busy")]
    approvals = [json.loads(e["metadata"]) for e in events if json.loads(e["metadata"]).get("retry_of")]
    assert len(holds) == 2 and [a["hold_event"] for a in approvals] == holds
    return step, effect


def test_r1_real_unsent_holds(offline):
    """Stops before any guest is needed."""
    two_conflicts(offline)


def test_r1_original_checksum_can_only_name_first_hold(offline):
    p = offline
    p.freeze()
    step = p.step("verify")
    with refused("not_retryable"):
        p.d.preview_step(step, retry=token())
    effect = p.approve(step)
    for expected in ("ok", "already_decided"):
        with git_state.exclusive(_layout(p.top.parent.parent)):
            with refused("git_busy"):
                p.d.perform(effect)
        p.restart()
        assert p.d.confirm_step(step, p.shown, token(), retry=effect)["code"] == expected
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "held"
    _, card = p.d.preview_step(step, retry=effect)
    assert p.d.confirm_step(step, card, token(), retry=effect)["code"] == "ok"


def test_r1_two_unsent_conflicts(offline, r1_guest):
    p = offline
    step, effect = two_conflicts(p)
    calls = []
    p.d.checkpoint = calls.append
    assert p.d.perform(effect) == "failed"
    assert calls.count("consumed") == 1
    p.restart()
    events = p.d.inspect(p.run)["events"]
    assert sum(json.loads(e["metadata"]).get("started_job") == 2 for e in events) == 1
    with pytest.raises(DeskError):
        p.d.preview_step(step, retry=effect)
    with pytest.raises(DeskError):
        p.d.perform(effect)


def test_r1_magnitude_location(offline, r1_guest):
    p = offline
    p.freeze()
    assert p.do("verify") == "failed"
    issue, = p.status()["prior"]
    assert issue["line"] == 4 and issue["path"] == checks.TASK
    assert checks.BASE.splitlines()[issue["line"] - 1] == b"value = x"


def test_r1_refused_replacement_preserves_valid_capture(offline):
    p = offline
    first = p.freeze()

    def fail(stage):
        if stage == "manifest_uncommitted":
            raise OSError("injected replacement failure")

    p.d.checkpoint = fail
    with refused("io_error"):
        p.d.freeze(p.run)
    with git_state.exclusive(_layout(p.top.parent.parent)):
        with refused("git_busy"):
            p.d.freeze(p.run)
    p.restart()
    assert p.d.inventory(p.run)["artifacts"][first]["status"] == "captured"
    assert p.status()["stage"] == "verify"


def test_r1_committed_result_survives_lost_ack(tmp_path, r1_guest, monkeypatch):
    p = Offline(tmp_path, source=checks.GOOD)
    calls = []

    with p.d:
        p.freeze()
        assert p.do("verify") == "pass"
        step = p.step("review")
        effect = p.approve(step)
        p.d.checkpoint = calls.append
        transaction = p.d._transition

        def lose_reply(apply):
            result = transaction(apply)  # real SQLite commit, then lose the return
            if calls and calls[-1] == "result_uncommitted":
                calls.append("ack_lost")
                raise DeskError("io_error", "Lost acknowledgement after SQLite commit")
            return result

        monkeypatch.setattr(p.d, "_transition", lose_reply)
        with refused("io_error"):
            p.d.perform(effect)
        assert "ack_lost" in calls and "result" not in calls
    for _ in range(2):
        with p.open(grants={p.grant}, checkpoint=calls.append):
            assert p.status()["stage"] == "awaiting_owner"
            with refused("decision_required"):
                p.d.freeze(p.run)
            with refused("awaiting_owner"):
                p.d.preview_step(step)
            inv = p.d.inventory(p.run)
            assert inv["accounts"][-1]["status"] == "clean"
            assert inv["deliveries"][-1]["state"] == "received"
            assert p.d.confirm_step(step, p.shown, p.request)["effect"] == effect
            with pytest.raises(DeskError):
                p.d.perform(effect)
            assert p.status()["stage"] == "awaiting_owner"
    assert calls.count("consumed") == 1


@pytest.mark.parametrize("point", ["approved_uncommitted", "sending_uncommitted", "dispatch_audited",
                                    "inventory", "reopen"])
def test_r1_historical_dependency_at_use(offline, r1_guest, point):
    p = offline
    first = p.freeze()
    assert p.do("verify") == "failed"
    assert p.do("correct") == "revised"
    p.freeze()
    step = p.step("verify")
    path = p.d._vault(p.run).path / first
    original = path.read_bytes()
    calls = []

    def damage(stage):
        calls.append(stage)
        if stage == point:
            path.write_bytes(b"bad")

    try:
        if point in ("inventory", "reopen"):
            damage(point)
            if point == "inventory":
                p.d.inventory(p.run)
            else:
                p.restart()
        else:
            p.d.checkpoint = damage
            with refused("corrupt"):
                p.d.perform(p.approve(step))
    finally:
        path.write_bytes(original)
    assert point in calls and "consumed" not in calls
    inv = p.restart().inventory(p.run)
    assert inv["artifacts"][first]["status"] == "superseded"
    assert inv["artifacts"][p.artifact]["status"] == "corrupt"
    assert p.d.inspect(p.run)["corrections"] == 1
    if point == "dispatch_audited":
        assert inv["deliveries"][-1]["state"] == "uncertain"
    elif point == "sending_uncommitted":
        assert inv["deliveries"][-1]["state"] == "held" and inv["deliveries"][-1]["epoch"] is None
    else:
        assert len(inv["deliveries"]) == 2
    with pytest.raises(DeskError):
        p.status()


@pytest.mark.parametrize("fault", ["revoked", "expired", "damage", "invalidated"])
def test_r1_hold_card_cannot_override_fence(offline, fault):
    p = offline
    p.freeze()
    step = p.step("verify")
    effect = p.approve(step)
    with git_state.exclusive(_layout(p.top.parent.parent)):
        with refused("git_busy"):
            p.d.perform(effect)
    _, card = p.d.preview_step(step, retry=effect)
    if fault == "revoked":
        cancel(p.d, p.run)
    elif fault == "expired":
        p.now += DAY
    elif fault == "damage":
        with sqlite3.connect(p.d.path) as db:
            db.execute("UPDATE deliveries SET reason='different' WHERE id=?", (effect,))
    else:
        path = p.d._vault(p.run).path / p.artifact
        original = path.read_bytes()
        path.write_bytes(b"bad")
        with refused("corrupt"):
            p.d.preview_step(step, retry=effect)
        path.write_bytes(original)
    p.restart()
    with pytest.raises(DeskError):
        p.d.confirm_step(step, card, token(), retry=effect)
    with pytest.raises(DeskError):
        p.d.perform(effect)
    row, = p.d.inventory(p.run)["deliveries"]
    assert row["state"] == ("corrupt" if fault == "damage" else "held")
    assert p.d.inspect(p.run)["corrections"] == 0


def test_r1_unlocated_failure_cites_only_external_cases(offline, r1_guest):
    p = offline
    (p.top / checks.TASK).write_bytes(checks.BAD)
    p.freeze()
    assert p.do("verify") == "failed"
    issue, = p.status()["prior"]
    assert issue["reproduction"] == checks.IDS
    assert "line" not in issue and "path" not in issue
