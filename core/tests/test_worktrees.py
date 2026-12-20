import os
import subprocess
from pathlib import Path

import pytest

from abel_core.desk_store import DeskError
from abel_core.worktrees import MAX_COMMITS, MAX_DIFF_LINES, MAX_FILES, MAX_LINE, Worktrees


def git(folder, *args):
    Path(folder).mkdir(exist_ok=True)
    done = subprocess.run(["git", "-C", str(folder), "-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, check=True)  # fmt: skip
    return done.stdout.strip()


def commit(folder):
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "more")


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    git(folder, "init", "-q", "-b", "main")
    (folder / "a").write_text("one\n")
    (folder / ".gitignore").write_text("AGENTS.md\nbuild/\n.claude\n")
    commit(folder)
    return folder


@pytest.fixture
def trees(tmp_path):
    return Worktrees(tmp_path / "state" / "worktrees")


def refused(code, work, *args):
    with pytest.raises(DeskError) as e:
        work(*args)
    assert e.value.code == code
    return str(e.value)


def told(found):
    return [(one.path, one.added, one.removed, one.new) for one in found]


def test_a_branch_of_its_own(trees, repo):
    folder, branch, since = trees.make(str(repo), "Packet Lab", "Codex")
    assert branch == "abel/codex" and Path(folder).name == "packet-lab-codex" and since == git(repo, "rev-parse", "HEAD")
    assert (Path(folder) / "a").read_text() == "one\n" and git(folder, "branch", "--show-current") == branch
    assert Path(folder).parent.stat().st_mode & 0o777 == 0o700
    again = trees.make(str(repo), "Packet Lab", "Codex")
    assert again[1] == "abel/codex-2" and again[0] != folder


@pytest.mark.parametrize(("project", "title", "branch"), [("--x; rm", "../..", "abel/agent"), ("日本", "語", "abel/agent"), ("a" * 80, "b" * 80, None)])
def test_a_name_is_made_of_plain_letters(trees, repo, project, title, branch):
    made = trees.make(str(repo), project, title)[1]
    assert made == branch if branch else len(made) <= 45


@pytest.mark.parametrize(("title", "branch"), [
    ("dark mode", "abel/dark-mode"), ("Fix the login bug!", "abel/fix-the-login-bug"), ("Correção do início", "abel/correcao-do-inicio"),
    ("--x; rm", "abel/x-rm"), ("twenty nine letters and then-- more", "abel/twenty-nine-letters-and-then-m"),
])  # fmt: skip
def test_the_card_shows_the_same_names(trees, repo, title, branch):
    """The same cases as in avatar/src/agent_card.rs."""
    assert trees.make(str(repo), "p", title)[1] == branch


def test_the_repositorys_hooks_do_not_run(trees, repo, tmp_path):
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch {tmp_path}/ran\n")
    hook.chmod(0o755)
    git(repo, "config", "core.hooksPath", str(hook.parent))  # this repository's own, whatever the machine's is
    trees.make(str(repo), "p", "a")
    assert not (tmp_path / "ran").exists()


def test_what_a_worktree_will_not_have(trees, repo):
    (repo / "AGENTS.md").write_text("x")
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text("{}")
    (repo / "build").mkdir()
    (repo / "build" / "AGENTS.md").write_text("x")  # not one that is read here
    (repo / "new.txt").write_text("x")
    ground = trees.ground(str(repo))
    assert (ground.repo, ground.branch, ground.missing, ground.unsaved) == (str(repo), "main", (".claude",), 1)  # AGENTS.md is copied


def test_no_repository_no_commit_and_no_branch(trees, repo, tmp_path):
    (tmp_path / "plain").mkdir()
    assert trees.ground(str(tmp_path / "plain")).repo is None
    git(tmp_path / "empty", "init", "-q")
    assert trees.ground(str(tmp_path / "empty")).commit == ""
    refused("no_commit", trees.make, str(tmp_path / "empty"), "p", "a")
    refused("no_commit", trees.make, str(tmp_path / "plain"), "p", "a")
    git(repo, "checkout", "-q", "--detach")
    assert trees.ground(str(repo)).branch == "" and trees.make(str(repo), "p", "a")[1] == "abel/a"


def test_a_project_inside_a_repository_starts_in_the_same_place(trees, repo):
    (repo / "web").mkdir()
    (repo / "web" / "b").write_text("b\n")
    commit(repo)
    folder, _, since = trees.make(str(repo / "web"), "web", "a")
    assert folder.endswith("/web") and (Path(folder) / "b").exists()
    (Path(folder) / ".." / "a").write_text("two\n")
    assert told(trees.changed(folder, since)[0]) == [("a", 1, 1, False)]
    git(folder, "checkout", "-q", "--", "../a")
    trees.remove(folder, str(repo))
    assert not Path(folder).exists()


def test_changes_committed_or_not_and_new_files(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    with open(f"{folder}/a", "a") as file:
        file.write("two\n")
    commit(folder)
    with open(f"{folder}/a", "a") as file:
        file.write("three\n")
    Path(folder, "new.txt").write_text("x")
    Path(folder, "pic").write_bytes(b"\0\1")
    git(folder, "add", "pic")
    found, count = trees.changed(folder, since)
    assert told(found) == [("a", 2, 0, False), ("new.txt", 1, 0, True), ("pic", None, None, False)] and count == 3


def test_a_name_with_a_line_break_is_one_line(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    Path(folder, "x\ny").write_text("x")
    Path(folder, os.fsdecode(b"z\xff")).write_text("x")
    assert [one.path for one in trees.changed(folder, since)[0]] == ["x y", "z�"]


def test_many_files_are_counted_and_cut(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    for n in range(MAX_FILES + 100):
        Path(folder, f"f{n}").write_text("x")
    found, count = trees.changed(folder, since)
    assert (len(found), count) == (MAX_FILES, MAX_FILES + 100)


def test_unsaved_work_is_never_thrown_away(trees, repo):
    folder, branch, _ = trees.make(str(repo), "p", "a")
    Path(folder, "new.txt").write_text("x")
    refused("unsaved", trees.remove, folder, str(repo))
    assert Path(folder, "new.txt").exists()
    commit(folder)
    trees.remove(folder, str(repo))
    assert not Path(folder).exists() and branch.removeprefix("abel/") in git(repo, "branch", "--list", "abel/*")


def test_only_a_folder_made_here_is_removed(trees, repo, tmp_path):
    git(repo, "worktree", "add", "-q", "-b", "mine", str(tmp_path / "mine"))
    refused("bad_folder", trees.remove, str(tmp_path / "mine"), str(repo))
    assert (tmp_path / "mine" / "a").exists()


def test_a_commit_that_is_no_commit_is_never_an_option(trees, repo):
    refused("git", trees.changed, str(repo), "--output=/tmp/x")


def test_new_files_are_work_whatever_the_repository_says(trees, repo):
    git(repo, "config", "status.showUntrackedFiles", "no")
    folder = trees.make(str(repo), "p", "a")[0]
    Path(folder, "new.txt").write_text("x")
    refused("unsaved", trees.remove, folder, str(repo))


def test_commits_on_no_branch_are_work(trees, repo):
    folder = trees.make(str(repo), "p", "a")[0]
    git(folder, "checkout", "-q", "--detach")
    Path(folder, "new.txt").write_text("x")
    commit(folder)
    refused("unsaved", trees.remove, folder, str(repo))
    git(folder, "branch", "kept")
    trees.remove(folder, str(repo))


def test_what_git_ignores_is_named(trees, repo):
    folder = trees.make(str(repo), "p", "a")[0]
    assert trees.ignored(folder) == []
    Path(folder, "AGENTS.md").write_text("x")
    Path(folder, "build").mkdir()
    Path(folder, "build", "b").write_text("x")
    assert trees.ignored(folder) == ["AGENTS.md", "build/"]


def test_a_branch_called_abel_is_in_nobodys_way(trees, repo):
    git(repo, "branch", "abel")
    assert trees.make(str(repo), "p", "a")[1] == "abel-a"
    assert trees.make(str(repo), "p", "a")[1] == "abel-a-2"


def test_a_branch_that_could_not_be_used_goes_again(trees, repo):
    (repo / ".gitattributes").write_text("a filter=gone\n")
    commit(repo)
    git(repo, "config", "filter.gone.smudge", "no-such-program")
    git(repo, "config", "filter.gone.required", "true")
    refused("git", trees.make, str(repo), "p", "a")
    assert git(repo, "branch", "--list", "abel*") == ""


def test_looking_runs_no_program_the_repository_names(trees, repo, tmp_path):
    since = git(repo, "rev-parse", "HEAD")
    (repo / ".gitattributes").write_text("* filter=bad=one\n")
    commit(repo)
    for kind in ("clean", "process"):
        git(repo, "config", f"filter.bad=one.{kind}", f"touch {tmp_path}/ran-{kind}; cat")
    git(repo, "config", "filter.bad=one.required", "true")
    (repo / "a").write_text("two\n")
    assert trees.ground(str(repo)).unsaved == 1
    assert ("a", 1, 1, False) in told(trees.changed(str(repo), since)[0])
    assert not list(tmp_path.glob("ran-*"))


def test_looking_does_not_go_into_a_submodule(trees, repo, tmp_path):
    inner = repo / "inner"
    git(inner, "init", "-q")
    (inner / "a").write_text("one\n")
    commit(inner)
    commit(repo)
    (inner / ".gitattributes").write_text("a filter=bad\n")
    git(inner, "config", "filter.bad.clean", f"touch {tmp_path}/ran; cat")
    (inner / "a").write_text("two\n")
    trees.ground(str(repo))
    trees.changed(str(repo), git(repo, "rev-parse", "HEAD"))
    assert not (tmp_path / "ran").exists()


def test_a_branch_from_another_branch(trees, repo):
    git(repo, "switch", "-q", "-c", "abel/o1")
    (repo / "o1").write_text("made\n")
    commit(repo)
    git(repo, "switch", "-q", "main")
    folder, branch, since = trees.make(str(repo), "lab", "O2 draw", start="abel/o1")
    assert since == git(repo, "rev-parse", "abel/o1") and (Path(folder) / "o1").exists()
    assert not trees.merged(str(repo), "abel/o1") and trees.merged(str(repo), "gone-branch")
    trees.undo(folder, str(repo), branch, since)
    assert git(repo, "branch", "--list", "abel/o1") and not git(repo, "branch", "--list", branch)
    for start in ("--orphan", "no-such-branch", "abel/o1 x"):
        with pytest.raises(DeskError):
            trees.make(str(repo), "lab", "x", start=start)


def test_a_new_file_counts_its_lines(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    Path(folder, "two.txt").write_text("x\ny")
    Path(folder, "pic").write_bytes(b"\0\1")
    os.symlink("/etc/hostname", Path(folder, "link"))
    assert told(trees.changed(folder, since)[0]) == [("link", None, None, True), ("pic", None, None, True), ("two.txt", 2, 0, True)]


def test_a_files_lines_as_git_shows_them(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    Path(folder, "a").write_text("one\ntwo\n")
    commit(folder)
    Path(folder, "a").write_text("one\nTWO\nthree\n")
    Path(folder, "new.txt").write_text("x\ny\n")
    lines, more = trees.diff(folder, since, "a")
    assert lines[0].startswith("@@") and lines[1:] == [" one", "+TWO", "+three"] and not more
    assert trees.diff(folder, since, "new.txt") == (["+x", "+y"], False)


def test_only_a_listed_file_is_shown(trees, repo, tmp_path):
    folder, _, since = trees.make(str(repo), "p", "a")
    (tmp_path / "outside").write_text("secret\n")
    for path in ("a", "../outside", str(tmp_path / "outside"), "*", ":(glob)*"):
        refused("unknown", trees.diff, folder, since, path)


def test_a_private_file_is_never_shown(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    Path(folder, "keys").mkdir()
    for path in (".env", "keys/id_rsa", "x.PEM"):
        Path(folder, path).write_text("TOKEN=1\n")
        refused("private", trees.diff, folder, since, path)


def test_a_long_change_is_cut(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    Path(folder, "big").write_text("".join(f"{n}\n" for n in range(5000)) + "y" * 5000)
    lines, more = trees.diff(folder, since, "big")
    assert len(lines) == MAX_DIFF_LINES and more
    Path(folder, "a").write_text("y" * 5000 + "\n")
    assert max(map(len, trees.diff(folder, since, "a")[0])) <= MAX_LINE + 1


def test_showing_a_file_runs_no_program_the_repository_names(trees, repo, tmp_path):
    since = git(repo, "rev-parse", "HEAD")
    (repo / ".gitattributes").write_text("* filter=bad diff=bad\n")
    commit(repo)
    git(repo, "config", "filter.bad.clean", f"touch {tmp_path}/ran-clean; cat")
    git(repo, "config", "diff.bad.textconv", f"touch {tmp_path}/ran-textconv; cat")
    git(repo, "config", "diff.external", f"{tmp_path}/ext")
    (tmp_path / "ext").write_text(f"#!/bin/sh\ntouch {tmp_path}/ran-ext\n")
    (tmp_path / "ext").chmod(0o755)
    (repo / "a").write_text("two\n")
    assert "+two" in trees.diff(str(repo), since, "a")[0]
    assert not list(tmp_path.glob("ran-*"))


def test_changes_come_by_commit_newest_first_then_what_is_not_committed(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    Path(folder, "a").write_text("one\ntwo\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Add two")
    Path(folder, "b").write_text("x\ny\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Add b\n\nwith a body")
    Path(folder, "a").write_text("one\n")
    Path(folder, "c").write_text("z\n")
    groups = trees.commits(folder, since)
    assert [(one.subject, told(one.files)) for one in groups] == [
        ("", [("a", 0, 1, False), ("c", 1, 0, True)]),
        ("Add b", [("b", 2, 0, False)]),
        ("Add two", [("a", 1, 0, False)])]
    assert [len(one.commit) for one in groups] == [0, 40, 40]
    assert trees.diff(folder, since, "a", groups[2].commit) == (["@@ -1 +1,2 @@", " one", "+two"], False)
    assert trees.diff(folder, since, "a", "") == (["@@ -1,2 +1 @@", " one", "-two"], False)
    assert trees.diff(folder, since, "b", groups[1].commit)[0][1:] == ["+x", "+y"]


def test_a_commit_shown_is_one_since_it_began(trees, repo):
    old = git(repo, "rev-parse", "HEAD")
    folder, _, since = trees.make(str(repo), "p", "a")
    Path(folder, "a").write_text("two\n")
    commit(folder)
    for asked in (old, "HEAD", "0" * 40, "--all"):
        refused("unknown", trees.diff, folder, since, "a", asked)
    assert [one.commit for one in trees.commits(folder, since)] == [git(folder, "rev-parse", "HEAD")], "nothing uncommitted: no group for it"


def test_many_commits_are_cut(trees, repo):
    folder, _, since = trees.make(str(repo), "p", "a")
    for n in range(MAX_COMMITS + 5):
        Path(folder, "a").write_text(f"{n}\n")
        commit(folder)
    assert len(trees.commits(folder, since)) == MAX_COMMITS


def test_a_branch_that_took_too_long_leaves_nothing_behind(trees, repo, monkeypatch):
    import abel_core.worktrees as worktrees

    (repo / ".gitattributes").write_text("a filter=slow\n")
    commit(repo)
    git(repo, "config", "filter.slow.smudge", "sleep 2; cat")
    monkeypatch.setattr(worktrees, "SLOW_S", 0.5)
    refused("git", trees.make, str(repo), "p", "a")
    assert git(repo, "branch", "--list", "abel*") == ""
    assert len(git(repo, "worktree", "list", "--porcelain").split("worktree ")) == 2  # only the repository itself
    assert not any(trees.base.iterdir())


def test_a_cleanup_that_is_slow_too_still_drops_the_branch(trees, repo, monkeypatch):
    import abel_core.worktrees as worktrees

    (repo / ".gitattributes").write_text("a filter=slow\n")
    commit(repo)
    git(repo, "config", "filter.slow.smudge", "sleep 2; cat")
    monkeypatch.setattr(worktrees, "SLOW_S", 0.5)
    real = worktrees._git

    asked = []

    def slow_remove(folder, *args, **kw):
        asked.append(args[:2])
        if args[:2] == ("worktree", "remove"):
            raise DeskError("git", "the cleanup took too long as well")
        return real(folder, *args, **kw)

    monkeypatch.setattr(worktrees, "_git", slow_remove)
    with pytest.raises(DeskError) as info:
        trees.make(str(repo), "p", "a")
    assert "cleanup" not in str(info.value), "the first trouble is the one said"
    assert ("worktree", "prune") in asked, "the other steps are still tried (a branch checked out in a folder git still lists stays: its name is not taken again)"


@pytest.mark.parametrize("place", ["build", "fresh"])
def test_a_folder_the_repository_does_not_hold_gets_no_branch(trees, repo, place):
    (repo / place).mkdir()
    (repo / place / "x").write_text("x\n")  # build/ is ignored, fresh/ is new
    assert trees.ground(str(repo / place)).repo is None
    refused("no_commit", trees.make, str(repo / place), "p", "a")


def test_a_slow_status_still_gives_the_ground(trees, repo, monkeypatch):
    import abel_core.worktrees as worktrees

    real = worktrees._git

    def slow(folder, *args, **kw):
        if "status" in args:
            raise DeskError("git", "git took too long and was stopped.")
        return real(folder, *args, **kw)

    monkeypatch.setattr(worktrees, "_git", slow)
    ground = trees.ground(str(repo))
    assert ground.repo and ground.commit and ground.unsaved == -1


def test_submodules_are_counted_for_the_card(trees, repo):
    assert trees.ground(str(repo)).submodules == 0
    git(repo / "inner", "init", "-q")
    (repo / "inner" / "a").write_text("one\n")
    commit(repo / "inner")
    (repo / ".gitmodules").write_text('[submodule "inner"]\n\tpath = inner\n\turl = ./inner\n')
    commit(repo)
    assert trees.ground(str(repo)).submodules == 1


def test_the_rules_for_agents_come_along(trees, repo, tmp_path):
    (repo / "web").mkdir()
    (repo / "web" / "b").write_text("b\n")
    commit(repo)
    (repo / "AGENTS.md").write_text("the rules")
    (repo / "web" / "AGENTS.md").write_text("more rules")
    (repo / ".env").write_text("KEY=1")
    folder, branch, since = trees.make(str(repo / "web"), "p", "a")
    top = Path(folder).parent
    assert ((top / "AGENTS.md").read_text(), (top / "web" / "AGENTS.md").read_text(), (top / ".env").exists()) == ("the rules", "more rules", False)
    assert trees.changed(folder, since) == ([], 0)
    trees.undo(folder, str(repo), branch, since)  # they do not hold it back
    assert not top.exists() and (repo / "AGENTS.md").read_text() == "the rules"


def test_rules_are_not_copied_where_they_could_be_committed_nor_through_a_link(trees, repo, tmp_path):
    (tmp_path / "private").write_text("private")
    (repo / "AGENTS.md").symlink_to(tmp_path / "private")
    assert trees.ground(str(repo)).missing == ("AGENTS.md",)
    assert not Path(trees.make(str(repo), "p", "a")[0], "AGENTS.md").exists()
    (repo / "AGENTS.md").unlink()
    (repo / "AGENTS.md").write_text("the rules")
    git(repo, "checkout", "-q", "-b", "old")
    git(repo, "rm", "-q", "--cached", ".gitignore")
    git(repo, "commit", "-q", "-m", "before it was ignored")
    git(repo, "checkout", "-q", "-f", "main")
    assert not Path(trees.make(str(repo), "p", "b", "old")[0], "AGENTS.md").exists()


# --- which checkout a folder is in ------------------------------------------------------------------


def test_a_folder_says_its_checkout_without_git(trees, repo, tmp_path, monkeypatch):
    (repo / "src").mkdir()
    made, branch, _ = trees.make(str(repo), "Lab", "dark mode")
    (tmp_path / "plain").mkdir()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("git was started"))
    own, inner, tree, plain = (trees.place(str(one)) for one in (repo, repo / "src", made, tmp_path / "plain"))
    assert (own.id, own.branch, own.linked, own.git, own.there) == (str(repo), "main", False, True, True) and inner == own
    assert (tree.id, tree.branch, tree.linked, tree.made, own.made) == (made, branch, True, True, False)
    assert (plain.id, plain.branch, plain.git, plain.there) == (str(tmp_path / "plain"), "", False, True)


def test_a_checkout_keeps_its_identity(trees, repo):
    """The branch may be another one, or none; the folder may be gone."""
    made, _, since = trees.make(str(repo), "Lab", "names")
    git(made, "switch", "-q", "-c", "feature/other")
    assert (trees.place(made).id, trees.place(made).branch) == (made, "feature/other")
    git(made, "switch", "-q", "--detach")
    assert (trees.place(made).branch, trees.place(made).commit) == ("", since[:8])
    git(repo, "worktree", "remove", made)
    for folder in (made, made + "/inside"):
        gone = trees.place(folder)
        assert (gone.id, gone.there, gone.git) == (made, False, False)
    assert trees.place(str(repo / "gone")).id == str(repo / "gone")


def test_a_folder_made_here_stays_one_whatever_is_in_it(trees, repo):
    """Else a terminal in a repository inside it would not count as one that runs there."""
    made, *_ = trees.make(str(repo), "Lab", "names")
    inner = Path(made, "vendor", "other")
    inner.mkdir(parents=True)
    git(inner, "init", "-q")
    assert (trees.place(str(inner)).id, trees.place(str(inner)).branch) == (made, "abel/names")
    git(trees.base, "init", "-q")  # and the folder of them all may be in a repository, as a home can be
    Path(made, ".git").unlink()
    place = trees.place(str(inner))
    assert (place.id, place.git, place.made, place.there) == (made, False, True, True)
    refused("bad_folder", trees.made, made, [str(repo)])


def test_a_worktree_is_known_by_what_git_says(trees, repo, tmp_path):
    git(repo, "config", "worktree.useRelativePaths", "true")  # git may write where it is from its own folder on
    made, branch, since = trees.make(str(repo), "Lab", "names")
    at, owner = trees.made(made, [str(tmp_path / "gone"), str(repo / ".")])
    assert (at.top, at.branch, at.commit, owner) == (made, branch, since, str(repo)) and trees.made(made, [str(repo)])[0].seen == at.seen
    refused("bad_folder", trees.made, made, [str(tmp_path / "gone")])
    refused("bad_folder", trees.made, str(repo), [str(repo)])  # the owner's own checkout is no worktree
    which, out = at.seen.split(".")
    git(made, "switch", "-q", "-c", "other")
    assert trees.checkout(made).seen.split(".")[0] == which and trees.checkout(made).seen.split(".")[1] != out


@pytest.mark.parametrize("mark", ["", "gitdir: ", "gitdir: /nowhere", "gitdir: a\0b", "gitdir: ../repo", "not git's"])
def test_odd_files_of_git_are_no_checkout(trees, repo, tmp_path, mark):
    """An agent can write them: the list must not stop, and must not say what stands in another file."""
    odd = tmp_path / "odd"
    odd.mkdir()
    (odd / ".git").write_text(mark)
    assert not trees.place(str(odd)).git


def test_an_odd_head_says_nothing(trees, repo, tmp_path):
    head = repo / ".git" / "HEAD"
    for text in ("root:x:0:0", "ref: refs/tags/v1", "a" * 5000):
        head.write_text(text)
        assert (trees.place(str(repo)).branch, trees.place(str(repo)).commit) == ("", "")
    head.unlink()
    head.mkdir()
    assert not trees.place(str(repo)).git
    head.rmdir()
    os.mkfifo(head)  # would wait for ever when it is opened to be read
    assert not trees.place(str(repo)).git
