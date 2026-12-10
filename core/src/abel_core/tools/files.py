"""Read-only file tools: ``list_dir`` and ``read_file``.

Both check the path with the permission engine, then open it in a way that closes the
gap between "check" and "use" (TOCTOU):

- ``O_NOFOLLOW``: if the last part of the path was swapped for a symlink after the
  check, the open fails instead of following it;
- after opening, ``/proc/self/fd/N`` tells us which file the kernel actually opened; if
  that is not the path we checked (a parent folder was swapped for a symlink), we stop;
- from then on everything goes through the open file descriptor, never the path again.

``O_NONBLOCK`` keeps a FIFO (named pipe) from hanging the open; ``fstat`` then rejects
anything that is not a regular file (FIFOs, sockets, devices).
"""

from __future__ import annotations

import codecs
import errno
import os
import stat
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from abel_core.permissions import MAX_PATH_CHARS, PathDenied, Policy
from abel_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult

MAX_SCAN_ENTRIES = 10_000  # list_dir stops looking after this many entries
_READ_CHUNK = 64 * 1024

_PATH_HELP = "'~' is the home folder; a relative path starts from the home folder."


class ReadFileParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(
        min_length=1,
        max_length=MAX_PATH_CHARS,
        description=f"Path of the file, e.g. '~/.config/hypr/hyprland.lua' or '/etc/fstab'. {_PATH_HELP}",
    )


class ListDirParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    folder: str = Field(
        min_length=1,
        max_length=MAX_PATH_CHARS,
        description=f"Folder to list, e.g. '~', '~/.config' or '/etc'. {_PATH_HELP}",
    )


class ReadFile(Tool):
    """Read a text file and return its contents.

    Use it when the user asks what a file says or wants to check a setting in a config
    file. Only text files can be read; long files are cut off and marked "truncated".
    Some private files (keys, passwords, .env files, browser data) are blocked.
    If you do not know the exact path, use list_dir or find_files first.
    """

    name = "read_file"
    level = PermissionLevel.READ
    Params = ReadFileParams

    def __init__(self, policy: Policy) -> None:
        self.policy = policy

    def run(self, params: ReadFileParams) -> ToolResult:
        fd, real = _open_checked(self.policy, params.path, directory=False)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ToolError("not_a_file", "That is not a regular file (use list_dir for folders).")
            raw = _read_up_to(fd, self.policy.max_read_bytes + 1)
        finally:
            os.close(fd)

        truncated = len(raw) > self.policy.max_read_bytes
        raw = raw[: self.policy.max_read_bytes]
        if b"\x00" in raw:
            raise ToolError("binary_file", "That is not a text file.")
        try:
            # Incremental decoder: when the file was cut mid-character, it holds back the
            # incomplete bytes instead of failing.
            text = codecs.getincrementaldecoder("utf-8")("strict").decode(raw, final=not truncated)
        except UnicodeDecodeError:
            raise ToolError("binary_file", "That is not a text file (not UTF-8).") from None

        return ToolResult(
            data={"path": str(real), "content": text, "truncated": truncated, "size_bytes": st.st_size},
            audit={"path": str(real), "bytes_read": len(raw), "truncated": truncated, "size_bytes": st.st_size},
        )


class ListDir(Tool):
    """List the contents of a folder: sub-folders first, then files with their sizes.

    Use it to explore where something is, e.g. what is inside ~/.config. Long listings
    are cut off and marked "truncated". Private folders and files are not shown.
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "list_dir"
    level = PermissionLevel.READ
    Params = ListDirParams

    def __init__(self, policy: Policy) -> None:
        self.policy = policy

    def run(self, params: ListDirParams) -> ToolResult:
        fd, real = _open_checked(self.policy, params.folder, directory=True)
        entries: list[dict] = []
        scanned_all = True
        try:
            with os.scandir(fd) as it:
                for i, entry in enumerate(it):
                    if i >= MAX_SCAN_ENTRIES:
                        scanned_all = False
                        break
                    item = self._describe(real, entry)
                    if item is not None:
                        entries.append(item)
        finally:
            os.close(fd)

        entries.sort(key=lambda e: (e["type"] != "folder", e["name"].casefold()))
        shown = entries[: self.policy.max_results]
        truncated = len(entries) > len(shown) or not scanned_all
        return ToolResult(
            data={"folder": str(real), "entries": shown, "total": len(entries), "truncated": truncated},
            audit={"folder": str(real), "shown": len(shown), "total": len(entries), "truncated": truncated},
        )

    def _describe(self, folder: Path, entry: os.DirEntry) -> dict | None:
        # Denied entries are left out entirely: the model does not even learn their names.
        if not self.policy.is_readable(folder / entry.name):
            return None
        try:
            if entry.is_symlink():
                return {"name": entry.name, "type": "symlink"}
            if entry.is_dir(follow_symlinks=False):
                return {"name": entry.name, "type": "folder"}
            if entry.is_file(follow_symlinks=False):
                return {"name": entry.name, "type": "file", "size_bytes": entry.stat(follow_symlinks=False).st_size}
        except OSError:  # vanished while listing
            return None
        return {"name": entry.name, "type": "other"}


def _open_checked(policy: Policy, path: str, *, directory: bool) -> tuple[int, Path]:
    """Permission-check ``path``, open it without following a swapped symlink, and verify what was opened."""
    try:
        real = policy.check_read(path)
    except PathDenied as exc:
        raise ToolError(exc.code, str(exc)) from None

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOCTTY
    if directory:
        flags |= os.O_DIRECTORY
    try:
        fd = os.open(real, flags)
    except FileNotFoundError:
        raise ToolError("not_found", "That path does not exist.") from None
    except PermissionError:
        raise ToolError("no_access", "I do not have permission to open that.") from None
    except NotADirectoryError:
        if os.path.islink(real):  # was a folder at check time, now a symlink
            raise ToolError("changed_during_read", "That path changed while I was opening it.") from None
        raise ToolError("not_a_folder", "That is a file, not a folder (use read_file).") from None
    except OSError as exc:
        if exc.errno == errno.ELOOP:  # last component became a symlink after the check
            raise ToolError("changed_during_read", "That path changed while I was opening it.") from None
        raise ToolError("io_error", "Could not open that path.") from None

    try:
        _verify_opened(fd, real)
    except BaseException:
        os.close(fd)
        raise
    return fd, real


def _verify_opened(fd: int, real: Path) -> None:
    """Ask the kernel which file ``fd`` really is; it must be the path that was checked."""
    try:
        opened = Path(os.readlink(f"/proc/self/fd/{fd}"))
    except OSError:
        raise ToolError("io_error", "Could not verify the opened path.") from None
    if opened != real:
        raise ToolError("changed_during_read", "That path changed while I was opening it.")


def _read_up_to(fd: int, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        chunk = os.read(fd, min(_READ_CHUNK, limit - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)
