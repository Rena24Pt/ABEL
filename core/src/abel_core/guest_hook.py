#!/usr/bin/python3 -I
"""The only ABEL command installed inside a protected terminal."""
import json
import os
import socket
import subprocess
import sys

AGY = sys.argv[-2:] == ["--source", "antigravity"]  # its hooks must print JSON, whatever happens
answer = {}

if sys.argv[1:2] == ["session"] and len(sys.argv) > 2:
    try:
        argv = sys.argv[3:]
        source = argv[argv.index("--source") + 1] if "--source" in argv else "claude-code"
        data = {} if sys.stdin.isatty() else json.loads(sys.stdin.read(65536) or "{}")
        project = argv[argv.index("--project") + 1] if "--project" in argv else str(data.get("cwd", "")).rstrip("/").rsplit("/", 1)[-1]
        what, session = sys.argv[2], data.get("session_id", "default")
        if AGY:
            session = data.get("conversationId", "default")
            if data.get("rootConversationId", session) not in (session, ""):
                raise ValueError("a helper of its own: what that does is not what the agent does")
            if what == "done" and data.get("terminationReason") == "ERROR":
                what = "error"
        event = {"event": what, "source": source, "id": str(session)[:80], "project": project[:200]}
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(2)
            sock.connect("/run/guest/abel-notify.sock")
            sock.sendall(json.dumps(event).encode() + b"\n")
            sock.recv(1024)
    except (ValueError, AttributeError, IndexError, OSError):
        pass
elif sys.argv[1:2] == ["context"] and os.path.isdir("/opt/abel/own-branch"):  # what this prints is told to the agent as its session starts
    try:
        data = {} if sys.stdin.isatty() else json.loads(sys.stdin.read(65536) or "{}")
        where = data["cwd"] if AGY else "."  # it runs hooks in the folder of its hooks.json
        branch = subprocess.run(["/usr/bin/git", "branch", "--show-current"], cwd=where, capture_output=True, text=True, check=False).stdout.strip()
    except (ValueError, KeyError, TypeError, OSError):
        branch = ""
    told = (
        f"ABEL gave you a branch of your own{f', {branch},' if branch else ''} in a Git worktree separate from the owner's checkout. "
        "Work only on this branch in this worktree. Follow the owner's requested delivery state. "
        "If the owner requests independent review before committing, stop for review with your changes unstaged and uncommitted. "
        "If the delivery state is unspecified, leave your changes unstaged and uncommitted for inspection. "
        "Commit only when explicitly authorised by the owner or an applicable owner-approved workflow policy. "
        "Do not switch branches, merge, rebase, delete branches or push without explicit authorisation for that action. "
        "Report changed files, test commands and results, and what is staged, unstaged or committed. "
        "Files that git ignores (dependencies, build output, .env) are not here. "
        "An AGENTS.md or CLAUDE.md that git ignores is a copy. If it should change, tell the owner, since the copy goes with this folder."
    )
    if AGY:
        answer = {"injectSteps": [{"systemMessage": {"systemMessage": told}}]}
    else:
        print(told)
if AGY:
    print(json.dumps(answer))
