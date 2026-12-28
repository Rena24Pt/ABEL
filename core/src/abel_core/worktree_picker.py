"""On-demand linked checkouts for one project. A Git listing is only a set of hints."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from abel_core import agent_git, git_state, git_trust, gitbox
from abel_core.desk_store import DeskError

LIMIT = 64
CHANGED = "The checkout or its branch changed. Refresh the worktrees and choose again."


@dataclass(frozen=True)
class Selection:
    project: int
    agent: str
    source: gitbox.Layout
    checkout: gitbox.Layout
    identity: str
    folder: Path
    branch: str
    commit: str
    origin: str


def problem(exc: Exception) -> DeskError:
    if isinstance(exc, DeskError):
        return exc
    if isinstance(exc, gitbox.Unsafe):
        return DeskError("git", str(exc))
    return DeskError("git", "Cannot verify this checkout. Check its Git links, private state and isolation.")


ERRORS = (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError)


def linked(source: gitbox.Layout) -> list[tuple[str, str, bool]]:
    """Only this exact read-only Git operation. Keep paths byte-exact, including spaces."""
    code, data = gitbox.run(source.top, ["worktree", "list", "--porcelain", "-z"], limit=1 << 20)
    if code or not data.endswith(b"\0\0"):
        raise DeskError("git", "Git could not list this project's worktrees.")
    records = data[:-2].split(b"\0\0")
    if records[0].split(b"\0", 1)[0] != b"worktree " + os.fsencode(source.common.parent):
        raise DeskError("git", "Git could not identify the main checkout.")
    result = []
    for record in records[1:]:
        name, *fields = record.split(b"\0")
        if not name.startswith(b"worktree /"):
            raise DeskError("git", "Invalid worktree listing.")
        values = {}
        for field in fields:
            key, _, value = field.partition(b" ")
            values[key] = value
        name = os.fsdecode(name[9:])
        branch = os.fsdecode(values.get(b"branch", b"").removeprefix(b"refs/heads/"))
        result.append((name, branch, b"detached" in values))
    return result


def destination(source: gitbox.Layout, project_folder: Path, base: Path, name: str) -> tuple[gitbox.Layout, Path]:
    top = Path(name)
    if top.parent != base or str(top) != name or top.name in (".", "..", ".git"):
        raise DeskError("bad_folder", "Outside ABEL’s managed worktrees. Private Git recovery needs a direct child of that folder.")
    if not top.is_dir():
        raise DeskError("bad_folder", "The linked checkout is missing or inaccessible.")
    folder = top / project_folder.relative_to(source.top)
    if not folder.is_dir() or folder.resolve(strict=True) != folder or not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
        raise DeskError("bad_folder", "The project folder here is unavailable, read-only or redirected.")
    at = gitbox.layout(folder)
    if not at or at.top != top or at.common != source.common or at.own == at.common or at == source:
        raise DeskError("bad_folder", "This is not a separate linked checkout of the selected project.")
    if source.own != source.common and gitbox.layout(source.common.parent) != gitbox.Layout(source.common.parent, source.common, source.common):
        raise DeskError("bad_folder", "Cannot verify the original repository.")
    if (base.parent / "agent-git").is_symlink():
        raise DeskError("bad_folder", "Private Git storage is redirected. Check the ABEL state folder.")
    return at, folder


def inspect(at: gitbox.Layout, folder: Path, branch: str, *, status: bool = False,
            expected_commit: str | None = None) -> tuple[str, bool | None]:
    """Caller holds the same checkout lease as the guest and git-sync. Never initialize or sync here."""
    if not branch:
        raise DeskError("no_branch", "Detached or missing HEAD. Check out an assigned branch first.")
    ref = "refs/heads/" + branch
    if not agent_git.assigned(ref):
        raise DeskError("other_branch", "Private Git requires an assigned abel/… or abel-… branch.")
    gitbox.require_full(at)
    if git_trust.read(Path.home(), folder).signing:
        raise gitbox.Unsafe("Global commit.gpgSign requires a trusted signing environment.")
    if git_state.exists(git_state.state(at)):
        agent_git.require_current(at, expected_commit=expected_commit)
    if not status:
        tip = agent_git.owner(at, "rev-parse", "--verify", "HEAD^{commit}")
        if gitbox.regular(at.own / "HEAD", 4096).rstrip(b"\n") != ("ref: " + ref).encode():
            raise DeskError("old_card", CHANGED)
        return tip, None
    code, data = gitbox.run(at.top, ["status", "--porcelain=v2", "--branch", "--no-renames",
                                     "--untracked-files=normal", "--ignore-submodules=dirty", "-z"])
    fields = data.split(b"\0")
    if code or len(fields) < 3 or fields[1] != b"# branch.head " + branch.encode():
        raise DeskError("git", "Cannot verify the branch and working files.")
    tip = fields[0].removeprefix(b"# branch.oid ").decode()
    if not gitbox.OID.fullmatch(tip):
        raise DeskError("no_commit", "The branch needs a starting commit.")
    return tip, any(field and not field.startswith(b"# ") for field in fields[2:])
