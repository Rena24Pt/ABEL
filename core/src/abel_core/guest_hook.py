#!/usr/bin/python3 -I
"""The only ABEL command installed inside a protected terminal."""
import json
import socket
import sys

if sys.argv[1:2] == ["session"] and len(sys.argv) > 2:
    try:
        argv = sys.argv[3:]
        source = argv[argv.index("--source") + 1] if "--source" in argv else "claude-code"
        data = {} if sys.stdin.isatty() else json.loads(sys.stdin.read(65536) or "{}")
        project = argv[argv.index("--project") + 1] if "--project" in argv else str(data.get("cwd", "")).rstrip("/").rsplit("/", 1)[-1]
        event = {"event": sys.argv[2], "source": source, "id": str(data.get("session_id", "default"))[:80],
                 "project": project[:200]}
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(2)
            sock.connect("/run/guest/abel-notify.sock")
            sock.sendall(json.dumps(event).encode() + b"\n")
            sock.recv(1024)
    except (ValueError, AttributeError, IndexError, OSError):
        pass
