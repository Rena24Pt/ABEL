"""Who teaches a course: a brain elsewhere only by the owner's choice, with every send checked as it happens."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import pytest

from abel_core import course_commands, course_plans, course_view, teachers, teaching
from abel_core.audit import AuditLog
from abel_core.brains import Brains
from abel_core.cloud import CloudConfig, CloudResult, CloudService
from abel_core.courses import CourseError, Courses
from abel_core.llm import ChatReply, LLMError, ToolCall
from abel_core.permissions import Policy
from abel_core.session import Session

from test_courses import home  # noqa: F401  (fixture)

BRAINS = """
[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.far]
kind = "tools"
url = "https://models.example.org/v1"
location = "remote"
model = "big"
usd_per_mtok_in = 100000
usd_per_mtok_out = 500000
{far}

[brains.agent]
kind = "claude-code"
model = "opus"
{agent}
"""
PLAN = {"steps": [{"id": "keys", "title": "Keys", "why": "first", "needs": [], "where": [{"file": "kerberos.md", "heading": "Keys"}]},
                  {"id": "tickets", "title": "Tickets", "why": "then", "needs": ["keys"], "where": [{"file": "kerberos.md", "heading": "Tickets"}]}]}  # fmt: skip


class Model:
    """A chat brain: a note for a judging turn, the plan for a planning one, else a short text."""

    def __init__(self, name: str) -> None:
        self.name, self.asked = name, []

    def is_loaded(self) -> bool:
        return True

    def chat_long(self, messages, tools=None, on_text=None, **_):  # noqa: ANN001
        self.asked.append(messages)
        if tools:
            name = tools[0]["function"]["name"]
            body = PLAN if name == "course_plan" else {"outcome": "understood", "say": "Yes."}
            return ChatReply(content=None, tool_calls=[ToolCall("1", name, json.dumps(body))], prompt_tokens=10, completion_tokens=2, model=self.name)
        return ChatReply(content="What do you expect?", prompt_tokens=10, completion_tokens=2, model=self.name)


class Cloud:
    name, modes = "claude-code", ("read_only", "workspace")

    def __init__(self) -> None:
        self.requests, self.answers = [], []

    def run(self, request):  # noqa: ANN001, ANN201
        self.requests.append(request)
        answer = self.answers.pop(0) if self.answers else "What do you expect?"
        return answer if isinstance(answer, CloudResult) else CloudResult(answer, True, session_id="s-1", cost_usd=0.01)


class Cards:
    def __init__(self) -> None:
        self.seen, self.answer = [], True

    def confirm(self, request):  # noqa: ANN001, ANN201
        self.seen.append(request)
        return self.answer


class Desk:
    """ABEL with a course on material from the notes folder, a brain here, one elsewhere, and a cloud agent."""

    def __init__(self, tmp_path: Path, home: Path, far: str = "", agent: str = "", local_only=(), **config) -> None:  # noqa: ANN001, F811
        path = tmp_path / "brains.toml"
        path.write_text(BRAINS.format(far=far, agent=agent))
        brains = Brains.load(config_path=path, env={})
        policy = Policy.default(home=home)
        if local_only:
            import dataclasses

            policy = dataclasses.replace(policy, local_only_paths=tuple(local_only))
        self.audit = AuditLog(tmp_path / "audit.jsonl")
        self.backend, self.cards = Cloud(), Cards()
        config = {"budget_per_day_usd": 100.0, "budget_per_request_usd": 50.0} | config
        self.cloud = CloudService(policy, CloudConfig(workspace=home / "ws", **config), self.backend, self.audit, brains=brains)
        self.models = {name: Model(name) for name in brains.all}
        session = Session(policy=policy, audit=self.audit, brains=brains, cloud=self.cloud, llm_factory=lambda brain: self.models[brain.name])
        self.agent = session.agent()
        self.agent.models = None  # no server behind these: nothing to load
        self.agent.confirmer = self.cards
        self.desk = course_plans.for_agent(self.agent)
        self.store: Courses = self.desk.courses
        self.do("new Kerberos | Explain a login")
        self.do(f"add {home}/notes/kerberos.md")

    def do(self, line: str) -> str:
        out = io.StringIO()
        course_commands.run(self.agent, f"/course {line}", out)
        self.desk.wait()
        teaching.for_desk(self.desk).wait()
        return out.getvalue()

    def planned(self) -> None:
        self.do("plan")
        self.do("accept")

    @property
    def open(self) -> dict:
        return course_view.workspace(self.agent)["open"]

    def events(self, kind: str) -> list[dict]:
        return [event for event in self.audit.read() if event["event"] == kind]


def test_the_brain_here_teaches_until_the_owner_says_otherwise_on_a_card(tmp_path: Path, home: Path) -> None:  # noqa: F811
    abel = Desk(tmp_path, home)
    assert (abel.open["teacher"], abel.open["plan_only"], abel.open["teachers"]) == ("local", False, ["far", "agent"])
    abel.planned()
    assert abel.models["main"].asked and not abel.models["far"].asked and not abel.cards.seen
    abel.cards.answer = False
    assert "Nothing was changed" in abel.do("teacher far") and abel.open["teacher"] == "local"
    abel.cards.answer = True
    abel.do("teacher far")
    card = dict(abel.cards.seen[-1].details)
    assert card["Where"] == "https://models.example.org/v1" and "your answers included" in card["Sent on each turn"] and "records" in card["Kept here"]
    assert (abel.open["teacher"], abel.open["plan_only"]) == ("far", False)
    assert "no such brain" in abel.do("teacher nobody") and "Usage" in abel.do("teacher far plan now")
    abel.do("teacher local")
    assert abel.open["teacher"] == "local"


def test_a_teacher_elsewhere_is_asked_about_once_a_session_and_every_send_is_logged_with_its_cost(tmp_path: Path, home: Path) -> None:  # noqa: F811
    abel = Desk(tmp_path, home)
    abel.planned()
    abel.do("teacher far")
    abel.do("lesson")
    assert len(abel.cards.seen) == 2 and abel.models["far"].asked  # the choice, and this session
    before = len(abel.models["main"].asked)
    abel.do("answer It opens a ticket")
    abel.do("go")
    assert len(abel.cards.seen) == 2 and len(abel.models["main"].asked) == before
    calls = abel.events("model_call")
    assert len(calls) == len(abel.models["far"].asked) == 3 and all(call["brain"] == "far" and call["cost_usd"] == 2.0 for call in calls)
    assert abel.cloud.spent_today() == 6.0
    teaching.for_desk(abel.desk).asked.clear()  # she was restarted: the same session asks again, and a no sends and changes nothing
    abel.cards.answer = False
    turns = len(abel.store.turns(1))
    abel.do("answer My own words")
    assert "Nothing was sent" in abel.desk.problem and len(abel.store.turns(1)) == turns and len(abel.models["far"].asked) == 3


@pytest.mark.parametrize("ask, cards", [("session", 1), ("never", 1)])
def test_the_profile_says_how_often_it_asks(tmp_path: Path, home: Path, ask: str, cards: int) -> None:  # noqa: F811
    abel = Desk(tmp_path, home, far=f'ask = "{ask}"')
    abel.do("teacher far")  # choosing always asks
    abel.planned()
    abel.do("lesson")
    assert len(abel.cards.seen) == cards and len(abel.models["far"].asked) == 2


def test_a_plan_only_brain_plans_and_the_one_here_teaches(tmp_path: Path, home: Path) -> None:  # noqa: F811
    abel = Desk(tmp_path, home)
    abel.do("teacher far plan")
    assert "Sent on each turn" not in dict(abel.cards.seen[-1].details)
    abel.planned()
    assert len(abel.models["far"].asked) == 1 and not abel.models["main"].asked
    abel.do("lesson")
    assert len(abel.models["far"].asked) == 1 and len(abel.models["main"].asked) == 1 and abel.open["plan_only"]


def test_local_only_material_never_goes_whatever_the_profile_opens(tmp_path: Path, home: Path) -> None:  # noqa: F811
    abel = Desk(tmp_path, home, far='ask = "never"\nlocal_only = true', local_only=[home / "notes"])
    assert "local-only" in abel.do("teacher far") and not abel.cards.seen and abel.open["teachers"] == []
    # Set by some other way, it still goes nowhere.
    abel.store.set_teacher(1, "far", False)
    assert "local-only" in abel.do("plan") and not abel.models["far"].asked


def test_material_is_judged_by_the_rules_as_they_are_when_it_is_sent(tmp_path: Path, home: Path) -> None:  # noqa: F811
    import dataclasses

    abel = Desk(tmp_path, home, far='ask = "never"')
    abel.do("teacher far")
    abel.planned()
    abel.do("lesson")
    sent = len(abel.models["far"].asked)
    session = abel.agent.session
    session.policy = dataclasses.replace(session.policy, local_only_paths=(home / "notes",))  # marked local-only after the file was added
    abel.do("answer something")
    assert "may not read" in abel.desk.problem and len(abel.models["far"].asked) == sent
    # And at the send itself, when the rules changed after the work began.
    away = teachers.Away(abel.agent, abel.store, 1, session.brains.all["far"], "teach")
    with pytest.raises(CourseError, match="may not read"):
        away.chat_long([{"role": "user", "content": "x"}])
    abel.do("teacher local")
    with pytest.raises(CourseError, match="another brain"):
        away.chat_long([{"role": "user", "content": "x"}])
    assert len(abel.models["far"].asked) == sent


def test_a_brain_that_may_see_only_some_folders_is_sent_nothing_from_others(tmp_path: Path, home: Path) -> None:  # noqa: F811
    (home / "other").mkdir()
    abel = Desk(tmp_path, home, far='folders = ["~/other"]')
    assert "may not read" in abel.do("teacher far") and not abel.cards.seen
    with sqlite3.connect(abel.store.path) as db:  # a file from before its origin was kept: not known to be allowed
        db.execute("UPDATE files SET source = ''")
    assert "did not keep where" in abel.do("teacher far")


def test_secrets_are_blanked_and_the_budget_holds(tmp_path: Path, home: Path) -> None:  # noqa: F811
    abel = Desk(tmp_path, home, far='ask = "never"', budget_per_day_usd=3.0)
    abel.do("teacher far")
    away = teachers.Away(abel.agent, abel.store, 1, abel.agent.session.brains.all["far"], "teach")
    away.chat_long([{"role": "user", "content": "my token = " + "abc123" * 3}])
    assert "abc123" not in json.dumps(abel.models["far"].asked) and "removed" in json.dumps(abel.models["far"].asked)
    away.chat_long([{"role": "user", "content": "x"}])
    with pytest.raises(LLMError, match="Today's budget is used up"):
        away.chat_long([{"role": "user", "content": "x"}])
    assert len(abel.models["far"].asked) == 2


def test_a_cloud_agent_gets_one_text_no_folder_and_a_conversation_of_its_own(tmp_path: Path, home: Path) -> None:  # noqa: F811
    (home / "other").mkdir()
    abel = Desk(tmp_path, home, agent='ask = "session"\nfolders = ["~/other"]')
    abel.do("teacher agent")
    abel.backend.answers = [f"Here it is:\n```json\n{json.dumps(PLAN)}\n```"]
    abel.planned()
    assert [step.key for step in abel.store.steps(1)] == ["keys", "tickets"]
    abel.do("lesson")
    abel.do("answer a guess")
    abel.do("go")
    abel.backend.answers = ["no note at all", '{"outcome": "understood", "say": "Right.", "records": ["A key is shared."]}']
    abel.do("answer in my words")  # asked once more for the note, as any brain is
    assert abel.store.steps(1)[0].state == "checked" and len(abel.cards.seen) == 1
    assert all(request.folders == () and request.mode == "read_only" and request.resume is None for request in abel.backend.requests)
    assert "INSTRUCTIONS:" in abel.backend.requests[1].task and "Who holds which key." in abel.backend.requests[1].task
    assert len(abel.events("cloud_run")) == len(abel.backend.requests) and "Who holds" not in (tmp_path / "audit.jsonl").read_text()
    # A later /cloud to the same brain neither continues the lesson nor goes unasked because of it.
    later = abel.cloud.prepare("something else", brain="agent", by_user=True)
    assert later.resume is None and not later.preapproved
    abel.backend.answers = [CloudResult("The cloud agent did not finish within 600 s.", False, "timeout")]
    abel.do("next")
    assert "did not finish" in abel.open["lesson"]["failed"]


def test_resting_stops_the_brain_here_but_not_one_elsewhere(tmp_path: Path, home: Path) -> None:  # noqa: F811
    abel = Desk(tmp_path, home, far='ask = "never"')
    abel.planned()
    abel.agent.rest = type("Rest", (), {"active": True})()
    assert "resting" in abel.do("lesson")
    abel.do("teacher far")
    abel.do("lesson")
    assert abel.open["lesson"]["awaiting"] == "answer"


def test_a_teacher_that_is_gone_is_said_and_never_replaced_in_silence(tmp_path: Path, home: Path) -> None:  # noqa: F811
    abel = Desk(tmp_path, home)
    abel.planned()
    abel.store.set_teacher(1, "gone", False)
    asked = len(abel.models["main"].asked)
    assert "not set up any more" in abel.do("lesson") and "not set up any more" in abel.do("plan") and len(abel.models["main"].asked) == asked


def test_a_store_from_before_teachers_is_read(tmp_path: Path) -> None:
    store = Courses(tmp_path / "courses.db")
    store.new("Old")
    with sqlite3.connect(store.path) as db:
        db.execute("ALTER TABLE courses DROP COLUMN teacher")
        db.execute("ALTER TABLE courses DROP COLUMN plan_only")
    again = Courses(store.path)  # found when ABEL starts
    assert (again.get(1).teacher, again.get(1).plan_only) == ("", False)
