"""Tests for the git tools and the current folder (phase 2b, step 3).

Real git runs against throwaway repositories in tmp_path. Every git command here and in
the tools gets HOME pointed at the fake home, so the developer's own global git config
and hooks are never involved.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from kiri_core.__main__ import main
from kiri_core.agent import SYSTEM_PROMPT, Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.context import Context
from kiri_core.permissions import Policy
from kiri_core.tools import PermissionLevel, ToolError, ToolRegistry

from fakes import FakeLLM, calls, text


def git(repo: Path, home: Path, *args: str) -> str:
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1"}
    done = subprocess.run(["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, check=True)
    return done.stdout


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def repo(home: Path) -> Path:
    repo = home / "Projects/demo"
    repo.mkdir(parents=True)
    git(repo, home, "init", "-q", "-b", "main")
    git(repo, home, "config", "user.name", "Test User")
    git(repo, home, "config", "user.email", "test" + "@" + "example.invalid")  # assembled: a placeholder, not an address
    (repo / "app.py").write_text("print('one')\n")
    (repo / "README.md").write_text("# demo\n")
    (repo / ".env").write_text("SETTING=ENVMARKER-ONE\n")
    git(repo, home, "add", "app.py", "README.md", ".env")
    git(repo, home, "commit", "-q", "-m", "first commit")
    return repo


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    return Policy.default(home=home, etc=tmp_path / "etc")


@pytest.fixture
def context(repo: Path) -> Context:
    return Context(cwd=repo.resolve())


@pytest.fixture
def registry(policy: Policy, context: Context) -> ToolRegistry:
    return build_registry(policy, context=context)


def call(registry: ToolRegistry, name: str, **args) -> dict:
    return registry.call(name, args).data


def error(registry: ToolRegistry, name: str, **args) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(name, args)
    return info.value


# --- registration --------------------------------------------------------------------


def test_git_read_tools_are_offered_with_a_context(registry: ToolRegistry) -> None:
    for name in ["git_status", "git_diff", "git_log"]:
        assert registry.level_of(name) is PermissionLevel.READ


def test_without_a_context_there_are_no_git_tools(policy: Policy) -> None:
    assert not any(n.startswith("git_") for n in build_registry(policy).names())


# --- git_status ----------------------------------------------------------------------


def test_status_of_a_clean_repo(registry, repo) -> None:
    data = call(registry, "git_status")
    assert data["repo"] == str(repo.resolve())
    assert data["branch"] == "main"
    assert data["clean"] is True
    assert (data["staged"], data["unstaged"], data["untracked"]) == ([], [], [])


def test_status_lists_staged_unstaged_and_untracked(registry, repo, home) -> None:
    (repo / "app.py").write_text("print('two')\n")
    (repo / "new.txt").write_text("x")
    (repo / "staged file.txt").write_text("y")
    git(repo, home, "add", "staged file.txt")
    data = call(registry, "git_status")
    assert data["clean"] is False
    assert data["unstaged"] == ["app.py"]
    assert data["untracked"] == ["new.txt"]
    assert data["staged"] == ["staged file.txt"]  # names with spaces survive


def test_status_hides_denied_files(registry, repo) -> None:
    (repo / ".env").write_text("SETTING=ENVMARKER-TWO\n")  # tracked and modified
    (repo / "server.pem").write_text("x")  # untracked
    data = call(registry, "git_status")
    assert ".env" not in json.dumps(data) and "server.pem" not in json.dumps(data)
    assert data["hidden"] == 2


def test_status_reports_ahead_of_the_remote(registry, repo, home, tmp_path) -> None:
    remote = tmp_path / "remote.git"
    git(tmp_path, home, "init", "-q", "--bare", str(remote))
    git(repo, home, "remote", "add", "origin", str(remote))
    git(repo, home, "push", "-q", "-u", "origin", "main")
    (repo / "app.py").write_text("print('two')\n")
    git(repo, home, "commit", "-q", "-am", "second")
    data = call(registry, "git_status")
    assert (data["upstream"], data["ahead"], data["behind"]) == ("origin/main", 1, 0)


def test_status_with_an_explicit_repo_folder(policy, repo) -> None:
    registry = build_registry(policy, context=Context())  # no current folder
    assert call(registry, "git_status", repo="~/Projects/demo")["branch"] == "main"
    (repo / "nested").mkdir()  # a folder inside the repository resolves to the repository's top
    assert call(registry, "git_status", repo="~/Projects/demo/nested")["repo"] == str(repo.resolve())


def test_no_folder_given_and_no_current_folder(policy) -> None:
    assert error(build_registry(policy, context=Context()), "git_status").code == "no_folder"


@pytest.mark.parametrize(
    "folder, code",
    [("~/.ssh", "denied_path"), ("/usr", "outside_allowed_folders"), ("~/nope", "not_found"), ("~", "not_a_repo"),
     ("--upload-pack=touch pwned", "not_found")],
)  # fmt: skip
def test_bad_repo_folders(registry, folder: str, code: str) -> None:
    assert error(registry, "git_status", repo=folder).code == code


def test_repo_config_cannot_run_programs_during_reads(registry, repo, home, tmp_path) -> None:
    # A repository's own config can name programs for git to run (fsmonitor, external diff).
    marker = tmp_path / "pwned"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(0o755)
    git(repo, home, "config", "core.fsmonitor", str(script))
    git(repo, home, "config", "diff.external", str(script))
    (repo / "app.py").write_text("print('changed')\n")
    call(registry, "git_status")
    call(registry, "git_diff")
    call(registry, "git_log")
    assert not marker.exists()


# --- git_diff ------------------------------------------------------------------------


def test_diff_shows_unstaged_changes(registry, repo) -> None:
    (repo / "app.py").write_text("print('two')\n")
    data = call(registry, "git_diff")
    assert "-print('one')" in data["diff"] and "+print('two')" in data["diff"]
    assert data["staged"] is False and data["truncated"] is False


def test_diff_of_staged_changes(registry, repo, home) -> None:
    (repo / "app.py").write_text("print('two')\n")
    assert "+print('two')" not in call(registry, "git_diff", staged=True)["diff"]
    git(repo, home, "add", "app.py")
    assert "+print('two')" in call(registry, "git_diff", staged=True)["diff"]


def test_diff_never_shows_denied_files(registry, repo) -> None:
    (repo / ".env").write_text("SETTING=ENVMARKER-TWO\n")
    (repo / "app.py").write_text("print('two')\n")
    diff = call(registry, "git_diff")["diff"]
    assert "ENVMARKER" not in diff and ".env" not in diff
    assert "+print('two')" in diff


def test_diff_of_one_path(registry, repo) -> None:
    (repo / "app.py").write_text("print('two')\n")
    (repo / "README.md").write_text("# changed\n")
    diff = call(registry, "git_diff", path="README.md")["diff"]
    assert "# changed" in diff and "print" not in diff


@pytest.mark.parametrize("path", ["../outside", "/etc/passwd", ".env", "-x", ".git/config"])
def test_diff_path_must_be_an_ordinary_path_inside_the_repo(registry, path: str) -> None:
    assert error(registry, "git_diff", path=path).code in ("invalid_arguments", "denied_path", "outside_allowed_folders")


def test_long_diffs_are_cut(policy, context, repo) -> None:
    import dataclasses

    (repo / "app.py").write_text("\n".join(f"print({i})" for i in range(5000)) + "\n")
    registry = build_registry(dataclasses.replace(policy, max_read_bytes=2000), context=context)
    data = call(registry, "git_diff")
    assert data["truncated"] is True
    assert len(data["diff"]) <= 2100


# --- git_log -------------------------------------------------------------------------


def test_log_lists_recent_commits_newest_first(registry, repo, home) -> None:
    (repo / "app.py").write_text("print('two')\n")
    git(repo, home, "commit", "-q", "-am", "second commit")
    commits = call(registry, "git_log")["commits"]
    assert [c["subject"] for c in commits] == ["second commit", "first commit"]
    assert commits[0]["author"] == "Test User"
    assert len(commits[0]["hash"]) >= 7 and commits[0]["date"]


def test_log_count_is_limited(registry, repo, home) -> None:
    for i in range(4):
        (repo / "app.py").write_text(f"print({i})\n")
        git(repo, home, "commit", "-q", "-am", f"change {i}")
    assert len(call(registry, "git_log", count=2)["commits"]) == 2
    assert error(registry, "git_log", count=500).code == "invalid_arguments"


# --- the current folder --------------------------------------------------------------


def run_cli(agent: Agent, *lines: str) -> str:
    queue = list(lines)

    def fake_input(prompt: str = "") -> str:
        if not queue:
            raise EOFError
        return queue.pop(0)

    out = io.StringIO()
    main([], agent_factory=lambda: agent, input_fn=fake_input, stdout=out, stderr=out)
    return out.getvalue()


def make_agent(llm, policy, tmp_path, context) -> Agent:
    return Agent(llm, build_registry(policy, context=context), AuditLog(tmp_path / "audit.jsonl"), context=context,
                 policy=policy)  # fmt: skip


def test_cd_sets_the_current_folder_and_the_model_is_told(policy, tmp_path, repo) -> None:
    context = Context()
    llm = FakeLLM(calls(("git_status", {})), text("You are on main, nothing to commit."))
    out = run_cli(make_agent(llm, policy, tmp_path, context), "/cd ~/Projects/demo", "what's the state of this repo?")
    assert context.cwd == repo.resolve()
    assert "~/Projects/demo" in llm.calls[0]["messages"][0]["content"]
    assert "git_status" in out and "→ ok" in out


def test_cd_without_an_argument_shows_the_current_folder(policy, tmp_path, context) -> None:
    out = run_cli(make_agent(FakeLLM(), policy, tmp_path, context), "/cd")
    assert "~/Projects/demo" in out


@pytest.mark.parametrize("target", ["~/.ssh", "/usr/share", "~/nope", "~/Projects/demo/app.py"])
def test_cd_refuses_places_the_tools_may_not_use(policy, tmp_path, target: str) -> None:
    context = Context()
    run_cli(make_agent(FakeLLM(), policy, tmp_path, context), f"/cd {target}")
    assert context.cwd is None


def test_system_prompt_without_a_current_folder_is_unchanged(policy, tmp_path) -> None:
    llm = FakeLLM(text("hi"))
    Agent(llm, build_registry(policy), AuditLog(tmp_path / "audit.jsonl")).handle("hi")
    assert llm.calls[0]["messages"][0]["content"] == SYSTEM_PROMPT
