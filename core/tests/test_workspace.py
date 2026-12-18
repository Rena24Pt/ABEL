import json
import time

import pytest
from test_desk import audit, events  # noqa: F401

from abel_core.desk import Desk
from abel_core.desk_line import WorkspaceClose, parse
from abel_core.desk_store import DeskError, DeskStore
from abel_core.workspace import AgentWindow, Workspace

SOCK = "/run/abel-agents/sway-ipc.1000.7.sock"


def node(id, pid, title="a page", app_id="chromium", ident=None):
    return {"id": id, "pid": pid, "app_id": app_id, "name": title, "foreign_toplevel_identifier": ident or f"{id:032x}",
            "rect": {"x": 0, "y": 0, "width": 1920, "height": 1050}, "nodes": [], "floating_nodes": []}  # fmt: skip


def tree(*windows, floating=()):
    workspace = {"id": 3, "type": "workspace", "nodes": list(windows), "floating_nodes": list(floating)}
    return json.dumps({"id": 1, "nodes": [{"id": 2, "type": "output", "nodes": [workspace], "floating_nodes": []}], "floating_nodes": []})


class Sway:
    """swaymsg as the tests want it: the tree it gives, and every command it was asked."""

    def __init__(self, *windows, floating=()):
        self.tree, self.asked = tree(*windows, floating=floating), []

    def __call__(self, argv):
        self.asked.append(argv)
        assert argv[:3] == ["swaymsg", "-s", SOCK]
        return self.tree if argv[3:] == ["-t", "get_tree"] else '[{"success": true}]'


def process(proc, pid, parent=1, env=None, comm="sh", cwd=None):
    folder = proc / str(pid)
    folder.mkdir()
    (folder / "stat").write_text(f"{pid} (a (b) c) S {parent} 1 1 0")
    (folder / "comm").write_text(comm + "\n")
    (folder / "environ").write_bytes(b"".join(f"{key}={value}\0".encode() for key, value in (env or {}).items()))
    if env is None:
        (folder / "environ").chmod(0)  # as kitty's: not readable, even to its owner
    if cwd:
        (folder / "cwd").symlink_to(cwd)


@pytest.fixture
def proc(tmp_path):
    folder = tmp_path / "proc"
    folder.mkdir()
    return folder


def test_the_windows_come_from_the_agents_screen_newest_first(proc):
    process(proc, 40, env={"ABEL_AGENT": "t3"})
    sway = Sway(node(5, 40, "old"), floating=[node(9, 40, "dialog", "zenity")])
    found = Workspace(lambda: SOCK, run=sway, proc=proc).look()
    assert [(w.id, w.title, w.program, w.agent, w.capture) for w in found] == [(9, "dialog", "zenity", "t3", f"{9:032x}"), (5, "old", "chromium", "t3", f"{5:032x}")]
    assert (found[0].width, found[0].height) == (1920, 1050)


def test_no_screen_no_windows(proc):
    sway = Sway(node(5, 40))
    assert Workspace(lambda: None, run=sway, proc=proc).look() == [] and sway.asked == []


def test_each_window_names_its_agent(proc):
    process(proc, 30, env={"ABEL_AGENT": "pid:30"})
    process(proc, 31, parent=30)  # its environment hidden: the parent's decides
    process(proc, 32, parent=30, env={"HOME": "/h"})  # readable, without the marker: not the parent's
    process(proc, 33, parent=31, env={"ABEL_AGENT": "../x"})
    found = Workspace(lambda: SOCK, run=Sway(node(1, 31), node(2, 32), node(3, 33), node(4, 99)), proc=proc).look()
    assert {w.id: w.agent for w in found} == {1: "pid:30", 2: "", 3: "", 4: ""}


def test_a_window_without_a_usable_capture_or_pid_is_left_out(proc):
    bad = [node(1, 30, ident="../x"), {**node(2, 30), "pid": "30"}, node(3, 30, title="x" * 5000)]
    found = Workspace(lambda: SOCK, run=Sway(*bad), proc=proc).look()
    assert [w.id for w in found] == [3] and len(found[0].title) <= 200


def test_closing_a_window_that_left_does_nothing(proc):
    sway = Sway(node(5, 40))
    with pytest.raises(DeskError) as raised:
        Workspace(lambda: SOCK, run=sway, proc=proc).close(6, "a")
    assert raised.value.code == "not_found" and all(argv[3:] == ["-t", "get_tree"] for argv in sway.asked)


def test_close_says_exactly_what_it_does(proc):
    sway = Sway(node(5, 40))
    assert Workspace(lambda: SOCK, run=sway, proc=proc).close(5, f"{5:032x}") == "chromium"
    assert sway.asked[-1] == ["swaymsg", "-s", SOCK, "-r", "[con_id=5] kill"]


def test_an_outside_agent_is_named_and_its_state_kept(proc, tmp_path):
    (tmp_path / "lab").mkdir()
    process(proc, 30, env={"ABEL_AGENT": "pid:30"}, comm="agy", cwd=tmp_path / "lab")
    process(proc, 50, env={"ABEL_AGENT": "pid:50"}, comm="claude", cwd=tmp_path / "lab")
    space = Workspace(lambda: SOCK, run=Sway(node(1, 30), node(2, 50)), proc=proc)
    space.heard("pid:50", "claude-code", "waiting", "ABEL")
    space.look()
    assert sorted(space.outside(), key=lambda one: one["agent"]) == [
        {"agent": "pid:30", "name": "agy", "project": "lab", "state": "", "ended": False},
        {"agent": "pid:50", "name": "Claude Code", "project": "ABEL", "state": "waiting", "ended": False}]  # fmt: skip


def test_a_gone_outside_agent_is_ended(proc):
    process(proc, 31, parent=30, env={"ABEL_AGENT": "pid:30"})  # pid 30 itself has ended
    space = Workspace(lambda: SOCK, run=Sway(node(1, 31)), proc=proc)
    space.look()
    assert space.outside() == [{"agent": "pid:30", "name": "", "project": "", "state": "", "ended": True}]


# --- through the desk ----------------------------------------------------------------------------


@pytest.fixture
def desk(tmp_path, tmux, audit, proc):  # noqa: F811
    process(proc, 40, env={"ABEL_AGENT": "t3"})
    made = Desk(DeskStore(tmp_path / "state" / "desk.db"), tmux, audit, shell="/bin/sh")
    made.screen = type("Screen", (), {"settle": lambda self, running: None, "stop": lambda self: None, "alive": lambda self: True,
                                       "display": lambda self: "/run/abel-agents/wayland-1"})()
    made.workspace = Workspace(lambda: SOCK, run=Sway(node(5, 40, "secret title")), proc=proc)
    yield made
    made.close()


def test_the_desk_shows_the_workspace(desk):
    shown = desk.view()["workspace"]
    assert shown["screen"] == "on" and [w["id"] for w in shown["windows"]] == [5] and shown["outside"] == []


def test_the_audit_keeps_no_title(desk, audit):  # noqa: F811
    desk.workspace_close(5, f"{5:032x}")
    logged = [one for one in events(audit) if one.get("event") == "workspace_close"]
    assert logged and logged[-1]["program"] == "chromium" and "secret" not in json.dumps(events(audit))


def test_the_close_message_is_read_as_the_protocol_says():
    assert isinstance(parse(b'{"type": "workspace_close", "window": 5, "capture": "abcd"}'), WorkspaceClose)
    for bad in (b'{"type": "workspace_close", "window": "5"}', b'{"type": "workspace_close", "window": 0}', b'{"type": "workspace_close"}'):
        assert parse(bad) is None



def test_reports_can_come_while_the_desk_is_looked_at(proc):
    import threading

    for pid in range(30, 40):
        process(proc, pid, env={"ABEL_AGENT": f"pid:{pid}"})
    space = Workspace(lambda: SOCK, run=Sway(*[node(pid, pid) for pid in range(30, 40)]), proc=proc)
    space.look()
    done, failed = threading.Event(), []

    def hear():
        n = 0
        while not done.is_set():
            space.heard(f"pid:{2 + n % 50}", "codex", "working", "x")  # pids 2-29 are gone: dropped and heard again
            n += 1
            time.sleep(0)

    thread = threading.Thread(target=hear)
    thread.start()
    try:
        for _ in range(200):
            try:
                space.outside()
            except RuntimeError as exc:
                failed.append(exc)
                break
    finally:
        done.set()
        thread.join()
    assert failed == []


def test_the_desk_says_where_the_screen_is(desk):
    assert desk.view()["workspace"]["display"] == "/run/abel-agents/wayland-1"


def test_stale_focus_and_unconfirmed_close(proc):
    sway = Sway(node(5, 40))
    space = Workspace(lambda: SOCK, run=sway, proc=proc)
    with pytest.raises(DeskError):
        space.focus(5, "old")
    assert len(sway.asked) == 1
    space.focus(5, f"{5:032x}")
    assert sway.asked[-1][-1] == "[con_id=5] focus"
    space._run = lambda args: sway(args) if args[-1] == "get_tree" else None
    with pytest.raises(DeskError) as error:
        space.close(5, f"{5:032x}")
    assert error.value.code == "close_failed"
