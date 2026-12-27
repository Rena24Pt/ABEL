"""What the desk keeps: the owner's projects and their terminals (``desk.db``, beside the courses).

Names, folders, times and the owner's own start commands. Never what is on a screen or what was
typed. What really runs is tmux's to say (tmux.py); desk.py puts the two together.
"""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from collections.abc import Callable, Sequence
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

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
# A conflict belongs to the launch, never to the saved conversation. The
# private storage tag cannot occur in a hex token and is never sent over IPC.
_CONFLICT = "conflict:"
_COLUMNS = "id, project, kind, title, folder, command, started, ended, code, " + ", ".join(_AGENTS) + f", launch GLOB '{_CONFLICT}*'"


class DeskError(RuntimeError):
    """``code``: io_error, not_found, bad_text, full, exists, bad_folder, still_running, no_tmux, no_terminal; for agents also
    no_agent, bad_agents, denied, busy_folder, no_commit, unsaved, git, not_ready, half_typed, not_sure, keeps_folder, old_card, no_branch,
    other_branch; for a plan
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
    conflicted: bool = False

    @property
    def name(self) -> str:
        return f"t{self.id}"


def _line(text: str, limit: int, what: str) -> str:
    if not isinstance(text, str) or not text.isprintable() or len(text.strip()) > limit:
        raise DeskError("bad_text", f"{what} is one line of plain text, at most {limit} characters.")
    return text.strip()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _v1(db: sqlite3.Connection) -> None:
    # Bring pre-hand-off desks to the last unversioned schema first.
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

    db.execute("ALTER TABLE plans RENAME TO old_plans")
    db.execute("ALTER TABLE objectives RENAME TO old_objectives")
    db.execute("""CREATE TABLE plans (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project INTEGER NOT NULL REFERENCES projects(id),
        name TEXT NOT NULL COLLATE NOCASE, state TEXT NOT NULL DEFAULT 'active'
            CHECK(state IN ('active','paused','completed','archived')),
        selected INTEGER NOT NULL DEFAULT 0 CHECK(selected IN (0,1)),
        created TEXT NOT NULL, modified TEXT NOT NULL,
        goal TEXT NOT NULL DEFAULT '', wants TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 0,
        next INTEGER NOT NULL DEFAULT 1, stamp INTEGER NOT NULL DEFAULT 0,
        UNIQUE(project,id), UNIQUE(project,name))""")
    db.execute("CREATE UNIQUE INDEX selection ON plans(project) WHERE selected=1")
    db.execute("""CREATE TABLE objectives (
        project INTEGER NOT NULL, plan INTEGER NOT NULL, key TEXT NOT NULL, place INTEGER NOT NULL,
        parent TEXT NOT NULL, title TEXT NOT NULL, goal TEXT NOT NULL, done_when TEXT NOT NULL,
        needs TEXT NOT NULL, kind TEXT NOT NULL, agent TEXT NOT NULL, status TEXT NOT NULL,
        note TEXT NOT NULL, terminal TEXT NOT NULL, branch TEXT NOT NULL, handed INTEGER NOT NULL,
        changed INTEGER NOT NULL, claim_id INTEGER NOT NULL, PRIMARY KEY(plan,key),
        FOREIGN KEY(project,plan) REFERENCES plans(project,id) ON DELETE CASCADE)""")
    # Materialise local references so even forward links must resolve by commit.
    db.execute("""CREATE TABLE objective_links (
        plan INTEGER NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
        FOREIGN KEY(plan,source) REFERENCES objectives(plan,key) ON DELETE CASCADE,
        FOREIGN KEY(plan,target) REFERENCES objectives(plan,key) DEFERRABLE INITIALLY DEFERRED)""")
    for event in ("INSERT", "UPDATE"):
        db.execute(f"""CREATE TRIGGER links_{event} AFTER {event} ON objectives BEGIN
            DELETE FROM objective_links WHERE plan=new.plan AND source=new.key;
            INSERT INTO objective_links SELECT new.plan,new.key,value FROM json_each(new.needs)
                UNION SELECT new.plan,new.key,new.parent WHERE new.parent!='';
            END""")
    # Keep a conversation bound even after its objective is reopened or dropped.
    db.execute("ALTER TABLE terminals ADD COLUMN plan INTEGER")
    db.execute("""CREATE TABLE progress (
        plan INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
        stamp INTEGER NOT NULL, key TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
        terminal TEXT NOT NULL, branch TEXT NOT NULL, recorded TEXT NOT NULL, PRIMARY KEY(plan,stamp,key))""")
    now = _now()
    db.execute("""INSERT INTO plans(id,project,name,selected,created,modified,goal,wants,revision,next,stamp)
        SELECT p.id,p.id,'Main',1,?,?,coalesce(o.goal,''),coalesce(o.wants,''),coalesce(o.revision,0),
               coalesce(o.next,1),coalesce(o.stamp,0) FROM projects p LEFT JOIN old_plans o ON o.project=p.id""", (now, now))
    columns = "project,key,place,parent,title,goal,done_when,needs,kind,agent,status,note,terminal,branch,handed,changed,claim_id"
    db.execute(f"INSERT INTO objectives(plan,{columns}) SELECT project,{columns} FROM old_objectives")
    db.execute("""UPDATE terminals SET plan=(SELECT plan FROM objectives WHERE terminal='t'||terminals.id LIMIT 1)
                  WHERE kind='agent'""")
    db.execute("""INSERT INTO progress SELECT plan,stamp,key,status,note,terminal,branch,?
                  FROM objectives JOIN plans ON plans.id=objectives.plan WHERE status!='pending'""", (now,))
    if db.execute("SELECT project FROM old_plans EXCEPT SELECT project FROM plans").fetchone():
        raise sqlite3.IntegrityError("Missing project")
    db.execute("DROP TABLE old_objectives")
    db.execute("DROP TABLE old_plans")


def _v2(db: sqlite3.Connection) -> None:
    for table, columns in (
        ("plans", ("uid",)),
        ("objectives", ("model", "effort", "chosen", "file_id")),
        ("terminals", ("model", "effort", "says")),
    ):
        for column in columns:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    for (plan,) in db.execute("SELECT id FROM plans").fetchall():
        db.execute("UPDATE plans SET uid=? WHERE id=?", (str(uuid4()), plan))

    db.execute("CREATE UNIQUE INDEX file_ids ON objectives(plan, file_id) WHERE file_id != ''")
    db.execute("""CREATE TABLE plan_revisions (
        plan INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
        mark TEXT NOT NULL, made TEXT NOT NULL, what TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(plan, revision))""")
    db.execute("""CREATE TABLE presets (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE, agent TEXT NOT NULL,
        model TEXT NOT NULL, effort TEXT NOT NULL, kinds TEXT NOT NULL)""")
    db.execute("""CREATE TABLE agent_models (
        agent TEXT PRIMARY KEY, found TEXT NOT NULL, program TEXT NOT NULL, data TEXT NOT NULL)""")
    db.execute("""CREATE TABLE model_acks (
        agent TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL, program TEXT NOT NULL, given TEXT NOT NULL,
        PRIMARY KEY(agent, model, effort))""")
    db.execute("""CREATE TABLE merges (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project INTEGER NOT NULL REFERENCES projects(id),
        kind TEXT NOT NULL CHECK(kind IN ('merge','undo','again')), of INTEGER REFERENCES merges(id),
        state TEXT NOT NULL CHECK(state IN ('writing','settled','dropped')),
        target TEXT NOT NULL, before TEXT NOT NULL, result TEXT NOT NULL,
        branch TEXT NOT NULL, tip TEXT NOT NULL, since TEXT NOT NULL,
        folder_gone INTEGER NOT NULL DEFAULT 0, branch_gone INTEGER NOT NULL DEFAULT 0, recorded TEXT NOT NULL)""")
    # The record of a merge must survive deletion of its plan.
    db.execute("""CREATE TABLE merge_objectives (
        merge INTEGER NOT NULL REFERENCES merges(id) ON DELETE CASCADE, plan INTEGER NOT NULL, key TEXT NOT NULL,
        becomes TEXT NOT NULL CHECK(becomes IN ('','done','pending')), PRIMARY KEY(merge, plan, key))""")


def _v3(db: sqlite3.Connection) -> None:
    """Standalone synthetic Runs. Leave every Workflow table and trigger alone."""
    db.execute("""CREATE TABLE run_executor (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), epoch INTEGER NOT NULL CHECK(epoch>=0),
        lock_identity TEXT, last_ms INTEGER NOT NULL DEFAULT 0)""")
    db.execute("INSERT INTO run_executor(singleton,epoch) VALUES(1,0)")
    db.execute("""CREATE TABLE runs (
        id TEXT PRIMARY KEY NOT NULL, project INTEGER NOT NULL REFERENCES projects(id),
        owner TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0, exported INTEGER NOT NULL DEFAULT 0,
        phase TEXT NOT NULL, hold TEXT, return_phase TEXT,
        scope TEXT NOT NULL, scope_version INTEGER NOT NULL, grant_digest TEXT, policy_version INTEGER NOT NULL,
        issued INTEGER, expires INTEGER NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
        cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
        corrections INTEGER NOT NULL DEFAULT 0 CHECK(corrections BETWEEN 0 AND 2),
        challenge TEXT, attempt INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE run_attempts (
        run TEXT NOT NULL REFERENCES runs(id), ordinal INTEGER NOT NULL,
        role TEXT NOT NULL, identity TEXT NOT NULL, generation INTEGER NOT NULL, input_digest TEXT NOT NULL,
        launch TEXT NOT NULL UNIQUE, connection TEXT, thread TEXT, turn TEXT, process TEXT,
        state TEXT NOT NULL, started INTEGER NOT NULL, ended INTEGER, outcome TEXT,
        PRIMARY KEY(run,ordinal))""")
    db.execute("""CREATE TABLE run_events (
        run TEXT NOT NULL REFERENCES runs(id), sequence INTEGER NOT NULL,
        id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, at INTEGER NOT NULL, actor TEXT NOT NULL,
        cause TEXT NOT NULL, metadata TEXT NOT NULL, audit TEXT NOT NULL,
        PRIMARY KEY(run,sequence))""")
    for action in ("UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER immutable_events_{action} BEFORE {action} ON run_events
                       BEGIN SELECT RAISE(ABORT,'Run history is immutable'); END""")
    db.execute("""CREATE TABLE run_requests (
        actor TEXT NOT NULL, request TEXT NOT NULL, digest TEXT NOT NULL, run TEXT NOT NULL REFERENCES runs(id),
        reply TEXT NOT NULL, challenge TEXT UNIQUE, PRIMARY KEY(actor,request))""")
    db.execute("""CREATE TABLE run_effects (
        id TEXT PRIMARY KEY NOT NULL, run TEXT NOT NULL, attempt INTEGER NOT NULL,
        operation TEXT NOT NULL, ordinal INTEGER NOT NULL, expected INTEGER NOT NULL, epoch INTEGER NOT NULL,
        connection TEXT NOT NULL, binding TEXT, state TEXT NOT NULL
            CHECK(state IN ('pending','sending','submission_uncertain','received','withdrawn')),
        ticket TEXT, receipt TEXT, audit_state TEXT NOT NULL DEFAULT 'pending',
        UNIQUE(run,attempt,operation,ordinal), FOREIGN KEY(run,attempt) REFERENCES run_attempts(run,ordinal))""")
    db.execute("""CREATE TABLE run_reservations (
        run TEXT NOT NULL, attempt INTEGER NOT NULL, kind TEXT NOT NULL, resource TEXT NOT NULL,
        state TEXT NOT NULL, proof TEXT, maximum INTEGER, charged INTEGER, day INTEGER,
        PRIMARY KEY(run,attempt,kind,resource), FOREIGN KEY(run,attempt) REFERENCES run_attempts(run,ordinal))""")
    db.execute("""CREATE UNIQUE INDEX live_resource ON run_reservations(kind,resource)
                  WHERE kind IN ('slot','checkout') AND state!='released'""")


# Entry n upgrades version n to n+1. Append only. Steps must leave the transaction
# to the caller (in particular, executescript would commit before running the SQL).
_MIGRATIONS = (_v1, _v2)


def _new_plan(db: sqlite3.Connection, project: int, name: str, now: str, *, selected: bool = False) -> int:
    return db.execute("INSERT INTO plans(project,name,selected,created,modified,uid) VALUES (?,?,?,?,?,?)",
                      (project, name, selected, now, now, str(uuid4()))).lastrowid


class DeskStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _steps(self):
        # Only the locked SyntheticDesk opts into the next migration.
        return _MIGRATIONS

    def _prepare_file(self) -> None:
        private_file(self.path)

    def _do(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        """Reserve the writer before checking the version, including after each committed step."""
        upgrading = False
        try:
            self._prepare_file()
            with closing(sqlite3.connect(self.path, timeout=5)) as db:
                db.execute("PRAGMA secure_delete = ON")
                db.execute("PRAGMA foreign_keys = ON")
                while True:
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        version = db.execute("PRAGMA user_version").fetchone()[0]
                        if version == len(self._steps()):
                            return work(db)
                        if not 0 <= version < len(self._steps()):
                            raise DeskError("io_error", "This desk needs a newer ABEL.")
                        upgrading = True
                        self._upgrade(db, version)
                    upgrading = False  # The connection context has committed the new version.
        except (OSError, sqlite3.Error):
            if upgrading:
                raise DeskError("io_error", "The desk could not be backed up or upgraded. Check state storage.") from None
            raise DeskError("io_error", "The file of projects could not be read or written.") from None

    def _upgrade(self, db: sqlite3.Connection, version: int) -> None:
        # A fresh file has no previous state. Build it in a single transaction.
        fresh = version == 0 and not db.execute("SELECT 1 FROM sqlite_schema").fetchone()
        if not fresh:
            self._backup(version)
        steps = self._steps()
        stop = len(steps) if fresh else version + 1
        for current in range(version, stop):
            steps[current](db)
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise sqlite3.IntegrityError("Broken desk references")
            db.execute(f"PRAGMA user_version={current + 1}")

    def _backup(self, version: int) -> None:
        # The writer reservation excludes changes while a second connection copies committed pages, including WAL.
        label = "plans" if version == 0 else f"v{version + 1}"
        fd, path = tempfile.mkstemp(prefix=f"{self.path.name}.before-{label}-", suffix=".partial", dir=self.path.parent)
        # Keep the original file open so a replacement at this name can be distinguished.
        with os.fdopen(fd, "rb") as partial:
            created = os.fstat(partial.fileno())
            try:
                with closing(sqlite3.connect(self.path)) as source, closing(sqlite3.connect(path)) as backup:
                    source.backup(backup)
                    if (backup.execute("PRAGMA user_version").fetchone()[0] != version
                            or backup.execute("PRAGMA page_count").fetchone() != source.execute("PRAGMA page_count").fetchone()
                            or backup.execute("PRAGMA integrity_check").fetchall() != [("ok",)]):
                        raise sqlite3.DatabaseError("Invalid desk backup")
                if not os.path.samestat(created, os.lstat(path)):
                    raise OSError("Desk backup replaced")
                # Publish only complete snapshots, without replacing an earlier backup.
                os.link(path, Path(path).with_suffix(".bak"))
            finally:
                with suppress(OSError):
                    if os.path.samestat(created, os.lstat(path)):
                        os.unlink(path)
        # SQLite synced the copy. Persist its recovery name before touching the source.
        directory = os.open(self.path.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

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
            project = db.execute("INSERT INTO projects (name, folder) VALUES (?, ?)", (name, folder)).lastrowid
            _new_plan(db, project, "Main", _now(), selected=True)
            return Project(project, name, folder)

        return self._do(work)

    def forget_project(self, project: int) -> None:
        def work(db: sqlite3.Connection) -> None:
            self._project(db, project)
            if db.execute("SELECT 1 FROM terminals WHERE project = ? AND ended IS NULL", (project,)).fetchone():
                raise DeskError("still_running", "Close this project's terminals first.")
            db.execute("DELETE FROM terminals WHERE project = ?", (project,))
            db.execute("DELETE FROM objectives WHERE project = ?", (project,))
            db.execute("DELETE FROM plans WHERE project = ?", (project,))
            # Delete each merge and its undo/again chain together. The objective records cascade.
            db.execute("DELETE FROM merges WHERE project = ?", (project,))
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
        """Return the exact supervisor token. Only a fresh launch clears a conflict."""
        def work(db):
            key = self._terminal(db, name).id
            if token:
                db.execute("UPDATE terminals SET launch = ? WHERE id = ?", (token, key))
            return db.execute("SELECT launch FROM terminals WHERE id = ?", (key,)).fetchone()[0].removeprefix(_CONFLICT)
        return self._do(work)

    def mark_conflict(self, name: str) -> None:
        """Remember the block across core restarts, atomically with the current launch."""
        def work(db):
            row = self._terminal(db, name)
            if not row.conflicted and row.ended is None:
                db.execute("UPDATE terminals SET launch = ? || launch WHERE id = ?", (_CONFLICT, row.id))
        self._do(work)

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
            if db.execute("SELECT plan FROM terminals WHERE id=?", (self._terminal(db, name).id,)).fetchone()[0] is not None:
                raise DeskError("not_ready", "That agent belongs to a plan in its project.")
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

    def drop(self, name: str, heirs: Sequence[str] = ()) -> None:
        """``heirs``: terminals that go on in its worktree. What is known of where that began and whose it is goes to them."""

        def work(db: sqlite3.Connection) -> None:
            row = self._terminal(db, name)
            for heir in heirs if row.repo else ():
                db.execute("UPDATE terminals SET since = ?, repo = ? WHERE id = ?", (row.since, row.repo, self._terminal(db, heir).id))
            db.execute("DELETE FROM terminals WHERE id = ?", (row.id,))

        self._do(work)
