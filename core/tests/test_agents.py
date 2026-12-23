import ast
import dataclasses
import json
import os
import pty
import select
import shutil
import sqlite3
import subprocess
import sys
import termios
from pathlib import Path
from types import SimpleNamespace

import pytest
from adapter_lab import adapter, peer  # noqa: F401
from conftest import wait_for
from test_desk import audit, events, refused, rows  # noqa: F401
from test_worktrees import commit, git

from abel_core import agents
from abel_core.agents import AgentKind
from abel_core.compose import MAX_TEXT
from abel_core.desk import Desk
from abel_core.desk_store import MAX_AGENTS, DeskError, DeskStore
from abel_core.permissions import Policy


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "home"
    (folder / "lab").mkdir(parents=True)
    (folder / "vault").mkdir()
    (folder / ".ssh").mkdir()
    git(folder / "lab", "init", "-q", "-b", "main")
    (folder / "lab" / "a").write_text("one\n")
    commit(folder / "lab")
    return folder


@pytest.fixture
def log(tmp_path):
    """What the stand-in wrote, as Python values."""
    path = tmp_path / "stand-in.log"
    return lambda: [ast.literal_eval(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture
def desk(tmp_path, home, tmux, audit):  # noqa: F811
    if not shutil.which("bwrap") or subprocess.run(["bwrap", "--dev-bind", "/", "/", "--", "true"], capture_output=True).returncode:
        pytest.skip("bubblewrap does not work here")
    program = tmp_path / "stand-in"
    program.write_text(f'#!/bin/sh\nexec {sys.executable} {Path(__file__).with_name("stand_in.py")} {tmp_path}/stand-in.log {tmux.socket.parent} "$@"\n')
    program.chmod(0o755)
    kind = AgentKind("claude", "Claude Code", str(program), "claude-code", (), ("--resume",))
    kinds = {"claude": kind, "codex": dataclasses.replace(kind, key="codex", name="Codex", source="codex", resume=("resume",), brain="friend"),
             "gone": AgentKind("gone", "Gone", "no-such-program"), "mute": AgentKind("mute", "Mute", str(program))}  # fmt: skip
    made = Desk(DeskStore(tmp_path / "state" / "desk.db"), tmux, audit, shell="/bin/sh", kinds=lambda: kinds)
    policy = dataclasses.replace(Policy.default(home=home, etc=tmp_path / "etc"), local_only_paths=(home / "vault",))
    brains = SimpleNamespace(all={"friend": SimpleNamespace(local_only=True)})
    made.host = lambda: SimpleNamespace(policy=policy, session=SimpleNamespace(brains=brains))
    # Only the synthetic stand-in needs access to the test harness and log.
    def fixture_launch(row, program):
        return (["/usr/bin/bwrap", "--dev-bind", "/", "/", "--tmpfs", str(tmux.socket.parent), "--", *program],
                made.screen.for_agents() if made.screen else {})
    made._launch_agent = fixture_launch
    yield made
    made.close()


@pytest.fixture
def lab(desk, home):
    return desk.project_new(str(home / "lab")).id


def started(log, count=1):
    """What the last stand-in was started with, once there were so many."""
    found = wait_for(lambda: [one for one in log() if isinstance(one, dict)][count - 1 :])
    return found[-1]


def end(desk, name):
    subprocess.run(desk.tmux.argv("send-keys", "-t", f"=abel-{name}:", "q"), check=True)
    wait_for(lambda: rows(desk)[name]["state"] == "ended")


# --- starting --------------------------------------------------------------------------------------


def tmux_env(desk, name):
    done = subprocess.run(desk.tmux.argv("show-environment", "-t", f"=abel-{name}"), capture_output=True, text=True, check=True)
    return dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)


def test_an_agent_carries_its_marker_and_a_shell_does_not(desk, lab, log):
    row = desk.agent_start(lab, "claude", "worktree")
    shell = desk.terminal_new(lab)
    assert tmux_env(desk, row.name)["ABEL_AGENT"] == row.name and "ABEL_AGENT" not in tmux_env(desk, shell.name)


def test_an_agent_gets_the_screen_and_not_hyprland(desk, lab, log):
    told = {"WAYLAND_DISPLAY": "/run/abel-agents/wayland-1", "DISPLAY": "", "SWAYSOCK": "/run/abel-agents/s.sock", "HYPRLAND_INSTANCE_SIGNATURE": ""}
    running = []
    desk.screen = SimpleNamespace(for_agents=lambda: dict(told), settle=running.append, stop=lambda: None, alive=lambda: False, socket=lambda: None, display=lambda: None)
    row, shell = desk.agent_start(lab, "claude", "worktree"), desk.terminal_new(lab)
    env = tmux_env(desk, row.name)
    assert {key: env.get(key) for key in told} == told and "SWAYSOCK" not in tmux_env(desk, shell.name)
    started(log)
    desk.view()
    assert running[-1] is True
    end(desk, row.name)
    desk.view()
    assert running[-1] is False



def test_it_runs_with_no_shell_and_without_the_sockets(desk, lab, log, home):
    row = desk.agent_start(lab, "claude", "folder")
    was = started(log)
    assert was["hidden"] == [] and desk.tmux.socket.exists()  # the folder is empty for it, and only for it
    assert (was["arguments"], was["cwd"], was["terminal"], was["parent"]) == ([], str(home / "lab"), row.name, "bwrap")
    told = rows(desk)[row.name]
    assert (told["kind"], told["agent"], told["title"], told["program"], told["branch"]) == ("agent", "claude", "Claude Code 1", "Claude Code", "")
    assert told["on"] == "main"  # the project's folder: what is checked out there


def test_a_branch_of_its_own(desk, lab, log, home):
    row = desk.agent_start(lab, "codex", "worktree")
    assert started(log)["cwd"] == row.folder != str(home / "lab")
    assert rows(desk)[row.name]["on"] == rows(desk)[row.name]["branch"] == "abel/codex" and row.since == git(home / "lab", "rev-parse", "HEAD")


@pytest.mark.parametrize("prompt", ["two words; `x` #(touch y) $HOME\nand a line;", "é" * 6000])
def test_the_first_prompt_is_one_argument(desk, lab, log, prompt):
    desk.agent_start(lab, "claude", "folder", prompt)
    assert started(log)["arguments"] == [prompt]


def test_what_is_no_prompt_is_refused_before_anything_is_made(desk, lab, log, home):
    for prompt in ("!ls", "/clear", "-p x", "x" * (MAX_TEXT + 1), "日" * MAX_TEXT):
        refused("bad_text", desk.agent_start, lab, "claude", "worktree", prompt)
    refused("bad_text", desk.agent_start, lab, "mute", "worktree", "hello")  # a kind that takes none
    assert not rows(desk) and not git(home / "lab", "branch", "--list", "abel/*") and not log()


def test_a_fourth_agent_is_refused_and_shells_are_not_counted(desk, lab, log):
    names = [desk.agent_start(lab, "claude", "worktree").name for _ in range(MAX_AGENTS)]
    assert "agents run already" in refused("full", desk.agent_start, lab, "claude", "worktree")
    desk.terminal_new(lab)
    assert desk.agent_card(lab)["room"] == 0
    started(log, MAX_AGENTS)
    end(desk, names[0])
    desk.agent_start(lab, "claude", "worktree")


def test_two_agents_never_share_a_real_folder(desk, lab, home):
    desk.agent_start(lab, "claude", "folder")
    refused("busy_folder", desk.agent_start, lab, "codex", "folder")
    (home / "lab" / "web").mkdir()
    inside = desk.project_new(str(home / "lab" / "web")).id
    refused("busy_folder", desk.agent_start, inside, "codex", "folder")
    assert "Claude Code 1" in desk.agent_card(inside)["taken"]
    desk.agent_start(lab, "codex", "worktree")


def test_the_owners_rules_for_folders_hold(desk, home):
    vault = desk.project_new(str(home / "vault")).id
    assert "local-only" in refused("denied", desk.agent_start, vault, "claude", "folder")
    desk.agent_start(vault, "codex", "folder")  # its brain's profile opens such folders
    for folder in (home, home / ".ssh"):
        refused("denied", desk.agent_start, desk.project_new(str(folder)).id, "codex", "folder")
    desk.host = lambda: None
    refused("denied", desk.agent_start, vault, "codex", "folder")


def test_a_missing_program_leaves_nothing_behind(desk, lab, home):
    refused("no_agent", desk.agent_start, lab, "gone", "worktree")
    refused("no_agent", desk.agent_start, lab, "nobody", "worktree")
    assert not rows(desk) and not git(home / "lab", "branch", "--list", "abel/*")


def test_a_start_that_fails_takes_its_branch_back(desk, lab, home, monkeypatch):
    def fails(*a, **k):
        raise DeskError("no_tmux", "The terminal could not be started.")

    monkeypatch.setattr(desk.tmux, "start", fails)
    refused("no_tmux", desk.agent_start, lab, "claude", "worktree")
    assert not rows(desk) and not git(home / "lab", "branch", "--list", "abel/*") and not any(desk.trees.base.iterdir())


def test_a_program_that_ends_at_once_shows_why_and_gives_its_room_back(desk, lab):
    name = desk.agent_start(lab, "claude", "folder", "fail").name
    wait_for(lambda: rows(desk)[name]["state"] == "ended")
    assert rows(desk)[name]["code"] == 3 and desk.agent_card(lab)["room"] == MAX_AGENTS
    screen = subprocess.run(desk.tmux.argv("capture-pane", "-p", "-t", f"=abel-{name}:"), capture_output=True, text=True).stdout
    assert "no such model" in screen


def test_open_again_goes_on_with_the_conversation_it_reported(desk, lab, log):
    name = desk.agent_start(lab, "claude", "worktree", "hello").name
    started(log)
    end(desk, name)
    desk.terminal_again(name)
    assert started(log, 2)["arguments"] == []  # none was reported; and the first prompt is not said again
    end(desk, name)
    desk.store.in_session(name, "abc-123")
    desk.terminal_again(name)
    assert started(log, 3)["arguments"] == ["--resume", "abc-123"]


def test_open_again_asks_the_same_questions(desk, lab, log):
    name = desk.agent_start(lab, "claude", "folder").name
    started(log)
    end(desk, name)
    desk.agent_start(lab, "codex", "folder")
    refused("busy_folder", desk.terminal_again, name)
    assert desk.terminal_close(name) is None


def test_closing_one_that_runs_asks_first_and_names_it(desk, lab, log):
    name = desk.agent_start(lab, "claude", "folder").name
    started(log)
    assert refused("still_running", desk.terminal_close, name).startswith("Claude Code")
    refused("bad_message", desk.terminal_like, name)


def test_what_it_is_for_names_its_branch(desk, lab):
    assert desk.agent_card(lab)["under"] == "abel/"
    assert desk.agent_start(lab, "claude", "worktree", title="dark mode").branch == "abel/dark-mode"
    assert desk.agent_start(lab, "codex", "worktree", title="  ").branch == "abel/codex"


def test_its_folder_is_removed_by_hand_and_never_with_work_in_it(desk, lab, log, home):
    row = desk.agent_start(lab, "claude", "worktree")
    started(log)
    refused("still_running", desk.worktree_remove, row.name)
    end(desk, row.name)
    Path(row.folder, "new").write_text("x")
    refused("unsaved", desk.worktree_remove, row.name)
    assert row.name in rows(desk)
    commit(row.folder)
    Path(row.folder, ".git-local").write_text("x")
    (home / "lab" / ".git" / "info" / "exclude").write_text(".git-local\n")
    assert ".git-local" in refused("not_sure", desk.worktree_remove, row.name)  # git ignores it, and it would go too
    desk.worktree_remove(row.name, sure=True)
    assert row.name not in rows(desk) and not Path(row.folder).exists() and "abel/claude-code" in git(home / "lab", "branch", "--list", "abel/*")
    refused("bad_message", desk.worktree_remove, desk.terminal_new(lab).name)


def test_closing_says_that_its_folder_stays(desk, lab, log):
    row = desk.agent_start(lab, "claude", "worktree")
    started(log)
    end(desk, row.name)
    assert row.branch in refused("keeps_folder", desk.terminal_close, row.name)
    assert row.name in rows(desk)
    desk.terminal_close(row.name, sure=True)
    assert row.name not in rows(desk) and Path(row.folder).exists()


def test_the_card(desk, lab, home):
    (home / "lab" / "new").write_text("x")
    card = desk.agent_card(lab)
    assert {key: card[key] for key in ("own_branch", "repository", "from", "missing", "unsaved", "taken", "room")} == {
        "own_branch": True, "repository": True, "from": "main", "missing": [], "unsaved": 1, "taken": "", "room": 3}  # fmt: skip
    assert card["submodules"] == 0
    assert [(one["key"], one["prompt"], one["why"]) for one in card["agents"]] == [("claude", True, ""), ("codex", True, ""), ("gone", False, "not installed"), ("mute", False, "")]
    vault = desk.agent_card(desk.project_new(str(home / "vault")).id)
    assert not vault["own_branch"] and "local-only" in vault["agents"][0]["why"] and vault["agents"][1]["why"] == ""


def test_a_slow_status_neither_fails_the_card_nor_holds_a_start(desk, lab, monkeypatch):
    import abel_core.worktrees as worktrees

    real = worktrees._git

    def slow(folder, *args, **kw):
        if "status" in args:
            raise DeskError("git", "git took too long and was stopped.")
        return real(folder, *args, **kw)

    monkeypatch.setattr(worktrees, "_git", slow)
    card = desk.agent_card(lab)
    assert card["own_branch"] and card["unsaved"] == -1
    assert desk.agent_start(lab, "claude", "folder").since


def changes(desk, name):
    told = desk.desk_files(name)
    return told["branch"], {one["path"]: (one["added"], one["removed"], one["new"]) for one in told["files"]}, told["count"]


def test_desk_files_are_what_it_changed_since_it_began(desk, lab, log):
    row = desk.agent_start(lab, "claude", "worktree")
    assert changes(desk, row.name) == ("abel/claude-code", {}, 0)
    Path(row.folder, "a").write_text("one\ntwo\n")
    commit(row.folder)
    Path(row.folder, "b").write_text("x\n")
    assert changes(desk, row.name)[1:] == ({"a": (1, 0, False), "b": (1, 0, True)}, 2)


def test_a_files_change_is_shown_on_asking(desk, lab, home, log):
    row = desk.agent_start(lab, "claude", "worktree")
    Path(row.folder, "b").write_text("x\n")
    assert desk.desk_diff(row.name, "b") == {"type": "desk_diff", "terminal": row.name, "path": "b", "commit": None, "lines": ["+x"], "more": False}
    assert "not among" in refused("unknown", desk.desk_diff, row.name, "a")
    commit(row.folder)
    told = desk.desk_files(row.name)
    head = told["commits"][0]
    assert (head["subject"], [one["path"] for one in head["files"]], head["count"]) == ("more", ["b"], 1)
    assert desk.desk_diff(row.name, "b", head["commit"])["commit"] == head["commit"]
    shell = desk.terminal_new(lab).name
    (home / "lab" / "a").write_text("two\n")
    assert desk.desk_diff(shell, "a")["lines"][1:] == ["-one", "+two"]


def test_desk_files_in_the_real_folder_too(desk, lab, home, log):
    row = desk.agent_start(lab, "claude", "folder")
    (home / "lab" / "a").write_text("two\n")
    assert changes(desk, row.name) == ("", {"a": (1, 1, False)}, 1)


def test_desk_files_of_a_shell_are_what_is_not_committed(desk, lab, home):
    """An agent typed into a shell is a shell to ABEL: its folder's changes since the last commit, the owner's among them."""
    name = desk.terminal_new(lab).name
    assert changes(desk, name) == ("", {}, 0)
    (home / "lab" / "a").write_text("two\n")
    (home / "lab" / "b").write_text("x\n")
    assert changes(desk, name) == ("", {"a": (1, 1, False), "b": (1, 0, True)}, 2)
    commit(home / "lab")
    assert changes(desk, name) == ("", {}, 0)
    (home / "plain").mkdir()
    shell = desk.terminal_new(desk.project_new(str(home / "plain")).id).name
    assert "not in a git repository" in refused("git", desk.desk_files, shell)


def test_desk_files_where_there_are_none_to_tell(desk, lab, home):
    refused("not_found", desk.desk_files, "t99")
    (home / "plain").mkdir()
    row = desk.agent_start(desk.project_new(str(home / "plain")).id, "claude", "folder")
    assert "not in a git repository" in refused("git", desk.desk_files, row.name)


def test_the_log_has_no_prompt_folder_or_branch(desk, lab, audit, log):  # noqa: F811
    name = desk.agent_start(lab, "claude", "worktree", "a secret plan").name
    started(log)
    assert [one["kind"] for one in events(audit) if one["event"] == "terminal_start" and one["terminal"] == name] == ["agent"]
    assert not any(word in audit.path.read_text() for word in ("secret", "abel/", "worktrees"))


# --- what it is doing ----------------------------------------------------------------------------------


@pytest.fixture
def one(desk, lab, log):
    """An agent that runs, and what its hooks would say: ``say("working")``."""
    name = desk.agent_start(lab, "claude", "folder").name
    started(log)

    def say(event, session="s1", source="claude-code"):
        return desk.report(name, source, session, event)

    say.name, say.state = name, lambda: rows(desk)[name]["state"]
    return say


def test_each_report_is_its_state(desk, one):
    assert one.state() == "starting"
    for event in ("working", "waiting", "working", "done", "error"):
        one(event)
        assert one.state() == event and rows(desk)[one.name]["reports"] is True
    one("gone")
    assert one.state() == "starting"  # and its terminal lives
    end(desk, one.name)
    one("working")
    assert one.state() == "ended"


def test_an_agent_inside_an_agent_does_not_speak_for_it(desk, one):
    one("working")
    one("done", session="inner")
    one("gone", session="inner")
    one("done", source="codex")
    assert one.state() == "working" and desk.store.terminal(one.name).session == "s1"


def test_after_clear_the_new_conversation_is_taken(desk, one):
    one("done")
    one("gone")
    one("working", session="s2")
    assert one.state() == "working" and desk.store.terminal(one.name).session == "s2"


def test_a_new_conversation_is_seen_when_the_old_one_never_said_gone(desk, one):
    one("working")
    one("done")
    one("done", session="inner")  # a word of somebody else's that ends nothing
    assert one.state() == "done" and desk.store.terminal(one.name).session == "s1"
    one("working", session="s2")
    one("waiting", session="s2")
    assert one.state() == "waiting" and desk.store.terminal(one.name).session == "s2"
    one("gone")  # it comes after all, too late
    assert one.state() == "waiting"


def test_the_first_conversation_takes_its_terminal_back(desk, one):
    one("working")
    one("done")
    one("working", session="inner")  # started by it, and at work after its turn
    one("waiting")
    one("done", session="inner")
    assert one.state() == "waiting" and desk.store.terminal(one.name).session == "s1"


def test_after_a_lost_report_the_next_turn_is_seen(desk, one):
    one("done")
    desk.states.lost(one.name)  # it was the "gone" of a /clear
    one("working", session="s2")
    assert one.state() == "working"


def test_an_agent_without_hooks_is_running_after_a_restart(desk, lab, tmux, audit):  # noqa: F811
    name = desk.agent_start(lab, "mute", "folder").name
    again = Desk(desk.store, tmux, audit, shell="/bin/sh", kinds=desk._kinds)
    assert rows(again)[name]["state"] == "running"


def test_an_id_that_could_be_an_option_is_not_kept(desk, one):
    one("working", session="--help")
    assert one.state() == "working" and desk.store.terminal(one.name).session == ""


def test_after_a_restart_nothing_is_known_until_the_next_report(desk, one, tmux, audit):  # noqa: F811
    one("done")
    again = Desk(desk.store, tmux, audit, shell="/bin/sh", kinds=desk._kinds)
    assert rows(again)[one.name]["state"] == "unknown"
    again.report(one.name, "claude-code", "s1", "waiting")
    assert rows(again)[one.name]["state"] == "waiting"


def test_a_kind_without_hooks_only_runs(desk, lab, log):
    name = desk.agent_start(lab, "mute", "folder").name
    started(log)
    assert (rows(desk)[name]["state"], rows(desk)[name]["reports"]) == ("running", False)
    refused("still_running", desk.terminal_close, name)


def test_half_typed_lasts_until_a_turn_begins(desk, one):
    one("working")
    desk.states.typed(one.name)
    one("working")  # the next tool of the same turn: the owner's line still stands there
    one("done")
    assert desk.states.half_typed(one.name)
    one("working")
    assert not desk.states.half_typed(one.name)


def test_an_answered_question_does_not_empty_the_line(desk, one):
    one("working")
    desk.states.typed(one.name)
    one("waiting")
    one("working")
    one("done")
    assert desk.states.half_typed(one.name)


def test_after_a_restart_the_line_may_hold_something_until_a_turn_begins(desk, one, tmux, audit):  # noqa: F811
    again = Desk(desk.store, tmux, audit, shell="/bin/sh", kinds=desk._kinds)
    for event, half in (("working", True), ("done", True), ("working", False)):
        again.report(one.name, "claude-code", "s1", event)
        assert again.states.half_typed(one.name) is half


def test_what_is_worth_a_word(desk, lab, one):
    one("working")
    assert one("waiting") == ("Claude Code 1", "Claude Code in lab needs your OK.")
    assert one("working") == ("Claude Code 1", None)
    assert one("done") == ("Claude Code 1", None)  # after a moment's work


def test_a_shell_is_no_agent(desk, lab):
    assert desk.report(desk.terminal_new(lab).name, "claude-code", "s1", "working") is None
    assert desk.report("t99", "claude-code", "s1", "working") is None


# --- what is kept -----------------------------------------------------------------------------------


def test_an_old_file_gets_the_new_columns(tmp_path):
    path = tmp_path / "desk.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, folder TEXT NOT NULL UNIQUE)")
    db.execute("CREATE TABLE terminals (id INTEGER PRIMARY KEY AUTOINCREMENT, project INTEGER NOT NULL REFERENCES projects(id), kind TEXT NOT NULL, title TEXT NOT NULL, "
               "folder TEXT NOT NULL, command TEXT NOT NULL DEFAULT '', started TEXT NOT NULL, ended TEXT, code INTEGER)")  # fmt: skip
    db.execute("INSERT INTO projects (name, folder) VALUES ('lab', '/lab')")
    db.execute("INSERT INTO terminals (project, kind, title, folder, started) VALUES (1, 'shell', 'shell 1', '/lab', 'x')")
    db.commit()
    db.close()
    store = DeskStore(path)
    assert (store.terminal("t1").title, store.terminal("t1").agent) == ("shell 1", "")
    assert store.add_agent(1, "claude", store.free_title(1, "Claude Code"), "/lab").title == "Claude Code 1"


# --- agents.toml ------------------------------------------------------------------------------------


def test_without_a_file_there_are_three(tmp_path):
    kinds = agents.load(tmp_path / "agents.toml")
    assert list(kinds) == ["claude", "codex", "agy"] and (kinds["agy"].prompt, kinds["agy"].source) == (("--prompt-interactive",), "antigravity")


def test_the_file_changes_one_and_adds_another(tmp_path):
    path = tmp_path / "agents.toml"
    path.write_text('[claude]\nprogram = "/opt/claude"\nbrain = "mine"\n[agy]\nprompt = ["-i"]\n[codex]\nresume = false\n[other]\nprogram = "other"\n')
    kinds = agents.load(path)
    assert (kinds["claude"].program, kinds["claude"].brain, kinds["claude"].resume) == ("/opt/claude", "mine", ("--resume",))
    assert (kinds["agy"].prompt, kinds["codex"].resume, kinds["other"].name) == (("-i",), None, "Other")


@pytest.mark.parametrize("text", ["[claude", "claude = 1", '[new]\nname = "x"', '[claude]\nprogram = ["a"]', '[claude]\nprompt = "-x"', '[claude]\nprompt = [1]', '[claude]\nsource = "x"',
                                  '[claude]\nkey = "x"', '[claude]\nshell = true', '["Bad Name"]\nprogram = "x"', '[claude]\nprogram = ""'])  # fmt: skip
def test_a_file_that_is_wrong_is_refused_whole(tmp_path, text):
    (tmp_path / "agents.toml").write_text(text)
    assert "agents.toml" in refused("bad_agents", agents.load, tmp_path / "agents.toml")


def test_only_guest_paths_are_mounted(tmp_path, monkeypatch):
    from abel_core import guest
    monkeypatch.setattr(guest, "_check_socket", lambda _: None)
    made = guest.mounts(Path("/usr/bin/sh"), tmp_path, tmp_path / "home", tmp_path / "display", tmp_path / "hook", "")
    assert "--unshare-all" in made and "--dev-bind" not in made
    assert "/" not in made and "/run/user" not in made and "/run/guest/wayland-0" in made


@pytest.mark.parametrize("session", ["-x", "--help", "", "a b", "a" * 81])
def test_a_conversation_id_is_never_an_option(tmp_path, monkeypatch, session):
    monkeypatch.setattr(agents.shutil, "which", lambda name, path=None: f"/usr/bin/{name}")
    kind = AgentKind("a", "A", "sh", resume=("--resume",))
    assert agents.argv(kind, "/usr/bin", resume=session)[-1].endswith("/sh")


def test_path_is_the_login_shells(tmp_path, monkeypatch):
    shell = tmp_path / "shell"
    shell.write_text('#!/bin/sh\necho "welcome PATH=/no"\nPATH=/opt/mine:relative:/usr/bin exec /usr/bin/env\n')
    shell.chmod(0o755)
    monkeypatch.setenv("HOME", "/h/me")
    assert agents.login_path(str(shell)) == "/h/me/.local/bin:/opt/mine:/usr/bin"
    assert agents.login_path("/no/such/shell").startswith("/h/me/.local/bin:")


def test_the_line_for_the_window(desk, lab):
    from abel_core import desk_line

    asked = desk_line.parse(json.dumps({"type": "agent_start", "project": lab, "agent": "claude", "place": "worktree"}).encode())
    assert isinstance(asked, desk_line.AgentStart) and asked.prompt == ""
    assert desk_line.parse(b'{"type": "agent_start", "project": 1, "agent": "claude", "place": "anywhere"}') is None


def test_each_message_about_a_folder_does_what_it_says(desk, lab, log):
    from abel_core import desk_line

    row = desk.agent_start(lab, "claude", "worktree")
    started(log)
    end(desk, row.name)
    told = []
    line = desk_line.DeskLine.__new__(desk_line.DeskLine)
    line.desk, line._send, line._tell = desk, told.append, lambda **more: told.append({"type": "desk", **more})

    def ask(**message):
        line._answer(desk_line.parse(json.dumps(message).encode()))
        return told.pop()

    assert ask(type="desk_files", terminal=row.name)["count"] == 0
    assert ask(type="desk_diff", terminal=row.name, path="nothing")["code"] == "unknown"
    assert ask(type="desk_diff", terminal=row.name, path="a", commit="")["code"] == "unknown"
    assert desk_line.parse(json.dumps({"type": "desk_diff", "terminal": row.name, "path": "a", "commit": "--all"}).encode()) is None
    assert ask(type="worktree_remove", terminal=row.name)["code"] == "not_sure"
    assert ask(type="worktree_remove", terminal=row.name, sure=True)["type"] == "desk"
    assert not Path(row.folder).exists() and row.name not in rows(desk)


def test_launch_identity_expires(desk, one):
    token = desk.store.launch(one.name)
    assert token and desk.accepts_report(one.name, token)
    assert not desk.accepts_report(one.name, "")
    desk.store.launch(one.name, "1" * 32)
    assert not desk.accepts_report(one.name, token)


def test_a_private_home_gets_the_hooks_that_report_state(tmp_path):
    from abel_core import guest
    for text, source in ((guest.CLAUDE_HOOKS, "claude-code"), (guest.CODEX_HOOKS, "codex")):
        hooks = json.loads(text)["hooks"]
        assert hooks.pop("SessionStart")[0]["hooks"][0] == {"type": "command", "command": "/opt/abel/bin/abel context", "timeout": 5}  # not async: it is read
        for event, groups in hooks.items():
            command = groups[0]["hooks"][0]["command"].split()
            assert command[:2] == ["/opt/abel/bin/abel", "session"] and command[2] in ("working", "waiting", "done", "error", "gone"), event
            assert (command[3:] or ["--source", "claude-code"]) == ["--source", source]
    assert json.loads(guest.CODEX_HOOKS)["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] <= 3  # more, and Codex warns at each start
    guest.codex_hooks(tmp_path)
    written = tmp_path / ".codex" / "hooks.json"
    assert written.read_text() == guest.CODEX_HOOKS and written.stat().st_mode & 0o777 == 0o600
    written.write_text("{}")  # the agent changed it: put back
    guest.codex_hooks(tmp_path)
    assert written.read_text() == guest.CODEX_HOOKS


@pytest.mark.parametrize("kind", ["codex", "claude", "agy"])
@pytest.mark.parametrize("managed, branch", [(True, "abel/review"), (True, ""), (False, "main")])
def test_session_start_worktree_instructions(tmp_path, kind, managed, branch):
    """Run each configured command without a CLI or a live guest."""
    from abel_core import guest

    if kind == "agy":
        hook = guest.AGY_HOOKS["SessionStart"][0]
    else:
        settings = guest.CODEX_HOOKS if kind == "codex" else guest.CLAUDE_HOOKS
        hook = json.loads(settings)["hooks"]["SessionStart"][0]["hooks"][0]
    program, *args = hook["command"].split()
    assert program == "/opt/abel/bin/abel" and not hook.get("async")

    marker = tmp_path / "own-branch"
    if managed:
        marker.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    if branch:
        git(project, "init", "-q", "-b", branch)
    script = Path(guest.__file__).with_name("guest_hook.py").read_text()
    hook_path = tmp_path / "hook.py"
    hook_path.write_text(script.replace("/opt/abel/own-branch", str(marker)))
    output = subprocess.run(
        [sys.executable, "-I", str(hook_path), *args], input=json.dumps({"cwd": str(project)}),
        cwd=tmp_path if kind == "agy" else project, capture_output=True, text=True, check=True, timeout=5,
    ).stdout
    if not managed:
        assert output == ("{}\n" if kind == "agy" else "")
        return
    if kind == "agy":
        reply = json.loads(output)
        told = reply["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert reply == {"injectSteps": [{"systemMessage": {"systemMessage": told}}]}
    else:
        told = output.strip()

    assert "Commit your work on this branch." not in told
    assert ("a branch of your own, abel/review," if branch else "a branch of your own in") in told
    assert "Work only on this branch in this worktree." in told
    assert "Follow the owner's requested delivery state" in told
    assert "Commit only when explicitly authorised by the owner or an applicable owner-approved workflow policy." in told
    assert "independent review before committing, stop for review with your changes unstaged and uncommitted." in told
    assert "If the delivery state is unspecified, leave your changes unstaged and uncommitted for inspection." in told
    assert "Do not switch branches, merge, rebase, delete branches or push without explicit authorisation for that action." in told
    assert "Report changed files, test commands and results, and what is staged, unstaged or committed." in told
    assert "Files that git ignores (dependencies, build output, .env) are not here." in told
    assert "An AGENTS.md or CLAUDE.md that git ignores is a copy." in told
    assert "tell the owner, since the copy goes with this folder." in told


def test_antigravity_gets_its_hooks_beside_the_owners(tmp_path):
    from abel_core import guest
    guest.agy_hooks(tmp_path)
    written = tmp_path / ".gemini" / "config" / "hooks.json"
    assert json.loads(written.read_text()) == {"abel": guest.AGY_HOOKS} and written.stat().st_mode & 0o777 == 0o600
    written.write_text(json.dumps({"mine": {"Stop": []}, "abel": {"enabled": False}}))
    guest.agy_hooks(tmp_path)
    assert json.loads(written.read_text()) == {"mine": {"Stop": []}, "abel": guest.AGY_HOOKS}
    for broken in ("[1]", "{", "[" * 100_000):
        written.write_text(broken)
        guest.agy_hooks(tmp_path)
        assert json.loads(written.read_text()) == {"abel": guest.AGY_HOOKS}


def test_antigravity_isolated_guest_home_preserves_auth_while_host_gemini_is_denied(tmp_path, monkeypatch):
    from abel_core import guest
    from abel_core.permissions import Policy

    host_home = tmp_path / "host-home"
    (host_home / ".gemini").mkdir(parents=True)
    (host_home / ".gemini/oauth_creds.json").write_text('{"kind": "synthetic-host-fixture"}\n')
    project = tmp_path / "project"
    project.mkdir()

    # Host Policy blocks host ~/.gemini and ABEL's state directory.
    policy = Policy.default(home=host_home, etc=tmp_path / "etc")
    assert not policy.is_readable(host_home / ".gemini/oauth_creds.json")

    # Inside Antigravity's designated isolated guest home, hooks setup preserves synthetic auth files
    # and guest.mounts binds the isolated home to GUEST_HOME without mounting host ~/.gemini.
    guest_home = tmp_path / "state/agent-homes/agy"
    creds = guest_home / ".gemini/oauth_creds.json"
    settings = guest_home / ".gemini/antigravity-cli/settings.json"
    settings.parent.mkdir(parents=True)
    creds.write_text('{"kind": "synthetic-guest-fixture"}\n')
    settings.write_text('{"theme": "dark"}\n')

    guest.agy_hooks(guest_home)
    assert creds.read_text() == '{"kind": "synthetic-guest-fixture"}\n'
    assert settings.read_text() == '{"theme": "dark"}\n'
    assert json.loads((guest_home / ".gemini/config/hooks.json").read_text()) == {"abel": guest.AGY_HOOKS}

    monkeypatch.setattr(guest, "_check_socket", lambda _: None)
    program = tmp_path / "agy-bin"
    program.write_text("#!/bin/sh\n")
    made = guest.mounts(program, project, guest_home, tmp_path / "display", tmp_path / "hook", "")
    bind_at = made.index(str(guest_home))
    assert made[bind_at - 1] == "--bind" and made[bind_at + 1] == guest.GUEST_HOME
    assert str(host_home / ".gemini") not in made


@pytest.mark.parametrize("version, refused_", [("1.5.31", True), ("1.4.99", True), ("1.5.32", False), ("2.0.0", False), ("no idea", False)])
def test_an_antigravity_that_loses_a_first_prompt_is_not_given_one(tmp_path, version, refused_):
    program = tmp_path / "agy"
    program.write_text(f"#!/bin/sh\necho {version}\n")
    program.chmod(0o755)
    kind = agents.BUILT_IN["agy"]
    assert agents.argv(kind, str(tmp_path)) == [str(program)]  # without a prompt it is fine
    if refused_:
        assert "agy update" in refused("no_agent", agents.argv, kind, str(tmp_path), "hello")
    else:
        assert agents.argv(kind, str(tmp_path), "hello") == [str(program), "--prompt-interactive", "hello"]


@pytest.mark.parametrize("payload, told", [
    ({"conversationId": "a-1", "rootConversationId": "a-1", "cwd": "/srv/lab", "terminationReason": "NO_TOOL_CALL", "fullyIdle": True}, ("done", "a-1", "lab")),
    ({"conversationId": "a-1", "rootConversationId": "a-1", "cwd": "/srv/lab", "terminationReason": "ERROR"}, ("error", "a-1", "lab")),
    ({"conversationId": "b-2", "rootConversationId": "a-1", "cwd": "/srv/lab"}, None),  # a helper it started: the agent itself goes on
    (["no object"], None),
])  # fmt: skip
def test_what_antigravity_reports(tmp_path, payload, told):
    import socket
    import sys

    from abel_core import guest
    script = Path(guest.__file__).with_name("guest_hook.py").read_text().replace("/run/guest/abel-notify.sock", str(tmp_path / "s"))
    (tmp_path / "hook.py").write_text(script)
    with socket.socket(socket.AF_UNIX) as heard:
        heard.bind(str(tmp_path / "s"))
        heard.listen()
        heard.settimeout(0.2)
        done = subprocess.Popen([sys.executable, "-I", str(tmp_path / "hook.py"), "session", "done", "--source", "antigravity"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        done.stdin.write(json.dumps(payload).encode())
        done.stdin.close()
        heard.settimeout(5 if told else 1)
        try:
            line, _ = heard.accept()
        except TimeoutError:
            assert told is None
        else:
            with line, line.makefile("rb") as stream:
                event = json.loads(stream.readline())
                line.sendall(b"{}\n")
            assert (event["event"], event["id"], event["project"]) == told and event["source"] == "antigravity"
        assert json.loads(done.stdout.read()) == {} and done.wait(5) == 0  # it must print JSON


@pytest.mark.parametrize("where", [".codex", ".codex/hooks.json"])
def test_hooks_are_never_written_through_a_link_the_agent_planted(tmp_path, where):
    from abel_core import guest
    owners = tmp_path / "owners-file"
    owners.write_text("mine")
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True) if where != ".codex" else home.mkdir()
    (home / where).symlink_to(owners if where.endswith(".json") else tmp_path)
    with pytest.raises(OSError):
        guest.codex_hooks(home)
    assert owners.read_text() == "mine" and not (tmp_path / "hooks.json").exists()


def test_codex_runs_without_its_server_and_with_its_whole_package(tmp_path, monkeypatch):
    from abel_core import guest
    assert guest.no_daemon(()) == ("--no-daemon",) and guest.no_daemon(("a prompt",)) == ("--no-daemon", "a prompt")
    assert guest.no_daemon(("resume", "an-id")) == ("resume", "--no-daemon", "an-id")
    monkeypatch.setattr(guest, "_check_socket", lambda _: None)
    package = tmp_path / "releases" / "1"
    (package / "bin").mkdir(parents=True)
    (package / "codex-package.json").write_text("{}")
    made = guest.mounts(package / "bin" / "codex", tmp_path, tmp_path / "home", tmp_path / "display", tmp_path / "hook", "")
    assert made[made.index(str(package)) - 1] == "--ro-bind" and str(package / "bin" / "codex") not in made


@pytest.fixture
def slirp():
    from abel_core.bridge import binary
    found = binary("slirp4netns")
    if not found.is_file() or subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True).returncode:
        pytest.skip("needs slirp4netns and a working bubblewrap")
    return found


def test_a_network_helper_that_comes_late_still_gets_in(tmp_path, slirp):
    """After a boot it is slow to load, and bwrap has moved on to its second user namespace by then."""
    from abel_core import guest
    late = tmp_path / "late"
    late.write_text(f'#!/bin/sh\nsleep 0.3\nexec {slirp} "$@"\n')
    late.chmod(0o755)
    options = ["--unshare-all", "--die-with-parent", "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib64",
               "--proc", "/proc", "--dev", "/dev"]  # --dev is what makes the second one
    assert guest._sandbox(options, str(late), "t1", ["/usr/bin/true"], tmp_path) == 0


def test_an_agent_is_told_when_its_terminal_changes_size(tmp_path, slirp):
    """--new-session takes the terminal away from it, so the kernel tells only the supervisor."""
    options = ["--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib64",
               "--proc", "/proc", "--dev", "/dev"]
    agent = ["/usr/bin/bash", "-c", "trap 'stty size; exit' WINCH; stty size; while :; do sleep 0.1; done"]
    code = f"from pathlib import Path; from abel_core import guest; guest._sandbox({options!r}, {str(slirp)!r}, 't1', {agent!r}, Path({str(tmp_path)!r}))"
    ours, its = pty.openpty()
    termios.tcsetwinsize(ours, (30, 100))
    runs = subprocess.Popen(["setsid", "--ctty", sys.executable, "-c", code], stdin=its, stdout=its, stderr=its)
    os.close(its)
    said = b""

    def says(words):
        nonlocal said
        while words not in said and select.select([ours], [], [], 10)[0]:
            said += os.read(ours, 4096)
        assert words in said

    try:
        says(b"30 100")
        termios.tcsetwinsize(ours, (43, 153))
        says(b"43 153")
        assert runs.wait(10) == 0
    finally:
        runs.terminate()
        runs.wait(10)
        os.close(ours)


def test_the_owners_hooks_and_name_hold_in_the_sandbox_and_it_knows_its_branch(tmp_path, home, slirp, monkeypatch):
    from abel_core import guest
    from abel_core.worktrees import Worktrees
    hooks = tmp_path / "own" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "pre-commit").write_text('#!/bin/sh\nexec "$(dirname "$(readlink -f "$0")")/../scan"\n')
    (hooks.parent / "scan").write_text("#!/bin/sh\n! git diff --cached | grep -q forbidden\n")
    (hooks.parent / "private-strings").write_text("not for an agent")
    for one in (hooks / "pre-commit", hooks.parent / "scan"):
        one.chmod(0o755)
    config = tmp_path / "gitconfig"
    config.write_text(f'[user]\n\tname = "O \\"W\\" Ner"\n\temail = o@example.com\n[core]\n\thooksPath = {hooks}\n[credential]\n\thelper = secret-helper\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    lab, agent_home, out = home / "lab", tmp_path / "agent-home", tmp_path / "agent-home" / "out"
    folder, branch, _ = Worktrees(tmp_path / "trees").make(str(lab), "lab", "x")
    agent_home.mkdir()
    monkeypatch.setattr(guest, "_check_socket", lambda _: None)
    (tmp_path / "socket").touch()
    script = """exec > "$HOME/out" 2>&1
/opt/abel/bin/abel context < /dev/null
here=$PWD; cd /; echo "{\\"cwd\\": \\"$here\\"}" | /opt/abel/bin/abel context --source antigravity; cd "$here"
echo fine > b; git add b; git commit -qm one && echo committed; git log -1 --format='by %an <%ae>'
echo forbidden > c; git add c; git commit -qm two || echo stopped
ls /etc/abel/git; git config --get credential.helper; echo changed > /etc/abel/git/scan || echo read-only"""
    options = guest.mounts(Path("/usr/bin/sh"), Path(folder), agent_home, tmp_path / "socket", tmp_path / "socket", str(lab))
    guest._sandbox(options, str(slirp), "t1", ["/usr/bin/sh", "-c", script], tmp_path)
    said = out.read_text()
    agy = json.loads(next(line for line in said.splitlines() if line.startswith("{")))  # in the shape its docs give
    assert f"a branch of your own, {branch}," in agy["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert f"a branch of your own, {branch}," in said and 'committed\nby O "W" Ner <o@example.com>\nstopped\n' in said, said
    assert "read-only" in said and "private-strings" not in said and "secret-helper" not in said, said


# --- the checkouts and plans the list is grouped by -------------------------------------------------


def lists(desk):
    project = desk.view()["projects"][0]
    return project["trees"], project["plans"], {one["id"]: one for one in project["terminals"]}


def test_the_view_says_where_each_terminal_is(desk, lab, log, home):
    agent, shell = desk.agent_start(lab, "claude", "worktree", title="names"), desk.terminal_new(lab)
    beside = desk.terminal_new(lab, beside=agent.name)
    trees, plans, told = lists(desk)
    assert [(one["id"], one["branch"], one["main"], one["linked"], one["there"]) for one in trees] == [
        (str(home / "lab"), "main", True, False, True), (agent.folder, "abel/names", False, True, True)]  # fmt: skip
    assert (told[agent.name]["tree"], told[beside.name]["tree"], told[shell.name]["tree"]) == (agent.folder, agent.folder, str(home / "lab"))
    assert [(one["name"], one["state"], one["done"], one["of"], one["running"]) for one in plans] == [("Main", "active", 0, 0, 0)]


def test_the_list_starts_no_git(desk, lab, log, monkeypatch):
    desk.agent_start(lab, "claude", "worktree")
    desk.terminal_new(lab)
    from abel_core import worktrees

    monkeypatch.setattr(worktrees, "_git", lambda *a, **k: pytest.fail("git was started for the list"))
    assert len(desk.view()["projects"][0]["trees"]) == 2


def test_an_objective_names_its_folder_also_when_done(desk, lab, log):
    from abel_core.objectives import Objective

    one = desk.plans.accept(lab, 0, "First", [Objective("O1", "Find names", "g", ("ok",))])
    first = desk.handoff(lab, "O1", one.revision, "go", "claude")["terminal"]
    two = desk.plans.at(one.id, desk.plans.get(lab).stamp).manage(lab, one.revision, "create", "Second")
    two = desk.plans.accept(lab, two.revision, "Second", [Objective("O1", "Draw them", "g", ("ok",))])
    second = desk.handoff(lab, "O1", two.revision, "go", "claude")["terminal"]
    _, plans, told = lists(desk)
    assert [(told[name]["plan_id"], told[name]["objective"], told[name]["task"]["title"]) for name in (first, second)] == [
        (one.id, "O1", "Find names"), (two.id, "O1", "Draw them")]  # fmt: skip
    assert [(plan["name"], plan["of"], plan["running"]) for plan in plans] == [("Main", 1, 1), ("Second", 1, 1)]
    desk.objective_status(lab, "O1", "done")  # the selected plan's
    _, plans, told = lists(desk)
    assert (told[second]["objective"], told[second]["task"]) == ("", {"key": "O1", "title": "Draw them", "status": "done"})
    assert told[first]["objective"] == "O1" and [plan["done"] for plan in plans] == [0, 1]


def test_another_agent_in_the_same_worktree(desk, lab, log, home):
    first = desk.agent_start(lab, "claude", "worktree", title="names")
    started(log)
    shell = desk.terminal_new(lab, beside=first.name)
    assert "works in that folder" in desk.agent_card(lab, shell.name)["taken"]
    refused("busy_folder", desk.agent_start, lab, "codex", "beside", beside=first.name)
    end(desk, first.name)
    card = desk.agent_card(lab, shell.name)
    assert (card["taken"], card["branch"], card["beside"]) == ("", "abel/names", shell.name)
    second = desk.agent_start(lab, "codex", "beside", beside=shell.name, seen=card["seen"])
    assert started(log, 2)["cwd"] == first.folder
    assert (second.folder, second.branch, second.repo) == (first.folder, "abel/names", first.repo) and second.since
    refused("busy_folder", desk.terminal_again, first.name)  # it would be the second one in there
    refused("still_running", desk.worktree_remove, first.name)
    desk.terminal_close(first.name)  # no question: the folder is still shown by the others
    end(desk, second.name)
    assert shell.title in refused("still_running", desk.worktree_remove, second.name)


def test_beside_is_only_a_terminal_of_this_project_in_an_agents_folder(desk, lab, log, home):
    (home / "web").mkdir()
    web, shell = desk.project_new(str(home / "web")).id, desk.terminal_new(lab)
    refused("bad_message", desk.terminal_new, web, beside=shell.name)
    refused("not_found", desk.terminal_new, lab, beside="t99")
    for work in (desk.agent_card, lambda *a: desk.agent_start(lab, "claude", "beside", beside=a[1])):
        refused("bad_message", work, lab, shell.name)  # the project's own folder has the ordinary card
    refused("not_found", desk.agent_start, lab, "claude", "beside")
    row = desk.agent_start(lab, "claude", "worktree")
    started(log)
    end(desk, row.name)
    shutil.move(row.folder, row.folder + "-moved")
    refused("bad_folder", desk.terminal_new, lab, beside=row.name)
    refused("bad_folder", desk.agent_start, lab, "codex", "beside", beside=row.name)
    assert lists(desk)[0][1] | {"branch": ""} == {"id": row.folder, "branch": "", "commit": "", "git": False, "linked": False, "there": False, "main": False, "made": True}


def test_a_line_names_a_terminal_and_never_a_folder(desk, lab):
    from abel_core import desk_line

    def read(**more):
        return desk_line.parse(json.dumps({"type": "terminal_new", "project": lab, "kind": "shell", **more}).encode())

    assert read(beside="t7").beside == "t7" and read().beside == ""
    for bad in ({"beside": "/etc"}, {"beside": "t0"}, {"beside": "t7\n"}, {"folder": "/etc"}):
        assert read(**bad) is None, bad


# --- a worktree is what git says it is now, not what was written down when it was made -----------------


@pytest.fixture
def left(desk, lab, log):
    """A worktree whose agent has ended, with a shell in it: (the agent's row, the shell's)."""
    row = desk.agent_start(lab, "claude", "worktree", title="names")
    started(log)
    shell = desk.terminal_new(lab, beside=row.name)
    end(desk, row.name)
    return row, shell


def agents_in(desk):
    return [one.name for one in desk.store.terminals() if one.kind == "agent"]


def test_the_card_shows_the_branch_that_is_there_now(desk, lab, log, left):
    row, shell = left
    git(row.folder, "switch", "-q", "-c", "feature/other")
    card = desk.agent_card(lab, row.name)
    assert (card["branch"], card["taken"]) == ("feature/other", "")
    assert rows(desk)[row.name]["on"] == "feature/other"
    second = desk.agent_start(lab, "codex", "beside", beside=shell.name, seen=card["seen"])
    assert (second.branch, second.folder) == ("feature/other", row.folder)  # what is written down is what was shown
    assert started(log, 2)["cwd"] == row.folder


def test_a_branch_switched_after_the_card_stops_the_start(desk, lab, left):
    row, shell = left
    card = desk.agent_card(lab, shell.name)
    git(row.folder, "switch", "-q", "-c", "feature/other")
    said = refused("old_card", desk.agent_start, lab, "codex", "beside", beside=shell.name, seen=card["seen"])
    assert "feature/other" in said and agents_in(desk) == [row.name]
    assert desk.agent_start(lab, "codex", "beside", beside=shell.name, seen=desk.agent_card(lab, shell.name)["seen"]).branch == "feature/other"


def test_a_branch_switched_while_it_is_being_started_stops_it(desk, lab, log, left, monkeypatch):
    """After the first look, with the row made and the screen being got ready."""
    row, shell = left
    card, real = desk.agent_card(lab, shell.name), desk._launch_agent

    def slow(*args):
        git(row.folder, "switch", "-q", "-c", "feature/late")
        return real(*args)

    monkeypatch.setattr(desk, "_launch_agent", slow)
    assert "feature/late" in refused("old_card", desk.agent_start, lab, "codex", "beside", beside=shell.name, seen=card["seen"])
    assert agents_in(desk) == [row.name] and len([one for one in log() if isinstance(one, dict)]) == 1


def test_a_commit_on_the_same_branch_is_no_other_place(desk, lab, left):
    row, shell = left
    card = desk.agent_card(lab, shell.name)
    Path(row.folder, "more").write_text("x")
    commit(row.folder)
    second = desk.agent_start(lab, "codex", "beside", beside=shell.name, seen=card["seen"])
    assert second.since == git(row.folder, "rev-parse", "HEAD") != row.since


def test_nothing_starts_in_a_worktree_without_its_card(desk, lab, left):
    refused("old_card", desk.agent_start, lab, "codex", "beside", beside=left[1].name)
    refused("old_card", desk.agent_start, lab, "codex", "beside", beside=left[1].name, seen="x")


def test_no_agent_starts_where_no_branch_is_checked_out(desk, lab, left):
    row, shell = left
    before = desk.agent_card(lab, shell.name)
    git(row.folder, "switch", "-q", "--detach")
    card = desk.agent_card(lab, shell.name)
    assert row.since[:8] in card["taken"] and "No branch" in card["taken"] and card["branch"] == ""
    for seen in (before["seen"], card["seen"]):
        assert "No branch" in refused("no_branch", desk.agent_start, lab, "codex", "beside", beside=shell.name, seen=seen)
    assert "No branch" in refused("no_branch", desk.terminal_again, row.name)
    assert rows(desk)[row.name]["on"] == ""
    git(row.folder, "switch", "-q", "abel/names")
    desk.terminal_again(row.name)


def test_open_again_is_for_the_branch_it_worked_on(desk, lab, left):
    row, _ = left
    git(row.folder, "switch", "-q", "-c", "feature/other")
    said = refused("other_branch", desk.terminal_again, row.name)
    assert "feature/other" in said and "abel/names" in said and rows(desk)[row.name]["state"] == "ended"
    git(row.folder, "switch", "-q", "abel/names")
    desk.terminal_again(row.name)


def test_a_worktree_made_again_in_the_same_folder_is_another_one(desk, lab, home, left):
    row, shell = left
    card = desk.agent_card(lab, shell.name)
    git(home / "lab", "worktree", "remove", row.folder)
    git(home / "lab", "worktree", "add", "-q", row.folder, "abel/names")  # even on the same branch
    assert "Another worktree" in refused("old_card", desk.agent_start, lab, "codex", "beside", beside=shell.name, seen=card["seen"])


def test_another_repository_in_its_place_gets_no_agent(desk, lab, home, left):
    row, shell = left
    card = desk.agent_card(lab, shell.name)
    git(home / "lab", "worktree", "remove", row.folder)
    other = home / "other"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    (other / "a").write_text("x\n")
    commit(other)
    git(other, "worktree", "add", "-q", "-b", "abel/names", row.folder)
    for work in (lambda: desk.agent_start(lab, "codex", "beside", beside=shell.name, seen=card["seen"]), lambda: desk.terminal_again(row.name),
                 lambda: desk.worktree_remove(row.name, sure=True) if desk.terminal_close(shell.name, sure=True) is None else None):  # fmt: skip
        assert "another repository" in refused("bad_folder", work)
    assert "another repository" in desk.agent_card(lab, row.name)["taken"] and Path(row.folder, "a").exists()


def test_a_moved_worktree_and_one_put_in_its_place(desk, lab, home, left, log):
    row, shell = left
    second = desk.agent_start(lab, "codex", "worktree", title="draw")
    started(log, 2)
    end(desk, second.name)
    shutil.move(row.folder, row.folder + "-moved")
    assert "not there" in desk.agent_card(lab, row.name)["taken"]
    refused("bad_folder", desk.terminal_again, row.name)
    shutil.move(second.folder, row.folder)  # of the same repository, but git has it elsewhere
    assert "moved" in desk.agent_card(lab, shell.name)["taken"]
    assert "moved" in refused("bad_folder", desk.agent_start, lab, "codex", "beside", beside=shell.name, seen="x")
    said = refused("keeps_folder", desk.terminal_close, second.name) if Path(second.folder).exists() else ""
    assert said == "" and desk.terminal_close(second.name) is None  # its folder is gone: nothing is left behind


def test_a_folder_git_no_longer_knows_gets_no_agent(desk, lab, left):
    row, shell = left
    Path(row.folder, ".git").unlink()
    assert "worktree" in desk.agent_card(lab, shell.name)["taken"]
    refused("bad_folder", desk.agent_start, lab, "codex", "beside", beside=shell.name, seen="x")


def test_the_projects_own_folder_is_held_to_its_card_too(desk, lab, home):
    card = desk.agent_card(lab)
    git(home / "lab", "switch", "-q", "-c", "other")
    for place in ("worktree", "folder"):
        assert "other" in refused("old_card", desk.agent_start, lab, "claude", place, seen=card["seen"])
    assert agents_in(desk) == [] and "abel/" not in git(home / "lab", "branch", "--list")
    assert desk.agent_start(lab, "claude", "worktree", seen=desk.agent_card(lab)["seen"]).branch == "abel/claude-code"
    plain = home / "plain"
    plain.mkdir()
    project = desk.project_new(str(plain)).id
    desk.agent_start(project, "claude", "folder", seen=desk.agent_card(project)["seen"])


def test_a_handoff_is_held_to_its_card_too(desk, lab, home):
    from abel_core.objectives import Objective

    plan = desk.plans.accept(lab, 0, "First", [Objective("O1", "Find names", "g", ("ok",))])
    card = desk.handoff_card(lab, "O1")
    git(home / "lab", "switch", "-q", "-c", "other")
    refused("old_card", desk.handoff, lab, "O1", plan.revision, "go", "claude", seen=card["seen"])
    assert desk.plans.get(lab).objectives[0].status == "pending" and agents_in(desk) == []
    desk.handoff(lab, "O1", plan.revision, "go", "claude", seen=desk.handoff_card(lab, "O1")["seen"])


# --- a worktree outlives the row of the agent it was made for ------------------------------------------


def test_after_its_agent_is_closed_a_shell_keeps_the_worktree(desk, lab, log, home, left):
    row, shell = left
    Path(row.folder, "done").write_text("x\n")
    commit(row.folder)
    desk.terminal_close(row.name)  # the shell still shows the folder: nothing to ask
    assert changes(desk, shell.name) == ("abel/names", {"done": (1, 0, False)}, 1)  # what the closed one did, too
    tree = lists(desk)[0][1]
    assert (tree["made"], tree["main"], tree["branch"]) == (True, False, "abel/names")
    refused("still_running", desk.worktree_remove, shell.name)
    card = desk.agent_card(lab, shell.name)
    assert (card["taken"], card["branch"]) == ("", "abel/names")
    second = desk.agent_start(lab, "codex", "beside", beside=shell.name, seen=card["seen"])
    assert (second.branch, second.repo, started(log, 2)["cwd"]) == ("abel/names", str(home / "lab"), row.folder)
    refused("busy_folder", desk.agent_start, lab, "claude", "beside", beside=shell.name, seen=card["seen"])
    refused("still_running", desk.worktree_remove, second.name)


def test_the_last_terminal_of_a_worktree_never_goes_without_a_word(desk, lab, log, left):
    row, shell = left
    desk.terminal_close(row.name)
    said = refused("keeps_folder", desk.terminal_close, shell.name)
    assert "abel/names" in said and shell.name in rows(desk)
    desk.terminal_close(shell.name, sure=True)
    assert Path(row.folder).exists()


def test_a_running_last_one_says_both(desk, lab, log):
    row = desk.agent_start(lab, "claude", "worktree", title="names")
    started(log)
    said = refused("keeps_folder", desk.terminal_close, row.name)
    assert said.startswith("Claude Code still runs in it") and "abel/names" in said
    desk.terminal_new(lab, beside=row.name)
    assert "folder" not in refused("still_running", desk.terminal_close, row.name)


def test_a_worktree_is_removed_from_a_shell_when_no_agent_is_left(desk, lab, log, home, left):
    row, shell = left
    desk.terminal_close(row.name)
    subprocess.run(desk.tmux.argv("send-keys", "-t", f"=abel-{shell.name}:", "exit", "Enter"), check=True)
    wait_for(lambda: rows(desk)[shell.name]["state"] == "ended")
    Path(row.folder, "new").write_text("x")
    refused("unsaved", desk.worktree_remove, shell.name)
    commit(row.folder)
    assert "abel/names" in refused("not_sure", desk.worktree_remove, shell.name)
    desk.worktree_remove(shell.name, sure=True)
    assert not Path(row.folder).exists() and shell.name not in rows(desk) and "abel/names" in git(home / "lab", "branch", "--list")
    refused("bad_message", desk.worktree_remove, desk.terminal_new(lab).name)  # never the project's own folder


def test_agents_one_after_another_keep_the_worktrees_beginning(desk, lab, log, left):
    row, shell = left
    Path(row.folder, "first").write_text("x\n")
    commit(row.folder)
    second = desk.agent_start(lab, "codex", "beside", beside=shell.name, seen=desk.agent_card(lab, shell.name)["seen"])
    started(log, 2)
    Path(row.folder, "second").write_text("x\n")
    commit(row.folder)
    assert set(changes(desk, second.name)[1]) == {"second"}
    end(desk, second.name)
    desk.terminal_close(row.name)
    assert set(changes(desk, second.name)[1]) == {"first", "second"}  # nobody else could show the first one's work
    desk.terminal_close(second.name)
    assert set(changes(desk, shell.name)[1]) == {"first", "second"}


def test_an_agent_of_another_project_keeps_to_its_own_repository(desk, lab, home, left):
    row, shell = left
    desk.terminal_close(row.name)
    web = home / "web"
    web.mkdir()
    git(web, "init", "-q", "-b", "main")
    (web / "a").write_text("x\n")
    commit(web)
    project = desk.project_new(str(web)).id
    moved = desk.terminal_new(lab, beside=shell.name)
    desk.terminal_move(moved.name, project)
    assert "another repository" in desk.agent_card(project, moved.name)["taken"]
    desk.terminal_move(shell.name, project)  # this one has what is known of the worktree
    card = desk.agent_card(project, shell.name)
    assert card["taken"] == "" and desk.agent_start(project, "claude", "beside", beside=shell.name, seen=card["seen"]).repo == str(home / "lab")


def test_terminal_hooks_and_exit_zero_prove_no_remote_outcome(peer):
    from test_runs import observe, send

    fixture = peer(adapter("terminal"))
    d = fixture.d
    ticket = send(d, fixture.start())
    assert d.delivery(ticket).state == "process_started"
    states = agents.States()
    states.started("t1")
    assert states.report("t1", "original", "working")
    assert states.report("t1", "helper", "done") is None
    assert states.report("t1", "original", "done")
    with pytest.raises(DeskError, match="Inspect"):
        observe(d, ticket, "completed", fixture.target(ticket))
    exited = d.exited(ticket, fixture.target(ticket), 0)
    assert exited.state == "process_exited" and exited.manual
    observe(d, ticket, "writers_gone", fixture.target(ticket))
    state = d.inspect(ticket.run)
    assert state["phase"] == "held" and state["attempts"][0]["outcome"] is None
    assert len(fixture.calls) == 1
