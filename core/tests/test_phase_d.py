"""D acceptance stops at evidence for the owner. Never start a real agent."""

import json
import sqlite3
from dataclasses import replace

import pytest

from abel_core import git_state, gitbox, run_checks as checks, run_review, run_sandbox
from abel_core.desk_store import DeskError, DeskStore
from abel_core.run_jobs import WAIT_MS
from abel_core.run_state import digest
from adapter_lab import Lab
from phase_c_lab import Pilot
from phase_d_lab import Offline, offline
from test_runs import cancel, refused, token



def test_two_corrections_one_run(offline):
    p = offline
    first = p.freeze()
    assert p.do("verify") == "failed"
    assert p.do("correct") == "revised"
    second = p.freeze()
    assert p.do("verify") == "pass"
    assert p.do("review") == "changes"
    assert p.do("correct") == "revised"
    third = p.freeze()
    assert p.do("verify") == "pass"
    assert p.do("review") == "clean"
    p.restart()
    state = p.status()
    assert state["stage"] == "awaiting_owner" and state["corrections"] == 2
    assert state["accounts"][-1]["account"]["dispositions"] == [
        dict(id="magnitude", state="fixed"), dict(id="negative", state="fixed")]
    inv = p.d.inventory(p.run)
    assert not inv["orphans"]
    assert [inv["artifacts"][k]["manifest"]["attempt"] for k in (first, second, third)] == [1, 3, 6]
    assert all(r["state"] == "received" for r in inv["deliveries"])
    assert [r["attempt"] for r in inv["deliveries"]] == [1, 1, 3, 3, 3, 6, 6]
    assert json.loads(p.d.inspect(p.run)["scope"])["role"] == "worker"


def test_third_issue_never_sends(tmp_path, monkeypatch):
    # This synthetic worker delivers the same incomplete edit even on its second turn.
    monkeypatch.setattr(run_review, "WORK", run_review.WORK.replace(repr(checks.GOOD.decode()).encode(),
                                                                 repr(checks.PARTIAL.decode()).encode()))
    p = Offline(tmp_path)
    sent = []
    with p.d:
        for i in range(3):
            p.freeze()
            assert p.do("verify") == ("failed" if i == 0 else "pass")
            if i:
                assert p.do("review") == "changes"
            if i < 2:
                p.d.checkpoint = lambda point: sent.append(point) if point == "consumed" else None
                assert p.do("correct") == "revised"
                p.d.checkpoint = lambda point: None
        assert p.status()["stage"] == "exhausted"
        assert p.status()["accounts"][-1]["account"]["dispositions"][-1]["state"] == "open"
    with p.open(grants={p.grant}, checkpoint=lambda point: sent.append(point) if point == "consumed" else None):
        with refused("exhausted"):
            p.do("correct")
        with refused("decision_required"):
            p.freeze()
        assert len(sent) == p.status()["corrections"] == 2


def test_interrupted_review_requires_new_decision(tmp_path, monkeypatch):
    p = Offline(tmp_path, source=checks.GOOD)
    with p.d:
        p.freeze()
        assert p.do("verify") == "pass"
        execute = run_sandbox.execute
        with monkeypatch.context() as context:
            def drop(program, *args):
                raw, sample = execute(program, *args)
                return (raw[:13], sample) if program == run_review.REVIEW else (raw, sample)
            context.setattr(run_sandbox, "execute", drop)
            assert p.do("review") == "incomplete"
        state = p.status()
        assert state["stage"] == "review" and state["accounts"][-1]["partial"]
        assert state["corrections"] == 0
        assert all(r["state"] == "released" for r in p.d.inspect(p.run)["reservations"]
                   if r["kind"] in ("slot", "checkout"))
        previous = p.shown
    with p.open(grants={p.grant}):
        step = p.step("review")
        duplicate = p.d.confirm_step(step, previous, token())
        assert duplicate["code"] == "already_decided"
        with refused("not_pending"):
            p.d.perform(duplicate["effect"])
        assert p.do("review") == "clean"
        assert p.shown != previous
        assert p.status()["corrections"] == 0


def test_human_check_cannot_be_promoted(tmp_path):
    p = Offline(tmp_path, source=checks.GOOD, human=True)
    with p.d:
        p.freeze()
        assert p.do("verify") == "pass"
        assert p.status()["stage"] == "human"
        with refused("human"):
            p.do("review")
        p.d.disable(p.run, manual=True)
        assert p.d.inventory(p.run)["artifacts"][p.artifact]["status"] == "profile_disabled"
        assert p.d.inspect(p.run)["cancel_requested"]


def test_duplicate_decision_and_scoped_review(tmp_path):
    p = Offline(tmp_path, source=checks.PARTIAL)
    with p.d:
        p.freeze()
        with refused("verify"):
            p.do("review")
        assert p.do("verify") == "pass"
        step = p.step("review")
        effect = p.approve(step)
        request, mark = p.request, p.shown
        approved = json.loads(p.wire)
        assert sorted(approved["files"]) == ["base/task.py", "work/task.py"]
        assert set(approved["brief"]) == {"criteria", "binding", "history", "source", "diff", "results", "prior"}
        assert not any(key in p.wire for key in (b"nonce\":", b"samples", b"argv", b"stderr", b".git", b"report"))
        assert p.d.perform(effect) == "changes"
    with p.open(grants={p.grant}):
        assert p.d.confirm_step(step, mark, request)["effect"] == effect
        assert p.d.confirm_step(step, mark, token())["code"] == "already_decided"
        with refused("conflict"):
            p.d.confirm_step(step, "different", request)
        with refused("not_pending"):
            p.d.perform(effect)
        p.approve(p.step("correct"))
        correction = json.loads(p.wire)
        assert list(correction["files"]) == ["work/task.py"]
        assert set(correction["brief"]) == {"criteria", "binding", "history", "source", "findings"}
        assert correction["brief"]["findings"][0]["id"] == "negative"
        assert p.d.inspect(p.run)["corrections"] == 0
        assert "task.py" not in p.d.audit.path.read_text()


@pytest.mark.parametrize("damage", ["base", "candidate", "profile", "policy", "environment", "prerequisite",
                                     "mode", "alias", "shared", "missing_report"])
def test_drift_never_restores_pass(tmp_path, damage, monkeypatch):
    p = Offline(tmp_path, source=checks.GOOD)
    with p.d:
        p.freeze()
        assert p.do("verify") == "pass"
        restored = None
        with monkeypatch.context() as context:
            if damage == "base":
                private = p.top.parent.parent / "private"
                restored = git_state.active(private) / "repository.git/refs/heads/main"
                old = restored.read_bytes()
                restored.write_bytes(b"0" * 40 + b"\n")
            elif damage == "candidate":
                restored = p.top / "task.py"
                old = restored.read_bytes()
                restored.write_bytes(checks.PARTIAL)
            elif damage == "prerequisite":
                context.setattr(p.d, "prerequisite", digest("changed"))
            elif damage == "environment":
                context.setitem(run_sandbox.ENV, "HOME", "/different")
            elif damage == "profile":
                context.setattr(checks, "CASES", (checks.CASES[0],))
            elif damage == "policy":
                context.setattr(p.d, "policy", replace(p.d.policy, local_only_paths=(p.top,)))
            elif damage == "missing_report":
                state = p.d.inspect(p.run)
                key = json.loads(state["events"][-1]["metadata"])["evidence"]["id"]
                restored = p.d._vault(p.run).path / key
                old = restored.read_bytes()
                restored.write_bytes(b"bad")
            else:
                r = p.routes[1]
                changed = {"alias": {"account": "worker_alias"}, "shared": {"account": "private_worker"},
                           "mode": {"mode": "app"}}[damage]
                context.setitem(p.d.routes, "reviewer", r.model_copy(update={
                    "profile": r.profile.model_copy(update=changed)}))
            with pytest.raises(DeskError):
                p.d.preview_step(p.step("review"))
            if restored:
                restored.write_bytes(old)
    with p.open(grants={p.grant}):
        with pytest.raises(DeskError):
            p.status()
        status = p.d.inventory(p.run)["artifacts"][p.artifact]["status"]
        assert status not in ("captured", "superseded")
        if damage in ("base", "candidate"):
            assert status == ("base_moved" if damage == "base" else "stale_candidate")
            p.freeze()
            assert p.status()["stage"] == "verify"


@pytest.mark.parametrize("path", [*checks.SUPPORT, "test_added.py", "pytest.ini", "conftest.py"])
def test_weakened_inputs_stay_blocked(offline, path):
    p = offline
    file = p.top / path
    if file.exists():
        file.write_bytes(b"weakened\n")
    else:
        file.touch(exist_ok=False)
    p.freeze()
    with refused("coverage"):
        p.do("verify")
    assert not p.d.inventory(p.run)["deliveries"]


@pytest.mark.parametrize("source", [
    b'print(\'{"status":"pass","completed":["positive","zero"]}\')\n',
    b'import _socket\n_socket.socket()\n', b'import missing_fixture\n', b'print("x"*33000)\n',
    b"import time\ntime.sleep(10)\n",
])
def test_bad_candidate_never_corrected_or_reviewed(tmp_path, source):
    p = Offline(tmp_path, source=source)
    with p.d:
        p.freeze()
        assert p.do("verify") == "hold"
        state = p.status()
        assert state["stage"] == "human" and state["accounts"][0]["omissions"]
        for kind in ("correct", "review"):
            with refused("human"):
                p.do(kind)
        assert state["corrections"] == 0


@pytest.mark.parametrize("kind", ["v2", "v3", "v4"])
def test_no_upgrade(tmp_path, kind):
    if kind == "v2":
        original = DeskStore(tmp_path / "desk" / "desk.db")
        original.projects()
    else:
        p = Lab(tmp_path / "desk") if kind == "v3" else Pilot(tmp_path)
        p.d.close()
        original = p.d
    before = original.path.read_bytes()
    files = set(original.path.parent.iterdir())
    changed = original.path.stat().st_ctime_ns
    with refused("wrong_fixture"):
        Offline(tmp_path)
    assert original.path.read_bytes() == before
    assert set(original.path.parent.iterdir()) == files
    assert original.path.stat().st_ctime_ns == changed
    assert not list(original.path.parent.glob("*.bak"))


def test_one_run_single_writer_and_permanent_holds(offline):
    p = offline
    with refused("busy"):
        Offline(p.home)
    with pytest.raises(gitbox.Unsafe):
        gitbox.layout(p.top)
    with sqlite3.connect(p.d.path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 5
        assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
        assert not db.execute("SELECT 1 FROM plans").fetchone()
    p.freeze()
    with refused("step_required"):
        p.d.approve(None, None, None)
    with refused("step_required"):
        p.d.deliver(None, None, None)
    p.now += WAIT_MS
    with refused("wait_limit"):
        p.do("verify")
    p.d.disable(p.run)
    with refused("revoked"):
        p.restart().status(p.run, p.artifact)


def test_secret_and_denied_path(tmp_path):
    p = Offline(tmp_path, source=b"# password=" + b"synthetic123\n" + checks.BASE)
    with p.d:
        p.freeze()
        with refused("not_shared"):
            p.do("verify")
        assert not p.d.inventory(p.run)["deliveries"]


def test_reopen_new_profile_retires_authority(offline, monkeypatch):
    p = offline
    p.freeze()
    with monkeypatch.context() as context:
        context.setitem(run_sandbox.ENV, "HOME", "/different")
        p.restart()
    with refused("profile_changed"):
        p.restart().status(p.run, p.artifact)
    p.freeze()
    assert p.status()["stage"] == "verify"


def test_reject_drift_inside_decision_commit(offline, monkeypatch):
    p = offline
    p.freeze()
    step = p.step("verify")
    _, mark = p.d.preview_step(step)

    def during(point):
        if point == "approved_uncommitted":
            monkeypatch.setattr(p.d, "prerequisite", "other")
    p.d.checkpoint = during
    with refused("profile_changed"):
        p.d.confirm_step(step, mark, token())
    p.restart()
    assert not p.d.inventory(p.run)["deliveries"]
    with refused("profile_changed"):
        p.status()


def test_deadline_and_revoked_grant(offline):
    p = offline
    p.freeze()
    effect = p.approve(p.step("verify"))
    p.now += WAIT_MS
    p.d.deadline(p.run)
    assert p.d.inspect(p.run)["cancel_requested"]
    with pytest.raises(DeskError):
        p.d.perform(effect)
    assert p.restart().inventory(p.run)["deliveries"][0]["state"] == "withdrawn"


def test_armed_step_reopens_without_grant(offline):
    p = offline
    p.freeze()
    effect = p.approve(p.step("verify"))
    p.restart(grants=set())
    with refused("revoked"):
        p.d.perform(effect)
    assert p.d.inventory(p.run)["deliveries"][-1]["state"] == "withdrawn"
    assert p.d.inspect(p.run)["corrections"] == 0


def test_unproven_death_keeps_reservations(offline, monkeypatch):
    p = offline
    p.freeze()
    effect = p.approve(p.step("verify"))
    original = run_sandbox.execute
    def unproven(program, *args):
        data, sample = original(program, *args)
        if program == checks.BASE:
            sample["exited"] = False
        return data, sample
    monkeypatch.setattr(run_sandbox, "execute", unproven)
    with refused("death_unknown"):
        p.d.perform(effect)
    assert any(r["kind"] == "slot" and r["state"] == "reserved" for r in p.d.inspect(p.run)["reservations"])
    assert p.restart().inventory(p.run)["deliveries"][-1]["state"] == "uncertain"


def test_no_writer_mutex_or_git_lease_while_executing(offline, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from abel_core.run_snapshot import _layout

    p = offline
    p.freeze()
    effect = p.approve(p.step("verify"))
    execute = run_sandbox.execute
    observed = []

    def inspect():
        with git_state.exclusive(_layout(p.top.parent.parent)):
            state = p.d.inspect(p.run)
            observed.append(state["version"])
            assert state["version"] == state["exported"]

    def checked(*args):
        with ThreadPoolExecutor(1) as pool:
            pool.submit(inspect).result(timeout=2)
        return execute(*args)

    monkeypatch.setattr(run_sandbox, "execute", checked)
    assert p.d.perform(effect) == "failed"
    assert len(observed) == 9  # preflight plus two assertions in each of four stages


@pytest.mark.parametrize("pending", [False, True])
def test_version_change_during_step(offline, pending):
    from test_runs import observe

    p = offline
    p.freeze()
    step = p.step("verify")
    _, mark = p.d.preview_step(step)
    if pending:
        effect = p.d.confirm_step(step, mark, token())["effect"]
    ticket = p.calls[-1]
    observe(p.d, ticket, "settle", p.target(ticket), cents=0)
    if pending:
        with refused("stale_version"):
            p.d.perform(effect)
    else:
        with refused("stale_preview"):
            p.d.confirm_step(step, mark, token())
    assert p.d.inspect(p.run)["corrections"] == 0
    assert not any(row["epoch"] for row in p.d.inventory(p.run)["deliveries"])


def test_partial_desk_cannot_be_reinitialized(tmp_path):
    desk = tmp_path / "desk"
    desk.mkdir(mode=0o700)
    (desk / "desk.executor.lock").write_bytes(b"partial")
    with refused("wrong_fixture"):
        Offline(tmp_path)
    assert not (desk / "desk.db").exists()
