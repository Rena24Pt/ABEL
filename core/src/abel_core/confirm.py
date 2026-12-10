"""Confirmers: how the user says yes or no to an action above the ``read`` level.

The contract (``ConfirmRequest``, ``Confirmer``) lives with the tool framework in
``tools/base.py``; this module has the implementations. The avatar will add its own in
phase 3 (a prompt in the chat box, answered over IPC).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TextIO

from abel_core.text import sanitize
from abel_core.tools.base import Confirmer, ConfirmRequest

__all__ = ["ConfirmRequest", "Confirmer", "DenyAll", "TerminalConfirmer"]


class DenyAll:
    """Says no to everything: for runs where nobody can be asked."""

    def confirm(self, request: ConfirmRequest) -> bool:
        return False


class TerminalConfirmer:
    """Shows the request in the terminal and asks ``[y/N]``. Enter, EOF and Ctrl-C mean No."""

    def __init__(self, input_fn: Callable[[str], str], out: TextIO) -> None:
        self._input = input_fn
        self._out = out

    def confirm(self, request: ConfirmRequest) -> bool:
        print(f"┌ Confirm: {sanitize(request.summary)}", file=self._out)
        for label, value in request.details:
            lines = sanitize(value).splitlines() or [""]
            print(f"│ {sanitize(label)}: {lines[0]}", file=self._out)
            for line in lines[1:]:
                print(f"│   {line}", file=self._out)
        try:
            answer = self._input("└ Go ahead? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            print(file=self._out)
            return False
        return answer.strip().lower() in ("y", "yes")
