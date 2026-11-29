"""What Mr. Kiri remembers about the user between conversations: short facts in a local SQLite file.

- **Local:** ``$XDG_STATE_HOME/kiri/memory.db`` (beside the audit log), file mode 600. The facts
  are shown to a brain on this machine only; they are never sent to a brain on another machine.
- **Only what the user agreed to:** a fact is saved through the ``remember`` tool, which shows
  the exact text and asks for a yes, and removed through ``forget`` or the user's own
  ``/memory forget N``. Nothing is saved silently.
- **Never secrets or file contents:** a fact is one short line of plain text; text that looks
  like a password, key or token is refused, and so is anything long enough to be a document.
- **Viewable and editable:** ``/memory`` lists everything with its number.
- **Earlier conversations** are kept as notes of a sentence or two each (what the user wanted and
  what came of it), written by the local model when a conversation ends. They pass the same
  checks as a fact (plain text, short, nothing secret-shaped); only the newest are kept, and a
  conversation that read a local-only folder gets no note at all.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from kiri_core.outgoing import find_secrets

MAX_FACT_CHARS = 200
MAX_FACTS = 100
# How much of the memory is put in front of the model with every request (newest facts first).
PROMPT_BUDGET_CHARS = 1500
MAX_CHAT_NOTE_CHARS = 300
MAX_CHAT_NOTES = 50  # older notes are dropped
CHAT_NOTES_IN_PROMPT = 5
CHAT_NOTES_BUDGET_CHARS = 900


class MemoryError_(RuntimeError):
    """A fact cannot be saved or removed. ``code`` is short and stable, the message is for the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Fact:
    id: int
    text: str
    created: str  # local date, YYYY-MM-DD


@dataclass(frozen=True)
class ChatNote:
    id: int
    text: str
    created: str  # local date, YYYY-MM-DD


def clean_chat_note(text: str) -> str | None:
    """A note about a conversation as it would be stored, or None when it may not be: one line of
    plain text, cut at the limit, nothing secret-shaped."""
    if not isinstance(text, str):
        return None
    plain = "".join(c if c not in "\n\r\t" else " " for c in text)
    plain = "".join(c for c in plain if ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F)
    plain = " ".join(plain.split())
    if len(plain) > MAX_CHAT_NOTE_CHARS:
        cut = plain[:MAX_CHAT_NOTE_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        plain = cut[: end + 1] if end >= MAX_CHAT_NOTE_CHARS // 2 else cut.rstrip() + "…"
    if len(plain) < 8 or find_secrets(plain):
        return None
    return plain


def clean_fact(text: str) -> str:
    """The fact as it would be stored: one line of plain text. Raises ``MemoryError_`` if it may not be."""
    if not isinstance(text, str):
        raise MemoryError_("invalid_arguments", "A fact is a short piece of text.")
    plain = "".join(c if c not in "\n\r\t" else " " for c in text)
    plain = "".join(c for c in plain if ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F)
    plain = " ".join(plain.split())
    if not plain:
        raise MemoryError_("invalid_arguments", "The fact is empty.")
    if len(plain) > MAX_FACT_CHARS:
        raise MemoryError_("too_long", f"A fact is one short sentence (at most {MAX_FACT_CHARS} characters). Longer things belong in a note.")
    if find_secrets(plain):
        raise MemoryError_("secret", "That looks like it contains a password, key or token. I do not keep secrets in my memory.")
    return plain


class Memory:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _open(self) -> sqlite3.Connection:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Created private from the start, never through a link someone left in its place.
            os.close(os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600))
            db = sqlite3.connect(self.path, timeout=5)
            db.execute("CREATE TABLE IF NOT EXISTS facts (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, created TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, created TEXT NOT NULL)")
            return db
        except (OSError, sqlite3.Error):
            raise MemoryError_("io_error", "My memory file could not be opened.") from None

    def facts(self) -> list[Fact]:
        """Everything remembered, oldest first. An unreadable memory is an empty one for reading."""
        try:
            db = self._open()
        except MemoryError_:
            return []
        try:
            rows = db.execute("SELECT id, text, created FROM facts ORDER BY id").fetchall()
        except sqlite3.Error:
            return []
        finally:
            db.close()
        return [Fact(int(i), str(t), str(c)) for i, t, c in rows]

    def add(self, text: str, today: datetime | None = None) -> Fact:
        plain = clean_fact(text)
        known = self.facts()
        if any(f.text.casefold() == plain.casefold() for f in known):
            raise MemoryError_("already_known", "I already remember that.")
        if len(known) >= MAX_FACTS:
            raise MemoryError_("full", f"My memory holds {MAX_FACTS} facts and is full. Remove one first (/memory lists them).")
        created = (today or datetime.now()).strftime("%Y-%m-%d")
        db = self._open()
        try:
            with db:
                number = db.execute("INSERT INTO facts (text, created) VALUES (?, ?)", (plain, created)).lastrowid
        except sqlite3.Error:
            raise MemoryError_("io_error", "The fact could not be saved.") from None
        finally:
            db.close()
        return Fact(int(number), plain, created)

    def get(self, number: int) -> Fact:
        found = next((f for f in self.facts() if f.id == number), None)
        if found is None:
            raise MemoryError_("not_found", f"There is no fact number {number}. /memory lists them.")
        return found

    def forget(self, number: int) -> Fact:
        fact = self.get(number)
        db = self._open()
        try:
            with db:
                db.execute("DELETE FROM facts WHERE id = ?", (fact.id,))
        except sqlite3.Error:
            raise MemoryError_("io_error", "The fact could not be removed.") from None
        finally:
            db.close()
        return fact

    # --- earlier conversations -------------------------------------------------------------

    def chat_notes(self) -> list[ChatNote]:
        """The notes about earlier conversations, oldest first."""
        try:
            db = self._open()
        except MemoryError_:
            return []
        try:
            rows = db.execute("SELECT id, text, created FROM chats ORDER BY id").fetchall()
        except sqlite3.Error:
            return []
        finally:
            db.close()
        return [ChatNote(int(i), str(t), str(c)) for i, t, c in rows]

    def add_chat_note(self, text: str, today: datetime | None = None) -> ChatNote | None:
        """Keep a note about a conversation that ended. None when the text may not be kept."""
        plain = clean_chat_note(text)
        if plain is None:
            return None
        created = (today or datetime.now()).strftime("%Y-%m-%d")
        db = self._open()
        try:
            with db:
                number = db.execute("INSERT INTO chats (text, created) VALUES (?, ?)", (plain, created)).lastrowid
                db.execute("DELETE FROM chats WHERE id NOT IN (SELECT id FROM chats ORDER BY id DESC LIMIT ?)", (MAX_CHAT_NOTES,))
        except sqlite3.Error:
            raise MemoryError_("io_error", "The note could not be saved.") from None
        finally:
            db.close()
        return ChatNote(int(number), plain, created)

    def forget_chat_note(self, number: int) -> ChatNote:
        note = next((n for n in self.chat_notes() if n.id == number), None)
        if note is None:
            raise MemoryError_("not_found", f"There is no conversation note c{number}. /memory lists them.")
        db = self._open()
        try:
            with db:
                db.execute("DELETE FROM chats WHERE id = ?", (note.id,))
        except sqlite3.Error:
            raise MemoryError_("io_error", "The note could not be removed.") from None
        finally:
            db.close()
        return note

    def chats_for_prompt(self) -> str | None:
        """The newest few notes that fit their budget, oldest first, each with its date."""
        chosen: list[ChatNote] = []
        used = 0
        for note in reversed(self.chat_notes()[-CHAT_NOTES_IN_PROMPT:]):
            used += len(note.text) + 16
            if used > CHAT_NOTES_BUDGET_CHARS:
                break
            chosen.append(note)
        return "\n".join(f"  [{n.created}] {n.text}" for n in reversed(chosen)) or None

    def for_prompt(self) -> str | None:
        """The lines put in front of the model: the newest facts that fit the budget, oldest first."""
        chosen: list[Fact] = []
        used = 0
        for fact in reversed(self.facts()):
            used += len(fact.text) + 8
            if used > PROMPT_BUDGET_CHARS:
                break
            chosen.append(fact)
        if not chosen:
            return None
        return "\n".join(f"  [{f.id}] {f.text}" for f in reversed(chosen))
