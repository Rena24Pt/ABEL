"""An explicitly driven, offline Supervised pilot. No application or provider route."""

import json
from collections.abc import Callable
from contextlib import contextmanager
from uuid import uuid4

from abel_core import run_checks as checks, run_delivery, run_review, run_resources
from abel_core.desk_store import DeskError
from abel_core.run_delivery import Acknowledgement, Pick, Selection
from abel_core.run_jobs import ATTEMPT_MS, Step
from abel_core.run_pilot_state import (EXTRACT, MANUAL_HOLD, Action, Card, Choice, Fixture, Order, Policy, Scope,
                                       StopDrift, WorkerDrift, Writer, card, direct, match, schema, start_summary,
                                       task, terms)
from abel_core.run_pilot_view import Reply, View, project
from abel_core.run_snapshot import collect, confirm_tree, lease
from abel_core.run_state import OWNER, digest, encode, one, require
from abel_core.run_storage import QUOTA, allowed, opaque, read, sha
from abel_core.run_verification import VerificationRuns


def generation(pins, index):
    return digest([pins, index])


class _Desk(VerificationRuns):
    create_type = Order
    scope_type = Scope

    def __init__(self, path, clock, peer, *, fixture, grants=frozenset(), **kwargs):
        self.fixture = Fixture.model_validate(fixture)
        self.peer = peer
        self.grants = frozenset(grants)
        super().__init__(path, clock, self._send, grants=self.grants, **kwargs)
        try:
            for run, in self._do(lambda db: db.execute("SELECT id FROM runs").fetchall()):
                self.position(run)
        except BaseException:
            self.close()
            raise

    def _steps(self):
        return (*super()._steps(), schema)

    def _writer(self, db, now):
        return Writer(db, self.epoch, now, self.limits, self.routes, self.cutover, vault=self._vault)

    def _worker_active(self, tx):
        # A local exit alone cannot stop the initial assignment's clock.
        return tx.r["phase"] not in ("collecting", "accepted")

    def _transition(self, apply):
        try:
            return super()._transition(apply)
        except StopDrift as exc:
            super()._transition(lambda tx: tx.manual_stop(exc.run))
            self.flush(exc.run)
            raise
        except WorkerDrift as exc:
            self._retire(exc.run, exc.code)
            raise

    # No generic owner approval, free-standing registration or second capture interface.
    request = protect = confirm_step = preview_step = freeze = disable = VerificationRuns._unsupported

    def prepare(self, request, policy="step", human=False):
        f = self.fixture
        marks = []
        require(len(set(f.checkouts)) == 3, "quarantine")
        for name, body in zip(f.checkouts, (checks.BASE, checks.BASE, checks.PARTIAL)):
            with lease(self.lab, name, f.base) as pair:
                _, revision, stamp = collect(*pair, checks.PATHS, self.policy)
                checks.inventory(revision)
                require(not any(revision["staged"].values())
                        and revision["layers"]["work"][checks.TASK]["sha"] == sha(body), "stale_candidate")
                marks.append(generation(pair[1], revision["index"]))
                confirm_tree(*pair, revision, stamp)
        return Order(request=request, project=1, scope=Scope(
            **checks.CRITERIA, maximum=0, duration_ms=run_resources.DAY, checkout=f.checkouts[0],
            base=f.base, profile=self.routes["worker"].profile, boundary=self.cutover.boundary,
            human=human, registry=self.registry(), prerequisite=self.prerequisite, policy=policy,
            extract=f.extract, destinations=f.checkouts[1:], generations=tuple(marks), contract=digest(terms())))

    def _pinned(self, scope):
        super()._pinned(scope)
        f = self.fixture
        require(scope.base == f.base and (scope.checkout, *scope.destinations) == f.checkouts
                and scope.extract == f.extract and scope.contract == digest(terms())
                and self.quota == QUOTA and scope.profile == self.routes["worker"].profile
                and scope.boundary == self.cutover.boundary and scope.maximum == 0
                and scope.duration_ms == run_resources.DAY and not scope.resume and scope.transport == "structured"
                and all(getattr(scope, k) == v for k, v in checks.CRITERIA.items()), "profile_changed")

    def order(self, intent):
        require(type(intent) is Order, "invalid")
        intent = Order.model_validate(intent)
        with self._mutex:
            saved = self._transition(lambda tx: tx.replay(intent))
            if saved:
                self.flush(saved["run"])
                return saved
            require(intent.project == 1 and intent == self.prepare(intent.request, intent.scope.policy,
                                                                   intent.scope.human), "wrong_fixture")
            reply = self._commit("requested", lambda tx: tx.request(intent))
            self.flush(reply["run"])
            return reply

    def _extract(self, scope):
        try:
            path = self._source(EXTRACT)
            allowed(self.policy, path, remote=True)
            data, stamp = read(path, 4096)
        except OSError:
            raise DeskError("missing", "Cannot read the selected extract.") from None
        require(data and sha(data) == scope.extract, "changed")
        return data, stamp

    def _initial_packet(self, state, scope, pins, body):
        # C's report import requires a finished producer. This owner input
        # precedes the worker, so seal it separately from produced artifacts.
        run = state["id"]
        key = digest([run, "extract"])[:32]
        manifest = dict(id=key, run=run, attempt=1, role="investigation", producer="owner_selection",
                        provenance="local_picker", scope=digest(scope.model_dump()), method="report",
                        at=state["created"], expires=state["expires"], media="text/plain",
                        revision=dict(source=EXTRACT, source_revision=scope.base), size=len(body),
                        sha256=sha(body), parents={}, parent_digests=[], validation="captured",
                        recipients=[run_review.WORKER.model_dump()])
        self._classify(manifest, body, [], (None, pins))
        selection = Selection(recipient=run_review.WORKER, expires=state["expires"],
                              items=(Pick(artifact=key, layer="report", name="report.txt"),))
        grant = state["grant_digest"] or state["challenge"]["digest"]
        packet = run_delivery.build(run, 1, scope, grant, selection, {key: (manifest, body)}, digest(pins))
        return manifest, packet

    @contextmanager
    def _initial(self, run, ticket=None):
        with self._mutex:
            state = self.inspect(run)
            scope = Scope.model_validate_json(state["scope"])
            self._pinned(scope)
            require(not state["cancel_requested"] and self.clock() < state["expires"], "expired")
            body, identity = self._extract(scope)
            with lease(self.lab, scope.checkout, scope.base) as pair:
                _, revision, stamp = collect(*pair, checks.PATHS, self.policy)
                checks.inventory(revision)
                require(generation(pair[1], revision["index"]) == scope.generations[0]
                        and revision["layers"]["work"][checks.TASK]["sha"] == sha(checks.BASE), "stale_candidate")
                manifest, packet = self._initial_packet(state, scope, pair[1], body)

                def confirm():
                    require(self._extract(scope) == (body, identity), "changed")
                    confirm_tree(*pair, revision, stamp)

                if ticket:
                    def check(tx):
                        tx.before_send(ticket)
                        require(tx.initial()["packet"] == packet.checksum, "authority")
                    self._checked(run, write=check, confirm=confirm)
                yield state, scope, manifest, packet, pair[1], body, confirm

    def starting(self, run, choice=None):
        with self._initial(run) as (state, scope, manifest, packet, pins, body, confirm):
            require(state["attempt"] == 0 and state["hold"] == "approval", "closed")
            summary = start_summary(scope, self.routes, state, state["challenge"]["digest"], packet.checksum)
            preview = card(state, "start", summary, packet.wire)
            require(self.clock() < preview.expires, "expired")
            if choice is None:
                confirm()
                return preview
            match(choice, preview)
            self.flush(run)
            self._space(run, len(body))
            # A previous interrupted approval may have left an orphan. Never
            # reuse its name or treat file existence as a committed decision.
            blob = uuid4().hex
            self._vault(run).stage(blob, body, self.checkpoint)
            result = self._checked(run, label="reserved", confirm=confirm,
                                   write=lambda tx: tx.start(choice, manifest, packet, pins, blob))
            self.grants |= {preview.digest}
            return result

    def dispatch(self, effect):
        operation, run = self._do(lambda db: db.execute("SELECT operation,run FROM run_effects WHERE id=?",
                                                       (effect,)).fetchone())
        if operation != "stop":
            with self._initial(run) as (*_, confirm):
                self._checked(run, confirm=confirm)
        return super().dispatch(effect)

    def _interrupt(self, run):
        try:
            super()._interrupt(run)
        except DeskError as exc:
            if exc.code not in ("unsafe_stop", "submission_uncertain"):
                raise
            self._transition(lambda tx: tx.manual_stop(run))
            self.flush(run)

    def _send(self, ticket):
        if ticket.operation == "stop":
            self.checkpoint("stop_audited")
            self._transition(lambda tx: tx.check_stop(ticket.run, ticket.effect, ticket))
            return self.peer(ticket, None)

        def access():
            with self._initial(ticket.run, ticket):
                pass

        with self._initial(ticket.run, ticket) as (_, _, _, packet, *_):
            pass
        if ticket.operation == "thread":
            return self.peer(ticket, None)
        require(ticket.operation == "turn", "pilot_required")
        result = []

        def consume(effect, mark, _, take):
            wire = take()
            result.append(self.peer(ticket, wire))
            return Acknowledgement(effect=effect, packet=mark, recipient=run_review.WORKER)

        run_delivery.transfer(ticket.effect, run_review.WORKER, packet, consume, access)
        self.checkpoint("worker_consumed")
        return result[0]

    def _chain(self, tx, run):
        current, snapshots, reports = super()._chain(tx, run)
        if not tx.r["attempt"]:
            return current, snapshots, reports
        start = tx.initial()
        original = one(tx.db, "SELECT * FROM pilot_starts WHERE run=?", run)
        m = json.loads(original["manifest"])
        require(original["blob"] == start["blob"], "authority")
        body = self._vault(run).verify(original["blob"], m["size"], m["sha256"])
        hold = one(tx.db, "SELECT * FROM managed_holds WHERE run=?", run)
        pins = json.loads(hold["binding"])
        expected, packet = self._initial_packet(dict(tx.r, grant_digest=start["card"]["digest"]),
                                                tx.scope, pins, body)
        summary = start_summary(tx.scope, self.routes, tx.r, start["card"]["digest"], packet.checksum)
        require(digest(m) == start["report"] and m == expected and m["sha256"] == tx.scope.extract
                and start["owner"]["shown"] == digest([summary, sha(packet.wire)])
                and packet.checksum == start["packet"] and original["binding"] == encode(packet.binding)
                and hold["attempt"] == 1 and hold["checkout"] == tx.scope.checkout
                and hold["fingerprint"] == digest([run, 1, tx.scope.checkout, pins])
                and tx.db.execute("""SELECT 1 FROM run_events WHERE run=? AND sequence=3 AND
                    json_extract(metadata,'$.protected')=? AND json_extract(metadata,'$.pins')=?""",
                                  (run, hold["fingerprint"], hold["binding"])).fetchone(), "authority")
        if not tx.r["cancel_requested"]:
            now = self.clock()
            require(not tx.clock_reset and type(now) is int and tx.now <= now < tx.r["expires"], "expired")
            tx.now = now
            require(tx.r["grant_digest"] in self.grants or tx.starting is not None, "revoked")
            require([tuple(r) for r in tx.db.execute("SELECT id,name,folder FROM projects LIMIT 2")]
                    == [(tx.r["project"], "Fixture", "/synthetic")], "wrong_project")
            self.cutover.check(tx.now)
            self._extract(tx.scope)
            worker, tickets, channels = tx.worker(start)
            end = tx.now if self._worker_active(tx) else worker["ended"]
            require(0 <= end - tx.r["issued"] < ATTEMPT_MS, "attempt_limit")
            history, _ = tx.history()
            tx.ledger(history, worker, tickets, channels)
            if tx.r["phase"] in ("collecting", "accepted"):
                tx.budget(history)
            require(not tx.retired(), "retired")
        self._snapshots(tx, snapshots, reports)
        for item, report in reports:
            require(item["result"]["status"] == report["status"] or item["result"]["status"] == "late",
                    "corrupt")
        return current, snapshots, reports

    def _snapshots(self, tx, snapshots, reports):
        edits = {1: (0, sha(checks.BASE))}
        for item, report in reports:
            if item["result"]["status"] == "revised":
                edits[item["pins"]["job"]] = len(edits), report["replacement"]
        for m in snapshots.values():
            revision = m["revision"]
            checks.inventory(revision)
            require(m["attempt"] in edits and m["method"] == "tree", "corrupt")
            index, expected = edits[m["attempt"]]
            require(generation(revision["pins"], revision["index"]) == tx.scope.generations[index]
                    and revision["layers"]["work"][checks.TASK]["sha"] == expected
                    and not any(revision["staged"].values()), "stale_candidate")

    def _retire(self, run, reason):
        def retire(tx):
            tx.load(run)
            tx.retire(reason)
        self._transition(retire)
        self.flush(run)

    @contextmanager
    def _view(self, step, effect=None, *, replacement=None):
        with super()._view(step, effect, replacement=replacement) as view:
            packet, validate, ctx, destination = view
            pins, scope = packet.binding["job"], ctx["scope"]
            if destination:
                index = scope.destinations.index(step.checkout) if step.checkout in scope.destinations else -1
                require(index == sum(j["pins"]["kind"] == "correct" and j["row"]["id"] != effect
                                     for j in ctx["history"]) and
                        generation(destination[1], pins["destination_index"]) == scope.generations[index+1],
                        "quarantine")
            yield view

    def _final(self, tx, run, artifact, snapshots, reports):
        """Prove the two independent dispositions on the same current passing revision."""
        tx.load(run)
        history, counts = tx.history()
        tx.budget(history)
        require(not tx.r["cancel_requested"] and not tx.r["hold"] and not tx.scope.human
                and tx.r["phase"] in ("collecting", "accepted") and tx.now < tx.r["expires"]
                and len(reports) == len(history) and all(j["row"]["state"] == "received" for j in history)
                and counts["correct"] == 2 and counts["verify"] == 3 and 2 <= counts["review"] <= 3,
                "unresolved")
        require(tx.db.execute("SELECT count(*) FROM run_attempts WHERE run=?", (run,)).fetchone()[0]
                == len(history)+1, "unresolved")
        manifest = tx.evidence(artifact)
        revision = manifest["revision"]
        baseline = checks.inventory(revision)
        require(manifest["attempt"] == tx.key[1] and revision["layers"]["work"][checks.TASK]["sha"]
                == sha(checks.GOOD) and not any(revision["staged"].values()), "stale_candidate")
        sequence = []
        for job, report in reports:
            pins = job["pins"]
            kind = pins["kind"]
            if report["status"] != "incomplete":
                sequence.append((kind, report["status"]))
            if kind == "verify":
                for stage in ("base", "good", "bad", "candidate"):
                    checks.coverage(baseline, report["stages"][stage]["coverage"])
                require(not report["omissions"], "coverage")
        require(sequence == [("verify", "failed"), ("correct", "revised"), ("verify", "pass"),
                             ("review", "changes"), ("correct", "revised"), ("verify", "pass"),
                             ("review", "clean")], "coverage")
        last = reports[-1][1]["account"]
        require(last["reviewer"] == run_review.REVIEWER.identity and last["verdict"] == "clean"
                and last["covered"] == [checks.TASK] and not last["findings"] and not last["omissions"]
                and last["dispositions"] == [dict(id=k, state="fixed") for k in ("magnitude", "negative")]
                and history[-1]["pins"]["artifact"] == artifact, "coverage")
        return digest(dict(project=tx.r["project"], run=run, grant=tx.r["grant_digest"],
                           scope=tx.scope.model_dump(), artifact=artifact, snapshot=manifest,
                           snapshots={k: digest(v) for k, v in snapshots.items()},
                           evidence=[(j["row"]["id"], j["row"]["fingerprint"], j["result"]) for j in history],
                           review=last))

    def _stage(self, run, state):
        active, snapshots, reports = self._checked(run)
        history, counts = self._transition(lambda tx: self._history(tx, run))
        last = history[-1] if history else None
        if last and not last["result"]:
            row, pins = last["row"], last["pins"]
            if row["state"] == "held" and row["reason"] == "git_busy" and row["epoch"] is None:
                step = self._step(run, pins["artifact"], pins["kind"], counts["correct"])
                return dict(stage="retry", decision="retry", exception=True, step=step, effect=row["id"])
            if row["state"] in ("pending", "sending"):
                return dict(stage=row["state"], effect=row["id"], kind=pins["kind"])
            return dict(stage="held", reason=row["reason"] or "submission_uncertain")
        if not active:
            require(not snapshots or last and last["result"]["status"] == "revised"
                    and state["attempt"] == last["pins"]["job"], "retired")
            return dict(stage="capture")
        require(len(active) == 1, "corrupt")
        m = active[0]
        ctx = self._context(run, m["id"])
        with self._current(run, m):
            kind = ctx["stage"]
            if kind == "awaiting_owner":
                proof = self._transition(lambda tx: self._final(tx, run, m["id"], snapshots, reports))
                return dict(stage=kind, decision="accept", artifact=m["id"], proof=proof)
            if kind in ("human", "exhausted"):
                return dict(stage="held", reason=kind)
            exception = bool(last and last["result"]["status"] == "incomplete")
            step = self._step(run, m["id"], kind, counts["correct"])
            owner = direct(ctx["scope"], kind, exception)
            return dict(stage=kind, decision=kind if owner else None, step=step, exception=exception)

    def _step(self, run, artifact, kind, corrections):
        checkout = self.fixture.checkouts[corrections+1] if kind == "correct" else None
        return Step(run=run, artifact=artifact, kind=kind, checkout=checkout)

    @staticmethod
    def _history(tx, run):
        tx.authorized(run)
        history, counts = tx.history()
        tx.budget(history)
        return history, counts

    def position(self, run):
        """Observation can fence drift. It never schedules a job or consumes a decision."""
        with self._mutex:
            state = self.inspect(run)
            if state["cancel_requested"]:
                blocked = state["phase"] == "cancelling" or any(
                    e["operation"] == "stop" and e["state"] in ("pending", "submission_uncertain")
                    for e in state["effects"])
                return dict(stage=state["phase"], reason=MANUAL_HOLD if blocked else state["hold"])
            retired = self._do(lambda db: db.execute("""SELECT json_extract(metadata,'$.retired_pilot')
                FROM run_events WHERE run=? AND json_type(metadata,'$.retired_pilot')='text'""", (run,)).fetchone())
            if retired:
                return dict(stage="held", reason=retired[0])
            final = self._do(lambda db: db.execute("SELECT decision FROM pilot_finals WHERE run=?", (run,)).fetchone())
            if final and final[0] != "accept":
                return dict(stage="closed", reason=final[0])
            try:
                if final:
                    current, snapshots, reports = self._checked(run)
                    require(len(current) == 1, "retired")
                    with self._current(run, current[0]):
                        def receipt(tx):
                            proof = self._final(tx, run, current[0]["id"], snapshots, reports)
                            row = one(tx.db, "SELECT * FROM pilot_finals WHERE run=?", run)
                            data = json.loads(row["receipt"])
                            choice = Choice.model_validate(data["decision"])
                            tx.owner_record(choice)
                            require(proof == row["fingerprint"] == data["fingerprint"]
                                    and tx.r["phase"] == "accepted" and choice.action == "accept"
                                    and tx.db.execute("""SELECT 1 FROM run_events WHERE run=? AND sequence=?
                                        AND cause=? AND actor=? AND json_extract(metadata,'$.final')=?""",
                                        (run, choice.version+1, choice.request, OWNER, digest(data))).fetchone(),
                                    "authority")
                        self._transition(receipt)
                        return dict(stage="accepted")
                if not state["attempt"]:
                    require(self.clock() < state["challenge"]["expires"], "expired")
                    return dict(stage="requested", decision="start")
                if state["phase"] == "collecting":
                    return self._stage(run, state)
                self._checked(run)
                if state["phase"] == "dispatching":
                    pending = [e for e in state["effects"] if e["state"] == "pending"]
                    if pending:
                        return dict(stage=pending[0]["operation"], effect=pending[0]["id"])
                return dict(stage="held", reason=state["hold"] or "worker_pending")
            except DeskError as exc:
                if exc.code not in ("git_busy", "settlement_pending"):
                    self._retire(run, exc.code)
                return dict(stage="held", reason=exc.code)

    def job(self, pos, *, choice=None, preview=False):
        step, retry = pos["step"], pos.get("effect")
        require(bool(pos.get("decision")) == (choice is not None or preview), "decision_required")
        run = step.run
        if not preview:
            self.flush(run)
        with self._view(step, retry) as (packet, validate, ctx, _):
            hold = None
            if retry:
                hold = self._checked(run, confirm=validate, write=lambda tx: tx.retry_card(retry, packet))
            summary = task(ctx["state"], step.kind, packet.binding, hold)
            shown = digest([summary, sha(packet.wire)])
            if choice or preview:
                proposal = card(ctx["state"], pos["decision"], summary, packet.wire, exception=pos["exception"])
                if preview:
                    self._checked(run, confirm=validate)
                    return proposal
                match(choice, proposal)
            return self._checked(run, label="approved", confirm=validate, write=lambda tx:
                                 tx.admit(packet, choice, shown, retry))

    @staticmethod
    def _record_final(tx, choice, proof):
        tx.load(choice.run)
        require(not tx.closed() and not tx.r["cancel_requested"], "closed")
        receipt = dict(id=uuid4().hex, action=choice.action, decision=choice.model_dump(),
                       fingerprint=proof, at=tx.now)
        tx.db.execute("INSERT INTO pilot_finals VALUES(?,?,?,?,?)",
                        (tx.run, receipt["id"], choice.action, proof, encode(receipt)))
        tx.r.update(phase="accepted" if choice.action == "accept" else "failed",
                      hold=None if choice.action == "accept" else choice.action, challenge=None)
        tx.event("decision", choice.action, choice.request, actor=OWNER, asked=True,
                   granted=choice.action == "accept", data={"final": digest(receipt)})
        return tx.reply(choice, receipt=receipt["id"])

    def accepting(self, run, pos, choice=None):
        state = self.inspect(run)
        key = pos["artifact"]
        current, _, reports = self._checked(run)
        manifest, = current
        with self._current(run, manifest, writing=True) as (_, validate):
            summary = dict(fingerprint=pos["proof"], candidate=key, base=manifest["revision"]["pins"]["base"],
                           tree=manifest["revision"]["tree"], scope=manifest["scope"], grant=state["grant_digest"],
                           profile=checks.CRITERIA["check"], dispositions=reports[-1][1]["account"]["dispositions"],
                           evidence=[j["result"]["evidence"]["id"] for j, _ in reports])
            preview = card(state, "accept", summary)
            if choice is None:
                self._checked(run, confirm=validate)
                return preview
            match(choice, preview)
            self.flush(run)

            def commit(tx):
                tx.current(run)
                require(tx.r["version"] == choice.version == tx.r["exported"], "stale_version")
                reply = self._record_final(tx, choice, pos["proof"])
                self.checkpoint("accept_uncommitted")
                validate()
                _, snapshots, reports = self._chain(tx, run)
                require(self._final(tx, run, key, snapshots, reports) == pos["proof"], "stale_candidate")
                return reply

            reply = self._transition(commit)
            self.checkpoint("accepted")
            return reply

    def decision(self, run, action=None, choice=None):
        state = self.inspect(run)
        if action == "cancel":
            require(not state["cancel_requested"] and state["phase"] not in ("failed", "accepted"), "closed")
            proposal = card(state, action, dict(action=action, version=state["version"]), exception=True)
        else:
            pos = self.position(run)
            decision = pos.get("decision")
            require(decision and (not action or decision == action or action in ("reject", "changes")),
                    pos.get("reason") or "decision_required")
            if action not in ("reject", "changes"):
                if decision == "start":
                    return self.starting(run, choice)
                if decision == "accept":
                    return self.accepting(run, pos, choice)
                return self.job(pos, choice=choice, preview=choice is None)
            proposal = card(state, action, dict(action=action, declines=decision, proof=pos.get("proof")),
                            exception=True)
        if choice is None:
            return proposal
        match(choice, proposal)

        def stop(tx):
            tx.load(run)
            require(tx.r["version"] == choice.version and not tx.closed(), "stale_version")
            if action == "cancel":
                tx.fence("cancel", choice.request)
                return tx.reply(choice)
            return self._record_final(tx, choice, choice.shown)

        return self._transition(stop)

    def choose(self, choice: Choice):
        require(type(choice) is Choice, "invalid")
        choice = Choice.model_validate(choice)
        with self._mutex:
            reply = self._transition(lambda tx: tx.replay(choice))
            if not reply:
                try:
                    reply = self.decision(choice.run, choice.action, choice)
                except DeskError as exc:
                    self._integrity_failure(choice.run, exc)
                    raise
                if choice.action == "cancel":
                    self.stop_requested.set()
            self.flush(choice.run)
        if choice.action == "cancel":
            self._interrupt(choice.run)
        return reply

    def _integrity_failure(self, run, exc):
        if exc.code in ("corrupt", "authority", "stale_candidate", "base_moved", "quarantine",
                        "profile_changed", "changed", "denied", "missing", "reservation_lost",
                        "identity", "unsafe", "not_shared", "wrong_cause", "quota_exhausted",
                        "quota_unknown", "unsafe_file", "unsafe_mode", "unsafe_path", "unsupported_git",
                        "coverage", "expired", "wait_limit", "active_limit", "attempt_limit"):
            self._retire(run, exc.code)

    def advance(self, run: str):
        """At most one pending job, capture, or external dispatch. Never an owner decision."""
        try:
            with self._mutex:
                pos = self.position(run)
                stage = pos["stage"]
                if pos.get("decision") or stage in ("held", "accepted", "closed", "sending",
                                                    "cancelled", "cancelling", "failed"):
                    return stage
                if stage == "capture":
                    super().freeze(run)
                    return stage
                if stage in ("verify", "correct", "review"):
                    self.job(pos)
                    self.flush(run)
                    return stage
            if stage == "pending":
                return self.perform(pos["effect"])
            require(stage in ("thread", "turn"), "closed")
            self.dispatch(pos["effect"])
            return stage
        except DeskError as exc:
            self._integrity_failure(run, exc)
            raise



class Pilot:
    """Trusted synthetic owner interface. Only advance() can start a forward call."""

    def __init__(self, desk: _Desk):
        self._desk = desk

    def prepare(self, request: str, *, policy: Policy = "step", human: bool = False) -> Order:
        return self._desk.prepare(request, policy, human)

    def request(self, order: Order) -> Reply:
        return Reply.model_validate(self._desk.order(order))

    def show(self, run: str, action: Action | None = None) -> Card:
        with self._desk._mutex:
            try:
                return self._desk.decision(opaque(run), action)
            except DeskError as exc:
                self._desk._integrity_failure(run, exc)
                raise

    def decide(self, choice: Choice) -> Reply:
        return Reply.model_validate(self._desk.choose(choice))

    def view(self, run: str, after: int = 0) -> View:
        return project(self._desk, opaque(run), after)

    def observer(self, project: int, run: str) -> Callable[[int, str, int], View | None]:
        """Bind one existing lab, project and Run. Never open a desk from a wire ID."""
        desk = self._desk
        opaque(run)

        def read(selected: int, key: str, after: int) -> View | None:
            if (selected, key) != (project, run):
                return None
            with desk._mutex:
                row = desk._do(lambda db: db.execute("""SELECT r.version FROM runs r
                    JOIN projects p ON p.id=r.project WHERE r.id=? AND p.id=?""",
                    (run, project)).fetchone())
                if not row:
                    return None
                require(after <= row[0], "cursor")
                return self.view(run, after)

        return read

    def advance(self, run: str) -> str:
        return self._desk.advance(opaque(run))

    def deadline(self, run: str) -> None:
        if self._desk.inspect(opaque(run))["phase"] not in ("failed", "accepted", "cancelled"):
            self._desk.deadline(run)
