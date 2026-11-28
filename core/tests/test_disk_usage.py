"""Tests for disk_usage: what takes up the space in a folder (read-only, sizes only)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from kiri_core.agent import Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.permissions import Policy
from kiri_core.tools import ToolError
from kiri_core.tools.system import DiskUsage

from fakes import FakeLLM, calls, text

KB = 1024


def fill(path: Path, kilobytes: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * (kilobytes * KB))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    fill(home / "Videos/holiday.mkv", 300)
    fill(home / "Videos/clips/a.mp4", 100)
    fill(home / "Projects/demo/build/out.bin", 200)
    fill(home / "Projects/demo/src/main.py", 2)
    fill(home / ".local/share/Steam/steamapps/common/BigGame/data.pak", 900)
    fill(home / ".local/share/other/app.db", 50)
    fill(home / "Games/SteamLibrary/game.bin", 700)
    fill(home / "notes.txt", 3)
    fill(home / ".ssh/id_ed25519", 40)
    fill(home / "Documents/secrets.pem", 60)
    fill(home / "Documents/report.pdf", 20)
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    return Policy.default(home=home, etc=tmp_path / "etc")


def run(policy: Policy, **arguments) -> dict:
    tool = DiskUsage(policy)
    return tool.run(tool.Params.model_validate(arguments)).data


def sizes(data: dict) -> dict[str, int]:
    return {e["name"]: e["bytes"] for e in data["entries"]}


def test_folders_and_files_come_biggest_first_with_their_sizes(policy) -> None:
    data = run(policy, folder="~")
    names = [e["name"] for e in data["entries"]]
    assert names[:4] == [".local", "Games", "Videos", "Projects"] and names[-1] == "notes.txt"
    found = sizes(data)
    assert found[".local"] == 950 * KB and found["Videos"] == 400 * KB and found["notes.txt"] == 3 * KB
    videos = next(e for e in data["entries"] if e["name"] == "Videos")
    assert videos["type"] == "folder" and videos["size"] == "400.0 KB" or videos["size"].endswith("KB")
    assert videos["path"].endswith("/Videos")


def test_each_big_folder_names_what_is_biggest_inside_it(policy) -> None:
    data = run(policy, folder="~")
    by_name = {e["name"]: e for e in data["entries"]}
    assert by_name["Videos"]["biggest_inside"]["name"] == "holiday.mkv"
    assert by_name["Projects"]["biggest_inside"]["name"] == "demo"
    assert "biggest_inside" not in by_name["notes.txt"]


def test_excluded_names_are_left_out_at_any_depth(policy) -> None:
    data = run(policy, folder="~", exclude=["steam"])
    found = sizes(data)
    assert found[".local"] == 50 * KB  # ~/.local/share/Steam is not counted
    assert "Games" not in found or found["Games"] == 0  # only a SteamLibrary inside
    assert [e["name"] for e in data["entries"]][0] == "Videos"
    assert data["excluded"] == ["steam"] and data["left_out"] >= 2


def test_exclusion_ignores_case_and_matches_part_of_a_name(policy) -> None:
    assert sizes(run(policy, folder="~", exclude=["STEAM"]))[".local"] == 50 * KB
    assert "Videos" not in sizes(run(policy, folder="~", exclude=["ideo"]))


def test_private_folders_and_files_are_neither_listed_nor_counted(policy) -> None:
    data = run(policy, folder="~")
    found = sizes(data)
    assert ".ssh" not in found
    assert found["Documents"] == 20 * KB  # the .pem file is not counted
    assert data["private_skipped"] >= 2
    assert ".ssh" not in json.dumps(data) and "secrets.pem" not in json.dumps(data)


def test_the_total_is_the_sum_of_what_was_counted(policy) -> None:
    data = run(policy, folder="~/Videos")
    assert data["total_bytes"] == 400 * KB and data["folder"].endswith("/Videos")
    assert sizes(data) == {"holiday.mkv": 300 * KB, "clips": 100 * KB}


@pytest.mark.parametrize(
    "folder, code",
    [("~/.ssh", "denied_path"), ("/root", "outside_allowed_folders"), ("~/../..", "outside_allowed_folders"),
     ("~/nope", "not_found"), ("~/notes.txt", "not_a_folder"), ("", None)],
)  # fmt: skip
def test_folders_it_may_not_measure(policy, folder: str, code: str | None) -> None:
    tool = DiskUsage(policy)
    if code is None:
        with pytest.raises(Exception):
            tool.Params.model_validate({"folder": folder})
        return
    with pytest.raises(ToolError) as info:
        tool.run(tool.Params.model_validate({"folder": folder}))
    assert info.value.code == code


def test_links_are_not_followed(policy, home) -> None:
    (home / "Videos/shortcut").symlink_to(home / ".ssh")
    (home / "Videos/loop").symlink_to(home / "Videos")
    (home / "elsewhere").symlink_to("/usr")
    data = run(policy, folder="~/Videos")
    assert data["total_bytes"] < 401 * KB  # nothing behind the links was counted
    assert next(e for e in run(policy, folder="~")["entries"] if e["name"] == "elsewhere")["type"] == "symlink"
    with pytest.raises(ToolError):  # and a link to a private folder is no way in
        run(policy, folder="~/Videos/shortcut")


@pytest.mark.parametrize("exclude", [["a/b"], ["x" * 60], [""], ["a"] * 9, "steam", [5], ["a\x00b"]])
def test_bad_exclusions_are_refused(policy, exclude) -> None:
    with pytest.raises(Exception):
        DiskUsage.Params.model_validate({"folder": "~", "exclude": exclude})


def test_unknown_parameters_are_refused(policy) -> None:
    with pytest.raises(Exception):
        DiskUsage.Params.model_validate({"folder": "~", "follow_links": True})


def test_long_listings_are_cut_to_the_biggest(policy, home) -> None:
    for n in range(40):
        fill(home / f"Many/file{n:02}.bin", n + 1)
    data = run(policy, folder="~/Many")
    assert len(data["entries"]) == 15 and data["truncated"] is True
    assert data["entries"][0]["name"] == "file39.bin" and data["total_bytes"] == sum(range(1, 41)) * KB


def test_it_gives_up_in_time_and_says_so(policy, home) -> None:
    for n in range(300):
        fill(home / f"Deep/d{n}/f.bin", 1)
    tool = DiskUsage(policy, time_limit_s=0.0)
    data = tool.run(tool.Params.model_validate({"folder": "~/Deep"})).data
    assert data["timed_out"] is True


def test_a_folder_that_cannot_be_opened_is_skipped_not_fatal(policy, home) -> None:
    locked = home / "Videos/locked"
    fill(locked / "x.bin", 10)
    locked.chmod(0o000)
    try:
        data = run(policy, folder="~/Videos")
        assert data["total_bytes"] == 400 * KB and data["unreadable"] == 1
    finally:
        locked.chmod(0o700)


def test_the_audit_log_has_numbers_only(policy, tmp_path) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    registry = build_registry(policy, assistant=True)
    assert "disk_usage" in registry.names()
    llm = FakeLLM(calls(("disk_usage", {"folder": "~", "exclude": ["steam"]})), text("Videos is the biggest."))
    reply = Agent(llm, registry, audit).handle("which folder is the biggest, not counting steam?")
    assert reply.text == "Videos is the biggest."
    sent = json.loads(llm.calls[1]["messages"][-1]["content"])
    assert sent["ok"] is True and sent["result"]["entries"][0]["name"] == "Videos"
    log = (tmp_path / "audit.jsonl").read_text()
    assert "holiday.mkv" not in log and "Projects" not in log  # names of the user's files and folders stay out of the log


def test_it_belongs_to_the_system_tool_group(policy) -> None:
    assert "disk_usage" in build_registry(policy, assistant=True, groups=("system",)).names()
    assert "disk_usage" not in build_registry(policy, assistant=True, groups=("files",)).names()
    assert "disk_usage" not in build_registry(policy).names()


def test_a_remote_brain_does_not_measure_local_only_folders(home, tmp_path) -> None:
    fill(home / "Vault/diary.md", 80)
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[local_only]\npaths = ["~/Vault"]\n')
    remote = Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg).off_machine()
    assert "Vault" not in sizes(run(remote, folder="~"))
    with pytest.raises(ToolError):
        run(remote, folder="~/Vault")


def test_every_folder_is_entered_without_following_a_link(policy, monkeypatch) -> None:
    # Between looking at an entry and opening it, a folder could be swapped for a link. The open
    # itself must refuse links, whatever was seen a moment before.
    import kiri_core.tools.system as system

    real_open, flags_seen = os.open, []

    def spy(path, flags, *args, **kwargs):
        if kwargs.get("dir_fd") is not None:
            flags_seen.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(system.os, "open", spy)
    run(policy, folder="~")
    assert flags_seen and all(flags & os.O_NOFOLLOW and flags & os.O_DIRECTORY for flags in flags_seen)


def test_another_file_system_mounted_inside_is_not_measured(policy, monkeypatch) -> None:
    import kiri_core.tools.system as system

    real_fstat = os.fstat

    class Elsewhere:
        def __init__(self, info) -> None:
            self._info = info
            self.st_dev = info.st_dev + 1  # the folder asked about is on "another device" than its sub-folders

        def __getattr__(self, name: str):
            return getattr(self._info, name)

    tool = DiskUsage(policy)
    fd_checked = []
    real_open_checked = __import__("kiri_core.tools.files", fromlist=["_open_checked"])._open_checked

    def open_then_patch(*args, **kwargs):  # only the tool's own look at the device is changed
        result = real_open_checked(*args, **kwargs)
        monkeypatch.setattr(system.os, "fstat", lambda fd: Elsewhere(real_fstat(fd)))
        fd_checked.append(result[0])
        return result

    monkeypatch.setattr("kiri_core.tools.files._open_checked", open_then_patch)
    data = tool.run(tool.Params.model_validate({"folder": "~"})).data
    monkeypatch.setattr(system.os, "fstat", real_fstat)
    assert data["other_filesystems_skipped"] >= 4
    assert sizes(data)["Videos"] == 0 and data["total_bytes"] == 3 * KB  # only the plain file in the folder itself


def test_the_fast_privacy_check_agrees_with_the_thorough_one(policy, home) -> None:
    matcher = policy.private_matcher()
    names = [".ssh", ".gnupg", "id_ed25519", "secrets.pem", ".env", ".ENV", "notes.txt", "Videos", ".config", "kiri",
             ".bash_history", "key.PEM", ".cache", "report.pdf", ".obsidian", "plain"]
    folders = [home, home / "Documents", home / ".config", home / ".local/state", home / "Projects/demo"]
    checked = 0
    for folder in folders:
        for name in names:
            assert matcher(str(folder), name) == policy.is_private(folder / name), f"{folder}/{name}"
            checked += 1
    assert checked == len(folders) * len(names)
    assert matcher(str(home), ".ssh") and matcher(str(home / ".config"), "kiri") and not matcher(str(home), "Videos")
