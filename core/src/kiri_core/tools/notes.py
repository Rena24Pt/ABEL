"""Notes: ``add_note`` appends a dated line to one notes file, after the user says yes.

The file is named in the local policy file (``[assistant] notes_file``), typically a
Markdown file in the user's notes vault, so notes sync and show up with everything else.
This is the first tool that writes a file, and it is deliberately narrow: one configured
file, append only, plain text. The confirmation shows the file and the exact text.

``write_note`` and ``replace_in_note`` edit notes on request, inside the folders the policy
file lists as editable and nowhere else: a note is created (never overwritten), text is added
to the end of one, or one exact piece of text is replaced. A replacement must match exactly
once, and a copy of the old file is kept in Mr. Kiri's state folder first. All of them ask
every time and show what will be written.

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

from kiri_core.audit import default_audit_path
from kiri_core.permissions import MAX_PATH_CHARS, PathDenied, Policy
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


# --- editing notes on request ---------------------------------------------------------

MAX_WRITE_CHARS = 20_000
MAX_EDIT_BYTES = 1024 * 1024
_PREVIEW_CHARS = 1500


def _clean_text(text: str) -> str:
    """Plain text: no control characters (terminal escapes, NUL); newlines and tabs kept."""
    return "".join(c for c in text if c in "\n\t" or (ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F))


def _preview(text: str) -> str:
    return text if len(text) <= _PREVIEW_CHARS else f"{text[:_PREVIEW_CHARS]}\n… ({len(text) - _PREVIEW_CHARS} more characters)"


def _short(policy: Policy, path: Path) -> str:
    return f"~/{path.relative_to(policy.home)}" if path.is_relative_to(policy.home) and path != policy.home else str(path)


def _note_path(policy: Policy, path: str) -> Path:
    """The real path of a note the tools may write: allowed, inside an editable folder, a text file."""
    try:
        real = policy.check_read(path)
    except PathDenied as exc:
        raise ToolError(exc.code, str(exc)) from None
    if not policy.is_editable(real):
        raise ToolError("not_editable", "I can only write notes inside the folders set as editable.")
    if real.suffix.lower() not in _NOTE_SUFFIXES:
        raise ToolError("invalid_arguments", "Notes are .md or .txt files.")
    return real


def _write(real: Path, flags: int, text: str) -> None:
    try:
        fd = os.open(real, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    except FileExistsError:
        raise ToolError("already_exists", "A file with that name already exists.") from None
    except OSError:
        raise ToolError("io_error", "The note could not be opened for writing.") from None
    try:
        _verify_opened(fd, real)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ToolError("invalid_arguments", "That is not an ordinary file.")
        data = text.encode("utf-8")
        while data:
            data = data[os.write(fd, data) :]
    finally:
        os.close(fd)


class WriteNoteParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1, max_length=MAX_PATH_CHARS, description="The note's path, e.g. '~/Notes/study/tcp.md'.")
    text: str = Field(min_length=1, max_length=MAX_WRITE_CHARS, description="The text to write, as Markdown.")
    mode: str = Field(default="create", pattern=r"^(create|append)$",
                      description="'create': a new note (the file must not exist yet). 'append': add the text to the end of an existing note.")  # fmt: skip


class WriteNote(Tool):
    """Create a new note, or add text to the end of an existing one, in the user's notes folder. Only when
    the user asks for it. The user is shown the file and the text and asked for a yes first, so call this
    straight away when asked to write or add to a note. It never overwrites a note.
    """

    name = "write_note"
    level = PermissionLevel.CHANGE
    Params = WriteNoteParams

    def __init__(self, policy: Policy) -> None:
        self.policy = policy

    def describe(self, params: WriteNoteParams) -> tuple[str, list[tuple[str, str]]]:
        real, text = self._plan(params)
        action = "create a new note" if params.mode == "create" else "add this to the end of the note"
        return "Write this note?", [("File", _short(self.policy, real)), ("Action", action), ("Text", _preview(text))]

    def run(self, params: WriteNoteParams) -> ToolResult:
        real, text = self._plan(params)
        if params.mode == "create":
            _write(real, os.O_WRONLY | os.O_CREAT | os.O_EXCL, text + "\n")
        else:
            ending = real.read_bytes()[-1:] if real.stat().st_size else b"\n"
            _write(real, os.O_WRONLY | os.O_APPEND, ("" if ending == b"\n" else "\n") + "\n" + text + "\n")
        return ToolResult(data={"written": True, "file": str(real), "mode": params.mode},
                          audit={"file": str(real), "mode": params.mode, "chars": len(text)})  # fmt: skip

    def _plan(self, params: WriteNoteParams) -> tuple[Path, str]:
        real = _note_path(self.policy, params.path)
        text = _clean_text(params.text).strip()
        if not text:
            raise ToolError("invalid_arguments", "There is no text to write.")
        if params.mode == "create":
            if real.exists():
                raise ToolError("already_exists", "A note with that name already exists. Use append, or another name.")
            if not real.parent.is_dir():
                raise ToolError("not_found", "The folder for that note does not exist.")
        elif not real.is_file():
            raise ToolError("not_found", "That note does not exist.")
        return real, text


class ReplaceInNoteParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1, max_length=MAX_PATH_CHARS, description="The note's path.")
    find: str = Field(min_length=1, max_length=MAX_WRITE_CHARS, description="The exact text to replace. It must appear exactly once in the note: include enough of the surrounding words.")
    replace: str = Field(max_length=MAX_WRITE_CHARS, description="The new text. Empty removes the text.")


class ReplaceInNote(Tool):
    """Change one piece of text in a note in the user's notes folder: the exact text given is replaced
    by the new text. Only when the user asks for it. Read the note first so the text matches exactly.
    The user is shown both texts and asked for a yes first; a copy of the old note is kept.
    """

    name = "replace_in_note"
    level = PermissionLevel.CHANGE
    Params = ReplaceInNoteParams

    def __init__(self, policy: Policy, clock: Callable[[], datetime] | None = None, undo_dir: Path | None = None) -> None:
        self.policy = policy
        self._clock = clock or datetime.now
        self._undo_dir = Path(undo_dir) if undo_dir else default_audit_path(policy.home).parent / "undo"

    def describe(self, params: ReplaceInNoteParams) -> tuple[str, list[tuple[str, str]]]:
        real, _, _ = self._plan(params)
        return "Change this note?", [
            ("File", _short(self.policy, real)),
            ("Replace", _preview(params.find)),
            ("With", _preview(_clean_text(params.replace)) or "(nothing: the text is removed)"),
            ("Backup", "a copy of the note as it is now is kept in Mr. Kiri's state folder"),
        ]

    def run(self, params: ReplaceInNoteParams) -> ToolResult:
        real, old, new = self._plan(params)
        self._undo_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._undo_dir.chmod(0o700)
        backup = self._undo_dir / f"{self._clock():%Y%m%d-%H%M%S}-{real.name}"
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(old)
        _write(real, os.O_WRONLY | os.O_TRUNC, new)
        return ToolResult(data={"changed": True, "file": str(real)},
                          audit={"file": str(real), "backup": str(backup), "removed_chars": len(params.find)})  # fmt: skip

    def _plan(self, params: ReplaceInNoteParams) -> tuple[Path, str, str]:
        real = _note_path(self.policy, params.path)
        if not real.is_file():
            raise ToolError("not_found", "That note does not exist.")
        if real.stat().st_size > MAX_EDIT_BYTES:
            raise ToolError("invalid_arguments", "That note is too large for me to edit.")
        try:
            old = real.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            raise ToolError("invalid_arguments", "That note is not a text file I can edit.") from None
        count = old.count(params.find)
        if count == 0:
            raise ToolError("text_not_found", "That exact text is not in the note. Read the note and copy the text exactly.")
        if count > 1:
            raise ToolError("ambiguous", f"That text appears {count} times in the note. Include more of the surrounding words.")
        replacement = _clean_text(params.replace)
        if replacement == params.find:
            raise ToolError("invalid_arguments", "The new text is the same as the old text.")
        return real, old, old.replace(params.find, replacement, 1)
