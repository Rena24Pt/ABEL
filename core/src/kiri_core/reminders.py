"""Reminders that survive a reboot: a persistent systemd user timer per reminder.

A reminder is three things:

- a JSON file in Mr. Kiri's state folder with the text and the due time;
- ``kiri-reminder-<id>.timer`` (``OnCalendar=`` the due time, ``Persistent=true``);
- ``kiri-reminder-<id>.service``, which runs ``python -m kiri_core.reminders fire <id>``.

``Persistent=true`` is the point: a reminder that came due while the PC was off, or while
the user was logged out, fires at the next login instead of being lost.

The unit files are a fixed template plus the id and two paths (escaped for systemd). **The
reminder's text never goes into a unit file**: it stays in the JSON file as data, so nothing
the model writes can become part of a systemd unit. When a reminder fires it sends a desktop
notification (over D-Bus with ``busctl``, which every systemd system has), then removes its
own units and file. When Mr. Kiri is running, the reminder is said by him instead (the avatar
comes over and shows it); the desktop notification is what happens when he is not there. If
neither can be shown, the reminder is kept and listed as overdue.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from kiri_core.audit import AuditError, AuditLog, default_audit_path
from kiri_core.tools.base import ToolError

SAFE_PATH = "/usr/bin:/bin"
_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_SESSION_ENV = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")


@dataclass(frozen=True)
class Reminder:
    id: str
    text: str
    due: datetime


def _quote(argument: str) -> str:
    """One argument for a systemd ``ExecStart=`` line: quoted, with %, $ and quotes made literal."""
    escaped = argument.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


class Reminders:
    def __init__(
        self,
        *,
        state_dir: Path | None = None,
        unit_dir: Path | None = None,
        python: str | None = None,
        systemctl: Path | str | None = None,
        busctl: Path | str | None = None,
        clock: Callable[[], datetime] | None = None,
        say: Callable[[str], bool] | None = None,
    ) -> None:
        config_home = os.environ.get("XDG_CONFIG_HOME", "")
        self.state_dir = Path(state_dir) if state_dir else default_audit_path().parent / "reminders"
        self.unit_dir = Path(unit_dir) if unit_dir else (
            Path(config_home) if os.path.isabs(config_home) else Path.home() / ".config"
        ) / "systemd" / "user"  # fmt: skip
        self.python = python or sys.executable
        self._systemctl = systemctl
        self._busctl = busctl
        self.clock = clock or datetime.now
        # How a due reminder is said through Mr. Kiri himself (True: he showed it). None: only the
        # desktop notification. ``fire`` sets the real one; the tools never need it.
        self._say = say

    # --- public --------------------------------------------------------------------

    def add(self, text: str, due: datetime) -> Reminder:
        reminder = Reminder(uuid.uuid4().hex[:12], text, due.replace(microsecond=0))
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state_dir.chmod(0o700)
        self.unit_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._file(reminder.id), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"id": reminder.id, "text": text, "due": reminder.due.isoformat(),
                       "created": self.clock().replace(microsecond=0).isoformat()}, handle)  # fmt: skip
        description = f"Mr. Kiri reminder {reminder.id}"
        self._unit(reminder.id, "timer").write_text(
            f"[Unit]\nDescription={description}\n\n"
            f"[Timer]\nOnCalendar={reminder.due:%Y-%m-%d %H:%M:%S}\nPersistent=true\nAccuracySec=1s\n\n"
            "[Install]\nWantedBy=timers.target\n"
        )
        command = " ".join([_quote(self.python), "-m", "kiri_core.reminders", "fire", reminder.id,
                            "--state", _quote(str(self.state_dir)), "--units", _quote(str(self.unit_dir))])  # fmt: skip
        self._unit(reminder.id, "service").write_text(
            f"[Unit]\nDescription={description}\n\n[Service]\nType=oneshot\nExecStart={command}\n"
        )
        ok = self._run_systemctl("daemon-reload") == 0
        ok = ok and self._run_systemctl("enable", "--now", f"kiri-reminder-{reminder.id}.timer") == 0
        if not ok:
            self._remove(reminder.id)
            raise ToolError("reminder_failed", "The reminder could not be scheduled (systemd refused it).")
        return reminder

    def list(self) -> list[Reminder]:
        found = []
        for path in sorted(self.state_dir.glob("*.json")) if self.state_dir.is_dir() else []:
            reminder = self._load(path.stem)
            if reminder is not None:
                found.append(reminder)
        return sorted(found, key=lambda r: (r.due, r.id))

    def get(self, reminder_id: str) -> Reminder:
        reminder = self._load(reminder_id) if _ID_RE.fullmatch(reminder_id) else None
        if reminder is None:
            raise ToolError("not_found", "There is no reminder with that id.")
        return reminder

    def cancel(self, reminder_id: str) -> Reminder:
        reminder = self.get(reminder_id)
        self._run_systemctl("disable", "--now", f"kiri-reminder-{reminder.id}.timer")
        self._remove(reminder.id)
        self._run_systemctl("daemon-reload")
        return reminder

    def fire(self, reminder_id: str) -> int:
        """Show the reminder and clean up. Called by the reminder's own systemd service."""
        if not _ID_RE.fullmatch(reminder_id):
            return 2
        reminder = self._load(reminder_id)
        if reminder is None:
            return 1
        # Through Mr. Kiri when he is there (he comes over and shows it); a desktop notification
        # when he is not. If neither works the reminder is kept and shows up as overdue.
        said = False
        if self._say is not None:
            try:
                said = self._say(reminder.text) is True
            except Exception:  # noqa: BLE001  (whatever goes wrong there, the notification is still tried)
                said = False
        if not said and not self._notify(reminder.text):
            return 1  # kept: it shows up as overdue
        self._run_systemctl("disable", "--now", f"kiri-reminder-{reminder.id}.timer")
        self._remove(reminder.id)
        self._run_systemctl("daemon-reload")
        return 0

    # --- helpers -------------------------------------------------------------------

    def _file(self, reminder_id: str) -> Path:
        return self.state_dir / f"{reminder_id}.json"

    def _unit(self, reminder_id: str, kind: str) -> Path:
        return self.unit_dir / f"kiri-reminder-{reminder_id}.{kind}"

    def _load(self, reminder_id: str) -> Reminder | None:
        if not _ID_RE.fullmatch(reminder_id):
            return None
        try:
            data = json.loads(self._file(reminder_id).read_text(encoding="utf-8"))
            return Reminder(reminder_id, str(data["text"]), datetime.fromisoformat(data["due"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _remove(self, reminder_id: str) -> None:
        for path in (self._file(reminder_id), self._unit(reminder_id, "timer"), self._unit(reminder_id, "service")):
            path.unlink(missing_ok=True)

    def _env(self) -> dict[str, str]:
        env = {"HOME": str(Path.home()), "PATH": SAFE_PATH, "LANG": "C.UTF-8"}
        env.update({k: os.environ[k] for k in _SESSION_ENV if k in os.environ})
        return env

    def _run(self, argv: list[str]) -> int:
        try:
            return subprocess.run(argv, env=self._env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=20).returncode  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            return 1

    def _run_systemctl(self, *args: str) -> int:
        binary = str(self._systemctl) if self._systemctl else shutil.which("systemctl", path=SAFE_PATH)
        return self._run([binary, "--user", *args]) if binary else 1

    def _notify(self, text: str) -> bool:
        binary = str(self._busctl) if self._busctl else shutil.which("busctl", path=SAFE_PATH)
        if not binary:
            return False
        # org.freedesktop.Notifications.Notify(app, replaces_id, icon, summary, body, actions, hints, timeout).
        # The body may be rendered as markup by the notification service: escape it.
        return self._run([
            binary, "--user", "call", "org.freedesktop.Notifications", "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications", "Notify", "susssasa{sv}i",
            "Mr. Kiri", "0", "", "Reminder", html.escape(text, quote=False), "0", "0", "0",
        ]) == 0  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kiri_core.reminders")
    parser.add_argument("action", choices=["fire"])
    parser.add_argument("id")
    parser.add_argument("--state", type=Path, default=None)
    parser.add_argument("--units", type=Path, default=None)
    args = parser.parse_args(argv)
    from kiri_core import notify  # here: only a firing reminder talks to the running core

    say = lambda text: notify.send(text, "Reminder")  # noqa: E731
    code = Reminders(state_dir=args.state, unit_dir=args.units, say=say).fire(args.id)
    try:
        AuditLog().log("reminder_fired", reminder_id=args.id, ok=code == 0)
    except AuditError:
        pass  # showing the reminder matters more than logging it
    return code


if __name__ == "__main__":
    raise SystemExit(main())
