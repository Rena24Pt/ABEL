"""Real Git, temporary checkouts and a shell standing in for a protected agent."""
from pathlib import Path
import subprocess

import pytest

from abel_core import agent_git, gitbox, guest
from abel_core.desk_store import DeskError
from test_worktrees import git, repo, trees  # noqa: F401


def inside(folder, mounts, script):
    code, text = gitbox.execute(["--bind", folder, folder, *mounts, "--chdir", folder],
                                ["/bin/sh", "-ec", script], errors=True,
                                files=[("/identity", b"[user]\nname = Synthetic\nemail = fixture\n")],
                                env={"GIT_CONFIG_GLOBAL": "/identity"})
    assert not code, text
    return text


def saved(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.fixture
def checkout(trees, repo):
    folder, branch, old = trees.make(str(repo), "Example", "Task")
    return agent_git.prepare(Path(folder), repo, branch)


def test_private_commits_and_gc_leave_owner_alone(checkout, repo, trees):
    at = checkout
    before = saved(at.common)
    inside(at.top, agent_git.mounts(at), """
    echo two > a
    git add a
    git commit -qm second
    git gc -q
    git pack-refs --all
    git config core.fsmonitor /opt/fake
    ! echo bad > .git
    ! touch /opt/abel/objects/bad
    """)
    assert before == saved(at.common)
    agent_git.sync(at)
    assert git(repo, "show", "abel/task:a") == "two"
    assert git(repo, "show", "main:a") == "one"
    assert not git(at.top, "status", "--short")
    assert "fsmonitor" not in (at.common / "config").read_text()
    assert trees.commits(str(at.top), git(repo, "rev-parse", "HEAD"))[0].subject == "second"
    assert agent_git.prepare(at.top, repo) == at


def test_main_project_and_nested_metadata_are_read_only(repo):
    git(repo / "nested", "init", "-q")
    before = saved(repo / ".git")
    inside(repo, guest.protect_project(repo), """
    echo new > a
    ! git add a
    ! touch .git/hooks/pre-commit
    ! touch nested/.git/x
    ! mv .git displaced
    """)
    assert (repo / "a").read_text().strip() == "new"
    assert before == saved(repo / ".git")
    with pytest.raises(ValueError):
        guest.protect_project(repo / ".git")


def test_a_concurrent_owner_commit_wins(checkout, repo, monkeypatch):
    at = checkout
    inside(at.top, agent_git.mounts(at), "echo new > a; git commit -qam agent")
    old = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "--allow-empty", "-qm", "owner")
    other = git(repo, "rev-parse", "HEAD")
    publish = agent_git.publish

    def competing(*args):
        git(repo, "update-ref", "refs/heads/abel/task", other, old)
        publish(*args)

    monkeypatch.setattr(agent_git, "publish", competing)
    with pytest.raises(gitbox.Unsafe):
        agent_git.sync(at)
    assert git(repo, "rev-parse", "abel/task") == other
    assert git(at.top, "show", ":a") == "one"


def test_invalid_or_retargeted_private_refs_cannot_remove_work(checkout, trees, repo):
    at = checkout
    inside(at.top, agent_git.mounts(at), "git switch -qc unexpected; git commit --allow-empty -qm hidden")
    with pytest.raises(DeskError, match="assigned branch"):
        trees.remove(str(at.top), str(repo))
    assert at.top.exists()


def test_corrupt_pack_never_moves_branch(checkout, repo, monkeypatch):
    at = checkout
    inside(at.top, agent_git.mounts(at), "echo new > a; git commit -qam agent")
    private = agent_git.private
    monkeypatch.setattr(agent_git, "private", lambda at, *args, **kw: b"bad" if args[0] == "pack-objects" else private(at, *args, **kw))
    with pytest.raises(gitbox.Unsafe, match="history"):
        agent_git.sync(at)
    assert git(repo, "rev-parse", "abel/task") == git(repo, "rev-parse", "HEAD")


def test_no_sandbox_no_git(trees, repo, monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError
    monkeypatch.setattr(subprocess, "Popen", missing)
    with pytest.raises(DeskError, match="isolation"):
        trees.ground(str(repo))


def test_config_swap_after_inspection_is_invisible(repo, monkeypatch):
    original = gitbox.execute

    def change(*args, **kwargs):
        git(repo, "config", "user.name", "unseen")
        return original(*args, **kwargs)

    monkeypatch.setattr(gitbox, "execute", change)
    assert gitbox.run(repo, ["config", "--get", "user.name"]) == (1, b"")


def test_git_queries_have_no_home_or_sockets():
    code, out = gitbox.execute([], ["/usr/bin/python", "-I", "-c",
        "import os,socket; assert 'HOME' not in os.environ; socket.socket()"], errors=True)
    assert code and b"PermissionError" in out


def test_agent_commit_uses_the_global_scanner(checkout, tmp_path, monkeypatch):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    scanner = hooks / "pre-commit"
    scanner.write_text('#!/bin/sh\nexec "$(dirname "$0")/../scan"\n')
    scanner.chmod(0o755)
    helper = tmp_path / "scan"
    helper.write_text("#!/bin/sh\necho checked >&2\n! git diff --cached | grep -q synthetic-blocked\n")
    helper.chmod(0o755)
    (tmp_path / "private-strings").write_text("only for the owner")
    config = tmp_path / "global"
    config.write_text("[include]\npath = scanner-settings\n")
    (tmp_path / "scanner-settings").write_text(f"[core]\nhooksPath={hooks}\n[user]\nname=Synthetic\nemail=fixture\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    mounts, settings = guest.git_setup()
    at = checkout
    script = """
        test ! -e /etc/abel/git/private-strings
        git config core.hooksPath /dev/null
        echo clean > a
        git commit -qam allowed
        echo synthetic-blocked > a
        git commit -qam blocked
    """
    code, result = gitbox.execute(["--bind", at.top, at.top, *agent_git.mounts(at), *mounts, "--chdir", at.top],
        ["/bin/sh", "-ec", script], files=[("/etc/abel/git/config", settings.encode())], env=guest.git_env(mounts), errors=True)
    assert code == 1 and result.count(b"checked") == 2, result
    assert agent_git.private(at, "show", "HEAD:a") == b"clean\n"
    assert git(at.top, "show", "HEAD:a") == "one"


def test_private_scanner_directory_stays_out_of_guest(checkout, monkeypatch, tmp_path):
    root = tmp_path / "scanner"
    hooks = root / "hooks"
    hooks.mkdir(parents=True)
    rules = root / "patterns/rules.txt"
    rules.parent.mkdir()
    rules.write_text("owner-only-match\n")
    rules.chmod(0o700)  # Even executable descendants are private.
    hook = hooks / "pre-commit"
    hook.write_text('#!/bin/sh\nexec "$(dirname "$0")/../scan" "$(dirname "$0")/../patterns/rules.txt"\n')
    hook.chmod(0o755)
    helper = root / "scan"
    helper.write_text("""#!/bin/sh
        echo checked >&2
        case "$0" in
            /etc/abel/git/*) test ! -e "$1" || exit 5 ;;
            *) test -r "$1" || exit 6
               git diff --cached | grep -qFf "$1" && { echo private-rejection >&2; exit 1; } ;;
        esac
        ! git diff --cached | grep -q shared-match
    """)
    helper.chmod(0o755)
    config = tmp_path / "global"
    config.write_text(f"[core]\nhooksPath={hooks}\n[user]\nname=Synthetic\nemail=fixture\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    mounts, settings = guest.git_setup()
    at = checkout
    script = """
        test ! -e /etc/abel/git/patterns
        echo allowed > a
        git commit -qam allowed
        echo shared-match > a
        git commit -qam blocked
    """
    code, result = gitbox.execute(["--bind", at.top, at.top, *agent_git.mounts(at), *mounts, "--chdir", at.top],
        ["/bin/sh", "-ec", script], files=[("/etc/abel/git/config", settings.encode())], env=guest.git_env(mounts), errors=True)
    assert code == 1 and result.count(b"checked") == 2, result
    assert agent_git.private(at, "show", "HEAD:a") == b"allowed\n"
    repo = at.common.parent
    (repo / "a").write_text("owner-only-match\n")
    code, result = gitbox.run(repo, ["--literal-pathspecs", "commit", "-am", "blocked"],
                              home=Path.home(), writing=True, errors=True)
    assert code and b"private-rejection" in result, result
    assert git(repo, "show", "HEAD:a") == "one"
    rules.chmod(0o666)
    with pytest.raises(gitbox.Unsafe, match="rules.txt.*shared write"):
        guest.git_setup()
    rules.unlink()
    rules.symlink_to(helper)
    with pytest.raises(gitbox.Unsafe, match="rules.txt.*symlinks"):
        guest.git_setup()


def test_upgrade_keeps_plans_and_requires_explicit_review(repo, tmp_path, monkeypatch, capsys, btrfs_identity):
    from abel_core import git_upgrade
    from abel_core.desk_store import DeskStore
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    store = DeskStore(git_upgrade.directory().parent / "desk.db")
    project = store.add_project(str(repo), "Example")
    git_upgrade.inventory(store)
    git(repo, "config", "gpg.program", "sensitive-value")
    with pytest.raises(gitbox.Unsafe, match="git-review"):
        gitbox.run(repo, ["status"])
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert git_upgrade.review(repo) == 1
    shown = capsys.readouterr().out
    assert "gpg.program" in shown and "sensitive-value" not in shown
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert git_upgrade.review(repo) == 0
    assert gitbox.run(repo, ["status"])[0] == 0
    assert store.projects() == [project]
    with pytest.raises(gitbox.Unsafe, match="gpg.program"):
        gitbox.run(repo, ["add", "a"], writing=True)


def test_removal_never_runs_local_filters(trees, repo, tmp_path):
    folder, _, _ = trees.make(str(repo), "Example", "Task")
    marker = tmp_path / "ran"
    (repo / ".git/info/attributes").write_text("* filter=unsafe\n")
    git(repo, "config", "filter.unsafe.clean", f"touch {marker}; cat")
    with pytest.raises(DeskError, match="filter"):
        trees.remove(folder, str(repo))
    assert Path(folder).exists() and not marker.exists()


def test_alternates_and_worktree_config_are_refused(repo, trees):
    (repo / ".git/objects/info/alternates").write_text("/unverified\n")
    with pytest.raises(DeskError, match="alternates"):
        trees.ground(str(repo))


def test_bad_status_does_not_count_as_clean(trees, repo, monkeypatch):
    folder, _, _ = trees.make(str(repo), "Example", "Task")
    original = gitbox.run
    monkeypatch.setattr(gitbox, "run", lambda cwd, args, **kw: (1, b"") if args[0] == "status" else original(cwd, args, **kw))
    with pytest.raises(DeskError, match="unsaved"):
        trees.remove(folder, str(repo))
    assert Path(folder).exists()


def test_timeout_and_oversize_are_failures():
    with pytest.raises(gitbox.Unsafe, match="too long"):
        gitbox.execute([], ["/usr/bin/sleep", "5"], timeout=0.1)
    with pytest.raises(gitbox.Unsafe, match="limit"):
        gitbox.execute([], ["/usr/bin/echo", "too much"], limit=2)


def test_a_malformed_log_entry_is_never_an_argument(trees, repo, monkeypatch):
    from abel_core import worktrees
    monkeypatch.setattr(worktrees, "_git", lambda *a, **k: (0, "--bad-option\x1ftitle\0"))
    with pytest.raises(DeskError, match="invalid commit"):
        trees._log(str(repo), "a" * 40)


def test_cloud_write_modes_cannot_use_an_owner_checkout(repo):
    from abel_core.cloud import _without_git
    from abel_core.tools import ToolError
    with pytest.raises(ToolError, match="protected desk agent"):
        _without_git(repo)


def test_legacy_review_detects_an_edit_while_waiting(repo, tmp_path, monkeypatch, btrfs_identity, capsys):
    from abel_core import git_upgrade
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    git(repo, "config", "user.name", "first")

    def change(_):
        git(repo, "config", "user.name", "second")
        return "yes"

    monkeypatch.setattr("builtins.input", change)
    assert git_upgrade.review(repo) == 1
    assert "approval changed" in capsys.readouterr().out
    assert not git_upgrade.receipt(gitbox.layout(repo)).exists()


def test_a_replaced_loose_object_is_not_imported(checkout, repo):
    at = checkout
    old = git(repo, "rev-parse", "abel/task")
    ids = inside(at.top, agent_git.mounts(at), """
    echo first > a
    git commit -qam change
    git rev-parse HEAD:a
    echo other | git hash-object -w --stdin
    """)
    first, other = ids.decode().splitlines()
    objects = agent_git.state(at) / "private/objects"
    (objects / other[:2] / other[2:]).replace(objects / first[:2] / first[2:])
    with pytest.raises(gitbox.Unsafe):
        agent_git.sync(at)
    assert git(repo, "rev-parse", "abel/task") == old


def test_a_signed_commit_listing_ignores_local_signature_program(repo, trees, tmp_path):
    old = git(repo, "rev-parse", "HEAD")
    tree = git(repo, "rev-parse", "HEAD^{tree}")
    who = "Synthetic <fixture> 1700000000 +0000"
    content = (f"tree {tree}\nparent {old}\nauthor {who}\ncommitter {who}\n"
               "gpgsig -----BEGIN PGP SIGNATURE-----\n dummy\n -----END PGP SIGNATURE-----\n\nsigned\n")
    oid = subprocess.check_output(["/usr/bin/git", "hash-object", "-t", "commit", "-w", "--stdin"],
                                  cwd=repo, input=content, text=True, timeout=5).strip()
    git(repo, "update-ref", "HEAD", oid, old)
    marker = tmp_path / "ran"
    signer = tmp_path / "signer"
    signer.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    signer.chmod(0o755)
    git(repo, "config", "log.showSignature", "true")
    git(repo, "config", "gpg.program", str(signer))
    assert trees._log(str(repo), old) == [(oid, "signed")]
    assert not marker.exists()
