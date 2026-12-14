"""Making a course's plan: one model call, checked by the rules, asked again once when it fails them.

The owner starts it (``/course plan``, ``/course unit KEY``); it runs beside the conversation because a
plan from a large outline takes a minute or two. What comes back is a *proposal*: nothing is kept
until the owner accepts it. Only the local brain plans for now.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from abel_core import courses as store
from abel_core.courses import Course, CourseError, Courses, Place, Step

RULES = (
    "You are ABEL, planning a course for your Creator. Propose the plan with the course_plan tool, and say nothing else.\n"
    "- Steps go from the basics to the goal, each after the steps it needs. At most {limit} steps.\n"
    "- `needs` means: the steps WITHOUT WHICH this step cannot be understood. It does not mean 'comes earlier in the notes' or 'I would "
    "read it first'. Most steps need one to three others; a step that only shares a chapter with another does not need it; list only the "
    "direct ones, not what those already need.\n"
    "- Steps are things to learn. Never make a step out of a revision section, a question bank, a summary, an index, a study plan or "
    "notes about the notes themselves: practice is a separate part of the course.\n"
    "- Cover what the goal needs and leave out what it does not.\n"
    "{places}"
    "- The course's language is {language}: write every title and reason in {language}, whatever language the material is in. Keep "
    "technical terms exactly as the material writes them."
)
WITH_MATERIAL = (
    "- Every step says where in the material it is taught (`where`): the file and a heading exactly as listed, at most six places a step; "
    "name the heading that holds the step, not each heading under it. Never invent a file or a heading.\n"
)
WITHOUT_MATERIAL = "- The course has no material: leave `where` empty.\n"
UNITS = "- The material is large: each step is a UNIT of the course (a chapter's worth), which gets its own steps later.\n"
LESSONS = "- Each step must be small enough for one short lesson.\n"
ONE_UNIT = "- This is ONE unit of a larger course. Plan only this unit: 3 to 12 steps, each small enough for one short lesson, each taught inside this unit's text.\n"
AGAIN_CHAIN = "Your last plan was almost one long chain: `needs` was used for reading order. Make it again; a step needs only what it cannot be understood without."


@dataclass
class Draft:
    """A plan waiting for the owner's yes."""

    course: int
    parent: str  # "" for the course's own plan, or the unit's key
    steps: list[Step]
    seconds: float
    asked_again: bool
    notes: dict[str, int]


@dataclass
class Desk:
    """What the session holds about courses: the store, the course on the page, and the planning at work."""

    courses: Courses
    opened: int | None = None
    working: tuple[int, str] | None = None  # (course, unit) being planned
    since: float = 0.0
    draft: Draft | None = None
    problem: str = ""
    said: str = ""  # one line about what just happened, for the page
    tell: Callable[[], None] | None = None  # set by the socket server: the page changed
    log: Callable[..., Any] | None = None
    _thread: threading.Thread | None = field(default=None, repr=False)
    _run: int = 0

    def current(self) -> Course:
        if self.opened is None:
            raise CourseError("not_found", "No course is open: /course open N (or /course new TITLE | GOAL).")
        return self.courses.get(self.opened)

    def wait(self, seconds: float = 30.0) -> None:
        if self._thread is not None:
            self._thread.join(seconds)

    def drop(self) -> bool:
        """Forget the proposal, and the result of a planning still at work."""
        had = self.draft is not None or self.working is not None
        self._run += 1
        self.draft, self.working = None, None
        return had

    def accept(self) -> Draft:
        draft = self.draft
        if draft is None:
            raise CourseError("not_found", "There is no proposed plan to accept.")
        self.courses.keep_plan(draft.course, draft.steps, draft.parent)
        self.draft = None
        return draft

    def start(self, llm: Any, course: Course, unit: Step | None = None) -> None:
        """Begin planning ``course`` (or one unit of it) beside the conversation."""
        if self.working is not None:
            raise CourseError("exists", "A plan is being made already.")
        self._run += 1
        run = self._run
        self.working, self.since, self.draft, self.problem = (course.id, unit.key if unit else ""), time.monotonic(), None, ""

        def work() -> None:
            draft, problem, outcome = None, "", "ok"
            try:
                draft = propose(llm, self.courses, course, unit)
            except CourseError as exc:
                problem, outcome = str(exc), exc.code
            except Exception as exc:  # the model server: said plainly, never a crash of the session
                problem, outcome = _server_problem(exc), "model_error"
            if run != self._run:  # dropped meanwhile
                return
            self.working, self.draft, self.problem = None, draft, problem
            if self.log is not None:
                self.log("course_plan", course=course.id, unit=bool(unit), outcome=outcome, steps=len(draft.steps) if draft else 0,
                         seconds=round(time.monotonic() - self.since, 1), asked_again=bool(draft and draft.asked_again))  # fmt: skip
            if self.tell is not None:
                try:
                    self.tell()
                except Exception:  # a page that could not be sent is the avatar's loss, not the plan's
                    pass

        self._thread = threading.Thread(target=work, name="course-plan", daemon=True)
        self._thread.start()


def _server_problem(exc: Exception) -> str:
    from abel_core.llm import LLMError  # noqa: PLC0415

    return str(exc)[:200] if isinstance(exc, LLMError) else "The model could not be asked for the plan."


def _rules(course: Course, has_material: bool, shape: str) -> str:
    return RULES.format(limit=store.MAX_STEPS, places=(WITH_MATERIAL if has_material else WITHOUT_MATERIAL) + shape,
                        language=store.LANGUAGES[course.language])  # fmt: skip


def _proposal(reply: Any) -> Any:
    for call in getattr(reply, "tool_calls", None) or ():
        if call.name == "course_plan":
            try:
                return json.loads(call.arguments)
            except ValueError:
                raise CourseError("bad_plan", "The plan could not be read.") from None
    raise CourseError("bad_plan", "No plan came back.")


def propose(llm: Any, courses: Courses, course: Course, unit: Step | None = None) -> Draft:
    """Ask for the plan and check it; one more try, with the reason, when the rules refuse it or it is one long chain."""
    started = time.monotonic()
    outline = courses.outline(course.id)
    has_material = bool(outline.files)
    within: tuple[Place, ...] = ()
    if unit is not None:
        if not unit.places:
            raise CourseError("bad_plan", "That unit names no place in the material, so its steps cannot be planned from it.")
        within = unit.places
        asked = f"Goal of the whole course: {course.goal or course.title}\nThis unit: {unit.title}\n\nThe unit's text:\n{courses.text(course.id, unit.places)}"
        rules = _rules(course, True, ONE_UNIT)
    elif not has_material:
        asked = f"Course: {course.title}\nGoal: {course.goal or course.title}"
        rules = _rules(course, False, LESSONS)
    elif outline.chars <= store.WHOLE:
        asked = f"Course: {course.title}\nGoal: {course.goal or course.title}\n\nThe material:\n{courses.text(course.id, limit=store.WHOLE)}"
        rules = _rules(course, True, LESSONS)
    else:
        asked = f"Course: {course.title}\nGoal: {course.goal or course.title}\n\nOutline of the material:\n{outline.listing(first_lines=courses.first_lines(course.id))}"
        rules = _rules(course, True, UNITS)
    messages = [{"role": "system", "content": rules}, {"role": "user", "content": asked}]
    again = False
    for attempt in (1, 2):
        try:
            steps, notes = store.checked(_proposal(llm.chat(messages, tools=[store.PLAN_TOOL])), outline, within)
            if not store.mostly_a_chain(steps) or attempt == 2:
                return Draft(course.id, unit.key if unit else "", steps, time.monotonic() - started, again, notes)
            reason = AGAIN_CHAIN
        except CourseError as exc:
            if exc.code != "bad_plan" or attempt == 2:
                raise
            reason = f"That plan was refused: {exc} Make it again with course_plan."
        again = True
        messages = [*messages[:2], {"role": "user", "content": reason}]
    raise CourseError("bad_plan", "No plan came back.")  # not reached


def for_agent(agent: Any) -> Desk:
    """The one desk of this session (kept on the agent, like the hub)."""
    desk = getattr(agent, "_courses", None)
    if desk is None:
        audit = getattr(agent, "audit", None)
        folder = Path(audit.path).parent if getattr(audit, "path", None) else Path.home() / ".local/state/abel"
        desk = Desk(Courses(folder / "courses.db"))
        agent._courses = desk
    audit = getattr(agent, "audit", None)
    if audit is not None:
        desk.log = audit.log
    return desk
