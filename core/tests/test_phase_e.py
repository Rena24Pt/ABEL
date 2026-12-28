"""Independent observations outside the pilot. Isolated cases always use D's real guest."""

import json
import sqlite3

import pytest

from abel_core import git_state, run_checks as checks, run_delivery, run_review, run_sandbox
from abel_core.audit import AuditError
from abel_core.desk_store import DeskError, DeskStore
from abel_core.run_inputs import Decide
from abel_core.run_snapshot import _layout
from abel_core.run_state import OWNER
from adapter_lab import Lab
from phase_c_lab import Pilot as C
from phase_d_lab import Offline
from phase_e_lab import LabE, answer
from test_phase_d_recovery import simulated_reply
from test_runs import refused, token


def git_bytes(p):
    return {str(f): f.read_bytes() for root in p.tops for f in (root.parent.parent / "private").rglob("*")
            if f.is_file()}


def hold(p, kind):
    view = p.api.view(p.run)
    assert view.decision == kind and view.actor == OWNER
    with refused("stale_preview"):
        p.api.decide(answer(p.api.show(p.run)).model_copy(update={"shown": "wrong"}))
    for _ in range(2):
        assert p.api.advance(p.run) == view.stage
        assert p.api.view(p.run) == view


@pytest.mark.parametrize("guest", ["simulated", "isolated"])
def test_both_policies(tmp_path, monkeypatch, guest):
    if guest == "simulated":
        monkeypatch.setattr(run_sandbox, "execute", simulated_reply)
    seen, labs, packets, inputs = [], [], [], []
    transfer, execute = run_delivery.transfer, run_sandbox.execute

    def channel(effect, recipient, packet, receive, access):
        def watch(key, mark, brief, take):
            def observe():
                wire = take()
                packets.append((recipient, wire))
                return wire
            return receive(key, mark, brief, observe)
        return transfer(effect, recipient, packet, watch, access)

    def guest_input(program, data, *args):
        if program in (run_review.WORK, run_review.REVIEW):
            inputs.append(data)
        return execute(program, data, *args)

    monkeypatch.setattr(run_delivery, "transfer", channel)
    monkeypatch.setattr(run_sandbox, "execute", guest_input)
    for policy in ("step", "scoped"):
        p = LabE(tmp_path / policy)
        packets.clear()
        inputs.clear()
        before = git_bytes(p)
        with p.d:
            assert not p.calls and not p.d._do(lambda db: db.execute("SELECT 1 FROM runs").fetchone())
            request = p.request(policy)
            assert request == p.d.order(p.order)
            hold(p, "start")
            p.initial()
            assert packets == [(run_review.WORKER, p.preview.wire)]
            assert json.loads(p.preview.wire)["files"] == {"report/report.txt": p.extract.read_text()}
            for kind, expected in (("verify", "failed"), ("correct", "revised"), ("verify", "pass"),
                                   ("review", "changes"), ("correct", "revised"), ("verify", "pass"),
                                   ("review", "clean")):
                assert p.stage() == kind
                if kind != "verify" and policy == "step":
                    hold(p, kind)
                    p.choose(kind)
                else:
                    assert not p.api.view(p.run).decision
                    assert p.advance() == kind
                assert p.advance() == expected
                actor, wire = packets[-1]
                assert actor == run_review.TARGET[kind]
                if kind != "verify":
                    assert inputs[-1] == wire
                    if policy == "step":
                        assert p.preview.wire == wire
                if kind == "correct":
                    assert p.advance() == "capture"
            hold(p, "accept")
            view = p.api.view(p.run)
            assert view.stage == "awaiting_owner" and not view.acceptance
            assert view.budget.corrections == 2 and view.budget.checks == 3 and view.budget.reviews == 2
            assert [e.outcome for e in view.history] == [
                "failed", "revised", "pass", "changes", "revised", "pass", "clean"]
            assert view.findings == (("magnitude", "fixed"), ("negative", "fixed"))
            assert view.history[3].example == (-7, -14, 14)
            assert [t.role for t, _ in packets] == ["worker", "verifier", "worker", "verifier",
                                                    "reviewer", "worker", "verifier", "reviewer"]
            for role, wire in packets:
                data = json.loads(wire)
                assert p.decoy not in wire and b".git" not in wire and b"nonce\":" not in wire
                assert b"argv" not in wire and b"samples" not in wire and b"transcript" not in wire
                if (role, wire) != packets[0]:
                    assert p.extract.read_bytes().strip() not in wire
                    assert set(data["files"]) == ({"work/task.py", "base/task.py"} if
                                                  role.role == "reviewer" else {"work/task.py"})
            reviews = [json.loads(w)["brief"] for target, w in packets if target.role == "reviewer"]
            assert reviews[0]["history"] != reviews[1]["history"]
            assert [f["id"] for f in reviews[1]["prior"]] == ["magnitude", "negative"]
            assert json.loads(packets[5][1])["brief"]["findings"][0]["id"] == "negative"
            accepted = p.choose("accept")
            assert p.d.choose(p.choice) == accepted
            with refused("conflict"):
                p.d.choose(p.choice.model_copy(update={"action": "cancel"}))
            assert p.stage() == "accepted"
            assert p.api.advance(p.run) == "accepted"
            expected = ["request", "start", "accept"]
            if policy == "step":
                expected[2:2] = ["correct", "review", "correct", "review"]
            assert p.intents == expected
            with sqlite3.connect(p.d.path) as db:
                assert db.execute("SELECT count(*) FROM run_requests").fetchone()[0] == len(expected)
                assert db.execute("SELECT count(*) FROM run_events WHERE actor=?", (OWNER,)
                                  ).fetchone()[0] == len(expected)
                assert not db.execute("SELECT 1 FROM plans").fetchone()
                assert db.execute("SELECT count(*) FROM pilot_finals").fetchone() == (1,)
                with pytest.raises(sqlite3.IntegrityError):
                    db.execute("DELETE FROM pilot_finals")
            assert p.d.choose(p.choice.model_copy(update={"request": token()}))["code"] == "already_decided"
            assert before == git_bytes(p)
            seen.append((p.tops[-1] / "task.py").read_bytes())
            labs.append({p.run, p.grant, view.snapshot, *[e.id for e in view.history]})
        with p.restart():
            assert p.d.choose(p.choice) == accepted
            assert p.api.view(p.run).acceptance_current
            original = p.tops[-1] / "task.py"
            original.write_bytes(checks.BASE)
            assert not p.api.view(p.run).acceptance_current
            original.write_bytes(checks.GOOD)
        with p.restart():
            historical = p.api.view(p.run)
            assert historical.acceptance == accepted["receipt"] and not historical.acceptance_current
            assert not p.decoy.decode() in historical.model_dump_json()
            assert len(packets) == 8
    assert labs[0].isdisjoint(labs[1])
    assert seen == [checks.GOOD, checks.GOOD]


@pytest.fixture
def simulated(monkeypatch):
    monkeypatch.setattr(run_sandbox, "execute", simulated_reply)


def first(p, *, human=False):
    p.request("scoped", human)
    p.initial()
    assert p.advance() == "verify"
    assert p.advance() == "failed"


def through_review(p):
    for step in ("correct", "revised", "capture", "verify", "pass", "review"):
        assert p.advance() == step


def test_human_check(tmp_path, simulated):
    p = LabE(tmp_path)
    with p.d:
        first(p, human=True)
        for step in ("correct", "revised", "capture", "verify", "pass"):
            assert p.advance() == step
        assert p.advance() == "held"
        assert p.api.view(p.run).hold == "human"
        assert p.api.view(p.run).budget.reviews == 0


def test_incomplete_review_and_third_issue(tmp_path, simulated, monkeypatch):
    p = LabE(tmp_path)
    with p.d:
        first(p)
        through_review(p)
        with monkeypatch.context() as m:
            def truncated(program, *args):
                raw, sample = simulated_reply(program, *args)
                return (raw[:10] if program == run_review.REVIEW else raw), sample
            m.setattr(run_sandbox, "execute", truncated)
            assert p.advance() == "incomplete"
        view = p.api.view(p.run)
        assert view.exception and view.budget.corrections == 1
        hold(p, "review")
        p.choose("review")
        assert p.advance() == "changes"

        def ineffective(program, data, *args):
            raw, sample = simulated_reply(program, data, *args)
            if program == run_review.WORK:
                obj = dict(json.loads(raw), replacement=checks.PARTIAL.decode())
                raw = json.dumps(obj).encode() + b"\n"
            if program == run_review.REVIEW:
                obj = json.loads(raw)
                obj["dispositions"][-1]["state"] = "open"
                raw = json.dumps(obj).encode() + b"\n"
            return raw, sample
        monkeypatch.setattr(run_sandbox, "execute", ineffective)
        through_review(p)
        assert p.advance() == "changes"
        assert p.advance() == "held"
        view = p.api.view(p.run)
        assert view.budget.corrections == 2 and view.hold == "exhausted"
        assert view.findings[-1] == ("negative", "open")
        assert len(view.history) == 8 and view.history[3].outcome == "incomplete"


@pytest.mark.parametrize("old", [2, 3, 4, 5])
def test_refuse_old_desks(tmp_path, old):
    if old == 2:
        desk = DeskStore(tmp_path / "desk" / "desk.db")
        desk.projects()
    else:
        desk = {3: lambda path: Lab(path / "desk"), 4: C, 5: Offline}[old](tmp_path).d
        desk.close()
    files = set(desk.path.parent.iterdir())
    before = desk.path.read_bytes(), desk.path.stat().st_ctime_ns
    p = LabE(tmp_path / "other")
    p.d.close()
    p.home = tmp_path
    with refused("wrong_fixture"):
        p.open()
    assert files == set(desk.path.parent.iterdir())
    assert before == (desk.path.read_bytes(), desk.path.stat().st_ctime_ns)


def test_no_hidden_approval(tmp_path, simulated):
    p = LabE(tmp_path)
    with p.d:
        p.request()
        choice = answer(p.api.show(p.run))
        with refused("pilot_required"):
            p.d._transition(lambda tx: tx.request(Decide(**choice.model_dump(exclude={"action", "shown"}))))
        with refused("step_required"):
            p.d.request(choice)
        p.initial()
        assert p.advance() == "verify"
        assert p.advance() == "failed"
        pos = p.d.position(p.run)
        with refused("decision_required"):
            p.d.job(pos)
        with refused("step_required"):
            p.d.confirm_step(pos["step"], "wrong", token())
        with refused("pilot_required"):
            p.d._transition(lambda tx: tx.schedule(None, None, None, None, None))
        with p.d._view(pos["step"]) as (packet, *_):
            with refused("decision_required"):
                p.d._transition(lambda tx: tx.admit(packet, None, "", None))
            with refused("pilot_required"):
                p.d._transition(lambda tx: tx.approve(packet, packet.checksum))
        assert p.api.view(p.run).budget.corrections == 0
        assert not p.api.view(p.run).audit_pending
        cursor, ids = 0, []
        while cursor < p.api.view(p.run).version:
            view = p.api.view(p.run, cursor)
            ids.extend(e.id for e in view.events)
            cursor = view.cursor
        assert len(set(ids)) == view.version
        with refused("cursor"):
            p.api.view(p.run, view.version+1)


@pytest.mark.parametrize("problem", ["secret", "timeout", "wrong_grant", "changed_report", "quota",
                                     "recipient", "audit", "cancel", "drift", "tamper", "policy"])
def test_fences(tmp_path, simulated, monkeypatch, problem):
    p = LabE(tmp_path)
    with p.d:
        if problem == "secret":
            p.extract.write_text("password=synthetic123")
            p.fixture = p.d.fixture = p.fixture.model_copy(update={"extract": run_delivery.sha(p.extract.read_bytes())})
        p.request("scoped")
        if problem == "secret":
            with pytest.raises(DeskError):
                p.api.show(p.run)
            assert not p.calls
            return
        if problem == "timeout":
            p.now += 300001
            assert p.advance() == "held" and not p.calls
            return
        p.initial()
        if problem == "quota":
            p.d.quota = p.d._vault(p.run).usage().popitem()[1]
        if problem == "recipient":
            monkeypatch.setitem(run_review.TARGET, "review", run_review.WORKER)
        if problem == "changed_report":
            p.extract.write_bytes(b"changed")
        if problem in ("changed_report", "quota", "recipient"):
            assert p.advance() == "held"
            assert not p.api.view(p.run).history
            return
        if problem == "wrong_grant":
            with p.restart(grants={token()}):
                assert p.api.view(p.run).cancelled
            return
        assert p.advance() == "verify"
        if problem in ("tamper", "policy"):
            with sqlite3.connect(p.d.path) as db:
                if problem == "tamper":
                    db.execute("UPDATE deliveries SET binding='{}'")
                else:
                    db.execute("UPDATE runs SET scope=json_set(scope,'$.policy','step')")
            assert p.advance() == "held"
            return
        if problem == "audit":
            def fail(*args, **kw):
                raise AuditError("synthetic")
            monkeypatch.setattr("abel_core.runs.audit_run_event", fail)
            with pytest.raises(AuditError):
                p.advance()
            assert p.api.view(p.run).audit_pending
        else:
            def fault(point):
                if point == "dispatch_audited" and problem == "drift":
                    (p.tops[0] / checks.TASK).write_bytes(checks.GOOD)
                if point == "returned" and problem == "cancel":
                    p.choose("cancel")
            p.d.checkpoint = fault
            if problem == "drift":
                with pytest.raises(DeskError):
                    p.advance()
                (p.tops[0] / checks.TASK).write_bytes(checks.BASE)
            else:
                assert p.advance() == "late"
                assert p.api.view(p.run).cancelled
        assert not p.api.view(p.run).acceptance
    with p.restart():
        assert p.advance() in ("held", "cancelled")
        assert p.api.view(p.run).budget.corrections == 0


def test_unsent_requires_exact_exception(tmp_path, simulated):
    p = LabE(tmp_path)
    with p.d:
        first(p)
        assert p.advance() == "correct"
        effect = p.d.position(p.run)["effect"]
        cards = []
        for _ in range(2):
            with git_state.exclusive(_layout(p.tops[0].parent.parent)), refused("git_busy"):
                p.d.perform(effect)
            assert p.api.view(p.run).exception
            cards.append(p.api.show(p.run))
            if len(cards) == 2:
                assert cards[0].digest != cards[1].digest
                assert p.api.decide(answer(cards[0])).code == "already_decided"
                assert p.advance() == "retry"
            assert p.api.decide(answer(cards[-1])).effect == effect
        assert p.advance() == "revised"
        assert p.api.view(p.run).budget.corrections == 1



@pytest.mark.parametrize("damage", ["expiry", "wait", "quota_exhausted", "authority", "audit_actor",
                                    "owner_removed", "unrelated_receipt", "reservation"])
def test_no_forged_continuation(tmp_path, simulated, damage, monkeypatch):
    from abel_core.run_jobs import WAIT_MS
    from abel_core.run_resources import DAY

    p = LabE(tmp_path)
    if damage == "quota_exhausted":
        p.d.routes["worker"] = p.d.routes["worker"].model_copy(update={"quota": 1})
    sends = []
    with p.d:
        first(p)
        p.d.checkpoint = lambda point: sends.append(point) if point == "consumed" else None
        if damage == "quota_exhausted":
            with refused("quota_exhausted"):
                p.advance()
        else:
            assert p.advance() == "correct"
            if damage in ("expiry", "wait"):
                p.now += DAY if damage == "expiry" else WAIT_MS
            else:
                with sqlite3.connect(p.d.path) as db:
                    if damage in ("authority", "audit_actor"):
                        db.execute("DROP TRIGGER immutable_events_UPDATE")
                        clause = ("metadata=json_remove(metadata,'$.authority')" if damage == "authority"
                                  else "actor='fixture_owner'")
                        db.execute(f"""UPDATE run_events SET {clause} WHERE kind='decision'
                                     AND json_extract(metadata,'$.job.kind')='correct'""")
                    if damage == "owner_removed":
                        db.execute("DROP TRIGGER immutable_run_requests_DELETE")
                        db.execute("DELETE FROM run_requests WHERE challenge IS NOT NULL")
                    if damage == "unrelated_receipt":
                        db.execute("UPDATE run_effects SET receipt='{}' WHERE operation='turn'")
                    if damage == "reservation":
                        db.execute("DELETE FROM run_reservations WHERE kind='money' AND attempt=2")
        assert p.advance() == "held"
        assert not sends
        assert p.d.inspect(p.run)["corrections"] == 0
    with p.restart():
        assert p.advance() in ("held", "cancelled")
        assert len(p.calls) == 2


def ready(p):
    first(p)
    through_review(p)
    assert p.advance() == "changes"
    through_review(p)
    assert p.advance() == "clean"
    return answer(p.api.show(p.run))


def test_final_revalidates_provisional_history(tmp_path, simulated):
    p = LabE(tmp_path)
    with p.d:
        choice = ready(p)
        old = p.api.view(p.run).history[0]
        path = p.d._vault(p.run).path / old.snapshot
        before = path.read_bytes()
        def damage(point):
            if point == "accept_uncommitted":
                path.write_bytes(b"damaged")
        p.d.checkpoint = damage
        with pytest.raises(DeskError):
            p.api.decide(choice)
        path.write_bytes(before)
    with p.restart():
        assert p.api.view(p.run).stage == "held"
        assert not p.api.view(p.run).acceptance
        with pytest.raises(DeskError):
            p.api.decide(choice)


def test_one_final_winner(tmp_path, simulated):
    from concurrent.futures import ThreadPoolExecutor

    p = LabE(tmp_path)
    with p.d:
        accept = ready(p)
        reject = answer(p.api.show(p.run, "changes"))
        def decide(intent):
            try:
                return p.api.decide(intent).code
            except DeskError:
                return "closed"
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(decide, (accept, reject))) == ["closed", "ok"]
        with sqlite3.connect(p.d.path) as db:
            assert db.execute("SELECT COUNT(*) FROM pilot_finals").fetchone() == (1,)
        assert p.advance() in ("accepted", "closed")
        assert p.api.view(p.run).budget.corrections == 2


@pytest.mark.parametrize("attempt,kind", [(1, "checkout"), (2, "money")])
def test_r1_unrelated_proof_never_accepts(tmp_path, simulated, attempt, kind):
    p = LabE(tmp_path)
    with p.d:
        choice = ready(p)
        with sqlite3.connect(p.d.path) as db:
            wrong, = db.execute("SELECT proof FROM run_reservations WHERE attempt=3 AND kind='slot'").fetchone()
            where = " WHERE attempt=? AND kind=?"
            original, = db.execute("SELECT DISTINCT proof FROM run_reservations" + where, (attempt, kind)).fetchone()
            assert original != wrong
            db.execute("UPDATE run_reservations SET proof=?" + where, (wrong, attempt, kind))
        with pytest.raises(DeskError):
            p.api.decide(choice)
        with sqlite3.connect(p.d.path) as db:
            assert not db.execute("SELECT 1 FROM pilot_finals").fetchall()
            db.execute("UPDATE run_reservations SET proof=?" + where, (original, attempt, kind))
    with p.restart():
        assert p.advance() == "held" and not p.api.view(p.run).acceptance
        with pytest.raises(DeskError):
            p.api.decide(choice)


def test_r1_history_keeps_original_recipient(tmp_path, simulated, monkeypatch):
    p = LabE(tmp_path)
    with p.d:
        first(p)
        history = p.api.view(p.run).history
        assert history[0].actor == "local_checks"
        with monkeypatch.context() as m:
            m.setitem(run_review.TARGET, "verify", run_review.WORKER)
            view = p.api.view(p.run)
            assert view.stage == "held" and not view.evidence_current
            assert view.history == history
    with p.restart():
        assert p.stage() == "held" and p.api.view(p.run).history == history


@pytest.mark.parametrize("damage", ["switched", "extra", "missing", "amount", "day", "reset", "quota_proof"])
def test_r1_ledger_before_continuation(tmp_path, simulated, damage):
    p = LabE(tmp_path)
    with p.d:
        first(p)
        with sqlite3.connect(p.d.path) as db:
            db.execute({
                "switched": """UPDATE run_reservations SET proof=(SELECT proof FROM run_reservations
                    WHERE attempt=1 AND kind='checkout') WHERE attempt=1 AND kind='slot'""",
                "extra": """INSERT INTO run_reservations(run,attempt,kind,resource,state)
                    SELECT run,2,'money','other','reserved' FROM runs JOIN run_attempts
                    ON id=run WHERE ordinal=1""",
                "missing": "DELETE FROM run_reservations WHERE attempt=1 AND kind='money'",
                "amount": "UPDATE run_reservations SET maximum=1 WHERE attempt=2 AND kind='money'",
                "day": "UPDATE run_reservations SET day=0 WHERE attempt=2 AND kind='money'",
                "reset": "UPDATE run_reservations SET day=day+1 WHERE attempt=1 AND kind='quota'",
                "quota_proof": "UPDATE run_reservations SET proof='invented' WHERE kind='quota'",
            }[damage])
        assert p.advance() == "held"
        assert p.api.view(p.run).hold == "reservation_lost"
    with p.restart():
        assert p.advance() == "held"
        assert p.api.view(p.run).budget.corrections == 0


def test_r1_final_transaction_rechecks_proof(tmp_path, simulated, monkeypatch):
    p = LabE(tmp_path)
    with p.d:
        choice = ready(p)
        record = p.d._record_final

        def switch(tx, choice, proof):
            reply = record(tx, choice, proof)
            tx.db.execute("""UPDATE run_reservations SET proof=(SELECT proof FROM run_reservations
                WHERE attempt=3 AND kind='slot') WHERE attempt=2 AND kind='money'""")
            return reply
        monkeypatch.setattr(p.d, "_record_final", switch)
        with refused("reservation_lost"):
            p.api.decide(choice)
        with sqlite3.connect(p.d.path) as db:
            assert not db.execute("SELECT 1 FROM pilot_finals").fetchall()
            assert not db.execute("SELECT 1 FROM run_requests WHERE request=?", (choice.request,)).fetchall()
    with p.restart():
        assert p.advance() == "held" and not p.api.view(p.run).acceptance


def test_r1_uncertain_job_keeps_running_clock(tmp_path, simulated):
    from abel_core.run_jobs import ACTIVE_MS, ATTEMPT_MS, WAIT_MS
    from test_phase_e_recovery import crash

    p = LabE(tmp_path)
    first(p)
    assert p.advance() == "correct"
    start = p.now
    crash(p, "dispatch_audited", guest="simulated")
    p.now += 60_000
    with p.restart():
        view = p.api.view(p.run)
        assert view.budget.deadline == start + ATTEMPT_MS
        assert view.budget.active_left_ms == ACTIVE_MS - 60_000
        assert view.budget.wait_left_ms == WAIT_MS
        assert view.hold == "submission_uncertain" and view.budget.corrections == 1
        p.now = view.budget.deadline
        p.api.deadline(p.run)
        assert p.api.view(p.run).cancelled
        assert p.api.view(p.run).budget.occupied == 1
        assert not p.counter.exists()
