"""What "here" means: the folder the user is working in.

Set by the user (``/cd`` in the dev terminal; later, the folder of the window they are in).
Tools that take an optional folder fall back to it, so "what's the state of this repo?"
needs no path. The model never sets it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from abel_core.permissions import PathDenied, Policy


MAX_RECENT_FOLDERS = 8
_MAX_LINE_CHARS = 4096
RECENT_FILE_BYTES = (MAX_RECENT_FOLDERS + 1) * (_MAX_LINE_CHARS + 1)  # more is never needed: a file made larger by hand is read so far


@dataclass
class Context:
    cwd: Path | None = None  # a real path the permission engine allows, or None
    # Where the folders used lately are kept across restarts (one path per line); None: not kept.
    recent_file: Path | None = None
    _visited: list[Path] = field(default_factory=list, repr=False)  # newest first, the current one included

    def __post_init__(self) -> None:
        if self.recent_file is None:
            return
        try:
            with self.recent_file.open("rb") as handle:
                lines = handle.read(RECENT_FILE_BYTES).decode("utf-8", "replace").splitlines()  # a cut character spoils one line, not all
        except (OSError, UnicodeError):
            return
        for line in lines:
            if line and len(line) <= _MAX_LINE_CHARS and os.path.isabs(line) and Path(line) not in self._visited:
                self._visited.append(Path(line))
        del self._visited[MAX_RECENT_FOLDERS + 1 :]

    def recent_folders(self, policy: Policy) -> list[Path]:
        """The folders used lately, newest first, without the current one. What was written down is
        checked again now: a folder that is gone, or no longer allowed, is not offered."""
        found: list[Path] = []
        for path in self._visited:
            try:
                real = policy.check_read(str(path))
            except PathDenied:
                continue
            if real.is_dir() and real != self.cwd and real not in found:
                found.append(real)
        return found[:MAX_RECENT_FOLDERS]

    def _remember(self, folder: Path) -> None:
        self._visited = [folder, *(p for p in self._visited if p != folder)][: MAX_RECENT_FOLDERS + 1]
        if self.recent_file is None:
            return
        try:  # a convenience: failing to write it down is never an error for the user
            self.recent_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            scratch = self.recent_file.with_name(self.recent_file.name + ".new")
            fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write("".join(f"{p}\n" for p in self._visited if "\n" not in str(p)))
            os.replace(scratch, self.recent_file)
        except OSError:
            pass

    def change(self, policy: Policy, folder: str) -> Path:
        """Make ``folder`` the current folder. Raises ``ValueError`` with a message for the user."""
        try:
            real = policy.check_read(folder)
        except PathDenied as exc:
            raise ValueError(str(exc)) from None
        if not real.is_dir():
            raise ValueError("That is not a folder.")
        self.cwd = real
        self._remember(real)
        return real
