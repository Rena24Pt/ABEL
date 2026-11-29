"""Tests for the menus behind interactive commands: what a partial command still needs chosen."""

from __future__ import annotations

from pathlib import Path

import pytest

from kiri_core import commands, menus
from kiri_core.agent import Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.models import ModelError, ModelInfo
from kiri_core.permissions import Policy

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
    assert [(i.label, i.run) for i in m.items] == [("Inkling 2 Mini", "/model Inkling 2 Mini"), ("gpt-oss-20b", "/model gpt-oss-20b"), ("unload", "/model unload")]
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


def test_a_model_server_that_is_down_gives_no_menu(tmp_path) -> None:
    agent = agent_with(tmp_path, Models("a", down=True))
    assert menus.menu(agent, "/model") is None and menus.menu(agent, "/load") is None  # the command then runs and says so
    agent.models = None
    assert menus.menu(agent, "/model") is None


def test_a_long_list_is_cut_and_says_so(tmp_path) -> None:
    agent = agent_with(tmp_path, Models(*[f"model-{n:02}" for n in range(40)]))
    m = menus.menu(agent, "/model")
    assert len(m.items) == menus.MAX_ITEMS == 12 and m.items[-1].run == "/model unload"
    assert [i.label for i in m.items[:11]] == [f"model-{n:02}" for n in range(11)]
    assert m.note == "29 more: type the name instead"
    assert menus.menu(agent_with(tmp_path, Models("a", "b")), "/model").note == ""


def test_brain_menu_switches_chat_brains_and_leads_cloud_agents_to_cloud(with_brains) -> None:
    m = menus.menu(with_brains, "/brain")
    by = {i.label: i for i in m.items}
    assert m.title == "BRAIN" and list(by) == ["local", "far", "claude", "codex"]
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
