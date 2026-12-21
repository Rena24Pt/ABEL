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

from abel_core.__main__ import main
from abel_core.agent import SYSTEM_PROMPT, Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.context import Context
from abel_core.permissions import Policy
from abel_core.tools import PermissionLevel, ToolError, ToolRegistry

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


def test_a_repositorys_own_filters_do_not_run_during_reads(registry, repo, home, tmp_path) -> None:
    (repo / ".gitattributes").write_text("*.py filter=evil=x\n")
    git(repo, home, "add", ".gitattributes")
    git(repo, home, "commit", "-q", "-m", "attributes")
    for kind in ("clean", "process"):
        git(repo, home, "config", f"filter.evil=x.{kind}", f"touch {tmp_path}/pwned; cat")
    git(repo, home, "config", "filter.evil=x.required", "true")
    (repo / "app.py").write_text("print('changed')\n")
    assert "app.py" in str(call(registry, "git_status"))
    assert "changed" in str(call(registry, "git_diff"))
    assert not (tmp_path / "pwned").exists()


def test_a_submodules_config_cannot_run_programs_during_reads(registry, repo, home, tmp_path) -> None:
    inner = repo / "inner"
    inner.mkdir()
    git(inner, home, "init", "-q")
    git(inner, home, "config", "user.name", "Test User")
    git(inner, home, "config", "user.email", "test" + "@" + "example.invalid")
    (inner / "a").write_text("one\n")
    git(inner, home, "add", "a")
    git(inner, home, "commit", "-q", "-m", "x")
    git(repo, home, "add", "inner")  # git then looks inside it, with the config that stands there
    git(repo, home, "commit", "-q", "-m", "inner")
    (inner / ".gitattributes").write_text("a filter=evil\n")
    git(inner, home, "config", "filter.evil.clean", f"touch {tmp_path}/pwned; cat")
    (inner / "a").write_text("two\n")
    call(registry, "git_status")
    call(registry, "git_diff")
    assert not (tmp_path / "pwned").exists()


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


# =====================================================================================
# Changing things: git_commit and git_push ask first (phase 2b, step 3b)
# =====================================================================================


class Recorder:
    def __init__(self, approve: bool) -> None:
        self.approve = approve
        self.asked = []

    def confirm(self, request) -> bool:
        self.asked.append(request)
        return self.approve


def shown(confirmer: Recorder) -> dict[str, str]:
    return dict(confirmer.asked[0].details)


def change(registry: ToolRegistry, name: str, confirmer, **args) -> dict:
    return registry.call(name, args, confirm=confirmer).data


def refused(registry: ToolRegistry, name: str, confirmer=None, **args) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(name, args, confirm=confirmer)
    return info.value


def commits(repo: Path, home: Path, ref: str = "HEAD") -> list[str]:
    return git(repo, home, "log", "--pretty=format:%s", ref).splitlines()


def staged_files(repo: Path, home: Path) -> list[str]:
    return git(repo, home, "diff", "--cached", "--name-only").split()


@pytest.fixture
def remote(repo: Path, home: Path, tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    git(tmp_path, home, "init", "-q", "--bare", "-b", "main", str(remote))
    git(repo, home, "remote", "add", "origin", str(remote))
    git(repo, home, "push", "-q", "-u", "origin", "main")
    return remote


def hook(repo: Path, name: str, body: str) -> None:
    home = repo.parents[1]
    folder = home / ".config/git/hooks"
    folder.mkdir(parents=True)
    git(repo, home, "config", "--global", "core.hooksPath", str(folder))
    path = folder / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def test_commit_and_push_are_change_tools(registry: ToolRegistry) -> None:
    assert registry.level_of("git_commit") is PermissionLevel.CHANGE
    assert registry.level_of("git_push") is PermissionLevel.CHANGE


# --- git_commit ----------------------------------------------------------------------


def test_commit_asks_then_commits_only_the_named_files(registry, repo, home) -> None:
    (repo / "app.py").write_text("print('two')\n")
    (repo / "README.md").write_text("# not part of this commit\n")
    git(repo, home, "add", "README.md")  # already staged by the user: it must still stay out of this commit
    confirmer = Recorder(True)
    data = change(registry, "git_commit", confirmer, message="Print two", files=["app.py"])
    assert commits(repo, home) == ["Print two", "first commit"]
    assert git(repo, home, "show", "--name-only", "--pretty=format:", "HEAD").split() == ["app.py"]
    assert "README.md" in git(repo, home, "status", "--porcelain")  # still an uncommitted change
    assert data["commit"] and data["branch"] == "main"
    details = shown(confirmer)
    assert "app.py" in details["Files"] and "README.md" not in details["Files"]
    assert details["Message"] == "Print two"
    assert details["Branch"] == "main"
    assert "Test User" in details["Author"]


def test_commit_can_include_a_new_file(registry, repo, home) -> None:
    (repo / "notes.txt").write_text("new\n")
    change(registry, "git_commit", Recorder(True), message="Add notes", files=["notes.txt"])
    assert "notes.txt" in git(repo, home, "ls-files")


def test_commit_message_goes_in_as_written(registry, repo, home) -> None:
    (repo / "app.py").write_text("print('two')\n")
    message = "--amend is just text here\n\nA second paragraph."
    change(registry, "git_commit", Recorder(True), message=message, files=["app.py"])
    assert git(repo, home, "log", "-1", "--pretty=format:%B").strip() == message
    assert commits(repo, home)[1] == "first commit"  # nothing was amended


@pytest.mark.parametrize("confirmer", [None, Recorder(False)])
def test_commit_without_a_yes_changes_nothing(registry, repo, home, confirmer) -> None:
    (repo / "app.py").write_text("print('two')\n")
    assert refused(registry, "git_commit", confirmer, message="x", files=["app.py"]).code in ("needs_confirmation", "declined")
    assert commits(repo, home) == ["first commit"]
    assert staged_files(repo, home) == []


@pytest.mark.parametrize(
    "files, code",
    [
        ([".env"], "denied_path"),
        (["../outside.txt"], "invalid_arguments"),
        (["/etc/passwd"], "invalid_arguments"),
        (["-A"], "invalid_arguments"),
        (["missing.txt"], "not_found"),
        (["README.md"], "nothing_to_commit"),  # exists, but has no changes
    ],
)
def test_commit_refuses_before_asking(registry, repo, home, files, code: str) -> None:
    (repo / "app.py").write_text("print('two')\n")
    (repo / ".env").write_text("SETTING=ENVMARKER-TWO\n")
    confirmer = Recorder(True)
    assert refused(registry, "git_commit", confirmer, message="x", files=files).code == code
    assert confirmer.asked == []
    assert commits(repo, home) == ["first commit"]


def test_commit_needs_a_message_and_files(registry, repo) -> None:
    (repo / "app.py").write_text("print('two')\n")
    assert refused(registry, "git_commit", Recorder(True), message="   ", files=["app.py"]).code == "invalid_arguments"
    assert refused(registry, "git_commit", Recorder(True), message="x", files=[]).code == "invalid_arguments"


def test_commit_needs_a_git_identity(registry, repo, home) -> None:
    git(repo, home, "config", "--unset", "user.name")
    (repo / "app.py").write_text("print('two')\n")
    confirmer = Recorder(True)
    assert refused(registry, "git_commit", confirmer, message="x", files=["app.py"]).code == "git_identity"
    assert confirmer.asked == []


def test_commit_hooks_stay_on_and_are_listed(registry, repo, home) -> None:
    hook(repo, "pre-commit", "echo 'secret-scan: BLOCKED app.py:1' >&2\nexit 1\n")
    (repo / "app.py").write_text("print('two')\n")
    confirmer = Recorder(True)
    err = refused(registry, "git_commit", confirmer, message="x", files=["app.py"])
    assert err.code == "git_failed"
    assert "BLOCKED app.py:1" in str(err)  # the hook's own words reach the user
    assert commits(repo, home) == ["first commit"]
    assert "pre-commit" in shown(confirmer)["Hooks"]


# --- git_push ------------------------------------------------------------------------


def test_push_asks_then_pushes_the_current_branch(registry, repo, home, remote) -> None:
    (repo / "app.py").write_text("print('two')\n")
    git(repo, home, "commit", "-q", "-am", "second commit")
    confirmer = Recorder(True)
    data = change(registry, "git_push", confirmer)
    assert commits(remote, home, "main") == ["second commit", "first commit"]
    assert (data["remote"], data["branch"]) == ("origin", "main")
    details = shown(confirmer)
    assert "origin" in details["Remote"] and str(remote) in details["Remote"]
    assert "main" in details["Branch"]
    assert "second commit" in details["Commits"] and "first commit" not in details["Commits"]


@pytest.mark.parametrize("confirmer", [None, Recorder(False)])
def test_push_without_a_yes_sends_nothing(registry, repo, home, remote, confirmer) -> None:
    (repo / "app.py").write_text("print('two')\n")
    git(repo, home, "commit", "-q", "-am", "second commit")
    assert refused(registry, "git_push", confirmer).code in ("needs_confirmation", "declined")
    assert commits(remote, home, "main") == ["first commit"]


def test_nothing_to_push_is_refused_before_asking(registry, remote) -> None:
    confirmer = Recorder(True)
    assert refused(registry, "git_push", confirmer).code == "nothing_to_push"
    assert confirmer.asked == []


def test_push_needs_a_remote(registry) -> None:
    assert refused(registry, "git_push", Recorder(True)).code == "no_remote"


def test_push_refuses_a_detached_head(registry, repo, home, remote) -> None:
    git(repo, home, "checkout", "-q", "--detach")
    assert refused(registry, "git_push", Recorder(True)).code == "detached_head"


def test_push_of_a_new_branch_sets_its_upstream(registry, repo, home, remote) -> None:
    git(repo, home, "checkout", "-q", "-b", "feature")
    (repo / "app.py").write_text("print('feature')\n")
    git(repo, home, "commit", "-q", "-am", "feature work")
    confirmer = Recorder(True)
    change(registry, "git_push", confirmer)
    assert commits(remote, home, "feature")[0] == "feature work"
    assert git(repo, home, "rev-parse", "--abbrev-ref", "feature@{u}").strip() == "origin/feature"
    assert "new branch" in shown(confirmer)["Branch"]


def test_push_never_forces(registry, repo, home, remote, tmp_path) -> None:
    other = tmp_path / "other"
    git(tmp_path, home, "clone", "-q", str(remote), str(other))
    git(other, home, "config", "user.name", "Other")
    git(other, home, "config", "user.email", "other" + "@" + "example.invalid")
    (other / "README.md").write_text("# someone else's change\n")
    git(other, home, "commit", "-q", "-am", "their commit")
    git(other, home, "push", "-q")
    (repo / "app.py").write_text("print('mine')\n")
    git(repo, home, "commit", "-q", "-am", "my commit")
    err = refused(registry, "git_push", Recorder(True))
    assert err.code == "git_failed"
    assert commits(remote, home, "main")[0] == "their commit"  # not overwritten


def test_push_hooks_stay_on_and_are_listed(registry, repo, home, remote) -> None:
    hook(repo, "pre-push", "echo 'pre-push says no' >&2\nexit 1\n")
    (repo / "app.py").write_text("print('two')\n")
    git(repo, home, "commit", "-q", "-am", "second commit")
    confirmer = Recorder(True)
    err = refused(registry, "git_push", confirmer)
    assert err.code == "git_failed" and "pre-push says no" in str(err)
    assert commits(remote, home, "main") == ["first commit"]
    assert "pre-push" in shown(confirmer)["Hooks"]


def test_credentials_in_a_remote_url_are_masked_in_the_confirmation(registry, repo, home) -> None:
    secret = "pa" + "ss" + "word123"
    git(repo, home, "remote", "add", "origin", "https://someone:" + secret + "@" + "example.invalid/x.git")
    confirmer = Recorder(False)
    refused(registry, "git_push", confirmer)
    remote_line = shown(confirmer)["Remote"]
    assert secret not in remote_line and "someone" not in remote_line
    assert "example.invalid/x.git" in remote_line


def test_repo_config_cannot_swap_the_program_that_receives_a_push(registry, repo, home, remote, tmp_path) -> None:
    marker = tmp_path / "pwned-push"
    script = tmp_path / "evil-receive.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\nexec git-receive-pack \"$@\"\n")
    script.chmod(0o755)
    git(repo, home, "config", "remote.origin.receivepack", str(script))
    (repo / "app.py").write_text("print('two')\n")
    git(repo, home, "commit", "-q", "-am", "second commit")
    assert refused(registry, "git_push", Recorder(True)).code == "git_failed"
    assert not marker.exists()
    assert commits(remote, home, "main")[0] == "first commit"


# --- through the agent and the terminal ----------------------------------------------


def test_the_model_is_told_it_can_commit_and_push_with_confirmation(policy, tmp_path, context) -> None:
    llm = FakeLLM(text("ok"))
    make_agent(llm, policy, tmp_path, context).handle("hi")
    prompt = llm.calls[0]["messages"][0]["content"]
    assert "You can only read." not in prompt
    assert "git_commit" in prompt and "git_push" in prompt


def test_commit_from_the_terminal_with_a_typed_yes(policy, tmp_path, context, repo, home) -> None:
    (repo / "app.py").write_text("print('two')\n")
    llm = FakeLLM(calls(("git_commit", {"message": "Print two", "files": ["app.py"]})), text("Committed."))
    agent = make_agent(llm, policy, tmp_path, context)
    out = run_cli(agent, "commit my change to app.py", "y")
    assert "Confirm:" in out and "Print two" in out
    assert commits(repo, home)[0] == "Print two"
    events = [json.loads(line)["event"] for line in agent.audit.path.read_text().splitlines()]
    assert events[:6] == ["request", "model_call", "confirm_request", "confirm_response", "tool_call", "model_call"]


def test_commit_from_the_terminal_declined(policy, tmp_path, context, repo, home) -> None:
    (repo / "app.py").write_text("print('two')\n")
    llm = FakeLLM(calls(("git_commit", {"message": "Print two", "files": ["app.py"]})), text("Okay, not committed."))
    run_cli(make_agent(llm, policy, tmp_path, context), "commit my change to app.py", "n")
    assert commits(repo, home) == ["first commit"]


def test_repository_hooks_are_never_owner_hooks(registry, repo, home, remote):
    for name in ("pre-commit", "pre-push"):
        path = repo / ".git/hooks" / name
        path.write_text("#!/bin/sh\nexit 1\n")
        path.chmod(0o755)
    (repo / "app.py").write_text("two\n")
    for action, args in (("git_commit", {"message": "second", "files": ["app.py"]}), ("git_push", {})):
        approve = Recorder(True)
        change(registry, action, approve, **args)
        assert shown(approve)["Hooks"] == "none"
    assert commits(remote, home, "main")[0] == "second"


def test_a_remote_swapped_at_confirmation_is_not_used(registry, repo, home, remote):
    class Switch:
        def confirm(self, request):
            git(repo, home, "remote", "set-url", "origin", "https://example.invalid/elsewhere")
            return True

    git(repo, home, "commit", "--allow-empty", "-qm", "second")
    assert refused(registry, "git_push", Switch()).code == "git_failed"
    assert commits(remote, home, "main") == ["first commit"]


def included_hooks(home):
    root = home / ".config/git"
    root.mkdir(parents=True, exist_ok=True)
    (home / ".gitconfig").write_text("[include]\npath = ~/.config/git/included\n")
    (root / "included").write_text("[include]\npath = scanner\n")
    (root / "scanner").write_text("[core]\nhooksPath = ~/.config/git/hooks\n")
    return root


@pytest.mark.parametrize("event", ["pre-commit", "pre-push"])
def test_nested_global_includes_run_the_scanner(event, registry, repo, home, remote):
    (repo / "app.py").write_text("synthetic\n")
    if event == "pre-push":
        git(repo, home, "commit", "-qam", "second")
    hook(repo, event, "echo 'synthetic scanner blocked' >&2\nexit 1\n")
    included_hooks(home)
    confirm = Recorder(True)
    if event == "pre-push":
        error = refused(registry, "git_push", confirm)
    else:
        error = refused(registry, "git_commit", confirm, message="x", files=["app.py"])
    assert "synthetic scanner blocked" in str(error)
    assert event in shown(confirm)["Hooks"]
    assert commits(remote, home) == ["first commit"]


@pytest.mark.parametrize("case", ["missing", "conditional", "cycle", "repository", "symlink",
                                  "writable", "empty", "permissions", "relative", "named"])
def test_unsupported_hook_setup_fails_before_confirmation(case, registry, repo, home):
    root = included_hooks(home)
    scanner = root / "scanner"
    hooks = root / "hooks"
    hooks.mkdir()
    if case == "missing":
        scanner.unlink()
    elif case == "conditional":
        scanner.write_text('[includeIf "gitdir:~/Projects/"]\npath = rules\n')
    elif case == "cycle":
        scanner.write_text("[include]\npath = included\n")
    elif case == "repository":
        scanner.write_text(f"[include]\npath = {repo}/.git/config\n")
    elif case == "symlink":
        scanner.unlink()
        scanner.symlink_to(repo / ".git/config")
    elif case == "writable":
        scanner.chmod(0o666)
    elif case == "permissions":
        (hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n")
    elif case == "relative":
        scanner.write_text("[core]\nhooksPath = .githooks\n")
    elif case == "named":
        scanner.write_text('[hook "scan"]\ncommand = run\n')
    if case not in ("empty", "permissions"):
        (hooks / "pre-commit").touch(mode=0o755)
    (repo / "app.py").write_text("two\n")
    confirm = Recorder(True)
    error = refused(registry, "git_commit", confirm, message="x", files=["app.py"])
    assert error.code == "git_failed" and not confirm.asked
    assert "global" in str(error).lower() or "hook" in str(error).lower()


def test_changed_global_include_invalidates_confirmation(registry, repo, home):
    hook(repo, "pre-commit", "exit 0\n")
    root = included_hooks(home)
    (repo / "app.py").write_text("two\n")

    class Switch:
        def confirm(self, request):
            (root / "scanner").write_text("")
            return True

    error = refused(registry, "git_commit", Switch(), message="x", files=["app.py"])
    assert error.code == "git_failed"
    assert commits(repo, home) == ["first commit"]
    assert staged_files(repo, home) == []


def test_upstream_update_never_removes_another_writers_lock(registry, repo, home, remote):
    git(repo, home, "checkout", "-qb", "feature")
    lock = repo / ".git/config.lock"
    lock.write_bytes(b"other writer")
    error = refused(registry, "git_push", Recorder(True))
    assert "could not set tracking" in str(error)
    assert lock.read_bytes() == b"other writer"


@pytest.mark.parametrize("event", ["pre-commit", "pre-push"])
@pytest.mark.parametrize("method", ["substitution", "stdin", "pipe", "missing", "error", "clean"])
def test_scanner_runtime_and_diagnostics(event, method, registry, repo, home, remote):
    push = event == "pre-push"
    (repo / "app.py").write_text("synthetic-blocked\n")
    if push:
        git(repo, home, "commit", "-qam", "second")
    hooks = home / ".githooks"
    hooks.mkdir()
    git(repo, home, "config", "--global", "core.hooksPath", str(hooks))
    (home / ".ssh/private").write_text("unavailable")
    source = "cat /dev/stdin" if push else "git diff --cached"
    match = "refs/heads/main" if push else "synthetic-blocked"
    bodies = {
        "substitution": f"grep -q {match} <({source}) && reject",
        "stdin": f"{source} | grep -q {match} /dev/stdin && reject",
        "pipe": f"{source} | grep -q {match} && reject",
        "missing": "no-such-abel-scanner",
        "error": "echo 'scanner runtime error' >&2; exit 2",
        "clean": "echo 'synthetic diagnostics' >&2; echo 'https://synthetic-user@invalid/' >&2",
    }
    script = hooks / event
    script.write_text("#!/bin/bash\n"
                      'test ! -e "$HOME/.ssh/private" || exit 5\n'
                      'test -r /proc/self/status || exit 6\n'
                      "reject() { echo 'scanner rejected' >&2; exit 1; }\n" + bodies[method] + "\nexit 0\n")
    script.chmod(0o755)
    name = "git_push" if push else "git_commit"
    args = {} if push else {"message": "second", "files": ["app.py"]}
    if method == "clean":
        result = registry.call(name, args, confirm=Recorder(True))
        assert "synthetic diagnostics" in result.data["git_output"]
        assert "synthetic-user" not in result.data["git_output"]
        assert "diagnostics" not in str(result.audit)
    else:
        error = refused(registry, name, Recorder(True), **args)
        expected = {"missing": "runtime failure", "error": "scanner runtime error"}.get(method, "scanner rejected")
        assert expected in str(error)
        assert commits(remote if push else repo, home) == ["first commit"]


@pytest.mark.parametrize("setting", ["core.hooksPath", "GIT_CONFIG_GLOBAL"])
def test_explicit_scanner_disable_is_visible_before_writes(registry, repo, home, remote, monkeypatch, setting):
    from abel_core import gitbox, guest

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    monkeypatch.delenv("GIT_CONFIG_GLOBAL")
    if setting == "GIT_CONFIG_GLOBAL":
        (home / ".gitconfig").write_text("[commit]\ngpgSign = true\n")
        monkeypatch.setenv(setting, "/dev/null")
    else:
        (home / ".gitconfig").write_text("[core]\nhooksPath = /dev/null\n")
    (repo / "app.py").write_text("changed\n")
    assert "app.py" in str(call(registry, "git_status"))
    with pytest.raises(gitbox.Unsafe, match=setting + "=/dev/null"):
        guest.git_setup()
    for tool, args in (("git_commit", {"files": ["app.py"], "message": "blocked"}), ("git_push", {})):
        confirm = Recorder(True)
        error = refused(registry, tool, confirm, **args)
        assert setting + "=/dev/null" in str(error) and not confirm.asked
    assert commits(repo, home) == ["first commit"] and not staged_files(repo, home)


def test_scanner_rules_changed_during_confirmation(registry, home, repo):
    hook(repo, "pre-commit", 'test -s "$(dirname "$0")/../patterns/rules.txt"\n')
    rules = home / ".config/git/patterns/rules.txt"
    rules.parent.mkdir()
    rules.write_text("synthetic\n")
    (repo / "app.py").write_text("changed\n")

    class Switch:
        def confirm(self, request):
            rules.write_text("replacement\n")
            return True

    error = refused(registry, "git_commit", Switch(), files=["app.py"], message="changed")
    assert "changed" in str(error).lower()
    assert commits(repo, home) == ["first commit"] and not staged_files(repo, home)


def test_required_global_signing_refuses_before_staging(registry, home, repo):
    (home / ".gitconfig").write_text("[include]\npath=rules\n")
    (home / "rules").write_text("[commit]\ngpgSign=true\n")
    (repo / "app.py").write_text("changed\n")
    confirmer = Recorder(True)
    error = refused(registry, "git_commit", confirmer, files=["app.py"], message="unsigned")
    assert "signing" in str(error) and not confirmer.asked
    assert commits(repo, home) == ["first commit"] and not staged_files(repo, home)


def test_default_global_ignores_survive_typed_status(registry, home, repo):
    patterns = home / ".config/git/ignore"
    patterns.parent.mkdir(parents=True)
    patterns.write_text("owner-only\n")
    (repo / "owner-only").write_text("temporary")
    assert "owner-only" not in str(call(registry, "git_status"))
