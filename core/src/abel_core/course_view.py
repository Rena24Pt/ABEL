"""The teaching workspace as the avatar draws it: the courses, and the open one with its material and plan.

Reading only (``workspace``), plus the one thing its dialog does that a command line cannot say well:
making a course from a title, a goal, a language and some places at once (``create``). Every other
button of the workspace is a ``/course`` command.
"""

from __future__ import annotations

import time
from typing import Any

from abel_core import course_files, course_plans, lessons, material, teachers, teaching
from abel_core import courses as store
from abel_core.courses import CourseError, Step
from abel_core.material import MaterialError
from abel_core.pages import clean

MAX_FILES_SHOWN = 80
MAX_PATHS = 40  # places named in the new-course dialog
DONE = store.DONE  # states that count as behind the owner
WAITS = {"answer": "Waiting for your answer", "go": "Explained: ask, or go on", "next": "Judged", "": ""}


def _linked(courses: Any, course: int) -> dict[str, int]:
    """The files of a course that can be opened again, by name: those it knows the origin of."""
    try:
        return {file.name.casefold(): file.id for file in courses.files(course) if file.source}
    except CourseError:
        return {}


def _places(places: Any, linked: dict[str, int]) -> list[dict[str, Any]]:
    """Places as they are shown. ``open`` is the file's number when its origin is known (the
    avatar's chip then opens it), else 0; the path itself is never sent."""
    return [{"file": clean(place.file, 120), "heading": clean(place.heading, 120), "open": linked.get(place.file.casefold(), 0)} for place in places]


def _step(step: Step, titles: dict[str, str], outline: Any, linked: dict[str, int]) -> dict[str, Any]:
    return {"key": step.key, "title": clean(step.title, 140), "covers": clean(step.covers, 400), "why": clean(step.why, 240), "state": step.state,
            "needs": [clean(titles.get(need, need), 80) for need in step.needs],
            "places": _places(step.places, linked),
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
    linked = _linked(desk.courses, course.id)
    # The session first, the plan after: a turn that ends in between then shows in the plan too, never
    # a session that says "checked" beside a plan that does not yet.
    on_screen = lesson(agent, course, desk.courses.steps(course.id, None))
    every = desk.courses.steps(course.id, None)
    titles = {step.key: step.title for step in every}
    units = []
    for unit in (step for step in every if not step.parent):
        one = _step(unit, titles, outline, linked)
        one["steps"] = [_step(step, titles, outline, linked) for step in every if step.parent == unit.key]
        units.append(one)
    large = store.has_units(course) if every else outline.chars > store.WHOLE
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
                    "source": draft.source, "diff": diff, "steps": [_step(step, own, outline, linked) for step in draft.steps]}  # fmt: skip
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
        "draft": proposed, "teacher": clean(course.teacher, 40) or "local", "plan_only": course.plan_only,
        "teachers": [] if course.local_only else [brain.name for brain in teachers.offered(agent)],
        # What measuring found, beside what lessons checked: both are progress, and they are not the same.
        "measured": sum(1 for unit in units if unit["state"] in ("to teach", "known", "assumed")),
        "checked": sum(1 for unit in units if unit["state"] == "checked"),
    }  # fmt: skip
    teacher = teaching.for_desk(desk)
    by_step: dict[str, list[dict[str, Any]]] = {}
    for record in desk.courses.records(course.id):
        by_step.setdefault(record.step, []).append({"id": record.id, "kind": record.kind, "text": clean(record.text, 300), "repaired": record.repaired})
    for unit in units:
        for one in (unit, *unit["steps"]):
            one["records"] = by_step.get(one["key"], [])
    found = lessons.next_step(every, large) if every else None
    out["open"]["next"] = None if found is None else {
        "kind": found.kind, "title": clean((found.step or found.unit).title, 100) if (found.step or found.unit) else "",
        "unit": found.unit.key if found.unit else ""}  # fmt: skip
    out["open"]["can_practise"] = lessons.practice_pick(every, desk.courses.records(course.id), large) is not None
    out["open"]["can_measure"] = bool(every) and lessons.measure_next(every, lessons.Measure()) is not None
    out["open"]["sessions"] = [{"id": s.id, "kind": s.kind, "title": clean(s.title, 100), "status": clean(_status(teacher, s), 100), "when": s.updated, "ended": s.ended}
                               for s in desk.courses.sessions(course.id)]  # fmt: skip
    out["open"]["lesson"] = on_screen
    return out


def _status(teacher: Any, session: Any) -> str:
    if teacher.working and teacher.working[0] == session.id:
        return "She is writing"
    if teacher.failed and teacher.failed[0] == session.id:
        return "Stopped on a problem"
    return session.status


def lesson(agent: Any, course: Any, every: list[Step]) -> dict[str, Any] | None:
    """The session on screen: what was said, where it is, and what the owner can do now."""
    desk = course_plans.for_agent(agent)
    teacher = teaching.for_desk(desk)
    if teacher.opened is None:
        return None
    try:
        session = desk.courses.session(teacher.opened)
    except CourseError:
        session = None
    if session is None or session.course != course.id:
        teacher.opened = None
        return None
    state = session.state
    step = next((one for one in every if one.key == state.get("step")), None)
    if session.ended and session.kind == "measure":
        step = None  # a finished measuring is about the whole plan, not about the step asked last
    unit = next((one for one in every if step is not None and one.key == step.parent), None)
    turns = desk.courses.turns(session.id)
    working = teacher.working is not None and teacher.working[0] == session.id
    failed = teacher.failed[1] if teacher.failed and teacher.failed[0] == session.id and not working else ""
    if not working and not failed and not session.ended and state.get("todo"):
        failed = "This turn was cut off before it was finished."  # she was restarted in the middle of it
    shown = teacher.shown.get(session.id, teaching.TURNS_SHOWN)
    measure, summary = None, []
    if session.kind == "measure":
        m = lessons.Measure.of(state.get("measure"))
        left = 0 if session.ended else lessons.measure_left(every, m)
        measure = {"asked": int(state.get("count") or 0), "left": left, "decided": len(m.verdict) + len(m.assumed)}
        if session.ended:
            whys = state.get("why") if isinstance(state.get("why"), dict) else {}
            found = {**{key: "assumed" for key in m.assumed}, **{key: "known" if verdict == "known" else "to teach" for key, verdict in m.verdict.items()}}
            summary = [{"key": one.key, "title": clean(one.title, 140), "found": found[one.key], "state": one.state, "why": clean(str(whys.get(one.key, "")), 220)}
                       for one in every if one.key in found]  # fmt: skip
    awaiting = "" if working or failed or session.ended else str(state.get("awaiting") or "")
    last = state.get("last") if isinstance(state.get("last"), dict) else None
    return {
        "id": session.id, "kind": session.kind, "title": clean(session.title, 100), "ended": session.ended,
        "step": step.key if step else "", "step_title": clean(step.title, 100) if step else "", "unit_title": clean(unit.title, 100) if unit else "",
        "places": _places(step.places if step else (), _linked(desk.courses, course.id)),
        "phase": str(state.get("phase") or ""), "predicts": bool(course.predict), "count": int(state.get("count") or 0), "hints": int(state.get("hints") or 0),
        "turns": [{"who": turn.who, "kind": turn.kind, "text": turn.text} for turn in turns[-shown:]], "earlier": max(0, len(turns) - shown),
        "measure": measure, "summary": summary,
        "awaiting": awaiting, "working": teaching.WORDS.get(teacher.working[1].removesuffix("_ask"), "Working") if working and teacher.working[1] else ("Starting" if working else ""),
        "stage": teacher.stage if working else "", "elapsed": int(time.monotonic() - teacher.since) if working else 0, "said": teacher.said[:teaching.store.MAX_TURN] if working else "",
        "failed": clean(failed, 300), "can_disagree": bool(last and last.get("step")) and awaiting == "next",
    }  # fmt: skip


def answer(agent: Any, text: str, dont_know: bool) -> None:
    """The owner's answer from the answer card. What goes wrong is said on the page, never raised."""
    desk = course_plans.for_agent(agent)
    teacher = teaching.for_desk(desk)
    desk.problem, desk.said = "", ""
    try:
        if teacher.opened is None:
            raise CourseError("not_found", "No session is open.")
        teacher.answer(agent, teacher.opened, text, dont_know)
    except CourseError as exc:
        desk.problem = str(exc)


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
        request = course_plans.local_request(agent)
        desk.start(request, desk.courses.get(course.id), load=course_plans.loader(agent, request))
    except CourseError as exc:
        desk.problem = str(exc)


MAP_COURSES = 40  # courses on one map
MAP_STEPS = 600  # steps of one course on the map


def map_parts(agent: Any) -> list[dict[str, Any]]:
    """The knowledge map, a message for each course: its steps (with what each needs and where it
    is in the material) and the records kept about what the owner understands. Reading only, and
    nothing of the material itself: titles, states, days and the records' own short texts."""
    desk = course_plans.for_agent(agent)
    try:
        found = sorted(desk.courses.all(), key=lambda course: course.id)[:MAP_COURSES]  # one order for good: a course's place and colour come from it
    except CourseError as exc:
        return [{"type": "map", "at": 0, "of": 0, "course": None, "problem": clean(str(exc), 300)}]
    if not found:
        return [{"type": "map", "at": 0, "of": 0, "course": None, "problem": ""}]
    out = []
    for at, course in enumerate(found, 1):
        try:
            steps = desk.courses.steps(course.id, None)[:MAP_STEPS]
            records = desk.courses.records(course.id)
        except (CourseError, ValueError):  # a damaged course is shown empty, and the others as they are
            steps, records = [], []
        keys = {step.key for step in steps}
        linked = _linked(desk.courses, course.id)
        out.append({"type": "map", "at": at, "of": len(found), "problem": "", "course": {
            "id": course.id, "title": clean(course.title, 120), "open": desk.opened == course.id, "units": store.has_units(course),
            "steps": [{"key": step.key, "parent": step.parent, "title": clean(step.title, 140), "state": step.state, "stamp": step.stamp,
                       "needs": [need for need in step.needs if need in keys],
                       "places": _places(step.places[:6], linked)} for step in steps],
            "records": [{"id": record.id, "step": record.step, "kind": record.kind, "text": clean(record.text, 300), "repaired": record.repaired,
                         "day": record.created[:10], "members": list(record.members)} for record in records if record.step in keys and record.kind != "owner"],
        }})  # fmt: skip
    return out
