"""Failure injection against disposable desks. No provider, real account or terminal."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from abel_core.desk_store import DeskError
from abel_core.run_evidence import CONSUMERS, MANUAL
from abel_core.run_resources import DAY
from adapter_lab import adapter, peer, wire
from test_runs import cancel, decide, observe, pending, refused, send, token


def test_receipt_is_not_execution_or_task_completion(peer):
    lab = peer()
    t = lab.turn()
    d = lab.d
    snapshot = d.inspect(t.run)
    assert snapshot["effects"][-1]["state"] == "received"
    assert snapshot["attempts"][0]["outcome"] is None
    d.receive(lab.history[t.effect])
    assert snapshot == d.inspect(t.run)
    assert lab.emit(t, 1, "executing").state == "execution_observed"
    assert lab.emit(t, 2, "completed").state == "turn_ended"
    assert d.inspect(t.run)["hold"] == "awaiting_exit"
    observe(d, t, "exit", lab.target(t))
    assert d.inspect(t.run)["phase"] == "held"
    observe(d, t, "writers_gone", lab.target(t))
    assert d.inspect(t.run)["phase"] == "collecting"
    assert [c.operation for c in lab.calls] == ["thread", "turn"]


@pytest.mark.parametrize("field", ["run", "attempt", "launch", "connection", "epoch", "effect", "thread",
                                   "operation", "turn", "request"])
def test_unrelated_frames_never_consume_a_sequence(peer, field):
    lab = peer()
    t = lab.turn()
    before = lab.d.inspect(t.run)
    packet = lab.packet(t, 1, "executing")
    fields = packet if field in ("turn", "request") else packet["ticket"]
    fields[field] = {"epoch": 2, "attempt": 2, "operation": "reply"}.get(field, "helper")
    with refused("wrong_delivery"):
        lab.d.frame(t, wire(packet))
    assert before == lab.d.inspect(t.run)
    assert lab.emit(t, 1, "executing").state == "execution_observed"


@pytest.mark.parametrize("bad", [b"", b"{}\n", b"[]\n", b"\xff\n", b'{"a":1,"a":2}\n',
                                 b"x" * 8193, b"{}\n{}\n", b'{"yes":true}\n'])
def test_bad_stream_blocks_without_recording_bytes(peer, bad):
    lab = peer()
    t = lab.turn()
    assert lab.d.frame(t, bad).manual == MANUAL
    assert lab.d.inspect(t.run)["hold"] == "gap"
    with refused("inspection_required"):
        lab.emit(t, 1, "executing")
    assert len(lab.calls) == 2


@pytest.mark.parametrize("failure", ["early", "gap", "duplicate_id", "late", "malformed", "rerouted"])
def test_conflicting_sequence_fails_closed_even_after_exit(peer, failure):
    lab = peer()
    t = lab.turn()
    packet = lab.packet(t, 1, "executing")
    if failure != "early":
        assert lab.d.frame(t, wire(packet)).state == "execution_observed"
    if failure == "early":
        result = lab.emit(t, 1, "completed")
    elif failure == "gap":
        result = lab.emit(t, 3, "completed")
    elif failure == "duplicate_id":
        result = lab.d.frame(t, wire(lab.packet(t, 2, "completed") | {"event": packet["event"]}))
    elif failure == "late":
        lab.emit(t, 2, "completed")
        result = lab.emit(t, 3, "failed")
    elif failure == "malformed":
        result = lab.d.frame(t, wire(packet).replace(b'"sequence": 1', b'"sequence": 1, "sequence": 1'))
    else:
        result = lab.emit(t, 2, "rerouted")
    assert result.state == "unknown"
    for kind in ("exit", "writers_gone"):
        observe(lab.d, t, kind, lab.target(t))
    assert lab.d.inspect(t.run)["hold"] == "gap"


@pytest.mark.parametrize("key", ["provider", "account", "model", "effort", "version"])
def test_requested_and_reported_routes_stay_separate(peer, key):
    lab = peer()
    lab.delay.add("turn")
    t = lab.turn()
    receipt = lab.history[t.effect]
    bad = receipt.reported.model_copy(update={key: "private_other"})
    lab.d.receive(receipt.model_copy(update={"reported": bad}))
    snapshot = lab.d.inspect(t.run)
    assert snapshot["hold"] == "gap" and not snapshot["attempts"][0]["turn"]
    assert snapshot["effects"][-1]["state"] == "submission_uncertain"
    assert "private_other" in str(snapshot["events"]) and "private_other" not in snapshot["scope"]
    assert "private_" not in lab.d.audit.path.read_text()


def test_conflicting_delivery_cannot_replace_the_proven_turn(peer):
    lab = peer()
    t = lab.turn()
    r = lab.history[t.effect]
    with refused("wrong_delivery"):
        lab.d.receive(r.model_copy(update={"request": "another"}))
    lab.d.receive(r.model_copy(update={"identity": "different"}))
    state = lab.d.inspect(t.run)
    assert state["hold"] == "gap" and state["attempts"][0]["turn"] == r.identity


@pytest.mark.parametrize(("changes", "code"), [
    ({"valid_until": DAY}, "account_expired"), ({"quota": None}, "quota_unknown"),
    ({"reset": DAY}, "quota_unknown"), ({"quota": 0}, "quota_exhausted"),
    ({"included_only": False}, "quota_unknown"),
])
def test_preflight_holds_without_substituting_a_provider(peer, changes, code):
    lab = peer(adapter(**changes))
    choice = lab.choice()
    with refused(code):
        lab.d.request(choice)
    assert not lab.d.inspect(choice.run)["reservations"] and not lab.calls


def test_recheck_before_each_effect_and_after_takeover(peer):
    lab = peer(adapter(valid_until=DAY + 200))
    r = lab.start()
    send(lab.d, r)
    lab.now += 101
    with refused("account_expired"):
        send(lab.d, r)
    grant = lab.d.inspect(r)["grant_digest"]
    lab.d.close()
    route = adapter()
    lab.routes = (route.model_copy(update={"profile": route.profile.model_copy(update={"model": "other"})}),)
    with refused("profile_changed"):
        send(lab.open(grants={grant}), r)
    assert len(lab.calls) == 1


def test_distinct_roles_one_profile_each_and_no_inferred_capabilities(peer):
    with refused("ambiguous_role"):
        peer(adapter(), adapter())
    for role in ("investigation", "advisor"):
        route = adapter(role=role)
        route.require("history")
        with refused("unsupported"):
            route.require("reply")
    for capability in ("history", "interrupt", "reply", "resume"):
        with pytest.raises(DeskError, match="Inspect the exact session"):
            adapter("headless").require(capability)
    route = adapter()
    bad = route.model_copy(update={"profile": route.profile.model_copy(update={"version": "untested"})})
    with refused("unsupported"):
        peer(bad).start()


def ask(lab, t, seq):
    if seq == 2:
        lab.emit(t, seq, "item_started", item="private_item", operation="read_fixture")
    seq += 1
    assert lab.emit(t, seq, "permission", rpc=1, item="private_item",
                    operation="read_fixture").state == "permission_required"
    return lab.d.inspect(t.run)["challenge"]


def test_a_provider_cannot_answer_a_question_or_reuse_an_old_yes(peer):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    old = ask(lab, t, 2)
    assert len(lab.calls) == 2
    lab.d.request(decide(old))
    reply = pending(lab.d, t.run)
    observe(lab.d, t, "disconnected", lab.target(t))
    fresh = lab.d.reconnect(lab.history[t.effect])
    with refused("not_pending"):
        lab.d.dispatch(reply)
    with refused("stale_connection_epoch"):
        lab.emit(t, 4, "completed")
    card = ask(lab, fresh, 3)
    assert card["id"] != old["id"] and card["binding"]["connection"] == fresh.connection
    lab.d.request(decide(card, False))
    no = send(lab.d, t.run)
    assert not json.loads(no.binding)["yes"]
    lab.emit(fresh, 5, "item_ended", item="private_item", operation="read_fixture")
    assert lab.emit(fresh, 6, "completed").manual
    assert lab.d.inspect(t.run)["attempts"][0]["outcome"] == "failed"
    assert "private_item" not in lab.d.audit.path.read_text()


def test_interrupted_permission_invalidates_owner_card(peer):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    old = ask(lab, t, 2)
    assert lab.emit(t, 4, "interrupted").state == "interrupted"
    with refused("stale_version"):
        lab.d.request(decide(old))
    assert len(lab.calls) == 2 and not lab.d.inspect(t.run)["challenge"]


def test_restart_during_delivery_requires_one_exact_match_and_fresh_authority(peer):
    lab = peer()
    lab.delay.add("turn")
    t = lab.turn()
    grant = lab.d.inspect(t.run)["grant_digest"]
    lab.d.close()
    d = lab.open(grants={grant})
    assert d.inspect(t.run)["hold"] == "submission_uncertain"
    receipt = lab.history[t.effect]
    for history in ((), (receipt, receipt), (lab.history[lab.calls[0].effect],)):
        with refused("submission_uncertain"):
            d.reconcile(t, history)
    with refused("not_pending"):
        d.dispatch(t.effect)
    current = d.reconcile(t, (receipt,))
    assert current.connection != t.connection and current.epoch == d.epoch
    with refused("stale_executor"):
        lab.emit(t, 1, "executing")
    lab.emit(current, 1, "executing")
    ask(lab, current, 2)
    assert len(lab.calls) == 2


def test_cancellation_between_call_and_receipt_targets_the_late_turn_once(peer):
    lab = peer()
    lab.delay.add("turn")
    t = lab.turn()
    cancel(lab.d, t.run)
    observe(lab.d, t, "exit", t.thread)
    lab.now += 200
    lab.d.receive(lab.history[t.effect])
    lab.d.receive(lab.history[t.effect])
    assert [c.turn for c in lab.calls if c.operation == "stop"] == [lab.target(t)]
    assert lab.d.inspect(t.run)["phase"] == "cancelling"
    lab.emit(t, 1, "interrupted")
    assert lab.d.inspect(t.run)["phase"] == "cancelling"
    observe(lab.d, t, "writers_gone", lab.target(t))
    assert lab.d.inspect(t.run)["phase"] == "cancelled"


def race(first, second):
    ready = threading.Barrier(2)

    def try_it(call):
        ready.wait(5)
        try:
            call()
            return "ok"
        except DeskError as exc:
            return exc.code

    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(try_it, (first, second)))


@pytest.mark.parametrize("reopen", [True, False])
def test_three_slots_are_shared_by_competing_manual_and_managed_starts(peer, reopen):
    lab = peer()
    d = lab.d
    manual = [d.add_agent(1, "fake", str(i), f"/m{i}") for i in range(2)]
    other = d.add_agent(1, "fake", "third", "/m3")
    d.ended(other.name, 0)
    choice = lab.choice()
    start = (lambda: d.again(other.name)) if reopen else (lambda: d.add_agent(1, "fake", "new", "/new"))
    result = race(start, lambda: d.request(choice))
    assert sorted(result) == ["full", "ok"]
    assert all(d.terminal(row.name) == row for row in manual)
    assert bool(d.inspect(choice.run)["attempt"]) == (result[1] == "ok")
    with refused("full"):
        d.room("agent")
    assert not lab.calls


@pytest.mark.parametrize("denial", ["soft_denied", "write_declined"])
def test_headless_denial_survives_completed_and_exit_zero(peer, denial):
    lab = peer(adapter("headless"))
    t = lab.turn()
    lab.emit(t, 1, "executing")
    item = dict(item="write", operation="write_fixture")
    lab.emit(t, 2, "item_started", **item)
    assert lab.emit(t, 3, denial, **item).state == "permission_declined"
    assert lab.emit(t, 4, "completed").manual
    assert lab.d.exited(t, lab.target(t), 0).manual
    observe(lab.d, t, "writers_gone", lab.target(t))
    state = lab.d.inspect(t.run)
    assert state["attempts"][0]["outcome"] == "failed" and state["phase"] == "held"


def test_headless_lost_stdout_preserves_partial_and_requires_new_consent(peer):
    from abel_core.run_inputs import ReviewAgain

    lab = peer(adapter("headless"))
    t = lab.turn()
    lab.emit(t, 1, "executing")
    assert lab.d.lost(t, '{"private_partial":').manual
    assert lab.d.inspect(t.run)["hold"] == "awaiting_exit"
    lab.d.exited(t, lab.target(t), 1)
    observe(lab.d, t, "writers_gone", lab.target(t))
    s = lab.d.inspect(t.run)
    assert "private_partial" in str(s["events"]) and "private_partial" not in lab.d.audit.path.read_text()
    assert s["hold"] == "fresh_review" and not s["corrections"]
    card = lab.d.request(ReviewAgain(request=token(), project=1, run=t.run, version=s["version"]))["challenge"]
    assert len(lab.calls) == 2
    lab.d.request(decide(card))
    observe(lab.d, t, "settle", lab.target(t), cents=10, reconcile=True)
    thread = send(lab.d, t.run)
    assert thread.attempt == 2 and thread.launch != t.launch and not thread.binding


def test_lost_stdout_before_receipt_keeps_accounting_and_never_resends(peer):
    lab = peer(adapter("terminal"))
    lab.delay.add("launch")
    t = send(lab.d, lab.start())
    assert lab.d.lost(t).state == "unknown"
    assert lab.d.inspect(t.run)["hold"] == "submission_uncertain"
    with refused("unsupported"):
        lab.d.reconcile(t, (lab.history[t.effect],))
    with refused("not_pending"):
        lab.d.dispatch(t.effect)
    assert len(lab.calls) == 1


def test_usage_is_cumulative_across_retries_and_reconnection(peer):
    lab = peer()
    t = lab.turn(maximum=150)
    lab.emit(t, 1, "executing")
    raw = wire(lab.packet(t, 2, "usage", inputs=10, outputs=4))
    assert lab.d.frame(t, raw).state == "usage"
    before = lab.d.inspect(t.run)
    assert lab.d.frame(t, raw).state == "duplicate"
    assert before == lab.d.inspect(t.run)
    assert lab.emit(t, 3, "retry").state == "retry"
    lab.d.lost(t)
    fresh = lab.d.reconnect(lab.history[t.effect])
    lab.emit(fresh, 4, "usage", inputs=10, outputs=4)
    lab.emit(fresh, 5, "usage", inputs=17, outputs=7)
    s = lab.d.inspect(t.run)
    fields = [json.loads(e["metadata"]) for e in s["events"]]
    assert [f["delta"] for f in fields if "delta" in f] == [[10, 4], [0, 0], [7, 3]]
    assert len(lab.calls) == 2 and s["attempt"] == 1 and not s["corrections"]
    assert all(r["charged"] is None for r in s["reservations"])
    assert lab.emit(fresh, 6, "usage", inputs=16, outputs=9).state == "unknown"
    assert lab.d.inspect(t.run)["hold"] == "gap"


@pytest.mark.parametrize("consumer", sorted(CONSUMERS - {"run"}))
def test_cutover_requires_exclusive_coverage_and_serialises_each_consumer(peer, consumer):
    lab = peer(adapter(), adapter(role="cloud"))
    paid = lab.choice(index=1, consumer=consumer)
    managed = lab.choice(maximum=150)
    proof = lab.d.cutover
    for changes in ({"joined": CONSUMERS - {consumer}}, {"legacy_stopped": False},
                    {"boundary": DAY + 1}, {"boundary": 2*DAY}, {"outstanding": 1}):
        lab.d.cutover = proof.model_copy(update=changes)
        with refused("cutover_pending"):
            lab.d.request(managed)
    assert not lab.d.inspect(managed.run)["reservations"]
    lab.d.cutover = proof
    result = race(lambda: lab.d.request(managed), lambda: lab.d.request(paid))
    assert sorted(result) == ["budget_exceeded", "ok"]
    assert not lab.d.inspect((managed, paid)[result.index("budget_exceeded")].run)["attempts"]
    assert not lab.calls


def test_concurrent_quota_reservations_release_only_a_never_sent_unit(peer):
    lab = peer(adapter(quota=1))
    choices = (lab.choice(), lab.choice())
    result = race(*(lambda c=c: lab.d.request(c) for c in choices))
    assert sorted(result) == ["ok", "quota_exhausted"]
    cancel(lab.d, choices[result.index("ok")].run)
    t = lab.turn()
    cancel(lab.d, t.run)
    with refused("quota_exhausted"):
        lab.start()


def test_unknown_exposure_crosses_midnight_and_late_charge_settles_once(peer):
    lab = peer(adapter(), adapter(role="cloud"))
    lab.delay.add("turn")
    t = lab.turn(maximum=150)
    lab.d.lost(t)
    cancel(lab.d, t.run, "abandon")
    lab.d.close()
    lab.now += DAY
    d = lab.open()
    with refused("budget_exceeded"):
        lab.start(index=1, consumer="teaching")
    assert d.inspect(t.run)["effects"][-1]["state"] == "submission_uncertain"
    event = observe(d, t, "settle", t.thread, cents=40, reconcile=True)
    before = d.inspect(t.run)
    d.observe(event, reconcile=True)
    observe(d, t, "settle", t.thread, cents=40, reconcile=True)
    assert before == d.inspect(t.run)
    with refused("conflict"):
        observe(d, t, "settle", t.thread, cents=39, reconcile=True)
    lab.start(index=1, consumer="teaching", maximum=160)
    with refused("budget_exceeded"):
        lab.start(maximum=1)
    assert len(lab.calls) == 2


@pytest.mark.parametrize("kind", ["permission", "item_ended", "completed"])
def test_open_item_cannot_be_completed_or_approved_by_another_item(peer, kind):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    lab.emit(t, 2, "item_started", item="one", operation="read_fixture")
    fields = {} if kind == "completed" else dict(item="two", operation="read_fixture")
    if kind == "permission":
        fields.update(rpc=1)
    assert lab.emit(t, 3, kind, **fields).state == "unknown"
    state = lab.d.inspect(t.run)
    assert not state["challenge"] and not state["attempts"][0]["outcome"]


def test_disconnected_reply_needs_reconciliation_before_any_new_question(peer):
    lab = peer()
    t = lab.turn()
    grant = lab.d.inspect(t.run)["grant_digest"]
    lab.emit(t, 1, "executing")
    lab.d.request(decide(ask(lab, t, 2)))
    lab.delay.add("reply")
    reply = send(lab.d, t.run)
    lab.d.close()
    d = lab.open(grants={grant})
    with refused("closed"):
        d.reconnect(lab.history[t.effect])
    d.reconcile(reply, (lab.history[reply.effect],))
    fresh = d.reconnect(lab.history[t.effect])
    assert fresh.epoch == d.epoch and fresh.connection != t.connection
    assert ask(lab, fresh, 3)["binding"]["connection"] == fresh.connection
    assert [c.operation for c in lab.calls] == ["thread", "turn", "reply"]


def test_headless_close_targets_only_the_local_process(peer):
    lab = peer(adapter("headless"))
    t = lab.turn()
    cancel(lab.d, t.run)
    assert json.loads(lab.calls[-1].binding)["target"] == "local"
    lab.d.exited(t, lab.target(t), 0)
    observe(lab.d, t, "writers_gone", lab.target(t))
    assert lab.d.inspect(t.run)["phase"] == "cancelling"


def test_expired_stop_stays_fenced_until_the_same_account_returns(peer):
    lab = peer(adapter(valid_until=DAY+200))
    t = lab.turn()
    lab.emit(t, 1, "executing")
    lab.now += 101
    lab.d.close()
    d = lab.open()
    state = d.inspect(t.run)
    assert state["phase"] == "cancelling" and state["effects"][-1]["state"] == "pending"
    assert "account_expired" in str(state["events"]) and len(lab.calls) == 2
    d.close()
    lab.routes = (adapter(),)
    d = lab.open()
    assert [c.turn for c in lab.calls if c.operation == "stop"] == [lab.target(t)]
    raw = wire(lab.packet(t, 2, "interrupted"))
    with refused("stale_executor"):
        d.frame(t, raw)
    with refused("wrong_delivery"):
        d.terminal_history(t, wire(lab.packet(t, 2, "retry")))
    assert d.terminal_history(t, raw).state == "interrupted"
    for kind in ("exit", "writers_gone"):
        observe(d, t, kind, lab.target(t), reconcile=True)
    assert d.inspect(t.run)["phase"] == "cancelled"


def test_lost_turn_connection_cannot_be_reused_after_matching_history(peer):
    lab = peer()
    lab.delay.add("turn")
    t = lab.turn()
    lab.d.lost(t)
    fresh = lab.d.reconcile(t, (lab.history[t.effect],))
    assert fresh.connection != t.connection
    with refused("stale_connection_epoch"):
        lab.emit(t, 1, "executing")
    lab.emit(fresh, 1, "executing")


def test_lost_headless_result_is_not_confirmation_of_cancellation(peer):
    lab = peer(adapter("headless"))
    t = lab.turn()
    cancel(lab.d, t.run)
    lab.d.lost(t)
    lab.d.exited(t, lab.target(t), 0)
    observe(lab.d, t, "writers_gone", lab.target(t))
    assert lab.d.inspect(t.run)["phase"] == "cancelling"


def test_repeated_cutover_cannot_reset_accounting(peer):
    lab = peer()
    lab.start(maximum=100)
    lab.now += DAY
    lab.d.close()
    lab.cutover = lab.cutover.model_copy(update={"boundary": 2*DAY})
    lab.open()
    with refused("cutover_changed"):
        lab.start(maximum=100)
