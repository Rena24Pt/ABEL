"""Tests for the system map, system status and notes tools (phase 2b, step 5)."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from pathlib import Path

import pytest

from kiri_core.agent import Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.cloud import CloudConfig, CloudResult, CloudService
from kiri_core.permissions import Policy, PolicyError
from kiri_core.tools import PermissionLevel, ToolError, ToolRegistry

from fakes import FakeLLM, calls, text


class Recorder:
    def __init__(self, approve: bool = True) -> None:
        self.approve = approve
        self.asked = []

    def confirm(self, request) -> bool:
        self.asked.append(request)
        return self.approve


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    smap = home / ".claude/skills/system-map"
    for f, content in [
        (smap / "SKILL.md", "# system-map\nThe machine in ten lines: Arch Linux, Hyprland.\n"),
        (smap / "references/audio.md", "# Audio\nPipeWire with WirePlumber. Default sink: speakers.\n"),
        (smap / "references/network.md", "# Network\nNetworkManager. Wired: eno1.\n"),
        (smap / "generated/services.md", "# Services\npipewire.service enabled\nbluetooth.service disabled\n"),
        (smap / "OPEN-ISSUES.md", "# Open issues\n- No image viewer installed.\n"),
        (smap / "CHANGELOG.md", "# Changelog\n" + "".join(f"## entry {i}\n- changed thing {i}\n" for i in range(400))),
        (smap / "INBOX.md", "# Package inbox\n"),
        (smap / "scripts/secret-scan.sh", "#!/bin/sh\necho SCRIPTMARKER\n"),
        (smap / "state/explicit.txt", "STATEMARKER\n"),
        (smap / ".git/config", "GITMARKER\n"),
        (home / ".ssh/id_ed25519", "KEYMARKER\n"),
        (home / "Vault/existing.md", "# Existing note\n"),
    ]:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content)
    (tmp_path / "etc").mkdir()
    return home


def load(home: Path, tmp_path: Path, body: str) -> Policy:
    cfg = tmp_path / "policy.toml"
    cfg.write_text(body)
    return Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    return load(home, tmp_path, '[local_only]\npaths = ["~/Vault"]\n\n[assistant]\n'
                                'system_map = "~/.claude/skills/system-map"\nnotes_file = "~/Vault/Kiri notes.md"\n')  # fmt: skip


@pytest.fixture
def registry(policy: Policy) -> ToolRegistry:
    return build_registry(policy, assistant=True, clock=lambda: datetime(2026, 11, 28, 14, 5))


def call(registry: ToolRegistry, name: str, **args) -> dict:
    return registry.call(name, args).data


def error(registry: ToolRegistry, tool: str, confirmer=None, /, **args) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(tool, args, confirm=confirmer)
    return info.value


# --- configuration -------------------------------------------------------------------


def test_assistant_section_is_parsed(policy: Policy, home: Path) -> None:
    assert policy.system_map == home / ".claude/skills/system-map"
    assert policy.notes_file == home / "Vault/Kiri notes.md"


def test_nothing_is_configured_by_default(home, tmp_path) -> None:
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    assert policy.system_map is None and policy.notes_file is None
    names = build_registry(policy, assistant=True).names()
    assert "system_status" in names  # needs no configuration
    assert "system_map" not in names and "add_note" not in names


@pytest.mark.parametrize(
    "body",
    ['[assistant]\nsystem_map = "relative/path"\n', "[assistant]\nnotes_file = 5\n", '[assistant]\nnotes = "~/x.md"\n'],
)
def test_bad_assistant_config_fails_closed(home, tmp_path, body: str) -> None:
    with pytest.raises(PolicyError):
        load(home, tmp_path, body)


def test_levels(registry: ToolRegistry) -> None:
    assert registry.level_of("system_map") is PermissionLevel.READ
    assert registry.level_of("system_status") is PermissionLevel.READ
    assert registry.level_of("add_note") is PermissionLevel.CHANGE


# --- system_map ----------------------------------------------------------------------


def test_without_a_topic_it_lists_the_topics(registry) -> None:
    topics = [t["topic"] for t in call(registry, "system_map")["topics"]]
    assert topics == ["overview", "open-issues", "changelog", "audio", "network", "facts/services"]


def test_a_topic_returns_that_document(registry) -> None:
    data = call(registry, "system_map", topic="audio")
    assert "PipeWire with WirePlumber" in data["content"]
    assert data["truncated"] is False
    assert "Arch Linux" in call(registry, "system_map", topic="overview")["content"]
    assert "pipewire.service enabled" in call(registry, "system_map", topic="facts/services")["content"]
    assert "No image viewer" in call(registry, "system_map", topic="OPEN-ISSUES")["content"]  # case does not matter


def test_find_returns_only_the_matching_lines(registry) -> None:
    data = call(registry, "system_map", topic="facts/services", find="bluetooth")
    assert "bluetooth.service disabled" in data["content"]
    assert "pipewire" not in data["content"]
    assert call(registry, "system_map", topic="facts/services", find="zzz-nothing")["content"] == ""


def test_long_documents_are_cut(policy) -> None:
    registry = build_registry(dataclasses.replace(policy, max_read_bytes=500), assistant=True)
    data = call(registry, "system_map", topic="changelog")
    assert data["truncated"] is True and len(data["content"]) <= 500


@pytest.mark.parametrize(
    "topic",
    ["../../../.ssh/id_ed25519", "audio/../../../.ssh/id_ed25519", "/etc/passwd", "scripts/secret-scan", "state/explicit",
     ".git/config", "facts/../scripts/secret-scan", "inbox", "audio.md\x00", "no-such-topic", "facts/"],
)  # fmt: skip
def test_only_the_maps_documents_can_be_read(registry, topic: str) -> None:
    err = error(registry, "system_map", topic=topic)
    assert err.code in ("not_found", "invalid_arguments")
    assert "MARKER" not in str(err)


def test_a_symlink_inside_the_map_cannot_point_outside(registry, home) -> None:
    (home / ".claude/skills/system-map/references/keys.md").symlink_to(home / ".ssh/id_ed25519")
    assert error(registry, "system_map", topic="keys").code in ("not_found", "invalid_arguments")
    assert "keys" not in [t["topic"] for t in call(registry, "system_map")["topics"]]


def test_the_map_is_still_denied_to_the_ordinary_file_tools(registry) -> None:
    # The system_map tool is the one narrow exception; ~/.claude stays on the denylist.
    assert error(registry, "read_file", path="~/.claude/skills/system-map/references/audio.md").code == "denied_path"
    assert error(registry, "list_dir", folder="~/.claude/skills/system-map").code == "denied_path"


def test_audit_summary_has_the_topic_not_the_content(registry) -> None:
    result = registry.call("system_map", {"topic": "audio"})
    assert result.audit["topic"] == "audio"
    assert "PipeWire" not in repr(result.audit)


def test_a_missing_map_folder_is_a_clear_error(home, tmp_path) -> None:
    policy = load(home, tmp_path, '[assistant]\nsystem_map = "~/nowhere"\n')
    assert error(build_registry(policy, assistant=True), "system_map").code == "not_found"


def test_using_the_map_makes_the_conversation_local_only(policy, tmp_path) -> None:
    # The map is full of details about this machine: it must not leave inside a cloud task.
    class NeverBackend:
        name, modes = "never", ("read_only",)

        def run(self, request) -> CloudResult:
            raise AssertionError("not used")

    audit = AuditLog(tmp_path / "audit.jsonl")
    cloud = CloudService(policy, CloudConfig(), NeverBackend(), audit)
    llm = FakeLLM(calls(("system_map", {"topic": "network"})),
                  calls(("escalate_to_cloud", {"task": "explain eno1", "reason": "deep"})), text("I can't send that."))  # fmt: skip
    confirmer = Recorder()
    Agent(llm, build_registry(policy, cloud=cloud, assistant=True), audit, confirmer=confirmer, cloud=cloud).handle("go")
    assert confirmer.asked == []
    assert json.loads(llm.calls[2]["messages"][-1]["content"])["error_code"] == "local_only"


# --- system_status -------------------------------------------------------------------


def test_system_status_reports_live_facts(registry) -> None:
    data = call(registry, "system_status")
    assert data["memory"]["total_gb"] > 0 and 0 <= data["memory"]["used_percent"] <= 100
    assert data["disks"] and all(d["total_gb"] > 0 and 0 <= d["used_percent"] <= 100 for d in data["disks"])
    assert data["uptime_hours"] >= 0
    assert len(data["load"]) == 3
    assert isinstance(data["kernel"], str) and data["kernel"]


# --- add_note ------------------------------------------------------------------------


def notes(home: Path) -> Path:
    return home / "Vault/Kiri notes.md"


def test_add_note_asks_then_appends_a_dated_line(registry, home) -> None:
    confirmer = Recorder()
    registry.call("add_note", {"text": "The router admin page is at the usual address."}, confirm=confirmer)
    content = notes(home).read_text()
    assert content.endswith("- 2026-11-28 14:05: The router admin page is at the usual address.\n")
    details = dict(confirmer.asked[0].details)
    assert details["Note"] == "The router admin page is at the usual address."
    assert details["File"] == "~/Vault/Kiri notes.md"


def test_notes_are_appended_and_existing_text_is_kept(registry, home) -> None:
    notes(home).write_text("# My notes\n\nold line without newline at the end")
    registry.call("add_note", {"text": "first"}, confirm=Recorder())
    registry.call("add_note", {"text": "second"}, confirm=Recorder())
    lines = notes(home).read_text().splitlines()
    assert lines[:3] == ["# My notes", "", "old line without newline at the end"]
    assert lines[-2:] == ["- 2026-11-28 14:05: first", "- 2026-11-28 14:05: second"]


def test_a_new_notes_file_gets_a_heading(registry, home) -> None:
    registry.call("add_note", {"text": "hello"}, confirm=Recorder())
    assert notes(home).read_text().startswith("# Mr. Kiri notes\n")


@pytest.mark.parametrize("confirmer", [None, Recorder(False)])
def test_no_note_without_a_yes(registry, home, confirmer) -> None:
    assert error(registry, "add_note", confirmer, text="x").code in ("needs_confirmation", "declined")
    assert not notes(home).exists()


def test_multi_line_notes_stay_one_list_item(registry, home) -> None:
    registry.call("add_note", {"text": "line one\nline two\n\n# not a heading"}, confirm=Recorder())
    assert notes(home).read_text().endswith("- 2026-11-28 14:05: line one\n  line two\n  # not a heading\n")


def test_control_characters_are_removed_from_notes(registry, home) -> None:
    registry.call("add_note", {"text": "ok\x1b[2J\x00 done"}, confirm=Recorder())
    assert "\x1b" not in notes(home).read_text() and "\x00" not in notes(home).read_text()


@pytest.mark.parametrize("bad", ["", "   ", "x" * 2001])
def test_note_text_is_validated(registry, bad: str) -> None:
    assert error(registry, "add_note", Recorder(), text=bad).code == "invalid_arguments"


def test_the_notes_file_cannot_be_a_symlink_or_a_denied_place(home, tmp_path) -> None:
    link_policy = load(home, tmp_path, '[assistant]\nnotes_file = "~/Vault/Kiri notes.md"\n')
    notes(home).symlink_to(home / ".ssh/authorized_keys")
    confirmer = Recorder()
    assert error(build_registry(link_policy, assistant=True), "add_note", confirmer, text="x").code == "denied_path"
    assert not (home / ".ssh/authorized_keys").exists() and confirmer.asked == []
    denied_policy = load(home, tmp_path, '[assistant]\nnotes_file = "~/.ssh/notes.md"\n')
    assert error(build_registry(denied_policy, assistant=True), "add_note", Recorder(), text="x").code == "denied_path"


def test_the_notes_file_must_be_a_markdown_or_text_file(home, tmp_path) -> None:
    policy = load(home, tmp_path, '[assistant]\nnotes_file = "~/.bashrc"\n')
    assert error(build_registry(policy, assistant=True), "add_note", Recorder(), text="x").code == "invalid_arguments"
