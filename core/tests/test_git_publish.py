"""Inject failures between actual Git operations on synthetic linked checkouts."""
import os
from pathlib import Path

import pytest

from abel_core import agent_git, audit, cli, gitbox
from abel_core.desk_store import DeskError
from test_git_isolation import checkout, inside, saved  # noqa: F401
from test_worktrees import git, repo, trees  # noqa: F401


@pytest.fixture
def pending(checkout, monkeypatch):
    at = checkout
    monkeypatch.setattr(audit, "default_audit_path", lambda: at.top.parent.parent / "audit.jsonl")
    inside(at.top, agent_git.mounts(at), """
    echo committed > a
    git commit -qam agent
    echo staged > a
    git add a
    echo edited > a
    """)
    return at


def test_reading_pending_commits_never_publishes(pending, trees, repo):
    at = pending
    top = str(at.top)
    _, old, tip, _ = agent_git.plan(at)
    before = saved(at.common), saved(agent_git.state(at))
    assert trees.changed(top, old)[1] == 1
    assert trees.commits(top, old)[1].subject == "agent"
    assert "+committed" in trees.diff(top, old, "a", tip)[0]
    assert "+edited" in trees.diff(top, old, "a", "")[0]
    trees.ground(top)
    trees.made(top, [str(repo)])
    assert trees.holds(top, old)
    with pytest.raises(DeskError, match="git-sync"):
        trees.check(top)
    with pytest.raises(gitbox.Unsafe, match="git-sync"):
        agent_git.prepare(at.top, repo)
    assert before == (saved(at.common), saved(agent_git.state(at)))
    agent_git.sync(at)
    with pytest.raises(DeskError, match="staged"):
        trees.check(top)


def test_cli_requires_confirmation_of_exact_tip(pending, monkeypatch, capsys):
    at = pending
    branch, old, tip, _ = agent_git.plan(at)
    args = ["git-sync", str(at.top)]
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert cli.main(args) == 1
    shown = capsys.readouterr().out
    assert all(value in shown for value in (branch, old, tip, "linked index"))

    def change(_):
        inside(at.top, agent_git.mounts(at), "git commit -qm later")
        return "yes"

    monkeypatch.setattr("builtins.input", change)
    assert cli.main(args) == 1
    assert git(at.top, "rev-parse", "HEAD") == old
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert cli.main(args) == 0
    assert git(at.top, "show", ":a") == "staged"
    assert cli.main(args) == 0
    assert "No pending" in capsys.readouterr().out


class Interrupted(BaseException):
    pass


def interrupt(at, stage, monkeypatch):
    save, owner, link, replace = agent_git._save, agent_git.owner, os.link, Path.replace

    def stop(point):
        if point == stage:
            raise Interrupted

    def writing(path, data):
        save(path, data)
        if path.name == "record":
            stop("record")
        elif path.name == "publishing":
            stop("advanced" if data["advanced"] else "candidate" if data["candidate"] else "intent")

    def running(where, command, *args, **kwargs):
        result = owner(where, command, *args, **kwargs)
        stop(command)
        return result

    def linking(source, target):
        link(source, target)
        stop("lock")

    def replacing(path, target):
        result = replace(path, target)
        if target == at.own / "index":
            stop("installed")
        return result

    with monkeypatch.context() as m:
        m.setattr(agent_git, "_save", writing)
        m.setattr(agent_git, "owner", running)
        m.setattr(os, "link", linking)
        m.setattr(Path, "replace", replacing)
        with pytest.raises(Interrupted):
            agent_git.sync(at)
    assert (agent_git.state(at) / "publishing").is_file()


@pytest.mark.parametrize("stage", [
    "intent", "index-pack", "read-tree", "candidate", "lock", "update-ref", "advanced", "installed", "record",
])
def test_interrupted_publication_recovers_exact_tip(pending, stage, monkeypatch, trees):
    at = pending
    branch, old, tip, _ = agent_git.plan(at)
    private = saved(agent_git.state(at) / "private")
    interrupt(at, stage, monkeypatch)
    assert agent_git.plan(at) == (branch, old, tip, True)
    with pytest.raises(gitbox.Unsafe, match="interrupted"):
        agent_git.sync(at)
    with pytest.raises(DeskError, match="git-sync"):
        trees.check(str(at.top))
    monkeypatch.setattr("builtins.input", lambda question: "yes" if "interrupted" in question else "no")
    assert agent_git.command(at.top) == 0
    assert agent_git.plan(at) == (branch, tip, tip, False)
    assert not (at.own / "index.lock").exists()
    assert git(at.top, "show", ":a") == "committed"
    assert (at.top / "a").read_text() == "edited\n"
    assert saved(agent_git.state(at) / "private") == private


def test_recovery_keeps_later_private_commits(pending, monkeypatch):
    at = pending
    interrupt(at, "intent", monkeypatch)
    action = agent_git.plan(at)
    inside(at.top, agent_git.mounts(at), "git commit -qm later")
    agent_git.sync(at, expected=action)
    assert git(at.top, "rev-parse", "HEAD") == action[2]
    assert agent_git.plan(at)[2] != action[2]
    agent_git.sync(at)
    assert git(at.top, "show", ":a") == "staged"


@pytest.mark.parametrize("stage", ["candidate", "update-ref", "installed", "record"])
def test_recovery_refuses_owner_staging(pending, stage, monkeypatch):
    at = pending
    interrupt(at, stage, monkeypatch)
    git(at.top, "add", "a")
    before = saved(at.common)
    with pytest.raises(gitbox.Unsafe, match="index"):
        agent_git.sync(at, expected=agent_git.plan(at))
    assert before == saved(at.common)
    assert git(at.top, "show", ":a") == "edited"


def test_recovery_refuses_owner_ref_change(pending, repo, monkeypatch):
    at = pending
    interrupt(at, "advanced", monkeypatch)
    action = agent_git.plan(at)
    git(repo, "update-ref", action[0], action[1], action[2])
    before = saved(at.common)
    with pytest.raises(gitbox.Unsafe, match="branch"):
        agent_git.sync(at, expected=action)
    assert before == saved(at.common)


@pytest.mark.parametrize("fail", [False, True])
def test_next_writer_owns_lock_after_rename(pending, monkeypatch, fail):
    at = pending
    lock = at.own / "index.lock"
    replace = Path.replace

    def next_writer(path, target):
        result = replace(path, target)
        if path == lock:
            lock.write_bytes(b"next writer")
            if fail:
                raise Interrupted
        return result

    monkeypatch.setattr(Path, "replace", next_writer)
    if fail:
        with pytest.raises(Interrupted):
            agent_git.sync(at)
        agent_git.sync(at, expected=agent_git.plan(at))
    else:
        agent_git.sync(at)
    assert lock.read_bytes() == b"next writer"


def test_lock_contention_and_failed_ref_update_leave_other_lock(pending, monkeypatch):
    at = pending
    lock = at.own / "index.lock"
    lock.write_bytes(b"busy")
    with pytest.raises(gitbox.Unsafe, match="index.lock"):
        agent_git.sync(at)
    assert lock.read_bytes() == b"busy"
    lock.unlink()
    owner = agent_git.owner

    def competing(where, command, *args, **kwargs):
        if command == "update-ref":
            lock.unlink()
            lock.write_bytes(b"other")
            raise gitbox.Unsafe("ref update failed")
        return owner(where, command, *args, **kwargs)

    monkeypatch.setattr(agent_git, "owner", competing)
    with pytest.raises(gitbox.Unsafe, match="ref update"):
        agent_git.sync(at, expected=agent_git.plan(at))
    assert lock.read_bytes() == b"other"


def test_guest_exit_publishes_without_a_files_query(checkout, repo, tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from abel_core import guest

    at = checkout
    runtime = tmp_path / "run"
    (runtime / "abel").mkdir(parents=True)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("WAYLAND_DISPLAY", str(runtime / "abel-agents/wayland-1"))
    monkeypatch.setenv("ABEL_AGENT", "t1")
    monkeypatch.setenv("ABEL_GUEST_HOME", str(tmp_path / "state/agent-homes"))
    monkeypatch.chdir(at.top)
    monkeypatch.setattr(guest, "_check_socket", lambda _: None)
    monkeypatch.setattr(guest.socket, "socket", MagicMock())
    monkeypatch.setattr(guest, "_relay", lambda *_: None)

    def simulate(*args):
        inside(at.top, agent_git.mounts(at), "echo automatic > a; git commit -qam automatic")
        return 0

    monkeypatch.setattr(guest, "_sandbox", simulate)
    previous = os.umask(0o077)
    try:
        assert guest.run("synthetic", "", str(repo), "/usr/bin/sh") == 0
    finally:
        os.umask(previous)
    assert git(at.top, "show", "HEAD:a") == "automatic"
    assert git(at.top, "show", ":a") == "automatic"


def test_recovery_rechecks_verified_pack(pending, monkeypatch):
    at = pending
    interrupt(at, "intent", monkeypatch)
    action = agent_git.plan(at)
    pack = agent_git.state(at) / agent_git._journal(at).pack
    pack.chmod(0o600)
    pack.write_bytes(b"damaged")
    before = saved(at.common)
    with pytest.raises(gitbox.Unsafe, match="pack changed"):
        agent_git.sync(at, expected=action)
    assert saved(at.common) == before
    assert agent_git.plan(at) == action


def test_preserve_staging_in_an_older_linked_checkout(trees, repo):
    folder, branch, old = trees.make(str(repo), "Example", "Task")
    (Path(folder) / "a").write_text("existing staging\n")
    git(folder, "add", "a")
    at = agent_git.prepare(Path(folder), repo, branch)
    inside(at.top, agent_git.mounts(at), "echo new > a; git commit -qam private")
    with pytest.raises(gitbox.Unsafe, match="index"):
        agent_git.sync(at)
    assert git(folder, "show", ":a") == "existing staging"
    assert git(folder, "rev-parse", "HEAD") == old
    assert agent_git.private(at, "show", "HEAD:a") == b"new\n"
