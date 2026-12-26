"""C-05. Mutable delivery rows cannot settle an immutable dispatch."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from abel_core.desk_store import DeskError
from phase_c_lab import Pilot, WORKER, pilot, receiver  # noqa: F401
from test_runs import cancel, refused


def report(p):
    selection = p.packet_for(p.capture(recipients=(WORKER,)))
    _, mark = p.d.proposal(p.run, selection)
    return selection, mark, p.d.approve(p.run, selection, mark)


def shorter(selection):
    return selection.model_copy(update={"expires": selection.expires - 1})


def stored(p):
    return p.d._do(lambda db: db.execute("SELECT * FROM deliveries").fetchall())


@pytest.mark.parametrize("damage", ["none", "held", "reason", "epoch", "pending", "withdrawn",
                                    "uncertain", "receipt", "received"])
def test_c05_death_after_consumption(tmp_path, damage):
    p = Pilot(tmp_path)
    p.d.close()
    # The existing child captures and approves a report, consumes it, syncs the
    # independent counter and dies before the receipt transaction.
    result = subprocess.run([sys.executable, "-c",
                             "from pathlib import Path; import sys; from test_phase_c_recovery import child; "
                             "child(Path.cwd(), 'consumed', *sys.argv[1:])", p.run, p.grant, p.base],
                            cwd=p.home, env=dict(os.environ, PYTHONPATH=str(Path(__file__).parent)), timeout=15)
    assert result.returncode == 77
    counter = tmp_path / "counter"
    effect = counter.read_text()
    with sqlite3.connect(p.path / "desk.db") as db:
        row, = db.execute("SELECT id,state,epoch,receipt,fingerprint FROM deliveries").fetchall()
        assert row[:2] == (effect, "sending") and row[2] and row[3] is None
        history = db.execute("SELECT kind FROM run_events WHERE cause=? ORDER BY sequence", (effect,))
        assert history.fetchall() == [("decision",), ("dispatch",)]
        if damage in ("held", "pending", "withdrawn", "uncertain"):
            db.execute("UPDATE deliveries SET state=?", (damage,))
        elif damage == "reason":
            db.execute("UPDATE deliveries SET state='held',reason='git_busy'")
        elif damage == "epoch":
            db.execute("UPDATE deliveries SET epoch=epoch-1")
        elif damage == "receipt":
            db.execute("UPDATE deliveries SET receipt='{}'")
        elif damage == "received":
            from abel_core.run_delivery import Acknowledgement
            fake = Acknowledgement(effect=effect, packet=row[4], recipient=WORKER)
            db.execute("UPDATE deliveries SET state='received',receipt=?", (fake.model_dump_json(),))
        damaged = db.execute("SELECT * FROM deliveries").fetchall()

    with p.open(grants={p.grant}) as d:
        inv = d.inventory(p.run)
        item, = inv["artifacts"].values()
        selection = p.packet_for(item["manifest"])
        calls = []
        errors = []
        for change in (shorter(selection), selection.model_copy(update={"missing": ("baseline",)}),
                       p.packet_for(p.capture(recipients=(WORKER,)))):
            try:
                new = p.approve(change)
            except DeskError as exc:
                errors.append(exc.code)
            else:
                d.deliver(new, WORKER, receiver(WORKER, calls))
        assert not calls, f"Original consumed effect {effect} followed by {len(calls)} duplicate reads"
        assert errors == ["unresolved" if damage == "none" else "corrupt"] * 3
        assert counter.read_text() == effect
        projected, = inv["deliveries"]
        assert projected["id"] == effect
        if damage == "none":
            assert projected["state"] == "uncertain"
        else:
            assert projected["state"] == "corrupt"
            assert stored(p) == damaged
        with pytest.raises(DeskError):
            d.deliver(effect, WORKER, pytest.fail)
        with pytest.raises(DeskError):
            d.retry(effect, row[4])
        d.flush(p.run)
    with p.open(grants={p.grant}):
        if damage != "none":
            assert stored(p) == damaged
        with refused("unresolved" if damage == "none" else "corrupt"):
            p.approve(shorter(selection))


@pytest.mark.parametrize("damage", [
    "pending_held", "pending_withdrawn", "pending_reason", "held_pending", "held_reason",
    "withdrawn_pending", "withdrawn_reason", "received_epoch", "received_reason", "received_receipt",
    "received_missing", "uncertain_epoch", "uncertain_receipt", "uncertain_held",
])
def test_only_history_can_authorize_each_projection(pilot, damage):
    p = pilot
    selection, _, effect = report(p)
    original, change = damage.split("_")
    if original == "received":
        p.d.deliver(effect, WORKER, receiver(WORKER, []))
    elif original == "uncertain":
        with refused("submission_uncertain"):
            p.d.deliver(effect, WORKER, lambda *_: None)
    elif original == "held":
        with refused("unavailable"):
            p.d.deliver(effect, WORKER, None)
    elif original == "withdrawn":
        p.now = selection.expires
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == original

    def damage_row(db):
        if change == "epoch":
            db.execute("UPDATE deliveries SET epoch=epoch+1")
        elif change == "receipt":
            db.execute("UPDATE deliveries SET receipt='{'")
        elif change == "missing":
            db.execute("UPDATE deliveries SET receipt=NULL")
        elif change == "reason":
            db.execute("UPDATE deliveries SET reason='git_busy'")
        else:
            db.execute("UPDATE deliveries SET state=?,reason=NULL", (change,))
    p.d._do(damage_row)
    broken = stored(p)
    p.restart()
    assert p.d.inventory(p.run)["deliveries"] == [dict(id=effect, state="corrupt")]
    with refused("corrupt"):
        p.approve(p.packet_for(p.capture(recipients=(WORKER,))))
    assert stored(p) == broken


@pytest.mark.parametrize("action", ["expire", "revoke", "invalidate", "send"])
def test_no_transition_repairs_a_contradictory_row(pilot, action):
    p = pilot
    selection, _, effect = report(p)
    p.d.deliver(effect, WORKER, receiver(WORKER, []))
    p.d._do(lambda db: db.execute("UPDATE deliveries SET state='pending',epoch=NULL,receipt=NULL"))
    damaged = stored(p)
    if action == "expire":
        p.now = selection.expires
    elif action == "revoke":
        cancel(p.d, p.run)
    elif action == "invalidate":
        (p.d._vault(p.run).path / selection.items[0].artifact).write_bytes(b"damaged")
    else:
        with pytest.raises(DeskError):
            p.d.deliver(effect, WORKER, pytest.fail)
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "corrupt"
    assert stored(p) == damaged


def test_result_cannot_overwrite_a_damaged_sending_row(pilot):
    p = pilot
    _, _, effect = report(p)
    writes = []

    def consume(*args):
        reply = receiver(WORKER, [])(*args)
        p.d._do(lambda db: db.execute("UPDATE deliveries SET receipt='contradiction'"))
        writes.extend(stored(p))
        return reply

    with refused("corrupt"):
        p.d.deliver(effect, WORKER, consume)
    p.restart()
    assert stored(p) == writes
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "corrupt"


@pytest.mark.parametrize("damage", ["none", "reason", "epoch", "reset"])
def test_only_matching_before_channel_failure_can_hold_after_dispatch(pilot, damage):
    p = pilot
    selection, mark, effect = report(p)
    lock = p.own / "index.lock"

    def block(stage):
        if stage == "dispatch_audited":
            lock.touch()

    p.d.checkpoint = block
    with refused("git_busy"):
        p.d.deliver(effect, WORKER, pytest.fail)
    lock.rename(p.home / "retained-lock")
    if damage == "reason":
        p.d._do(lambda db: db.execute("UPDATE deliveries SET reason='other'"))
    elif damage == "epoch":
        p.d._do(lambda db: db.execute("UPDATE deliveries SET epoch=epoch+1"))
    elif damage == "reset":
        p.d._do(lambda db: db.execute("UPDATE deliveries SET state='sending',reason=NULL"))
    before = stored(p)
    p.restart()
    row, = p.d.inventory(p.run)["deliveries"]
    assert stored(p) == before
    with pytest.raises(DeskError):
        p.d.retry(effect, mark)
    if damage == "none":
        assert row["state"] == "held" and row["reason"] == "git_busy" and row["epoch"]
        assert p.approve(selection) == effect
        fresh = p.approve(shorter(selection))
        calls = []
        p.d.deliver(fresh, WORKER, receiver(WORKER, calls))
        assert len(calls) == 1
    else:
        assert row["state"] == "corrupt"
        with refused("corrupt"):
            p.approve(shorter(selection))


@pytest.mark.parametrize("damage", [False, True])
def test_retry_decisions_supersede_only_the_last_unsent_hold(pilot, damage):
    p = pilot
    selection, mark, effect = report(p)
    for i in range(2):
        lock = p.own / "index.lock"
        lock.touch()
        with refused("git_busy"):
            p.d.deliver(effect, WORKER, pytest.fail)
        lock.rename(p.home / f"retained-lock-{i}")
        p.restart()
        assert p.d.retry(effect, mark) == effect
    if damage:
        p.d._do(lambda db: db.execute("UPDATE deliveries SET state='held',reason='git_busy'"))
        p.restart()
        with refused("corrupt"):
            p.approve(shorter(selection))
        return
    p.restart()
    calls = []
    p.d.deliver(effect, WORKER, receiver(WORKER, calls))
    assert len(calls) == 1
    events = [e for e in p.d.inspect(p.run)["events"] if e["cause"] == effect]
    assert [e["kind"] for e in events] == [
        "decision", "outcome", "decision", "outcome", "decision", "dispatch", "outcome"]
    assert json.loads(events[-1]["metadata"])["delivery"] == "received"
