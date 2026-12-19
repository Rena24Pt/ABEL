import base64
import json
import time

import pytest
from conftest import wait_for
from fakes import calls, text
from test_ipc import Client, home, next_avatar, policy, start  # noqa: F401

from abel_core.audit import AuditLog
from abel_core.desk import Desk
from abel_core.desk_store import DeskStore


@pytest.fixture
def desk(tmp_path, tmux):
    (tmp_path / "lab").mkdir()
    return Desk(DeskStore(tmp_path / "desk.db"), tmux, AuditLog(tmp_path / "audit.jsonl"), shell="/bin/sh")


@pytest.fixture
def lab_shell(desk, tmp_path):
    return desk.terminal_in(str(tmp_path / "lab")).name


class Second(Client):
    """A connection beside the avatar's."""

    def ask(self, **message) -> dict:
        self.send(message)
        return self.read()


@pytest.fixture
def up(start, desk, tmp_path):  # noqa: F811
    """A core with a desk, its avatar connected, and a desk line."""

    def _up(*script, **kw):
        server, agent, path = start(*script, desk=desk, notify_path=tmp_path / "notify.sock", **kw)
        her = Client(path)
        her.until("hello")
        return server, path, her, Second(path)

    return _up


def typed(words: str) -> dict:
    return {"in": base64.b64encode(words.encode()).decode()}


def read_until(stream, needle: bytes) -> bytes:
    got = b""
    while needle not in got:
        message = stream.read()
        assert message is not None and "end" not in message, got[-300:]
        got += base64.b64decode(message.get("out", ""))
    return got


def open_stream(path, name):
    stream = Second(path)
    stream.send({"type": "terminal_stream", "terminal": name, "columns": 80, "rows": 24})
    return stream


def shell(line, tmp_path) -> str:
    project = line.ask(type="project_new", folder=str(tmp_path / "lab"), name="")["projects"][0]["id"]
    return line.ask(type="terminal_new", project=project, kind="shell", title="", command="")["new"]


def test_a_shell_from_start_to_close(up, tmp_path):
    _, path, _, line = up()
    assert line.ask(type="desk_get") == {"type": "desk", "away": False, "projects": [], "found": []}
    name = shell(line, tmp_path)
    stream = open_stream(path, name)
    stream.send(typed("echo W''ORD\r"))
    read_until(stream, b"WORD")
    row = line.ask(type="terminal_rename", terminal=name, title="box")["projects"][0]["terminals"][0]
    assert (row["id"], row["title"]) == (name, "box")
    assert line.ask(type="terminal_close", terminal=name, sure=True)["projects"][0]["terminals"] == []
    while (message := stream.read()) and "end" not in message:
        pass
    assert message == {"end": None} and stream.read() is None
    assert line.ask(type="project_forget", project=1)["projects"] == []


def test_moving_and_another_one_like_it(up, tmp_path):
    _, _, _, line = up()
    name = shell(line, tmp_path)
    (tmp_path / "web").mkdir()
    web = line.ask(type="project_new", folder=str(tmp_path / "web"))["projects"][1]["id"]
    told = line.ask(type="terminal_move", terminal=name, project=web)
    assert [[one["id"] for one in project["terminals"]] for project in told["projects"]] == [[], [name]]
    assert (gone := line.ask(type="terminal_move", terminal=name, project=99))["code"] == "not_found" and gone["project"] == 99
    new = line.ask(type="terminal_like", terminal=name)
    assert [one["id"] for one in new["projects"][1]["terminals"]] == [name, new["new"]]
    assert line.ask(type="terminal_move", terminal=name, project="1")["code"] == "bad_message"


def test_the_desk_answers_while_she_thinks_and_while_a_card_is_open(up, tmp_path):
    _, path, her, line = up(calls(("add_note", {"text": "dentist on Monday"})), text("Saved."))
    name = shell(line, tmp_path)
    stream = open_stream(path, name)
    stream.send(typed("seq 99999999\r"))  # and a flood beside it
    her.send({"type": "user_message", "text": "note: dentist on Monday"})
    card = her.until("confirm_request")
    assert line.ask(type="desk_get")["projects"][0]["terminals"][0]["id"] == name
    her.send({"type": "confirm_response", "id": card["id"], "approved": True})
    assert her.until("assistant_message")["text"] == "Saved."


def test_a_second_avatar_is_still_told_busy(up):
    _, path, *_ = up()
    for first in (None, {"type": "user_message", "text": "hi"}, b"\xff", {"type": "watch", "on": True}):
        second = Second(path)
        if first is not None:
            second.send(first)
        assert second.read() == {"type": "error", "code": "busy", "message": "Another avatar is already connected."}
        assert second.read() is None


def test_a_terminal_that_is_first_after_a_restart_does_not_take_her_place(start, desk, lab_shell):  # noqa: F811
    _, _, path = start(desk=desk)
    for first in ({"type": "terminal_stream", "terminal": lab_shell, "columns": 80, "rows": 24}, {"type": "desk_watch", "on": True}):
        early = Second(path)
        early.send(first)
        while (message := early.read()) is not None:  # it is closed, and not left waiting
            assert message["type"] in ("hello", "brain", "error")
    her = Client(path)
    wait_for(lambda: her.until("hello"))
    stream = open_stream(path, lab_shell)
    stream.send(typed("echo W''ORD\r"))
    read_until(stream, b"WORD")


def test_no_stream_and_no_desk_without_an_avatar(start, desk):  # noqa: F811
    _, _, path = start(desk=desk)
    for message in ({"type": "terminal_stream", "terminal": "t1", "columns": 80, "rows": 24}, {"type": "desk_get"}, {"type": "project_new", "folder": "/tmp", "name": ""}):
        alone = next_avatar(path)
        alone.send(message)
        assert alone.until("error")["code"] == "bad_message"
        alone.close()
    assert desk.store.projects() == []


def test_the_avatar_leaving_ends_the_rest_and_not_the_shells(up, desk, tmp_path):
    _, path, her, line = up()
    name = shell(line, tmp_path)
    stream = open_stream(path, name)
    read_until(stream, b"$")
    her.close()
    assert line.read() is None
    while stream.read() is not None:
        pass
    assert desk.view()["projects"][0]["terminals"][0]["ended"] is None
    wait_for(lambda: not desk._streams)
    next_avatar(path)  # and she may come back


def test_watching_sends_only_what_changed(up, tmp_path, monkeypatch):
    from abel_core import desk_line

    monkeypatch.setattr(desk_line, "WATCH_EVERY_S", 0.05)
    _, path, _, line = up()
    name = shell(line, tmp_path)
    assert line.ask(type="desk_watch", on=True)["type"] == "desk"
    stream = open_stream(path, name)
    read_until(stream, b"$")
    time.sleep(0.3)
    stream.send(typed("sleep 30\r"))
    states = []
    while not states or states[-1] != ("running", "sleep"):
        row = line.read()["projects"][0]["terminals"][0]
        states.append((row["state"], row["program"]))
    assert len(states) == len([s for n, s in enumerate(states) if n == 0 or states[n - 1] != s])  # each one something new
    line.sock.settimeout(0.5)
    with pytest.raises(TimeoutError):
        line.read()


def test_watching_stops(up, tmp_path, monkeypatch, desk):
    from abel_core import desk_line

    monkeypatch.setattr(desk_line, "WATCH_EVERY_S", 0.05)
    _, _, _, line = up()
    line.ask(type="desk_watch", on=True)
    line.ask(type="desk_watch", on=False)
    looked = []
    monkeypatch.setattr(desk, "view", lambda: looked.append(1) or {})
    time.sleep(0.3)
    assert looked == []


def test_a_watch_that_fails_ends_the_line(up, monkeypatch, desk):
    from abel_core import desk_line

    monkeypatch.setattr(desk_line, "WATCH_EVERY_S", 0.05)
    _, _, _, line = up()
    line.ask(type="desk_watch", on=True)

    def broken():
        raise RuntimeError("disk full")

    monkeypatch.setattr(desk, "view", broken)
    assert line.read() is None  # the window sees it, instead of showing an old desk for good


@pytest.mark.parametrize("message, code", [
    ({"type": "project_new", "folder": "/no/such/folder", "name": ""}, "bad_folder"),
    ({"type": "project_forget", "project": 9}, "not_found"),
    ({"type": "terminal_again", "terminal": "t9"}, "not_found"),
    ({"type": "terminal_new", "project": 9, "kind": "shell", "title": "", "command": ""}, "not_found"),
    ({"type": "terminal_new", "project": 1, "kind": "agent", "title": "", "command": ""}, "bad_message"),
    ({"type": "terminal_new", "project": True, "kind": "shell", "title": "", "command": ""}, "bad_message"),
    ({"type": "terminal_close", "terminal": "t1", "sure": "yes"}, "bad_message"),
    ({"type": "desk_get", "more": 1}, "bad_message"),
    ({"type": "user_message", "text": "hi"}, "bad_message"),
    (b"x", "bad_message"),
])  # fmt: skip
def test_an_error_says_what_and_the_line_goes_on(up, message, code):
    _, _, _, line = up()
    assert line.ask(type="desk_get")["type"] == "desk"
    line.send(message)
    answer = line.read()
    assert (answer["type"], answer["code"]) == ("error", code) and answer["message"]
    if isinstance(message, dict) and code == "not_found":
        assert {k: message[k] for k in ("terminal", "project") if k in message}.items() <= answer.items()
    assert line.ask(type="desk_get")["type"] == "desk"


@pytest.mark.parametrize("bad", ["7", "t0", "t7;kill-server", "=t7", "t7\n", "", 7, "t" + "9" * 10])
def test_a_terminal_is_named_exactly(up, bad):
    _, path, _, line = up()
    line.ask(type="desk_get")
    assert line.ask(type="terminal_close", terminal=bad, sure=True)["code"] == "bad_message"
    stream = open_stream(path, bad)
    assert stream.read()["code"] == "busy"


def test_a_stream_of_what_is_not_there(up):
    _, path, *_ = up()
    answer = open_stream(path, "t5").read()
    assert (answer["code"], answer["terminal"]) == ("not_found", "t5")


def test_a_core_without_a_desk_says_so(start):  # noqa: F811
    _, _, path = start()
    her = Client(path)
    her.until("hello")
    assert Second(path).ask(type="desk_get")["code"] == "unavailable"


# --- the notice socket --------------------------------------------------------------------------


def test_term_starts_a_shell_and_says_how_to_attach(up, desk, tmp_path):
    up()
    answer = Second(tmp_path / "notify.sock").ask(type="term", folder=str(tmp_path / "lab"))
    assert answer == {"type": "term_ready", "terminal": "t1", "attach": desk.attach_argv("t1")}
    assert Second(tmp_path / "notify.sock").ask(type="term", folder="/no/such")["code"] == "bad_folder"


def test_term_needs_no_avatar_and_is_limited(start, desk, tmp_path):  # noqa: F811
    start(desk=desk, notify_path=tmp_path / "notify.sock")
    codes = [Second(tmp_path / "notify.sock").ask(type="term", folder="/no/such")["code"] for _ in range(11)]
    assert codes == ["bad_folder"] * 10 + ["too_many"]


@pytest.mark.parametrize("message", [
    {"type": "terminal_new", "project": 1, "kind": "shell", "title": "", "command": "x"}, {"type": "desk_get"},
    {"type": "terminal_stream", "terminal": "t1", "columns": 80, "rows": 24}, {"type": "term", "folder": "/tmp", "command": "x"},
])  # fmt: skip
def test_the_notice_socket_takes_term_and_none_of_the_others(up, desk, tmp_path, message):
    up()
    assert Second(tmp_path / "notify.sock").ask(**message)["code"] == "bad_message"
    assert desk.store.projects() == []


def test_term_is_not_for_the_avatars_line(up, desk):
    _, _, her, _ = up()
    her.send({"type": "term", "folder": "/tmp"})
    assert her.until("error")["code"] == "bad_message" and desk.store.projects() == []


# --- no model ------------------------------------------------------------------------------------


def test_a_report_is_told_at_once(up, desk, monkeypatch):
    from abel_core import desk_line

    monkeypatch.setattr(desk_line, "WATCH_EVERY_S", 60)
    _, _, _, line = up()
    line.ask(type="desk_watch", on=True)
    monkeypatch.setattr(desk, "view", lambda: {"type": "desk", "new": "state"})
    desk.changed()
    assert line.read() == {"type": "desk", "new": "state"}
    line.ask(type="desk_watch", on=False)
    assert not desk.watchers


def test_the_desk_answers_while_a_text_is_improved(up, desk, tmp_path):
    import threading

    from fakes import text as says

    go = threading.Event()
    server, _, _, line = up()
    server.agent.llm = type("Slow", (), {"chat_long": lambda self, messages, on_piece: go.wait(10) and says("Better.")})()
    name = shell(line, tmp_path)
    line.send({"type": "compose_improve", "terminal": name, "n": 4, "text": "rough"})
    assert line.ask(type="desk_get")["type"] == "desk"
    go.set()
    assert line.read() == {"type": "compose_text", "n": 4, "text": "Better.", "problem": ""}
    assert line.ask(type="compose_send", terminal=name, text="hello")["code"] == "bad_message"  # a shell never gets one


def test_no_model_can_reach_the_desk(policy):  # noqa: F811
    from abel_core import commands
    from abel_core.agent import build_registry

    registry = build_registry(policy, assistant=True)
    assert "tmux" not in json.dumps(registry.schemas()).lower()
    names = [*registry.names(), *(name for name, _, _ in commands.COMMANDS)]
    assert names and not [name for name in names if any(word in name for word in ("term", "desk", "shell", "project", "agent", "worktree", "compose"))]


# --- the owner's other windows -------------------------------------------------------------------


def test_other_windows_are_listed_and_gone_to(up, desk, monkeypatch):
    from abel_core.windows import Window

    went = []
    monkeypatch.setattr(desk.windows, "look", lambda: [Window("0x1", "lab", "htop", "3")])
    monkeypatch.setattr(desk.windows, "go", went.append)
    _, _, her, line = up()
    listed = {"type": "windows", "windows": [{"id": "0x1", "name": "lab", "program": "htop", "workspace": "3", "here": False}]}
    assert line.ask(type="windows_get") == listed
    assert line.ask(type="window_go", window="0x1") == listed and went == ["0x1"]
    assert line.ask(type="window_go", window=1)["code"] == "bad_message"
    her.send({"type": "windows_get"})
    assert her.until("error")["code"] == "bad_message"


def test_a_window_that_is_gone(up, desk, monkeypatch):
    monkeypatch.setattr(desk.windows, "look", list)
    _, _, _, line = up()
    assert line.ask(type="window_go", window="0x1")["code"] == "not_found"


def test_a_terminal_is_opened_where_a_window_is(up, desk, tmp_path, monkeypatch):
    (tmp_path / "lab").mkdir(exist_ok=True)
    monkeypatch.setattr(desk.windows, "folder", lambda window: str(tmp_path / "lab"))
    _, _, _, line = up()
    told = line.ask(type="window_here", window="0x1")
    (project,) = told["projects"]
    assert project["folder"] == str(tmp_path / "lab") and [one["id"] for one in project["terminals"]] == [told["new"]]
    again = line.ask(type="window_here", window="0x1")
    assert len(again["projects"]) == 1 and len(again["projects"][0]["terminals"]) == 2


def test_a_terminal_shown_by_abel_itself_is_no_window(desk, lab_shell):
    assert desk.shown_by() == []  # nobody is attached from outside


def test_an_edit_goes_over_the_line(up, tmp_path):
    _, _, _, line = up()
    project = line.ask(type="project_new", folder=str(tmp_path / "lab"), name="")["projects"][0]["id"]
    empty = line.ask(type="plan_get", project=project)
    assert {"key": "claude", "name": "Claude Code", "prompt": True} in empty.pop("agents")
    assert empty.pop("plan_id") == empty.pop("plans")[0]["id"] == 1
    assert empty == {"type": "oplan", "project": project, "goal": "", "wants": "", "revision": 0, "stamp": 0, "objectives": [], "draft": None}
    new = {"key": "", "title": "Find names", "goal": "In DNS and TLS", "done_when": ["It lists them"], "needs": [], "parent": "", "kind": "build", "agent": ""}
    told = line.ask(type="objective_save", project=project, plan_id=1, stamp=0, revision=0, objective=new)
    assert (told["type"], told["revision"], [one["key"] for one in told["objectives"]]) == ("oplan", 1, ["O1"])
    assert set(told["objectives"][0]) == {"key", "title", "goal", "done_when", "needs", "parent", "kind", "agent", "status", "note", "terminal", "branch", "leaf", "waits", "changed", "there"}
    again = line.ask(type="objective_save", project=project, plan_id=1, stamp=0, revision=0, objective=new)
    assert (again["type"], again["code"], again["project"]) == ("error", "old_plan", project)
    assert line.ask(type="objective_status", project=project, plan_id=1, stamp=1, revision=1, key="O1", status="blocked", note="no cable")["objectives"][0]["status"] == "blocked"
    assert line.ask(type="objective_drop", confirm=True, project=project, plan_id=1, stamp=2, revision=1, key="O1")["objectives"] == []
    told = line.ask(type="plan_goal", project=project, plan_id=1, stamp=3, revision=2, goal="See who talked", wants="Only Python.")
    assert (told["goal"], told["wants"]) == ("See who talked", "Only Python.")
    assert line.ask(type="plan_clear", confirm=True, project=project, plan_id=1, stamp=4, revision=3)["revision"] == 4
    assert line.ask(type="desk_get")["projects"][0]["plan"]["of"] == 0
    assert line.ask(type="plan_draft_stop", project=project, plan_id=1, revision=4, stamp=5)["draft"] is None
    assert line.ask(type="plan_accept", project=project, plan_id=1, stamp=5, revision=4)["code"] == "not_ready"
    assert (gone := line.ask(type="plan_get", project=9))["code"] == "not_found" and gone["project"] == 9


@pytest.mark.parametrize("message", [
    {"type": "plan_get", "project": 1, "more": 1},
    {"type": "objective_status", "project": 1, "key": "O1", "status": "finished", "note": ""},
    {"type": "plan_goal", "project": 1, "revision": 0, "goal": "x" * 5000},
    {"type": "plan_goal", "project": 1, "revision": 0, "goal": "g"},
    {"type": "plan_goal", "project": 1, "revision": 0, "goal": "g", "wants": "x" * 5000},
    {"type": "objective_save", "project": 1, "revision": 0, "objective": {"key": "", "title": "t", "goal": "g", "done_when": ["c"], "needs": [], "parent": "", "kind": "dance", "agent": ""}},
    {"type": "objective_save", "project": 1, "revision": 0, "objective": {"key": "O1;x", "title": "t", "goal": "g", "done_when": ["c"], "needs": [], "parent": "", "kind": "build", "agent": ""}},
    {"type": "objective_drop", "project": 1, "revision": "0", "key": "O1"},
    {"type": "plan_draft", "project": 1, "goal": "g"},
    {"type": "plan_accept", "project": 1},
])  # fmt: skip
def test_what_is_not_a_plan_message_is_refused(up, tmp_path, message):
    _, _, _, line = up()
    line.ask(type="project_new", folder=str(tmp_path / "lab"), name="")
    answer = line.ask(**message)
    assert answer["type"] == "error" and answer["code"] in ("bad_message", "bad_text")
    assert line.ask(type="plan_get", project=1)["revision"] == 0


def test_a_handoff_is_asked_and_refused_over_the_line(up, tmp_path):
    _, _, _, line = up()
    project = line.ask(type="project_new", folder=str(tmp_path / "lab"), name="")["projects"][0]["id"]
    new = {"key": "", "title": "Find names", "goal": "g", "done_when": ["c"], "needs": [], "parent": "", "kind": "build", "agent": ""}
    line.ask(type="objective_save", project=project, plan_id=1, stamp=0, revision=0, objective=new)
    told = line.ask(type="handoff_card", project=project, plan_id=1, stamp=1, revision=1, key="O1")
    assert told["type"] == "handoff" and told["brief"].startswith("Objective O1: Find names") and told["objective"]["key"] == "O1"
    answer = line.ask(type="handoff_start", project=project, plan_id=1, stamp=1, key="O1", revision=0, text="x", agent="claude")
    assert (answer["code"], answer["project"]) == ("old_plan", project)
    assert line.ask(type="handoff_start", project=project, plan_id=1, stamp=1, key="O1", revision=1, text="x", terminal="t1;x")["code"] == "bad_message"
    assert line.ask(type="handoff_card", project=project, plan_id=1, stamp=1, revision=1, key="O9")["code"] == "not_found"


def test_a_handoff_names_its_terminal_as_new(up, desk, tmp_path, monkeypatch):
    _, _, _, line = up()
    project = line.ask(type="project_new", folder=str(tmp_path / "lab"), name="")["projects"][0]["id"]
    handed = {"type": "handed", "project": project, "key": "O1", "terminal": "t7", "sent": True, "why": ""}
    monkeypatch.setattr(desk, "handoff", lambda *_: handed)
    assert line.ask(type="handoff_start", project=project, plan_id=1, stamp=1, key="O1", revision=1, text="x", agent="claude") == handed
    assert line.read()["new"] == "t7"  # the window shows it once the desk has it


def test_named_plan_requests(up, tmp_path):
    _, _, _, line = up()
    project = line.ask(type="project_new", folder=str(tmp_path / "lab"), name="")["projects"][0]["id"]
    a = line.ask(type="plan_get", project=project)
    scope = dict(project=project, plan_id=a["plan_id"], stamp=0, revision=0)
    b = line.ask(type="plan_manage", **scope, action="create", name="Next")
    assert len(b["plans"]) == 2 and a["plan_id"] != b["plan_id"]
    assert line.ask(type="plan_clear", confirm=True, **scope)["code"] == "old_plan"
    assert line.ask(type="plan_clear", confirm=True, project=project, revision=0)["code"] == "bad_message"
    scope["plan_id"] = b["plan_id"]
    assert line.ask(type="plan_manage", **scope, action="delete")["code"] == "bad_plan"
    assert line.ask(type="plan_manage", **scope, action="delete", confirm=True)["plan_id"] == a["plan_id"]


def test_a_picture_comes_in_parts_and_is_answered_once(up, desk, tmp_path, monkeypatch):
    _, _, _, line = up()
    name, taken = shell(line, tmp_path), []
    monkeypatch.setattr(desk, "terminal_image", lambda terminal, image: taken.append((terminal, image.mime, image.data)))
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 40

    def part(index, data, last):
        return {"type": "terminal_image", "terminal": name, "index": index, "last": last, "data": base64.b64encode(data).decode()}

    line.send(part(0, b"one that never ended", False))
    line.send(part(0, png[:20], False))
    assert line.ask(**part(1, png[20:], True))["type"] == "desk" and taken == [(name, "image/png", png)]
    refusal = line.ask(**part(0, b"no picture" * 9, True))
    assert (refusal["code"], refusal["terminal"]) == ("not_an_image", name) and len(taken) == 1
