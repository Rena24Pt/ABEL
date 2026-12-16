"""What takes the place of a coding agent in the tests, and in the window's tries: a program that takes pasted blocks.

``stand_in.py LOG HIDDEN [ARGUMENTS]`` writes to LOG what it was started with and every piece it reads, one
``repr`` a line, and ends on a lone ``q`` (or at once, with code 3, when its first argument is ``fail``).
"""

import os
import sys
import tty

log, hidden, arguments = sys.argv[1], sys.argv[2], sys.argv[3:]


def write(what) -> None:
    with open(log, "a", encoding="utf-8") as file:
        file.write(repr(what) + "\n")


write({"arguments": arguments, "hidden": os.listdir(hidden) if os.path.isdir(hidden) else None, "cwd": os.getcwd(),
       "terminal": os.environ.get("ABEL_TERMINAL"), "parent": open(f"/proc/{os.getppid()}/comm").read().strip()})  # fmt: skip
if arguments[:1] == ["fail"]:
    print("cannot start: no such model")
    sys.exit(3)
tty.setraw(0)
sys.stdout.write("\x1b[?2004hstand-in ready\r\n> ")
sys.stdout.flush()
while (piece := os.read(0, 65536)) not in (b"q", b""):
    write(piece)
    shown = piece.replace(b"\x1b[200~", b"").replace(b"\x1b[201~", b"").replace(b"\r", b"\n> ").replace(b"\n", b"\r\n")
    os.write(1, shown)
