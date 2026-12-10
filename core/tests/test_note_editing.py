"""Tests for editing notes on request (phase 2b, step 6): write_note and replace_in_note."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from abel_core.agent import build_registry
from abel_core.permissions import Policy, PolicyError
from abel_core.tools import PermissionLevel, ToolError, ToolRegistry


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
    for f, content in [
        (home / "Vault/study/tcp.md", "# TCP\n\nTCP uses a two-way handshake.\nIt is reliable.\n"),
        (home / "Vault/study/dup.md", "same line\nsame line\n"),
        (home / "Vault/.obsidian/app.json", "{}"),
        (home / "Documents/plain.md", "outside the vault\n"),
        (home / ".ssh/id_ed25519", "KEY"),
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
    return load(home, tmp_path, '[local_only]\npaths = ["~/Vault"]\n\n[assistant]\neditable = ["~/Vault"]\n')


@pytest.fixture
def registry(policy: Policy, tmp_path: Path) -> ToolRegistry:
    return build_registry(policy, assistant=True, clock=lambda: datetime(2026, 11, 28, 14, 5, 9),
                          undo_dir=tmp_path / "undo")  # fmt: skip


def ask(registry, tool: str, confirmer=None, /, **args):
    return registry.call(tool, args, confirm=confirmer)


def refused(registry, tool: str, confirmer=None, /, **args) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(tool, args, confirm=confirmer)
    return info.value


def shown(confirmer: Recorder) -> dict[str, str]:
    return dict(confirmer.asked[0].details)


# --- configuration -------------------------------------------------------------------


def test_editable_folders_come_from_the_local_config(policy, home) -> None:
    assert policy.editable_paths == (home / "Vault", (home / "Vault").resolve()) or (home / "Vault").resolve() in policy.editable_paths


def test_no_editing_tools_unless_a_folder_is_named(home, tmp_path) -> None:
    names = build_registry(Policy.default(home=home, etc=tmp_path / "etc"), assistant=True).names()
    assert "write_note" not in names and "replace_in_note" not in names


@pytest.mark.parametrize("body", ['[assistant]\neditable = "~/Vault"\n', '[assistant]\neditable = ["relative"]\n'])
def test_bad_editable_config_fails_closed(home, tmp_path, body: str) -> None:
    with pytest.raises(PolicyError):
        load(home, tmp_path, body)


def test_levels(registry) -> None:
    assert registry.level_of("write_note") is PermissionLevel.CHANGE
    assert registry.level_of("replace_in_note") is PermissionLevel.CHANGE


# --- write_note ----------------------------------------------------------------------


def test_create_a_note_asks_then_writes_it(registry, home) -> None:
    confirmer = Recorder()
    ask(registry, "write_note", confirmer, path="~/Vault/study/udp.md", text="# UDP\n\nNo handshake.")
    assert (home / "Vault/study/udp.md").read_text() == "# UDP\n\nNo handshake.\n"
    details = shown(confirmer)
    assert details["File"] == "~/Vault/study/udp.md"
    assert "new note" in details["Action"]
    assert details["Text"] == "# UDP\n\nNo handshake."


def test_append_to_a_note(registry, home) -> None:
    confirmer = Recorder()
    ask(registry, "write_note", confirmer, path="~/Vault/study/tcp.md", text="Ports identify services.", mode="append")
    assert (home / "Vault/study/tcp.md").read_text().endswith("It is reliable.\n\nPorts identify services.\n")
    assert "end of" in shown(confirmer)["Action"]


@pytest.mark.parametrize("confirmer", [None, Recorder(False)])
def test_nothing_is_written_without_a_yes(registry, home, confirmer) -> None:
    refused(registry, "write_note", confirmer, path="~/Vault/study/udp.md", text="x")
    assert not (home / "Vault/study/udp.md").exists()


@pytest.mark.parametrize(
    "args, code",
    [
        ({"path": "~/Documents/new.md", "text": "x"}, "not_editable"),  # readable, but not an editable folder
        ({"path": "~/Vault/.obsidian/hack.md", "text": "x"}, "denied_path"),
        ({"path": "~/.ssh/authorized_keys", "text": "x"}, "denied_path"),
        ({"path": "~/Vault/../Documents/new.md", "text": "x"}, "not_editable"),
        ({"path": "~/Vault/script.sh", "text": "x"}, "invalid_arguments"),  # notes only
        ({"path": "~/Vault/study/tcp.md", "text": "x"}, "already_exists"),  # create must not overwrite
        ({"path": "~/Vault/study/none.md", "text": "x", "mode": "append"}, "not_found"),
        ({"path": "~/Vault/no-such-folder/a.md", "text": "x"}, "not_found"),
        ({"path": "~/Vault/study/udp.md", "text": "   "}, "invalid_arguments"),
        ({"path": "~/Vault/study/udp.md", "text": "x", "mode": "overwrite"}, "invalid_arguments"),
    ],
)
def test_write_note_refuses_before_asking(registry, home, args, code: str) -> None:
    confirmer = Recorder()
    assert refused(registry, "write_note", confirmer, **args).code == code
    assert confirmer.asked == []
    assert (home / "Vault/study/tcp.md").read_text().startswith("# TCP")
    assert not (home / "Documents/new.md").exists()


def test_a_symlink_out_of_the_vault_is_not_editable(registry, home) -> None:
    (home / "Vault/escape").symlink_to(home / "Documents", target_is_directory=True)
    assert refused(registry, "write_note", Recorder(), path="~/Vault/escape/new.md", text="x").code == "not_editable"
    assert not (home / "Documents/new.md").exists()


def test_control_characters_are_removed_from_note_text(registry, home) -> None:
    ask(registry, "write_note", Recorder(), path="~/Vault/study/udp.md", text="ok\x1b[2J\x00 fine")
    assert (home / "Vault/study/udp.md").read_text() == "ok[2J fine\n"


# --- replace_in_note -----------------------------------------------------------------


def test_replace_asks_shows_both_texts_and_keeps_a_backup(registry, home, tmp_path) -> None:
    confirmer = Recorder()
    ask(registry, "replace_in_note", confirmer, path="~/Vault/study/tcp.md", find="two-way", replace="three-way")
    assert (home / "Vault/study/tcp.md").read_text() == "# TCP\n\nTCP uses a three-way handshake.\nIt is reliable.\n"
    details = shown(confirmer)
    assert details["Replace"] == "two-way" and details["With"] == "three-way"
    [backup] = list((tmp_path / "undo").iterdir())
    assert backup.name == "20261128-140509-tcp.md"
    assert backup.read_text() == "# TCP\n\nTCP uses a two-way handshake.\nIt is reliable.\n"
    assert backup.stat().st_mode & 0o077 == 0


def test_replace_with_nothing_removes_the_text(registry, home) -> None:
    confirmer = Recorder()
    ask(registry, "replace_in_note", confirmer, path="~/Vault/study/tcp.md", find="It is reliable.\n", replace="")
    assert (home / "Vault/study/tcp.md").read_text() == "# TCP\n\nTCP uses a two-way handshake.\n"
    assert "removed" in shown(confirmer)["With"]


@pytest.mark.parametrize(
    "args, code",
    [
        ({"path": "~/Vault/study/tcp.md", "find": "four-way", "replace": "x"}, "text_not_found"),
        ({"path": "~/Vault/study/dup.md", "find": "same line", "replace": "x"}, "ambiguous"),
        ({"path": "~/Vault/study/none.md", "find": "a", "replace": "b"}, "not_found"),
        ({"path": "~/Documents/plain.md", "find": "outside", "replace": "inside"}, "not_editable"),
        ({"path": "~/Vault/study/tcp.md", "find": "TCP", "replace": "TCP"}, "ambiguous"),  # also: appears twice
    ],
)
def test_replace_refuses_before_asking(registry, home, tmp_path, args, code: str) -> None:
    confirmer = Recorder()
    assert refused(registry, "replace_in_note", confirmer, **args).code == code
    assert confirmer.asked == [] and not (tmp_path / "undo").exists()
    assert (home / "Documents/plain.md").read_text() == "outside the vault\n"


@pytest.mark.parametrize("confirmer", [None, Recorder(False)])
def test_no_replacement_and_no_backup_without_a_yes(registry, home, tmp_path, confirmer) -> None:
    refused(registry, "replace_in_note", confirmer, path="~/Vault/study/tcp.md", find="two-way", replace="three-way")
    assert "two-way" in (home / "Vault/study/tcp.md").read_text()
    assert not (tmp_path / "undo").exists()


def test_create_never_overwrites_even_if_the_note_appears_after_the_check(registry, home, monkeypatch) -> None:
    # A note created by something else (a sync, the user) between the check and the write must survive.
    from abel_core.tools.notes import WriteNote

    target = (home / "Vault/study/tcp.md").resolve()
    monkeypatch.setattr(WriteNote, "_plan", lambda self, params: (target, "OVERWRITTEN"))
    assert refused(registry, "write_note", Recorder(), path="~/Vault/study/tcp.md", text="x").code == "already_exists"
    assert target.read_text().startswith("# TCP")


def test_a_folder_that_only_shares_the_name_prefix_is_not_editable(registry, home) -> None:
    (home / "Vault2").mkdir()
    (home / "Vault2/note.md").write_text("not in the vault\n")
    assert refused(registry, "write_note", Recorder(), path="~/Vault2/new.md", text="x").code == "not_editable"
    assert refused(registry, "replace_in_note", Recorder(), path="~/Vault2/note.md", find="not", replace="x").code == "not_editable"
