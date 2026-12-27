"""Fixture-only v4. Artifact references and publication holds share the Run writer."""

import json
from uuid import uuid4

from abel_core import run_resources
from abel_core.run_adapters import AdapterTransition
from abel_core.run_evidence import Assignment
from abel_core.run_state import OWNER, digest, encode, one, require
from abel_core.run_storage import sha


def _owner_decision(row, data):
    return OWNER, True


def _consistent(row, history, attempt, executor, authority=_owner_decision):
    """Derive one effect's state in event order before consulting its projection."""
    state = mark = reason = epoch = receipt_hash = None
    retryable = False
    effect = row["id"]
    for kind, actor, metadata, audit in history:
        data = json.loads(metadata)
        audit = json.loads(audit)
        if audit["kind"] != kind or audit["effect_id"] != effect:
            return False
        if kind == "decision":
            expected, asked = authority(row, data)
            if actor != expected or audit["asked"] is not asked or audit["granted"] is not True:
                return False
            if state is None:
                if "retry_of" in data:
                    return False
                mark = data["approved"]
            elif not retryable or data.get("retry_of") != effect or data["approved"] != mark:
                return False
            state, reason, retryable = "pending", None, False
        elif kind == "dispatch" and state == "pending" and actor == "core":
            epoch = data["epoch"]
            if type(epoch) is not int or not 0 < epoch <= executor:
                return False
            state = "sending"
        elif kind == "outcome" and actor == "core":
            if data["epoch"] != epoch or type(data["epoch"]) is not type(epoch):
                return False
            target = data["delivery"]
            if target in ("held", "withdrawn"):
                if state != "pending" and not (state == "sending" and target == "held"):
                    return False
                reason = data["problem"]
                if (audit["outcome"] != target or data["before_channel"] is not True
                        or not isinstance(reason, str) or not reason):
                    return False
                if target == "withdrawn" and reason not in ("expired", "revoked"):
                    return False
                retryable = state == "pending" and target == "held" and reason == "git_busy"
                if data.get("unsent_busy", False) is not retryable:
                    return False
            elif state == "sending" and target in ("received", "uncertain"):
                if audit["outcome"] != ("received" if target == "received" else "held"):
                    return False
                if target == "received":
                    receipt_hash = data["receipt_hash"]
            else:
                return False
            state = target
        else:
            return False

    if (row["state"] != state or row["epoch"] != epoch or row["reason"] != reason
            or row["attempt"] != attempt or type(row["binding"]) is not str
            or sha(row["binding"].encode()) != mark or row["fingerprint"] != mark):
        return False
    binding = json.loads(row["binding"])
    selection = binding["selection"]
    if (binding["run"], binding["attempt"], selection["expires"]) != (row["run"], attempt, row["expires"]):
        return False
    if state == "received":
        receipt = row["receipt"]
        return (type(receipt) is str and sha(receipt.encode()) == receipt_hash
                and json.loads(receipt) == dict(effect=effect, packet=mark, recipient=selection["recipient"]))
    return row["receipt"] is None


def catalog(db):
    # Phase A and B have distinct assignment contracts despite sharing v3.
    # Refuse the wrong fixture before committing a step.
    for phase, scope in db.execute("SELECT phase,scope FROM runs"):
        require("profile" in json.loads(scope), "wrong_fixture")
        require(phase in ("collecting", "cancelled", "failed"), "finish_phase_b")
        require(Assignment.model_validate_json(scope).role == "worker", "wrong_fixture")
    # Only the migration can attest to an existing, quiescent B assignment.
    # A missing hold is never sufficient evidence of a report-only Run.
    db.execute("""CREATE TABLE report_imports(
        run TEXT PRIMARY KEY, attempt INTEGER NOT NULL, grant_digest TEXT NOT NULL,
        FOREIGN KEY(run,attempt) REFERENCES run_attempts(run,ordinal))""")
    db.execute("""INSERT INTO report_imports SELECT id,attempt,grant_digest FROM runs
                  WHERE phase='collecting' AND grant_digest IS NOT NULL""")
    db.execute("""CREATE TABLE managed_holds(
        run TEXT PRIMARY KEY, attempt INTEGER NOT NULL, checkout TEXT NOT NULL UNIQUE,
        binding TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE,
        FOREIGN KEY(run,attempt) REFERENCES run_attempts(run,ordinal))""")
    db.execute("""CREATE TABLE artifacts(
        id TEXT PRIMARY KEY, run TEXT NOT NULL, attempt INTEGER NOT NULL,
        size INTEGER NOT NULL, manifest TEXT NOT NULL, fingerprint TEXT NOT NULL,
        FOREIGN KEY(run,attempt) REFERENCES run_attempts(run,ordinal))""")
    db.execute("CREATE INDEX evidence_by_run ON artifacts(run,attempt)")
    db.execute("""CREATE TABLE invalidations(
        artifact TEXT PRIMARY KEY REFERENCES artifacts(id), reason TEXT NOT NULL, at INTEGER NOT NULL)""")
    for table in ("report_imports", "managed_holds", "artifacts", "invalidations"):
        for action in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER immutable_{table}_{action} BEFORE {action} ON {table}
                BEGIN SELECT RAISE(ABORT,'Preserve evidence and publication holds'); END""")
    db.execute("""CREATE TABLE deliveries(
        id TEXT PRIMARY KEY, run TEXT NOT NULL, attempt INTEGER NOT NULL,
        binding TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending','withdrawn','sending','received','uncertain','held')),
        epoch INTEGER, receipt TEXT, reason TEXT,
        FOREIGN KEY(run,attempt) REFERENCES run_attempts(run,ordinal))""")


class CatalogTransition(AdapterTransition):
    delivery_authority = staticmethod(_owner_decision)

    def authorized(self, run, *, collecting=True):
        self.load(run)
        require(not self.clock_reset and self.now < self.r["expires"], "expired")
        require(not self.r["cancel_requested"] and self.r["attempt"] and self.grant_matches(self.attempt()),
                "revoked")
        require(self.scope.role == "worker" and self.scope.transport == "structured", "unsupported")
        if collecting:
            a = self.attempt()
            require(not self.db.execute("""SELECT 1 FROM run_events WHERE run=?
                    AND json_extract(metadata,'$.exit_code')!=0""", (run,)).fetchone(), "failed_exit")
            require(self.r["phase"] == "collecting" and not self.r["hold"] and self.deliveries_resolved()
                    and a["outcome"] == "completed" and a["ended"] is not None and a["turn"]
                    and self.db.execute("""SELECT 1 FROM run_reservations WHERE run=? AND attempt=?
                         AND kind='checkout' AND resource=? AND state='released' AND proof IS NOT NULL""",
                                        (*self.key, self.scope.checkout)).fetchone(), "not_ready")
        return self.scope

    def decide(self, intent):
        if intent.yes and not self.r["attempt"]:
            require(not self.db.execute("SELECT 1 FROM managed_holds WHERE checkout=?",
                                        (self.scope.checkout,)).fetchone(), "quarantine")
            # A missing classification is not a fresh allocation. C checkout
            # IDs are single-use, even after B released its writer reservation.
            require(not self.db.execute("""SELECT 1 FROM runs WHERE attempt>0 AND
                    json_extract(scope,'$.checkout')=?""", (self.scope.checkout,)).fetchone(), "quarantine")
        return super().decide(intent)

    def protect(self, run, pins):
        self.authorized(run, collecting=False)
        require(self.r["phase"] in ("dispatching", "collecting"), "not_ready")
        # A previous B fixture may already be quiescent. Never adopt a live checkout.
        if self.r["phase"] == "collecting":
            self.authorized(run)
        else:
            require(not self.db.execute("SELECT 1 FROM run_effects WHERE run=? AND state!='pending'",
                                        (run,)).fetchone(), "busy_folder")
        name = self.scope.checkout
        require(not self.db.execute("""SELECT 1 FROM run_reservations WHERE kind='checkout'
                   AND resource=? AND run!=?""", (name, run)).fetchone(), "busy_folder")
        require(not self.db.execute("SELECT 1 FROM managed_holds WHERE checkout=?", (name,)).fetchone()
                and not self.db.execute("""SELECT 1 FROM run_events WHERE run=? AND
                        json_extract(metadata,'$.protected') IS NOT NULL""", (run,)).fetchone(),
                "quarantine")
        fingerprint = digest([*self.key, name, pins])
        self.db.execute("INSERT INTO managed_holds VALUES(?,?,?,?,?)", (*self.key, name, encode(pins), fingerprint))
        self.event("outcome", "protect", fingerprint, data={"protected": fingerprint, "pins": pins},
                   outcome="received")
        self.db.execute("""UPDATE run_effects SET expected=expected+1 WHERE run=? AND state='pending'
                         AND expected=?""", (run, self.r["version"] - 1))

    def before_send(self, ticket):
        effect = self.match(ticket, False)
        self.authorized(ticket.run, collecting=False)
        require(effect["state"] == "sending" and effect["audit_state"] == "dispatch"
                and effect["expected"] + 1 == self.r["version"] == self.r["exported"], "stale_version")
        require(run_resources.reserved(self.db, self.key, self.scope, self.limits), "reservation_lost")
        self.admission(reserve=False)
        if ticket.operation == "reply":
            require(self.now < json.loads(effect["binding"])["expires"], "expired")
        self.protected(ticket.run)

    def protected(self, run, *, allow_import=False):
        self.load(run)
        row = self.db.execute("SELECT * FROM managed_holds WHERE run=?", (run,)).fetchone()
        if (allow_import and not row and not self.db.execute("""SELECT 1 FROM run_events
                WHERE run=? AND json_extract(metadata,'$.protected') IS NOT NULL""", (run,)).fetchone()
                and self.db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='report_imports'").fetchone()
                and self.db.execute("""SELECT 1 FROM report_imports WHERE run=? AND attempt=?
                    AND grant_digest=?""", (*self.key, self.r["grant_digest"])).fetchone()):
            return None
        require(row and row["attempt"] == self.key[1] and row["checkout"] == self.scope.checkout, "quarantine")
        prior = self.db.execute("""SELECT json_extract(metadata,'$.pins') FROM run_events
            WHERE run=? AND json_extract(metadata,'$.protected')=?""", (run, row["fingerprint"])).fetchone()
        require(prior and prior[0] == row["binding"], "quarantine")
        pins = json.loads(prior[0])
        mark = digest([*self.key, self.scope.checkout, pins])
        require(mark == row["fingerprint"], "quarantine")
        return self.scope.checkout, pins

    def fence(self, action, cause):
        super().fence(action, cause)
        for row in self.delivery_inventory():
            if row["state"] == "pending":
                self.before_channel(row, "withdrawn", "revoked")

    def recover(self, run, grants):
        super().recover(run, grants)
        self.load(run)
        # A local exit can still be waiting for writer proof. It must not
        # become collectable later under a grant absent at takeover.
        if (not self.r["cancel_requested"] and self.attempt()["ended"] is not None and
                (self.clock_reset or self.now >= self.r["expires"] or self.r["grant_digest"] not in grants)):
            self.fence("revoke", "restart")
        self.expire()
        for row in self.delivery_inventory():
            if row["state"] == "sending":
                self.result(row["id"], None)

    def expire(self):
        for row in self.delivery_inventory():
            if row["state"] == "pending" and (self.clock_reset or row["expires"] <= self.now):
                self.before_channel(row, "withdrawn", "expired")

    def record(self, manifest):
        scope = self.authorized(manifest["run"])
        require(manifest["attempt"] == self.key[1] and manifest["expires"] > self.now
                and manifest["scope"] == digest(scope.model_dump()), "expired")
        if manifest["method"] == "tree":
            self.protected(self.run)
            for key in self.artifact_ids():
                if not self.invalidated(key) and self.manifest(key)["method"] == "tree":
                    self.invalidate(key, "superseded")
        mark = digest(manifest)
        self.db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",
                        (manifest["id"], *self.key, manifest["size"], encode(manifest), mark))
        self.event("outcome", "capture", manifest["id"], data={"manifest": mark}, outcome="received")

    def artifact_ids(self):
        return [r[0] for r in self.db.execute("""SELECT id FROM artifacts WHERE run=?
            UNION SELECT cause FROM run_events WHERE run=? AND json_extract(metadata,'$.manifest') IS NOT NULL""",
            (self.run, self.run))]

    def producer(self, key):
        """C has one worker. Later fixtures retain its ordinal per reference."""
        return self.key[1]

    def manifest(self, key):
        # Authenticate the original canonical string against the immutable event
        # before decoding or indexing any part of an untrusted catalog row.
        event = self.db.execute("""SELECT json_extract(metadata,'$.manifest') FROM run_events
            WHERE run=? AND cause=? AND json_extract(metadata,'$.manifest') IS NOT NULL""",
            (self.run, key)).fetchone()
        attempt = self.producer(key)
        row = self.db.execute("SELECT * FROM artifacts WHERE id=? AND run=? AND attempt=?",
                              (key, self.run, attempt)).fetchone()
        require(event or row, "not_found")
        require(event and row and type(row["manifest"]) is str
                and sha(row["manifest"].encode()) == row["fingerprint"] == event[0], "corrupt")
        m = json.loads(row["manifest"])
        require(m["id"] == key and m["run"] == self.run and m["attempt"] == attempt
                and m["scope"] == digest(self.scope.model_dump()) and m["size"] == row["size"], "corrupt")
        return m

    def invalidated(self, key):
        event = self.db.execute("""SELECT json_extract(metadata,'$.invalidated') FROM run_events
            WHERE run=? AND cause=? AND json_extract(metadata,'$.invalidated') IS NOT NULL""",
            (self.run, key)).fetchone()
        if event:
            return event[0]
        if self.db.execute("SELECT 1 FROM invalidations WHERE artifact=?", (key,)).fetchone():
            return "corrupt"

    def evidence(self, key):
        m = self.manifest(key)
        reason = self.invalidated(key)
        require(not reason, reason)
        require(self.now < m["expires"], "expired")
        return m

    def invalidate(self, key, reason):
        if not self.invalidated(key):
            # A missing catalog row cannot satisfy the foreign key. Its capture
            # event still identifies the lost reference and fences restored rows.
            self.db.execute("""INSERT INTO invalidations SELECT id,?,? FROM artifacts
                               WHERE id=? AND run=?""", (reason, self.now, key, self.run))
            self.event("outcome", "capture", key, data={"invalidated": reason}, outcome="held")
            for row in self.delivery_inventory():
                if row["state"] == "pending" and key in json.loads(row["binding"])["parents"]:
                    self.before_channel(row, "held", reason)
            for child, in self.db.execute("""SELECT id FROM artifacts WHERE run=? AND
                    CASE WHEN json_valid(manifest) THEN
                        EXISTS (SELECT 1 FROM json_each(manifest,'$.parents') WHERE key=?) ELSE 0 END""",
                    (self.run, key)).fetchall():
                self.invalidate(child, "invalid_parent")

    def delivery_inventory(self):
        """Keep contradictory rows and missing effects visible without repairing them."""
        histories = {}
        for effect, *event in self.db.execute("""SELECT cause,kind,actor,metadata,audit FROM run_events
                WHERE run=? AND json_extract(audit,'$.operation')='deliver' ORDER BY sequence""", (self.run,)):
            histories.setdefault(effect, []).append(event)
        rows = {r["id"]: dict(r) for r in self.db.execute(
            "SELECT * FROM deliveries WHERE run=? ORDER BY rowid", (self.run,))}
        result = []
        for key in histories | rows:
            try:
                valid = _consistent(rows[key], histories[key], self.producer(key), self.epoch,
                                    self.delivery_authority)
            except (KeyError, TypeError, ValueError, RecursionError):
                valid = False
            result.append(rows[key] if valid else dict(id=key, state="corrupt"))
        return result

    def before_channel(self, row, state, reason):
        """Only for a reconciled pending effect or the local sender before channel entry."""
        effect = row["id"]
        data = dict(delivery=state, epoch=row["epoch"], problem=reason, before_channel=True)
        if row["state"] == "pending" and state == "held" and reason == "git_busy":
            data["unsent_busy"] = True
        require(self.db.execute("""UPDATE deliveries SET state=?,reason=? WHERE id=? AND run=?
            AND state=? AND epoch IS ? AND receipt IS NULL""",
            (state, reason, effect, self.run, row["state"], row["epoch"])).rowcount, "corrupt")
        self.event("outcome", "deliver", effect, effect=effect, data=data, outcome=state)

    def delivery_failed(self, effect, reason, dispatched):
        # A failed attempt to use a forged pending row cannot certify non-exposure.
        for row in self.delivery_inventory():
            if row["id"] == effect and row["state"] == ("sending" if dispatched else "pending"):
                if not dispatched or row["epoch"] == self.epoch:
                    self.before_channel(row, "held", reason)

    def checked_deliveries(self):
        rows = self.delivery_inventory()
        require(all(row["state"] != "corrupt" for row in rows), "corrupt")
        return rows

    def approve(self, packet, shown):
        binding = packet.binding
        self.authorized(binding["run"])
        expires = binding["selection"]["expires"]
        require(self.now < expires and packet.checksum == shown, "stale_preview")
        self.expire()
        rows = self.checked_deliveries()
        for row in rows:
            if row["fingerprint"] == shown:
                return row["id"]
        require(all(row["state"] not in ("sending", "uncertain", "pending") for row in rows), "unresolved")
        effect = uuid4().hex
        self.db.execute("""INSERT INTO deliveries(id,run,attempt,binding,fingerprint,expires,state)
                           VALUES(?,?,?,?,?,?,'pending')""", (effect, *self.key, encode(binding), shown, expires))
        self.event("decision", "deliver", effect, actor=OWNER, effect=effect, asked=True, granted=True,
                   data={"approved": shown})
        return effect

    def approved(self, effect, packet):
        return self.db.execute("""SELECT 1 FROM run_events WHERE run=? AND cause=? AND actor=?
                AND json_extract(metadata,'$.approved')=?""", (self.run, effect, OWNER, packet.checksum)).fetchone()

    def unsent(self, effect, packet):
        self.authorized(packet.binding["run"])
        require(all(row["state"] not in ("sending", "uncertain") for row in self.checked_deliveries()),
                "unresolved")
        require(self.now < packet.binding["selection"]["expires"], "expired")
        require(self.r["exported"] == self.r["version"], "audit_pending")
        require(not self.db.execute("""SELECT 1 FROM run_events WHERE run=? AND cause=?
            AND kind='dispatch'""", (self.run, effect)).fetchone(), "already_sent")
        require(self.approved(effect, packet), "not_approved")
        for key in packet.binding["parents"]:
            self.evidence(key)
        return one(self.db, """SELECT kind,metadata FROM run_events WHERE run=? AND cause=?
                   ORDER BY sequence DESC LIMIT 1""", self.run, effect)

    def retry(self, effect, packet, shown):
        require(packet.checksum == shown, "stale_preview")
        prior = self.unsent(effect, packet)
        require(prior["kind"] == "outcome" and json.loads(prior["metadata"]).get("unsent_busy") is True,
                "not_retryable")
        require(not self.db.execute("""SELECT 1 FROM deliveries WHERE run=?
            AND state IN ('sending','uncertain','pending')""", (self.run,)).fetchone(), "unresolved")
        require(self.db.execute("""UPDATE deliveries SET state='pending',reason=NULL WHERE id=?
                AND run=? AND attempt=? AND state='held' AND reason='git_busy' AND epoch IS NULL
                AND receipt IS NULL AND binding=? AND fingerprint=? AND expires=?""",
                (effect, *self.key, encode(packet.binding), shown, packet.binding["selection"]["expires"])).rowcount,
                "not_retryable")
        self.event("decision", "deliver", effect, actor=OWNER, effect=effect, asked=True, granted=True,
                   data={"approved": shown, "retry_of": effect})
        return effect

    def handoff(self, effect, packet):
        prior = self.unsent(effect, packet)
        require(prior["kind"] == "decision" and json.loads(prior["metadata"]).get("approved") == packet.checksum,
                "not_approved")
        require(self.db.execute("""UPDATE deliveries SET state='sending',epoch=? WHERE id=? AND run=?
            AND attempt=? AND state='pending' AND fingerprint=? AND binding=? AND expires=?
            AND epoch IS NULL AND receipt IS NULL""",
            (self.epoch, effect, *self.key, packet.checksum, encode(packet.binding),
             packet.binding["selection"]["expires"])).rowcount,
            "not_pending")
        self.event("dispatch", "deliver", effect, effect=effect, data={"epoch": self.epoch})

    def access(self, effect, packet):
        self.authorized(packet.binding["run"])
        self.checked_deliveries()
        require(self.db.execute("""SELECT 1 FROM deliveries WHERE id=? AND run=? AND attempt=?
            AND state='sending' AND epoch=? AND expires>? AND fingerprint=?""",
            (effect, *self.key, self.epoch, self.now, packet.checksum)).fetchone(), "expired")
        for key in packet.binding["parents"]:
            self.evidence(key)

    def result(self, effect, reply):
        row = next((r for r in self.delivery_inventory() if r["id"] == effect), None)
        require(row and row["state"] != "corrupt", "corrupt")
        require(row["state"] == "sending", "not_sending")
        state = "received" if reply else "uncertain"
        data = dict(delivery=state, epoch=row["epoch"])
        receipt = reply.model_dump_json() if reply else None
        if receipt:
            data["receipt_hash"] = sha(receipt.encode())
        require(self.db.execute("""UPDATE deliveries SET state=?,receipt=? WHERE id=? AND run=?
            AND state='sending' AND (epoch=? OR ?)""",
            (state, receipt, effect, self.run, self.epoch, reply is None)).rowcount, "not_sending")
        self.event("outcome", "deliver", effect, effect=effect, data=data,
                   outcome="received" if reply else "held")
