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

from abel_core.desk_store import DeskError, DeskStore, _line, _new_plan, _now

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
    wants: str = ""
    id: int = 0
    name: str = "Main"
    state: str = "active"
    created: str = ""
    modified: str = ""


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


def _has_running_leaf(plan: Plan) -> bool:
    """A parent can show partial progress even when all its children are idle."""
    return any(o.status == "in-progress" and is_leaf(plan, o.key) for o in plan.objectives)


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
    def __init__(self, store: DeskStore, plan_id: int | None = None, stamp: int | None = None) -> None:
        self.store = store
        self.plan_id = plan_id
        self.stamp = stamp

    def at(self, plan_id: int, stamp: int | None = None) -> Objectives:
        return Objectives(self.store, plan_id, stamp)

    def _read(self, db: sqlite3.Connection, project: int) -> Plan:
        row = db.execute("""SELECT goal,revision,stamp,wants,id,name,state,created,modified FROM plans
                            WHERE project=? AND (id=? OR (? IS NULL AND selected=1))""",
                         (project, self.plan_id, self.plan_id)).fetchone()
        if row is None:
            raise DeskError("not_found", "There is no such plan in this project.")
        goal, revision, stamp, wants, plan_id, name, state, created, modified = row
        objectives = [
            Objective(key, title, goal_, tuple(json.loads(done_when)), tuple(json.loads(needs)), parent, kind, agent, status, note, terminal, branch, handed, claim_id, changed)
            for key, parent, title, goal_, done_when, needs, kind, agent, status, note, terminal, branch, handed, claim_id, changed in db.execute(
                f"SELECT {_COLUMNS} FROM objectives WHERE plan = ? ORDER BY place", (plan_id,)
            )
        ]
        return Plan(project, goal, revision, _worked_out(objectives), stamp, wants, plan_id, name, state, created, modified)

    def get(self, project: int) -> Plan:
        """A project without one: goal "", revision 0."""
        return self.store._do(lambda db: self._read(db, project))

    def stamps(self) -> dict[int, tuple[int, int, int, int]]:
        """One snapshot of each project's selected plan, including empty plans."""
        def work(db):
            return {project: (plan_id, stamp, done, total)
                    for project, plan_id, stamp, done, total in db.execute("""
                        SELECT p.project,p.id,p.stamp,count(o.key) FILTER (WHERE o.status='done'),count(o.key)
                        FROM plans p LEFT JOIN objectives o ON o.plan=p.id AND o.status!='cancelled'
                            AND NOT EXISTS (SELECT 1 FROM objectives c WHERE c.plan=p.id AND c.parent=o.key)
                        WHERE p.selected=1 GROUP BY p.id""")}
        return self.store._do(work)

    def working(self) -> dict[str, str]:
        """Terminal -> the objective it is on (in progress)."""
        return self.store._do(lambda db: dict(db.execute("SELECT terminal, key FROM objectives WHERE status = 'in-progress' AND terminal NOT IN ('', ?)", (STARTING,)).fetchall()))

    def tasks(self) -> dict[str, dict[str, str]]:
        """Terminal -> the objective it is on, else the last one it was on: what its folder is for, also once that is done."""
        def work(db):
            rows = db.execute("""SELECT terminal,key,title,status FROM objectives WHERE terminal NOT IN ('',?)
                                 ORDER BY status='in-progress', claim_id""", (STARTING,))
            return {terminal: {"key": key, "title": title, "status": status} for terminal, key, title, status in rows}
        return self.store._do(work)

    # --- writing ------------------------------------------------------------------------------

    def _write(self, project: int, revision: int | None, change, content: bool = True, finishing: bool = False) -> Plan:
        """Read, check and write in one transaction. ``change(db, plan)`` writes the rows; the plan's row follows."""

        def work(db: sqlite3.Connection) -> Plan:
            plan = self._read(db, project)
            if (revision is not None and revision != plan.revision) or (self.stamp is not None and self.stamp != plan.stamp):
                raise DeskError("old_plan", _OLD)
            if self.stamp is not None and not db.execute("SELECT selected FROM plans WHERE id=?", (plan.id,)).fetchone()[0]:
                raise DeskError("old_plan", _OLD)
            if plan.state != "active" and not finishing:
                raise DeskError("not_ready", "Resume this plan first.")
            change(db, plan)
            db.execute("UPDATE plans SET stamp=stamp+1, revision=revision+?, modified=? WHERE id=?", (int(content), _now(), plan.id))
            after = self._read(db, project)
            if not content:
                before = {o.key: o for o in plan.objectives}
                for o in after.objectives:
                    if o != before[o.key] and is_leaf(after, o.key):
                        db.execute("INSERT INTO progress VALUES (?,?,?,?,?,?,?,?)",
                                   (after.id, after.stamp, o.key, o.status, o.note, o.terminal, o.branch, after.modified))
            if after.objectives:
                check(after.objectives)
            return after

        return self.store._do(work)

    @staticmethod
    def _put(db: sqlite3.Connection, plan: Plan, place: int, o: Objective) -> None:
        if o.terminal and o.terminal != STARTING and o.status == "in-progress":
            row = db.execute("SELECT project,plan FROM terminals WHERE 't'||id=?", (o.terminal,)).fetchone()
            if row:
                if row[0] != plan.project or row[1] not in (None, plan.id):
                    raise DeskError("not_ready", "That agent belongs to another plan.")
                db.execute("UPDATE terminals SET plan=? WHERE 't'||id=?", (plan.id, o.terminal))
        db.execute(
            # Update only the fields this editor owns. REPLACE would erase the other stored fields.
            f"""INSERT INTO objectives (project, plan, place, {_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(plan,key) DO UPDATE SET
                    place=excluded.place, parent=excluded.parent, title=excluded.title, goal=excluded.goal,
                    done_when=excluded.done_when, needs=excluded.needs, kind=excluded.kind, agent=excluded.agent,
                    status=excluded.status, note=excluded.note, terminal=excluded.terminal, branch=excluded.branch,
                    handed=excluded.handed, claim_id=excluded.claim_id, changed=excluded.changed""",
            (plan.project, plan.id, place, o.key, o.parent, o.title.strip(), o.goal.strip(), json.dumps(list(o.done_when)), json.dumps(list(o.needs)), o.kind, o.agent, o.status, o.note, o.terminal, o.branch, o.handed, o.claim_id, o.changed),
        )

    @staticmethod
    def _numbers(db: sqlite3.Connection, plan_id: int, many: int) -> list[str]:
        first = db.execute("SELECT next FROM plans WHERE id = ?", (plan_id,)).fetchone()[0]
        db.execute("UPDATE plans SET next = ? WHERE id = ?", (first + many, plan_id))
        return [f"O{n}" for n in range(first, first + many)]

    def accept(self, project: int, revision: int, goal: str, objectives: Sequence[Objective], wants: str | None = None) -> Plan:
        """A proposal the owner accepted, for a project without objectives. Its ids are made new, and its links with them.
        ``wants`` None keeps what is written already."""
        goal, wants = _goal(goal), None if wants is None else _wants(wants)
        check(objectives)

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            if plan.objectives:
                raise _bad("This plan already contains objectives. Create another plan or edit this one.")
            new = dict(zip((o.key for o in objectives), self._numbers(db, plan.id, len(objectives)), strict=True))
            db.execute("UPDATE plans SET goal = ?, wants = COALESCE(?, wants) WHERE id = ?", (goal, wants, plan.id))
            for place, o in enumerate(objectives):
                fresh = Objective(new[o.key], o.title, o.goal, tuple(o.done_when), tuple(new[n] for n in o.needs), new.get(o.parent, ""), o.kind, o.agent, changed=plan.revision + 1)
                self._put(db, plan, place, fresh)

        return self._write(project, revision, change)

    def goal(self, project: int, revision: int, goal: str, wants: str = "") -> Plan:
        goal, wants = _goal(goal), _wants(wants)
        return self._write(project, revision, lambda db, plan: db.execute("UPDATE plans SET goal = ?, wants = ? WHERE id = ?", (goal, wants, plan.id)))

    def save(self, project: int, revision: int, objective: Objective) -> Plan:
        """An objective changed or (key "") added. Status, terminal, branch and handed stay what the table says."""

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            stored = {o.key: o for o in plan.objectives}
            if objective.key == "":
                if len(stored) >= MAX_OBJECTIVES:
                    raise _bad(f"A plan has at most {MAX_OBJECTIVES} objectives.")
                key, was = self._numbers(db, plan.id, 1)[0], Objective("", "", "", ())
                place = db.execute("SELECT COALESCE(MAX(place) + 1, 0) FROM objectives WHERE plan = ?", (plan.id,)).fetchone()[0]  # last, after a drop too
            elif objective.key in stored:
                key, was, place = objective.key, self._row(db, plan.id, objective.key), self._place(db, plan.id, objective.key)
            else:
                raise DeskError("not_found", "There is no such objective in this plan.")
            whole = stored.get(objective.parent)
            if whole is not None and is_leaf(plan, whole.key) and whole.status != "pending":
                raise _bad(f"{whole.key} is under way: it cannot be given parts now.")
            if key in stored and not is_leaf(plan, key) and objective.parent:
                raise _bad(f"{key} has parts: it cannot be a part itself.")
            new = replace(objective, key=key, status=was.status if was.key else "pending", note=was.note, terminal=was.terminal, branch=was.branch, handed=was.handed, claim_id=was.claim_id, changed=plan.revision + 1)
            self._put(db, plan, place, new)

        return self._write(project, revision, change)

    @staticmethod
    def _row(db: sqlite3.Connection, plan_id: int, key: str) -> Objective:
        """An objective as it is kept (one with parts: "pending")."""
        row = db.execute(f"SELECT {_COLUMNS} FROM objectives WHERE plan = ? AND key = ?", (plan_id, key)).fetchone()
        if row is None:
            raise DeskError("not_found", "There is no such objective in this plan.")
        key, parent, title, goal, done_when, needs, kind, agent, status, note, terminal, branch, handed, claim_id, changed = row
        return Objective(key, title, goal, tuple(json.loads(done_when)), tuple(json.loads(needs)), parent, kind, agent, status, note, terminal, branch, handed, claim_id, changed)

    def drop(self, project: int, revision: int, key: str) -> Plan:
        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, plan.id, key)
            if o.status == "in-progress":
                raise _bad(f"{key} is in progress: take it back or finish it first.")
            if not is_leaf(plan, key):
                raise _bad(f"{key} has parts: drop them first.")
            db.execute("DELETE FROM objectives WHERE plan = ? AND key = ?", (plan.id, key))
            for other in plan.objectives:
                if key in other.needs:
                    db.execute("UPDATE objectives SET needs = ? WHERE plan = ? AND key = ?", (json.dumps([n for n in other.needs if n != key]), plan.id, other.key))

        return self._write(project, revision, change)

    def clear(self, project: int, revision: int) -> Plan:
        def change(db: sqlite3.Connection, plan: Plan) -> None:
            if _has_running_leaf(plan):
                raise _bad("Something in this plan is in progress: take it back or finish it first.")
            db.execute("DELETE FROM objectives WHERE plan = ?", (plan.id,))
            db.execute("UPDATE plans SET goal = '', wants = '' WHERE id = ?", (plan.id,))

        return self._write(project, revision, change)

    def status(self, project: int, key: str, status: str, note: str = "") -> Plan:
        """A step of the design's table, on an objective without parts. Back to pending, it is free again."""
        if status not in STATUSES:
            raise DeskError("bad_status", "There is no such status.")
        note = _line(note, MAX_NOTE, "A note")
        if status in ("blocked", "cancelled") and not note:
            raise DeskError("bad_status", "Say why it is blocked or cancelled.")

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, plan.id, key)
            if not is_leaf(plan, key):
                raise DeskError("bad_status", f"{key} has parts: its status follows theirs.")
            if plan.state != "active" and (plan.state != "paused" or o.status != "in-progress"):
                raise DeskError("not_ready", "Resume this plan first.")
            if status not in _STEPS[o.status]:
                raise DeskError("bad_status", f"{key} cannot go from {o.status} to {status}.")
            kept = o if status != "pending" else replace(o, terminal="", branch="", claim_id=0, handed=0)
            self._put(db, plan, self._place(db, plan.id, key), replace(kept, status=status, note=note if status in ("blocked", "cancelled", "done") else ""))

        return self._write(project, None, change, content=False, finishing=True)

    @staticmethod
    def _place(db: sqlite3.Connection, plan_id: int, key: str) -> int:
        return db.execute("SELECT place FROM objectives WHERE plan = ? AND key = ?", (plan_id, key)).fetchone()[0]

    def claim(self, project: int, revision: int, key: str, terminal: str = STARTING, branch: str = "") -> Plan:
        """Pending to in progress for a hand-off, at the revision the owner saw. A second claim is refused. ``terminal``: a
        running agent's, or STARTING while a new one is on its way (it reads "nobody on it", and can be taken back)."""

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, plan.id, key)
            if not is_leaf(plan, key):
                raise DeskError("not_ready", f"{key} has parts: hand one of them over.")
            if o.status != "pending":
                raise DeskError("not_ready", f"{key} is not waiting any more: it is {o.status}.")
            self._put(db, plan, self._place(db, plan.id, key), replace(o, status="in-progress", note="", terminal=terminal, branch=branch, handed=plan.revision, claim_id=plan.stamp + 1))

        return self._write(project, revision, change, content=False)

    def tie(self, project: int, key: str, terminal: str, branch: str, *, claim_id: int) -> None:
        """The new agent of a claim is there. Refused when the claim was taken back meanwhile: then it must not start."""

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, plan.id, key)
            if o.claim_id != claim_id or (o.status, o.terminal) != ("in-progress", STARTING):
                raise DeskError("not_ready", f"{key} was taken back while its agent started.")
            self._put(db, plan, self._place(db, plan.id, key), replace(o, terminal=terminal, branch=branch))

        self._write(project, None, change, content=False, finishing=True)

    def release(self, project: int, key: str, *terminals: str, claim_id: int) -> None:
        """Undo a claim whose agent never started: pending, and nobody on it. Only a claim of these terminals (STARTING when
        none is named): one made since by another hand-off stays."""

        def change(db: sqlite3.Connection, plan: Plan) -> None:
            o = self._row(db, plan.id, key)
            if o.claim_id == claim_id and o.status == "in-progress" and o.terminal in (terminals or (STARTING,)):
                self._put(db, plan, self._place(db, plan.id, key), replace(o, status="pending", terminal="", branch="", claim_id=0, handed=0))

        self._write(project, None, change, content=False, finishing=True)

    def bindings(self) -> dict[str, int]:
        return self.store._do(lambda db: dict(db.execute("SELECT 't'||id,plan FROM terminals WHERE plan IS NOT NULL")))

    def lines(self) -> dict[int, list[dict]]:
        """Every project's plans in few words, in the order they were made: a plan that is renamed or chosen keeps its place."""
        def work(db):
            found: dict[int, list[dict]] = {}
            for project, i, name, state, running, done, of in db.execute("""SELECT project,id,name,state,
                    (SELECT count(*) FROM terminals WHERE plan=p.id AND kind='agent' AND ended IS NULL),
                    (SELECT count(*) FROM objectives o WHERE o.plan=p.id AND status='done'
                        AND NOT EXISTS (SELECT 1 FROM objectives c WHERE c.plan=p.id AND c.parent=o.key)),
                    (SELECT count(*) FROM objectives o WHERE o.plan=p.id AND status!='cancelled'
                        AND NOT EXISTS (SELECT 1 FROM objectives c WHERE c.plan=p.id AND c.parent=o.key))
                    FROM plans p ORDER BY id"""):
                found.setdefault(project, []).append(dict(id=i, name=name, state=state, done=done, of=of, running=running))
            return found
        return self.store._do(work)

    def summaries(self, project: int) -> list[dict]:
        def work(db):
            rows = db.execute("""SELECT id,name,state,created,modified,revision,stamp,
                (SELECT count(*) FROM terminals WHERE plan=p.id AND ended IS NULL),
                (SELECT count(*) FROM objectives o WHERE o.plan=p.id AND status='done'),
                (SELECT count(*) FROM objectives o WHERE o.plan=p.id AND status!='cancelled'
                    AND NOT EXISTS (SELECT 1 FROM objectives c WHERE c.plan=p.id AND c.parent=o.key))
                FROM plans p WHERE project=? ORDER BY name""", (project,))
            return [dict(id=i, name=n, state=s, created=c, modified=m, revision=r, stamp=t, running=a, done=d, of=f)
                    for i, n, s, c, m, r, t, a, d, f in rows]
        return self.store._do(work)

    def manage(self, project: int, revision: int, action: str, name: str = "", target: int = 0, confirm: bool = False) -> Plan:
        """Compare and change the selected plan, including when switching to another one."""
        def work(db):
            plan = Objectives(self.store)._read(db, project)
            if (self.plan_id, revision, self.stamp) != (plan.id, plan.revision, plan.stamp):
                raise DeskError("old_plan", _OLD)
            now = _now()
            chosen = plan.id
            if (action == "select") != (target > 0) or (name and action not in ("create", "duplicate", "rename")):
                raise _bad("Unexpected plan name or selection.")
            if action in ("create", "duplicate", "rename"):
                title = _line(name, 60, "A plan name")
                if not title:
                    raise _bad("Give the plan a name.")
                for other, existing in db.execute("SELECT id,name FROM plans WHERE project=?", (project,)):
                    if title.casefold() == existing.casefold() and (action != "rename" or other != plan.id):
                        raise DeskError("exists", "That plan name is already in use.")
            if action in ("archive", "delete") and confirm is not True:
                raise _bad("Confirm this action first.")
            if action in ("create", "duplicate"):
                chosen = _new_plan(db, project, title, now)
                if action == "duplicate":
                    db.execute("UPDATE plans SET goal=?,wants=?,revision=1,next=(SELECT next FROM plans WHERE id=?) WHERE id=?",
                               (plan.goal, plan.wants, plan.id, chosen))
                    db.execute("""INSERT INTO objectives(project,plan,key,place,parent,title,goal,done_when,needs,kind,
                                  agent,status,note,terminal,branch,handed,changed,claim_id)
                                  SELECT project,?,key,place,parent,title,goal,done_when,needs,kind,
                                  '','pending','','','',0,1,0 FROM objectives WHERE plan=?""", (chosen, plan.id))
            elif action == "select":
                chosen = self.at(target)._read(db, project).id
            elif action == "delete":
                if _has_running_leaf(plan) or db.execute(
                    "SELECT 1 FROM terminals WHERE plan=? AND ended IS NULL", (plan.id,)
                ).fetchone():
                    raise DeskError("still_running", "Finish the work and close this plan’s agents first.")
                db.execute("DELETE FROM plans WHERE id=?", (plan.id,))
                other = db.execute("SELECT id FROM plans WHERE project=? ORDER BY state='archived',id", (project,)).fetchone()
                chosen = other[0] if other else _new_plan(db, project, "Main", now)
            else:
                if action == "rename":
                    db.execute("UPDATE plans SET name=? WHERE id=?", (title, plan.id))
                else:
                    transitions = {("active", "pause"): "paused", ("paused", "resume"): "active",
                                   ("active", "complete"): "completed", ("completed", "resume"): "active",
                                   ("archived", "restore"): "active"}
                    state = "archived" if action == "archive" and plan.state != "archived" else transitions.get((plan.state, action))
                    if not state:
                        raise _bad("That change is not available in this state.")
                    if state == "archived" and _has_running_leaf(plan):
                        raise DeskError("still_running", "Finish or take back the work before archiving.")
                    if state == "completed" and (not plan.objectives or any(o.status not in ("done", "cancelled") for o in plan.objectives)):
                        raise _bad("Finish or cancel the remaining objectives first.")
                    db.execute("UPDATE plans SET state=? WHERE id=?", (state, plan.id))
                db.execute("UPDATE plans SET revision=revision+1,stamp=stamp+1,modified=? WHERE id=?", (now, plan.id))
            if chosen != plan.id:
                db.execute("UPDATE plans SET selected=0 WHERE project=?", (project,))
                db.execute("UPDATE plans SET selected=1 WHERE id=?", (chosen,))
            return self.at(chosen)._read(db, project)
        return self.store._do(work)
