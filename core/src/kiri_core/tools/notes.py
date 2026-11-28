"""Notes: ``add_note`` appends a dated line to one notes file, after the user says yes.

The file is named in the local policy file (``[assistant] notes_file``), typically a
Markdown file in the user's notes vault, so notes sync and show up with everything else.
This is the first tool that writes a file, and it is deliberately narrow: one configured
file, append only, plain text. The confirmation shows the file and the exact text.

The path passes the permission engine (so the notes file can never be a private file, and a
symlink planted at its place is resolved and checked), it must be a ``.md`` or ``.txt`` file,
and the opened file is verified the same way the read tools do it.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from kiri_core.permissions import PathDenied, Policy
from kiri_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult
from kiri_core.tools.files import _verify_opened

MAX_NOTE_CHARS = 2000
_NOTE_SUFFIXES = (".md", ".markdown", ".txt")
_HEADING = "# Mr. Kiri notes\n\n"


class AddNoteParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1, max_length=MAX_NOTE_CHARS, description="The note, in the user's words or a faithful summary of them.")


class AddNote(Tool):
    """Save a note for the user in their notes file, with the date and time. The user is shown the exact
    text and asked for a yes first, so call this straight away when asked to note, remember or write
    something down. To look at earlier notes, read the notes file with read_file.
    """

    name = "add_note"
    level = PermissionLevel.CHANGE
    Params = AddNoteParams

    def __init__(self, policy: Policy, clock: Callable[[], datetime] | None = None) -> None:
        self.policy = policy
        self._clock = clock or datetime.now

    def describe(self, params: AddNoteParams) -> tuple[str, list[tuple[str, str]]]:
        real, lines = self._plan(params)
        return "Save this note?", [("File", self._short(real)), ("Note", "\n".join(lines))]

    def run(self, params: AddNoteParams) -> ToolResult:
        real, lines = self._plan(params)
        stamp = self._clock().strftime("%Y-%m-%d %H:%M")
        entry = f"- {stamp}: {lines[0]}\n" + "".join(f"  {line}\n" for line in lines[1:])
        try:
            fd = os.open(real, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
        except OSError:
            raise ToolError("io_error", "The notes file could not be opened.") from None
        try:
            _verify_opened(fd, real)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ToolError("invalid_arguments", "The notes file is not an ordinary file.")
            if info.st_size == 0:
                entry = _HEADING + entry
            elif os.pread(fd, 1, info.st_size - 1) != b"\n":
                entry = "\n" + entry
            data = entry.encode("utf-8")
            while data:
                data = data[os.write(fd, data) :]
        finally:
            os.close(fd)
        return ToolResult(data={"saved": True, "file": str(real)}, audit={"file": str(real), "chars": len(entry)})

    def _plan(self, params: AddNoteParams) -> tuple[Path, list[str]]:
        if self.policy.notes_file is None:
            raise ToolError("tool_unavailable", "No notes file is configured.")
        try:
            real = self.policy.check_read(self.policy.notes_file)
        except PathDenied as exc:
            raise ToolError(exc.code, str(exc)) from None
        if real.suffix.lower() not in _NOTE_SUFFIXES:
            raise ToolError("invalid_arguments", "The notes file must be a .md or .txt file.")
        if not real.parent.is_dir():
            raise ToolError("not_found", "The folder for the notes file does not exist.")
        if real.exists() and not real.is_file():
            raise ToolError("invalid_arguments", "The notes file is not an ordinary file.")
        # Plain text only: no control characters (terminal escapes, NUL); blank lines dropped so the
        # note stays one list item.
        cleaned = "".join(c for c in params.text if c in "\n\t" or (ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F))
        lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
        if not lines:
            raise ToolError("invalid_arguments", "The note is empty.")
        return real, lines

    def _short(self, path: Path) -> str:
        home = self.policy.home
        return f"~/{path.relative_to(home)}" if path.is_relative_to(home) and path != home else str(path)
