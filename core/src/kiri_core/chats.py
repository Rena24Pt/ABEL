"""Saved chats and their folders.

A conversation is kept only when the owner saves it (or starts it inside a folder). What is kept is
what they said and what Mr. Kiri answered, with times: never what a tool returned (file contents),
never a confirmation card, and anything shaped like a secret is blanked before it is written. A chat
in which a local-only folder was read is marked local-only for good.

A folder sorts chats and may carry its own instructions and brain for the chats in it.

This is only the store: a private SQLite file beside the memory, opened for one small transaction
at a time. It knows nothing about models or agents; who may open which chat is decided in agent.py.
"""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from kiri_core.outgoing import blank_secrets, find_secrets

MAX_FOLDERS = 50
MAX_CHATS = 500
MAX_TURNS = 2000  # in one chat
MAX_TITLE = 80
MAX_INSTRUCTIONS = 2000
MAX_QUESTION = 4000
MAX_ANSWER = 8000
MAX_SUMMARY = 800
FOLDER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")  # one word, so it can be typed in a command
RESERVED = ("unsorted", "none")  # what the commands say for "no folder" and "no brain"
_BRAIN_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_KEEP = ...  # "leave this as it is"

_TABLES = (
    "CREATE TABLE IF NOT EXISTS folders (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, "
    "instructions TEXT NOT NULL DEFAULT '', brain TEXT, created TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY AUTOINCREMENT, folder INTEGER REFERENCES folders(id), title TEXT NOT NULL, "
    "created TEXT NOT NULL, updated TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0, local_only INTEGER NOT NULL DEFAULT 0, "
    "summary TEXT NOT NULL DEFAULT '', summarised INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY AUTOINCREMENT, chat INTEGER NOT NULL REFERENCES chats(id), "
    "question TEXT NOT NULL, answer TEXT NOT NULL, at TEXT NOT NULL)",
)


class ChatsError(RuntimeError):
    """``code``: io_error, not_found, exists, bad_name, bad_text, full, secret."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Folder:
    name: str
    instructions: str
    brain: str | None
    chats: int


@dataclass(frozen=True)
class Chat:
    id: int
    title: str
    folder: str | None
    created: str
    updated: str
    turns: int
    local_only: bool
    summary: str
    summarised: int  # how many of its turns, from the first, the summary covers


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str
    at: str


def _plain(text: str, lines: bool) -> str:
    """Text without control characters; line breaks stay only where ``lines`` says so."""
    keep = "\n" if lines else ""
    text = text.replace("\r\n", "\n")
    return "".join(c if (ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F) or c in keep else (" " if c in "\n\r\t" else "") for c in text)


def _title(text: Any) -> str:
    if not isinstance(text, str):
        raise ChatsError("bad_text", "A title is a short line of text.")
    title = " ".join(blank_secrets(_plain(text, lines=False)).split())[:MAX_TITLE].strip()
    if not title:
        raise ChatsError("bad_text", "A title cannot be empty.")
    return title


def _said(text: Any, limit: int) -> str:
    if not isinstance(text, str):
        raise ChatsError("bad_text", "A turn of a chat is text.")
    return blank_secrets(_plain(text, lines=True))[:limit]


def _folder_name(name: Any) -> str:
    if not isinstance(name, str) or not FOLDER_NAME.fullmatch(name) or name.lower() in RESERVED:
        raise ChatsError("bad_name", "A folder's name is one word of letters, digits, - and _ (up to 40), and not 'unsorted' or 'none'.")
    return name


def _now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")


class Chats:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    # --- the file -----------------------------------------------------------------------------

    def _open(self) -> sqlite3.Connection:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Created private from the start, never through a link someone left in its place.
            os.close(os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600))
            db = sqlite3.connect(self.path, timeout=5)
            db.execute("PRAGMA secure_delete = ON")  # a deleted chat's text is overwritten, not just unlinked
            db.execute("PRAGMA foreign_keys = ON")
            for table in _TABLES:
                db.execute(table)
            return db
        except (OSError, sqlite3.Error):
            raise ChatsError("io_error", "The file of saved chats could not be opened.") from None

    def _do(self, work):
        """Run ``work(db)`` as one transaction. Anything the database raises is an ``io_error``."""
        db = self._open()
        try:
            with closing(db), db:
                return work(db)
        except sqlite3.Error:
            raise ChatsError("io_error", "The file of saved chats could not be read or written.") from None

    # --- folders ------------------------------------------------------------------------------

    @staticmethod
    def _folder_id(db: sqlite3.Connection, name: str | None) -> int | None:
        if name is None:
            return None
        row = db.execute("SELECT id FROM folders WHERE name = ? COLLATE NOCASE", (name,)).fetchone() if isinstance(name, str) else None
        if row is None:
            raise ChatsError("not_found", "There is no folder of that name.")
        return row[0]

    @staticmethod
    def _folder(db: sqlite3.Connection, name: str) -> Folder:
        row = db.execute(
            "SELECT f.name, f.instructions, f.brain, (SELECT COUNT(*) FROM chats c WHERE c.folder = f.id) FROM folders f WHERE f.name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        if row is None:
            raise ChatsError("not_found", "There is no folder of that name.")
        return Folder(*row)

    def folders(self) -> list[Folder]:
        def work(db):
            rows = db.execute("SELECT f.name, f.instructions, f.brain, (SELECT COUNT(*) FROM chats c WHERE c.folder = f.id) FROM folders f ORDER BY f.name COLLATE NOCASE")
            return [Folder(*row) for row in rows]

        return self._do(work)

    def folder(self, name: str) -> Folder:
        return self._do(lambda db: self._folder(db, name))

    def add_folder(self, name: str) -> Folder:
        name = _folder_name(name)

        def work(db):
            if db.execute("SELECT 1 FROM folders WHERE name = ? COLLATE NOCASE", (name,)).fetchone():
                raise ChatsError("exists", f"There is already a folder called {name}.")
            if db.execute("SELECT COUNT(*) FROM folders").fetchone()[0] >= MAX_FOLDERS:
                raise ChatsError("full", f"There are {MAX_FOLDERS} folders already: delete one first.")
            db.execute("INSERT INTO folders (name, created) VALUES (?, ?)", (name, _now()))
            return self._folder(db, name)

        return self._do(work)

    def rename_folder(self, name: str, new: str) -> Folder:
        new = _folder_name(new)

        def work(db):
            folder = self._folder_id(db, name)
            taken = db.execute("SELECT id FROM folders WHERE name = ? COLLATE NOCASE", (new,)).fetchone()
            if taken is not None and taken[0] != folder:
                raise ChatsError("exists", f"There is already a folder called {new}.")
            db.execute("UPDATE folders SET name = ? WHERE id = ?", (new, folder))
            return self._folder(db, new)

        return self._do(work)

    def set_folder(self, name: str, *, instructions: Any = _KEEP, brain: Any = _KEEP) -> Folder:
        """Set a folder's instructions and/or its brain. What is not named stays; None or "" clears."""
        if instructions is not _KEEP:
            if instructions is not None and not isinstance(instructions, str):
                raise ChatsError("bad_text", "A folder's instructions are text.")
            instructions = _plain(instructions or "", lines=True).strip()
            if len(instructions) > MAX_INSTRUCTIONS:
                raise ChatsError("bad_text", f"A folder's instructions may be at most {MAX_INSTRUCTIONS} characters; these are {len(instructions)}.")
            if find_secrets(instructions):
                raise ChatsError("secret", "Those instructions look like they contain a password, key or token. I do not keep secrets.")
        if brain is not _KEEP:
            brain = brain or None
            if brain is not None and (not isinstance(brain, str) or not _BRAIN_NAME.fullmatch(brain)):
                raise ChatsError("bad_name", "That is not the name of a brain.")

        def work(db):
            folder = self._folder_id(db, name)
            if instructions is not _KEEP:
                db.execute("UPDATE folders SET instructions = ? WHERE id = ?", (instructions, folder))
            if brain is not _KEEP:
                db.execute("UPDATE folders SET brain = ? WHERE id = ?", (brain, folder))
            return self._folder(db, name)

        return self._do(work)

    def delete_folder(self, name: str) -> int:
        """Delete a folder. Its chats are not deleted: they become unsorted. Returns how many."""

        def work(db):
            folder = self._folder_id(db, name)
            moved = db.execute("UPDATE chats SET folder = NULL WHERE folder = ?", (folder,)).rowcount
            db.execute("DELETE FROM folders WHERE id = ?", (folder,))
            return moved

        return self._do(work)

    # --- chats --------------------------------------------------------------------------------

    _CHAT = ("SELECT c.id, c.title, f.name, c.created, c.updated, (SELECT COUNT(*) FROM turns t WHERE t.chat = c.id), c.local_only, c.summary, c.summarised "
             "FROM chats c LEFT JOIN folders f ON f.id = c.folder ")  # fmt: skip

    @classmethod
    def _chat(cls, db: sqlite3.Connection, chat: Any) -> Chat:
        row = db.execute(cls._CHAT + "WHERE c.id = ?", (chat,)).fetchone() if isinstance(chat, int) and not isinstance(chat, bool) else None
        if row is None:
            raise ChatsError("not_found", "There is no saved chat with that number.")
        return Chat(*row[:6], bool(row[6]), *row[7:])

    @staticmethod
    def _touch(db: sqlite3.Connection, chat: int) -> None:
        """Mark the chat as the one used last (lists show the newest first)."""
        top = db.execute("SELECT COALESCE(MAX(used), 0) + 1 FROM chats").fetchone()[0]
        db.execute("UPDATE chats SET updated = ?, used = ? WHERE id = ?", (_now(), top, chat))

    def chats(self, folder: str | None = None, *, unsorted: bool = False) -> list[Chat]:
        """Saved chats, the one used last first: of one folder, the unsorted ones, or (neither) all."""

        def work(db):
            where, values = "", ()
            if folder is not None:
                where, values = "WHERE c.folder = ? ", (self._folder_id(db, folder),)
            elif unsorted:
                where = "WHERE c.folder IS NULL "
            rows = db.execute(self._CHAT + where + "ORDER BY c.used DESC, c.id DESC", values).fetchall()
            return [Chat(*row[:6], bool(row[6]), *row[7:]) for row in rows]

        return self._do(work)

    def get(self, chat: int) -> Chat:
        return self._do(lambda db: self._chat(db, chat))

    def create(self, title: str, folder: str | None, turns: list[tuple[str, str]], local_only: bool) -> Chat:
        title = _title(title)
        said = [(_said(q, MAX_QUESTION), _said(a, MAX_ANSWER)) for q, a in turns]
        if not said:
            raise ChatsError("bad_text", "There is nothing to save yet.")

        def work(db):
            place = self._folder_id(db, folder)
            if db.execute("SELECT COUNT(*) FROM chats").fetchone()[0] >= MAX_CHATS:
                raise ChatsError("full", f"There are {MAX_CHATS} saved chats already: delete some first.")
            now = _now()
            new = db.execute("INSERT INTO chats (folder, title, created, updated, local_only) VALUES (?, ?, ?, ?, ?)",
                             (place, title, now, now, 1 if local_only else 0)).lastrowid  # fmt: skip
            db.executemany("INSERT INTO turns (chat, question, answer, at) VALUES (?, ?, ?, ?)", [(new, q, a, now) for q, a in said[-MAX_TURNS:]])
            self._touch(db, new)
            return self._chat(db, new)

        return self._do(work)

    def add_turn(self, chat: int, question: str, answer: str, local_only: bool) -> None:
        question, answer = _said(question, MAX_QUESTION), _said(answer, MAX_ANSWER)

        def work(db):
            known = self._chat(db, chat)
            if known.turns >= MAX_TURNS:
                raise ChatsError("full", f"This chat has {MAX_TURNS} turns, which is as long as a saved chat gets. Start a new one.")
            db.execute("INSERT INTO turns (chat, question, answer, at) VALUES (?, ?, ?, ?)", (chat, question, answer, _now()))
            if local_only:  # it only ever turns on
                db.execute("UPDATE chats SET local_only = 1 WHERE id = ?", (chat,))
            self._touch(db, chat)

        self._do(work)

    def turns(self, chat: int) -> list[Turn]:
        def work(db):
            self._chat(db, chat)
            return [Turn(*row) for row in db.execute("SELECT question, answer, at FROM turns WHERE chat = ? ORDER BY id", (chat,))]

        return self._do(work)

    def rename(self, chat: int, title: str) -> Chat:
        title = _title(title)

        def work(db):
            self._chat(db, chat)
            db.execute("UPDATE chats SET title = ? WHERE id = ?", (title, chat))
            return self._chat(db, chat)

        return self._do(work)

    def move(self, chat: int, folder: str | None) -> Chat:
        def work(db):
            self._chat(db, chat)
            db.execute("UPDATE chats SET folder = ? WHERE id = ?", (self._folder_id(db, folder), chat))
            return self._chat(db, chat)

        return self._do(work)

    def delete(self, chat: int) -> Chat:
        def work(db):
            gone = self._chat(db, chat)
            db.execute("DELETE FROM turns WHERE chat = ?", (chat,))
            db.execute("DELETE FROM chats WHERE id = ?", (chat,))
            return gone

        return self._do(work)

    def set_summary(self, chat: int, summary: str, summarised: int) -> None:
        text = " ".join(blank_secrets(_plain(summary if isinstance(summary, str) else "", lines=False)).split())[:MAX_SUMMARY]

        def work(db):
            self._chat(db, chat)
            db.execute("UPDATE chats SET summary = ?, summarised = ? WHERE id = ?", (text, max(0, int(summarised)), chat))

        self._do(work)
