"""Other agents' sessions that ABEL mirrors: a coding agent (Claude Code, Codex, Antigravity) at work somewhere
on this PC reports what it is doing, and she shows it.

Only a *state* is reported, by the agent's own hooks through ``abel session EVENT``: that it is
working, that it waits for the user, that it is done, that it failed, that it is gone. Never what
it is working on beyond the name of the project folder: no prompt, no output, no file.

``Sessions`` keeps the table and decides what is worth telling the user:

- **waits for you** is always told (that is the point of mirroring);
- **done** only after a stretch of real work: an agent answers many small questions in a session,
  and "done" after each would be noise;
- **failed** is told.

Everything here is arithmetic on what was reported; nothing reads another program's files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STATES = ("working", "waiting", "done", "error", "gone")
SOURCES = {"claude-code": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}
WORTH_TELLING_S = 45.0  # "done" is announced only after at least this much work
FORGET_AFTER_S = 2 * 60 * 60.0  # a session not heard from for this long is dropped
MAX_SESSIONS = 20
_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


def clean_project(name: object) -> str:
    """A project's folder name as it may be shown: one short plain word or two."""
    if not isinstance(name, str):
        return "a project"
    plain = "".join(c for c in name if c.isprintable() and c not in "\n\r\t/\\").strip()
    return plain[:40] or "a project"


@dataclass
class Session:
    source: str
    project: str
    state: str
    since: float  # when it entered this state
    seen: float  # when it was last heard from
    work_began: float | None = None


class Sessions:
    def __init__(self) -> None:
        self._table: dict[tuple[str, str], Session] = {}

    def forget_terminal(self, name: str) -> None:
        """A reopened pane must not inherit the previous launch's timer or last notice."""
        for source in SOURCES:
            self._table.pop((source, name), None)

    def state(self, source: str, session_id: str) -> str:
        known = self._table.get((source, session_id))
        return known.state if known else "unknown"

    def update(self, source: str, session_id: str, state: str, project: object, now: float) -> str | None:
        """Take one report. Returns what to tell the user, or None when it is not worth a word."""
        stopped = source == "antigravity" and state == "stopped"
        if source not in SOURCES or (state not in STATES and not stopped) or not isinstance(session_id, str) or not _ID_RE.fullmatch(session_id):
            return None
        self._forget(now)
        key = (source, session_id)
        known = self._table.get(key)
        who, where = SOURCES[source], clean_project(project) if known is None or project else known.project
        if state == "gone":
            self._table.pop(key, None)
            return None
        if known is None:
            if len(self._table) >= MAX_SESSIONS:
                return None
            known = self._table[key] = Session(source, where, "done", now, now)
        was = known.state
        known.project, known.seen = where, now
        if state == was or (source == "antigravity" and was in ("error", "stopped") and state == "done"):
            return None
        worked = now - known.work_began if known.work_began is not None else 0.0
        known.state, known.since = state, now
        if state == "working":
            if was != "waiting":  # coming back from a question is the same piece of work
                known.work_began = now
            return None
        if state == "waiting":
            return f"{who} in {where} needs your OK."
        known.work_began = None
        if stopped:
            return None
        if state == "error":
            return f"{who} in {where} stopped with an error."
        return f"{who} in {where} is done." if was in ("working", "waiting") and worked >= WORTH_TELLING_S else None

    def _forget(self, now: float) -> None:
        for key in [k for k, s in self._table.items() if now - s.seen > FORGET_AFTER_S]:
            del self._table[key]

    def counts(self, now: float) -> tuple[int, int]:
        """(how many are working, how many wait for the user)."""
        self._forget(now)
        states = [s.state for s in self._table.values()]
        return states.count("working"), states.count("waiting")

    def line(self, now: float) -> str:
        """One line for the chat box: who is doing what right now. Empty when nobody is at work."""
        self._forget(now)
        waiting = [s for s in self._table.values() if s.state == "waiting"]
        working = [s for s in self._table.values() if s.state == "working"]
        parts = [f"{SOURCES[s.source]} in {s.project} needs your OK" for s in waiting[:3]]
        parts += [f"{SOURCES[s.source]} is working in {s.project}" for s in working[:3]]
        extra = len(waiting) + len(working) - len(parts)
        return " · ".join(parts) + (f" · and {extra} more" if extra > 0 else "")
