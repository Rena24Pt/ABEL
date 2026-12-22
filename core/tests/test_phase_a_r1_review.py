"""Run alongside test_runs.py using the same synthetic lab."""
from test_runs import (lab, start, send, receipt, observe, token, decide, refused,
                       ReviewAgain, Question)


def test_confirmed_reply_after_takeover_allows_turn_observation(lab):
    d = lab.desk
    run = start(d)
    send(d, run)
    turn = send(d, run)
    grant = d.inspect(run)["grant_digest"]
    card = d.question(Question(ticket=turn, rpc=1, item="file", operation="read_fixture"))
    d.request(decide(card))
    lab.delay.add("reply")
    reply = send(d, run)
    d.close()
    with lab.open(grants=frozenset([grant])) as fresh:
        fresh.reconcile(reply, (receipt(reply),))
        state = fresh.inspect(run)
        assert all(e["state"] == "received" for e in state["effects"])
        current = fresh.reconcile(turn, (receipt(turn),))
        if current is None:
            current = fresh.reconnect(receipt(turn))
        assert current.epoch == fresh.epoch and current.connection != turn.connection
        assert [c.operation for c in lab.calls] == ["thread", "turn", "reply"]
        observe(fresh, current, "completed")


def test_settlement_while_review_card_is_open(lab):
    d = lab.desk
    run = start(d, role="reviewer", transport="opaque")
    ticket = send(d, run)
    for kind in ("incomplete", "exit", "writers_gone"):
        observe(d, ticket, kind, "fake-launch")
    def request_review():
        return d.request(ReviewAgain(request=token(), run=run, project=1,
                                     version=d.inspect(run)["version"]))["challenge"]
    old = request_review()
    observe(d, ticket, "settle", "fake-launch", cents=10)
    with refused("stale_version"):
        d.request(decide(old))
    state = d.inspect(run)
    card = state["challenge"]
    if not card or card["version"] != state["version"]:
        card = request_review()
    assert card["id"] != old["id"]
    assert len(lab.calls) == 1
    d.request(decide(card))
    send(d, run)
    assert len(lab.calls) == 2
