"""Abrupt process loss with real SQLite commits, OS locks and independent counters."""

import os
import signal
import subprocess
import sys

import pytest

from abel_core.run_inputs import Receipt
from abel_core.run_store import SyntheticDesk
from abel_core.runs import Runs
from test_runs import create, decide, pending, refused


# This program has no fixture providers. "calls" is external to SQLite and reports
# every start, even if the core dies immediately after the fake accepts it.
CHILD = """
import os, sys
from pathlib import Path
from abel_core.run_inputs import Decide, Receipt
from abel_core.run_state import Transition
from abel_core.runs import Runs
from abel_core import runs

folder = Path(sys.argv[1])
fault = sys.argv[2]
choice = Decide.model_validate_json(sys.argv[3])
def crash(where):
    if where == fault:
        os._exit(77)

def call(t):
    result = Receipt(ticket=t, identity="fake-" + t.operation)
    with (folder / "calls").open("a") as out:
        print(result.model_dump_json(), file=out, flush=True)
        os.fsync(out.fileno())
    crash(t.operation + "_accepted")
    return result

save = Transition.save
def saving(self, *args):
    value = save(self, *args)
    crash("before_commit")
    return value
Transition.save = saving
export = runs.audit_run_event
def audit(*args, **kw):
    if kw["kind"] == "decision":
        crash("committed")
    if kw["kind"] == "dispatch":
        crash(kw["operation"] + "_sending")
    export(*args, **kw)
    if kw["kind"] == "intent":
        crash(kw["operation"] + "_intent")
    if kw["kind"] == "decision":
        crash("appended")
runs.audit_run_event = audit
record = Transition.receipt
def recording(self, r, *args):
    record(self, r, *args)
    crash(r.ticket.operation + "_uncommitted")
Transition.receipt = recording
with Runs(folder, lambda: 10, call) as d:
    d.request(choice)
    crash("audited")
    for op in ("thread", "turn"):
        d.dispatch(d.inspect(choice.run)["effects"][-1]["id"])
        crash(op + "_received")
"""


@pytest.mark.parametrize("fault", [
    "before_commit", "committed", "appended", "audited", "thread_intent", "thread_sending", "thread_accepted",
    "thread_uncommitted", "thread_received", "turn_intent", "turn_sending", "turn_accepted", "turn_uncommitted",
    "turn_received",
])
def test_t1_t2_process_loss_at_every_boundary(tmp_path, fault):
    with Runs(tmp_path, lambda: 10, pytest.fail) as desk:
        desk.add_project("/lab")
        choice = decide(desk.request(create())["challenge"])
    result = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path), fault, choice.model_dump_json()],
                            cwd=tmp_path, timeout=10)
    assert result.returncode == 77
    calls = tmp_path / "calls"
    history = [Receipt.model_validate_json(line) for line in calls.read_text().splitlines()] if calls.exists() else []
    run = choice.run
    with Runs(tmp_path, lambda: 11, pytest.fail, grants={choice.digest}) as desk:
        s = desk.inspect(run)
        if fault == "before_commit":
            assert s["version"] == 1 and not s["effects"] and not s["reservations"]
        answer = desk.request(choice)
        assert answer["run"] == run and answer["version"] == 2
        s = desk.inspect(run)
        assert [e["sequence"] for e in s["events"]] == list(range(1, s["version"] + 1))
        if fault in ("before_commit", "committed", "appended", "audited", "thread_intent"):
            assert not history and pending(desk, run)
        else:
            assert len(history) == (0 if fault == "thread_sending" else
                                    2 if fault in ("turn_accepted", "turn_uncommitted", "turn_received") else 1)
            if fault in ("thread_received", "turn_intent"):
                assert s["attempts"][0]["thread"] == "fake-thread" and pending(desk, run)
            elif fault == "turn_received":
                assert s["hold"] == "restart"
                subscribed = desk.reconnect(history[-1])
                assert subscribed.epoch == desk.epoch and desk.inspect(run)["phase"] == "working"
            else:
                e = s["effects"][-1]
                assert s["hold"] == e["state"] == "submission_uncertain"
                with refused("not_pending"):
                    desk.dispatch(e["id"])
                if fault.endswith(("accepted", "uncommitted")):
                    with refused("stale_executor"):
                        desk.receive(history[-1])
                    if fault.endswith("accepted"):
                        desk.reconcile(history[-1].ticket, tuple(history))
                        a = desk.inspect(run)["attempts"][0]
                        assert a["thread"] == "fake-thread"
                        if fault == "turn_accepted":
                            assert a["turn"] == "fake-turn"
                            assert history[-1].ticket.thread == a["thread"]
                    else:  # no trusted correlation available
                        for candidates in ((), (history[-1], history[-1])):
                            with refused("submission_uncertain"):
                                desk.reconcile(history[-1].ticket, candidates)
                        assert desk.inspect(run)["hold"] == "submission_uncertain"
        desk.flush(run)
        exported = list(desk.audit.read())
        assert len({e["event_id"] for e in exported}) == len(exported) == desk.inspect(run)["version"]
        assert sum(e["kind"] == "decision" for e in exported) == 1
        assert sum(r.ticket.operation == "turn" for r in history) <= 1


def test_t4_suspended_holder_real_process_and_takeover(tmp_path):
    # Fork only in a fresh single-threaded interpreter. The full pytest process
    # can still have threads from unrelated service fixtures.
    program = """
import sys, os, signal
from pathlib import Path
from abel_core.desk_store import DeskError
from abel_core.run_store import SyntheticDesk
with SyntheticDesk(Path(sys.argv[1])) as d:
    assert all(not os.get_inheritable(fd) for fd in d._fds)
    pid = os.fork()
    if pid == 0:
        try:
            d.projects()
        except DeskError as exc:
            closed = all(not Path(f"/proc/self/fd/{fd}").exists() for fd in d._fds)
            os._exit(0 if closed and exc.code == "stale_executor" else 2)
        os._exit(1)
    assert os.waitpid(pid, 0)[1] == 0
    print(d.epoch, flush=True)
    os.kill(os.getpid(), signal.SIGSTOP)
    signal.pause()
"""
    child = subprocess.Popen([sys.executable, "-c", program, str(tmp_path)], stdout=subprocess.PIPE,
                             cwd=tmp_path, text=True)
    try:
        import select
        assert select.select([child.stdout], [], [], 5)[0]
        assert child.stdout.readline().strip() == "1"
        assert os.WIFSTOPPED(os.waitpid(child.pid, os.WUNTRACED)[1])
        with refused("busy"):
            SyntheticDesk(tmp_path)
    finally:
        child.kill()
        child.wait(timeout=5)
        child.stdout.close()
    with SyntheticDesk(tmp_path) as holder:
        assert holder.epoch == 2


def test_two_processes_race_for_fresh_desk(tmp_path):
    import select

    program = """
import sys
from pathlib import Path
from abel_core.desk_store import DeskError
from abel_core.run_store import SyntheticDesk
print("ready", flush=True)
sys.stdin.readline()
try:
    with SyntheticDesk(Path(sys.argv[1])) as d:
        print(d.epoch, flush=True)
        sys.stdin.readline()
except DeskError as exc:
    print(exc.code, flush=True)
"""
    children = [subprocess.Popen([sys.executable, "-c", program, str(tmp_path)], text=True,
                                 cwd=tmp_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                for _ in range(2)]

    def read(child):
        assert select.select([child.stdout], [], [], 5)[0]
        return child.stdout.readline().strip()

    try:
        assert all(read(child) == "ready" for child in children)
        for child in children:
            child.stdin.write("go\n")
            child.stdin.flush()
        assert sorted(map(read, children)) == ["1", "busy"]
    finally:
        for child in children:
            child.stdin.close()
            child.wait(5)
            child.stdout.close()
    with SyntheticDesk(tmp_path) as desk:
        assert desk.epoch == 2 and not desk.projects()
