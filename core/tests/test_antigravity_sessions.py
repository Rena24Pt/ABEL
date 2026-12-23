"""Synthetic hooks through the private relay, the notice socket and a real temporary desk."""

import json
import socket
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_ipc import Client
from test_sessions import Piped, report, running  # noqa: F401

from abel_core import agents, desk_line, guest, guest_hook, ipc, session_hook, sessions
from abel_core.attachments import Attachment
from abel_core.desk import Desk
from abel_core.desk_store import DeskError, DeskStore
from abel_core.objectives import Objective
from abel_core.tmux import Pane
from abel_core.workspace import AgentWindow, Workspace

ROOT = "abc12345-1234-4567-89ab-0123456789ab"
TOKEN = "a" * 32


@pytest.mark.parametrize("event", ["working", "done", "error"])
def test_ipc_accepts_each_registered_source(event):
    for source in sessions.SOURCES:
        line = json.dumps(dict(type="session", source=source, event=event, id=ROOT)).encode()
        assert isinstance(ipc._parse(line), ipc._SessionEvent), (source, event)


@pytest.fixture
def desk(running, tmp_path, monkeypatch):
    server, agent, _ = running
    tmux = Mock()
    tmux.panes.return_value = [Pane("t1", False, None, "bwrap", True)]
    server.desk = desk = Desk(DeskStore(tmp_path / "desk.db"), tmux, agent.audit, shell="/bin/sh", kinds=lambda: agents.BUILT_IN)
    desk.host = lambda: agent
    (tmp_path / "home/lab").mkdir()
    folder = str(tmp_path / "home/lab")
    project = desk.project_new(folder, "lab")
    row = desk.store.add_agent(project.id, "agy", "Antigravity 1", folder)
    desk.store.launch(row.name, TOKEN)
    desk.states.started(row.name)
    monkeypatch.setattr(agents, "login_path", lambda shell: "/synthetic")
    monkeypatch.setattr(agents, "found_at", lambda kind, path: f"{path}/{kind.program}")
    monkeypatch.setattr(desk, "_launch_agent", lambda row, program: (program, {}))
    yield desk
    desk.close()


def send(server, event, **fields):
    args = dict(source="antigravity", terminal="t1", launch=TOKEN, id=ROOT)
    return report(server, event=event, **(args | fields))


@pytest.fixture
def hook(running, desk, tmp_path):
    path = tmp_path / "relay"
    script = tmp_path / "guest.py"
    source = Path(guest.__file__).with_name("guest_hook.py").read_text()
    script.write_text(source.replace("/run/guest/abel-notify.sock", str(path)).replace("/opt/abel/own-branch", str(tmp_path / "absent")))

    def invoke(event, **fields):
        args = guest.AGY_HOOKS[event][0]["command"].split()[1:]
        payload = dict(cwd="/work/lab", conversationId=ROOT, rootConversationId=ROOT, lastUserInput="private")
        result = subprocess.run([sys.executable, "-I", str(script), *args], input=json.dumps(payload | fields),
                                capture_output=True, text=True, timeout=5, check=True)
        assert json.loads(result.stdout) == {}
        return desk.states.of("t1")[0]

    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        listener.listen()
        worker = threading.Thread(target=guest._relay, args=(listener, running[0].notify_path, "t1", TOKEN), daemon=True)
        worker.start()
        try:
            yield invoke
        finally:
            listener.shutdown(socket.SHUT_RDWR)
            worker.join(3)
            assert not worker.is_alive()


def test_guest_to_desk_and_notices(running, desk, hook, monkeypatch):
    server, agent, llm = running
    her = Client(server.path)
    her.until("hello")
    monkeypatch.setattr(sessions, "WORTH_TELLING_S", 0)
    assert hook("PreInvocation", conversationId="helper") == "starting"
    assert hook("PreInvocation") == "working"
    assert desk.store.terminal("t1").session == ROOT
    assert desk.view()["projects"][0]["terminals"][0]["state"] == "working"
    assert hook("PreInvocation") == "working"
    assert hook("Stop", conversationId="helper", terminationReason="ERROR") == "working"
    assert hook("Stop", terminationReason="NO_TOOL_CALL", fullyIdle=False) == "working"
    assert hook("Stop", terminationReason="NO_TOOL_CALL", fullyIdle=True) == "done"
    assert her.until("notice") == dict(type="notice", title="Antigravity 1", terminal="t1", text="Antigravity in lab is done.")
    assert hook("Stop", terminationReason="NO_TOOL_CALL", fullyIdle=True) == "done"
    assert hook("PreInvocation") == "working"
    assert hook("Stop", terminationReason="ERROR") == "error"
    assert her.until("notice")["text"] == "Antigravity in lab stopped with an error."
    assert not server.sessions.line(0) and not llm.calls and not agent.history
    her.close()


def test_session_start_saves_only_a_proven_root(desk, hook):
    for bad in (None, "", 42, "default", "--help", "x" * 81):
        hook("PreInvocation", conversationId=bad, rootConversationId=bad)
    hook("SessionStart", conversationId="helper")
    hook("PreInvocation", rootConversationId="")
    assert desk.store.terminal("t1").session == "" and desk.states.of("t1")[0] == "starting"
    assert hook("SessionStart") == "starting"
    assert desk.store.terminal("t1").session == ROOT


@pytest.mark.parametrize("reason, expected", [
    ("NO_TOOL_CALL", "done"), ("ERROR", "error"),
    ("USER_CANCELED", "stopped"), ("MAX_INVOCATIONS", "stopped"),
    ("MAX_FORCED_INVOCATIONS", "stopped"), ("MAX_TOKEN_BUDGET_EXCEEDED", "stopped"),
    ("TERMINAL_STEP_TYPE", "stopped"), ("TERMINAL_CUSTOM_HOOK", "stopped"),
    ("INJECTED_RESPONSE", "stopped"), ("FUTURE_REASON", "stopped"), (None, "stopped"), ([], "stopped"),
])
def test_stop_classification_is_shared_by_guest_and_external_hooks(reason, expected, hook, running, desk, capsys, monkeypatch):
    server = running[0]
    monkeypatch.delenv("ABEL_TERMINAL", raising=False)
    monkeypatch.setattr(sessions, "WORTH_TELLING_S", 0)
    fields = dict(terminationReason=reason, fullyIdle=True)
    data = dict(conversationId=ROOT, rootConversationId=ROOT, **fields)
    assert guest_hook.antigravity_event("done", data) == (expected, ROOT)
    assert hook("PreInvocation") == "working"
    hook("Stop", **fields)
    state = "unknown" if expected == "stopped" else expected
    assert desk.view()["projects"][0]["terminals"][0]["state"] == state
    for event in ("working", "done", "done"):
        session_hook.session([event, "--source", "antigravity"], stdin=Piped(json.dumps(data)))
        assert capsys.readouterr().out == "{}\n"
    assert server.sessions.counts(0) == (0, 0)
    assert server.sessions.state("antigravity", ROOT) == expected
    if expected == "stopped":
        send(server, "done")  # late success without a fresh invocation
        with pytest.raises(DeskError):
            desk.compose_send("t1", "draft", sure=True)
        desk.tmux.paste.assert_not_called()
        ready(server, desk)


@pytest.mark.parametrize("idle", [None, 0, 1, "true", {}, []])
def test_stop_requires_a_literal_true(idle):
    data = dict(conversationId=ROOT, rootConversationId=ROOT, terminationReason="NO_TOOL_CALL", fullyIdle=idle)
    assert guest_hook.antigravity_event("done", data) == ("stopped", ROOT)


def test_missing_stop_fields_revoke_previous_readiness_and_errors_still_report(hook, desk):
    hook("PreInvocation")
    assert hook("Stop", terminationReason="NO_TOOL_CALL", fullyIdle=True) == "done"
    hook("Stop", fullyIdle=True)
    assert desk.states.of("t1")[0] != "done"
    hook("PreInvocation")
    hook("Stop", terminationReason="NO_TOOL_CALL")
    assert desk.states.of("t1")[0] != "done"
    assert hook("Stop", terminationReason="ERROR") == "error"


@pytest.mark.parametrize("event", ["done", "error"])
def test_stop_first_duplicates_and_late_reports(running, desk, event):
    server = running[0]
    assert send(server, event)["type"] == "session_done"
    before = desk.states.of("t1")
    assert before[0] == event and desk.store.terminal("t1").session == ROOT
    send(server, event)
    send(server, "started")
    send(server, "done")
    assert desk.states.of("t1") == before and desk.store.terminal("t1").session == ROOT
    assert send(server, "working")["type"] == "session_done"
    assert desk.states.of("t1")[0] == "working"


def ready(server, desk):
    for event in ("working", "done"):
        assert send(server, event)["type"] == "session_done"
    assert desk.states.of("t1")[0] == "done"
    desk.tmux.typed_outside.return_value = 0
    desk.tmux.takes_a_block.return_value = True
    desk.tmux.enter.return_value = True


@pytest.mark.parametrize("event", ["started", "working", "done", "error", "stopped"])
def test_root_conflict_blocks_every_followup_until_exact_relaunch(running, desk, event):
    server, agent, _ = running
    ready(server, desk)
    desk.states.typed("t1")
    with pytest.raises(DeskError) as half:
        desk.compose_send("t1", "draft")
    assert half.value.code == "half_typed"
    assert send(server, event, id="other", launch="b" * 32)["code"] == "denied"
    assert desk.states.of("t1")[0] == "done"
    her = Client(server.path)
    her.until("hello")
    assert send(server, event, id="other")["type"] == "session_done"
    assert desk.states.of("t1")[0] != "done"
    assert "Open again" in her.until("notice")["text"]
    her.close()
    for root in ("other", ROOT):
        for late in ("started", "working", "done", "done"):
            send(server, late, id=root)
    assert desk.store.terminal("t1").session == ROOT
    assert desk.view()["projects"][0]["terminals"][0]["state"] == "unknown"
    for sure in (False, True):
        with pytest.raises(DeskError, match="Open again"):
            desk.compose_send("t1", "draft", sure=sure)
    with pytest.raises(DeskError, match="Open again"):
        desk.terminal_image("t1", Attachment("picture", "image/png", b"fixture"))
    assert not desk.homes.exists()
    plan = desk.plans.accept(1, 0, "Goal", [Objective("O1", "Work", "Goal", ("checked",), ())])
    assert desk.handoff_card(1, "O1")["running"][0]["why"]
    with pytest.raises(DeskError) as refused:
        desk.handoff(1, "O1", plan.revision, "brief", terminal="t1", sure=True)
    assert refused.value.code == "not_ready" and not desk.plans.working()
    desk.tmux.paste.assert_not_called()
    desk.tmux.enter.assert_not_called()

    # A new core attached to the same live pane cannot rely on delayed A events either.
    again = Desk(DeskStore(desk.store.path), desk.tmux, agent.audit, shell="/bin/sh", kinds=desk._kinds)
    again.host = desk.host
    again._launch_agent = desk._launch_agent
    server.desk = again
    try:
        for late in ("started", "working", "done"):
            send(server, late)
        with pytest.raises(DeskError, match="Open again"):
            again.compose_send("t1", "draft", sure=True)
        again.tmux.paste.assert_not_called()
        again.tmux.panes.return_value = []
        again.terminal_again("t1")
        assert again.tmux.start.call_args.args[2] == ["/synthetic/agy", "--conversation", ROOT]
        again.tmux.panes.return_value = [Pane("t1", False, None, "bwrap", True)]
        assert send(server, "working", id="other")["code"] == "denied"
        for good in ("started", "working", "done"):
            assert send(server, good, launch=again.store.launch("t1"))["type"] == "session_done"
        assert again.compose_send("t1", "safe")["sent"]
        again.tmux.paste.assert_called_once_with("t1", "safe")
        again.tmux.enter.assert_called_once_with("t1")
    finally:
        again.close()


@pytest.mark.parametrize("when", ["before_paste", "before_enter"])
def test_identity_rechecked_during_delivery(running, desk, when):
    ready(running[0], desk)
    calls = 0

    def check(name):
        nonlocal calls
        calls += 1
        if calls == (1 if when == "before_paste" else 2):
            send(running[0], "working", id="other")
        return True

    desk.tmux.takes_a_block.side_effect = check
    if when == "before_paste":
        with pytest.raises(DeskError):
            desk.compose_send("t1", "draft", sure=True)
        desk.tmux.paste.assert_not_called()
    else:
        assert not desk.compose_send("t1", "draft", sure=True)["sent"]
        desk.tmux.paste.assert_called_once()
    desk.tmux.enter.assert_not_called()


def test_even_rate_limited_conflict_cannot_leave_late_readiness(running, desk, monkeypatch):
    server = running[0]
    ready(server, desk)
    with monkeypatch.context() as limit:
        limit.setattr(ipc, "SESSION_EVENTS_PER_MINUTE", 0)
        assert send(server, "working", id="other")["code"] == "too_many"
    send(server, "working")
    send(server, "done")
    with pytest.raises(DeskError):
        desk.compose_send("t1", "draft", sure=True)
    desk.tmux.paste.assert_not_called()


def test_bad_identity_or_unavailable_signal_cannot_change_a_terminal(running, desk):
    server = running[0]
    for fields in (dict(source="agy"), dict(source="other"), dict(source=None), dict(prompt="private"),
                   dict(id="default"), dict(id="--help"), dict(id=""), dict(id="x" * 81), dict(id=None)):
        assert send(server, "working", **fields)["code"] == "bad_message"
    for event in ("waiting", "gone", "unknown"):
        assert send(server, event)["code"] == "bad_message"
    for source in ("codex", "claude-code"):
        for event in ("started", "stopped"):
            assert send(server, event, source=source)["code"] == "bad_message"
    for fields in (dict(launch="b" * 32), dict(terminal="t9"), dict(source="codex"), dict(source="claude-code")):
        assert send(server, "working", **fields)["code"] == "denied"
    assert report(server, source="antigravity", terminal="t1", id=ROOT, event="done")["code"] == "denied"
    assert desk.states.of("t1")[0] == "starting" and desk.store.terminal("t1").session == ""
    assert not server.sessions.line(0)


def test_guest_cannot_supply_a_new_launch_or_terminal(running, desk, hook, tmp_path):
    desk.store.launch("t1", "b" * 32)
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(3)
        conn.connect(str(tmp_path / "relay"))
        forged = dict(event="working", source="antigravity", id=ROOT, project="lab", launch="b" * 32, terminal="t2", agent="pid:30")
        conn.sendall(json.dumps(forged).encode() + b"\n")
        assert json.loads(conn.recv(1024))["code"] == "denied"
    assert desk.store.terminal("t1").session == "" and desk.states.of("t1")[0] == "starting"
    assert not running[0].sessions.line(0)


def test_reopening_does_not_inherit_the_previous_error_notice(running, desk):
    server = running[0]
    her = Client(server.path)
    her.until("hello")
    send(server, "error")
    first = her.until("notice")
    desk.tmux.panes.return_value = []
    desk.terminal_again("t1")
    launch = desk.store.launch("t1")
    assert send(server, "error", launch=launch)["type"] == "session_done"
    assert her.until("notice") == first
    her.close()


@pytest.mark.parametrize("key, flag", [("agy", "--conversation"), ("codex", "resume"), ("claude", "--resume")])
def test_reopen_after_restart_uses_exact_persisted_id_and_rotates_launch(running, desk, key, flag):
    server = running[0]
    kind = agents.BUILT_IN[key]
    row = desk.store.terminal("t1")
    if key != "agy":
        desk.store.drop(row.name)
        row = desk.store.add_agent(row.project, key, kind.name, row.folder)
        desk.store.launch(row.name, TOKEN)
    for event in ("working", "done"):
        assert send(server, event, terminal=row.name, source=kind.source)["type"] == "session_done"
    desk.store.ended(row.name, 0)
    desk.store = DeskStore(desk.store.path)
    assert send(server, "working", terminal=row.name, source=kind.source)["code"] == "denied"
    assert desk.store.terminal(row.name).session == ROOT
    desk.terminal_again(row.name)
    assert desk.tmux.start.call_args.args[2] == [f"/synthetic/{kind.program}", flag, ROOT]
    assert desk.store.launch(row.name) != TOKEN
    assert send(server, "done", terminal=row.name, source=kind.source)["code"] == "denied"
    assert desk.states.of(row.name)[0] == "starting"
    if key == "agy":
        send(server, "working", launch=desk.store.launch(row.name), id="another")
        assert desk.store.terminal(row.name).session == ROOT


@pytest.mark.parametrize("missing", ["", "default", "--help", "a" * 81])
def test_open_again_refuses_without_an_exact_id_and_keeps_old_pane(desk, missing):
    desk.store.in_session("t1", missing)
    desk.store.ended("t1", 0)
    row = desk.store.terminal("t1")
    other = desk.store.add_agent(row.project, "agy", "Antigravity 2", row.folder)
    desk.store.in_session(other.name, ROOT)
    desk.store.ended(other.name, 0)
    link = Mock()
    link.read.return_value = None
    desk_line.DeskLine(desk, link).run(desk_line.parse(b'{"type":"terminal_again","terminal":"t1"}'))
    reply = link.send.call_args.args[0]
    assert reply["type"] == "error" and "conversation ID" in reply["message"]
    assert desk.store.terminal("t1") == row and desk.store.launch("t1") == TOKEN
    desk.tmux.kill.assert_not_called()
    desk.tmux.start.assert_not_called()


@pytest.mark.parametrize("resume", [None, (), ("--continue",)])
def test_non_exact_resume_configuration_is_refused(desk, resume):
    kind = replace(agents.BUILT_IN["agy"], resume=resume)
    assert agents.argv(kind, "/synthetic") == ["/synthetic/agy"]
    with pytest.raises(DeskError, match="--conversation"):
        agents.argv(kind, "/synthetic", resume=ROOT)


def test_external_hook_and_workspace_use_the_same_source(running, desk, tmp_path, monkeypatch, capsys):
    server = running[0]
    monkeypatch.setenv("ABEL_AGENT", "pid:30")
    monkeypatch.delenv("ABEL_TERMINAL", raising=False)
    desk.workspace = Workspace(lambda: None, proc=tmp_path)
    (tmp_path / "30").mkdir()
    desk.workspace._windows = [AgentWindow(1, "a", "", "", 1, 1, False, "pid:30")]
    data = dict(conversationId=ROOT, rootConversationId=ROOT, cwd="/work/lab", terminationReason="NO_TOOL_CALL", fullyIdle=True)
    her = Client(server.path)
    her.until("hello")
    session_hook.session(["working", "--source", "antigravity"], stdin=Piped(json.dumps(data | {"conversationId": "helper"})))
    assert capsys.readouterr().out == "{}\n" and not server.sessions.line(0)
    for event in ("working", "done"):
        session_hook.session([event, "--source", "antigravity"], stdin=Piped(json.dumps(data)))
        assert capsys.readouterr().out == "{}\n"
        assert desk.workspace.outside() == [dict(agent="pid:30", name="Antigravity", state=event, project="lab", ended=False)]
        assert her.until("code_sessions")["line"] == ("Antigravity is working in lab" if event == "working" else "")
    for reason in ("USER_CANCELED", "NO_TOOL_CALL"):
        session_hook.session(["done", "--source", "antigravity"], stdin=Piped(json.dumps(data | {"terminationReason": reason})))
        assert desk.workspace.outside()[0]["state"] == "unknown"
    her.close()
