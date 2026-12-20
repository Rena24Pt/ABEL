"""Private agent metadata and one-way import of a pinned tip. No agent file is
copied into the owner's Git directory, including the index and loose refs."""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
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


def private(at, *args, initialize=False, **kwargs):
    # Only the object store is shared. An agent may have rewritten *anything*
    # in /private, including commondir. Never mount owner metadata or a home here.
    options = ["--bind" if initialize else "--ro-bind", state(at) / "private", "/private",
               "--ro-bind", at.common / "objects", "/opt/abel/objects"]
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
        sync(at)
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
    (root / "record").write_text(json.dumps([str(at.own), branch, tip]))
    return at


def mounts(at):
    # The worktree link is pinned too. Inside the namespace its absolute
    # destination is the private directory, never the owner's worktree entry.
    return ["--ro-bind", str(at.top / ".git"), str(at.top / ".git"),
            "--bind", str(state(at) / "private"), str(at.own),
            "--ro-bind", str(at.common / "objects"), "/opt/abel/objects", "--dir", "/opt/abel/own-branch"]


def sync(at):
    root = state(at)
    if not root.exists():
        return
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        own, branch, old = json.loads(box.regular(root / "record"))
        if (own != str(at.own) or owner(at, "symbolic-ref", "HEAD") != branch
                or owner(at, "rev-parse", "--verify", "HEAD") != old
                or private(at, "symbolic-ref", "HEAD") != (branch + "\n").encode()):
            raise box.Unsafe("The assigned branch or checkout changed. Keep both copies and inspect the work.")
        tip = private(at, "rev-parse", "--verify", branch + "^{commit}").decode().removesuffix("\n")
        if not box.OID.fullmatch(tip):
            raise box.Unsafe("Malformed agent commit.")
        if tip == old:
            return
        pack = private(at, "pack-objects", "--stdout", "--revs", "--no-reuse-object", "--no-reuse-delta",
                       data=f"{tip}\n^{old}\n".encode(), timeout=60, limit=128 << 20)
        # Recompute object names in a fresh store with the trusted history
        # available only as an alternate. Never trust a private ancestry answer.
        incoming = root / ("incoming-" + secrets.token_hex(8))
        incoming.mkdir(mode=0o700)
        options = ["--bind", incoming, "/check", "--ro-bind", at.common / "objects", "/objects"]
        env = {"GIT_OBJECT_DIRECTORY": "/check/objects", "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/objects"}
        for args, content in ((["init", "--bare", "-q", "/check"], b""),
                              (["index-pack", "--stdin", "--strict"], pack),
                              (["merge-base", "--is-ancestor", old, tip], b"")):
            if box.execute(options, [box.GIT, "--git-dir=/check", *args], env=env, data=content, timeout=60)[0]:
                raise box.Unsafe("Invalid or divergent agent history. No branch was moved.")
        publish(at, old, tip, branch, pack)
        pending = root / "record.new"
        pending.write_text(json.dumps([own, branch, tip]))
        pending.replace(root / "record")


def publish(at, old, tip, branch, pack):
    owner(at, "index-pack", "--stdin", "--strict", writing=True, data=pack, timeout=60)
    # Build the index from the verified tree, never the agent's index. Git's
    # index lock keeps an owner staging operation from being overwritten.
    lock = at.own / "index.lock"
    temporary = at.own / ("abel-index-" + secrets.token_hex(8))
    owner(at, "read-tree", tip, writing=True, index=temporary)
    os.link(temporary, lock)
    temporary.unlink()
    try:
        owner(at, "diff", "--cached", "--quiet", "--no-ext-diff", "--no-textconv", old, "--")
        if owner(at, "symbolic-ref", "HEAD") != branch:
            raise box.Unsafe("The worktree changed during import.")
        owner(at, "update-ref", "--no-deref", branch, tip, old, writing=True)
        lock.replace(at.own / "index")
    finally:
        lock.unlink(missing_ok=True)
