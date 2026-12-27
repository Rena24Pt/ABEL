"""Step-confirmed Phase D, explicit private test harness only."""

import base64
import json
import os
import sqlite3
import threading
from contextlib import closing, contextmanager, nullcontext
from uuid import uuid4

from abel_core import run_checks as checks, run_delivery, run_review, run_sandbox
from abel_core.desk_store import DeskError
from abel_core.run_artifacts import ArtifactRuns
from abel_core.run_delivery import Acknowledgement, Pick, Selection
from abel_core.run_inputs import Cancel
from abel_core.run_jobs import ATTEMPT_MS, Begin, JobTransition, Mission, Step, jobs
from abel_core.run_review import TARGET, identity
from abel_core.run_snapshot import collect, confirm_tree, lease
from abel_core.run_state import OWNER, digest, encode, one, require
from abel_core.run_storage import directory, entries, opaque, read, sha


class VerificationRuns(ArtifactRuns):
    create_type = Begin
    scope_type = Mission

    def __init__(self, path, *args, prerequisite, **kw):
        self.prerequisite = prerequisite
        self.stop_requested = threading.Event()
        super().__init__(path, *args, **kw)
        try:
            for run, in self._do(lambda db: db.execute("SELECT id FROM runs").fetchall()):
                self._checked(run, inspecting=True)
        except BaseException:
            self.close()
            raise

    def _steps(self):
        return (*super()._steps(), jobs)

    def _lock(self, name, flags, parent=None):
        super()._lock(name, flags, parent)
        if parent is not None:
            return
        # The directory flock is already ours. Refuse other desks before
        # creating a lock marker or letting private_file chmod their database.
        files = entries(self.path.parent, private=True)
        if not files:
            return
        require({"desk.db", "desk.executor.lock"} <= files.keys(), "wrong_fixture")
        require(not self._database().st_mode & 0o077, "unsafe")
        try:
            uri = self.path.as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                require(db.execute("PRAGMA user_version").fetchone()[0] == len(self._steps())
                        and db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='jobs'").fetchone(),
                        "wrong_fixture")
        except sqlite3.Error:
            raise DeskError("wrong_fixture", "Cannot establish a Phase D desk.") from None

    def _upgrade(self, db, version):
        require(version == 0 and not db.execute("SELECT 1 FROM sqlite_schema").fetchone(), "wrong_fixture")
        super()._upgrade(db, version)

    def _writer(self, db, now):
        return JobTransition(db, self.epoch, now, self.limits, self.routes, self.cutover)

    def registry(self):
        identity(self.routes, "review")
        return digest([checks.profile().model_dump(), sha(run_review.REVIEW), sha(run_review.WORK),
                       checks.CRITERIA, {k: v.model_dump() for k, v in TARGET.items()},
                       {k: v.model_dump() for k, v in self.routes.items()},
                       repr(self.policy), self.prerequisite, self.quota])

    def _pinned(self, scope):
        require(scope.prerequisite == self.prerequisite and scope.registry == self.registry(), "profile_changed")

    def request(self, intent):
        if type(intent) is Begin and not self._do(lambda db: db.execute(
                "SELECT 1 FROM run_requests WHERE actor=? AND request=?", (OWNER, intent.request)).fetchone()):
            s = intent.scope
            require(s.role == "worker" and s.transport == "structured" and not s.resume and s.maximum == 0
                    and s.profile == self.routes["worker"].profile and s.duration_ms <= 86_400_000
                    and all(getattr(s, k) == v for k, v in checks.CRITERIA.items()), "wrong_fixture")
            self._pinned(s)
        try:
            return super().request(intent)
        finally:
            if isinstance(intent, Cancel) and self.inspect(intent.run)["cancel_requested"]:
                self.stop_requested.set()

    def protect(self, run, base):
        scope = self._transition(lambda tx: tx.authorized(run, collecting=False))
        self._checked(run)
        require(base == scope.base and self.inspect(run)["attempt"] == 1, "quarantine")
        super().protect(run, base)

    def _worker_active(self, tx):
        return tx.attempt()["ended"] is None

    def deadline(self, run):
        """Driven by the fixture clock. No background timer or automatic restart."""
        def check(tx):
            tx.load(run)
            if tx.r["cancel_requested"]:
                return True
            expired = tx.clock_reset or tx.now >= tx.r["expires"]
            if tx.r["attempt"] and not expired:
                if self._worker_active(tx):
                    expired = tx.now - tx.r["issued"] >= ATTEMPT_MS
                elif tx.r["phase"] == "collecting":
                    try:
                        tx.budget(tx.history()[0])
                    except DeskError:
                        expired = True
            if expired:
                tx.fence("revoke", "deadline")
            return expired

        if self._transition(check):
            self.stop_requested.set()
            self.flush(run)
            self._interrupt(run)

    def _before_send(self, ticket):
        super()._before_send(ticket)
        if ticket.operation != "stop":
            state = self.inspect(ticket.run)
            self._checked(ticket.run)
            require(ticket.attempt == 1 and self.clock() - state["issued"] < ATTEMPT_MS, "attempt_limit")

    def _unsupported(self, *args, **kwargs):
        raise DeskError("step_required", "Use an exact synthetic Step decision.")

    # No report channel, arbitrary receiver, free selection or generic retry in D.
    report = proposal = approve = retry = deliver = snapshot = _unsupported

    def freeze(self, run):
        with self._mutex:
            active, _, _ = self._checked(run)
            self._current_jobs(run)
            for manifest in active:
                with self._current(run, manifest):
                    pass
            # C owns the replacement transaction. A refused replacement or
            # failure staging its bytes says nothing about the previous files.
            try:
                return super().snapshot(run, checks.PATHS, recipients=tuple(TARGET.values()))
            finally:
                remaining, _, _ = self._checked(run)
                for manifest in remaining:
                    if manifest in active:
                        with self._current(run, manifest):
                            pass

    def _chain(self, tx, run):
        """Check the writer's view, including any provisional completion.

        Historical sources are sealed inputs. Only the current capture needs
        a live Git check, which the caller does outside the writer.
        """
        tx.load(run)
        self._pinned(tx.scope)
        history = tx.history()[0] if tx.key[1] else []
        current = [key for key in tx.artifact_ids() if not tx.invalidated(key)]
        keys = set(current) | {item["pins"]["artifact"] for item in history}
        snapshots = {key: tx.manifest(key) for key in keys}
        vault = self._vault(run)
        for key, m in snapshots.items():
            vault.verify(key, m["size"], m["sha256"])
        reports = []
        parents = []
        for item in history:
            pins = item["pins"]
            m = snapshots[pins["artifact"]]
            require(pins["snapshot"] == digest(m) and pins["input"] == m["sha256"]
                    and pins["producer"] == m["attempt"] and pins["parents"] == parents, "corrupt")
            if item["result"]:
                ref = item["result"]["evidence"]
                data = vault.verify(ref["id"], ref["size"], ref["sha256"])
                record = json.loads(data)
                require(record["binding"] == item["row"]["fingerprint"], "corrupt")
                parents.append(ref["sha256"])
                reports.append((item, record["report"]))
        return [snapshots[k] for k in current], snapshots, reports

    def _checked(self, run, *, write=None, label=None, confirm=None, inspecting=False):
        """Rehash after the last fault point, before returning to SQLite.

        Only a failed chain check retires authority here. A caller refusal,
        Git contention or lost commit acknowledgement must not do that.
        """
        failed = None

        def check(tx):
            nonlocal failed
            if write:
                reply = write(tx)
            if label:
                self.checkpoint(label + "_uncommitted")
            if confirm:
                confirm()
            try:
                chain = self._chain(tx, run)
            except DeskError as exc:
                failed = exc.code
                raise
            return reply if write else chain

        try:
            result = self._transition(check)
        except DeskError:
            if failed:
                self._retire(run, failed)
                # Permit historical inspection only after a durable hold.
                if inspecting:
                    return
            raise
        if label:
            self.checkpoint(label)
        return result

    def _current_jobs(self, run, effect=None):
        try:
            return self._transition(lambda tx: tx.current(run, effect=effect))
        except DeskError as exc:
            if exc.code in ("revoked", "expired", "quarantine", "missing_exit", "clock", "corrupt"):
                self._retire(run, exc.code)
            raise

    def _context(self, run, artifact, effect=None):
        history, counts = self._current_jobs(run, effect)
        # A committed send already owns its last allowed turn. Only admission
        # of a different effect must see that turn as unavailable.
        if effect and history and history[-1]["row"]["id"] == effect and history[-1]["start"]:
            counts[history[-1]["pins"]["kind"]] -= 1
        state = self.inspect(run)
        scope = self.scope_type.model_validate_json(state["scope"])
        _, snapshots, reports = self._checked(run)
        manifest, data = self._load(run, (artifact,), remote=True)[artifact]
        require(manifest["attempt"] == state["attempt"], "stale_candidate")
        try:
            baseline = checks.inventory(manifest["revision"])
            if state["attempt"] > 1:
                revision = next(report for job, report in reports if job["pins"]["job"] == state["attempt"])
                require(revision["replacement"] == manifest["revision"]["layers"]["work"][checks.TASK]["sha"],
                        "stale_candidate")
            for item, _ in reports:
                m = snapshots[item["pins"]["artifact"]]
                if m["attempt"] == manifest["attempt"]:
                    # Drift can require a new check, never a free new edit.
                    require(m["revision"]["tree"] == manifest["revision"]["tree"], "stale_candidate")
        except DeskError as exc:
            self._invalidate(run, artifact, exc.code)
            raise
        prior = {}
        passed = None
        issues = []
        stage = "verify"
        for item, report in reports:
            for finding in report.get("findings", []):
                prior[finding["id"]] = finding
            if item["pins"]["artifact"] != artifact:
                continue
            status = item["result"]["status"]
            if status == "pass":
                passed = report
                stage = "human" if scope.human else "review"
            elif status in ("failed", "changes"):
                issues = report["findings"]
                stage = "correct" if counts["correct"] < 2 else "exhausted"
            elif status == "incomplete":
                stage = "review"
            elif status == "clean":
                stage = "awaiting_owner"
            else:
                stage = "human"
        if stage in ("review", "verify") and counts[stage] >= 3:
            stage = "exhausted"
        return dict(state=state, scope=scope, manifest=manifest, data=data, baseline=baseline, stage=stage,
                    history=history, reports=reports, prior=list(prior.values()), issues=issues, passed=passed)

    def _retire(self, run, reason):
        def invalidate(tx):
            tx.load(run)
            for key in tx.artifact_ids():
                tx.invalidate(key, reason)
        self._transition(invalidate)
        self.flush(run)

    @staticmethod
    def _manifest(tx, run, key):
        tx.load(run)
        return tx.manifest(key)

    def status(self, run, artifact):
        """Current authority only. inventory() retains the historical, possibly stale, accounts."""
        with self._mutex:
            ctx = self._context(run, artifact)
            with self._current(run, ctx["manifest"]):
                self._checked(run)
                return dict(stage=ctx["stage"], corrections=ctx["state"]["corrections"],
                            prior=ctx["prior"], accounts=[report for _, report in ctx["reports"]])

    def inventory(self, run):
        with self._mutex:
            self._checked(run, inspecting=True)
            result = super().inventory(run)
            accounts = []
            for row in result["deliveries"]:
                if row["state"] == "received":
                    def read_ref(tx):
                        return one(tx.db, """SELECT metadata FROM run_events WHERE run=? AND cause=?
                            AND json_type(metadata,'$.finished_job')='integer'""", run, row["id"])
                    try:
                        data = json.loads(self._transition(read_ref)["metadata"])
                        ref = data["evidence"]
                        raw = self._vault(run).verify(ref["id"], ref["size"], ref["sha256"])
                        accounts.append(dict(effect=row["id"], status=data["status"], record=json.loads(raw)))
                        result["orphans"].pop(ref["id"], None)
                    except DeskError as exc:
                        self._retire(run, exc.code)
                        for item in result["artifacts"].values():
                            if item["status"] == "captured":
                                item["status"] = exc.code
                        accounts.append(dict(effect=row["id"], status=exc.code))
            result["accounts"] = accounts
            return result

    @contextmanager
    def _view(self, step, effect=None, *, replacement=None):
        """Rebuild from C, including the live Git pins, before every use."""
        step = Step.model_validate(step)
        run, key, kind = step.run, step.artifact, step.kind
        ctx = self._context(run, key, effect)
        state, m = ctx["state"], ctx["manifest"]
        require(ctx["stage"] == kind, ctx["stage"])
        require((kind == "correct") == bool(step.checkout), "bad_checkout")
        target = identity(self.routes, kind)
        items = [Pick(artifact=key, layer="work", name=checks.TASK)]
        if kind == "review":
            items.append(Pick(artifact=key, layer="base", name=checks.TASK))
        history = ctx["history"]
        if effect:
            require(history and history[-1]["row"]["id"] == effect, "not_retryable")
        ordinal = len(history) + (1 if effect else 2)
        name = step.checkout or digest([run, ordinal, kind])[:32]
        require(name != ctx["scope"].checkout and not any(
            j["pins"]["checkout"] == name and j["row"]["id"] != effect for j in history), "quarantine")
        with self._current(run, m, writing=True) as (source, confirm):
            current = m["revision"]
            sel = Selection(recipient=target, items=tuple(items), expires=m["expires"])
            packet = run_delivery.build(run, state["attempt"], ctx["scope"], state["grant_digest"],
                                        sel, {key: (m, ctx["data"])}, digest(source[1]))
            other = lease(self.lab, opaque(name), ctx["scope"].base) if step.checkout else nullcontext()
            with other as destination:
                if destination:
                    _, revision, stamp = collect(*destination, checks.PATHS, self.policy)
                    checks.inventory(revision)
                    expected = replacement or packet.files["work/task.py"]
                    require(revision["layers"]["work"][checks.TASK]["sha"] == sha(expected)
                            and not any(revision["staged"].values()), "stale_candidate")
                version = history[-1]["pins"]["version"] if effect else state["version"]
                pins = dict(run=run, version=version, job=ordinal, kind=kind, checkout=name, artifact=key,
                            next=destination[1] if destination else None, producer=state["attempt"],
                            destination_index=revision["index"] if destination else None,
                            criteria=digest(checks.CRITERIA), snapshot=digest(m), tree=current["tree"],
                            input=m["sha256"], base=ctx["scope"].base, revision=digest(current),
                            registry=ctx["scope"].registry, prerequisite=self.prerequisite,
                            policy=state["policy_version"], scope=state["scope_version"],
                            parents=[job["result"]["evidence"]["sha256"] for job, _ in ctx["reports"]])
                packet = run_review.packet(packet, pins, ctx["prior"], ctx["passed"], ctx["issues"])

                def validate():
                    if destination:
                        confirm_tree(*destination, revision, stamp)
                    confirm()
                yield packet, validate, ctx, destination

    def preview_step(self, step, *, retry=None):
        step = Step.model_validate(step)
        if retry is not None:
            opaque(retry)
        with self._mutex, self._view(step, retry) as (packet, validate, _, _):
            if retry:
                shown = self._checked(step.run, confirm=validate,
                                      write=lambda tx: tx.retry_card(retry, packet))
            else:
                self._checked(step.run, confirm=validate)
                shown = packet.checksum
            return packet.wire, shown

    def confirm_step(self, step, shown, request, *, retry=None):
        step = Step.model_validate(step)
        opaque(request)
        if retry is not None:
            opaque(retry)
        require(type(shown) is str, "stale_preview")
        fingerprint = digest([step.model_dump(), shown, retry])
        with self._mutex:
            saved = self._transition(lambda tx: tx.saved(request, fingerprint, shown, retry))
            if saved:
                self.flush(saved["run"])
                return saved
            self.flush(step.run)
            with self._view(step, retry) as (packet, validate, _, _):
                reply = self._checked(step.run, label="approved", confirm=validate, write=lambda tx: tx.schedule(
                    packet, shown, request, fingerprint, retry))
            self.flush(step.run)
            self.checkpoint("approval_audited")
            return reply

    def _pending(self, effect):
        link = self._transition(lambda tx: one(tx.db, "SELECT * FROM jobs WHERE effect=?", effect))
        history, _ = self._current_jobs(link["run"], effect)
        last = history[-1]["row"]
        require(last["id"] == effect and last["state"] == "pending", "not_pending")
        return Step(run=link["run"], kind=link["kind"], artifact=link["artifact"],
                    checkout=link["checkout"] if link["kind"] == "correct" else None)

    def _access(self, step, effect, packet, *, replacement=None):
        with self._mutex, self._view(step, effect, replacement=replacement) as (now, validate, _, _):
            require(now.checksum == packet.checksum, "stale_preview")
            self._checked(step.run, write=lambda tx: tx.access(effect, packet), confirm=validate)

    def _prepare(self, step, effect):
        self.flush(step.run)
        try:
            with self._view(step, effect) as (packet, validate, ctx, _):
                self._checked(step.run, confirm=validate)
                fixed = checks.profile()
                require(packet.checksum == ctx["history"][-1]["row"]["fingerprint"], "stale_preview")
                self._space(step.run, 512 << 10)
            return packet, fixed
        except DeskError as exc:
            self._failure(step.run, "deliver", effect, exc.code)
            raise

    def _replace(self, step, effect, packet, data):
        """Apply one validated replacement to the already protected, fresh, private generation."""
        with self._mutex, self._view(step, effect) as (now, validate, _, destination):
            require(now.checksum == packet.checksum, "stale_preview")
            self._checked(step.run, write=lambda tx: tx.access(effect, packet), confirm=validate)
            top = destination[0].top
            before, stamp = read(top / checks.TASK, 8192)
            require(before == packet.files["work/task.py"], "stale_candidate")
            with directory(top) as folder:
                fd = os.open(checks.TASK, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
                try:
                    info = os.fstat(fd)
                    require((info.st_dev, info.st_ino) == stamp[:2] and info.st_nlink == 1, "changed")
                    require(os.pwrite(fd, data, 0) == len(data), "short_write")
                    os.ftruncate(fd, len(data))
                    os.fsync(fd)
                finally:
                    os.close(fd)
            self.checkpoint("edited")

    def _run(self, step, effect, packet, fixed, wire, deadline):
        def execute(program, data, runtime):
            self._access(step, effect, packet)
            return run_sandbox.execute(program, data, runtime,
                                       lambda: self.stop_requested.is_set() or self.clock() >= deadline)

        if step.kind == "verify":
            baseline = checks.inventory(self._transition(
                lambda tx: self._manifest(tx, step.run, step.artifact))["revision"])
            return checks.verify(packet.files["work/task.py"], baseline, fixed, execute), None

        review = step.kind == "review"
        raw, sample = execute(run_review.REVIEW if review else run_review.WORK, wire, fixed.runtime)
        require(sample["exited"] is True, "death_unknown")
        evidence = dict(sample=sample, limitation="Fixed synthetic source templates only.")
        try:
            require(not sample["problem"], "execution")
            if review:
                return dict(evidence, **run_review.parse_review(raw, wire)), None
            edit = run_review.parse_edit(raw, wire)
        except DeskError as exc:
            # Partial bytes are inert recovery evidence. Never forward them.
            status = "incomplete" if review and not raw.endswith(b"\n") else "human"
            return dict(evidence, status=status, problem=exc.code, partial=base64.b64encode(raw).decode()), None
        self._replace(step, effect, packet, edit)
        return dict(evidence, status="revised", replacement=sha(edit)), edit

    def _save(self, step, effect, packet, receipt, report, edit):
        run = step.run
        raw = encode(dict(binding=packet.checksum, report=report, wire=json.loads(packet.wire))).encode()
        require(len(raw) <= 512 << 10, "quota")
        ref = dict(id=uuid4().hex, size=len(raw), sha256=sha(raw))
        self._space(run, len(raw))
        vault = self._vault(run)
        vault.stage(ref["id"], raw, self.checkpoint)
        self.checkpoint("evidence_synced")

        def finish(tx):
            tx.load(run)
            if not tx.r["cancel_requested"]:
                tx.access(effect, packet)
            tx.complete(effect, receipt, report["status"], ref)

        if self.inspect(run)["cancel_requested"]:
            self._checked(run, label="result", write=finish)
        else:
            with self._view(step, effect, replacement=edit) as (current, validate, _, _):
                require(current.checksum == packet.checksum, "stale_preview")
                self._checked(run, label="result", write=finish, confirm=validate)

    def perform(self, effect):
        """The explicit harness call is the only executor. No callback can supply a pass."""
        with self.in_flight():
            with self._mutex:
                step = self._pending(effect)
                packet, fixed = self._prepare(step, effect)
            # Prove the runtime can start, enforce limits and report exit before
            # charging anything. This probe sees no packet or candidate.
            try:
                out, probe = run_sandbox.execute(b'print("ready")', b"", fixed.runtime,
                                                 self.stop_requested.is_set)
                require(not probe["problem"] and probe["exited"] and out == b"ready\n", "isolation")
                with self._mutex, self._view(step, effect) as (now, validate, _, _):
                    require(now.checksum == packet.checksum, "stale_preview")
                    self._checked(step.run, label="sending", confirm=validate,
                                  write=lambda tx: tx.handoff(effect, packet))
            except DeskError as exc:
                self._failure(step.run, "deliver", effect, exc.code)
                raise
            self.flush(step.run)
            self.checkpoint("dispatch_audited")
            try:
                self._access(step, effect, packet)
                start = self._transition(lambda tx: tx.current(step.run, effect=effect)[0][-1]["start"])
                result = []

                def consume(_, mark, brief, take):
                    wire = take()
                    self.checkpoint("consumed")
                    result.extend(self._run(step, effect, packet, fixed, wire, start["deadline"]))
                    return Acknowledgement(effect=effect, packet=mark, recipient=TARGET[step.kind])

                receipt = run_delivery.transfer(effect, TARGET[step.kind], packet, consume,
                                                lambda: self._access(step, effect, packet))
                self.checkpoint("returned")
                with self._mutex:
                    self._save(step, effect, packet, receipt, *result)
            except Exception:
                # A crash, failed final check or lost result acknowledgement
                # never authorises a replay. Preserve contradictory rows as-is.
                def lost(tx):
                    tx.load(step.run)
                    row = next(r for r in tx.delivery_inventory() if r["id"] == effect)
                    if row["state"] == "sending":
                        tx.result(effect, None)
                self._transition(lost)
                self.flush(step.run)
                raise
            self.flush(step.run)
            self.checkpoint("result_audited")
            if self.inspect(step.run)["cancel_requested"]:
                return "late"
            return result[0]["status"]

    def disable(self, run, *, manual=False):
        """Irreversible for this fixture. Manual is a request for human verification only."""
        require(type(manual) is bool, "invalid")
        def revoke(tx):
            tx.load(run)
            if not tx.r["cancel_requested"]:
                tx.fence("revoke", "disabled")
            for key in tx.artifact_ids():
                tx.invalidate(key, "profile_disabled")
            tx.event("decision", "manual" if manual else "disable", uuid4().hex,
                     actor=OWNER, asked=True, granted=True, data={"manual_verification_requested": manual})
        self._transition(revoke)
        self.stop_requested.set()
        self.flush(run)
        self._interrupt(run)
