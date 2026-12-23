"""``abel session EVENT``: how a coding agent's hooks tell ABEL what a session is doing.

Keep imports light because this runs on every prompt and pause. Read only session metadata
from the hook's JSON and send one line to the core's notice socket.
"""

from __future__ import annotations

import json
import os
import socket
import sys

from abel_core import markers

NOTIFY_SOCKET_NAME = "abel-notify.sock"  # the same name as in ipc.py (a test keeps the two in step)


def session(args: list[str], stdin=None) -> int:
    """Always exit successfully. Only Antigravity requires a JSON acknowledgement."""
    source = "claude-code"
    try:
        event, project = (args[0] if args else ""), None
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
            raw = stream.read(64 * 1024)
            try:
                parsed = json.loads(raw) if raw.strip() else {}
                data = parsed if isinstance(parsed, dict) else {}
            except ValueError:
                data = {}
        if source == "antigravity":
            from abel_core.guest_hook import antigravity_event

            event, session_id = antigravity_event(event, data)
        else:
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
    finally:
        if source == "antigravity":
            print("{}")
    return 0
