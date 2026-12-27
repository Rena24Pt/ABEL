"""One synchronous Run transition under the desk writer. No external calls."""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from abel_core import run_resources as resources
from abel_core.desk_store import DeskError, DeskStore
from abel_core.run_inputs import (Cancel, Create, Decide, Observation, Question, Receipt,
                                  ReviewAgain, Scope, Ticket)

OWNER = "fixture_owner"
POLICY = 1
BLOCKED = ("conflict", "overrun", "gap")


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def require(condition, code="conflict"):
    if not condition:
        raise DeskError(code, "Run transition refused: " + code)


def one(db, sql, *args):
    row = db.execute(sql, args).fetchone()
    require(row is not None, "not_found")
    return dict(row)


class Transition:
    scope_type = Scope

    def __init__(self, db, epoch, now, limits):
        self.db = db
        self.epoch = epoch
        self.now = now
        self.limits = limits
        # BEGIN IMMEDIATE serializes this comparison. Keep rollback protection
        # across restarts without issuing a write on every integrity check.
        last = db.execute("SELECT last_ms FROM run_executor").fetchone()[0]
        self.clock_reset = now < last
        if now > last:
            db.execute("UPDATE run_executor SET last_ms=?", (now,))

    def load(self, run):
        self.run = run
        self.r = one(self.db, "SELECT * FROM runs WHERE id=?", run)
        self.scope = self.scope_type.model_validate_json(self.r["scope"])
        self.key = (run, self.r["attempt"])

    def attempt(self):
        return one(self.db, "SELECT * FROM run_attempts WHERE run=? AND ordinal=?", *self.key)

    def event(self, kind, operation, cause, *, actor="core", effect=None, data=None, role=None, **fields):
        """One ordered immutable event per version, with a separate export projection."""
        r = self.r
        r["version"] += 1
        self.db.execute("""UPDATE runs SET version=:version,phase=:phase,hold=:hold,return_phase=:return_phase,
            grant_digest=:grant_digest,issued=:issued,cancel_requested=:cancel_requested,
            challenge=:challenge,attempt=:attempt,corrections=:corrections,updated=:now WHERE id=:id""",
            dict(r, now=self.now))
        audit = dict(kind=kind, operation=operation, role=role or self.scope.role, effect_id=effect, **fields)
        self.db.execute("INSERT INTO run_events VALUES(?,?,?,?,?,?,?,?,?)",
                        (self.run, r["version"], uuid4().hex, kind, self.now, actor, cause,
                         encode(dict(phase=r["phase"], hold=r["hold"], **(data or {}))), encode(audit)))

    def hold(self, reason):
        if not self.r["cancel_requested"] and self.r["hold"] not in BLOCKED:
            if self.r["phase"] != "held":
                self.r["return_phase"] = self.r["phase"]
            self.r.update(phase="held", hold=reason)

    def issue(self, operation, binding=None):
        card = dict(id=uuid4().hex, run=self.run, project=self.r["project"], owner=OWNER,
                    version=self.r["version"] + 1, expires=min(self.r["expires"], self.now + 300_000),
                    deadline=self.r["expires"], scope=digest(self.scope.model_dump()),
                    scope_version=self.r["scope_version"], policy=POLICY, operation=operation, binding=binding)
        card["digest"] = digest(card)
        self.r["challenge"] = encode(card)
        self.hold("approval")
        return card

    def request(self, intent):
        """The caller is the synthetic owner. No actor field comes from a worker."""
        db = self.db
        fingerprint = digest([type(intent).__name__, intent.model_dump()])
        saved = db.execute("SELECT digest,reply FROM run_requests WHERE actor=? AND request=?",
                           (OWNER, intent.request)).fetchone()
        if saved:
            require(saved[0] == fingerprint)
            return json.loads(saved[1])
        DeskStore._project(db, intent.project)
        consumed = None
        if isinstance(intent, Create):
            require(not self.clock_reset, "clock")
            run = uuid4().hex
            db.execute("""INSERT INTO runs(id,project,owner,phase,scope,scope_version,policy_version,
                          expires,created,updated) VALUES(?,?,?,'ready',?,1,?,?,?,?)""",
                       (run, intent.project, OWNER, encode(intent.scope.model_dump()), POLICY,
                        self.now + intent.scope.duration_ms, self.now, self.now))
            self.load(run)
            card = self.issue("start")
            self.event("intent", "create", intent.request, actor=OWNER, data={"card": card})
        else:
            self.load(intent.run)
            require(self.r["owner"] == OWNER and self.r["project"] == intent.project, "wrong_project")
            if isinstance(intent, Decide):
                prior = db.execute("SELECT reply FROM run_requests WHERE challenge=? AND run=?",
                                   (intent.challenge, self.run)).fetchone()
                if prior:
                    return self.save(intent, fingerprint, dict(json.loads(prior[0]), code="already_decided"))
                consumed = self.decide(intent)
            else:
                require(intent.version == self.r["version"], "stale_version")
                require(not self.r["cancel_requested"], "closed")
                if isinstance(intent, Cancel):
                    self.fence(intent.action, intent.request)
                elif isinstance(intent, ReviewAgain):
                    require(self.scope.role == "reviewer" and self.r["phase"] == "held")
                    if self.r["hold"] == "approval":
                        # Settlement can advance the version while a review card
                        # is open. Only an explicit new request may replace it.
                        old = json.loads(self.r["challenge"] or "{}")
                        require(old.get("operation") == "review" and old["version"] < intent.version)
                    else:
                        require(self.r["hold"] == "fresh_review")
                    a = self.attempt()
                    require(a["outcome"] == "incomplete" and a["ended"] is not None
                            and a["input_digest"] == digest(self.scope.model_dump()))
                    require(self.now < self.r["expires"] and not self.clock_reset, "expired")
                    card = self.issue("review")
                    self.event("intent", "review", intent.request, actor=OWNER, data={"card": card})
                else:
                    require(False, "invalid")
        reply = dict(run=self.run, version=self.r["version"], phase=self.r["phase"], code="ok",
                     challenge=json.loads(self.r["challenge"] or "null"))
        return self.save(intent, fingerprint, reply, consumed)

    def save(self, intent, fingerprint, reply, challenge=None):
        self.db.execute("INSERT INTO run_requests VALUES(?,?,?,?,?,?)",
                        (OWNER, intent.request, fingerprint, self.run, encode(reply), challenge))
        return reply

    def decide(self, intent):
        r = self.r
        issued = self.db.execute("""SELECT metadata FROM run_events WHERE run=?
            AND json_extract(metadata,'$.card.id')=?""", (self.run, intent.challenge)).fetchone()
        require(issued, "unknown_challenge")
        card = json.loads(issued[0])["card"]
        operation = card["operation"]
        if operation == "reply":
            require(card["binding"]["connection"] == self.attempt()["connection"], "stale_connection_epoch")
        require(r["version"] == intent.version == card["version"], "stale_version")
        require(r["challenge"] == encode(card) and intent.digest == card["digest"]
                and digest({k: v for k, v in card.items() if k != "digest"}) == card["digest"])
        require(not self.clock_reset and self.now < card["expires"], "expired")
        require(r["policy_version"] == card["policy"] == POLICY and card["owner"] == OWNER
                and r["scope_version"] == card["scope_version"] and r["expires"] == card["deadline"]
                and card["scope"] == digest(self.scope.model_dump()) and not r["cancel_requested"], "revoked")
        r["challenge"] = None
        if operation == "reply":
            binding = dict(card["binding"], yes=intent.yes, expires=card["expires"])
            self.queue("reply", binding)
        elif intent.yes:
            r.update(issued=self.now, grant_digest=card["digest"], attempt=r["attempt"] + 1,
                     phase="dispatching", hold=None, return_phase=None)
            self.key = (self.run, r["attempt"])
            self.db.execute("""INSERT INTO run_attempts(run,ordinal,role,identity,generation,input_digest,
                launch,connection,state,started) VALUES(?,?,?,?,?,?,?,?,'reserved',?)""",
                (*self.key, self.scope.role, "fake_" + self.scope.role, self.epoch, card["scope"],
                 uuid4().hex, uuid4().hex, self.now))
            resources.reserve(self.db, *self.key, self.scope, self.limits, self.now)
            self.queue("thread" if self.scope.transport == "structured" else "launch")
        else:
            r.update(phase="failed", hold="declined", cancel_requested=1)
        self.event("decision", operation, intent.request, actor=OWNER, data={"card": card, "yes": intent.yes},
                   asked=True, granted=intent.yes)
        return card["id"]

    def queue(self, operation, binding=None):
        a = self.attempt()
        ordinal = 1
        if operation == "reply":
            ordinal += self.db.execute("""SELECT count(*) FROM run_effects
                WHERE run=? AND attempt=? AND operation='reply'""", self.key).fetchone()[0]
            require(ordinal <= 16, "full")
        self.db.execute("""INSERT INTO run_effects(id,run,attempt,operation,ordinal,expected,epoch,
            connection,binding,state) VALUES(?,?,?,?,?,?,?,?,?,'pending')""",
            (uuid4().hex, *self.key, operation, ordinal, self.r["version"] + 1, self.epoch,
             a["connection"] or uuid4().hex, encode(binding) if binding else None))

    @staticmethod
    def needs_stop(a):
        # A local exit proves nothing about the remote turn. Conversely a
        # process or thread alone is no longer a stop target after exit.
        if a["turn"]:
            return not a["outcome"]
        return a["ended"] is None and bool(a["process"] or a["thread"])

    def stop(self):
        a = self.attempt()
        if not self.needs_stop(a):
            return
        # A thread is not a turn. Save the single interrupt for the late turn.
        if not a["turn"] and self.db.execute("""SELECT 1 FROM run_effects WHERE run=? AND attempt=?
            AND operation='turn' AND state IN ('sending','submission_uncertain')""", self.key).fetchone():
            return
        if not self.db.execute("""SELECT 1 FROM run_effects WHERE run=? AND attempt=?
                                  AND operation='stop'""", self.key).fetchone():
            self.queue("stop")

    def fence(self, action, cause):
        self.r.update(cancel_requested=1, phase="cancelling", hold=action, return_phase=None,
                      challenge=None, grant_digest=None)
        db = self.db
        if self.r["attempt"]:
            db.execute("""UPDATE run_effects SET state='withdrawn' WHERE run=? AND attempt=?
                          AND state='pending' AND operation!='stop'""", self.key)
            db.execute("""UPDATE run_reservations SET state='quarantined' WHERE run=? AND attempt=?
                          AND kind='checkout' AND state='reserved'""", self.key)
            sent = db.execute("""SELECT 1 FROM run_effects WHERE run=? AND attempt=?
                                 AND state!='withdrawn'""", self.key).fetchone()
            if not sent:
                # Only this branch proves that no effect crossed the send boundary.
                for kind in ("slot", "checkout", "quota"):
                    resources.release(db, self.key, kind, "never_sent")
                resources.settle(db, self.key, 0, "never_sent", self.now)
                db.execute("""UPDATE run_attempts SET state='interrupted',ended=?,outcome='interrupted'
                              WHERE run=? AND ordinal=?""", (self.now, *self.key))
            else:
                self.stop()
        self.finish()
        self.event("intent", action, cause, actor=OWNER if action != "revoke" else "core")

    def finish(self):
        """Terminal state, process exit and checkout reconciliation are independent facts."""
        if self.r["attempt"]:
            a = self.attempt()
            if a["ended"] is None or (not a["outcome"] and self.r["hold"] != "abandon"):
                return
            if self.db.execute("""SELECT 1 FROM run_reservations WHERE run=? AND attempt=?
                                  AND kind='checkout' AND state!='released'""", self.key).fetchone():
                return
        if self.r["cancel_requested"]:
            self.r.update(phase="failed" if self.r["hold"] == "abandon" else "cancelled")
        elif self.r["hold"] in BLOCKED:
            return
        elif a["outcome"] == "incomplete" and self.scope.role == "reviewer":
            self.hold("fresh_review")
        elif a["outcome"] == "completed":
            self.r.update(phase="collecting", hold=None, return_phase=None)
        else:
            self.hold("interrupted")

    def pending(self, effect):
        e = one(self.db, "SELECT * FROM run_effects WHERE id=?", effect)
        self.load(e["run"])
        require(e["state"] == "pending" and e["attempt"] == self.r["attempt"], "not_pending")
        require(e["epoch"] == self.epoch, "stale_executor")
        if e["operation"] != "stop":
            require(self.r["version"] == e["expected"], "stale_version")
        return e

    def intent(self, effect):
        """Give even a follow-up turn or a stop its own durable pre-send audit ID."""
        e = self.pending(effect)
        if e["audit_state"] == "pending":
            self.event("intent", e["operation"], effect, effect=effect)
            self.db.execute("UPDATE run_effects SET expected=? WHERE id=?", (self.r["version"], effect))

    def grant_matches(self, a):
        grant = self.db.execute("""SELECT metadata FROM run_events WHERE run=? AND kind='decision'
            AND json_extract(metadata,'$.card.digest')=?""", (self.run, self.r["grant_digest"])).fetchone()
        if not grant:
            return False
        decision = json.loads(grant[0])
        card = decision["card"]
        return (decision["yes"] is True and card["operation"] in ("start", "review")
                and card["policy"] == self.r["policy_version"] == POLICY
                and card["scope"] == a["input_digest"] == digest(self.scope.model_dump())
                and card["deadline"] == self.r["expires"] and card["scope_version"] == self.r["scope_version"])

    def sending(self, effect):
        """The only path to a call. No ticket escapes until this transaction commits."""
        e = self.pending(effect)
        a = self.attempt()
        op = e["operation"]
        require(e["audit_state"] == "intent", "audit_pending")
        require(self.r["exported"] == self.r["version"], "audit_pending")
        if op != "stop":
            require(e["connection"] == a["connection"], "stale_connection_epoch")
            require(not self.r["cancel_requested"] and self.grant_matches(a), "revoked")
            if self.clock_reset or self.now >= self.r["expires"]:
                self.fence("revoke", "clock" if self.clock_reset else "expired")
                return None
            require(resources.reserved(self.db, self.key, self.scope, self.limits), "reservation_lost")
            require(resources.affordable(self.db, self.run, self.scope, self.limits, self.now,
                                         additional=0), "budget_exceeded")
            if op == "reply":
                require(self.now < json.loads(e["binding"])["expires"], "expired")
                require(not a["outcome"] and self.r["hold"] == "approval")
            else:
                require(self.r["phase"] == "dispatching" and a["ended"] is None)
                require(op != "turn" or a["thread"] is not None, "missing_thread")
                self.db.execute("UPDATE run_attempts SET state='launching' WHERE run=? AND ordinal=?", self.key)
                self.db.execute("""UPDATE run_reservations SET state='uncertain_reserved'
                                   WHERE run=? AND attempt=? AND kind='money' AND state='reserved'""", self.key)
        else:
            require(self.r["cancel_requested"] and self.needs_stop(a))
        ticket = Ticket(run=self.run, attempt=a["ordinal"], epoch=self.epoch, effect=effect,
                        connection=e["connection"], operation=op, binding=e["binding"],
                        launch=a["launch"], thread=a["thread"], turn=a["turn"], process=a["process"])
        self.db.execute("UPDATE run_effects SET state='sending',ticket=? WHERE id=?",
                        (ticket.model_dump_json(), effect))
        self.event("dispatch", op, effect, effect=effect)
        return ticket

    def match(self, ticket, reconcile, *, usage=False):
        self.load(ticket.run)
        e = one(self.db, "SELECT * FROM run_effects WHERE id=? AND run=?", ticket.effect, self.run)
        require(e["ticket"], "wrong_delivery")
        original = Ticket.model_validate_json(e["ticket"])
        require(ticket.attempt == self.r["attempt"] or (usage and reconcile), "stale_attempt")
        self.key = (ticket.run, ticket.attempt)
        a = self.attempt()
        observed = original.model_copy(update={"connection": a["connection"], "epoch": self.epoch})
        require(original == ticket or (e["state"] == "received" and observed == ticket), "wrong_delivery")
        require(reconcile or ticket.epoch == self.epoch, "stale_executor")
        require(reconcile or ticket.operation == "stop" or ticket.connection == a["connection"],
                "stale_connection_epoch")
        return e

    def deliveries_resolved(self):
        return not self.db.execute("""SELECT 1 FROM run_effects WHERE run=? AND attempt=?
            AND state NOT IN ('received','withdrawn')""", self.key).fetchone()

    def reconnect(self, receipt):
        """A trusted fixture must prove the exact stored turn before resubscribing."""
        t = receipt.ticket
        e = self.match(t, True)
        require(t.operation == "turn" and e["receipt"] == receipt.model_dump_json(), "wrong_delivery")
        a = self.attempt()
        require(self.r["hold"] in ("restart", "disconnected") and not a["outcome"]
                and a["ended"] is None and not self.r["cancel_requested"]
                and self.deliveries_resolved(), "closed")
        require(self.now < self.r["expires"] and not self.clock_reset, "expired")
        require(self.grant_matches(a), "revoked")
        connection = uuid4().hex
        self.db.execute("UPDATE run_attempts SET connection=? WHERE run=? AND ordinal=?",
                        (connection, *self.key))
        self.r.update(phase="working", hold=None, return_phase=None)
        self.event("reconciliation", "recover", t.effect, effect=t.effect, outcome="received")
        return t.model_copy(update={"connection": connection, "epoch": self.epoch})

    def reconcile(self, receipt):
        """Only return observation access to a proven, still active turn."""
        self.receipt(receipt, True)
        t = receipt.ticket
        if t.operation != "turn" or self.r["phase"] != "working" or self.r["cancel_requested"]:
            return None
        a = self.attempt()
        if (a["connection"] and a["turn"] == receipt.identity and a["ended"] is None
                and not a["outcome"] and self.r["grant_digest"] and self.now < self.r["expires"]
                and not self.clock_reset):
            return t.model_copy(update={"connection": a["connection"], "epoch": self.epoch})
        return None

    def uncertain(self, effect):
        e = one(self.db, "SELECT * FROM run_effects WHERE id=?", effect)
        self.load(e["run"])
        if e["state"] != "sending":
            return
        self.db.execute("UPDATE run_effects SET state='submission_uncertain' WHERE id=?", (effect,))
        self.hold("submission_uncertain")
        self.event("reconciliation", e["operation"], effect, effect=effect,
                   outcome="held", reason="submission_uncertain")

    def receipt(self, receipt: Receipt, reconcile):
        t = receipt.ticket
        e = self.match(t, reconcile)
        op = t.operation
        identity = receipt.identity
        require(bool(identity) == (op in ("thread", "turn", "launch")), "missing_identity")
        if e["state"] == "received":
            require(e["receipt"] == receipt.model_dump_json())
            return
        require(e["state"] in ("sending", "submission_uncertain"), "not_sending")
        if e["state"] == "submission_uncertain":
            require(reconcile and self.scope.transport == "structured", "submission_uncertain")
        a = self.attempt()
        if op == "turn":
            require(a["thread"] == t.thread and t.thread is not None)
        self.db.execute("UPDATE run_effects SET state='received',receipt=? WHERE id=?",
                        (receipt.model_dump_json(), t.effect))
        if op in ("thread", "turn", "launch"):
            column = {"thread": "thread", "turn": "turn", "launch": "process"}[op]
            self.db.execute(f"UPDATE run_attempts SET {column}=? WHERE run=? AND ordinal=?",
                            (identity, *self.key))
        if self.r["cancel_requested"]:
            if op != "stop":
                self.stop()
        elif self.clock_reset or self.now >= self.r["expires"]:
            self.fence("revoke", "expired")
        elif op == "reply":
            # Confirmation proves delivery on the old connection only. After
            # takeover, require a separate turn proof before resubscribing.
            if (a["ended"] is None and not a["outcome"] and not self.r["challenge"]
                    and self.r["hold"] in ("approval", "submission_uncertain")
                    and self.deliveries_resolved() and self.grant_matches(a)):
                if t.epoch == self.epoch and a["connection"] == t.connection:
                    self.r.update(phase="working", hold=None, return_phase=None)
                elif self.r["hold"] == "submission_uncertain":
                    self.hold("restart")
        elif a["ended"] is None and not a["outcome"] and self.r["hold"] not in BLOCKED:
            if reconcile and a["connection"] is None and op in ("thread", "turn"):
                self.db.execute("UPDATE run_attempts SET connection=? WHERE run=? AND ordinal=?",
                                (uuid4().hex, *self.key))
            if op == "thread":
                self.r.update(phase="dispatching", hold=None, return_phase=None)
                self.queue("turn")
            elif op in ("turn", "launch"):
                self.r.update(phase="working", hold=None, return_phase=None)
                self.db.execute("UPDATE run_attempts SET state='active' WHERE run=? AND ordinal=?", self.key)
        self.event("reconciliation" if reconcile else "outcome", op, t.effect, actor="fixture",
                   effect=t.effect, outcome="received", data={"identity": identity})

    def question(self, q: Question):
        e = self.match(q.ticket, False)
        a = self.attempt()
        require(e["state"] == "received" and q.ticket.operation == "turn" and a["turn"])
        require(self.r["phase"] == "working" and not self.r["cancel_requested"], "closed")
        binding = dict(launch=a["launch"], connection=a["connection"], thread=a["thread"],
                       turn=a["turn"], rpc=q.rpc, item=q.item, operation=q.operation)
        require(not self.db.execute("""SELECT 1 FROM run_events WHERE run=?
            AND json_extract(metadata,'$.card.binding.connection')=?
            AND json_extract(metadata,'$.card.binding.rpc')=?""",
            (self.run, a["connection"], q.rpc)).fetchone(), "already_decided")
        card = self.issue("reply", binding)
        self.event("intent", "reply", q.ticket.effect, actor="fixture", data={"card": card})
        return card

    def disconnect(self):
        self.db.execute("""UPDATE run_effects SET state='withdrawn' WHERE run=? AND attempt=?
                           AND state='pending' AND operation='reply'""", self.key)
        self.db.execute("UPDATE run_attempts SET connection=NULL WHERE run=? AND ordinal=?", self.key)
        self.db.execute("""UPDATE run_effects SET state='submission_uncertain' WHERE run=? AND attempt=?
                           AND state='sending' AND operation='reply'""", self.key)
        self.r["challenge"] = None
        self.hold("disconnected")

    def observe(self, obs: Observation, reconcile):
        t = obs.ticket
        e = self.match(t, reconcile, usage=obs.kind == "settle")
        a = self.attempt()
        kind = obs.kind
        saved = self.db.execute("""SELECT metadata FROM run_events WHERE run=?
            AND json_extract(metadata,'$.event')=?""", (self.run, obs.event)).fetchone()
        data = dict(event=obs.event, observation=digest(obs.model_dump()), partial=obs.partial)
        if saved:
            require(json.loads(saved[0])["observation"] == data["observation"])
            return
        require(t.operation in ("turn", "launch", "thread"))
        require(t.operation != "thread" or not a["turn"], "wrong_delivery")
        require((obs.cents is not None) == (kind == "settle"))
        require(not obs.partial or kind in ("completed", "failed", "incomplete", "interrupted"))
        target = a["turn"] or a["process"] or a["thread"]
        require(obs.target == target, "wrong_delivery")
        if (not self.r["cancel_requested"] and self.r["attempt"] == t.attempt and a["ended"] is None
                and (self.clock_reset or self.now >= self.r["expires"])):
            self.fence("revoke", "clock" if self.clock_reset else "expired")
        if kind == "settle":
            require(t.operation in ("turn", "launch") and e["state"] != "pending")
            if not resources.settle(self.db, self.key, obs.cents, obs.event, self.now):
                return
            if obs.cents > self.scope.maximum:
                self.hold("overrun")
            elif t.attempt < self.r["attempt"]:
                # Only carry a current pending effect across this accounting-only
                # event. Never repair an already stale version or an owner card.
                self.db.execute("""UPDATE run_effects SET expected=expected+1
                    WHERE run=? AND attempt=? AND epoch=? AND state='pending' AND expected=?""",
                    (self.run, self.r["attempt"], self.epoch, self.r["version"]))
            self.event("usage", "settle", t.effect, effect=t.effect, data=data, cents=obs.cents)
            return
        outcome = "held"
        if kind == "gap":
            self.hold("gap")
            self.r["challenge"] = None
        elif kind == "disconnected":
            require(not reconcile and a["ended"] is None)
            self.disconnect()
        elif kind == "exit":
            if a["ended"] is not None:
                return
            self.db.execute("UPDATE run_attempts SET ended=? WHERE run=? AND ordinal=?", (self.now, *self.key))
            resources.release(self.db, self.key, "slot", obs.event)
            self.db.execute("""UPDATE run_effects SET state='withdrawn' WHERE run=? AND attempt=?
                               AND state='pending' AND (operation!='stop' OR ?)""",
                            (*self.key, not a["turn"] or bool(a["outcome"])))
            self.r["challenge"] = None
            self.hold("exit")
            outcome = "released"
        elif kind == "writers_gone":
            require(a["ended"] is not None, "still_running")
            resources.release(self.db, self.key, "checkout", obs.event)
            outcome = "released"
        else:
            thread_only = (t.operation == "thread" and kind == "interrupted" and self.r["cancel_requested"]
                           and not self.db.execute("""SELECT 1 FROM run_effects WHERE run=? AND attempt=?
                               AND operation='turn' AND state!='withdrawn'""", self.key).fetchone())
            require(e["state"] == "received" and (t.operation in ("turn", "launch") or thread_only),
                    "missing_turn")
            if a["outcome"]:
                if a["outcome"] == kind:
                    return
                self.hold("conflict")
                self.event("reconciliation", "observe", t.effect, effect=t.effect, data=data,
                           outcome="held", reason="conflict")
                return
            self.r["challenge"] = None
            self.db.execute("""UPDATE run_effects SET state='withdrawn' WHERE run=? AND attempt=?
                               AND state='pending' AND (operation='reply' OR (operation='stop' AND ?))""",
                            (*self.key, bool(a["turn"])))
            state = "returned" if kind == "completed" else "interrupted" if kind == "interrupted" else "failed"
            self.db.execute("""UPDATE run_attempts SET outcome=?,state=? WHERE run=? AND ordinal=?""",
                            (kind, state, *self.key))
            self.hold("awaiting_exit")
            outcome = kind
        self.finish()
        self.event("reconciliation" if reconcile else "outcome", "observe", t.effect,
                   actor="fixture", effect=t.effect, data=dict(data, observation_kind=kind), outcome=outcome)

    def recover(self, run, grants):
        self.load(run)
        if not self.r["attempt"]:
            return
        for e in self.db.execute("SELECT id FROM run_effects WHERE run=? AND state='sending'", (run,)).fetchall():
            self.uncertain(e[0])
        a = self.attempt()
        if self.r["cancel_requested"]:
            self.stop()
            self.db.execute("""UPDATE run_effects SET epoch=? WHERE run=? AND state='pending'
                               AND operation='stop'""", (self.epoch, run))
            return
        revoked = self.clock_reset or self.now >= self.r["expires"] or self.r["grant_digest"] not in grants
        if a["ended"] is not None:
            # Local exit can precede the remote receipt or its terminal status.
            if revoked and not a["outcome"] and self.db.execute("""SELECT 1 FROM run_effects
                    WHERE run=? AND attempt=? AND operation='turn'
                    AND state IN ('received','submission_uncertain')""", self.key).fetchone():
                self.fence("revoke", "restart")
            return
        if revoked:
            self.fence("revoke", "restart")
            return
        # A previous connection cannot carry a permission across a takeover.
        self.disconnect()
        self.db.execute("UPDATE run_attempts SET connection=? WHERE run=? AND ordinal=?",
                        (uuid4().hex, *self.key))
        pending = self.db.execute("""SELECT id FROM run_effects WHERE run=? AND attempt=?
                                     AND state='pending'""", self.key).fetchone()
        if pending and self.r["hold"] not in BLOCKED:
            self.r.update(phase="dispatching", hold=None, return_phase=None)
            self.db.execute("UPDATE run_effects SET epoch=?,connection=?,expected=? WHERE id=?",
                            (self.epoch, self.attempt()["connection"], self.r["version"] + 1, pending[0]))
        elif self.db.execute("""SELECT 1 FROM run_effects WHERE run=? AND attempt=?
                                AND state='submission_uncertain'""", self.key).fetchone():
            self.hold("submission_uncertain")
        else:
            self.hold("restart")
        self.event("reconciliation", "recover", "restart", outcome="pending" if pending else "held",
                   reason="restart")
