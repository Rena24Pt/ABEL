"""Synthetic owner and callbacks only. All effect counts live outside the desk."""

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

from abel_core.audit import AuditError
from abel_core.desk_store import DeskError
from abel_core.run_inputs import Cancel, Create, Decide, Observation, Question, Receipt, ReviewAgain, Scope
from abel_core.run_resources import DAY, Limits
from abel_core.runs import Runs


def token():
    return uuid4().hex


def create(**changes):
    scope = dict(goal="private-goal", constraints="private-rules", check="check", output="report",
                 maximum=75, duration_ms=600_000, checkout=token())
    return Create(project=1, request=token(), scope=Scope(**(scope | changes)))


def decide(card, yes=True):
    return Decide(request=token(), project=1, run=card["run"], version=card["version"],
                  challenge=card["id"], digest=card["digest"], yes=yes)


def start(desk, **changes):
    first = desk.request(create(**changes))
    return desk.request(decide(first["challenge"]))["run"]


def pending(desk, run):
    effect, = [e for e in desk.inspect(run)["effects"] if e["state"] == "pending"]
    return effect["id"]


def send(desk, run):
    return desk.dispatch(pending(desk, run))


def cancel(desk, run, action="cancel"):
    return desk.request(Cancel(project=1, request=token(), run=run, action=action,
                               version=desk.inspect(run)["version"]))


def observe(desk, ticket, kind, target="fake-turn", *, reconcile=False, **kw):
    event = Observation(ticket=ticket, kind=kind, event=token(), target=target, **kw)
    desk.observe(event, reconcile=reconcile)
    return event


def receipt(ticket):
    return Receipt(ticket=ticket, identity=None if ticket.operation in ("reply", "stop")
                   else "fake-" + ticket.operation)


@pytest.fixture
def lab(tmp_path):
    harness = SimpleNamespace(now=1000, calls=[], delay=set())

    def fake(ticket):
        harness.calls.append(ticket)
        if ticket.operation not in harness.delay:
            return receipt(ticket)

    def open_desk(**kw):
        return Runs(tmp_path, lambda: harness.now, fake, **kw)

    harness.open = open_desk
    with open_desk() as desk:
        harness.desk = desk
        # A standalone project without even the usual empty Main plan.
        desk._do(lambda db: db.execute("INSERT INTO projects VALUES(1,'Fixture','/synthetic')"))
        yield harness


@contextmanager
def refused(code):
    with pytest.raises(DeskError) as error:
        yield
    assert error.value.code == code


def test_t5_t6_t7_duplicate_clicks_and_reused_request_id(lab):
    d = lab.desk
    request = create()
    first = d.request(request)
    run = first["run"]
    assert d.request(request) == first
    with refused("conflict"):
        d.request(create().model_copy(update={"request": request.request}))
    choice = decide(first["challenge"])
    with refused("stale_version"):
        d.request(choice.model_copy(update={"version": 10}))
    with refused("conflict"):
        d.request(choice.model_copy(update={"digest": token()}))
    with refused("conflict"):
        d.request(choice.model_copy(update={"request": request.request}))
    assert not d.inspect(run)["effects"]
    answer = d.request(choice)
    send(d, run)
    assert d.request(choice) == answer
    with refused("conflict"):
        d.request(choice.model_copy(update={"yes": False}))
    again = d.request(decide(first["challenge"]))
    assert again == dict(answer, code="already_decided")
    assert len(lab.calls) == 1
    assert d._do(lambda db: [db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                             for table in ("plans", "objectives", "terminals")]) == [0, 0, 0]
    with refused("io_error"):
        d.forget_project(1)
    d.close()
    with lab.open() as d:
        lab.now += DAY
        assert d.request(choice) == answer
        assert d.request(request) == first
        assert d.inspect(run)["cancel_requested"]
        assert len([e for e in d.inspect(run)["events"] if e["kind"] == "decision"]) == 1


def test_thread_and_turn_receipts_cannot_be_substituted(lab):
    d = lab.desk
    lab.delay.update(["thread", "turn"])
    run = start(d)
    thread = send(d, run)
    assert d.inspect(run)["phase"] == "dispatching"
    with refused("not_pending"):
        d.dispatch(thread.effect)
    with refused("wrong_delivery"):
        d.receive(receipt(thread.model_copy(update={"launch": token()})))
    d.receive(receipt(thread))
    d.receive(receipt(thread))
    turn = send(d, run)
    assert turn.thread == "fake-thread" and not turn.turn
    assert d.inspect(run)["phase"] == "dispatching"
    with refused("wrong_delivery"):
        d.receive(receipt(turn.model_copy(update={"thread": "other"})))
    d.receive(receipt(turn))
    assert d.inspect(run)["phase"] == "working"
    with refused("wrong_delivery"):
        observe(d, turn, "completed", "other")
    end = observe(d, turn, "completed")
    before = d.inspect(run)
    d.observe(end)
    assert d.inspect(run) == before
    assert before["phase"] == "held"
    observe(d, turn, "exit")
    observe(d, turn, "writers_gone")
    assert d.inspect(run)["phase"] == "collecting"
    assert [t.operation for t in lab.calls] == ["thread", "turn"]


@pytest.mark.parametrize("consumed", [False, True])
def test_t8_eof_reused_rpc_id(lab, consumed):
    d = lab.desk
    run = start(d)
    send(d, run)
    turn = send(d, run)
    question = Question(ticket=turn, rpc=1, item="private-item", operation="read_fixture")
    card = d.question(question)
    yes = decide(card)
    if consumed:
        answer = d.request(yes)
        old = pending(d, run)
    observe(d, turn, "disconnected")
    new = d.reconnect(receipt(turn))
    assert new.connection != turn.connection
    new_card = d.question(question.model_copy(update={"ticket": new}))
    if consumed:
        assert d.request(yes) == answer
        with refused("not_pending"):
            d.dispatch(old)
    else:
        with refused("stale_connection_epoch"):
            d.request(yes)
    with refused("stale_connection_epoch"):
        d.question(question)
    assert [t.operation for t in lab.calls] == ["thread", "turn"]
    d.request(decide(new_card, False))
    reply = send(d, run)
    assert reply.connection == new.connection and json.loads(reply.binding)["yes"] is False
    assert "private-item" not in d.audit.path.read_text()


@pytest.mark.parametrize("proof", [False, True])
def test_t9_late_turn_goes_directly_to_interrupt(lab, proof):
    d = lab.desk
    run = start(d)
    send(d, run)
    lab.delay.add("turn")
    t = send(d, run)
    cancel(d, run)
    assert len(lab.calls) == 2
    lab.now += 200
    d.receive(receipt(t))
    d.receive(receipt(t))
    assert [c.operation for c in lab.calls] == ["thread", "turn", "stop"]
    assert lab.calls[-1].turn == "fake-turn"
    assert d.inspect(run)["phase"] == "cancelling"
    observe(d, t, "completed", partial="private-output")
    observe(d, t, "settle", cents=10)
    if proof:
        observe(d, t, "exit")
        assert d.inspect(run)["phase"] == "cancelling"
        observe(d, t, "writers_gone")
    d.close()
    with lab.open() as d:
        s = d.inspect(run)
        assert s["phase"] == ("cancelled" if proof else "cancelling")
        assert "private-output" in str(s["events"])
        assert all(json.loads(e["metadata"])["phase"] not in ("working", "collecting") for e in s["events"])
        assert all(word not in d.audit.path.read_text() for word in ("private-", "fake-turn", "fake-thread"))
        assert all(r["charged"] == 10 for r in s["reservations"] if r["kind"] == "money")


def test_t3_opaque_lost_receipt_three_independent_releases(lab):
    d = lab.desk
    for _ in range(2):
        d.add_agent(1, "fake", "Agent", "/fake")
    lab.delay.add("launch")
    run = start(d, transport="opaque", checkout="same")
    t = send(d, run)
    grant = d.inspect(run)["grant_digest"]
    d.close()
    with lab.open(grants={grant}) as d:
        with refused("submission_uncertain"):
            d.reconcile(t, (receipt(t),))
        cancel(d, run, "abandon")
        with refused("full"):
            start(d)
        with refused("still_running"):
            observe(d, t, "writers_gone", None, reconcile=True)
        observe(d, t, "exit", None, reconcile=True)
        with refused("busy_folder"):
            start(d, checkout="same")
        s = d.inspect(run)
        assert {r["kind"]: r["state"] for r in s["reservations"]} == {
            "money": "uncertain_reserved", "slot": "released", "checkout": "quarantined"}
        observe(d, t, "writers_gone", None, reconcile=True)
        start(d, checkout="same")
        assert len(lab.calls) == 1


@pytest.mark.parametrize("prior", [0, 1, 2])
def test_t10_interrupted_review_keeps_input_and_corrections(lab, prior):
    d = lab.desk
    run = start(d, role="reviewer", transport="opaque")
    d._do(lambda db: db.execute("UPDATE runs SET corrections=? WHERE id=?", (prior, run)))
    t = send(d, run)
    observe(d, t, "incomplete", "fake-launch", partial='{"verdict":')
    assert all(r["state"] != "released" for r in d.inspect(run)["reservations"])
    observe(d, t, "exit", "fake-launch")
    observe(d, t, "writers_gone", "fake-launch")
    s = d.inspect(run)
    assert s["hold"] == "fresh_review" and s["corrections"] == prior
    assert "verdict" in str(s["events"]) and "verdict" not in d.audit.path.read_text()
    card = d.request(ReviewAgain(request=token(), run=run, project=1, version=s["version"]))["challenge"]
    assert len(lab.calls) == 1
    d.request(decide(card))
    a, b = d.inspect(run)["attempts"]
    assert a["input_digest"] == b["input_digest"] and a["launch"] != b["launch"]
    assert d.inspect(run)["corrections"] == prior


@pytest.mark.parametrize("first", ["worker", "cloud"])
def test_t12_shared_two_dollar_budget_both_orders(lab, first):
    d = lab.desk
    choices = {role: decide(d.request(create(role=role, maximum=maximum, transport="opaque"))["challenge"])
               for role, maximum in (("worker", 150), ("cloud", 75))}
    second = next(role for role in choices if role != first)
    admitted = threading.Event()

    def race(role):
        if role == second:
            assert admitted.wait(5)
        try:
            return d.request(choices[role])["code"]
        except DeskError as exc:
            return exc.code
        finally:
            admitted.set()

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(race, [first, second])) == ["ok", "budget_exceeded"]
    run = choices[first].run
    lab.delay.add("launch")
    t = send(d, run)
    lab.now += DAY
    with refused("budget_exceeded"):
        start(d, maximum=75 if second == "cloud" else 150)
    event = observe(d, t, "settle", None, cents=40)
    before = d.inspect(run)
    d.observe(event)
    observe(d, t, "settle", None, cents=40)
    assert d.inspect(run) == before
    with refused("conflict"):
        observe(d, t, "settle", None, cents=0)
    start(d, maximum=150)
    assert len(lab.calls) == 1


@pytest.mark.parametrize("when", ["pending", "thread", "active"])
def test_restart_revokes_unconfirmed_grant_and_interrupts_known_job(lab, when):
    d = lab.desk
    run = start(d)
    if when != "pending":
        send(d, run)
    if when == "active":
        send(d, run)
    prior = d.inspect(run)
    d.close()
    with lab.open() as fresh:
        s = fresh.inspect(run)
        assert s["cancel_requested"] and s["grant_digest"] is None
        assert s["phase"] == ("cancelled" if when == "pending" else "cancelling")
        assert [x.operation for x in lab.calls] == {
            "pending": [], "thread": ["thread", "stop"], "active": ["thread", "turn", "stop"]}[when]
        for effect in prior["effects"]:
            with refused("not_pending"):
                fresh.dispatch(effect["id"])
        with refused("stale_executor"):
            d.deadline(run)


@pytest.mark.parametrize("now", [100, 601_000])
def test_bad_clock_or_expiry_during_preflight(lab, now):
    d = lab.desk
    run = start(d)
    lab.now = now
    assert send(d, run) is None
    assert d.inspect(run)["phase"] == "cancelled" and not lab.calls


def test_stale_challenge_expiry_and_literal_yes(lab):
    from pydantic import ValidationError

    d = lab.desk
    c = d.request(create())["challenge"]
    with pytest.raises(ValidationError):
        d.request(decide(c).model_copy(update={"yes": 1}))
    lab.now += 300_000
    with refused("expired"):
        d.request(decide(c))
    assert d.inspect(c["run"])["attempt"] == 0


def test_false_is_a_durable_decision(lab):
    d = lab.desk
    c = d.request(create())["challenge"]
    assert d.request(decide(c, False))["phase"] == "failed"
    assert d.request(decide(c))["code"] == "already_decided"
    assert not d.inspect(c["run"])["effects"]


def test_audit_failure_before_start_and_after_receipt(lab, monkeypatch):
    d = lab.desk
    c = d.request(create())["challenge"]
    run = c["run"]
    choice = decide(c)

    def no_space(*args, **kw):
        raise AuditError("full")

    with monkeypatch.context() as patch:
        patch.setattr(d.audit, "log", no_space)
        with pytest.raises(AuditError):
            d.request(choice)
        with pytest.raises(AuditError):
            send(d, run)
        assert d.inspect(run)["audit_pending"] and not lab.calls
    assert d.request(choice)["version"] == 2
    lab.delay.add("thread")
    t = send(d, run)
    with monkeypatch.context() as patch:
        patch.setattr(d.audit, "log", no_space)
        with pytest.raises(AuditError):
            d.receive(receipt(t))
        with pytest.raises(AuditError):
            send(d, run)
        assert d.inspect(run)["audit_pending"] and len(lab.calls) == 1
        with pytest.raises(AuditError):
            cancel(d, run)
        assert d.inspect(run)["phase"] == "cancelling"
    d.close()
    with lab.open() as d:
        assert [t.operation for t in lab.calls] == ["thread", "stop"]
        assert not d.inspect(run)["audit_pending"]


def test_disk_failure_rolls_back_decision_resources_and_effect(lab, monkeypatch):
    d = lab.desk
    c = d.request(create())["challenge"]
    run = c["run"]
    before = d.inspect(run)
    connect = sqlite3.connect

    class Full(sqlite3.Connection):
        def execute(self, sql, *args):
            if "INSERT INTO run_requests" in sql:
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *args)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, **kw, factory=Full))
        with refused("io_error"):
            d.request(decide(c))
    assert d.inspect(run) == before and not lab.calls
    d.request(decide(c))
    assert len(d.inspect(run)["effects"]) == 1


def test_real_sqlite_full_leaves_no_partial_run(lab, monkeypatch):
    d = lab.desk
    connect = sqlite3.connect

    def limited(*args, **kw):
        db = connect(*args, **kw)
        db.execute("PRAGMA max_page_count=1")
        return db

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", limited)
        with pytest.raises(DeskError) as err:
            for _ in range(32):
                d.request(create(goal="x" * 1000))
        assert err.value.__context__.sqlite_errorcode == sqlite3.SQLITE_FULL
    counts = d._do(lambda db: [db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                                for table in ("runs", "run_requests", "run_events")])
    assert len(set(counts)) == 1 and not lab.calls


def test_t12_simultaneous_admission_is_all_or_none(lab):
    d = lab.desk
    choices = [decide(d.request(create(role=role, maximum=maximum))["challenge"])
               for role, maximum in (("worker", 150), ("cloud", 75))]
    ready = threading.Barrier(2)

    def race(choice):
        ready.wait(5)
        try:
            return d.request(choice)["code"]
        except DeskError as exc:
            return exc.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(race, choices)) == ["budget_exceeded", "ok"]
    assert sorted(len(d.inspect(c.run)["attempts"]) for c in choices) == [0, 1]


def test_overrun_freezes_account_and_per_profile_limit_is_checked(lab):
    d = lab.desk
    d.limits = Limits(daily=200, profile=100)
    with refused("budget_exceeded"):
        start(d, maximum=101)
    run = start(d, transport="opaque")
    t = send(d, run)
    observe(d, t, "settle", "fake-launch", cents=76)
    assert d.inspect(run)["hold"] == "overrun"
    lab.now += DAY
    with refused("budget_exceeded"):
        start(d, role="cloud", maximum=1)


def test_no_idle_scheduler(lab):
    import time

    d = lab.desk
    run = start(d)
    before = d.inspect(run)
    threads = threading.enumerate()
    db_time = d.path.stat().st_mtime_ns
    lab.now += DAY
    time.sleep(0.05)
    assert threading.enumerate() == threads
    assert d.path.stat().st_mtime_ns == db_time and d.inspect(run) == before and not lab.calls
    d.deadline(run)
    assert d.inspect(run)["phase"] == "cancelled"


def test_duplicate_dispatch_and_cancel_while_inside_fake(lab):
    d = lab.desk
    run = start(d, transport="opaque")
    effect = pending(d, run)
    entered = threading.Event()
    release = threading.Event()
    fake = d.send

    def wait(t):
        result = fake(t)
        if t.operation == "launch":
            entered.set()
            assert release.wait(5)
        return result

    d.send = wait
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(d.dispatch, effect)
        assert entered.wait(5)
        with refused("busy"):
            d.close()
        with refused("not_pending"):
            d.dispatch(effect)
        cancel(d, run)
        release.set()
        first.result(5)
    assert [t.operation for t in lab.calls] == ["launch", "stop"]
    assert lab.calls[-1].process == "fake-launch" and d.inspect(run)["phase"] == "cancelling"


def test_uncertain_exception_contains_no_provider_words(lab):
    d = lab.desk
    run = start(d)

    def fail(ticket):
        raise RuntimeError("private-exception")

    d.send = fail
    with refused("submission_uncertain"):
        send(d, run)
    s = d.inspect(run)
    assert s["hold"] == "submission_uncertain"
    assert "private-exception" not in str(s) + d.audit.path.read_text()


def test_manual_slots_in_the_fake_desk_are_never_evicted(lab):
    d = lab.desk
    first = d.add_agent(1, "fake", "Agent", "/fake")
    d.ended(first.name, 0)
    for _ in range(3):
        start(d, maximum=0)
    with refused("full"):
        d.again(first.name)
    with refused("full"):
        d.add_agent(1, "fake", "Agent", "/fake")
    assert d.terminal(first.name).ended


@pytest.mark.parametrize("reason", ["gap", "conflict"])
def test_missing_or_conflicting_terminal_history_never_promotes(lab, reason):
    d = lab.desk
    run = start(d, transport="opaque")
    t = send(d, run)
    observe(d, t, "completed", "fake-launch")
    observe(d, t, "failed" if reason == "conflict" else "gap", "fake-launch")
    observe(d, t, "exit", "fake-launch")
    observe(d, t, "writers_gone", "fake-launch")
    s = d.inspect(run)
    assert s["hold"] == reason and s["phase"] == "held"


def test_revalidated_pending_turn_keeps_the_committed_thread(lab):
    d = lab.desk
    run = start(d)
    send(d, run)
    grant = d.inspect(run)["grant_digest"]
    d.close()
    with lab.open(grants={grant}) as fresh:
        turn = send(fresh, run)
        assert [t.operation for t in lab.calls] == ["thread", "turn"]
        assert turn.thread == "fake-thread" and turn.epoch == fresh.epoch
        assert turn.connection != lab.calls[0].connection


def test_recovery_after_cancel_and_lost_turn_receipt(lab):
    d = lab.desk
    run = start(d)
    send(d, run)
    lab.delay.add("turn")
    t = send(d, run)
    cancel(d, run)
    d.close()
    with lab.open() as fresh:
        fresh.reconcile(t, (receipt(t),))
        assert [call.operation for call in lab.calls] == ["thread", "turn", "stop"]
        assert lab.calls[-1].turn == "fake-turn"
        assert fresh.inspect(run)["phase"] == "cancelling"
        for kind in ("interrupted", "exit", "writers_gone"):
            observe(fresh, t, kind, reconcile=True)
        assert fresh.inspect(run)["phase"] == "cancelled"


def test_cannot_rewrite_event_history(lab):
    d = lab.desk
    run = start(d)
    before = d.inspect(run)
    for sql in ("UPDATE run_events SET kind='other'", "DELETE FROM run_events"):
        with refused("io_error"):
            d._do(lambda db: db.execute(sql))
    assert d.inspect(run) == before


def test_each_call_has_its_own_audited_intent_before_sending(lab, monkeypatch):
    d = lab.desk
    run = start(d)
    send(d, run)
    effect = pending(d, run)
    append = d.audit.log

    def reject_turn(event, **fields):
        if fields["operation"] == "turn" and fields["kind"] == "intent":
            raise AuditError("full")
        append(event, **fields)

    with monkeypatch.context() as patch:
        patch.setattr(d.audit, "log", reject_turn)
        with pytest.raises(AuditError):
            d.dispatch(effect)
        assert pending(d, run) == effect and len(lab.calls) == 1
    d.dispatch(effect)
    cancel(d, run)
    events = list(d.audit.read())
    for call in lab.calls:
        records = [event for event in events if (event["effect_id"] or "").replace("-", "") == call.effect]
        assert [event["kind"] for event in records] == ["intent", "dispatch", "outcome"]
        assert len({event["event_id"] for event in records}) == 3


@pytest.mark.parametrize("cancel_first", [True, False])
def test_local_exit_and_takeover_cannot_hide_a_late_turn(lab, cancel_first):
    d = lab.desk
    run = start(d)
    send(d, run)
    lab.delay.add("turn")
    t = send(d, run)
    if cancel_first:
        cancel(d, run)
    observe(d, t, "exit", "fake-thread")
    d.close()
    with lab.open() as fresh:  # no grant, even if cancellation was not yet requested
        for _ in range(2):
            assert fresh.reconcile(t, (receipt(t),)) is None
        assert [c.operation for c in lab.calls] == ["thread", "turn", "stop"]
        assert lab.calls[-1].turn == "fake-turn"
        s = fresh.inspect(run)
        assert s["phase"] == "cancelling" and s["cancel_requested"]
        assert {r["kind"]: r["state"] for r in s["reservations"]} == {
            "money": "uncertain_reserved", "slot": "released", "checkout": "quarantined"}
        observe(fresh, t, "writers_gone", reconcile=True)
        assert fresh.inspect(run)["phase"] == "cancelling"
        observe(fresh, t, "interrupted", reconcile=True)
        assert fresh.inspect(run)["phase"] == "cancelled"


@pytest.mark.parametrize("terminal", [True, False])
def test_recover_pending_stop_across_local_exit(lab, monkeypatch, terminal):
    d = lab.desk
    run = start(d)
    send(d, run)
    t = send(d, run)
    c = Cancel(project=1, request=token(), run=run, version=d.inspect(run)["version"])
    with monkeypatch.context() as patch:
        def full(*args, **kw):
            raise AuditError("full")
        patch.setattr(d.audit, "log", full)
        with pytest.raises(AuditError):
            d.request(c)
        stop = pending(d, run)
        with pytest.raises(AuditError):
            observe(d, t, "exit")
        if terminal:
            with pytest.raises(AuditError):
                observe(d, t, "completed")
    assert len(lab.calls) == 2
    d.flush(run)
    reply = d.request(c)
    assert d.request(c) == reply
    assert [call.effect for call in lab.calls if call.operation == "stop"] == ([] if terminal else [stop])
    assert len([e for e in d.inspect(run)["effects"] if e["operation"] == "stop"]) == 1


def test_duplicate_cancel_never_replays_an_uncertain_stop(lab):
    d = lab.desk
    run = start(d)
    send(d, run)
    send(d, run)
    lab.delay.add("stop")
    c = Cancel(project=1, request=token(), run=run, version=d.inspect(run)["version"])
    reply = d.request(c)
    assert d.request(c) == reply
    d.close()
    with lab.open() as fresh:
        assert fresh.request(c) == reply
        assert fresh.inspect(run)["effects"][-1]["state"] == "submission_uncertain"
        assert [t.operation for t in lab.calls] == ["thread", "turn", "stop"]


@pytest.mark.parametrize("guard", ["budget", "expired", "stale"])
def test_historical_charge_does_not_bypass_replacement_guards(lab, guard):
    d = lab.desk
    run = start(d, role="reviewer", transport="opaque")
    t = send(d, run)
    for kind in ("incomplete", "exit", "writers_gone"):
        observe(d, t, kind, "fake-launch")
    card = d.request(ReviewAgain(request=token(), run=run, project=1,
                                 version=d.inspect(run)["version"]))["challenge"]
    d.request(decide(card))
    if guard == "stale":
        d._do(lambda db: db.execute("UPDATE run_effects SET expected=1 WHERE state='pending'"))
    observe(d, t, "settle", "fake-launch", reconcile=True, cents=10)
    if guard == "expired":
        lab.now += DAY
        assert send(d, run) is None
        assert d.inspect(run)["cancel_requested"]
    else:
        if guard == "budget":
            d.limits = Limits(daily=80)
        with refused("budget_exceeded" if guard == "budget" else "stale_version"):
            send(d, run)
    assert len(lab.calls) == 1


def test_recovered_observation_ticket_is_current_and_cannot_revive_a_card(lab):
    d = lab.desk
    run = start(d)
    send(d, run)
    lab.delay.add("turn")
    t = send(d, run)
    grant = d.inspect(run)["grant_digest"]
    d.close()
    with lab.open(grants={grant}) as fresh:
        current = fresh.reconcile(t, (receipt(t),))
        assert current.epoch == fresh.epoch and current.epoch > t.epoch
        assert current.connection != t.connection
        assert current == fresh.reconcile(t, (receipt(t),))
        with refused("stale_executor"):
            observe(fresh, t, "completed")
        question = Question(ticket=current, rpc=1, item="file", operation="read_fixture")
        card = fresh.question(question)
        observe(fresh, current, "disconnected")
        assert fresh.reconcile(t, (receipt(t),)) is None
        next_ticket = fresh.reconnect(receipt(t))
        assert next_ticket.connection != current.connection
        with refused("stale_connection_epoch"):
            fresh.request(decide(card))
        assert len(lab.calls) == 2


def test_invalid_log_preserves_evidence_and_fences_cancel(lab):
    d = lab.desk
    run = start(d)
    send(d, run)
    send(d, run)
    with d.audit.path.open("ab") as stream:
        stream.write(b'{}\n')
    evidence = d.audit.path.read_bytes()
    with pytest.raises(AuditError):
        cancel(d, run)
    s = d.inspect(run)
    assert s["cancel_requested"] and s["phase"] == "cancelling" and s["audit_pending"]
    with pytest.raises(AuditError):
        send(d, run)
    assert d.audit.path.read_bytes() == evidence
    assert [t.operation for t in lab.calls] == ["thread", "turn"]


def unconfirmed_reply(lab):
    d = lab.desk
    run = start(d)
    send(d, run)
    turn = send(d, run)
    card = d.question(Question(ticket=turn, rpc=1, item="file", operation="read_fixture"))
    d.request(decide(card))
    lab.delay.add("reply")
    return turn, send(d, run), card, d.inspect(run)["grant_digest"]


def test_reply_proof_needs_exact_history_then_a_new_connection(lab):
    turn, reply, card, grant = unconfirmed_reply(lab)
    run = turn.run
    lab.desk.close()
    with lab.open(grants={grant}) as d:
        for history in ((), (receipt(reply),) * 2):
            with refused("submission_uncertain"):
                d.reconcile(reply, history)
        wrong = reply.model_copy(update={"connection": token()})
        with refused("wrong_delivery"):
            d.reconcile(wrong, (receipt(wrong),))
        with refused("closed"):
            d.reconnect(receipt(turn))
        assert d.inspect(run)["hold"] == "submission_uncertain"
        assert d.reconcile(reply, (receipt(reply),)) is None
        before = d.inspect(run)
        assert before["hold"] == "restart" and before["challenge"] is None
        d.reconcile(reply, (receipt(reply),))
        assert d.inspect(run) == before
        with refused("wrong_delivery"):
            d.reconnect(Receipt(ticket=turn, identity="another-turn"))
        current = d.reconnect(receipt(turn))
        assert current.epoch == d.epoch and current.connection != reply.connection
        with refused("stale_executor"):
            d.receive(receipt(reply))
        assert d.request(decide(card))["code"] == "already_decided"
        question = Question(ticket=current, rpc=1, item="file", operation="read_fixture")
        new = d.question(question)
        d.reconcile(reply, (receipt(reply),))
        assert d.inspect(run)["challenge"] == new and new["id"] != card["id"]
        assert [t.operation for t in lab.calls] == ["thread", "turn", "reply"]


@pytest.mark.parametrize("reason", ["cancel", "revoked", "expired", "gap", "exit"])
def test_reply_proof_preserves_fences_and_unrelated_holds(lab, reason):
    turn, reply, _, grant = unconfirmed_reply(lab)
    lab.desk.close()
    with lab.open(grants=set() if reason == "revoked" else {grant}) as d:
        if reason == "cancel":
            cancel(d, turn.run)
        elif reason == "expired":
            lab.now = d.inspect(turn.run)["expires"]
        elif reason in ("gap", "exit"):
            observe(d, turn, reason, reconcile=True)
        d.reconcile(reply, (receipt(reply),))
        state = d.inspect(turn.run)
        assert state["hold"] == ("revoke" if reason in ("revoked", "expired") else reason)
        assert state["challenge"] is None and state["effects"][2]["state"] == "received"
        assert d.reconcile(turn, (receipt(turn),)) is None
        with refused("closed"):
            d.reconnect(receipt(turn))
        assert [t.operation for t in lab.calls] == ["thread", "turn", "reply"] + (
            ["stop"] if state["cancel_requested"] else [])


def test_disconnect_cannot_skip_unresolved_reply(lab):
    turn, reply, _, _ = unconfirmed_reply(lab)
    d = lab.desk
    observe(d, turn, "disconnected")
    with refused("closed"):
        d.reconnect(receipt(turn))
    d.reconcile(reply, (receipt(reply),))
    assert d.inspect(turn.run)["hold"] == "disconnected"
    assert d.reconnect(receipt(turn)).connection != turn.connection
    assert len(lab.calls) == 3


def test_last_outstanding_reply_controls_reconnect(lab):
    turn, first, _, grant = unconfirmed_reply(lab)
    d = lab.desk
    d.receive(receipt(first))
    card = d.question(Question(ticket=turn, rpc=2, item="file", operation="read_fixture"))
    d.request(decide(card, False))
    second = send(d, turn.run)
    # Model a pre-fix desk that reconnected despite a still uncertain reply.
    d._do(lambda db: db.execute("""UPDATE run_effects SET state='submission_uncertain',receipt=NULL
                                  WHERE id=?""", (first.effect,)))
    d.close()
    with lab.open(grants={grant}) as fresh:
        fresh.reconcile(second, (receipt(second),))
        assert fresh.inspect(turn.run)["hold"] == "submission_uncertain"
        with refused("closed"):
            fresh.reconnect(receipt(turn))
        fresh.reconcile(first, (receipt(first),))
        assert fresh.reconnect(receipt(turn)).epoch == fresh.epoch
        assert len(lab.calls) == 4


@pytest.mark.parametrize("reason", ["policy", "expired", "cancel"])
def test_recheck_authority_between_reply_and_turn_proofs(lab, reason):
    turn, reply, _, grant = unconfirmed_reply(lab)
    lab.desk.close()
    with lab.open(grants={grant}) as d:
        d.reconcile(reply, (receipt(reply),))
        if reason == "policy":
            d._do(lambda db: db.execute("UPDATE runs SET policy_version=2 WHERE id=?", (turn.run,)))
        elif reason == "expired":
            lab.now = d.inspect(turn.run)["expires"]
        else:
            cancel(d, turn.run)
        with refused({"policy": "revoked", "expired": "expired", "cancel": "closed"}[reason]):
            d.reconnect(receipt(turn))
        assert d.inspect(turn.run)["phase"] != "working"
        assert [t.operation for t in lab.calls].count("reply") == 1


def review_request(d, run):
    return ReviewAgain(request=token(), run=run, project=1, version=d.inspect(run)["version"])


def settled_review_card(lab, cents=10):
    d = lab.desk
    run = start(d, role="reviewer", transport="opaque")
    d._do(lambda db: db.execute("UPDATE runs SET corrections=2 WHERE id=?", (run,)))
    ticket = send(d, run)
    for kind in ("incomplete", "exit", "writers_gone"):
        observe(d, ticket, kind, "fake-launch")
    issued = review_request(d, run)
    old = d.request(issued)["challenge"]
    with refused("conflict"):
        d.request(review_request(d, run))
    observe(d, ticket, "settle", "fake-launch", cents=cents)
    return ticket, issued, old


def test_review_refresh_after_restart_is_explicit_and_one_use(lab):
    ticket, issued, old = settled_review_card(lab)
    run = ticket.run
    lab.desk.close()
    with lab.open() as d:
        assert d.request(issued)["challenge"] == old
        with refused("stale_version"):
            d.request(decide(old))
        request = review_request(d, run)
        card = d.request(request)["challenge"]
        observe(d, ticket, "settle", "fake-launch", cents=10, reconcile=True)
        assert d.request(request)["challenge"] == d.inspect(run)["challenge"] == card
        assert card["id"] != old["id"] and card["digest"] != old["digest"]
        assert card["scope"] == old["scope"] and d.inspect(run)["attempt"] == 1
        with refused("stale_version"):
            d.request(decide(old, False))
        with refused("conflict"):
            d.request(review_request(d, run))
        d.request(decide(card))
        assert d.request(decide(card))["code"] == "already_decided"
        state = d.inspect(run)
        assert state["corrections"] == 2 and state["attempt"] == 2
        assert {a["input_digest"] for a in state["attempts"]} == {old["scope"]}
        assert len(lab.calls) == 1 and pending(d, run)


@pytest.mark.parametrize("guard", ["cancel", "expired", "overrun", "budget", "decline"])
def test_review_refresh_keeps_consent_and_accounting_guards(lab, guard):
    ticket, _, _ = settled_review_card(lab, cents=76 if guard == "overrun" else 10)
    run, d = ticket.run, lab.desk
    if guard == "cancel":
        cancel(d, run)
    if guard == "expired":
        lab.now = d.inspect(run)["expires"]
    if guard in ("budget", "decline"):
        card = d.request(review_request(d, run))["challenge"]
        if guard == "budget":
            d.limits = Limits(per_run=84)
            before = d.inspect(run)
            with refused("budget_exceeded"):
                d.request(decide(card))
            assert d.inspect(run) == before
        else:
            d.request(decide(card, False))
            assert d.request(decide(card))["code"] == "already_decided"
    else:
        with refused({"overrun": "conflict", "expired": "expired", "cancel": "closed"}[guard]):
            d.request(review_request(d, run))
    state = d.inspect(run)
    assert state["attempt"] == len(state["effects"]) == len(lab.calls) == 1
    assert state["corrections"] == 2
    assert all(r["state"] == "settled" for r in state["reservations"] if r["kind"] == "money")
