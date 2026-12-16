"""A text of the owner's on its way to an agent: what may be sent, and how it is cleaned."""

from __future__ import annotations

from abel_core.desk_store import DeskError

MAX_TEXT = 8000


def cleaned(text: str) -> str:
    """Plain text: line breaks stay, every other control character goes. An Escape could end a paste early."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return "".join(c for c in text if c == "\n" or not (ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F or 0xD800 <= ord(c) <= 0xDFFF)).strip()


def checked(text: str) -> str:
    """The text as it is sent. Raises ``DeskError`` for one that an agent would take for something else than a prompt."""
    text = cleaned(text)
    if not text:
        raise DeskError("bad_text", "There is nothing to send.")
    if len(text) > MAX_TEXT:
        raise DeskError("bad_text", f"That is {len(text):,} characters; at most {MAX_TEXT:,} are sent at once.")
    if text[0] in "!/#-":
        raise DeskError("bad_text", f"A text that begins with {text[0]} is a command to these programs. Begin it with a word, or type it in the terminal yourself.")
    return text
