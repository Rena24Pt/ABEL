"""An agent's own branch and folder (a git worktree), and what it changed there.

A worktree is not a sandbox: it keeps an agent's changes apart from the owner's, nothing more. None is
ever removed by itself, and never by force: git refuses while there is work in it that is not committed.
A repository's hooks do not run for what is done here: nobody asked for them.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import os
import re
import shutil
import stat
import subprocess
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from abel_core.desk_store import DeskError
from abel_core.pages import clean
from abel_core.permissions import DEFAULT_DENY_NAMES
from abel_core import agent_git, gitbox, git_state

MAX_FILES = 300
MAX_COMMITS = 30  # the newest, each with its files
MAX_DIFF_LINES, MAX_LINE = 3000, 400  # what one file's change shows: lines, and characters a line
MAX_NEW_BYTES = 2_000_000  # a new file larger than this is not read
INSTRUCTIONS = ("AGENTS.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md", ".claude", ".codex", ".env")
CARRIED = ("AGENTS.md", "CLAUDE.md")  # of these, copied into a new worktree: how to work here. Never settings or secrets
QUICK_S, SLOW_S = 10.0, 60.0  # slow: every file of the repository is written
_COMMIT = gitbox.OID
_BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}")  # never an option, never a range


@dataclass(frozen=True)
class Ground:
    """What a folder offers an agent."""

    repo: str | None  # its top folder; None: not a repository
    branch: str  # what a new branch starts from; "" when none is checked out
    commit: str  # "" without a commit: no worktree can be made
    missing: tuple[str, ...]  # instruction files git ignores here: a worktree will not have them
    unsaved: int  # changes that are not committed: a worktree starts without them; -1 when git was too slow to count
    submodules: int = 0  # in the commit it starts from: their folders are empty in a worktree until updated there
    under: str = "abel/"  # what an agent's branch begins with


@dataclass(frozen=True)
class Changed:
    path: str
    added: int | None  # lines; None when it is not text, or new
    removed: int | None
    new: bool  # git does not know it yet


@dataclass(frozen=True)
class Commit:
    commit: str  # "" for what is not committed yet
    subject: str
    files: list[Changed]
    count: int  # files in all; ``files`` holds at most MAX_FILES


@dataclass(frozen=True)
class Place:
    """The checkout a folder is in."""

    id: str  # its top folder: a branch may change there, and two may show the same name
    branch: str  # "" when none is checked out, or that is not known
    commit: str  # the commit's first characters, when no branch is checked out
    git: bool
    linked: bool  # a worktree beside the repository's main checkout
    there: bool
    made: bool = False  # in the protected worktree area, regardless of provenance


@dataclass(frozen=True)
class Checkout:
    """What git itself says of a folder just now. Asked before an agent is started, where ``Place`` is for the list."""

    top: str
    common: str  # git's folder of the whole repository: the same for each of its worktrees
    own: str  # git's folder of this checkout alone
    branch: str  # "" when none is checked out
    commit: str
    seen: str  # changes when this is another checkout than it was, or another branch is out; a commit does not change it


def _git(folder: str, *args: str, wait: float = QUICK_S) -> tuple[int, str]:
    try:
        code, out = gitbox.run(folder, args, writing=args[0] in ("worktree", "update-ref"), timeout=wait)
        return code, out.decode("utf-8", "replace")
    except gitbox.Moved as exc:
        raise DeskError("bad_folder", str(exc)) from None
    except gitbox.Unsafe as exc:
        raise DeskError("git", str(exc)) from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise DeskError("git", "Cannot establish Git isolation. Check the repository and bubblewrap.") from None


def _ask(folder: str, *args: str) -> str:
    code, out = _git(folder, *args)
    return out.removesuffix("\n") if code == 0 else ""


def _ignores(folder: str, path: str) -> bool:
    return _git(folder, "check-ignore", "-q", "--", path)[0] == 0


def _numstat(read, top: str, *between: str) -> list[Changed]:
    code, lines = read(top, "diff", "--numstat", "--no-renames", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty", "-z", *between, "--")
    if code:
        raise DeskError("git", "git could not say what changed there.")
    found = []
    for line in filter(None, lines.split("\0")):
        fields = line.split("\t", 2)
        if len(fields) != 3 or not fields[2] or not all(re.fullmatch(r"[0-9]{1,16}|-", n) for n in fields[:2]):
            raise DeskError("git", "Malformed file counts from Git.")
        added, removed, path = fields
        found.append(Changed(clean(path), int(added) if added.isdigit() else None, int(removed) if removed.isdigit() else None, False))
    return found


def _untracked(read, top: str) -> list[Changed]:
    code, names = read(top, "ls-files", "-o", "--exclude-standard", "-z")
    if code:
        raise DeskError("git", "Git could not list new files.")
    new = sorted(path for path in names.split("\0") if path)
    found = []
    for n, path in enumerate(new):
        lines = _new_lines(top, path) if n < MAX_FILES else None
        found.append(Changed(clean(path), None if lines is None else len(lines), None if lines is None else 0, True))
    return found


def _new_lines(top: str, path: str) -> list[str] | None:
    """A new file's lines; None when it is a link, not text or too large. A link is never followed."""
    parts = path.split("/")
    if any(part in ("", ".", "..", ".git") for part in parts):
        return None
    try:
        # Pin every parent too. A directory can turn into a symlink after ls-files.
        with contextlib.ExitStack() as stack:
            parent = os.open(top, os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, parent)
            for part in parts[:-1]:
                parent = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                stack.callback(os.close, parent)
            handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except OSError:
        return None
    with os.fdopen(handle, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            return None
        data = file.read(MAX_NEW_BYTES + 1)
    if len(data) > MAX_NEW_BYTES or b"\0" in data[:8000]:
        return None
    return data.decode("utf-8", "replace").replace("\r\n", "\n").splitlines()


def _first_line(path: str) -> str:
    """Of one of git's own small files; "" when it is not one. An agent can write them, so nothing there is believed: the
    callers take only what reads as a branch or a commit."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except (OSError, ValueError):  # ValueError: a path with a NUL in it
        return ""
    try:
        return os.read(handle, 4096).decode("utf-8", "replace").split("\n", 1)[0] if stat.S_ISREG(os.fstat(handle).st_mode) else ""
    except OSError:
        return ""
    finally:
        os.close(handle)


def _head(top: str) -> tuple[str, bool] | None:
    """What HEAD says in the checkout whose top folder this is, and whether it is a linked one. None: it is no checkout."""
    mark = os.path.join(top, ".git")
    if os.path.isdir(mark):
        line, linked = _first_line(os.path.join(mark, "HEAD")), False
    else:
        line = _first_line(mark)
        if not line.startswith("gitdir: "):
            return None
        folder = os.path.join(top, line.removeprefix("gitdir: "))
        line, linked = _first_line(os.path.join(folder, "HEAD")), "/worktrees/" in folder  # else a submodule
    return (line, linked) if line else None


def _slug(text: str, limit: int) -> str:
    """The avatar's card shows the name before there is one: ``slug`` in agent_card.rs does the same."""
    text = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text))  # "correção" is "correcao", not "corre-o"
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-")


class Worktrees:
    def __init__(self, base: Path) -> None:
        self.base = Path(base).resolve()
        self._created = {}

    def _private(self, folder):
        if Path(folder).parent == self.base:
            at = gitbox.layout(Path(folder))
            if at and at.top == Path(folder) and at.own != at.common and agent_git.state(at).exists():
                return at
        return None

    def _read(self, top, *args):
        """Files looks at private commits without making them owner commits."""
        try:
            if at := self._private(top):
                data = agent_git.private(at, *args, inspect=True)
                if data and args[0] == "ls-files" and "-o" in args:
                    # Keep owner ignore patterns out of the private Git process.
                    code, ignored = gitbox.run(top, ["check-ignore", "--no-index", "-z", "--stdin"], data=data)
                    if code not in (0, 1):
                        raise DeskError("git", "Cannot verify the owner ignore rules.")
                    hidden = set(ignored.split(b"\0"))
                    data = b"".join(name + b"\0" for name in data.split(b"\0") if name and name not in hidden)
                return 0, data.decode("utf-8", "replace")
            return _git(top, *args)
        except gitbox.Unsafe as exc:
            raise DeskError("git", str(exc)) from None
        except (OSError, ValueError, subprocess.SubprocessError):
            raise DeskError("git", "Cannot read the private Git history. Keep both copies.") from None

    def ground(self, folder: str) -> Ground:
        repo = _ask(folder, "rev-parse", "--show-toplevel")
        if not repo or (os.path.realpath(folder) != os.path.realpath(repo) and not _ask(folder, "ls-files", "-z", "--", ".")):
            return Ground(None, "", "", (), 0)  # a folder the repository holds nothing of (ignored, or new): a branch would lack it
        ignored = _ask(repo, "ls-files", "-oi", "--exclude-standard", "--directory", "-z").split("\0")
        places = {"", os.path.relpath(os.path.realpath(folder), os.path.realpath(repo)).removeprefix(".")}
        names = {os.path.basename(path.rstrip("/")) for path in ignored if os.path.dirname(path.rstrip("/")) in places}
        try:
            unsaved = _ask(repo, "status", "--porcelain", "--no-renames", "--ignore-submodules=dirty", "-z").count("\0")
        except DeskError:
            unsaved = -1  # git took too long: not known, and the card still comes
        # read from the commit, as a worktree gets it; `config --blob` runs nothing the file could name
        carried = {os.path.basename(path) for path in self._carried(folder, repo)}
        submodules = len(_ask(repo, "config", "--blob", "HEAD:.gitmodules", "--get-regexp", r"^submodule\..*\.path$").splitlines())
        # git cannot have both a branch "abel" and one "abel/x"
        under = "abel/" if _git(repo, "show-ref", "--verify", "--quiet", "refs/heads/abel")[0] else "abel-"
        return Ground(repo, _ask(repo, "branch", "--show-current"), self.commit(repo), tuple(name for name in INSTRUCTIONS if name in names - carried), unsaved, submodules, under)

    def place(self, folder: str) -> Place:
        """The checkout this folder is in, for the list. Asked at every look at the desk, so it is read from git's files and
        no git is started. A folder that is gone keeps the place it had, where it was made here."""
        real, base = os.path.realpath(folder), os.path.realpath(self.base)
        inside = os.path.relpath(real, base).split(os.sep)[0]
        made = inside not in ("..", ".")  # then it is that folder whatever is in it, also when git knows nothing of it any more
        top = os.path.join(base, inside) if made else real
        if not os.path.isdir(real):
            return Place(top, "", "", False, False, False, made)
        while (found := _head(top)) is None:
            if made:
                return Place(top, "", "", False, False, True, True)
            if (above := os.path.dirname(top)) == top:
                return Place(real, "", "", False, False, True)
            top = above
        head, linked = found
        branch = head.removeprefix("ref: refs/heads/") if head.startswith("ref: refs/heads/") else ""
        if branch == ".invalid":  # a repository that keeps its refs in a table: only git reads that
            with contextlib.suppress(DeskError):
                branch = _ask(top, "branch", "--show-current")
        return Place(top, clean(branch, 120), head[:8] if _COMMIT.fullmatch(head) else "", True, linked, True, made)

    def checkout(self, folder: str) -> Checkout | None:
        """None: git knows no checkout there."""
        told = _ask(folder, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir").split("\n") if os.path.isdir(folder) else []
        if len(told) != 3:
            return None
        top, own, common = (os.path.realpath(one) for one in told)
        branch, commit = _ask(top, "branch", "--show-current"), self.commit(top)
        try:  # git writes this file once, when it makes a worktree: one made again in the same place has another
            born = os.stat(os.path.join(own, "commondir") if own != common else common)
        except OSError:
            return None
        which = [top, own, common, str(born.st_ino), str(born.st_mtime_ns) if own != common else ""]
        marks = ("\0".join(which), f"on {branch}" if branch else f"at {commit}")
        return Checkout(top, common, own, branch, commit, ".".join(hashlib.sha256(one.encode("utf-8", "surrogateescape")).hexdigest()[:16] for one in marks))

    def made(self, top: str, known: Sequence[str]) -> tuple[Checkout, str]:
        """The worktree in this folder, and the checkout of the owner's that it belongs to. Refused when it is not, or no
        longer, the one that was made here. ``known``: where that checkout may be, the likeliest first; the first that is one counts."""
        if not os.path.isdir(top):
            raise DeskError("bad_folder", "That folder is not there any more: it was moved or removed.")
        at = self.checkout(top)
        if at is None or at.top != os.path.realpath(top) or at.own == at.common:
            raise DeskError("bad_folder", "git does not know that folder as a worktree any more.")
        mine = next(((one, found) for one in known if (found := self.checkout(one)) is not None), None)
        if mine is None:
            raise DeskError("bad_folder", "The repository that worktree was made from is not where it was.")
        if mine[1].common != at.common:
            raise DeskError("bad_folder", "That folder holds a worktree of another repository now.")
        if os.path.realpath(os.path.join(at.own, _first_line(os.path.join(at.own, "gitdir")))) != os.path.join(at.top, ".git"):
            raise DeskError("bad_folder", "git has that worktree in another folder: it was moved here by hand, and is not the one that was made here.")
        return at, mine[1].top

    def _carried(self, folder: str, repo: str) -> list[str]:
        """The rules for agents that git ignores here, at the repository's top and in the project's own folder. A link is left out."""
        inside = os.path.relpath(os.path.realpath(folder), os.path.realpath(repo))
        paths = [os.path.normpath(os.path.join(sub, name)) for sub in dict.fromkeys((".", inside)) for name in CARRIED]
        return [path for path in paths if os.path.isfile(full := os.path.join(repo, path)) and not os.path.islink(full) and _ignores(repo, path)]

    def _carry(self, folder: str, repo: str, place: Path) -> dict:
        """Copy them. Only where the new branch ignores them too: else a private file could be committed with the work."""
        copied = {}
        for path in self._carried(folder, repo):
            target = place / path
            if target.parent.resolve() == place.resolve() / Path(path).parent and _ignores(str(place), path):
                with contextlib.suppress(OSError), open(os.path.join(repo, path), "rb") as source, open(target, "xb") as copy:
                    shutil.copyfileobj(source, copy)
                    copy.flush()
                    copied[path] = os.fstat(copy.fileno()).st_ctime_ns
        return copied

    def commit(self, folder: str) -> str:
        """What is checked out there; "" when nothing is."""
        return _ask(folder, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")

    def make(self, folder: str, project: str, title: str, start: str = "", at: str = "") -> tuple[str, str, str]:
        """A new branch in a folder of its own: where to work in it, the branch, and the commit it began at. ``start``: a
        branch of this repository to begin from; "" is ``at``, a commit the owner was shown, or what is checked out."""
        ground = self.ground(folder)
        if not ground.repo or not ground.commit:
            raise DeskError("no_commit", "A branch of its own needs a git repository with at least one commit.")
        if start:
            commit = _ask(ground.repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{start}^{{commit}}") if _BRANCH.fullmatch(start) else ""
            if not commit:
                raise DeskError("git", f"There is no branch {start[:60]} to begin from.")
            ground = replace(ground, commit=commit)
        elif at:
            ground = replace(ground, commit=at)
        self.base.mkdir(parents=True, exist_ok=True, mode=0o700)
        under = ground.under
        stem, of = _slug(title, 30) or "agent", _slug(project, 20)
        for n in range(1, 100):
            name = stem if n == 1 else f"{stem}-{n}"
            place = self.base / "-".join(filter(None, (of, name)))  # the folders of every project stand together: these name theirs
            if not place.exists() and _git(ground.repo, "show-ref", "--verify", "--quiet", f"refs/heads/{under}{name}")[0]:
                break
        else:
            raise DeskError("git", "There are too many branches of that name already.")
        branch = under + name
        if not _COMMIT.fullmatch(ground.commit):
            raise DeskError("git", "Invalid starting commit.")
        code, _ = _git(ground.repo, "worktree", "add", "-q", "-b", branch, str(place), ground.commit, wait=SLOW_S)
        if code:
            raise DeskError("git", "Git could not make the branch and its folder. Check for an incomplete worktree.")
        copied = self._carry(folder, ground.repo, place)
        made = self.checkout(str(place))
        if made and made.branch == branch and made.commit == ground.commit:
            try:
                layout = gitbox.layout(place)
                if not layout or layout.top != place or layout.own == layout.common or str(layout.own) != made.own:
                    raise ValueError
                agent_git.origin(layout, record="created")
            except (OSError, ValueError):
                raise DeskError("git", "Cannot record the new worktree's origin. Its folder and branch were kept.") from None
            self._created[str(place)] = (made, copied)
        inside = place / os.path.relpath(os.path.realpath(folder), os.path.realpath(ground.repo))
        if inside.is_dir() and inside.resolve() != inside:
            raise DeskError("bad_folder", "The project path on that branch contains a symbolic link.")
        return str(inside if inside.is_dir() else place), branch, ground.commit

    def merged(self, folder: str, branch: str) -> bool:
        """Is all of that branch in what the folder has checked out? A branch that is gone counts as merged."""
        repo = _ask(folder, "rev-parse", "--show-toplevel")
        if not repo or not _BRANCH.fullmatch(branch) or not _ask(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
            return True
        return _git(repo, "merge-base", "--is-ancestor", f"refs/heads/{branch}", "HEAD")[0] == 0

    def check(self, worktree: str) -> str:
        """Its top folder, when it was made here and no work in it would be lost."""
        top = _ask(worktree, "rev-parse", "--show-toplevel") if os.path.isdir(worktree) else ""
        if not top or Path(top).resolve().parent != self.base.resolve():
            raise DeskError("bad_folder", "That is not a folder made for an agent, or it is gone already.")
        try:
            if at := self._private(top):
                agent_git.require_current(at, removing=True)
        except gitbox.Unsafe as exc:
            raise DeskError("git", str(exc)) from None
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            raise DeskError("git", "Cannot verify the private Git history. Keep both copies.") from None
        code, status = _git(top, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=dirty")
        if code:
            raise DeskError("git", "Git could not check for unsaved work.")
        if status:
            raise DeskError("unsaved", "Uncommitted work remains. Preserve it in the protected session or save a reviewed copy before removal.")
        if not _ask(top, "for-each-ref", "--count=1", "--contains", "HEAD", "--format=%(refname)", "refs/heads", "refs/tags", "refs/remotes"):
            raise DeskError("unsaved", "Its last commits are on no branch and would be lost. Give them a branch first.")
        return top

    def remove(self, worktree: str, repo: str) -> None:
        top = self.check(worktree)
        try:
            repo = str(Path(repo).resolve(strict=True))
            at = gitbox.layout(Path(top))
            if not at or at.own == at.common or at.common != Path(repo) / ".git":
                raise DeskError("bad_folder", "This worktree does not belong to the selected repository.")
            with git_state.exclusive(at):
                self.check(top)
                root = git_state.locate(at)
                if _git(repo, "worktree", "remove", top, wait=SLOW_S)[0]:
                    raise DeskError("git", "git did not remove the folder.")
                self._created.pop(top, None)
                if root.is_dir():
                    root.rename(root.with_name(".retired-" + root.name))
        except (ValueError, OSError) as exc:
            raise DeskError("git", str(exc) if isinstance(exc, gitbox.Unsafe) else "Check worktree and private state.") from None

    def holds(self, worktree: str, commit: str) -> bool:
        """Is that commit in what is checked out there?"""
        return bool(_COMMIT.fullmatch(commit)) and _git(worktree, "merge-base", "--is-ancestor", commit, "HEAD")[0] == 0

    def ignored(self, worktree: str) -> list[str]:
        """What git ignores in it, so that it would go without a word: files, and whole folders with a / at the end."""
        top = _ask(worktree, "rev-parse", "--show-toplevel") if os.path.isdir(worktree) else ""
        if not top:
            raise DeskError("git", "Cannot find the worktree.")
        code, found = _git(top, "ls-files", "-oi", "--exclude-standard", "--directory", "-z")
        if code:
            raise DeskError("git", "Cannot check ignored files.")
        return [clean(path) for path in found.split("\0") if path]

    def _drop_branch(self, repo: str, branch: str, since: str) -> None:
        """A branch nothing was added to."""
        if _BRANCH.fullmatch(branch) and _COMMIT.fullmatch(since):
            ref = f"refs/heads/{branch}"
            if _git(repo, "update-ref", "--no-deref", "-d", ref, since)[0]:
                try:
                    gitbox.rollback_packed(Path(repo), ref, since)
                except (ValueError, OSError):
                    raise DeskError("git", "Branch rollback stopped. Inspect the assigned branch and Git locks.") from None

    def undo(self, worktree: str, repo: str, branch: str, since: str) -> None:
        """Take back one that was just made and never used: its branch goes too, if nothing was added to it."""
        now = self.checkout(worktree)
        if not now or now.top not in self._created:
            raise DeskError("git", "Cannot verify the newly created worktree.")
        made, copied = self._created[now.top]
        if now != made or now.branch != branch or now.commit != since:
            raise DeskError("git", "This checkout changed. Keep its branch and review it.")
        try:
            if any(path not in copied or (Path(now.top) / path).lstat().st_ctime_ns != copied[path]
                   for path in self.ignored(now.top)):
                raise DeskError("unsaved", "Ignored files changed after creation. Review them before removing the worktree.")
        except OSError:
            raise DeskError("git", "Cannot check ignored files during rollback.") from None
        self.remove(worktree, repo)
        # A caller's project alias could point elsewhere by now.
        self._drop_branch(str(Path(made.common).parent), branch, since)

    def changed(self, worktree: str, since: str) -> tuple[list[Changed], int]:
        """What is different from the commit it began at, committed or not: at most MAX_FILES, and how many there are."""
        if not _COMMIT.fullmatch(since):
            raise DeskError("git", "It is not known what this agent began with.")
        top = self._top(worktree)
        found = _numstat(self._read, top, since) + _untracked(self._read, top)
        return sorted(found, key=lambda one: one.path)[:MAX_FILES], len(found)

    def commits(self, worktree: str, since: str) -> list[Commit]:
        """What changed since ``since``, one commit at a time: what is not committed yet first (only when there is some), then
        the commits, newest first, at most MAX_COMMITS."""
        top = self._top(worktree)
        groups = []
        now = sorted(_numstat(self._read, top, "HEAD") + _untracked(self._read, top), key=lambda one: one.path)
        if now:
            groups.append(Commit("", "", now[:MAX_FILES], len(now)))
        for commit, subject in self._log(top, since):
            files = sorted(_numstat(self._read, top, f"{commit}^1", commit), key=lambda one: one.path)
            groups.append(Commit(commit, clean(subject), files[:MAX_FILES], len(files)))
        return groups

    def _top(self, worktree: str) -> str:
        top = _ask(worktree, "rev-parse", "--show-toplevel") if os.path.isdir(worktree) else ""
        if not top:
            raise DeskError("git", "git could not say what changed there.")
        return top

    def _log(self, top: str, since: str) -> list[tuple[str, str]]:
        if not _COMMIT.fullmatch(since):
            raise DeskError("git", "It is not known what this agent began with.")
        code, text = self._read(top, "log", "--no-show-signature", "-z", "--format=%H%x1f%s", f"--max-count={MAX_COMMITS}", f"{since}..HEAD", "--")
        if code:
            raise DeskError("git", "git could not list the commits there.")
        result = []
        for entry in text.removesuffix("\0").split("\0") if text else ():
            oid, sep, subject = entry.partition("\x1f")
            if not sep or not _COMMIT.fullmatch(oid):
                raise DeskError("git", "Git returned an invalid commit.")
            result.append((oid, subject))
        return result

    def diff(self, worktree: str, since: str, path: str, commit: str | None = None) -> tuple[list[str], bool]:
        """One file's change, as git shows it without its head ("@@", "+", "-", " " lines), and whether it was cut. ``commit``:
        None for all since ``since``; "" for what is not committed yet; else one of commits()' commits.
        Only a file that is listed there, and never a private one (the denylist's names)."""
        if not _COMMIT.fullmatch(since):
            raise DeskError("git", "It is not known what this agent began with.")
        top = self._top(worktree)
        if commit:
            if commit not in {one for one, _ in self._log(top, since)}:
                raise DeskError("unknown", "That commit is not among what changed there.")
            between, new = [f"{commit}^1", commit], [""]
        else:
            code, names = self._read(top, "ls-files", "-o", "--exclude-standard", "-z")
            if code:
                raise DeskError("git", "Cannot list untracked files.")
            between, new = ["HEAD" if commit == "" else since], names.split("\0")
        code, listed = self._read(top, "diff", "--name-only", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=dirty", "-z", *between, "--")
        if code:
            raise DeskError("git", "git could not say what changed there.")
        if not path or (path not in listed.split("\0") and path not in new):
            raise DeskError("unknown", "That file is not among what changed there.")
        if any(fnmatch.fnmatchcase(part.casefold(), pattern) for part in path.split("/") for pattern in DEFAULT_DENY_NAMES):
            raise DeskError("private", "Not shown: a private file (keys, passwords, .env and the like).")
        if path in new:
            lines = _new_lines(top, path)
            if lines is None:
                raise DeskError("not_text", "Not shown: it is not text, or too large.")
            shown = ["+" + line for line in lines]
        else:
            code, text = self._read(top, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames", "--ignore-submodules=dirty", *between, "--",
                              f":(literal){path}")  # fmt: skip
            if code:
                raise DeskError("git", "git could not show that file's change.")
            body = text.split("\n")
            start = next((n for n, line in enumerate(body) if line.startswith("@@")), len(body))
            if start == len(body):
                raise DeskError("not_text", "Not shown: it is not text.")
            shown = [line for line in body[start:] if line and line[0] in "@+- "]
        return [line[: MAX_LINE + 1] for line in shown[:MAX_DIFF_LINES]], len(shown) > MAX_DIFF_LINES
