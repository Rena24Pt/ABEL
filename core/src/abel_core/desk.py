"""The desk: the owner's projects and their terminals, and the rules for them.

It puts together what there should be (desk_store.py) and what there is (tmux.py), and is all that
ipc.py talks to. Everything here is done because the owner clicked or typed it: no model has a tool,
a command or any other way to the desk, and nothing of a screen is kept, logged or given to one.
"""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

from abel_core.audit import AuditLog
from abel_core.desk_store import DeskError, DeskStore, Project, Terminal
from abel_core.terminal_stream import Line, TerminalStream
from abel_core.tmux import Late, Pane, Tmux, plain_env
from abel_core.windows import Windows

MAX_STREAMS = 4
TYPED_EVERY_S = 60.0
# The owner's terminal program, when their settings name none: the first that is installed.
TERMINALS = (("ghostty", "-e"), ("kitty",), ("foot",), ("alacritty", "-e"))


def login_shell() -> str:
    """From the user's account: ``$SHELL`` can be anything in a service."""
    shell = pwd.getpwuid(os.getuid()).pw_shell
    return shell if os.path.isabs(shell) and os.access(shell, os.X_OK) else "/bin/sh"


def usable(folder: str) -> str:
    """The folder itself, links followed."""
    real = os.path.realpath(folder) if folder else ""
    if not os.path.isabs(folder) or not os.path.isdir(real) or not os.access(real, os.R_OK | os.X_OK):
        raise DeskError("bad_folder", "That folder is not there, or cannot be opened.")
    return real


def _run(argv: list[str]) -> None:
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=plain_env())


class Desk:
    def __init__(self, store: DeskStore, tmux: Tmux, audit: AuditLog, shell: str | None = None, terminal: Sequence[str] | None = None,
                 run: Callable[[list[str]], None] = _run) -> None:  # fmt: skip
        self.store, self.tmux, self.audit = store, tmux, audit
        self.shell = shell or login_shell()
        self._terminal = tuple(terminal) if terminal else None
        self._run = run
        self.windows = Windows(self.shown_by)
        self._lock = threading.RLock()  # held by whatever changes rows or sessions
        self._streams: set[TerminalStream] = set()
        self._seen: dict[str, Pane] = {}  # as tmux last told it

    # --- what there is --------------------------------------------------------------------------

    def _look(self) -> dict[str, Pane] | None:
        """The panes by name, after telling the store of those that ended. None: tmux did not answer, and nothing is concluded."""
        panes = self.tmux.panes()
        if panes is None:
            return None
        found = {pane.name: pane for pane in panes}
        for row in self.store.terminals():
            pane = found.get(row.name)
            if row.ended is None and (pane is None or pane.dead):
                code = pane.code if pane else None
                self.store.ended(row.name, code)
                self.audit.log("terminal_end", terminal=row.name, code=code)
        self._seen = found
        return found

    def _state(self, row: Terminal, pane: Pane | None) -> str:
        if row.ended is not None:
            return "ended"
        at_prompt = pane is not None and pane.own and not row.command and pane.program == os.path.basename(self.shell)
        return "prompt" if at_prompt else "running"

    def view(self) -> dict[str, Any]:
        with self._lock:
            panes = self._look()
            rows = self.store.terminals()
            projects = self.store.projects()
            seen = self._seen
        known = {row.name for row in rows}

        def told(row: Terminal) -> dict[str, Any]:
            pane = seen.get(row.name)
            return {"id": row.name, "kind": row.kind, "title": row.title, "folder": row.folder, "command": row.command, "state": self._state(row, pane),
                    "program": pane.program if pane and row.ended is None else "", "started": row.started, "ended": row.ended, "code": row.code}  # fmt: skip

        return {
            "type": "desk", "away": panes is None,
            "projects": [{"id": project.id, "name": project.name, "folder": project.folder, "there": os.path.isdir(project.folder),
                          "terminals": [told(row) for row in rows if row.project == project.id]} for project in projects],
            "found": [{"id": pane.name, "program": pane.program} for pane in seen.values() if pane.name not in known],
        }  # fmt: skip

    # --- projects -------------------------------------------------------------------------------

    def project_new(self, folder: str, name: str = "") -> Project:
        with self._lock:
            project = self.store.add_project(usable(folder), name)
            self.audit.log("project_new", project=project.id)
            return project

    def project_forget(self, project: int) -> None:
        """Off the list, with its ended terminals. No file is touched."""
        with self._lock:
            self._look()
            rows = self.store.terminals(project)
            self.store.forget_project(project)
            for row in rows:
                self.tmux.kill(row.name)  # what is left of it: its last screen
            self.audit.log("project_forget", project=project)

    # --- terminals ------------------------------------------------------------------------------

    def _start(self, row: Terminal) -> None:
        # With a command the shell is interactive, so that the owner's aliases work; its end is the terminal's end.
        self.audit.log("terminal_start", terminal=row.name, kind=row.kind)  # first: nothing runs that is not logged
        self.tmux.ensure()
        self.tmux.start(row.name, row.folder, [self.shell, "-i", "-c", row.command] if row.command else [self.shell, "-l"])

    def terminal_new(self, project: int, title: str = "", command: str = "", folder: str | None = None) -> Terminal:
        """``folder``: the project's own when none is given."""
        with self._lock:
            self._look()  # those that ended make room
            own = next((one.folder for one in self.store.projects() if one.id == project), None)
            if own is None:
                raise DeskError("not_found", "There is no such project.")
            row = self.store.add_terminal(project, title, usable(folder or own), command)
            try:
                self._start(row)
            except Late:
                raise  # it stays on the list: the next look says whether it runs
            except Exception:
                self.store.drop(row.name)
                raise
            return row

    def terminal_in(self, folder: str) -> Terminal:
        """A shell in this folder (``abel term``), whose project is made if there is none."""
        with self._lock:
            real = usable(folder)
            project = self.store.project_at(real) or self.project_new(real)
            return self.terminal_new(project.id)

    def terminal_again(self, name: str) -> None:
        """An ended one, started as it was."""
        with self._lock:
            panes = self._look()
            row = self.store.terminal(name)
            if row.ended is None:
                raise DeskError("still_running", "That terminal has not ended.")
            if panes is None:
                raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.")
            usable(row.folder)
            self.store.room()
            self.tmux.kill(name)  # its last screen
            try:
                self._start(row)
            except Late:
                self.store.again(name)  # the next look says whether it runs
                raise
            self.store.again(name)

    def terminal_close(self, name: str, sure: bool = False) -> None:
        with self._lock:
            panes = self._look()
            row = self.store.terminal(name)
            if panes is None:
                raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.")
            pane = panes.get(name)
            if self._state(row, pane) == "running" and not sure:
                raise DeskError("still_running", f"{pane.program if pane else 'Something'} still runs in it.")
            self.tmux.kill(name)
            self.store.drop(name)
            if row.ended is None:
                self.audit.log("terminal_end", terminal=name, code=None)

    def terminal_rename(self, name: str, title: str) -> None:
        self.store.rename(name, title)

    def terminal_move(self, name: str, project: int) -> None:
        with self._lock:
            self.store.move(name, project)

    def terminal_like(self, name: str) -> Terminal:
        """Another one with the same folder and command."""
        with self._lock:
            row = self.store.terminal(name)
            return self.terminal_new(row.project, "", row.command, row.folder)

    def terminal_folder(self, name: str) -> None:
        """Open its folder in the owner's file manager."""
        folder = usable(self.store.terminal(name).folder)
        opener = shutil.which("xdg-open")
        if opener is None:
            raise DeskError("failed", "xdg-open is not installed.")
        self._run_apart([opener, folder])

    def _run_apart(self, argv: list[str]) -> None:
        apart = shutil.which("uwsm")  # a unit of its own: else it would end with the core
        self._run([*([apart, "app", "--"] if apart else []), *argv])

    def attach_argv(self, name: str) -> list[str]:
        return self.tmux.argv("attach-session", "-t", f"=abel-{name}")

    def terminal_outside(self, name: str) -> None:
        """Show it in the owner's own terminal program too."""
        if self._there(name).dead:
            raise DeskError("not_found", "That terminal has ended. You can open it again.")  # no key would leave it
        for program, *more in (self._terminal,) if self._terminal else TERMINALS:
            if path := shutil.which(program):
                break
        else:
            raise DeskError("no_terminal", "Your terminal program was not found. Name it in policy.toml: [assistant] terminal = [\"ghostty\", \"-e\"].")
        self._run_apart([path, *more, *self.attach_argv(name)])

    def shown_by(self) -> list[int]:
        """The processes that show one of these terminals in a window of the owner's own."""
        return self.tmux.clients()

    def _there(self, name: str) -> Pane:
        """It is one of ours, and tmux still has it (an ended one too: its last screen)."""
        self.store.terminal(name)
        panes = self.tmux.panes()
        if panes is None:
            raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.")
        pane = next((pane for pane in panes if pane.name == name), None)
        if pane is None:
            raise DeskError("not_found", "That terminal is gone. You can open it again.")
        return pane

    # --- streams --------------------------------------------------------------------------------

    def stream(self, name: str, line: Line, size: tuple[int, int]) -> None:
        """Show it over this connection until one side ends. Raises ``DeskError`` before anything is sent."""
        self._there(name)
        waiting, last = 0, 0.0

        def typed(count: int) -> None:
            nonlocal waiting, last
            waiting += count
            if waiting and (count == 0 or not last or time.monotonic() - last >= TYPED_EVERY_S):
                self.audit.log("terminal_typed", terminal=name, bytes=waiting)
                waiting, last = 0, time.monotonic()

        with self._lock:
            if len(self._streams) >= MAX_STREAMS:
                raise DeskError("full", f"{MAX_STREAMS} terminals are shown already.")
            stream = TerminalStream(self.tmux, name, line, size, typed)
            self._streams.add(stream)
        try:
            stream.run()
        finally:
            with self._lock:
                self._streams.discard(stream)
            typed(0)  # what was not told yet

    def close(self) -> None:
        """End the streams. The terminals go on."""
        with self._lock:
            streams = list(self._streams)
        for stream in streams:
            stream.close()
