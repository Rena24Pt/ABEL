"""Private agent metadata and one-way import of a pinned tip. No agent file is
copied into the owner's Git directory, including the index and loose refs."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from abel_core import gitbox as box
from abel_core.git_index import equivalent, fingerprint as _index
from abel_core import git_state
from abel_core.git_state import state


def owner(at, *args, **kwargs):
    code, out = box.run(at.top, args, **kwargs)
    if code:
        raise box.Unsafe(f"Git could not complete {args[0]}. The private work is retained.")
    return out.strip().decode()


def private(at, *args, initialize=False, inspect=False, root=None, **kwargs):
    # Only the object store is shared. An agent may have rewritten *anything*
    # in /private, including commondir. Never mount owner metadata or a home here.
    options = ["--bind" if initialize else "--ro-bind", (root or state(at)) / "private", "/private",
               "--ro-bind", at.common / "objects", "/opt/abel/objects"]
    if inspect:
        options += ["--ro-bind", at.top, at.top, "--chdir", at.top]
        kwargs["env"] = {"GIT_WORK_TREE": str(at.top)}
    code, out = box.execute(options, [box.GIT, "--git-dir=/private", "-c", "core.hooksPath=/dev/null",
                                    "-c", "core.fsmonitor=false", *args], **kwargs)
    if code:
        raise box.Unsafe("Cannot verify the agent's Git data. Keep the worktree and its private metadata.")
    return out


def assigned(branch):
    return bool(re.fullmatch(r"refs/heads/abel[/-]" + box.NAME, branch))


def _check_commit(tip, expected_commit):
    if expected_commit is not None and tip != expected_commit:
        raise box.Unsafe("The selected commit changed. Refresh the worktrees and choose again.")


def prepare(folder, repo, expected="", *, expected_commit=None):
    at = box.layout(folder)
    if not at or at.own == at.common or at.common != Path(repo).resolve(strict=True) / ".git":
        raise box.Unsafe("Cannot identify the agent worktree.")
    box.require_full(at)
    branch = owner(at, "symbolic-ref", "HEAD")
    if not assigned(branch) or (expected and branch != "refs/heads/" + expected):
        raise box.Unsafe("Only the assigned ABEL branch can receive agent commits.")
    root = state(at)
    if root.exists():
        require_current(at, expected_commit=expected_commit)
        if not (at.own / "abel-private").exists():
            _bind(at, git_state.locate(at))
        return at
    tip = owner(at, "rev-parse", "--verify", "HEAD^{commit}")
    _check_commit(tip, expected_commit)
    if not box.OID.fullmatch(tip):
        raise box.Unsafe("Invalid starting commit.")
    root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pending = root.parent / (".initializing-" + secrets.token_hex(16))
    _build(at, pending, branch, tip)
    current = _current(at, branch)
    _check_commit(current, expected_commit)
    if current != tip or git_state.expected(at) != root or git_state.exists(root):
        raise box.Unsafe(_CHANGED)
    pending.rename(root)
    _flush(root.parent)
    _bind(at, root)
    return at


def _bind(at, root):
    _save(at.own / "abel-private", git_state.binding(at, root))
    _save(root / "bound", True)


def _build(at, root, branch, tip):
    # Only a complete generation can ever be mounted by a guest.
    root.mkdir(mode=0o700)
    git = root / "private"
    (git / "objects/info").mkdir(parents=True)
    (git / "refs/heads").mkdir(parents=True)
    (git / "objects/info/alternates").write_text("/opt/abel/objects\n")
    (git / "config").write_text("[core]\nrepositoryformatversion = 0\nbare = false\n")
    (git / "HEAD").write_text(f"ref: {branch}\n")
    # Git validates the ref name and creates any intermediate directories.
    private(at, "update-ref", branch, tip, initialize=True, root=root)
    private(at, "read-tree", tip, initialize=True, root=root)
    _save(root / "record", [str(at.own), branch, tip])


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


def origin(at, *, record=None, expected=None):
    """Private provenance, never a permission or a substitute for the publication record."""
    directory = at.top.parent.parent / "worktree-origins"
    if directory.is_symlink():
        raise box.Unsafe("Cannot verify worktree origins.")
    if git_state.exists(directory):
        info = directory.stat()
        if not directory.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise box.Unsafe("Keep worktree origins in a private directory.")
    key = git_state.checkout_id(at)
    if expected and key != expected:
        raise box.Unsafe("The checkout changed before adoption.")
    path = directory / key
    if git_state.exists(path):
        value = json.loads(box.regular(path, 256))
        if value not in ([key, "created"], [key, "adopted"]):
            raise box.Unsafe("Cannot verify this worktree's origin.")
        return value[1]
    if record:
        if not git_state.exists(directory):
            directory.mkdir(mode=0o700, exist_ok=True)
            _flush(directory.parent)
        _save(path, [key, record])
    return record or "unknown"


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
    installing: bool = False


def _journal(at):
    path = state(at) / "publishing"
    if not git_state.exists(path):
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


def _record(at, root=None):
    path = (root or state(at)) / "record"
    if not git_state.exists(path):
        raise box.Unsafe("Incomplete private Git setup. Keep the directory and run abel git-sync WORKTREE.")
    own, branch, old = json.loads(box.regular(path))
    if (own != str(at.own) or not assigned(branch)
            or not box.OID.fullmatch(old) or owner(at, "symbolic-ref", "HEAD") != branch):
        raise box.Unsafe(_CHANGED)
    return branch, old


def _current(at, branch):
    if box.layout(at.top) != at or owner(at, "symbolic-ref", "HEAD") != branch:
        raise box.Unsafe(_CHANGED)
    return owner(at, "rev-parse", "--verify", "HEAD")


def check_start(at, branch, expected_commit):
    """Recheck the picker's starting point after private setup, just before starting the sandbox."""
    _check_commit(_current(at, "refs/heads/" + branch), expected_commit)


def _tip(at, branch):
    if private(at, "symbolic-ref", "HEAD") != (branch + "\n").encode():
        raise box.Unsafe(_CHANGED)
    tip = private(at, "rev-parse", "--verify", branch + "^{commit}").decode().removesuffix("\n")
    if not box.OID.fullmatch(tip):
        raise box.Unsafe("Malformed agent commit.")
    return tip


def plan(at, *, expected_commit=None):
    """Read-only. A recovery always finishes the saved tip, never a later one."""
    branch, recorded = _record(at)
    job = _journal(at)
    current = _current(at, branch)
    _check_commit(current, expected_commit)
    if job:
        if (branch != job.branch or recorded not in (job.old, job.tip) or current not in (job.old, job.tip)
                or (job.advanced or recorded == job.tip) and current != job.tip):
            raise box.Unsafe(_CHANGED)
        return branch, job.old, job.tip, True
    tip = _tip(at, branch)
    if current != recorded:
        if tip != recorded or box.run(at.top, ["merge-base", "--is-ancestor", recorded, current])[0]:
            raise box.Unsafe(_CHANGED + " Both histories need separate review. Do not reset either branch.")
        _clean_private(at, branch, recorded)
        return branch, recorded, current, "owner"
    return branch, recorded, tip, False


def require_current(at, *, removing=False, expected_commit=None):
    branch, old, tip, recovering = plan(at, expected_commit=expected_commit)
    if recovering == "owner":
        if removing:
            return
        raise box.Unsafe("The owner advanced the assigned branch. " + _RETRY)
    if recovering or old != tip:
        raise box.Unsafe("Pending agent commits block another launch or removal. " + _RETRY)
    if removing:
        _clean_private(at, branch, tip)


def _clean_private(at, branch, tip):
    if private(at, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--name-only", "-z", tip, "--"):
        raise box.Unsafe("The private index has staged changes. Preserve them in the protected session before proceeding.")
    if private(at, "for-each-ref", "--format=%(refname)") != (branch + "\n").encode():
        raise box.Unsafe("Other private refs exist. Preserve branches and tags in isolated storage and review them before removal.")


def _follow(at, action):
    branch, _, tip, _ = action
    root = git_state.locate(at)
    token = secrets.token_hex(16)
    pending = root / (".initializing-" + token)
    generation = root / ("generation-" + token)
    _build(at, pending, branch, tip)
    if plan(at) != action:
        raise box.Unsafe(_CHANGED)
    # The former private directory stays intact, including its index and reflogs.
    if not git_state.exists(root / "current"):
        _save(root / "current", "initial")
    pending.rename(generation)
    _save(root / "current", generation.name)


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
            raise box.Unsafe("Invalid or divergent agent history. No branch was moved. Keep both copies. Recover amended work as a new descendant commit in isolation.")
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
        if recovering == "owner":
            if expected is None:
                raise box.Unsafe("The owner advanced the branch. " + _RETRY)
            return _follow(at, action)
        if recovering:
            if expected is None:
                raise box.Unsafe("An earlier publication was interrupted. " + _RETRY)
            job = _journal(at)
        else:
            if tip == old:
                return
            if git_state.exists(at.own / "index.lock"):
                raise box.Unsafe("The linked index.lock is busy. Wait for Git to finish, then retry with abel git-sync.")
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
        if not equivalent(_index(path), job.replacement, exact_bytes=True):
            raise box.Unsafe(_INDEX)
        return path
    if _current(at, job.branch) != job.old or not equivalent(_index(at.own / "index"), job.original):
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
    if _current(at, job.branch) == job.tip and equivalent(_index(index), job.replacement):
        # A stat refresh can replace an installed index. A leftover lock from
        # an empty commit may still belong to this candidate.
        if box.owns(lock, candidate.lstat()):
            lock.unlink()
        return
    identity = candidate.lstat()
    if job.installing:
        # The rename may have completed and a later writer staged the old tree.
        if not box.owns(lock, identity):
            raise box.Unsafe(_INDEX + " The installation lock is missing or belongs to another writer.")
    else:
        try:
            os.link(candidate, lock)
        except FileExistsError:
            if not box.owns(lock, identity):
                raise box.Unsafe("Another Git operation owns index.lock. Wait for it to finish and retry.") from None
    try:
        # Only relax identity *between* attempts. Pin both files while
        # holding Git's lock, including across the branch compare-and-swap.
        before, locked = _index(index), _index(lock)
        if (not equivalent(before, job.original) or not box.owns(lock, identity)
                or not equivalent(locked, job.replacement, exact_bytes=True)):
            raise box.Unsafe(_INDEX)
        _unstaged(at, job.old)
        current = _current(at, job.branch)
        if _index(index) != before or _index(lock) != locked:
            raise box.Unsafe(_INDEX)
        if current == job.old and not job.advanced:
            owner(at, "update-ref", "--no-deref", job.branch, job.tip, job.old, writing=True)
            job.advanced = True
            _save(state(at) / "publishing", asdict(job))
        elif current != job.tip:
            raise box.Unsafe(_CHANGED)
        if _current(at, job.branch) != job.tip or _index(index) != before or _index(lock) != locked:
            raise box.Unsafe("Checkout or index changed during publication. Preserve both copies.")
        # Persist the hard link before the checkpoint. From here on only
        # rename consumes it, even if saving the journal fails after replace.
        _flush(at.own)
        job.installing = True
        _save(state(at) / "publishing", asdict(job))
        if _index(index) != before or _index(lock) != locked or _current(at, job.branch) != job.tip:
            raise box.Unsafe(_INDEX)
        lock.replace(index)
        _flush(at.own)
    except OSError as exc:
        if job.installing:
            raise box.Unsafe("Index installation interrupted. Keep index.lock and the candidate. "
                             "Check disk space and permissions, then retry with abel git-sync.") from exc
        raise
    finally:
        if not job.installing and box.owns(lock, identity):
            lock.unlink()


def publish(at, job):
    root = state(at)
    candidate = _candidate(at, job)
    _install(at, job, candidate)
    if _current(at, job.branch) != job.tip or not equivalent(_index(at.own / "index"), job.replacement):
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
        # Allow an alias for the state root, but keep worktrees and agent-git
        # siblings. A redirected worktrees directory would select other state.
        base = default_audit_path().parent.resolve(strict=True) / "worktrees"
        if not at or at.own == at.common or at.top.parent != base:
            raise box.Unsafe("Choose an ABEL worktree with private Git state.")
        with git_state.exclusive(at):
            return _confirm(at)
    except box.Unsafe as exc:
        print(f"Git synchronization stopped. {exc}")
    except (EOFError, OSError, ValueError, TypeError, subprocess.SubprocessError):
        print("Cannot synchronize. Check Git locks, the worktree and its private state. Keep both copies.")
    return 1


def _confirm(at):
    root = git_state.locate(at, review=True)
    if not root.is_dir():
        raise box.Unsafe("No private state here. Check the worktree and backups.")
    active = git_state.active(root)
    if not git_state.exists(active / "record"):
        # A previous release could leave an empty or partly built directory.
        # Never assume that a missing record means that work can be discarded.
        if (active != root or git_state.exists(root / "publishing") or git_state.exists(root / "bound")
                or git_state.exists(at.own / "abel-private") or root != git_state.expected(at)):
            raise box.Unsafe(git_state.UNCERTAIN)
        _check_incomplete(root)
        print(f"Incomplete initial setup at {str(root)!r}. Keep it separately and retry the launch.")
        if input("Archive this unused setup? Type yes to continue. ") != "yes":
            return 1
        _check_incomplete(root)
        root.rename(root.with_name("incomplete-" + secrets.token_hex(16)))
        _flush(root.parent)
        return 0
    try:
        git_state.locate(at)
    except box.Unsafe:
        branch, old = _record(at, active)
        current = _current(at, branch)
        if current != old and box.run(at.top, ["merge-base", "--is-ancestor", old, current])[0]:
            raise box.Unsafe(_CHANGED)
        print(f"Restored metadata for {str(at.top)!r}, repository {str(at.common.parent)!r}.")
        print(f"Candidate {str(active)!r}, branch {branch}, recorded {old}, owner {current}.")
        print("Confirm only if this backup belongs to this exact checkout. No commits will be imported.")
        if input("Reconnect private state? Type yes to continue. ") != "yes":
            return 1
        if (git_state.locate(at, review=True) != root or git_state.active(root) != active
                or _record(at, active) != (branch, old) or _current(at, branch) != current):
            raise box.Unsafe(_CHANGED)
        _bind(at, root)
        print("Reconnected. Run abel git-sync again to inspect pending work.")
        return 0
    action = plan(at)
    branch, old, tip, recovering = action
    if old == tip and not recovering:
        print("No pending commits on the assigned branch.")
        return 0
    print(f"Worktree {str(at.top)!r}\nRepository {str(at.common.parent)!r}\nBranch {branch}\nFrom {old}\nTo   {tip}")
    if recovering == "owner":
        verb = "Update the private checkout"
        print("The owner advanced the branch. This creates a fresh private index and retains the old private history.")
    else:
        verb = "Finish interrupted publication" if recovering else "Import verified commits"
        print("This updates the assigned branch and linked index. It leaves project files and private staging alone.")
    if input(f"{verb}? Type yes to continue. ") != "yes":
        return 1
    if box.layout(at.top) != at or state(at) != active:
        raise box.Unsafe(_CHANGED)
    sync(at, expected=action)
    print(f"Synchronization complete through {tip}. Later commits need a separate synchronization.")
    return 0


def _check_incomplete(root):
    # Only a setup which never acquired a ref, object, log or index qualifies.
    allowed = {"private/config", "private/HEAD", "private/objects/info/alternates"}
    def stop(error):
        raise error
    for folder, dirs, names in os.walk(root, onerror=stop):
        if (any((Path(folder) / name).is_symlink() for name in dirs + names)
                or any(str((Path(folder) / name).relative_to(root)) not in allowed for name in names)):
            raise box.Unsafe("This incomplete setup may contain private history or staging. Keep it and restore its matching record.")
