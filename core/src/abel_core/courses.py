"""Courses: what ABEL teaches towards a goal, kept by the core.

A course has a goal, a language, material (the owner's files, kept as sections) and a plan of steps,
each with the steps it needs first and where in the material it is taught. The plan is proposed by a
model and checked here by fixed rules before the owner sees it; nothing a model says is stored
unchecked. A large body of material is planned in two levels: units, then a unit's own steps.

This is the store (a private SQLite file beside the saved chats) and the rules, with no model in it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from abel_core import material
from abel_core.private import private_file
from abel_core.material import Read, plain_heading

MAX_COURSES = 30
MAX_STEPS = 40  # in the course's plan, and in one unit
MAX_PLACES = 6  # one step names at most this many places in the material
MAX_TITLE = 80
MAX_GOAL = 400
MAX_STEP_TITLE = 70  # a title is short; a longer one is refused, never cut
MAX_COVERS = 400  # the topics a step covers, shown under its title
MAX_WHY = 240
LANGUAGES = {"en": "English", "pt": "Portuguese"}
STATES = ("not reached", "to teach", "known", "assumed", "teaching", "checked", "to repair", "skipped")  # "to teach": found out by measuring, or said by the owner
def _members(listed: Any) -> tuple[int, ...]:
    try:
        found = json.loads(listed) if listed else []
        return tuple(int(one) for one in found) if isinstance(found, list) else ()
    except (ValueError, TypeError):
        return ()


def has_units(course: "Course") -> bool:
    """Whether the course's own steps are units. Kept with the plan; for a plan from before that,
    told by the size of the material as it was then."""
    return course.units if course.units is not None else course.chars > WHOLE


DONE = ("known", "assumed", "checked", "skipped")  # nothing more is taught of such a step
SESSION_KINDS = ("measure", "lesson", "practice")
RECORD_KINDS = ("proposition", "chain", "confusion", "owner")
MAX_RECORDS = 400  # in one course
MAX_RECORD = 300
MAX_SESSIONS = 200  # of one course
MAX_TURNS = 4000  # of one session: far more than a long one has, so that all of it can be read
MAX_TURN = 8000
WHOLE = 60_000  # material up to this many characters is given to the planner whole; above it, its outline
OUTLINE_CHARS = 110_000
UNIT_CHARS = 150_000  # of a unit's text given to the planner
CHAIN_SHARE = 0.6  # a plan whose longest chain is more than this share of its steps is asked for again
_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_PAGES = re.compile(r"^pages?\s+(\d{1,4})(?:\s*(?:-|–|to)\s*(\d{1,4}))?$", re.I)

_TABLES = (
    "CREATE TABLE IF NOT EXISTS courses (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '', "
    "language TEXT NOT NULL DEFAULT 'en', predict INTEGER NOT NULL DEFAULT 1, local_only INTEGER NOT NULL DEFAULT 0, "
    "created TEXT NOT NULL, updated TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY AUTOINCREMENT, course INTEGER NOT NULL REFERENCES courses(id), name TEXT NOT NULL, "
    "kind TEXT NOT NULL, chars INTEGER NOT NULL, local_only INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE IF NOT EXISTS sections (id INTEGER PRIMARY KEY AUTOINCREMENT, file INTEGER NOT NULL REFERENCES files(id), at INTEGER NOT NULL, "
    "level INTEGER NOT NULL, heading TEXT NOT NULL, text TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS steps (id INTEGER PRIMARY KEY AUTOINCREMENT, course INTEGER NOT NULL REFERENCES courses(id), key TEXT NOT NULL, "
    "parent TEXT NOT NULL DEFAULT '', at INTEGER NOT NULL, title TEXT NOT NULL, why TEXT NOT NULL, needs TEXT NOT NULL, places TEXT NOT NULL, "
    "state TEXT NOT NULL DEFAULT 'not reached', covers TEXT NOT NULL DEFAULT '', stamp TEXT NOT NULL DEFAULT '', UNIQUE(course, key))",
    "CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, course INTEGER NOT NULL REFERENCES courses(id), kind TEXT NOT NULL, "
    "title TEXT NOT NULL, status TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT '{}', ended INTEGER NOT NULL DEFAULT 0, "
    "created TEXT NOT NULL, updated TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY AUTOINCREMENT, session INTEGER NOT NULL REFERENCES sessions(id), who TEXT NOT NULL, "
    "kind TEXT NOT NULL, text TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY AUTOINCREMENT, course INTEGER NOT NULL REFERENCES courses(id), step TEXT NOT NULL, "
    "kind TEXT NOT NULL, text TEXT NOT NULL, repaired INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, members TEXT NOT NULL DEFAULT '')",
)
MAX_CHAIN = 8  # statements in one chain of reasoning
MAX_CHAIN_NAME = 120


MAX_SOURCE = 2000  # characters of a file's own path


class CourseError(RuntimeError):
    """``code``: io_error, not_found, bad_text, full, exists, bad_plan."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# --- what a model proposes ------------------------------------------------------------------------


class Where(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    file: str = Field(max_length=300)
    heading: str = Field(default="", max_length=300)


class Proposed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=400)
    why: str = Field(default="", max_length=800)
    covers: str = Field(default="", max_length=2000)
    needs: list[str] = Field(default_factory=list, max_length=MAX_STEPS)
    where: list[Where] = Field(default_factory=list, max_length=2000)  # cut to MAX_PLACES by the rules, not refused


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    steps: list[Proposed] = Field(min_length=1, max_length=MAX_STEPS)


PLAN_TOOL: dict[str, Any] = {"type": "function", "function": {
    "name": "course_plan", "description": "Propose the steps of the course (or of one unit of it).",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["steps"], "properties": {"steps": {
        "type": "array", "minItems": 1, "maxItems": MAX_STEPS, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "title", "covers", "why", "needs", "where"], "properties": {
                "id": {"type": "string", "description": "a short name: lower-case letters, digits and -"},
                "title": {"type": "string", "description": f"a short name for the step, at most {MAX_STEP_TITLE} characters; never a list of topics"},
                "covers": {"type": "string", "description": "the topics the step covers, separated by commas; empty when the title says it all"},
                "why": {"type": "string", "description": "one line: why the goal needs it"},
                "needs": {"type": "array", "items": {"type": "string"}, "description": "ids of the steps without which this one cannot be understood"},
                "where": {"type": "array", "maxItems": MAX_PLACES, "items": {"type": "object", "additionalProperties": False, "required": ["file", "heading"], "properties": {
                    "file": {"type": "string"}, "heading": {"type": "string", "description": "a heading of that file as listed (or 'page 12', 'pages 12-20' for a PDF); empty for the whole file"}}}},
            }}}}}}}  # fmt: skip


# --- what is kept ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    file: str
    heading: str  # "" = the whole file


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    why: str
    needs: tuple[str, ...]
    places: tuple[Place, ...]
    parent: str = ""  # the unit it belongs to; "" for a step of the course's own plan
    state: str = "not reached"
    covers: str = ""  # its topics, when the title does not say them all
    stamp: str = ""  # the day it was last checked


@dataclass(frozen=True)
class Session:
    id: int
    course: int
    kind: str  # measure, lesson, practice
    title: str
    status: str  # one line for the list: "Waiting for your answer", "Checked", ...
    state: dict[str, Any]  # where it is: the core's own, never the model's
    ended: bool
    updated: str


@dataclass(frozen=True)
class Turn:
    who: str  # abel, you, note (a line the core wrote: a verdict, a change)
    kind: str
    text: str
    id: int = 0  # grows with every turn of the store: a place in a session that stays true when old turns go


@dataclass(frozen=True)
class Record:
    id: int
    step: str
    kind: str
    text: str
    repaired: bool
    created: str
    members: tuple[int, ...] = ()  # of a chain: the propositions it links, in order


@dataclass(frozen=True)
class File:
    id: int
    name: str
    kind: str
    chars: int
    local_only: bool
    sections: int
    source: str = ""  # the file it was read from ("" for one added before this was kept)


@dataclass(frozen=True)
class Course:
    id: int
    title: str
    goal: str
    language: str
    predict: bool
    local_only: bool
    created: str
    updated: str
    files: int = 0
    chars: int = 0
    steps: int = 0
    teacher: str = ""  # the brain elsewhere the owner gave it to (teachers.py); "": the one on this machine
    plan_only: bool = False  # that brain makes the plans only
    units: bool | None = None  # whether its plan's own steps are units; None for a plan from before this was kept


@dataclass
class Outline:
    """A course's material as the rules see it: each file's sections in order (level, heading, size)."""

    files: dict[str, list[tuple[int, str, int]]] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)

    @property
    def chars(self) -> int:
        return sum(size for sections in self.files.values() for _, _, size in sections)

    def span(self, name: str, heading: str) -> tuple[int, int] | None:
        """Which sections of ``name`` a place covers, as [first, after-last); None when there is no such place."""
        sections = self.files.get(name)
        if sections is None:
            return None
        if not heading.strip():
            return (0, len(sections))
        pages = _PAGES.match(heading.strip())
        if pages and self.kinds.get(name) == "pdf":
            first, last = int(pages.group(1)), int(pages.group(2) or pages.group(1))
            return (first - 1, last) if 1 <= first <= last <= len(sections) else None
        wanted = plain_heading(heading)
        for at, (level, title, _) in enumerate(sections):
            if title and plain_heading(title) == wanted:
                end = next((i for i in range(at + 1, len(sections)) if sections[i][0] and sections[i][0] <= level), len(sections)) if level else at + 1
                return (at, end)
        return None

    def size(self, place: Place) -> int:
        span = self.span(place.file, place.heading)
        return sum(size for _, _, size in self.files[place.file][span[0]:span[1]]) if span else 0

    def file_named(self, name: str) -> str | None:
        """The file a model meant: its exact name, or the one file whose name ends that way."""
        if name in self.files:
            return name
        ends = [known for known in self.files if known.casefold() == name.casefold() or known.casefold().endswith("/" + name.casefold().lstrip("./"))]
        return ends[0] if len(ends) == 1 else None

    def listing(self, limit: int = OUTLINE_CHARS, first_lines: dict[str, list[str]] | None = None) -> str:
        """The outline as the planner reads it: files and their headings, deeper levels left out until it fits."""
        def at(depth: int) -> str:
            lines: list[str] = []
            for name, sections in self.files.items():
                size = sum(s for _, _, s in sections)
                if self.kinds.get(name) == "pdf":
                    lines.append(f"FILE: {name} (a PDF, {len(sections)} pages, {size} characters)")
                    for number, line in enumerate((first_lines or {}).get(name, []), start=1):
                        if depth >= 3 and line:
                            lines.append(f"  - page {number}: {line}")
                    continue
                lines.append(f"FILE: {name} ({size} characters)")
                lines += [f"{'  ' * level}- {heading}" for level, heading, _ in sections if heading and level <= depth]
            return "\n".join(lines)

        for depth in (6, 5, 4, 3, 2, 1, 0):
            text = at(depth)
            if len(text) <= limit:
                return text
        return text[:limit]


def _line(text: Any, limit: int) -> str:
    if not isinstance(text, str):
        raise CourseError("bad_text", "That has to be a line of text.")
    text = "".join(c if ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F else " " for c in text)
    return " ".join(text.split())[:limit].strip()


def _whole_words(text: str, limit: int) -> str:
    """At most ``limit`` characters, ending at a comma or a space: never in the middle of a word."""
    if len(text) <= limit:
        return text
    cut = text[: limit + 1]
    at = max(cut.rfind(","), cut.rfind(";"))
    at = at if at > limit // 2 else cut.rfind(" ")
    return cut[: at if at > 0 else limit].rstrip(" ,;")


# --- the rules for a plan -------------------------------------------------------------------------


def longest_chain(steps: list[Step]) -> int:
    depth: dict[str, int] = {}
    for step in steps:
        depth[step.key] = 1 + max((depth.get(need, 0) for need in step.needs), default=0)
    return max(depth.values(), default=0)


def mostly_a_chain(steps: list[Step]) -> bool:
    """``needs`` used for reading order: nearly every step hangs under the one before it."""
    return len(steps) >= 8 and longest_chain(steps) > CHAIN_SHARE * len(steps)


def without_implied(steps: list[Step]) -> tuple[list[Step], int]:
    """Each step's needs without those another of its needs already implies. Returns the steps and how many needs went."""
    by = {step.key: step for step in steps}

    def reach(key: str, seen: set[str]) -> set[str]:
        for need in by[key].needs:
            if need not in seen:
                seen.add(need)
                reach(need, seen)
        return seen

    out, dropped = [], 0
    for step in steps:
        keep = tuple(need for need in step.needs if not any(need in reach(other, set()) for other in step.needs if other != need))
        dropped += len(step.needs) - len(keep)
        out.append(Step(step.key, step.title, step.why, keep, step.places, step.parent, step.state, step.covers))
    return out, dropped


def checked(raw: Any, outline: Outline, within: tuple[Place, ...] = ()) -> tuple[list[Step], dict[str, int]]:
    """A model's proposal as a plan the rules accept, or ``CourseError("bad_plan")`` saying what is wrong
    in words the model can act on. ``within``: a unit's own places, which its steps must stay inside."""
    try:
        proposal = Proposal.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise CourseError("bad_plan", f"The plan is not in the form asked for ({'.'.join(str(p) for p in first['loc'])}: {first['msg']}).") from None
    needs_place = bool(outline.files)
    allowed = [(place.file, outline.span(place.file, place.heading)) for place in within]
    steps: list[Step] = []
    seen: list[str] = []
    notes = {"places_dropped": 0, "places_cut": 0, "needs_dropped": 0}
    for step in proposal.steps:
        key = re.sub(r"[^a-z0-9_-]+", "-", step.id.strip().casefold()).strip("-")[:40]
        if not _KEY.fullmatch(key):
            raise CourseError("bad_plan", f"The step id {step.id[:40]!r} is not a short name of letters, digits and -.")
        if key in seen:
            raise CourseError("bad_plan", f"Two steps have the id {key!r}.")
        title, why = _line(step.title, 10_000), _line(step.why, MAX_WHY)
        if not title:
            raise CourseError("bad_plan", f"The step {key!r} has no title.")
        if len(title) > MAX_STEP_TITLE:  # refused, never cut: a cut title ends in the middle of a word
            raise CourseError("bad_plan", f"The title of the step {key!r} is {len(title)} characters long. Write a short title of at most {MAX_STEP_TITLE} "
                              "characters, and put the list of its topics in `covers`.")  # fmt: skip
        covers = _whole_words(_line(step.covers, 10_000), MAX_COVERS)
        needs = []
        for need in step.needs:
            need = re.sub(r"[^a-z0-9_-]+", "-", need.strip().casefold()).strip("-")[:40]
            if need == key or need in needs:
                continue
            if need not in seen:
                raise CourseError("bad_plan", f"The step {key!r} needs {need!r}, which does not come before it. Put every step after the steps it needs.")
            needs.append(need)
        places: list[Place] = []
        for where in step.where:
            name = outline.file_named(where.file.strip())
            span = outline.span(name, where.heading) if name else None
            inside = not allowed or any(name == file and held and span and held[0] <= span[0] and span[1] <= held[1] for file, held in allowed)
            if name is None or span is None or not inside:
                notes["places_dropped"] += 1
                continue
            place = Place(name, "" if not where.heading.strip() else where.heading.strip()[: material.MAX_HEADING])
            if place not in places:
                places.append(place)
        if len(places) > MAX_PLACES:
            notes["places_cut"] += len(places) - MAX_PLACES
            places = places[:MAX_PLACES]
        if needs_place and not places:
            raise CourseError("bad_plan", f"The step {key!r} does not say where in the material it is taught (a file and heading exactly as listed).")
        seen.append(key)
        steps.append(Step(key, title, why, tuple(needs), tuple(places), covers=covers))
    steps, notes["needs_dropped"] = without_implied(steps)
    return steps, notes


# --- the store ------------------------------------------------------------------------------------


def _now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")


def _session(row: tuple[Any, ...]) -> Session:
    try:
        state = json.loads(row[5])
    except ValueError:
        state = {}
    return Session(row[0], row[1], row[2], row[3], row[4], state if isinstance(state, dict) else {}, bool(row[6]), row[7])


def today() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d")


class Courses:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._up_to_date = False  # the tables and columns are checked at the first open, not at every one

    def _open(self) -> sqlite3.Connection:
        try:
            fresh = not self.path.exists()  # also one deleted while ABEL runs
            private_file(self.path)
            db = sqlite3.connect(self.path, timeout=5)
            db.execute("PRAGMA secure_delete = ON")
            db.execute("PRAGMA foreign_keys = ON")
            if fresh or not self._up_to_date:
                self._upgrade(db)
                self._up_to_date = True
            return db
        except (OSError, sqlite3.Error):
            raise CourseError("io_error", "The file of courses could not be opened.") from None

    def _upgrade(self, db: sqlite3.Connection) -> None:
        """Its tables, and the columns that came later."""
        for table in _TABLES:
            db.execute(table)
        have = [row[1] for row in db.execute("PRAGMA table_info(steps)")]
        for column in ("covers", "stamp"):  # a store from before steps had topics, or a day they were checked
            if column not in have:
                db.execute(f"ALTER TABLE steps ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if "members" not in [row[1] for row in db.execute("PRAGMA table_info(records)")]:
            db.execute("ALTER TABLE records ADD COLUMN members TEXT NOT NULL DEFAULT ''")
        if "source" not in [row[1] for row in db.execute("PRAGMA table_info(files)")]:  # a store from before a file knew where it came from
            db.execute("ALTER TABLE files ADD COLUMN source TEXT NOT NULL DEFAULT ''")
        if "units" not in [row[1] for row in db.execute("PRAGMA table_info(courses)")]:
            db.execute("ALTER TABLE courses ADD COLUMN units INTEGER")
        if "teacher" not in [row[1] for row in db.execute("PRAGMA table_info(courses)")]:
            db.execute("ALTER TABLE courses ADD COLUMN plan_only INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE courses ADD COLUMN teacher TEXT NOT NULL DEFAULT ''")

    def _read(self, work, nothing):
        """Reading never makes the file: with no file yet there is ``nothing``."""
        return self._do(work) if self.path.exists() else nothing

    def _do(self, work):
        db = self._open()
        try:
            with closing(db), db:
                return work(db)
        except sqlite3.Error:
            raise CourseError("io_error", "The file of courses could not be read or written.") from None

    # --- courses ----------------------------------------------------------------------------------

    _LIST = ("SELECT c.id, c.title, c.goal, c.language, c.predict, c.local_only, c.created, c.updated, "
             "(SELECT COUNT(*) FROM files f WHERE f.course = c.id), (SELECT COALESCE(SUM(f.chars), 0) FROM files f WHERE f.course = c.id), "
             "(SELECT COUNT(*) FROM steps s WHERE s.course = c.id AND s.parent = ''), c.units, c.teacher, c.plan_only FROM courses c")  # fmt: skip

    @staticmethod
    def _course(row: tuple) -> Course:
        return Course(row[0], row[1], row[2], row[3], bool(row[4]), bool(row[5]), row[6], row[7], row[8], row[9], row[10], row[12], bool(row[13]), None if row[11] is None else bool(row[11]))

    def all(self) -> list[Course]:
        return self._read(lambda db: [self._course(row) for row in db.execute(self._LIST + " ORDER BY c.updated DESC, c.id DESC")], [])

    def get(self, course: int) -> Course:
        row = self._read(lambda db: db.execute(self._LIST + " WHERE c.id = ?", (course,)).fetchone(), None)
        if row is None:
            raise CourseError("not_found", "There is no such course.")
        return self._course(row)

    def new(self, title: Any, goal: Any = "", language: str = "en") -> Course:
        title, goal = _line(title, MAX_TITLE), _line(goal, MAX_GOAL)
        if not title:
            raise CourseError("bad_text", "A course needs a title.")
        if language not in LANGUAGES:
            raise CourseError("bad_text", "A course's language is en (English) or pt (Portuguese).")

        def work(db: sqlite3.Connection) -> int:
            if db.execute("SELECT COUNT(*) FROM courses").fetchone()[0] >= MAX_COURSES:
                raise CourseError("full", f"There are {MAX_COURSES} courses already: delete one first.")
            if db.execute("SELECT 1 FROM courses WHERE title = ? COLLATE NOCASE", (title,)).fetchone():
                raise CourseError("exists", "A course has that title already.")
            now = _now()
            return db.execute("INSERT INTO courses (title, goal, language, created, updated) VALUES (?, ?, ?, ?, ?)", (title, goal, language, now, now)).lastrowid

        return self.get(self._do(work))

    def set_units(self, course: int, units: bool) -> None:
        """Whether the plan's own steps are units, each taught through steps of its own. Said when a
        plan is kept, so that material added or removed later does not change what the plan is."""
        self._do(lambda db: db.execute("UPDATE courses SET units = ? WHERE id = ?", (int(units), course)))

    def set_teacher(self, course: int, teacher: str, plan_only: bool) -> None:
        self._do(lambda db: db.execute("UPDATE courses SET teacher = ?, plan_only = ?, updated = ? WHERE id = ?", (teacher, int(plan_only), _now(), course)))

    def change(self, course: int, goal: Any = None, language: str | None = None, predict: bool | None = None) -> Course:
        self.get(course)
        if language is not None and language not in LANGUAGES:
            raise CourseError("bad_text", "A course's language is en (English) or pt (Portuguese).")

        def work(db: sqlite3.Connection) -> None:
            if goal is not None:
                db.execute("UPDATE courses SET goal = ? WHERE id = ?", (_line(goal, MAX_GOAL), course))
            if language is not None:
                db.execute("UPDATE courses SET language = ? WHERE id = ?", (language, course))
            if predict is not None:
                db.execute("UPDATE courses SET predict = ? WHERE id = ?", (int(predict), course))
            db.execute("UPDATE courses SET updated = ? WHERE id = ?", (_now(), course))

        self._do(work)
        return self.get(course)

    def delete(self, course: int) -> None:
        self.get(course)

        def work(db: sqlite3.Connection) -> None:
            db.execute("DELETE FROM sections WHERE file IN (SELECT id FROM files WHERE course = ?)", (course,))
            db.execute("DELETE FROM files WHERE course = ?", (course,))
            db.execute("DELETE FROM steps WHERE course = ?", (course,))
            db.execute("DELETE FROM turns WHERE session IN (SELECT id FROM sessions WHERE course = ?)", (course,))
            db.execute("DELETE FROM sessions WHERE course = ?", (course,))
            db.execute("DELETE FROM records WHERE course = ?", (course,))
            db.execute("DELETE FROM courses WHERE id = ?", (course,))

        self._do(work)

    # --- material ---------------------------------------------------------------------------------

    def files(self, course: int) -> list[File]:
        return self._do(lambda db: [File(row[0], row[1], row[2], row[3], bool(row[4]), row[5], row[6]) for row in db.execute(
            "SELECT f.id, f.name, f.kind, f.chars, f.local_only, (SELECT COUNT(*) FROM sections s WHERE s.file = f.id), f.source FROM files f WHERE f.course = ? ORDER BY f.name COLLATE NOCASE", (course,))])  # fmt: skip

    def room(self, course: int) -> int:
        return material.MAX_FILES - len(self.files(course))

    def add(self, course: int, reads: list[Read]) -> tuple[int, list[str]]:
        """Keep these files. Returns how many were kept and a line for each that was not."""
        self.get(course)

        def work(db: sqlite3.Connection) -> tuple[int, list[str]]:
            kept, left = 0, []
            names = {row[0].casefold() for row in db.execute("SELECT name FROM files WHERE course = ?", (course,))}
            total = db.execute("SELECT COALESCE(SUM(chars), 0) FROM files WHERE course = ?", (course,)).fetchone()[0]
            for read in reads:
                if read.name.casefold() in names:
                    left.append(f"{read.name}: already in the course")
                elif len(names) >= material.MAX_FILES:
                    left.append(f"{read.name}: the course has {material.MAX_FILES} files already")
                elif total + read.chars > material.MAX_CHARS:
                    left.append(f"{read.name}: the course would hold more than {material.MAX_CHARS // 1_000_000} million characters")
                else:
                    file = db.execute("INSERT INTO files (course, name, kind, chars, local_only, source) VALUES (?, ?, ?, ?, ?, ?)",
                                      (course, read.name[:300], read.kind, read.chars, int(read.local_only), read.source[:MAX_SOURCE])).lastrowid  # fmt: skip
                    db.executemany("INSERT INTO sections (file, at, level, heading, text) VALUES (?, ?, ?, ?, ?)",
                                   [(file, at, section.level, section.heading, section.text) for at, section in enumerate(read.sections)])  # fmt: skip
                    names.add(read.name.casefold())
                    total += read.chars
                    kept += 1
                    if read.local_only:
                        db.execute("UPDATE courses SET local_only = 1 WHERE id = ?", (course,))
            db.execute("UPDATE courses SET updated = ? WHERE id = ?", (_now(), course))
            return kept, left

        return self._do(work)

    def link(self, course: int, reads: list[Read]) -> set[str]:
        """For files the course already holds from before it kept where a file came from: note where
        these were read from, when the name and the size are the same. Nothing else about them changes.
        Returns the names that were linked."""
        self.get(course)

        def work(db: sqlite3.Connection) -> set[str]:
            linked = set()
            for read in reads:
                if not read.source:
                    continue
                done = db.execute("UPDATE files SET source = ? WHERE course = ? AND name = ? COLLATE NOCASE AND source = '' AND chars = ?",
                                  (read.source[:MAX_SOURCE], course, read.name[:300], read.chars)).rowcount  # fmt: skip
                if done:
                    linked.add(read.name)
                    if read.local_only:  # its folder became local-only since it was added
                        db.execute("UPDATE files SET local_only = 1 WHERE course = ? AND name = ? COLLATE NOCASE", (course, read.name[:300]))
                        db.execute("UPDATE courses SET local_only = 1 WHERE id = ?", (course,))
            return linked

        return self._do(work)

    def source(self, course: int, file: int) -> tuple[str, str]:
        """A file's name and where it was read from ("" when that was not kept)."""
        row = self._do(lambda db: db.execute("SELECT name, source FROM files WHERE id = ? AND course = ?", (file, course)).fetchone())
        if row is None:
            raise CourseError("not_found", "The course has no such file.")
        return row[0], row[1]

    def remove(self, course: int, file: int) -> str:
        """Take one file out. A step that was taught only there keeps its title and loses that place."""

        def work(db: sqlite3.Connection) -> str:
            row = db.execute("SELECT name FROM files WHERE id = ? AND course = ?", (file, course)).fetchone()
            if row is None:
                raise CourseError("not_found", "The course has no such file.")
            db.execute("DELETE FROM sections WHERE file = ?", (file,))
            db.execute("DELETE FROM files WHERE id = ?", (file,))
            for step, places in db.execute("SELECT id, places FROM steps WHERE course = ?", (course,)).fetchall():
                kept = [place for place in json.loads(places) if place[0] != row[0]]
                db.execute("UPDATE steps SET places = ? WHERE id = ?", (json.dumps(kept), step))
            # Local-only stays: the plan, the records and the sessions made from that file are still here.
            db.execute("UPDATE courses SET updated = ? WHERE id = ?", (_now(), course))
            return row[0]

        return self._do(work)

    def outline(self, course: int) -> Outline:
        def work(db: sqlite3.Connection) -> Outline:
            out = Outline()
            for file, name, kind in db.execute("SELECT id, name, kind FROM files WHERE course = ? AND kind != 'image' ORDER BY name COLLATE NOCASE", (course,)).fetchall():
                out.kinds[name] = kind
                out.files[name] = [(row[0], row[1], row[2]) for row in db.execute("SELECT level, heading, LENGTH(text) FROM sections WHERE file = ? ORDER BY at", (file,))]
            return out

        return self._do(work)

    def first_lines(self, course: int) -> dict[str, list[str]]:
        """Of each PDF, the first line of every page (what stands in for headings in its outline)."""
        def work(db: sqlite3.Connection) -> dict[str, list[str]]:
            out: dict[str, list[str]] = {}
            for file, name in db.execute("SELECT id, name FROM files WHERE course = ? AND kind = 'pdf'", (course,)).fetchall():
                out[name] = [next((line.strip()[:70] for line in row[0].split("\n") if line.strip()), "") for row in db.execute("SELECT SUBSTR(text, 1, 400) FROM sections WHERE file = ? ORDER BY at", (file,))]
            return out

        return self._do(work)

    def text(self, course: int, places: tuple[Place, ...] = (), limit: int = UNIT_CHARS) -> str:
        """The material's text at these places (all of it when none is named), each under its file's name, cut at ``limit``."""
        outline = self.outline(course)
        wanted = places or tuple(Place(name, "") for name in outline.files)

        def work(db: sqlite3.Connection) -> str:
            parts, used = [], 0
            for place in wanted:
                span = outline.span(place.file, place.heading)
                row = db.execute("SELECT id FROM files WHERE course = ? AND name = ?", (course, place.file)).fetchone()
                if span is None or row is None or used >= limit:
                    continue
                body = "\n\n".join(text for (text,) in db.execute("SELECT text FROM sections WHERE file = ? AND at >= ? AND at < ? ORDER BY at", (row[0], span[0], span[1])))
                body = body[: limit - used]
                used += len(body)
                parts.append(f"FILE: {place.file}\n{body}")
            return "\n\n".join(parts)

        return self._do(work)

    # --- the plan ---------------------------------------------------------------------------------

    def steps(self, course: int, parent: str | None = "") -> list[Step]:
        """The course's own steps (``parent=""``), one unit's, or every step (``parent=None``)."""
        def work(db: sqlite3.Connection) -> list[Step]:
            rows = db.execute("SELECT key, title, why, needs, places, parent, state, covers, stamp FROM steps WHERE course = ?" + ("" if parent is None else " AND parent = ?") + " ORDER BY parent, at",
                              (course,) if parent is None else (course, parent)).fetchall()  # fmt: skip
            return [Step(row[0], row[1], row[2], tuple(json.loads(row[3])), tuple(Place(*place) for place in json.loads(row[4])), row[5], row[6], row[7], row[8]) for row in rows]

        return self._do(work)

    def set_state(self, course: int, key: str, state: str, stamp: str | None = None) -> None:
        """What happened to a step. ``stamp``: the day, for a step that was checked."""
        if state not in STATES:
            raise CourseError("bad_text", "That is not a state a step can have.")

        def work(db: sqlite3.Connection) -> None:
            done = db.execute("UPDATE steps SET state = ?, stamp = COALESCE(?, stamp) WHERE course = ? AND key = ?", (state, stamp, course, key))
            if done.rowcount != 1:
                raise CourseError("not_found", "The plan has no such step.")

        self._do(work)

    # --- sessions, their turns, and the records ---------------------------------------------------

    def new_session(self, course: int, kind: str, title: str) -> int:
        self.get(course)
        if kind not in SESSION_KINDS:
            raise CourseError("bad_text", "That is not a kind of session.")

        def work(db: sqlite3.Connection) -> int:
            if db.execute("SELECT COUNT(*) FROM sessions WHERE course = ?", (course,)).fetchone()[0] >= MAX_SESSIONS:
                oldest = db.execute("SELECT id FROM sessions WHERE course = ? AND ended = 1 ORDER BY id LIMIT 1", (course,)).fetchone()
                if oldest is None:
                    raise CourseError("full", "This course has too many open sessions.")
                db.execute("DELETE FROM turns WHERE session = ?", (oldest[0],))
                db.execute("DELETE FROM sessions WHERE id = ?", (oldest[0],))
            return db.execute("INSERT INTO sessions (course, kind, title, created, updated) VALUES (?, ?, ?, ?, ?)", (course, kind, _line(title, MAX_STEP_TITLE + 40) or kind, _now(), _now())).lastrowid

        return self._do(work)

    def session(self, number: int) -> Session:
        row = self._read(lambda db: db.execute("SELECT id, course, kind, title, status, state, ended, updated FROM sessions WHERE id = ?", (number,)).fetchone(), None)
        if row is None:
            raise CourseError("not_found", "There is no such session.")
        return _session(row)

    def sessions(self, course: int) -> list[Session]:
        rows = self._read(lambda db: db.execute("SELECT id, course, kind, title, status, state, ended, updated FROM sessions WHERE course = ? ORDER BY id DESC", (course,)).fetchall(), [])
        return [_session(row) for row in rows]

    def save_session(self, number: int, state: dict[str, Any], status: str, ended: bool = False, title: str | None = None) -> None:
        self._do(lambda db: db.execute("UPDATE sessions SET state = ?, status = ?, ended = MAX(ended, ?), title = COALESCE(?, title), updated = ? WHERE id = ?",
                                       (json.dumps(state), _line(status, 120), int(ended), None if title is None else _line(title, MAX_STEP_TITLE + 40), _now(), number)))  # fmt: skip

    def delete_session(self, number: int) -> None:
        def work(db: sqlite3.Connection) -> None:
            db.execute("DELETE FROM turns WHERE session = ?", (number,))
            db.execute("DELETE FROM sessions WHERE id = ?", (number,))

        self._do(work)

    def add_turn(self, session: int, who: str, kind: str, text: str) -> None:
        """One thing said in a session. Kept as text; the oldest go when a session grows past its limit."""
        text = "".join(c if c in "\n\t" or (ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F) else " " for c in str(text))[:MAX_TURN].strip()
        if not text:
            return

        def work(db: sqlite3.Connection) -> None:
            db.execute("INSERT INTO turns (session, who, kind, text) VALUES (?, ?, ?, ?)", (session, who, kind, text))
            extra = db.execute("SELECT COUNT(*) FROM turns WHERE session = ?", (session,)).fetchone()[0] - MAX_TURNS
            if extra > 0:
                db.execute("DELETE FROM turns WHERE id IN (SELECT id FROM turns WHERE session = ? ORDER BY id LIMIT ?)", (session, extra))

        self._do(work)

    def turns(self, session: int) -> list[Turn]:
        rows = self._read(lambda db: db.execute("SELECT who, kind, text, id FROM turns WHERE session = ? ORDER BY id", (session,)).fetchall(), [])
        return [Turn(*row) for row in rows]

    def last_turn(self, session: int) -> int:
        """The id of the session's newest turn (0 when it has none): what comes after it is newer."""
        return self._read(lambda db: db.execute("SELECT COALESCE(MAX(id), 0) FROM turns WHERE session = ?", (session,)).fetchone()[0], 0)

    def unrepaired(self, course: int, ids: list[int]) -> None:
        """Confusions a check had marked repaired are open again (the owner said the check was wrong)."""
        self._do(lambda db: [db.execute("UPDATE records SET repaired = 0 WHERE course = ? AND id = ? AND kind = 'confusion'", (course, int(one))) for one in ids])

    def add_record(self, course: int, step: str, kind: str, text: str) -> bool:
        """A statement kept about a step. False when it is empty, already there, or the course is full of them."""
        text = _line(text, MAX_RECORD)
        if kind not in RECORD_KINDS or not text:
            return False

        def work(db: sqlite3.Connection) -> bool:
            if db.execute("SELECT 1 FROM records WHERE course = ? AND step = ? AND kind = ? AND text = ?", (course, step, kind, text)).fetchone():
                return False
            if db.execute("SELECT COUNT(*) FROM records WHERE course = ?", (course,)).fetchone()[0] >= MAX_RECORDS:
                return False
            db.execute("INSERT INTO records (course, step, kind, text, created) VALUES (?, ?, ?, ?, ?)", (course, step, kind, text, _now()))
            return True

        return self._do(work)

    def records(self, course: int) -> list[Record]:
        rows = self._read(lambda db: db.execute("SELECT id, step, kind, text, repaired, created, members FROM records WHERE course = ? ORDER BY id", (course,)).fetchall(), [])
        return [Record(row[0], row[1], row[2], row[3], bool(row[4]), row[5], _members(row[6])) for row in rows]

    def add_chain(self, course: int, step: str, name: Any, members: list[int]) -> bool:
        """A chain of reasoning: statements already on record for this step, in the order one builds
        on the other, under a short name. False when it names fewer than two of them, or is there already."""
        name = _line(name, MAX_CHAIN_NAME)
        ids = list(dict.fromkeys(int(one) for one in members))[:MAX_CHAIN]

        def work(db: sqlite3.Connection) -> bool:
            real = {row[0] for row in db.execute("SELECT id FROM records WHERE course = ? AND step = ? AND kind = 'proposition'", (course, step))}
            kept = [one for one in ids if one in real]
            if not name or len(kept) < 2:
                return False
            listed = json.dumps(kept)
            if db.execute("SELECT 1 FROM records WHERE course = ? AND step = ? AND kind = 'chain' AND (text = ? OR members = ?)", (course, step, name, listed)).fetchone():
                return False
            if db.execute("SELECT COUNT(*) FROM records WHERE course = ?", (course,)).fetchone()[0] >= MAX_RECORDS:
                return False
            db.execute("INSERT INTO records (course, step, kind, text, created, members) VALUES (?, ?, 'chain', ?, ?, ?)", (course, step, name, _now(), listed))
            return True

        return self._do(work)

    def forget_record(self, course: int, number: int) -> None:
        def work(db: sqlite3.Connection) -> None:
            if db.execute("DELETE FROM records WHERE course = ? AND id = ?", (course, number)).rowcount != 1:
                raise CourseError("not_found", "There is no such record.")
            # A chain that linked it goes on without it, or goes when fewer than two statements are left.
            for chain, listed in db.execute("SELECT id, members FROM records WHERE course = ? AND kind = 'chain'", (course,)).fetchall():
                had = _members(listed)
                left = [one for one in had if one != number]
                if len(left) == len(had):
                    continue
                if len(left) < 2:
                    db.execute("DELETE FROM records WHERE id = ?", (chain,))
                else:
                    db.execute("UPDATE records SET members = ? WHERE id = ?", (json.dumps(left), chain))

        self._do(work)

    def repaired(self, course: int, step: str) -> None:
        """The step was checked: its confusions are repaired."""
        self._do(lambda db: db.execute("UPDATE records SET repaired = 1 WHERE course = ? AND step = ? AND kind = 'confusion'", (course, step)))

    def keep_plan(self, course: int, steps: list[Step], parent: str = "") -> None:
        """Make these the course's steps (or one unit's). A step that keeps its key keeps its state."""
        self.get(course)
        if not steps or len(steps) > MAX_STEPS:
            raise CourseError("bad_plan", f"A plan has 1 to {MAX_STEPS} steps.")

        def work(db: sqlite3.Connection) -> None:
            if parent and not db.execute("SELECT 1 FROM steps WHERE course = ? AND key = ? AND parent = ''", (course, parent)).fetchone():
                raise CourseError("not_found", "The plan has no such unit.")
            states = {key: (state, stamp) for key, state, stamp in db.execute("SELECT key, state, stamp FROM steps WHERE course = ? AND parent = ?", (course, parent))}
            db.execute("DELETE FROM steps WHERE course = ? AND parent = ?", (course, parent))
            if not parent:  # a new plan for the course: the old units' own steps go with them
                keys = [step.key for step in steps]
                db.execute(f"DELETE FROM steps WHERE course = ? AND parent != '' AND parent NOT IN ({','.join('?' * len(keys))})", (course, *keys))
            for at, step in enumerate(steps):
                key = f"{parent}.{step.key}" if parent else step.key
                needs = [f"{parent}.{need}" if parent else need for need in step.needs]
                db.execute("INSERT INTO steps (course, key, parent, at, title, why, needs, places, state, covers, stamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (course, key, parent, at, step.title, step.why, json.dumps(needs), json.dumps([[p.file, p.heading] for p in step.places]), states.get(key, ("not reached", ""))[0], step.covers, states.get(key, ("", ""))[1]))  # fmt: skip
            # What was on record for a step that is gone goes with it.
            db.execute("DELETE FROM records WHERE course = ? AND step NOT IN (SELECT key FROM steps WHERE course = ?)", (course, course))
            db.execute("UPDATE courses SET updated = ? WHERE id = ?", (_now(), course))

        self._do(work)
