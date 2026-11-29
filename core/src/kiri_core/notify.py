"""``kiri notify``: let a script say something through Mr. Kiri.

    kiri notify "The backup is done."
    kiri notify --title "Backup" "3 files could not be copied."

The text goes to the core's notice socket and from there to the avatar, which comes over and
shows it. It is shown, never read by a model, and it cannot start anything. When Mr. Kiri is not
there to show it (no core, no avatar), an ordinary desktop notification is sent instead, unless
``--no-fallback`` is given. Exit code 0: shown (either way); 1: not shown; 2: not a usable message.
"""

from __future__ import annotations

import argparse
import html
import json
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from kiri_core.ipc import MAX_NOTICE_CHARS, MAX_NOTICE_TITLE_CHARS, IpcError, clean_notice, default_notify_path

SAFE_PATH = "/usr/bin:/bin"
TIMEOUT_S = 3.0


def send(text: str, title: str | None = None, path: Path | None = None, timeout: float = TIMEOUT_S) -> bool:
    """Hand a notice to Mr. Kiri. True when the avatar was there to show it; False otherwise
    (no core, no avatar, refused). Never raises for a missing or silent core."""
    try:
        target = Path(path) if path is not None else default_notify_path()
    except IpcError:
        return False
    message = {"type": "notify", "text": text, "title": title}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(target))
            sock.sendall(json.dumps(message).encode("utf-8") + b"\n")
            reply = b""
            while b"\n" not in reply and len(reply) < 4096:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                reply += chunk
        answer = json.loads(reply.split(b"\n", 1)[0].decode("utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(answer, dict) and answer.get("type") == "notify_done" and answer.get("shown") is True


def desktop_notification(text: str, title: str | None = None, busctl: Path | str | None = None) -> bool:
    """An ordinary desktop notification over D-Bus (``busctl``, which every systemd system has)."""
    binary = str(busctl) if busctl else shutil.which("busctl", path=SAFE_PATH)
    if not binary:
        return False
    try:
        # org.freedesktop.Notifications.Notify(app, replaces_id, icon, summary, body, actions, hints, timeout).
        # The body may be rendered as markup by the notification service: escape it.
        done = subprocess.run(
            [binary, "--user", "call", "org.freedesktop.Notifications", "/org/freedesktop/Notifications",
             "org.freedesktop.Notifications", "Notify", "susssasa{sv}i",
             "Mr. Kiri", "0", "", title or "Mr. Kiri", html.escape(text, quote=False), "0", "0", "0"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def main(argv: list[str] | None = None, *, path: Path | None = None, busctl: Path | str | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kiri notify", description="Say something through Mr. Kiri.")
    parser.add_argument("text", nargs="+", help="what he should say")
    parser.add_argument("--title", default=None, help="a short heading, e.g. the name of the script")
    parser.add_argument("--no-fallback", action="store_true", help="no desktop notification when he is not there")
    args = parser.parse_args(argv)
    text = clean_notice(" ".join(args.text))
    title = clean_notice(args.title or "").replace("\n", " ") or None
    if not text or len(text) > MAX_NOTICE_CHARS or (title is not None and len(title) > MAX_NOTICE_TITLE_CHARS):
        print(f"kiri notify: the text must be 1 to {MAX_NOTICE_CHARS} characters (title: at most {MAX_NOTICE_TITLE_CHARS}).", file=sys.stderr)
        return 2
    if send(text, title, path):
        return 0
    if not args.no_fallback and desktop_notification(text, title, busctl):
        return 0
    print("kiri notify: Mr. Kiri is not there to show it.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
