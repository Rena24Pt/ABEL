"""The ``kiri`` command: small things the user or their scripts do from a shell.

    kiri notify "The backup is done."     say something through Mr. Kiri (see notify.py)

It talks to the running core; it never starts one, and it is not the chat (that is the avatar's
chat box, or ``python -m kiri_core`` for the dev terminal).
"""

from __future__ import annotations

import sys

import json
import socket

from kiri_core import notify
from kiri_core.ipc import VOICE_SOCKET_NAME, IpcError, default_socket_path

USAGE = """\
usage: kiri notify [--title TITLE] [--no-fallback] TEXT...
       kiri listen [start|stop]
       kiri say TEXT...
       kiri hush

  notify   say something through Mr. Kiri: he comes over and shows it. Without him, a desktop
           notification is sent instead (--no-fallback: do not).
  listen   he listens to you now (bind it to a key); again, or "stop", ends it early. What you
           say goes into his chat box as if you had typed it.
  say      he says this aloud (it is not sent to a model).
  hush     he stops talking and listening at once."""


def voice(request: dict) -> int:
    """Send one request to the voice service. 0: done; 1: the voice service is not running."""
    try:
        path = default_socket_path().with_name(VOICE_SOCKET_NAME)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(3)
            sock.connect(str(path))
            sock.sendall(json.dumps(request).encode("utf-8") + b"\n")
            reply = json.loads(sock.recv(4096).split(b"\n", 1)[0].decode("utf-8"))
    except (OSError, ValueError, IpcError):
        print("kiri: Mr. Kiri's voice is not running.", file=sys.stderr)
        return 1
    return 0 if isinstance(reply, dict) and reply.get("ok") is True else 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["notify"]:
        return notify.main(args[1:])
    if args[:1] == ["listen"] and args[1:] in ([], ["start"], ["stop"], ["toggle"]):
        return voice({"type": "listen", "action": args[1] if len(args) > 1 else "toggle"})
    if args[:1] == ["say"] and len(args) > 1:
        return voice({"type": "speak", "text": " ".join(args[1:]), "force": True})
    if args == ["hush"]:
        return voice({"type": "hush"})
    asked_for_help = args[:1] in (["-h"], ["--help"], ["help"])
    print(USAGE, file=sys.stdout if asked_for_help else sys.stderr)
    return 0 if asked_for_help else 2


if __name__ == "__main__":
    raise SystemExit(main())
