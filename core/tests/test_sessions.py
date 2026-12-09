"""Tests for mirroring other agents' sessions (phase 10): the table and what is worth telling."""

from __future__ import annotations

import pytest

from kiri_core.sessions import FORGET_AFTER_S, MAX_SESSIONS, WORTH_TELLING_S, Sessions, clean_project


def test_a_session_at_work_is_shown_and_not_announced() -> None:
    s = Sessions()
    assert s.update("claude-code", "abc", "working", "Mr. Kiri", 0.0) is None
    assert s.line(1.0) == "Claude Code is working in Mr. Kiri" and s.counts(1.0) == (1, 0)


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
    s.update("claude-code", "a", "working", "kiri", 0.0)
    s.update("claude-code", "b", "working", "notes", 0.0)
    s.update("codex", "c", "working", "demo", 0.0)
    s.update("claude-code", "b", "waiting", "notes", 1.0)
    assert s.counts(2.0) == (2, 1)
    assert s.line(2.0) == "Claude Code in notes needs your OK · Claude Code is working in kiri · Codex is working in demo"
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
    assert clean_project("Mr. Kiri") == "Mr. Kiri"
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

from kiri_core import cli, ipc, session_hook, sessions  # noqa: E402
from kiri_core.agent import Agent, build_registry  # noqa: E402
from kiri_core.audit import AuditLog  # noqa: E402
from kiri_core.ipc import IpcServer  # noqa: E402
from kiri_core.permissions import Policy  # noqa: E402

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
    server = IpcServer(agent, tmp_path / "kiri.sock", notify_path=tmp_path / "kiri-notify.sock")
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


def test_the_hook_command_is_quiet_when_mr_kiri_is_not_running(tmp_path: Path, monkeypatch, capsys) -> None:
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
    code = "import sys; import kiri_core.session_hook; print(sorted(m for m in sys.modules if m.startswith(('pydantic', 'openai', 'kiri_core.'))))"
    loaded = subprocess.run([_sys.executable, "-c", code], capture_output=True, text=True, timeout=30).stdout
    assert loaded.strip() == "['kiri_core.session_hook']"  # nothing heavy comes along
    assert cli.main(["session", "working"]) == 0
