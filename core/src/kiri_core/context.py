"""What "here" means: the folder the user is working in.

Set by the user (``/cd`` in the dev terminal; later, the folder of the window they are in).
Tools that take an optional folder fall back to it, so "what's the state of this repo?"
needs no path. The model never sets it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from kiri_core.permissions import PathDenied, Policy


@dataclass
class Context:
    cwd: Path | None = None  # a real path the permission engine allows, or None

    def change(self, policy: Policy, folder: str) -> Path:
        """Make ``folder`` the current folder. Raises ``ValueError`` with a message for the user."""
        try:
            real = policy.check_read(folder)
        except PathDenied as exc:
            raise ValueError(str(exc)) from None
        if not real.is_dir():
            raise ValueError("That is not a folder.")
        self.cwd = real
        return real
