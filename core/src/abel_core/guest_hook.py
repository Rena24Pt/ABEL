#!/usr/bin/python3 -I
"""The only ABEL command installed inside a protected terminal."""
import json
import os
import socket
import subprocess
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
elif sys.argv[1:] == ["context"] and os.path.isdir("/opt/abel/own-branch"):  # what this prints is told to the agent as its session starts
    if not sys.stdin.isatty():
        sys.stdin.read(65536)
    branch = subprocess.run(["/usr/bin/git", "branch", "--show-current"], capture_output=True, text=True, check=False).stdout.strip()
    print(f"You work on a branch of your own{f', {branch}' if branch else ''}, in a git worktree that ABEL made for this work: a separate copy of the "
          "project, apart from the owner's folder and their branch. Commit your work on this branch. Do not switch to, merge into, rebase or delete "
          "another branch, and do not push: the owner looks at your work and merges it. Files that git ignores (dependencies, build output, .env) are "
          "not here. An AGENTS.md or CLAUDE.md that git ignores is a copy: if it should change, tell the owner, since the copy goes with this folder.")
