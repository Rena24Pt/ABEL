import json
import os
import socket
import subprocess
import threading

import pytest
from conftest import wait_for

from abel_core import desk as module
from abel_core import desk_store
from abel_core.audit import AuditError, AuditLog
from abel_core.desk import MAX_STREAMS, Desk
from abel_core.desk_store import DeskError, DeskStore
from abel_core.terminal_stream import Line


@pytest.fixture
def audit(tmp_path):
    return AuditLog(tmp_path / "audit.jsonl")


@pytest.fixture
def make(tmp_path, tmux, audit):
    (tmp_path / "lab").mkdir()
    made = []

    def _make(**more):
        made.append(Desk(DeskStore(tmp_path / "desk.db"), tmux, audit, shell="/bin/sh", **more))
        return made[-1]

    yield _make
    for desk in made:
        desk.close()


@pytest.fixture
def desk(make):
    return make()


@pytest.fixture
def lab(desk, tmp_path):
    return desk.project_new(str(tmp_path / "lab")).id


def refused(code, work, *args, **kw):
    with pytest.raises(DeskError) as e:
        work(*args, **kw)
    assert e.value.code == code
    return str(e.value)


def rows(desk):
    return {row["id"]: row for project in desk.view()["projects"] for row in project["terminals"]}


def keys(desk, name, text):
    subprocess.run(desk.tmux.argv("send-keys", "-t", f"=abel-{name}:", "-H", *[f"{b:02x}" for b in text.encode()]), check=True)


def events(audit):
    if not audit.path.exists():
        return []
    return [json.loads(line) for line in audit.path.read_text().splitlines()]


def test_the_view(desk, lab, tmp_path):
    name = desk.terminal_new(lab).name
    wait_for(lambda: rows(desk)[name]["state"] == "prompt")
    view = desk.view()
    assert (view["type"], view["away"], view["found"]) == ("desk", False, [])
    assert {k: view["projects"][0][k] for k in ("id", "name", "folder", "there")} == {"id": lab, "name": "lab", "folder": str(tmp_path / "lab"), "there": True}
    row = rows(desk)[name]
    assert set(row) == {"id", "kind", "title", "folder", "command", "state", "program", "started", "ended", "code", "objective", "plan_id", "task", "tree"}
    assert (row["kind"], row["title"], row["program"], row["ended"], row["code"]) == ("shell", "shell 1", "sh", None, None)


def test_a_folder_through_a_link_is_the_same_project(desk, lab, tmp_path):
    (tmp_path / "link").symlink_to(tmp_path / "lab")
    refused("exists", desk.project_new, str(tmp_path / "link"))
    assert desk.terminal_in(str(tmp_path / "link")).project == lab


@pytest.mark.parametrize("bad", ["nowhere", "file", "closed", ""])
def test_a_folder_that_cannot_be_used(desk, tmp_path, bad):
    (tmp_path / "file").write_text("")
    (tmp_path / "closed").mkdir(mode=0)
    refused("bad_folder", desk.project_new, str(tmp_path / bad) if bad else "")
    assert desk.view()["projects"] == []


def test_term_makes_the_project_when_there_is_none(desk, tmp_path):
    one, two = desk.terminal_in(str(tmp_path / "lab")), desk.terminal_in(str(tmp_path / "lab"))
    assert one.project == two.project and one.name != two.name


def test_a_core_that_restarts_finds_its_shells(desk, lab, make):
    name = desk.terminal_new(lab).name
    desk.close()
    wait_for(lambda: rows(make())[name]["state"] == "prompt")


def test_silence_is_not_the_end(desk, lab, monkeypatch):
    name = desk.terminal_new(lab).name
    wait_for(lambda: rows(desk)[name]["state"] == "prompt")
    with monkeypatch.context() as m:
        m.setattr(desk.tmux, "panes", lambda: None)
        assert desk.view()["away"] is True
        assert (rows(desk)[name]["state"], rows(desk)[name]["program"]) == ("prompt", "sh")  # as it was last seen
    assert desk.view()["away"] is False and rows(desk)[name]["state"] == "prompt"


def test_a_session_that_is_gone_is_ended_and_can_be_opened_again(desk, lab):
    name = desk.terminal_new(lab, "box", "echo up; cat").name
    desk.tmux.kill(name)
    assert (rows(desk)[name]["state"], rows(desk)[name]["code"]) == ("ended", None)
    desk.terminal_again(name)
    row = rows(desk)[name]
    assert (row["state"], row["title"], row["command"]) == ("running", "box", "echo up; cat")
    refused("still_running", desk.terminal_again, name)


def test_a_command_that_ends_is_the_end_of_its_terminal(desk, lab):
    name = desk.terminal_new(lab, command="exit 5").name
    wait_for(lambda: rows(desk)[name]["state"] == "ended")
    assert rows(desk)[name]["code"] == 5
    assert [pane.name for pane in desk.tmux.panes()] == [name]  # its last screen stays readable
    desk.terminal_again(name)
    wait_for(lambda: rows(desk)[name]["state"] == "ended")


def test_again_in_a_folder_that_is_gone_changes_nothing(desk, lab, tmp_path):
    name = desk.terminal_new(lab, command="exit 5").name
    wait_for(lambda: rows(desk)[name]["state"] == "ended")
    before = rows(desk)[name]
    (tmp_path / "lab").rename(tmp_path / "moved")
    refused("bad_folder", desk.terminal_again, name)
    assert rows(desk)[name] == before and desk.view()["projects"][0]["there"] is False
    assert desk.tmux.panes()  # nor was the last screen thrown away


def test_again_that_cannot_start_stays_ended(desk, lab, monkeypatch):
    name = desk.terminal_new(lab, command="exit 5").name
    wait_for(lambda: rows(desk)[name]["state"] == "ended")
    before = rows(desk)[name]

    def broken(*a, **k):
        raise DeskError("no_tmux", "x")

    monkeypatch.setattr(desk.tmux, "start", broken)
    refused("no_tmux", desk.terminal_again, name)
    assert rows(desk)[name] == before


def test_nothing_starts_that_cannot_be_logged(desk, lab, monkeypatch):
    def full(*a, **k):
        raise AuditError("disk full")

    monkeypatch.setattr(desk.audit, "log", full)
    with pytest.raises(AuditError):
        desk.terminal_new(lab)
    assert not desk.tmux.panes() and rows(desk) == {}


def test_prompt_and_running(desk, lab):
    name = desk.terminal_new(lab).name
    wait_for(lambda: rows(desk)[name]["state"] == "prompt")
    keys(desk, name, "sleep 30\r")
    wait_for(lambda: (rows(desk)[name]["state"], rows(desk)[name]["program"]) == ("running", "sleep"))
    keys(desk, name, "\x03")
    wait_for(lambda: rows(desk)[name]["state"] == "prompt")


def test_a_script_of_the_same_shell_is_not_a_prompt(make, tmp_path):
    (tmp_path / "deploy.sh").write_text("#!/bin/bash\nread x < /dev/tty\n")
    (tmp_path / "deploy.sh").chmod(0o755)
    desk = make()
    desk._shell = "/bin/bash"
    name = desk.terminal_in(str(tmp_path / "lab")).name
    wait_for(lambda: rows(desk)[name]["state"] == "prompt")
    keys(desk, name, "../deploy.sh\r")
    wait_for(lambda: (rows(desk)[name]["state"], rows(desk)[name]["program"]) == ("running", "bash") or rows(desk)[name]["program"] == "deploy.sh")
    refused("still_running", desk.terminal_close, name)


def late(desk, monkeypatch):
    """tmux starts it, but does not say so in time."""
    real = desk.tmux._run

    def run(*arguments, **kw):
        done = real(*arguments, **kw)
        if arguments[0] == "new-session":
            raise subprocess.TimeoutExpired("tmux", 3)
        return done

    monkeypatch.setattr(desk.tmux, "_run", run)


def test_a_start_that_is_late_is_not_lost(desk, lab, monkeypatch):
    late(desk, monkeypatch)
    refused("no_tmux", desk.terminal_new, lab, "", "sleep 30; true")
    assert [row["state"] for row in rows(desk).values()] == ["running"] and desk.view()["found"] == []


def test_again_that_is_late_is_not_lost(desk, lab, monkeypatch):
    name = desk.terminal_new(lab, command="sleep 30; true").name
    desk.tmux.kill(name)
    assert rows(desk)[name]["state"] == "ended"
    late(desk, monkeypatch)
    refused("no_tmux", desk.terminal_again, name)
    assert rows(desk)[name]["state"] == "running"


def test_again_without_room_keeps_the_last_screen(desk, lab, monkeypatch):
    name = desk.terminal_new(lab, command="exit 5").name
    wait_for(lambda: rows(desk)[name]["state"] == "ended")
    monkeypatch.setattr(desk_store, "MAX_SHELLS", 0)
    refused("full", desk.terminal_again, name)
    assert [(pane.name, pane.dead) for pane in desk.tmux.panes()] == [(name, True)]


def test_close_asks_for_what_still_runs(desk, lab):
    name = desk.terminal_new(lab, command="sleep 30; true").name
    wait_for(lambda: rows(desk)[name]["program"] == "sleep")
    assert "sleep" in refused("still_running", desk.terminal_close, name)
    assert name in rows(desk)
    desk.terminal_close(name, sure=True)
    assert rows(desk) == {} and desk.tmux.panes() == []


def test_a_prompt_and_an_ended_one_close_at_once(desk, lab):
    one, two = desk.terminal_new(lab).name, desk.terminal_new(lab, command="true").name
    wait_for(lambda: (rows(desk)[one]["state"], rows(desk)[two]["state"]) == ("prompt", "ended"))
    desk.terminal_close(one)
    desk.terminal_close(two)
    assert rows(desk) == {} and desk.tmux.panes() == []


def test_close_while_tmux_is_silent_is_refused(desk, lab, monkeypatch):
    name = desk.terminal_new(lab).name
    monkeypatch.setattr(desk.tmux, "panes", lambda: None)
    refused("no_tmux", desk.terminal_close, name)
    assert name in rows(desk)


def test_a_start_that_fails_leaves_no_row(desk, lab, monkeypatch):
    def broken(*a, **k):
        raise DeskError("no_tmux", "x")

    monkeypatch.setattr(desk.tmux, "start", broken)
    refused("no_tmux", desk.terminal_new, lab)
    assert rows(desk) == {}


def test_a_session_it_does_not_know_is_only_listed(desk, lab, tmp_path):
    desk.tmux.ensure()
    desk.tmux.start("t77", str(tmp_path), ["cat", "-"])
    wait_for(lambda: desk.view()["found"] == [{"id": "t77", "program": "cat"}])
    for work in (desk.terminal_close, desk.terminal_again, desk.terminal_outside):
        refused("not_found", work, "t77")
    refused("not_found", desk.stream, "t77", None, (80, 24))
    assert [pane.name for pane in desk.tmux.panes()] == ["t77"]


def test_a_project_is_forgotten_only_when_its_terminals_have_ended(desk, lab, tmp_path):
    name = desk.terminal_new(lab, command="exit 1").name
    other = desk.terminal_new(lab).name
    wait_for(lambda: rows(desk)[name]["state"] == "ended")
    refused("still_running", desk.project_forget, lab)
    desk.terminal_close(other, sure=True)
    desk.project_forget(lab)
    assert desk.view()["projects"] == [] and desk.view()["found"] == [] and (tmp_path / "lab").is_dir()


def test_the_log_has_no_folder_title_or_command(desk, lab, audit, tmp_path):
    name = desk.terminal_new(lab, "secret title", "echo secretcommand; exit 2").name
    wait_for(lambda: rows(desk)[name]["state"] == "ended")
    rows(desk)
    desk.terminal_close(name)
    desk.project_forget(lab)
    found = events(audit)
    assert [event["event"] for event in found] == ["project_new", "terminal_start", "terminal_end", "project_forget"]
    assert found[2]["code"] == 2 and found[1]["terminal"] == name
    text = audit.path.read_text()
    assert "secret" not in text and "lab" not in text and str(tmp_path) not in text


# --- the owner's own terminal program ---------------------------------------------------------------


def test_the_owners_terminal_program(make, tmp_path, monkeypatch):
    started = []
    installed = {"uwsm", "mine", "kitty", "foot"}
    monkeypatch.setattr(module.shutil, "which", lambda name, path=None: f"/usr/bin/{name}" if name in installed else None)
    desk = make(terminal=("mine", "--run"), run=started.append)
    name = desk.terminal_in(str(tmp_path / "lab")).name
    desk.terminal_outside(name)
    attach = desk.attach_argv(name)
    assert attach[-1] == f"=abel-{name}" and started[-1] == ["/usr/bin/uwsm", "app", "--", "/usr/bin/mine", "--run", *attach]
    installed.discard("uwsm")
    make(run=started.append).terminal_outside(name)
    assert started[-1] == ["/usr/bin/kitty", *attach]
    installed.add("ghostty")
    make(run=started.append).terminal_outside(name)
    assert started[-1] == ["/usr/bin/ghostty", "-e", *attach]
    assert "terminal" in refused("no_terminal", make(terminal=("gone",), run=started.append).terminal_outside, name)
    installed.clear()
    refused("no_terminal", make(run=started.append).terminal_outside, name)


def test_another_one_like_it(desk, lab, tmp_path):
    (tmp_path / "web").mkdir()
    web = desk.project_new(str(tmp_path / "web")).id
    name = desk.terminal_new(lab, "box", "cat -").name
    desk.terminal_move(name, web)
    row = desk.terminal_like(name)
    assert (row.project, row.folder, row.command, row.title) == (web, str(tmp_path / "lab"), "cat -", "shell 1")
    wait_for(lambda: rows(desk)[row.name]["program"] == "cat")
    refused("not_found", desk.terminal_like, "t99")


def test_a_folder_is_opened_in_the_file_manager(make, tmp_path, monkeypatch):
    started = []
    installed = {"uwsm", "xdg-open"}
    monkeypatch.setattr(module.shutil, "which", lambda name, path=None: f"/usr/bin/{name}" if name in installed else None)
    desk = make(run=started.append)
    folder = str(tmp_path / "lab")
    name = desk.terminal_in(folder).name
    desk.terminal_folder(name)
    assert started == [["/usr/bin/uwsm", "app", "--", "/usr/bin/xdg-open", folder]]
    installed.clear()
    refused("failed", desk.terminal_folder, name)
    (tmp_path / "lab").rename(tmp_path / "moved")
    refused("bad_folder", desk.terminal_folder, name)
    refused("not_found", desk.terminal_folder, "t99")
    assert len(started) == 1


def test_one_that_has_ended_is_not_opened_outside(make, tmp_path):
    started = []
    desk = make(run=started.append)
    name = desk.terminal_in(str(tmp_path / "lab")).name
    ended = desk.terminal_new(1, command="true").name
    desk.tmux.kill(name)
    wait_for(lambda: rows(desk)[ended]["state"] == "ended")
    refused("not_found", desk.terminal_outside, name)
    refused("not_found", desk.terminal_outside, ended)  # its last screen is there, and no key would leave it
    assert started == []


# --- streams --------------------------------------------------------------------------------------


def open_stream(desk, name):
    ours, theirs = socket.socketpair()
    thread = threading.Thread(target=desk.stream, args=(name, Line(ours), (80, 24)), daemon=True)
    thread.start()
    theirs.settimeout(5)
    assert theirs.recv(10)  # it has begun
    return theirs, thread


def test_the_fifth_stream_is_refused_and_close_ends_them_all(desk, lab):
    name = desk.terminal_new(lab).name
    opened = [open_stream(desk, name) for _ in range(MAX_STREAMS)]
    refused("full", desk.stream, name, None, (80, 24))
    desk.close()
    for _, thread in opened:
        thread.join(5)
        assert not thread.is_alive()
    assert rows(desk)[name]["ended"] is None
    sock, thread = open_stream(desk, name)  # and a new one may come
    sock.shutdown(socket.SHUT_RDWR)
    thread.join(5)


def test_what_is_typed_is_counted_once_a_minute_and_at_the_end(desk, lab, audit):
    name = desk.terminal_new(lab).name
    sock, thread = open_stream(desk, name)
    for _ in range(3):
        sock.sendall(b'{"in": "YQ=="}\n')
    wait_for(lambda: [e for e in events(audit) if e["event"] == "terminal_typed"])
    sock.shutdown(socket.SHUT_WR)
    thread.join(5)
    typed = [e for e in events(audit) if e["event"] == "terminal_typed"]
    assert sum(e["bytes"] for e in typed) == 3 and len(typed) <= 2
    assert all(set(e) == {"ts", "event", "terminal", "bytes"} for e in typed)


def test_the_shell_is_the_login_shell(make, monkeypatch):
    monkeypatch.setenv("SHELL", "/somewhere/else")
    assert os.path.isabs(module.login_shell()) and module.login_shell() != "/somewhere/else"
    monkeypatch.setattr(module.pwd, "getpwuid", lambda uid: type("P", (), {"pw_shell": "/no/such/shell"})())
    assert module.login_shell() == "/bin/sh"


def test_the_owner_chooses_the_shell(tmp_path, tmux, audit, monkeypatch):
    from types import SimpleNamespace

    from abel_core import desk as module

    monkeypatch.setattr(module, "login_shell", lambda: "/bin/sh")
    monkeypatch.setattr(module, "shells", lambda: {"bash": "/bin/bash"})
    one = Desk(DeskStore(tmp_path / "desk.db"), tmux, audit)
    assert one.shell == "/bin/sh"
    one.host = lambda: SimpleNamespace(policy=SimpleNamespace(shell="bash"))
    assert one.shell == "/bin/bash"
    one.host = lambda: SimpleNamespace(policy=SimpleNamespace(shell="fish"))  # it was taken off the machine since
    assert one.shell == "/bin/sh"


def test_a_shell_that_waits_is_at_its_prompt_after_another_was_chosen(desk, lab):
    name = desk.terminal_new(lab).name
    wait_for(lambda: rows(desk)[name]["state"] == "prompt")
    desk._shell = "/usr/bin/fish"
    assert rows(desk)[name]["state"] == "prompt"


def test_shells_are_those_of_the_system(tmp_path):
    from abel_core.permissions import shells

    listed = tmp_path / "shells"
    listed.write_text("# x\n/bin/sh\n/usr/bin/git-shell\n/nowhere/zsh\n/bin/bash\n/usr/bin/bash\n")
    assert shells(listed) == {"bash": "/bin/bash"}
    assert shells(tmp_path / "none") == {}


# --- the plan of a project ---------------------------------------------------------------------

from abel_core.objectives import Objective  # noqa: E402


def objective(key="", **more):
    return Objective(key=key, title=more.pop("title", "Find names"), goal=more.pop("goal", "Names in DNS"), done_when=("It lists them",), **more)


def plan_of(desk, lab):
    return next(project["plan"] for project in desk.view()["projects"] if project["id"] == lab)


def test_the_desk_says_that_a_plan_changed(desk, lab):
    assert plan_of(desk, lab)["of"] == 0
    plan = desk.plans.accept(lab, 0, "See who talked", [objective("O1"), objective("O2")])
    before = plan_of(desk, lab)
    assert before == {"id": plan.id, "stamp": plan.stamp, "done": 0, "of": 2}
    told = desk.objective_status(lab, "O1", "in-progress")
    assert told["type"] == "oplan" and plan_of(desk, lab)["stamp"] > before["stamp"]
    desk.objective_status(lab, "O1", "done")
    assert plan_of(desk, lab)["done"] == 1


def test_a_terminal_names_its_objective(desk, lab):
    shell = desk.terminal_new(lab).name
    plan = desk.plans.accept(lab, 0, "g", [objective("O1")])
    assert rows(desk)[shell].get("objective", "") == ""
    desk.plans.claim(lab, plan.revision, "O1", shell)
    assert rows(desk)[shell]["objective"] == "O1"
    told = desk.plan_view(lab)["objectives"][0]
    assert (told["terminal"], told["there"], told["leaf"], told["waits"], told["changed"]) == (shell, True, True, [], False)


def test_a_terminal_that_is_gone_leaves_nobody_on_it(desk, lab):
    shell = desk.terminal_new(lab).name
    plan = desk.plans.accept(lab, 0, "g", [objective("O1")])
    desk.plans.claim(lab, plan.revision, "O1", shell)
    desk.terminal_close(shell, sure=True)
    told = desk.plan_view(lab)["objectives"][0]
    assert (told["status"], told["terminal"], told["there"]) == ("in-progress", shell, False)


def test_an_edit_says_since_when_it_changed(desk, lab):
    plan = desk.plans.accept(lab, 0, "g", [objective("O1"), objective("O2")])
    desk.plans.claim(lab, plan.revision, "O1", "t5")
    told = desk.objective_save(lab, plan.revision, objective("O1", goal="More"))
    assert [one["changed"] for one in told["objectives"]] == [True, False]


def test_i_do_this_myself_names_no_terminal(desk, lab):
    desk.plans.accept(lab, 0, "g", [objective("O1")])
    told = desk.objective_status(lab, "O1", "in-progress")["objectives"][0]
    assert (told["status"], told["terminal"]) == ("in-progress", "")


def test_the_log_has_no_words_of_the_plan(desk, lab, audit):
    plan = desk.plan_goal(lab, 0, "MARKER goal", "MARKER wants")
    plan = desk.objective_save(lab, plan["revision"], objective(title="MARKER title", goal="MARKER aim"))
    desk.objective_status(lab, "O1", "blocked", "MARKER note")
    desk.objective_drop(lab, plan["revision"], "O1")
    desk.plan_clear(lab, plan["revision"] + 1)
    logged = [one for one in events(audit) if one["event"] == "plan_change"]
    assert [one["what"] for one in logged] == ["goal", "save", "status", "drop", "clear"]
    assert all(set(one) >= {"project", "what", "revision"} for one in logged)
    assert "MARKER" not in audit.path.read_text()
