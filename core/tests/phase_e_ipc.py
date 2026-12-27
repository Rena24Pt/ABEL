"""One disposable pilot, driven only here. See docs/workflow/phase-e.md."""
import argparse
import json
import os
import select
import socket
import subprocess
import tempfile
import threading
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from abel_core import desk_line, git_state, run_checks, run_review, run_sandbox
from abel_core.__main__ import _avatar_process
from abel_core.agent import Agent
from abel_core.audit import AuditError, AuditLog
from abel_core.ipc import IpcServer
from abel_core.run_snapshot import _layout
from abel_core.tools import ToolRegistry
from fakes import FakeLLM
from phase_e_lab import LabE
from test_phase_d_recovery import simulated_reply

AVATAR = Path(__file__).resolve().parents[2] / "avatar"
RECHECK = {"busy-finding": "finding", "busy-accepted": "accepted", "stale-reconnect": "accepted"}
STATES = ("request", "checks", "finding", "correction", "interrupted", "reviewed",
          "accepted", "stale", "held", "audit", "cancelling", "cancelled", "unavailable", "changing")


def prepare(p, policy, at, retry):
    """The trusted test driver stops at a specified checkpoint before opening a window."""
    p.request(policy, human=at == "held")
    if at == "unavailable":
        return "Run unavailable"
    if at == "request":
        return "Awaiting start"
    if at == "audit":
        with patch.object(p.d.audit, "log", side_effect=AuditError("synthetic outage")):
            try:
                p.choose("start")
            except AuditError:
                return "Audit pending"
            raise AssertionError("Expected an unexported event")
    if at == "cancelling":
        p.choose("start")
        assert p.advance() == "thread"
        p.choose("cancel")
        return "Cancellation pending · shutdown unconfirmed"
    if at == "cancelled":
        p.choose("cancel")
        return "Cancelled · shutdown confirmed"
    p.initial()
    review = 0
    for op, result in (("verify", "failed"), ("correct", "revised"), ("verify", "pass"),
                       ("review", "changes"), ("correct", "revised"), ("verify", "pass"),
                       ("review", "clean")):
        if policy == "step" and op != "verify":
            p.choose(op)
        else:
            assert p.advance() == op
        if op == "review":
            review += 1
            if retry == review:
                def interrupted(program, *args):
                    raw, sample = simulated_reply(program, *args)
                    return (raw[:10] if program == run_review.REVIEW else raw), sample
                with patch.object(run_sandbox, "execute", interrupted):
                    assert p.advance() == "incomplete"
                if at == "interrupted":
                    return "Review interrupted"
                p.choose("review")
        assert p.advance() == result
        if at == "held" and result == "pass":
            return "On hold"
        if op == "correct":
            assert p.advance() == "capture"
            if at == "correction" and review == 1:
                return "Ready for checks"
        if (at == "checks" and result == "failed") or (at == "finding" and result == "changes"):
            return "Awaiting correction approval" if policy == "step" else "Correction needed"
    if at == "reviewed":
        return "Awaiting acceptance"
    if at != "changing":
        p.choose("accept")
    if at == "stale":
        (p.tops[-1] / "task.py").write_bytes(run_checks.BASE)
        return "Historical acceptance"
    return "Accepted by owner"


def display_fds():
    return (int(os.environ["WAYLAND_SOCKET"]),) if "WAYLAND_SOCKET" in os.environ else ()


def authenticated(home, run, source):
    """Use the unmodified executable check and additionally require the launched PID."""
    binary = AVATAR / "target/debug/abel-avatar"
    if not binary.is_file():
        raise SystemExit("Build the offline-pilot debug avatar first.")
    model = FakeLLM()
    agent = Agent(model, ToolRegistry(), AuditLog(home / "ipc.jsonl"))
    served = threading.Event()

    def traced(*args):
        page = source(*args)
        if page is not None:
            served.set()
        return page

    server = IpcServer(agent, home / "abel/abel.sock", observer=traced if source else None,
                       avatar_check=lambda pid: pid == child.pid and _avatar_process(pid))
    server.start()
    try:
        # Start accepting only once the exact child PID is known.
        with subprocess.Popen([binary, "--offline-pilot", run], pass_fds=display_fds()) as child:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                status = child.wait(timeout=900)
            except subprocess.TimeoutExpired:
                child.terminate()
                raise
            assert status == 0 and not model.calls and (served.is_set() or source is None)
    finally:
        server.close()


class PairLine:
    """Transport test only. LF framing over preconnected Unix descriptors.

    No listener, socket options or pretend peer credentials. The normal server
    never selects this path. Stop the first connection at the last page.
    """
    def __init__(self, stream, pause=False, *, interrupt=False, expect_rejection=False):
        self.stream = stream
        self.pause = pause
        self.interrupt = interrupt
        self.expect_rejection = expect_rejection
        self.ready = threading.Event()
        self.resume = threading.Event()
        self.pages = []
        self.end = False

    def read(self):
        if self.end:
            return None
        poll = select.poll()
        poll.register(self.stream, select.POLLIN)
        assert poll.poll(20000), "Timed out waiting for the observer"
        raw = self.stream.readline(1026)
        if self.expect_rejection and not raw and self.pages:
            return None
        assert raw.endswith(b"\n") and len(raw) <= 1025
        return raw[:-1]

    def send(self, message):
        data = json.dumps(message).encode()
        assert len(data) <= 65536 and b"/" not in data
        view = message.get("view")
        if view:
            self.pages.append((view["cursor"], view["version"]))
        # A concurrent decision requires a second pass in this test.
        recovering = self.pause and len(self.pages) < 4
        self.end = self.interrupt or not view or (view["cursor"] == view["version"] and not recovering)
        if self.pause and len(self.pages) == 1:
            self.ready.set()
            assert self.resume.wait(20)
        # Split an actual reply across writes, including the terminator.
        for piece in (data[:7], data[7:], b"\n"):
            assert self.stream.write(piece) == len(piece)

    def serve(self, source):
        with self.stream:
            first = desk_line.parse(self.read())
            assert isinstance(first, desk_line.RunObserve)
            desk_line.watch_run(source, self, first)


def recheck(p, at, expected, source, executable):
    """Five explicit reads, each over its own pair. Only the driver changes the lab."""
    with ExitStack() as stack:
        peers, ends = [], []
        for _ in range(5):
            server, client = socket.socketpair()
            peers.append(stack.enter_context(server))
            ends.append(stack.enter_context(client))
        fds = tuple(sock.fileno() for sock in ends)
        env = dict(os.environ, MC_RUN=p.run, MC_EXPECT=expected, MC_CASE=at, MC_FDS=",".join(map(str, fds)))
        child = stack.enter_context(subprocess.Popen(
            [executable, "mission_control::connected::transport::recheck", "--exact", "--ignored", "--nocapture"],
            cwd=AVATAR, env=env, pass_fds=(*fds, *display_fds())))
        for sock in ends:
            sock.close()

        def serve(reader=source, **options):
            line = PairLine(os.fdopen(peers.pop(0).detach(), "r+b", buffering=0), **options)
            line.serve(reader)
            print("Observed", line.pages, flush=True)
            return line.pages

        try:
            if at == "stale-reconnect":
                # Save only this Run's public pages. The normal handler still
                # generates each reply with the new request's correlation.
                prior = {cursor: source(1, p.run, cursor) for cursor in (0, 32)}
                def older(project, run, after):
                    assert project == 1 and run == p.run
                    return prior[after]
                (p.tops[-1] / "task.py").write_bytes(run_checks.BASE)
                assert serve(interrupt=True) == [(32, 62)]
                attempts = [serve(older, expect_rejection=True) for _ in range(2)]
                assert serve() == [(32, 62), (62, 62)]
                assert serve() == [(62, 62)]
                assert attempts == [[(32, 60)]] * 2
            else:
                index, version = (1, 41) if at == "busy-finding" else (2, 60)
                pages = [(32, version), (version, version)]
                layout = _layout(p.tops[index].parent.parent)
                assert serve() == pages
                with git_state.exclusive(layout):
                    assert serve() == pages[1:]
                assert serve() == pages
                with git_state.exclusive(layout):
                    assert serve() == pages
                assert serve() == pages
            assert child.wait(30) == 0
        finally:
            if child.poll() is None:
                child.terminate()


def paired(p, args, expected, source):
    """Explicit transport test, separate from the authenticated demo."""
    assert os.environ.get("MC_SCREEN") == "headless"
    build = subprocess.run(["cargo", "test", "--offline", "--locked", "--no-run", "--message-format=json"],
                           cwd=AVATAR, check=True, stdout=subprocess.PIPE, timeout=300)
    executable, = [item["executable"] for item in map(json.loads, build.stdout.splitlines())
                   if item.get("executable") and item["target"]["name"] == "abel-avatar"]
    if args.at in RECHECK:
        return recheck(p, args.at, expected, source, executable)
    a, first = socket.socketpair()
    b, second = socket.socketpair()
    clock = args.at in ("finding", "accepted", "reviewed")
    env = dict(os.environ, MC_RUN=p.run, MC_POLICY=args.policy, MC_EXPECT=expected,
               MC_FIRST=str(first.fileno()), MC_SECOND=str(second.fileno()),
               MC_CLOCK=str(int(clock)), MC_RETRY=str(args.retry))
    with first, second, closing(a), closing(b):
        with subprocess.Popen([executable, "mission_control::connected::transport::observe", "--exact",
                               "--ignored", "--nocapture"], cwd=AVATAR, env=env,
                              pass_fds=(first.fileno(), second.fileno(), *display_fds())) as child:
            first.close()
            second.close()
            changing = args.at == "changing"
            line = PairLine(os.fdopen(a.detach(), "r+b", buffering=0), changing)
            worker = threading.Thread(target=line.serve, args=(source,), daemon=True)
            worker.start()
            try:
                if changing:
                    # Hold the already projected first page in the test transport.
                    # Only this independent driver has a choice or a pilot handle.
                    assert line.ready.wait(15)
                    p.choose("accept")
                    line.resume.set()
                worker.join(25)
                assert not worker.is_alive()
                if changing:
                    assert line.pages == [(32, 59), (60, 60), (32, 60), (60, 60)]
                if source:
                    if clock:
                        p.now += 1000
                    again = PairLine(os.fdopen(b.detach(), "r+b", buffering=0))
                    again.serve(source)
                    assert again.pages == [line.pages[-1]]
                assert child.wait(30) == 0
                print("Verified pages", line.pages, flush=True)
            finally:
                line.resume.set()
                if child.poll() is None:
                    child.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", choices=("step", "scoped"), default="step")
    parser.add_argument("--at", choices=(*STATES, *RECHECK), default="finding")
    parser.add_argument("--retry", type=int, choices=(0, 1, 2), default=0)
    parser.add_argument("--transport", action="store_true", help="isolated GTK transport test only")
    args = parser.parse_args()
    if not __debug__ or os.geteuid() == 0:
        parser.error("Use an ordinary user and enable Python assertions.")
    if args.at == "changing" and (not args.transport or args.retry):
        parser.error("The pagination race uses --transport without --retry.")
    if args.at in RECHECK and (not args.transport or args.retry):
        parser.error("Contention and stale reconnect require --transport without --retry.")
    if args.at == "interrupted" and not args.retry:
        parser.error("Specify the interrupted review with --retry 1 or 2.")
    home = Path(tempfile.mkdtemp(prefix="abel-mission-", dir="/tmp"))
    print("Private lab", home, flush=True)
    display = os.environ.get("WAYLAND_DISPLAY")
    if display and not os.path.isabs(display):
        os.environ["WAYLAND_DISPLAY"] = str(Path(os.environ["XDG_RUNTIME_DIR"]) / display)
    os.environ.setdefault("CARGO_HOME", str(Path.home() / ".cargo"))
    os.environ.update(HOME=str(home), XDG_RUNTIME_DIR=str(home), XDG_STATE_HOME=str(home / "state"),
                      XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
                      XDG_DATA_HOME=str(home / "data"), GIT_CONFIG_GLOBAL=os.devnull,
                      ABEL_LIVE_TESTS="0", ABEL_LIVE_CLOUD="0", ABEL_LLM_BASE_URL="http://127.0.0.1:9/v1",
                      GSK_RENDERER="cairo")
    with patch.object(run_sandbox, "execute", simulated_reply):
        p = LabE(home / "lab")
        with p.d:
            expected = prepare(p, args.policy, RECHECK.get(args.at, args.at), args.retry)
            source = None if args.at == "unavailable" else p.api.observer(1, p.run)
            before = p.d.inspect(p.run)
            calls, intents = len(p.calls), list(p.intents)
            if args.transport:
                paired(p, args, expected, source)
            else:
                authenticated(home, p.run, source)
            after = p.d.inspect(p.run)
            assert len(p.calls) == calls
            assert p.intents == intents + (["accept"] if args.at == "changing" else [])
            for key in ("attempts", "reservations", "effects"):
                assert before[key] == after[key]
            if args.at not in ("changing", "stale", "stale-reconnect"):
                assert before == after
            elif args.at in ("stale", "stale-reconnect"):
                assert after["version"] == before["version"] + 2


if __name__ == "__main__":
    main()
