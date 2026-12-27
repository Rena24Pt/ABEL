"""Phase D only. One Run, one producing worker at a time, append-only job links."""

import json
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from abel_core import run_resources as resources
from abel_core.run_catalog import CatalogTransition
from abel_core.run_evidence import Assignment, Start
from abel_core.run_inputs import Input, Token
from abel_core.run_review import TARGET
from abel_core.run_state import OWNER, digest, encode, one, require

ATTEMPT_MS = 900_000
ACTIVE_MS = 5_400_000
WAIT_MS = 28_800_000


@dataclass(frozen=True)
class Timing:
    worker: int
    jobs: tuple[int, ...]
    wait: int
    deadline: int

    @property
    def active(self):
        return self.worker + sum(self.jobs)


def timing(db, state, now, intervals, *, collecting=False):
    """Worker time ends at quiescence. Dispatched jobs run until the proven result."""
    first = db.execute("""SELECT at FROM run_events WHERE run=? AND
        json_extract(metadata,'$.phase')='collecting' ORDER BY sequence LIMIT 1""", (state["id"],)).fetchone()
    require(first or not collecting, "not_found")
    deadline = state["expires"]
    worker = 0
    if state["issued"] is not None:
        worker = (first[0] if first else now) - state["issued"]
        if not first:
            deadline = min(deadline, state["issued"] + ATTEMPT_MS)
    jobs = []
    for start, end in intervals:
        jobs.append((end if end is not None else now) - start)
        if end is None:
            deadline = min(deadline, start + ATTEMPT_MS)
    return Timing(worker, tuple(jobs), now - state["created"] - worker - sum(jobs), deadline)


class Mission(Assignment):
    base: Token
    registry: Token
    prerequisite: Token
    human: bool = False


class Begin(Start):
    scope: Mission


class Step(Input):
    run: Token
    artifact: Token
    kind: Literal["verify", "review", "correct"]
    checkout: Token | None = None


@dataclass(frozen=True)
class Allocation:
    role: str
    checkout: str
    maximum: int = 0


def jobs(db):
    db.execute("""CREATE TABLE jobs(
        effect TEXT PRIMARY KEY REFERENCES deliveries(id), run TEXT NOT NULL, job INTEGER NOT NULL,
        producer INTEGER NOT NULL, artifact TEXT NOT NULL REFERENCES artifacts(id),
        kind TEXT NOT NULL, checkout TEXT NOT NULL UNIQUE, UNIQUE(run,job),
        FOREIGN KEY(run,job) REFERENCES run_attempts(run,ordinal),
        FOREIGN KEY(run,producer) REFERENCES run_attempts(run,ordinal))""")
    for action in ("UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER immutable_jobs_{action} BEFORE {action} ON jobs
                    BEGIN SELECT RAISE(ABORT,'Preserve job and checkout history'); END""")


class JobTransition(CatalogTransition):
    scope_type = Mission

    def request(self, intent):
        if isinstance(intent, Begin):
            require(not self.db.execute("SELECT 1 FROM runs").fetchone() or
                    self.db.execute("SELECT 1 FROM run_requests WHERE actor=? AND request=?",
                                    (OWNER, intent.request)).fetchone(), "one_run")
        return super().request(intent)

    def event(self, kind, operation, cause, **kw):
        if operation == "capture" and "manifest" in kw.get("data", {}):
            kw["data"]["producer"] = self.key[1]
        if operation == "deliver":
            if kind == "decision":
                binding = one(self.db, "SELECT binding FROM deliveries WHERE id=?", cause)
                pins = json.loads(binding["binding"])["job"]
                kw["data"].update(producer=self.key[1], job=pins)
                if "retry_of" in kw["data"]:
                    kw["data"]["hold_event"] = self._last_hold(cause)
            else:
                pins = self.decision(cause)
            kw["role"] = TARGET[pins["kind"]].role
        super().event(kind, operation, cause, **kw)

    def decision(self, effect):
        row = one(self.db, """SELECT metadata FROM run_events WHERE run=? AND cause=?
                   AND json_type(metadata,'$.job')='object' ORDER BY sequence LIMIT 1""", self.run, effect)
        return json.loads(row["metadata"])["job"]

    def producer(self, key):
        row = self.db.execute("""SELECT json_extract(metadata,'$.producer') FROM run_events
            WHERE run=? AND cause=? AND json_type(metadata,'$.producer')='integer' LIMIT 1""",
            (self.run, key)).fetchone()
        return row[0] if row else None

    def grant_matches(self, a):
        original = one(self.db, "SELECT * FROM run_attempts WHERE run=? AND ordinal=1", self.run)
        if not super().grant_matches(original):
            return False
        if a["ordinal"] == 1:
            return a == original
        row = self.db.execute("SELECT effect FROM jobs WHERE run=? AND job=? AND kind='correct'",
                              (self.run, a["ordinal"])).fetchone()
        return bool(row and a["input_digest"] == digest(self.decision(row[0])))

    def protected(self, run, *, allow_import=False):
        self.load(run)
        if self.key[1] == 1:
            return super().protected(run)
        job = one(self.db, "SELECT effect,checkout FROM jobs WHERE run=? AND job=? AND kind='correct'", *self.key)
        pins = self.decision(job["effect"])
        require(pins["checkout"] == job["checkout"] and pins["next"]["base"] == self.scope.base, "quarantine")
        return job["checkout"], pins["next"]

    def authorized(self, run, *, collecting=True):
        self.load(run)
        if self.key[1] <= 1:
            scope = super().authorized(run, collecting=collecting)
            if collecting:
                require(self.db.execute("""SELECT 1 FROM run_events e JOIN run_effects t ON t.id=e.cause
                    WHERE e.run=? AND t.run=e.run AND t.attempt=1 AND t.operation='turn'
                    AND json_extract(e.metadata,'$.exit_code')=0""", (run,)).fetchone(), "missing_exit")
            return scope
        require(not self.clock_reset and self.now < self.r["expires"], "expired")
        a = self.attempt()
        require(not self.r["cancel_requested"] and self.grant_matches(a), "revoked")
        name, _ = self.protected(run)
        require(self.r["phase"] == "collecting" and not self.r["hold"] and a["role"] == "worker"
                and a["identity"] == TARGET["correct"].identity and a["outcome"] == "completed"
                and a["ended"] is not None and self.db.execute("""SELECT 1 FROM run_reservations
                    WHERE run=? AND attempt=? AND kind='checkout' AND resource=? AND state='released'
                    AND proof IS NOT NULL""", (*self.key, name)).fetchone(), "not_ready")
        return self.scope

    def history(self):
        """Reconstruct authority from immutable decisions, dispatch and completion events.

        A receipt alone, a missing job, an altered count or an uncertain delivery
        can never become a reason to admit another attempt.
        """
        rows = {r["id"]: r for r in self.checked_deliveries()}
        links = self.db.execute("SELECT * FROM jobs WHERE run=? ORDER BY job", (self.run,)).fetchall()
        require(set(rows) == {j["effect"] for j in links}, "corrupt")
        counts = dict(verify=0, review=0, correct=0)
        worker = 1
        history = []
        for ordinal, link in enumerate(links, 2):
            effect = link["effect"]
            row = rows[effect]
            pins = self.decision(effect)
            kind = pins["kind"]
            a = one(self.db, "SELECT * FROM run_attempts WHERE run=? AND ordinal=?", self.run, ordinal)
            require(link["job"] == ordinal == pins["job"] and link["producer"] == worker == row["attempt"]
                    and link["artifact"] == pins["artifact"] and link["kind"] == kind
                    and link["checkout"] == pins["checkout"] and a["input_digest"] == digest(pins)
                    and a["role"] == TARGET[kind].role and a["identity"] == TARGET[kind].identity
                    and a["thread"] is None and a["turn"] is None and a["process"] is None
                    and json.loads(row["binding"])["job"] == pins, "corrupt")
            events = [json.loads(r[0]) for r in self.db.execute("""SELECT metadata FROM run_events
                     WHERE run=? AND cause=? AND json_extract(audit,'$.operation')=? ORDER BY sequence""",
                     (self.run, effect, kind))]
            require(len(events) <= 2 and bool(events) == (row["epoch"] is not None), "corrupt")
            if events:
                counts[kind] += 1
                require(events[0]["started_job"] == ordinal and events[0]["corrections"] == counts["correct"]
                        and a["started"] == events[0]["start"]
                        and events[0]["epoch"] == row["epoch"] == a["generation"], "corrupt")
            finished = events[1] if len(events) == 2 else None
            require(bool(finished) == (row["state"] == "received"), "corrupt")
            if finished:
                require(finished["finished_job"] == ordinal and a["ended"] == finished["end"]
                        and a["state"] == "returned" and a["outcome"] == "completed"
                        and finished["proof"] == row["fingerprint"], "corrupt")
                releases = dict(self.db.execute("""SELECT kind,proof FROM run_reservations
                    WHERE run=? AND attempt=? AND kind IN ('slot','checkout') AND state='released'""",
                    (self.run, ordinal)))
                require(releases == {"slot": effect, "checkout": effect}, "corrupt")
                if kind == "correct" and finished["status"] == "revised":
                    worker = ordinal
            elif events:
                require(a["ended"] is None and a["state"] == "launching", "corrupt")
            else:
                require(a["ended"] is None and a["state"] == "reserved" and a["outcome"] is None, "corrupt")
            history.append(dict(row=row, pins=pins, start=events[0] if events else None, result=finished))
        require(worker == self.key[1] and counts["correct"] == self.r["corrections"] <= 2
                and counts["verify"] <= 3 and counts["review"] <= 3, "corrupt")
        return history, counts

    def budget(self, history, *, reserve=False):
        intervals = ((j["start"]["start"], j["result"]["end"] if j["result"] else None)
                     for j in history if j["start"])
        used = timing(self.db, self.r, self.now, intervals, collecting=True)
        require(0 <= used.worker <= ATTEMPT_MS and all(0 <= d < ATTEMPT_MS for d in used.jobs), "attempt_limit")
        require(0 <= used.wait < WAIT_MS, "wait_limit")
        require(used.active + (ATTEMPT_MS if reserve else 0) <= ACTIVE_MS, "active_limit")

    def current(self, run, *, effect=None):
        self.authorized(run)
        history, counts = self.history()
        for item in history:
            row = item["row"]
            if row["id"] != effect:
                require(row["state"] == "received", "unresolved")
        self.budget(history)
        return history, counts

    def record(self, manifest):
        history, _ = self.current(manifest["run"])
        require(manifest["method"] == "tree", "wrong_source")
        if history:
            prior = history[-1]
            require(prior["result"]["status"] == "revised" or
                    self.invalidated(prior["pins"]["artifact"]), "decision_required")
        super().record(manifest)

    def _last_hold(self, effect):
        event = one(self.db, """SELECT id,kind,metadata FROM run_events WHERE run=? AND cause=?
                    ORDER BY sequence DESC LIMIT 1""", self.run, effect)
        require(event["kind"] == "outcome" and json.loads(event["metadata"]).get("unsent_busy") is True,
                "not_retryable")
        return event["id"]

    def retry_card(self, effect, packet):
        # C proves a consistent, approved, undispatched delivery. Bind the
        # owner's next decision to the exact immutable proof of contention.
        self.unsent(effect, packet)
        return digest([packet.checksum, effect, self._last_hold(effect)])

    def challenge(self, shown, retry):
        if retry:
            # The original D API used the packet checksum for the first retry.
            # It can only ever name that first hold, even after another conflict.
            first = self.db.execute("""SELECT h.id FROM run_events h JOIN run_events a
                ON a.run=h.run AND a.cause=h.cause AND a.sequence<h.sequence
                WHERE h.cause=? AND json_extract(h.metadata,'$.unsent_busy')=1
                AND json_extract(a.metadata,'$.approved')=? ORDER BY h.sequence LIMIT 1""",
                (retry, shown)).fetchone()
            if first:
                shown = digest([shown, retry, first[0]])
        return digest([shown, retry])

    def saved(self, request, fingerprint, shown, retry):
        row = self.db.execute("SELECT digest,reply FROM run_requests WHERE actor=? AND request=?",
                              (OWNER, request)).fetchone()
        if row:
            require(row[0] == fingerprint)
            return json.loads(row[1])
        prior = self.db.execute("SELECT reply FROM run_requests WHERE challenge=?",
                                (self.challenge(shown, retry),)).fetchone()
        if prior:
            return self.remember(request, fingerprint, dict(json.loads(prior[0]), code="already_decided"), None)

    def remember(self, request, fingerprint, reply, challenge):
        self.db.execute("INSERT INTO run_requests VALUES(?,?,?,?,?,?)",
                        (OWNER, request, fingerprint, reply["run"], encode(reply), challenge))
        return reply

    def schedule(self, packet, shown, request, fingerprint, retry):
        challenge = self.challenge(shown, retry)
        effect = self._reserve_job(packet, shown, retry)
        return self.remember(request, fingerprint, dict(run=self.run, effect=effect, code="ok"), challenge)

    def _reserve_job(self, packet, shown, retry):
        pins = packet.binding["job"]
        if retry:
            require(self.challenge(shown, retry) == digest([self.retry_card(retry, packet), retry]), "stale_preview")
            effect = super().retry(retry, packet, packet.checksum)
        else:
            require(shown == packet.checksum, "stale_preview")
            self.load(pins["run"])
            require(self.r["version"] == pins["version"], "stale_version")
            effect = super().approve(packet, shown)
            job = pins["job"]
            name = pins["checkout"]
            require(name != self.scope.checkout and not self.db.execute(
                "SELECT 1 FROM jobs WHERE checkout=?", (name,)).fetchone(), "quarantine")
            target = TARGET[pins["kind"]]
            self.db.execute("""INSERT INTO run_attempts(run,ordinal,role,identity,generation,input_digest,
                launch,connection,state,started) VALUES(?,?,?,?,?,?,?,?,'reserved',?)""",
                (self.run, job, target.role, target.identity, self.epoch, digest(pins), uuid4().hex,
                 uuid4().hex, self.now))
            self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",
                            (effect, self.run, job, self.key[1], pins["artifact"], pins["kind"], name))
        return effect

    def resources(self, pins, reserve):
        kind = pins["kind"]
        target = TARGET[kind]
        key = self.run, pins["job"]
        allocation = Allocation(target.role, pins["checkout"])
        self.cutover.check(self.now)
        require(self.cutover.boundary == self.scope.boundary, "cutover_changed")
        if reserve:
            resources.reserve(self.db, *key, allocation, self.limits, self.now)
        require(resources.reserved(self.db, key, allocation, self.limits)
                and resources.affordable(self.db, self.run, allocation, self.limits, self.now, additional=0),
                "reservation_lost")
        if kind == "verify":
            return
        adapter = self.routes[target.role]
        adapter.require("submit")
        require(adapter.included_only and self.now < min(adapter.valid_until, adapter.reset)
                and adapter.quota is not None, "quota_unknown")
        bucket = digest([adapter.profile.provider, adapter.profile.account])
        if reserve:
            self.db.execute("""INSERT INTO run_reservations(run,attempt,kind,resource,state,day)
                               VALUES(?,?,'quota',?,'reserved',?)""", (*key, bucket, adapter.reset))
        require(self.db.execute("""SELECT 1 FROM run_reservations WHERE run=? AND attempt=?
                    AND kind='quota' AND resource=? AND state='reserved' AND day=?""",
                    (*key, bucket, adapter.reset)).fetchone() and self.db.execute("""SELECT count(*)
                    FROM run_reservations WHERE kind='quota' AND resource=? AND state!='released'
                    AND day>?""", (bucket, self.now)).fetchone()[0] <= adapter.quota, "quota_exhausted")

    def handoff(self, effect, packet):
        pins = packet.binding["job"]
        history, counts = self.current(packet.binding["run"], effect=effect)
        require(self.db.execute("""SELECT 1 FROM run_events WHERE run=? AND sequence=? AND cause=?
                AND kind='decision' AND json_extract(metadata,'$.approved')=?""",
                (self.run, self.r["version"], effect, packet.checksum)).fetchone(), "stale_version")
        self.budget(history, reserve=True)
        kind = pins["kind"]
        require(counts[kind] < (2 if kind == "correct" else 3), "exhausted")
        self.resources(pins, True)
        super().handoff(effect, packet)
        if kind == "correct":
            self.r["corrections"] += 1
        self.db.execute("""UPDATE run_attempts SET state='launching',started=?,generation=?
                         WHERE run=? AND ordinal=?""", (self.now, self.epoch, self.run, pins["job"]))
        self.db.execute("""UPDATE run_reservations SET state='uncertain_reserved'
            WHERE run=? AND attempt=? AND kind='money'""", (self.run, pins["job"]))
        self.event("dispatch", kind, effect, effect=effect, role=TARGET[kind].role,
                   data=dict(started_job=pins["job"], epoch=self.epoch, start=self.now,
                             corrections=self.r["corrections"],
                             deadline=min(self.r["expires"], self.now + ATTEMPT_MS)))

    def access(self, effect, packet):
        super().access(effect, packet)
        self.current(self.run, effect=effect)
        require(self.r["version"] == self.r["exported"], "audit_pending")
        require(self.db.execute("""SELECT 1 FROM run_events WHERE run=? AND sequence=? AND cause=?
                AND kind='dispatch' AND json_extract(metadata,'$.started_job')=?""",
                (self.run, self.r["version"], effect, packet.binding["job"]["job"])).fetchone(), "stale_version")
        self.resources(packet.binding["job"], False)

    def complete(self, effect, receipt, status, reference):
        """Trusted supervisor has proved local exit and no remaining writers."""
        self.history()
        pins = self.decision(effect)
        kind, ordinal = pins["kind"], pins["job"]
        key = self.run, ordinal
        super().result(effect, receipt)
        if self.r["cancel_requested"]:
            status = "late"
            self.r["phase"] = "cancelled"
        for resource in ("slot", "checkout"):
            resources.release(self.db, key, resource, effect)
        resources.settle(self.db, key, 0, effect, self.now)
        self.db.execute("""UPDATE run_attempts SET state='returned',outcome='completed',ended=?
                         WHERE run=? AND ordinal=?""", (self.now, *key))
        if status == "revised":
            self.invalidate(pins["artifact"], "superseded")
            self.r["attempt"] = ordinal
        self.event("outcome", kind, effect, effect=effect, role=TARGET[kind].role,
                   outcome="completed" if status in ("revised", "pass", "clean") else "held",
                   data=dict(finished_job=ordinal, end=self.now, status=status,
                             proof=receipt.packet, evidence=reference))

    def fence(self, action, cause):
        if self.r["attempt"] <= 1:
            super().fence(action, cause)
        else:
            # The last productive worker has already exited. Do not feed a
            # linked job through A's "never sent a thread" release shortcut.
            self.r.update(cancel_requested=1, phase="cancelled", hold=action, return_phase=None,
                          challenge=None, grant_digest=None)
            self.event("intent", action, cause, actor=OWNER if action != "revoke" else "core")
            for row in self.delivery_inventory():
                if row["state"] == "pending":
                    self.before_channel(row, "withdrawn", "revoked")
        if any(row["state"] in ("sending", "uncertain", "corrupt") for row in self.delivery_inventory()):
            self.r["phase"] = "cancelling"
            self.event("reconciliation", "recover", cause, outcome="held", reason="submission_uncertain")
