"""Event-driven standalone Runs for disposable fixtures only. No application entry point."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from abel_core.audit import AuditError, AuditLog, audit_run_event
from abel_core.desk_store import DeskError
from abel_core.run_inputs import Cancel, Create, Decide, Observation, Question, Receipt, ReviewAgain, Ticket
from abel_core.run_resources import Limits
from abel_core.run_state import Transition, one, require
from abel_core.run_store import SyntheticDesk


class Runs(SyntheticDesk):
    """The harness supplies the trusted clock, current grant pins and fake effect counter.

    A fake can return a receipt immediately, or deliver it later through receive().
    No thread, poll loop, timer or automatic start. The harness drives deadlines.
    """

    create_type = Create
    receipt_type = Receipt

    def _writer(self, db, now):
        return Transition(db, self.epoch, now, self.limits)

    def __init__(self, directory: Path, clock: Callable[[], int], send: Callable[[Ticket], Receipt | None],
                 *, grants: frozenset[str] = frozenset(), limits: Limits = Limits()):
        self.clock = clock
        self.send = send
        self.limits = limits
        self.audit = AuditLog(directory / "run-audit.jsonl")
        super().__init__(directory)
        try:
            stops = self._transition(lambda tx: self._recover(tx, grants))
            for run in stops:
                try:
                    self._interrupt(run)
                except AuditError:
                    # Preserve the fence, pending stop and inspection even with a full log.
                    continue
        except BaseException:
            self.close()
            raise

    def _transition(self, apply):
        def work(db):
            db.row_factory = sqlite3.Row
            now = self.clock()
            require(type(now) is int and 0 <= now <= 253402300799999, "clock")
            return apply(self._writer(db, now))
        return self._do(work)

    @staticmethod
    def _recover(tx, grants):
        for row in tx.db.execute("SELECT id FROM runs WHERE attempt>0").fetchall():
            tx.recover(row[0], grants)
        return [r[0] for r in tx.db.execute(
            "SELECT run FROM run_effects WHERE state='pending' AND operation='stop'")]

    def inspect(self, run, after=0):
        """A consistent private snapshot and one page of history. Never advances work."""
        def read(db):
            db.row_factory = sqlite3.Row
            r = one(db, "SELECT * FROM runs WHERE id=?", run)
            r["challenge"] = json.loads(r["challenge"] or "null")
            r["audit_pending"] = r["exported"] != r["version"]
            for table in ("attempts", "effects", "reservations"):
                r[table] = [dict(row) for row in db.execute(
                    f"SELECT * FROM run_{table} WHERE run=? ORDER BY rowid", (run,))]
            r["events"] = [dict(row) for row in db.execute(
                "SELECT * FROM run_events WHERE run=? AND sequence>? ORDER BY sequence LIMIT 64", (run, after))]
            return r
        return self._do(read)

    def flush(self, run):
        """Export the next committed event outside SQLite. Retry by stable event ID."""
        with self._mutex:
            while True:
                row = self._do(lambda db: db.execute("""SELECT e.id,e.at,e.sequence,e.audit FROM run_events e
                    JOIN runs r ON r.id=e.run WHERE r.id=? AND e.sequence=r.exported+1""", (run,)).fetchone())
                if not row:
                    return
                event_id, at, sequence, fields = row
                payload = json.loads(fields)
                effect = payload.pop("effect_id")
                audit_run_event(self.audit, event_id=UUID(event_id), run_id=UUID(run), at=at,
                                effect_id=UUID(effect) if effect else None, **payload)

                def exported(db):
                    db.execute("UPDATE runs SET exported=? WHERE id=? AND exported=?",
                               (sequence, run, sequence - 1))
                    if effect:
                        db.execute("UPDATE run_effects SET audit_state=? WHERE id=?", (payload["kind"], effect))
                self._do(exported)

    def request(self, intent: Create | Decide | Cancel | ReviewAgain):
        require(type(intent) in (self.create_type, Decide, Cancel, ReviewAgain), "invalid")
        checked = type(intent).model_validate(intent)
        reply = self._transition(lambda tx: tx.request(checked))
        self.flush(reply["run"])
        # A previous export failure can leave the committed stop pending.
        # Retrying the request can only drain that same unsent effect.
        if isinstance(intent, Cancel):
            self._interrupt(reply["run"])
        return reply

    def _interrupt(self, run):
        stop = self._do(lambda db: db.execute("""SELECT id FROM run_effects WHERE run=?
            AND operation='stop' AND state='pending'""", (run,)).fetchone())
        if stop:
            try:
                self.dispatch(stop[0])
            except DeskError as exc:
                if exc.code != "not_pending":  # another callback won or terminal proof arrived
                    raise

    def _before_send(self, ticket):
        """Final fixture-specific fence after dispatch audit, before exposing a ticket."""

    def dispatch(self, effect):
        with self.in_flight():
            with self._mutex:
                row = self._do(lambda db: db.execute("SELECT run FROM run_effects WHERE id=?", (effect,)).fetchone())
                require(row, "not_found")
                run = row[0]
                self.flush(run)
                self._transition(lambda tx: tx.intent(effect))
                self.flush(run)
                ticket = self._transition(lambda tx: tx.sending(effect))
                self.flush(run)
                self._check()
            if ticket is None:
                self._interrupt(run)
                return
            # No SQLite writer or mutex across a call. Cancellation can win here.
            try:
                self._before_send(ticket)
                result = self.send(ticket)
                if result is not None:
                    result = self.receipt_type.model_validate(result)
                    require(ticket == result.ticket, "wrong_delivery")
            except Exception:
                self._transition(lambda tx: tx.uncertain(effect))
                self.flush(run)
                raise DeskError("submission_uncertain", "The fixture gave no reliable receipt.") from None
            if result is not None:
                self.receive(result)
            return ticket

    def receive(self, receipt: Receipt):
        receipt = self.receipt_type.model_validate(receipt)
        self._transition(lambda tx: tx.receipt(receipt, False))
        self.flush(receipt.ticket.run)
        self._interrupt(receipt.ticket.run)

    def reconcile(self, ticket: Ticket, history: tuple[Receipt, ...]) -> Ticket | None:
        """Only the fake's trusted, durable effect tags count. No latest-turn fallback."""
        ticket = Ticket.model_validate(ticket)
        require(type(history) is tuple and len(history) <= 64, "invalid")
        matches = [r for r in map(self.receipt_type.model_validate, history) if r.ticket.effect == ticket.effect]
        require(len(matches) == 1 and matches[0].ticket == ticket, "submission_uncertain")
        observed = self._transition(lambda tx: tx.reconcile(matches[0]))
        self.flush(ticket.run)
        self._interrupt(ticket.run)
        return observed

    def question(self, question: Question):
        question = Question.model_validate(question)
        card = self._transition(lambda tx: tx.question(question))
        self.flush(question.ticket.run)
        return card

    def reconnect(self, receipt: Receipt):
        receipt = self.receipt_type.model_validate(receipt)
        ticket = self._transition(lambda tx: tx.reconnect(receipt))
        self.flush(ticket.run)
        return ticket

    def observe(self, observation: Observation, *, reconcile=False):
        observation = Observation.model_validate(observation)
        self._transition(lambda tx: tx.observe(observation, reconcile))
        self.flush(observation.ticket.run)
        self._interrupt(observation.ticket.run)

    def deadline(self, run):
        def check(tx):
            tx.load(run)
            if not tx.r["cancel_requested"] and (tx.now >= tx.r["expires"] or tx.clock_reset):
                tx.fence("revoke", "clock" if tx.clock_reset else "expired")
        self._transition(check)
        self.flush(run)
        self._interrupt(run)
