"""Who makes a course's plan and teaches it: the brain on this machine, or one the owner chose for the course.

A brain elsewhere is the owner's choice per course (``/course teacher NAME [plan]``), made on a card that
says what it will be sent, and asked again as often as that brain's own profile says. Everything such a
brain is sent goes through ``Away.chat_long``, and is checked there at that moment: the course is still
taught by it, nothing of the material is local-only or outside what the brain may read, secrets are
blanked, and there is budget left. A local-only course never leaves, whatever the brain's profile opens.
"""

from __future__ import annotations

import dataclasses
import json
import time
import uuid
from typing import Any

from abel_core.agent import call_cost, over_budget
from abel_core.brains import AGENT_KINDS, Brain, BrainError
from abel_core.cloud import READ_ONLY
from abel_core.courses import Course, CourseError, Courses
from abel_core.llm import ChatReply, LLMError, ToolCall, long_limits
from abel_core.outgoing import blank_secrets
from abel_core.permissions import PathDenied
from abel_core.tools.base import ConfirmRequest, PermissionLevel, ToolError


def offered(agent: Any) -> list[Brain]:
    """The brains elsewhere that a course can be given to. (The brain on this machine is always one.)"""
    brains = getattr(getattr(agent, "session", None), "brains", None)
    if brains is None:
        return []
    cloud = getattr(agent, "cloud", None) is not None
    return [brain for brain in brains.all.values() if brain.location != "local" and (brain.kind == "tools" or (cloud and READ_ONLY in brain.modes))]


def brain_for(agent: Any, course: Course, what: str) -> Brain | None:
    """The brain elsewhere that does this (``what``: "plan" or "teach") for the course; None: the one on this machine."""
    if not course.teacher or (course.plan_only and what != "plan"):
        return None
    found = next((brain for brain in offered(agent) if brain.name == course.teacher), None)
    if found is None:
        raise CourseError("not_found", f"This course's teacher, {course.teacher}, is not set up any more: choose another in its overview.")
    return found


def local_ready(agent: Any, what: str) -> None:
    """Can the brain on this machine do it now?"""
    if getattr(agent, "off_machine", False):
        raise CourseError("bad_text", "For now a plan is made by the local brain: switch to it first (/brain)." if what == "plan"
                          else "For now the local brain teaches: switch to it first (/brain).")  # fmt: skip
    if getattr(getattr(agent, "rest", None), "active", False):
        raise CourseError("bad_text", f"I am resting, and a {'plan' if what == 'plan' else 'lesson'} needs the local model: /rest off first.")


def check_material(agent: Any, courses: Courses, course: Course, brain: Brain) -> None:
    """Refuses a course whose material may not go to this brain, as the rules stand now."""
    if course.local_only:
        raise CourseError("local_only", "Some of this course's material is from a local-only folder: only the brain on this machine can plan or teach it.")
    try:
        # A chat brain's profile may name the only folders it sees; that holds for what a course sends it too.
        policy = (agent.session._policy(brain) if brain.kind == "tools" else agent.policy).off_machine()
    except BrainError as exc:
        raise CourseError("denied", str(exc)) from None
    for file in courses.files(course.id):
        if not file.source:
            if brain.kind == "tools" and brain.folders:
                raise CourseError("denied", f"{brain.name} may read only some folders, and I did not keep where {file.name} came from: add its folder again first.")
            continue
        try:
            policy.check_read(file.source)
        except PathDenied:
            raise CourseError("denied", f"{file.name} is in a place {brain.name} may not read, so this course stays on this machine.") from None


def _card(agent: Any, course: Course, brain: Brain, summary: str, plan: bool, teach: bool) -> bool:
    config = getattr(getattr(agent, "cloud", None), "config", None)
    if brain.kind in AGENT_KINDS:
        where = f"a cloud agent ({'Codex' if brain.kind == 'codex' else 'Claude Code'}), with your own account"
        if brain.kind == "codex":
            cost = "your ChatGPT plan's Codex allowance (nothing is counted in the budget)"
        else:
            each = config.to_usd(brain.budget_per_request) if brain.budget_per_request is not None else config.budget_per_request_usd
            cost = f"up to {config.money(each)} for each turn, counted in your daily budget ({config.money(config.budget_per_day_usd)})"
    else:
        where = brain.url or ""
        if not where.lower().startswith("https://"):
            where += " (not encrypted: others on the network path could read it)"
        cost = ("not known: no prices are set for this brain, so it is not counted in the budget" if brain.usd_per_mtok_in is None
                else f"${brain.usd_per_mtok_in:g} in / ${brain.usd_per_mtok_out:g} out per million tokens, counted in your daily budget")  # fmt: skip
    details = [("Course", course.title), ("Brain", f"{brain.name}{f' ({brain.model})' if brain.model else ''}"), ("Where", where)]
    if plan:
        details.append(("Sent for a plan", "the goal, and the names and headings of your files; for a small course or one unit's steps, their text"))
    if teach:
        details.append(("Sent on each turn", "the goal, the step, the text of your material it is taught from, and what was said on it, your answers included"))
    details += [("Kept here", "your records, your other courses, and anything shaped like a secret"), ("Cost", cost)]
    request = ConfirmRequest(uuid.uuid4().hex[:12], "course_teacher", PermissionLevel.CLOUD, summary, tuple(details))
    agent.audit.log("confirm_request", confirm_id=request.id, tool="course_teacher", level="cloud", summary=f"course {course.id}, brain {brain.name}")
    approved = agent.confirmer is not None and agent.confirmer.confirm(request) is True
    agent.audit.log("confirm_response", confirm_id=request.id, approved=approved)
    return approved


def choose(agent: Any, courses: Courses, course: Course, name: str, plan_only: bool, asked: set[str]) -> str:
    """The owner gives the course to a brain, or back to the one on this machine. Returns what to say."""
    if name == "local":
        courses.set_teacher(course.id, "", False)
        agent.audit.log("course_teacher", course=course.id, brain="local")
        return "The brain on this machine plans and teaches this course."
    brain = next((one for one in offered(agent) if one.name == name), None)
    if brain is None:
        there = ", ".join(one.name for one in offered(agent))
        raise CourseError("not_found", f"There is no such brain to give a course to. {f'There are: {there}.' if there else 'None is set up besides the one on this machine.'}")
    check_material(agent, courses, course, brain)
    does = "make the plans of" if plan_only else "plan and teach"
    if not _card(agent, course, brain, f"Let {brain.name} {does} \"{course.title}\"?", True, not plan_only):
        raise CourseError("declined", "Nothing was changed: the course stays with the brain it had.")
    asked.add(brain.name)
    courses.set_teacher(course.id, brain.name, plan_only)
    agent.audit.log("course_teacher", course=course.id, brain=brain.name, plan_only=plan_only)
    return f"{brain.name} makes this course's plans; the brain on this machine teaches it." if plan_only else f"{brain.name} plans and teaches this course."


def allow(agent: Any, courses: Courses, course: Course, what: str, asked: set[str], session: int | None = None) -> Brain | None:
    """Before work begins: the brain that does it (None: the one on this machine), once it may be used.

    Asks the owner as that brain's profile says: "always" for each plan and each session of the course,
    "session" the first time since ABEL started, "never" not at all."""
    brain = brain_for(agent, course, what)
    if brain is None:
        local_ready(agent, what)
        return None
    check_material(agent, courses, course, brain)
    known = brain.ask == "never" or (brain.ask == "session" and brain.name in asked) or (session is not None and granted(brain, session) in asked)
    if not known:
        summary = f"Have {brain.name} make a plan for \"{course.title}\"?" if what == "plan" else f"Have this session of \"{course.title}\" taught by {brain.name}?"
        if not _card(agent, course, brain, summary, what == "plan", what != "plan"):
            raise CourseError("declined", "Nothing was sent.")
        asked.add(brain.name)
    if session is not None:
        asked.add(granted(brain, session))
    return brain


def granted(brain: Brain, session: int) -> str:
    """The owner's yes to this brain for one session of a course, as it is remembered until she restarts."""
    return f"{brain.name}/{session}"


class Away:
    """A brain elsewhere, asked like the local one (``chat_long``). One for each piece of work: a plan, or
    a turn of a session with what follows from it; the budget of one request is for all of that."""

    def __init__(self, agent: Any, courses: Courses, course: int, brain: Brain, what: str) -> None:
        self.agent, self.courses, self.course, self.brain, self.what = agent, courses, course, brain, what
        self.id = f"course-{uuid.uuid4().hex[:8]}"
        self.cost = 0.0
        self.llm = None
        if brain.kind == "tools":
            try:
                self.llm = agent.session._llm(brain, agent.session._key(brain))
            except BrainError as exc:
                raise CourseError("denied", str(exc)) from None

    def chat_long(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, on_text: Any = None, **watch: Any) -> ChatReply:
        # Here and not only when the work began: material may have been added, or the teacher changed, since.
        course = self.courses.get(self.course)
        now = brain_for(self.agent, course, self.what)
        if now != self.brain:
            raise CourseError("denied", "This course was given to another brain meanwhile.")
        check_material(self.agent, self.courses, course, self.brain)
        messages = [{**message, "content": blank_secrets(message["content"])} for message in messages]
        if self.llm is None:
            return self._agent(messages, tools, on_text)
        cloud, priced = self.agent.cloud, self.brain.usd_per_mtok_in is not None
        if priced and cloud is not None:
            why = over_budget(self.brain, cloud.config, cloud.spent_today(), self.cost)
            if why:
                raise LLMError(why)
        began = time.monotonic()
        reply = self.llm.chat_long(messages, tools=tools, on_text=on_text, **watch)
        cost: dict[str, Any] = {}
        if priced:
            spent, estimated = call_cost(self.brain, messages, reply)
            self.cost += spent
            cost = {"cost_usd": spent, "cost_estimated": estimated}
        self.agent.audit.model_call(self.id, brain=self.brain.name, course=self.course, model=reply.model, duration_ms=int((time.monotonic() - began) * 1000),
                                    prompt_tokens=reply.prompt_tokens, completion_tokens=reply.completion_tokens, **cost)  # fmt: skip
        return reply

    def _agent(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, on_text: Any) -> ChatReply:
        """The same turn by a cloud agent: one text in and one out, with no folder shared. It has no tools of
        ours to call, so a note is asked for as JSON; the rules that check it are the same."""
        names = {"system": "INSTRUCTIONS", "assistant": "YOU SAID", "user": "THEN"}
        text = "\n\n".join(f"{names[message['role']]}:\n{message['content']}" for message in messages)
        if tools:
            wanted = tools[0]["function"]
            text += (f"\n\nThere is no tool called {wanted['name']} here: in its place, answer with the one JSON object it would be called with, and nothing "
                     f"else. {wanted['description']} Its JSON schema:\n{json.dumps(wanted['parameters'], ensure_ascii=False)}")  # fmt: skip
        else:
            text += "\n\nAnswer with the text of this turn only. Use no tools and read no files."
        cloud = self.agent.cloud
        try:
            # ``prepare`` checks the profile, its mode and the budget on a stand-in: a turn is longer than a
            # typed task may be. No folder goes with it, not even those the profile always shares.
            request = cloud.prepare("A turn of a course.", brain=self.brain.name, mode=READ_ONLY, new_session=True, by_user=True)
            request = dataclasses.replace(request, task=text, folders=(), shielded=(), timeout_s=request.timeout_s or long_limits()[1])
            result = cloud.execute(request, self.id, keep=False)
        except ToolError as exc:
            raise LLMError(str(exc)) from None
        if not result.ok:
            raise LLMError(result.text)
        if tools:
            start, end = result.text.find("{"), result.text.rfind("}")
            return ChatReply(content=None, tool_calls=[ToolCall(self.id, tools[0]["function"]["name"], result.text[start : end + 1])] if 0 <= start < end else [], model=result.model or "")
        if on_text is not None:
            on_text(result.text)
        return ChatReply(content=result.text, model=result.model or "")
