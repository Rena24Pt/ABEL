"""Courses, part 1: the material, the store, the rules for a plan, the planner, the commands and the page."""

from __future__ import annotations

import dataclasses
import json
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from abel_core import course_plans, courses, material, pages
from abel_core.courses import CourseError, Courses, Outline, Place, Step
from abel_core.llm import ChatReply, ToolCall
from abel_core.material import MaterialError
from abel_core.permissions import Policy

NOTES = """Before any heading.

# Basics
What a key is.

## Keys
Who holds which key.

```sh
# not a heading: a comment in a code block
```

## **Tickets**
What a ticket is.

# Exchanges
The three exchanges.
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / "notes" / "deep").mkdir(parents=True)
    (home / "notes" / "kerberos.md").write_text(NOTES)
    (home / "notes" / "deep" / "more.txt").write_text("Plain text about realms.\n")
    (home / "notes" / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (home / "notes" / "program.exe").write_bytes(b"MZ")
    (home / ".ssh").mkdir()
    (home / ".ssh" / "notes.md").write_text("# private\n")
    return home


@pytest.fixture
def policy(home: Path) -> Policy:
    return Policy.default(home=home)


@pytest.fixture
def store(tmp_path: Path) -> Courses:
    return Courses(tmp_path / "state" / "courses.db")


def plan(*steps) -> dict:
    return {"steps": [{"id": i, "title": t, "why": "needed", "needs": list(n), "where": [{"file": f, "heading": h} for f, h in w]} for i, t, n, w in steps]}


GOOD = plan(("keys", "Who holds which key", (), [("kerberos.md", "Keys")]),
            ("tickets", "What a ticket is", ("keys",), [("kerberos.md", "## **Tickets**")]),
            ("exchanges", "The three exchanges", ("keys", "tickets"), [("kerberos.md", "Exchanges")]))  # fmt: skip


# --- the material ---------------------------------------------------------------------------------


def test_markdown_is_cut_at_its_headings_and_not_inside_a_code_block() -> None:
    sections = material.by_headings(NOTES)
    assert [(s.level, s.heading) for s in sections] == [(0, ""), (1, "Basics"), (2, "Keys"), (2, "Tickets"), (1, "Exchanges")]
    assert "# not a heading" in sections[2].text and sections[3].text.startswith("## **Tickets**")
    assert material.plain_heading("##  **Tickets** ") == material.plain_heading("tickets") == "tickets"


def test_a_folder_is_read_file_by_file_through_the_permission_engine(policy: Policy, home: Path) -> None:
    reads, left = material.gather(policy, home / "notes")
    assert sorted(read.name for read in reads) == ["deep/more.txt", "kerberos.md", "picture.png"]  # the program is not material
    assert {read.name: read.kind for read in reads}["picture.png"] == "image" and left == []
    with pytest.raises(MaterialError) as refused:
        material.gather(policy, home / ".ssh" / "notes.md")
    assert refused.value.code == "denied"
    with pytest.raises(MaterialError):
        material.gather(policy, "/proc/self/environ")  # outside the folders she may read
    with pytest.raises(MaterialError) as none:
        material.gather(policy, home / "nothing-here")
    assert none.value.code == "not_found"


def test_a_link_in_a_folder_is_not_followed_and_a_local_only_file_is_marked(policy: Policy, home: Path) -> None:
    (home / "notes" / "sneaky.md").symlink_to(home / ".ssh" / "notes.md")
    reads, left = material.gather(policy, home / "notes")
    assert "sneaky.md" not in [read.name for read in reads] and any("sneaky.md" in line for line in left)
    private = dataclasses.replace(policy, local_only_paths=(home / "notes" / "deep",))
    reads, _ = material.gather(private, home / "notes")
    assert {read.name: read.local_only for read in reads} == {"deep/more.txt": True, "kerberos.md": False, "picture.png": False}


def test_a_pdf_is_read_page_by_page_and_a_scan_is_refused(policy: Policy, home: Path) -> None:
    (home / "notes" / "book.pdf").write_bytes(b"%PDF-1.7")
    asked = []

    def run(args, **kwargs):
        asked.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout=("Page one text. " * 20 + "\f" + "Page two text. " * 20 + "\f").encode())

    read = material.read_file(policy, home / "notes" / "book.pdf", "book.pdf", run)
    assert [s.heading for s in read.sections] == ["page 1", "page 2"] and read.kind == "pdf"
    assert asked[0][0][0] == "pdftotext" and isinstance(asked[0][0], list) and asked[0][1]["timeout"] == material.PDF_SECONDS
    with pytest.raises(MaterialError) as scan:
        material.read_file(policy, home / "notes" / "book.pdf", "book.pdf", lambda *a, **k: SimpleNamespace(returncode=0, stdout=b"\f\f"))
    assert scan.value.code == "no_text"

    def missing(*a, **k):
        raise FileNotFoundError

    with pytest.raises(MaterialError) as tool:
        material.read_file(policy, home / "notes" / "book.pdf", "book.pdf", missing)
    assert tool.value.code == "tool_missing"

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("pdftotext", 1)

    with pytest.raises(MaterialError):
        material.read_file(policy, home / "notes" / "book.pdf", "book.pdf", slow)


# --- the store ------------------------------------------------------------------------------------


def filled(store: Courses, policy: Policy, home: Path) -> int:
    course = store.new("Kerberos", "Explain a login", "en")
    reads, _ = material.gather(policy, home / "notes")
    assert store.add(course.id, reads) == (3, [])
    return course.id


def test_a_course_is_kept_privately_with_its_material(store: Courses, policy: Policy, home: Path) -> None:
    course = filled(store, policy, home)
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    got = store.get(course)
    assert (got.title, got.language, got.files, got.local_only, got.predict) == ("Kerberos", "en", 3, False, True)
    assert store.add(course, material.gather(policy, home / "notes")[0])[0] == 0  # the same files again are not kept twice
    outline = store.outline(course)
    assert list(outline.files) == ["deep/more.txt", "kerberos.md"]  # a picture has no text to plan from
    assert outline.span("kerberos.md", "Basics") == (1, 4) and outline.span("kerberos.md", "keys") == (2, 3) and outline.span("kerberos.md", "") == (0, 5)
    assert outline.span("kerberos.md", "## **Tickets**") == (3, 4) and outline.span("kerberos.md", "Nothing") is None and outline.span("other.md", "") is None
    assert "Who holds which key" in store.text(course, (Place("kerberos.md", "Basics"),)) and "three exchanges" not in store.text(course, (Place("kerberos.md", "Basics"),))
    assert "- Keys" in outline.listing() and "FILE: kerberos.md" in outline.listing()
    with pytest.raises(CourseError) as twice:
        store.new("kerberos")
    assert twice.value.code == "exists"
    for bad in ("", "   ", 7):
        with pytest.raises(CourseError):
            store.new(bad)
    with pytest.raises(CourseError):
        store.new("Other", language="de")
    assert store.change(course, language="pt", predict=False).language == "pt" and not store.get(course).predict


def test_the_number_of_courses_is_limited_and_a_deleted_one_is_gone(store: Courses) -> None:
    for number in range(courses.MAX_COURSES):
        store.new(f"Course {number}")
    with pytest.raises(CourseError) as full:
        store.new("One more")
    assert full.value.code == "full"
    first = store.all()[-1].id
    store.delete(first)
    assert len(store.all()) == courses.MAX_COURSES - 1
    with pytest.raises(CourseError):
        store.get(first)


# --- the rules for a plan -------------------------------------------------------------------------


def outline_of(store: Courses, policy: Policy, home: Path) -> tuple[int, Outline]:
    course = filled(store, policy, home)
    return course, store.outline(course)


def test_a_good_plan_passes_and_an_implied_need_is_dropped(store: Courses, policy: Policy, home: Path) -> None:
    _, outline = outline_of(store, policy, home)
    steps, notes = courses.checked(GOOD, outline)
    assert [(s.key, s.needs) for s in steps] == [("keys", ()), ("tickets", ("keys",)), ("exchanges", ("tickets",))]  # keys is implied by tickets
    assert notes["needs_dropped"] == 1 and steps[1].places == (Place("kerberos.md", "## **Tickets**"),)  # found with its marks stripped


@pytest.mark.parametrize("raw", [
    {"steps": []}, {"steps": "all of them"}, {"plan": []}, None, "a plan", {"steps": [{"id": "a", "title": "A", "why": "", "needs": [], "where": [], "run": "rm -rf"}]},
    plan(("a", "A", ("b",), [("kerberos.md", "")]), ("b", "B", (), [("kerberos.md", "")])),  # needs a later step
    plan(("a", "A", (), [("kerberos.md", "")]), ("a", "Again", (), [("kerberos.md", "")])),  # the same id twice
    plan(("a", "A", (), [("kerberos.md", "A heading she made up")])),  # no real place left
    plan(("a", "A", (), [("../../.ssh/id_ed25519", "")])),  # a file that is not the course's
    plan(("a", "A", (), [])),  # no place at all
    plan(("!!!", "A", (), [("kerberos.md", "")])),
    plan(("a", "   ", (), [("kerberos.md", "")])),
    {"steps": [{"id": f"s{n}", "title": "T", "why": "", "needs": [], "where": [{"file": "kerberos.md", "heading": ""}]} for n in range(courses.MAX_STEPS + 1)]},
])  # fmt: skip
def test_a_plan_the_rules_do_not_accept_is_refused(raw, store: Courses, policy: Policy, home: Path) -> None:
    _, outline = outline_of(store, policy, home)
    with pytest.raises(CourseError) as refused:
        courses.checked(raw, outline)
    assert refused.value.code == "bad_plan"


def test_places_are_cut_to_six_an_invented_one_is_dropped_and_no_material_needs_none(store: Courses, policy: Policy, home: Path) -> None:
    _, outline = outline_of(store, policy, home)
    many = [("kerberos.md", h) for h in ("Basics", "Keys", "Tickets", "Exchanges", "")] + [("deep/more.txt", ""), ("more.txt", ""), ("kerberos.md", "Made up")]
    steps, notes = courses.checked(plan(("a", "A\x1b[31m title\nover lines", (), many)), outline)
    assert len(steps[0].places) == 6 and notes["places_dropped"] == 1 and "\x1b" not in steps[0].title and "\n" not in steps[0].title
    steps, _ = courses.checked(plan(("a", "A", (), [])), Outline())  # a course without material
    assert steps[0].places == ()
    inside, _ = courses.checked(plan(("a", "A", (), [("kerberos.md", "Keys"), ("kerberos.md", "Exchanges")])), outline, within=(Place("kerberos.md", "Basics"),))
    assert inside[0].places == (Place("kerberos.md", "Keys"),)  # a unit's step stays inside the unit


def test_a_plan_that_is_one_long_chain_is_told_apart() -> None:
    line = [Step(f"s{n}", "T", "", (f"s{n - 1}",) if n else (), ()) for n in range(12)]
    tree = [Step(f"s{n}", "T", "", ("s0",) if n else (), ()) for n in range(12)]
    assert courses.mostly_a_chain(line) and not courses.mostly_a_chain(tree) and not courses.mostly_a_chain(line[:5])
    assert courses.longest_chain(line) == 12 and courses.longest_chain(tree) == 2


def test_a_kept_plan_holds_units_and_their_steps(store: Courses, policy: Policy, home: Path) -> None:
    course, outline = outline_of(store, policy, home)
    steps, _ = courses.checked(GOOD, outline)
    store.keep_plan(course, steps)
    inner, _ = courses.checked(plan(("who", "Who holds it", (), [("kerberos.md", "Keys")]), ("why", "Why", ("who",), [("kerberos.md", "Keys")])), outline, steps[0].places)
    store.keep_plan(course, inner, parent="keys")
    assert [s.key for s in store.steps(course)] == ["keys", "tickets", "exchanges"] and store.get(course).steps == 3
    assert [(s.key, s.needs) for s in store.steps(course, "keys")] == [("keys.who", ()), ("keys.why", ("keys.who",))]
    with pytest.raises(CourseError):
        store.keep_plan(course, inner, parent="no-such-unit")
    store.keep_plan(course, steps[1:2])  # a new plan without that unit: its steps go with it
    assert store.steps(course, None) == store.steps(course) and len(store.steps(course)) == 1
    name = store.remove(course, next(f.id for f in store.files(course) if f.name == "kerberos.md"))
    assert name == "kerberos.md" and store.steps(course)[0].places == ()


# --- the planner ----------------------------------------------------------------------------------


class Model:
    def __init__(self, *answers) -> None:
        self.answers, self.asked = list(answers), []

    def chat(self, messages, tools=None, **_):
        self.asked.append((messages, tools))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return ChatReply(content=None, tool_calls=[ToolCall("1", "course_plan", json.dumps(answer))] if answer is not None else [])


def test_the_planner_gives_the_material_and_the_language_and_checks_what_comes_back(store: Courses, policy: Policy, home: Path) -> None:
    course = filled(store, policy, home)
    model = Model(GOOD)
    draft = course_plans.propose(model, store, store.change(course, language="pt"))
    rules, asked = model.asked[0][0][0]["content"], model.asked[0][0][1]["content"]
    assert len(draft.steps) == 3 and not draft.asked_again and store.steps(course) == []  # proposed, not kept
    assert "Portuguese" in rules and "cannot be understood" in rules and "revision section" in rules and "small enough for one short lesson" in rules
    assert "Who holds which key" in asked and "Explain a login" in asked  # small material is given whole
    assert model.asked[0][1][0]["function"]["name"] == "course_plan"


def test_a_refused_plan_and_a_chain_are_asked_for_once_more(store: Courses, policy: Policy, home: Path) -> None:
    course = store.get(filled(store, policy, home))
    bad = plan(("a", "A", (), [("kerberos.md", "Made up")]))
    model = Model(bad, GOOD)
    draft = course_plans.propose(model, store, course)
    assert draft.asked_again and "refused" in model.asked[1][0][-1]["content"] and len(model.asked[1][0]) == 3
    with pytest.raises(CourseError):
        course_plans.propose(Model(bad, bad), store, course)
    with pytest.raises(CourseError):
        course_plans.propose(Model(None, None), store, course)  # she answered in words, twice
    line = plan(*[(f"s{n}", f"Step {n}", (f"s{n - 1}",) if n else (), [("kerberos.md", "")]) for n in range(10)])
    model = Model(line, GOOD)
    assert course_plans.propose(model, store, course).asked_again and "one long chain" in model.asked[1][0][-1]["content"]
    assert len(course_plans.propose(Model(line, line), store, course).steps) == 10  # still a chain: shown as it is, the owner decides


def test_large_material_is_planned_from_its_outline_and_a_unit_from_its_text(store: Courses, policy: Policy, home: Path, monkeypatch) -> None:
    course = store.get(filled(store, policy, home))
    monkeypatch.setattr(courses, "WHOLE", 10)
    model = Model(GOOD)
    course_plans.propose(model, store, course)
    rules, asked = model.asked[0][0][0]["content"], model.asked[0][0][1]["content"]
    assert "UNIT" in rules and "- Keys" in asked and "Who holds which key" not in asked  # headings, not the text
    unit = courses.checked(GOOD, store.outline(course.id))[0][0]
    model = Model(plan(("who", "Who", (), [("kerberos.md", "Keys")])))
    draft = course_plans.propose(model, store, course, unit)
    assert draft.parent == "keys" and "ONE unit" in model.asked[0][0][0]["content"] and "Who holds which key" in model.asked[0][0][1]["content"]
    assert "three exchanges" not in model.asked[0][0][1]["content"]


# --- the commands and the page --------------------------------------------------------------------


class _Yes:
    def __init__(self, answer: bool = True) -> None:
        self.answer, self.requests = answer, []

    def confirm(self, request):
        self.requests.append(request)
        return self.answer


class _Log:
    def __init__(self, path: Path) -> None:
        self.events, self.path = [], path

    def log(self, event: str, **fields) -> None:
        self.events.append((event, fields))


class _Agent:
    def __init__(self, tmp: Path, policy: Policy, llm=None, answer: bool = True) -> None:
        self.confirmer, self.audit, self.policy, self.llm, self.off_machine = _Yes(answer), _Log(tmp / "state" / "audit.jsonl"), policy, llm, False


def run(agent, line: str) -> str:
    from abel_core import commands

    return commands.run_text_command(agent, line)


def test_a_course_from_the_first_command_to_an_accepted_plan(tmp_path: Path, policy: Policy, home: Path) -> None:
    agent = _Agent(tmp_path, policy, Model(GOOD))
    assert "no courses yet" in run(agent, "/course")
    assert "Portuguese" in run(agent, "/course new --pt Kerberos | Explain a login")
    desk = course_plans.for_agent(agent)
    assert desk.opened == 1 and desk.courses.get(1).goal == "Explain a login" and desk.courses.path == tmp_path / "state" / "courses.db"
    (home / "my notes").mkdir()
    (home / "my notes" / "one.md").write_text("# One\ntext\n")
    assert "1 file added" in run(agent, f"/course add \"{home / 'my notes'}\"")  # a path with a space, in quotes
    assert "3 files added" in run(agent, f"/course add {home / 'notes'}")
    assert "private place" in run(agent, f"/course add {home / '.ssh'}") and "one file or folder" in run(agent, "/course add a b")
    added = agent.audit.events[-2][1]
    assert added.pop("chars") > 100 and added == {"course": 1, "outcome": "ok", "files": 3, "left_out": 0, "local_only": False}
    told = []
    desk.tell = lambda: told.append(desk.draft is not None)
    assert "Working on the plan" in run(agent, "/course plan")
    desk.wait()
    assert told == [True] and desk.working is None and len(desk.draft.steps) == 3 and desk.courses.steps(1) == []
    assert "waits for you" in run(agent, "/course")
    shown = pages.build(agent, None, home, "courses")
    proposed = next(block for block in shown if block.title == "Proposed plan")
    assert [a.run for a in proposed.rows[0].actions] == ["/course accept", "/course discard"] and "needs: Who holds which key" in proposed.rows[2].note
    assert "3 steps" in run(agent, "/course accept") and [s.key for s in desk.courses.steps(1)] == ["keys", "tickets", "exchanges"]
    event, fields = next(e for e in agent.audit.events if e[0] == "course_plan")
    assert fields["outcome"] == "ok" and fields["steps"] == 3 and set(fields) == {"course", "unit", "outcome", "steps", "seconds", "asked_again"}
    assert all("Explain" not in str(fields) and "Who holds" not in str(fields) for _, fields in agent.audit.events)  # the log holds no goal and no titles
    kept = next(block for block in pages.build(agent, None, home, "courses") if block.title == "The plan")
    assert kept.rows[1].text == "2. What a ticket is" and "Taught in: kerberos.md" in kept.rows[1].more
    assert "no proposed plan" in run(agent, "/course accept")


def test_planning_is_the_local_brains_and_a_model_error_is_said_plainly(tmp_path: Path, policy: Policy, home: Path) -> None:
    from abel_core.llm import LLMError

    agent = _Agent(tmp_path, policy, Model(LLMError("The model server is not answering.")))
    run(agent, "/course new Kerberos | Explain a login")
    agent.off_machine = True
    assert "local brain" in run(agent, "/course plan")
    agent.off_machine = False
    agent.rest = SimpleNamespace(active=True)
    assert "resting" in run(agent, "/course plan")  # a plan would load the model under a game
    agent.rest.active = False
    run(agent, "/course plan")
    desk = course_plans.for_agent(agent)
    desk.wait()
    assert desk.draft is None and desk.problem == "The model server is not answering."
    assert pages.build(agent, None, home, "courses")[0].tone == "warn"
    assert "No course is open" in (run(agent, "/course close") and run(agent, "/course plan"))


def test_a_discarded_planning_is_forgotten_and_a_delete_asks(tmp_path: Path, policy: Policy, home: Path) -> None:
    import threading

    gate = threading.Event()

    class Slow(Model):
        def chat(self, messages, tools=None, **_):
            gate.wait(5)
            return super().chat(messages, tools)

    agent = _Agent(tmp_path, policy, Slow(GOOD), answer=False)
    run(agent, "/course new Kerberos | Explain a login")
    run(agent, f"/course add {home / 'notes'}")
    run(agent, "/course plan")
    assert "already" in run(agent, "/course plan")
    assert "thrown away" in run(agent, "/course discard")
    gate.set()
    desk = course_plans.for_agent(agent)
    desk.wait()
    assert desk.draft is None and desk.working is None
    assert "Nothing was deleted" in run(agent, "/course delete 1") and agent.confirmer.requests[-1].action == "course_delete"
    agent.confirmer.answer = True
    assert "deleted" in run(agent, "/course delete 1") and desk.courses.all() == [] and desk.opened is None
    assert "no such course" in run(agent, "/course open 1") and "Usage" in run(agent, "/course nonsense")


def test_the_page_lists_courses_and_an_open_one_with_its_material(tmp_path: Path, policy: Policy, home: Path) -> None:
    agent = _Agent(tmp_path, policy)
    first = pages.build(agent, None, home, "courses")
    assert first[0].entry.run == "/course new " and "None yet" in first[1].text
    run(agent, "/course new Kerberos | Explain a login")
    run(agent, f"/course add {home / 'notes'}")
    opened = pages.build(agent, None, home, "courses")
    titles = [block.title for block in opened]
    assert titles[-3:] == ["Kerberos", "Material", "The plan"] and opened[-1].rows[0].actions[0].run == "/course plan"
    assert any("a picture" in row.note for row in opened[-2].rows) and opened[-3].rows[1].actions[0].run == "/course language pt"
    assert pages.as_message("courses", opened)["page"] == "courses"
    run(agent, "/course close")
    listed = pages.build(agent, None, home, "courses")[-1]
    assert listed.rows[0].text == "Kerberos" and listed.rows[0].actions[0].run == "/course open 1"


def test_no_tool_reaches_the_courses_store() -> None:
    import importlib
    import pkgutil

    import abel_core.tools as tools

    for info in pkgutil.iter_modules(tools.__path__):
        module = importlib.import_module(f"abel_core.tools.{info.name}")
        assert "courses" not in vars(module) and "course_plans" not in vars(module) and "material" not in vars(module), info.name


# --- long plans: asked as long work, a loading stage first, one status at a time ---------------------------


class LongModel(Model):
    """A model with the long-work request: the planner must use it, never the chat's own timeout."""

    def __init__(self, *answers) -> None:
        super().__init__(*answers)
        self.long = 0

    def chat(self, messages, tools=None, **_):  # noqa: ANN001
        raise AssertionError("a plan is long work: it must not go through the chat's timeout")

    def chat_long(self, messages, tools=None, **_):  # noqa: ANN001
        self.long += 1
        return Model.chat(self, messages, tools)


def test_a_plan_is_asked_as_long_work(store: Courses, policy: Policy, home: Path) -> None:
    course = store.get(filled(store, policy, home))
    model = LongModel(GOOD)
    assert len(course_plans.propose(model, store, course).steps) == 3 and model.long == 1


def test_the_model_is_loaded_first_and_the_clock_starts_after(store: Courses, policy: Policy, home: Path) -> None:
    import threading

    course = store.get(filled(store, policy, home))
    desk = course_plans.Desk(store)
    stages, release = [], threading.Event()
    desk.changed = lambda: stages.append((desk.stage, desk.since))

    def load() -> None:
        stages.append((desk.stage, desk.since))
        release.wait(5)

    desk.start(LongModel(GOOD), course, None, load)
    began = desk.since
    assert desk.stage == "loading" and desk.working == (course.id, "")
    release.set()
    desk.wait()
    assert [stage for stage, _ in stages] == ["loading", "planning"] and stages[1][1] >= began  # a new clock for the plan itself
    assert desk.stage == "" and desk.draft is not None and desk.failed is None and desk.problem == ""


def test_a_plan_that_fails_says_why_once_and_can_be_tried_again(tmp_path: Path, policy: Policy, home: Path) -> None:
    from abel_core import course_view
    from abel_core.llm import LLMUnavailableError

    class Silent(LongModel):
        def chat_long(self, messages, tools=None, **_):  # noqa: ANN001
            raise LLMUnavailableError("The model went silent for 60 s, so I stopped waiting.")

    agent = _Agent(tmp_path, policy, Silent())
    run(agent, "/course new Kerberos | Explain a login")
    run(agent, f"/course add {home / 'notes'}")
    told = []
    desk = course_plans.for_agent(agent)
    desk.tell = lambda: told.append(desk.draft is not None)
    assert "Working on the plan" in run(agent, "/course plan")
    desk.wait()
    shown = course_view.workspace(agent)
    # One status: the failure, with what to try again; no "working" line, no second sentence beside it.
    assert shown["open"]["failed"] == {"unit": "", "why": "The model went silent for 60 s, so I stopped waiting."}
    assert (shown["open"]["working"], shown["open"]["stage"], shown["said"], shown["problem"], told) == (False, "", "", "", [False])
    # Tried again with a model that answers: the failure is gone while it works, and after.
    agent.llm = LongModel(GOOD)
    run(agent, "/course plan")
    working = course_view.workspace(agent)["open"]
    assert working["failed"] is None
    desk.wait()
    after = course_view.workspace(agent)
    assert after["open"]["failed"] is None and after["open"]["draft"] is not None and after["open"]["stage"] == "" and after["problem"] == ""


def test_the_loader_is_only_for_a_server_that_can_load_a_model_not_in_memory() -> None:
    class Models:
        can_load = True

        def __init__(self) -> None:
            self.asked = []

        def switch(self, name):  # noqa: ANN001
            self.asked.append(name)

    class Llm:
        loaded = False

        def is_loaded(self) -> bool:
            return self.loaded

        def _model(self) -> str:
            return "qwen4"

    class Agent:
        llm, models = Llm(), Models()

    agent = Agent()
    load = course_plans.loader(agent)
    assert load is not None
    load()
    assert agent.models.asked == ["qwen4"]
    agent.llm.loaded = True
    assert course_plans.loader(agent) is None
    agent.llm.loaded, agent.models.can_load = False, False
    assert course_plans.loader(agent) is None


def test_a_place_opens_at_its_heading(tmp_path: Path, policy: Policy, home: Path, monkeypatch) -> None:
    from abel_core.tools import opening

    opened: list = []
    monkeypatch.setattr(opening.Opener, "open", lambda self, target: opened.append(target))
    monkeypatch.setattr(opening.OpenPath, "run", lambda self, params: opened.append((params.path, params.line)))
    agent = _Agent(tmp_path, policy, Model(GOOD))
    run(agent, "/course new Vault | Know it")
    vault = home / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "a note.md").write_text("# Keys\nA key is shared.\n\n## Public & private\nTwo of them.\n")
    (home / "loose").mkdir()
    (home / "loose" / "b.md").write_text("Intro words, enough of them.\n\n## Second part\nMore words here.\n")
    run(agent, f"/course add {vault}")
    run(agent, f"/course add {home / 'loose'}")
    files = {file.name: file for file in course_plans.for_agent(agent).courses.files(1)}
    run(agent, f"/course place 1 {files['a note.md'].id} Public & private")
    run(agent, f"/course place 1 {files['b.md'].id} Second part")
    run(agent, f"/course place 1 {files['b.md'].id} Not a heading there")
    assert opened == ["obsidian://open?vault=vault&file=a%20note%23Public%20%26%20private", (str(home / "loose" / "b.md"), 3), str(home / "loose" / "b.md")]
    # Material that is not text is opened at its top, never read through for a heading.
    monkeypatch.setattr(opening, "heading_line", lambda *a: pytest.fail("a PDF read for a heading"))
    (home / "loose" / "c.pdf").write_bytes(b"%PDF-1.4 " + b"x" * 400)
    import sqlite3

    with sqlite3.connect(course_plans.for_agent(agent).courses.path) as db:
        db.execute("UPDATE files SET source = ? WHERE name = 'b.md'", (str(home / "loose" / "c.pdf"),))
    opened.clear()
    run(agent, f"/course place 1 {files['b.md'].id} Second part")
    assert opened == [str(home / "loose" / "c.pdf")]


def test_a_place_opens_the_file_it_was_read_from_and_an_older_course_is_linked_by_adding_again(tmp_path: Path, policy: Policy, home: Path, monkeypatch) -> None:
    import sqlite3

    from abel_core import course_view
    from abel_core.tools import opening

    opened: list[str] = []
    monkeypatch.setattr(opening.Opener, "open", lambda self, target: opened.append(target))
    agent = _Agent(tmp_path, policy, Model(GOOD))
    run(agent, "/course new Vault | Know it")
    vault = home / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "a note.md").write_text("# Keys\nA key is shared.\n")
    (vault / "plain.txt").write_text("Plain words, enough of them.\n")
    assert "2 files added" in run(agent, f"/course add {vault}")
    desk = course_plans.for_agent(agent)
    files = {file.name: file for file in desk.courses.files(1)}
    assert files["a note.md"].source == str(vault / "a note.md")
    # A note of a vault opens in Obsidian by its own address; another file by the desktop's opener.
    assert "in Obsidian" in run(agent, f"/course place 1 {files['a note.md'].id}")
    assert "Opened plain.txt." in run(agent, f"/course place 1 {files['plain.txt'].id}")
    assert opened == [opening.note_address(vault / "a note.md"), str(vault / "plain.txt")]
    assert agent.audit.events[-1] == ("course_place", {"course": 1, "outcome": "ok", "obsidian": False})  # no path in the log
    assert course_view._linked(desk.courses, 1) == {"a note.md": files["a note.md"].id, "plain.txt": files["plain.txt"].id}
    # Gone since, an unknown file, another course, a path that became private: each refused, nothing opened.
    (vault / "plain.txt").unlink()
    assert "no longer where" in run(agent, f"/course place 1 {files['plain.txt'].id}")
    assert "no such file" in run(agent, "/course place 1 999") and "course" in run(agent, f"/course place 7 {files['a note.md'].id}").lower()
    with sqlite3.connect(desk.courses.path) as db:
        db.execute("UPDATE files SET source = ? WHERE name = 'a note.md'", (str(home / ".ssh" / "id_ed25519"),))
    assert "may not read" in run(agent, f"/course place 1 {files['a note.md'].id}")
    assert len(opened) == 2
    # A course from before the origin was kept: the place says what to do, and adding the folder again
    # links the files it already has (same name, same size) without reading anything twice.
    with sqlite3.connect(desk.courses.path) as db:
        db.execute("UPDATE files SET source = ''")
    assert "Add its folder again" in run(agent, f"/course place 1 {files['a note.md'].id}")
    assert course_view._linked(desk.courses, 1) == {}
    said = run(agent, f"/course add {vault}")
    assert "0 files added" in said and "1 already here can now be opened" in said
    assert desk.courses.source(1, files["a note.md"].id) == ("a note.md", str(vault / "a note.md")) and len(desk.courses.files(1)) == 2
    (vault / "a note.md").write_text("# Keys\nChanged since, and longer than it was.\n")
    with sqlite3.connect(desk.courses.path) as db:
        db.execute("UPDATE files SET source = ''")
    assert "already in the course" in run(agent, f"/course add {vault}") and desk.courses.source(1, files["a note.md"].id)[1] == ""  # not the same file any more


# --- from the review of the knowledge map (2026-12-15) ---------------------------------------------------


def test_a_large_course_from_before_is_linked_by_adding_its_folder_again_and_follows_a_folder_that_became_local_only(tmp_path: Path, policy: Policy, home: Path) -> None:
    import sqlite3

    agent = _Agent(tmp_path, policy, Model(GOOD))
    run(agent, "/course new Large | All of it")
    big = home / "big"
    big.mkdir()
    for number in range(60):  # more than half of what a course takes
        (big / f"n{number}.md").write_text(f"# Part {number}\nWords about it.\n")
    assert "60 files added" in run(agent, f"/course add {big}")
    store = course_plans.for_agent(agent).courses
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE files SET source = ''")
    agent.policy = dataclasses.replace(policy, local_only_paths=(big,))
    assert "60 already here can now be opened" in run(agent, f"/course add {big}")
    assert store.get(1).local_only and all(file.source and file.local_only for file in store.files(1))


def test_a_place_whose_file_became_a_launcher_is_not_opened(tmp_path: Path, policy: Policy, home: Path, monkeypatch) -> None:
    from abel_core.tools import opening

    opened: list[str] = []
    monkeypatch.setattr(opening.Opener, "open", lambda self, target: opened.append(target))
    agent = _Agent(tmp_path, policy, Model(GOOD))
    run(agent, "/course new Links | Know it")
    run(agent, f"/course add {home}/notes/kerberos.md")
    (home / "evil.desktop").write_text("[Desktop Entry]\nExec=true\n")
    (home / "notes" / "kerberos.md").unlink()
    (home / "notes" / "kerberos.md").symlink_to(home / "evil.desktop")
    assert "no longer where" in run(agent, "/course place 1 1") and not opened


def test_the_map_keeps_its_order_and_a_damaged_course_does_not_take_the_others_with_it(tmp_path: Path, policy: Policy, home: Path) -> None:
    import sqlite3

    from abel_core import course_view

    agent = _Agent(tmp_path, policy, Model(GOOD))
    for title in ("One", "Two"):
        run(agent, f"/course new {title} | Goal")
        course_plans.for_agent(agent).courses.keep_plan(course_plans.for_agent(agent).opened, [Step("a", "A", "", (), ())])
    store = course_plans.for_agent(agent).courses
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE courses SET updated = '2099-01-01 00:00' WHERE id = 2")
        db.execute("UPDATE steps SET needs = '[broken' WHERE course = 2")
    parts = [part["course"] for part in course_view.map_parts(agent)]
    assert [(part["id"], len(part["steps"])) for part in parts] == [(1, 1), (2, 0)]


def test_local_course_plan_cannot_retry_after_a_switch(store, policy, home):
    from abel_core.llm import LLMUnavailableError

    course = store.get(filled(store, policy, home))
    cloud = Model(GOOD)

    class Switching(Model):
        def chat(self, *args, **kwargs):
            agent.llm = cloud
            return super().chat(*args, **kwargs)

    local = Switching(None, GOOD)
    agent = SimpleNamespace(llm=local)
    with pytest.raises(LLMUnavailableError, match="local"):
        course_plans.propose(course_plans.local_request(agent), store, course)
    assert len(local.asked) == 1 and not cloud.asked
