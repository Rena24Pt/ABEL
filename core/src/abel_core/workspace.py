"""The windows on the agents' screen (agents_screen.py), whose each one is, and closing one on the owner's click.

Only sway's window list and /proc are read; nothing is read from a window itself. Each window is given to its agent by
the marker in its process's environment, or in that of its first parent whose environment can be read.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from abel_core import markers
from abel_core.desk_store import MAX_NAME, DeskError
from abel_core.pages import clean
from abel_core.rest import SAFE_PATH, _run

MAX_WINDOWS = 60
_CAPTURE = re.compile(r"[0-9a-f]{1,64}")  # sway's foreign_toplevel_identifier: what grim -T takes
NAMES = {"claude-code": "Claude Code", "codex": "Codex"}


@dataclass(frozen=True)
class AgentWindow:
    id: int  # sway's container id
    capture: str
    program: str
    title: str
    width: int
    height: int
    focused: bool
    agent: str  # its agent's marker; "": not known whose


def _swaymsg(argv: list[str]) -> str | None:
    program = shutil.which("swaymsg", path=SAFE_PATH)
    return _run([program, *argv[1:]]) if program else None


class Workspace:
    def __init__(self, socket: Callable[[], str | None], run: Callable[[list[str]], str | None] = _swaymsg, proc: Path = Path("/proc")) -> None:
        self._socket = socket  # the agents' screen's SWAYSOCK; None while it does not run
        self._run, self._proc = run, proc
        self._windows: list[AgentWindow] = []
        # An outside agent's marker: its source, state, project. Reports come on the notice socket's threads, looks on the
        # desk's: it is only ever copied whole or changed one key at a time, never walked while it may change.
        self._heard: dict[str, tuple[str, str, str]] = {}

    def look(self) -> list[AgentWindow]:
        """The windows now, newest first."""
        socket = self._socket()
        nodes = self._nodes(socket) if socket else []
        found = []
        for one in nodes:
            pid, capture, rect = one.get("pid"), one.get("foreign_toplevel_identifier"), one.get("rect")
            if type(pid) is not int or type(one.get("id")) is not int or not isinstance(capture, str) or not _CAPTURE.fullmatch(capture) or not isinstance(rect, dict):
                continue
            program = one.get("app_id") or (one.get("window_properties") or {}).get("class") or ""
            found.append(AgentWindow(one["id"], capture, clean(program, 40), clean(one.get("name"), MAX_NAME), int(rect.get("width") or 0),
                                     int(rect.get("height") or 0), one.get("focused") is True, self._marker(pid)))  # fmt: skip
        self._windows = sorted(found, key=lambda window: window.id, reverse=True)[:MAX_WINDOWS]
        return self._windows

    def close(self, id: int, capture: str) -> str:
        """Ask this window to close, as its own close button would. Its program, for the log."""
        return self._action(id, capture, "kill")

    def focus(self, id: int, capture: str) -> str:
        return self._action(id, capture, "focus")

    def _action(self, id: int, capture: str, action: str) -> str:
        socket = self._socket()
        window = next((one for one in self.look() if one.id == id and one.capture == capture), None)
        if window is None or socket is None or socket != self._socket():
            raise DeskError("not_found", "That window is gone.")
        try:
            result = json.loads(self._run(["swaymsg", "-s", socket, "-r", f"[con_id={id}] {action}"]) or "")
        except ValueError:
            result = None
        if not isinstance(result, list) or not result or not all(isinstance(item, dict) and item.get("success") is True for item in result):
            raise DeskError("close_failed" if action == "kill" else "failed", "The screen did not confirm the window request.")
        return window.program

    def heard(self, agent: str, source: str, state: str, project: str) -> None:
        """An agent started outside ABEL reported its state through its hooks."""
        if markers.valid(agent) and agent.startswith("pid:"):
            self._heard[agent] = (source, state, project)

    def outside(self) -> list[dict]:
        """The agents started outside ABEL that have windows, from the last look."""
        told = []
        heard = self._heard.copy()
        for agent in sorted({window.agent for window in self._windows if window.agent.startswith("pid:")}):
            pid = agent[4:]
            source, state, project = heard.get(agent, ("", "", ""))
            cwd = self._read_link(pid)
            told.append({"agent": agent, "name": NAMES.get(source) or self._comm(pid), "project": project or (clean(cwd.name, MAX_NAME) if cwd else ""),
                         "state": state, "ended": not (self._proc / pid).exists()})  # fmt: skip
        gone = [agent for agent in heard if not (self._proc / agent[4:]).exists()]
        for agent in gone:
            self._heard.pop(agent, None)
        return told

    # --- what it goes by ------------------------------------------------------------------------

    def _nodes(self, socket: str) -> list[dict]:
        try:
            tree = json.loads(self._run(["swaymsg", "-s", socket, "-t", "get_tree"]) or "")
        except ValueError:
            return []
        found: list[dict] = []
        stack = [tree]
        while stack and len(found) < 4 * MAX_WINDOWS:
            one = stack.pop()
            if not isinstance(one, dict):
                continue
            if "pid" in one:
                found.append(one)
            stack.extend([*(one.get("nodes") or []), *(one.get("floating_nodes") or [])])
        return found

    def _marker(self, pid: int) -> str:
        """The first environment that can be read decides: a program that cleared the marker is nobody's."""
        seen: set[int] = set()
        for _ in range(32):
            if pid <= 1 or pid in seen:
                return ""
            seen.add(pid)
            try:
                environ = (self._proc / str(pid) / "environ").read_bytes()
            except OSError:
                try:
                    pid = int((self._proc / str(pid) / "stat").read_text(errors="replace").rpartition(")")[2].split()[1])
                except (OSError, ValueError, IndexError):
                    return ""
                continue
            for entry in environ.split(b"\0"):
                if entry.startswith(markers.NAME.encode() + b"="):
                    value = entry.partition(b"=")[2].decode(errors="replace")
                    return value if markers.valid(value) else ""
            return ""
        return ""

    def _comm(self, pid: str) -> str:
        try:
            return clean((self._proc / pid / "comm").read_text(errors="replace"), 30)
        except OSError:
            return ""

    def _read_link(self, pid: str) -> Path | None:
        try:
            return (self._proc / pid / "cwd").readlink()
        except OSError:
            return None
