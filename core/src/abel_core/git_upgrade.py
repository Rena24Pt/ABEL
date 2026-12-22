"""One-time owner inspection for projects known before private agent Git."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
from contextlib import contextmanager
from pathlib import Path

from abel_core import git_identity, gitbox
from abel_core.audit import AuditError, AuditLog, default_audit_path
from abel_core.desk_store import DeskError, DeskStore
from abel_core.git_state import exists

_STATE = "Cannot verify Git review storage. Check owner, permissions and links or restore a trusted backup."
_INVALID = "Invalid or unsupported Git approval record. Preserve it and check the version or restore a trusted backup."
_MISSING = ("Git approval v1 required. Legacy markers cannot grant approval. "
            "End older agents, inspect the repository and run abel git-review FOLDER.")
_CHANGED = ("Git directory identity changed. Check for replacement, a snapshot or a different mount "
            "before repeating abel git-review FOLDER.")


def directory():
    return default_audit_path().parent / "git-review"


def _places(row):
    return {str(Path(path).resolve()) for path in (row.folder, row.repo) if path}


def _overlap(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def _event(outcome):
    try:
        AuditLog().log("git_review", version=1, outcome=outcome)
    except AuditError:
        raise gitbox.Unsafe("Cannot log Git review. Check audit storage and permissions.") from None


@contextmanager
def _state(*, writing=False):
    if writing:
        directory().mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(directory(), os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    except FileNotFoundError:
        if writing:
            raise
        yield None
        return
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise gitbox.Unsafe(_STATE)
        if writing:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise gitbox.Unsafe("Another Git review is in progress. Finish it first.") from None
        yield fd
    finally:
        os.close(fd)


def _read(root, name, limit=4096):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        # Old inventories could be 0644 inside the private directory.
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & 0o022 or (name != "previous" and stat.S_IMODE(info.st_mode) != 0o600)):
            raise gitbox.Unsafe(_STATE)
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise gitbox.Unsafe(_STATE)
        return data


def _write(root, name, data):
    pending = ".pending-" + secrets.token_hex(16)
    fd = os.open(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=root)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        os.replace(pending, name, src_dir_fd=root, dst_dir_fd=root)
    except BaseException:
        os.unlink(pending, dir_fd=root)
        raise
    try:
        os.fsync(root)
    except OSError:
        raise gitbox.Unsafe("Git review state was replaced but durability is uncertain. Check storage and verify again.") from None


def inventory(store):
    root = directory()
    if store.path.parent.resolve() != root.parent.resolve() or exists(root / "previous"):
        return
    with _state(writing=True) as fd:
        if exists(root / "previous"):
            return
        folders = {str(Path(row.folder).resolve()) for row in store.projects()}
        for row in store.terminals():
            if row.kind == "agent" or row.repo:
                folders.update(_places(row))
        _write(fd, "previous", json.dumps(sorted(folders)).encode())


def receipt(at):
    # A stable lookup key only. Never read or overwrite the legacy bare hashes.
    return directory() / ("repo-" + hashlib.sha256(os.fsencode(at.common)).hexdigest() + ".json")


def _encode(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


def _valid_v1(record, name):
    fields = {"version", "key", "filesystem", "fs_uuid", "subvol_uuid", "tree_id", "inode", "birth_ns"}
    if not isinstance(record, dict) or record.keys() != fields:
        return False
    if record["key"] != name or record["filesystem"] != "btrfs":
        return False
    for field in ("fs_uuid", "subvol_uuid"):
        uuid = record[field]
        if not isinstance(uuid, str) or not re.fullmatch(r"[0-9a-f]{32}", uuid) or uuid == "0" * 32:
            return False
    # JSON booleans compare equal to integers in Python.
    if any(type(record[k]) is not int for k in ("version", "tree_id", "inode", "birth_ns")):
        return False
    # Mirror git_identity._probe: unsigned 64-bit IDs, top-level tree 5,
    # positive signed 64-bit seconds plus a fractional second in nanoseconds.
    tree = record["tree_id"]
    return (record["version"] == 1 and (tree == 5 or 256 <= tree < 2**64)
            and 256 <= record["inode"] < 2**64
            and 10**9 <= record["birth_ns"] < 2**63 * 10**9)


def _record(root, name):
    raw = _read(root, name)
    if raw is None:
        return None
    try:
        record = json.loads(raw)
        canonical = _encode(record)
    except (ValueError, RecursionError):
        raise gitbox.Unsafe(_INVALID) from None
    # Canonical bytes rule out duplicate keys and alternate encodings.
    if raw != canonical or not _valid_v1(record, name):
        raise gitbox.Unsafe(_INVALID)
    return raw


def _expected(name, identity):
    return _encode(dict(version=1, key=name, **identity))


def _required(root, at):
    data = _read(root, "previous", 8 << 20) if root is not None else None
    if data is None:
        if exists(directory().parent / "desk.db"):
            raise gitbox.Unsafe("Start the new core once to inventory existing Git projects.")
        return False
    try:
        folders = json.loads(data)
    except (ValueError, RecursionError):
        raise gitbox.Unsafe("Cannot read the Git review inventory. Check state storage and restore its backup.") from None
    if not isinstance(folders, list) or not all(
        isinstance(item, str) and Path(item).is_absolute() and ".." not in Path(item).parts and "\0" not in item
        for item in folders
    ):
        raise gitbox.Unsafe("Cannot validate the Git review inventory. Restore it from a trusted backup.")
    return any(_overlap(Path(folder), at.common.parent) for folder in folders)


def check(at):
    try:
        with _state() as root:
            if not _required(root, at):
                return
            name = receipt(at).name
            saved = _record(root, name)
            if saved is not None:
                with git_identity.pinned(at.common) as identity:
                    matches = saved == _expected(name, identity)
    except (OSError, gitbox.Unsafe) as exc:
        _event("unverifiable")
        if isinstance(exc, OSError):
            raise gitbox.Unsafe(_STATE) from None
        raise
    if saved is None:
        _event("review_required")
        raise gitbox.Unsafe(_MISSING)
    if not matches:
        _event("identity_mismatch")
        raise gitbox.Unsafe(_CHANGED)
    _event("verified")


def report(at):
    # No setting values, script bodies or raw terminal control characters.
    config = gitbox.regular(at.common / "config")
    keys = sorted({key for key, _ in gitbox.fields(config)})
    hooks = at.common / "hooks"
    if hooks.is_symlink():
        raise gitbox.Unsafe("Check the linked hooks directory manually.")
    names = sorted(p.name for p in hooks.iterdir() if not p.name.endswith(".sample")) if hooks.is_dir() else []
    attrs = at.common / "info/attributes"
    stamps = [(p.lstat().st_ino, p.lstat().st_ctime_ns) for p in (attrs, *(hooks / n for n in names)) if os.path.lexists(p)]
    shown = {"repository": str(at.common.parent), "settings (values hidden)": keys,
             "hooks": names, "info/attributes": "present" if os.path.lexists(attrs) else "absent"}
    return shown, hashlib.sha256(config).digest(), stamps


def _review(folder):
    at = gitbox.layout(folder)
    if not at:
        raise gitbox.Unsafe("No working checkout here.")
    with _state(writing=True) as root:
        _required(root, at)  # Refuse a broken inventory even on explicit review.
        name = receipt(at).name
        saved = _record(root, name)
        with git_identity.pinned(at.common) as identity:
            record = _expected(name, identity)
            if saved is None:
                print(_MISSING)
            elif saved != record:
                print(_CHANGED)
            shown = report(at)
            print(json.dumps(shown[0], indent=2, ensure_ascii=True))
            print("Inspect these files as text. ABEL will neither repair them nor enable local programs.")
            if input("All old agents stopped and metadata reviewed? Type yes to continue. ") != "yes":
                _event("declined")
                return 1
            db = directory().parent / "desk.db"
            if exists(db) and any(row.kind == "agent" and row.ended is None and
                                  any(_overlap(Path(place), at.common.parent) for place in _places(row))
                                  for row in DeskStore(db).terminals()):
                raise gitbox.Unsafe("An agent is still listed as running. End it and refresh the desk first.")
            if (at != gitbox.layout(folder) or report(at) != shown or _record(root, name) != saved
                    or not os.path.samestat(os.fstat(root), directory().lstat())):
                raise gitbox.Unsafe("The repository or approval changed. Review it again.")
        _event("confirmed")
        _write(root, name, record)
        return 0


def review(folder):
    try:
        return _review(Path(folder))
    except gitbox.Unsafe as exc:
        print(f"Git review stopped. {exc}")
    except (OSError, EOFError, ValueError, DeskError, subprocess.SubprocessError):
        print("Git review incomplete. Check the checkout, metadata and state directory.")
    try:
        _event("review_failed")
    except gitbox.Unsafe as exc:
        print(exc)
    return 1
