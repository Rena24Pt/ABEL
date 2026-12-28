"""The ordinary desk and protected Git, with the terminal tests' synthetic agent."""

import dataclasses
import json
import os
from pathlib import Path

import pytest

from abel_core import agent_git, desk_line, git_state, gitbox, guest
from abel_core.desk import Desk
from abel_core.desk_store import DeskError, DeskStore
from test_agents import audit, desk, end, home, lab, log, started, tmux_env  # noqa: F401
from test_desk import events, refused
from test_git_isolation import inside, saved
from test_worktrees import commit, git


def manual(desk, home, name="CI work", branch="abel/ci"):
    path = desk.trees.base / name
    git(home / "lab", "worktree", "add", "-q", "-b", branch, str(path))
    return path


def items(desk, lab, agent="claude"):
    reply = desk.agent_worktrees(lab, agent, 1)
    assert not reply["problem"], reply
    return reply["items"]


def pick(desk, lab, agent="claude"):
    entry, = items(desk, lab, agent)
    assert entry["selection"] and not entry["why"], entry
    return entry["selection"]


def launch(desk, lab, token, *, adopt=True, agent="claude"):
    return desk.agent_start(lab, agent, "existing", selection=token, adopt=adopt)


def test_create_without_a_terminal_and_adopt_only_on_confirmation(desk, home, lab, log, audit):
    assert items(desk, lab) == []
    path = manual(desk, home)
    (path / "a").write_text("staged")
    git(path, "add", "a")
    (path / "a").write_text("still editing")
    (path / "notes").write_text("untracked")
    layout = gitbox.layout(path)
    before = saved(path), saved(layout.common)
    entry, = items(desk, lab)
    assert (entry["branch"], entry["folder"], entry["modified"], entry["origin"], entry["terminals"]) == (
        "abel/ci", str(path), True, "unknown", [])
    token = entry["selection"]
    refused("denied", launch, desk, lab, token, adopt=False)
    assert desk.store.terminals() == [] and agent_git.origin(layout) == "unknown"
    row = launch(desk, lab, token)
    assert (row.folder, row.project, row.branch, row.repo) == (str(path), lab, "abel/ci", str(home / "lab"))
    assert started(log)["cwd"] == str(path)
    env = tmux_env(desk, row.name)
    assert env["ABEL_GIT_CHECKOUT"] == git_state.checkout_id(layout)
    assert env["ABEL_GIT_COMMIT"] == row.since == git(path, "rev-parse", "HEAD")
    assert before == (saved(path), saved(layout.common))
    assert [e["event"] for e in events(audit)].count("worktree_adopt") == 1
    assert "CI work" not in audit.path.read_text()
    busy, = items(desk, lab)
    assert busy["origin"] == "adopted" and row.title in busy["why"] and not busy["selection"]
    assert row.name in busy["terminals"][0]
    end(desk, row.name)
    # The same protected setup as the supervisor. No copy of the owner's staged edit.
    at = agent_git.prepare(path, row.repo, row.branch)
    assert agent_git.private(at, "show", ":a") == b"one\n"
    assert git(path, "show", ":a") == "staged" and (path / "a").read_text() == "still editing"
    desk.terminal_again(row.name)
    assert started(log, 2)["cwd"] == str(path)
    assert "ABEL_GIT_COMMIT" not in tmux_env(desk, row.name)


def test_origin_and_pending_history_survive_a_restart(desk, home, lab, log, audit):
    made, branch, _ = desk.trees.make(str(home / "lab"), "lab", "CI")
    created, = items(desk, lab)
    assert created["origin"] == "created" and created["modified"] is False
    assert created["terminals"] == []
    path = manual(desk, home, "private", "abel-private")
    token = next(one for one in items(desk, lab) if one["folder"] == str(path))["selection"]
    row = launch(desk, lab, token)
    started(log)
    end(desk, row.name)
    at = agent_git.prepare(path, row.repo, row.branch)
    inside(path, agent_git.mounts(at), "echo changed > a; git commit -qam pending")
    before = saved(at.common), saved(agent_git.state(at))
    again = Desk(DeskStore(desk.store.path), desk.tmux, audit, kinds=desk._kinds, shell="/bin/sh")
    again.host = desk.host
    try:
        by_branch = {one["branch"]: one for one in items(again, lab)}
        assert by_branch[branch]["origin"] == "created" and by_branch[branch]["folder"] == made
        pending = by_branch["abel-private"]
        assert pending["origin"] == "adopted" and not pending["selection"] and "git-sync" in pending["why"]
        assert before == (saved(at.common), saved(agent_git.state(at)))
        refused("old_card", launch, again, lab, token)
    finally:
        again.close()


def test_unavailable_siblings_and_project_isolation(desk, home, lab):
    wrong = manual(desk, home, "wrong", "ci/fix")
    absent = manual(desk, home, "gone", "abel/gone")
    absent.rename(absent.with_name("elsewhere"))
    detached = manual(desk, home)
    git(detached, "switch", "--detach")
    outside = home / "other tree"
    git(home / "lab", "worktree", "add", "-b", "abel/outside", str(outside))
    other = home / "other"
    git(other, "init", "-b", "main")
    (other / "b").write_text("unrelated")
    commit(other)
    git(other, "worktree", "add", "-b", "abel/unrelated", str(desk.trees.base / "other"))
    found = {Path(one["folder"]): one for one in items(desk, lab)}
    assert found.keys() == {outside, wrong, absent, detached}
    assert "Outside" in found[outside]["why"] and "abel/" in found[wrong]["why"]
    assert "missing" in found[absent]["why"] and "Detached" in found[detached]["why"]
    assert all(not one["selection"] for one in found.values())


@pytest.mark.parametrize("when", ["before", "after_screen"])
def test_branch_changes_stop_launch(desk, lab, home, monkeypatch, when):
    path = manual(desk, home)
    token = pick(desk, lab)
    original = desk._launch_agent

    def switch(*args):
        git(path, "switch", "-c", "abel/other")
        return original(*args)

    if when == "before":
        git(path, "switch", "-c", "abel/other")
    else:
        monkeypatch.setattr(desk, "_launch_agent", switch)
    refused("old_card", launch, desk, lab, token)
    assert not desk.store.terminals() and agent_git.origin(gitbox.layout(path)) == "unknown"
    assert git(path, "branch", "--show-current") == "abel/other"


def test_replacement_at_the_same_path_never_inherits_creation(desk, lab, home):
    made, branch, _ = desk.trees.make(str(home / "lab"), "lab", "replaced")
    token = pick(desk, lab)
    git(home / "lab", "worktree", "move", made, made + "-moved")
    git(home / "lab", "worktree", "add", "--force", made, branch)
    refused("old_card", launch, desk, lab, token, adopt=False)
    assert agent_git.origin(gitbox.layout(Path(made))) == "unknown"


def test_desk_reports_a_stale_commit_before_private_recovery(desk, lab, home):
    path = manual(desk, home)
    at = agent_git.prepare(path, home / "lab")
    token = pick(desk, lab)
    git(path, "commit", "--allow-empty", "-qm", "later")
    with pytest.raises(DeskError, match="Refresh.*choose again"):
        launch(desk, lab, token)
    assert not desk.store.terminals() and agent_git.origin(at) == "unknown"
    assert "git-sync" in items(desk, lab)[0]["why"]


def test_failed_start_keeps_the_folder_branch_and_files(desk, lab, home, monkeypatch):
    path = manual(desk, home)
    token = pick(desk, lab)
    (path / "notes").write_text("mine")

    def fail(*args, **kwargs):
        raise DeskError("failed", "stand-in unavailable")

    monkeypatch.setattr(desk.tmux, "start", fail)
    refused("failed", launch, desk, lab, token)
    assert not desk.store.terminals() and (path / "notes").read_text() == "mine"
    assert git(path, "branch", "--show-current") == "abel/ci"


def test_existing_agent_in_a_created_tree_and_the_three_agent_limit(desk, lab, home, log):
    a, _, _ = desk.trees.make(str(home / "lab"), "lab", "one")
    token = pick(desk, lab)
    row = launch(desk, lab, token, adopt=False)
    assert started(log)["cwd"] == a and row.repo == str(home / "lab")
    shell = desk.terminal_new(lab, beside=row.name)
    found, = items(desk, lab)
    assert row.title in found["why"] and any(shell.name in entry for entry in found["terminals"])
    assert desk.agent_card(lab, shell.name)["folder"] == a
    manual(desk, home)
    free = next(one for one in items(desk, lab) if one["branch"] == "abel/ci")
    desk.agent_start(lab, "claude", "folder")
    desk.agent_start(lab, "codex", "worktree")
    refused("full", launch, desk, lab, free["selection"])
    assert "3 agents" in next(one for one in items(desk, lab) if one["branch"] == "abel/ci")["why"]


def test_a_terminal_claims_the_checkout_after_selection(desk, lab, home, log):
    made, _, _ = desk.trees.make(str(home / "lab"), "lab", "one")
    shell = desk.terminal_new(lab, folder=made)
    token = pick(desk, lab)
    card = desk.agent_card(lab, shell.name)
    desk.agent_start(lab, "claude", "beside", beside=shell.name, seen=card["seen"])
    started(log)
    refused("busy_folder", launch, desk, lab, token, adopt=False)


def test_no_polling_no_writable_list_and_failed_refresh_retires_selection(desk, lab, home, monkeypatch):
    manual(desk, home)
    calls = []
    run = gitbox.run

    def observe(folder, args, **options):
        assert not options.get("writing")
        calls.append(tuple(args))
        return run(folder, args, **options)

    monkeypatch.setattr(gitbox, "run", observe)
    token = pick(desk, lab)
    assert len(calls) == 2 and calls[0] == ("worktree", "list", "--porcelain", "-z")
    desk.view()
    desk.view()
    assert len(calls) == 2
    monkeypatch.setattr(gitbox, "run", lambda *a, **k: (128, b""))
    assert "could not list" in desk.agent_worktrees(lab, "claude", 2)["problem"]
    refused("old_card", launch, desk, lab, token)


def test_hook_and_private_history_checks_block_launch(desk, lab, home, monkeypatch):
    path = manual(desk, home)
    token = pick(desk, lab)
    with monkeypatch.context() as changes:
        changes.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
        assert "trusted" in refused("git", launch, desk, lab, token)
        assert "trusted" in items(desk, lab)[0]["why"]
    at = agent_git.prepare(path, home / "lab")
    token = pick(desk, lab)
    inside(path, agent_git.mounts(at), "echo changed > a; git commit -qam pending")
    assert "git-sync" in refused("git", launch, desk, lab, token)
    assert not desk.store.terminals() and agent_git.origin(at) == "unknown"


def test_only_the_selected_repository_and_checkout_are_authorized(desk, home, lab):
    path = manual(desk, home)
    token = pick(desk, lab)
    other = home / "other"
    git(other, "init", "-b", "main")
    (other / "b").write_text("different")
    commit(other)
    path.rename(path.with_name("original"))
    git(other, "worktree", "add", "-b", "abel/ci", str(path))
    refused("bad_folder", launch, desk, lab, token)
    assert "selected project" in items(desk, lab)[0]["why"]
    assert not desk.store.terminals() and (path / "b").read_text() == "different"


def test_exact_project_subfolder_and_denied_redirect(desk, lab, home, log):
    sub = home / "lab" / "part"
    sub.mkdir()
    (sub / "f").write_text("one")
    commit(home / "lab")
    project = desk.project_new(str(sub)).id
    path = manual(desk, home)
    token = pick(desk, project)
    refused("old_card", launch, desk, lab, token)
    refused("old_card", launch, desk, project, token, agent="codex")
    assert not desk.store.terminals()
    assert launch(desk, project, token).folder == str(path / "part")
    assert started(log)["cwd"] == str(path / "part")
    assert not items(desk, lab)[0]["selection"]
    (path / "part").rename(path / "original")
    (path / "part").symlink_to(home / "vault")
    assert "redirected" in items(desk, project)[0]["why"]


def test_recheck_privacy_and_lock(desk, lab, home):
    path = manual(desk, home)
    token = pick(desk, lab)
    with git_state.exclusive(gitbox.layout(path)):
        assert "using this worktree" in refused("git", launch, desk, lab, token)
        assert not items(desk, lab)[0]["selection"]
    token = pick(desk, lab)
    host = desk.host()
    desk.host = lambda: host
    host.policy = dataclasses.replace(host.policy, local_only_paths=(path,))
    refused("denied", launch, desk, lab, token)
    assert "local-only" in items(desk, lab)[0]["why"]
    assert pick(desk, lab, "codex")
    host.policy = dataclasses.replace(host.policy, deny_paths=(*host.policy.deny_paths, path))
    assert not items(desk, lab, "codex")[0]["selection"]
    host.policy = dataclasses.replace(host.policy, local_only_paths=(home / "lab",))
    assert "local-only" in desk.agent_worktrees(lab, "claude", 1)["problem"]


def test_default_state_is_still_closed_as_a_project(home, desk, audit):
    state = home / ".local/state/abel"
    managed = Desk(DeskStore(state / "desk.db"), desk.tmux, audit, kinds=desk._kinds, shell="/bin/sh")
    managed.host = desk.host
    try:
        project = managed.project_new(str(home / "lab")).id
        path = manual(managed, home)
        assert pick(managed, project)
        with pytest.raises(DeskError, match="privacy"):
            managed._may_use(str(path), managed._kind("claude"))
        assert not (state / "worktree-origins").exists()
    finally:
        managed.close()


def test_late_permission_change_does_not_adopt(desk, home, lab, monkeypatch):
    path = manual(desk, home)
    token = pick(desk, lab)
    original = desk._launch_agent

    def restrict(*args):
        host = desk.host()
        host.policy = dataclasses.replace(host.policy, local_only_paths=(home / "lab",))
        desk.host = lambda: host
        return original(*args)

    monkeypatch.setattr(desk, "_launch_agent", restrict)
    refused("denied", launch, desk, lab, token)
    assert not desk.store.terminals() and agent_git.origin(gitbox.layout(path)) == "unknown"


def supervise(desk, path, branch, env, tmp_path, monkeypatch):
    """Run the protected startup from the synthetic terminal's handover, without a desktop or network."""
    monkeypatch.chdir(path)
    runtime = tmp_path / "run"
    (runtime / "abel").mkdir(parents=True, exist_ok=True)
    for key, value in dict(ABEL_AGENT="t1", ABEL_GUEST_HOME=desk.homes, ABEL_GIT_BRANCH=branch,
                           XDG_RUNTIME_DIR=runtime, WAYLAND_DISPLAY=runtime / "abel-agents/wayland-0").items():
        monkeypatch.setenv(key, str(value))
    for key in ("ABEL_GIT_CHECKOUT", "ABEL_GIT_COMMIT"):
        if key in env:
            monkeypatch.setenv(key, env[key])
        else:
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(guest, "_check_socket", lambda _: None)
    monkeypatch.setattr(guest, "_relay", lambda *_: None)
    original = os.umask(0o077)
    try:
        return guest.run("fixture", "", str(tmp_path / "home/lab"), "/usr/bin/true")
    finally:
        os.umask(original)


@pytest.mark.parametrize("private", ["fresh", "existing", "already_at_new_tip"])
def test_supervisor_refuses_same_branch_advance_after_desk_check(desk, lab, home, tmp_path, monkeypatch, private):
    path = manual(desk, home)
    repo = home / "lab"
    at = gitbox.layout(path)
    if private == "existing":
        agent_git.prepare(path, repo)
    (path / "a").write_text("staged")
    git(path, "add", "a")
    (path / "a").write_text("still editing")
    row = launch(desk, lab, pick(desk, lab))
    env = tmux_env(desk, row.name)
    # Advance only the assigned ref after the last desk check, leaving the linked index intact.
    git(repo, "commit", "--allow-empty", "-qm", "later")
    later = git(repo, "rev-parse", "HEAD")
    git(path, "update-ref", "refs/heads/" + row.branch, later, row.since)
    assert later != row.since and env["ABEL_GIT_CHECKOUT"] == git_state.checkout_id(at)
    if private == "already_at_new_tip":
        agent_git.prepare(path, repo)
    root = git_state.expected(at)
    before = saved(at.common), saved(path), saved(root)
    monkeypatch.setattr(guest, "_sandbox", lambda *_: pytest.fail("launched a stale selection"))
    with pytest.raises(gitbox.Unsafe, match="Refresh.*choose again"):
        supervise(desk, path, row.branch, env, tmp_path, monkeypatch)
    assert before == (saved(at.common), saved(path), saved(root))
    assert root.exists() == (private != "fresh")


@pytest.mark.parametrize("when", ["during_build", "after_mounts"])
def test_supervisor_rechecks_the_commit_during_setup(desk, home, tmp_path, monkeypatch, when):
    path = manual(desk, home)
    at = gitbox.layout(path)
    selected = git(path, "rev-parse", "HEAD")
    env = dict(ABEL_GIT_CHECKOUT=git_state.checkout_id(at), ABEL_GIT_COMMIT=selected)
    step = "_build" if when == "during_build" else "mounts"
    if when == "after_mounts":
        agent_git.prepare(path, home / "lab")
    original = getattr(agent_git, step)

    def advance(*args, **kwargs):
        result = original(*args, **kwargs)
        git(path, "commit", "--allow-empty", "-qm", "later")
        return result

    monkeypatch.setattr(agent_git, step, advance)
    monkeypatch.setattr(guest, "_sandbox", lambda *_: pytest.fail("launched after a concurrent commit"))
    with pytest.raises(gitbox.Unsafe, match="Refresh.*choose again"):
        supervise(desk, path, "abel/ci", env, tmp_path, monkeypatch)
    assert git(path, "rev-parse", "HEAD") != selected
    if when == "during_build":
        assert not git_state.expected(at).exists() and not (at.own / "abel-private").exists()
    else:
        assert agent_git.private(at, "rev-parse", "HEAD").decode().strip() == selected


@pytest.mark.parametrize("existing", [False, True])
def test_supervisor_starts_at_selected_commit_with_owner_staging(desk, home, lab, tmp_path, monkeypatch, existing):
    path = manual(desk, home)
    at = gitbox.layout(path)
    if existing:
        agent_git.prepare(path, home / "lab")
    (path / "a").write_text("staged")
    git(path, "add", "a")
    (path / "a").write_text("editing")
    row = launch(desk, lab, pick(desk, lab))
    before = (at.own / "index").read_bytes()

    def synthetic(options, *_):
        assert str(agent_git.state(at) / "private") in options
        assert agent_git.private(at, "rev-parse", "HEAD").decode().strip() == row.since
        assert agent_git.private(at, "show", ":a") == b"one\n"
        return 0

    monkeypatch.setattr(guest, "_sandbox", synthetic)
    assert supervise(desk, path, row.branch, tmux_env(desk, row.name), tmp_path, monkeypatch) == 0
    assert (at.own / "index").read_bytes() == before and (path / "a").read_text() == "editing"


def test_supervisor_requires_both_selection_fields(desk, home, tmp_path, monkeypatch):
    path = manual(desk, home)
    at = gitbox.layout(path)
    pin = dict(ABEL_GIT_CHECKOUT=git_state.checkout_id(at))
    monkeypatch.setattr(guest, "_sandbox", lambda *_: pytest.fail("launched with an incomplete selection"))
    for env in (pin, dict(ABEL_GIT_COMMIT=git(path, "rev-parse", "HEAD")), dict(pin, ABEL_GIT_COMMIT="HEAD")):
        with pytest.raises(gitbox.Unsafe, match="Refresh.*choose again"):
            supervise(desk, path, "abel/ci", env, tmp_path, monkeypatch)
    assert not git_state.expected(at).exists()


def test_supervisor_refuses_a_replaced_selection_before_private_setup(desk, home, tmp_path, monkeypatch):
    path = manual(desk, home)
    pin = git_state.checkout_id(gitbox.layout(path))
    git(home / "lab", "worktree", "move", str(path), str(path) + "-moved")
    git(home / "lab", "worktree", "add", "--force", str(path), "abel/ci")
    env = dict(ABEL_GIT_CHECKOUT=pin, ABEL_GIT_COMMIT=git(path, "rev-parse", "HEAD"))
    monkeypatch.setattr(guest, "_sandbox", lambda *_: pytest.fail("launched a replaced checkout"))
    with pytest.raises(gitbox.Unsafe, match="selected worktree changed"):
        supervise(desk, path, "abel/ci", env, tmp_path, monkeypatch)
    assert not git_state.expected(gitbox.layout(path)).exists()


def test_list_refresh_and_start_through_the_desk(desk, home, lab, log):
    manual(desk, home)
    replies = []
    line = desk_line.DeskLine(desk, None)
    line._send = replies.append
    line._tell = lambda **more: replies.append(more)

    def parse(**fields):
        return desk_line.parse(json.dumps(dict(project=lab, agent="claude", **fields)).encode())

    for request in (1, 2):
        line._answer(parse(type="agent_worktrees", request=request))
        reply = replies.pop()
        assert reply["request"] == request and reply["type"] == "agent_worktrees"
        token = reply["items"][0]["selection"]
        if request == 1:
            stale = token
    refused("old_card", launch, desk, lab, stale)
    action = dict(type="agent_start", selection=token, place="existing", adopt=True)
    for changes in (dict(selection=""), dict(folder="/etc"), dict(place="folder"), dict(beside="t1"), dict(adopt=1)):
        assert parse(**(action | changes)) is None
    line._answer(parse(**action))
    assert replies.pop()["new"] == started(log)["terminal"]
