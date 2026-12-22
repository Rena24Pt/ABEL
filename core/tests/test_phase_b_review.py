"""Independent Phase B probes. Run alongside test_run_adapters.py in the synthetic desk."""
import pytest
from adapter_lab import adapter, peer
from test_runs import cancel, decide, observe, refused
from test_run_adapters import ask


@pytest.mark.parametrize("decision", [None, False, True])
@pytest.mark.parametrize("restart", [False, True])
def test_unanswered_permission_cannot_be_silently_completed(peer, decision, restart):
    lab = peer()
    t = lab.turn()
    lab.emit(t, 1, "executing")
    card = ask(lab, t, 2)
    if decision is not None:
        lab.d.request(decide(card, decision))
    if restart:
        grant = lab.d.inspect(t.run)["grant_digest"]
        lab.d.close()
        lab.open(grants={grant})
    else:
        lab.d.lost(t)
    current = lab.d.reconnect(lab.history[t.effect])
    assert len(lab.calls) == 2  # no permission reply was delivered
    result = lab.emit(current, 4, "item_ended", item="private_item", operation="read_fixture")
    if result.state != "unknown":
        lab.emit(current, 5, "completed")
    assert len(lab.calls) == 2
    lab.d.exited(current, lab.target(t), 0)
    observe(lab.d, current, "writers_gone", lab.target(t))
    assert lab.d.inspect(t.run)["phase"] != "collecting"


def test_settlement_id_does_not_refund_used_quota(peer):
    from abel_core.run_inputs import Observation
    lab = peer(adapter(quota=1))
    t = lab.turn()
    lab.emit(t, 1, "executing")
    lab.d.observe(Observation(ticket=t, event="never_sent", kind="settle",
                              cents=1, target=lab.target(t)))
    cancel(lab.d, t.run)
    with refused("quota_exhausted"):
        lab.start()
