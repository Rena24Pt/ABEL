"""ABEL's persona: how she speaks. (And, from the time she had a drawn face, the face tag.)

- **The text** is ``persona.md`` next to this file. It is added to the end of the instructions of
  every chat brain, after the working rules, and says itself that it is manner only: permission
  levels, confirmations (which the code writes, not the model) and the audit log are untouched.
  It is short on purpose (a small local model follows a few sharp rules better than a long
  description); a test keeps it under the budget.
- **How the user is addressed** ("Creator" by default) is a local setting (``[assistant] address`` in
  the policy file): it is personal, so it is not in the repository.
- **The face** (no longer asked for: the orb has none; still taken off a reply that carries one):
  the model ended a reply with one line, ``[face: NAME]``. ``split_face`` takes that
  line off the text and checks the name against the fixed list below, so the interface gets a
  validated value in a field of its own and never a name the model made up. A reply without a
  usable tag simply has no face. (A structured reply would be the tidier way, but the local model
  server does not enforce structured output, and a JSON-only reply is easy for a small model to
  break; a last line is not.)
"""

from __future__ import annotations

import re
from importlib import resources

# The expressions a reply may be tagged with (the names of Mr. Kiri's face drawings; ABEL's orb draws none).
FACES = (
    "neutral", "smirk", "smirk_alt", "curious", "skeptical", "laugh", "laugh_hard", "laugh_wink",
    "smug_wink", "surprised", "annoyed", "sad", "tired", "bored", "playful",
)  # fmt: skip
DEFAULT_ADDRESS = "Creator"
MAX_ADDRESS_CHARS = 30
# About 400 tokens: checked by a test, in words (a token is roughly three quarters of a word).
MAX_PROMPT_WORDS = 310

_ADDRESS_RE = re.compile(r"[A-Za-z][A-Za-z .'-]*")
# A face tag: on a line of its own or at the end of the last line. Anything in the brackets.
_TAG_RE = re.compile(r"[ \t]*\[\s*face\s*:\s*([^\[\]\n]{0,40})\][ \t]*", re.IGNORECASE)


def check_address(value: object) -> str:
    """How the user is addressed, if it may go into the instructions: a short plain word or two."""
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= MAX_ADDRESS_CHARS or not _ADDRESS_RE.fullmatch(value.strip()):
        raise ValueError(f"must be a short form of address in plain letters (at most {MAX_ADDRESS_CHARS} characters), like \"sir\"")
    return value.strip()


def prompt(address: str | None = None) -> str:
    text = resources.files("abel_core").joinpath("persona.md").read_text(encoding="utf-8").strip()
    return text.replace("{address}", check_address(address or DEFAULT_ADDRESS)).replace("{faces}", ", ".join(FACES))


def split_face(answer: str) -> tuple[str, str | None]:
    """The answer without its face tags, and the face of the last tag if it names a real one."""
    names = _TAG_RE.findall(answer)
    if not names:
        return answer, None
    text = "\n".join(line for line in _TAG_RE.sub("", answer).splitlines()).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    name = names[-1].strip().lower()
    return text, name if name in FACES else None


def with_face(text: str, face: str | None) -> str:
    """The answer as the model should remember having written it: with its tag, in the taught form."""
    return f"{text}\n[face: {face}]" if face in FACES else text
