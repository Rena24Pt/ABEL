"""How she got there: the steps of one request, as the chat window may show them.

Two kinds of step leave the core while she works: a piece of the model's thinking, and a tool call
that just ran. They are shown to the owner on their own screen and kept nowhere by the core: not in
the audit log (which gets only how long the thinking was), not in saved chats or notes, and never
sent back to a model.

What a tool step shows of its arguments is decided here, by one table: per tool, the names of the
arguments that may be shown. Places and switches are (a folder, a path, a file name, a repository,
a flag, a count); free text never is (a note's text, a fact, a reminder's text, a commit message, a
cloud task, a search text, a link). A tool that is not in the table shows its name only.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from abel_core.text import sanitize

MAX_THOUGHT_CHARS = 8000  # of thinking shown per request; the rest is cut with a note
MAX_ANSWER_CHARS = 12000  # of an answer shown while it is written; the whole answer comes at the end anyway
SEND_EVERY_S = 0.12  # pieces of thinking are gathered for this long before they are sent on
MAX_VALUE_CHARS = 80
MAX_ABOUT_CHARS = 200
MAX_LISTED = 3

SHOWN: dict[str, tuple[str, ...]] = {
    "find_files": ("name", "folder"),
    "search_text": ("folder",),  # the text looked for is free text
    "read_file": ("path",),
    "list_dir": ("folder",),
    "git_status": ("repo",),
    "git_diff": ("repo", "staged", "path"),
    "git_log": ("repo", "count"),
    "git_commit": ("repo", "files"),  # never the message
    "git_push": ("repo",),
    "open_path": ("path", "line"),
    "open_url": (),  # a link can carry anything in its address
    "open_app": ("name",),
    "open_note": ("name",),
    "list_apps": (),
    "system_status": (),
    "disk_usage": ("folder",),
    "top_apps": ("by",),
    "system_map": ("topic",),  # never what was searched for
    "add_note": (),
    "write_note": ("path", "mode"),
    "replace_in_note": ("path",),
    "remember": (),
    "forget": ("number",),
    "add_reminder": ("time", "date", "in_minutes"),  # never its text
    "cancel_reminder": ("id",),
    "list_reminders": (),
    "tunnel_status": (),
    "tunnel_switch": ("on",),
    "switch_brain": ("name",),
    "escalate_to_cloud": ("folders",),  # never the task or the reason
    "cloud": ("mode", "folders", "model"),
}


def _value(value: Any) -> str | None:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        text = " ".join(sanitize(value).split())
        return text if len(text) <= MAX_VALUE_CHARS else text[: MAX_VALUE_CHARS - 1] + "…"
    if isinstance(value, list):
        parts = [p for p in (_value(v) for v in value[:MAX_LISTED] if isinstance(v, str)) if p]
        if parts:
            return ", ".join(parts) + (f" and {len(value) - MAX_LISTED} more" if len(value) > MAX_LISTED else "")
    return None


def shown(tool: str, arguments: str) -> str:
    """What a step may say about this call: the allowed arguments, as ``name: value`` parts."""
    names = SHOWN.get(tool, ())
    if not names:
        return ""
    try:
        given = json.loads(arguments)
    except (ValueError, TypeError):
        return ""
    if not isinstance(given, dict):
        return ""
    parts = [f"{name}: {text}" for name in names if (text := _value(given.get(name))) is not None]
    return " · ".join(parts)[:MAX_ABOUT_CHARS]


class Thoughts:
    """Gathers the pieces of thinking of one request and hands them on in small batches, up to the
    limit. ``tell`` gets each step; whatever it raises is its own trouble, never the request's."""

    def __init__(self, request_id: str, tell: Callable[[dict[str, Any]], None], clock: Callable[[], float] = time.monotonic,
                 thinking: bool = True) -> None:  # fmt: skip
        self._request, self._tell, self._clock = request_id, tell, clock
        self._thinking = thinking  # False: thoughts and tools are counted, not told (the owner switched them off)
        self._saying: list[str] = []
        self._said = 0  # characters of the answer told in this turn of the model
        self._said_at = 0.0
        self._waiting: list[str] = []
        self._sent_at = 0.0
        self.chars = 0  # of thinking seen in this request, shown or not
        self._shown = 0
        self._cut = False

    def add(self, piece: str) -> None:
        if not isinstance(piece, str) or not piece:
            return
        self.chars += len(piece)
        if self._cut or not self._thinking:
            return
        self._waiting.append(piece)
        if self._clock() - self._sent_at >= SEND_EVERY_S:
            self.flush()

    def flush(self) -> None:
        if not self._waiting:
            return
        text, self._waiting = "".join(self._waiting), []
        room = MAX_THOUGHT_CHARS - self._shown
        cut = len(text) > room
        text = text[:room]
        self._shown += len(text)
        self._sent_at = self._clock()
        step: dict[str, Any] = {"kind": "thought", "text": sanitize(text)}
        if cut:
            step["cut"] = self._cut = True
        self.step(step)

    def say(self, piece: str) -> None:
        """A piece of what the model writes as its answer, as it comes. Shown only: the answer that
        counts is the whole one at the end."""
        if not isinstance(piece, str) or not piece:
            return
        self.flush()  # what she thought before it comes first
        self._saying.append(piece)
        if self._clock() - self._said_at >= SEND_EVERY_S:
            self.flush_said()

    def flush_said(self) -> None:
        if not self._saying:
            return
        text, self._saying = "".join(self._saying), []
        text = text[: max(0, MAX_ANSWER_CHARS - self._said)]
        self._said_at = self._clock()
        if text:
            self._said += len(text)
            self.step({"kind": "answer", "text": sanitize(text)})

    def unsay(self) -> None:
        """What was written in this turn was not the answer after all (the model went on to call a
        tool): whoever shows it takes it away again."""
        self._saying = []
        if self._said:
            self._said = 0
            self.step({"kind": "answer", "text": "", "reset": True})

    def tool(self, name: str, arguments: str, ok: bool, seconds: float) -> None:
        self.flush()
        if not self._thinking:
            return
        self.step({"kind": "tool", "tool": sanitize(name)[:60], "ok": bool(ok), "ms": max(0, int(seconds * 1000)), "about": shown(name, arguments)})

    def step(self, step: dict[str, Any]) -> None:
        try:
            self._tell({"request_id": self._request, **step})
        except Exception:  # noqa: BLE001, S110  (showing a step must never cost the answer)
            pass
