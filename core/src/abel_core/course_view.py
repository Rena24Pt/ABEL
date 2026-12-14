"""The teaching workspace as the avatar draws it: the courses, and the open one with its material and plan.

Reading only (``workspace``), plus the one thing its dialog does that a command line cannot say well:
making a course from a title, a goal, a language and some places at once (``create``). Every other
button of the workspace is a ``/course`` command.
"""

from __future__ import annotations

import time
from typing import Any

from abel_core import course_files, course_plans, material
from abel_core import courses as store
from abel_core.courses import CourseError, Step
from abel_core.material import MaterialError
from abel_core.pages import clean

MAX_FILES_SHOWN = 80
MAX_PATHS = 40  # places named in the new-course dialog
DONE = ("known", "checked", "assumed")  # states that count as behind the owner


def _step(step: Step, titles: dict[str, str], outline: Any) -> dict[str, Any]:
    return {"key": step.key, "title": clean(step.title, 140), "covers": clean(step.covers, 400), "why": clean(step.why, 240), "state": step.state,
            "needs": [clean(titles.get(need, need), 80) for need in step.needs],
            "places": [{"file": clean(place.file, 120), "heading": clean(place.heading, 120)} for place in step.places],
            "size": sum(outline.size(place) for place in step.places)}  # fmt: skip


def workspace(agent: Any) -> dict[str, Any]:
    desk = course_plans.for_agent(agent)
    out: dict[str, Any] = {"type": "teach", "courses": [], "open": None, "said": clean(desk.said, 300), "problem": clean(desk.problem, 300)}
    try:
        found = desk.courses.all()
        course = desk.courses.get(desk.opened) if desk.opened is not None else None
    except CourseError as exc:
        if exc.code != "not_found":
            out["problem"] = clean(str(exc), 300)
            return out
        desk.opened, course, found = None, None, desk.courses.all()
    if desk.working or desk.failed:
        out["said"] = ""  # the status, or the failure's card, says it
    if desk.failed and desk.failed[0] == desk.opened:
        out["problem"] = ""
    out["courses"] = [{"id": c.id, "title": clean(c.title, 80), "goal": clean(c.goal, 200), "steps": c.steps, "files": c.files} for c in found]
    if course is None:
        return out
    outline = desk.courses.outline(course.id)
    every = desk.courses.steps(course.id, None)
    titles = {step.key: step.title for step in every}
    units = []
    for unit in (step for step in every if not step.parent):
        one = _step(unit, titles, outline)
        one["steps"] = [_step(step, titles, outline) for step in every if step.parent == unit.key]
        units.append(one)
    large = outline.chars > store.WHOLE
    listed = desk.courses.files(course.id)
    draft = desk.draft if desk.draft is not None and desk.draft.course == course.id else None
    proposed = None
    if draft is not None:
        own = {step.key: step.title for step in draft.steps}
        notes = [f"made in {round(draft.seconds)} s"]
        if draft.notes.get("needs_dropped"):
            notes.append(f"{draft.notes['needs_dropped']} needs left out as already implied")
        if draft.notes.get("places_dropped"):
            notes.append(f"{draft.notes['places_dropped']} places left out as not in the material")
        if draft.source == "import":
            notes[0] = "read from a file"
            if draft.units:
                notes.append(f"{len(draft.units)} unit{'' if len(draft.units) == 1 else 's'} with steps of their own")
        # Against the plan there is: what accepting it would change, and what would be lost with it.
        diff = None
        if every:
            found = course_files.difference(every, None if draft.parent else draft.steps, {draft.parent: draft.steps} if draft.parent else draft.units)
            diff = {name: [clean(title, 100) for title in found[name]] for name in ("added", "removed", "changed", "lost")} | {"same": found["same"]}
        proposed = {"unit": draft.parent, "unit_title": clean(titles.get(draft.parent, ""), 100), "notes": ", ".join(notes),
                    "source": draft.source, "diff": diff, "steps": [_step(step, own, outline) for step in draft.steps]}  # fmt: skip
    out["open"] = {
        "id": course.id, "title": clean(course.title, 80), "goal": clean(course.goal, 400), "language": course.language,
        "language_name": store.LANGUAGES[course.language], "predict": course.predict, "local_only": course.local_only,
        "files_count": len(listed), "chars": course.chars, "large": large,
        "files": [{"id": f.id, "name": clean(f.name, 160), "kind": f.kind, "local_only": f.local_only,
                   "note": "a picture: listed, not used by the local brain" if f.kind == "image" else f"{'PDF' if f.kind == 'pdf' else f.kind.capitalize()}, {f.sections} {'pages' if f.kind == 'pdf' else 'sections'}"}
                  for f in listed[:MAX_FILES_SHOWN]],
        # What is counted is what the plan shows: its units (or, for a small course, its steps).
        "counted": "units" if large else "steps", "total": len(units), "done": sum(1 for unit in units if unit["state"] in DONE),
        "units": units, "working": bool(desk.working and desk.working[0] == course.id), "working_unit": desk.working[1] if desk.working else "",
        # One status at a time: what it is doing now and for how long, or what went wrong last (to try again).
        "stage": desk.stage if desk.working and desk.working[0] == course.id else "",
        "elapsed": int(time.monotonic() - desk.since) if desk.working else 0,
        "failed": {"unit": desk.failed[1], "why": clean(desk.problem, 300)} if desk.failed and desk.failed[0] == course.id and not desk.working else None,
        "progress": progress(agent) if desk.working and desk.working[0] == course.id else None,
        "draft": proposed, "teacher": "local",
    }  # fmt: skip
    return out


def progress(agent: Any) -> dict[str, Any] | None:
    """The plan being written, as far as it has arrived: shown only, and gone when it is done."""
    desk = course_plans.for_agent(agent)
    if desk.working is None:
        return None
    course, unit = desk.working
    titles, chars = desk.progress
    what, unit_title = "steps", ""
    try:
        if unit:
            unit_title = next((step.title for step in desk.courses.steps(course, None) if step.key == unit), "")
        elif desk.courses.get(course).chars > store.WHOLE:  # told a few times a second: the cheap figure
            what = "units"
    except CourseError:
        pass
    return {"type": "teach_progress", "course": course, "stage": desk.stage, "elapsed": int(time.monotonic() - desk.since), "what": what,
            "unit_title": clean(unit_title, 100), "titles": [clean(title, 100) for title in titles[: store.MAX_STEPS]], "chars": chars}  # fmt: skip


def create(agent: Any, title: str, goal: str, language: str, paths: list[str], plan: bool) -> None:
    """The new-course dialog's one step: the course, its material, and (when asked) its plan begun.
    What goes wrong with a place is said and the course still stands; a bad title makes no course."""
    desk = course_plans.for_agent(agent)
    desk.problem, desk.said, desk.failed = "", "", None
    log = agent.audit.log
    try:
        course = desk.courses.new(title, goal, language)
    except CourseError as exc:
        desk.problem = str(exc)
        return
    desk.opened = course.id
    log("course_new", course=course.id, language=language)
    kept, left = 0, []
    for place in paths[:MAX_PATHS]:
        try:
            reads, skipped = material.gather(agent.policy, place, desk.courses.room(course.id))
            added, more = desk.courses.add(course.id, reads)
            kept += added
            left += skipped + more
            log("course_add", course=course.id, outcome="ok", files=added, left_out=len(skipped) + len(more), chars=sum(read.chars for read in reads),
                local_only=any(read.local_only for read in reads))  # fmt: skip
        except (MaterialError, CourseError) as exc:
            left.append(str(exc))
            log("course_add", course=course.id, outcome=exc.code)
    if paths:
        desk.said = f"{kept} file{'' if kept == 1 else 's'} added." + (f" {len(left)} left out: {left[0]}" if left else "")
    if not plan:
        return
    if getattr(agent, "off_machine", False) or getattr(getattr(agent, "rest", None), "active", False):
        desk.problem = "The course is made. Its plan waits: a plan needs the local brain, awake."
        return
    try:
        desk.start(agent.llm, desk.courses.get(course.id), course_plans.loader(agent))
    except CourseError as exc:
        desk.problem = str(exc)
