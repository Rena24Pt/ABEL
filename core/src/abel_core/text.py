"""Text helpers shared by everything that prints to a terminal."""

from __future__ import annotations


def sanitize(text: str) -> str:
    """Escape C0/C1 control characters (ESC, BEL, CR, NUL, CSI, ...), keeping newline and tab.

    Model output and tool arguments can carry text from files; a terminal escape sequence in
    it could rewrite the screen or set the clipboard (OSC 52).
    """
    out = []
    for ch in text:
        code = ord(ch)
        if ch in "\n\t" or not (code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F):
            out.append(ch)
        else:
            out.append(f"\\x{code:02x}")
    return "".join(out)
