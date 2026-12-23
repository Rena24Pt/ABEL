"""The ``abel`` command: small things the user or their scripts do from a shell.

    abel notify "The backup is done."     say something through ABEL (see notify.py)

It talks to the running core; it never starts one, and it is not the chat (that is the avatar's
chat box, or ``python -m abel_core`` for the dev terminal).
"""

from __future__ import annotations

import os
import sys

import json
import socket
from abel_core.framing import reply_line

USAGE = """\
usage: abel notify [--title TITLE] [--no-fallback] TEXT...
       abel listen [start|stop]
       abel say [--voice NAME] TEXT...
       abel voices
       abel hush
       abel show | hide
       abel chat
       abel app
       abel panel [open|close]
       abel term [FOLDER]
       abel agent KIND [ARG...]
       abel git-review FOLDER
       abel git-sync WORKTREE
       abel screen
       abel session working|waiting|done|error|gone [--source claude-code|codex] [--project NAME]
       abel session started|working|done|error --source antigravity [--project NAME]

  notify   say something through ABEL: she comes over and shows it. Without her, a desktop
           notification is sent instead (--no-fallback: do not).
  listen   she listens to you now (bind it to a key); again, or "stop", ends it early. What you
           say goes into her chat box as if you had typed it.
  say      she says this aloud (it is not sent to a model). --voice NAME tries another installed
           voice for this one sentence.
  voices   the voices that are installed, and which one is her.
  hush     she stops talking and listening at once.
  panel    open her panel, or close it when it is open (bind it to a key); open or close says which.
  app      her window, with your projects and terminals; again, and you are back where you were.
  term     a shell in this folder (or in FOLDER) that ABEL keeps: close the window and it goes on,
           listed with the project. "exit" ends it.
  git-sync  review and confirm pending commits from a stopped agent, or finish an interrupted
            import into its assigned branch. Run in a trusted terminal outside the worktree.
  screen   for the shell functions in contrib/shell: starts the agents' screen if it does not run
           and prints the settings that send an agent's windows there, as lines a shell runs.
  session  for a coding agent's hooks: tells ABEL that a session is working, waits for you, is
           done, failed or is gone. It reads the hook's own data on its input only for the session's
           id, state and folder name. It returns empty JSON for Antigravity and stays silent otherwise."""


def panel(action: str) -> int:
    """Open, close or toggle ABEL's panel (bind it to a key). 0: she showed it; 1: she is not running."""
    from abel_core.ipc import IpcError, default_notify_path

    try:
        path = default_notify_path()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(3)
            sock.connect(str(path))
            sock.sendall(json.dumps({"type": "panel", "action": action}).encode("utf-8") + b"\n")
            reply = reply_line(sock)
    except (OSError, ValueError, IpcError):
        return 1
    return 0 if isinstance(reply, dict) and reply.get("shown") is True else 1


def overlay(action: str) -> int:
    """Show or hide ABEL's overlay, or open her chat line (bind these to keys). 0: done; 1: she is not running."""
    from abel_core.ipc import IpcError, default_notify_path

    try:
        path = default_notify_path()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(3)
            sock.connect(str(path))
            sock.sendall(json.dumps({"type": "overlay", "action": action}).encode("utf-8") + b"\n")
            reply = reply_line(sock)
    except (OSError, ValueError, IpcError):
        return 1
    return 0 if isinstance(reply, dict) and reply.get("shown") is True else 1


def term(folder: str) -> int:
    """A shell that the core starts and keeps, shown here: this program becomes tmux."""
    from abel_core.ipc import IpcError, default_notify_path

    if os.environ.get("ABEL_TERMINAL") or os.environ.get("TMUX"):
        inside = "one of ABEL's terminals" if os.environ.get("ABEL_TERMINAL") else "tmux"
        print(f"abel: this is inside {inside} already; run it in an ordinary terminal.", file=sys.stderr)
        return 2
    try:
        path = default_notify_path()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(15)  # the first one starts tmux too
            sock.connect(str(path))
            sock.sendall(json.dumps({"type": "term", "folder": os.path.abspath(folder)}).encode("utf-8") + b"\n")
            reply = reply_line(sock)
    except (OSError, ValueError, IpcError):
        print("abel: ABEL is not running.", file=sys.stderr)
        return 1
    if not isinstance(reply, dict) or reply.get("type") != "term_ready":
        print(f"abel: {reply.get('message') if isinstance(reply, dict) else 'no answer.'}", file=sys.stderr)
        return 1
    os.execvp(reply["attach"][0], reply["attach"])


def _display() -> dict | None:
    """Return only a checked reply from the running core."""
    import re

    from abel_core import markers
    from abel_core.ipc import IpcError, default_notify_path

    agent = os.environ.get(markers.NAME, "")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(8)  # starting the screen takes up to 5 s
            sock.connect(str(default_notify_path()))
            sock.sendall(json.dumps({"type": "agents_screen", **({"agent": agent} if markers.valid(agent) else {})}).encode() + b"\n")
            reply = reply_line(sock)
    except (OSError, ValueError, IpcError):
        return None
    env = reply.get("env") if isinstance(reply, dict) and reply.get("type") == "agents_screen" else None
    if not isinstance(env, dict) or not all(isinstance(env.get(name), str) for name in ("WAYLAND_DISPLAY", "DISPLAY", "SWAYSOCK")):
        return None
    paths = [env["WAYLAND_DISPLAY"], env["SWAYSOCK"]]  # the shell runs what is printed: checked again here
    if not all(path == "" or (path.startswith("/") and path.isprintable()) for path in paths) or not re.fullmatch(r"(:[0-9]{1,3})?", env["DISPLAY"]):
        return None
    return env


def agent_command(args):
    from pathlib import Path
    from abel_core import agents, fullmode
    from abel_core.audit import default_audit_path
    from abel_core.desk_store import DeskError
    from abel_core.permissions import Policy, PolicyError

    try:
        fullmode.check_workdir(Path.cwd(), Policy.load())
        kind = agents.load(agents.default_path(Path.home()))[args[0]]
        command = agents.protected(kind.key, "", [*agents.argv(kind, os.environ.get("PATH", "")), *args[1:]])
        os.environ["ABEL_AGENT"] = f"pid:{os.getpid()}"
        display = _display()
        if not display or not display["WAYLAND_DISPLAY"]:
            raise ValueError("The private screen is unavailable.")
        os.environ.update(WAYLAND_DISPLAY=display["WAYLAND_DISPLAY"], ABEL_GUEST_HOME=str(default_audit_path().parent / "agent-homes"))
        os.execv(command[0], command)
    except (OSError, KeyError, ValueError, DeskError, PolicyError) as error:
        print(f"Protected agent unavailable: {error}", file=sys.stderr)
        return 1


def screen() -> int:
    import shlex
    env = _display()
    if not env:
        return 1
    for name in ("WAYLAND_DISPLAY", "DISPLAY", "SWAYSOCK"):
        print(f"export {name}={shlex.quote(env[name])}")
    print("export HYPRLAND_INSTANCE_SIGNATURE=''")
    return 0


def voice(request: dict, show: bool = False) -> int:
    """Send one request to the voice service. 0: done; 1: not done, or the voice service is not running."""
    from abel_core.ipc import IpcError, default_voice_path

    try:
        path = default_voice_path()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(3)
            sock.connect(str(path))
            sock.sendall(json.dumps(request).encode("utf-8") + b"\n")
            reply = reply_line(sock)
    except (OSError, ValueError, IpcError):
        print("abel: ABEL's voice is not running.", file=sys.stderr)
        return 1
    if not isinstance(reply, dict):
        return 1
    voices = reply.get("voices")
    if isinstance(voices, list) and (show or reply.get("ok") is not True):
        if reply.get("ok") is not True:
            print("abel: that voice is not installed. Installed:", file=sys.stderr)
        for name in voices:
            if isinstance(name, str):
                print(("* " if name == reply.get("current") else "  ") + name, file=sys.stdout if show else sys.stderr)
    return 0 if reply.get("ok") is True else 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["session"]:  # first, and without loading anything else: hooks call this all the time
        from abel_core.session_hook import session

        return session(args[1:])
    if args[:1] == ["notify"]:
        from abel_core import notify

        return notify.main(args[1:])
    if args[:1] == ["listen"] and args[1:] in ([], ["start"], ["stop"], ["toggle"]):
        return voice({"type": "listen", "action": args[1] if len(args) > 1 else "toggle"})
    if args[:2] == ["say", "--voice"] and len(args) > 3:
        return voice({"type": "speak", "text": " ".join(args[3:]), "force": True, "voice": args[2]})
    if args[:1] == ["say"] and len(args) > 1 and args[1] != "--voice":
        return voice({"type": "speak", "text": " ".join(args[1:]), "force": True})
    if args == ["voices"]:
        return voice({"type": "voices"}, show=True)
    if args == ["hush"]:
        return voice({"type": "hush"})
    if args in (["show"], ["hide"], ["chat"], ["app"]):
        # show: she appears in her corner, or goes away again (and a notice with her). chat: the
        # line to type to her opens, and takes the keyboard until it is sent or closed.
        return overlay({"show": "toggle", "hide": "hide", "chat": "chat", "app": "app"}[args[0]])
    if args[:1] == ["panel"]:
        if len(args) > 2 or args[1:] not in ([], ["open"], ["close"]):
            print(USAGE, file=sys.stderr)
            return 2
        return panel(args[1] if len(args) == 2 else "toggle")
    if args[:1] == ["term"] and len(args) <= 2 and args[1:] not in (["-h"], ["--help"]):
        return term(args[1] if len(args) == 2 else ".")
    if args[:1] == ["git-sync"] and len(args) == 2:
        from abel_core.agent_git import command
        return command(args[1])
    if args[:1] == ["git-review"] and len(args) == 2:
        from abel_core.git_upgrade import review
        return review(args[1])
    if args[:1] == ["agent"] and len(args) > 1:
        return agent_command(args[1:])
    if args == ["screen"]:
        return screen()
    asked_for_help = args[:1] in (["-h"], ["--help"], ["help"])
    print(USAGE, file=sys.stdout if asked_for_help else sys.stderr)
    return 0 if asked_for_help else 2


if __name__ == "__main__":
    raise SystemExit(main())
