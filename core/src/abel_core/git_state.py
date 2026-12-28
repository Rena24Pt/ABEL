"""Locate private Git state without trusting the checkout name alone."""
from __future__ import annotations

import fcntl
import hashlib
import json
import re
from contextlib import contextmanager

from abel_core import gitbox

UNCERTAIN = ("Cannot match this checkout to its private Git state. Keep all copies. "
             "Stop the agent and run abel git-sync WORKTREE to check the association.")


@contextmanager
def exclusive(at):
    """Serialize managed guest lifetimes, explicit recovery and removal."""
    with (at.own / "commondir").open("rb") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise gitbox.Unsafe("Another agent or Git operation is using this worktree. End it before git-sync.") from None
        yield


def exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def expected(at):
    stamp = (at.own / "commondir").stat()
    return at.top.parent.parent / "agent-git" / f"{at.top.name}-{stamp.st_ino}-{stamp.st_mtime_ns}"


def checkout_id(at):
    """Bind provenance to this linked checkout, independent of branch, terminal and mount device."""
    stamp = at.own / "commondir"
    parts = [(str(path), path.lstat().st_ino) for path in (at.top, at.top / ".git", at.common, at.own, stamp)]
    return hashlib.sha256(json.dumps([parts, stamp.lstat().st_mtime_ns]).encode()).hexdigest()


def binding(at, root):
    return [str(at.top), str(at.own), expected(at).name, root.name]


def locate(at, *, review=False):
    want = expected(at)
    marker = at.own / "abel-private"
    matches = []
    if exists(want.parent):
        pattern = re.compile(re.escape(at.top.name) + r"-\d+-\d+")
        matches = [p for p in want.parent.iterdir() if pattern.fullmatch(p.name)]
    if not matches and not exists(marker):
        return want
    if len(matches) != 1 or matches[0].is_symlink() or not matches[0].is_dir():
        raise gitbox.Unsafe("Missing or ambiguous private Git state. Preserve all agent-git folders and restore the matching backup.")
    root = matches[0]
    if exists(marker):
        saved = json.loads(gitbox.regular(marker))
        if not isinstance(saved, list) or len(saved) != 4 or saved[:2] != binding(at, root)[:2] or saved[3] != root.name:
            raise gitbox.Unsafe(UNCERTAIN)
        matched = saved == binding(at, root)
    else:
        # Legacy b53e46a directories had no independent checkout marker.
        matched = want == root and not exists(root / "bound")
    if not matched and not review:
        raise gitbox.Unsafe(UNCERTAIN)
    return root


def active(root):
    pointer = root / "current"
    if not exists(pointer):
        if exists(root) and any(p.name.startswith("generation-") for p in root.iterdir()):
            raise gitbox.Unsafe("The active private generation is uncertain. Restore the matching current pointer from backup.")
        return root
    name = json.loads(gitbox.regular(pointer))
    if name == "initial":
        return root
    if not isinstance(name, str) or not re.fullmatch("generation-[a-f0-9]{32}", name):
        raise gitbox.Unsafe(UNCERTAIN)
    generation = root / name
    if generation.is_symlink() or not generation.is_dir():
        raise gitbox.Unsafe(UNCERTAIN)
    return generation


def state(at):
    return active(locate(at))
