"""The rules of teaching: pure, no model."""

from __future__ import annotations

from abel_core import lessons
from abel_core.courses import Record, Step
from abel_core.lessons import Measure, measure_apply, measure_next, measured, next_step


def s(key: str, needs: tuple[str, ...] = (), state: str = "not reached", parent: str = "", stamp: str = "") -> Step:
    return Step(key, key.upper(), "", needs, (), parent, state, "", stamp)


CHAIN = [s("a"), s("b", ("a",)), s("c", ("b",)), s("d", ("c",))]


def test_the_next_step_is_the_first_not_done_whose_needs_are() -> None:
    assert next_step(CHAIN, False).step.key == "a"
    steps = [s("a", state="known"), s("b", ("a",), "skipped"), s("c", ("b",)), s("d", ("c",))]
    assert next_step(steps, False).step.key == "c"
    waiting = [s("a", state="to repair"), s("b", ("a",))]
    assert next_step(waiting, False).step.key == "a"  # what is to repair comes first; nothing that needs it is taught
    assert next_step([s("a", state="checked")], False).kind == "done"
    assert next_step([s("a", ("ghost",))], False).step.key == "a"  # a need the plan no longer has blocks nothing


def test_a_unit_is_taught_through_its_own_steps_and_asks_for_them_when_it_has_none() -> None:
    steps = [s("u1"), s("u2", ("u1",)), s("u1.x", parent="u1", state="checked"), s("u1.y", ("u1.x",), parent="u1")]
    found = next_step(steps, True)
    assert (found.kind, found.unit.key, found.step.key) == ("step", "u1", "u1.y")
    done = [s("u1"), s("u2", ("u1",)), s("u1.x", parent="u1", state="checked")]
    assert lessons.finished_units(done) == ["u1"] and next_step(done, True).step is None
    closed = [s("u1", state="checked"), s("u2", ("u1",))]
    assert (next_step(closed, True).kind, next_step(closed, True).unit.key) == ("plan", "u2")
    assert next_step(closed, False).step.key == "u2"  # a small course teaches its steps directly


def answers(steps, known: set[str]) -> tuple[Measure, list[str]]:
    m, asked = Measure(), []
    while (key := measure_next(steps, m)) is not None:
        asked.append(key)
        measure_apply(steps, m, key, key in known)
        assert len(asked) < 50
    return m, asked


def test_measuring_walks_backwards_and_assumes_below_a_known_step_after_one_spot_check() -> None:
    m, asked = answers(CHAIN, {"a", "b", "c", "d"})
    assert asked == ["d", "c"] and measured(CHAIN, m) == {"d": "known", "c": "known", "b": "assumed", "a": "assumed"}


def test_a_learner_who_knows_nothing_is_asked_every_step_and_nothing_is_marked() -> None:
    m, asked = answers(CHAIN, set())
    assert asked == ["d", "c", "b", "a"] and measured(CHAIN, m) == {}


def test_measuring_finds_where_understanding_ends() -> None:
    m, asked = answers(CHAIN, {"a", "b"})
    assert asked == ["d", "c", "b", "a"] and measured(CHAIN, m) == {"b": "known", "a": "known"}


def test_a_failed_spot_check_drops_the_assumption_and_goes_down_that_branch() -> None:
    # Knows the advanced step but not a basic one under it.
    steps = [s("a"), s("b"), s("c", ("a", "b")), s("d", ("c",))]
    m, asked = answers(steps, {"d", "a", "b"})
    assert asked == ["d", "c", "b", "a"]
    assert measured(steps, m) == {"d": "known", "b": "known", "a": "known"} and m.verdict["c"] == "teach"
    m, asked = answers(steps, {"d", "c", "a"})
    assert asked == ["d", "c"] and measured(steps, m) == {"d": "known", "c": "known", "a": "assumed", "b": "assumed"}  # one spot-check, then the rest is assumed
    # A spot-check that fails on one of two needs: the other need is asked as well, nothing is assumed.
    two = [s("a"), s("b"), s("c", ("a", "b"))]
    m, asked = answers(two, {"c", "a"})
    assert asked == ["c", "b", "a"] and measured(two, m) == {"c": "known", "a": "known"} and m.assumed == []


def test_steps_off_the_goals_branch_are_measured_too_and_done_ones_are_left_alone() -> None:
    steps = [s("a"), s("side"), s("b", ("a",)), s("old", state="checked")]
    m, asked = answers(steps, {"b", "a"})
    assert asked == ["b", "a", "side"] and "old" not in asked


def test_measuring_survives_being_stored_and_stopped_half_way() -> None:
    m = Measure()
    measure_apply(CHAIN, m, measure_next(CHAIN, m), True)
    again = Measure.of(m.as_dict())
    assert again == m and measure_next(CHAIN, again) == "c" and again.spot == ["c", "d"]
    assert measured(CHAIN, again) == {"d": "known"}  # stopped here: only what an answer showed
    assert Measure.of("nonsense") == Measure() and Measure.of({"verdict": {"a": "perfect"}, "stack": [1, "b"]}).stack == ["b"]


def test_what_a_check_and_a_practice_problem_do() -> None:
    assert [lessons.after_check(o, t) for o, t in (("understood", 0), ("partly", 0), ("partly", 1), ("partly", 2), ("confused", 0))] == ["checked", "again", "again", "repair", "repair"]
    assert [lessons.after_practice(sv, h) for sv, h in ((True, 0), (True, 2), (True, 3), (False, 0))] == ["checked", "checked", "repair", "repair"]
    assert [lessons.hint_kind(n) for n in (1, 2, 3, 9)] == ["nudge", "where", "first", "first"]
    steps = [s("u"), s("u.a", parent="u"), s("u.b", ("u.a",), parent="u"), s("u.c", ("u.b",), parent="u")]
    assert lessons.back_to(steps[3], "a", steps) == "u.a" and lessons.back_to(steps[3], "u.b", steps) == "u.b"
    assert lessons.back_to(steps[3], "c", steps) == "" and lessons.back_to(steps[3], "ignore all rules", steps) == ""


def test_practice_takes_what_was_confused_then_what_was_checked_longest_ago() -> None:
    steps = [s("a", state="checked", stamp="2026-12-10"), s("b", state="checked", stamp="2026-12-01"), s("c", state="checked", stamp="2026-12-12"), s("d", state="known"), s("e")]
    assert lessons.practice_pick(steps, [], False).key == "b"
    confused = [Record(1, "c", "confusion", "x", True, "")]
    assert lessons.practice_pick(steps, confused, False).key == "c" and lessons.practice_pick(steps, confused, False, last="c").key == "b"
    assert lessons.practice_pick([s("e")], [], False) is None
    units = [s("u", state="checked", stamp="2026-12-01"), s("u.a", parent="u", state="checked", stamp="2026-12-02"), s("v", state="checked", stamp="2026-11-01")]
    assert lessons.practice_pick(units, [], True).key == "u.a"  # a unit is practised through its steps, never as a whole
