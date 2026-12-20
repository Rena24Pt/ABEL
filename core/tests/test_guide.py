"""Tests for the built-in guide (/guide): one Markdown file, shown by topic in the terminal."""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest

from abel_core import guide
from abel_core.__main__ import HELP, main
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.brains import CLOUD_MODES, TOOL_GROUPS
from abel_core.permissions import Policy

from fakes import FakeLLM


def run_cli(tmp_path: Path, *lines: str) -> str:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    agent = Agent(FakeLLM(), build_registry(Policy.default(home=home, etc=tmp_path / "etc")), AuditLog(tmp_path / "a.jsonl"))
    queue = list(lines)

    def fake_input(prompt: str = "") -> str:
        if not queue:
            raise EOFError
        return queue.pop(0)

    out = io.StringIO()
    main([], agent_factory=lambda: agent, input_fn=fake_input, stdout=out, stderr=out)
    return out.getvalue()


def test_the_guide_has_the_main_topics() -> None:
    topics = guide.topics()
    for name in ["start", "commands", "confirmations", "brains", "cloud", "privacy", "notes", "sessions", "voice", "rest", "memory", "chats", "panel", "terminals", "agents", "plans", "settings", "problems"]:
        assert name in topics, name
        assert len(topics[name]) > 200  # a real section, not a stub


def test_every_command_is_explained() -> None:
    text = guide.full_text()
    for command in sorted(set(re.findall(r"^\s+(/[a-z]+)", HELP, flags=re.M))):
        assert f"`{command}" in text, command


def test_every_tool_group_mode_and_settings_file_is_explained() -> None:
    brains = guide.topics()["brains"]
    for group in TOOL_GROUPS:
        assert f"`{group}`" in brains, group
    text = guide.full_text()
    for mode in ("read-only", "workspace", "full mode"):
        assert mode in text
    assert len(CLOUD_MODES) == 3  # a new mode needs a line in the guide
    for name in ("policy.toml", "cloud.toml", "brains.toml"):
        assert name in text


def test_the_guide_shows_how_to_make_a_brain() -> None:
    brains = guide.topics()["brains"]
    assert "[brains." in brains and 'kind = "tools"' in brains and 'kind = "claude-code"' in brains
    assert "remote" in brains


def test_guide_command_lists_the_topics(tmp_path) -> None:
    out = run_cli(tmp_path, "/guide")
    assert "/guide brains" in out and "/guide cloud" in out


def test_guide_command_shows_one_topic(tmp_path) -> None:
    out = run_cli(tmp_path, "/guide brains")
    assert "brains.toml" in out
    assert "## Cloud" not in out  # only the topic that was asked for


def test_guide_command_with_an_unknown_topic(tmp_path) -> None:
    out = run_cli(tmp_path, "/guide quantum")
    assert "/guide brains" in out


def test_help_points_to_the_guide() -> None:
    assert "/guide" in HELP


@pytest.mark.parametrize("word", ["/home/", "localhost:8080/admin"])
def test_the_guide_has_no_machine_specific_paths(word: str) -> None:
    assert word not in guide.full_text()



def test_cloud_and_agent_git_limits_are_in_the_guide():
    topics = guide.topics()
    assert "Writable cloud modes" in topics["cloud"]
    assert "protected desk agent" in topics["cloud"]
    assert "git-sync" in topics["agents"]
