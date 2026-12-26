# Verification and independent review in a disposable Run

**2026-12-26 · offline candidate for independent inspection.** I accepted [C through R2](phase-c.md#independent-review-r2) for the offline fixture only. D starts from `82e6c854091dff03ea831cfc7adb30ae9cfca52d`. Its strongest result is **reviewed evidence awaiting my decision**. Independent review of the sandbox, parsers and complete change is still open. There is no acceptance action, application entry point, Plan transition, publication, service or Phase E pilot.

## Reproduce

Use the locked core environment, a private lab under `/tmp` and an unprivileged x86-64 Linux account. I used the Arch CPython 3.14 layout, Bubblewrap with working user, PID and network namespaces, seccomp, pidfds and the [protected Git prerequisites](git-security.md#compatibility-and-limits). The exact runtime file list is in [run_sandbox.py](../../core/src/abel_core/run_sandbox.py). The offline suite needs cached packages and private local sockets for existing stand-ins. Leave live tests off. Never point the fixture at a real desk, repository or user data.

From `core/` run the following. The focused commands overlap the full suite.

```sh
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_d*.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_c_r2.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_c_r1.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_c*.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_c*.py -k death
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short \
    tests/test_runs.py tests/test_run_recovery.py tests/test_phase_a_review.py tests/test_phase_a_r1_review.py \
    tests/test_run_adapters.py tests/test_phase_b_review.py tests/test_adapter_recovery.py tests/test_agents.py \
    tests/test_compose.py tests/test_codex.py tests/test_sessions.py tests/test_handoff.py \
    tests/test_desk_migrations.py tests/test_desk_store.py tests/test_audit.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short \
    tests/test_git_isolation.py tests/test_git_publish.py tests/test_git_remediation.py \
    tests/test_git_tools.py tests/test_git_upgrade.py tests/test_worktrees.py
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked python -m compileall -q src tests
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short
```

[The lab](../../core/tests/phase_d_lab.py) creates synthetic Git history with a fixed date, three wholly separate bare generations for the successful sequence and one private desk. Only trusted setup uses host Git on its own synthetic input. Each generation has a permanent C-style hold. The normal Manual supervisor, trusted global hooks, sync, permission engine and repository approval paths are unchanged. No test approves a real Git action.

## One task and one owner

I chose a small integer problem. The candidate must return twice the magnitude of the input and echo the request nonce. The [Step-confirmed harness](../../core/src/abel_core/run_verification.py) records a synthetic owner start with the fixed profile and exact criteria. For each job I also require an explicit owner call on the displayed packet digest. The test helpers act for that owner. No output, hook or process can issue a decision. There is no Run-scoped consent.

1. `freeze(run)` requires a correlated completed worker, successful exit, reconciled writers and current grant. It uses C's descriptor checks, double collection and last check before the manifest commits.
2. `preview_step(step)` returns the exact structured bytes and binding digest. `confirm_step(step, shown, request)` records one decision and pending effect. A duplicate request returns the committed reply. A different request for a consumed challenge returns `already_decided`. Changed input for the same request conflicts. A later Run version stops an unused preview or a pending action. For each proven unsent Git hold, display `wire, card = preview_step(step, retry=effect)` and confirm with `confirm_step(step, card, new_request, retry=effect)`.
3. `perform(effect)` checks the same binding, proves the runtime can start, commits dispatch, flushes the allowlisted audit and checks again before delivery, process input and use of the result. The transaction, Git lease and mutex end before execution. Only the executor's lifetime lock remains. A verified C receipt proves consumption alone.
4. `status(run, artifact)` rechecks current authority. The underlying worker remains at collection while the immutable job history determines the next gate. `inventory(run)` retains historical records, including invalidated sources and incomplete accounts. Expiry never authorises deletion.

| Frozen worker | External assertions | Independent synthetic review | Next decision |
|---|---|---|---|
| 1 returns the input | Positive case fails | Ineligible | Correction 1 cites the magnitude failure |
| 3 doubles signed input | Pass | Negative inputs have the wrong sign | Correction 2 cites the exact line and evidence |
| 6 doubles the magnitude | Fresh pass | Both earlier findings explicitly fixed | `awaiting_owner` |

Jobs 2, 4 and 7 check the three revisions. Jobs 5 and 8 review the passing revisions. [The third-issue test](../../core/tests/test_phase_d.py) uses a deliberately ineffective second edit. The negative finding stays open, both accounts survive and the external channel records exactly two corrections. I must resolve exhaustion, a dispute, a human check, an unknown implementation or an omission myself.

## What runs and what can be trusted

[The fixed profile](../../core/src/abel_core/run_checks.py) binds interpreter and runtime hashes, literal argv, relative working directory, environment, startup code, seccomp, dependency lock, fixture files, parser version, selection, assertions, permitted skips and limits. It allows no skips, plugins, installations, repository commands or implicit discovery. The only editable path is `task.py`. Base, index and work must contain the entire fixed inventory and no omissions. Every supporting file and mode must match. A deleted, renamed, added or weakened case or configuration needs independent disposition and a new approved inventory.

The trusted parent runs the exact base, known-good and known-bad templates before the candidate. Their expected failure sets are respectively the positive case, none and both cases. Each assertion uses a fresh process with the same pins. The parent fixes collected and selected IDs, records each execution and completion, checks all four lists and counts, and freezes the control evidence before running the candidate. It sends a number and a fresh nonce. Only one bounded UTF-8 JSON result with that nonce and a strict integer is eligible. The parent compares the actual value to its private answer. An ID, exit zero or a claimed pass has no authority.

Bubblewrap mounts the explicit runtime files and two read-only programs. The root is read-only. A fresh 1 MiB tmpfs at `/scratch` provides the writable layer and temporary home. The guest has no project mount, Git metadata, desk, host home, display, devices, procfs or network access. The only task is unprivileged PID 1 inside the new namespace. The syscall allowlist prevents spawning processes or threads, creating sockets and using io_uring. A trusted guest bootstrap sets hard limits of 96 MiB address space, one CPU second, one process, 32 descriptors, 1 MiB per file and no core dump before compiling the program. The parent caps combined output at 32 KiB and wall time at two seconds per cell. It kills the identified child through a pidfd on timeout or overflow, checks the supervisor's namespace and exit records, and requires the process group to be gone. An unproven exit leaves the job fenced. There is no weaker runner. A different Python layout or missing capability can stop the fixture.

[The role programs and parsers](../../core/src/abel_core/run_review.py) use distinct fixed synthetic accounts, separate processes and fresh histories. The reviewer can read only the approved criteria, correlation fields, selected base and work text, computed diff, structured coverage and eligible prior findings. The reviewer never executes the source. It recognises two specific implementations. The parent validates that the verdict, dispositions, severity, path, exact line, evidence, reproducer and correction match the frozen source. Unknown fields, duplicate keys, aliases, uncorrelated results and partial coverage cannot clear a finding. An interrupted stream is preserved privately. A new review requires a proven exit, the same verified snapshot, a fresh job, remaining allowance and another decision.

Corrections contain the worker's own frozen source, unchanged criteria, correlation and only the validated issues. The independent program returns one of two typed replacements. The supervisor checks its binding and preimage before writing only the fresh protected copy. A complete new capture and new evidence are required. No reviewer transcript, hidden answer, raw report, log or conversation enters the brief. C checks recipient, source policy, sensitivity, expiry, lineage and secret shapes. The ordinary ceilings are 16 KiB context, 64 KiB selected text, 32 KiB output and 16 findings of 512 bytes each. The fixture charges one token per encoded byte and uses smaller limits for source and findings. An approved text file can still covertly encode information.

## Recovery, holds and rollback

[The job writer](../../core/src/abel_core/run_jobs.py) creates v5 only in a fresh fixture and reopens that version. It refuses to upgrade an existing desk. Ordinary v2, A/B v3 and C v4 keep their own readers and schemas. Each immutable job links its producing attempt, artifact, delivery, recipient attempt and unique checkout. The first hold remains in `managed_holds`. Each correction's distinct generation and Git pins live in its immutable decision with the unique job link. Earlier manifest and delivery lookups use the producing ordinal. The worker scope never becomes a reviewer scope.

The binding includes Run, criteria, scope and policy versions, grant, prerequisite, environment, registry, producing worker, protection, base, actual HEAD and private tip, index, staged and dirty layers, tree, snapshot and parent evidence hashes. The private evidence includes the approved packet, invocation, environment fingerprint, hashes, times, exit information, stage results, omissions, bounded output digest and limitations. C's exclusive private files, sync before reference, 0700 directories, 0600 files, rehash and 256 MiB quota apply. Only closed metadata reaches the Run audit. Preserve orphaned files.

| Boundary | Required response |
|---|---|
| Pending or lost owner reply | Reopen with independently valid grants, inspect, revalidate and explicitly dispatch the same pending effect. Only a proven unsent Git contention hold permits explicit reapproval with `retry=effect`. |
| Dispatch commits | Reserve resources and increment `runs.corrections` exactly once for a correction. The immutable dispatch records its ordinal, deadline, epoch and count. The initial worker, setup, reads, review and preflight consume no correction. |
| Death before the call, after consumption or before the result commits | A consistent interrupted send becomes uncertain. Keep its charge and reservations. No replay or different packet can resolve uncertainty. Preserve contradictory rows as corrupt. |
| Lost result reply | Inspect the complete committed receipt and evidence. A repeated request retrieves the previous decision. Never apply the edit again. |
| Cancellation, revoked grant or deadline | Withdraw pending work and fence sending work. A late outcome is history only. Preserve unproven jobs and check process, writer and cost proofs separately. |
| Source or registry drift | Preserve `stale_candidate`, `base_moved` or the failed integrity check. Restoration cannot make an invalidated snapshot current. Recheck a fresh eligible freeze and obtain new decisions. A changed target needs a new binding outside this fixture. |

The ordinary envelope is 90 active minutes, 15 minutes per attempt, eight hours of owner wait and 24 hours absolute. The harness supplies a trusted UTC clock and drives deadlines explicitly. Active and waiting intervals derive from persisted timestamps. Unknown dispatch retains its reservation. There are at most three worker turns including the initial worker, three checks, three reviews and two corrections across both failure sources. The fixture offers zero automatic retries, zero quota wait and zero paid overage. No scheduler, background work or live budget wiring is installed.

**Disable first.** Call `disable(run)` to revoke the fixture and invalidate affected evidence. `disable(run, manual=True)` records an explicit request for human verification. Neither path creates a pass. Stop dispatch, inspect outstanding processes, holds, the private evidence and pending audit exports, then preserve the complete lab, lock, desk and sidecars, bare generations and external counters together. Keep the v5 reader for inspection. No rollback operation deletes a file, downgrades a desk, releases a generation, restores consent or imports work. For a separate new exercise use a new private lab.

## Independent review R1

**Corrections pending independent re-review.** I kept the original 19-file candidate at the same base. These changes are confined to the D writer, verification harness, assertion findings, additional recovery tests and this record. The original independent tests and the containment implementation are unchanged.

### Reproductions and corrections

The first focused run against the original implementation had six failures. The two lock conflicts reproduced with real Git before any guest call. The other five used deterministic replies for the guest boundary only. They exercised the real disposable desk, protected Git generations, private evidence files, SQLite commits, recovery and grant checks. Each isolated variant was also attempted. Apart from the contention failure, those attempts stopped at the runtime probe.

| Finding | Before the fix | What the regression now requires |
|---|---|---|
| D-01 | A refused freeze detected a changed prerequisite or damaged verification report. Restoring it before restart revived the old clean review or allowed its review preview. | Retire the affected capture durably. Reopen, inventory and use validate the same evidence chain. A bad request, genuine contention or a failed replacement with intact earlier evidence preserves that evidence. |
| D-02 | Damaging the first of three snapshots or the newly staged review report at `result_uncommitted` let the clean review commit. | Reconstruct the chain from immutable job and completion events inside the writer. Verify each manifest, each distinct required snapshot, the ordered parent hashes and every report including the provisional result. Roll back inconsistent installation, then record the hold. Preserve the orphan, uncertain delivery, reservations and any consumed correction. |
| D-03 | A new request after a second proven unsent conflict collided with the first decision. | A retry card binds the same packet and effect to the exact immutable hold event. Replay returns the original reply. Duplicate or stale cards cannot release a later hold. No charge precedes sending. |
| Magnitude | The positive test failure cited the JSON import on line 1. | The exact baseline and its known failure identify the assignment on line 4. Other failures cite the failed external cases and source digest without claiming a line. |

The first retry also recognises the original packet checksum from the initial preview for compatibility with the original D test. That checksum always resolves to the **first** hold. A later hold needs its own preview and a new request. The transaction verifies C's unsent proof and the current event again before changing the same delivery. Dispatch, uncertainty, damage, expiry and revocation cannot be retried this way.

### Durability boundary

The private report file and its directory are synced before the reference is proposed. Approval, sending, access and result installation recheck sealed evidence. The final result check follows `result_uncommitted` and sees the writer's provisional completion, including the new report reference. It uses bounded local reads. Historical manifests come from the original capture events and retain their original producing attempts. Checking their bytes never opens an old checkout or requires its superseded capture to be current. Git collection and guest execution stay outside the SQLite writer.

The SQLite commit makes the receipt, completion event, accounting and releases durable together. A lost return after a successful commit leaves the received delivery and evidence intact. The test loses the transaction return after SQLite actually commits and reopens twice. A failed final check rolls back first. A separate transition retires authority, and an unresolved committed send is fenced as uncertain on failure or takeover. An interruption between rollback and that separate hold cannot guarantee persistence of the observed reason. The dispatch and charge already exist. Preserve the lab and inspect it. Filesystem inspection and SQLite commit are separate operations. The checks cannot rule out changes after the last read, undetected temporary changes between checks, hostile modification of trusted history or power loss.

### R1 test record

From `core/` I used the reproduction commands above with a private scratch cache for uv and the existing locked environment. The original cache lock was inaccessible. To reproduce the additional checks, first set `UV_CACHE_DIR` in a fresh private lab.

```sh
export UV_CACHE_DIR="$(mktemp -d /tmp/abel-d-r1.XXXXXXXX)/uv"
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_d_recovery.py -k 'r1 and not isolated'
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short tests/test_phase_d_recovery.py -k 'r1 and isolated'
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked pytest -q -rs --tb=short \
    tests/test_runs.py tests/test_run_recovery.py tests/test_phase_a_review.py tests/test_phase_a_r1_review.py \
    tests/test_run_adapters.py tests/test_phase_b_review.py tests/test_adapter_recovery.py \
    tests/test_desk_migrations.py tests/test_desk_store.py tests/test_audit.py
```

In the focused runs `simulated` explicitly selects canned bytes for fixed templates. No guest program runs on the host. The separately collected `isolated` cases always use the real supervisor. A failed launch never selects the simulation. The restricted command environment denied Bubblewrap's loopback setup with `Failed to create NETLINK_ROUTE socket: Operation not permitted`. The real D probe refused with `isolation`. The R1 containment, real guest and real guest-dependent crash gates remain open. No permission expansion or weaker runner was used for R1.

| Restricted R1 run | Observed result |
|---|---|
| Focused R1 without isolated variants | 22 passed, 36 deselected. Seven tests need no guest. Fifteen use simulated replies. The two real Git holds are released by separate explicit approvals. The simulated completion records one dispatch and one consumption. |
| Focused R1 isolated variants | 15 failed at isolation, 43 deselected |
| D including containment and recovery | 94 passed, 70 failed at isolation. The death-proof and pending-version tests expected later errors that could not be reached. |
| C R2, C R1, all C and C death cases | 34, 62, 221 and 49 passed respectively. The death filter deselected 172. |
| A/B, recovery, desk storage and audit without terminal integrations | 299 passed |
| Wider A/B group including terminal integrations | 467 passed, 50 failed, 78 errors, 3 skipped. The restricted environment denied 27 socket binds and 100 private tmux starts. One more handoff assertion received `no_tmux`. The skips require slirp4netns and working Bubblewrap. |
| Git and worktrees | 373 passed |
| Compile all core source and tests | Exit zero |
| Full locked offline core suite | 3,294 passed, 456 failed, 303 errors and 9 skipped in 778.60 seconds |

Two additional test assumptions failed during development. A failed provisional manifest write surfaced as `io_error` through the desk. A raw OS exception in the Git lease surfaced as `quarantine`. The new tests now expect the desk's actual write failure and simulate a lost database acknowledgement at the transaction return. Neither change alters the existing independent tests.

The full suite has **759 failing or errored cases**. Of these, 675 reported `Operation not permitted`, 70 hit the D isolation refusal and 10 failed creating a synthetic gate directory under the read-only runtime directory. Four indirect assertion failures remain unproven. They concern one core shutdown return, two synthetic full-mode replies and an empty tmux listing. The nine skips were three protected-guest prerequisites, four disabled live model tests, one disabled live cloud test and one user sealing test with no reachable TPM or host key. Group counts overlap. A passing simulation does not clear a blocked gate.

I still need independent re-review of D-01 through D-03, the finding locations, the sandbox and parsers, and the complete diff. The isolated R1 cases, D recovery and containment suite, terminal integrations and full suite still need a successful run under suitable offline test conditions. This record grants no acceptance or Phase E authority.

## Original evidence before R1

These are historical results from the initial candidate under different outer permissions. They do not establish that the R1 revision passed those gates.

| Offline run | Observed result |
|---|---|
| D | 127 passed including 10 abrupt writer exits with a separate counter |
| C R2 and C R1 separately | 34 and 62 passed |
| C together and the death subset | 221 passed together, 49 passed again in the subset |
| A/B, adapter, desk and audit group | 595 passed, 3 protected guest skips |
| Git and worktrees | 373 passed |
| Compile all core source and tests | Exit zero |
| Full offline core suite | 4,016 passed, 9 skipped, zero failures in 399.75 seconds |

Three existing protected guest cases require slirp4netns and working Bubblewrap. Four live model cases and one live cloud case stayed disabled. One existing user sealing test could reach neither a TPM nor a host key. The D sandbox cases ran. The command sandbox blocked the uv cache lock and Bubblewrap's network namespace setup, so the locked offline checks ran outside that outer restriction with the guest isolation intact.

**Development failures.** The first worker stub could not parse the extended scope. The next run charged the second correction and incorrectly refused that same effect at the final check. The fixture now distinguishes a reserved turn from new admission. Two early tests expected exceptions for repeated decisions. The contract returns `already_decided`, so both tests now check the saved response and refusal to dispatch it again. A later storage check found that opening a v2 desk could create a lock marker before refusal. D now screens the directory under its flock before opening a writable file. The regression checks the original directory contents, database bytes and change time.

**Observed on 2026-12-26.** Two disposable reproductions of the three rows above used the synthetic Git base `25fee2771e25a29f057ba771f8d7415cf1bea418`. Both reopened at `awaiting_owner` with two corrections, seven received deliveries, 131,206 bytes in the evidence directory and zero orphans. Record sizes can vary. The tree hashes below are C's SHA-256 digests of the selected working layer. Run IDs, nonces, private generation paths, timestamps and complete manifest hashes vary between labs.

| Worker | Tree digest |
|---|---|
| 1 | `c195faa7527b5026b2a1faf7da7342de383e3e1b32353a9eb26dc7baaaa398fe` |
| 3 | `2f009fbfb467c696bfe3190c99e4c34fd9c6e748237212dd272c8ec689efd3ef` |
| 6 | `6744d7e5dc697f4dde57ebb3f0f08bba93958ef589aefc7ccf5002d3a6db0407` |

To compare digests in a fresh lab from `core/`, run this standalone test helper. The calls to `p.do` include the explicit synthetic approval of each displayed digest.

```sh
env ABEL_LIVE_TESTS=0 ABEL_LIVE_CLOUD=0 uv run --offline --locked python - <<'PY'
from pathlib import Path
import tempfile, sys
sys.path.insert(0,"tests")
from phase_d_lab import Offline
p = Offline(Path(tempfile.mkdtemp(prefix="abel-d-proof-",dir="/tmp")))
with p.d:
    print("base",p.base)
    for i in range(3):
        m = p.d.freeze(p.run)
        p.artifact = m["id"]
        print("worker",m["attempt"],"tree",m["revision"]["tree"],"source",m["revision"]["layers"]["work"]["task.py"]["sha"])
        print("verify",p.do("verify"))
        if i:
            print("review",p.do("review"))
        if i < 2:
            print("correct",p.do("correct"))
with p.open(grants={p.grant}):
    s = p.status()
    inv = p.d.inventory(p.run)
    print("reopened",s["stage"],s["corrections"],len(inv["deliveries"]),inv["bytes"],len(inv["orphans"]))
PY
```

The runtime fingerprint was `b74c5ec82bf68e5e052047c0f94b3c3265ef3ecb057d52db08f9867848a14337`. The environment fingerprint was `f88416536cdbfb9da0800a15fe12dd77465b78b7f38908a7794349f02820a3e7`. A separate sandbox probe observed UID 1000, namespace PID 1, descriptors 0–2, only `HOME`, `LC_ALL`, `PWD` and `TMPDIR`, and the stated soft and hard limits. Socket creation and fork both exited with status 159, consistent with SIGSYS. Sleep and output overflow ended with 137 after the supervisor intervened. Exit status alone cannot distinguish every signal from a deliberate exit with the same number. Fork is denied outright, so this tests prevention of descendants and termination of the sole guest task. It supplies no evidence for a profile that allows multiple children.

**Simulations.** The identities, owner decisions, original worker frames, clock, zero cost, interrupted response, storage faults and counter damage come from the harness. The real child exits exercise process loss around a synthetic channel. A simulated pass, a provider claim or a receipt cannot satisfy a missing external assertion.

[Profile tests](../../core/tests/test_phase_d_profile.py) separate real containment probes from simulated control failures and forged JSON. [Recovery tests](../../core/tests/test_phase_d_recovery.py) stop the writer with `os._exit(77)` at ten boundaries, sync a consumption counter outside SQLite and reopen twice. They also inject audit failure, cancellation, lost reservations, contradictory rows, a changed counter and post-audit drift. [The workflow tests](../../core/tests/test_phase_d.py) exercise the exact sequence, identity conflicts, disclosure, budget, disablement, T10 and T11. The [A/B](phase-b.md) and [C](phase-c.md) regression groups retain the earlier failure matrix.

I still need independent inspection of the runtime mounts and descriptor set, seccomp and termination proof, output and verdict parsers, transaction boundaries and full diff. These are synthetic roles and decisions. No claim follows about provider independence, credentials, actual subscriptions, hostile host binaries, same-account tampering with trusted history, filesystem power loss or a sandbox escape. There was no live, native UI or hand-operated trial. Phase E requires its own decision. Advisor memory, automatic topic rotation and handovers, and redacted Obsidian reports remain F proposals after E only.
