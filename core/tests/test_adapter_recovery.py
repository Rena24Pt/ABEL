"""Additional orderings around interrupted permissions and synthetic quota release."""

import json

import pytest

from abel_core.run_inputs import Observation
from abel_core.run_resources import DAY
from adapter_lab import adapter, peer, wire
from test_run_adapters import ask
from test_runs import cancel, decide, observe, pending, refused, send


ITEM = dict(item="private_item", operation="read_fixture")


def reconnect(lab, ticket, *, restart=False):
    if restart:
        grant = lab.d.inspect(ticket.run)["grant_digest"]
        lab.d.close()
        lab.open(grants={grant})
    else:
        lab.d.lost(ticket)
    return lab.d.reconnect(lab.history[ticket.effect])


def finish(lab, ticket):
    lab.d.exited(ticket, lab.target(ticket), 0)
    observe(lab.d, ticket, "writers_gone", lab.target(ticket))
    return lab.d.inspect(ticket.run)


@pytest.mark.parametrize("yes", [True, False])
def test_only_the_fresh_delivered_decision_counts_after_repeated_loss(peer, yes):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    old = ask(lab, t, 2)
    second = reconnect(lab, t)
    with refused("stale_connection_epoch"):
        lab.d.request(decide(old))
    lab.d.request(decide(ask(lab, second, 3), not yes))
    unsent = pending(lab.d, t.run)
    fresh = reconnect(lab, second, restart=True)
    with refused("not_pending"):
        lab.d.dispatch(unsent)
    with refused("stale_executor"):
        lab.emit(t, 5, "item_ended", **ITEM)
    raw = wire(lab.packet(fresh, 5, "permission", rpc=1, **ITEM))
    assert lab.d.frame(fresh, raw).state == "permission_required"
    card = lab.d.inspect(t.run)["challenge"]
    assert lab.d.frame(fresh, raw).state == "duplicate"
    lab.d.request(decide(card, yes))
    reply = send(lab.d, t.run)
    assert reply.connection == fresh.connection and json.loads(reply.binding)["yes"] is yes
    lab.d.receive(lab.history[reply.effect])
    assert [c.operation for c in lab.calls] == ["thread", "turn", "reply"]
    lab.emit(fresh, 6, "item_ended", **ITEM)
    lab.emit(fresh, 7, "completed")
    state = finish(lab, fresh)
    assert state["attempts"][0]["outcome"] == ("completed" if yes else "failed")
    assert state["phase"] == ("collecting" if yes else "held")


@pytest.mark.parametrize("ask_again", [False, True])
def test_reconciled_delivery_proves_only_the_original_question(peer, ask_again):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    lab.d.request(decide(ask(lab, t, 2)))
    lab.delay.add("reply")
    reply = send(lab.d, t.run)
    lab.d.lost(t)
    lab.d.reconcile(reply, (lab.history[reply.effect],))
    current = lab.d.reconnect(lab.history[t.effect])
    if ask_again:
        ask(lab, current, 3)  # same item and RPC, new connection
        current = reconnect(lab, current)
        assert lab.emit(current, 5, "item_ended", **ITEM).state == "unknown"
        assert finish(lab, current)["hold"] == "gap"
    else:
        lab.emit(current, 4, "item_ended", **ITEM)
        lab.emit(current, 5, "completed")
        assert finish(lab, current)["phase"] == "collecting"
    assert len(lab.calls) == 3


def test_a_delivered_answer_for_another_item_cannot_clear_the_first(peer):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    ask(lab, t, 2)
    current = reconnect(lab, t)
    other = dict(ITEM, item="second")
    lab.emit(current, 4, "item_started", **other)
    lab.emit(current, 5, "permission", rpc=1, **other)
    lab.d.request(decide(lab.d.inspect(t.run)["challenge"]))
    send(lab.d, t.run)
    assert lab.emit(current, 6, "item_ended", **other).state == "execution_observed"
    assert lab.emit(current, 7, "item_ended", **ITEM).state == "unknown"
    state = finish(lab, current)
    assert state["phase"] == "held" and "unresolved_permission" in str(state["events"])


@pytest.mark.parametrize("terminal", ["interrupted", "failed"])
@pytest.mark.parametrize("cancelled", [False, True])
def test_unanswered_question_preserves_negative_terminal_evidence(peer, terminal, cancelled):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    ask(lab, t, 2)
    current = reconnect(lab, t, restart=True)
    if cancelled:
        cancel(lab.d, t.run)
    raw = wire(lab.packet(current, 4, terminal))
    assert lab.d.frame(current, raw).manual
    assert lab.d.frame(current, raw).state == "duplicate"
    assert lab.emit(current, 5, "completed").state == "unknown"
    state = finish(lab, current)
    assert state["attempts"][0]["outcome"] == terminal
    assert state["phase"] == ("cancelled" if cancelled else "held")
    assert [c.operation for c in lab.calls[2:]] == (["stop"] if cancelled else [])


def test_exit_and_history_cannot_bypass_an_unanswered_question(peer):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    ask(lab, t, 2)
    lab.d.exited(t, lab.target(t), 0)
    assert lab.d.terminal_history(t, wire(lab.packet(t, 4, "completed"))).state == "unknown"
    observe(lab.d, t, "writers_gone", lab.target(t))
    assert lab.d.inspect(t.run)["hold"] == "gap"


def reservations(lab, run, kind):
    return [r for r in lab.d.inspect(run)["reservations"] if r["kind"] == kind]


def quota(lab, run):
    unit, = reservations(lab, run, "quota")
    return unit["state"]


@pytest.mark.parametrize("restart", [False, True])
def test_cancel_before_any_dispatch_returns_all_reservations(peer, restart):
    lab = peer(adapter(quota=1))
    run = lab.start(checkout="one")
    if restart:
        lab.d.close()
        lab.open()  # grant revoked
    else:
        cancel(lab.d, run)
    assert not lab.calls
    assert quota(lab, run) == "released"
    assert all(r["charged"] == 0 for r in reservations(lab, run, "money"))
    lab.start(checkout="one")


@pytest.mark.parametrize("event", ["never_sent", "released", "0", "Ab_7-" * 12 + "end1"])
@pytest.mark.parametrize("before", [False, True])
def test_settlement_identifiers_and_order_are_independent_of_quota(peer, event, before):
    lab = peer(adapter(quota=1))
    t = lab.turn()
    charge = Observation(ticket=t, event=event, kind="settle", cents=0, target=lab.target(t))
    if before:
        lab.d.observe(charge)
    cancel(lab.d, t.run)
    lab.d.observe(charge)
    state = lab.d.inspect(t.run)
    lab.d.observe(charge)
    assert lab.d.inspect(t.run) == state
    assert all(r["charged"] == 0 and r["proof"] == event for r in reservations(lab, t.run, "money"))
    assert quota(lab, t.run) == "reserved"
    assert reservations(lab, t.run, "slot")[0]["state"] == "reserved"
    lab.emit(t, 1, "interrupted")
    assert finish(lab, t)["phase"] == "cancelled"
    for kind in ("slot", "checkout"):
        assert reservations(lab, t.run, kind)[0]["state"] == "released"
    with refused("quota_exhausted"):
        lab.start()


@pytest.mark.parametrize("operation", ["thread", "turn", "stop"])
def test_restart_during_cancellation_keeps_uncertain_dispatch_charged(peer, operation):
    lab = peer(adapter(quota=1))
    lab.delay.add(operation)
    run = lab.start()
    send(lab.d, run)
    if operation != "thread":
        t = send(lab.d, run)
        target = t.thread if operation == "turn" else lab.target(t)
        lab.d.observe(Observation(ticket=t, target=target, kind="settle", event="never_sent", cents=1))
    cancel(lab.d, run)
    calls = list(lab.calls)
    lab.d.close()
    lab.open()
    assert lab.calls == calls
    assert lab.d.inspect(run)["effects"][-1]["state"] == "submission_uncertain"
    assert quota(lab, run) == "reserved"
    with refused("quota_exhausted"):
        lab.start()


def test_consumed_quota_outlasts_midnight_until_its_own_reset(peer):
    reset = 2 * DAY + 100
    lab = peer(adapter(quota=1, reset=reset))
    run = lab.start()
    send(lab.d, run)  # Only the thread crossed the send boundary.
    cancel(lab.d, run)
    lab.now = reset - 1
    with refused("quota_exhausted"):
        lab.start()
    lab.now = reset
    with refused("quota_unknown"):
        lab.start()
    lab.d.close()
    lab.routes = (adapter(quota=1, reset=reset + DAY),)
    lab.open()
    lab.start()
    assert quota(lab, run) == "reserved"  # historical window kept intact
    with refused("quota_exhausted"):
        lab.start(maximum=1)
