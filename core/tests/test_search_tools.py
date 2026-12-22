"""Tests for find_files (fd) and search_text (rg): phase 1, step 3.

These run the real fd and rg binaries against a fake home in tmp_path. The timeout
tests swap in a fake binary that just sleeps.
"""

from __future__ import annotations

import dataclasses
import contextlib
import shutil
import signal
import time
from pathlib import Path

import pytest

from abel_core.permissions import Policy
from abel_core.tools import PermissionLevel, ToolError, ToolRegistry
from abel_core.tools.search import MAX_LINE_CHARS, FindFiles, SearchText, exclude_globs

pytestmark = pytest.mark.skipif(
    shutil.which("fd") is None or shutil.which("rg") is None, reason="fd and rg must be installed"
)


@pytest.fixture
def fs(tmp_path: Path) -> dict[str, Path]:
    home = tmp_path / "home"
    etc = tmp_path / "etc"
    for f, text in [
        (home / ".config/hypr/hyprland.lua", "-- Hyprland config\nmonitor = 'DP-2'\n"),
        (home / ".config/fish/config.fish", "set -gx EDITOR nvim\n"),
        (home / "Documents/notes.md", "# Notes\nbuy milk\nneedle in notes\n"),
        (home / "Documents/random/wg.conf", "needle in random\n"),
        (home / "Vault/.obsidian/plugins/sync/data.json", '{"sync_setting": "needle"}\n'),
        (home / "Vault/todo.md", "needle in vault\n"),
        (home / ".ssh/id_ed25519", "needle PRIVATE KEY\n"),
        (home / ".ssh/config", "Host needle\n"),
        (home / "project/.env", "TOKEN=needle\n"),
        (home / "project/.ENV", "TOKEN=needle\n"),
        (home / "project/main.py", "print('needle')\n"),
        (etc / "fstab", "UUID=x / btrfs defaults 0 0\n"),
        (tmp_path / "outside/needle.txt", "needle outside\n"),
    ]:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[deny]\npaths = ["~/Documents/random", "~/Vault"]\n')
    return {"home": home, "etc": etc, "tmp": tmp_path, "cfg": cfg}


@pytest.fixture
def policy(fs) -> Policy:
    return Policy.load(home=fs["home"], etc=fs["etc"], config_path=fs["cfg"])


@pytest.fixture
def registry(policy: Policy) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(FindFiles(policy))
    reg.register(SearchText(policy))
    return reg


def find(registry: ToolRegistry, name: str, folder: str = "~") -> dict:
    return registry.call("find_files", {"name": name, "folder": folder}).data


def search(registry: ToolRegistry, text: str, folder: str = "~") -> dict:
    return registry.call("search_text", {"text": text, "folder": folder}).data


def paths(data: dict, home: Path) -> list[str]:
    return [str(Path(m["path"]).relative_to(home.resolve())) for m in data["matches"]]


def error(registry: ToolRegistry, name: str, args: dict) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(name, args)
    return info.value


@contextlib.contextmanager
def fails_after(seconds: int):
    """Turn a hang into a test failure."""

    def hung(signum, frame):
        raise AssertionError(f"still running after {seconds} s")

    previous = signal.signal(signal.SIGALRM, hung)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def chatty_then_stuck_binary(tmp: Path, record: str, count: int) -> Path:
    """Prints ``count`` records, then hangs: only an early stop returns quickly."""
    script = tmp / "chatty"
    script.write_text(f"#!/bin/sh\ni=0\nwhile [ $i -lt {count} ]; do printf '{record}'; i=$((i+1)); done\nsleep 30\n")
    script.chmod(0o755)
    return script


def sleeping_binary(tmp: Path) -> Path:
    script = tmp / "slow-tool"
    script.write_text("#!/bin/sh\nsleep 30\n")
    script.chmod(0o755)
    return script


# --- both tools ----------------------------------------------------------------------


def test_both_tools_are_read_level(policy: Policy) -> None:
    assert FindFiles(policy).level is PermissionLevel.READ
    assert SearchText(policy).level is PermissionLevel.READ


@pytest.mark.parametrize("tool", ["find_files", "search_text"])
def test_folder_defaults_to_home(registry: ToolRegistry, fs, tool: str) -> None:
    key = "name" if tool == "find_files" else "text"
    arg = "hyprland" if tool == "find_files" else "Hyprland config"
    data = registry.call(tool, {key: arg}).data
    assert data["folder"] == str(fs["home"].resolve())
    assert data["matches"]


@pytest.mark.parametrize("tool", ["find_files", "search_text"])
@pytest.mark.parametrize(
    "folder, code",
    [("~/.ssh", "denied_path"), ("/usr", "outside_allowed_folders"), ("~/nope", "not_found"),
     ("~/Documents/notes.md", "not_a_folder")],
)
def test_bad_folders_are_refused(registry: ToolRegistry, tool: str, folder: str, code: str) -> None:
    key = "name" if tool == "find_files" else "text"
    assert error(registry, tool, {key: "x", "folder": folder}).code == code


def test_exclude_globs_anchor_denied_folders_inside_the_search_folder(policy: Policy, fs) -> None:
    globs = exclude_globs(policy, fs["home"].resolve())
    assert "/Documents/random" in globs["paths"]
    assert "/Vault" in globs["paths"]
    assert "/.ssh" in globs["paths"]
    assert ".env" in globs["names"]
    # A denied folder that is not inside the search folder is not passed on.
    assert all(not g.startswith("/etc") for g in exclude_globs(policy, fs["home"].resolve() / "Documents")["paths"])


# --- find_files ----------------------------------------------------------------------


def test_finds_files_by_name_fragment_in_hidden_folders(registry: ToolRegistry, fs) -> None:
    data = find(registry, "hyprland")
    assert paths(data, fs["home"]) == [".config/hypr/hyprland.lua"]
    assert data["matches"][0]["type"] == "file"


def test_find_is_case_insensitive(registry: ToolRegistry, fs) -> None:
    assert paths(find(registry, "HYPRLAND"), fs["home"]) == [".config/hypr/hyprland.lua"]


def test_finds_folders_too(registry: ToolRegistry, fs) -> None:
    data = find(registry, "hypr")
    assert {"path": str((fs["home"] / ".config/hypr").resolve()), "type": "folder"} in data["matches"]


def test_shallow_results_come_first(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "a/b/c").mkdir(parents=True)
    (fs["home"] / "a/b/c/deep-notes.md").write_text("")
    assert paths(find(registry, "notes"), fs["home"]) == ["Documents/notes.md", "a/b/c/deep-notes.md"]


def test_find_never_returns_denied_files(registry: ToolRegistry, fs) -> None:
    for name in ["id_ed25519", ".env", "wg.conf", "data.json", "todo"]:
        assert find(registry, name)["matches"] == [], name
    assert ".ssh" not in str(find(registry, "ssh"))


def test_find_does_not_follow_symlinks_into_denied_folders(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "keys").symlink_to(fs["home"] / ".ssh", target_is_directory=True)
    assert find(registry, "id_ed25519")["matches"] == []
    assert find(registry, "keys")["matches"] == []  # the link itself points somewhere denied


def test_find_uses_literal_names_not_regex(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "abc.txt").write_text("")
    (fs["home"] / "a.c.txt").write_text("")
    assert paths(find(registry, "a.c"), fs["home"]) == ["a.c.txt"]


def test_find_names_starting_with_a_dash_are_not_options(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "--exec=touch").write_text("")
    assert paths(find(registry, "--exec=touch"), fs["home"]) == ["--exec=touch"]
    assert not (Path.cwd() / "pwned").exists()


def test_find_name_cannot_contain_a_slash(registry: ToolRegistry) -> None:
    assert error(registry, "find_files", {"name": "../.ssh"}).code == "invalid_arguments"


def test_find_results_are_capped(policy: Policy, fs) -> None:
    (fs["home"] / "many").mkdir()
    for i in range(12):
        (fs["home"] / f"many/log{i:02}.txt").write_text("")
    tool = FindFiles(dataclasses.replace(policy, max_results=5))
    data = tool.run(tool.Params(name="log", folder="~/many")).data
    assert len(data["matches"]) == 5
    assert data["truncated"] is True


def test_find_times_out_cleanly(policy: Policy, fs) -> None:
    tool = FindFiles(dataclasses.replace(policy, subprocess_timeout_s=0.5), fd_binary=sleeping_binary(fs["tmp"]))
    start = time.monotonic()
    with fails_after(5):
        data = tool.run(tool.Params(name="x")).data
    assert data["timed_out"] is True
    assert time.monotonic() - start < 5


def test_find_reports_a_missing_binary(policy: Policy, fs) -> None:
    tool = FindFiles(policy, fd_binary=fs["tmp"] / "no-such-fd")
    with pytest.raises(ToolError) as info:
        tool.run(tool.Params(name="x"))
    assert info.value.code == "tool_unavailable"


# --- search_text ---------------------------------------------------------------------


def test_finds_text_in_hidden_config_files(registry: ToolRegistry, fs) -> None:
    data = search(registry, "monitor")
    assert data["matches"] == [
        {"path": str((fs["home"] / ".config/hypr/hyprland.lua").resolve()), "line_number": 2, "line": "monitor = 'DP-2'"}
    ]


def test_search_is_case_insensitive(registry: ToolRegistry, fs) -> None:
    assert paths(search(registry, "HYPRLAND CONFIG"), fs["home"]) == [".config/hypr/hyprland.lua"]


def test_search_never_returns_denied_files(registry: ToolRegistry, fs) -> None:
    found = sorted(paths(search(registry, "needle"), fs["home"]))
    assert found == ["Documents/notes.md", "project/main.py"]


def test_search_does_not_follow_symlinks_into_denied_places(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "keys").symlink_to(fs["home"] / ".ssh", target_is_directory=True)
    (fs["home"] / "innocent.txt").symlink_to(fs["home"] / ".ssh/id_ed25519")
    assert "PRIVATE KEY" not in str(search(registry, "PRIVATE KEY"))


def test_search_and_find_exclude_gemini_and_symlinks_but_keep_unrelated(registry: ToolRegistry, policy: Policy, fs) -> None:
    home = fs["home"]
    creds = home / ".gemini/oauth_creds.json"
    nested = home / ".gemini/antigravity-cli/settings.json"
    unrelated = home / "Documents/gemini_notes.md"
    for f, text in [
        (creds, '{"kind": "synthetic-fixture", "marker": "SYNTHETIC_GEMINI_MARKER_001"}\n'),
        (nested, '{"cfg": "SYNTHETIC_GEMINI_MARKER_001"}\n'),
        (unrelated, "SYNTHETIC_GEMINI_MARKER_001 in unrelated doc\n"),
    ]:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    (home / "Documents/gemini-dir").symlink_to(home / ".gemini", target_is_directory=True)
    (home / "Documents/creds-link.json").symlink_to(creds)

    assert "/.gemini" in exclude_globs(policy, home.resolve())["paths"]
    assert error(registry, "find_files", {"name": "creds", "folder": "~/.gemini"}).code == "denied_path"
    assert error(registry, "search_text", {"text": "SYNTHETIC", "folder": "~/.gemini"}).code == "denied_path"
    assert find(registry, "oauth_creds")["matches"] == []
    assert find(registry, "creds-link")["matches"] == []
    assert paths(find(registry, "gemini_notes"), home) == ["Documents/gemini_notes.md"]
    assert paths(search(registry, "SYNTHETIC_GEMINI_MARKER_001"), home) == ["Documents/gemini_notes.md"]


def test_search_uses_literal_text_not_regex(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "re.txt").write_text("abc\na.c\n")
    assert [m["line"] for m in search(registry, "a.c")["matches"]] == ["a.c"]


def test_search_text_starting_with_a_dash_is_not_an_option(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "flags.txt").write_text("use --files here\n")
    assert [m["line"] for m in search(registry, "--files")["matches"]] == ["use --files here"]


def test_search_ignores_ripgrep_config_from_the_environment(registry: ToolRegistry, fs, monkeypatch) -> None:
    cfg = fs["tmp"] / "rgrc"
    cfg.write_text("--invert-match\n")
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", str(cfg))
    assert [m["line"] for m in search(registry, "buy milk")["matches"]] == ["buy milk"]


def test_search_skips_binary_files(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "blob.bin").write_bytes(b"\x00\x01binneedle\x00")
    assert search(registry, "binneedle")["matches"] == []


def test_search_decodes_non_utf8_lines_safely(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "latin.txt").write_bytes("café latinneedle\n".encode("latin-1"))
    [match] = search(registry, "latinneedle")["matches"]
    assert match["line"].endswith("latinneedle")


def test_long_lines_are_cut(registry: ToolRegistry, fs) -> None:
    (fs["home"] / "long.txt").write_text("longneedle" + "z" * 5000 + "\n")
    [match] = search(registry, "longneedle")["matches"]
    assert match["line"].startswith("longneedle")
    assert len(match["line"]) <= MAX_LINE_CHARS + 1


def test_search_results_are_capped(policy: Policy, fs) -> None:
    (fs["home"] / "many").mkdir()
    for i in range(12):
        (fs["home"] / f"many/f{i:02}.txt").write_text("capneedle\n")
    tool = SearchText(dataclasses.replace(policy, max_results=5))
    data = tool.run(tool.Params(text="capneedle", folder="~/many")).data
    assert len(data["matches"]) == 5
    assert data["truncated"] is True


@pytest.mark.parametrize("text", ["", "two\nlines", "nul\x00byte", "x" * 201])
def test_search_text_is_validated(registry: ToolRegistry, text: str) -> None:
    assert error(registry, "search_text", {"text": text}).code == "invalid_arguments"


def test_search_audit_never_contains_matched_lines(registry: ToolRegistry) -> None:
    result = registry.call("search_text", {"text": "buy milk"})
    assert "buy milk" not in repr(result.audit)
    assert result.audit["matches"] == 1


def test_search_times_out_cleanly(policy: Policy, fs) -> None:
    tool = SearchText(dataclasses.replace(policy, subprocess_timeout_s=0.5), rg_binary=sleeping_binary(fs["tmp"]))
    start = time.monotonic()
    with fails_after(5):
        data = tool.run(tool.Params(text="x")).data
    assert data["timed_out"] is True
    assert time.monotonic() - start < 5


# --- defence in depth: each layer on its own -----------------------------------------


@pytest.mark.parametrize("tool", ["find_files", "search_text"])
def test_permission_check_catches_what_the_excludes_miss(fs, tool: str) -> None:
    # A denied folder with a glob character cannot be passed as an exclude pattern,
    # so only the permission check on every result keeps it out.
    weird = fs["home"] / "Private[1]"
    weird.mkdir()
    (weird / "weirdneedle.txt").write_text("weirdneedle\n")
    cfg = fs["tmp"] / "weird.toml"
    cfg.write_text('[deny]\npaths = ["~/Private[1]"]\n')
    policy = Policy.load(home=fs["home"], etc=fs["etc"], config_path=cfg)
    assert not any("Private" in g for g in exclude_globs(policy, fs["home"].resolve())["paths"])
    reg = ToolRegistry()
    reg.register(FindFiles(policy))
    reg.register(SearchText(policy))
    key = "name" if tool == "find_files" else "text"
    assert reg.call(tool, {key: "weirdneedle"}).data["matches"] == []


def recording_binary(tmp: Path) -> tuple[Path, Path]:
    """A fake fd/rg that writes its arguments (one per line) and environment to a file."""
    log = tmp / "called.txt"
    script = tmp / "recorder"
    script.write_text(f'#!/bin/sh\nfor a in "$@"; do printf "ARG %s\\n" "$a"; done > {log}\nenv | sed "s/^/ENV /" >> {log}\n')
    script.chmod(0o755)
    return script, log


def called(log: Path) -> tuple[list[str], dict[str, str]]:
    lines = log.read_text().splitlines()
    args = [line[4:] for line in lines if line.startswith("ARG ")]
    env = dict(line[4:].split("=", 1) for line in lines if line.startswith("ENV ") and "=" in line)
    return args, env


@pytest.mark.parametrize("tool_cls, kw, key", [(FindFiles, "fd_binary", "name"), (SearchText, "rg_binary", "text")])
def test_subprocess_arguments_and_environment(policy: Policy, fs, monkeypatch, tool_cls, kw: str, key: str) -> None:
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", "/tmp/evil")
    monkeypatch.setenv("FAKE_SECRET_TOKEN", "abc")
    script, log = recording_binary(fs["tmp"])
    tool = tool_cls(policy, **{kw: script})
    tool.run(tool.Params(**{key: "--exec=rm"}))
    args, env = called(log)
    # The user's text comes right after "--" and the search path is "." (cwd = checked folder).
    assert args[-3:] == ["--", "--exec=rm", "."]
    assert "--fixed-strings" in args
    flag = "--exclude=" if tool_cls is FindFiles else "--glob=!"
    assert f"{flag}/Documents/random" in args
    assert f"{flag}/.ssh" in args
    assert f"{flag}.env" in args
    if tool_cls is SearchText:
        assert "--no-config" in args
    # Only the minimal environment is passed on.
    assert "RIPGREP_CONFIG_PATH" not in env
    assert "FAKE_SECRET_TOKEN" not in env
    assert "HOME" not in env


def test_find_stops_the_process_once_it_has_enough_results(policy: Policy, fs) -> None:
    (fs["home"] / "hit.txt").write_text("")
    script = chatty_then_stuck_binary(fs["tmp"], "./hit.txt\\0", 20)
    tool = FindFiles(dataclasses.replace(policy, max_results=3), fd_binary=script)
    with fails_after(5):
        data = tool.run(tool.Params(name="hit")).data
    assert data["timed_out"] is False
    assert data["truncated"] is True


def test_search_stops_the_process_once_it_has_enough_results(policy: Policy, fs) -> None:
    (fs["home"] / "hit.txt").write_text("x\n")
    line = '{"type":"match","data":{"path":{"text":"./hit.txt"},"lines":{"text":"x"},"line_number":1}}\\n'
    script = chatty_then_stuck_binary(fs["tmp"], line, 20)
    tool = SearchText(dataclasses.replace(policy, max_results=3), rg_binary=script)
    with fails_after(5):
        data = tool.run(tool.Params(text="x")).data
    assert data["timed_out"] is False
    assert data["truncated"] is True
    assert len(data["matches"]) == 3
