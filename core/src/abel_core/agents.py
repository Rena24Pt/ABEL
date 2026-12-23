"""Which coding agents the owner can start in a terminal, and how each is started.

``agents.toml`` (beside brains.toml) changes these or adds one. What is in it is the owner's: no model reads
or writes it. guest.py builds a separate filesystem and network namespace for each launch.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any

from abel_core.desk_store import DeskError
from abel_core.objectives import KINDS
from abel_core.sessions import SOURCES
from abel_core.tmux import plain_env

SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")  # a conversation's id as it may become an argument: never an option
MAX_FIRST = 12_000  # bytes of a first prompt: a command of tmux's holds 16 KB in all
_KEY = re.compile(r"[a-z][a-z0-9_-]{0,19}")


@dataclass(frozen=True)
class AgentKind:
    key: str
    name: str
    program: str
    source: str | None = None  # what its hooks call themselves; None: it reports nothing
    prompt: tuple[str, ...] | None = None  # goes before a first prompt; None: it takes none
    resume: tuple[str, ...] | None = None  # goes before a conversation's id; None: it cannot go on with one
    brain: str | None = None  # its profile in brains.toml: only that can open a local-only folder to it
    kinds: tuple[str, ...] = KINDS  # the kinds of objective the owner hands it


BUILT_IN = {
    kind.key: kind
    for kind in (
        AgentKind("claude", "Claude Code", "claude", "claude-code", (), ("--resume",)),
        AgentKind("codex", "Codex", "codex", "codex", (), ("resume",)),
        AgentKind("agy", "Antigravity", "agy", "antigravity", ("--prompt-interactive",), ("--conversation",)),  # no hook of its says that it asks something
    )
}


def default_path(home: Path) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(xdg) if os.path.isabs(xdg) else home / ".config") / "abel" / "agents.toml"


def load(path: Path) -> dict[str, AgentKind]:
    """The agents there are. Raises ``DeskError`` for a file that cannot be used: it is never half used."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return dict(BUILT_IN)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise DeskError("bad_agents", f"agents.toml cannot be read: {exc}") from None
    found = dict(BUILT_IN)
    for key, table in data.items():
        if not _KEY.fullmatch(key) or not isinstance(table, dict):
            raise DeskError("bad_agents", f"agents.toml: [{key[:30]}] is not the name of an agent.")
        if key not in found and "program" not in table:
            raise DeskError("bad_agents", f"agents.toml: [{key}] needs a program.")
        known = found.get(key) or AgentKind(key, key.capitalize(), "")
        found[key] = replace(known, **{name: _value(key, name, value) for name, value in table.items()})
    return found


def _value(key: str, name: str, value: Any) -> Any:
    def wrong(what: str) -> DeskError:
        return DeskError("bad_agents", f"agents.toml: {name} of [{key}] {what}.")

    if name not in {field.name for field in fields(AgentKind)} - {"key"}:
        raise wrong("is not a setting")
    if name in ("prompt", "resume"):
        if value is False:
            return None
        if not isinstance(value, list) or not all(isinstance(one, str) and one and one.isprintable() for one in value):
            raise wrong("is a list of arguments, or false")
        return tuple(value)
    if name == "kinds":
        if not isinstance(value, list) or not value or not all(one in KINDS for one in value):
            raise wrong(f"is a list of {', '.join(KINDS)}")
        return tuple(dict.fromkeys(value))
    if name in ("source", "brain") and value is False:
        return None
    if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 200:
        raise wrong("is one line of text")
    if name == "source" and value not in SOURCES:
        raise wrong(f"is one of {', '.join(SOURCES)}, or false")
    return value.strip()


class States:
    """What each agent is doing, as its own hooks say. Kept in memory only: after a restart of the core nothing is
    known until the next report, because an old "done" could stand over an open question by then."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._of: dict[str, tuple[str, float]] = {}
        self._session: dict[str, list[str]] = {}  # its conversations, oldest first: the last one's reports count
        self._typed: set[str] = set()
        self._began: dict[str, float] = {}  # when its last turn began

    def started(self, name: str) -> None:
        with self._lock:
            self._of[name] = ("starting", time.time())
            self._session.pop(name, None)
            self._typed.discard(name)
            self._began[name] = time.time()

    def silent(self, name: str) -> None:
        """It has no hooks to report with: all that is known is that it runs."""
        with self._lock:
            self._of[name] = ("running", time.time())

    def report(self, name: str, session: str, event: str) -> str | None:
        """Take one report; returns the new state, or None when it does not count.

        A terminal belongs to the first conversation that reports, until that one is gone: an agent started
        by another one inherits the terminal's name, and its "done" says nothing about the one the owner sees.
        But a "gone" can be missing (lost, or never sent), so another one that begins to work while this one
        is idle is believed, until the older one is heard from again."""
        with self._lock:
            before = self._of.get(name, ("", 0.0))[0]
            known = self._session.setdefault(name, [session])
            newcomer = session not in known
            if newcomer:
                if before in ("working", "waiting") or event not in ("working", "waiting"):
                    return None
                known.append(session)
            elif event == "gone" and session != known[-1]:
                known.remove(session)  # late: the next one is at work already
                return None
            del known[known.index(session) + 1:]
            if event == "gone":  # and its terminal lives: the owner began another conversation in it
                del self._session[name]
                event = "starting"
            if event == "working" and before in ("starting", "done", "error", "stopped") and not newcomer:  # a turn begins: its line was sent
                self._typed.discard(name)  # (after a tool or a question it goes on, which says nothing about the line)
                self._began[name] = time.time()
            if before != event:
                self._of[name] = (event, time.time())
            return event

    def repeats(self, name: str, session: str, event: str) -> bool:
        """It says "working" again, as after each tool: nothing to do and nothing to count."""
        with self._lock:
            return event == "working" and self._of.get(name, ("",))[0] == event and self._session.get(name, [""])[-1] == session

    def lost(self, name: str) -> None:
        """A report was dropped, so what stands here may be wrong."""
        with self._lock:
            if name in self._of and self._of[name][0] != "conflict":
                self._of[name] = ("unknown", time.time())

    def conflict(self, name: str) -> None:
        with self._lock:
            self._of[name] = ("conflict", time.time())

    def of(self, name: str) -> tuple[str, float]:
        with self._lock:
            return self._of.get(name, ("unknown", 0.0))

    def forget(self, name: str) -> None:
        with self._lock:
            self._of.pop(name, None)
            self._session.pop(name, None)
            self._typed.discard(name)
            self._began.pop(name, None)

    def typed(self, name: str) -> None:
        with self._lock:
            self._typed.add(name)

    def half_typed(self, name: str, outside: float = 0.0) -> bool:
        """The owner typed in it since its last turn began: here, or at ``outside`` (tmux's whole second) in a terminal of their own.
        Also true when no turn was seen to begin, as after a restart of the core: nobody knows then."""
        with self._lock:
            return name in self._typed or name not in self._began or outside >= self._began[name]


def login_path(shell: str) -> str:
    """PATH as the owner's login shell sets it: the core's own, a service's, lacks what their profile adds."""
    found = ""
    try:
        done = subprocess.run([shell, "-l", "-c", "/usr/bin/env"], capture_output=True, stdin=subprocess.DEVNULL, text=True, errors="replace", timeout=5,
                              env=plain_env(), start_new_session=True, check=False)  # fmt: skip
        found = next((line[5:] for line in reversed(done.stdout.split("\n")) if line.startswith("PATH=")), "")
    except (OSError, subprocess.SubprocessError):
        pass
    parts = (found or os.environ.get("PATH", "/usr/bin:/bin")).split(":")
    own = str(Path.home() / ".local" / "bin")
    return ":".join(part for part in (parts if own in parts else [own, *parts]) if os.path.isabs(part))


def found_at(kind: AgentKind, path: str) -> str | None:
    return shutil.which(kind.program, path=path)


def _loses_a_prompt(program: str) -> str:
    """The version of an Antigravity before 1.5.32, else "". Those begin a first prompt before the owner trusts the folder, in a
    conversation that has no project (its changelog, and tried on 1.5.31); every branch of its own is a new folder."""
    try:
        done = subprocess.run([program, "--version"], cwd="/", stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    found = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", done.stdout.strip())
    return found[0] if found and tuple(map(int, found.groups())) < (1, 5, 32) else ""


def resumable(session: str) -> bool:
    return session != "default" and SESSION.fullmatch(session) is not None


def argv(kind: AgentKind, path: str, prompt: str = "", resume: str | None = None) -> list[str]:
    """The inner command, only for use by protected()."""
    # None starts a new terminal. An empty string on Open again means no ID was saved.
    if resume is not None and (kind.key == "agy" or kind.source == "antigravity"):
        if not resumable(resume):
            raise DeskError("not_ready", "No usable Antigravity conversation ID was saved. Nothing was started. "
                            "Keep this terminal and its folder. To recover manually, start a separate Antigravity agent "
                            "in the same folder and use /resume only if you can identify the exact conversation.")
        if kind.resume != BUILT_IN["agy"].resume:
            raise DeskError("not_ready", "Antigravity needs --conversation to reopen this exact ID. Check resume in agents.toml. Nothing was started.")
    program, bwrap = found_at(kind, path), shutil.which("bwrap")
    if program is None:
        raise DeskError("no_agent", f"{kind.name} ({kind.program}) is not installed.")
    if bwrap is None:
        raise DeskError("no_agent", "bubblewrap (bwrap) is not installed, so an agent could reach ABEL's own sockets.")
    more: list[str] = []
    if resume and kind.resume is not None and SESSION.fullmatch(resume):
        more = [*kind.resume, resume]
    elif prompt:
        if kind.prompt is None:
            raise DeskError("bad_text", f"{kind.name} takes no first prompt from here: type it in its terminal.")
        if len(prompt.encode()) > MAX_FIRST:
            raise DeskError("bad_text", "That is too long to start with. Start the agent, then send it the text.")
        if kind.source == "antigravity" and (old := _loses_a_prompt(program)):
            raise DeskError("no_agent", f"Antigravity {old} loses a first prompt in a folder it does not know yet. Run `agy update` in a terminal (1.5.32 or newer), then try again.")
        more = [*kind.prompt, prompt]
    return [program, *more]


def protected(key: str, repo: str, program: list[str]) -> list[str]:
    from abel_core.bridge import binary

    slirp = binary("slirp4netns")
    if not os.access(slirp, os.X_OK) or not os.access("/usr/bin/bwrap", os.X_OK):
        raise DeskError("no_agent", "Protected agents need bubblewrap and slirp4netns.")
    return [sys.executable, "-I", str(Path(__file__).with_name("guest.py")), key, str(slirp), repo, *program]
