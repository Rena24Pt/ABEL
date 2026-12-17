"""``abel session EVENT``: how a coding agent's hooks tell ABEL what a session is doing.

Only the standard library is used here and nothing else of ABEL's is imported, because an
agent may call this on every prompt and every pause: it has to start at once. It reads the hook's
own JSON on its input only for the session's id and the folder's name, sends one line to the
core's notice socket, prints nothing and always succeeds.
"""

from __future__ import annotations

import json
import os
import socket
import sys

from abel_core import markers

NOTIFY_SOCKET_NAME = "abel-notify.sock"  # the same name as in ipc.py (a test keeps the two in step)


def session(args: list[str], stdin=None) -> int:
    """``abel session EVENT``: called by a coding agent's hooks. Always 0 and silent: a hook that fails
    or prints could change what the agent does, and that is not this command's business."""
    try:
        event, source, project = (args[0] if args else ""), "claude-code", None
        rest = args[1:]
        while len(rest) >= 2:
            if rest[0] == "--source":
                source = rest[1]
            elif rest[0] == "--project":
                project = rest[1]
            rest = rest[2:]
        stream = sys.stdin if stdin is None else stdin
        data: dict = {}
        if stream is not None and not stream.isatty():
            raw = stream.read(64 * 1024)  # the hook's own JSON: only its id and folder are used
            try:
                parsed = json.loads(raw) if raw.strip() else {}
                data = parsed if isinstance(parsed, dict) else {}
            except ValueError:
                data = {}
        session_id = data.get("session_id") if isinstance(data.get("session_id"), str) else "default"
        folder = data.get("cwd") if isinstance(data.get("cwd"), str) else None
        if project is None and folder:
            project = folder.rstrip("/").rsplit("/", 1)[-1]
        message = {"type": "session", "source": source, "event": event, "id": session_id[:80], "project": (project or "")[:200] or None}
        terminal = os.environ.get("ABEL_TERMINAL", "")
        if terminal[:1] == "t" and terminal[1:].isascii() and terminal[1:].isdigit() and len(terminal) <= 10:
            message["terminal"] = terminal  # it runs in one of ABEL's terminals: which one
        agent = os.environ.get(markers.NAME, "")
        if markers.valid(agent):
            message["agent"] = agent  # whose windows are this agent's
        runtime = os.environ.get("XDG_RUNTIME_DIR", "")
        if not os.path.isabs(runtime):
            return 0
        path = os.path.join(runtime, NOTIFY_SOCKET_NAME)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            sock.connect(path)
            sock.sendall(json.dumps(message).encode("utf-8") + b"\n")
            sock.recv(1024)
    except Exception:  # noqa: BLE001  (no core, a bad argument, anything: the agent must not notice)
        pass
    return 0
