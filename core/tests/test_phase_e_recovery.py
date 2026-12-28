"""Abrupt process loss with real desk commits, private Git and an independent durable counter."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from abel_core import run_delivery, run_sandbox
from abel_core.audit import AuditError
from abel_core.desk_store import DeskError
from abel_core.run_pilot_state import Choice
from adapter_lab import wire
from phase_e_lab import LabE, answer
from test_phase_d_recovery import simulated_reply
from test_runs import observe, pending, refused, token


def _crash_child():
    """Reopen only the durable fixture in a fresh interpreter, as after process loss."""
    state = json.load(sys.stdin)
    if state["guest"] == "simulated":
        run_sandbox.execute = simulated_reply
    elif state["guest"] != "isolated":
        raise ValueError("Unknown guest mode")

    def fault(point):
        if point == "consumed":
            p.count("consumed")
        if point == state["label"]:
            os._exit(77)

    p = LabE(Path.cwd(), existing=True, now=state["now"], grants={state["grant"]}, checkpoint=fault)
    p.run = state["run"]
    if state["choice"] is None:
        p.advance()
    else:
        p.api.decide(Choice.model_validate(state["choice"]))
    raise AssertionError(f"checkpoint not reached: {state['label']}")


def crash(p, label, choice=None, *, guest):
    p.d.close()
    # pytest may have active threads. Never run Python in a forked copy of that process.
    state = dict(run=p.run, grant=p.grant, now=p.now, label=label, guest=guest,
                 choice=None if choice is None else choice.model_dump(mode="json"))
    result = subprocess.run([sys.executable, str(Path(__file__).resolve())], cwd=p.home,
                            input=json.dumps(state), text=True, timeout=60)
    assert result.returncode == 77


@pytest.mark.parametrize("guest", ["simulated", "isolated"])
@pytest.mark.parametrize("fault", ["approved_uncommitted", "approved", "sending_uncommitted", "sending",
                                   "dispatch_audited", "consumed", "returned", "result_uncommitted", "result"])
def test_correction_death(tmp_path, monkeypatch, fault, guest):
    if guest == "simulated":
        monkeypatch.setattr(run_sandbox, "execute", simulated_reply)
    p = LabE(tmp_path)
    p.request("scoped")
    p.initial()
    assert p.advance() == "verify"
    assert p.advance() == "failed"
    if not fault.startswith("approved"):
        assert p.advance() == "correct"
    crash(p, fault, guest=guest)
    charged = fault not in ("approved", "approved_uncommitted", "sending_uncommitted")
    consumed = fault in ("consumed", "returned", "result_uncommitted", "result")
    for _ in range(2):
        with p.restart(checkpoint=lambda point: p.count(point) if point == "consumed" else None):
            view = p.api.view(p.run)
            assert view.budget.corrections == int(charged)
            if fault == "approved_uncommitted":
                assert view.stage == "correct"
            elif not charged:
                assert view.stage == "pending"
            elif fault == "result":
                assert view.stage == "capture" and view.history[-1].outcome == "revised"
            else:
                assert p.advance() == "held" and view.hold == "submission_uncertain"
                assert view.budget.occupied == 1
            with sqlite3.connect(p.d.path) as db:
                assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
                assert not db.execute("PRAGMA foreign_key_check").fetchall()
                assert db.execute("SELECT count(*) FROM run_requests").fetchone() == (2,)
    assert (p.counter.read_bytes() if p.counter.exists() else b"") == (b"consumed\n" if consumed else b"")


@pytest.mark.parametrize("guest", ["simulated", "isolated"])
def test_request_reservation_and_acceptance_death(tmp_path, monkeypatch, guest):
    if guest == "simulated":
        monkeypatch.setattr(run_sandbox, "execute", simulated_reply)
    p = LabE(tmp_path)
    p.request("scoped")
    choice = answer(p.api.show(p.run))
    crash(p, "reserved_uncommitted", choice, guest=guest)
    with p.restart():
        assert p.api.view(p.run).stage == "requested" and not p.calls
    crash(p, "reserved", choice, guest=guest)
    with p.restart():
        assert p.api.decide(choice).code == "ok"
        assert not p.calls
        # The same start is already committed. No additional choice or launch.
        assert p.api.view(p.run).stage == "thread"
        p.finish_worker()
        for step in ("verify", "failed", "correct", "revised", "capture", "verify", "pass",
                     "review", "changes", "correct", "revised", "capture", "verify", "pass", "review", "clean"):
            assert p.advance() == step
        choice = answer(p.api.show(p.run))
    crash(p, "accept_uncommitted", choice, guest=guest)
    with p.restart():
        assert p.api.view(p.run).stage == "awaiting_owner"
        assert not p.api.view(p.run).acceptance
    crash(p, "accepted", choice, guest=guest)
    for _ in range(2):
        with p.restart():
            assert p.api.view(p.run).acceptance == p.api.decide(choice).receipt
            assert p.advance() == "accepted"
            assert len(p.calls) == 2


@pytest.mark.parametrize("action", ["reject", "changes"])
def test_decline_stays_closed(tmp_path, action):
    p = LabE(tmp_path)
    with p.d:
        p.request()
        stale = answer(p.api.show(p.run))
        p.choose(action)
        with pytest.raises(DeskError):
            p.api.decide(stale)
        assert not p.calls and p.advance() == "closed"
    with p.restart():
        assert p.advance() == "closed" and not p.calls


@pytest.mark.parametrize("when", ["direct", "reopen", "dispatch", "audited", "take"])
def test_r1_wrong_thread_consumes_nothing(tmp_path, monkeypatch, when):
    p = LabE(tmp_path)
    p.request()
    p.choose("start")
    assert p.advance() == "thread"
    original = p.history[p.calls[0][0].effect].identity
    effect = pending(p.d, p.run)
    consumed = []

    def replace(value):
        with sqlite3.connect(p.d.path) as db:
            db.execute("UPDATE run_attempts SET thread=? WHERE ordinal=1", (value,))

    transfer = run_delivery.transfer
    def traced(key, recipient, packet, receive, access):
        def watch(effect, mark, brief, take):
            def read():
                if when == "take":
                    replace("thread" + token())
                wire = take()
                consumed.append(len(wire))
                return wire
            return receive(effect, mark, brief, read)
        return transfer(key, recipient, packet, watch, access)
    monkeypatch.setattr(run_delivery, "transfer", traced)
    if when == "audited":
        p.d.checkpoint = lambda label: replace("thread" + token()) if label == "worker_audited" else None
    elif when != "take":
        replace("thread" + token())
    if when == "reopen":
        p.restart()
    with p.d:
        try:
            if when in ("direct", "reopen"):
                p.advance()
            else:
                p.d.dispatch(effect)
        except DeskError as exc:
            assert exc.code in ("authority", "submission_uncertain")
        assert [t.operation for t, _ in p.calls] == ["thread"] and not consumed
        replace(original)
    with p.restart():
        assert p.advance() == "held" and p.api.view(p.run).hold == "authority"
        assert len(p.calls) == 1 and not consumed


def worker_exit(p, ticket):
    target = p.history[ticket.effect].identity
    p.emit(ticket, 1, "executing")
    p.emit(ticket, 2, "completed")
    p.d.exited(ticket, target, 0)
    return target


@pytest.mark.parametrize("operation", ["thread", "turn"])
def test_r1_exact_reconciliation(tmp_path, operation):
    p = LabE(tmp_path)
    with p.d:
        p.request()
        p.choose("start")
        if operation == "turn":
            assert p.advance() == "thread"

        def lose(ticket, wire):
            p.fake(ticket, wire)
            raise TimeoutError
        p.d.peer = lose
        with refused("submission_uncertain"):
            p.advance()
        ticket = p.calls[-1][0]
        receipt = p.history[ticket.effect]
    with p.restart():
        for history in ((), (receipt, receipt)):
            with refused("submission_uncertain"):
                p.d.reconcile(ticket, history)
            assert p.advance() == "held"
        current = p.d.reconcile(ticket, (receipt,))
        if operation == "thread":
            assert p.advance() == "turn"
            current = p.calls[-1][0]
            assert current.thread == receipt.identity
        else:
            assert current.epoch != ticket.epoch and current.connection != ticket.connection
            with refused("stale_executor"):
                p.emit(ticket, 1, "executing")
        target = worker_exit(p, current)
        observe(p.d, current, "settle", target, cents=0)
        observe(p.d, current, "writers_gone", target)
        assert p.advance() == "capture"
    with p.restart():
        assert p.stage() == "verify"
        assert [t.operation for t, _ in p.calls] == ["thread", "turn"]
        assert [wire for _, wire in p.calls] == [None, p.preview.wire]
        with sqlite3.connect(p.d.path) as db:
            assert db.execute("SELECT count(*) FROM run_requests").fetchone() == (2,)


def started_worker(p):
    p.request("scoped")
    p.choose("start")
    assert p.advance() == "thread"
    assert p.advance() == "turn"
    t = p.calls[-1][0]
    return t, worker_exit(p, t)


@pytest.mark.parametrize("gap", ["control", "view", "restart"])
def test_r1_settlement_gap(tmp_path, gap):
    p = LabE(tmp_path)
    ticket, target = started_worker(p)
    observe(p.d, ticket, "writers_gone", target)
    if gap != "control":
        for _ in range(2):
            if gap == "restart":
                p.restart()
            view = p.api.view(p.run)
            assert view == p.api.view(p.run) and p.advance() == "held"
            assert len(p.calls) == 2 and not view.snapshot
    with p.d:
        observe(p.d, ticket, "settle", target, cents=0, reconcile=gap == "restart")
        assert p.advance() == "capture"
    with p.restart():
        assert p.stage() == "verify" and len(p.calls) == 2


def test_r1_active_until_writers_gone(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        ticket, target = started_worker(p)
        observe(p.d, ticket, "settle", target, cents=0)
        p.now += 60_000
        observe(p.d, ticket, "writers_gone", target)
        budget = p.api.view(p.run).budget
        assert (budget.active_left_ms, budget.wait_left_ms) == (89 * 60_000, 8 * 3_600_000)
    with p.restart():
        assert p.api.view(p.run).budget == budget and p.advance() == "capture"


@pytest.mark.parametrize("damage", ["launch", "connection", "epoch", "receipt", "ticket", "binding", "effect"])
def test_r1_reopen_checks_old_assignment_before_rotation(tmp_path, damage):
    p = LabE(tmp_path)
    with p.d:
        p.request()
        p.choose("start")
        assert p.advance() == "thread"
        with sqlite3.connect(p.d.path) as db:
            db.execute({
                "launch": "UPDATE run_attempts SET launch='different'",
                "connection": "UPDATE run_effects SET connection='other' WHERE operation='turn'",
                "epoch": "UPDATE run_effects SET epoch=epoch+1 WHERE operation='turn'",
                "receipt": """UPDATE run_effects SET receipt=json_set(receipt,'$.identity','other')
                             WHERE operation='thread'""",
                "ticket": """UPDATE run_effects SET ticket=json_set(ticket,'$.epoch',9)
                            WHERE operation='thread'""",
                "binding": """UPDATE run_effects SET binding=json_set(binding,'$.cause','other')
                             WHERE operation='turn'""",
                "effect": "UPDATE run_effects SET id='other' WHERE operation='turn'",
            }[damage])
    with p.restart():
        assert p.advance() == "held" and p.api.view(p.run).hold == "authority"
        assert len(p.calls) == 1


def test_r1_pending_takeover_and_reconnection(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        p.request()
        p.choose("start")
        assert p.advance() == "thread"
    with p.restart():
        assert p.advance() == "turn"
        original = p.calls[1][0]
        assert original.thread == p.history[p.calls[0][0].effect].identity
        assert original.connection != p.calls[0][0].connection
        p.d.lost(original)
        current = p.d.reconnect(p.history[original.effect])
        with refused("stale_connection_epoch"):
            p.emit(original, 1, "executing")
        target = worker_exit(p, current)
        observe(p.d, current, "writers_gone", target)
        assert p.api.view(p.run).hold == "settlement_pending"
    with p.restart():
        observe(p.d, original, "settle", target, cents=0, reconcile=True)
        assert p.advance() == "capture" and len(p.calls) == 2


@pytest.mark.parametrize("operation", ["thread", "turn"])
def test_r1_late_receipt_after_revocation(tmp_path, operation):
    p = LabE(tmp_path)
    with p.d:
        p.request()
        p.choose("start")
        if operation == "turn":
            assert p.advance() == "thread"
        def delayed(ticket, wire):
            p.fake(ticket, wire)
        p.d.peer = delayed
        assert p.advance() == operation
        ticket = p.calls[-1][0]
    with p.restart(grants=set()):
        assert p.d.reconcile(ticket, (p.history[ticket.effect],)) is None
        assert p.api.view(p.run).cancelled
        assert [t.operation for t, _ in p.calls if t.operation != "stop"] == (
            ["thread"] if operation == "thread" else ["thread", "turn"])
        if operation == "turn":
            assert any(t.operation == "stop" and t.turn == p.history[ticket.effect].identity
                       for t, _ in p.calls)
        assert not p.api.view(p.run).snapshot


def test_r1_worker_deadline_in_quiescence_gap(tmp_path):
    from abel_core.run_jobs import ATTEMPT_MS

    p = LabE(tmp_path)
    with p.d:
        ticket, target = started_worker(p)
        observe(p.d, ticket, "settle", target, cents=0)
        deadline = p.api.view(p.run).budget.deadline
        assert deadline == p.now + ATTEMPT_MS
    with p.restart():
        assert p.api.view(p.run).budget.deadline == deadline
        p.now = deadline
        p.api.deadline(p.run)
        assert p.api.view(p.run).cancelled
        observe(p.d, ticket, "writers_gone", target, reconcile=True)
        assert p.advance() == "cancelled" and not p.api.view(p.run).snapshot


@pytest.mark.parametrize("mutation", ["missing", "released", "day", "proof"])
def test_r1_only_intact_unsettled_rows_can_wait(tmp_path, mutation):
    p = LabE(tmp_path)
    with p.d:
        ticket, target = started_worker(p)
        observe(p.d, ticket, "writers_gone", target)
        with sqlite3.connect(p.d.path) as db:
            db.execute({
                "missing": "DELETE FROM run_reservations WHERE resource='daily'",
                "released": "UPDATE run_reservations SET state='released' WHERE resource='daily'",
                "day": "UPDATE run_reservations SET day=0 WHERE kind='money'",
                "proof": "UPDATE run_reservations SET proof='invented' WHERE kind='money'",
            }[mutation])
        assert p.api.view(p.run).hold == "reservation_lost"
    with p.restart():
        assert p.advance() == "held" and len(p.calls) == 2


def r2_start(p, sends):
    p.request()
    p.choose("start")
    for operation in ("thread", "turn")[:sends]:
        assert p.advance() == operation
    return tuple(p.history[t.effect] for t, _ in p.calls)


def r2_rows(p, sql, *args):
    with sqlite3.connect(f"file:{p.d.path}?mode=ro", uri=True) as db:
        return db.execute(sql, args).fetchall()


def r2_ledger(p):
    return r2_rows(p, """SELECT kind,resource,state,maximum,charged,proof,day FROM run_reservations
                         WHERE attempt=1 ORDER BY kind,resource""")


def r2_retained(p, before):
    assert r2_ledger(p) == [(k, key, "quarantined" if k == "checkout" else state, *rest)
                            for k, key, state, *rest in before]
    assert r2_rows(p, "SELECT cancel_requested,grant_digest,phase FROM runs") == [(1, None, "cancelling")]
    assert not r2_rows(p, "SELECT 1 FROM artifacts")


@pytest.mark.parametrize("path", ["cancel", "inspect", "revoke", "deadline"])
@pytest.mark.parametrize("fault", ["turn", "pending", "thread_pending"])
def test_r2_cancel_damaged_worker(tmp_path, path, fault):
    p = LabE(tmp_path)
    receipts = r2_start(p, 1 if fault == "thread_pending" else 2)
    before = r2_ledger(p)
    assert len(before) == 6 and all(not row[5] for row in before)
    with sqlite3.connect(p.d.path) as db:
        if fault == "turn":
            db.execute("UPDATE run_attempts SET turn=? WHERE ordinal=1", ("turn" + token(),))
        else:
            db.execute("UPDATE run_effects SET state='pending' WHERE attempt=1")
    if path == "inspect":
        assert p.api.view(p.run).hold == "authority"
    if path == "revoke":
        p.restart(grants=set())
    elif path == "deadline":
        p.now += 900_000
        p.api.deadline(p.run)
    else:
        choice = answer(p.api.show(p.run, "cancel"))
        reply = p.api.decide(choice)
        assert reply == p.api.decide(choice)

    def check():
        stops = [t for t, _ in p.calls if t.operation == "stop"]
        assert all(t.thread == receipts[0].identity and
                   t.turn == (receipts[1].identity if len(receipts) == 2 else None) for t in stops)
        r2_retained(p, before)
        assert p.api.view(p.run).hold == "manual_reconciliation"
        assert not stops and p.advance() == "cancelling"
        assert [t for t, _ in p.calls] == [r.ticket for r in receipts]
        assert [row[0] for row in r2_rows(p, """SELECT receipt FROM run_effects
            WHERE receipt IS NOT NULL ORDER BY rowid""")] == [r.model_dump_json() for r in receipts]

    with p.d:
        check()
    with p.restart():
        check()


@pytest.mark.parametrize("sends", [1, 2])
def test_r2_original_stop(tmp_path, sends):
    p = LabE(tmp_path)
    with p.d:
        receipts = r2_start(p, sends)
        before = r2_ledger(p)
        p.choose("cancel")
        stop, wire = p.calls[-1]
        assert len(p.calls) == sends + 1 and stop.operation == "stop" and wire is None
        assert stop.launch == receipts[0].ticket.launch and stop.thread == receipts[0].identity
        assert stop.turn == (receipts[1].identity if sends == 2 else None)
        assert json.loads(stop.binding)["target"] == ("turn" if sends == 2 else "local")
        r2_retained(p, before)
        assert r2_rows(p, "SELECT state FROM run_effects WHERE operation='stop'") == [("received",)]
    with p.restart(grants=set()):
        assert len(p.calls) == sends + 1
        r2_retained(p, before)


def test_r2_unsent_clock(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        r2_start(p, 0)
        p.choose("cancel")
        view = p.api.view(p.run)
        assert view.stage == "cancelled" and not view.budget.occupied and not view.budget.reserved_units
        assert [r[2] for r in r2_ledger(p)] == ["released", "settled", "settled", "settled", "released", "released"]
        assert not p.calls
        p.now += 60_000
        assert p.api.view(p.run).budget.active_left_ms == view.budget.active_left_ms == 5_400_000
        assert view.budget.deadline == p.d.inspect(p.run)["expires"]
    with p.restart():
        assert p.api.view(p.run).budget == view.budget and not p.calls


def test_r2_cancel_inside_turn(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        r2_start(p, 1)
        before = r2_ledger(p)

        def delayed(ticket, wire):
            receipt = p.fake(ticket, wire)
            if ticket.operation == "turn":
                p.choose("cancel")
                assert len(p.calls) == 2
            return receipt

        p.d.peer = delayed
        assert p.advance() == "turn"
        assert [t.operation for t, _ in p.calls] == ["thread", "turn", "stop"]
        assert p.calls[-1][0].turn == p.history[p.calls[1][0].effect].identity
        r2_retained(p, before)
    with p.restart():
        assert len(p.calls) == 3
        r2_retained(p, before)


@pytest.mark.parametrize("sends", [1, 2])
@pytest.mark.parametrize("when", ["replay", "restart", "drift", "audit_drift"])
def test_r2_pending_stop_is_bound_through_dispatch(tmp_path, monkeypatch, sends, when):
    p = LabE(tmp_path)
    receipts = r2_start(p, sends)
    before = r2_ledger(p)
    choice = answer(p.api.show(p.run, "cancel"))

    def broken_export(*args, **kwargs):
        raise AuditError("fixture")

    with monkeypatch.context() as m:
        m.setattr("abel_core.runs.audit_run_event", broken_export)
        with pytest.raises(AuditError):
            p.api.decide(choice)
    assert len(p.calls) == sends
    r2_retained(p, before)
    effect = pending(p.d, p.run)

    def damage():
        with sqlite3.connect(p.d.path) as db:
            db.execute("UPDATE run_attempts SET launch=? WHERE ordinal=1", (token(),))
    if when == "drift":
        damage()
    if when == "audit_drift":
        p.d.checkpoint = lambda label: damage() if label == "stop_audited" else None
    if when in ("restart", "drift"):
        p.restart(grants=set())
    with p.d:
        assert p.api.decide(choice).code == "ok"
        assert p.api.decide(choice).code == "ok"
        if "drift" in when:
            assert p.api.view(p.run).hold == "manual_reconciliation"
            assert len(p.calls) == sends
            with pytest.raises(DeskError):
                p.d.dispatch(effect)
        else:
            stop, wire = p.calls[-1]
            assert stop.effect == effect and wire is None and stop.epoch == p.d.epoch
            assert stop.thread == receipts[0].identity and stop.launch == receipts[0].ticket.launch
            assert stop.turn == (receipts[1].identity if sends == 2 else None)
            assert len(p.calls) == sends + 1
            assert r2_rows(p, "SELECT state FROM run_effects WHERE id=?", effect) == [("received",)]
    with p.restart(grants=set()):
        assert len(p.calls) == sends + int("drift" not in when)
        r2_retained(p, before)


@pytest.mark.parametrize("failure", ["timeout", "wrong_profile", "reset_projection"])
@pytest.mark.parametrize("sends", [1, 2])
def test_r2_uncertain_stop_is_not_replayed(tmp_path, failure, sends):
    p = LabE(tmp_path)
    with p.d:
        r2_start(p, sends)
        before = r2_ledger(p)
        choice = answer(p.api.show(p.run, "cancel"))

        def faulty(ticket, wire):
            result = p.fake(ticket, wire)
            if failure == "wrong_profile":
                return result.model_copy(update={"reported": None if sends == 2 else p.routes[0].profile})
            raise TimeoutError
        p.d.peer = faulty
        assert p.api.decide(choice).code == "ok"
        assert len(p.calls) == sends + 1
        assert r2_rows(p, "SELECT state FROM run_effects WHERE operation='stop'") == [("submission_uncertain",)]
        if failure == "reset_projection":
            with sqlite3.connect(p.d.path) as db:
                db.execute("UPDATE run_effects SET state='pending', ticket=NULL WHERE operation='stop'")
    for _ in range(2):
        with p.restart(grants=set()):
            assert p.api.decide(choice).code == "ok"
            assert len(p.calls) == sends + 1 and p.api.view(p.run).hold == "manual_reconciliation"
            r2_retained(p, before)
            assert r2_rows(p, """SELECT count(*) FROM run_events WHERE kind='dispatch'
                AND json_extract(audit,'$.operation')='stop'""") == [(1,)]


@pytest.mark.parametrize("damage", ["thread", "receipt", "profile", "connection", "missing"])
def test_r2_local_close_also_requires_proof(tmp_path, damage):
    p = LabE(tmp_path)
    with p.d:
        r2_start(p, 1)
        before = r2_ledger(p)
        with sqlite3.connect(p.d.path) as db:
            db.execute({
                "thread": "UPDATE run_attempts SET thread='other'",
                "receipt": "UPDATE run_effects SET receipt=NULL WHERE operation='thread'",
                "profile": "UPDATE runs SET scope=json_set(scope,'$.profile.account','other')",
                "connection": "UPDATE run_attempts SET connection='other'",
                "missing": "DELETE FROM run_effects",
            }[damage])
        p.choose("cancel")
        r2_retained(p, before)
        assert p.api.view(p.run).hold == "manual_reconciliation"
    with p.restart(grants=set()):
        r2_retained(p, before)
        assert len(p.calls) == 1


def test_r2_quiescence_clock_and_independent_releases(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        _, turn = r2_start(p, 2)
        p.emit(turn.ticket, 1, "executing")
        p.choose("cancel")
        start = p.api.view(p.run).budget
        p.now += 60_000
        p.emit(turn.ticket, 2, "interrupted")
        p.d.exited(turn.ticket, turn.identity, 0)
        assert p.api.view(p.run).budget.occupied == 0
        assert p.stage() == "cancelling"
    with p.restart(grants=set()):
        p.now += 60_000
        assert p.api.view(p.run).budget.active_left_ms == start.active_left_ms - 120_000
        observe(p.d, turn.ticket, "writers_gone", turn.identity, reconcile=True)
        closed = p.api.view(p.run)
        assert closed.stage == "cancelled" and closed.budget.deadline == p.d.inspect(p.run)["expires"]
        assert closed.budget.reserved_units == 1
        assert [r[2] for r in r2_ledger(p)] == [
            "released", "uncertain_reserved", "uncertain_reserved", "uncertain_reserved", "reserved", "released"]
    with p.restart():
        p.now += 60_000
        observe(p.d, turn.ticket, "settle", turn.identity, cents=0, reconcile=True)
        assert p.api.view(p.run).budget == closed.budget
        assert len(p.calls) == 3


def test_r2_uncertain_turn_then_exact_late_receipt(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        r2_start(p, 1)
        def lost(ticket, wire):
            p.fake(ticket, wire)
            raise TimeoutError
        p.d.peer = lost
        with refused("submission_uncertain"):
            p.advance()
        ticket = p.calls[1][0]
        before = r2_ledger(p)
        p.choose("cancel")
        assert len(p.calls) == 2
        active = p.api.view(p.run).budget.active_left_ms
    with p.restart(grants=set()):
        p.now += 60_000
        assert p.api.view(p.run).budget.active_left_ms == active - 60_000
        r2_retained(p, before)
        receipt = p.history[ticket.effect]
        for records in ((), (receipt, receipt)):
            with refused("submission_uncertain"):
                p.d.reconcile(ticket, records)
        assert len(p.calls) == 2
        for _ in range(2):
            assert p.d.reconcile(ticket, (receipt,)) is None
        assert len(p.calls) == 3 and p.calls[2][0].turn == receipt.identity
        r2_retained(p, before)


@pytest.mark.parametrize("sends", [1, 2])
def test_r2_only_original_profile_can_retry_pending_stop(tmp_path, sends):
    p = LabE(tmp_path)
    with p.d:
        receipts = r2_start(p, sends)
        before = r2_ledger(p)
        worker = p.routes[0]
        changed = worker.profile.model_copy(update={"account": "other_worker"})
        p.d.routes["worker"] = worker.model_copy(update={"profile": changed})
        p.choose("cancel")
        key = pending(p.d, p.run)
        assert len(p.calls) == sends and p.api.view(p.run).hold == "manual_reconciliation"
        r2_retained(p, before)
    with p.restart(grants=set()):
        stop, wire = p.calls[-1]
        assert len(p.calls) == sends + 1 and stop.effect == key and wire is None
        assert stop.thread == receipts[0].identity
        assert stop.turn == (receipts[1].identity if sends == 2 else None)
        assert r2_rows(p, "SELECT state FROM run_effects WHERE id=?", key) == [("received",)]
        r2_retained(p, before)


def test_r2_deadline_interrupts_after_local_exit_without_refunding_quota(tmp_path):
    from abel_core.run_inputs import Observation

    p = LabE(tmp_path)
    with p.d:
        _, turn = r2_start(p, 2)
        p.d.exited(turn.ticket, turn.identity, 0)
        observe(p.d, turn.ticket, "writers_gone", turn.identity)
        # A real settlement ID is opaque, even if it happens to spell never_sent.
        p.d.observe(Observation(ticket=turn.ticket, event="never_sent", kind="settle",
                                target=turn.identity, cents=0))
        released = r2_ledger(p)
        assert [r[2] for r in released] == ["released", "settled", "settled", "settled", "reserved", "released"]
        p.now = p.d.inspect(p.run)["expires"]
        p.api.deadline(p.run)
        assert p.stage() == "cancelling" and r2_ledger(p) == released
        assert [t.operation for t, _ in p.calls] == ["thread", "turn", "stop"]
        assert p.calls[-1][0].turn == turn.identity
    with p.restart(grants=set()):
        assert len(p.calls) == 3 and r2_ledger(p) == released


def test_r2_reconnected_worker_keeps_original_turn(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        _, turn = r2_start(p, 2)
        p.d.lost(turn.ticket)
        channel = p.d.reconnect(turn)
        assert channel.connection != turn.ticket.connection
    with p.restart(grants=set()):
        stop, wire = p.calls[-1]
        assert len(p.calls) == 3 and stop.operation == "stop" and wire is None
        assert stop.connection == channel.connection and stop.epoch == p.d.epoch
        assert stop.turn == turn.identity and stop.thread == turn.ticket.thread


@pytest.mark.parametrize("path", ["deadline", "revoke", "cancel"])
def test_r2_non_dispatch_needs_intact_reservations(tmp_path, path):
    p = LabE(tmp_path)
    r2_start(p, 0)
    with sqlite3.connect(p.d.path) as db:
        db.execute("UPDATE run_reservations SET proof='never_sent' WHERE kind='money'")
    before = r2_ledger(p)
    if path == "deadline":
        p.now += 900_000
        p.api.deadline(p.run)
    elif path == "revoke":
        p.restart(grants=set())
    else:
        p.choose("cancel")
    with p.d:
        r2_retained(p, before)
        assert p.api.view(p.run).hold == "manual_reconciliation" and not p.calls
    with p.restart():
        r2_retained(p, before)
        assert not p.calls


def r3_exit(p, terminal=None, code=0):
    _, turn = r2_start(p, 2)
    p.emit(turn.ticket, 1, "executing")
    if terminal:
        p.emit(turn.ticket, 2, terminal)
    p.d.exited(turn.ticket, turn.identity, code)
    return turn


def r3_fault(p, fault, *, fenced=False):
    before = r2_rows(p, "SELECT * FROM run_events ORDER BY sequence")
    with sqlite3.connect(p.d.path) as db:
        changed = db.execute({
            "outcome": "UPDATE run_attempts SET outcome='completed' WHERE ordinal=1 AND outcome IS NULL",
            "checkout": """UPDATE run_reservations SET state='released',
                proof=(SELECT proof FROM run_reservations WHERE kind='slot' AND attempt=1)
                WHERE kind='checkout' AND attempt=1 AND state=:prior""",
        }[fault], {"prior": "quarantined" if fenced else "reserved"})
        assert changed.rowcount == 1
    assert r2_rows(p, "SELECT * FROM run_events ORDER BY sequence") == before


def r3_check(p, turn, *, terminal, writers, damaged=False):
    snapshots = []
    for desk in (lambda: p.d, lambda: p.restart(grants=set())):
        with desk():
            view = p.api.view(p.run)
            assert view.cancelled and not view.acceptance and not view.snapshot
            assert not r2_rows(p, "SELECT 1 FROM pilot_finals")
            phase, = r2_rows(p, "SELECT phase,cancel_requested,grant_digest FROM runs")
            events = r2_rows(p, """SELECT cause,json_extract(audit,'$.operation') FROM run_events
                WHERE kind='dispatch' ORDER BY sequence""")
            assert events == [(t.effect, t.operation) for t, _ in p.calls]
            assert p.advance() == view.stage
            if damaged:
                assert not r2_rows(p, """SELECT 1 FROM run_events
                    WHERE json_extract(metadata,'$.phase')='cancelled'""")
            snapshots.append((view, phase, r2_ledger(p), list(p.calls)))
    for view, phase, ledger, calls in snapshots:
        expected = "cancelled" if terminal and writers else "cancelling"
        assert phase == (expected, 1, None) and view.stage == expected
        if damaged:
            assert view.hold == "manual_reconciliation"
        assert [t.operation for t, _ in calls] == ["thread", "turn"] + ([] if terminal else ["stop"])
        if not terminal:
            stop, wire = calls[2]
            assert wire is None and stop.launch == turn.ticket.launch
            assert stop.thread == turn.ticket.thread and stop.turn == turn.identity
        assert [row[2] for row in ledger] == [
            "released" if writers else "quarantined", *["uncertain_reserved"] * 3, "reserved", "released"]
        assert ledger[-1][5] and ledger[0][5] == (writers.event if writers else None)
        assert all(row[4:6] == (None, None) for row in ledger[1:5])
        assert view.budget.reserved_units == 1 and not view.budget.occupied


@pytest.mark.parametrize("route", ["direct", "inspect", "revoke", "deadline"])
@pytest.mark.parametrize("fault", ["outcome", "checkout"])
def test_r3_cancellation_requires_independent_proofs(tmp_path, fault, route):
    p = LabE(tmp_path)
    terminal = fault == "checkout"
    turn = r3_exit(p, "completed" if terminal else None)
    writers = None if terminal else observe(p.d, turn.ticket, "writers_gone", turn.identity)
    r3_fault(p, fault)
    if route == "inspect":
        p.api.view(p.run)
    if route == "revoke":
        p.restart(grants=set())
    elif route == "deadline":
        p.now = p.d.inspect(p.run)["expires"]
        p.api.deadline(p.run)
    else:
        p.choose("cancel")
    r3_check(p, turn, terminal=terminal, writers=writers, damaged=True)


def test_r3_writer_observation_rechecks_terminal(tmp_path):
    p = LabE(tmp_path)
    turn = r3_exit(p)
    p.choose("cancel")
    assert [t.operation for t, _ in p.calls] == ["thread", "turn", "stop"]
    assert p.calls[-1][0].turn == turn.identity and p.calls[-1][0].thread == turn.ticket.thread
    r3_fault(p, "outcome")
    writers = observe(p.d, turn.ticket, "writers_gone", turn.identity)
    r3_check(p, turn, terminal=False, writers=writers, damaged=True)


@pytest.mark.parametrize("terminal,gone", [(False, True), (True, False), (True, True)])
def test_r3_intact_cancellation(tmp_path, terminal, gone):
    p = LabE(tmp_path)
    turn = r3_exit(p, "completed" if terminal else None)
    writers = observe(p.d, turn.ticket, "writers_gone", turn.identity) if gone else None
    p.choose("cancel")
    r3_check(p, turn, terminal=terminal, writers=writers)


@pytest.mark.parametrize("kind", ["interrupted", "failed", "completed"])
def test_r3_late_terminal_history_after_projection_conflict(tmp_path, kind):
    p = LabE(tmp_path)
    with p.d:
        turn = r3_exit(p, code=17)
        writers = observe(p.d, turn.ticket, "writers_gone", turn.identity)
        r3_fault(p, "outcome")
        p.choose("cancel")
        assert len(p.calls) == 3 and p.calls[-1][0].turn == turn.identity
        start = p.api.view(p.run).budget
    with p.restart(grants=set()):
        p.now += 60_000
        view = p.api.view(p.run)
        assert view.stage == "cancelling" and view.hold == "manual_reconciliation"
        assert view.budget.active_left_ms == start.active_left_ms - 60_000
        packet = wire(p.packet(turn.ticket, 2, kind))
        with refused("stale_executor"):
            p.d.frame(turn.ticket, packet)
        p.d.terminal_history(turn.ticket, packet)
        assert p.d.terminal_history(turn.ticket, packet).state == "duplicate"
        assert r2_rows(p, "SELECT outcome FROM run_attempts") == [(kind,)]
        closed = p.api.view(p.run)
        assert closed.stage == "cancelled" and r2_ledger(p)[0][5] == writers.event
    with p.restart(grants=set()):
        p.now += 60_000
        assert p.api.view(p.run).budget == closed.budget
        assert p.stage() == "cancelled" and len(p.calls) == 3


@pytest.mark.parametrize("fault", ["outcome", "checkout"])
@pytest.mark.parametrize("when", ["replay", "restart", "arrival"])
def test_r3_late_proof_survives_drift_after_fence(tmp_path, fault, when):
    p = LabE(tmp_path)
    turn = r3_exit(p, "completed" if fault == "checkout" else None)
    writers = observe(p.d, turn.ticket, "writers_gone", turn.identity) if fault == "outcome" else None
    reply = p.choose("cancel")
    calls = list(p.calls)
    r3_fault(p, fault, fenced=True)
    if when == "replay":
        assert p.d.choose(p.choice) == reply
    if when == "restart":
        p.restart(grants=set())
    with p.d:
        if when != "arrival":
            assert p.api.view(p.run).hold == "manual_reconciliation"
        if fault == "outcome":
            result = p.d.terminal_history(turn.ticket, wire(p.packet(turn.ticket, 2, "interrupted")))
            assert result.state == "interrupted"
        else:
            writers = observe(p.d, turn.ticket, "writers_gone", turn.identity, reconcile=True)
        assert p.stage() == "cancelled"
        assert r2_ledger(p)[0][5] == writers.event
    with p.restart(grants=set()):
        assert p.stage() == "cancelled" and p.calls == calls
        assert r2_ledger(p)[0][5] == writers.event
        assert p.api.view(p.run).budget.reserved_units == 1


@pytest.mark.parametrize("kind", ["interrupted", "failed", "completed"])
def test_r3_terminal_first_and_reconciled_exit(tmp_path, kind):
    p = LabE(tmp_path)
    with p.d:
        _, turn = r2_start(p, 2)
        if kind == "completed":
            p.emit(turn.ticket, 1, "executing")
            p.emit(turn.ticket, 2, "retry")
        p.emit(turn.ticket, 3 if kind == "completed" else 1, kind)
        p.choose("cancel")
        assert p.stage() == "cancelling" and len(p.calls) == 2
    with p.restart(grants=set()):
        slot = observe(p.d, turn.ticket, "exit", turn.identity, reconcile=True)
        assert p.stage() == "cancelling"
        assert r2_ledger(p)[-1][5] == slot.event
        writers = observe(p.d, turn.ticket, "writers_gone", turn.identity, reconcile=True)
        assert p.stage() == "cancelled" and r2_ledger(p)[0][5] == writers.event
    with p.restart(grants=set()):
        assert p.stage() == "cancelled" and len(p.calls) == 2


@pytest.mark.parametrize("exit_first", [False, True])
def test_r3_local_thread_quiescence(tmp_path, exit_first):
    p = LabE(tmp_path)
    with p.d:
        thread, = r2_start(p, 1)
        if exit_first:
            p.d.exited(thread.ticket, thread.identity, 1)
        p.choose("cancel")
        if not exit_first:
            assert p.calls[-1][0].operation == "stop" and not p.calls[-1][0].turn
            p.d.exited(thread.ticket, thread.identity, 1)
        assert p.stage() == "cancelling"
    with p.restart(grants=set()):
        writers = observe(p.d, thread.ticket, "writers_gone", thread.identity, reconcile=True)
        assert p.stage() == "cancelled" and r2_ledger(p)[0][5] == writers.event
    with p.restart(grants=set()):
        assert p.stage() == "cancelled" and len(p.calls) == (1 if exit_first else 2)
        assert p.api.view(p.run).budget.reserved_units == 1


def test_r3_projected_exit_cannot_replace_supervisor(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        _, turn = r2_start(p, 2)
        p.emit(turn.ticket, 1, "failed")
        with sqlite3.connect(p.d.path) as db:
            assert db.execute("UPDATE run_attempts SET ended=? WHERE ordinal=1", (p.now,)).rowcount == 1
        p.choose("cancel")
        assert p.stage() == "cancelling" and p.api.view(p.run).budget.occupied == 1
        with refused("still_running"):
            observe(p.d, turn.ticket, "writers_gone", turn.identity)
        p.d.exited(turn.ticket, turn.identity, 1)
        assert p.stage() == "cancelling" and p.api.view(p.run).budget.occupied == 0
    with p.restart(grants=set()):
        observe(p.d, turn.ticket, "writers_gone", turn.identity, reconcile=True)
        assert p.stage() == "cancelled" and len(p.calls) == 2


@pytest.mark.parametrize("cancel_first", [False, True])
def test_r3_local_exit_before_reconciled_turn(tmp_path, cancel_first):
    p = LabE(tmp_path)
    with p.d:
        thread, = r2_start(p, 1)

        def delayed(ticket, payload):
            p.fake(ticket, payload)

        p.d.peer = delayed
        assert p.advance() == "turn"
        ticket = p.calls[-1][0]
        receipt = p.history[ticket.effect]
        if cancel_first:
            p.choose("cancel")
        # A's supervisor can see the thread before the turn receipt arrives.
        slot = observe(p.d, ticket, "exit", thread.identity)
        assert len(p.calls) == 2
    with p.restart(grants=set()):
        assert p.stage() == "cancelling" and len(p.calls) == 2
        for _ in range(2):
            assert p.d.reconcile(ticket, (receipt,)) is None
        assert [t.operation for t, _ in p.calls] == ["thread", "turn", "stop"]
        assert p.calls[-1][0].turn == receipt.identity and p.calls[-1][0].thread == thread.identity
        writers = observe(p.d, ticket, "writers_gone", receipt.identity, reconcile=True)
        assert p.stage() == "cancelling"
        p.d.terminal_history(ticket, wire(p.packet(ticket, 1, "interrupted")))
    with p.restart(grants=set()):
        assert p.stage() == "cancelled" and len(p.calls) == 3
        ledger = r2_ledger(p)
        assert ledger[-1][5] == slot.event and ledger[0][5] == writers.event
        assert ledger[-2][2] == "reserved"


if __name__ == "__main__":
    _crash_child()
