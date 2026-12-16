"""tmux's text as a terminal's bytes: the lines of its control mode, and a whole screen to start from.

Pure: nothing here talks to anything. What comes in was printed by programs and is data; the worst a
program can do with it is to spoil the picture of its own terminal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# What ``restore`` needs to know beside the text, in the order tmux is asked for it.
MODES = (
    "alternate_on", "cursor_flag", "cursor_x", "cursor_y", "insert_flag", "keypad_cursor_flag", "keypad_flag", "mouse_standard_flag",
    "mouse_button_flag", "mouse_all_flag", "mouse_sgr_flag", "origin_flag", "wrap_flag", "bracket_paste_flag", "scroll_region_upper",
    "scroll_region_lower", "history_size", "pane_width", "pane_height",
)  # fmt: skip
_OCTAL = re.compile(rb"\\([0-7]{3})")
_ESC = b"\x1b"


def unescaped(data: bytes) -> bytes:
    """Control mode writes control characters and the backslash as three octal digits."""
    return _OCTAL.sub(lambda found: bytes([int(found[1], 8) & 255]), data)


@dataclass(frozen=True)
class Event:
    kind: str  # output, reply, error, pause, changed, exit
    data: bytes = b""
    pane: str = ""


class Control:
    """Reads control mode line by line. A reply comes as one event, at its end."""

    def __init__(self) -> None:
        self._reply: tuple[bytes, list[bytes]] | None = None  # its three numbers, its lines so far

    def feed(self, line: bytes) -> Event | None:
        if self._reply is not None:
            numbers, lines = self._reply
            # Only the same three numbers end it: a program can have "%end ..." on its screen.
            if line not in (b"%end " + numbers, b"%error " + numbers):
                lines.append(line)
                return None
            self._reply = None
            return Event("reply" if line.startswith(b"%end") else "error", b"\n".join(lines))
        word, _, rest = line.partition(b" ")
        if word == b"%begin":
            self._reply = (rest, [])
            return None
        if word == b"%exit":
            return Event("exit")
        first, space, text = rest.partition(b" ")
        pane = first.decode("ascii", "replace")
        if word == b"%output" and space:
            return Event("output", unescaped(text), pane)
        if word == b"%pause":
            return Event("pause", b"", pane)
        before, colon, text = rest.partition(b" : ")
        if word == b"%extended-output" and colon:
            return Event("output", unescaped(text), pane)
        if word == b"%subscription-changed" and colon:
            return Event("changed", text, before.rsplit(b" ", 1)[-1].decode("ascii", "replace"))
        return None


def restore(modes: dict[str, str], history: bytes, saved: bytes, shown: bytes) -> bytes:
    """The bytes that bring a fresh terminal of the same size to this screen.

    ``history`` is what scrolled away, ``saved`` the ordinary screen behind a full-screen program,
    ``shown`` what is seen now."""

    def number(name: str, fresh: int = 0) -> int:
        value = modes.get(name, "")
        return int(value) if value.isdigit() else fresh

    def lines(*parts: bytes) -> bytes:
        # tmux marks line drawing with SO and SI, which mean nothing to a terminal that was not told of a second set.
        joined = b"\r\n".join(line for part in parts for line in part.split(b"\n"))
        return joined.replace(b"\x0e", _ESC + b"(0").replace(b"\x0f", _ESC + b"(B")

    # shortcut: the colour a program was printing in is not told by tmux, so its text is plain until its next colour code.
    full = number("alternate_on") == 1
    under = saved if full else shown
    out = [_ESC + b"c" + _ESC + b"[3J", lines(history, under) if number("history_size") else lines(under)]
    if full:
        out += [_ESC + b"[?1049h" + _ESC + b"[H", lines(shown)]
    top, bottom = number("scroll_region_upper"), number("scroll_region_lower")
    if bottom and (top, bottom) != (0, number("pane_height") - 1):
        out.append(_ESC + b"[%d;%dr" % (top + 1, bottom + 1))
    out.append(_ESC + b"[%d;%dH" % (number("cursor_y") + 1, number("cursor_x") + 1))
    for name, fresh, sequence in (
        ("cursor_flag", 1, b"[?25l"), ("insert_flag", 0, b"[4h"), ("keypad_cursor_flag", 0, b"[?1h"), ("keypad_flag", 0, b"="),
        ("mouse_standard_flag", 0, b"[?1000h"), ("mouse_button_flag", 0, b"[?1002h"), ("mouse_all_flag", 0, b"[?1003h"),
        ("mouse_sgr_flag", 0, b"[?1006h"), ("wrap_flag", 1, b"[?7l"), ("bracket_paste_flag", 0, b"[?2004h"),
    ):  # fmt: skip
        if number(name, fresh) != fresh:
            out.append(_ESC + sequence)
    if number("origin_flag"):  # it moves the cursor, so the place is told again, counted from the region
        out.append(_ESC + b"[?6h" + _ESC + b"[%d;%dH" % (number("cursor_y") - top + 1, number("cursor_x") + 1))
    return b"".join(out)
