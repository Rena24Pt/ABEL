"""Tests for list_dir and read_file (phase 1, step 2), including malicious cases."""

from __future__ import annotations

import dataclasses
import os
import shutil
import signal
from pathlib import Path

import pytest

from abel_core.permissions import Policy
from abel_core.tools import PermissionLevel, ToolError, ToolRegistry
from abel_core.tools import files
from abel_core.tools.files import ListDir, ReadFile


@pytest.fixture
def fs(tmp_path: Path) -> dict[str, Path]:
    home = tmp_path / "home"
    etc = tmp_path / "etc"
    for f, text in [
        (home / ".config/hypr/hyprland.lua", "-- hyprland config\n"),
        (home / "Documents/notes.md", "# Notes\nbuy milk\n"),
        (home / "Documents/empty.txt", ""),
        (home / ".ssh/id_ed25519", "PRIVATE KEY"),
        (home / "project/.env", "TOKEN=abc"),
        (home / "project/main.py", "print('hi')\n"),
        (etc / "fstab", "UUID=x / btrfs defaults 0 0\n"),
        (tmp_path / "outside/secret.txt", "outside"),
    ]:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return {"home": home, "etc": etc, "tmp": tmp_path}


@pytest.fixture
def policy(fs) -> Policy:
    return Policy.default(home=fs["home"], etc=fs["etc"])


@pytest.fixture
def registry(policy: Policy) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(ListDir(policy))
    reg.register(ReadFile(policy))
    return reg


def error(registry: ToolRegistry, name: str, args: dict) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(name, args)
    return info.value


def read(registry: ToolRegistry, path: str) -> dict:
    return registry.call("read_file", {"path": path}).data


def listing(registry: ToolRegistry, folder: str) -> dict:
    return registry.call("list_dir", {"folder": folder}).data


# --- registration --------------------------------------------------------------------


def test_both_tools_are_read_level(policy: Policy) -> None:
    assert ListDir(policy).level is PermissionLevel.READ
    assert ReadFile(policy).level is PermissionLevel.READ


def test_schemas_expose_one_required_string(registry: ToolRegistry) -> None:
    by_name = {s["function"]["name"]: s["function"]["parameters"] for s in registry.schemas()}
    assert by_name["read_file"]["required"] == ["path"]
    assert by_name["list_dir"]["required"] == ["folder"]


# --- read_file: normal use -----------------------------------------------------------


def test_reads_a_text_file(registry: ToolRegistry, fs) -> None:
    data = read(registry, "~/Documents/notes.md")
    assert data["content"] == "# Notes\nbuy milk\n"
    assert data["path"] == str((fs["home"] / "Documents/notes.md").resolve())
    assert data["truncated"] is False
    assert data["size_bytes"] == len("# Notes\nbuy milk\n")


def test_reads_an_empty_file(registry: ToolRegistry) -> None:
    assert read(registry, "~/Documents/empty.txt")["content"] == ""


def test_reads_from_etc(registry: ToolRegistry, fs) -> None:
    assert "btrfs" in read(registry, str(fs["etc"] / "fstab"))["content"]


def test_truncates_large_files(policy: Policy, fs) -> None:
    (fs["home"] / "big.txt").write_text("a" * 100)
    tool = ReadFile(dataclasses.replace(policy, max_read_bytes=10))
    data = tool.run(tool.Params(path="~/big.txt")).data
    assert data["content"] == "a" * 10
    assert data["truncated"] is True
    assert data["size_bytes"] == 100


def test_truncation_never_splits_a_utf8_character(policy: Policy, fs) -> None:
    (fs["home"] / "accents.txt").write_text("é" * 10, encoding="utf-8")  # 2 bytes each
    tool = ReadFile(dataclasses.replace(policy, max_read_bytes=5))
    data = tool.run(tool.Params(path="~/accents.txt")).data
    assert data["content"] == "éé"
    assert data["truncated"] is True


def test_audit_summary_never_contains_the_content(registry: ToolRegistry) -> None:
    result = registry.call("read_file", {"path": "~/Documents/notes.md"})
    assert "buy milk" not in repr(result.audit)
    assert result.audit["bytes_read"] == len("# Notes\nbuy milk\n")


# --- read_file: refusals -------------------------------------------------------------


def test_denied_file_is_refused(registry: ToolRegistry) -> None:
    assert error(registry, "read_file", {"path": "~/.ssh/id_ed25519"}).code == "denied_path"
    assert error(registry, "read_file", {"path": "~/project/.env"}).code == "denied_path"


def test_gemini_credentials_are_blocked_and_hidden_by_file_tools(registry: ToolRegistry, fs) -> None:
    home = fs["home"]
    creds = home / ".gemini/oauth_creds.json"
    nested = home / ".gemini/antigravity-cli/settings.json"
    unrelated = home / "Documents/gemini-notes.md"
    for f, text in [
        (creds, '{"kind": "synthetic-fixture"}\n'),
        (nested, '{"mode": "SYNTHETIC_GEMINI_CFG_002"}\n'),
        (unrelated, "unrelated gemini notes\n"),
    ]:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    (home / "Documents/gemini-link.json").symlink_to(creds)
    (home / "Documents/gemini-dir").symlink_to(home / ".gemini", target_is_directory=True)

    for target in (
        "~/.gemini/oauth_creds.json",
        "~/.gemini/antigravity-cli/settings.json",
        "~/Documents/gemini-link.json",
        "~/Documents/gemini-dir/antigravity-cli/settings.json",
    ):
        assert error(registry, "read_file", {"path": target}).code == "denied_path"

    assert error(registry, "list_dir", {"folder": "~/.gemini"}).code == "denied_path"
    assert error(registry, "list_dir", {"folder": "~/.gemini/antigravity-cli"}).code == "denied_path"
    assert ".gemini" not in [e["name"] for e in listing(registry, "~")["entries"]]
    doc_names = [e["name"] for e in listing(registry, "~/Documents")["entries"]]
    assert "gemini-link.json" not in doc_names and "gemini-dir" not in doc_names
    assert "gemini-notes.md" in doc_names
    assert read(registry, "~/Documents/gemini-notes.md")["content"] == "unrelated gemini notes\n"


def test_outside_file_is_refused(registry: ToolRegistry, fs) -> None:
    err = error(registry, "read_file", {"path": str(fs["tmp"] / "outside/secret.txt")})
    assert err.code == "outside_allowed_folders"


def test_missing_file(registry: ToolRegistry) -> None:
    assert error(registry, "read_file", {"path": "~/nope.txt"}).code == "not_found"


def test_folder_is_not_a_file(registry: ToolRegistry) -> None:
    assert error(registry, "read_file", {"path": "~/Documents"}).code == "not_a_file"


def test_binary_file_is_refused(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
    assert error(registry, "read_file", {"path": "~/photo.png"}).code == "binary_file"


def test_non_utf8_file_is_refused(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "latin1.txt").write_bytes("café".encode("latin-1"))
    assert error(registry, "read_file", {"path": "~/latin1.txt"}).code == "binary_file"


def test_fifo_is_refused_without_blocking(registry: ToolRegistry, fs) -> None:
    # Opening a FIFO with no writer blocks forever unless O_NONBLOCK is used.
    # The alarm turns a hang into a test failure.
    os.mkfifo(fs["home"] / "pipe")

    def hung(signum, frame):
        raise AssertionError("read_file blocked on a FIFO")

    previous = signal.signal(signal.SIGALRM, hung)
    signal.alarm(5)
    try:
        assert error(registry, "read_file", {"path": "~/pipe"}).code == "not_a_file"
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_utf8_file_with_nul_bytes_is_refused(registry: ToolRegistry, fs) -> None:
    # Valid UTF-8 (so the decoder accepts it) but a NUL byte means binary.
    (fs["home"] / "data.bin").write_bytes(b"header\x00payload")
    assert error(registry, "read_file", {"path": "~/data.bin"}).code == "binary_file"


def test_symlink_to_a_device_is_refused(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "zeros").symlink_to("/dev/zero")
    assert error(registry, "read_file", {"path": "~/zeros"}).code == "outside_allowed_folders"


def test_unreadable_file(registry: ToolRegistry, fs) -> None:
    locked = fs["home"] / "locked.txt"
    locked.write_text("x")
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):
            pytest.skip("running as root: permission bits are not enforced")
        assert error(registry, "read_file", {"path": "~/locked.txt"}).code == "no_access"
    finally:
        locked.chmod(0o600)


def test_rejects_paths_longer_than_the_schema_allows(registry: ToolRegistry) -> None:
    assert error(registry, "read_file", {"path": "~/" + "a" * 5000}).code == "invalid_arguments"


# --- read_file: race conditions (TOCTOU) ---------------------------------------------


def swap_after_check(monkeypatch, swap) -> None:
    """Simulate an attacker who changes the file system right after the permission check passes."""
    original = Policy.check_read
    state = {"done": False}

    def check_then_swap(self, path):
        real = original(self, path)
        if not state["done"]:
            state["done"] = True
            swap()
        return real

    monkeypatch.setattr(Policy, "check_read", check_then_swap)


def test_file_replaced_by_symlink_after_the_check(registry: ToolRegistry, fs, monkeypatch) -> None:
    target = fs["home"] / "Documents/notes.md"

    def swap() -> None:
        target.unlink()
        target.symlink_to(fs["home"] / ".ssh/id_ed25519")

    swap_after_check(monkeypatch, swap)
    err = error(registry, "read_file", {"path": "~/Documents/notes.md"})
    assert err.code == "changed_during_read"
    assert "PRIVATE KEY" not in str(err)


def test_o_nofollow_alone_stops_a_swapped_file(registry: ToolRegistry, fs, monkeypatch) -> None:
    # Defence in depth: switch off the /proc/self/fd verification and check that
    # O_NOFOLLOW still refuses to follow a file swapped for a symlink.
    monkeypatch.setattr(files, "_verify_opened", lambda fd, real: None)
    target = fs["home"] / "Documents/notes.md"

    def swap() -> None:
        target.unlink()
        target.symlink_to(fs["home"] / ".ssh/id_ed25519")

    swap_after_check(monkeypatch, swap)
    assert error(registry, "read_file", {"path": "~/Documents/notes.md"}).code == "changed_during_read"


def test_parent_folder_replaced_by_symlink_after_the_check(registry: ToolRegistry, fs, monkeypatch) -> None:
    (fs["home"] / ".ssh/notes.md").write_text("PRIVATE KEY")

    def swap() -> None:
        shutil.move(fs["home"] / "Documents", fs["home"] / "Documents.old")
        (fs["home"] / "Documents").symlink_to(fs["home"] / ".ssh", target_is_directory=True)

    swap_after_check(monkeypatch, swap)
    err = error(registry, "read_file", {"path": "~/Documents/notes.md"})
    assert err.code == "changed_during_read"


# --- list_dir ------------------------------------------------------------------------


def test_lists_a_folder_with_folders_first(registry: ToolRegistry, fs) -> None:
    data = listing(registry, "~")
    names = [e["name"] for e in data["entries"]]
    assert names == [".config", "Documents", "project"]
    assert all(e["type"] == "folder" for e in data["entries"])
    assert data["folder"] == str(fs["home"].resolve())
    assert data["truncated"] is False


def test_lists_files_with_sizes(registry: ToolRegistry) -> None:
    entries = {e["name"]: e for e in listing(registry, "~/Documents")["entries"]}
    assert entries["notes.md"] == {"name": "notes.md", "type": "file", "size_bytes": 17}
    assert entries["empty.txt"]["size_bytes"] == 0


def test_hides_denied_entries(registry: ToolRegistry) -> None:
    # ~/.ssh is not even named in the listing of ~, nor .env in the project.
    assert ".ssh" not in [e["name"] for e in listing(registry, "~")["entries"]]
    assert [e["name"] for e in listing(registry, "~/project")["entries"]] == ["main.py"]


def test_hides_symlinks_that_point_somewhere_denied(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "Documents/keys").symlink_to(fs["home"] / ".ssh", target_is_directory=True)
    (fs["home"] / "Documents/hypr").symlink_to(fs["home"] / ".config/hypr", target_is_directory=True)
    entries = {e["name"]: e for e in listing(registry, "~/Documents")["entries"]}
    assert "keys" not in entries
    assert entries["hypr"]["type"] == "symlink"


def test_listing_is_capped(policy: Policy, fs) -> None:
    for i in range(12):
        (fs["home"] / f"many/f{i:02}.txt").parent.mkdir(exist_ok=True)
        (fs["home"] / f"many/f{i:02}.txt").write_text("")
    tool = ListDir(dataclasses.replace(policy, max_results=5))
    data = tool.run(tool.Params(folder="~/many")).data
    assert len(data["entries"]) == 5
    assert data["truncated"] is True
    assert data["total"] == 12


def test_list_denied_folder_is_refused(registry: ToolRegistry) -> None:
    assert error(registry, "list_dir", {"folder": "~/.ssh"}).code == "denied_path"


def test_list_a_file_is_refused(registry: ToolRegistry) -> None:
    assert error(registry, "list_dir", {"folder": "~/Documents/notes.md"}).code == "not_a_folder"


def test_list_missing_folder(registry: ToolRegistry) -> None:
    assert error(registry, "list_dir", {"folder": "~/nope"}).code == "not_found"


def test_folder_replaced_by_symlink_after_the_check(registry: ToolRegistry, fs, monkeypatch) -> None:
    def swap() -> None:
        shutil.move(fs["home"] / "project", fs["home"] / "project.old")
        (fs["home"] / "project").symlink_to(fs["home"] / ".ssh", target_is_directory=True)

    swap_after_check(monkeypatch, swap)
    assert error(registry, "list_dir", {"folder": "~/project"}).code == "changed_during_read"
