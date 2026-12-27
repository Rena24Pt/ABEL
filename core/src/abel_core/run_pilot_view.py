"""Owner-facing read model. History is evidence of past events only."""

import json
from typing import Literal

from pydantic import Field

from abel_core import run_review
from abel_core.run_inputs import Input, Number, Token
from abel_core.run_jobs import ACTIVE_MS, WAIT_MS, timing
from abel_core.run_pilot_state import Action, Policy
from abel_core.run_state import require


class Reply(Input):
    run: Token
    version: Number
    code: Literal["ok", "already_decided"]
    phase: Token | None = None
    challenge: dict | None = None
    effect: Token | None = None
    receipt: Token | None = None


class Event(Input):
    sequence: Number
    id: Token
    at: Number
    actor: Token
    kind: Token
    operation: Token
    effect: Token | None
    exception: bool


class Evidence(Input):
    job: Number
    role: Token
    actor: Token
    operation: Token
    id: Token
    snapshot: Token
    outcome: Token
    # Static counterexample for the exact template recognized by D.
    # The independent reviewer never executes the candidate.
    example: tuple[int, int, int] | None


class Budget(Input):
    corrections: int
    checks: int
    reviews: int
    active_left_ms: int
    wait_left_ms: int
    deadline: int
    occupied: int
    reserved_units: int
    paid_overage: Literal[0] = 0


class View(Input):
    schema_version: Literal[1] = 1
    project: Number
    run: Token
    version: Number
    cursor: int
    events: tuple[Event, ...] = Field(max_length=32)
    policy: Policy
    stage: Token
    actor: Token | None
    decision: Action | None
    exception: bool
    hold: Token | None
    cancelled: bool
    audit_pending: bool
    revision: Token | None
    snapshot: Token | None
    checks: Token | None
    findings: tuple[tuple[Token, Token], ...] = Field(max_length=16)
    budget: Budget
    history: tuple[Evidence, ...] = Field(max_length=8)
    acceptance: Token | None
    acceptance_current: bool
    evidence_current: bool


class RunPage(Input):
    type: Literal["run_view"] = "run_view"
    request: Number
    view: View


def project(desk, run, after):
    with desk._mutex:
        require(type(after) is int and 0 <= after < 2**53, "cursor")
        pos = desk.position(run)
        state = desk.inspect(run, after)
        require(type(after) is int and 0 <= after <= state["version"], "cursor")
        return desk._do(lambda db: _read(db, desk.clock(), state, pos, after))


def _read(db, now, state, pos, after):
    run = state["id"]
    start = db.execute("""SELECT json_extract(metadata,'$.worker') FROM run_events
        WHERE run=? AND sequence=2 AND kind='decision'""", (run,)).fetchone()
    events = []
    for row in state["events"][:32]:
        require(row["sequence"] == after + len(events) + 1, "cursor")
        audit = json.loads(row["audit"])
        actor = row["actor"]
        if actor == "fixture" and start and start[0]:
            actor = start[0]
        exception = json.loads(row["metadata"]).get("authority", {}).get("exception", False)
        events.append(Event(sequence=row["sequence"], id=row["id"], at=row["at"], actor=actor,
                            kind=row["kind"], operation=audit["operation"], effect=audit["effect_id"],
                            exception=exception or audit["operation"] in ("reject", "changes", "cancel")))
    history, findings = [], {}
    revision = snapshot = result = receipt = None
    intervals = {}
    counts = dict(verify=0, review=0, correct=0)
    for effect, metadata, audit in db.execute("""SELECT cause,metadata,audit FROM run_events
            WHERE run=? ORDER BY sequence""", (run,)):
        data, record = json.loads(metadata), json.loads(audit)
        op = record["operation"]
        if op == "accept":
            receipt = db.execute("SELECT id FROM pilot_finals WHERE run=?", (run,)).fetchone()[0]
        if "manifest" in data:
            snapshot = effect
            row = db.execute("SELECT manifest FROM artifacts WHERE id=? AND fingerprint=?",
                             (effect, data["manifest"])).fetchone()
            revision = json.loads(row[0])["revision"]["tree"] if row else None
            result = None
        if "started_job" in data:
            counts[op] += 1
            intervals[effect] = (data["start"], None)
        if "finished_job" in data:
            intervals[effect] = (intervals[effect][0], data["end"])
            status = data["status"]
            history.append(Evidence(job=data["finished_job"], role=record["role"], actor=data.get("performer", "unknown"),
                                    operation=op, id=data["evidence"]["id"], snapshot=snapshot, outcome=status,
                                    example=(-7, -14, 14) if status == "changes" else None))
            if op == "verify":
                result = status
            findings.update(data["summary"])
    # A cancellation request alone says nothing about quiescence. Only a
    # completed fence can end the clock, with no outstanding linked job.
    closed = None
    if state["phase"] == "cancelled" and all(end is not None for _, end in intervals.values()):
        row = db.execute("""SELECT at FROM run_events WHERE run=? AND
            json_extract(metadata,'$.phase')='cancelled' ORDER BY sequence LIMIT 1""", (run,)).fetchone()
        if row:
            closed = max([row[0], *(end for _, end in intervals.values())])
    used = timing(db, state, closed if closed is not None else now, intervals.values())
    resources = state["reservations"]
    budget = Budget(corrections=counts["correct"], checks=counts["verify"], reviews=counts["review"],
                    active_left_ms=max(0, ACTIVE_MS-used.active), wait_left_ms=max(0, WAIT_MS-used.wait),
                    occupied=sum(r["kind"] == "slot" and r["state"] != "released" for r in resources),
                    reserved_units=sum(r["kind"] == "quota" and r["state"] == "reserved" for r in resources),
                    deadline=state["expires"] if closed is not None else used.deadline)
    decision, stage = pos.get("decision"), pos["stage"]
    kind = pos.get("kind", stage)
    actor = None
    if decision:
        actor = "fixture_owner"
    elif stage in ("thread", "turn"):
        actor = run_review.WORKER.identity
    elif kind in run_review.TARGET:
        actor = run_review.TARGET[kind].identity
    elif stage == "capture":
        actor = "core"
    return View(project=state["project"], run=run, version=state["version"], cursor=after+len(events),
                events=tuple(events), policy=json.loads(state["scope"])["policy"], stage=stage, actor=actor,
                decision=decision, exception=pos.get("exception", False), hold=pos.get("reason"),
                cancelled=bool(state["cancel_requested"]), audit_pending=state["audit_pending"],
                revision=revision, snapshot=snapshot, checks=result, findings=tuple(findings.items()),
                budget=budget, history=tuple(history), acceptance=receipt, acceptance_current=stage == "accepted",
                evidence_current=bool(snapshot) and stage in ("verify", "review", "correct", "accepted",
                                                            "awaiting_owner"))
