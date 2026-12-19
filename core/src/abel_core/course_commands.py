"""``/course``: the owner's own commands on their courses (part 1: the course, its material, its plan)."""

from __future__ import annotations

import shlex
import uuid
from typing import Any, TextIO

from pathlib import Path

from abel_core import course_files, course_plans, material, teachers, teaching
from abel_core import courses as store
from abel_core.courses import CourseError
from abel_core.material import MaterialError
from abel_core.text import sanitize

USAGE = ("Usage: /course | new [--pt] TITLE | GOAL | open N | close | goal TEXT | language en|pt | predict on|off | teacher local|NAME [plan] | add PATH | remove N | "
         "plan | unit STEP | accept | discard | export FOLDER | import FILE | delete N | measure | lesson | practice | stop | leave | session N | drop N | "
         "earlier | answer TEXT | dontknow | go | next | skip | known | nopredict | hint | right | wrong | retry | forget RECORD | mark STEP known|teach")  # fmt: skip


def size_text(chars: int) -> str:
    return f"{chars:,} characters" if chars < 100_000 else f"{chars / 1_000_000:.1f} million characters"


def _number(text: str) -> int:
    if not text.isdigit() or len(text) > 9:
        raise CourseError("not_found", "Give its number as listed.")
    return int(text)


def _export(agent: Any, desk: Any, course: Any, folder: Path, out: TextIO) -> None:
    """Write the plan's two files into a folder of the owner's choosing, after a card that says what they hold."""
    from abel_core.permissions import PathDenied  # noqa: PLC0415
    from abel_core.tools.base import ConfirmRequest, PermissionLevel  # noqa: PLC0415

    steps = desk.courses.steps(course.id, None)
    if not steps:
        raise CourseError("not_found", "This course has no plan to export yet.")
    try:
        agent.policy.check_read(folder)
    except PathDenied as exc:
        if exc.code == "denied_path":  # outside the allowed folders is the owner's own choice; a private place is not
            raise CourseError("denied", "That folder is a private place: nothing is written there.") from None
    if not folder.is_dir() or folder.is_symlink():
        raise CourseError("not_found", "That is not a folder.")
    pair = course_files.names(folder, course)
    holds = f"{len(steps)} steps: titles, reasons, and the names of the files and headings they are taught from"
    details = [("Course", course.title), ("Into", str(folder)), ("Files", f"{pair[0].name} (to read) and {pair[1].name} (the exact plan)"), ("They hold", holds)]
    if course.local_only:
        details.append(("Mind", "this course's material is local-only: the files name places in those notes. What you do with the files is your decision"))
    request = ConfirmRequest(uuid.uuid4().hex[:12], "course_export", PermissionLevel.CHANGE, f"Write the plan of \"{course.title}\" to that folder?", tuple(details))
    if agent.confirmer.confirm(request) is not True:
        print("Nothing was written.", file=out)
        return
    course_files.export(course, steps, pair)
    agent.audit.log("course_export", course=course.id, steps=len(steps), local_only=course.local_only)
    desk.said = f"Written: {pair[0].name} and {pair[1].name}."
    print(desk.said, file=out)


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
        elif verb == "teacher" and (rest.split()[1:] in ([], ["plan"])) and rest:
            desk.said = teachers.choose(agent, courses, desk.current(), rest.split()[0], len(rest.split()) == 2, teaching.for_desk(desk).asked)
            print(desk.said, file=out)
        elif verb == "add" and rest:
            course = desk.current()
            try:
                place = shlex.split(rest)
            except ValueError:
                place = []
            if len(place) != 1:
                raise CourseError("bad_text", "Give one file or folder; put a path with spaces in quotes.")
            try:
                reads, left = material.gather(agent.policy, place[0])  # files already here count for nothing: ``add`` keeps to the room there is
            except MaterialError as exc:
                log("course_add", course=course.id, outcome=exc.code)
                raise CourseError(exc.code, str(exc)) from None
            linked = courses.link(course.id, reads)  # files from before a course kept where they came from
            kept, more = courses.add(course.id, [read for read in reads if read.name not in linked])
            left += more
            log("course_add", course=course.id, outcome="ok", files=kept, left_out=len(left), chars=sum(read.chars for read in reads),
                local_only=any(read.local_only for read in reads))  # fmt: skip
            desk.said = f"{kept} file{'' if kept == 1 else 's'} added." + (f" {len(left)} left out." if left else "") + (
                f" {len(linked)} already here can now be opened from their places." if linked else "")
            print(desk.said, file=out)
            for reason in left[:12]:
                print(f"  {sanitize(reason)[:160]}", file=out)
            if any(read.local_only for read in reads):
                print("Some of it is from a local-only folder: this course stays with the local brain." + (f" {course.teacher} is not sent anything of it any more: give it back to the local brain in its overview." if course.teacher else ""), file=out)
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
            if desk.working is not None:  # said before anything is asked
                raise CourseError("exists", "A plan is being made already.")
            away = teachers.allow(agent, courses, course, "plan", teaching.for_desk(desk).asked)
            if away is not None:
                desk.start(teachers.Away(agent, courses, course.id, away, "plan"), course, unit)
            else:
                request = course_plans.local_request(agent)
                desk.start(request, course, unit, course_plans.loader(agent, request))
            print("Working on the plan: with a lot of material it takes a minute or two. It is shown in the Teach section (or with /course) to accept.", file=out)
            desk.said = ""
        elif verb == "accept" and not rest:
            draft = desk.accept()
            log("course_accept", course=draft.course, unit=bool(draft.parent), steps=len(draft.steps))
            desk.said = f"The plan is kept: {len(draft.steps)} steps."
            print(desk.said, file=out)
        elif verb == "discard" and not rest:
            print("The proposed plan is thrown away." if desk.drop() else "There is no proposed plan.", file=out)
        elif verb in ("measure", "lesson", "practice") and (not rest or verb != "measure"):
            teacher = teaching.for_desk(desk)
            teacher.start(agent, desk.current(), verb, rest.strip().casefold()[:120])
            if teacher.resumed:
                print({"measure": "Back in the measuring that is still open.", "lesson": "Back in the lesson that is still open.",
                       "practice": "Back in the practice that is still open."}[verb] + " End it to start a new one.", file=out)  # fmt: skip
                return
            print({"measure": "Finding out what you know: I ask, you answer; \"I don't know\" is an answer too.", "lesson": "The lesson is starting.",
                   "practice": "Practice is starting."}[verb] + " It is in the Teach section.", file=out)  # fmt: skip
        elif verb == "earlier" and not rest:
            teacher = teaching.for_desk(desk)
            if teacher.opened is None:
                raise CourseError("not_found", "No session is open.")
            teacher.earlier(teacher.opened)
            print("More of the session is shown.", file=out)
        elif verb in ("stop", "leave") and not rest:
            teacher = teaching.for_desk(desk)
            if teacher.opened is None:
                raise CourseError("not_found", "No session is open.")
            if verb == "stop":
                teacher.stop(teacher.opened)
                print("The session is ended; the course keeps its place.", file=out)
            teacher.close()
        elif verb in ("session", "drop") and rest:
            teacher = teaching.for_desk(desk)
            session = courses.session(_number(rest))
            if verb == "session":
                desk.opened = session.course
                teacher.open(session.id)
                print(f"Opened: {sanitize(session.title)}.", file=out)
            else:
                teacher.stop(session.id)  # a turn at work is dropped, and the step is left as a stopped lesson leaves it
                courses.delete_session(session.id)
                teacher.opened = None if teacher.opened == session.id else teacher.opened
                log("lesson_drop", course=session.course)
                print("That session is deleted.", file=out)
        elif verb in ("answer", "dontknow", "go", "next", "skip", "known", "nopredict", "hint", "right", "wrong", "retry"):
            teacher = teaching.for_desk(desk)
            if teacher.opened is None:
                raise CourseError("not_found", "No session is open: start a lesson, practice, or finding out what you know.")
            if verb in ("answer", "dontknow"):
                if (verb == "answer") != bool(rest):
                    raise CourseError("bad_text", USAGE)
                teacher.answer(agent, teacher.opened, rest, dont_know=verb == "dontknow")
            elif rest:
                raise CourseError("bad_text", USAGE)
            else:
                teacher.act(agent, teacher.opened, "again" if verb == "retry" else verb)
        elif verb == "place" and len(rest.split()) >= 2:
            # The owner's own click on a place of the material: that file, opened where it was read from.
            # A note of an Obsidian vault opens in Obsidian. The path is the one kept at adding, checked again now.
            from abel_core.permissions import PathDenied  # noqa: PLC0415
            from abel_core.tools import opening  # noqa: PLC0415
            from abel_core.tools.base import ToolError  # noqa: PLC0415

            parts = rest.split(maxsplit=2)
            course_id, file_id = _number(parts[0]), _number(parts[1])
            heading = parts[2].strip() if len(parts) > 2 else ""  # the place's heading: it opens there when it can be found
            name, source = courses.source(courses.get(course_id).id, file_id)
            shown = sanitize(name)[:120]
            if not source:
                raise CourseError("not_kept", f"{shown} was added before a course kept where its files came from. Add its folder again (Add folder): nothing is read twice, and its places open after that.")
            try:
                real = agent.policy.check_read(source)
                usable = real.is_file() and material.usable(real)  # what it is now: a link may have been put in its place
            except PathDenied:
                log("course_place", course=course_id, outcome="denied")
                raise CourseError("denied", f"{shown} is now in a place I may not read.") from None
            except OSError:
                usable = False
            if not usable:
                log("course_place", course=course_id, outcome="not_found")
                raise CourseError("not_found", f"{shown} is no longer where it was added from.")
            note = real.suffix.lower() == ".md" and opening.vault_of(real) is not None
            opener = opening.Opener(agent.policy)
            text = real.suffix.lower() in (".md", ".markdown", ".txt")  # only these have headings to find (never read a PDF through)
            at = opening.heading_line(real, heading) if heading and text and not note else 0
            try:
                if note:
                    opener.open(opening.note_address(real, heading))
                elif at:
                    opening.OpenPath(opener).run(opening.OpenPathParams(path=str(real), line=at))
                else:
                    opener.open(str(real))
            except ToolError as exc:
                log("course_place", course=course_id, outcome=exc.code)
                raise CourseError(exc.code, str(exc)) from None
            log("course_place", course=course_id, outcome="ok", obsidian=note)
            desk.said = f"Opened {shown} in Obsidian." if note else f"Opened {shown}."
            print(desk.said, file=out)
        elif verb == "forget" and rest:
            courses.forget_record(desk.current().id, _number(rest))
            log("course_forget", course=desk.current().id)
            print("That record is forgotten.", file=out)
        elif verb == "mark" and len(rest.split()) == 2 and rest.split()[1] in ("known", "teach"):
            course = desk.current()
            key, what = rest.split()
            courses.set_state(course.id, key.casefold(), "known" if what == "known" else "to teach")
            courses.add_record(course.id, key.casefold(), "owner", "You marked this step as known." if what == "known" else "You marked this step to be taught.")
            log("course_mark", course=course.id, known=what == "known")
            print("Marked as known by you." if what == "known" else "Marked to be taught.", file=out)
        elif verb in ("export", "import") and rest:
            course = desk.current()
            try:
                places = shlex.split(rest)
            except ValueError:
                places = []
            if len(places) != 1:
                raise CourseError("bad_text", "Give one place; put it in quotes if it has spaces.")
            place = Path(places[0]).expanduser()
            if verb == "export":
                _export(agent, desk, course, place, out)
            else:
                if desk.working:
                    raise CourseError("exists", "A plan is being made: wait for it, or discard it first.")
                try:
                    steps, units, notes = course_files.imported(course_files.read(agent.policy, str(place)), courses.outline(course.id))
                except CourseError as exc:
                    log("course_import", course=course.id, outcome=exc.code)
                    raise
                desk.draft = course_plans.Draft(course.id, "", steps, 0.0, False, notes, units, "import")
                desk.failed = None
                log("course_import", course=course.id, outcome="ok", steps=len(steps), units=len(units))
                print(f"The plan from the file passed the checks: {len(steps)} steps. Nothing is kept until you accept it (/course accept, or discard).", file=out)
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
