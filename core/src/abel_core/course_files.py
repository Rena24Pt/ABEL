"""A course's plan as files: written out to be read or reviewed elsewhere, and read back in.

Exporting is the owner's own explicit action (a button, then a card): it writes two files into a
folder they choose, a readable Markdown one and a JSON one with the exact structure
(``docs/course-plan-format.md``). Importing treats a JSON file exactly like a plan the model
proposed: the same checks (``courses.checked``), the same limits, and nothing is kept until the
owner accepts it. A file is data: whatever it says, it can only become steps that name real places
of this course's own material.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from abel_core import courses as store
from abel_core.courses import Course, CourseError, Outline, Proposed, Step

FORMAT = "abel-course-plan"
VERSION = 1
MAX_FILE_BYTES = 1_000_000
SHOWN = 40  # titles listed per part of a difference


class FileStep(Proposed):
    """A step as a plan file writes it; a unit may carry its own steps."""

    steps: list[Proposed] = Field(default_factory=list, max_length=store.MAX_STEPS)


class FilePlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    steps: list[FileStep] = Field(min_length=1, max_length=store.MAX_STEPS)


class PlanFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    format: Literal["abel-course-plan"]
    version: Literal[1]
    # About the course, for the reader: never taken into the course on import.
    course: dict[str, Any] | None = None
    comment: str | None = Field(default=None, max_length=4000)
    plan: FilePlan


# --- out ------------------------------------------------------------------------------------------


def _local(key: str, parent: str) -> str:
    return key[len(parent) + 1 :] if parent and key.startswith(parent + ".") else key


def _as_step(step: Step, parent: str = "") -> dict[str, Any]:
    return {"id": _local(step.key, parent), "title": step.title, "covers": step.covers, "why": step.why, "needs": [_local(need, parent) for need in step.needs],
            "where": [{"file": place.file, "heading": place.heading} for place in step.places]}  # fmt: skip


def as_dict(course: Course, steps: list[Step]) -> dict[str, Any]:
    """The plan in the file format: units in order, each with its own steps when it has them."""
    units = []
    for unit in (step for step in steps if not step.parent):
        one = _as_step(unit)
        own = [_as_step(step, unit.key) for step in steps if step.parent == unit.key]
        if own:
            one["steps"] = own
        units.append(one)
    return {"format": FORMAT, "version": VERSION, "course": {"title": course.title, "goal": course.goal, "language": course.language},
            "plan": {"steps": units}}  # fmt: skip


def as_markdown(course: Course, steps: list[Step]) -> str:
    """The same plan to read: units, their steps, why, needs and places."""
    titles = {step.key: step.title for step in steps}
    lines = [f"# Plan: {course.title}", ""]
    if course.goal:
        lines += [f"Goal: {course.goal}", ""]
    lines += [f"Language: {store.LANGUAGES[course.language]}", ""]
    if course.local_only:
        lines += ["Note: the places named below are files and headings of the owner's own notes.", ""]

    def body(step: Step, parent: str) -> list[str]:
        out = []
        if step.covers:
            out.append(f"- Covers: {step.covers}")
        if step.why:
            out.append(f"- Why: {step.why}")
        if step.needs:
            out.append("- Needs: " + "; ".join(titles.get(need, _local(need, parent)) for need in step.needs))
        if step.places:
            out.append("- Where: " + "; ".join(f"{place.file} > {place.heading}" if place.heading else place.file for place in step.places))
        return out

    for at, unit in enumerate((step for step in steps if not step.parent), 1):
        lines += [f"## {at}. {unit.title} (`{unit.key}`)", "", *body(unit, ""), ""]
        for sub, step in enumerate((step for step in steps if step.parent == unit.key), 1):
            lines += [f"### {at}.{sub} {step.title} (`{_local(step.key, unit.key)}`)", "", *body(step, unit.key), ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")[:40] or "course"


def _new_file(path: Path, text: str) -> None:
    """Written only if nothing of that name is there, and never through a link."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def names(folder: Path, course: Course) -> tuple[Path, Path]:
    """The two files an export would write: a pair of names neither of which exists yet."""
    base = f"{_slug(course.title)}-plan"
    for number in range(1, 200):
        stem = base if number == 1 else f"{base}-{number}"
        pair = folder / f"{stem}.md", folder / f"{stem}.json"
        if not pair[0].exists() and not pair[1].exists() and not pair[0].is_symlink() and not pair[1].is_symlink():
            return pair
    raise CourseError("exists", "That folder already holds too many exports of this plan.")


def export(course: Course, steps: list[Step], pair: tuple[Path, Path]) -> None:
    if not steps:
        raise CourseError("not_found", "This course has no plan to export yet.")
    try:
        _new_file(pair[0], as_markdown(course, steps))
        _new_file(pair[1], json.dumps(as_dict(course, steps), ensure_ascii=False, indent=2) + "\n")
    except OSError:
        raise CourseError("not_written", "The plan's files could not be written there.") from None


# --- in -------------------------------------------------------------------------------------------


def read(policy: Any, path: str) -> Any:
    """A plan file's content as parsed JSON. Read through the permission engine like any file;
    too large, not text, not JSON or nested beyond reason is refused in plain words."""
    from abel_core.permissions import PathDenied  # noqa: PLC0415

    try:
        real = policy.check_read(Path(path).expanduser())
    except PathDenied as exc:
        raise CourseError("denied", "That file is in a private place: it is not read." if exc.code == "denied_path" else "That file is outside the folders I may read.") from None
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not os.path.isfile(real):
                raise OSError
            raw = handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise CourseError("not_found", "That file could not be read.") from None
    if len(raw) > MAX_FILE_BYTES:
        raise CourseError("bad_plan", "That file is too large to be a plan (1 MB at most).")
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise CourseError("bad_plan", "That file is not a plan: it is not JSON text.") from None


def imported(raw: Any, outline: Outline) -> tuple[list[Step], dict[str, list[Step]], dict[str, int]]:
    """A file's plan as steps the rules accept: the course's own (units), and each unit's steps the
    file gives. Exactly the checks a model's proposal gets, level by level."""
    try:
        file = PlanFile.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])[:80]
        raise CourseError("bad_plan", f"The file is not a plan in the form ABEL exports ({where}: {first['msg'][:120]}).") from None
    top = {"steps": [step.model_dump(exclude={"steps"}) for step in file.plan.steps]}
    steps, notes = store.checked(top, outline)
    units: dict[str, list[Step]] = {}
    for given, unit in zip(file.plan.steps, steps, strict=True):
        if not given.steps:
            continue
        try:
            own, more = store.checked({"steps": [step.model_dump() for step in given.steps]}, outline, unit.places)
        except CourseError as exc:
            raise CourseError(exc.code, f"In the unit {unit.key!r}: {exc}") from None
        units[unit.key] = own
        for name, count in more.items():
            notes[name] = notes.get(name, 0) + count
    return steps, units, notes


# --- what a plan would change ---------------------------------------------------------------------


def _face(step: Step, parent: str = "") -> tuple[Any, ...]:
    return (step.title, step.covers, step.why, tuple(sorted(_local(need, parent) for need in step.needs)), tuple((place.file, place.heading) for place in step.places))


def difference(current: list[Step], top: list[Step] | None, units: dict[str, list[Step]]) -> dict[str, Any]:
    """What accepting a proposal changes in the plan there is. ``top``: the course's own steps it
    proposes (None when it only plans units); ``units``: the units whose own steps it gives. A unit
    that stays and whose steps the proposal does not give keeps them."""
    now = {step.key: step for step in current}
    after: dict[str, tuple[Any, ...]] = {}
    titles: dict[str, str] = {}
    kept_units = {step.key for step in top} if top is not None else {step.key for step in current if not step.parent}
    for step in top if top is not None else [step for step in current if not step.parent]:
        after[step.key], titles[step.key] = _face(step), step.title
    for step in current:
        if step.parent and step.parent in kept_units and step.parent not in units:
            after[step.key], titles[step.key] = _face(step, step.parent), step.title
    for unit, own in units.items():
        if unit in kept_units:
            for step in own:
                after[f"{unit}.{step.key}"], titles[f"{unit}.{step.key}"] = _face(step), step.title
    added = [titles[key] for key in after if key not in now]
    removed = [step for key, step in now.items() if key not in after]
    changed = [titles[key] for key, face in after.items() if key in now and face != _face(now[key], now[key].parent)]
    return {"added": added[:SHOWN], "removed": [step.title for step in removed][:SHOWN], "changed": changed[:SHOWN],
            "lost": [step.title for step in removed if step.state != "not reached"][:SHOWN],
            "same": len(after) - len(added) - len(changed), "counts": [len(added), len(removed), len(changed)]}  # fmt: skip
