# Supervised pilot in one private desk

**27 December 2026.** The offline core and native preview passed independent review and are merged. The read-only integration below awaits independent re-review after two IPC R1 corrections. I kept all execution behind the Python test harness. Manual, Plan, cloud access, security principles, trusted Git operations and the permanent publication holds are unchanged. Synthetic Run-scoped consent cannot authorise live use. The prior [Phase D R1 review](phase-d.md#independent-review-r1) covered the offline foundation. Real containment and all live gates remain open.

## Read-only Mission Control

### Open the authenticated demonstration

From the worktree root on a Linux desktop with GTK4, an ordinary user, a private runtime directory and the cached locked builds, run the following. Use the default `avatar/target` location so that the core can verify the executable. No running ABEL service is needed.

```sh
export ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0
(cd avatar && cargo build --offline --locked --features offline-pilot) &&
  (cd core && uv run --offline --locked python tests/phase_e_ipc.py --policy step --at finding)
```

Look for **Connected · offline pilot**. Open **Review 1**, inspect the negative input and its snapshot, then try **Back**, **Latest**, **Agents** and **Refresh**. Close the window to end the private instance. The driver allows 15 minutes. Run the second command again with `--policy scoped --at accepted --retry 2` and inspect the two attempts on the same input at **Review 2**. Try `--retry 1` for the first review. Each invocation makes a new lab under `/tmp`. Keep the printed directory private.

The [driver](../../core/tests/phase_e_ipc.py) stops at one checkpoint before the window opens. Choose `request`, `checks`, `finding`, `correction`, `reviewed` (clean review awaiting a decision), `accepted` (separate synthetic owner decision), `interrupted` (specify which review with `--retry`), `stale`, `held`, `audit`, `cancelling`, `cancelled` or `unavailable`. Refresh reads that lab again. It cannot advance a step. Only the test driver has the synthetic decisions, clock and simulated guest. The debug feature adds a separate window. There is no entry in the ordinary app or release build.

### Connection and evidence

I used [protocol 29](../ipc-protocol.md#observing-an-offline-pilot-run-protocol-29) with the existing **View v1**. Deployment would require rebuilding the avatar and restarting the matching core and avatar together. There is no voice or notice change. The driver gives the lab its own home, XDG directories, database, audit log and main socket. The core has an empty tool registry and fake model. It checks the exact child PID as well as the usual avatar executable and peer credentials. The primary hello must match. A dedicated desk side connection uses the same primary, PID, generation, connection limit and teardown as other desk connections.

An application desk has no observation source. Only the driver supplies a reader bound to an existing lab, project and Run. Under the lab lock it checks membership in the database before projection. A foreign Run, a closed lab and an absent reader all give the same unavailable result. The public page contains no challenge, grant, report, filesystem location or Git access. No decision message, new listener type, service, production schema change, polling loop or provider is involved.

GTK requests one page at a time on open, Refresh or Reconnect. A refresh has 15 seconds, 16 replies at most and one recovery pass. A gap, stale cursor or change between pages restarts at zero while retaining the verified prefix and version floor. A different selection clears the old context even for identical public IDs. A late reply cannot replace it. The window publishes the working copy only after validating identity, history, receipts and the complete event sequence. Until then, or after disconnect, earlier evidence cannot certify a current acceptance. Closing drops the side and primary connections.

I reproduced a clock-only refresh failing with `Conflicting version`. On the same event version I allow one decreasing remaining-time counter from the pilot clock. A closed cancellation freezes both. The deadline, evidence and authority still have to match. A pending audit export can clear without a new event only after the observer rereads the full sequence. On a cold load I recover past snapshot IDs from contiguous ordered job inputs. Only the latest tree hash is supplied. I leave unknown hashes out.

### What a read can change

`Pilot.view` calls `project` under the executor mutex. It calls `position` before reading the private `inspect` snapshot and building a public page in a separate transaction. The writer still checks the pinned database, epoch and locks. Position checks the ledger, candidate, evidence and any final receipt. It can hold or retire a Run on integrity failure. A busy Git lease or pending settlement can produce a temporary hold. Observation never calls the advance loop, schedules work, dispatches, retries, consumes a challenge, reserves capacity, accepts or cancels.

I traced SQL, trapped forward operations and compared grants, challenges, reservations, attempts, effects, database timestamps and audit bytes. Two fixed-clock projections formerly issued twelve redundant clock updates. Reopening the pinned file also changed its timestamp through a redundant mode change. Unchanged reads now leave both alone. A later clock can still raise the durable high-water mark once, protecting against rollback. Mode repair remains in place. The normal primary connection still logs connect and disconnect.

Changing the final accepted candidate in the lab moved version 60 to 62 on inspection. The core exported one invalidation and one pilot retirement for `stale_candidate`. The receipt remained historical. Restoring the file and reading again produced no further writes. An ordinary pending audit stays pending until an independent export succeeds.

### Verification layers and gates

Keep both live flags at zero. From the root, run these checks with cached dependencies. The last command requires an **already isolated** GTK display. Set `MC_SHOTS` to a new private directory outside the checkout for each capture.

```sh
(cd core && uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e_ipc.py)
(cd avatar && cargo test --offline --locked mission_control::tests)
(cd core && MC_SCREEN=headless uv run --offline --locked python tests/phase_e_ipc.py --transport --at changing --policy scoped)
```

The Python tests include a direct handover test after admission. The explicit `--transport` test uses preconnected Unix descriptors, fresh lab pages, split LF frames, the desk parser and observation handler, the avatar's GIO `Wire` queue and line reader, Rust correlation and the real GTK component in a separate process. It never falls back from an authentication failure. Only the driver can pause delivery and independently accept during `changing`. The viewer read cursors 32 and 60 across versions 59 and 60, then reread 32 and 60 at version 60. A second pair exercises reconnect after EOF. The clock moves between reads for `finding`, `reviewed` and `accepted`.

Run the transport set in Bash from `core/` on an isolated display. Each iteration starts a separate GTK process and uses a new private capture directory.

```bash
export ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 MC_SCREEN=headless
shots=$(mktemp -d /tmp/abel-observer.XXXXXXXX) || exit 1
for sample in request:step:0 checks:step:0 finding:step:0 correction:scoped:0 reviewed:scoped:0 \
    accepted:{step,scoped}:{0,1,2} interrupted:step:1 interrupted:scoped:2 stale:step:0 \
    cancelled:step:0 unavailable:step:0 changing:scoped:0 held:scoped:0 audit:step:0 cancelling:step:0 \
    {busy-finding,busy-accepted,stale-reconnect}:{step,scoped}:0
do
    IFS=: read -r at policy retry <<< "$sample"
    export MC_SHOTS="$shots/$at-$policy-$retry"
    mkdir -m700 "$MC_SHOTS" || exit 1
    uv run --offline --locked python tests/phase_e_ipc.py --transport --at "$at" --policy "$policy" --retry "$retry" || exit 1
done
```

### IPC R1 corrections awaiting independent re-review

**IPC-R1-01.** I held the real checkout lock in the disposable lab at the first finding (version 41) and after acceptance (60). Both stages became `held/git_busy` and returned to their original position on release. The reader rejected all four transitions. The core made no ledger or audit changes. The observer now says **Verification paused** and keeps any receipt unverified. It compares all unaffected fields, retains the prior position and checks the full event sequence again from zero before restoring a current verdict. On a cold load it checks the returned stage, actor, decision and exception against the public evidence and policy. A mixed pass restarts once. Permanent retirement still prevents restoration.

I also withheld the worker's settlement proof. The pending hold at version 15 cleared only when the separate settlement event arrived at 16. It needs no same-version exception.

**IPC-R1-02.** In `stale-reconnect` I saved the public version 60 pages in memory before changing the accepted candidate. I interrupted the viewer after the first real version 62 page, then served the older pages with fresh correlation numbers. The old viewer reported acceptance at 60. The session now retains the highest validated version and the verified prefix privately across interrupted reads. The test rejects two older attempts, then reconnects to the same Run and shows the historical receipt at 62. Replacing the selection clears this state. Late responses from earlier generations cannot set it.

The final three scenarios in the loop run with both policies and need `--transport`. Each uses five preconnected pairs. The two contention scenarios cover refresh under lock, release, a cold read under lock, disconnection and recovery. No new permission, wire field or decision is involved.

Twelve Python observer tests, 36 pure Mission Control tests, a separate GIO framing test, ten isolated preview GTK cases and 26 fresh transport cases passed. The transport runs covered both policies, both retry positions, clock changes, stale and historical evidence, holds, cancellation, audit and absence of a reader. I captured 1240 and 600 logical pixels at normal and enlarged text using a private single-client Wayland test display and Cairo.

| Offline checks | Result |
|---|---|
| Phase E | 167 passed. The real policy comparison and ten crash cases stopped at isolation. The [R1 readiness probe](#r1-test-record) again reported `isolation True True` at `NETLINK_ROUTE`. |
| Observer, desk store, migrations and Run recovery | 155 passed. The broader A/B, recovery, storage and audit group passed 299. The groups overlap. |
| Desk and IPC regressions | 158 passed, 229 failed, 39 errors. The 268 reports included 237 permission errors, 30 tmux start failures and an empty listing. |
| Full core before IPC R1 | 3,451 passed, 469 failed, 303 errors, 9 skipped. Two new tests had a keyword collision and a mistaken expectation of four retirement events. I corrected them and reran the affected groups. Of the remaining reports, 685 included a permission denial, 81 refused isolation and four matched earlier unresolved symptoms in shutdown ordering, two full-mode replies and an empty tmux listing. |
| Full avatar | 347 passed, 37 ignored and one failure at socket bind in `shots::tests::only_a_real_socket_is_photographed`. |
| Avatar build, formatting and Clippy | The debug demonstration built. Scoped formatting and release and debug-feature Clippy passed with warnings denied. Test Clippy reported ten warnings in untouched files. Treating test warnings as errors failed. |

**Open checks.** This sandbox denied Unix socket bind with `EPERM`. The descriptor tests do not exercise peer credentials, production socket options, the Python socket wrapper or GIO socket establishment. Run the authenticated command above on the desktop and verify the controls by hand. The broader core suite requires working local sockets, tmux and containment. Independent re-review of these corrections, desktop verification, real guest isolation and all live gates remain open.

## Mission Control · offline preview for independent review

From `avatar/` on a desktop with GTK4, open the test window with one command.

```sh
MC_PREVIEW=1 cargo test --offline --locked mission_control::by_hand::preview -- --exact --ignored --nocapture
```

Choose **Step** or **Scoped**. Both open at the first review finding. Open the review and its snapshot, then go **Back** and select **Next** to see the correction. Follow the revised snapshot and review. **Latest** returns to the current activity. The circular arrow resets the recording. Escape goes back or closes Agents. Close the window to end the test. Nothing connects to ABEL or submits a decision.

I used the supplied MC-1 specification for `ABEL-Task-Teams.html` (reference SHA256 `e480d20b1e9799ff512b15295bb6149eff19f88d72583ec8c9d04ccdf7d82bd0`). I did not open the external file. I kept ABEL’s native controls and reserved project navigation for the app. Narrow windows use two progress rows and an Agents drawer. The test host adds manual replay controls and labels the simulated guest.

The [recorder](../../core/tests/test_phase_e_preview.py) saves ten incremental `Pilot.view` v1 pages per policy. From `core/`, run `ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest tests/test_phase_e_preview.py` to compare fresh private labs, allowing only opaque ID renaming. Substitute `python tests/test_phase_e_preview.py` for the pytest invocation to write fresh captures under a new private temporary directory. The trusted fixture sets up disposable Git generations before the Run. I count owner events against lab intents, including final acceptance. The simulated clock advances only at selected boundaries.

View v1 gives no project name, task title, process liveness, diff, job timestamps or event-to-job key. I use the requested title, label assignments and keep events separate from job results. Delivery labels use matching effect IDs. The two finding explanations come from the fixed D cases, checked against snapshot IDs, outcomes and the static review example. Each correction refers to its input. The following capture identifies its output. The receipt has no independent revision field. Only a current acceptance links to the current snapshot.

**Preview R1 corrections passed independent re-review.** I reproduced contradictory final claims, identical dispatch labels and lost keyboard focus when checks arrived. The preview now checks the public job history, candidate snapshots and both dispositions before showing a clean final review. A current receipt also requires one owner acceptance after that review in the verified event sequence. The core retains all authority. Activity shows sequence numbers and distinguishes sending a request from running the job. A delivery with no unique matching dispatch stays generic. Both correction steps keep their input and revised snapshot links as checks arrive.

**Preview R2.** I interrupted each review in turn in fresh simulated labs. The milestone keeps both attempts in job order on the same input. A completed retry supplies the verdict only when the earlier attempt was interrupted. The separate decision to retry brings the final intent count to eight for Step and four for Scoped. The two ordinary recordings are unchanged. Run `r2_first_review` and `r2_final_review` separately with the same isolated GTK command below.

The [replay host](../../avatar/src/mission_control/by_hand.rs) compiles only in tests. On an isolated display, set `MC_SCREEN=headless` and optionally `MC_SHOTS` to a new private directory outside the checkout. Run `cargo test --offline --locked mission_control::by_hand::sizes -- --exact --ignored`, then repeat separately for `inspect`, `activity`, `policies`, `partial`, `r1_final_evidence`, `r1_dispatches` and `r1_correction_focus`. Chat entry, owner actions, draft recovery, resource and latency comparisons, hand testing and all live gates remain separate work.

## Reproduce

From `core/`, use an ordinary user, a private `/tmp` and the locked cached environment. [D's runtime](phase-d.md#what-runs-and-what-can-be-trusted) needs Arch x86-64 CPython 3.14, the pinned files, working Bubblewrap namespaces, seccomp and pidfds. [Protected Git](git-security.md#compatibility-and-limits) has its own sandbox. The existing suite also needs private sockets and tmux. Keep live tests disabled. No install or service action is needed.

```sh
export UV_CACHE_DIR="$(mktemp -d /tmp/abel-e-tests.XXXXXXXX)/uv"
mkdir "$UV_CACHE_DIR"
cp -a "$(env -u UV_CACHE_DIR uv cache dir)"/. "$UV_CACHE_DIR"/
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e*.py -k r3
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e*.py -k r2
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e*.py -k r1
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e*.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e*.py -k isolated
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e*.py -k 'not isolated'
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_d*.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_d_recovery.py -k 'r1 and not isolated'
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_d_recovery.py -k 'r1 and isolated'
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_c_r2.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_c_r1.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_c*.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_c*.py -k death
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_runs.py tests/test_run_recovery.py tests/test_phase_a_review.py tests/test_phase_a_r1_review.py tests/test_run_adapters.py tests/test_phase_b_review.py tests/test_adapter_recovery.py tests/test_desk_migrations.py tests/test_desk_store.py tests/test_audit.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_runs.py tests/test_run_recovery.py tests/test_phase_a_review.py tests/test_phase_a_r1_review.py tests/test_run_adapters.py tests/test_phase_b_review.py tests/test_adapter_recovery.py tests/test_agents.py tests/test_compose.py tests/test_codex.py tests/test_sessions.py tests/test_handoff.py tests/test_desk_migrations.py tests/test_desk_store.py tests/test_audit.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_git_isolation.py tests/test_git_publish.py tests/test_git_remediation.py tests/test_git_tools.py tests/test_git_upgrade.py tests/test_worktrees.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked python -m compileall -q src tests
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short
```

I copied the existing uv cache to a fresh private writable directory for the lock. The commands overlap. Each comparison gives each policy a separate new lab. Keep the labs private. The fixture never points at a real desk, Git project, model server, key, account or report.

## The boundary I used

[Trusted test setup](../../core/tests/phase_e_lab.py) creates one project without a plan, three bare Git generations at one synthetic base, an extract and a private decoy. All Git setup ends before the first request. The starting working files for the two correction destinations match the expected preimages. They are separate copies prepared before the Run. Each correction checks that match and edits only its own copy of `task.py`. The repositories, indices and refs stay private and unchanged. The test compares private Git files before and after the Run. There is no import, staging, commit, transfer by hand or publication path.

[The pilot](../../core/src/abel_core/run_pilot.py) has one explicit driver. The trusted harness supplies the clock, synthetic role identities, adapter observations, current grant set and injected failures. Its structured peer receives a thread ticket without task data, then consumes the exact worker packet on the separately recorded turn. It reports execution and completion on B's channel. Exit, writers gone and settlement are separate observations. The starting defect is already in the disposable working file. The B peer simulates the initial assignment. It cannot certify the candidate.

| Call on `Pilot` | Contract |
|---|---|
| `prepare(request, policy="step", human=False)`, then `request(order)` | Prepare the exact scope. Submit one explicit synthetic request for this project. The resulting standalone Run waits for start. |
| `view(run, after=0)` | Return [a frozen v1 view](../../core/src/abel_core/run_pilot_view.py) and up to 32 ordered event summaries. Continue at the returned cursor. Separate the current stage, actor, decision, holds and budget from at most eight historical job references. An older acceptance can remain visible with current authority false. |
| `observer(project, run)` | Bind the one authorised target for this private desk. Only the resulting reader is supplied to the IPC server. |
| `show(run, action=None)` | Show the current choice, deadline, exact material and packet bytes. Start covers the fixed test series. Explicit alternatives are `reject`, `changes` or `cancel`. The paired button for an exception names the exact retry or fresh review. |
| `decide(choice)` | Submit a strict `Choice` with a fresh request ID, the card's project, Run, version, action, challenge, digest, displayed-material hash and affirmative selection of that action. Repeating the original ID and input retrieves its committed reply. A changed input conflicts. A second ID for a spent challenge gets `already_decided`. |
| `advance(run)` | Drive at most one continuation, capture or dispatch. A hold cannot answer its own question. No forward work runs from a read, during idle time or on recovery. A detected integrity failure can permanently retire authority during inspection. |
| `deadline(run)` | Check the supplied clock and fence work at its limit. There is no timer installed by the fixture. |

The Python caller stands in for an authenticated owner. No model or wire peer gets that interface. The full private desk, writer callbacks and supervisor channel are trusted test internals. A future client must receive only the bounded projection and the exact material eligible for its own decision.

## Authority and evidence

[The writer](../../core/src/abel_core/run_pilot_state.py) adds v6 only in an empty private fixture. It screens the locked directory before opening a writable database and refuses existing v2–v5 files. I kept one SQLite writer, the original directory and executor locks, epoch, ordered Run events, reservations, immutable job links and C delivery states. The extra start record pins the original worker input. The final table admits one immutable receipt per Run. Owner request records are immutable too. Application desks still open v2.

The original request and start decision pin the task, selected digest, paths, exclusions, actors, recipients, profiles, check controls, derivation rules, candidate generations, policy, budget and expiry. The grant binds future permitted derivations. Each actual disclosure has a separate exact binding. At reopen I require the independently supplied current grant as well as a matching original question, owner reply and immutable decision. A stored digest alone grants nothing.

C normally imports a report after worker exit. Here an owner-selected input must precede that worker. I used a separate start manifest with C's descriptor checks, policy, classification, sealed private bytes, rehash, packet builder and one-use transfer. The fixed extract is the only selected report file. The raw synthetic report and decoy stay outside the selection. The packet names one structured worker. Each subsequent role gets D's exact view rebuilt from C's frozen inventory. The verifier controls the cases and checks the answers outside the candidate. A reviewer gets a fresh read-only context with the selected base and work, diff, structured coverage and prior findings. A correction gets the worker's own source and the validated findings. No hidden answers, raw reviews, private history or instructions from a report enter the next brief.

For each pending job the same transaction records its basis, immutable predecessor, binding and recipient. Direct decisions have the owner actor, a consumed challenge, a request row and `asked=true`. A bounded continuation has the core actor, the grant and `asked=false`. It never inserts an owner request. Checks use that continuation in both policies. Only the scoped policy can use it for an ordinary correction or eligible review. C and D retain their owner-only decision checks. C's event replay still validates every delivery, including the dispatch epoch, receipt hash and exact contention event. A damaged history cannot create an unsent proof.

| Ordinary path | Owner intents in order |
|---|---|
| Step-confirmed, default | Request, start including checks, correction 1, review 1, correction 2, review 2, accept. Seven. |
| Run-scoped, synthetic only | Request, bounded execution including checks and eligible follow-ups, accept. Three. |

| Candidate | Independent result | Next step |
|---|---|---|
| `x` | The external positive case receives 7 instead of 14. | Correct the magnitude finding. |
| `2 * x` | The two assertions pass. The reviewer recognizes the signed expression on line 4. For −7 that expression yields −14 instead of 14. | Correct the negative-input finding. |
| `2 * abs(x)` | Fresh assertions pass. A fresh review covers the file and explicitly resolves both findings. | Hold at `awaiting_owner`. |

The negative example is a static consequence of D's exact recognized template. It does not add a third external assertion or let the reviewer execute code. [The comparison](../../core/tests/test_phase_e.py) observes actual channel bytes, checks reviewer and edit inputs, counts all owner events and requests before duplicate clicks, compares the final files, and checks distinct Run, grant and evidence identities. The driver asks for each Step-confirmed disclosure by its full card. A retry of a proven unsent Git conflict or a fresh review after interruption is an exception and always needs a separate choice.

At acceptance the writer checks the current version, full evidence fingerprint, grant and scope, ordered jobs, actor and coverage, control results, explicit dispositions, reservations, no unresolved jobs, holds or human requirements and the exact current candidate. It rechecks the provisional write under the Git lease before committing. A lost return can recover only that receipt. Rejection or a request for changes closes this exercise without another send. No synthetic decision grants Git, Plan or live authority.

## Recovery and disablement

* Stop calling `advance`. Submit the displayed cancel choice on an open Run or reopen without forward grants. A cancellation fence withdraws pending sends and interrupts eligible active work. A late outcome can remain in history. Unproven shutdown keeps the reservation. Closing the reader alone does not revoke a grant.
* Reopen the same type of private desk with the same independent fixture pins. Inspect the event cursor, receipts, pending audit and private evidence. Revalidate a pending action before explicit dispatch. Never turn sending back into pending. Compare the external consumption counter and preserve contradictory evidence. A received result cannot be applied twice.
* Audit failure prevents the affected call. After a storage problem preserve the log and retry export by event ID. A committed dispatch without a proven result stays uncertain, even with zero observed calls. Only an immutable pre-dispatch Git contention event can support a new retry card for that same job.
* Preserve the complete private directory, lock, desk and sidecars, synced evidence, orphan files, counters and generations. Never edit records to restore authority. Do not downgrade, import or clean up. Open a new private lab for a new exercise. An old database copy cannot undo external work.
* The ordinary caps are 90 active minutes, 15 minutes per attempt, eight hours of owner wait and 24 hours absolute. Keep at most three worker turns, three checks, three reviews, two corrections across all sources, zero automatic send retries, zero quota wait and zero overage. A dispatched correction stays charged through uncertainty. The start challenge has A's shorter five-minute expiry. Room, checkout reuse, zero-cost settlement and quota have separate proofs.

## Failure matrix and gates

| Invariants and tests | Scope of evidence |
|---|---|
| I1–I3, T1–T4 | A/B lock exclusion, epoch, separate structured thread and turn, quiescence and receipt correlation. [E process exits](../../core/tests/test_phase_e_recovery.py) cover reservations, pending work, dispatch, consumption, returned output, receipt installation and final acceptance. The synced counter is outside SQLite. |
| I4–I6, T5–T9 | Replay, stale choices, duplicate clicks, competing final decisions, cancellation and late outcomes. B retains the disconnected permission and RPC tests. E grants no provider permission or decision channel. |
| I7–I9, T3, T10 and T12 | Separate reservation checks, shared correction count, incomplete reviewer, third issue, missing human check, deadlines, quota and no fallback. A/B exercise the synthetic spending race. No priced or production ledger is enabled. |
| I10, T11 | C's immutable capture and delivery proof, D R1 provisional evidence, exact contention retries and permanent invalidation. E checks drift, disclosure, switched policy, damaged authority, stale acceptance, retained history and unchanged private Git. |
| Out of scope | Publication journal and rollback remain separate Manual regression groups. No publication or restored-consent path exists here. Process death cannot establish power-loss safety, continuous file integrity or protection from an attacker rewriting trusted state. |

The earlier offline reviews do not clear the blocked containment and guest-dependent crash cases here. Draft preservation, keyboard and pointer parity, accessibility, resource and latency measurements against Manual, and a hand-operated trial remain open. Live execution still needs the [decision register](01-orchestration.md#decision-register), applicable E1–E4 and O11 evidence, isolated credentials, proven role permissions and interruption, account-level zero overage, shared spending, separate policy and disclosure decisions and explicit authorisation. No Advisor, fallback, task teams, vault or deployment work is included.

## Independent review R3

The independent review reported 23 passing external R1 and R2 probes and two new findings. I used the R2 worktree at fingerprint `9fa7567f2187f75a7286fa532f580472b9552ffa1de6a4a5f7d29a3626cc697e`. I added the [R3 regressions](../../core/tests/test_phase_e_recovery.py) before changing the implementation. Each uses a new private v6 desk, synthetic receipts and a separate read-only connection to inspect the ledger. None needs a guest.

| Finding | Reproduction before the change | Expected recovery |
|---|---|---|
| E-11 · I3, I5, I7, T9 | After execution, local exit and writer reconciliation, setting only the attempt outcome to completed suppressed the interrupt and closed the Run. Changing that outcome after the stop also let a genuine writer report close the Run. | The original receipted turn gets one interrupt if still outstanding and uniquely proven. It remains fenced until a correlated terminal frame and the corresponding adapter observation arrive. An acknowledgement cannot certify termination. |
| E-12 · I7, T3, T9 | After a genuine completion and local exit, copying the slot proof to the checkout let the Run close without writer reconciliation. | Keep the slot release. Quarantine the checkout pending a matching `writers_gone` observation. The proven terminal turn needs no stop. |

Both faults reproduced on direct cancellation, inspection followed by cancellation, revocation on reopen and absolute expiry. The ninth failure was the writer report arriving after cancellation. All nine persisted `cancelled` across takeover. The three intact controls distinguished a live turn, outstanding writers and a fully quiescent worker. All retained the dispatched quota and unsettled money.

### Shutdown and recovery

The `cancelled` flag records a request. Read the stage to distinguish `cancelling` from `cancelled`. The [E writer](../../core/src/abel_core/run_pilot_state.py) checks the original launch, tickets and receipts independently of the revoked grant. It replays the identity known at each observation. Local exit may refer to a thread before the turn receipt arrives. B can later reconcile that exact turn and direct one interrupt to it. An uncertain stop stays unrepeated.

I check for unsupported projections before processing a new supervisor or adapter report, so the existing duplicate checks cannot discard genuine evidence. A calls `finish` before recording the observation. E defers closure of a dispatched worker until the writer can read the new immutable event in that same transaction. The writer also checks at cancellation, replay, linked job completion and recovery. Terminal evidence, slot release and checkout release each have their own correlation check. Failed and interrupted turns, reconciled history and nonzero process exits can establish shutdown. Acceptance retains its stricter success criteria.

On a contradiction I retain the history, record digests of the disputed fields and withdraw unsupported outcome, exit or release claims. Valid independent releases stand. While proof is missing the view shows `manual_reconciliation` and active time continues. Preserve the private lab and reconcile the original ticket through the trusted supervisor and B history. Never edit the ledger to resume work. Only a proven unused assignment gets its quota back. A local close with no dispatched turn needs local exit and writer proof. A dispatched turn also needs terminal evidence. Billing stays independent even after closure.

### R3 test record

I ran the [commands above](#reproduce) from `core/` using a fresh private copy of the locked offline uv cache. Before implementation, `-k r3` gave **9 failed, 3 passed, 135 deselected**. The same 12 then passed. In an expanded run, three tests used the pre-cancellation checkout state when injecting drift after cancellation. I corrected that setup to require the quarantined state. The remaining failure exposed a late terminal report lost to a projected outcome. These narrower commands also exercised the corresponding writer release and delayed turn.

```sh
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e*.py -k r3_late_proof
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_e*.py -k r3_local_exit_before_reconciled_turn
```

The late-proof group went from two failures and four passes to six passes. The delayed-turn group initially missed both interrupts. Both passed after I replayed receipt identities in order. All 29 final focused desks passed separate SQLite integrity and foreign key checks. Each had a durable cancellation, no grant, no artifact or final receipt, one retained quota unit and three unsettled money rows. I matched every release to its observation and every stop ticket to its original identities. There were 15 stop dispatches across the 29 desks, at most one per desk. Eighteen desks had closed with proof. The other eleven remained fenced, including all nine original failures.

I also inspected both simulated comparison desks read-only. Each had 62 exported events, one acceptance and the expected three checks, two corrections and two reviews in order. Owner events and successful requests both counted seven and three. The final candidate files matched. All 14 report hashes and sizes verified. The Run, grant and report IDs were disjoint across desks.

| R3 locked offline group | Result |
|---|---|
| Focused E R3 | 29 passed, 135 deselected |
| Focused E R2 | 44 passed, 120 deselected |
| Focused E R1 | 38 passed, 126 deselected |
| All E | 153 passed, 11 failed at isolation |
| E isolated | 11 failed at isolation, 153 deselected |
| E without isolated variants | 153 passed, 11 deselected. 105 cases need no guest and 48 explicitly select the canned boundary, including refusals before use. |
| D | 94 passed, 70 failed at isolation |
| D R1 without isolated variants | 22 passed, 36 deselected |
| D R1 isolated | 15 failed at isolation, 43 deselected |
| C R2, C R1, all C and C death | 34, 62, 221 and 49 passed respectively. The death run deselected 172. |
| A/B, recovery, storage and audit | 299 passed |
| Wider A/B with terminal integrations | 467 passed, 50 failed, 78 errors, 3 skipped. All 128 failure or error reports contained a permission refusal. |
| Git and worktrees | 373 passed |
| Compile all core source and tests | Exit zero |
| Full core | 3,447 passed, 467 failed, 303 errors, 9 skipped in 1,150.60 seconds |

These groups overlap. I repeated the [R1 readiness probe](#r1-test-record). It returned `isolation True True`. The sandbox denied `NETLINK_ROUTE` before guest startup. The real policy comparison and ten guest-dependent E crash cases remain unverified. I kept containment and permissions unchanged and used no fallback.

Full core gained 29 passes over the R2 record. The failure, error and skip counts and diagnostic categories matched. I had the earlier workflow record here but no prior raw log for a case-by-case comparison. Of 770 failure and error reports, 675 contained `Operation not permitted`, 81 reported isolation refusal and 10 reported a read-only filesystem. The same four cases remain unresolved in shutdown ordering, two full-mode replies and an empty tmux listing. Three skips require protected terminal support, five cover disabled live tests and one requires host sealing. The full suite and real containment still need a successful run under suitable offline conditions. E R3 awaits independent re-review.

## Independent review R2

The independent re-review reported that all eleven original R1 checks passed. It identified four further issues. I reproduced them on the R1 worktree with fingerprint `b43e4133df4becfd049c836b7c08d8cb9153e9cf9e183e7c46887b5ab11d5785` before editing the pilot or the peer. The [R2 regressions](../../core/tests/test_phase_e_recovery.py) each use a fresh private v6 lab. They inspect calls and receipts outside the desk and open separate read-only SQLite connections for the effects, event history and ledger. No R2 case requires a guest.

| Finding | Before the change | Correction and recovery rule |
|---|---|---|
| E-07 · I3, I5, I6, T2, T9 | Substituting the projected turn targeted the wrong worker on direct cancellation, after inspection, on grant loss and at the deadline. | I reconstruct the launch, profile, channel, thread and turn from the original start and correlated receipts. The stop intent pins one target and effect. I check them again during dispatch and after audit, independently of forward permission. A contradiction leaves cancellation in force with a visible `manual_reconciliation` hold. |
| E-08 · I1, I2, I7, I8, T1, T3 | Eight labs released all six reservations as `never_sent` despite a committed thread or both a thread and turn dispatch. | I prove the original effect states before withdrawal. Returning unused resources requires a consistent unopened assignment, no dispatch in history and the exact intact initial ledger. Contradictions preserve the evidence, slot, quota and liability, and quarantine a still-reserved checkout. An independent release stays recorded. A settlement ID that spells `never_sent` cannot refund quota. |
| E-09 · I5, T9 | A local close was acknowledged by the peer but became uncertain because the peer reported a remote worker profile. | The test peer now omits a profile on a local close and reports the worker on a remote interrupt. B's receipt validation stays strict in both directions. An acknowledgement alone frees nothing. |
| E-10 · I7 | A cancelled unused assignment lost 60,000 ms of active allowance in the minute after closure. | The view ends the clock at the recorded completion of cancellation once all linked jobs have ended. It then shows the absolute Run expiry. An outstanding writer, dispatch or uncertain result continues to cost time. |

After an audit failure, repair the audit storage and retry the identical cancel request or reopen the private fixture. An intact pending stop can use only its original target. Restore a temporarily unavailable original profile before retrying. A committed stop dispatch cannot be retried, even when a mutable projection says pending. Preserve uncertain work and inspect trusted history. A late unique turn receipt can trigger its one targeted interrupt. Without terminal evidence, process exit and writer reconciliation, keep the fence. Cost settlement remains independent. Never repair rows by hand to resume work.

### R2 test record

I ran the [locked offline commands](#reproduce) from `core/` using a fresh private copy of the previous uv cache. The first `-k r2` run had **14 failures, two passing controls and 91 deselections**. The first 16 cases passed after the corrections. The expanded run passed 37, then all 44 with the extra profile, reconnection, expiry and damaged reservation cases. I kept all prior tests.

I separately checked the 44 final focused databases. All passed SQLite integrity and foreign key checks and had a durable cancellation fence with no forward grant. Each had at most one stop dispatch. All workers with a committed dispatch retained their quota unit. Of the 44, 42 were still cancelling. One was closed with independent proofs and retained quota. The unused assignment was closed with released quota. Dispatch counts include stops blocked at the final channel check. The tests verify actual peer calls separately.

I also opened both simulated comparison desks read-only. Each had 62 exported events and one acceptance. Owner events and successful requests both counted seven for Step-confirmed and three for Run-scoped. Both desks showed the same ordered three checks, two corrections and two reviews, with identical final `task.py` files. I rehashed all 14 report files and checked their sizes. The two sets of Run, grant and report IDs were disjoint. Each ledger had eight released slots, eight released checkouts, 24 settled money rows and five quota units reserved through reset.

| R2 locked offline group | Result |
|---|---|
| Focused E R2 | 44 passed, 91 deselected |
| Focused E R1 | 38 passed, 97 deselected |
| All E | 124 passed, 11 failed at isolation |
| E isolated | 11 failed at isolation, 124 deselected |
| E without isolated variants | 124 passed, 11 deselected. 76 cases need no guest. The other 48 expressly select the canned boundary, including refusals before use. |
| D | 94 passed, 70 failed at isolation |
| D R1 without isolated variants | 22 passed, 36 deselected |
| D R1 isolated | 15 failed at isolation, 43 deselected |
| C R2, C R1, all C and C death | 34, 62, 221 and 49 passed respectively. The death run deselected 172. |
| A/B, recovery, storage and audit | 299 passed |
| Wider A/B with terminal integrations | 467 passed, 50 failed, 78 errors, 3 skipped. All 128 failure or error reports contained a permission refusal. |
| Git and worktrees | 373 passed |
| Compile all core source and tests | Exit zero |
| Full core | 3,418 passed, 467 failed, 303 errors, 9 skipped in 1,153.57 seconds |

These groups overlap. I compared the failure and error headings with their repeat counts and the skip records against R1. They matched for all E, isolated E, D, isolated D R1 and wider A/B. I repeated the [R1 readiness probe](#r1-test-record). It returned `isolation True True` again. The sandbox denied `NETLINK_ROUTE` before guest startup. The real E comparison and ten crash cases requiring that guest remain unverified. I kept the original containment and permissions, with no fallback.

The full suite also matched R1 on all failure, error and skip records, with 44 additional passes. Of the 770 failure and error reports, 675 contained `Operation not permitted`, 81 reported isolation refusal and 10 reported a read-only filesystem. Four failures remain unresolved in shutdown ordering, two full-mode replies and an empty tmux listing. The nine skips cover three protected terminal prerequisites, five disabled live cases and one unavailable host sealing capability. Real containment and the full suite still need verification in a suitable offline environment. The later re-review is recorded under [R3](#independent-review-r3).

## Independent review R1

I reproduced E-01 through E-06 before changing the implementation. The input was the original five tracked edits and seven new files on `281203e21b89965c154fb6e8fad33c1fc5aa7476`. The sorted file fingerprint was `ca3101c8903a879dd66708454ad57137e9d84db5a262d59fb31628cc520e56d3`. I used the [E tests](../../core/tests/test_phase_e.py) and [recovery tests](../../core/tests/test_phase_e_recovery.py), with a new private v6 lab for every case. Only the disposable fixtures supply owner choices, observations and corruption. The R1 cases that need role program output explicitly use D's canned responses.

| Finding | What I observed before the change | What I check now |
|---|---|---|
| E-01 · I1–I3, I6, I10 | A substituted thread received the turn directly, on reopen and by lower-level dispatch. Changes after audit and at the read reached the peer before a receipt conflict. | The original start pins the launch, assignment, channel and thread effect. The received thread binds the next effect. I reconstruct tickets and receipts from the ordered events and compare the attempt, effect, packet, thread, epoch and connection before use. I check the old channel before rotating it. All five cases require zero turn calls and zero bytes consumed, with a durable hold after repair. |
| E-02 · I7–I8 | A slot proof from attempt 3 could release the first checkout or stand in for all three attempt 2 settlements. Each lab stored a final receipt. | I rebuild the exact ledger by attempt, resource, state, maximum, charge, proof and day or quota reset. The first worker needs its own successful exit and matching observation digests for the slot, writers and zero charge on that turn. Each linked job needs its own completion effect. I repeat the check on reopen and inside the provisional acceptance transaction. The tests require zero receipt after a switch, including one made inside the writer. |
| E-03 · T1–T2, T8–T9 | A unique reconciled receipt retired authority for both thread and turn. | I seal successful reconciliation on the original ticket. A held event supplies no receipt. Observation access can rotate while the stored ticket stays fixed. Missing and ambiguous records stay uncertain. An exact record permits one original sequence with two owner requests and no repeated send. Revocation still fences late work. |
| E-04 · I7, T3 | Settlement immediately after writer reconciliation worked. Reading or restarting in between permanently retired the same assignment. | An intact unsettled liability gives a temporary `settlement_pending` hold. The slot and checkout can already have independent proofs. Polling, recovery and an explicit advance make no capture. A matching late settlement permits capture without another decision. Missing or inconsistent rows still retire authority. |
| E-05 · I10 | Changing the current target renamed the earlier verifier from `local_checks` to `private_worker`. | I project the original actor from the immutable completion and its role from the event. The current route change still fences use of the evidence. |
| E-06 · I7, I9 | One minute between process exit and writer reconciliation appeared as owner wait. | Admission and the projection use the first collecting event and the same job intervals. That minute leaves 89 active minutes and all eight waiting hours. I also exercise takeover, the deadline before writer reconciliation, and an uncertain correction with its original charge, slot and running clock. |

For recovery, retain all evidence and use the exact original ticket. Supply the currently valid grant independently. Empty or ambiguous delivery history cannot create a new turn. An open settlement hold needs a correlated billing observation. A retired assignment cannot be restored by editing its rows. These changes apply to fresh v6 fixtures only. There is no migration or repair of earlier evidence.

### R1 test record

I ran the [commands above](#reproduce) from `core/`, copying the previous offline cache to a new private writable directory under `/tmp`. The original focused selector produced **13 failures, one passing control and 53 deselections**. I verified the two incorrect final rows and three wrong-thread tickets separately in the disposable databases. After the corrections those same 14 cases passed. I added 24 further cases. The final focused selector passed all **38**, with 53 deselected. A development run exposed a missing import in the new retirement path. I fixed it and reran all affected cases.

I also opened the two simulated comparison desks read-only. Each had 62 exported events, one acceptance, seven distinct rehashed job reports and the same final working tree as the original trial below. The Run, grant and report IDs were disjoint. The owner event counts were seven and three, matching the successful request counts. Each desk retained one additional `already_decided` reply from the deliberate repeat click. The three checks in each desk and all four scoped follow-ups had the core actor and `asked=false`. Both desks had eight released slots, eight released checkouts, 24 settled money rows and five quota reservations through reset.

The real supervisor stopped before guest startup. I checked the diagnostic from the unmodified readiness probe with the following command. Its output was `isolation True True`. The exception is raised before a normal result can return.

```sh
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked python - <<'PY'
from abel_core import run_sandbox as s
try:
    s.execute(b'print("ready")', b"", s.pins())
except s.DeskError as exc:
    frame = exc.__traceback__
    while frame.tb_frame.f_code != s._drain.__code__:
        frame = frame.tb_next
    err = frame.tb_frame.f_locals["err"]
    print(exc.code, b"NETLINK_ROUTE" in err, b"Operation not permitted" in err)
PY
```

| R1 locked offline group | Result |
|---|---|
| Focused E R1 | 38 passed, 53 deselected |
| All E | 80 passed, 11 failed at isolation. The failures were the real comparison and ten real guest-dependent crash cases. |
| E isolated | 11 failed at isolation, 80 deselected |
| E without isolated variants | 80 passed, 11 deselected. 32 cases need no guest and 48 explicitly select the canned boundary, including refusals before use. |
| D | 94 passed, 70 failed at isolation |
| D R1 without isolated variants | 22 passed, 36 deselected |
| D R1 isolated | 15 failed at isolation, 43 deselected |
| C R2, C R1, all C and C death | 34, 62, 221 and 49 passed respectively. The death run deselected 172. |
| A/B, recovery, storage and audit | 299 passed |
| Wider A/B with terminal integrations | 467 passed, 50 failed, 78 errors, 3 skipped. All 128 failure or error reports contained a permission refusal. |
| Git and worktrees | 373 passed |
| Compile all core source and tests | Exit zero |
| Full core | 3,374 passed, 467 failed, 303 errors, 9 skipped in 1,106.73 seconds |

The groups overlap. I compared the full pytest failure and error headings, including repeat counts, and the skip records with the original full run below. All matched. There were 38 additional passes. Of the 770 failure and error reports, 675 contained `Operation not permitted`, 81 reported isolation refusal and 10 reported a read-only filesystem. The same four indirect failures remain unresolved in core shutdown, two full-mode replies and the empty tmux listing. The same nine skips cover three protected terminal prerequisites, five disabled live cases and one unavailable host sealing capability.

The combined E, isolated E, D, isolated D R1 and wider A/B failure lists also matched their earlier runs. I used no extra permissions, weaker launch or fallback. Re-run the isolated groups and full suite under suitable offline conditions before drawing conclusions about real guest execution. No provider, hand-operated, UI, IPC or live trial was attempted. The later re-review is recorded under [R2](#independent-review-r2).

## Original offline test record before E R1

In a read-only check of the two comparison labs I counted the owner events directly. Step-confirmed recorded create, start, two corrections interleaved with two reviews, and accept. The other three deliveries were core checks. Run-scoped recorded create, start and accept. All seven job deliveries were core continuations. Each desk retained one final receipt, eight released process slots, eight released checkout leases, 24 settled zero-cost ledger rows and five consumed quota units still reserved until their reset. Both logs had 62 exported events after the later drift test. The accepted receipt stayed historical.

Each comparison lab held 19,619 bytes of private evidence in this simulated run. I rehashed the seven job reports in each desk. The first check failed only `positive`. The first review marked `magnitude` fixed and opened `negative`. The second marked both fixed. The same three working-layer digests appeared in both, matching D. The counts and hashes say nothing about provider identity or actual containment.

| Expression | Working-layer SHA-256 |
|---|---|
| `x` | `c195faa7527b5026b2a1faf7da7342de383e3e1b32353a9eb26dc7baaaa398fe` |
| `2 * x` | `2f009fbfb467c696bfe3190c99e4c34fd9c6e748237212dd272c8ec689efd3ef` |
| `2 * abs(x)` | `6744d7e5dc697f4dde57ebb3f0f08bba93958ef589aefc7ccf5002d3a6db0407` |

The isolated variant always calls D's real supervisor. Its startup probe stopped at `isolation`. Bubblewrap reported `NETLINK_ROUTE` with `Operation not permitted`. No permission expansion or weaker launch was used. The simulated variant supplies canned outputs for fixed templates only, as in D R1. Git collection, SQLite transactions, evidence files, forked process exits and counter writes are real in the simulations. No candidate or reviewer ran unsandboxed. A simulated result does not clear an isolated gate.

| Locked offline group | Result |
|---|---|
| E | 42 passed, 11 failed at isolation. The comparison and ten crash cases could not reach real guest execution. |
| E isolated | 11 failed, 42 deselected |
| E without isolated variants | 42 passed, 11 deselected. Six cases require no guest. The other 36 explicitly select the canned guest boundary, including refusals before it is reached. |
| D | 94 passed, 70 failed at isolation. Two assertions expected later failures that could not be reached. |
| D R1 without isolated variants | 22 passed, 36 deselected |
| D R1 isolated | 15 failed at isolation, 43 deselected |
| C R2, C R1, all C, C death | 34, 62, 221 and 49 passed respectively. The death run deselected 172. |
| A/B, recovery, storage and audit | 299 passed |
| Wider A/B with terminal integrations | 467 passed, 50 failed, 78 errors, 3 skipped. Socket and tmux failures include one indirect `no_tmux` result. The skips need protected guest prerequisites. |
| Git and worktrees | 373 passed |
| Compile all core source and tests | Exit zero |
| Full core | 3,336 passed, 467 failed, 303 errors and 9 skipped in 1,015.06 seconds. |

I grouped the 770 failure and error reports by the first matching diagnostic. 675 contained `Operation not permitted`, 81 reported the D or E isolation refusal and 10 reported a read-only filesystem. The four remaining cases concerned shutdown ordering, two full-mode replies and an empty tmux listing. I have no passing result for those four here. Three skips require protected terminal prerequisites, five disable live model or cloud calls and one needs host key sealing.

An earlier full run during development had 3,325 passes, 468 failures, 303 errors and 9 skips. The simulated secret marker lacked a digit required by the existing classifier. I corrected the fixture, kept the classifier unchanged and added ten isolated recovery cases before the final run.
