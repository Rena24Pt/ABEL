"""Private observation contract and writer instrumentation. No real guest or desk."""
import json
import sqlite3

import pytest

from abel_core import desk_line, git_state, run_checks, run_sandbox
from abel_core.agent import Agent
from abel_core.audit import AuditError, AuditLog
from abel_core.ipc import MAX_BESIDE, IpcServer
from abel_core.run_snapshot import _layout
from abel_core.tools import ToolRegistry
from fakes import FakeLLM
from phase_e_ipc import prepare
from phase_e_lab import LabE
from test_phase_d_recovery import simulated_reply
from test_phase_e import ready
from test_phase_e_recovery import worker_exit
from test_runs import observe


def query(key, **changes):
    return dict(type="run_observe", project=1, run=key, request=1, after=0, schema_version=1) | changes


def parse(key, **changes):
    return desk_line.parse(json.dumps(query(key, **changes)).encode())


def test_strict_observation():
    run = "a" * 32
    valid = json.dumps(query(run)).encode()
    assert parse(run).model_dump() == query(run)
    for field in query(run):
        bad = query(run)
        del bad[field]
        assert desk_line.parse(json.dumps(bad).encode()) is None
        for wrong in (True, False, None, [], {}, 1.0, "1", -1, 2**53):
            assert parse(run, **{field: wrong}) is None
    for changes in (dict(type="run_advance"), dict(after=257), dict(request=0), dict(project=0),
                    dict(schema_version=2), dict(accept=True), dict(challenge="0" * 32)):
        assert parse(run, **changes) is None
    for wrong in ("", "b"*31, "f"*33, "Z"*32, "a"*31+"\n", "a"*32+"\n"):
        assert parse(wrong) is None
    for data in (valid + b" " * 1024, valid[:-1] + b',"after":0}', valid + b'{}', b'\xff'):
        assert desk_line.parse(data) is None


def instrument(monkeypatch):
    writes = []
    connect = sqlite3.connect

    def trace(*args, **kw):
        db = connect(*args, **kw)
        def record(sql):
            if sql.split()[0].upper() in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
                writes.append(tuple(sql.split()[:2]))
        db.set_trace_callback(record)
        return db

    monkeypatch.setattr(sqlite3, "connect", trace)
    return writes


def test_repeated_view_does_not_issue_writes(tmp_path, monkeypatch):
    lab = LabE(tmp_path)
    with lab.d:
        lab.request()
        lab.initial()
        writes = instrument(monkeypatch)
        view = lab.api.view(lab.run)
        assert lab.api.view(lab.run) == view
        assert writes == []
        lab.now += 1000
        later = lab.api.view(lab.run)
        assert later.version == view.version
        assert later.budget.wait_left_ms == view.budget.wait_left_ms - 1000
        assert writes == [("UPDATE", "run_executor")]
        lab.now -= 1
        assert lab.api.view(lab.run).stage == "held"


def test_authorised_projection_and_safe_errors(tmp_path):
    lab = LabE(tmp_path)
    with lab.d:
        lab.request()
        ask = parse(lab.run)
        source = lab.api.observer(1, lab.run)
        unavailable = dict(type="run_error", request=1, code="unavailable")
        assert desk_line.observe(None, ask) == unavailable
        assert desk_line.observe(source, parse(lab.run, project=2)) == unavailable
        assert desk_line.observe(source, parse("a"*32)) == unavailable
        assert desk_line.observe(source, parse(lab.run, after=2)) == dict(unavailable, code="cursor")
        assert desk_line.observe(lambda *_: {"secret": lab.decoy.decode()}, ask) == unavailable
        def broken(*_):
            raise ValueError("private")
        assert desk_line.observe(broken, ask) == unavailable
        reply = desk_line.observe(source, ask)
        assert reply == dict(type="run_view", request=1, view=lab.api.view(lab.run).model_dump(mode="json"))
        assert desk_line.observe(source, ask) == reply
        assert not any(word in json.dumps(reply) for word in (lab.grant, lab.decoy.decode(), "/", "challenge"))
        lab.d._do(lambda db: db.execute("INSERT INTO projects VALUES(2,'Other','/other')"))
        lab.d._do(lambda db: db.execute("UPDATE runs SET project=2"))
        assert desk_line.observe(source, ask) == unavailable
        assert desk_line.observe(source, parse(lab.run, project=2)) == unavailable
    assert desk_line.observe(source, ask) == unavailable


def test_observe_retirement_is_durable_and_once(tmp_path, monkeypatch):
    monkeypatch.setattr(run_sandbox, "execute", simulated_reply)
    p = LabE(tmp_path)
    with p.d:
        ready(p)
        receipt = p.choose("accept")["receipt"]
        source = p.api.observer(1, p.run)
        def read(after=0):
            return desk_line.observe(source, parse(p.run, after=after))["view"]
        before = read()
        assert before["acceptance_current"] and len(before["events"]) == 32
        history = p.d.inspect(p.run)
        def forbidden(*_args, **_kwargs):
            pytest.fail("forward activity")
        for name in ("advance", "dispatch", "job", "decision", "choose", "perform", "order", "_interrupt", "send"):
            monkeypatch.setattr(p.d, name, forbidden)
        writes = instrument(monkeypatch)
        assert read() == before
        tail = read(32)
        assert tail["cursor"] == tail["version"] and not writes
        original = p.tops[-1] / "task.py"
        original.write_bytes(run_checks.BASE)
        stale = read(tail["cursor"])
        assert stale["hold"] == "stale_candidate" and stale["stage"] == "held"
        assert not stale["evidence_current"] and not stale["acceptance_current"]
        assert stale["acceptance"] == receipt and stale["history"] == before["history"]
        assert [(e["actor"], e["kind"], e["operation"]) for e in stale["events"]] == [
            ("core", "outcome", "capture")] * 2
        after = p.d.inspect(p.run)
        assert after["exported"] == after["version"] == history["version"] + 2
        invalidated, retired = [json.loads(e["metadata"]) for e in after["events"][-2:]]
        assert invalidated["invalidated"] == retired["retired_pilot"] == "stale_candidate"
        for key in ("attempts", "reservations", "effects", "challenge", "grant_digest"):
            assert after[key] == history[key]
        original.write_bytes(run_checks.GOOD)
        writes.clear()
        audit = p.d.audit.path.read_bytes()
        assert read(tail["cursor"]) == stale
        assert not writes and audit == p.d.audit.path.read_bytes()


def test_read_only_across_challenge_and_pending_dispatch(tmp_path, monkeypatch):
    lab = LabE(tmp_path)
    with lab.d:
        lab.request()
        source = lab.api.observer(1, lab.run)
        for stage in ("requested", "thread"):
            if stage == "thread":
                lab.choose("start")
            state = lab.d.inspect(lab.run)
            audit = lab.d.audit.path.read_bytes()
            grants = lab.d.grants
            stamp = lab.d.path.stat().st_ctime_ns
            with monkeypatch.context() as m:
                writes = instrument(m)
                def forbidden(*_args, **_kwargs):
                    pytest.fail("A read reached a forward operation")
                for name in ("advance", "perform", "dispatch", "choose", "job", "decision", "order", "send",
                             "deadline", "_interrupt", "flush", "peer", "starting", "accepting"):
                    m.setattr(lab.d, name, forbidden)
                for _ in range(3):
                    page = desk_line.observe(source, parse(lab.run))["view"]
                    assert page["stage"] == stage
                    assert desk_line.observe(source, parse(lab.run, after=page["cursor"]))["view"]["events"] == []
                assert not writes
            assert lab.d.path.stat().st_ctime_ns == stamp
            assert state == lab.d.inspect(lab.run) and grants == lab.d.grants
            assert not lab.calls and audit == lab.d.audit.path.read_bytes()
        lab.d.path.chmod(0o1600)
        assert desk_line.observe(source, parse(lab.run))["type"] == "run_view"
        assert lab.d.path.stat().st_mode & 0o7777 == 0o600


def test_side_connection_is_exclusive_and_generation_bound(tmp_path):
    """Direct unit test of handover after admission. Does not emulate SO_PEERCRED."""

    class Channel:
        def __init__(self):
            self.replies = []
            self.raw = json.dumps(query("a" * 32)).encode()
            self.more = iter([self.raw, b'{"type":"project_forget","project":1}'])

        def read_line(self, timeout):
            return self.raw

        def handed_over(self):
            return self

        def send(self, message):
            self.replies.append(message)

        def read(self):
            return next(self.more)

    server = IpcServer(Agent(FakeLLM(), ToolRegistry(), AuditLog(tmp_path / "audit")), tmp_path / "private")
    server._avatar = primary = object()
    channel = Channel()
    server._second(channel, channel, primary)
    assert [r["code"] for r in channel.replies] == ["unavailable", "unavailable", "bad_message"]
    assert server._beside == set()
    for current in (False, True):
        if current:
            server._beside = {object() for _ in range(MAX_BESIDE)}
        channel = Channel()
        server._second(channel, channel, primary if current else object())
        assert [r["code"] for r in channel.replies] == ["busy"]
        assert channel not in server._beside


def test_side_has_a_finite_request_budget():
    class Flood:
        sent = 0

        def read(self):
            assert self.sent <= 16
            return json.dumps(query("a" * 32)).encode()

        def send(self, message):
            assert message["code"] == "unavailable"
            self.sent += 1

    line = Flood()
    desk_line.watch_run(None, line, parse("a" * 32))
    assert line.sent == 16


def test_audit_pending_is_visible_and_never_exported_by_read(tmp_path, monkeypatch):

    lab = LabE(tmp_path)
    with lab.d:
        lab.request()
        source = lab.api.observer(1, lab.run)
        with monkeypatch.context() as m:
            def failed(*args, **kwargs):
                raise AuditError("synthetic outage")
            m.setattr(lab.d.audit, "log", failed)
            with pytest.raises(AuditError):
                lab.choose("start")
        before = lab.d.inspect(lab.run)
        assert before["audit_pending"]
        view = desk_line.observe(source, parse(lab.run))["view"]
        assert view["audit_pending"] and not lab.calls
        assert lab.d.inspect(lab.run) == before
        lab.d.flush(lab.run)
        updated = desk_line.observe(source, parse(lab.run, after=view["cursor"]))["view"]
        assert not updated["audit_pending"] and updated["version"] == view["version"]
        assert updated["events"] == []


def test_observation_source_requires_executable_check(tmp_path):

    with pytest.raises(ValueError, match="avatar"):
        IpcServer(Agent(FakeLLM(), ToolRegistry(), AuditLog(tmp_path / "audit")), tmp_path / "private",
                  observer=lambda *_: None)


@pytest.mark.parametrize("at,index,version", [("finding", 1, 41), ("accepted", 2, 60)])
def test_ipc_r1_checkout_contention_only_masks_verification(tmp_path, monkeypatch, at, index, version):
    monkeypatch.setattr(run_sandbox, "execute", simulated_reply)
    p = LabE(tmp_path)
    with p.d:
        prepare(p, "step", at, 0)
        source = p.api.observer(1, p.run)

        def read(cursor):
            return desk_line.observe(source, parse(p.run, after=cursor))["view"]

        state = p.d.inspect(p.run)
        audit = p.d.audit.path.read_bytes()
        calls, intents = list(p.calls), list(p.intents)
        writes = instrument(monkeypatch)
        current = [read(i) for i in (0, 32, version)]
        assert current[0]["version"] == version and current[0]["evidence_current"]
        with git_state.exclusive(_layout(p.tops[index].parent.parent)):
            for i, original in zip((0, 32, version), current):
                assert read(i) == original | dict(stage="held", hold="git_busy", decision=None, actor=None,
                                                 exception=False, acceptance_current=False, evidence_current=False)
        assert current == [read(i) for i in (0, 32, version)]
        assert not writes and audit == p.d.audit.path.read_bytes()
        assert state == p.d.inspect(p.run) and calls == p.calls and intents == p.intents


def test_ipc_r1_settlement_requires_an_event(tmp_path):
    p = LabE(tmp_path)
    with p.d:
        p.request()
        p.choose("start")
        assert p.advance() == "thread" and p.advance() == "turn"
        ticket = p.calls[-1][0]
        target = worker_exit(p, ticket)
        observe(p.d, ticket, "writers_gone", target)
        source = p.api.observer(1, p.run)
        pending = source(1, p.run, 0)
        assert pending.hold == "settlement_pending" and pending.snapshot is None
        assert source(1, p.run, 0) == pending
        observe(p.d, ticket, "settle", target, cents=0)
        cleared = source(1, p.run, pending.cursor)
        assert cleared.version == pending.version + 1 and cleared.stage == "capture"
        assert [e.operation for e in cleared.events] == ["settle"]
