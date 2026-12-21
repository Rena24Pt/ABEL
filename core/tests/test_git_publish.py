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
            if data["installing"]:
                stop("installing")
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
    "intent", "index-pack", "read-tree", "candidate", "lock", "update-ref", "advanced", "installing", "installed", "record",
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


@pytest.mark.parametrize("failure", ["checkpoint", "rename"])
def test_installation_io_error_retains_proof_until_retry(pending, monkeypatch, failure, capsys):
    at = pending
    lock = at.own / "index.lock"
    private = saved(agent_git.state(at) / "private")
    tip = agent_git.plan(at)[2]
    replace, save = Path.replace, agent_git._save

    def fail_rename(path, target):
        if path == lock:
            raise PermissionError
        return replace(path, target)

    def fail_checkpoint(path, data):
        save(path, data)
        if path.name == "publishing" and data["installing"]:
            raise OSError

    monkeypatch.setattr("builtins.input", lambda _: "yes")
    with monkeypatch.context() as m:
        if failure == "rename":
            m.setattr(Path, "replace", fail_rename)
        else:
            m.setattr(agent_git, "_save", fail_checkpoint)
        with pytest.raises(gitbox.Unsafe, match="Keep index.lock"):
            agent_git.sync(at)
        job = agent_git._journal(at)
        assert job.installing and lock.samefile(at.own / job.candidate)
        held = lock.lstat()
        assert agent_git.command(at.top) == 1
        assert "Keep index.lock" in capsys.readouterr().out
        assert gitbox.owns(lock, held)
        assert git(at.top, "rev-parse", "HEAD") == tip
        assert git(at.top, "show", ":a") == "one"
    assert agent_git.command(at.top) == 0
    assert agent_git.command(at.top) == 0
    assert not lock.exists() and agent_git._journal(at) is None
    assert git(at.top, "show", ":a") == "committed"
    assert (at.top / "a").read_text() == "edited\n"
    assert saved(agent_git.state(at) / "private") == private


@pytest.mark.parametrize("other_writer", [False, True])
def test_installation_cannot_recreate_lost_proof(pending, monkeypatch, other_writer):
    at = pending
    interrupt(at, "installing", monkeypatch)
    lock = at.own / "index.lock"
    lock.unlink()
    if other_writer:
        lock.write_bytes(b"other")
    before = saved(at.common)
    with pytest.raises(gitbox.Unsafe, match="installation lock"):
        agent_git.sync(at, expected=agent_git.plan(at))
    assert before == saved(at.common)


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


def test_competing_git_finishes_index_replacement(pending):
    at = pending
    lock, index = at.own / "index.lock", at.own / "index"
    lock.write_bytes(index.read_bytes())
    with pytest.raises(gitbox.Unsafe, match="busy"):
        agent_git.sync(at)
    assert not (agent_git.state(at) / "publishing").exists()
    lock.replace(index)
    agent_git.sync(at)
    assert git(at.top, "show", ":a") == "committed"
    assert (at.top / "a").read_text() == "edited\n"


@pytest.mark.parametrize("stage", ["intent", "candidate", "update-ref", "advanced", "installed", "record"])
def test_refresh_between_attempts(pending, stage, monkeypatch):
    import json
    at = pending
    interrupt(at, stage, monkeypatch)
    journal = agent_git.state(at) / "publishing"
    data = json.loads(journal.read_text())
    for key in ("original", "replacement"):
        if data[key]:
            data[key] = "12345678:" + data[key].split(":", 1)[1]
    journal.write_text(json.dumps(data))
    index = at.own / "index"
    before = index.read_bytes()
    # Cause Git to refresh a clean entry's stat info. Leave a dirty file too.
    os.utime(at.top / ".gitignore", ns=(1000000000, 1000000000))
    git(at.top, "--no-optional-locks", "status", "--short")
    git(at.top, "--no-pager", "status", "--short")
    if index.read_bytes() == before:
        git(at.top, "update-index", "--really-refresh", "--ignore-missing", "--", ".gitignore")
    assert index.read_bytes() != before
    agent_git.sync(at, expected=agent_git.plan(at))
    assert git(at.top, "show", ":a") == "committed"
    assert (at.top / "a").read_text() == "edited\n"


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_recovery_refuses_changed_entry_flags(pending, flag, monkeypatch):
    interrupt(pending, "candidate", monkeypatch)
    git(pending.top, "update-index", flag, "a")
    before = saved(pending.common)
    with pytest.raises(gitbox.Unsafe, match="index"):
        agent_git.sync(pending, expected=agent_git.plan(pending))
    assert before == saved(pending.common)


def test_staging_original_after_rename_is_not_an_interrupted_install(pending, monkeypatch):
    at = pending
    interrupt(at, "installed", monkeypatch)
    action = agent_git.plan(at)
    git(at.top, "restore", "--staged", "--source", action[1], "a")
    with pytest.raises(gitbox.Unsafe, match="index"):
        agent_git.sync(at, expected=action)
    assert git(at.top, "show", ":a") == "one"


def test_recover_after_killing_publisher(pending):
    import signal
    import subprocess
    import sys
    script = """
import os, signal, sys
from pathlib import Path
from abel_core import agent_git, gitbox
update = agent_git.owner
def stop_after_ref(at, command, *args, **kwargs):
    out = update(at, command, *args, **kwargs)
    if command == 'update-ref':
        os.kill(os.getpid(), signal.SIGKILL)
    return out
agent_git.owner = stop_after_ref
agent_git.sync(gitbox.layout(Path(sys.argv[1])))
"""
    done = subprocess.run([sys.executable, "-I", "-c", script, str(pending.top)], cwd="/", timeout=20)
    assert done.returncode == -signal.SIGKILL
    assert (pending.own / "index.lock").exists()
    agent_git.sync(pending, expected=agent_git.plan(pending))
    assert git(pending.top, "show", ":a") == "committed"


@pytest.mark.parametrize("step", ["update-ref", "read-tree", "record"])
def test_interrupted_first_launch_retries_without_adopting_partial_data(repo, trees, monkeypatch, step):
    folder, branch, _ = trees.make(str(repo), "Example", "Task")
    at = gitbox.layout(Path(folder))
    run, write = agent_git.private, agent_git._save

    def stop_after(where, op, *args, **kwargs):
        result = run(where, op, *args, **kwargs)
        if op == step:
            raise Interrupted
        return result

    def stop_record(path, value):
        write(path, value)
        if step == path.name:
            raise Interrupted

    with monkeypatch.context() as m:
        m.setattr(agent_git, "private", stop_after)
        m.setattr(agent_git, "_save", stop_record)
        with pytest.raises(Interrupted):
            agent_git.prepare(Path(folder), repo, branch)
    assert not agent_git.state(at).exists()
    assert agent_git.prepare(Path(folder), repo, branch) == at
    assert (agent_git.state(at) / "record").is_file()


def test_legacy_incomplete_setup_needs_explicit_recovery(repo, trees, monkeypatch):
    folder, branch, _ = trees.make(str(repo), "Example", "Task")
    at = gitbox.layout(Path(folder))
    monkeypatch.setattr(audit, "default_audit_path", lambda: at.top.parent.parent / "audit.jsonl")
    root = agent_git.state(at)
    (root / "private").mkdir(parents=True)
    (root / "private/HEAD").write_text("unfinished")
    with pytest.raises(gitbox.Unsafe, match="Incomplete"):
        agent_git.prepare(at.top, repo)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    (root / "private/index").write_bytes(b"valuable")
    assert agent_git.command(folder) == 1
    assert (root / "private/index").read_bytes() == b"valuable"
    (root / "private/index").unlink()
    assert agent_git.command(folder) == 0
    assert agent_git.prepare(at.top, repo, branch) == at


def test_restored_commondir_requires_confirmed_reconnection(pending, trees, repo, monkeypatch):
    at = pending
    old = agent_git.state(at)
    before = saved(old)
    link = at.own / "commondir"
    copy = link.with_suffix(".restored")
    copy.write_bytes(link.read_bytes())
    copy.replace(link)
    with pytest.raises(DeskError, match="git-sync"):
        trees.check(str(at.top))
    with pytest.raises(gitbox.Unsafe, match="git-sync"):
        agent_git.prepare(at.top, repo)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert agent_git.command(at.top) == 1
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert agent_git.command(at.top) == 0
    assert agent_git.state(at) == old and saved(old) == before
    assert git(at.top, "show", ":a") == "one"
    assert agent_git.command(at.top) == 0
    assert git(at.top, "show", ":a") == "committed"


@pytest.mark.parametrize("missing", [False, True])
def test_ambiguous_or_missing_state_is_never_fresh(pending, repo, trees, missing):
    at = pending
    root = agent_git.state(at)
    if missing:
        root.rename(root.parent / "backup")
    else:
        (root.parent / f"{at.top.name}-111-222").mkdir()
    with pytest.raises(gitbox.Unsafe, match="ambiguous"):
        agent_git.prepare(at.top, repo)
    with pytest.raises(DeskError, match="ambiguous"):
        trees.remove(str(at.top), str(repo))
    assert at.top.exists()


def test_recreated_checkout_cannot_silently_adopt_history(pending, repo, trees):
    at = pending
    root = agent_git.state(at)
    before = saved(root)
    git(at.top, "restore", "a")
    git(repo, "worktree", "remove", str(at.top))
    git(repo, "worktree", "add", "-q", str(at.top), "abel/task")
    with pytest.raises(gitbox.Unsafe):
        agent_git.prepare(at.top, repo)
    with pytest.raises(DeskError):
        trees.remove(str(at.top), str(repo))
    assert before == saved(root)


def test_owner_commit_can_be_removed_or_followed(checkout, repo, trees, monkeypatch):
    at = checkout
    monkeypatch.setattr(audit, "default_audit_path", lambda: at.top.parent.parent / "audit.jsonl")
    (at.top / "a").write_text("owner\n")
    git(at.top, "commit", "-qam", "owner")
    assert trees.check(str(at.top)) == str(at.top)
    with pytest.raises(gitbox.Unsafe, match="git-sync"):
        agent_git.prepare(at.top, repo)
    before = saved(at.common)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert agent_git.command(at.top) == 0
    assert saved(at.common) == before
    assert agent_git.private(at, "show", ":a") == b"owner\n"
    assert agent_git.prepare(at.top, repo) == at
    git(at.top, "commit", "--allow-empty", "-qm", "owner again")
    trees.remove(str(at.top), str(repo))
    assert not at.top.exists()


def test_owner_fast_forward_and_divergence(checkout, repo, trees):
    at = checkout
    git(repo, "commit", "--allow-empty", "-qm", "fast forward")
    git(at.top, "merge", "--ff-only", "main")
    action = agent_git.plan(at)
    assert action[-1] == "owner"
    agent_git.sync(at, expected=action)
    git(at.top, "commit", "--amend", "--allow-empty", "-qm", "divergent")
    with pytest.raises(gitbox.Unsafe, match="branch"):
        agent_git.plan(at)
    with pytest.raises(DeskError, match="branch"):
        trees.check(str(at.top))


@pytest.mark.parametrize("work", ["git commit --allow-empty -qm agent", "echo staged > a; git add a", "git tag retained"])
def test_owner_advance_never_displaces_private_work(checkout, trees, repo, work):
    at = checkout
    inside(at.top, agent_git.mounts(at), work)
    git(at.top, "commit", "--allow-empty", "-qm", "owner")
    before = saved(agent_git.state(at))
    with pytest.raises(gitbox.Unsafe):
        agent_git.plan(at)
    with pytest.raises(DeskError):
        trees.remove(str(at.top), str(repo))
    assert before == saved(agent_git.state(at))
