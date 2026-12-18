"""What the desk keeps: the owner's projects and their terminals (``desk.db``, beside the courses).

Names, folders, times and the owner's own start commands. Never what is on a screen or what was
typed. What really runs is tmux's to say (tmux.py); desk.py puts the two together.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from abel_core.private import private_file

MAX_PROJECTS = 30
MAX_SHELLS = 24  # that have not ended
MAX_AGENTS = 3  # beside them
MAX_NAME = 60
MAX_COMMAND = 1000
_NAME = re.compile(r"t([1-9][0-9]{0,8})")

_TABLES = (
    "CREATE TABLE IF NOT EXISTS projects (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, folder TEXT NOT NULL UNIQUE)",
    "CREATE TABLE IF NOT EXISTS terminals (id INTEGER PRIMARY KEY AUTOINCREMENT, project INTEGER NOT NULL REFERENCES projects(id), "
    "kind TEXT NOT NULL, title TEXT NOT NULL, folder TEXT NOT NULL, command TEXT NOT NULL DEFAULT '', started TEXT NOT NULL, "
    "ended TEXT, code INTEGER)",
    # A project's plan (objectives.py): ``next`` is the next free id, kept when the plan is thrown away.
    "CREATE TABLE IF NOT EXISTS plans (project INTEGER PRIMARY KEY REFERENCES projects(id), goal TEXT NOT NULL, revision INTEGER NOT NULL, "
    "next INTEGER NOT NULL, stamp INTEGER NOT NULL, wants TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE IF NOT EXISTS objectives (project INTEGER NOT NULL REFERENCES projects(id), key TEXT NOT NULL, place INTEGER NOT NULL, "
    "parent TEXT NOT NULL, title TEXT NOT NULL, goal TEXT NOT NULL, done_when TEXT NOT NULL, needs TEXT NOT NULL, kind TEXT NOT NULL, "
    "agent TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL, terminal TEXT NOT NULL, branch TEXT NOT NULL, handed INTEGER NOT NULL, "
    "changed INTEGER NOT NULL, PRIMARY KEY (project, key))",
)
_AGENTS = ("agent", "branch", "since", "repo", "session")  # columns an older file does not have
_COLUMNS = "id, project, kind, title, folder, command, started, ended, code, " + ", ".join(_AGENTS)


class DeskError(RuntimeError):
    """``code``: io_error, not_found, bad_text, full, exists, bad_folder, still_running, no_tmux, no_terminal; for agents also
    no_agent, bad_agents, denied, busy_folder, no_commit, unsaved, git, not_ready, half_typed, not_sure, keeps_folder; for a plan
    (objectives.py) bad_plan, old_plan, bad_status."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Project:
    id: int
    name: str
    folder: str


@dataclass(frozen=True)
class Terminal:
    id: int
    project: int
    kind: str
    title: str
    folder: str
    command: str  # what the owner had it run; "" for a plain shell
    started: str
    ended: str | None
    code: int | None  # its exit code, when that is known
    agent: str = ""  # which one (agents.py), for a terminal of the kind "agent"
    branch: str = ""  # its own, when it works in a worktree
    since: str = ""  # the commit it began at
    repo: str = ""  # the repository its worktree belongs to
    session: str = ""  # its conversation's id, as its hooks told it

    @property
    def name(self) -> str:
        return f"t{self.id}"


def _line(text: str, limit: int, what: str) -> str:
    if not isinstance(text, str) or not text.isprintable() or len(text.strip()) > limit:
        raise DeskError("bad_text", f"{what} is one line of plain text, at most {limit} characters.")
    return text.strip()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class DeskStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _do(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        """Run ``work(db)`` as one transaction that holds the file from its start."""
        try:
            private_file(self.path)
            with closing(sqlite3.connect(self.path, timeout=5)) as db:
                db.execute("PRAGMA secure_delete = ON")
                db.execute("PRAGMA foreign_keys = ON")
                for table in _TABLES:
                    db.execute(table)
                have = {row[1] for row in db.execute("PRAGMA table_info(terminals)")}
                for column in (*_AGENTS, "launch"):
                    if column not in have:
                        db.execute(f"ALTER TABLE terminals ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
                if "claim_id" not in {row[1] for row in db.execute("PRAGMA table_info(objectives)")}:
                    db.execute("ALTER TABLE objectives ADD COLUMN claim_id INTEGER NOT NULL DEFAULT 0")
                if "wants" not in {row[1] for row in db.execute("PRAGMA table_info(plans)")}:
                    db.execute("ALTER TABLE plans ADD COLUMN wants TEXT NOT NULL DEFAULT ''")
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    return work(db)
        except (OSError, sqlite3.Error):
            raise DeskError("io_error", "The file of projects could not be read or written.") from None

    # --- projects -----------------------------------------------------------------------------

    def projects(self) -> list[Project]:
        return self._do(lambda db: [Project(*row) for row in db.execute("SELECT id, name, folder FROM projects ORDER BY name COLLATE NOCASE, id")])

    def project_at(self, folder: str) -> Project | None:
        return next((project for project in self.projects() if project.folder == folder), None)

    def add_project(self, folder: str, name: str = "") -> Project:
        own = "".join(c for c in os.path.basename(folder) if c.isprintable()).strip()[:MAX_NAME].strip()
        name = _line(name, MAX_NAME, "A project's name") or own or "project"

        def work(db: sqlite3.Connection) -> Project:
            if db.execute("SELECT 1 FROM projects WHERE folder = ?", (folder,)).fetchone():
                raise DeskError("exists", "That folder is a project already.")
            if db.execute("SELECT count(*) FROM projects").fetchone()[0] >= MAX_PROJECTS:
                raise DeskError("full", f"There are {MAX_PROJECTS} projects already: forget one first.")
            return Project(db.execute("INSERT INTO projects (name, folder) VALUES (?, ?)", (name, folder)).lastrowid, name, folder)

        return self._do(work)

    def forget_project(self, project: int) -> None:
        def work(db: sqlite3.Connection) -> None:
            self._project(db, project)
            if db.execute("SELECT 1 FROM terminals WHERE project = ? AND ended IS NULL", (project,)).fetchone():
                raise DeskError("still_running", "Close this project's terminals first.")
            db.execute("DELETE FROM terminals WHERE project = ?", (project,))
            db.execute("DELETE FROM objectives WHERE project = ?", (project,))
            db.execute("DELETE FROM plans WHERE project = ?", (project,))
            db.execute("DELETE FROM projects WHERE id = ?", (project,))

        self._do(work)

    @staticmethod
    def _project(db: sqlite3.Connection, project: int) -> None:
        if db.execute("SELECT 1 FROM projects WHERE id = ?", (project,)).fetchone() is None:
            raise DeskError("not_found", "There is no such project.")

    # --- terminals ----------------------------------------------------------------------------

    def terminals(self, project: int | None = None) -> list[Terminal]:
        found = self._do(lambda db: [Terminal(*row) for row in db.execute(f"SELECT {_COLUMNS} FROM terminals ORDER BY id")])
        return [terminal for terminal in found if project is None or terminal.project == project]

    @staticmethod
    def _terminal(db: sqlite3.Connection, name: str) -> Terminal:
        match = _NAME.fullmatch(name)
        row = db.execute(f"SELECT {_COLUMNS} FROM terminals WHERE id = ?", (int(match[1]),)).fetchone() if match else None
        if row is None:
            raise DeskError("not_found", "There is no such terminal.")
        return Terminal(*row)

    @staticmethod
    def _room(db: sqlite3.Connection, kind: str = "shell") -> None:
        limit = MAX_AGENTS if kind == "agent" else MAX_SHELLS
        if db.execute("SELECT count(*) FROM terminals WHERE ended IS NULL AND kind = ?", (kind,)).fetchone()[0] >= limit:
            raise DeskError("full", f"{limit} agents run already: end one to start another." if kind == "agent" else f"{limit} terminals run already: close one first.")

    def terminal(self, name: str) -> Terminal:
        return self._do(lambda db: self._terminal(db, name))

    def add_terminal(self, project: int, title: str, folder: str, command: str = "") -> Terminal:
        title, command = _line(title, MAX_NAME, "A terminal's name"), _line(command, MAX_COMMAND, "A command")

        def work(db: sqlite3.Connection) -> Terminal:
            self._project(db, project)
            self._room(db)
            taken = {row[0] for row in db.execute("SELECT title FROM terminals WHERE project = ?", (project,))}
            named = title or next(f"shell {n}" for n in range(1, len(taken) + 2) if f"shell {n}" not in taken)
            row = db.execute("INSERT INTO terminals (project, kind, title, folder, command, started) VALUES (?, 'shell', ?, ?, ?, ?)",
                             (project, named, folder, command, _now()))  # fmt: skip
            return self._terminal(db, f"t{row.lastrowid}")

        return self._do(work)

    def free_title(self, project: int, stem: str) -> str:
        """"Codex 1", with the lowest number free in this project."""
        taken = {terminal.title for terminal in self.terminals(project)}
        return next(f"{stem} {n}" for n in range(1, len(taken) + 2) if f"{stem} {n}" not in taken)

    def add_agent(self, project: int, agent: str, title: str, folder: str, branch: str = "", since: str = "", repo: str = "") -> Terminal:
        def work(db: sqlite3.Connection) -> Terminal:
            self._project(db, project)
            self._room(db, "agent")
            row = db.execute("INSERT INTO terminals (project, kind, title, folder, started, agent, branch, since, repo) VALUES (?, 'agent', ?, ?, ?, ?, ?, ?, ?)",
                             (project, title, folder, _now(), agent, branch, since, repo))  # fmt: skip
            return self._terminal(db, f"t{row.lastrowid}")

        return self._do(work)

    def launch(self, name: str, token: str = "") -> str:
        def work(db):
            key = self._terminal(db, name).id
            if token:
                db.execute("UPDATE terminals SET launch = ? WHERE id = ?", (token, key))
            return db.execute("SELECT launch FROM terminals WHERE id = ?", (key,)).fetchone()[0]
        return self._do(work)

    def in_session(self, name: str, session: str) -> None:
        """Its conversation's id, so that "Open again" can go on with it."""
        self._do(lambda db: db.execute("UPDATE terminals SET session = ? WHERE id = ?", (session, self._terminal(db, name).id)))

    def rename(self, name: str, title: str) -> Terminal:
        title = _line(title, MAX_NAME, "A terminal's name")
        if not title:
            raise DeskError("bad_text", "A terminal's name cannot be empty.")

        def work(db: sqlite3.Connection) -> Terminal:
            db.execute("UPDATE terminals SET title = ? WHERE id = ?", (title, self._terminal(db, name).id))
            return self._terminal(db, name)

        return self._do(work)

    def move(self, name: str, project: int) -> Terminal:
        """To another project. It stays in the folder it was started in."""

        def work(db: sqlite3.Connection) -> Terminal:
            self._project(db, project)
            db.execute("UPDATE terminals SET project = ? WHERE id = ?", (project, self._terminal(db, name).id))
            return self._terminal(db, name)

        return self._do(work)

    def ended(self, name: str, code: int | None) -> None:
        """It has ended. Told a second time, the first time and code stay."""
        self._do(lambda db: db.execute("UPDATE terminals SET ended = ?, code = ? WHERE id = ? AND ended IS NULL", (_now(), code, self._terminal(db, name).id)))

    def room(self, kind: str = "shell") -> None:
        """Raises ``full`` when no other terminal of this kind may start."""
        self._do(lambda db: self._room(db, kind))

    def again(self, name: str) -> Terminal:
        def work(db: sqlite3.Connection) -> Terminal:
            terminal = self._terminal(db, name)
            if terminal.ended is not None:
                self._room(db, terminal.kind)
            db.execute("UPDATE terminals SET ended = NULL, code = NULL, started = ? WHERE id = ?", (_now(), terminal.id))
            return self._terminal(db, name)

        return self._do(work)

    def drop(self, name: str) -> None:
        self._do(lambda db: db.execute("DELETE FROM terminals WHERE id = ?", (self._terminal(db, name).id,)))
