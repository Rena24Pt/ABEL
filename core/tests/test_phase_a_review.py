"""Independent synthetic Phase A regression probes for ABEL.

Place beside test_runs.py in a disposable candidate checkout. From core run
python -m pytest -q tests/test_phase_a_review.py with the project's environment.
All five fail on the original review snapshot. These are behavioural expectations.
For a different explicit stop recovery API, adapt the retry test accordingly.
"""
from test_runs import lab, start, send, receipt, observe, token, decide, cancel, Cancel, ReviewAgain, AuditError, Question
import pytest


def test_exit_then_late_turn(lab):
    d = lab.desk
    r = start(d)
    send(d, r)
    lab.delay.add('turn')
    t = send(d, r)
    cancel(d, r)
    observe(d, t, 'exit', 'fake-thread')
    lab.now += 200
    d.receive(receipt(t))
    assert [c.turn for c in lab.calls if c.operation == 'stop'] == ['fake-turn']


def test_cost_arrives_after_review_approval(lab):
    d = lab.desk
    r = start(d, role='reviewer', transport='opaque')
    t = send(d, r)
    for k in ('incomplete', 'exit', 'writers_gone'):
        observe(d, t, k, 'fake-launch')
    card = d.request(ReviewAgain(request=token(), run=r, project=1, version=d.inspect(r)['version']))['challenge']
    d.request(decide(card))
    observe(d, t, 'settle', 'fake-launch', reconcile=True, cents=10)
    send(d, r)
    assert len(lab.calls) == 2


def test_rejoin_reconciled_turn(lab):
    d = lab.desk
    r = start(d)
    send(d, r)
    lab.delay.add('turn')
    t = send(d, r)
    grant = d.inspect(r)['grant_digest']
    d.close()
    with lab.open(grants=frozenset([grant])) as fresh:
        replacement = fresh.reconcile(t, (receipt(t),))
        if replacement is None:
            replacement = fresh.reconnect(receipt(t))
        fresh.question(Question(ticket=replacement, rpc=1, item='sample', operation='read_fixture'))


def test_cancel_after_audit_retry(lab, monkeypatch):
    d = lab.desk
    r = start(d)
    send(d, r)
    send(d, r)
    c = Cancel(project=1, request=token(), run=r, action='cancel', version=d.inspect(r)['version'])

    def fail(*a, **kw):
        raise AuditError('full')
    with monkeypatch.context() as m:
        m.setattr(d.audit, 'log', fail)
        with pytest.raises(AuditError):
            d.request(c)
    d.flush(r)
    d.request(c)
    assert [c.operation for c in lab.calls] == ['thread', 'turn', 'stop']


def test_existing_invalid_record(lab):
    d = lab.desk
    r = start(d)
    with d.audit.path.open('a') as out:
        out.write('{}\n')
    with pytest.raises(AuditError):
        send(d, r)
    assert not lab.calls
