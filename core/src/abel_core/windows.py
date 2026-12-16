"""The owner's terminals in other windows: a list of them, and going to one.

A terminal that runs elsewhere cannot be moved into tmux, but it can be found. Only the compositor's
window list and /proc are read (a window's program and title, a shell's folder); nothing is read from
the window itself and nothing can be sent to it.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from abel_core.desk_store import MAX_NAME, DeskError
from abel_core.pages import clean
from abel_core.rest import SAFE_PATH, _run

MAX_WINDOWS = 60
# Window classes of terminal programs, and what they are called here.
TERMINALS = {
    "com.mitchellh.ghostty": "ghostty", "kitty": "kitty", "foot": "foot", "footclient": "foot", "alacritty": "alacritty",
    "org.wezfurlong.wezterm": "wezterm", "org.gnome.console": "console", "org.gnome.ptyxis": "ptyxis", "org.gnome.terminal": "terminal",
    "org.kde.konsole": "konsole",
}  # fmt: skip
OWN, OWN_CLASS = "app", "dev.abel.avatar"  # ABEL's own window, gone to when its key is pressed somewhere else
_ADDRESS = re.compile(r"0x[0-9a-f]{1,16}")


@dataclass(frozen=True)
class Window:
    id: str  # its address: "0x55a1..."
    name: str
    program: str
    workspace: str
    here: bool = False  # its folder is known for sure, so a terminal can be opened there


@dataclass(frozen=True)
class _Process:
    pid: int
    parent: int
    terminal: bool  # it has one to run in
    front: int  # the group in front of that terminal


def _hyprctl(argv: list[str]) -> str | None:
    program = shutil.which("hyprctl", path=SAFE_PATH)
    return _run([program, *argv[1:]]) if program else None


class Windows:
    def __init__(self, shown: Callable[[], Iterable[int]], run: Callable[[list[str]], str | None] = _hyprctl, proc: Path = Path("/proc"),
                 home: Path | None = None) -> None:  # fmt: skip
        self._shown = shown  # the processes that show a terminal of ABEL's
        self._run, self._proc, self._home = run, proc, home or Path.home()

    def look(self) -> list[Window]:
        clients = self._clients()
        if not clients:
            return []
        processes = self._processes()
        ours = {above for pid in self._shown() for above in self._above(pid, processes)}
        found = []
        for client in clients:
            pid, alone = client["pid"], sum(other["pid"] == client["pid"] for other in clients) == 1
            if alone and pid in ours:
                continue  # one of ABEL's terminals, shown there: it is on the list already
            kind = TERMINALS[client["class"].lower()]
            shell = self._shell(pid, processes) if alone else None
            folder = self._folder(shell.pid) if shell else ""
            front = self._name(shell.front) if shell and folder else ""
            workspace = client.get("workspace")
            found.append(Window(client["address"], folder or clean(client.get("title"), MAX_NAME) or kind, front or kind,
                                clean(workspace.get("name"), 20) if isinstance(workspace, dict) else "", bool(folder)))  # fmt: skip
        return found

    def folder(self, window: str) -> str:
        """Where the shell in this window is."""
        if window not in {one.id for one in self.look()}:
            raise DeskError("not_found", "That window is gone.")
        clients = self._clients()
        pids = [one["pid"] for one in clients if one["address"] == window]
        shell = self._shell(pids[0], self._processes()) if pids and sum(one["pid"] == pids[0] for one in clients) == 1 else None
        if shell and (folder := self._cwd(shell.pid)):
            return str(folder)
        raise DeskError("bad_folder", "The folder of that window is not known: it shows several shells, or none.")

    def go(self, window: str) -> None:
        """Give this window the focus. The address becomes part of a line of Lua: only one that was just seen."""
        if window == OWN:
            window = next((one["address"] for one in self._listed() if one["class"].lower() == OWN_CLASS), "")
            if not window:
                raise DeskError("not_found", "That window is gone.")
        elif not _ADDRESS.fullmatch(window) or window not in {one.id for one in self.look()}:
            raise DeskError("not_found", "That window is gone.")
        self._run(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{window}" }})'])

    # --- what it goes by ------------------------------------------------------------------------

    def _clients(self) -> list[dict]:
        return [client for client in self._listed() if client["class"].lower() in TERMINALS][:MAX_WINDOWS]

    def _listed(self) -> list[dict]:
        try:
            listed = json.loads(self._run(["hyprctl", "-j", "clients"]) or "")
        except ValueError:
            return []
        if not isinstance(listed, list):
            return []

        def usable(client: object) -> bool:
            return (isinstance(client, dict) and isinstance(client.get("address"), str) and _ADDRESS.fullmatch(client["address"]) is not None
                    and type(client.get("pid")) is int and isinstance(client.get("class"), str))  # fmt: skip

        return [client for client in listed if usable(client)]

    def _processes(self) -> dict[int, _Process]:
        found = {}
        for entry in self._proc.glob("[0-9]*/stat"):
            try:
                pid = int(entry.parent.name)
                parts = entry.read_text(errors="replace").rpartition(")")[2].split()
                found[pid] = _Process(pid, int(parts[1]), parts[4] != "0", int(parts[5]))
            except (OSError, ValueError, IndexError):
                continue  # it has ended meanwhile
        return found

    @staticmethod
    def _shell(pid: int, processes: dict[int, _Process]) -> _Process | None:
        """The one shell this process shows; None when there are several, for which is seen cannot be told."""
        shells = [one for one in processes.values() if one.parent == pid and one.terminal]
        return shells[0] if len(shells) == 1 else None

    @staticmethod
    def _above(pid: int, processes: dict[int, _Process]) -> set[int]:
        seen: set[int] = set()
        while pid in processes and pid not in seen:
            seen.add(pid)
            pid = processes[pid].parent
        return seen

    def _cwd(self, pid: int) -> Path | None:
        """None when it has ended, or when the folder's name is no text (it could not be kept or sent)."""
        try:
            folder = (self._proc / str(pid) / "cwd").readlink()
            str(folder).encode()
        except (OSError, UnicodeEncodeError):
            return None
        return folder

    def _folder(self, pid: int) -> str:
        folder = self._cwd(pid)
        if folder is None:
            return ""
        return "~" if folder == self._home else clean(folder.name or "/", MAX_NAME)

    def _name(self, pid: int) -> str:
        try:
            return clean((self._proc / str(pid) / "comm").read_text(errors="replace"), 30)
        except OSError:
            return ""
