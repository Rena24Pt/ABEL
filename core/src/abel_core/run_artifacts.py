"""Private synthetic collection and one-use handoff. No application entry point."""

from __future__ import annotations

import json
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from abel_core import run_delivery
from abel_core.audit import AuditError
from abel_core.desk_store import DeskError
from abel_core.outgoing import find_secrets
from abel_core.permissions import Policy
from abel_core.run_adapters import AdapterRuns
from abel_core.run_catalog import CatalogTransition, catalog
from abel_core.run_delivery import Recipient, Selection
from abel_core.run_resources import DAY
from abel_core.run_snapshot import collect, confirm, confirm_tree, lease, locked, plain, safe_name
from abel_core.run_state import digest, one, require
from abel_core.run_storage import BRIEF, MAX_ENTRIES, PREVIEW, QUOTA, Vault, allowed, directory, read, sha


class ArtifactRuns(AdapterRuns):
    """The trusted test supervisor supplies the lab, policy, approvals and channel identity."""

    def __init__(self, path, *args, policy: Policy, quota=QUOTA, checkpoint=lambda point: None, **kwargs):
        self.lab = Path(path).parent
        require(path == self.lab / "desk" and self.lab != Path("/tmp") and policy.home == self.lab,
                "bad_folder")
        with directory(self.lab, private=True):
            for parent in (self.lab, *self.lab.parents):
                if parent == Path("/tmp"):
                    break
                require(not (parent / ".git").exists(), "bad_folder")
        self.policy = replace(policy, deny_paths=(*policy.deny_paths, path))
        require(type(quota) is int and 0 < quota <= QUOTA, "quota")
        self.quota = quota
        self.checkpoint = checkpoint
        super().__init__(path, *args, **kwargs)

    def _steps(self):
        return (*super()._steps(), catalog)

    def _writer(self, db, now):
        return CatalogTransition(db, self.epoch, now, self.limits, self.routes, self.cutover)

    def _commit(self, label, apply, validate=None):
        def write(tx):
            result = apply(tx)
            self.checkpoint(label + "_uncommitted")
            if validate:
                validate()
            return result
        result = self._transition(write)
        self.checkpoint(label)
        return result

    def _vault(self, run):
        require(not self.policy.is_readable(self.path.parent), "unsafe_policy")
        return Vault(self.path.parent, run)

    def protect(self, run, base):
        """Must commit before the first managed ticket leaves. No release in Phase C."""
        with self._mutex:
            scope = self._transition(lambda tx: tx.authorized(run, collecting=False))
            with lease(self.lab, scope.checkout, base) as (at, pins):
                self.checkpoint("pins")
                def register(tx):
                    tx.protect(run, pins)
                    self.checkpoint("protected_uncommitted")
                    confirm(at, pins)
                self._transition(register)
                self.checkpoint("protected")
                self.flush(run)
                self.checkpoint("protection_audited")

    def _checkout_lock(self, run, *, writing=False, allow_import=False):
        association = self._transition(lambda tx: tx.protected(run, allow_import=allow_import))
        if association is None:
            return nullcontext()
        checkout, pins = association
        return (lease if writing else locked)(self.lab, checkout, pins["base"], pins)

    def dispatch(self, effect):
        # The existing fake receives only a ticket. It gets no Git state or paths.
        with self._mutex:
            row = self._transition(lambda tx: one(tx.db, "SELECT * FROM run_effects WHERE id=?", effect))
            if row["operation"] != "stop" and row["state"] == "pending":
                with self._checkout_lock(row["run"]):
                    pass
        return super().dispatch(effect)

    def _before_send(self, ticket):
        if ticket.operation != "stop":
            self.checkpoint("worker_audited")
            with self._mutex, self._checkout_lock(ticket.run):
                self._transition(lambda tx: tx.before_send(ticket))

    def _source(self, name):
        require(safe_name(name).lower().endswith((".txt", ".md")), "unsupported_path")
        path = self.lab / "inputs" / name
        allowed(self.policy, path)
        return path

    def _paths(self, manifest):
        rev = manifest["revision"]
        if manifest["method"] == "report":
            return [self._source(rev["source"])]
        root = Path(rev["pins"]["worktree"][0])
        return [root / name for name in rev["selection"]]

    def _classify(self, manifest, data, parents, checkout):
        rights = manifest["recipients"]
        sensitivity = "shareable" if rights else "local-only"
        for path in self._paths(manifest):
            allowed(self.policy, path)
            if self.policy.is_local_only(path):
                sensitivity = "local-only"
        for parent in parents:
            rights = [target for target in rights if target in parent["recipients"]]
            if parent["sensitivity"] != "shareable" or not rights:
                sensitivity = "local-only"
            manifest["expires"] = min(manifest["expires"], parent["expires"])
        if manifest["method"] == "report":
            require(plain(data), "unsupported_report")
            revision = manifest["revision"]["source_revision"]
            if (not checkout or revision != checkout[1]["base"]
                    or any(p["validation"] == "background" for p in parents)):
                manifest["validation"] = "background"
        if find_secrets(data.decode(errors="replace")) or any(p["sensitivity"] == "denied" for p in parents):
            sensitivity = "denied"
            manifest["validation"] = "blocked"
        manifest.update(sensitivity=sensitivity, recipients=rights if sensitivity == "shareable" else [])

    def _space(self, run, size):
        # Missing references still count. Orphaned files also consume space.
        sizes = self._vault(run).usage()
        def reserved(tx):
            tx.load(run)
            return {key: tx.manifest(key)["size"] for key in tx.artifact_ids()}
        for key, amount in self._transition(reserved).items():
            sizes[key] = max(sizes.get(key, 0), amount)
        require(len(sizes) < MAX_ENTRIES and sum(sizes.values()) + size <= self.quota, "quota")

    def _capture(self, run, method, source, recipients, parents):
        def start(tx):
            scope = tx.authorized(run)
            key = uuid4().hex
            tx.event("intent", "capture", key, data={"method": method})
            return dict(id=key, run=run, attempt=tx.key[1], role=scope.role if method == "tree" else "investigation",
                        producer=scope.profile.model_dump() if method == "tree" else "owner_selection",
                        provenance=tx.attempt()["launch"] if method == "tree" else "local_picker",
                        scope=digest(scope.model_dump()), method=method, at=tx.now, expires=tx.r["expires"],
                        media="text/plain" if method == "report" else "application/x-abel-fixture-tree",
                        recipients=[Recipient.model_validate(r).model_dump() for r in recipients],
                        validation="captured")

        with self._mutex:
            require(type(recipients) is tuple and len(recipients) <= 3 and type(parents) is tuple
                    and len(parents) <= 8, "bad_selection")
            manifest = self._commit("capture_started", start)
            self.flush(run)
            self.checkpoint("capture_intent")
            installing = committed = False
            try:
                ancestors = self._load(run, parents, remote=False)
                lineage = [m for m, _ in ancestors.values()]
                require(all(m["method"] == "report" for m in lineage), "wrong_source")
                manifest["parents"] = {m["id"]: digest(m) for m in lineage}
                manifest["parent_digests"] = [m["sha256"] for m in lineage]
                with self._checkout_lock(run, writing=True, allow_import=method == "report") as checkout:
                    data, revision, stamp = source(checkout)
                    self.checkpoint("collected")
                    manifest.update(revision=revision, size=len(data), sha256=sha(data))
                    self._classify(manifest, data, lineage, checkout)
                    self._space(run, len(data))
                    try:
                        self._vault(run).stage(manifest["id"], data, self.checkpoint)
                    except OSError:
                        raise DeskError("unavailable", "Cannot stage the artifact.") from None
                    self.checkpoint("staged")
                    require(source(checkout) == (data, revision, stamp), "changed")
                    self.checkpoint("rechecked")
                    self.checkpoint("before_manifest")

                    def install(tx):
                        tx.record(manifest)
                        self.checkpoint("manifest_uncommitted")
                        # The references, invalidations and event are still provisional.
                        # Only bounded local reads here. Both Git passes finished above.
                        self._vault(run).verify(manifest["id"], len(data), manifest["sha256"])
                        if method == "tree":
                            confirm_tree(*checkout, revision, stamp)
                        else:
                            require(source(None) == (data, revision, stamp), "changed")
                            if checkout:
                                confirm(*checkout)
                    installing = True
                    self._transition(install)
                    committed = True
                self.checkpoint("manifest")
                self.flush(run)
                self.checkpoint("manifest_audited")
            except (OSError, DeskError, AuditError) as error:
                # A database error on return can leave the commit outcome unknown.
                # Resolve by the unique event before recording any contrary outcome.
                if installing and not committed:
                    try:
                        committed = self._do(lambda db: db.execute("""SELECT 1 FROM run_events
                            WHERE run=? AND cause=? AND json_extract(metadata,'$.manifest') IS NOT NULL""",
                            (run, manifest["id"])).fetchone() is not None)
                    except (DeskError, OSError):
                        raise DeskError("capture_unknown", "Reopen and inspect before proceeding.") from None
                if committed:
                    raise DeskError("capture_committed", "Capture committed. Inspect inventory and audit.") from None
                reason = error.code if isinstance(error, DeskError) else "unavailable"
                self._failure(run, "capture", manifest["id"], reason)
                raise DeskError(reason, "Capture stopped. Inspect the private inventory.") from None
            return manifest

    def report(self, run, name, checksum, *, revision=None, recipients=(), parents=()):
        """The owner selects an exact report and optionally attests its source revision."""
        def source(_):
            path = self._source(name)
            data, stamp = read(path, BRIEF)
            require(data and sha(data) == checksum, "changed")
            require(revision is None or type(revision) is str and 0 < len(revision) <= 128
                    and revision.isprintable() and not find_secrets(revision), "bad_revision")
            return data, dict(source=name, source_revision=revision), stamp

        return self._capture(run, "report", source, recipients, parents)

    def snapshot(self, run, paths, *, recipients=()):
        require(type(paths) is tuple and len(paths) <= MAX_ENTRIES and all(type(p) is str for p in paths),
                "bad_selection")
        return self._capture(run, "tree", lambda checkout: collect(*checkout, paths, self.policy),
                             recipients, ())

    def _failure(self, run, operation, key, reason, *, dispatched=False):
        def failed(tx):
            tx.load(run)
            if operation == "deliver":
                tx.delivery_failed(key, reason, dispatched)
            else:
                tx.event("outcome", operation, key, data={"problem": reason}, outcome="held")
        self._transition(failed)
        self.flush(run)

    def _invalidate(self, run, key, reason):
        def fail(tx):
            tx.load(run)
            tx.invalidate(key, reason)
        self._transition(fail)
        self.flush(run)

    def _load(self, run, keys, *, remote):
        """Rehash each ancestor once. A report's original bytes may have changed."""
        def load(tx):
            tx.authorized(run)
            manifests = {}
            pending = list(keys)
            while pending:
                key = pending.pop()
                if key not in manifests:
                    try:
                        m = tx.evidence(key)
                    except DeskError as exc:
                        if exc.code != "corrupt":
                            raise
                        tx.invalidate(key, "corrupt")
                        return None
                    manifests[key] = m
                    pending.extend(m["parents"])
            return manifests

        manifests = self._transition(load)
        if manifests is None:
            self.flush(run)
            raise DeskError("corrupt", "Cannot verify the manifest.")
        result = {}
        for key, m in manifests.items():
            require(all(digest(manifests[k]) == value for k, value in m["parents"].items()), "corrupt")
            try:
                for path in self._paths(m):
                    allowed(self.policy, path, remote=remote)
                data = self._vault(run).verify(key, m["size"], m["sha256"])
            except DeskError as exc:
                if m["method"] == "tree" or exc.code in ("missing", "corrupt"):
                    self._invalidate(run, key, exc.code)
                raise
            if remote:
                require(m["sensitivity"] == "shareable" and not find_secrets(data.decode(errors="replace")),
                        "not_shared")
            result[key] = (m, data)
        return result

    def preview(self, run, key):
        with self._mutex:
            m, data = self._load(run, [key], remote=False)[key]
            require(m["method"] == "report" and m["sensitivity"] != "denied"
                    and not find_secrets(data.decode()), "denied")
            require(len(data) <= PREVIEW, "preview_limit")
            return data

    @contextmanager
    def _current(self, run, manifest, *, writing=False):
        """Only proven lock contention is transient. A caller error is not a failed check."""
        checking = True
        try:
            with self._checkout_lock(run, writing=True, allow_import=manifest is None) as checkout:
                if manifest:
                    data, revision, stamp = collect(*checkout, manifest["revision"]["selection"], self.policy)
                    require(revision == manifest["revision"] and sha(data) == manifest["sha256"],
                            "stale_candidate")

                def validate():
                    nonlocal checking
                    checking = True
                    if manifest:
                        confirm_tree(*checkout, revision, stamp)
                    elif checkout:
                        confirm(*checkout)
                    checking = False

                checking = False
                yield checkout, validate
                if not writing:
                    validate()
        except DeskError as exc:
            if manifest and checking and exc.code != "git_busy":
                self._invalidate(run, manifest["id"], exc.code)
            raise

    @contextmanager
    def _packet(self, run, selection, *, writing=False):
        selection = Selection.model_validate(selection)
        scope = self._transition(lambda tx: tx.authorized(run))
        state = self.inspect(run)
        require(self.clock() < selection.expires <= state["expires"], "expired")
        manifests = self._load(run, [p.artifact for p in selection.items], remote=True)
        trees = [m for m, _ in manifests.values() if m["method"] == "tree"]
        require(len(trees) <= 1, "stale_candidate")
        with self._current(run, trees[0] if trees else None, writing=writing) as (checkout, validate):
            protection = digest(checkout[1]) if checkout else "report_only"
            packet = run_delivery.build(run, state["attempt"], scope, state["grant_digest"], selection,
                                        manifests, protection)
            yield packet, validate

    def proposal(self, run, selection):
        """Owner-only preview. Never disclose a partial packet or expand an old guest."""
        with self._mutex, self._packet(run, selection) as (packet, _):
            return packet.brief, packet.checksum

    def approve(self, run, selection, shown):
        """Explicit synthetic owner action on the exact proposal."""
        with self._mutex:
            with self._packet(run, selection, writing=True) as (packet, validate):
                effect = self._commit("approved", lambda tx: tx.approve(packet, shown), validate)
            self.flush(run)
            self.checkpoint("approval_audited")
            return effect

    @staticmethod
    def _selection(row):
        try:
            binding = json.loads(row["binding"])
            require(digest(binding) == row["fingerprint"], "corrupt")
            return Selection.model_validate_json(json.dumps(binding["selection"]))
        except (ValueError, KeyError, TypeError, RecursionError):
            raise DeskError("corrupt", "Cannot validate the approved selection.") from None

    def retry(self, effect, shown):
        """Explicit owner reapproval. No effect is dispatched by this operation."""
        with self._mutex:
            row = self._transition(lambda tx: one(tx.db, "SELECT * FROM deliveries WHERE id=?", effect))
            require(row["state"] == "held" and row["reason"] == "git_busy" and row["epoch"] is None,
                    "not_retryable")
            run = row["run"]
            self.flush(run)
            with self._packet(run, self._selection(row), writing=True) as (packet, validate):
                self._commit("retried", lambda tx: tx.retry(effect, packet, shown), validate)
            self.flush(run)
            self.checkpoint("retry_audited")
            return effect

    def deliver(self, effect, recipient, receive):
        with self.in_flight():
            with self._mutex:
                row = self._transition(lambda tx: one(tx.db, "SELECT * FROM deliveries WHERE id=?", effect))
                require(row["state"] == "pending", "not_pending")
                run = row["run"]
                self.flush(run)
                dispatched = False
                try:
                    selection = self._selection(row)
                    require(type(recipient) is Recipient and selection.recipient == recipient, "wrong_recipient")
                    require(callable(receive), "unavailable")
                    with self._packet(run, selection, writing=True) as (packet, validate):
                        self.checkpoint("verified")
                        self._commit("sending", lambda tx: tx.handoff(effect, packet), validate)
                        dispatched = True
                    self.flush(run)
                    self.checkpoint("dispatch_audited")
                    # The audit append can block. Fence changed inputs again at
                    # the last local boundary, before opening the channel.
                    with self._packet(run, selection) as (current, _):
                        require(current.checksum == packet.checksum, "stale_preview")
                except DeskError as exc:
                    self._failure(run, "deliver", effect, exc.code, dispatched=dispatched)
                    raise
                self._check()
            # No SQLite writer, Git lock or mutex during a call. Cancellation
            # after 'sending' cannot retract bytes. A late reply is history only.
            def access():
                with self._mutex, self._packet(run, selection) as (current, _):
                    require(current.checksum == packet.checksum, "stale_preview")
                    self._transition(lambda tx: tx.access(effect, packet))

            try:
                reply = run_delivery.transfer(effect, recipient, packet, receive, access)
                self.checkpoint("consumed")
            except Exception:
                reply = None

            def finish(tx):
                tx.load(run)
                tx.result(effect, reply)
            self._commit("receipt", finish)
            self.flush(run)
            self.checkpoint("receipt_audited")
            require(reply, "submission_uncertain")
            return reply

    def inventory(self, run):
        """Owner metadata only. Expiry never frees evidence or a publication hold."""
        def inspect(tx):
            tx.load(run)
            tx.expire()
            return tx.r, tx.now, tx.artifact_ids()

        def metadata(tx, key):
            tx.load(run)
            return tx.manifest(key), tx.invalidated(key)

        with self._mutex:
            protection = "quarantine"
            try:
                with self._checkout_lock(run, allow_import=True) as checkout:
                    protection = digest(checkout[1]) if checkout else "report_only"
            except DeskError as exc:
                protection = exc.code
            state, now, keys = self._transition(inspect)
            vault = self._vault(run)
            sizes = vault.usage()
            used = sum(sizes.values())
            artifacts = {}
            for key in keys:
                try:
                    m, prior = self._transition(lambda tx: metadata(tx, key))
                except DeskError as exc:
                    if exc.code != "corrupt":
                        raise
                    self._invalidate(run, key, "corrupt")
                    artifacts[key] = dict(manifest=None, status="corrupt", pinned=True, expired=True)
                    continue
                sizes.pop(key, None)
                status = prior or m["validation"]
                try:
                    vault.verify(key, m["size"], m["sha256"])
                except DeskError as exc:
                    status = exc.code
                    self._invalidate(run, key, status)
                expired = bool(state["cancel_requested"] or now >= m["expires"])
                if m["method"] == "tree" and status == "captured" and not expired:
                    try:
                        with self._current(run, m):
                            pass
                    except DeskError as exc:
                        status = exc.code
                artifacts[key] = dict(manifest=m, status=status, pinned=True, expired=expired)
            def outcomes(tx):
                # Verifying a parent above can have invalidated later rows in this page.
                tx.load(run)
                for key, item in artifacts.items():
                    if item["status"] in ("captured", "background"):
                        item["status"] = tx.invalidated(key) or item["status"]
                return tx.delivery_inventory()

            deliveries = self._transition(outcomes)
            closed = state["phase"] in ("failed", "cancelled")
            review = {k: state["updated"] + days * DAY for k, days in (("temporary", 7), ("evidence", 30))}
            return dict(artifacts=artifacts, orphans=sizes, deliveries=deliveries, bytes=used, quota=self.quota,
                        protection=protection, review=review if closed else None)
