"""Persistent identity of a Git common directory on Linux x86-64 Btrfs."""
from __future__ import annotations

import ctypes
import fcntl
import os
import struct
import sys
from contextlib import contextmanager

from abel_core.gitbox import Unsafe

# Linux UAPI linux/{magic,stat,btrfs}.h. Use byte buffers of the full ABI
# sizes. Only the fields below are identity, never generations or mount IDs.
_BTRFS = 0x9123683E
_FS_INFO = 0x8400941F
_GET_SUBVOL_INFO = 0x81F8943C
_AT_EMPTY_PATH = 0x1000
_REQUIRED = 0x100 | 0x800 | 0x8000  # STATX_INO | STATX_BTIME | STATX_SUBVOL
_UNSUPPORTED = "Git review v1 requires Linux x86-64 Btrfs. Check the checkout mount."
_UNKNOWN = ("Cannot verify Git directory identity. Check Btrfs UUIDs, subvolume, "
            "statx birth time and permissions before retrying git-review.")


def _stat(fd):
    if sys.platform != "linux" or os.uname().machine != "x86_64" or struct.calcsize("P") != 8:
        raise Unsafe(_UNSUPPORTED)
    libc = ctypes.CDLL(None)
    fs = ctypes.create_string_buffer(120)  # struct statfs
    data = ctypes.create_string_buffer(256)  # struct statx
    if libc.fstatfs(fd, fs):
        raise Unsafe(_UNKNOWN)
    if struct.unpack_from("=q", fs)[0] != _BTRFS:
        raise Unsafe(_UNSUPPORTED)
    if libc.statx(fd, b"", _AT_EMPTY_PATH, _REQUIRED, data):
        raise Unsafe(_UNKNOWN)
    return data


def _probe(fd):
    try:
        data = _stat(fd)
        fs = fcntl.ioctl(fd, _FS_INFO, bytes(1024))
        sub = fcntl.ioctl(fd, _GET_SUBVOL_INFO, bytes(504))
        mask, = struct.unpack_from("=I", data)
        inode, = struct.unpack_from("=Q", data, 32)
        seconds, nanos = struct.unpack_from("=qI", data, 80)
        tree, = struct.unpack_from("=Q", data, 160)
        tree_id, = struct.unpack_from("=Q", sub)
        fsid, = struct.unpack_from("16s", fs, 16)
        uuid, = struct.unpack_from("16s", sub, 296)
    except (AttributeError, OSError, struct.error):
        raise Unsafe(_UNKNOWN) from None
    if mask & _REQUIRED != _REQUIRED:
        raise Unsafe("Missing statx inode, birth time or subvolume ID. Check Btrfs and Linux 6.10+ support.")
    if (inode < 256 or inode != os.fstat(fd).st_ino or seconds <= 0 or nanos >= 1_000_000_000
            or tree != tree_id or (tree != 5 and tree < 256) or not any(fsid) or not any(uuid)):
        raise Unsafe(_UNKNOWN)
    return dict(filesystem="btrfs", fs_uuid=fsid.hex(), subvol_uuid=uuid.hex(),
                tree_id=tree, inode=inode, birth_ns=seconds * 1_000_000_000 + nanos)


@contextmanager
def _directory(common):
    try:
        fd = os.open(common, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise Unsafe("Cannot open the Git directory. Check its location, links and permissions.") from None
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def pinned(common):
    """Keep the original inode alive across the prompt and re-probe the named directory."""
    with _directory(common) as original:
        identity = _probe(original)
        yield identity
        with _directory(common) as current:
            # samestat is a live comparison only. Device numbers never enter a receipt.
            if (not os.path.samestat(os.fstat(original), os.fstat(current))
                    or _probe(current) != identity or common.resolve(strict=True) != common):
                raise Unsafe("The Git directory changed. Inspect the checkout and repeat git-review.")
