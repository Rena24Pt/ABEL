"""Search tools: ``find_files`` (by name, with fd) and ``search_text`` (inside files, with ripgrep).

How the subprocesses are run (principles 1 and 5 in docs/PRINCIPLES.md):

- argument lists only, never a shell; absolute binary paths from a fixed PATH;
- ``--`` before the model's text, so ``--exec=...`` is a search term, not an option;
- literal matching (``--fixed-strings``): no regular expressions from the model;
- a minimal environment, so ``RIPGREP_CONFIG_PATH`` and similar cannot change the
  flags; ``rg --no-config`` on top;
- run from inside the checked folder on ``.``; denied folders inside it are passed as
  anchored excludes (``/Documents/random``) and denied names as name excludes, so the
  tools do not even enter ``~/.ssh`` or the vault;
- symlinks are never followed (the default for both tools);
- output is read as a stream with a wall-clock timeout, a byte cap and a result cap;
  the process group is killed as soon as one is hit.

The excludes are an optimisation and a first layer. The guarantee is the last step:
every path the tools print is checked again with the permission engine, so a denied
file never reaches the model even if an exclude pattern missed it.
"""

from __future__ import annotations

import base64
import json
import os
import selectors
import shutil
import signal
import stat
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from kiri_core.permissions import MAX_PATH_CHARS, Policy
from kiri_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult
from kiri_core.tools.files import _open_checked

SAFE_PATH = "/usr/bin:/bin"
_ENV = {"PATH": SAFE_PATH, "LC_ALL": "C.UTF-8"}  # no HOME, no tool config variables
MAX_OUTPUT_BYTES = 4 * 1024 * 1024
MAX_LINE_CHARS = 300
MATCHES_PER_FILE = 5
SEARCH_MAX_FILESIZE = "2M"
_GLOB_SPECIAL = set("*?[]{}\\!")

_FOLDER_HELP = "Folder to search, including all sub-folders, e.g. '~', '~/.config' or '/etc'. Defaults to the home folder."


class FindFilesParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(
        min_length=1,
        max_length=255,
        pattern=r"^[^/\x00]+$",
        description="Part of the file or folder name, e.g. 'hyprland' or 'fish'. Not a path: no '/'.",
    )
    folder: str = Field(default="~", min_length=1, max_length=MAX_PATH_CHARS, description=_FOLDER_HELP)


class SearchTextParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"^[^\r\n\x00]+$",
        description="Text to look for inside files (one line, matched literally, not case-sensitive).",
    )
    folder: str = Field(default="~", min_length=1, max_length=MAX_PATH_CHARS, description=_FOLDER_HELP)


class FindFiles(Tool):
    """Find files and folders whose name contains the given text (not case-sensitive).

    Searches the folder and all its sub-folders, hidden ones included. Use a short,
    distinctive part of the name ('hyprland', not 'hyprland.conf'): the real file name
    or extension is often different from what you expect. Results closest to the
    folder come first; long result lists are cut off and marked "truncated".
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "find_files"
    level = PermissionLevel.READ
    Params = FindFilesParams

    def __init__(self, policy: Policy, fd_binary: Path | str | None = None) -> None:
        self.policy = policy
        self.fd_binary = fd_binary

    def run(self, params: FindFilesParams) -> ToolResult:
        folder = _checked_folder(self.policy, params.folder)
        binary = _binary(self.fd_binary, "fd")
        limit = self.policy.max_results
        fd_cap = limit * 4  # head room: some results are dropped by the permission check
        globs = exclude_globs(self.policy, folder)
        argv = [
            binary, "--hidden", "--fixed-strings", "--ignore-case", "--color=never", "--one-file-system",
            "--print0", "--type=f", "--type=d", "--type=l", f"--max-results={fd_cap}",
            *(f"--exclude={g}" for g in globs["paths"] + globs["names"]),
            "--", params.name, ".",
        ]  # fmt: skip

        matches: list[dict] = []
        raw_count = 0

        def keep(record: bytes) -> bool:
            nonlocal raw_count
            raw_count += 1
            full = folder / _relative(os.fsdecode(record))
            if self.policy.is_readable(full):
                matches.append({"path": str(full), "type": _kind(full)})
            return len(matches) <= limit

        run = _run_streaming(argv, folder, self.policy.subprocess_timeout_s, b"\0", keep)
        matches.sort(key=lambda m: (len(Path(m["path"]).parts), m["path"].casefold()))
        shown = matches[:limit]
        truncated = len(matches) > limit or run.stopped or raw_count >= fd_cap
        return ToolResult(
            data={"folder": str(folder), "matches": shown, "truncated": truncated, "timed_out": run.timed_out},
            audit={"folder": str(folder), "matches": len(shown), "truncated": truncated, "timed_out": run.timed_out},
        )


class SearchText(Tool):
    """Search inside text files for lines containing the given text (literal, not case-sensitive).

    Searches the folder and all its sub-folders, hidden ones included; binary files and
    files over 2 MB are skipped. Returns the file path, line number and line for each
    match, at most 5 per file. Long result lists are cut off and marked "truncated".
    Use it to find which config file sets something, e.g. text 'monitor' in '~/.config'.
    """

    name = "search_text"
    level = PermissionLevel.READ
    Params = SearchTextParams

    def __init__(self, policy: Policy, rg_binary: Path | str | None = None) -> None:
        self.policy = policy
        self.rg_binary = rg_binary

    def run(self, params: SearchTextParams) -> ToolResult:
        folder = _checked_folder(self.policy, params.folder)
        binary = _binary(self.rg_binary, "rg")
        limit = self.policy.max_results
        globs = exclude_globs(self.policy, folder)
        argv = [
            binary, "--no-config", "--json", "--fixed-strings", "--ignore-case", "--hidden", "--one-file-system",
            f"--max-count={MATCHES_PER_FILE}", f"--max-filesize={SEARCH_MAX_FILESIZE}", "--glob-case-insensitive",
            *(f"--glob=!{g}" for g in globs["paths"] + globs["names"]),
            "--", params.text, ".",
        ]  # fmt: skip

        matches: list[dict] = []
        readable: dict[Path, bool] = {}

        def keep(record: bytes) -> bool:
            try:
                event = json.loads(record)
            except ValueError:
                return True
            if event.get("type") != "match":
                return True
            data = event["data"]
            full = folder / _relative(_rg_text(data["path"]).rstrip("\n"))
            if full not in readable:
                readable[full] = self.policy.is_readable(full)
            if readable[full]:
                line = _rg_text(data["lines"]).rstrip("\r\n")
                if len(line) > MAX_LINE_CHARS:
                    line = line[:MAX_LINE_CHARS] + "…"
                matches.append({"path": str(full), "line_number": data.get("line_number"), "line": line})
            return len(matches) <= limit

        run = _run_streaming(argv, folder, self.policy.subprocess_timeout_s, b"\n", keep)
        shown = matches[:limit]
        truncated = len(matches) > limit or run.stopped
        return ToolResult(
            data={"folder": str(folder), "matches": shown, "truncated": truncated, "timed_out": run.timed_out},
            audit={
                "folder": str(folder),
                "matches": len(shown),
                "files": len({m["path"] for m in shown}),
                "truncated": truncated,
                "timed_out": run.timed_out,
            },
        )


def exclude_globs(policy: Policy, folder: Path) -> dict[str, list[str]]:
    """Denied folders inside ``folder`` as anchored globs, plus the denied name patterns."""
    paths: list[str] = []
    for denied in policy.deny_paths:
        if denied != folder and denied.is_relative_to(folder):
            rel = "/" + denied.relative_to(folder).as_posix()
            # A glob character in a real folder name would change the pattern's meaning:
            # skip it (the permission check on every result still covers that folder).
            if not _GLOB_SPECIAL & set(rel) and rel not in paths:
                paths.append(rel)
    names = [n for n in policy.deny_names if not n.startswith("!")]
    return {"paths": paths, "names": names}


# --- helpers -------------------------------------------------------------------------


def _checked_folder(policy: Policy, folder: str) -> Path:
    fd, real = _open_checked(policy, folder, directory=True)  # same checks and error codes as list_dir
    os.close(fd)
    return real


def _binary(explicit: Path | str | None, name: str) -> str:
    path = str(explicit) if explicit is not None else shutil.which(name, path=SAFE_PATH)
    if path is None or not os.path.isfile(path) or not os.access(path, os.X_OK):
        raise ToolError("tool_unavailable", f"The '{name}' program is not installed.")
    return path


def _relative(printed: str) -> str:
    return printed[2:] if printed.startswith("./") else printed


def _kind(path: Path) -> str:
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return "other"
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISDIR(mode):
        return "folder"
    return "file" if stat.S_ISREG(mode) else "other"


def _rg_text(field: dict) -> str:
    """ripgrep JSON gives either {"text": ...} or, for non-UTF-8 data, {"bytes": base64}."""
    if "text" in field:
        return field["text"]
    raw = base64.b64decode(field.get("bytes", ""))
    return raw.decode("utf-8", errors="replace")


@dataclass
class _Run:
    timed_out: bool = False
    stopped: bool = False  # we stopped reading: enough results or too much output


def _run_streaming(
    argv: list[str], cwd: Path, timeout_s: float, sep: bytes, want: Callable[[bytes], bool]
) -> _Run:
    """Run ``argv`` and feed each ``sep``-separated output record to ``want`` until it returns False."""
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=_ENV,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # own process group, so the kill below gets every child
            close_fds=True,
        )
    except OSError:
        raise ToolError("tool_unavailable", f"Could not start '{Path(argv[0]).name}'.") from None

    result = _Run()
    deadline = time.monotonic() + timeout_s
    buf = bytearray()
    total = 0
    out = proc.stdout.fileno()
    sel = selectors.DefaultSelector()
    sel.register(out, selectors.EVENT_READ)
    try:
        while not result.stopped:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not sel.select(remaining):
                result.timed_out = True
                break
            chunk = os.read(out, 65536)
            if not chunk:  # end of output
                if buf:
                    want(bytes(buf))
                break
            total += len(chunk)
            scan_from = len(buf)
            buf += chunk
            while (i := buf.find(sep, scan_from)) != -1:
                record = bytes(buf[:i])
                del buf[: i + 1]
                scan_from = 0
                if record and not want(record):
                    result.stopped = True
                    break
            if total > MAX_OUTPUT_BYTES:
                result.stopped = True
    finally:
        sel.close()
        if result.stopped or result.timed_out:
            _kill(proc)
        else:
            try:
                proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                result.timed_out = True
                _kill(proc)
        proc.stdout.close()
    return result


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()
