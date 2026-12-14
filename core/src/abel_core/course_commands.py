"""``/course``: the owner's own commands on their courses (part 1: the course, its material, its plan)."""

from __future__ import annotations

import shlex
import uuid
from typing import Any, TextIO

from abel_core import course_plans, material
from abel_core import courses as store
from abel_core.courses import CourseError
from abel_core.material import MaterialError
from abel_core.text import sanitize

USAGE = ("Usage: /course | new [--pt] TITLE | GOAL | open N | close | goal TEXT | language en|pt | predict on|off | add PATH | remove N | "
         "plan | unit STEP | accept | discard | delete N")  # fmt: skip


def size_text(chars: int) -> str:
    return f"{chars:,} characters" if chars < 100_000 else f"{chars / 1_000_000:.1f} million characters"


def _number(text: str) -> int:
    if not text.isdigit() or len(text) > 9:
        raise CourseError("not_found", "Give its number as listed.")
    return int(text)


def run(agent: Any, line: str, out: TextIO) -> None:
    desk = course_plans.for_agent(agent)
    courses = desk.courses
    log = agent.audit.log
    body = line.split(None, 1)[1].strip() if len(line.split(None, 1)) > 1 else ""
    verb, _, rest = body.partition(" ")
    rest = rest.strip()
    desk.problem, desk.said = "", ""
    try:
        if not verb:
            found = courses.all()
            print("Your courses:" if found else "There are no courses yet: /course new TITLE | GOAL", file=out)
            for course in found:
                print(f"  {course.id}. {sanitize(course.title)}  ({course.steps} steps, {course.files} files)", file=out)
        elif verb == "new" and rest:
            language = "en"
            if rest.split()[0] in ("--pt", "--en"):
                language, rest = rest.split()[0][2:], rest.split(None, 1)[1] if len(rest.split(None, 1)) > 1 else ""
            title, _, goal = rest.partition("|")
            course = courses.new(title, goal, language)
            desk.opened = course.id
            log("course_new", course=course.id, language=language)
            print(f"Course {course.id} is made, in {store.LANGUAGES[language]}. Add material (/course add PATH) or ask for its plan (/course plan).", file=out)
        elif verb == "open" and rest:
            desk.opened = courses.get(_number(rest)).id
            print(f"Opened: {sanitize(courses.get(desk.opened).title)}.", file=out)
        elif verb == "close" and not rest:
            desk.opened = None
            print("Back to the list.", file=out)
        elif verb == "goal" and rest:
            courses.change(desk.current().id, goal=rest)
            print("The goal is changed. A plan made before it stays as it is until you ask for a new one.", file=out)
        elif verb == "language" and rest in store.LANGUAGES:
            courses.change(desk.current().id, language=rest)
            print(f"The course is in {store.LANGUAGES[rest]} from now on. A plan made before stays in its language until you ask for a new one.", file=out)
        elif verb == "predict" and rest in ("on", "off"):
            courses.change(desk.current().id, predict=rest == "on")
            print("Lessons start each step with a prediction." if rest == "on" else "Lessons start each step at the explanation.", file=out)
        elif verb == "add" and rest:
            course = desk.current()
            try:
                place = shlex.split(rest)
            except ValueError:
                place = []
            if len(place) != 1:
                raise CourseError("bad_text", "Give one file or folder; put a path with spaces in quotes.")
            try:
                reads, left = material.gather(agent.policy, place[0], courses.room(course.id))
            except MaterialError as exc:
                log("course_add", course=course.id, outcome=exc.code)
                raise CourseError(exc.code, str(exc)) from None
            kept, more = courses.add(course.id, reads)
            left += more
            log("course_add", course=course.id, outcome="ok", files=kept, left_out=len(left), chars=sum(read.chars for read in reads),
                local_only=any(read.local_only for read in reads))  # fmt: skip
            desk.said = f"{kept} file{'' if kept == 1 else 's'} added." + (f" {len(left)} left out." if left else "")
            print(desk.said, file=out)
            for reason in left[:12]:
                print(f"  {sanitize(reason)[:160]}", file=out)
            if any(read.local_only for read in reads):
                print("Some of it is from a local-only folder: this course stays with the local brain.", file=out)
        elif verb == "remove" and rest:
            name = courses.remove(desk.current().id, _number(rest))
            print(f"{sanitize(name)} is out of the course.", file=out)
        elif verb in ("plan", "unit"):
            course = desk.current()
            unit = None
            if verb == "unit":
                unit = next((step for step in courses.steps(course.id) if step.key == rest.casefold()), None)
                if unit is None:
                    raise CourseError("not_found", "The plan has no such unit.")
            elif rest:
                raise CourseError("bad_text", USAGE)
            if getattr(agent, "off_machine", False):
                raise CourseError("bad_text", "For now a plan is made by the local brain: switch to it first (/brain).")
            if getattr(getattr(agent, "rest", None), "active", False):
                raise CourseError("bad_text", "I am resting, and a plan needs the local model: /rest off first.")
            desk.start(agent.llm, course, unit, course_plans.loader(agent))
            print("Working on the plan: with a lot of material it takes a minute or two. It is shown in the Teach section (or with /course) to accept.", file=out)
            desk.said = ""
        elif verb == "accept" and not rest:
            draft = desk.accept()
            log("course_accept", course=draft.course, unit=bool(draft.parent), steps=len(draft.steps))
            desk.said = f"The plan is kept: {len(draft.steps)} steps."
            print(desk.said, file=out)
        elif verb == "discard" and not rest:
            print("The proposed plan is thrown away." if desk.drop() else "There is no proposed plan.", file=out)
        elif verb == "delete" and rest:
            course = courses.get(_number(rest))
            from abel_core.tools.base import ConfirmRequest, PermissionLevel  # noqa: PLC0415

            details = (("Course", course.title), ("Its material", f"{course.files} files (your own files stay where they are)"), ("Its plan", f"{course.steps} steps"))
            request = ConfirmRequest(uuid.uuid4().hex[:12], "course_delete", PermissionLevel.CHANGE, f"Delete the course \"{course.title}\"?", details)
            if agent.confirmer.confirm(request) is not True:
                print("Nothing was deleted.", file=out)
                return
            if desk.working and desk.working[0] == course.id or desk.draft and desk.draft.course == course.id:
                desk.drop()
            courses.delete(course.id)
            desk.opened = None if desk.opened == course.id else desk.opened
            log("course_delete", course=course.id)
            print("The course is deleted.", file=out)
        else:
            print(USAGE, file=out)
            return
        if not verb and (desk.working or desk.draft):
            print("A plan is being made." if desk.working else f"A plan of {len(desk.draft.steps)} steps waits for you: /course accept or /course discard.", file=out)
    except CourseError as exc:
        desk.problem = str(exc)
        print(sanitize(str(exc)), file=out)
