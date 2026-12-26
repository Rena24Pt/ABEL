"""Private, descriptor-checked files in a disposable Linux fixture."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path

from abel_core.desk_store import DeskError
from abel_core.permissions import PathDenied, Policy
from abel_core.run_state import require

PREVIEW = 64 << 10
BRIEF = 512 << 10
QUOTA = 256 << 20
MAX_FILE = 4 << 20
MAX_ENTRIES = 256
_FLAGS = os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW
_OPAQUE = re.compile("[0-9a-f]{32}")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def opaque(name: str) -> str:
    require(isinstance(name, str) and _OPAQUE.fullmatch(name), "bad_id")
    return name


def allowed(policy: Policy, path: Path, *, remote=False) -> None:
    try:
        use = policy.off_machine() if remote else policy
        require(use.check_read(path) == path, "unsafe_path")
    except PathDenied:
        raise DeskError("denied", "The fixture cannot disclose this path.") from None


def _mount(fd):
    for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
        if line.startswith("mnt_id:"):
            return int(line.split()[1])
    raise DeskError("unsafe", "Cannot establish mount identity.")


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mode, info.st_uid,
            info.st_nlink, info.st_mtime_ns, info.st_ctime_ns)


def _check(fd, path, *, directory=False, private=False):
    st = os.fstat(fd)
    require(st.st_uid == os.getuid() and os.path.samestat(st, path.lstat())
            and os.readlink(f"/proc/self/fd/{fd}") == str(path), "unsafe_path")
    if directory:
        require(stat.S_ISDIR(st.st_mode), "unsafe_path")
    else:
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "unsafe_file")
    if private:
        require(stat.S_IMODE(st.st_mode) == (0o700 if directory else 0o600), "unsafe_mode")
    return st


@contextmanager
def directory(path: Path, *, private=False, create=False):
    """Walk below /tmp without following links, including same-device bind mounts."""
    require(path.is_relative_to("/tmp") and ".." not in path.parts and path != Path("/tmp"), "unsafe_path")
    fd = os.open("/tmp", os.O_DIRECTORY | _FLAGS)
    try:
        mount = _mount(fd)
        for part in path.parts[2:]:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                else:
                    os.fsync(fd)
            child = os.open(part, os.O_DIRECTORY | _FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
            require(_mount(fd) == mount and os.fstat(fd).st_uid == os.getuid(), "unsafe_path")
        _check(fd, path, directory=True, private=private)
        yield fd
        _check(fd, path, directory=True, private=private)
    finally:
        os.close(fd)


def pin(path):
    with directory(path) as fd:
        info = os.fstat(fd)
        return [str(path), info.st_dev, info.st_ino]


def read(path: Path, limit=MAX_FILE, *, private=False):
    """O_PATH first, so even a device substituted for a file is never activated."""
    with directory(path.parent, private=private) as parent:
        fd = os.open(path.name, os.O_PATH | _FLAGS, dir_fd=parent)
        try:
            require(_mount(fd) == _mount(parent), "unsafe_path")
            before = _check(fd, path, private=private)
            require(before.st_size <= limit, "too_large")
            with open(f"/proc/self/fd/{fd}", "rb") as stream:
                data = stream.read(before.st_size + 1)
            require(len(data) == before.st_size
                    and _identity(before) == _identity(_check(fd, path, private=private)), "changed")
            return data, _identity(before)
        finally:
            os.close(fd)


def entries(path: Path, *, private=False):
    with directory(path, private=private) as fd:
        result = {}
        with os.scandir(fd) as listing:
            for entry in listing:
                require(len(result) < MAX_ENTRIES, "too_many")
                result[entry.name] = entry.stat(follow_symlinks=False)
        return result


class Vault:
    """An exclusive name becomes available only via the committed desk reference."""

    def __init__(self, desk: Path, run: str):
        self.path = desk / "evidence" / opaque(run)

    def usage(self):
        try:
            files = entries(self.path, private=True)
        except FileNotFoundError:
            return {}
        return {k: v.st_size for k, v in files.items()}

    def stage(self, key, data, checkpoint):
        with directory(self.path.parent, private=True, create=True):
            with directory(self.path, private=True, create=True) as parent:
                path = self.path / opaque(key)
                fd = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _FLAGS, 0o600, dir_fd=parent)
                with os.fdopen(fd, "wb", buffering=0) as stream:
                    checkpoint("exclusive")
                    _check(fd, path, private=True)
                    require(stream.write(data) == len(data), "short_write")
                    checkpoint("written")
                    os.fsync(fd)
                    checkpoint("file_synced")
                    os.fsync(parent)
                    checkpoint("directory_synced")
                    _check(fd, path, private=True)
        return self.verify(key, len(data), sha(data))

    def verify(self, key, size, checksum):
        try:
            with directory(self.path.parent, private=True):
                data, _ = read(self.path / opaque(key), min(size, QUOTA), private=True)
        except FileNotFoundError:
            raise DeskError("missing", "Missing evidence. Preserve the manifest.") from None
        except (OSError, DeskError):
            raise DeskError("corrupt", "Cannot trust the evidence file.") from None
        require(len(data) == size and sha(data) == checksum, "corrupt")
        return data
