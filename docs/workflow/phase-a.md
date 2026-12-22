# Recovering one standalone Run

I limited [Phase A](../plans/2026-12-22-orchestration.md#a-recover-one-standalone-run) to a disposable Python fixture. It has no application entry point. The normal desk still opens version 2. A Run refers to a project and can have zero plans, objectives and terminals. It cannot change an objective. The proof ends at collection, a hold or fenced closure.

## Trying the fixture

Run the following from `core/` in a disposable test environment with the existing locked dependencies. The subprocess tests use the same Python environment and private directories under `/tmp`.

```sh
uv run --locked pytest -q tests/test_runs.py tests/test_run_recovery.py tests/test_phase_a_review.py tests/test_phase_a_r1_review.py
uv run --locked pytest -q tests/test_desk_migrations.py tests/test_desk_store.py tests/test_audit.py
```

[The fixture](../../core/tests/test_runs.py) supplies one trusted owner, a clock in UTC milliseconds and a function that records fake calls. [Runs](../../core/src/abel_core/runs.py) takes an explicit private directory under `/tmp`. Never give it shared state, real data, credentials or a provider. The harness is trusted to supply authenticated observations, a truthful clock and a complete set of currently valid grant digests on restart. The default set is empty. The Python methods are private to the harness. They provide no authentication for a wire peer.

1. `request(Create(...))` records the immutable scope, including the fixture's explicit checkout identifier, and returns a one-use challenge. The hold awaits an explicit decision. `request(Decide(...))` binds the displayed version and digest. A yes reserves the attempt, resources and one pending effect together with the reply. A no closes the request. The fixture has one policy and one scope version. It grants no real rights.
2. `inspect(run, after)` shows current rows and up to 64 ordered events after a sequence number. Use the same owner request ID and identical input to recover a lost committed reply. A changed input conflicts. A second ID for a consumed challenge returns the original decision state with `already_decided`.
3. `dispatch(effect)` is explicit. It exports pending audit records, checks the pins, clock and resources and commits `sending` under the executor epoch. It exports dispatch before calling the fake outside SQLite. A structured start gets separate thread and turn effects. A synchronous receipt or later `receive` records the exact ticket. An opaque launch has only a process receipt.
4. `question` binds one reverse request to the exact operation, item, launch, thread, turn and connection. EOF withdraws unsent answers. `reconnect` needs the stored turn receipt and creates a new connection. A reused RPC number confers no authority.
5. `request(Cancel(...))` withdraws queued work and fences the generation. A known job gets one stop effect. A late turn goes straight to that stop. `observe` records partial results, terminal state, exit, writer reconciliation and cost separately. Only confirmed terminal state, exit and resolved writers complete cancellation of a sent job. Abandonment can close failed after local cleanup while the remote result stays unknown.
6. The harness calls `deadline` on an active deadline. No background thread, heartbeat, model or idle scheduler is installed. Reviewer interruption is a fixture state only. It can request a new owner decision on the same input after exit and writer reconciliation. No verifier, verdict parser or correction loop runs here.

## Transaction and recovery boundaries

[The locked desk](../../core/src/abel_core/run_store.py) takes nonblocking exclusive locks on the directory and `desk.executor.lock` before migration. It checks private ownership, directory and lock identity, a durable random marker, the opened desk identity and the SQLite generation. A fork drops the lock descriptors. Closing during a call is refused. The singleton generation advances in a committed transaction before recovery. Suspension grants no right to take over.

[Transitions](../../core/src/abel_core/run_state.py) run under the existing `BEGIN IMMEDIATE` writer. Each changed Run version has one immutable event. Audit export uses a separate cursor. On takeover a pending start can be revalidated against an independently supplied grant. An interrupted send becomes `submission_uncertain`, even when the external counter is zero. No path puts it back in pending. Only a unique matching ticket in trusted structured fixture history allows `reconcile` to attach a missing receipt. Missing, ambiguous and opaque histories stay held. Reopening does not start a worker. Revoked or expired work is fenced and known jobs can receive a stop.

[Reservations](../../core/src/abel_core/run_resources.py) count open agent terminals and live synthetic slots together. A stop acknowledgement frees nothing. Exit releases capacity. Checkout reuse needs separate writer reconciliation. Synthetic cents are reserved against Run, role and shared ceilings in the same transaction. Each attempt has one maximum liability. The three rows represent the same operation against different caps and must never be added together. Unknown exposure crosses UTC midnight. A reliable settlement replaces it once on the settlement day. Excess freezes admissions. The synthetic cloud competitor uses no local slot. No production spending path reads this ledger.

[Audit](../../core/src/abel_core/audit.py) validates a closed projection before opening the dedicated private `run-audit.jsonl`. IDs are core UUIDs. Private inputs, external IDs, exception text and partial results stay out. The fixture checks existing records by event ID on retry and syncs before advancing the cursor. An invalid, torn or oversized log blocks further sends. Inspection exposes `audit_pending`. Preserve the log and resolve storage failures before retrying `flush`. A send already marked sending stays uncertain after interruption. The bounded log scan is for this small proof only.

## Migration and rollback

[Version 3](../../core/src/abel_core/desk_store.py) appends six tables for Runs, attempts, events, requests, effects and reservations, plus one executor row. Existing projects are referenced by foreign key. Retained Run history prevents forgetting its project. No removal or pruning interface ships here.

Fresh creation commits all steps together. For an existing file the desk makes and verifies a private SQLite backup before each step, including committed WAL pages. The pre-v3 copy is `desk.db.before-v3-*.bak`. The step, foreign key check and version commit together. Failure keeps the last committed version. A newer desk is refused. The ordinary v2 reader also refuses v3.

First disable dispatch and revoke grants. Reconcile possibly sent work, charges and audit records against the independent counter. Prefer retaining the readable newer desk. For an explicitly chosen rollback stop all writers, preserve the newer database, sidecars, lock file, audit and external evidence separately, and check the matching backup's version, integrity and foreign keys. Restore a copy into an empty private directory with no older sidecars. Keep it fenced. Do not copy back consent or assume a restored file undoes any effect. The v2 copy lacks every later Run and every later Workflow edit. No automatic restore, downgrade or cleanup is provided.

## Evidence for independent review

The IDs below refer to the [failure injection matrix](../plans/2026-12-22-orchestration.md#failure-injection-acceptance-tests). All amounts, output and identities are synthetic.

| Cases | Test evidence |
|---|---|
| T1, T2 | [Process loss](../../core/tests/test_run_recovery.py) at 14 boundaries from the decision transaction to the committed turn receipt, including both intent appends. A separate synced counter distinguishes no call, one accepted call and one committed receipt. Missing and duplicate matches stay uncertain. |
| T3 | [Opaque launch](../../core/tests/test_runs.py) lost at capacity. Abandon leaves the slot busy until death, the checkout quarantined until reconciled and money reserved. |
| T4 | Two real starters, a suspended holder, forced process death and fork descriptor checks. [Store tests](../../core/tests/test_desk_store.py) change the epoch and replace the lock. |
| T5–T7 | Duplicate creation and approvals before and after restart, changed digest, stale version, double click, wrong yes type and expiry. Count calls and durable decisions. |
| T8 | Reuse RPC 1 after EOF with an outstanding card and with a committed unsent answer. Only a fresh decision can produce a reply. |
| T9 | Advance fake time 200 ms during a send. Check one targeted stop, late output and cost, with and without proof. Also cancel inside a blocked callback and recover a lost turn after cancellation. |
| T10 | Drop a partial reviewer result with prior counts 0, 1 and 2. Preserve partial evidence and digest. Require a new decision after exit. |
| T12 | Both admission orders and a simultaneous race for 150 and 75 cents against 200. Check midnight, duplicate and conflicting settlements, profile limits and overrun. |
| Storage and audit | [Migration tests](../../core/tests/test_desk_migrations.py) compare all v2 rows, including links, bindings, claims and merge chains. Exercise older and newer files, backup failure, disk failure and deferred commit failure. [Audit tests](../../core/tests/test_audit.py) require zero bytes on invalid inputs. Run tests include real SQLite page exhaustion, simulated write failures and idle observation. |

### Additional disposable checks

- At `2f4a002df0dfc005032098ddeb22bdc61f0b101d` the complete core suite had 3,354 passes and 9 skips. The candidate had 3,432 passes and the same 9 skips, with no warnings. All 78 additions passed. Three protected guest cases lacked their sandbox prerequisites, five live cases were off and the test environment could not seal a user credential.
- With a pending reservation, a five-second idle sample showed one thread, zero effects, unchanged desk and log modification times, and 36,340 KiB process RSS at both ends. The process CPU clock advanced about 14 microseconds. This is a short fixture observation in the test environment.
- In a separate restore rehearsal I opened a v2 fixture with one project, approved a pending synthetic launch and reopened without its grant. It closed cancelled with zero calls. A copy of the verified pre-v3 backup opened with the v2 reader in an empty directory. All 13 original tables matched, including SQLite's sequence table, and the preserved v3 file still had all 20 tables and the same rows as before restoration.

### Independent review R1

The [five supplied regressions](../../core/tests/test_phase_a_review.py) failed on the original candidate alongside 158 passing tests. The same six modules passed all 184 cases after remediation, including 21 additional checks. The review file is unchanged. The full core suite went from 3,432 passes before adding those tests to 3,458 passes after R1, with the same nine skips and no warnings.

| Finding | Recovery rule |
|---|---|
| A-R1 | Local exit releases the slot. A late live turn still needs its own targeted interrupt. A pending remote stop survives local exit until a terminal observation makes it unnecessary. Checkout and spending proofs remain separate. |
| A-R2 | An in-budget settlement from an earlier attempt advances the expected version only for a currently valid pending effect on the current attempt and executor. Dispatch still checks the grant, scope, connection, deadline, reservations and budget. A stale effect stays stale. |
| A-R3 | Save the ticket returned by `reconcile` for a uniquely matched active turn. It carries the current executor and connection epochs. Use it for observations and new questions. After EOF, `reconnect` needs the stored receipt. Old cards stay invalid. |
| A-R4 | After repairing audit storage, flush and retry the identical cancellation request. The saved reply is returned and any outstanding pending stop goes through normal audit and dispatch. A sending or uncertain stop cannot be retried this way. |
| A-R5 | Every export checks the entire bounded log, even after finding the event ID. Invalid timestamps, IDs, field types, extra or duplicate fields, repeated IDs and torn lines block dispatch. The original bytes remain available for diagnosis. A cancellation fence can commit while export is blocked. |

The R1 restore rehearsal again matched all 13 original tables and preserved all 20 newer tables. The five-second idle sample recorded one thread, zero effects, unchanged log and database modification times, 36,444 KiB RSS at both ends and about 15 microseconds of process CPU time.

### Independent review R2

The [two new probes](../../core/tests/test_phase_a_r1_review.py) failed on R1 alongside 184 passes. Reconnection failed with `closed` and a replacement review request failed with `conflict`. All 203 cases in the seven modules above passed after the fixes, including 17 additional ordering and guard checks in [test_runs.py](../../core/tests/test_runs.py). Both supplied review files retained their original SHA-256 digests.

The complete core suite went from 3,458 passes at R1 to 3,477 at R2 with the same nine skips and no warnings. The affected modules cover T1–T10 and T12. I also ran the 27 explicitly numbered cases separately and all passed.

#### A-R6 · Confirming a permission reply after takeover

Use `reconcile(reply, history)` with a unique match for the original delivery. A confirmed answer stays on its original connection. With current authority and no other unresolved delivery on the active attempt, the hold changes from `submission_uncertain` to `restart`. Now call `reconnect` with the exact stored turn receipt in the same executor. It checks the grant and deadline again and returns a fresh observation ticket. An EOF also requires outstanding answers to be reconciled before reconnecting. No answer is sent again. A new permission needs a new request and decision.

#### A-R7 · Settlement before a review decision

Settlement advances the Run version. The old decision still fails with `stale_version`. Inspect the Run and submit `ReviewAgain` with its current version and a new request ID. Reusing the earlier ID only retrieves the original response. The replacement challenge requires an incomplete, exited reviewer on the same input and a stale review card or the original `fresh_review` hold. The correction count stays unchanged. Only a separate yes can reserve another attempt under the current limits. Dispatch remains explicit.

#### Additional disposable checks

I stopped a child process with `os._exit(77)` after the fake synced the permission reply to independent history and before SQLite received it. The next executor confirmed the reply and reconnected to the original turn. I interrupted that reviewer, confirmed exit and writer reconciliation, opened a review card and settled the attempt. After another restart the old decision failed and a fresh card required explicit approval. The counter recorded one thread, one turn, one reply and zero recovery calls.

I repeated the restore rehearsal with a disposable desk. All 13 original tables matched the restored v2 copy, all 20 v3 tables remained intact and integrity and foreign key checks passed. A five-second idle sample with a pending reservation showed one thread, zero effects, unchanged desk and audit modification times, 36,272 KiB RSS at both ends and about 13 microseconds of process CPU time.

### Review checklist

- Check the lock lifetime, generation comparison, crash windows and the preservation of every v2 row and trigger. Verify ordinary startup cannot select v3.
- Trace a duplicate yes, stale connection, late receipt and interrupted stop through the writer. Confirm no ambiguous effect can be redispatched.
- Compare the three resource release proofs and check simultaneous budget admission, rollover and late settlement.
- Inspect the audit projection and append-to-cursor crash gap. Check that inspection and cancellation remain available when export fails.
- Keep provider correlation, containment, subscription and billing controls, independent verification, T11, Git publication, IPC, deployment and scheduling gated separately. This fixture establishes none of them. Process interruption does not simulate power loss or a hostile same-account writer.
