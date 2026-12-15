"""The rules of teaching, with no model in them: which step comes next, how measuring walks the
plan, what an outcome does. The core holds the course; the model only words the turns and reports
what happened in one typed note (see ``teaching.py``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from abel_core.courses import DONE, Record, Step

MAX_TRIES = 2  # a "partly" is explained another way and checked again this often; the next one counts as a confusion
MAX_HINTS = 3


# --- which step is taught next ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Next:
    """``kind``: step (teach ``step``, inside ``unit`` when the plan has units), plan (the unit
    ``unit`` has no steps of its own yet), done (nothing is left), blocked (what is left waits)."""

    kind: str
    unit: Step | None = None
    step: Step | None = None
    waits: tuple[str, ...] = ()  # for blocked at a chosen step: the titles of the steps it waits for


def _ready(step: Step, by_key: dict[str, Step]) -> bool:
    return all(by_key[need].state in DONE for need in step.needs if need in by_key)


def next_step(steps: list[Step], units: bool) -> Next:
    """The first step that is not behind the owner and whose needed steps all are. ``units``: the
    course's own steps are units, each taught through steps of its own."""
    by_key = {step.key: step for step in steps}
    left = False
    for top in (step for step in steps if not step.parent):
        if top.state in DONE:
            continue
        left = True
        if not _ready(top, by_key):
            continue
        own = [step for step in steps if step.parent == top.key]
        if not own:
            return Next("plan", unit=top) if units else Next("step", step=top)
        for step in own:
            if step.state not in DONE and _ready(step, by_key):
                return Next("step", unit=top, step=step)
        if all(step.state in DONE for step in own):
            return Next("step", unit=top, step=None)  # every step of it is done: the caller closes the unit
    return Next("blocked" if left else "done")


def step_at(steps: list[Step], units: bool, key: str) -> Next:
    """A lesson that starts at the step the owner chose. The same kinds as ``next_step``, and
    ``blocked`` with the steps it still waits for in ``waits`` (their titles), nearest first."""
    by_key = {step.key: step for step in steps}
    step = by_key.get(key)
    if step is None:
        return Next("done")
    top = by_key.get(step.parent) if step.parent else step
    if top is None:
        return Next("done")
    waits = [by_key[need].title for need in top.needs if need in by_key and by_key[need].state not in DONE]
    if step.parent:
        waits += [by_key[need].title for need in step.needs if need in by_key and by_key[need].state not in DONE]
        return Next("blocked", unit=top, step=step, waits=tuple(waits)) if waits else Next("step", unit=top, step=step)
    own = [one for one in steps if one.parent == top.key]
    if waits:
        return Next("blocked", unit=top, waits=tuple(waits))
    if not own:
        return Next("plan", unit=top) if units else Next("step", step=top)
    for one in own:
        if one.state not in DONE and _ready(one, by_key):
            return Next("step", unit=top, step=one)
    return Next("step", unit=top, step=own[0])  # all of it is behind the owner: from its first step again


def can_practise(steps: list[Step], units: bool, key: str) -> Step | None:
    """The step, when it is one that practice may take: checked, and taught itself (not through steps of its own)."""
    have_own = {step.parent for step in steps if step.parent}
    return next((step for step in steps if step.key == key and step.state == "checked" and step.key not in have_own and (step.parent or not units)), None)


def finished_units(steps: list[Step]) -> list[str]:
    """Units that are not marked done although every step of theirs is."""
    out = []
    for top in (step for step in steps if not step.parent and step.state not in DONE):
        own = [step for step in steps if step.parent == top.key]
        if own and all(step.state in DONE for step in own):
            out.append(top.key)
    return out


# --- measuring ---------------------------------------------------------------------------------------------


@dataclass
class Measure:
    """Where the measuring of a plan is. A step is only ever marked by an answer (``verdict``);
    a step nobody asked about can be ``assumed``, below a known step whose spot-check passed."""

    verdict: dict[str, str] = field(default_factory=dict)  # key -> "known" | "teach"
    assumed: list[str] = field(default_factory=list)
    stack: list[str] = field(default_factory=list)  # to be asked next, the last first
    spot: list[str] = field(default_factory=list)  # [the step asked as a spot-check, the known step it stands for]

    def as_dict(self) -> dict[str, Any]:
        return {"verdict": self.verdict, "assumed": self.assumed, "stack": self.stack, "spot": self.spot}

    @classmethod
    def of(cls, raw: Any) -> Measure:
        raw = raw if isinstance(raw, dict) else {}
        verdict = {str(k): str(v) for k, v in (raw.get("verdict") or {}).items() if v in ("known", "teach")} if isinstance(raw.get("verdict"), dict) else {}
        strings = lambda name: [str(item) for item in raw.get(name) or [] if isinstance(item, str)] if isinstance(raw.get(name), list) else []  # noqa: E731
        return cls(verdict, strings("assumed"), strings("stack"), strings("spot")[:2])

    def decided(self, key: str) -> bool:
        return key in self.verdict or key in self.assumed


def _top(steps: list[Step]) -> list[Step]:
    return [step for step in steps if not step.parent]


def _below(key: str, by_key: dict[str, Step]) -> list[str]:
    """Every step ``key`` needs, directly or through another."""
    seen: list[str] = []
    todo = list(by_key[key].needs) if key in by_key else []
    while todo:
        need = todo.pop()
        if need in by_key and need not in seen:
            seen.append(need)
            todo.extend(by_key[need].needs)
    return seen


FOUND = (*DONE, "to teach")  # states that already say whether the step is known: measuring does not ask again


HELD = ("teaching", "to repair")  # a lesson has these in hand: measuring neither asks about them nor changes them


def _to_ask(step: Step, m: Measure) -> bool:
    return not m.decided(step.key) and step.state not in FOUND and step.state not in HELD


def measure_left(steps: list[Step], m: Measure) -> int:
    """How many steps are not decided yet: the most that can still be asked (a passed spot-check
    decides several at once, so it is an upper estimate)."""
    return sum(1 for step in _top(steps) if _to_ask(step, m))


def measure_next(steps: list[Step], m: Measure) -> str | None:
    """The step to ask about now: what a failed step sent us down to first, else the last step of
    the plan nothing is known about (the goal's end, walking backwards). None when all are decided."""
    top = _top(steps)
    by_key = {step.key: step for step in top}
    while m.stack:
        key = m.stack[-1]
        if key in by_key and _to_ask(by_key[key], m):
            return key
        m.stack.pop()
    for step in reversed(top):
        if _to_ask(step, m):
            return step.key
    return None


def measure_apply(steps: list[Step], m: Measure, key: str, well: bool) -> None:
    """What an answer does. Answered well: known, and the steps it needs are assumed after one
    spot-check on the nearest of them. Not well: to be taught, and each step it needs is asked."""
    top = _top(steps)
    by_key = {step.key: step for step in top}
    order = {step.key: at for at, step in enumerate(top)}
    if key not in by_key or key in m.verdict:
        return
    if m.stack and m.stack[-1] == key:
        m.stack.pop()
    spot_for = m.spot[1] if len(m.spot) == 2 and m.spot[0] == key else None
    m.spot = []
    m.verdict[key] = "known" if well else "teach"
    if key in m.assumed:
        m.assumed.remove(key)
    open_needs = sorted((need for need in by_key[key].needs if need in by_key and _to_ask(by_key[need], m)), key=order.get)
    if well and spot_for is not None:
        # The spot-check passed: all that the known step needs is taken as known, unasked.
        for need in _below(spot_for, by_key):
            # Only a step nothing is known about: one that was checked, is being taught or waits
            # for a repair keeps what a lesson found.
            if not m.decided(need) and by_key[need].state == "not reached":
                m.assumed.append(need)
        return
    if well:
        if open_needs:  # one question on the nearest needed step, before the rest is assumed
            m.spot = [open_needs[-1], key]
            m.stack.append(open_needs[-1])
        return
    # Not answered well: down this branch, step by step (the nearest first). After a failed
    # spot-check the known step's other needs are asked too, since nothing may be assumed of them.
    others = [need for need in (by_key[spot_for].needs if spot_for else ()) if need in by_key and need != key and _to_ask(by_key[need], m)]
    for need in sorted(set(others) | set(open_needs), key=order.get):
        if need in m.stack:
            m.stack.remove(need)
        m.stack.append(need)


def measured(steps: list[Step], m: Measure) -> dict[str, str]:
    """The states the measuring gives: known where an answer showed it, assumed below a passed
    spot-check. A step to be taught keeps its state: it was only found out, not changed."""
    keys = {step.key for step in _top(steps)}
    out = {key: "known" for key, verdict in m.verdict.items() if verdict == "known" and key in keys}
    out.update({key: "assumed" for key in m.assumed if key in keys and key not in m.verdict})
    return out


# --- a lesson's check --------------------------------------------------------------------------------------


def after_check(outcome: str, tries: int) -> str:
    """What a judged check does to the step: checked, again (explain the missing part another way
    and check once more), or repair (a confusion: the step waits until it is repaired)."""
    if outcome == "understood":
        return "checked"
    if outcome == "partly" and tries < MAX_TRIES:
        return "again"
    return "repair"


def back_to(step: Step, named: str, steps: list[Step]) -> str:
    """The needed step a confusion points to, if the model named one this step really needs."""
    by_key = {one.key: one for one in steps}
    named = named.strip()
    for need in _below(step.key, by_key):
        if named in (need, need.rsplit(".", 1)[-1]):
            return need
    return ""


# --- practice ----------------------------------------------------------------------------------------------


def practice_pick(steps: list[Step], records: list[Record], units: bool, last: str = "") -> Step | None:
    """What to practise: a checked step, those that had a confusion and those checked longest ago
    first; not the one just practised when there is another."""
    confused = {record.step for record in records if record.kind == "confusion"}
    have_own = {step.parent for step in steps if step.parent}
    found = [step for step in steps if step.state == "checked" and step.key not in have_own and (step.parent or not units)]
    found.sort(key=lambda step: (step.key not in confused, step.stamp))
    others = [step for step in found if step.key != last]
    return (others or found or [None])[0]


def hint_kind(level: int) -> str:
    return {1: "nudge", 2: "where", 3: "first"}.get(level, "first")


def after_practice(solved: bool, hints: int) -> str:
    """Solved with fewer than three hints keeps the step checked (today); else it is to repair."""
    return "checked" if solved and hints < MAX_HINTS else "repair"
