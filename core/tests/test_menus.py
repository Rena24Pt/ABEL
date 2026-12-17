"""Tests for the menus behind interactive commands: what a partial command still needs chosen."""

from __future__ import annotations

from pathlib import Path

import pytest

from abel_core import commands, menus
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.models import ModelError, ModelInfo
from abel_core.permissions import Policy

from fakes import FakeLLM
from test_trust import make  # a session with several brains


class Models:
    """A model server whose model names are given; the first is loaded."""

    def __init__(self, *names: str, down: bool = False) -> None:
        self.names, self.down = list(names), down
        self.loaded: str | None = names[0] if names else None

    def list(self) -> list[ModelInfo]:
        if self.down:
            raise ModelError("unreachable", "The model server is not running.")
        return [ModelInfo(n, n.title(), "loaded" if n == self.loaded else "unloaded", n == self.loaded, 32768) for n in self.names]

    def switch(self, name: str) -> ModelInfo:
        if name not in self.names:
            raise ModelError("not_found", f"There is no model called {name}.")
        self.loaded = name
        return next(m for m in self.list() if m.id == name)

    def unload(self) -> None:
        self.loaded = None


def agent_with(tmp_path: Path, models: Models | None = None) -> Agent:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    return Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy, models=models or Models("small-q4", "big-q3"))


BRAINS = """
[brains.local]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.far]
kind = "tools"
url = "https://models.example.org/v1"
location = "remote"
model = "far-1"

[brains.claude]
kind = "claude-code"
modes = ["read_only", "workspace", "full"]

[brains.codex]
kind = "codex"
"""


@pytest.fixture
def agent(tmp_path: Path) -> Agent:
    return agent_with(tmp_path)


@pytest.fixture
def with_brains(tmp_path: Path) -> Agent:
    (tmp_path / "home").mkdir()
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    _, made, _, _ = make(tmp_path, policy, BRAINS)
    return made


# --- the model and the simple menus -------------------------------------------------------------------


def test_a_complete_command_has_no_menu(agent) -> None:
    for line in ["/model small-q4", "/rest on", "/reset", "/help", "/unload", "/guide cloud", "hello", "", "/nosuch", "/rest sideways"]:
        assert menus.menu(agent, line) is None, line
    assert menus.menu(agent, "  /rest  ").title == "REST"  # spaces around a bare command do not matter


def test_the_bare_slash_lists_every_command(agent) -> None:
    m = menus.menu(agent, "/")
    assert m.title == "COMMANDS"
    by_label = {i.label: i for i in m.items}
    assert by_label["/model"].more == "/model" and by_label["/reset"].run == "/reset" and by_label["/help"].run == "/help"
    assert by_label["/unload"].run == "/unload" and by_label["/guide"].more == "/guide"
    assert set(by_label) == {name for name, _, _ in commands.COMMANDS}
    assert by_label["/reset"].detail == "forget the conversation"


def test_model_menu_offers_each_model_and_unload(tmp_path) -> None:
    agent = agent_with(tmp_path, Models("Inkling 2 Mini", "gpt-oss-20b"))
    m = menus.menu(agent, "/model")
    assert m.title == "MODEL"
    assert [(i.label, i.run) for i in m.items] == [("Inkling 2 Mini", "/load Inkling 2 Mini"), ("gpt-oss-20b", "/load gpt-oss-20b"), ("unload", "/model unload")]
    assert "loaded" in m.items[0].detail and "32K context" in m.items[0].detail
    load = menus.menu(agent, "/load")
    assert [(i.label, i.run) for i in load.items] == [("Inkling 2 Mini", "/load Inkling 2 Mini"), ("gpt-oss-20b", "/load gpt-oss-20b")]


def test_picking_a_model_with_a_space_in_its_name_loads_that_model(tmp_path) -> None:
    models = Models("small", "Inkling 2 Mini")
    agent = agent_with(tmp_path, models)
    item = menus.menu(agent, "/model").items[1]
    commands.run_text_command(agent, item.run)
    assert models.loaded == "Inkling 2 Mini"
    commands.run_text_command(agent, menus.menu(agent, "/load").items[0].run)
    assert models.loaded == "small"


def test_a_model_called_unload_can_be_picked(tmp_path) -> None:
    models = Models("unload", "small")
    agent = agent_with(tmp_path, models)
    commands.run_text_command(agent, menus.menu(agent, "/model").items[0].run)
    assert models.loaded == "unload"
    commands.run_text_command(agent, "/load small")
    commands.run_text_command(agent, "/load unload")
    assert models.loaded == "unload"
    commands.run_text_command(agent, "/unload")
    assert models.loaded is None


def test_a_model_server_that_is_down_gives_no_menu(tmp_path) -> None:
    agent = agent_with(tmp_path, Models("a", down=True))
    assert menus.menu(agent, "/model") is None and menus.menu(agent, "/load") is None  # the command then runs and says so
    agent.models = None
    assert menus.menu(agent, "/model") is None


def test_a_long_list_is_cut_and_says_so(tmp_path) -> None:
    agent = agent_with(tmp_path, Models(*[f"model-{n:02}" for n in range(40)]))
    m = menus.menu(agent, "/model")
    assert len(m.items) == menus.MAX_ITEMS == 16 and m.items[-1].run == "/model unload"
    assert [i.label for i in m.items[:15]] == [f"model-{n:02}" for n in range(15)]
    assert m.note == "25 more: type the name instead"
    assert menus.menu(agent_with(tmp_path, Models("a", "b")), "/model").note == ""


def test_brain_menu_switches_chat_brains_and_leads_cloud_agents_to_cloud(with_brains) -> None:
    m = menus.menu(with_brains, "/brain")
    by = {i.label: i for i in m.items}
    assert m.title == "BRAIN" and list(by) == ["local", "far", "claude", "codex", "add a brain", "remove a brain"]
    assert by["local"].run == "/brain local" and by["far"].run == "/brain far"
    assert by["claude"].more == "/cloud --brain claude" and by["codex"].more == "/cloud --brain codex"
    assert "talking to it now" in by["local"].detail and "this machine" in by["local"].detail
    assert "another machine" in by["far"].detail and "far-1" in by["far"].detail and "now" not in by["far"].detail
    assert "cloud agent" in by["codex"].detail


def test_without_brain_profiles_there_is_no_brain_menu(agent) -> None:
    assert menus.menu(agent, "/brain") is None


def test_rest_and_guide_menus(agent) -> None:
    rest = menus.menu(agent, "/rest")
    assert rest.title == "REST" and [(i.label, i.run) for i in rest.items] == [("rest now", "/rest on"), ("wake up", "/rest off")]
    assert rest.note == agent.rest.describe()
    g = menus.menu(agent, "/guide")
    assert g.title == "GUIDE" and g.items[0] == menus.Item("overview", "the short guide", run="/guide")
    assert any(i.run == "/guide cloud" and i.label == "cloud" and i.detail for i in g.items)


def test_an_item_is_exactly_one_kind_and_is_cleaned() -> None:
    for bad in [dict(), dict(run="/a", more="/b"), dict(more="/b", fill="/c "), dict(run="/a", more="/b", fill="/c ")]:
        with pytest.raises(ValueError):
            menus.Item("x", **bad)
    item = menus.Item("a\x1b[31m" + "b" * 100, "c\nd" + "e" * 200, run="/x")
    assert "\x1b" not in item.label and len(item.label) <= menus.MAX_LABEL == 60
    assert "\n" not in item.detail and len(item.detail) <= menus.MAX_DETAIL == 80


def test_a_menu_as_a_message(agent) -> None:
    message = menus.as_message(menus.menu(agent, "/rest"), "/rest")
    assert message == {"type": "menu", "for": "/rest", "title": "REST", "note": agent.rest.describe(),
                       "items": [{"label": "rest now", "detail": message["items"][0]["detail"], "run": "/rest on"},
                                 {"label": "wake up", "detail": message["items"][1]["detail"], "run": "/rest off"}]}  # fmt: skip
    root = menus.as_message(menus.menu(agent, "/"), "/")
    assert all(len([k for k in ("run", "more", "fill") if k in i]) == 1 for i in root["items"])


# --- the stepped menus: /cloud, /memory, /cd ------------------------------------------------------------


import shlex  # noqa: E402

from abel_core.context import MAX_RECENT_FOLDERS, Context  # noqa: E402
from abel_core.memory import Memory  # noqa: E402


class Program:
    def __init__(self, name: str, modes: tuple[str, ...]) -> None:
        self.name, self.modes = name, modes


@pytest.fixture
def cloudy(with_brains, tmp_path: Path) -> Agent:
    """Brains: claude (read_only, workspace, full) and codex (read_only, workspace); a current folder with a space."""
    with_brains.cloud.backend.modes = ("read_only", "workspace", "full")
    with_brains.cloud.backends["codex"] = Program("codex", ("read_only", "workspace"))
    here = tmp_path / "home" / "My Project"
    here.mkdir()
    with_brains.context.change(with_brains.policy, str(here))
    return with_brains


def test_cloud_asks_for_the_brain_then_the_mode_then_the_folder(cloudy, tmp_path) -> None:
    first = menus.menu(cloudy, "/cloud")
    assert first.title == "CLOUD · BRAIN" and [i.more for i in first.items] == ["/cloud --brain claude", "/cloud --brain codex"]
    assert "default" in first.items[0].detail  # the brain /cloud uses when none is named
    modes = menus.menu(cloudy, "/cloud --brain codex")
    assert modes.title == "CLOUD · MODE" and [i.label for i in modes.items] == ["read-only", "workspace"]  # no full mode for codex
    assert modes.items[0].more == "/cloud --brain codex --mode read_only" and modes.items[1].fill == "/cloud --brain codex --mode workspace "
    assert [i.label for i in menus.menu(cloudy, "/cloud --brain claude").items] == ["read-only", "workspace", "full"]
    folders = menus.menu(cloudy, "/cloud --brain codex --mode read_only")
    assert folders.title == "CLOUD · MAY READ"
    assert folders.items[0] == menus.Item("no folder", "only the task text is sent", fill="/cloud --brain codex --mode read_only ")
    here = tmp_path / "home" / "My Project"
    assert folders.items[1].label == "this folder" and "My Project" in folders.items[1].detail
    assert folders.items[1].fill == f"/cloud --brain codex --mode read_only --folder {shlex.quote(str(here))} " and "'" in folders.items[1].fill
    assert len(folders.items) == 2


def test_the_filled_cloud_line_parses_back_to_the_same_choices(cloudy, tmp_path) -> None:
    fill = menus.menu(cloudy, "/cloud --brain codex --mode read_only").items[1].fill
    assert commands.parse_cloud_command(fill + "what is in here?") == {
        "folders": [str(tmp_path / "home" / "My Project")], "brain": "codex", "mode": "read_only", "task": "what is in here?"}  # fmt: skip
    assert commands.parse_cloud_command("/cloud --mode read-only --new look at this") == {"folders": [], "mode": "read_only", "new_session": True, "task": "look at this"}


def test_a_task_with_an_apostrophe_after_a_quoted_folder_keeps_both_whole(cloudy, tmp_path) -> None:
    # Found in review: the picker fills in a quoted folder, and "what's" then unbalanced the quotes.
    here = str(tmp_path / "home" / "My Project")
    fill = menus.menu(cloudy, "/cloud --brain codex --mode read_only").items[1].fill
    assert commands.parse_cloud_command(fill + "what's in here?") == {"folders": [here], "brain": "codex", "mode": "read_only", "task": "what's in here?"}
    assert commands.parse_cloud_command(fill + "it's Abel's   folder, isn't it") == {"folders": [here], "brain": "codex", "mode": "read_only", "task": "it's Abel's   folder, isn't it"}
    assert commands.parse_cloud_command("/cloud --new what's this") == {"folders": [], "new_session": True, "task": "what's this"}
    assert commands.parse_cloud_command("/cloud don't panic") == {"folders": [], "task": "don't panic"}
    assert commands.parse_cloud_command("/cloud --folder 'unclosed path and a task") is None  # the option itself is broken
    assert commands.parse_cloud_command("/cloud --mode sideways what's this") is None


def test_cloud_with_a_task_or_a_bad_option_has_no_menu(cloudy) -> None:
    for line in ["/cloud explain this", "/cloud --brain codex explain", "/cloud --brain nosuch", "/cloud --brain local", "/cloud --mode sideways",
                 "/cloud --brain codex --mode full", "/cloud --brain codex --mode workspace", "/cloud --brain codex --mode read_only --folder /srv/work",
                 "/cloud --brain codex --model x", "/cloud --brain codex --budget 1", "/cloud --brain codex --new", "/cloud --brain"]:  # fmt: skip
        assert menus.menu(cloudy, line) is None, line  # the command runs and answers as it always did


def test_no_current_folder_means_no_this_folder_row(cloudy) -> None:
    cloudy.context.cwd = None
    assert [i.label for i in menus.menu(cloudy, "/cloud --brain codex --mode read_only").items] == ["no folder"]


def test_one_cloud_brain_skips_the_first_step(tmp_path) -> None:
    (tmp_path / "home").mkdir()
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    one = '[brains.local]\nkind = "tools"\nurl = "http://127.0.0.1:8080/v1"\n\n[brains.claude]\nkind = "claude-code"\n'
    _, agent, _, _ = make(tmp_path, policy, one)
    m = menus.menu(agent, "/cloud")
    assert m.title == "CLOUD · MODE" and m.items[0].more == "/cloud --brain claude --mode read_only"


def test_without_a_cloud_there_is_no_cloud_menu(agent) -> None:
    assert menus.menu(agent, "/cloud") is None


@pytest.fixture
def remembering(agent, tmp_path) -> Agent:
    agent.memory = Memory(tmp_path / "state" / "memory.db")
    agent.memory.add("prefers short answers")
    agent.memory.add("studies networking on Tuesdays")
    agent.memory.add_chat_note("They planned to rebuild the lab network next week.")
    return agent


def test_memory_lists_facts_and_notes_and_a_pick_offers_to_forget(remembering) -> None:
    m = menus.menu(remembering, "/memory")
    assert m.title == "MEMORY" and [i.more for i in m.items[:-1]] == ["/memory choose 1", "/memory choose 2", "/memory choose c1"]
    assert m.items[0].label == "1: prefers short answers" and m.items[2].label.startswith("c1: They planned")
    assert m.items[-1] == menus.Item("show all", "the whole list as text", run="/memory")
    sure = menus.menu(remembering, "/memory choose 2")
    assert sure.title == "FORGET THIS?" and sure.note == "studies networking on Tuesdays"
    assert [(i.label, i.run, i.more) for i in sure.items] == [("forget it", "/memory forget 2", None), ("keep it", None, "/memory")]
    assert menus.menu(remembering, "/memory choose c1").items[0].run == "/memory forget c1"
    for line in ["/memory choose 99", "/memory choose c9", "/memory choose", "/memory choose x", "/memory dance", "/memory choose 2 no",
                 "/memory forget 2", "/memory forget c1", "/memory forget 99"]:  # a typed "forget" forgets at once, as it always did
        assert menus.menu(remembering, line) is None, line


def test_the_picked_forget_is_the_typed_command_and_choose_alone_changes_nothing(remembering) -> None:
    picked = menus.menu(remembering, "/memory choose 2").items[0].run
    assert "Forgotten: studies networking" in commands.run_text_command(remembering, picked)
    assert [f.text for f in remembering.memory.facts()] == ["prefers short answers"]
    assert "Usage" in commands.run_text_command(remembering, "/memory choose 1") and len(remembering.memory.facts()) == 1
    assert "Usage" in commands.run_text_command(remembering, "/memory forget 1 yes") and len(remembering.memory.facts()) == 1


def test_a_long_memory_is_cut_but_all_of_it_can_be_shown(remembering) -> None:
    for n in range(20):
        remembering.memory.add(f"fact number {n}")
    m = menus.menu(remembering, "/memory")
    assert len(m.items) == menus.MAX_ITEMS and m.items[-1].run == "/memory" and m.note == "8 more: choose \"show all\""


def test_an_empty_memory_has_no_menu(agent, tmp_path) -> None:
    assert menus.menu(agent, "/memory") is None
    agent.memory = Memory(tmp_path / "state" / "memory.db")
    assert menus.menu(agent, "/memory") is None


def folders_in(tmp_path: Path, *names: str) -> list[Path]:
    made = []
    for name in names:
        (tmp_path / "home" / name).mkdir(parents=True, exist_ok=True)
        made.append((tmp_path / "home" / name).resolve())
    return made


def test_cd_offers_recent_folders_home_and_typing_a_path(agent, tmp_path) -> None:
    a, b, cd = folders_in(tmp_path, "a", "b", "c d")
    agent.context = Context()
    for folder in (b, cd, a):  # a is where she is now; "c d" was before it, b before that
        agent.context.change(agent.policy, str(folder))
    m = menus.menu(agent, "/cd")
    assert m.title == "FOLDER" and m.note == "now: ~/a"
    assert [(i.label, i.run, i.fill) for i in m.items] == [("~/c d", f"/cd {cd}", None), ("~/b", f"/cd {b}", None), ("home", "/cd ~", None), ("type a path", None, "/cd ")]
    commands.run_text_command(agent, m.items[0].run)  # a space needs no quoting: /cd takes the rest of the line
    assert agent.context.cwd == cd
    assert menus.menu(agent, "/cd ~/a") is None
    agent.context = Context()
    assert menus.menu(agent, "/cd").note == "now: no current folder"
    agent.context = None
    assert menus.menu(agent, "/cd") is None


def test_recent_folders_are_kept_newest_first_without_repeats_and_survive_a_restart(tmp_path) -> None:
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    made = folders_in(tmp_path, *[f"f{n}" for n in range(10)])
    kept = tmp_path / "state" / "recent-folders"
    context = Context(recent_file=kept)
    for folder in [*made, made[3], made[9]]:  # two of them twice; f9 is where she ends
        context.change(policy, str(folder))
    recent = context.recent_folders(policy)
    assert len(recent) == MAX_RECENT_FOLDERS == 8 and context.cwd == made[9] and made[9] not in recent
    assert recent[:3] == [made[3], made[8], made[7]] and len(set(recent)) == 8
    assert (kept.stat().st_mode & 0o777) == 0o600
    again = Context(recent_file=kept)  # a new start: no current folder yet, so the last one is offered too
    assert again.cwd is None and again.recent_folders(policy)[:2] == [made[9], made[3]] and len(again.recent_folders(policy)) == 8
    made[3].rmdir()  # gone since
    (tmp_path / "home" / ".ssh").mkdir()
    kept.write_text(f"{tmp_path / 'home' / '.ssh'}\nrelative/path\n\n{made[3]}\n{made[8]}\n" + "x" * 5000 + "\n")
    assert Context(recent_file=kept).recent_folders(policy) == [made[8]]  # denied, relative, gone and absurd lines are dropped
    kept.write_bytes(b"\xff\xfe\x00")
    assert Context(recent_file=kept).recent_folders(policy) == []
    assert Context().recent_folders(policy) == [] and Context(recent_file=tmp_path / "none" / "file").recent_folders(policy) == []


# --- over the socket: a command may be answered with a menu ----------------------------------------------


import threading  # noqa: E402

from abel_core.ipc import PROTOCOL, IpcServer  # noqa: E402

from test_chat_commands import Client  # noqa: E402


@pytest.fixture
def served(agent, tmp_path):
    server = IpcServer(agent, tmp_path / "abel.sock")
    server.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Client(tmp_path / "abel.sock"), agent
    server.close()


def test_a_command_that_needs_a_choice_is_answered_with_a_menu_and_nothing_runs(served) -> None:
    her, agent = served
    her.send({"type": "command", "text": "/rest", "menus": True})
    answer = her.read()
    assert answer["type"] == "menu" and answer["for"] == "/rest" and answer["title"] == "REST"
    assert [i["run"] for i in answer["items"]] == ["/rest on", "/rest off"]
    her.send({"type": "command", "text": "/help"})  # the very next message is this one's answer: the menu sent nothing more
    assert her.read() == {"type": "state", "value": "thinking"}
    result = her.read()
    assert result["type"] == "command_result" and "/load" in result["text"]  # the help text, not what /rest would have said
    assert agent.rest.active is False


def test_without_the_flag_and_for_a_complete_command_nothing_changes(served) -> None:
    her, agent = served
    her.send({"type": "command", "text": "/rest"})
    assert [her.read()["type"] for _ in range(3)] == ["state", "command_result", "state"]
    her.send({"type": "command", "text": "/rest", "menus": False})
    assert [her.read()["type"] for _ in range(3)] == ["state", "command_result", "state"]
    her.send({"type": "command", "text": "/rest on", "menus": True})  # complete: it runs
    kinds = []
    while kinds[-2:] != ["command_result", "state"]:
        kinds.append(her.read()["type"])
    assert "menu" not in kinds and agent.rest.active is True


def test_a_menu_that_fails_to_build_falls_back_to_running_the_command(served, monkeypatch) -> None:
    her, _ = served
    monkeypatch.setattr(menus, "menu", lambda *a: 1 / 0)
    her.send({"type": "command", "text": "/rest", "menus": True})
    assert [her.read()["type"] for _ in range(3)] == ["state", "command_result", "state"]
    assert "/load" in her.command("/help")  # and the server keeps serving


def test_hello_says_the_version_and_a_menus_value_that_is_not_a_boolean_is_refused(served) -> None:
    her, _ = served
    assert her.hello["protocol"] == PROTOCOL == 24
    for bad in ["yes", 1, None, [True]]:
        her.send({"type": "command", "text": "/rest", "menus": bad})
        assert her.until("error")["code"] == "bad_message"


def test_reset_and_cloud_lines_still_take_their_own_paths_with_the_flag(served) -> None:
    her, _ = served
    her.send({"type": "command", "text": "/reset", "menus": True})
    assert her.read() == {"type": "reset_done"}
    her.send({"type": "command", "text": "/cloud", "menus": True})  # no cloud here: no menu, the usage line as always
    assert her.read()["type"] == "command_result"


def test_every_guide_topic_fits_in_its_menu(agent) -> None:
    from abel_core import guide

    g = menus.menu(agent, "/guide")
    assert g.note == "" and len(g.items) == len(guide.topics()) + 1  # found live: two topics were cut off at 12 rows


# --- adding and removing a brain from the chat box ------------------------------------------------------


def test_the_one_line_form_of_brain_add_is_read() -> None:
    parse = commands.parse_brain_add
    assert parse("/brain add --kind codex mycodex") == ("mycodex", {"kind": "codex"})
    assert parse("/brain add --kind codex --model gpt-5.5-codex cx") == ("cx", {"kind": "codex", "model": "gpt-5.5-codex"})
    assert parse("/brain add --kind claude-code --model opus --modes read_only,workspace strong") == ("strong", {"kind": "claude-code", "model": "opus", "modes": ["read_only", "workspace"]})
    assert parse("/brain add --kind tools --url http://localhost:1234/v1 qwen") == ("qwen", {"kind": "tools", "url": "http://localhost:1234/v1"})
    assert parse("/brain add --kind tools --url https://api.venice.example/v1 --model m-1 --key venice venice") == (
        "venice", {"kind": "tools", "url": "https://api.venice.example/v1", "location": "remote", "model": "m-1", "key": "venice"})
    for bad in ["/brain add", "/brain add --kind codex", "/brain add mycodex", "/brain add --kind codex a b", "/brain add --kind", "/brain add --nosuch x --kind codex n",
                "/brain add --kind codex --kind tools n", "/brain add --kind sideways n", "/brain add --kind codex 'unclosed", "/brain add --kind codex --model", "/brain remove x"]:  # fmt: skip
        assert parse(bad) is None, bad


def test_brain_menu_ends_with_add_and_remove(with_brains) -> None:
    rows = menus.menu(with_brains, "/brain").items
    assert [(i.label, i.more) for i in rows[-2:]] == [("add a brain", "/brain add"), ("remove a brain", "/brain remove")]
    add = menus.menu(with_brains, "/brain add")
    assert add.title == "ADD A BRAIN" and [i.fill for i in add.items] == ["/brain add --kind tools --url ", "/brain add --kind claude-code ", "/brain add --kind codex "]
    assert all(i.detail for i in add.items) and "name" in add.note
    remove = menus.menu(with_brains, "/brain remove")
    assert remove.title == "REMOVE A BRAIN" and [(i.label, i.run) for i in remove.items] == [("far", "/brain remove far"), ("codex", "/brain remove codex")]
    # "local" is where she starts and "claude" is the brain for /cloud: not offered
    assert menus.menu(with_brains, "/brain add --kind codex x") is None and menus.menu(with_brains, "/brain remove far") is None


# --- saved chats and folders ----------------------------------------------------------------------------

from abel_core.chats import Chats  # noqa: E402


@pytest.fixture
def chatty(agent, tmp_path) -> Agent:
    """Two folders (one with instructions and a brain) and three chats."""
    store = Chats(tmp_path / "state" / "chats.db")
    store.add_folder("networking")
    store.set_folder("networking", instructions="You are my teacher.\nQuiz me.", brain="far")
    store.add_folder("notes")
    store.create("Subnets", "networking", [("q", "a"), ("q2", "a2")], local_only=False)
    store.create("Loose talk", None, [("q", "a")], local_only=False)
    store.create("VLANs; and 'more'", "networking", [("q", "a")], local_only=False)
    agent.chats = store
    return agent


def rows(agent, line: str) -> list[tuple]:
    return [(i.label, i.run, i.more, i.fill) for i in menus.menu(agent, line).items]


def test_the_chats_menu_lists_folders_and_unsorted_chats(chatty) -> None:
    m = menus.menu(chatty, "/chats")
    assert m.title == "CHATS"
    assert rows(chatty, "/chats") == [("new chat", None, "/chats new", None), ("networking/", None, "/chats in networking", None), ("notes/", None, "/chats in notes", None),
                                      ("2: Loose talk", None, "/chats choose 2", None), ("folders", None, "/folder", None)]  # fmt: skip
    assert "2 chats" in m.items[1].detail and "empty" in m.items[2].detail
    assert rows(chatty, "/chats new") == [("no folder", "/reset", None, None), ("networking", "/chats new networking", None, None), ("notes", "/chats new notes", None, None)]
    inside = menus.menu(chatty, "/chats in networking")
    assert inside.title == "CHATS · networking" and rows(chatty, "/chats in networking") == [
        ("new chat here", "/chats new networking", None, None), ("3: VLANs; and 'more'", None, "/chats choose 3", None), ("1: Subnets", None, "/chats choose 1", None)]  # fmt: skip


def test_a_chats_own_menu_and_its_steps(chatty) -> None:
    one = menus.menu(chatty, "/chats choose 1")
    assert one.title == "Subnets" and "2 turns" in one.note
    assert rows(chatty, "/chats choose 1") == [("continue it", "/chats open 1", None, None), ("rename", None, None, "/chats rename 1 "),
                                               ("move", None, "/chats moving 1", None), ("delete", None, "/chats deleting 1", None)]  # fmt: skip
    assert rows(chatty, "/chats moving 1") == [("unsorted", "/chats move 1 unsorted", None, None), ("networking", "/chats move 1 networking", None, None), ("notes", "/chats move 1 notes", None, None)]
    sure = menus.menu(chatty, "/chats deleting 1")
    assert sure.title == "DELETE THIS CHAT?" and "Subnets" in sure.note and rows(chatty, "/chats deleting 1") == [
        ("delete it", "/chats delete 1 sure", None, None), ("keep it", None, "/chats choose 1", None)]  # fmt: skip
    assert "/chats delete 1 sure" not in [r[1] for r in rows(chatty, "/chats choose 1")]  # never one step from the list to gone
    assert menus.menu(chatty, "/chats delete 1").title == "DELETE THIS CHAT?", "typed without 'sure', it asks the same"


def test_the_folder_menus(chatty) -> None:
    assert rows(chatty, "/folder") == [("networking", None, "/folder choose networking", None), ("notes", None, "/folder choose notes", None), ("add a folder", None, None, "/folder add ")]
    one = menus.menu(chatty, "/folder choose networking")
    assert one.title == "FOLDER · networking" and "far" in one.note and "You are my teacher." in one.note and "Quiz me" not in one.note
    assert rows(chatty, "/folder choose networking") == [("instructions", None, None, "/folder instructions networking "), ("brain", None, "/folder braining networking", None),
                                                         ("rename", None, None, "/folder rename networking "), ("delete", None, "/folder deleting networking", None)]  # fmt: skip
    sure = menus.menu(chatty, "/folder deleting networking")
    assert sure.title == "DELETE THIS FOLDER?" and "unsorted" in sure.note and [r[1] or r[2] for r in rows(chatty, "/folder deleting networking")] == ["/folder delete networking", "/folder choose networking"]


def test_a_folders_brain_is_chosen_among_the_brains_he_chats_with(with_brains, tmp_path) -> None:
    with_brains.chats = Chats(tmp_path / "state" / "chats.db")
    with_brains.chats.add_folder("notes")
    assert menus.menu(with_brains, "/folder braining notes").title == "BRAIN FOR notes"
    assert rows(with_brains, "/folder braining notes") == [("none: the brain in use", "/folder brain notes none", None, None), ("local", "/folder brain notes local", None, None),
                                                           ("far", "/folder brain notes far", None, None)]  # fmt: skip  (the cloud agents are not offered)


def test_complete_chat_commands_and_unknown_things_have_no_menu(chatty) -> None:
    for line in ["/save", "/save A title", "/chats open 1", "/chats new networking", "/chats rename 1 x", "/chats move 1 notes", "/chats delete 1 sure", "/chats delete 99", "/chats choose 99",
                 "/chats in nosuch", "/chats moving 99", "/chats deleting x", "/folder choose nosuch", "/folder add x", "/folder braining nosuch", "/folder deleting nosuch",
                 "/chats choose", "/folder choose"]:  # fmt: skip
        assert menus.menu(chatty, line) is None, line
    root = {i.label: i for i in menus.menu(chatty, "/").items}
    assert root["/chats"].more == "/chats" and root["/folder"].more == "/folder" and root["/save"].run == "/save"
    for step in ["/chats choose 1", "/chats in networking", "/chats moving 1", "/chats deleting 1", "/folder choose notes", "/folder braining notes", "/folder deleting notes"]:
        assert "usage" in commands.run_text_command(chatty, step).lower(), step  # typed without the picker, a step is not a command


def test_with_nothing_saved_the_menus_still_lead_somewhere(agent, tmp_path) -> None:
    agent.chats = Chats(tmp_path / "state" / "chats.db")
    assert rows(agent, "/chats") == [("new chat", None, "/chats new", None), ("folders", None, "/folder", None)]
    assert rows(agent, "/folder") == [("add a folder", None, None, "/folder add ")]
    assert rows(agent, "/chats new") == [("no folder", "/reset", None, None)]
    agent.chats = None
    assert menus.menu(agent, "/chats") is None and menus.menu(agent, "/folder") is None


def test_a_long_list_of_chats_is_cut_and_all_of_it_can_be_shown(agent, tmp_path) -> None:
    agent.chats = Chats(tmp_path / "state" / "chats.db")
    for n in range(30):
        agent.chats.create(f"chat {n}", None, [("q", "a")], local_only=False)
    m = menus.menu(agent, "/chats")
    assert len(m.items) == menus.MAX_ITEMS and m.items[-1].label == "show all" and m.items[-1].run == "/chats" and "more" in m.note
    assert m.items[1].label == "30: chat 29"  # the newest first


# --- quick actions ------------------------------------------------------------------------------------


def test_quick_actions_follow_her_state(tmp_path: Path) -> None:
    agent = agent_with(tmp_path)
    labels = lambda: [item.label for item in menus.quick(agent)]  # noqa: E731
    assert labels() == ["Saved chats", "New conversation"]  # a model is loaded: nothing to load
    agent.models.unload()
    agent.llm.remembered_model = lambda installed: "big-q3" if "big-q3" in installed else None
    first = menus.quick(agent)[0]
    assert first.label == "Load big-q3" and first.run == "/load big-q3"
    agent.llm.remembered_model = lambda installed: None
    first = menus.quick(agent)[0]
    assert first.label == "Load a model" and first.fill == "/load "
    agent.rest.active = True
    assert "Wake" in labels() and next(i for i in menus.quick(agent) if i.label == "Wake").run == "/rest off"
    assert not any(label.startswith("Load") for label in labels())  # resting: the model stays out
    for item in menus.quick(agent):
        assert (item.run is None) != (item.fill is None) and item.more is None
    assert len(menus.quick(agent)) <= menus.MAX_QUICK == 4
    agent.models.down = True  # the model server does not answer: no guess about loading
    agent.rest.active = False
    assert labels() == ["Saved chats", "New conversation"]
    sent = menus.quick_message(agent)
    assert sent["type"] == "quick" and sent["items"][0] == {"label": "Saved chats", "run": "/chats"}


def test_the_quick_actions_are_sent_when_asked_for(served) -> None:
    her, _ = served
    her.send({"type": "quick_get"})
    answer = her.read()
    assert answer["type"] == "quick" and [i["label"] for i in answer["items"]] == ["Saved chats", "New conversation"]
    her.send({"type": "quick_get", "extra": 1})
    assert her.read()["type"] == "error"


def test_a_quick_action_never_carries_an_odd_model_name(tmp_path: Path) -> None:
    for odd in ("bad\nname", "x" * 300, "tab\there"):
        agent = agent_with(tmp_path, Models("fine", odd))
        agent.models.unload()
        agent.llm.remembered_model = lambda installed, odd=odd: odd
        first = menus.quick(agent)[0]
        assert first.label == "Load a model" and first.fill == "/load ", odd


def test_the_recent_folders_file_is_read_only_so_far(tmp_path) -> None:
    from abel_core.context import RECENT_FILE_BYTES, Context

    (tmp_path / "near").mkdir()
    (tmp_path / "far").mkdir()
    recent = tmp_path / "recent"
    recent.write_text(f"{tmp_path / 'near'}\n" + "x" * (RECENT_FILE_BYTES + 10) + f"\n{tmp_path / 'far'}\n")
    assert Context(recent_file=recent)._visited == [tmp_path / "near"]
