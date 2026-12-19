from dataclasses import replace
import sqlite3

import pytest

from abel_core.handoff import brief
from abel_core.desk_store import DeskError, DeskStore
from abel_core.objectives import MAX_OBJECTIVES, MAX_WANTS, Objective, Objectives, check, is_leaf, waits_for


@pytest.fixture
def store(tmp_path):
    return DeskStore(tmp_path / "state" / "desk.db")


@pytest.fixture
def project(store):
    return store.add_project("/tmp/lab").id


@pytest.fixture
def plans(store):
    return Objectives(store)


def one(key, needs=(), **more):
    return Objective(key=key, title=more.pop("title", f"Do {key or 'it'}"), goal=more.pop("goal", "That it works"), done_when=more.pop("done_when", ("It runs",)), needs=tuple(needs), **more)


def refused(code, work, *args, **kwargs):
    with pytest.raises(DeskError) as e:
        work(*args, **kwargs)
    assert e.value.code == code
    return str(e.value)


def by_key(plan, key):
    return next(o for o in plan.objectives if o.key == key)


def test_a_project_without_a_plan_has_an_empty_one(plans, project):
    plan = plans.get(project)
    assert (plan.goal, plan.revision, plan.objectives, plan.stamp) == ("", 0, (), 0)
    refused("not_found", plans.get, 999)


def test_ids_are_never_used_again(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2", ("O1",))])
    plan = plans.drop(project, plan.revision, "O2")
    plan = plans.save(project, plan.revision, one(""))
    assert [o.key for o in plan.objectives] == ["O1", "O3"]
    plan = plans.clear(project, plan.revision)
    assert plans.accept(project, plan.revision, "g", [one("O1")]).objectives[0].key == "O4"


def test_accepted_ids_are_new_and_their_links_follow(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2", ("O1",))])
    plan = plans.clear(project, plan.revision)
    plan = plans.accept(project, plan.revision, "g", [one("O7"), one("O9", ("O7",), parent="")])
    assert [(o.key, o.needs) for o in plan.objectives] == [("O3", ()), ("O4", ("O3",))]
    refused("bad_plan", plans.accept, project, plan.revision, "g", [one("O1")])  # a plan that has objectives is changed by hand


@pytest.mark.parametrize("bad", [
    [one("O1", ("O2",)), one("O2", ("O1",))],                                  # a circle
    [one("O1", ("O9",))],                                                      # unknown
    [one("O1"), one("O2", parent="O1"), one("O3", parent="O2")],               # a third level
    [one("O1", ("O3",)), one("O2", parent="O1"), one("O3", ("O2",))],          # a circle through a part
    [one("O1"), one("O2", ("O1",), parent="O1")],                              # a part that needs its whole
    [one("O1"), one("O2", parent="O1"), one("O1", ("O2",))],                   # the same id twice
    [one("O1", ("O1",))],                                                      # itself
    [one("O1", parent="O9")],                                                  # an unknown parent
    [one("O1", title="")], [one("O1", goal=" ")], [one("O1", done_when=())],    # empty
    [one("O1", title="two\nlines")], [one("O1", done_when=("a\tb",))], [one("O1", title="x" * 81)],
    [one("O1", goal="x" * 1001)], [one("O1", done_when=tuple("abcdefg"))], [one("O1", done_when=("x" * 201,))],
    [one("O1", kind="dance")], [one("O1", agent="a\nb")], [one("o1")],
    [one(f"O{n}") for n in range(1, MAX_OBJECTIVES + 2)], [],
])
def test_a_plan_that_cannot_be_worked_is_refused(bad):
    refused("bad_plan", check, bad)


def test_a_plan_that_can_be_worked_passes():
    check([one("O1", goal="Two\nlines are fine here"), one("O2", parent="O1"), one("O3", ("O1",)), one("O4", ("O2",), parent="O1", kind="review", agent="claude")])
    check([one(f"O{n}") for n in range(1, MAX_OBJECTIVES + 1)])


def test_an_edit_on_an_old_plan_is_refused(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1")])
    message = refused("old_plan", plans.save, project, plan.revision - 1, one("O1", title="Another"))
    assert "changed meanwhile" in message
    for work, args in ((plans.goal, ("x",)), (plans.drop, ("O1",)), (plans.clear, ()), (plans.claim, ("O1",))):
        refused("old_plan", work, project, plan.revision - 1, *args)
    assert plans.get(project) == plan


def test_a_status_raises_the_stamp_and_not_the_revision(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1")])
    after = plans.status(project, "O1", "blocked", "waiting for the cable")
    assert after.revision == plan.revision and after.stamp > plan.stamp
    edited = plans.goal(project, after.revision, "another goal")
    assert edited.revision == plan.revision + 1 and edited.stamp > after.stamp and edited.goal == "another goal"


TABLE = {
    "pending": {"in-progress", "blocked", "cancelled"},
    "in-progress": {"done", "blocked", "cancelled", "pending"},
    "blocked": {"pending", "cancelled"},
    "done": {"pending"},
    "cancelled": {"pending"},
}
WAYS = {"pending": [], "in-progress": ["in-progress"], "blocked": ["blocked"], "done": ["in-progress", "done"], "cancelled": ["cancelled"]}


@pytest.mark.parametrize("start", list(TABLE))
@pytest.mark.parametrize("to", list(TABLE))
def test_only_the_steps_of_the_table(plans, project, start, to):
    plans.accept(project, 0, "g", [one("O1")])
    for step in WAYS[start]:
        plans.status(project, "O1", step, "why" if step in ("blocked", "cancelled") else "")
    assert by_key(plans.get(project), "O1").status == start
    note = "why" if to in ("blocked", "cancelled") else ""
    if to in TABLE[start]:
        assert by_key(plans.status(project, "O1", to, note), "O1").status == to
    else:
        refused("bad_status", plans.status, project, "O1", to, note)


def test_blocked_and_cancelled_say_why(plans, project):
    plans.accept(project, 0, "g", [one("O1")])
    refused("bad_status", plans.status, project, "O1", "blocked")
    refused("bad_status", plans.status, project, "O1", "cancelled", "  ")
    refused("bad_text", plans.status, project, "O1", "blocked", "x" * 301)
    refused("bad_status", plans.status, project, "O1", "finished")
    refused("not_found", plans.status, project, "O9", "blocked", "why")
    assert by_key(plans.status(project, "O1", "blocked", "no cable"), "O1").note == "no cable"
    assert by_key(plans.status(project, "O1", "pending"), "O1").note == ""


def test_one_with_parts_follows_them(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2", parent="O1"), one("O3", parent="O1")])
    assert not is_leaf(plan, "O1") and is_leaf(plan, "O2") and by_key(plan, "O1").status == "pending"
    refused("bad_status", plans.status, project, "O1", "in-progress")
    assert by_key(plans.status(project, "O2", "in-progress"), "O1").status == "in-progress"
    plans.status(project, "O2", "done")
    assert by_key(plans.status(project, "O3", "cancelled", "not needed"), "O1").status == "done"
    plans.status(project, "O2", "pending")
    plans.status(project, "O2", "cancelled", "no")
    assert by_key(plans.get(project), "O1").status == "cancelled"
    assert plans.stamps()[project][2:] == (0, 0)


def test_waits_for_what_it_needs_and_what_its_whole_needs(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2", parent="O3"), one("O3", ("O1",)), one("O4", ("O3",))])
    assert [o.key for o in waits_for(plan, "O2")] == ["O1"]
    assert [o.key for o in waits_for(plan, "O4")] == ["O3"]
    plans.status(project, "O1", "in-progress")
    plan = plans.status(project, "O1", "done")
    assert waits_for(plan, "O2") == [] and [o.key for o in waits_for(plan, "O4")] == ["O3"]


def test_two_claims_one_wins(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2", parent="O1")])
    claimed = plans.claim(project, plan.revision, "O2", "t7")
    assert (by_key(claimed, "O2").status, by_key(claimed, "O2").terminal, by_key(claimed, "O2").handed) == ("in-progress", "t7", plan.revision)
    refused("not_ready", plans.claim, project, plan.revision, "O2", "t8")
    refused("not_ready", plans.claim, project, plan.revision, "O1", "t8")  # one with parts is not handed over
    assert by_key(plans.get(project), "O2").terminal == "t7"


def test_taken_back_it_is_free_again(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1")])
    plans.claim(project, plan.revision, "O1")
    plans.tie(project, "O1", "t7", "abel/lab-o1", claim_id=plans.get(project).stamp)
    assert (by_key(plans.get(project), "O1").branch) == "abel/lab-o1"
    back = by_key(plans.status(project, "O1", "pending"), "O1")
    assert (back.status, back.terminal, back.branch, back.handed) == ("pending", "", "", 0)
    plans.claim(project, plan.revision, "O1", "t7")
    plans.release(project, "O1", "t7", claim_id=plans.get(project).stamp)
    back = by_key(plans.get(project), "O1")
    assert (back.status, back.terminal, back.branch, back.handed) == ("pending", "", "", 0)


def test_an_edit_marks_only_its_own_objective(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2")])
    plans.claim(project, plan.revision, "O1", "t7")
    plan = plans.claim(project, plan.revision, "O2", "t8")
    plan = plans.save(project, plan.revision, one("O1", goal="More of it", status="done", terminal="t9", branch="x", handed=99))
    first, second = by_key(plan, "O1"), by_key(plan, "O2")
    assert first.changed > first.handed and second.changed <= second.handed
    assert (first.status, first.terminal, first.branch, first.handed) == ("in-progress", "t7", "", 1)  # kept as they were
    refused("not_found", plans.save, project, plan.revision, one("O9"))


def test_a_dropped_one_is_needed_by_nobody(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2", ("O1",)), one("O3", ("O1", "O2"))])
    plan = plans.drop(project, plan.revision, "O1")
    assert [(o.key, o.needs) for o in plan.objectives] == [("O2", ()), ("O3", ("O2",))]
    plan = plans.claim(project, plan.revision, "O2", "t1")
    refused("bad_plan", plans.drop, project, plan.revision, "O2")
    refused("bad_plan", plans.clear, project, plan.revision)


def test_stamps_count_the_leaves(plans, project, store):
    other = store.add_project("/tmp/other").id
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2", parent="O1"), one("O3", parent="O1"), one("O4")])
    plans.status(project, "O4", "cancelled", "no")
    plans.status(project, "O2", "in-progress")
    after = plans.status(project, "O2", "done")
    assert plans.stamps() == {project: (after.id, after.stamp, 1, 2), other: (plans.get(other).id, 0, 0, 0)}
    assert plan.stamp < after.stamp


def test_a_forgotten_project_takes_its_plan(store, plans, project):
    plans.accept(project, 0, "g", [one("O1")])
    store.forget_project(project)
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT count(*) FROM plans").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM objectives").fetchone()[0] == 0


def test_a_file_of_an_older_version_gets_the_tables(tmp_path):
    path = tmp_path / "desk.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, folder TEXT NOT NULL UNIQUE)")
        db.execute("INSERT INTO projects (name, folder) VALUES ('old', '/tmp/old')")
    store = DeskStore(path)
    assert [p.name for p in store.projects()] == ["old"]
    plans = Objectives(store)
    assert plans.accept(1, 0, "g", [one("O1")]).objectives[0].key == "O1"


def test_an_added_one_comes_last_after_a_drop(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1"), one("O2"), one("O3")])
    plan = plans.drop(project, plan.revision, "O2")
    places = lambda: plans.store._do(lambda db: dict(db.execute("SELECT key, place FROM objectives WHERE project = ?", (project,)).fetchall()))  # noqa: E731
    plan = plans.save(project, plan.revision, one(""))
    assert len(set(places().values())) == 3, places()
    plan = plans.save(project, plan.revision, replace(by_key(plan, "O3"), title="Changed"))
    assert [o.key for o in plan.objectives] == ["O1", "O3", "O4"] and places()["O3"] == 2, "an edit keeps its place"


def test_what_the_owner_wants_is_kept_with_the_goal(plans, project):
    plan = plans.goal(project, 0, "See who talked", "Only Python.\nNo cloud.")
    assert (plan.goal, plan.wants) == ("See who talked", "Only Python.\nNo cloud.")
    assert plans.get(project).wants == "Only Python.\nNo cloud."
    assert plans.accept(project, plan.revision, "g", [one("O1")]).wants == "Only Python.\nNo cloud.", "accepting keeps it"
    assert plans.clear(project, plans.get(project).revision).wants == ""
    assert plans.accept(project, plans.get(project).revision, "g", [one("O1")], "Tabs, not spaces.").wants == "Tabs, not spaces."
    refused("bad_text", plans.goal, project, 0, "g", "a\x07bell")
    refused("bad_text", plans.goal, project, 0, "g", "x" * (MAX_WANTS + 1))


def test_instructions_reach_the_brief_in_full(plans, project):
    pasted = "A\tB\r\n" * 999 + "café"
    expected = "A B\n" * 999 + "café"
    assert len(expected) == MAX_WANTS
    plans.accept(project, 0, "g", [one("O1")], pasted)
    stored = plans.get(project)
    assert stored.wants == expected
    assert expected in brief(stored, "O1")
    with pytest.raises(DeskError, match="limit of 4000"):
        plans.goal(project, stored.revision, "g", expected + "x")
    with pytest.raises(DeskError, match=r"Invalid character U\+0007"):
        plans.goal(project, stored.revision, "g", "a\x07bell")
    assert plans.get(project) == stored


def test_an_older_file_gets_a_place_for_what_the_owner_wants(tmp_path):
    path = tmp_path / "desk.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE plans (project INTEGER PRIMARY KEY, goal TEXT NOT NULL, revision INTEGER NOT NULL, next INTEGER NOT NULL, stamp INTEGER NOT NULL)")
    store = DeskStore(path)
    project = store.add_project(str(tmp_path)).id
    assert Objectives(store).goal(project, 0, "g", "w").wants == "w"


def test_old_claim_cannot_take_or_release_replacement(plans, project):
    plan = plans.accept(project, 0, "g", [one("O1")])
    old = plans.claim(project, plan.revision, "O1")
    plans.status(project, "O1", "pending")
    new = plans.claim(project, plan.revision, "O1")
    with pytest.raises(DeskError):
        plans.tie(project, "O1", "t1", "", claim_id=old.stamp)
    plans.release(project, "O1", claim_id=old.stamp)
    plans.tie(project, "O1", "t2", "", claim_id=new.stamp)
    plans.release(project, "O1", "t2", claim_id=old.stamp)
    assert by_key(plans.get(project), "O1").terminal == "t2"
