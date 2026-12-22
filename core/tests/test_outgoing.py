"""Tests for the outgoing check (phase 2, step 2): what may leave the machine.

Fake secrets are assembled from pieces at runtime, so no secret-shaped literal sits in
this file (the repo's secret scanner would rightly flag one).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from abel_core.outgoing import MAX_FOLDERS, MAX_TASK_CHARS, check_folders, check_task, find_secrets
from abel_core.permissions import Policy
from abel_core.tools import ToolError

LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
B64 = (LETTERS + "0123456789") * 2

FAKE = {
    "private_key": "-----BEGIN " + "OPENSSH PRIVATE " + "KEY-----\nb3BlbnNzaC1rZXk\n",
    "pgp_private_key": "-----BEGIN PGP " + "PRIVATE KEY " + "BLOCK-----",
    "aws_access_key": "AKIA" + "ABCDEFGHIJKLMNOP",
    "github_token": "gh" + "p_" + LETTERS[:36],
    "github_pat": "github" + "_pat_" + LETTERS[:30],
    "anthropic_key": "sk-" + "ant-" + LETTERS[:40],
    "openai_key": "sk-" + "proj-" + LETTERS[:40],
    "slack_token": "xox" + "b-" + "1234567890-" + LETTERS[:20],
    "google_api_key": "AIza" + B64[:35],
    "jwt": "eyJ" + B64[:20] + "." + "eyJ" + B64[:20] + "." + B64[:20],
    "wireguard_key": "PrivateKey = " + B64[:43] + "=",
    "password_assignment": "pass" + "word = " + "hunter2correct",
}


# --- secrets in the task text --------------------------------------------------------


@pytest.mark.parametrize("rule", sorted(FAKE))
def test_secret_shapes_are_found(rule: str) -> None:
    text = f"Please explain why this fails:\n{FAKE[rule]}\nthanks"
    assert rule in find_secrets(text)


@pytest.mark.parametrize("rule", sorted(FAKE))
def test_a_task_with_a_secret_is_blocked(rule: str) -> None:
    with pytest.raises(ToolError) as info:
        check_task(f"debug this: {FAKE[rule]}")
    assert info.value.code == "outgoing_blocked"
    # The message names the kind of secret, never the secret itself.
    assert FAKE[rule] not in str(info.value)


@pytest.mark.parametrize(
    "text",
    [
        "Explain how SSH private keys work and how to rotate them.",
        "Why does my Hyprland config ignore the monitor line?",
        "The docs say to set password: required in the YAML. What does it mean?",
        "token = true and api_key = None in my settings, is that right?",
        "Refactor the function sk_buff_alloc in this driver.",
        "What is a JWT and what do the three parts mean?",
        "Compare AKIA-style access keys with role-based auth.",
    ],
)
def test_ordinary_tasks_are_not_blocked(text: str) -> None:
    assert find_secrets(text) == []
    assert check_task(text) == text


def test_task_is_trimmed_and_must_not_be_empty() -> None:
    assert check_task("  explain this  ") == "explain this"
    for bad in ["", "   ", "\n"]:
        with pytest.raises(ToolError) as info:
            check_task(bad)
        assert info.value.code == "invalid_arguments"


def test_task_has_a_length_limit() -> None:
    with pytest.raises(ToolError) as info:
        check_task("x" * (MAX_TASK_CHARS + 1))
    assert info.value.code == "invalid_arguments"


def test_nul_bytes_are_refused() -> None:
    with pytest.raises(ToolError) as info:
        check_task("explain\x00this")
    assert info.value.code == "invalid_arguments"


# --- folders the cloud agent may read ------------------------------------------------


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for folder in [".config/hypr", ".ssh", "project/src", "Documents"]:
        (home / folder).mkdir(parents=True)
    (home / "Documents/notes.md").write_text("x")
    (tmp_path / "outside").mkdir()
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    return Policy.default(home=home, etc=tmp_path / "etc")


def folder_error(policy: Policy, folders: list[str]) -> ToolError:
    with pytest.raises(ToolError) as info:
        check_folders(policy, folders)
    return info.value


def test_allowed_folders_come_back_resolved(policy: Policy, home: Path) -> None:
    assert check_folders(policy, ["~/.config/hypr", "~/project"]) == [
        (home / ".config/hypr").resolve(),
        (home / "project").resolve(),
    ]


def test_no_folders_is_fine(policy: Policy) -> None:
    assert check_folders(policy, []) == []


def test_duplicates_are_removed(policy: Policy, home: Path) -> None:
    assert check_folders(policy, ["~/project", "~/project/", str(home / "project")]) == [(home / "project").resolve()]


@pytest.mark.parametrize(
    "folder, code",
    [
        ("~/.ssh", "denied_path"),
        ("~/.gemini", "denied_path"),
        ("~/.gemini/antigravity-cli", "denied_path"),
        ("~/.cache", "denied_path"),
        ("/usr/share", "outside_allowed_folders"),
        ("~/../outside", "outside_allowed_folders"),
        ("~/nope", "not_found"),
        ("~/Documents/notes.md", "not_a_folder"),
    ],
)
def test_bad_folders_are_refused(policy: Policy, folder: str, code: str) -> None:
    assert folder_error(policy, ["~/project", folder]).code == code


def test_symlink_to_a_denied_folder_is_refused(policy: Policy, home: Path) -> None:
    (home / "keys").symlink_to(home / ".ssh", target_is_directory=True)
    assert folder_error(policy, ["~/keys"]).code == "denied_path"


def test_gemini_folders_and_symlinks_are_refused_while_unrelated_folder_is_allowed(policy: Policy, home: Path) -> None:
    (home / ".gemini/antigravity-cli").mkdir(parents=True)
    (home / ".gemini/oauth_creds.json").write_text('{"kind": "synthetic-fixture"}\n')
    (home / "gemini-link").symlink_to(home / ".gemini", target_is_directory=True)
    (home / "gemini-docs").mkdir()
    assert folder_error(policy, ["~/.gemini"]).code == "denied_path"
    assert folder_error(policy, ["~/.gemini/antigravity-cli"]).code == "denied_path"
    assert folder_error(policy, ["~/gemini-link"]).code == "denied_path"
    assert check_folders(policy, ["~/gemini-docs"]) == [(home / "gemini-docs").resolve()]


def test_the_whole_home_folder_is_too_broad(policy: Policy) -> None:
    err = folder_error(policy, ["~"])
    assert err.code == "folder_too_broad"


def test_a_folder_that_contains_the_home_folder_is_refused(policy: Policy, tmp_path: Path) -> None:
    assert folder_error(policy, [str(tmp_path)]).code in ("outside_allowed_folders", "folder_too_broad")


def test_too_many_folders(policy: Policy, home: Path) -> None:
    names = []
    for i in range(MAX_FOLDERS + 1):
        (home / f"d{i}").mkdir()
        names.append(f"~/d{i}")
    assert folder_error(policy, names).code == "invalid_arguments"
