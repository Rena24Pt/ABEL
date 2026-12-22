"""One event-driven synthetic desk. No discovery, CLI, credentials or application wiring."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from uuid import uuid4

from abel_core import agents, run_resources
from abel_core.desk_store import DeskError
from abel_core.run_evidence import (Assignment, Cutover, Delivery, End, Frame, Item, MANUAL, Opaque,
                                    Permission, Start, Structured, Usage, check, parse)
from abel_core.run_inputs import Input, Observation, Question, Ticket
from abel_core.run_state import BLOCKED, Transition, digest, one, require
from abel_core.runs import Runs


class Evidence(Input):
    state: Literal["request_accepted", "process_started", "process_exited",
                   "execution_observed", "permission_required", "permission_declined",
                   "turn_ended", "interrupted", "retry", "usage", "unknown", "duplicate"]
    manual: str | None = None


def request_id(ticket: Ticket) -> str:
    return "req_" + ticket.effect


class AdapterTransition(Transition):
    scope_type = Assignment

    def __init__(self, db, epoch, now, limits, routes, cutover):
        super().__init__(db, epoch, now, limits)
        self.routes = routes
        self.cutover = cutover

    def route(self, feature, *, admission=False):
        adapter = self.routes.get(self.scope.role)
        check(adapter and adapter.profile == self.scope.profile, "profile_changed")
        adapter.require(feature)
        if isinstance(adapter, Structured):
            check(self.now < adapter.valid_until, "account_expired")
            if admission:
                check(adapter.included_only and adapter.quota is not None and self.now < adapter.reset,
                      "quota_unknown")
        return adapter

    def admission(self, *, reserve):
        self.cutover.check(self.now)
        check(self.scope.boundary == self.cutover.boundary and not self.db.execute("""
            SELECT 1 FROM runs WHERE attempt>0 AND json_extract(scope,'$.boundary')!=?""",
            (self.scope.boundary,)).fetchone(), "cutover_changed")
        check(not self.clock_reset, "clock")
        mode = self.scope.transport
        adapter = self.route("start", admission=True)
        if mode == "structured":
            self.route("submit")
            # One synthetic unit per attempt, including all internal retries.
            p = adapter.profile
            bucket = digest([p.provider, p.account])
            used = self.db.execute("""SELECT count(*) FROM run_reservations
                WHERE kind='quota' AND resource=? AND state!='released' AND day>?""",
                (bucket, self.now)).fetchone()[0]
            check(used + int(reserve) <= adapter.quota, "quota_exhausted")
            if reserve:
                self.db.execute("""INSERT INTO run_reservations(run,attempt,kind,resource,state,day)
                    VALUES(?,?,'quota',?,'reserved',?)""", (*self.key, bucket, adapter.reset))
            else:
                check(self.db.execute("""SELECT 1 FROM run_reservations WHERE run=? AND attempt=?
                    AND kind='quota' AND resource=? AND state='reserved' AND day=?""",
                    (*self.key, bucket, adapter.reset)).fetchone(), "quota_changed")
        if self.scope.resume:
            self.previous()

    def previous(self):
        self.route("resume")
        row = one(self.db, """SELECT r.id,r.scope,r.project,r.phase,a.thread,a.turn,a.ended,e.receipt
            FROM run_effects e JOIN runs r ON r.id=e.run JOIN run_attempts a
            ON a.run=e.run AND a.ordinal=e.attempt WHERE e.id=? AND e.operation='turn'
            AND e.state='received' AND a.ordinal=r.attempt""", self.scope.resume)
        previous = Assignment.model_validate_json(row["scope"])
        check(row["project"] == self.r["project"] and row["phase"] == "collecting"
              and row["ended"] is not None and row["thread"] and row["turn"]
              and Delivery.model_validate_json(row["receipt"]).identity == row["turn"]
              and previous.model_copy(update={"resume": self.scope.resume}) == self.scope, "unproven_thread")
        # A stale parent cannot fork an already continued conversation.
        check(not self.db.execute("""SELECT 1 FROM runs WHERE id!=? AND attempt>0
            AND json_extract(scope,'$.resume')=?""", (self.run, self.scope.resume)).fetchone(),
              "thread_in_use")
        return row["thread"]

    def decide(self, intent):
        before = self.r["attempt"]
        result = super().decide(intent)
        if self.r["attempt"] > before:
            self.admission(reserve=True)
        return result

    def queue(self, operation, binding=None):
        if operation == "thread" and self.scope.resume:
            binding = {"resume": self.previous()}
        if operation == "stop":
            # A local close is the most headless and terminal clients can request.
            remote = self.scope.profile.mode == "app" and self.attempt()["turn"]
            binding = {"target": "turn" if remote else "local", "profile": self.scope.profile.model_dump()}
        super().queue(operation, binding)

    def finish(self):
        # A truncated reviewer stream permits a fresh review after cleanup.
        # It cannot certify remote cancellation.
        if (self.r["cancel_requested"] and self.r["attempt"] and self.r["hold"] != "abandon"
                and self.attempt()["outcome"] == "incomplete"):
            return
        super().finish()

    def sending(self, effect):
        ticket = super().sending(effect)
        if ticket and ticket.operation == "stop":
            if json.loads(ticket.binding)["target"] == "turn":
                self.route("interrupt")
        elif ticket:
            self.admission(reserve=False)
            if ticket.operation == "reply":
                self.route("reply")
        return ticket

    def block(self, ticket, reason, reported=None):
        """Keep conflicting evidence private. A blocked stream cannot answer a card."""
        self.hold("gap")
        self.r["challenge"] = None
        self.db.execute("""UPDATE run_effects SET state='withdrawn' WHERE run=? AND attempt=?
                           AND state='pending' AND operation='reply'""", self.key)
        self.event("reconciliation", "observe", ticket.effect, effect=ticket.effect, outcome="held",
                   reason="gap", data={"problem": reason, "reported": reported})
        return Evidence(state="unknown", manual=MANUAL)

    def receipt(self, receipt: Delivery, reconcile):
        t = receipt.ticket
        e = self.match(t, reconcile)
        if reconcile:
            self.route("history")
        require(receipt.request == request_id(t), "wrong_delivery")
        if e["state"] == "received":
            if e["receipt"] != receipt.model_dump_json():
                self.block(t, "conflicting_receipt", receipt.model_dump())
            return
        local = t.operation == "stop" and json.loads(t.binding)["target"] == "local"
        expected = self.scope.profile if self.scope.transport == "structured" and not local else None
        if receipt.reported != expected:
            self.uncertain(t.effect)
            self.block(t, "unverified_route", receipt.model_dump())
            return
        if t.operation in ("thread", "turn"):
            identity = receipt.identity
            require(identity and agents.SESSION.fullmatch(identity), "missing_identity")
            if t.operation == "thread" and self.scope.resume:
                require(identity == self.previous(), "wrong_delivery")
            else:
                column = t.operation
                require(not self.db.execute(f"SELECT 1 FROM run_attempts WHERE {column}=?",
                                            (identity,)).fetchone(), "reused_identity")
        super().receipt(receipt, reconcile)

    def reconnect(self, receipt):
        self.load(receipt.ticket.run)
        self.route("history", admission=True)
        return super().reconnect(receipt)

    def lost(self, ticket, partial):
        e = self.match(ticket, False)
        if e["state"] == "sending":
            self.uncertain(ticket.effect)
            self.disconnect()
            self.hold("submission_uncertain")
        else:
            require(e["state"] == "received" and ticket.operation in ("turn", "launch"))
            a = self.attempt()
            require(not a["outcome"] and a["ended"] is None, "closed")
            reviewer = self.scope.profile.mode == "headless"
            super().observe(Observation(ticket=ticket, target=a["turn"] or a["process"], event=uuid4().hex,
                                        kind="incomplete" if reviewer else "disconnected",
                                        partial=partial if reviewer else ""), False)
        return Evidence(state="unknown", manual=MANUAL)

    def exited(self, ticket, target, code, retire):
        self.match(ticket, False)
        a = self.attempt()
        require(a["ended"] is None, "closed")
        if retire:
            check(a["outcome"] == "completed" and self.r["hold"] == "awaiting_exit"
                  and a["turn"] and self.deliveries_resolved(), "not_quiescent")
        self.event("outcome", "observe", ticket.effect, effect=ticket.effect, outcome="received",
                   data={"exit_code": code, "retired": retire})
        super().observe(Observation(ticket=ticket, target=target, event=uuid4().hex, kind="exit"), False)
        return Evidence(state="process_exited", manual=None if a["outcome"] == "completed" else MANUAL)

    def observe(self, obs, reconcile):
        # Only the trusted supervisor and billing fixture have this entry point.
        # Neither can submit a remote completion or turn a pane into a receipt.
        check(obs.kind in ("exit", "writers_gone", "settle", "disconnected"), "unsupported")
        super().observe(obs, reconcile)

    def frames(self, effect):
        rows = self.db.execute("""SELECT json_extract(metadata,'$.frame') FROM run_events
            WHERE cause=? AND json_type(metadata,'$.frame')='object' ORDER BY sequence""", (effect,))
        return [Frame.model_validate_json(row[0]) for row in rows]

    def unresolved_items(self, previous):
        """A reconnect retires the card, but the item still needs a delivered answer.

        Item IDs are single-use within a turn. A fresh question for the
        same item and operation needs its own reply on its own connection.
        """
        latest = {f.body.item: f for f in previous if isinstance(f.body, Permission)}
        if not latest:
            return set()
        replies = self.db.execute("""SELECT epoch,binding FROM run_effects WHERE run=? AND attempt=?
            AND operation='reply' AND state='received'""", self.key)
        for epoch, binding in replies:
            answer = json.loads(binding)
            question = latest.get(answer["item"])
            if not question:
                continue
            t = question.ticket
            if (epoch == t.epoch and answer["connection"] == t.connection
                    and answer["launch"] == t.launch and answer["thread"] == t.thread
                    and answer["turn"] == question.turn and answer["rpc"] == question.body.rpc
                    and answer["operation"] == question.body.operation):
                del latest[answer["item"]]
        return set(latest)

    @staticmethod
    def item_matches(previous, body):
        items = {f.body.item: f.body for f in previous if isinstance(f.body, Item)}
        if body.kind == "completed":
            return not any(i.kind == "item_started" for i in items.values())
        if not isinstance(body, (Permission, Item)):
            return True
        if body.kind == "item_started":
            return body.item not in items
        if body.kind == "write_declined" and body.operation != "write_fixture":
            return False
        active = items.get(body.item)
        return active and active.kind == "item_started" and active.operation == body.operation

    def stream(self, ticket, frame, *, history=False):
        e = self.match(ticket, history)
        check(ticket.operation == "turn" and e["state"] == "received", "missing_turn")
        a = self.attempt()
        if history:
            self.route("history")
            check((self.r["cancel_requested"] or a["ended"] is not None)
                  and frame and isinstance(frame.body, End)
                  and Delivery.model_validate_json(e["receipt"]).ticket == ticket, "wrong_delivery")
        check(self.r["hold"] not in BLOCKED, "inspection_required")
        check(self.r["cancel_requested"] or self.r["hold"] not in ("restart", "submission_uncertain"),
              "reconnect_required")
        if frame is None:
            return self.block(ticket, "malformed")
        require(frame.ticket == ticket and frame.request == request_id(ticket)
                and frame.turn == a["turn"], "wrong_delivery")
        body = frame.body
        previous = self.frames(ticket.effect)
        if frame in previous:
            return Evidence(state="duplicate")
        if (a["outcome"] or frame.sequence != 1 + len(previous)
                or any(old.event == frame.event for old in previous)):
            return self.block(ticket, "out_of_order")
        if frame.reported != self.scope.profile or body.kind == "rerouted":
            return self.block(ticket, "rerouted", frame.reported.model_dump())
        if not self.r["cancel_requested"] and (self.clock_reset or self.now >= self.r["expires"]):
            self.fence("revoke", "expired")
        if not self.r["cancel_requested"]:
            self.route("observe")
        started = any(old.body.kind == "executing" for old in previous)
        if body.kind == "executing" and started:
            return self.block(ticket, "duplicate_start")
        if not started and body.kind not in ("executing", "interrupted", "failed"):
            return self.block(ticket, "out_of_order")
        if self.r["hold"] == "approval" and body.kind not in ("interrupted", "failed"):
            return self.block(ticket, "unresolved_permission")
        if body.kind in ("item_ended", "completed"):
            unresolved = self.unresolved_items(previous)
            if unresolved and (body.kind == "completed" or body.item in unresolved):
                return self.block(ticket, "unresolved_permission")
        if not self.item_matches(previous, body):
            return self.block(ticket, "wrong_item")
        data = {"frame": frame.model_dump()}
        if isinstance(body, Usage):
            self.route("usage")
            readings = [old.body for old in previous if isinstance(old.body, Usage)]
            if not readings and self.scope.resume:
                readings = [old.body for old in self.frames(self.scope.resume) if isinstance(old.body, Usage)]
                if not readings:
                    return self.block(ticket, "missing_baseline")
            last = readings[-1] if readings else Usage(kind="usage", inputs=0, outputs=0)
            delta = [body.inputs - last.inputs, body.outputs - last.outputs]
            if min(delta) < 0:
                return self.block(ticket, "counter_reset")
            data["delta"] = delta
        if isinstance(body, Permission):
            if (self.scope.role != "worker" or self.scope.profile.mode != "app"
                    or self.r["cancel_requested"] or a["ended"] is not None):
                return self.block(ticket, "unexpected_permission")
            self.route("reply")
        self.event("outcome", "observe", ticket.effect, actor="fixture", effect=ticket.effect,
                   outcome="received", data=data)
        if isinstance(body, Permission):
            super().question(Question(ticket=ticket, rpc=body.rpc, item=body.item, operation=body.operation))
            return Evidence(state="permission_required")
        if isinstance(body, End):
            declined = any(old.body.kind in ("soft_denied", "write_declined") for old in previous)
            declined |= bool(self.db.execute("""SELECT 1 FROM run_effects WHERE run=? AND attempt=?
                AND operation='reply' AND state='received' AND json_extract(binding,'$.yes')=0""",
                self.key).fetchone())
            terminal = "failed" if declined and body.kind == "completed" else body.kind
            super().observe(Observation(ticket=ticket, target=a["turn"], event=uuid4().hex,
                                        kind=terminal), history)
            return Evidence(state="interrupted" if terminal == "interrupted" else "turn_ended",
                            manual=MANUAL if terminal != "completed" else None)
        if body.kind in ("soft_denied", "write_declined"):
            return Evidence(state="permission_declined", manual=MANUAL)
        if isinstance(body, Item):
            return Evidence(state="execution_observed")
        return Evidence(state="execution_observed" if body.kind == "executing" else body.kind)


class AdapterRuns(Runs):
    """The harness gives the exact configured routes and an external synthetic effect counter."""

    create_type = Start
    receipt_type = Delivery

    def __init__(self, directory: Path, clock: Callable[[], int], send: Callable[[Ticket], Delivery | None],
                 *, adapters: tuple[Structured | Opaque, ...], cutover: Cutover,
                 grants=frozenset(), limits=run_resources.Limits()):
        self.routes = {}
        for adapter in adapters:
            check(type(adapter) in (Structured, Opaque), "unsupported")
            adapter = type(adapter).model_validate(adapter)
            check(adapter.profile.role not in self.routes, "ambiguous_role")
            self.routes[adapter.profile.role] = adapter
        self.cutover = Cutover.model_validate(cutover)
        super().__init__(directory, clock, send, grants=grants, limits=limits)

    def _writer(self, db, now):
        return AdapterTransition(db, self.epoch, now, self.limits, self.routes, self.cutover)

    def _interrupt(self, run):
        try:
            super()._interrupt(run)
        except DeskError as exc:
            if exc.code not in ("profile_changed", "account_expired", "unsupported"):
                raise
            # The stop remains pending. Preserve inspection on takeover.
            def unavailable(tx):
                tx.load(run)
                pending = tx.db.execute("""SELECT id FROM run_effects WHERE run=?
                    AND operation='stop' AND state='pending'""", (run,)).fetchone()
                if pending and not tx.db.execute("""SELECT 1 FROM run_events WHERE cause=?
                        AND json_extract(metadata,'$.stop_blocked')=?""", (pending[0], exc.code)).fetchone():
                    # This is a Run hold. The effect retains its exported intent.
                    tx.event("reconciliation", "stop", pending[0], outcome="held",
                             reason="revoked", data={"stop_blocked": exc.code, "manual": MANUAL})
            self._transition(unavailable)
            self.flush(run)

    def question(self, question):
        check(False, "use_structured_stream")

    def delivery(self, ticket: Ticket) -> Evidence:
        """A launch proves only local process creation. No inference about its prompt."""
        ticket = Ticket.model_validate(ticket)
        def proof(tx):
            e = tx.match(ticket, False)
            if e["state"] != "received" or tx.r["hold"] in BLOCKED:
                return Evidence(state="unknown", manual=MANUAL)
            if ticket.operation == "launch":
                return Evidence(state="process_started", manual=MANUAL)
            return Evidence(state="request_accepted")
        return self._transition(proof)

    def _record(self, ticket, apply):
        ticket = Ticket.model_validate(ticket)
        result = self._transition(lambda tx: apply(tx, ticket))
        self.flush(ticket.run)
        self._interrupt(ticket.run)
        return result

    def frame(self, ticket: Ticket, raw: bytes) -> Evidence:
        """The harness supplies the channel ticket separately from untrusted bytes."""
        frame = parse(raw)
        return self._record(ticket, lambda tx, t: tx.stream(t, frame))

    def terminal_history(self, ticket: Ticket, raw: bytes) -> Evidence:
        """A trusted history lookup after cancellation or exit grants no channel access."""
        frame = parse(raw)
        return self._record(ticket, lambda tx, t: tx.stream(t, frame, history=True))

    def lost(self, ticket: Ticket, partial: str = "") -> Evidence:
        return self._record(ticket, lambda tx, t: tx.lost(t, partial))

    def exited(self, ticket: Ticket, target: str, code: int, *, retire=False) -> Evidence:
        """Trusted process supervisor only. Retirement still needs separate writer proof."""
        require(type(code) is int and -255 <= code <= 255 and type(retire) is bool, "invalid")
        return self._record(ticket, lambda tx, t: tx.exited(t, target, code, retire))
