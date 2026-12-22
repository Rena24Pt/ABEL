"""Offline O2 checks. Use synthetic account, resolver and OpenSSH fixtures."""
from pathlib import Path
from types import SimpleNamespace
import os
import subprocess
import sys

import pytest

from abel_core import agent_git, git_runtime, git_state, git_trust, git_upgrade, gitbox, guest
from abel_core.desk_store import DeskError, DeskStore
from test_git_isolation import checkout, inside  # noqa: F401
from test_worktrees import git, repo, trees  # noqa: F401


def test_private_shell_runtime():
    command = [sys.executable, "-I", "-m", "abel_core.gitbox", "--clearenv", "--setenv", "LANG", "C.UTF-8",
               "--setenv", "PATH", "/usr/bin:/bin", "--", "/bin/bash", "-ec",
               'test "$(cat <(echo ok))" = ok; id -un; locale charmap; test ! -e /etc/shadow; test "$(readlink /proc/self/ns/pid)" != "$1"',
               "shell", os.readlink("/proc/self/ns/pid")]
    done = subprocess.run(command, cwd="/", capture_output=True, timeout=10)
    assert done.returncode == 0 and b"UTF-8" in done.stdout, done.stderr


@pytest.mark.parametrize("ssh", [True, False])
@pytest.mark.parametrize("layout", ["regular", "packaged", "relative"])
def test_transport_config_offline(tmp_path, monkeypatch, ssh, layout):
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    etc, home = tmp_path / "etc", tmp_path / "home"
    snippets = etc / "ssh/ssh_config.d"
    snippets.mkdir(parents=True)
    (etc / "passwd").write_bytes(git_runtime.account(home))
    (etc / "ssh/ssh_config").write_text("Include /etc/ssh/ssh_config.d/*.conf\n")
    snippet = snippets / "20-systemd-ssh-proxy.conf"
    source = snippet
    if layout != "regular":
        package = Path("/usr/lib/systemd/ssh_config.d") / snippet.name
        source = tmp_path / package.relative_to("/")
        source.parent.mkdir(parents=True)
        snippet.symlink_to(package if layout == "packaged" else os.path.relpath(source, snippets))
    source.write_text("Host fixture\n  Port 2222\n  StrictHostKeyChecking no\n")
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh/config").write_text("Host fixture\n  User synthetic\n")
    (tmp_path / "run").mkdir()
    (tmp_path / "run/resolver").write_text("nameserver 192.0.2.1\n")
    (tmp_path / "run/other").touch()
    (etc / "resolv.conf").symlink_to("../run/resolver")
    opts, files, env = [], [], {"HOME": str(home)}
    git_runtime.network(home, ssh, opts, files, env, etc=etc)
    command = 'grep -q 192.0.2.1 /etc/resolv.conf; test ! -e /run/other; '
    if ssh:
        source.write_text("Host fixture\n  Port 9999\n")
        (snippets / "10-later.conf").write_text("Host fixture\n  Port 8888\n")
        command += """
            d=/etc/ssh/ssh_config.d
            test ! -L "$d/20-systemd-ssh-proxy.conf"
            test ! -e "$d/10-later.conf"
            if touch "$d/extra.conf" 2>/dev/null; then exit 9; fi
            if echo changed > "$d/20-systemd-ssh-proxy.conf"; then exit 10; fi
            $GIT_SSH_COMMAND -G fixture
        """
    else:
        command += 'test ! -e "$HOME/.ssh"'
    code, out = gitbox.execute(opts, ["/bin/sh", "-ec", command], files=files, env=env, errors=True)
    assert code == 0, out
    if ssh:
        assert b"port 2222" in out and b"user synthetic" in out
        assert b"stricthostkeychecking true" in out or b"stricthostkeychecking yes" in out
        source.chmod(0o666)
        with pytest.raises(gitbox.Unsafe, match="ownership"):
            git_runtime.network(home, True, [], [], {}, etc=etc)


@pytest.mark.parametrize("link", [None, "/run/systemd/resolve/stub-resolv.conf",
                                  "/var/run/systemd/resolve/stub-resolv.conf", "../var/run/resolver", "resolv.local"])
def test_offline_resolver_snapshot(tmp_path, link):
    etc = tmp_path / "etc"
    etc.mkdir()
    (tmp_path / "var").mkdir()
    (tmp_path / "var/run").symlink_to("../run")
    resolver = etc / "resolv.conf"
    source = resolver
    if link:
        resolver.symlink_to(link)
        source = tmp_path / link[1:] if link.startswith("/") else etc / link
        (tmp_path / "run").mkdir()
        source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("nameserver 192.0.2.1\n")
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run/other").touch()
    opts, files = [], []
    git_runtime.network(tmp_path, False, opts, files, {}, etc=etc)
    source.write_text("changed\n")
    code, out = gitbox.execute(opts, ["/bin/sh", "-ec", """
        test ! -e /run/other && test ! -e /var/run/other || exit 3
        cat /etc/resolv.conf
        if echo changed > /etc/resolv.conf 2>/dev/null; then exit 4; fi
    """], files=files)
    assert (code, out) == (0, b"nameserver 192.0.2.1\n")


@pytest.fixture
def resolved(tmp_path, monkeypatch):
    """Keep actual files and permissions. Substitute only account and owner IDs."""
    etc = tmp_path / "etc"
    etc.mkdir()
    (tmp_path / "var").mkdir()
    (tmp_path / "var/run").symlink_to("../run")
    directory = tmp_path / "run/systemd/resolve"
    directory.mkdir(parents=True)
    for name in ("stub-resolv.conf", "resolv.conf", "other"):
        (directory / name).write_text("nameserver 192.0.2.1\n")
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    uid = os.getuid() + 100
    owners = {}
    lstat = Path.lstat

    def ownership(path):
        info = lstat(path)
        if path not in owners:
            return info
        return SimpleNamespace(st_uid=owners[path], st_mode=info.st_mode, st_dev=info.st_dev,
                               st_ino=info.st_ino, st_ctime_ns=info.st_ctime_ns)

    def lookup(name):
        assert name == "systemd-resolve"
        return SimpleNamespace(pw_name=name, pw_uid=uid)

    monkeypatch.setattr(Path, "lstat", ownership)
    monkeypatch.setattr(git_runtime, "pwd", SimpleNamespace(getpwnam=lookup))
    return etc, directory, owners, uid


@pytest.mark.parametrize("owned", ["directory", "file", "both"])
@pytest.mark.parametrize("name", ["stub-resolv.conf", "resolv.conf"])
@pytest.mark.parametrize("ssh", [False, True])
def test_systemd_resolved_ownership(resolved, owned, name, ssh):
    etc, directory, owners, uid = resolved
    source = directory / name
    if owned != "file":
        owners[directory] = uid
    if owned != "directory":
        owners[source] = uid
    base = "/var/run" if ssh else "../run"
    (etc / "resolv.conf").symlink_to(f"{base}/systemd/resolve/{name}")
    opts, files, env = [], [], {}
    git_runtime.network(etc.parent / "home", ssh, opts, files, env, etc=etc)
    assert ("GIT_SSH_COMMAND" in env) == ssh
    source.write_text("changed after snapshot\n")
    code, out = gitbox.execute(opts, ["/bin/sh", "-ec", """
        test ! -e /run/systemd/resolve/other
        cat /etc/resolv.conf
        if echo changed > /etc/resolv.conf 2>/dev/null; then exit 4; fi
    """], files=files)
    assert (code, out) == (0, b"nameserver 192.0.2.1\n")


@pytest.mark.parametrize("failure", [KeyError, OSError])
def test_unavailable_resolver_account_grants_no_ownership(resolved, monkeypatch, failure):
    etc, directory, owners, uid = resolved

    def unavailable(name):
        raise failure

    monkeypatch.setattr(git_runtime.pwd, "getpwnam", unavailable)
    resolver = etc / "resolv.conf"
    resolver.write_text("nameserver 192.0.2.1\n")
    git_runtime.network(etc.parent / "home", False, [], [], {}, etc=etc)
    resolver.unlink()
    resolver.symlink_to("../run/systemd/resolve/resolv.conf")
    git_runtime.network(etc.parent / "home", False, [], [], {}, etc=etc)
    owners[directory] = uid
    with pytest.raises(gitbox.Unsafe, match="ownership"):
        git_runtime.network(etc.parent / "home", False, [], [], {}, etc=etc)


@pytest.mark.parametrize("path", ["run", "run/systemd", "etc/resolv.conf", "var/run", "etc/ssh/ssh_config.d/fixture.conf"])
def test_resolver_account_cannot_own_ancestors_links_or_ssh(resolved, path):
    etc, directory, owners, uid = resolved
    (etc / "resolv.conf").symlink_to("/var/run/systemd/resolve/stub-resolv.conf")
    snippet = etc / "ssh/ssh_config.d/fixture.conf"
    snippet.parent.mkdir(parents=True)
    snippet.touch()
    owners[directory] = owners[directory / "stub-resolv.conf"] = uid
    owners[etc.parent / path] = uid
    with pytest.raises(gitbox.Unsafe, match="ownership"):
        git_runtime.network(etc.parent / "home", True, [], [], {}, etc=etc)


@pytest.mark.parametrize("path", ["run/systemd/resolve/other", "run/stub-resolv.conf", "etc/resolv.conf"])
def test_resolver_account_cannot_own_other_files(resolved, path):
    etc, _, owners, uid = resolved
    target = etc.parent / path
    target.touch()
    if target != etc / "resolv.conf":
        (etc / "resolv.conf").symlink_to("/" + path)
    owners[target] = uid
    with pytest.raises(gitbox.Unsafe, match="ownership"):
        git_runtime.network(etc.parent / "home", False, [], [], {}, etc=etc)


@pytest.mark.parametrize("case", ["foreign-directory", "foreign-file", "writable-directory", "writable-file", "linked-file"])
def test_systemd_resolver_still_requires_safe_files(resolved, case):
    etc, directory, owners, uid = resolved
    target = directory / "stub-resolv.conf"
    owners[directory] = owners[target] = uid
    (etc / "resolv.conf").symlink_to("../run/systemd/resolve/stub-resolv.conf")
    if case == "foreign-directory":
        owners[directory] = uid + 1
    elif case == "foreign-file":
        owners[target] = uid + 1
    elif case == "writable-directory":
        directory.chmod(0o775)
    elif case == "writable-file":
        target.chmod(0o666)
    else:
        target.unlink()
        target.symlink_to("other")
    with pytest.raises(gitbox.Unsafe, match="ownership"):
        git_runtime.network(etc.parent / "home", False, [], [], {}, etc=etc)


def test_service_resolver_changed_during_read(resolved, monkeypatch):
    etc, directory, owners, uid = resolved
    source = directory / "resolv.conf"
    owners[directory] = owners[source] = uid
    (etc / "resolv.conf").symlink_to("../run/systemd/resolve/resolv.conf")
    read = git_runtime.regular

    def replace(path):
        data = read(path)
        (directory / "other").replace(path)
        return data

    monkeypatch.setattr(git_runtime, "regular", replace)
    with pytest.raises(gitbox.Unsafe, match="changed"):
        git_runtime.network(etc.parent / "home", False, [], [], {}, etc=etc)


@pytest.mark.parametrize("case", ["other-link", "chain", "writable-parent", "wrong-alias", "escape", "shared", "missing"])
def test_reject_ambiguous_system_files(tmp_path, case):
    etc = tmp_path / "etc"
    snippets = etc / "ssh/ssh_config.d"
    snippets.mkdir(parents=True)
    package = Path("/usr/lib/systemd/ssh_config.d/20-systemd-ssh-proxy.conf")
    source = tmp_path / package.relative_to("/")
    source.parent.mkdir(parents=True)
    (snippets / package.name).symlink_to("/etc/other" if case == "other-link" else package)
    (etc / "other").touch()
    if case == "chain":
        source.symlink_to(etc / "other")
    else:
        source.touch()
    if case == "writable-parent":
        source.parent.chmod(0o775)
    (tmp_path / "var").mkdir()
    (tmp_path / "var/run").symlink_to("../etc" if case == "wrong-alias" else "/run")
    (tmp_path / "run").mkdir()
    target = tmp_path / "run/resolver"
    if case == "escape":
        target.symlink_to(etc / "other")
    elif case != "missing":
        target.touch()
        if case == "shared":
            target.chmod(0o666)
    (etc / "resolv.conf").symlink_to("/var/run/resolver")
    with pytest.raises(gitbox.Unsafe, match="system|resolver"):
        git_runtime.network(tmp_path / "home", True, [], [], {}, etc=etc)


def test_symlink_project_and_unknown_worktree_operation(repo, tmp_path):
    alias = tmp_path / "alias"
    alias.symlink_to(repo)
    assert gitbox.run(alias, ["rev-parse", "--show-toplevel"]) == (0, f"{repo}\n".encode())
    with pytest.raises(gitbox.Unsafe, match="Unsupported"):
        gitbox.run(repo, ["worktree", "prune"], writing=True)


def test_aliases_keep_the_same_private_state(repo, trees, tmp_path, monkeypatch):
    from abel_core import audit

    project, state = tmp_path / "project-link", tmp_path / "state-link"
    project.symlink_to(repo)
    folder, branch, _ = trees.make(str(project), "Example", "Task")
    state.symlink_to(trees.base.parent)
    linked = state / "worktrees" / Path(folder).name
    monkeypatch.setattr(audit, "default_audit_path", lambda: state / "audit.jsonl")
    at = agent_git.prepare(linked, project, branch)
    assert at == agent_git.prepare(Path(folder), repo, branch)
    inside(at.top, agent_git.mounts(at), "echo aliased > a; git commit -qam agent")
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    other = tmp_path / "other-state"
    other.mkdir()
    (other / "worktrees").symlink_to(trees.base)
    with monkeypatch.context() as m:
        m.setattr(audit, "default_audit_path", lambda: other / "audit.jsonl")
        assert agent_git.command(linked) == 1
    with pytest.raises(gitbox.Unsafe, match="identify"):
        agent_git.prepare(linked, other, branch)
    assert git(at.top, "show", ":a") == "one"
    assert agent_git.command(linked) == 0
    assert git(at.top, "show", ":a") == "aliased"


@pytest.mark.parametrize("prefix", ["abel/", "abel-"])
def test_packed_rollback_via_project_alias(repo, trees, tmp_path, prefix):
    alias = tmp_path / "alias"
    alias.symlink_to(repo)
    if prefix == "abel-":
        git(repo, "branch", "abel")
    git(repo, "branch", prefix + "task-1")
    folder, branch, tip = trees.make(str(alias), "Example", "Task 1")
    assert branch == prefix + "task-1-2"
    git(repo, "pack-refs", "--all", "--prune")
    trees.undo(folder, str(alias), branch, tip)
    assert not git(repo, "branch", "--list", branch)
    assert git(repo, "rev-parse", prefix + "task-1") == tip


def test_rollback_cannot_follow_retargeted_alias(repo, trees, tmp_path, monkeypatch):
    alias = tmp_path / "alias"
    alias.symlink_to(repo)
    folder, branch, tip = trees.make(str(alias), "Project", "Task")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(repo), str(other))
    git(other, "branch", branch, tip)
    git(repo, "pack-refs", "--all", "--prune")
    remove = trees.remove

    def redirect(path, project):
        remove(path, project)
        alias.unlink()
        alias.symlink_to(other)

    monkeypatch.setattr(trees, "remove", redirect)
    trees.undo(folder, str(alias), branch, tip)
    assert not git(repo, "branch", "--list", branch)
    assert git(other, "rev-parse", branch) == tip


def test_state_alias_keeps_inventory_and_trust_boundary(repo, tmp_path, monkeypatch):
    state = tmp_path / "private"
    state.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(state)
    monkeypatch.setenv("XDG_STATE_HOME", str(alias))
    store = DeskStore(state / "abel/desk.db")
    store.add_project(str(repo), "Example")
    git_upgrade.inventory(store)
    with pytest.raises(gitbox.Unsafe, match="git-review"):
        git_upgrade.check(gitbox.layout(repo))
    config = state / "abel/config"
    config.touch()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    with pytest.raises(gitbox.Unsafe, match="ABEL state"):
        git_trust.read(Path.home(), repo)


def test_packed_branch_rollback_only_for_unchanged_creation(repo, trees):
    folder, branch, tip = trees.make(str(repo), "Example", "Task")
    git(repo, "tag", "keep")
    git(repo, "pack-refs", "--all", "--prune")
    trees.undo(folder, str(repo), branch, tip)
    assert not git(repo, "branch", "--list", branch)
    assert git(repo, "rev-parse", "keep") == tip
    folder, branch, tip = trees.make(str(repo), "Example", "Task")
    git(folder, "commit", "--allow-empty", "-qm", "owner")
    git(repo, "pack-refs", "--all")
    with pytest.raises(DeskError, match="changed"):
        trees.undo(folder, str(repo), branch, tip)
    assert git(repo, "rev-parse", branch) != tip


def test_clone_layouts(repo, trees, tmp_path):
    for mode in ("shallow", "single", "sparse"):
        clone = tmp_path / mode
        args = {"shallow": ["--depth=1"], "single": ["--single-branch"], "sparse": ["--sparse"]}[mode]
        git(tmp_path, "clone", "-q", *args, repo.as_uri(), str(clone))
        for op in (["status", "--short"], ["diff"], ["log", "-1"]):
            assert gitbox.run(clone, op)[0] == 0
        if mode == "single":
            folder, branch, _ = trees.make(str(clone), "p", "narrow")
            at = agent_git.prepare(Path(folder), clone, branch)
            inside(at.top, agent_git.mounts(at), "echo accepted > a; git commit -qam agent")
            agent_git.sync(at)
            assert git(folder, "show", ":a") == "accepted"
        else:
            with pytest.raises(DeskError, match="Shallow|Sparse|per-worktree"):
                trees.make(str(clone), "p", mode)


def test_unsafe_fetch_mapping_never_reaches_git(repo, trees):
    git(repo, "config", "remote.origin.fetch", "+refs/heads/main:refs/heads/main")
    assert gitbox.run(repo, ["config", "--get", "remote.origin.fetch"])[0] == 1
    with pytest.raises(DeskError, match="refspec"):
        trees.make(str(repo), "p", "unsafe")


def test_global_ignore_is_listed_for_removal(repo, trees, tmp_path):
    patterns = tmp_path / "excludes"
    patterns.write_text("local-only\n")
    Path(os.environ["GIT_CONFIG_GLOBAL"]).write_text(f"[core]\nexcludesFile={patterns}\n")
    folder, _, _ = trees.make(str(repo), "p", "task")
    Path(folder, "local-only").write_text("keep until confirmed")
    assert trees.ignored(folder) == ["local-only"]
    assert trees.check(folder) == folder
    assert Path(folder, "local-only").exists()


def test_symlinked_global_file_in_home_repository(tmp_path, repo):
    home = tmp_path / "home"
    git(home, "init", "-q")
    config = home / "settings"
    config.write_text("[user]\nname=Synthetic\n")
    (home / ".gitconfig").symlink_to(config)
    assert "Synthetic" in git_trust.read(home, repo).identity
    config.chmod(0o666)
    with pytest.raises(gitbox.Unsafe, match="settings.*shared write"):
        git_trust.read(home, repo)


def test_guest_refuses_unsigned_commits(tmp_path):
    Path(os.environ["GIT_CONFIG_GLOBAL"]).write_text("[commit]\ngpgSign = true\n")
    with pytest.raises(gitbox.Unsafe, match="signing"):
        guest.git_setup()


def test_diagnostics_for_bare_and_unreadable_project(tmp_path, monkeypatch):
    folder = tmp_path / "fixture.git"
    git(folder, "init", "--bare", "-q")
    with pytest.raises(gitbox.Unsafe, match="Bare repository.*fixture.git"):
        guest.protect_project(tmp_path)

    def failed_walk(folder, onerror):
        onerror(PermissionError(13, "denied", "unreadable-test-fixture"))

    monkeypatch.setattr(os, "walk", failed_walk)
    with pytest.raises(gitbox.Unsafe, match="unreadable-test-fixture"):
        guest.protect_project(tmp_path)


def test_review_checks_parent_agent_even_with_separate_repo(repo, tmp_path, monkeypatch, capsys, btrfs_identity):
    db = git_upgrade.directory().parent / "desk.db"
    store = DeskStore(db)
    project = store.add_project(str(tmp_path), "Parent")
    store.add_agent(project.id, "synthetic", "Test", str(tmp_path), repo=str(tmp_path / "other"))
    git_upgrade.inventory(store)
    with pytest.raises(gitbox.Unsafe, match="git-review"):
        git_upgrade.check(gitbox.layout(repo))
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert git_upgrade.review(repo) == 1
    assert "still listed as running" in capsys.readouterr().out
    assert not git_upgrade.receipt(gitbox.layout(repo)).exists()


def test_agent_lease_excludes_recovery_and_removal(checkout, trees, repo, monkeypatch):
    from abel_core import audit
    at = checkout
    monkeypatch.setattr(audit, "default_audit_path", lambda: at.top.parent.parent / "audit.jsonl")
    with git_state.exclusive(at):
        assert agent_git.command(at.top) == 1
        with pytest.raises(DeskError, match="Another agent"):
            trees.remove(str(at.top), str(repo))
    assert at.top.exists()


def test_conditional_profile_isolated_from_plain_folder(tmp_path, monkeypatch, capsys):
    config = Path(os.environ["GIT_CONFIG_GLOBAL"])
    config.write_text('[includeIf "gitdir:~/project/"]\npath = profile\n')
    profile = config.parent / "profile"
    profile.write_text("[commit]\ngpgSign = true\n")
    monkeypatch.chdir(tmp_path)
    assert guest._session_git([]) == ([], "")
    assert "File-only" in capsys.readouterr().err
    with pytest.raises(gitbox.Unsafe, match="Conditional.*gitconfig"):
        guest._session_git(["/opt/abel/own-branch"])
    profile.write_text(f"[core]\nhooksPath={tmp_path}\n")
    with pytest.raises(gitbox.Unsafe, match="outside the project"):
        guest._session_git([])


def test_failed_inventory_is_audited_and_blocks_git(tmp_path, repo, monkeypatch):
    from abel_core.audit import AuditLog
    from abel_core.desk import Desk

    store = DeskStore(git_upgrade.directory().parent / "desk.db")
    store.add_project(str(repo), "Project")
    audit = AuditLog(tmp_path / "log")

    def denied(_):
        raise PermissionError("private error text")

    monkeypatch.setattr(git_upgrade, "inventory", denied)
    desk = Desk(store, None, audit)
    assert desk.store.projects()
    assert any(event["event"] == "git_inventory_failed" for event in audit.read())
    assert "private error text" not in audit.path.read_text()
    with pytest.raises(gitbox.Unsafe, match="inventory"):
        gitbox.run(repo, ["status"])


def test_global_ignore_private_view_and_confirmed_removal(checkout, trees, repo, tmp_path):
    at = checkout
    patterns = tmp_path / "ignore"
    patterns.write_text("owner-only\n")
    Path(os.environ["GIT_CONFIG_GLOBAL"]).write_text(f"[core]\nexcludesFile={patterns}\n")
    (at.top / "owner-only").write_text("disposable")
    assert trees.changed(str(at.top), git(repo, "rev-parse", "HEAD"))[1] == 0
    assert trees.ignored(str(at.top)) == ["owner-only"]
    trees.remove(str(at.top), str(repo))
    assert not at.top.exists()


def test_rollback_keeps_newly_ignored_files(repo, trees):
    folder, branch, tip = trees.make(str(repo), "Example", "Task")
    (Path(folder) / "build").mkdir()
    file = Path(folder) / "build/important"
    file.write_text("preserved")
    with pytest.raises(DeskError, match="Ignored files"):
        trees.undo(folder, str(repo), branch, tip)
    assert file.read_text() == "preserved"


def test_rewritten_published_history_has_actionable_error(checkout):
    at = checkout
    inside(at.top, agent_git.mounts(at), "echo first > a; git commit -qam agent")
    agent_git.sync(at)
    inside(at.top, agent_git.mounts(at), "echo altered > a; git commit -qam amended --amend")
    with pytest.raises(gitbox.Unsafe, match="new descendant"):
        agent_git.sync(at)
    assert git(at.top, "show", "HEAD:a") == "first"
    assert agent_git.private(at, "show", "HEAD:a") == b"altered\n"


def test_global_ignore_alone_cannot_authorize_copy_to_guest(repo, trees, tmp_path):
    patterns = tmp_path / "ignore"
    patterns.write_text("CLAUDE.md\n")
    Path(os.environ["GIT_CONFIG_GLOBAL"]).write_text(f"[core]\nexcludesFile={patterns}\n")
    (repo / "CLAUDE.md").write_text("private")
    folder, _, _ = trees.make(str(repo), "p", "task")
    assert not Path(folder, "CLAUDE.md").exists()
