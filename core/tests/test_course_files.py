"""A plan as files: shown while it is written, exported on the owner's word, imported like a proposal."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from abel_core import course_files, course_plans, course_view
from abel_core.courses import Courses, CourseError
from abel_core.permissions import Policy

from test_courses import GOOD, LongModel, _Agent, filled, home, plan, policy, run, store  # noqa: F401  (fixtures and helpers)


# --- the plan as it is written ----------------------------------------------------------------------------


def test_titles_are_read_out_of_an_unfinished_plan_as_they_arrive() -> None:
    seen = []
    watch = course_plans.Watch(lambda titles, chars: seen.append((list(titles), chars)))
    whole = json.dumps({"steps": [{"id": "a", "title": 'Keys and "secrets"', "why": "x", "needs": [], "where": []},
                                  {"id": "b", "title": "Tickets — the TGT", "why": 'the "title": "decoy" is text', "needs": ["a"], "where": []}]})  # fmt: skip
    watch._told = -1e9
    watch.piece(500)  # thinking first: alive, no title yet
    assert seen[-1] == ([], 500)
    cut = whole.index("Tickets") + 4
    for part in (whole[:30], whole[30:cut], whole[cut:]):
        watch._told = -1e9  # as if time had passed
        watch.arguments(part)
    # A title is listed only once it is complete; a quoted "title" inside another text is not one.
    assert [titles for titles, _ in seen[1:]] == [[], ['Keys and "secrets"'], ['Keys and "secrets"', "Tickets — the TGT"]]
    watch.again()
    assert seen[-1][0] == [] and watch.text == ""


def test_what_arrives_is_told_few_times_a_second_and_a_broken_listener_stops_nothing() -> None:
    calls = []
    watch = course_plans.Watch(lambda titles, chars: calls.append(chars))
    for _ in range(200):
        watch.piece(10)
    assert len(calls) <= 2 and watch.chars == 2000

    def broken(titles, chars):  # noqa: ANN001
        raise RuntimeError("the avatar went away")

    course_plans.Watch(broken).piece(1)


def test_the_plan_being_written_is_described_for_the_workspace(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    import threading

    release, sent = threading.Event(), []

    class Slow(LongModel):
        def chat_long(self, messages, tools=None, on_piece=None, on_arguments=None, **_):  # noqa: ANN001
            on_arguments('{"steps": [{"id": "keys", "title": "Keys", ')
            release.wait(5)
            return LongModel.chat_long(self, messages, tools)

    agent = _Agent(tmp_path, policy, Slow(GOOD))
    run(agent, "/course new Kerberos | Explain a login")
    run(agent, f"/course add {home / 'notes'}")
    desk = course_plans.for_agent(agent)
    desk.live = lambda: sent.append(course_view.progress(agent))
    run(agent, "/course plan")
    for _ in range(200):
        if sent:
            break
        threading.Event().wait(0.01)
    now = sent[-1]
    assert (now["type"], now["stage"], now["what"], now["titles"], now["unit_title"]) == ("teach_progress", "planning", "steps", ["Keys"], "")
    assert course_view.workspace(agent)["open"]["progress"]["titles"] == ["Keys"]
    release.set()
    desk.wait()
    assert course_view.progress(agent) is None and course_view.workspace(agent)["open"]["progress"] is None
    assert not any("Keys" in json.dumps(fields) for _, fields in agent.audit.events)  # shown, never logged


# --- export -----------------------------------------------------------------------------------------------


def planned(tmp_path: Path, policy: Policy, home: Path, answer: bool = True):  # noqa: F811, ANN201
    agent = _Agent(tmp_path, policy, LongModel(GOOD), answer)
    run(agent, "/course new Kerberos | Explain a login")
    run(agent, f"/course add {home / 'notes'}")
    run(agent, "/course plan")
    desk = course_plans.for_agent(agent)
    desk.wait()
    run(agent, "/course accept")
    return agent, desk


def test_an_export_asks_first_and_writes_a_readable_file_and_an_exact_one(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent, desk = planned(tmp_path, policy, home)
    out = home / "out"
    out.mkdir()
    said = run(agent, f"/course export {out}")
    request = agent.confirmer.requests[-1]
    assert request.action == "course_export" and ("Into", str(out)) in request.details
    assert "kerberos-plan.md" in said and sorted(p.name for p in out.iterdir()) == ["kerberos-plan.json", "kerberos-plan.md"]
    assert all(oct(p.stat().st_mode & 0o777) == "0o600" for p in out.iterdir())
    exact = json.loads((out / "kerberos-plan.json").read_text())
    assert (exact["format"], exact["version"], exact["course"]["title"]) == ("abel-course-plan", 1, "Kerberos")
    assert [step["id"] for step in exact["plan"]["steps"]] == ["keys", "tickets", "exchanges"] and exact["plan"]["steps"][1]["needs"] == ["keys"]
    text = (out / "kerberos-plan.md").read_text()
    assert "# Plan: Kerberos" in text and "(`tickets`)" in text and "- Where: kerberos.md > " in text
    # A second export never writes over the first.
    run(agent, f"/course export {out}")
    assert len(list(out.iterdir())) == 4 and (out / "kerberos-plan-2.json").exists()
    # What is exported comes back unchanged: the same plan, nothing to accept in it.
    run(agent, f"/course import {out / 'kerberos-plan.json'}")
    diff = course_view.workspace(agent)["open"]["draft"]["diff"]
    assert (diff["added"], diff["removed"], diff["changed"], diff["same"]) == ([], [], [], 3)
    assert ("course_export", {"course": desk.opened, "steps": 3, "local_only": False}) in agent.audit.events


def test_an_export_is_not_written_without_a_yes_nor_into_a_private_place_nor_through_a_link(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent, _ = planned(tmp_path, policy, home, answer=False)
    out = home / "out"
    out.mkdir()
    agent.confirmer.requests.clear()
    assert "Nothing was written" in run(agent, f"/course export {out}") and list(out.iterdir()) == []
    agent.confirmer.answer = True
    asked = len(agent.confirmer.requests)
    assert "private place" in run(agent, f"/course export {home / '.ssh'}")
    assert "not a folder" in run(agent, f"/course export {home / 'nowhere'}")
    (home / "link").symlink_to(out)
    assert "not a folder" in run(agent, f"/course export {home / 'link'}")
    assert len(agent.confirmer.requests) == asked and list(out.iterdir()) == []  # refused before anybody is asked
    # A name that is a link to somewhere else is not written through.
    (out / "kerberos-plan.json").symlink_to(home / ".ssh" / "stolen")
    run(agent, f"/course export {out}")
    assert not (home / ".ssh" / "stolen").exists() and (out / "kerberos-plan-2.json").is_file()


def test_a_course_without_a_plan_has_nothing_to_export(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent = _Agent(tmp_path, policy, LongModel())
    run(agent, "/course new Empty")
    assert "no plan to export" in run(agent, f"/course export {home}")


def test_a_local_only_course_may_be_exported_and_the_card_says_what_the_files_name(tmp_path: Path, home: Path) -> None:  # noqa: F811
    import dataclasses

    private = dataclasses.replace(Policy.default(home=home), local_only_paths=(home / "notes",))
    agent, _ = planned(tmp_path, private, home)
    out = home / "out"
    out.mkdir()
    run(agent, f"/course export {out}")
    mind = dict(agent.confirmer.requests[-1].details).get("Mind", "")
    assert "local-only" in mind and (out / "kerberos-plan.json").exists()
    assert "owner's own notes" in (out / "kerberos-plan.md").read_text()


# --- import -----------------------------------------------------------------------------------------------


def file_of(steps: list[dict], **more) -> dict:  # noqa: ANN003
    return {"format": "abel-course-plan", "version": 1, "plan": {"steps": steps}} | more


def step(key: str, needs: tuple[str, ...] = (), where: tuple[tuple[str, str], ...] = (("kerberos.md", "Keys"),), **more) -> dict:  # noqa: ANN003
    return {"id": key, "title": key.title(), "why": "because", "needs": list(needs), "where": [{"file": f, "heading": h} for f, h in where]} | more


def written(home: Path, content, name: str = "plan.json") -> Path:  # noqa: ANN001, F811
    path = home / name
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return path


def test_an_imported_plan_is_a_proposal_with_what_it_would_change(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent, desk = planned(tmp_path, policy, home)
    courses = desk.courses
    # Something is on record for two steps: one stays, one is removed by the file.
    import sqlite3

    con = sqlite3.connect(courses.path)
    con.execute("UPDATE steps SET state = 'checked' WHERE key IN ('keys', 'exchanges')")
    con.commit()
    con.close()
    edited = file_of([step("keys", title="Who holds which key", why="needed"), step("tickets", ("keys",), (("kerberos.md", "Tickets"),), title="Tickets, and what they hold"),
                      step("realms", ("tickets",), (("deep/more.txt", ""),))], comment="reviewed elsewhere")  # fmt: skip
    said = run(agent, f"/course import {written(home, edited)}")
    assert "passed the checks" in said and "Nothing is kept" in said
    assert [s.key for s in courses.steps(desk.opened)] == ["keys", "tickets", "exchanges"]  # nothing kept yet
    draft = course_view.workspace(agent)["open"]["draft"]
    assert draft["source"] == "import" and "read from a file" in draft["notes"]
    assert (draft["diff"]["added"], draft["diff"]["removed"], draft["diff"]["changed"], draft["diff"]["lost"], draft["diff"]["same"]) == (
        ["Realms"], ["The three exchanges"], ["Tickets, and what they hold"], ["The three exchanges"], 1)  # fmt: skip
    run(agent, "/course accept")
    kept = {s.key: s.state for s in courses.steps(desk.opened)}
    assert kept == {"keys": "checked", "tickets": "not reached", "realms": "not reached"}  # the record of a step that stays is kept
    assert [fields["outcome"] for event, fields in agent.audit.events if event == "course_import"] == ["ok"]
    # Discarding keeps nothing.
    run(agent, f"/course import {written(home, file_of([step('keys')]))}")
    run(agent, "/course discard")
    assert len(courses.steps(desk.opened)) == 3


def test_a_file_may_bring_a_units_own_steps_and_they_stay_inside_the_unit(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent, desk = planned(tmp_path, policy, home)
    inside = step("basics", where=(("kerberos.md", "Basics"),), steps=[step("keys"), step("tickets", ("keys",), (("kerberos.md", "Tickets"),))])
    run(agent, f"/course import {written(home, file_of([inside]))}")
    run(agent, "/course accept")
    assert [s.key for s in desk.courses.steps(desk.opened, None)] == ["basics", "basics.keys", "basics.tickets"]
    assert desk.courses.steps(desk.opened, "basics")[1].needs == ("basics.keys",)
    # A unit's step that points outside the unit names no place of it: refused, naming the unit.
    outside = step("basics", where=(("kerberos.md", "Keys"),), steps=[step("exchanges", where=(("kerberos.md", "Exchanges"),))])
    assert "In the unit 'basics'" in run(agent, f"/course import {written(home, file_of([outside]))}")
    # A unit that stays, and whose steps the file leaves out, keeps them.
    run(agent, f"/course import {written(home, file_of([step('basics', where=(('kerberos.md', 'Basics'),))]))}")
    assert course_view.workspace(agent)["open"]["draft"]["diff"]["removed"] == []


HOSTILE = [
    ("not json", "{not json", "not JSON"),
    ("empty", "", "not JSON"),
    ("a list", "[1, 2]", "not a plan in the form"),
    ("another format", json.dumps(file_of([step("a")]) | {"format": "something-else"}), "format"),
    ("a later version", json.dumps(file_of([step("a")]) | {"version": 2}), "version"),
    ("an extra field", json.dumps(file_of([step("a")]) | {"run": "rm -rf ~"}), "run"),
    ("an extra field in a step", json.dumps(file_of([step("a", command="curl evil")])), "command"),
    ("no steps", json.dumps(file_of([])), "steps"),
    ("too many steps", json.dumps(file_of([step(f"s{n}") for n in range(41)])), "steps"),
    ("a step nested in a step of a unit", json.dumps(file_of([step("a", steps=[step("b", steps=[step("c")])])])), "steps"),
    ("a need that comes later", json.dumps(file_of([step("a", ("b",)), step("b")])), "does not come before"),
    ("a cycle", json.dumps(file_of([step("a", ("b",)), step("b", ("a",))])), "does not come before"),
    ("the same id twice", json.dumps(file_of([step("a"), step("a")])), "Two steps"),
    ("an id that is a path", json.dumps(file_of([step("../../etc/passwd")])), "Two steps|short name|passed"),
    ("an invented file", json.dumps(file_of([step("a", where=(("invented.md", "Nothing"),))])), "does not say where"),
    ("a path out of the material", json.dumps(file_of([step("a", where=(("../../.ssh/notes.md", "private"),))])), "does not say where"),
    ("an absolute path", json.dumps(file_of([step("a", where=(("/etc/passwd", ""),))])), "does not say where"),
    ("a number for a title", json.dumps(file_of([step("a", title=7)])), "title"),
    ("a title of a megabyte", json.dumps(file_of([step("a", title="x" * 500)])), "title"),
    # Refused either way: older Pythons give up on reading it, newer ones read it and it is not a plan.
    ("nested beyond reason", "[" * 100_000 + "]" * 100_000, "not a plan"),
]


@pytest.mark.parametrize(("what", "content", "said"), HOSTILE, ids=[case[0] for case in HOSTILE])
def test_a_hostile_or_malformed_file_changes_nothing(what: str, content: str, said: str, tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent, desk = planned(tmp_path, policy, home)
    before = [(s.key, s.title, s.needs, s.places) for s in desk.courses.steps(desk.opened, None)]
    answer = run(agent, f"/course import {written(home, content)}")
    if what == "an id that is a path":
        # Cleaned to a short name by the same rule as a model's id: it can only ever be a key, never a place.
        assert desk.draft is None or all("/" not in s.key and "." not in s.key for s in desk.draft.steps)
    else:
        assert any(part in answer for part in said.split("|")), answer
        assert desk.draft is None
    assert [(s.key, s.title, s.needs, s.places) for s in desk.courses.steps(desk.opened, None)] == before
    assert len(answer) < 600  # the refusal is a sentence, never the file's content at length


def test_a_plan_file_is_read_through_the_permission_engine_and_within_limits(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent, desk = planned(tmp_path, policy, home)
    good = json.dumps(file_of([step("keys")]))
    (home / ".ssh" / "plan.json").write_text(good)
    assert "private place" in run(agent, f"/course import {home / '.ssh' / 'plan.json'}")
    assert "outside the folders" in run(agent, "/course import /usr/lib/os-release")
    (home / "link.json").symlink_to(home / ".ssh" / "plan.json")
    assert "private place" in run(agent, f"/course import {home / 'link.json'}")
    assert "could not be read" in run(agent, f"/course import {home / 'missing.json'}")
    assert "could not be read" in run(agent, f"/course import {home / 'notes'}")  # a folder
    written(home, "x" * (course_files.MAX_FILE_BYTES + 10), "big.json")
    assert "too large" in run(agent, f"/course import {home / 'big.json'}")
    (home / "binary.json").write_bytes(b"\xff\xfe\x00\x01" * 100)
    assert "not JSON" in run(agent, f"/course import {home / 'binary.json'}")
    os.mkfifo(home / "pipe.json")
    assert "could not be read" in run(agent, f"/course import {home / 'pipe.json'}")  # never waits on a pipe
    assert desk.draft is None
    assert "one place" in run(agent, "/course import a b") and "No course is open" in (run(agent, "/course close") + run(agent, f"/course import {home / 'plan.json'}"))


def test_no_plan_is_imported_while_one_is_being_made(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent, desk = planned(tmp_path, policy, home)
    desk.working = (desk.opened, "")
    assert "being made" in run(agent, f"/course import {written(home, file_of([step('keys')]))}")
    desk.working = None


def test_the_difference_of_a_units_own_plan_touches_only_that_unit() -> None:
    from abel_core.courses import Place, Step

    now = [Step("a", "A", "", (), (Place("f", ""),)), Step("b", "B", "", ("a",), ()), Step("a.x", "X", "", (), (), "a", "checked"), Step("a.y", "Y", "", ("a.x",), (), "a")]
    found = course_files.difference(now, None, {"a": [Step("x", "X", "", (), ()), Step("z", "Z", "", ("x",), ())]})
    assert (found["added"], found["removed"], found["changed"], found["lost"], found["same"]) == (["Z"], ["Y"], [], [], 3)
    # A new plan for the course that drops a unit drops that unit's steps with it, and says what was on record.
    found = course_files.difference(now, [Step("b", "B", "", (), ())], {})
    assert (found["removed"], found["lost"], found["changed"]) == (["A", "X", "Y"], ["X"], ["B"])


# --- short titles, topics, and both levels -----------------------------------------------------------------


def test_a_long_title_is_refused_and_never_cut_and_topics_have_their_own_field(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    from abel_core import courses

    agent, desk = planned(tmp_path, policy, home)
    long = "Wireless networking: standards, channels, antennas, access points, controllers and site surveys"
    answer = run(agent, f"/course import {written(home, file_of([step('keys', title=long)]))}")
    assert f"{len(long)} characters long" in answer and "`covers`" in answer and desk.draft is None
    exact = "x" * courses.MAX_STEP_TITLE
    topics = ", ".join(f"topic number {n}" for n in range(60))
    run(agent, f"/course import {written(home, file_of([step('keys', title=exact, covers=topics)]))}")
    kept = desk.draft.steps[0]
    assert kept.title == exact and len(kept.covers) <= courses.MAX_COVERS and kept.covers.endswith(("topic number 2", "topic number 20", "topic number 21", "topic number 22", "topic number 23", "topic number 24", "topic number 25"))
    assert not kept.covers.endswith(",") and topics.startswith(kept.covers)  # cut between topics, never inside one
    shown = course_view.workspace(agent)["open"]["draft"]
    assert shown["steps"][0]["covers"] == kept.covers and shown["diff"]["changed"] == [exact]
    run(agent, "/course accept")
    assert desk.courses.steps(desk.opened)[0].covers == kept.covers


def test_the_planner_is_told_about_short_titles_and_that_an_exam_is_not_a_lesson() -> None:
    from abel_core import courses

    rules = course_plans.RULES.format(limit=40, title=courses.MAX_STEP_TITLE, places="", language="English")
    assert "at most 70 characters" in rules and "`covers`" in rules and "exam itself" in rules and "how it is scored" in rules
    step_fields = courses.PLAN_TOOL["function"]["parameters"]["properties"]["steps"]["items"]
    assert "covers" in step_fields["required"] and "70" in step_fields["properties"]["title"]["description"]


def test_a_title_too_long_from_the_model_is_asked_for_again_with_the_reason(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    bad = plan(("keys", "K" * 90, (), [("kerberos.md", "Keys")]))
    model = LongModel(bad, GOOD)
    agent = _Agent(tmp_path, policy, model)
    run(agent, "/course new Kerberos | Explain a login")
    run(agent, f"/course add {home / 'notes'}")
    run(agent, "/course plan")
    desk = course_plans.for_agent(agent)
    desk.wait()
    assert desk.draft is not None and desk.draft.asked_again and [s.key for s in desk.draft.steps] == ["keys", "tickets", "exchanges"]
    assert "90 characters long" in model.asked[1][0][2]["content"]


def test_a_store_from_before_topics_is_opened_and_keeps_its_steps(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "courses.db"
    Courses(path).new("Old")
    con = sqlite3.connect(path)
    con.execute("ALTER TABLE steps DROP COLUMN covers")
    con.execute("INSERT INTO steps (course, key, parent, at, title, why, needs, places, state) VALUES (1, 'a', '', 0, 'A', '', '[]', '[]', 'checked')")
    con.commit()
    con.close()
    old = Courses(path).steps(1)
    assert [(s.key, s.state, s.covers) for s in old] == [("a", "checked", "")]


def test_an_export_carries_each_units_own_steps_and_they_come_back(tmp_path: Path, policy: Policy, home: Path) -> None:  # noqa: F811
    agent, desk = planned(tmp_path, policy, home)
    unit = step("basics", where=(("kerberos.md", "Basics"),), covers="keys, tickets", steps=[step("keys"), step("tickets", ("keys",), (("kerberos.md", "Tickets"),))])
    run(agent, f"/course import {written(home, file_of([unit, step('exchanges', ('basics',), (('kerberos.md', 'Exchanges'),))]))}")
    run(agent, "/course accept")
    out = home / "out"
    out.mkdir()
    run(agent, f"/course export {out}")
    exact = json.loads((out / "kerberos-plan.json").read_text())
    first = exact["plan"]["steps"][0]
    assert first["covers"] == "keys, tickets" and [(s["id"], s["needs"]) for s in first["steps"]] == [("keys", []), ("tickets", ["keys"])]
    assert "steps" not in exact["plan"]["steps"][1]
    text = (out / "kerberos-plan.md").read_text()
    assert "### 1.2 Tickets (`tickets`)" in text and "- Covers: keys, tickets" in text
    run(agent, f"/course import {out / 'kerberos-plan.json'}")
    diff = course_view.workspace(agent)["open"]["draft"]["diff"]
    assert (diff["added"], diff["removed"], diff["changed"], diff["same"]) == ([], [], [], 4)
