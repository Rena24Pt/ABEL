# Private artifacts and delivery in a disposable Run

**2026-12-26 · I accepted Phase C through R2 for offline fixtures only.** On 2026-12-25 R2 on the `a915fe2` baseline was awaiting review. I accepted the [Phase A](phase-a.md) and [Phase B](phase-b.md) foundations. This is the offline [Phase C](../plans/2026-12-22-orchestration.md#c-freeze-the-work-and-deliver-a-small-brief) implementation. The last positive result here is a correlated receipt for a specific packet. No test verdict, review, acceptance, commit or publication follows. Manual behaviour and the production desk stay unchanged.

## Exercise it

From `core/`, with the locked dependencies cached, Git 2.45 or newer, Linux memfd support and working offline Bubblewrap isolation, run the following. The full suite also needs private sockets for its local stand-ins.

```sh
uv run --offline --locked pytest -q --tb=line tests/test_phase_c_r2.py
uv run --offline --locked pytest -q --tb=line tests/test_phase_c_r1.py
uv run --offline --locked pytest -q --tb=short tests/test_phase_c*.py
uv run --offline --locked pytest -q --tb=short tests/test_phase_c*.py -k death
ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short \
    tests/test_runs.py tests/test_run_recovery.py tests/test_phase_a_review.py \
    tests/test_phase_a_r1_review.py tests/test_run_adapters.py tests/test_phase_b_review.py \
    tests/test_adapter_recovery.py tests/test_agents.py tests/test_compose.py tests/test_codex.py \
    tests/test_sessions.py tests/test_handoff.py tests/test_desk_migrations.py tests/test_desk_store.py tests/test_audit.py
uv run --offline --locked pytest -q --tb=short tests/test_git_isolation.py tests/test_git_publish.py \
    tests/test_git_remediation.py tests/test_git_tools.py tests/test_git_upgrade.py tests/test_worktrees.py
ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short
uv run --offline --locked python -m compileall -q src tests
```

[The pilot fixture](../../core/tests/phase_c_lab.py) creates its own temporary lab, Git history and index, owner policy, clock, roles and fake receipts. Only trusted test setup runs host Git on this synthetic data. Use a new private lab under `/tmp`. Never point this code at real data or a live checkout.

For example, in a test using the `pilot` fixture, the following sends one explicitly selected working file to a fresh structured receiver.

```python
from phase_c_lab import REVIEWER, receiver

m = pilot.d.snapshot(pilot.run, ("source",), recipients=(REVIEWER,))
selection = pilot.packet_for(m, REVIEWER, "work", "source")
brief, shown = pilot.d.proposal(pilot.run, selection)
effect = pilot.d.approve(pilot.run, selection, shown)
calls = []
receipt = pilot.d.deliver(effect, REVIEWER, receiver(REVIEWER, calls))
assert calls[0][1] == {"work/source": b"source\n"}
assert receipt.packet == shown
```

The role names stand for data destinations. No reviewer, test runner or provider runs in this example. The fixture owner alone calls `protect`, selects sources and recipients and approves the displayed digest. As in Phase B, the harness supplies authentic identities, a truthful clock, current grants, channel and supervisor facts. A provider frame has no path to those methods.

## Boundaries and storage

| Module | Responsibility |
|---|---|
| [run_artifacts.py](../../core/src/abel_core/run_artifacts.py) | Extends `AdapterRuns` with preflight, explicit collection, owner preview, consent, dispatch and inventory. Holds the executor mutex during local preparation. No scheduler or background work. |
| [runs.py](../../core/src/abel_core/runs.py) | Provides a final pre-send check after dispatch audit. A and B have no added checkout requirement. |
| [run_catalog.py](../../core/src/abel_core/run_catalog.py) | Adds the disposable v4 step and Run transitions. Artifact and hold records, invalidations and delivery state share the locked SQLite writer and executor epoch. |
| [run_storage.py](../../core/src/abel_core/run_storage.py) | Opens each path component by descriptor. Checks mount IDs, ownership, modes, link count, regular type, path and file identity. Writes exclusive opaque files, syncs and rehashes them. |
| [run_snapshot.py](../../core/src/abel_core/run_snapshot.py) | Validates the linked bare fixture, holds the Git lock and reads the complete bounded base, index and working inventory. Uses protected Git for tree, index, ignore and object data. |
| [run_delivery.py](../../core/src/abel_core/run_delivery.py) | Validates the exact selection, renders a deterministic short brief and bounded input, supplies sealed files or structured bytes, and checks consumption and acknowledgement. |
| [audit.py](../../core/src/abel_core/audit.py) | Adds three operation names to the closed Run projection. Paths, names, private IDs, prompts, hashes, packet bytes and diagnostics stay out of the audit log. |

The desk is `LAB/desk/desk.db`. The catalog adds `managed_holds`, `report_imports`, `artifacts`, `invalidations` and `deliveries` only when opening `ArtifactRuns`. Ordinary desks remain v2. The A and B fixtures still use v3. To exercise the optional upgrade use a quiescent B worker fixture with its current grant. A populated Phase A desk and active B work are refused before the v4 commit. The inherited upgrade verifies a private pre-v4 backup. Use the same fixture type on subsequent opens.

The v4 step records already collecting B workers by Run, attempt and grant. Only such an import with no protection record or protection event can deliver reports independently. Once protected, even a background report requires the managed association. Missing or conflicting protection blocks use. An earlier experimental v4 desk lacking the import table cannot establish report-only provenance by absence. Keep the old evidence. There is no inference of consent for old packets whose binding lacks the protection digest.

The desk is excluded from the fixture policy, including resolved aliases. No application tool, search provider, ordinary export or agent home is connected to this store. The owner inventory reads metadata and rechecks evidence. No path supplied by a recipient selects a host file.

### Capture and provenance

1. A correlated structured worker turn must reach `collecting` with exit, reconciled writers, resolved deliveries and current authority. A known nonzero exit blocks capture. Store a capture intent and export it before collection. A completion message alone produces no artifact.
2. Select a plain UTF-8 report below `LAB/inputs` by relative name and expected SHA-256, or enumerate the precise eligible paths in a protected fixture. The owner supplies external provenance. A report without a matching source revision is background material. An edit or replacement during collection stops the import. Subsequent edits cannot change the frozen report.
3. Stage bytes in `LAB/desk/evidence/RUN/ID` using exclusive creation. Directories are 0700 and files 0600. The random ID never comes from the source name. Flush the file and containing directory, then repeat collection and compare bytes and identities. Inside the provisional transaction, rehash the staged file and recheck the selected report or the complete working inventory, index and Git pins. Commit the manifest, capture event, supersession and dependent holds together.
4. The private manifest binds Run, attempt, scope, producing role and identity, launch or picker, source revision, capture method, UTC milliseconds, media type, byte count, SHA-256, parent manifest and content digests, sensitivity, named recipients, expiry and validation. A tree blob holds unique byte sequences. The manifest identifies each layer's names, modes, offsets, sizes, text eligibility and digests. Both the blob and manifest matter.
5. The policy checks the written and resolved paths. Recheck `check_read`, local-only restrictions, the off-machine policy and secret shapes before disclosure. Unknown material stays local. A blocked path is refused. A suspected secret is denied and unavailable for preview or delivery. A derived report keeps all ancestor pins, the narrowest expiry and only common recipients. A clean scan grants no consent.

The synthetic limits are 64 KiB for report preview, 512 KiB for a report or text brief and 256 MiB of artifact bytes per Run. The packet also has a 512 KiB ceiling and a recipient budget, conservatively charging one synthetic token per encoded byte. The small Git fixture permits 256 entries, eight path components, 4 MiB per file and 16 MiB of distinct tree payload. Overflow stops the operation. No clipping, archive extraction, bundle import or automatic splitting occurs.

### Publication hold and T11

The original Manual supervisor can sync after the sandbox returns, including a nonzero return. The [existing Git contract](git-security.md#viewing-and-importing-commits) also permits an explicit confirmed retry. I kept that lock lifetime, journal, hook behaviour and recovery path intact. I did not try to turn an ordinary checkout into a managed one with a removable flag.

The pilot provisions a dedicated `LAB/fixtures/CHECKOUT/private/generation-ID/repository.git` and a linked `worktrees/candidate` beside the private root. Git's common directory is a bare repository. Manual `gitbox.layout` requires the linked common directory to be named `.git`. The pilot also uses a separate `refs/heads/fixture-CHECKOUT` ref and no Manual `agent-git` store. The Manual guest setup, CLI, publication and removal paths cannot adopt this layout. A missing catalog entry cannot make it eligible. There is no release, rotation, sync or publication method in C.

Before the first managed dispatch, `protect` takes the existing nonblocking `git_state.exclusive` lock and records the Run, attempt, unique checkout, canonical repository, worktree and linked entry, private root, active generation, object directory, lock identity, config, base, HEAD and assigned ref. An independent immutable Run event pins the association. After exporting the dispatch event, the desk reacquires the lock, matches the ticket, epoch, version, reservations, grant and admission, and checks pins again. It releases the SQLite writer, Git lock and mutex before invoking the fake. A failure at that boundary leaves the ticket uncertain and unrepeated. Stop remains available independently. The B writer reservation can end, but the ID remains single-use. An older quiescent B assignment can bind a fresh private fixture before collection. No actor receives the Git paths or metadata.

Collection and delivery reacquire the Git lock after writer reconciliation. The protected reader uses an empty synthetic work directory, pinned HEAD and index bytes, the fixture's root ignore file when present and a read-only object store. It inherits no repository programs, global config or agent home. Only loose branch refs, a normal full index and an unchanged private tip at the assigned base are supported. HEAD must name the assigned ref. The actual HEAD and private tip therefore coincide in this pilot. A private commit would require separate checks and approval.

The collector compares the complete base and staged object maps with descriptor reads of the working files. It records staged and unstaged changes, exact unambiguous renames, additions, deletions, mode changes, binary digests and omitted paths. Ambiguous moves remain additions and deletions. Unselected tracked changes, transformations, submodules, links, special files, unsupported settings or uncertain coverage stop collection. Ignored and unrelated files stay out. No Files display limit contributes to this decision.

A changed candidate or target, or inability to establish integrity, durably retires current tree authority. Earlier receipts and bytes survive. Restoring the original source cannot restore invalidated authority. Capture a fresh snapshot and approve its new binding. A wrong packet request does not invalidate a healthy source. A held Git lock or ordinary Git lock file pauses the check. A linked or unsafe lock entry is an integrity failure. T11 uses a pinned delivered snapshot as the stand-in for a future accepted result. C cannot create an acceptance.

### Recipient isolation and recovery

The brief contains the original task, constraints, expected output, checks, missing items and a sorted list of read-only paths, modes, sizes and digests. Only explicitly named destinations can receive the selected text. The worker can receive the selected report. The reviewer and verifier cannot. The verifier alone can select staged bytes. No recipient gets private history, binary attachments, a writable checkout, inherited instructions or a whole-store mount.

The decision seals the Run, attempt, scope, grant, protection, exact manifests, selection, recipient identity, role, destination, channel, budget, expiry and encoded packet digest. Identical approvals retrieve the same effect. A new channel gets either a narrow read function over sealed Linux memory files or one bounded structured JSON input. No artifact bytes enter process arguments. Before the callback and at each read, the fixture rebuilds the exact authorized packet, revalidates the live candidate where applicable and checks the lease and sending record. A valid acknowledgement must match the effect, packet and recipient after every required input was read. The callback is a trusted synthetic channel. The proof covers transfer through the fixture. Comprehension and OS isolation of hostile Python code remain unproven.

For a delivery held by `git_busy` before dispatch, wait for the other operation to finish. Preview again with `brief, shown = pilot.d.proposal(pilot.run, selection)`. After an explicit decision on that preview, call `pilot.d.retry(effect, shown)`. This appends a decision for the same effect and returns it to pending. A separate `deliver` call is required. The desk checks the prior unsent contention event, absence of any dispatch or receipt, current permission, expiry, packet equality and absence of other unresolved sends. Ordinary approval stays idempotent. No other hold is retryable.

| Interruption | Recovery |
|---|---|
| Before protection commits | No managed dispatch. Inspect the association before explicitly registering it. A committed hold survives restart. |
| File without manifest | Inventory lists an orphan. It has no read capability and still counts toward quota. Preserve it in place. |
| Manifest commit acknowledgement lost | Inspect the immutable capture event. `capture_committed` identifies an installed result. If the desk cannot resolve the outcome, `capture_unknown` requires reopening and inspecting it before proceeding. |
| Missing or changed evidence | Report unavailable or corrupt, invalidate dependent use and preserve the original references. A lost file still consumes its reserved size. |
| Inconsistent catalog or delivery projection | Compare each reference with immutable history. Expose a corrupt entry separately, keep healthy siblings inspectable, and refuse to infer available quota or recreate an effect from missing rows. |
| Approved, unsent | Reopen with independently valid grants. Recheck authority, permissions, identities, bytes and expiry before explicit dispatch. Cancellation or expiry withdraws access. |
| Dispatch without a proven outcome | Recovery records uncertainty for a consistent sending row. A contradictory row remains untouched and appears as corrupt. Either case blocks new delivery authority for the Run. |
| Local failure after dispatch, before opening the channel | A matching immutable hold proves the channel never opened. This effect cannot be retried. A different packet requires a fresh decision. |
| Committed receipt | Preserve it once, including after cancellation. No subsequent send or promotion. Audit retry uses Phase A event IDs. |

All evidence remains pinned. Inventory proposes review of temporary outputs seven days after closure and evidence after thirty days. There is no cleanup, tombstone writer or recursive removal. Disable new dispatch, revoke grants and reconcile possible external effects before rollback. Preserve the desk, sidecars, lock, audit, evidence, all generations and external counters together. Use the [stopped restore procedure](phase-a.md#migration-and-rollback) only by explicit decision. A v3 backup lacks the C ledger and cannot restore permission or release any hold.

## Independent review R1

I reproduced C-01 through C-04. The first [regression set](../../core/tests/test_phase_c_r1.py) had 24 failures and five passing controls. The corrections keep the dedicated bare fixture and the existing Manual Git paths.

| Finding | What failed and what the tests now establish |
|---|---|
| C-01 | A lock-exit check could reject an already committed capture. The SQLite commit under the lease is now the point of replacement. Late base, tip, generation, index, working file or report changes roll back the reference and supersession. A prior approval survives rollback. Lost commit returns are distinguished from failed captures. |
| C-02 | A list of selected error codes missed permanent damage. A failed integrity check now retires evidence except for proven contention. Restoration, restart, malformed refs, unsupported files and unsafe modes exercise that distinction. |
| C-03 | The preliminary dispatch check preceded blocking audit work. Final checks now block a changed generation before ticket exposure. Background reports cannot evade a damaged managed association. A positively identified B import can still deliver a report after restart. |
| C-04 | Repeating approval returned a held effect with no way forward. Explicit reapproval after proven unsent contention preserves correlation. Tests reject retries after dispatch, expiry, revocation, source drift and competing approvals. |

The file sync and SQLite commit are separate durability operations. I rely on reconciled writers, cooperating Git lock users, an intact executor and immutable Run events. The final tree check uses file identities, modes, sizes, nanosecond modification and change times, index digest and pinned metadata after two full collections. The Git processes run outside the SQLite writer. A later change is drift against a committed result. Detection occurs on inspection or use. There is no atomic snapshot across filesystems and SQLite, continuous watcher, or protection against a hostile process with the same account rewriting all evidence.

## Independent review R2

The second independent review verified C-01 through C-04 and identified C-05. I reproduced it with the existing `consumed` checkpoint. The child synced the effect ID to a separate file and exited with code 77. The desk still recorded `sending`. Changing that field alone to `held` allowed three more reads through a shorter expiry, a changed missing-items list and a fresh selection of the same bytes. The undamaged control blocked all three.

The previous inventory checked for a dispatch and a nonempty executor epoch. It accepted a hold without proving how the dispatch ended. I now read each effect's immutable events in sequence, then check the mutable row against the resulting state, reason, dispatch epoch, approved binding, expiry and receipt. The dispatch epoch and the SHA-256 of a received acknowledgement stay in private event metadata. The audit projection keeps its existing fields.

| Ordered evidence | Permitted projection |
|---|---|
| Owner decision, or explicit reapproval following the latest unsent contention event | Pending with no epoch, receipt or reason. Reapproval keeps the effect ID and packet digest. |
| Withdrawal before dispatch | Withdrawn for the recorded expiry or revocation. |
| Local failure before channel entry | Held for the recorded reason. After dispatch, the evidence must match the effect and its dispatch epoch. Only pre-dispatch contention can be reapproved. |
| Dispatch without a later outcome | Sending under the recorded epoch. On takeover a matching row becomes uncertain. A missing receipt alone proves nothing about exposure. |
| Received or uncertain outcome after dispatch | The stored acknowledgement must match its recorded digest, effect, packet and recipient. Uncertainty remains unresolved across restarts. |

A missing effect or contradiction appears as `corrupt`. Recovery, expiry, cancellation and artifact invalidation leave the contradictory row intact. A new approval or retry cannot bypass it by changing the packet. An earlier experimental v4 history that lacks required evidence, such as a dispatch epoch, remains preserved and blocked. I added no migration or repair. The check assumes intact immutable Run history. It cannot reconstruct destroyed evidence or prove exactly-once execution outside the fixture.

## Evidence for independent review

All 221 Phase C cases passed together, including the original 49 storage and delivery cases, 43 Git cases, 33 recovery cases, 62 R1 cases and 34 R2 cases. All 49 process-death cases passed again in isolation. The separate Phase A/B regression run passed 595 cases and skipped the three protected guest cases. All 373 Git and worktree regression cases passed. Counts overlap the full suite.

In the original pre-R1 five-second idle sample with an approved unsent packet, the Python process including test helpers had one thread and 72,976 KiB RSS at both ends. The process CPU clock advanced about 15 microseconds. The fake received no new calls and the desk and evidence modification times stayed unchanged. This measures a tiny idle fixture only.

The R2 full offline core run passed 3,889 cases with zero failures and nine skips. Three protected guest cases require slirp4netns and working Bubblewrap. Four live model tests and one live cloud test stayed disabled. One user credential sealing case could reach neither a TPM nor a host key. Private local sockets were enabled for the full run. No provider, model or owner service was used.

| Criterion | Reproducible evidence |
|---|---|
| Integrity and privacy | [Storage and handoff tests](../../core/tests/test_phase_c.py) change selected reports, race replacement, inject traversal, links, simulated UID and mount mismatch, special files, archives, collisions, quota overflow, secret matches and missing parents. They inspect private modes, exact bytes, audit and process boundaries. |
| Recipient binding | The same tests change role, identity, channel, destination, expiry, consent and policy. They withhold reads and receipts, cancel before and during delivery, re-enter dispatch and tamper after the audit append. |
| Snapshot and Git | [Git fixtures](../../core/tests/test_phase_c_git.py) exercise staged-only and dirty layers, renames, deletion, mode, binary, ignores, hidden instructions, unexpected paths, unsafe indexes, busy locks, generation replacement, damaged classification, T11 and reversion after invalidation. They compare Git bytes around normal and abnormal exits, direct publication, CLI sync, inspection, reopen and removal attempts. |
| Trusted checks and Manual compatibility | The pilot rejects local hook overrides and has no commit gate to bypass. [Owner tool tests](../../core/tests/test_git_tools.py) exercise missing trusted settings, failed hooks and scanner runtime errors. The full suite retains Git isolation, publication, remediation, worktree, Manual prompt and A/B review tests. |
| Crash recovery | [Process-loss tests](../../core/tests/test_phase_c_recovery.py) use abrupt child exit at four protection, thirteen capture and twelve delivery points. They inspect a separate synced recipient counter, SQLite integrity and foreign keys, audit recovery, orphan inventory and unchanged Git state. They also exercise the B backup, incompatible fixtures and revocation between exit and writer reconciliation. |
| R1 process loss | [Eleven additional cases](../../core/tests/test_phase_c_r1.py) stop before manifest installation, during five different late source changes, after commit with a further edit, after worker dispatch audit, and at three reapproval boundaries. They check the prior approval, orphan count, permanent invalidation, absence of automatic sends and explicit one-use delivery after restart. |
| R2 delivery recovery | [C-05 regressions](../../core/tests/test_phase_c_r2.py) include nine child exits with an external consumption counter and repeated reopen. They exercise all six delivery states, incorrect epochs, missing outcomes, altered receipts, stale holds after retry, genuine failures before channel entry and preservation of contradictory rows. The initial run had 23 failures and 11 passes. All 34 passed after the correction. |

## Remaining gates

I have no live guest, credential, provider, spending, filesystem power-loss or hostile same-account isolation evidence from these tests. The bare fixture does not establish a safe hold for a production Manual checkout. Before any real use, independently review the namespace and recovery assumptions, define trusted registration and release at every production entry point, prove recipient and credential isolation, and establish trusted hook parity for the exact result. Keep publication, merge and push separately authorised.

[Phase D](phase-d.md) exercises isolated checks, independent synthetic verdicts and corrections in a separate disposable fixture. Its implementation awaits independent review. C still has no automatic testing, verdict parsing, acceptance, scheduling or live pilot.
