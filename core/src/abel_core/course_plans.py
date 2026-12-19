"""Making a course's plan: one model call, checked by the rules, asked again once when it fails them.

The owner starts it (``/course plan``, ``/course unit KEY``); it runs beside the conversation because a
plan from a large outline takes a minute or two. What comes back is a *proposal*: nothing is kept
until the owner accepts it. Which brain plans is the course's teacher (`teachers.py`).
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from abel_core import courses as store
from abel_core.courses import Course, CourseError, Courses, Place, Step
from abel_core.llm import LLMUnavailableError
from abel_core.local_request import LocalRequest

RULES = (
    "You are ABEL, planning a course for your Creator. Propose the plan with the course_plan tool, and say nothing else.\n"
    "- Steps go from the basics to the goal, each after the steps it needs. At most {limit} steps.\n"
    "- `needs` means: the steps WITHOUT WHICH this step cannot be understood. It does not mean 'comes earlier in the notes' or 'I would "
    "read it first'. Most steps need one to three others; a step that only shares a chapter with another does not need it; list only the "
    "direct ones, not what those already need.\n"
    "- Steps are things to learn. Never make a step out of a revision section, a question bank, a summary, an index, a study plan or "
    "notes about the notes themselves: practice is a separate part of the course. Nor out of anything about an exam itself (its format, "
    "its question types, how it is scored, how to register or how to study for it): only the subject is taught.\n"
    "- `title` is a short name for the step, at most {title} characters, never a list. The topics a step covers go in `covers`, "
    "separated by commas.\n"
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
    units: dict[str, list[Step]] = field(default_factory=dict)  # a plan from a file may bring units' own steps
    source: str = "model"  # or "import"


TITLE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"')
WATCH_EVERY_S = 0.4


class Watch:
    """A plan as it is written: the titles that have arrived so far, read out of the unfinished
    answer. Told on at most a few times a second; what it tells is shown only, never kept."""

    def __init__(self, tell: Callable[[list[str], int], None]) -> None:
        self.tell, self.text, self.chars, self.titles, self._told = tell, "", 0, [], 0.0

    def piece(self, size: int) -> None:
        self.chars += size
        self._maybe()

    def arguments(self, piece: str) -> None:
        if len(self.text) < 400_000:
            self.text += piece
        self._maybe()

    def again(self) -> None:
        """The plan is being made anew: what was read of the last one is not it."""
        self.text, self.titles = "", []
        self._maybe(now=True)

    def _maybe(self, now: bool = False) -> None:
        if not now and time.monotonic() - self._told < WATCH_EVERY_S:
            return
        self._told = time.monotonic()
        titles = []
        for found in TITLE.findall(self.text)[: store.MAX_STEPS]:
            try:
                title = json.loads(f'"{found}"')
            except ValueError:
                continue
            title = " ".join(str(title).split())
            title = title if len(title) <= 100 else title[:100].rsplit(" ", 1)[0] + "…"  # only what is shown while it is written
            if title:
                titles.append(title)
        self.titles = titles
        try:
            self.tell(titles, self.chars)
        except Exception:  # showing it is a courtesy: the plan goes on
            pass


@dataclass
class Desk:
    """What the session holds about courses: the store, the course on the page, and the planning at work."""

    courses: Courses
    opened: int | None = None
    working: tuple[int, str] | None = None  # (course, unit) being planned
    since: float = 0.0  # when the stage it is in began
    stage: str = ""  # "loading" (the model is being brought into memory) or "planning"; "" when idle
    failed: tuple[int, str] | None = None  # the planning that last went wrong, to be tried again
    progress: tuple[list[str], int] = field(default_factory=lambda: ([], 0))  # titles so far, characters received
    live: Callable[[], None] | None = None  # set by the socket server: more of the plan has arrived
    changed: Callable[[], None] | None = None  # set by the socket server: the stage moved on
    draft: Draft | None = None
    problem: str = ""
    said: str = ""  # one line about what just happened, for the page
    tell: Callable[[], None] | None = None  # set by the socket server: the page changed
    log: Callable[..., Any] | None = None
    _thread: threading.Thread | None = field(default=None, repr=False)
    _run: int = 0
    _teacher: Any = field(default=None, repr=False)  # the teaching at work (teaching.py)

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
        self.draft, self.working, self.stage = None, None, ""
        return had

    def accept(self) -> Draft:
        draft = self.draft
        if draft is None:
            raise CourseError("not_found", "There is no proposed plan to accept.")
        self.courses.keep_plan(draft.course, draft.steps, draft.parent)
        if not draft.parent:  # what the plan is, is said once: units when it has or will get steps of their own
            self.courses.set_units(draft.course, bool(draft.units) or self.courses.get(draft.course).chars > store.WHOLE)
        for unit, own in draft.units.items():
            self.courses.keep_plan(draft.course, own, unit)
        self.draft = None
        return draft

    def start(self, llm: Any, course: Course, unit: Step | None = None, load: Callable[[], None] | None = None) -> None:
        """Begin planning ``course`` (or one unit of it) beside the conversation. ``load`` brings the
        model into memory when it is not there (it returns when it is): that wait is a stage of its
        own, and the time a plan is given starts only after it."""
        if self.working is not None:
            raise CourseError("exists", "A plan is being made already.")
        self._run += 1
        run = self._run
        began = time.monotonic()
        self.working, self.since, self.draft, self.problem, self.said, self.failed = (course.id, unit.key if unit else ""), began, None, "", "", None
        self.stage = "loading" if load is not None else "planning"
        self.progress = ([], 0)

        def arrived(titles: list[str], chars: int) -> None:
            if run != self._run:
                return
            self.progress = (titles, chars)
            if self.live is not None:
                self.live()

        def moved(stage: str) -> None:
            if run != self._run:
                return
            self.stage, self.since = stage, time.monotonic()
            if self.changed is not None:
                try:
                    self.changed()
                except Exception:
                    pass

        def work() -> None:
            draft, problem, outcome = None, "", "ok"
            try:
                if load is not None:
                    load()
                    moved("planning")
                draft = propose(llm, self.courses, course, unit, Watch(arrived))
            except CourseError as exc:
                problem, outcome = str(exc), exc.code
            except Exception as exc:  # the model server: said plainly, never a crash of the session
                problem, outcome = _server_problem(exc), "model_error"
            if run != self._run:  # dropped meanwhile
                return
            self.working, self.draft, self.problem, self.stage = None, draft, problem, ""
            self.failed = None if draft is not None else (course.id, unit.key if unit else "")
            if self.log is not None:
                try:
                    self.log("course_plan", course=course.id, unit=bool(unit), outcome=outcome, steps=len(draft.steps) if draft else 0,
                             seconds=round(time.monotonic() - began, 1), asked_again=bool(draft and draft.asked_again))  # fmt: skip
                except Exception:  # a log that cannot be written must not keep the page from hearing of it
                    pass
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


def local_request(agent: Any) -> LocalRequest:
    try:
        return LocalRequest.capture(agent)
    except LLMUnavailableError as exc:
        raise CourseError("not_ready", str(exc)) from None


def loader(agent: Any, request: LocalRequest | None = None) -> Callable[[], None] | None:
    """What brings the local model into memory before a plan, or None when it is there already (or
    this server loads by itself and cannot be asked to)."""
    llm, models = (request.client if request else getattr(agent, "llm", None)), getattr(agent, "models", None)
    try:
        if llm is None or models is None or not getattr(models, "can_load", False) or llm.is_loaded():
            return None
    except Exception:
        return None

    def load() -> None:
        try:
            if request:
                request.check()
            model = llm._model()
            if request:
                request.check_model(model)
            models.switch(model)  # the model a question would bring back: this brain's own, else the last one
        except LLMUnavailableError:
            raise
        except Exception as exc:
            raise LLMUnavailableError(f"The model could not be loaded: {str(exc)[:160]}") from exc

    return load


def _ask(llm: Any, messages: list[dict[str, Any]], watch: Watch | None = None) -> Any:
    """A plan takes a minute or more: asked as long work (streamed, see ``LocalLLM.chat_long``)."""
    long = getattr(llm, "chat_long", None)
    if long is None:
        return llm.chat(messages, tools=[store.PLAN_TOOL])
    if watch is None:
        return long(messages, tools=[store.PLAN_TOOL])
    return long(messages, tools=[store.PLAN_TOOL], on_piece=watch.piece, on_arguments=watch.arguments)


def _rules(course: Course, has_material: bool, shape: str) -> str:
    return RULES.format(limit=store.MAX_STEPS, title=store.MAX_STEP_TITLE, places=(WITH_MATERIAL if has_material else WITHOUT_MATERIAL) + shape,
                        language=store.LANGUAGES[course.language])  # fmt: skip


def _proposal(reply: Any) -> Any:
    for call in getattr(reply, "tool_calls", None) or ():
        if call.name == "course_plan":
            try:
                return json.loads(call.arguments)
            except ValueError:
                raise CourseError("bad_plan", "The plan could not be read.") from None
    raise CourseError("bad_plan", "No plan came back.")


def propose(llm: Any, courses: Courses, course: Course, unit: Step | None = None, watch: Watch | None = None) -> Draft:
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
            steps, notes = store.checked(_proposal(_ask(llm, messages, watch)), outline, within)
            if not store.mostly_a_chain(steps) or attempt == 2:
                return Draft(course.id, unit.key if unit else "", steps, time.monotonic() - started, again, notes)
            reason = AGAIN_CHAIN
        except CourseError as exc:
            if exc.code != "bad_plan" or attempt == 2:
                raise
            reason = f"That plan was refused: {exc} Make it again with course_plan."
        again = True
        if watch is not None:
            watch.again()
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
