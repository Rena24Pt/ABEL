"""Conservative comparison of ordinary SHA-1 Git indexes across stat refreshes."""
from __future__ import annotations

import hashlib
import os
import stat
import struct

from abel_core.gitbox import Unsafe


def _entries(data):
    # v2/3 fixed header, followed by the path and padding to a multiple of 8.
    # Only the stat cache (except mode) and known cache extensions can differ.
    error = "Unsupported or damaged linked index. Preserve it and inspect staging, flags and index format."
    end = len(data) - 20
    if end < 12 or data[:4] != b"DIRC" or hashlib.sha1(data[:end]).digest() != data[end:]:
        raise Unsafe(error)
    version, count = struct.unpack_from(">II", data, 4)
    if version not in (2, 3):
        raise Unsafe(error)
    digest = hashlib.sha256()
    pos = 12
    for _ in range(count):
        if pos + 62 >= end:
            raise Unsafe(error)
        flags = int.from_bytes(data[pos + 60:pos + 62], "big")
        nul = data.find(b"\0", pos + 62, end)
        # Reject unmerged stages, assume-unchanged and extended flags (including
        # skip-worktree and intent-to-add) before even the first publication.
        if flags & 0xf000 or nul < 0 or flags != min(4095, nul - pos - 62):
            raise Unsafe(error)
        digest.update(data[pos + 24:pos + 28])  # mode
        digest.update(data[pos + 40:nul + 1])  # object, flags and full pathname
        pos += ((nul - pos + 8) // 8) * 8
    while pos < end:
        if pos + 8 > end or data[pos:pos + 4] not in (b"TREE", b"UNTR", b"FSMN", b"EOIE", b"IEOT"):
            raise Unsafe(error)
        pos += 8 + int.from_bytes(data[pos + 4:pos + 8], "big")
    if pos != end:
        raise Unsafe(error)
    return digest.hexdigest()


def fingerprint(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Unsafe("Expected a regular index.")
        data = file.read((128 << 20) + 1)
        if len(data) > 128 << 20:
            raise Unsafe("The index exceeds the protected size limit.")
        raw = hashlib.sha256(data).hexdigest()
        return f"{info.st_dev}:{info.st_ino}:{raw}:{_entries(data)}"


def equivalent(now, saved, *, exact_bytes=False):
    # Legacy journals have no entry digest. Require byte equivalence there.
    a, b = now.split(":"), saved.split(":")
    if len(a) != 4 or len(b) not in (3, 4):
        return False
    return a[2] == b[2] or (not exact_bytes and len(b) == 4 and a[3] == b[3])
