"""The ``kiri`` command: small things the user or their scripts do from a shell.

    kiri notify "The backup is done."     say something through Mr. Kiri (see notify.py)

It talks to the running core; it never starts one, and it is not the chat (that is the avatar's
chat box, or ``python -m kiri_core`` for the dev terminal).
"""

from __future__ import annotations

import sys

from kiri_core import notify

USAGE = """\
usage: kiri notify [--title TITLE] [--no-fallback] TEXT...

  notify   say something through Mr. Kiri: he comes over and shows it. Without him, a desktop
           notification is sent instead (--no-fallback: do not)."""


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["notify"]:
        return notify.main(args[1:])
    asked_for_help = args[:1] in (["-h"], ["--help"], ["help"])
    print(USAGE, file=sys.stdout if asked_for_help else sys.stderr)
    return 0 if asked_for_help else 2


if __name__ == "__main__":
    raise SystemExit(main())
