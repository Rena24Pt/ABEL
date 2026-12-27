"""Private v6 only. Authority for a single offline Supervised exercise."""

import json
from typing import Literal
from uuid import uuid4

from pydantic import Field

from abel_core import run_checks as checks, run_resources, run_review
from abel_core.desk_store import DeskError
from abel_core.run_adapters import request_id
from abel_core.run_evidence import Delivery, End, Frame
from abel_core.run_inputs import Decide, Input, Number, Observation, Ticket, Token
from abel_core.run_jobs import ACTIVE_MS, ATTEMPT_MS, WAIT_MS, Begin, JobTransition, Mission
from abel_core.run_state import OWNER, POLICY, digest, encode, one, require
from abel_core.run_storage import QUOTA, sha

Policy = Literal["step", "scoped"]
Action = Literal["start", "correct", "review", "retry", "accept", "reject", "changes", "cancel"]
EXTRACT = "extract.txt"
MANUAL_HOLD = "manual_reconciliation"
SHUTDOWN_HOLD = "shutdown_conflict"


class WorkerDrift(DeskError):
    """A failed low-level check needs a durable fence after the writer rolls back."""

    def __init__(self, run, code):
        super().__init__(code, "Worker evidence changed.")
        self.run = run


class StopDrift(DeskError):
    def __init__(self, run):
        super().__init__("unsafe_stop", "Cannot prove the interruption target.")
        self.run = run


def terms():
    """The visible, closed derivation contract. No caller-supplied template or route."""
    return dict(schema=1, criteria=checks.CRITERIA, inventory=checks.PATHS, editable=checks.TASK,
                recipients={k: t.model_dump() for k, t in run_review.TARGET.items()},
                initial=["criteria", "report/report.txt"], captures="fixed inventory after writer exit",
                corrections="failed assertion or changes -> frozen task.py and validated findings only",
                review="pass -> fresh read-only base, task.py, diff, coverage and prior findings",
                checks="magnitude_v1 after each capture, including base, good and bad controls",
                exceptions="new owner decision for interrupted review or proven unsent Git contention",
                excluded=["all other files", "raw reports", "hidden assertions", "transcripts",
                          "history", "credentials", "tools", "network", "Git writes", "publication"],
                limits=dict(active=ACTIVE_MS, attempt=ATTEMPT_MS, wait=WAIT_MS, absolute=run_resources.DAY,
                            worker=3, verify=3, review=3, correct=2, retries=0, quota_wait=0, cents=0,
                            context=16384, selected=65536, output=32768, findings=16, finding=512, storage=QUOTA),
                cancellation="Irreversible fence. Preserve all private evidence and generation holds.")


class Fixture(Input):
    base: Token
    checkouts: tuple[Token, Token, Token]
    extract: Token


class Scope(Mission):
    policy: Policy = "step"
    extract: Token
    destinations: tuple[Token, Token]
    generations: tuple[Token, Token, Token]
    contract: Token


class Order(Begin):
    scope: Scope


class Choice(Decide):
    action: Action
    shown: Token


class Card(Input):
    schema_version: Literal[1] = 1
    run: Token
    project: Number
    version: Number
    action: Action
    challenge: Token
    digest: Token
    shown: Token
    expires: Number
    exception: bool
    summary: str = Field(max_length=16384)
    wire: bytes = Field(max_length=81920)


def card(state, action, summary, wire=b"", *, exception=False):
    """The displayed material, operation and exact selection are one challenge."""
    shown = digest([summary, sha(wire)])
    identity = [1, state["project"], state["id"], state["version"], action, shown, exception]
    first = state["challenge"] if action == "start" else None
    return Card(project=state["project"], run=state["id"], version=state["version"], action=action,
                digest=first["digest"] if first else digest(identity),
                challenge=first["id"] if first else digest(["decision", identity]),
                expires=first["expires"] if first else state["expires"], exception=exception,
                shown=shown, summary=encode(summary), wire=wire)


def match(choice, preview):
    require(type(choice) is Choice and choice.action == preview.action and choice.run == preview.run
            and choice.project == preview.project and choice.version == preview.version
            and choice.digest == preview.digest and choice.challenge == preview.challenge
            and choice.shown == preview.shown and choice.yes, "stale_preview")


def start_summary(scope, routes, state, grant, checksum):
    return dict(terms=terms(), policy=scope.policy, profile=scope.registry, human=scope.human,
                actors={role: a.profile.model_dump() for role, a in routes.items()},
                grant=grant, base=scope.base, generations=scope.generations,
                extract=scope.extract, binding=checksum, expiry=state["expires"])


def task(state, kind, binding, retry=None):
    return dict(policy=json.loads(state["scope"])["policy"], operation=kind,
                recipient=binding["selection"]["recipient"], binding=digest(binding),
                grant=binding["grant"], deadline=state["expires"], contention=retry)


def direct(scope, kind, exception):
    return exception or (scope.policy == "step" and kind != "verify")


def fingerprint(intent):
    return digest([type(intent).__name__, intent.model_dump()])


def schema(db):
    db.execute("""CREATE TABLE pilot_starts(
        run TEXT PRIMARY KEY REFERENCES runs(id), manifest TEXT NOT NULL, binding TEXT NOT NULL,
        blob TEXT NOT NULL UNIQUE)""")
    db.execute("""CREATE TABLE pilot_finals(
        run TEXT PRIMARY KEY REFERENCES runs(id), id TEXT UNIQUE NOT NULL, decision TEXT NOT NULL,
        fingerprint TEXT NOT NULL, receipt TEXT NOT NULL)""")
    for table in ("pilot_starts", "pilot_finals", "run_requests"):
        for action in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER immutable_{table}_{action} BEFORE {action} ON {table}
                BEGIN SELECT RAISE(ABORT,'Preserve pilot decisions'); END""")


class Writer(JobTransition):
    scope_type = Scope
    # Short-lived, transaction-local context. Never read a proposed actor from a packet.
    basis = None
    starting = None
    deferring_stop = False
    withdrawal = None

    def __init__(self, *args, vault):
        super().__init__(*args)
        self.vault = vault

    def closed(self):
        return self.db.execute("SELECT 1 FROM pilot_finals WHERE run=?", (self.run,)).fetchone()

    def replay(self, intent):
        saved = self.db.execute("SELECT digest,reply FROM run_requests WHERE actor=? AND request=?",
                                (OWNER, intent.request)).fetchone()
        if saved:
            require(saved[0] == fingerprint(intent))
            if isinstance(intent, Choice) and intent.action == "cancel":
                self.load(intent.run)
                self.check_shutdown()
            return json.loads(saved[1])
        if isinstance(intent, Choice):
            prior = self.db.execute("SELECT reply FROM run_requests WHERE challenge=? AND run=?",
                                    (intent.challenge, intent.run)).fetchone()
            if prior:
                self.load(intent.run)
                require(intent.project == self.r["project"], "wrong_project")
                if intent.action == "cancel":
                    self.check_shutdown()
                return self.save(intent, fingerprint(intent), dict(json.loads(prior[0]), code="already_decided"))

    def request(self, intent):
        require(type(intent) is Order or (type(intent) is Choice and self.starting is not None
                                         and intent.action == "start" and intent.yes), "pilot_required")
        return super().request(intent)

    def issue(self, operation, binding=None):
        require(operation == "start" and self.scope.contract == digest(terms()), "pilot_required")
        return super().issue(operation, dict(policy=self.scope.policy, contract=self.scope.contract,
                                            extract=self.scope.extract, generations=self.scope.generations))

    def start(self, choice, manifest, packet, pins, blob):
        self.load(choice.run)
        summary = start_summary(self.scope, self.routes, self.r, choice.digest, packet.checksum)
        match(choice, card(dict(self.r, challenge=json.loads(self.r["challenge"])), "start", summary, packet.wire))
        self.starting = manifest, packet, choice, blob
        result = self.request(choice)
        require(result["code"] == "ok" and self.r["attempt"] == 1, "conflict")
        self.db.execute("INSERT INTO pilot_starts VALUES(?,?,?,?)",
                        (self.run, encode(manifest), encode(packet.binding), blob))
        self.db.execute("UPDATE run_attempts SET identity=? WHERE run=? AND ordinal=1",
                        (self.scope.profile.account, self.run))
        self.protect(self.run, pins)
        require(result["version"] == self.r["version"], "stale_version")
        return result

    def save(self, intent, fingerprint, reply, challenge=None):
        if self.starting is not None and challenge:
            # protect() appends the generation event in this same transaction.
            reply = dict(reply, version=reply["version"] + 1)
        return super().save(intent, fingerprint, reply, challenge)

    def queue(self, operation, binding=None):
        if operation in ("thread", "turn"):
            if operation == "thread":
                require(self.starting is not None, "pilot_required")
                mark = self.starting[1].checksum
                cause = self.starting[2].request
            else:
                mark = self.initial()["packet"]
                cause = one(self.db, "SELECT id FROM run_effects WHERE run=? AND operation='thread'",
                            self.run)["id"]
            binding = dict(packet=mark, grant=self.r["grant_digest"], cause=cause,
                           basis="owner" if operation == "thread" else "grant")
            if operation == "turn":
                binding["thread"] = self.attempt()["thread"]
        else:
            require(operation == "stop", "pilot_required")
        super().queue(operation, binding)

    def event(self, kind, operation, cause, **kw):
        if operation == "start" and kind == "decision":
            require(self.starting is not None, "pilot_required")
            manifest, packet, choice, blob = self.starting
            thread = one(self.db, "SELECT id FROM run_effects WHERE run=?", self.run)
            kw["data"].update(packet=packet.checksum, report=digest(manifest), owner=choice.model_dump(),
                              blob=blob, launch=self.attempt()["launch"], thread_effect=thread["id"],
                              worker=self.scope.profile.account)
        if operation == "deliver" and kind == "decision":
            require(self.basis is not None, "pilot_required")
            kw["actor"] = OWNER if self.basis["origin"] == "owner" else "core"
            kw["asked"] = kw["actor"] == OWNER
            kw["data"]["authority"] = self.basis
        if operation in ("verify", "review", "correct") and kind == "outcome":
            # Retain the public disposition separately from the private account.
            ref = kw["data"]["evidence"]
            raw = self.vault(self.run).verify(ref["id"], ref["size"], ref["sha256"])
            report = json.loads(raw)["report"]
            summary = {f["id"]: f["state"] for f in report.get("account", {}).get("dispositions", ())}
            summary.update({f["id"]: "open" for f in report.get("findings", ())})
            kw["data"]["summary"] = summary if kw["data"]["status"] != "late" else {}
            # D has validated the recipient against the assignment and delivery.
            # Preserve the actor alongside the immutable disposition for later reads.
            kw["data"]["performer"] = one(self.db, """SELECT identity FROM run_attempts
                WHERE run=? AND ordinal=?""", self.run, kw["data"]["finished_job"])["identity"]
        if operation in ("cancel", "revoke") and kind == "intent" and self.withdrawal:
            kw.setdefault("data", {})["withdrawal"] = self.withdrawal
        if operation in ("thread", "turn", "stop") and kind == "dispatch":
            kw["data"] = dict(ticket=digest(one(self.db, "SELECT ticket FROM run_effects WHERE id=?",
                                                cause)["ticket"]))
        received = (operation in ("thread", "turn") and kind in ("outcome", "reconciliation")
                    and kw.get("outcome") == "received")
        if received:
            kw["data"]["receipt"] = digest(one(self.db, "SELECT receipt FROM run_effects WHERE id=?",
                                                cause)["receipt"])
            if operation == "thread":
                turn = self.db.execute("SELECT id FROM run_effects WHERE run=? AND operation='turn'",
                                       (self.run,)).fetchone()
                kw["data"]["turn_effect"] = turn[0] if turn else None
        if self.key[1] == 1 and (kw.get("data", {}).get("observation_kind") == "disconnected" or
                (not self.r["cancel_requested"] and (operation in ("start", "recover") or received))):
            kw.setdefault("data", {})["channel"] = [self.epoch, self.attempt()["connection"]]
        observation = operation == "observe" and "observation_kind" in kw.get("data", {})
        finished = "finished_job" in kw.get("data", {})
        if self.r["cancel_requested"] and (finished or (operation in ("cancel", "revoke")
                                                       and self.r["attempt"] > 1)):
            # D closes a linked job here. Check the original worker too.
            self.r["phase"] = "cancelling"
        super().event(kind, operation, cause, **kw)
        if self.r["cancel_requested"] and (observation or finished):
            self.check_shutdown()

    def owner_record(self, choice, effect=None):
        row = one(self.db, """SELECT * FROM run_requests WHERE run=? AND actor=? AND request=?""",
                  self.run, OWNER, choice.request)
        reply = json.loads(row["reply"])
        require(row["challenge"] == choice.challenge and row["digest"] == fingerprint(choice)
                and reply["code"] == "ok" and reply.get("effect") == effect
                and choice.run == self.run and choice.project == self.r["project"] and choice.yes, "authority")

    def initial(self, *, interrupt=False):
        try:
            return self._initial(interrupt)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise DeskError("authority", "Cannot validate the original grant.") from None

    def _initial(self, interrupt):
        """Reconstruct the grant from the original question, answer and pinned assignment."""
        create = one(self.db, "SELECT * FROM run_events WHERE run=? AND sequence=1", self.run)
        decision = one(self.db, "SELECT * FROM run_events WHERE run=? AND sequence=2", self.run)
        card = json.loads(create["metadata"])["card"]
        data = json.loads(decision["metadata"])
        choice = Choice.model_validate(data["owner"])
        self.owner_record(choice)
        order = Order(request=create["cause"], project=self.r["project"], scope=self.scope)
        original = one(self.db, "SELECT * FROM run_requests WHERE actor=? AND request=?", OWNER, order.request)
        require(original["digest"] == fingerprint(order) and original["run"] == self.run
                and json.loads(original["reply"])["challenge"] == card
                and create["actor"] == decision["actor"] == self.r["owner"] == OWNER
                and create["kind"] == "intent" and decision["kind"] == "decision"
                and json.loads(decision["audit"]) == dict(kind="decision", operation="start", role="worker",
                                                          effect_id=None, asked=True, granted=True)
                and decision["cause"] == choice.request and decision["at"] == self.r["issued"]
                and create["at"] == self.r["created"] <= decision["at"] < card["expires"]
                and data["yes"] is True and data["card"] == card and choice.action == card["operation"] == "start"
                and choice.challenge == card["id"] and card["version"] == choice.version == 1
                and card["project"] == order.project and card["run"] == self.run
                and card["scope_version"] == self.r["scope_version"] == 1
                and card["policy"] == self.r["policy_version"] == POLICY
                and card["scope"] == digest(self.scope.model_dump())
                and card["deadline"] == self.r["expires"] == self.r["created"] + run_resources.DAY
                and card["digest"] == choice.digest == digest({k: v for k, v in card.items() if k != "digest"})
                and (interrupt or self.r["cancel_requested"] or self.r["grant_digest"] == choice.digest), "authority")
        return data

    def fence(self, action, cause):
        require(not self.closed(), "closed")
        if self.r["attempt"] != 1:
            super().fence(action, cause)
            self.check_shutdown()
            return
        # A withdraws pending effects before deciding whether to give back all
        # reservations. Prove what was pending while the original rows still exist.
        try:
            start = self.initial(interrupt=True)
            worker, tickets, channels = self.worker(start, takeover=True, stopping=True)
            if not tickets:
                require(worker["state"] == "reserved" and worker["ended"] is None and not worker["outcome"]
                        and not self.db.execute("SELECT 1 FROM run_events WHERE run=? AND kind='dispatch'",
                                                (self.run,)).fetchone(), "authority")
                self.ledger([], worker, tickets, channels)
            pending = self.db.execute("""SELECT id FROM run_effects WHERE run=? AND attempt=1
                AND state='pending'""", (self.run,)).fetchone()
            self.withdrawal = pending[0] if pending else None
        except DeskError:
            # Keep contradictory rows intact. No proof of a release or of a
            # target can be manufactured by revoking permission to go forward.
            self.r.update(cancel_requested=1, phase="cancelling", hold=MANUAL_HOLD, return_phase=None,
                          challenge=None, grant_digest=None)
            self.db.execute("""UPDATE run_reservations SET state='quarantined' WHERE run=?
                AND attempt=1 AND kind='checkout' AND state='reserved'""", (self.run,))
            self.event("intent", action, cause, actor=OWNER if action != "revoke" else "core")
            for row in self.delivery_inventory():
                if row["state"] == "pending":
                    self.before_channel(row, "withdrawn", "revoked")
            return
        self.deferring_stop = True
        super().fence(action, cause)
        self.deferring_stop = False
        self.check_shutdown()
        self.stop()

    def grant_matches(self, a):
        self.initial()
        return super().grant_matches(a)

    def worker(self, start, *, takeover=False, stopping=False):
        """Replay the two original sends. A new channel never rewrites an old ticket."""
        try:
            return self._worker(start, takeover, stopping)
        except (ValueError, KeyError, TypeError, RecursionError, IndexError):
            raise DeskError("authority", "Cannot validate the worker channel.") from None

    def _worker(self, start, takeover, stopping):
        worker = one(self.db, "SELECT * FROM run_attempts WHERE run=? AND ordinal=1", self.run)
        require(worker["identity"] == start["worker"] == self.scope.profile.account
                and worker["role"] == "worker" and worker["input_digest"] == digest(self.scope.model_dump())
                and worker["generation"] == start["channel"][0] and worker["launch"] == start["launch"]
                and worker["started"] == self.r["issued"] and worker["process"] is None, "authority")
        ids = {"thread": start["thread_effect"]}
        identities, tickets, receipts = {}, {}, {}
        states = {"thread": "pending"}
        channel = start["channel"]
        channels = set()
        events = self.db.execute("""SELECT kind,cause,actor,metadata,audit FROM run_events
            WHERE run=? AND sequence>2 AND json_extract(audit,'$.operation') IN
            ('thread','turn','recover','observe','cancel','revoke') ORDER BY sequence""", (self.run,))
        for kind, cause, actor, metadata, audit in events:
            data, record = json.loads(metadata), json.loads(audit)
            op = record["operation"]
            if stopping and op in ("cancel", "revoke") and "withdrawal" in data:
                name = "turn" if "turn" in ids else "thread"
                require(states[name] == "pending" and data["withdrawal"] == ids[name], "authority")
                states[name] = "withdrawn"
            if (stopping and op == "observe" and data.get("observation_kind") == "exit"
                    and states.get("turn") == "pending"):
                # Local exit also withdraws an as-yet unsent turn in A.
                states["turn"] = "withdrawn"
            if op in ("thread", "turn"):
                require(ids[op] == cause == record["effect_id"], "authority")
                if kind == "dispatch":
                    require(states[op] == "pending" and channel[1], "authority")
                    tickets[op] = Ticket(run=self.run, attempt=1, launch=start["launch"],
                                         connection=channel[1], epoch=channel[0], effect=cause, operation=op,
                                         thread=identities.get("thread"), turn=None, process=None,
                                         binding=self._binding(start, op, identities.get("thread")))
                    require(data["ticket"] == digest(tickets[op].model_dump_json()), "authority")
                    states[op] = "sending"
                elif kind == "reconciliation" and record.get("outcome") == "held":
                    require(states[op] == "sending" and record["reason"] == "submission_uncertain"
                            and "receipt" not in data, "authority")
                    states[op] = "submission_uncertain"
                elif kind in ("outcome", "reconciliation"):
                    require(actor == "fixture" and record["outcome"] == "received"
                            and (states[op] == "sending" or
                                 (states[op] == "submission_uncertain" and kind == "reconciliation")),
                            "authority")
                    identities[op] = data["identity"]
                    receipt = Delivery(ticket=tickets[op], request=request_id(tickets[op]),
                                       reported=self.scope.profile, identity=identities[op])
                    receipts[op] = receipt.model_dump_json()
                    require(identities[op] and data["receipt"] == digest(receipts[op]), "authority")
                    states[op] = "received"
                    if op == "thread" and data["turn_effect"]:
                        ids["turn"] = data["turn_effect"]
                        states["turn"] = "pending"
                else:
                    require(kind == "intent" and states[op] == "pending", "authority")
            if "channel" in data:
                channel = data["channel"]
            if ("turn" in tickets or (stopping and tickets)) and channel[1]:
                channels.add(tuple(channel))
        require(worker["connection"] == channel[1] and channel[0] <= self.epoch
                and worker["thread"] == identities.get("thread")
                and worker["turn"] == identities.get("turn"), "authority")
        effects = self.db.execute("SELECT * FROM run_effects WHERE run=?", (self.run,)).fetchall()
        if stopping and self.r["cancel_requested"]:
            effects = [row for row in effects if row["operation"] != "stop"]
        require(len(effects) == len(ids) and {e["operation"] for e in effects} == ids.keys(), "authority")
        for row in effects:
            op = row["operation"]
            ticket = tickets.get(op)
            expected = (ticket.epoch, ticket.connection) if ticket else tuple(channel)
            require(row["attempt"] == row["ordinal"] == 1 and row["id"] == ids[op]
                    and row["state"] == states[op] and (row["epoch"], row["connection"]) == expected
                    and (ticket or takeover or row["epoch"] == self.epoch)
                    and row["binding"] == self._binding(start, op, identities.get("thread"))
                    and row["ticket"] == (ticket.model_dump_json() if ticket else None)
                    and row["receipt"] == receipts.get(op), "authority")
        if not stopping and self.r["phase"] in ("collecting", "accepted"):
            require("turn" in receipts and worker["outcome"] == "completed" and worker["ended"] is not None
                    and [f.body.kind for f in self.frames(ids["turn"])] == ["executing", "completed"],
                    "unresolved")
        return worker, tickets, channels

    def _binding(self, start, op, thread):
        binding = dict(packet=start["packet"], grant=start["card"]["digest"],
                       cause=start["owner"]["request"], basis="owner")
        if op == "turn":
            binding.update(cause=start["thread_effect"], basis="grant", thread=thread)
        return encode(binding)

    def dispatched_worker(self):
        return self.db.execute("""SELECT 1 FROM run_events WHERE run=? AND kind='dispatch'
            AND json_extract(audit,'$.operation')='thread'""", (self.run,)).fetchone()

    def finish(self):
        # A calls finish before appending the observation. A sent worker must
        # wait for that event in this transaction. A still handles unused work.
        if not (self.r["cancel_requested"] and self.dispatched_worker()):
            super().finish()

    def before_observation(self, ticket):
        # A and B suppress duplicate releases and terminal observations. Fence
        # unsupported projection values before they can mask genuine evidence.
        self.load(ticket.run)
        self.check_shutdown()

    def observe(self, obs, reconcile):
        self.before_observation(obs.ticket)
        return super().observe(obs, reconcile)

    def exited(self, ticket, target, code, retire):
        self.before_observation(ticket)
        return super().exited(ticket, target, code, retire)

    def stream(self, ticket, frame, *, history=False):
        self.before_observation(ticket)
        return super().stream(ticket, frame, history=history)

    def shutdown_proofs(self, worker, tickets, channels):
        """Replay accepted B observations. Shutdown needs no success or billing verdict."""
        releases = {}
        terminal = end = target = None
        declined = False
        effects = {ticket.effect: ticket for ticket in tickets.values()}
        events = self.db.execute("""SELECT kind,actor,at,cause,metadata,audit FROM run_events
            WHERE run=? AND ((json_extract(audit,'$.operation') IN ('thread','turn')
                    AND json_extract(audit,'$.outcome')='received') OR json_type(metadata,'$.frame')='object' OR
                json_extract(metadata,'$.observation_kind') IN
                    ('completed','failed','interrupted','exit','writers_gone')) ORDER BY sequence""",
                                 (self.run,))
        for row in events:
            data, audit = json.loads(row["metadata"]), json.loads(row["audit"])
            ticket = effects.get(row["cause"])
            require(ticket and row["actor"] == "fixture" and audit["effect_id"] == ticket.effect
                    and audit["role"] == "worker"
                    and audit["kind"] == row["kind"] and row["kind"] in ("outcome", "reconciliation"),
                    "authority")
            if audit["operation"] == ticket.operation:
                # The supervisor may have observed exit on the thread before
                # reconciliation established the remote turn's identity.
                target = data["identity"]
                require(target == worker[ticket.operation], "authority")
                continue
            require(audit["operation"] == "observe", "authority")
            if "frame" in data:
                frame = Frame.model_validate(data["frame"])
                require(ticket.operation == "turn" and not end and audit["outcome"] == "received"
                        and frame.turn == target and frame.reported == self.scope.profile
                        and frame.request == request_id(ticket)
                        and (frame.ticket.epoch, frame.ticket.connection) in channels
                        and frame.ticket.model_copy(update={"epoch": ticket.epoch,
                                                            "connection": ticket.connection}) == ticket, "authority")
                declined |= frame.body.kind in ("soft_denied", "write_declined")
                if isinstance(frame.body, End):
                    end = frame
                continue
            kind = data["observation_kind"]
            if kind in ("exit", "writers_gone"):
                require(audit["outcome"] == "released", "reservation_lost")
                resource = "slot" if kind == "exit" else "checkout"
                require(("slot" in releases) == (kind == "writers_gone"), "reservation_lost")
                releases.setdefault(resource, (data["event"], row["at"]))
                observed = (ticket.model_copy(update={"epoch": epoch, "connection": connection})
                            for epoch, connection in channels)
            else:
                # The adapter writes an End frame and its derived terminal
                # observation together, including on an exact history lookup.
                require(end and not terminal and ticket.operation == "turn"
                        and kind == audit["outcome"] == ("failed" if declined and end.body.kind == "completed"
                                                        else end.body.kind), "authority")
                terminal = kind
                observed = (end.ticket,)
            require(any(data["observation"] == digest(Observation(
                ticket=t, event=data["event"], target=target, kind=kind).model_dump()) for t in observed),
                    "authority")
        require(bool(end) == bool(terminal), "authority")
        return terminal, releases

    def shutdown_conflicts(self, worker, terminal, releases):
        """Withdraw only unsupported claims. A positive proof must come from the adapter."""
        conflict = {}
        ended = releases.get("slot", (None, None))[1]
        for field, proof in (("outcome", terminal), ("ended", ended)):
            if worker[field] != proof:
                conflict[field] = digest(worker[field])
                if proof is None:
                    self.db.execute(f"UPDATE run_attempts SET {field}=NULL WHERE run=? AND ordinal=1",
                                    (self.run,))
        for kind, resource, held in (("slot", "0", "reserved"),
                                     ("checkout", self.scope.checkout, "quarantined")):
            rows = [tuple(row) for row in self.db.execute("""SELECT resource,state,proof FROM run_reservations
                WHERE run=? AND attempt=1 AND kind=?""", (self.run, kind))]
            proof = releases.get(kind, (None,))[0]
            if rows != [(resource, "released" if proof else held, proof)]:
                conflict[kind] = digest(rows)
                if not proof:
                    self.db.execute("""UPDATE run_reservations SET state=?,proof=NULL
                        WHERE run=? AND attempt=1 AND kind=? AND resource=?""",
                                    (held, self.run, kind, resource))
        return conflict

    def check_shutdown(self):
        """Reconcile the fence independently of stop permission and of forward grants."""
        if not self.r["cancel_requested"] or not self.dispatched_worker():
            return
        previous = self.r["phase"], self.r["hold"]
        conflict = {}
        try:
            worker, tickets, channels = self.worker(self.initial(interrupt=True), takeover=True, stopping=True)
            terminal, releases = self.shutdown_proofs(worker, tickets, channels)
        except (DeskError, ValueError, TypeError, KeyError):
            self.r.update(phase="cancelling", hold=MANUAL_HOLD)
        else:
            conflict = self.shutdown_conflicts(worker, terminal, releases)
            remote_done = terminal or ("turn" not in tickets and worker["thread"])
            complete = remote_done and "checkout" in releases and not conflict and not any(
                row["state"] in ("sending", "uncertain", "corrupt") for row in self.delivery_inventory())
            self.r["phase"] = "cancelled" if complete else "cancelling"
            if conflict and self.r["hold"] != MANUAL_HOLD:
                self.r["hold"] = SHUTDOWN_HOLD
            elif complete and self.r["hold"] == SHUTDOWN_HOLD:
                self.r["hold"] = self.db.execute("""SELECT json_extract(audit,'$.operation')
                    FROM run_events WHERE run=? AND kind='intent' AND
                    json_extract(audit,'$.operation') IN ('cancel','revoke') ORDER BY sequence""",
                                                   (self.run,)).fetchone()[0]
        if previous != (self.r["phase"], self.r["hold"]):
            self.event("reconciliation", "recover", uuid4().hex,
                       outcome="cancelled" if self.r["phase"] == "cancelled" else "held",
                       data={"shutdown_conflicts": conflict})

    def worker_proofs(self, worker, tickets, channels):
        """Only supervisor and billing observations on this turn can release its resources."""
        proofs = {}
        exit_code = None
        turn = tickets.get("turn")
        for row in self.db.execute("""SELECT kind,actor,at,cause,metadata,audit FROM run_events WHERE run=?
                AND (kind='usage' OR json_type(metadata,'$.exit_code') IS NOT NULL OR
                     json_extract(metadata,'$.observation_kind') IN ('exit','writers_gone'))
                ORDER BY sequence""", (self.run,)):
            data, audit = json.loads(row["metadata"]), json.loads(row["audit"])
            require(turn and row["cause"] == audit["effect_id"] == turn.effect
                    and audit["role"] == "worker" and audit["kind"] == row["kind"], "reservation_lost")
            if "exit_code" in data:
                require(exit_code is None and data["exit_code"] == 0 and row["actor"] == "core"
                        and audit["operation"] == "observe" and audit["outcome"] == "received",
                        "reservation_lost")
                exit_code = row["at"]
                continue
            if row["kind"] == "usage":
                require(row["actor"] == "core" and audit["operation"] == "settle" and audit["cents"] == 0,
                        "reservation_lost")
                resource, kind, cents = "money", "settle", 0
            else:
                require(row["actor"] == "fixture" and audit["operation"] == "observe"
                        and audit["outcome"] == "released", "reservation_lost")
                kind, cents = data["observation_kind"], None
                resource = "slot" if kind == "exit" else "checkout"
                if resource == "slot":
                    require(worker["ended"] == exit_code == row["at"], "reservation_lost")
                else:
                    require("slot" in proofs, "reservation_lost")
            proof = data["event"]
            require(any(data["observation"] == digest(Observation(
                ticket=turn.model_copy(update={"epoch": epoch, "connection": connection}),
                event=proof, target=worker["turn"], kind=kind, cents=cents).model_dump())
                        for epoch, connection in channels), "reservation_lost")
            # A second writers_gone report cannot change the first release.
            if resource in proofs:
                require(resource == "checkout", "reservation_lost")
            proofs.setdefault(resource, (proof, row["at"]))
        require((worker["ended"] is None) == ("slot" not in proofs) == (exit_code is None),
                "reservation_lost")
        if self.r["phase"] in ("collecting", "accepted"):
            require("checkout" in proofs, "reservation_lost")
        return proofs

    def allocation(self, ordinal, role, checkout, at, sent, proofs):
        """All five ledger fields per key, including nulls and the independent quota reset."""
        expected = {}
        for kind, resource in (("slot", "0"), ("checkout", checkout)):
            proof = proofs.get(kind, (None,))[0]
            expected[ordinal, kind, resource] = ("released" if proof else "reserved", proof, None, None, None)
        if role != "verifier":
            adapter = self.routes[role]
            bucket = digest([adapter.profile.provider, adapter.profile.account])
            expected[ordinal, "quota", bucket] = ("reserved", None, None, None, adapter.reset)
        proof, day = proofs.get("money", (None, at))
        state = "settled" if proof else ("uncertain_reserved" if sent else "reserved")
        for key, _ in run_resources.budgets(self.run, role, self.limits):
            expected[ordinal, "money", key] = (state, proof, 0, 0 if proof else None, day // run_resources.DAY)
        return expected

    def ledger(self, history, worker, tickets, channels):
        try:
            proofs = self.worker_proofs(worker, tickets, channels)
        except (ValueError, KeyError, TypeError):
            raise DeskError("reservation_lost", "Cannot validate worker observations.") from None
        expected = self.allocation(1, "worker", self.scope.checkout, self.r["issued"], bool(tickets), proofs)
        for item in history:
            if not item["start"]:
                continue
            pins, result = item["pins"], item["result"]
            releases = {}
            if result:
                # D installs all three releases atomically with this exact completion.
                releases = dict.fromkeys(("slot", "checkout", "money"), (item["row"]["id"], result["end"]))
            expected.update(self.allocation(pins["job"], run_review.TARGET[pins["kind"]].role,
                                            pins["checkout"], item["start"]["start"], True, releases))
        rows = self.db.execute("""SELECT attempt,kind,resource,state,proof,maximum,charged,day
            FROM run_reservations WHERE run=?""", (self.run,))
        require({r[:3]: r[3:] for r in rows} == expected, "reservation_lost")
        require("money" in proofs or not (history or self.artifact_ids()), "reservation_lost")
        return "money" in proofs

    def authorized(self, run, *, collecting=True):
        self.load(run)
        require(not self.closed(), "closed")
        if collecting and self.r["phase"] == "collecting":
            require(self.db.execute("""SELECT 1 FROM run_reservations WHERE run=? AND attempt=1
                AND kind='money' AND state='settled'""", (run,)).fetchone(), "settlement_pending")
        return super().authorized(run, collecting=collecting)

    def approved(self, effect, packet):
        # unsent() first validates every decision via delivery_authority, including retries.
        return any(r["id"] == effect and r["fingerprint"] == packet.checksum for r in self.checked_deliveries())

    def delivery_authority(self, row, data):
        try:
            auth = data["authority"]
            job = data["job"]
            previous = one(self.db, "SELECT * FROM run_events WHERE run=? AND sequence=?",
                           self.run, auth["version"])
            event = one(self.db, "SELECT * FROM run_events WHERE run=? AND sequence=?",
                        self.run, auth["version"] + 1)
            retry = "retry_of" in data
            cause = json.loads(previous["metadata"])
            interrupted = cause.get("status") == "incomplete"
            owner = direct(self.scope, job["kind"], retry or interrupted)
            binding = json.loads(row["binding"])
            hold = digest([row["fingerprint"], row["id"], previous["id"]]) if retry else None
            summary = task(self.r, job["kind"], binding, hold)
            shown = digest([summary, binding["wire"]])
            require(auth["origin"] == ("owner" if owner else "grant")
                    and auth["exception"] is (retry or interrupted)
                    and auth["shown"] == shown and binding["grant"] == auth["grant"]
                    and binding["selection"]["recipient"] == run_review.TARGET[job["kind"]].model_dump()
                    and auth["packet"] == data["approved"] == row["fingerprint"]
                    and auth["grant"] == self.initial()["card"]["digest"]
                    and auth["cause"] == previous["id"] and event["cause"] == row["id"]
                    and json.loads(event["metadata"]) == data and job == binding["job"]
                    and (data["hold_event"] == previous["id"] if retry else job["version"] == auth["version"]),
                    "authority")
            if owner:
                choice = Choice.model_validate(auth["choice"])
                self.owner_record(choice, row["id"])
                identity = [1, self.r["project"], self.run, auth["version"], choice.action, shown,
                            retry or interrupted]
                require(choice.version == auth["version"] and choice.action == ("retry" if retry else job["kind"])
                        and choice.shown == shown and choice.digest == digest(identity)
                        and choice.challenge == digest(["decision", identity]), "authority")
            else:
                require(auth["choice"] is None, "authority")
            return (OWNER, True) if owner else ("core", False)
        except (DeskError, ValueError, KeyError, TypeError):
            raise ValueError("Invalid pilot authority") from None

    def admit(self, packet, choice, shown, retry):
        pins = packet.binding["job"]
        self.load(pins["run"])
        parent = one(self.db, "SELECT * FROM run_events WHERE run=? AND sequence=?", self.run, self.r["version"])
        previous = json.loads(parent["metadata"])
        kind = pins["kind"]
        if retry:
            hold = self.retry_card(retry, packet)
        else:
            hold = None
            require(previous.get("manifest") == pins["snapshot"] if kind == "verify" else
                    previous.get("status") in (("failed", "changes") if kind == "correct" else ("pass", "incomplete")),
                    "wrong_cause")
        exception = bool(retry) or previous.get("status") == "incomplete"
        owner = direct(self.scope, kind, exception)
        require(owner == (choice is not None), "decision_required")
        summary = task(self.r, kind, packet.binding, hold)
        require(shown == digest([summary, sha(packet.wire)]), "stale_preview")
        if choice:
            match(choice, card(self.r, "retry" if retry else kind, summary, packet.wire, exception=exception))
        history, counts = self.current(self.run, effect=retry)
        self.budget(history, reserve=True)
        require(counts[kind] < (2 if kind == "correct" else 3), "exhausted")
        if kind != "verify":
            target = run_review.identity(self.routes, kind)
            adapter = self.routes[target.role]
            adapter.require("submit")
            bucket = digest([adapter.profile.provider, adapter.profile.account])
            require(adapter.included_only and self.now < min(adapter.valid_until, adapter.reset)
                    and adapter.quota is not None, "quota_unknown")
            used = self.db.execute("""SELECT count(*) FROM run_reservations
                WHERE kind='quota' AND resource=? AND state!='released' AND day>?""",
                                   (bucket, self.now)).fetchone()[0]
            require(used < adapter.quota, "quota_exhausted")
        require(self.r["version"] == self.r["exported"], "audit_pending")
        self.basis = dict(origin="owner" if owner else "grant", version=self.r["version"],
                          grant=self.r["grant_digest"], cause=parent["id"], packet=packet.checksum,
                          choice=choice.model_dump() if choice else None, shown=shown, exception=exception)
        effect = super()._reserve_job(packet, hold or packet.checksum, retry)
        if choice:
            return self.reply(choice, effect=effect)

    def current(self, run, *, effect=None):
        history, counts = super().current(run, effect=effect)
        require(self._guard_channel(run, history), "settlement_pending")
        return history, counts

    def _guard_channel(self, run, history=None):
        self.load(run)
        if self.r["cancel_requested"]:
            return
        require(not self.closed() and not self.retired(), "closed")
        try:
            if history is None:
                history, _ = self.history()
            return self.ledger(history, *self.worker(self.initial()))
        except DeskError as exc:
            raise WorkerDrift(run, exc.code) from exc

    def manual_stop(self, run):
        self.load(run)
        if self.r["cancel_requested"] and self.r["phase"] == "cancelling" and self.r["hold"] != MANUAL_HOLD:
            self.r["hold"] = MANUAL_HOLD
            self.event("reconciliation", "stop", uuid4().hex, outcome="held", reason="conflict")

    def needs_stop(self, a):
        worker, tickets, channels = self.worker(self.initial(interrupt=True), takeover=True, stopping=True)
        require(a == worker, "unsafe_stop")
        terminal, releases = self.shutdown_proofs(worker, tickets, channels)
        if "turn" in tickets:
            return bool(worker["turn"]) and not terminal
        return bool(worker["thread"]) and "slot" not in releases

    def _target(self):
        """Recover a receipted local thread or remote turn without forward authority."""
        require(self.r["cancel_requested"] and self.r["phase"] == "cancelling"
                and self.r["attempt"] == 1 and self.r["hold"] != MANUAL_HOLD, "unsafe_stop")
        worker = self.attempt()
        if not self.needs_stop(worker):
            return None
        remote = bool(worker["turn"])
        binding = encode(dict(target="turn" if remote else "local", profile=self.scope.profile.model_dump()))
        return dict(launch=worker["launch"], thread=worker["thread"], turn=worker["turn"],
                    connection=worker["connection"], binding=binding)

    def stop(self):
        # A calls this inside receipt() and fence(), before writing their
        # respective events. Wait for the proof, still in that same transaction.
        if (self.deferring_stop or self.r["attempt"] != 1 or self.r["phase"] != "cancelling"
                or self.r["hold"] == MANUAL_HOLD):
            return
        try:
            target = self._target()
        except DeskError:
            self.manual_stop(self.run)
            return
        if not target:
            return
        prior = self.db.execute("""SELECT 1 FROM run_events WHERE run=? AND
            json_extract(audit,'$.operation')='stop'""", (self.run,)).fetchone()
        existing = self.db.execute("SELECT id FROM run_effects WHERE run=? AND operation='stop'",
                                   (self.run,)).fetchone()
        if prior or existing:
            if not (prior and existing):
                self.manual_stop(self.run)
            return
        super().stop()
        row = one(self.db, "SELECT id,connection FROM run_effects WHERE run=? AND operation='stop'", self.run)
        self.event("intent", "stop", row["id"], effect=row["id"],
                   data={"stop_plan": digest([self.run, row["id"], row["connection"], target])})

    def check_stop(self, run, effect, ticket=None):
        self.load(run)
        try:
            target = self._target()
            require(target, "unsafe_stop")
            row = one(self.db, "SELECT * FROM run_effects WHERE id=? AND run=?", effect, run)
            connection = row["connection"]
            require(row["operation"] == "stop" and row["attempt"] == row["ordinal"] == 1
                    and row["epoch"] == self.epoch and row["binding"] == target["binding"]
                    and row["receipt"] is None and target["connection"] in (None, connection), "unsafe_stop")
            plan = digest([run, effect, connection, target])
            events = self.db.execute("""SELECT kind,cause,metadata FROM run_events WHERE run=?
                AND json_extract(audit,'$.operation')='stop' AND kind IN ('intent','dispatch')
                ORDER BY sequence""", (run,)).fetchall()
            require(len(events) == (2 if ticket else 1) and events[0][:2] == ("intent", effect)
                    and json.loads(events[0]["metadata"])["stop_plan"] == plan, "unsafe_stop")
            if ticket:
                expected = Ticket(run=run, attempt=1, launch=target["launch"], connection=connection,
                                  epoch=self.epoch, effect=effect, operation="stop", thread=target["thread"],
                                  turn=target["turn"], process=None, binding=target["binding"])
                require(ticket == expected and row["state"] == "sending" and row["audit_state"] == "dispatch"
                        and row["ticket"] == expected.model_dump_json() and self.r["version"] == self.r["exported"]
                        and events[1][:2] == ("dispatch", effect)
                        and json.loads(events[1]["metadata"])["ticket"] == digest(row["ticket"]), "unsafe_stop")
            else:
                require(row["state"] == "pending" and row["ticket"] is None, "unsafe_stop")
        except (DeskError, ValueError, TypeError, KeyError) as exc:
            raise StopDrift(run) from exc
        if target["turn"]:
            self.route("interrupt")
        else:
            require(self.routes.get("worker") and self.routes["worker"].profile == self.scope.profile,
                    "profile_changed")

    def pending(self, effect):
        row = one(self.db, "SELECT run,operation,state FROM run_effects WHERE id=?", effect)
        if row["operation"] != "stop":
            self._guard_channel(row["run"])
        elif row["state"] == "pending":
            self.check_stop(row["run"], effect)
        return super().pending(effect)

    def before_send(self, ticket):
        self._guard_channel(ticket.run)
        super().before_send(ticket)

    def receipt(self, receipt, reconcile):
        if receipt.ticket.operation != "stop":
            self._guard_channel(receipt.ticket.run)
            if not self.r["cancel_requested"] and (self.clock_reset or self.now >= self.r["expires"]):
                self.fence("revoke", "expired")
        self.deferring_stop = True
        super().receipt(receipt, reconcile)
        self.deferring_stop = False
        if self.r["cancel_requested"] and receipt.ticket.operation != "stop":
            self.check_shutdown()
            self.stop()

    def reconnect(self, receipt):
        self._guard_channel(receipt.ticket.run)
        return super().reconnect(receipt)

    def lost(self, ticket, partial):
        result = super().lost(ticket, partial)
        if self.r["hold"] == "submission_uncertain":
            self.event("reconciliation", "recover", ticket.effect, outcome="held",
                       reason="submission_uncertain")
        return result

    def reply(self, choice, **kw):
        reply = dict(run=self.run, code="ok", version=self.r["version"], **kw)
        return self.save(choice, fingerprint(choice), reply, choice.challenge)

    def recover(self, run, grants):
        self.load(run)
        if self.closed():
            return
        if self.r["cancel_requested"]:
            self.check_shutdown()
        if not self.r["cancel_requested"] and not self.retired():
            # Takeover rotates the connection and updates pending effects. Detect
            # contradictory old pins before the rotation could conceal them.
            try:
                self.worker(self.initial(), takeover=True)
            except DeskError as exc:
                self.retire(exc.code)
        super().recover(run, grants)

    def retired(self):
        return self.db.execute("""SELECT 1 FROM run_events WHERE run=? AND
            json_extract(metadata,'$.retired_pilot') IS NOT NULL""", (self.run,)).fetchone()

    def retire(self, reason):
        if not self.retired():
            self.event("outcome", "capture", uuid4().hex, outcome="held", data={"retired_pilot": reason})
            for key in self.artifact_ids():
                self.invalidate(key, reason)

    def forbidden(self, *args, **kw):
        require(False, "pilot_required")

    schedule = remember = approve = retry = forbidden
