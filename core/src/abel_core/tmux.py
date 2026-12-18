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
from abel_core.pages import clean

UNIT = "abel-terminals"
CONF = Path(__file__).with_name("tmux.conf")
ANSWER_S = 3.0
START_WAIT_S = 3.0
_SESSION = re.compile(r"abel-(t[1-9][0-9]{0,8})")
_SECRET = re.compile(r"KEY|TOKEN|SECRET|PASS", re.I)
_PANE = "#{session_name}\t#{pane_dead}\t#{pane_dead_status}\t#{pane_pid}\t#{pane_current_command}"  # nothing a program can put a line break into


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
    own: bool  # what it was started with is in front: its shell, and not something the shell runs


class Late(DeskError):
    """tmux was asked to start a terminal and did not say in time whether it did: it may still."""


def _in_front(pid: str) -> bool:
    try:
        stat = Path("/proc", pid, "stat").read_text(errors="replace")
        return stat.rpartition(")")[2].split()[5] == pid  # tpgid, the group in front of its terminal
    except (OSError, IndexError):
        return False


def _as_a_unit(argv: list[str]) -> None:
    subprocess.run(["/usr/bin/systemd-run", "--user", "--quiet", "--collect", f"--unit={UNIT}", "--description=ABEL: the owner's terminals", "--", *argv],
                   capture_output=True, text=True, timeout=ANSWER_S, env=plain_env(), check=False)  # fmt: skip


class Tmux:
    def __init__(self, socket: Path, launch: Callable[[list[str]], None] | None = None) -> None:
        self.socket = Path(socket)
        self._launch = launch or _as_a_unit

    def argv(self, *arguments: str) -> list[str]:
        # -u: without a UTF-8 locale tmux prints a tab as "_". -N: only ensure() starts a server, in its own unit.
        return ["tmux", "-u", "-N", "-S", str(self.socket), "-f", str(CONF), *arguments]

    def _run(self, *arguments: str, cwd: str | None = None, given: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(self.argv(*arguments), capture_output=True, text=True, errors="replace", timeout=ANSWER_S, env=plain_env(), cwd=cwd, input=given, check=False)

    def ensure(self) -> None:
        """Start the server unless it is there."""
        try:
            if self._run("list-sessions").returncode == 0:
                return
            self.socket.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._launch(["tmux", "-D", "-u", "-S", str(self.socket), "-f", str(CONF)])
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
        for line in done.stdout.removesuffix("\n").split("\n") if done.stdout else []:
            parts = line.split("\t", 4)
            if len(parts) != 5:
                return None  # not an answer we can read, so nothing is concluded from it
            if session := _SESSION.fullmatch(parts[0]):
                found.append(Pane(session[1], parts[1] == "1", int(parts[2]) if parts[2].isdigit() else None, clean(parts[4], 60), _in_front(parts[3])))
        return found

    def clients(self) -> list[int]:
        """The process ids of whoever is attached from outside (not by the core itself)."""
        try:
            done = self._run("list-clients", "-F", "#{client_control_mode} #{client_pid}")
        except (OSError, subprocess.SubprocessError):
            return []
        return [int(line[2:]) for line in done.stdout.split("\n") if line.startswith("0 ") and line[2:].isdigit()] if done.returncode == 0 else []

    def start(self, name: str, folder: str, program: list[str], size: tuple[int, int] = (100, 30), path: str = "", env: dict[str, str] | None = None) -> None:
        """``path``: its PATH, when the server's own will not do. ``env``: more of its environment."""
        if len(program) < 2:
            raise ValueError("tmux gives a program of one part to a shell")
        try:
            done = self._run("new-session", "-d", "-s", f"abel-{name}", "-x", str(size[0]), "-y", str(size[1]), "-e", f"ABEL_TERMINAL={name}", *(["-e", f"PATH={path}"] if path else []),
                             *[part for key, value in (env or {}).items() for part in ("-e", f"{key}={value}")],
                             "--", *map(quoted, program), cwd=folder)  # fmt: skip
        except subprocess.TimeoutExpired:
            raise Late("no_tmux", "The terminals' server (tmux) did not answer in time. The terminal may still start: look before you try again.") from None
        except (OSError, subprocess.SubprocessError):
            raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.") from None
        if done.returncode:
            raise DeskError("no_tmux", "The terminal could not be started.")

    def kill(self, name: str) -> None:
        try:
            done = self._run("kill-session", "-t", f"=abel-{name}")
            if done.returncode:
                remaining = self.panes()
                if remaining is None or any(pane.name == name for pane in remaining):
                    raise DeskError("no_tmux", "Cannot confirm that the terminal ended. Its entry was kept.")
        except (OSError, subprocess.SubprocessError):
            raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.") from None

    # --- a text for a program -------------------------------------------------------------------

    def _asked(self, *arguments: str, given: str = "") -> str | None:
        """What tmux answered; None when it did not do it."""
        try:
            done = self._run(*arguments, given=given)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    def takes_a_block(self, name: str) -> bool:
        """It lives, shows its end (nobody scrolls in it), and takes a pasted text as one block: else each line would be sent by itself."""
        return self._asked("display-message", "-p", "-t", target(name), "#{bracket_paste_flag} #{pane_in_mode} #{pane_dead}") == "1 0 0"

    def paste(self, name: str, text: str) -> None:
        """The text as one block, without a key after it. It is given on tmux's input: no process list shows it."""
        buffer = f"abel-{name}"
        if self._asked("load-buffer", "-b", buffer, "-", ";", "paste-buffer", "-p", "-r", "-d", "-b", buffer, "-t", target(name), given=text) is None:
            self._asked("delete-buffer", "-b", buffer)
            raise DeskError("no_tmux", "The text could not be put into the terminal. Look at its line before you try again.")

    def enter(self, name: str) -> bool:
        return self._asked("send-keys", "-t", target(name), "Enter") is not None

    def typed_outside(self, name: str) -> float:
        """When somebody last typed in it in a terminal of their own; 0 when none shows it."""
        told = self._asked("list-clients", "-t", f"=abel-{name}", "-F", "#{client_control_mode} #{client_activity}") or ""
        return max((float(line[2:]) for line in told.split("\n") if line.startswith("0 ") and line[2:].isdigit()), default=0.0)
