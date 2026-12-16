"""ABEL's own tmux server: where the owner's terminals run, so that they outlive the core.

A server of its own (its socket, its settings), started with the first terminal as a transient user
service: systemd ends everything ``abel-core`` itself started when ``abel-core`` restarts.

Two habits of tmux shape this file. An argument that ends in ``;`` ends tmux's own command, so every
part of a program is ``quoted``. And ``-c FOLDER`` is expanded like a format, in which ``#(...)`` runs
a command: a folder is therefore given as the working directory of the call, never as an argument.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from abel_core.desk_store import DeskError

UNIT = "abel-terminals"
CONF = Path(__file__).with_name("tmux.conf")
ANSWER_S = 3.0
START_WAIT_S = 3.0
_SESSION = re.compile(r"abel-(t[1-9][0-9]{0,8})")
_SECRET = re.compile(r"KEY|TOKEN|SECRET|PASS", re.I)
_PANE = "#{session_name}\t#{pane_dead}\t#{pane_dead_status}\t#{pane_current_command}\t#{pane_current_path}"


def quoted(argument: str) -> str:
    """An argument as tmux takes it whole: a final ``;`` would end tmux's command."""
    return argument[:-1] + "\\;" if argument.endswith(";") else argument


def target(name: str) -> str:
    """Exactly this terminal: without the ``=``, t1 would also find t10."""
    return f"=abel-{name}:"


def plain_env() -> dict[str, str]:
    """The core's environment without what is secret, and without another tmux's."""
    return {key: value for key, value in os.environ.items() if key not in ("TMUX", "TMUX_PANE") and not _SECRET.search(key)}


@dataclass(frozen=True)
class Pane:
    name: str  # "t7"
    dead: bool
    code: int | None
    program: str
    folder: str


def _as_a_unit(argv: list[str]) -> None:
    subprocess.run(["/usr/bin/systemd-run", "--user", "--quiet", "--collect", f"--unit={UNIT}", "--description=ABEL: the owner's terminals", "--", *argv],
                   capture_output=True, text=True, timeout=ANSWER_S, env=plain_env(), check=False)  # fmt: skip


class Tmux:
    def __init__(self, socket: Path, launch: Callable[[list[str]], None] | None = None) -> None:
        self.socket = Path(socket)
        self._launch = launch or _as_a_unit

    def argv(self, *arguments: str) -> list[str]:
        return ["tmux", "-S", str(self.socket), "-f", str(CONF), *arguments]

    def _run(self, *arguments: str, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(self.argv(*arguments), capture_output=True, text=True, errors="replace", timeout=ANSWER_S, env=plain_env(), cwd=cwd, check=False)

    def ensure(self) -> None:
        """Start the server unless it is there."""
        try:
            if self._run("list-sessions").returncode == 0:
                return
            self.socket.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._launch(["tmux", "-D", *self.argv()[1:]])
            end = time.monotonic() + START_WAIT_S
            while time.monotonic() < end:
                if self._run("list-sessions").returncode == 0:
                    return
                time.sleep(0.02)
        except (OSError, subprocess.SubprocessError):
            pass
        raise DeskError("no_tmux", "The terminals' server (tmux) could not be started. Is tmux installed?")

    def panes(self) -> list[Pane] | None:
        """What runs. Empty without a server; None when tmux did not answer, which says nothing about the terminals."""
        try:
            done = self._run("list-panes", "-a", "-F", _PANE)
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode:
            gone = "no server running" in done.stderr or "No such file" in done.stderr or "no current" in done.stderr
            return [] if gone else None
        found = []
        for line in done.stdout.split("\n"):
            parts = line.split("\t", 4)
            if len(parts) == 5 and (session := _SESSION.fullmatch(parts[0])):
                found.append(Pane(session[1], parts[1] == "1", int(parts[2]) if parts[2].isdigit() else None, parts[3], parts[4]))
        return found

    def start(self, name: str, folder: str, program: list[str], size: tuple[int, int] = (100, 30)) -> None:
        if len(program) < 2:
            raise ValueError("tmux gives a program of one part to a shell")
        try:
            done = self._run("new-session", "-d", "-s", f"abel-{name}", "-x", str(size[0]), "-y", str(size[1]), "-e", f"ABEL_TERMINAL={name}",
                             "--", *map(quoted, program), cwd=folder)  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.") from None
        if done.returncode:
            raise DeskError("no_tmux", "The terminal could not be started.")

    def kill(self, name: str) -> None:
        try:
            self._run("kill-session", "-t", f"=abel-{name}")  # one that is gone already: an error we do not mind
        except (OSError, subprocess.SubprocessError):
            raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.") from None
