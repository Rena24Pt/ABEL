"""Tests for mirroring other agents' sessions (phase 10): the table and what is worth telling."""

from __future__ import annotations

import pytest
from adapter_lab import adapter, peer  # noqa: F401

from abel_core.sessions import FORGET_AFTER_S, MAX_SESSIONS, WORTH_TELLING_S, Sessions, clean_project


def test_a_session_at_work_is_shown_and_not_announced() -> None:
    s = Sessions()
    assert s.update("claude-code", "abc", "working", "ABEL", 0.0) is None
    assert s.line(1.0) == "Claude Code is working in ABEL" and s.counts(1.0) == (1, 0)


def test_waiting_for_the_user_is_always_told_once() -> None:
    s = Sessions()
    s.update("claude-code", "abc", "working", "demo", 0.0)
    assert s.update("claude-code", "abc", "waiting", "demo", 5.0) == "Claude Code in demo needs your OK."
    assert s.update("claude-code", "abc", "waiting", "demo", 6.0) is None  # the same state again: no second card
    assert s.line(7.0) == "Claude Code in demo needs your OK" and s.counts(7.0) == (0, 1)
    assert s.update("claude-code", "abc", "working", "demo", 9.0) is None  # the user answered: back to work


def test_done_is_told_only_after_real_work() -> None:
    s = Sessions()
    s.update("claude-code", "abc", "working", "demo", 0.0)
    assert s.update("claude-code", "abc", "done", "demo", 10.0) is None  # a quick answer: not worth a word
    s.update("claude-code", "abc", "working", "demo", 20.0)
    assert s.update("claude-code", "abc", "done", "demo", 20.0 + WORTH_TELLING_S) == "Claude Code in demo is done."
    assert s.line(200.0) == "" and s.counts(200.0) == (0, 0)


def test_a_question_in_the_middle_does_not_restart_the_clock() -> None:
    s = Sessions()
    s.update("claude-code", "abc", "working", "demo", 0.0)
    s.update("claude-code", "abc", "waiting", "demo", 30.0)
    s.update("claude-code", "abc", "working", "demo", 40.0)
    assert s.update("claude-code", "abc", "done", "demo", 50.0) == "Claude Code in demo is done."  # 50 s of one piece of work


def test_an_error_is_told_and_a_session_that_ends_is_forgotten() -> None:
    s = Sessions()
    s.update("codex", "x1", "working", "demo", 0.0)
    assert s.update("codex", "x1", "error", "demo", 3.0) == "Codex in demo stopped with an error."
    s.update("codex", "x1", "working", "demo", 5.0)
    assert s.update("codex", "x1", "gone", "demo", 6.0) is None and s.line(7.0) == ""
    assert s.update("codex", "never-seen", "done", "demo", 8.0) is None  # done without work: nothing to say


def test_several_sessions_are_told_apart_and_summed_up() -> None:
    s = Sessions()
    s.update("claude-code", "a", "working", "abel", 0.0)
    s.update("claude-code", "b", "working", "notes", 0.0)
    s.update("codex", "c", "working", "demo", 0.0)
    s.update("claude-code", "b", "waiting", "notes", 1.0)
    assert s.counts(2.0) == (2, 1)
    assert s.line(2.0) == "Claude Code in notes needs your OK · Claude Code is working in abel · Codex is working in demo"
    for n in range(6):
        s.update("claude-code", f"more{n}", "working", f"p{n}", 3.0)
    assert s.line(4.0).endswith("and 5 more")  # one waiting and three working are named; five more are counted


def test_a_session_not_heard_from_is_dropped_and_the_table_has_a_limit() -> None:
    s = Sessions()
    s.update("claude-code", "old", "working", "demo", 0.0)
    assert s.line(FORGET_AFTER_S + 1) == ""
    for n in range(MAX_SESSIONS + 5):
        s.update("claude-code", f"s{n}", "working", "demo", 10.0)
    assert s.counts(11.0)[0] == MAX_SESSIONS


@pytest.mark.parametrize(("source", "session_id", "state"), [
    ("cursor", "a", "working"), ("claude-code", "", "working"), ("claude-code", "a b", "working"), ("claude-code", "../x", "working"),
    ("claude-code", "x" * 81, "working"), ("claude-code", "a", "thinking"), ("claude-code", 5, "working"), ("claude-code", "a", ""),
])  # fmt: skip
def test_reports_that_are_not_reports_change_nothing(source, session_id, state) -> None:
    s = Sessions()
    assert s.update(source, session_id, state, "demo", 0.0) is None and s.line(1.0) == ""


def test_a_project_name_is_shown_plainly() -> None:
    assert clean_project("ABEL") == "ABEL"
    assert clean_project("a/b\\c\n\x1b[31mred") == "abc[31mred"
    assert clean_project("x" * 100) == "x" * 40
    for nothing in ["", "   ", None, 5, "\n\t"]:
        assert clean_project(nothing) == "a project"
    s = Sessions()
    s.update("claude-code", "a", "working", "", 0.0)
    assert s.update("claude-code", "a", "waiting", None, 1.0) == "Claude Code in a project needs your OK."
    s.update("claude-code", "b", "working", "demo", 0.0)
    assert s.update("claude-code", "b", "waiting", "", 1.0) == "Claude Code in demo needs your OK."  # the name it gave before is kept


# --- through the core, to the avatar ---------------------------------------------------------------


import io  # noqa: E402
import json  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
from pathlib import Path  # noqa: E402

from abel_core import cli, ipc, session_hook, sessions  # noqa: E402
from abel_core.agent import Agent, build_registry  # noqa: E402
from abel_core.audit import AuditLog  # noqa: E402
from abel_core.ipc import IpcServer  # noqa: E402
from abel_core.permissions import Policy  # noqa: E402

from fakes import FakeLLM  # noqa: E402
from test_ipc import Client  # noqa: E402


@pytest.fixture
def running(tmp_path: Path, monkeypatch):
    (tmp_path / "home").mkdir()
    (tmp_path / "etc").mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    llm = FakeLLM()
    agent = Agent(llm, build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy)
    server = IpcServer(agent, tmp_path / "abel.sock", notify_path=tmp_path / "abel-notify.sock")
    server.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, agent, llm
    server.close()


def report(server: IpcServer, **fields) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(server.notify_path))
        sock.sendall(json.dumps({"type": "session", **fields}).encode() + b"\n")
        return json.loads(sock.recv(65536).split(b"\n")[0])


def test_the_avatar_is_told_who_is_at_work_and_gets_a_word_when_it_matters(running) -> None:
    server, agent, llm = running
    her = Client(server.path)
    her.until("hello")
    assert report(server, source="claude-code", event="working", id="abc", project="demo") == {"type": "session_done", "shown": True}
    assert her.until("code_sessions") == {"type": "code_sessions", "line": "Claude Code is working in demo", "working": 1, "waiting": 0}
    report(server, source="claude-code", event="waiting", id="abc", project="demo")
    assert her.until("code_sessions")["waiting"] == 1
    assert her.until("notice") == {"type": "notice", "text": "Claude Code in demo needs your OK.", "title": "At work elsewhere"}
    report(server, source="claude-code", event="gone", id="abc")
    assert her.until("code_sessions") == {"type": "code_sessions", "line": "", "working": 0, "waiting": 0}
    assert llm.calls == [] and agent.history == []  # a report asks no model anything
    her.close()


def test_an_avatar_that_connects_later_learns_who_is_at_work(running) -> None:
    server, _, _ = running
    assert report(server, source="codex", event="working", id="s1", project="demo")["shown"] is False
    her = Client(server.path)
    her.until("hello")
    assert her.until("code_sessions")["line"] == "Codex is working in demo"
    her.close()


@pytest.mark.parametrize("fields", [
    {"source": "cursor", "event": "working", "id": "a"}, {"source": "claude-code", "event": "typing", "id": "a"},
    {"source": "claude-code", "event": "working"}, {"source": "claude-code", "event": "working", "id": ""},
    {"source": "claude-code", "event": "working", "id": "a", "prompt": "what the user typed"},  # nothing but the state is accepted
    {"source": "claude-code", "event": "working", "id": "a", "project": "x" * 201},
])  # fmt: skip
def test_a_report_with_anything_else_in_it_is_refused(running, fields) -> None:
    server, _, _ = running
    assert report(server, **fields)["type"] == "error"
    assert server.sessions.line(0.0) == ""


def test_a_flood_of_reports_is_cut_off(running, monkeypatch) -> None:
    server, _, _ = running
    monkeypatch.setattr(ipc, "SESSION_EVENTS_PER_MINUTE", 3)
    answers = [report(server, source="claude-code", event="working", id=f"s{n}")["type"] for n in range(5)]
    assert answers == ["session_done"] * 3 + ["error"] * 2


# --- the command a hook calls ------------------------------------------------------------------------


class Piped(io.StringIO):
    def isatty(self) -> bool:
        return False


def test_the_hook_command_reports_only_state_id_and_folder_name(running, capsys) -> None:
    server, _, _ = running
    hook_input = {"session_id": "0b1c-2d", "cwd": "/srv/work/My Project/", "hook_event_name": "UserPromptSubmit",
                  "prompt": "a private question about my thesis", "transcript_path": "/srv/work/.claude/x.jsonl"}  # fmt: skip
    assert session_hook.session(["working"], stdin=Piped(json.dumps(hook_input))) == 0
    assert server.sessions.line(0.0).endswith("Claude Code is working in My Project")
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""  # a hook's output can end up in the agent's context: there is none
    assert "thesis" not in json.dumps([vars(s) for s in server.sessions._table.values()])
    assert session_hook.session(["waiting", "--source", "codex", "--project", "demo"], stdin=Piped("")) == 0
    assert "Codex in demo needs your OK" in server.sessions.line(0.0)


@pytest.mark.parametrize("args", [[], ["dancing"], ["working", "--source"], ["working", "--source", "cursor"], ["working", "--project"]])
def test_the_hook_command_never_fails_and_never_speaks(running, capsys, args) -> None:
    assert session_hook.session(args, stdin=Piped("not json at all {")) == 0
    assert session_hook.session(args, stdin=Piped('["a list"]')) == 0
    assert capsys.readouterr() == ("", "")


def test_the_hook_command_is_quiet_when_mr_abel_is_not_running(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "nowhere"))
    assert session_hook.session(["working"], stdin=Piped("{}")) == 0
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert session_hook.session(["working"], stdin=Piped("{}")) == 0
    assert capsys.readouterr() == ("", "")
    assert sessions.STATES == ("working", "waiting", "done", "error", "gone")


def test_the_hook_command_is_light_and_agrees_with_the_core_on_the_socket() -> None:
    import subprocess
    import sys as _sys

    assert session_hook.NOTIFY_SOCKET_NAME == ipc.NOTIFY_SOCKET_NAME
    code = "import sys; import abel_core.session_hook; print(sorted(m for m in sys.modules if m.startswith(('pydantic', 'openai', 'abel_core.'))))"
    loaded = subprocess.run([_sys.executable, "-c", code], capture_output=True, text=True, timeout=30).stdout
    assert loaded.strip() == "['abel_core.markers', 'abel_core.session_hook']"  # nothing heavy comes along (markers: re only)
    assert cli.main(["session", "working"]) == 0


# --- an agent in one of ABEL's terminals --------------------------------------------------------------


class OneAgent:
    """As much of a desk as a report needs."""

    def __init__(self) -> None:
        from abel_core.agents import States

        self.states, self.seen, self.host, self.bells = States(), [], None, 0
        self.states.started("t7")

    def report(self, name, source, session, event):
        if name != "t7":
            return None
        self.states.report(name, session, event)
        self.seen.append(event)
        return "Codex 1", "Codex in lab needs your OK." if event == "waiting" else None

    def changed(self) -> None:
        self.bells += 1


def test_a_report_from_a_terminal_goes_to_the_desk_and_its_notice_says_which(running) -> None:
    server, her = running[0], Client(running[0].path)
    her.until("hello")
    server.desk = OneAgent()
    report(server, source="codex", event="waiting", id="a", project="x", terminal="t7")
    assert her.until("notice") == {"type": "notice", "text": "Codex in lab needs your OK.", "title": "Codex 1", "terminal": "t7"}
    assert server.sessions.line(0.0) == ""  # it is on the list, and not "at work elsewhere" too
    report(server, source="codex", event="working", id="b", project="x", terminal="t8")  # started by hand in a shell of ABEL's
    assert "Codex is working in x" in server.sessions.line(0.0)


def test_a_flood_of_tools_never_hides_a_question(running, monkeypatch) -> None:
    server = running[0]
    server.desk = desk = OneAgent()
    monkeypatch.setattr(ipc, "SESSION_EVENTS_PER_MINUTE", 3)
    for _ in range(200):
        assert report(server, source="codex", event="working", id="a", terminal="t7")["type"] == "session_done"
    report(server, source="codex", event="waiting", id="a", terminal="t7")
    assert desk.states.of("t7")[0] == "waiting" and desk.seen == ["working", "waiting"]
    report(server, source="codex", event="working", id="a", terminal="t7")
    assert report(server, source="codex", event="waiting", id="a", terminal="t7")["code"] == "too_many"
    assert desk.states.of("t7")[0] == "unknown" and desk.bells == 1  # a report was lost: what stood there may be wrong


@pytest.mark.parametrize(("value", "sent"), [("t7", "t7"), ("", None), ("7", None), ("t", None), ("t7;x", None), ("t" + "1" * 30, None)])
def test_the_hook_says_in_which_terminal_it_runs(running, monkeypatch, value, sent) -> None:
    seen = []
    monkeypatch.setattr(running[0], "_session_event", lambda message: seen.append(message) or {"type": "session_done", "shown": False})
    monkeypatch.setenv("ABEL_TERMINAL", value)
    session_hook.session(["working"], io.StringIO('{"session_id": "a"}'))
    assert seen[0].terminal == sent


def test_retired_worker_needs_a_new_slot_and_the_exact_thread(peer):
    from test_runs import observe, refused, send

    lab = peer(adapter())
    d = lab.d
    manual = [d.add_agent(1, "fake", str(i), f"/m{i}") for i in range(2)]
    t = lab.turn(checkout="held")
    lab.emit(t, 1, "executing")
    with refused("not_quiescent"):
        d.exited(t, lab.target(t), 0, retire=True)
    lab.emit(t, 2, "usage", inputs=100, outputs=4)
    lab.emit(t, 3, "completed")
    with refused("full"):
        d.add_agent(1, "fake", "third", "/m3")
    d.exited(t, lab.target(t), 0, retire=True)
    third = d.add_agent(1, "fake", "third", "/m3")
    observe(d, t, "writers_gone", lab.target(t))
    d.close()
    d = lab.open()
    with refused("full"):
        lab.start(checkout="held", resume=t.effect)
    d.ended(third.name, 0)
    with refused("unproven_thread"):
        lab.start(checkout="other", resume=t.effect)
    resumed = lab.start(checkout="held", resume=t.effect)
    assert len(lab.calls) == 2
    thread = send(d, resumed)
    turn = send(d, resumed)
    assert lab.target(thread) == turn.thread == t.thread
    assert t.launch != turn.launch and lab.target(turn) != lab.target(t)
    lab.emit(turn, 1, "executing")
    lab.emit(turn, 2, "usage", inputs=101, outputs=9)
    assert json.loads(d.inspect(resumed)["events"][-1]["metadata"])["delta"] == [1, 5]
    assert all(d.terminal(row.name) == row for row in manual)
