"""An explicitly opened disposable desk. Ordinary application desks stay at v2."""

from __future__ import annotations

import fcntl
import os
import sqlite3
import stat
import threading
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from abel_core import desk_store, run_resources
from abel_core.desk_store import DeskError, DeskStore

# CLOEXEC covers exec. A fork without exec must not keep either lock alive.
_descriptors: set[int] = set()
_guard = threading.Lock()


def _child() -> None:
    for fd in _descriptors:
        os.close(fd)
    _descriptors.clear()
    _guard.release()


os.register_at_fork(before=_guard.acquire, after_in_parent=_guard.release, after_in_child=_child)


class SyntheticDesk(DeskStore):
    """Hold directory and file locks from before migration through the last callback."""

    def __init__(self, directory: Path) -> None:
        super().__init__(directory / "desk.db")
        self._pid = os.getpid()
        self._mutex = threading.RLock()
        self._busy = 0
        self._fds: list[int] = []
        self.epoch = 0
        if directory.resolve() != directory or not directory.is_relative_to("/tmp") or directory == Path("/tmp"):
            raise DeskError("bad_folder", "Use a private disposable directory under /tmp.")
        directory.mkdir(mode=0o700, exist_ok=True)
        try:
            self._lock(directory, os.O_DIRECTORY | os.O_RDONLY)
            self._lock("desk.executor.lock", os.O_RDWR | os.O_CREAT, self._fds[0])
            self._check()
            # Inode numbers can be reused after unlink. Pin a durable random
            # marker as well, even across a clean shutdown between opens.
            if not os.fstat(self._fds[1]).st_size:
                if os.write(self._fds[1], uuid4().bytes) != 16:
                    raise DeskError("io_error", "Incomplete executor lock marker.")
                os.fsync(self._fds[1])
                os.fsync(self._fds[0])
            if self.path.exists():
                self._database()
            self.epoch = self._do(self._takeover)
        except BaseException:
            self.close()
            raise

    def _lock(self, name, flags, parent=None):
        with _guard:
            fd = os.open(name, flags | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
            _descriptors.add(fd)
            self._fds.append(fd)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeskError("busy", "Another executor owns this desk.") from None

    def _database(self):
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise DeskError("unsafe", "Unsafe synthetic desk.")
        return info

    def _check(self):
        if self._pid != os.getpid() or len(self._fds) != 2:
            raise DeskError("stale_executor", "This executor no longer owns the desk.")
        directory, lock = map(os.fstat, self._fds)
        if (directory.st_uid != os.getuid() or directory.st_mode & 0o077
                or not os.path.samestat(directory, self.path.parent.lstat())
                or not stat.S_ISREG(lock.st_mode) or lock.st_nlink != 1
                or lock.st_uid != os.getuid() or lock.st_mode & 0o077
                or not os.path.samestat(lock, self.path.with_name("desk.executor.lock").lstat())
                or (self.epoch and not os.path.samestat(self._original, self._database()))):
            raise DeskError("unsafe", "The private desk or executor lock changed.")
        marker = os.pread(self._fds[1], 17, 0)
        if len(marker) != 16 and (marker or self.epoch):
            raise DeskError("unsafe", "Invalid executor lock marker.")
        return f"{directory.st_dev}:{directory.st_ino}:{lock.st_dev}:{lock.st_ino}:{marker.hex()}"

    def _takeover(self, db):
        self._original = self._database()
        pin = self._check()
        row = db.execute("""UPDATE run_executor SET epoch=epoch+1, lock_identity=?
                            WHERE singleton=1 AND (epoch=0 OR lock_identity=?) RETURNING epoch""",
                         (pin, pin)).fetchone()
        if not row:
            raise DeskError("unsafe", "Cannot establish executor identity.")
        return row[0]

    def _steps(self):
        return (*super()._steps(), desk_store._v3)

    @staticmethod
    def _room(db, kind="shell"):
        if kind == "agent" and run_resources.slots(db)[1] >= desk_store.MAX_AGENTS:
            raise DeskError("full", "All agent slots are reserved.")
        DeskStore._room(db, kind)

    def _prepare_file(self):
        # Once pinned, the inode and ownership are checked before and inside
        # every transaction. Repeating fchmod(0600) would still change ctime.
        if not self.epoch or stat.S_IMODE(self._database().st_mode) != 0o600:
            super()._prepare_file()

    def _do(self, work):
        def checked(db: sqlite3.Connection):
            self._check()
            if self.epoch and not db.execute("SELECT 1 FROM run_executor WHERE epoch=? AND lock_identity=?",
                                             (self.epoch, self._check())).fetchone():
                raise DeskError("stale_executor", "Executor generation changed.")
            result = work(db)
            self._check()
            return result

        with self._mutex:
            self._check()
            return super()._do(checked)

    @contextmanager
    def in_flight(self):
        with self._mutex:
            self._check()
            self._busy += 1
        try:
            yield
        finally:
            with self._mutex:
                self._busy -= 1

    def close(self):
        with self._mutex, _guard:
            if self._busy:
                raise DeskError("busy", "A dispatch is still in flight.")
            while self._fds and self._pid == os.getpid():
                fd = self._fds.pop()
                _descriptors.remove(fd)
                os.close(fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
