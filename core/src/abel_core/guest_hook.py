#!/usr/bin/python3 -I
"""The only ABEL command installed inside a protected terminal."""
import json
import os
import socket
import subprocess
import sys


# A Stop describes the execution loop. A limit, a cancellation or a hook
# ending the loop does not establish that the agent finished its turn normally.
STOP_EVENTS = {
    "NO_TOOL_CALL": "done",
    "ERROR": "error",
}


def antigravity_event(what, data):
    """Shared with the host hook. This script runs alone inside the guest."""
    session = data.get("conversationId")
    if not isinstance(session, str) or not 1 <= len(session) <= 80 or data.get("rootConversationId") != session:
        raise ValueError("No exact root conversation")
    if what == "done":
        reason = data.get("terminationReason")
        what = STOP_EVENTS.get(reason, "stopped") if isinstance(reason, str) else "stopped"
        idle = data.get("fullyIdle")
        if what == "done" and idle is not True:
            what = "working" if idle is False else "stopped"
    return what, session


def report(what, source, data, argv):
    cwd = data.get("cwd", "")
    project = argv[argv.index("--project") + 1] if "--project" in argv else cwd.rstrip("/").rsplit("/", 1)[-1]
    if source == "antigravity":
        what, session = antigravity_event(what, data)
    else:
        session = str(data.get("session_id", "default"))[:80]
    event = {"event": what, "source": source, "id": session, "project": project[:200]}
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(2)
        sock.connect("/run/guest/abel-notify.sock")
        sock.sendall(json.dumps(event).encode() + b"\n")
        sock.recv(1024)


def context(data, agy):
    try:
        where = data["cwd"] if agy else "."  # it runs hooks in the folder of its hooks.json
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
    if agy:
        return {"injectSteps": [{"systemMessage": {"systemMessage": told}}]}
    print(told)


if __name__ == "__main__":
    argv = sys.argv[1:]
    agy = argv[-2:] == ["--source", "antigravity"]
    answer = {}
    try:
        data = {} if sys.stdin.isatty() else json.loads(sys.stdin.read(65536) or "{}")
    except (ValueError, OSError, RecursionError):
        data = None
    try:
        if argv[:1] == ["context"]:
            if os.path.isdir("/opt/abel/own-branch"):
                answer = context(data, agy)
            if agy:
                report("started", "antigravity", data, argv)
        elif argv[:1] == ["session"]:
            source = argv[argv.index("--source") + 1] if "--source" in argv else "claude-code"
            report(argv[1], source, data, argv)
    except (ValueError, AttributeError, IndexError, OSError):
        pass
    if agy:  # even if the relay is gone, keep the worktree instructions and return JSON
        print(json.dumps(answer))
