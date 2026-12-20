"""Private agent metadata and one-way import of a pinned tip. No agent file is
copied into the owner's Git directory, including the index and loose refs."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from abel_core import gitbox as box


def state(at):
    # A recreated checkout at the same path must never inherit an old agent.
    stamp = (at.own / "commondir").stat()
    return at.top.parent.parent / "agent-git" / f"{at.top.name}-{stamp.st_ino}-{stamp.st_mtime_ns}"


def owner(at, *args, **kwargs):
    code, out = box.run(at.top, args, **kwargs)
    if code:
        raise box.Unsafe(f"Git could not complete {args[0]}. The private work is retained.")
    return out.strip().decode()


def private(at, *args, initialize=False, inspect=False, **kwargs):
    # Only the object store is shared. An agent may have rewritten *anything*
    # in /private, including commondir. Never mount owner metadata or a home here.
    options = ["--bind" if initialize else "--ro-bind", state(at) / "private", "/private",
               "--ro-bind", at.common / "objects", "/opt/abel/objects"]
    if inspect:
        options += ["--ro-bind", at.top, at.top, "--chdir", at.top]
        kwargs["env"] = {"GIT_WORK_TREE": str(at.top)}
    code, out = box.execute(options, [box.GIT, "--git-dir=/private", "-c", "core.hooksPath=/dev/null",
                                    "-c", "core.fsmonitor=false", *args], **kwargs)
    if code:
        raise box.Unsafe("Cannot verify the agent's Git data. Keep the worktree and its private metadata.")
    return out


def prepare(folder, repo, expected=""):
    at = box.layout(folder)
    if not at or at.own == at.common or at.common != Path(repo) / ".git":
        raise box.Unsafe("Cannot identify the agent worktree.")
    branch = owner(at, "symbolic-ref", "HEAD")
    if not re.fullmatch(r"refs/heads/abel[/-]" + box.NAME, branch) or (expected and branch != "refs/heads/" + expected):
        raise box.Unsafe("Only the assigned ABEL branch can receive agent commits.")
    root = state(at)
    if root.exists():
        require_current(at)
        return at
    tip = owner(at, "rev-parse", "--verify", "HEAD^{commit}")
    if not box.OID.fullmatch(tip):
        raise box.Unsafe("Invalid starting commit.")
    root.mkdir(mode=0o700, parents=True)
    git = root / "private"
    (git / "objects/info").mkdir(parents=True)
    (git / "refs/heads").mkdir(parents=True)
    (git / "objects/info/alternates").write_text("/opt/abel/objects\n")
    (git / "config").write_text("[core]\nrepositoryformatversion = 0\nbare = false\n")
    (git / "HEAD").write_text(f"ref: {branch}\n")
    # Git validates the ref name and creates any intermediate directories.
    private(at, "update-ref", branch, tip, initialize=True)
    private(at, "read-tree", tip, initialize=True)
    _save(root / "record", [str(at.own), branch, tip])
    return at


def mounts(at):
    # The worktree link is pinned too. Inside the namespace its absolute
    # destination is the private directory, never the owner's worktree entry.
    return ["--ro-bind", str(at.top / ".git"), str(at.top / ".git"),
            "--bind", str(state(at) / "private"), str(at.own),
            "--ro-bind", str(at.common / "objects"), "/opt/abel/objects", "--dir", "/opt/abel/own-branch"]


MAX_PACK = 128 << 20
_CHANGED = "The assigned branch or checkout changed. Keep both copies and inspect the work."
_INDEX = "The linked index changed. Preserve staged work and inspect both copies before retrying."
_RETRY = "End the agent and run abel git-sync with the worktree folder from a trusted terminal."


def _flush(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _save(path, value):
    pending = path.with_name(path.name + "-" + secrets.token_hex(8))
    with pending.open("x") as file:
        json.dump(value, file)
        file.flush()
        os.fsync(file.fileno())
    pending.replace(path)
    _flush(path.parent)


def _index(path):
    """Match the exact index, including staged-only state and extensions."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise box.Unsafe(_INDEX)
        digest = hashlib.file_digest(file, "sha256").hexdigest()
        return f"{info.st_dev}:{info.st_ino}:{digest}"


@dataclass
class Publication:
    own: str
    branch: str
    old: str
    tip: str
    original: str
    pack: str
    digest: str
    candidate: str = ""
    replacement: str = ""
    advanced: bool = False


def _journal(at):
    path = state(at) / "publishing"
    if not os.path.lexists(path):
        return None
    try:
        job = Publication(**json.loads(box.regular(path)))
        if (job.own != str(at.own) or not re.fullmatch(r"refs/heads/abel[/-]" + box.NAME, job.branch)
                or not box.OID.fullmatch(job.old) or not box.OID.fullmatch(job.tip)
                or not re.fullmatch(r"incoming-[a-f0-9]{16}/objects/pack/pack-[a-f0-9]{40}\.pack", job.pack)
                or job.candidate and not re.fullmatch(r"abel-index-[a-f0-9]{16}", job.candidate)):
            raise ValueError
        return job
    except (TypeError, ValueError):
        raise box.Unsafe("Invalid Git publication journal. Keep the worktree and private state for inspection.") from None


def _record(at):
    own, branch, old = json.loads(box.regular(state(at) / "record"))
    if (own != str(at.own) or not re.fullmatch(r"refs/heads/abel[/-]" + box.NAME, branch)
            or not box.OID.fullmatch(old) or owner(at, "symbolic-ref", "HEAD") != branch):
        raise box.Unsafe(_CHANGED)
    return branch, old


def _current(at, branch):
    if box.layout(at.top) != at or owner(at, "symbolic-ref", "HEAD") != branch:
        raise box.Unsafe(_CHANGED)
    return owner(at, "rev-parse", "--verify", "HEAD")


def _tip(at, branch):
    if private(at, "symbolic-ref", "HEAD") != (branch + "\n").encode():
        raise box.Unsafe(_CHANGED)
    tip = private(at, "rev-parse", "--verify", branch + "^{commit}").decode().removesuffix("\n")
    if not box.OID.fullmatch(tip):
        raise box.Unsafe("Malformed agent commit.")
    return tip


def plan(at):
    """Read-only. A recovery always finishes the saved tip, never a later one."""
    branch, recorded = _record(at)
    job = _journal(at)
    current = _current(at, branch)
    if job:
        if (branch != job.branch or recorded not in (job.old, job.tip) or current not in (job.old, job.tip)
                or (job.advanced or recorded == job.tip) and current != job.tip):
            raise box.Unsafe(_CHANGED)
        return branch, job.old, job.tip, True
    if current != recorded:
        raise box.Unsafe(_CHANGED)
    return branch, recorded, _tip(at, branch), False


def require_current(at, *, removing=False):
    branch, old, tip, recovering = plan(at)
    if recovering or old != tip:
        raise box.Unsafe("There is pending agent work. " + _RETRY)
    if removing:
        if private(at, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--name-only", "-z", tip, "--"):
            raise box.Unsafe("The private index has staged changes. Preserve them before removing this worktree.")
        if private(at, "for-each-ref", "--format=%(refname)") != (branch + "\n").encode():
            raise box.Unsafe("Other private refs exist. Preserve that history before removing this worktree.")


def _verify(at, old, tip):
    pack = private(at, "pack-objects", "--stdout", "--revs", "--no-reuse-object", "--no-reuse-delta",
                   data=f"{tip}\n^{old}\n".encode(), timeout=60, limit=MAX_PACK)
    root = state(at)
    incoming = root / ("incoming-" + secrets.token_hex(8))
    incoming.mkdir(mode=0o700)
    options = ["--bind", incoming, "/check", "--ro-bind", at.common / "objects", "/objects"]
    env = {"GIT_OBJECT_DIRECTORY": "/check/objects", "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/objects"}
    for args, content in ((["init", "--bare", "-q", "/check"], b""),
                          (["index-pack", "--stdin", "--strict"], pack),
                          (["merge-base", "--is-ancestor", old, tip], b"")):
        if box.execute(options, [box.GIT, "--git-dir=/check", *args], env=env, data=content, timeout=60)[0]:
            raise box.Unsafe("Invalid or divergent agent history. No branch was moved.")
    saved, = (incoming / "objects/pack").glob("pack-*.pack")
    with saved.open("rb") as file:
        os.fsync(file.fileno())
    for directory in (saved.parent, saved.parent.parent, incoming):
        _flush(directory)
    return str(saved.relative_to(root)), hashlib.sha256(pack).hexdigest()


def sync(at, *, expected=None):
    """Called on guest return or after explicit confirmation. Never by inspection."""
    root = state(at)
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        action = plan(at)
        if expected is not None and action != expected:
            raise box.Unsafe("The pending Git work changed. Review it again.")
        branch, old, tip, recovering = action
        if recovering:
            if expected is None:
                raise box.Unsafe("An earlier publication was interrupted. " + _RETRY)
            job = _journal(at)
        else:
            if tip == old:
                return
            original = _index(at.own / "index")
            _unstaged(at, old)
            name, digest = _verify(at, old, tip)
            job = Publication(str(at.own), branch, old, tip, original, name, digest)
            # Durable intent precedes even the first write to the owner object store.
            _save(root / "publishing", asdict(job))
        publish(at, job)


def _unstaged(at, old):
    if box.run(at.top, ["diff", "--cached", "--quiet", "--no-ext-diff", "--no-textconv", old, "--"])[0]:
        raise box.Unsafe(_INDEX)


def _candidate(at, job):
    # The random file stays in the worktree entry until completion. Its hard
    # link proves whose index.lock survived an abrupt process exit.
    if job.candidate:
        path = at.own / job.candidate
        if _index(path) != job.replacement:
            raise box.Unsafe(_INDEX)
        return path
    if _current(at, job.branch) != job.old or _index(at.own / "index") != job.original:
        raise box.Unsafe("The owner branch or index changed before publication.")
    with (state(at) / job.pack).open("rb") as file:
        pack = file.read(MAX_PACK + 1)
    if len(pack) > MAX_PACK or hashlib.sha256(pack).hexdigest() != job.digest:
        raise box.Unsafe("The verified pack changed. Keep the journal and both histories.")
    owner(at, "index-pack", "--stdin", "--strict", writing=True, data=pack, timeout=60)
    path = at.own / ("abel-index-" + secrets.token_hex(8))
    owner(at, "read-tree", job.tip, writing=True, index=path)
    with path.open("rb") as file:
        os.fsync(file.fileno())
    _flush(at.own)
    job.candidate, job.replacement = path.name, _index(path)
    _save(state(at) / "publishing", asdict(job))
    return path


def _install(at, job, candidate):
    index, lock = at.own / "index", at.own / "index.lock"
    if _index(index) == job.replacement:
        return  # already installed, never touch a subsequent Git writer's lock
    identity = candidate.lstat()
    try:
        os.link(candidate, lock)
    except FileExistsError:
        if not box.owns(lock, identity):
            raise box.Unsafe("Another Git operation owns index.lock. Wait for it to finish and retry.") from None
    installed = False
    try:
        if _index(index) != job.original or _index(lock) != job.replacement:
            raise box.Unsafe(_INDEX)
        _unstaged(at, job.old)
        current = _current(at, job.branch)
        if current == job.old and not job.advanced:
            owner(at, "update-ref", "--no-deref", job.branch, job.tip, job.old, writing=True)
            job.advanced = True
            _save(state(at) / "publishing", asdict(job))
        elif current != job.tip:
            raise box.Unsafe(_CHANGED)
        if _current(at, job.branch) != job.tip or _index(index) != job.original or _index(lock) != job.replacement:
            raise box.Unsafe("Checkout or index changed during publication. Preserve both copies.")
        lock.replace(index)
        installed = True
        _flush(at.own)
    finally:
        if not installed and box.owns(lock, identity):
            lock.unlink()


def publish(at, job):
    root = state(at)
    candidate = _candidate(at, job)
    _install(at, job, candidate)
    if _current(at, job.branch) != job.tip or _index(at.own / "index") != job.replacement:
        raise box.Unsafe("Owner state changed. The publication journal was retained.")
    branch, recorded = _record(at)
    if branch != job.branch or recorded not in (job.old, job.tip):
        raise box.Unsafe(_CHANGED)
    if recorded != job.tip:
        _save(root / "record", [job.own, job.branch, job.tip])
    (root / "publishing").unlink()
    _flush(root)
    if box.owns(candidate, (at.own / "index").lstat()):
        candidate.unlink()


def command(folder):
    """Owner-initiated retry, restricted to this user's managed worktrees."""
    from abel_core.audit import default_audit_path

    try:
        at = box.layout(Path(folder))
        base = default_audit_path().parent / "worktrees"
        if not at or at.own == at.common or at.top.parent != base or not state(at).is_dir():
            raise box.Unsafe("Choose an ABEL worktree with private Git state.")
        action = plan(at)
        branch, old, tip, recovering = action
        if old == tip and not recovering:
            print("No pending commits on the assigned branch.")
            return 0
        print(f"Worktree {str(at.top)!r}\nRepository {str(at.common.parent)!r}\nBranch {branch}\nFrom {old}\nTo   {tip}")
        verb = "Finish interrupted publication" if recovering else "Import verified commits"
        print("This updates the assigned branch and linked index. It leaves project files and private staging alone.")
        if input(f"{verb}? Type yes to continue. ") != "yes":
            return 1
        if box.layout(Path(folder)) != at:
            raise box.Unsafe(_CHANGED)
        sync(at, expected=action)
        print(f"Synchronization complete through {tip}. Later commits need a separate synchronization.")
        return 0
    except box.Unsafe as exc:
        print(f"Git synchronization stopped. {exc}")
    except (EOFError, OSError, ValueError, TypeError, subprocess.SubprocessError):
        print("Cannot synchronize. Check Git locks, the worktree and its private state. Keep both copies.")
    return 1
