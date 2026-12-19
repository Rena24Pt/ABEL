"""A project's plan: one goal, split into objectives (``desk.db``, beside the terminals).

Only the owner changes it, or a hand-off they said yes to. No model writes here: a draft is a proposal the
owner accepts (drafting.py), and what an agent says about being finished is never read.

The rules are the design's (docs/app-mode-design.md, part 1b): at most 40 objectives on two levels, an id is
never used again, and an edit names the revision it was made on: an older one is refused, not merged.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace

from abel_core.desk_store import DeskError, DeskStore, _line

KINDS = ("build", "fix", "review", "research", "write")
STATUSES = ("pending", "in-progress", "done", "blocked", "cancelled")
MAX_OBJECTIVES, MAX_TITLE, MAX_GOAL, MAX_CHECK, MAX_CHECKS, MAX_NOTE = 40, 80, 1000, 200, 6, 300
MAX_AGENT = 40
MAX_WANTS = 4000  # characters: with an objective's own words, a brief stays inside what an agent is sent
STARTING = "starting"  # the terminal of a claim whose new agent is on its way: never a terminal's id
_KEY = re.compile(r"O[1-9][0-9]{0,5}")
# What the owner may set, from each status (an objective with parts has none of its own).
_STEPS = {
    "pending": ("in-progress", "blocked", "cancelled"),
    "in-progress": ("done", "blocked", "cancelled", "pending"),
    "blocked": ("pending", "cancelled"),
    "done": ("pending",),
    "cancelled": ("pending",),
}
_OLD = "The plan changed meanwhile. Look at it again."


@dataclass(frozen=True)
class Objective:
    key: str  # "O3"
    title: str
    goal: str
    done_when: tuple[str, ...]  # 1 to 6
    needs: tuple[str, ...] = ()
    parent: str = ""
    kind: str = "build"
    agent: str = ""  # "": any
    status: str = "pending"  # of one with parts: worked out, never kept
    note: str = ""  # why it is blocked or cancelled
    terminal: str = ""  # who is on it, or was
    branch: str = ""  # where that work is
    handed: int = 0  # the revision it was handed over at; 0: never
    claim_id: int = 0
    changed: int = 0  # the revision its content last changed at


@dataclass(frozen=True)
class Plan:
    project: int
    goal: str
    revision: int
    objectives: tuple[Objective, ...]
    stamp: int
    wants: str = ""  # what the owner wants for the whole project: for ABEL's draft and every brief


def _bad(message: str) -> DeskError:
    return DeskError("bad_plan", message)


def _plain(text: object, limit: int, lines: bool = False) -> bool:
    return isinstance(text, str) and bool(text.strip()) and len(text) <= limit and all(part.isprintable() for part in (text.split("\n") if lines else [text]))


def _wants(text: str) -> str:
    if not isinstance(text, str):
        raise DeskError("bad_text", "Project instructions must be plain text.")
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    if len(text) > MAX_WANTS:
        raise DeskError("bad_text", f"Project instructions exceed the limit of {MAX_WANTS} characters.")
    for char in text:
        if char != "\n" and not char.isprintable():
            raise DeskError("bad_text", f"Invalid character U+{ord(char):04X} in project instructions.")
    return text.strip()


def _goal(text: str) -> str:
    if not isinstance(text, str) or len(text) > MAX_GOAL or not all(part.isprintable() for part in text.split("\n")):
        raise DeskError("bad_text", f"The plan's goal is plain text, at most {MAX_GOAL} characters.")
    return text.strip()


def _leaves(objectives: Sequence[Objective], key: str) -> list[str]:
    parts = [o.key for o in objectives if o.parent == key]
    return parts or [key]


def check(objectives: Sequence[Objective]) -> None:
    """Refuse a plan that cannot be worked, with a sentence that names the objective."""
    if not objectives:
        raise _bad("A plan has at least one objective.")
    if len(objectives) > MAX_OBJECTIVES:
        raise _bad(f"A plan has at most {MAX_OBJECTIVES} objectives.")
    keys = [o.key for o in objectives]
    known = set(keys)
    if len(known) != len(keys):
        raise _bad("Two objectives have the same id.")
    by_key = {o.key: o for o in objectives}
    for o in objectives:
        if not isinstance(o.key, str) or not _KEY.fullmatch(o.key):
            raise _bad(f"{o.key!r} is not an objective's id.")
        if not _plain(o.title, MAX_TITLE):
            raise _bad(f"{o.key} needs a title: one line, at most {MAX_TITLE} characters.")
        if not _plain(o.goal, MAX_GOAL, lines=True):
            raise _bad(f"{o.key} needs a goal: plain text, at most {MAX_GOAL} characters.")
        if not 1 <= len(o.done_when) <= MAX_CHECKS or not all(_plain(c, MAX_CHECK) for c in o.done_when):
            raise _bad(f"{o.key} needs one to {MAX_CHECKS} checks, each one line of at most {MAX_CHECK} characters.")
        if o.kind not in KINDS:
            raise _bad(f"{o.key} has a kind that does not exist.")
        if o.agent and not _plain(o.agent, MAX_AGENT):
            raise _bad(f"{o.key} names an agent that cannot be one.")
        if o.parent:
            whole = by_key.get(o.parent)
            if whole is None or o.parent == o.key:
                raise _bad(f"{o.key} is part of an objective that does not exist.")
            if whole.parent:
                raise _bad(f"{o.key} is a part of a part: a plan has two levels.")
        for need in o.needs:
            if need not in known:
                raise _bad(f"{o.key} needs an objective that does not exist.")
            if need == o.key or need == o.parent or by_key[need].parent == o.key:
                raise _bad(f"{o.key} needs itself, its whole or one of its parts.")
    # A circle: each need of X and of X's whole runs from X's leaves to the leaves of what is needed.
    edges: dict[str, set[str]] = {key: set() for key in keys}
    for o in objectives:
        wanted = list(o.needs) + (list(by_key[o.parent].needs) if o.parent else [])
        for leaf in _leaves(objectives, o.key):
            for need in wanted:
                edges[leaf].update(_leaves(objectives, need))
    seen: dict[str, int] = {}  # 1: on the way, 2: done

    def visit(key: str) -> None:
        seen[key] = 1
        for after in edges[key]:
            if seen.get(after) == 1:
                raise _bad(f"{after} ends up needing itself.")
            if after not in seen:
                visit(after)
        seen[key] = 2

    for key in keys:
        if key not in seen:
            visit(key)


def is_leaf(plan: Plan, key: str) -> bool:
    return not any(o.parent == key for o in plan.objectives)


def waits_for(plan: Plan, key: str) -> list[Objective]:
    """What it needs, its whole's needs included, that is not done yet."""
    by_key = {o.key: o for o in plan.objectives}
    own = by_key.get(key)
    if own is None:
        return []
    wanted = list(own.needs) + (list(by_key[own.parent].needs) if own.parent in by_key else [])
    return [by_key[need] for need in dict.fromkeys(wanted) if need in by_key and by_key[need].status != "done"]


def _worked_out(objectives: list[Objective]) -> tuple[Objective, ...]:
    """The status of each one with parts, from its parts."""
    out = []
    for o in objectives:
        parts = [p.status for p in objectives if p.parent == o.key]
        if parts:
            if all(s == "cancelled" for s in parts):
                status = "cancelled"
            elif all(s in ("done", "cancelled") for s in parts):
                status = "done"
            elif any(s in ("in-progress", "done") for s in parts):
                status = "in-progress"
            else:
                status = "pending"
            o = replace(o, status=status, note="", terminal="", branch="", claim_id=0, handed=0)
        out.append(o)
    return tuple(out)


_COLUMNS = "key, parent, title, goal, done_when, needs, kind, agent, status, note, terminal, branch, handed, claim_id, changed"


class Objectives:
    def __init__(self, store: DeskStore) -> None:
        self.store = store

    # --- reading ------------------------------------------------------------------------------

    @staticmethod
    def _read(db: sqlite3.Connection, project: int) -> Plan:
        DeskStore._project(db, project)
        row = db.execute("SELECT goal, revision, stamp, wants FROM plans WHERE project = ?", (project,)).fetchone()
        goal, revision, stamp, wants = row or ("", 0, 0, "")
        objectives = [
            Objective(key, title, goal_, tuple(json.loads(done_when)), tuple(json.loads(needs)), parent, kind, agent, status, note, terminal, branch, handed, claim_id, changed)
            for key, parent, title, goal_, done_when, needs, kind, agent, status, note, terminal, branch, handed, claim_id, changed in db.execute(
                f"SELECT {_COLUMNS} FROM objectives WHERE project = ? ORDER BY place", (project,)
            )
        ]
        return Plan(project, goal, revision, _worked_out(objectives), stamp, wants)

    def get(self, project: int) -> Plan:
        """A project without one: goal "", revision 0."""
        return self.store._do(lambda db: self._read(db, project))

    def stamps(self) -> dict[int, tuple[int, int, int]]:
        """Project -> (stamp, done leaves, leaves that are not cancelled), for the projects that have objectives."""

        def work(db: sqlite3.Connection) -> dict[int, tuple[int, int, int]]:
            out = {}
            for (project,) in db.execute("SELECT DISTINCT project FROM objectives").fetchall():
                plan = self._read(db, project)
                leaves = [o for o in plan.objectives if is_leaf(plan, o.key) and o.status != "cancelled"]
                out[project] = (plan.stamp, sum(o.status == "done" for o in leaves), len(leaves))
            return out

        return self.store._do(work)

    def working(self) -> dict[str, str]:
        """Terminal -> the objective it is on (in progress)."""
        return self.store._do(lambda db: dict(db.execute("SELECT terminal, key FROM objectives WHERE status = 'in-progress' AND terminal NOT IN ('', ?)", (STARTING,)).fetchall()))

    # --- writing ------------------------------------------------------------------------------

    def _write(self, project: int, revision: int | None, change, content: bool = True) -> Plan:
        """Read, check and write in one transaction. ``change(db, plan)`` writes the rows; the plan's row follows."""

        def work(db: sqlite3.Connection) -> Plan:
            if db.execute("SELECT 1 FROM projects WHERE id = ?", (project,)).fetchone() is None:
                raise DeskError("not_found", "There is no such project.")
            plan = self._read(db, project)
            if revision is not None and revision != plan.revision:
                raise DeskError("old_plan", _OLD)
            if db.execute("SELECT 1 FROM plans WHERE project = ?", (project,)).fetchone() is None:
                db.execute("INSERT INTO plans (project, goal, revision, next, stamp) VALUES (?, '', 0, 1, 0)", (project,))
            change(db, plan)
            db.execute("UPDATE plans SET stamp = stamp + 1, revision = revision + ? WHERE project = ?", (int(content), project))
            after = self._read(db, project)
            if after.objectives:
                check(after.objectives)
            return after

        return self.store._do(work)

    @staticmethod
    def _put(db: sqlite3.Connection, project: int, place: int, o: Objective) -> None:
        db.execute(
            f"INSERT OR REPLACE INTO objectives (project, place, {_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (project, place, o.key, o.parent, o.title.strip(), o.goal.strip(), json.dumps(list(o.done_when)), json.dumps(list(o.needs)), o.kind, o.agent, o.status, o.note, o.terminal, o.branch, o.handed, o.claim_id, o.changed),
        )

    @staticmethod
    def _numbers(db: sqlite3.Connection, project: int, many: int) -> list[str]:
        first = db.execute("SELECT next FROM plans WHERE project = ?", (project,)).fetchone()[0]
        db.execute("UPDATE plans SET next = ? WHERE project = ?", (first + many, project))
        return [f"O{n}" for n in range(first, first + many)]

    def accept(self, project: int, revision: int, goal: str, objectives: Sequence[Objective], wants: str | None = None) -> Plan:
        """A proposal the owner accepted, for a project without objectives. Its ids are made new, and its links with them.
        ``wants`` None keeps what is written already."""
        goal, wants = _goal(goal), None if wants is None else _wants(wants)
        check(objectives)

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            if plan.objectives:
                raise _bad("This project has a plan already: change it by hand, or throw it away first.")
            new = dict(zip((o.key for o in objectives), self._numbers(db, project, len(objectives)), strict=True))
            db.execute("UPDATE plans SET goal = ?, wants = COALESCE(?, wants) WHERE project = ?", (goal, wants, project))
            for place, o in enumerate(objectives):
                fresh = Objective(new[o.key], o.title, o.goal, tuple(o.done_when), tuple(new[n] for n in o.needs), new.get(o.parent, ""), o.kind, o.agent, changed=plan.revision + 1)
                self._put(db, project, place, fresh)

        return self._write(project, revision, change)

    def goal(self, project: int, revision: int, goal: str, wants: str = "") -> Plan:
        goal, wants = _goal(goal), _wants(wants)
        return self._write(project, revision, lambda db, plan: db.execute("UPDATE plans SET goal = ?, wants = ? WHERE project = ?", (goal, wants, project)))

    def save(self, project: int, revision: int, objective: Objective) -> Plan:
        """An objective changed or (key "") added. Status, terminal, branch and handed stay what the table says."""

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            stored = {o.key: o for o in plan.objectives}
            if objective.key == "":
                if len(stored) >= MAX_OBJECTIVES:
                    raise _bad(f"A plan has at most {MAX_OBJECTIVES} objectives.")
                key, was = self._numbers(db, project, 1)[0], Objective("", "", "", ())
                place = db.execute("SELECT COALESCE(MAX(place) + 1, 0) FROM objectives WHERE project = ?", (project,)).fetchone()[0]  # last, after a drop too
            elif objective.key in stored:
                key, was, place = objective.key, self._row(db, project, objective.key), self._place(db, project, objective.key)
            else:
                raise DeskError("not_found", "There is no such objective in this plan.")
            whole = stored.get(objective.parent)
            if whole is not None and is_leaf(plan, whole.key) and whole.status != "pending":
                raise _bad(f"{whole.key} is under way: it cannot be given parts now.")
            if key in stored and not is_leaf(plan, key) and objective.parent:
                raise _bad(f"{key} has parts: it cannot be a part itself.")
            new = replace(objective, key=key, status=was.status if was.key else "pending", note=was.note, terminal=was.terminal, branch=was.branch, handed=was.handed, claim_id=was.claim_id, changed=plan.revision + 1)
            self._put(db, project, place, new)

        return self._write(project, revision, change)

    @staticmethod
    def _row(db: sqlite3.Connection, project: int, key: str) -> Objective:
        """An objective as it is kept (one with parts: "pending")."""
        row = db.execute(f"SELECT {_COLUMNS} FROM objectives WHERE project = ? AND key = ?", (project, key)).fetchone()
        if row is None:
            raise DeskError("not_found", "There is no such objective in this plan.")
        key, parent, title, goal, done_when, needs, kind, agent, status, note, terminal, branch, handed, claim_id, changed = row
        return Objective(key, title, goal, tuple(json.loads(done_when)), tuple(json.loads(needs)), parent, kind, agent, status, note, terminal, branch, handed, claim_id, changed)

    def drop(self, project: int, revision: int, key: str) -> Plan:
        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, project, key)
            if o.status == "in-progress":
                raise _bad(f"{key} is in progress: take it back or finish it first.")
            if not is_leaf(plan, key):
                raise _bad(f"{key} has parts: drop them first.")
            db.execute("DELETE FROM objectives WHERE project = ? AND key = ?", (project, key))
            for other in plan.objectives:
                if key in other.needs:
                    db.execute("UPDATE objectives SET needs = ? WHERE project = ? AND key = ?", (json.dumps([n for n in other.needs if n != key]), project, other.key))

        return self._write(project, revision, change)

    def clear(self, project: int, revision: int) -> Plan:
        def change(db: sqlite3.Connection, plan: Plan) -> None:
            if any(o.status == "in-progress" for o in plan.objectives if is_leaf(plan, o.key)):
                raise _bad("Something in this plan is in progress: take it back or finish it first.")
            db.execute("DELETE FROM objectives WHERE project = ?", (project,))
            db.execute("UPDATE plans SET goal = '', wants = '' WHERE project = ?", (project,))

        return self._write(project, revision, change)

    def status(self, project: int, key: str, status: str, note: str = "") -> Plan:
        """A step of the design's table, on an objective without parts. Back to pending, it is free again."""
        if status not in STATUSES:
            raise DeskError("bad_status", "There is no such status.")
        note = _line(note, MAX_NOTE, "A note")
        if status in ("blocked", "cancelled") and not note:
            raise DeskError("bad_status", "Say why it is blocked or cancelled.")

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, project, key)
            if not is_leaf(plan, key):
                raise DeskError("bad_status", f"{key} has parts: its status follows theirs.")
            if status not in _STEPS[o.status]:
                raise DeskError("bad_status", f"{key} cannot go from {o.status} to {status}.")
            kept = o if status != "pending" else replace(o, terminal="", branch="", claim_id=0, handed=0)
            self._put(db, project, self._place(db, project, key), replace(kept, status=status, note=note if status in ("blocked", "cancelled") else ""))

        return self._write(project, None, change, content=False)

    @staticmethod
    def _place(db: sqlite3.Connection, project: int, key: str) -> int:
        return db.execute("SELECT place FROM objectives WHERE project = ? AND key = ?", (project, key)).fetchone()[0]

    def claim(self, project: int, revision: int, key: str, terminal: str = STARTING, branch: str = "") -> Plan:
        """Pending to in progress for a hand-off, at the revision the owner saw. A second claim is refused. ``terminal``: a
        running agent's, or STARTING while a new one is on its way (it reads "nobody on it", and can be taken back)."""

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, project, key)
            if not is_leaf(plan, key):
                raise DeskError("not_ready", f"{key} has parts: hand one of them over.")
            if o.status != "pending":
                raise DeskError("not_ready", f"{key} is not waiting any more: it is {o.status}.")
            self._put(db, project, self._place(db, project, key), replace(o, status="in-progress", note="", terminal=terminal, branch=branch, handed=plan.revision, claim_id=plan.stamp + 1))

        return self._write(project, revision, change, content=False)

    def tie(self, project: int, key: str, terminal: str, branch: str, *, claim_id: int) -> None:
        """The new agent of a claim is there. Refused when the claim was taken back meanwhile: then it must not start."""

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, project, key)
            if o.claim_id != claim_id or (o.status, o.terminal) != ("in-progress", STARTING):
                raise DeskError("not_ready", f"{key} was taken back while its agent started.")
            self._put(db, project, self._place(db, project, key), replace(o, terminal=terminal, branch=branch))

        self._write(project, None, change, content=False)

    def release(self, project: int, key: str, *terminals: str, claim_id: int) -> None:
        """Undo a claim whose agent never started: pending, and nobody on it. Only a claim of these terminals (STARTING when
        none is named): one made since by another hand-off stays."""

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, project, key)
            if o.claim_id == claim_id and o.status == "in-progress" and o.terminal in (terminals or (STARTING,)):
                self._put(db, project, self._place(db, project, key), replace(o, status="pending", terminal="", branch="", claim_id=0, handed=0))

        self._write(project, None, change, content=False)
