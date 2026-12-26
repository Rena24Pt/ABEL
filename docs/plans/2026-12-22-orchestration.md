# Workflow 2.0 delivery plan for orchestration

**2026-12-22 · architecture and preferred delivery sequence approved after independent review.** Baseline `d881c11`, desk v2, IPC 28. I approved the [architectural direction](../workflow/01-orchestration.md) and [roadmap](../workflow/00-design.md#order-of-building). Implementation, security policy changes and live trials still require separate authorisation.

I chose [Order and Next before Portable Plan Files](../workflow/step-1/README.md#approved-decisions-and-follow-up). O1–O7 are complete. I explicitly marked O7 done after merging. Its [review record](../workflow/step-1/review.md) describes the earlier state. Preserve the history. Letters denote orchestration phases, numbers denote Workflow steps and O IDs denote project objectives.

**Status on 2026-12-26.** I accepted the synthetic [Phase A](../workflow/phase-a.md) and [Phase B](../workflow/phase-b.md) work. The second independent review verified C-01 through C-04 and found C-05. On 2026-12-25 the [R2 recovery correction](../workflow/phase-c.md#independent-review-r2) on the `a915fe2` baseline was awaiting review. I subsequently accepted C through R2 for offline fixtures only. [Phase D](../workflow/phase-d.md) awaits independent review. Live providers and publication remain separately gated. The gates below record the original sequence.

## Gate before any build

1. **Architecture acceptance is complete.** I accepted the design and preferred order after assessing the [independent review dispositions](#independent-review-dispositions). These record design responses. No implementation or feasibility test below has run as part of this review.
2. **Synthetic Phase A needs its own authorisation.** I must approve a bounded development scope and test plan for isolated disposable desks, fake actors, simulated spending and crash injection. Once separately authorised, that work can proceed without O11, a provider login, live experiments or decisions about billing, disclosure, credential isolation or security policy. It must stay within existing protections and use no live data or services.
3. **Later gates apply when needed.** Each [live capability](../workflow/01-orchestration.md#decision-register) requires my separate decision on the applicable provider, account and spending controls, recipients and disclosures, credential isolation and security rules before use. Keep unapproved routes disabled. Any policy amendment, database migration, IPC change, dependency, live trial or implementation work including O8 and O11 requires explicit approval for that scope.

## Sequence and trade-offs

```text
Architecture acceptance
  ├─ O11  Stabilise Git approval persistence
  ├─ Separately authorised feasibility experiments E1–E5
  └─ A  Standalone recovery → B  Structured adapters → C  Artifacts and private delivery
     → D  Verification and independent review → E  Synthetic then authorised live pilot
     → F  Advisor, local intelligence and project continuity
     → O8  Implement Step 1 ordering, readiness and suggestions
     → O9  Independently review Step 1
     → O10 Validate and deploy Step 1
     → Later managed scheduling and remaining Workflow steps 2–6
```

The arrows show preferred delivery order. Hard dependencies are below. Relative complexity measures concurrency, trust and recovery risk. Small means one bounded surface, medium adds a contract across modules, large crosses persistence or process boundaries, very large includes interrupted writes to real targets. Each phase should land independently after evidence review. Stop on unresolved safety or data-loss findings.

| Phase | Requires | Relative complexity | Why here |
|---|---|---|---|
| O11 | Existing Git protections and separate security decision | Large assurance burden | Start this independent hotfix early. Affected protected trials need verified identity. Synthetic work needs no reboot. |
| Feasibility | Separate permission and spending controls per experiment | Small fixtures, high trust impact | Challenge assumptions early. E1–E5 are experiment IDs, distinct from phase E. |
| A | Desk v2 and separate authorisation for the synthetic scope and tests | Large | One launch already has an uncertain outcome window. |
| B | A for durable effects | Medium for fakes, large per live adapter | Establish receipt and interruption semantics before relying on them. |
| C | A and B input contract | Large | Freeze evidence and prove delivery control before review. |
| D | A–C and approved isolation | Large | Prove independent results on immutable bytes. |
| E | A–D for synthetic. Live also needs the gates below. | Medium synthetic, large live | One complete loop without changing plan behaviour. |
| F | B and C for role context, E for pilot lessons, E5 before background inference | Large | Keep optional intelligence off the pilot’s critical path. |
| O8 | v2 and O7 | Large | Manual Step 1 is technically independent. I prefer evidence about interventions before building the full UI. |
| O9 → O10 | O8 candidate → independently reviewed Step 1 revision | Medium then large | Recheck every correction before validating and deploying that specific release. |
| Later scheduling | Run loop, Step 1 readiness and explicit policy decisions | Large | Join claims and reservations only once both contracts are proven. |
| Steps 2 and 3 | Step 1 for exchange, v2 for presets | Large and medium | A file needs stable order. The pilot needs exact choices only. |
| Steps 4–6 | Git isolation, evidence controls for managed work, Step 1 for dependency effects | Very large | Branch review, merge and recovery need separate gates. No hard dependency on file exchange or preset UI. |

Delivering Manual Step 1 first would bring Queue and Map sooner. It would leave the manual relay problem intact. My preferred priority tests recovery and automatic handoffs first. If provider isolation blocks live E or F, bring the evidence back for an explicit ordering decision. O8 needs neither a live provider nor Qwen.

## A. Recover one standalone Run

**First milestone.** In an isolated synthetic desk, create one standalone Run with no plan or terminal, reserve one fake launch, interrupt the core at every transition and reopen the same history. A duplicate owner request returns the same Run. An uncertain launch never runs twice. The owner can inspect, cancel or reconcile it. No external provider, new GUI, protocol change or automatic plan progression is needed for this proof.

* **Work.** Extend `core/src/abel_core/desk_store.py` through the next additive migration and verified backup. Limit the proof to [six tables and executor metadata](../workflow/01-orchestration.md#phase-a-storage), Python transitions, synthetic reservations and a strict Run emitter in `audit.py`. Test T1–T10 and T12 with fake receipts, clocks and money. Defer live claims and shared production budget wiring. No fabricated plan rows.
* **Tests.** Extend `core/tests/test_desk_migrations.py`, `test_desk_store.py` and `test_audit.py`. Use a fake clock and effect counter. Test empty, legacy, v2 and newer desks, concurrent startup, backup failure, restart with revoked grants, duplicate IDs with different input, late observations after cancellation, stale versions, disk full and audit failure. Compare old plan rows, links, claims, bindings and merge chains exactly.
* **Exit and rollback.** Review every row of the failure matrix below. Prove no scheduler work when idle. Independently review the transaction and backup boundary. Disable dispatch first. Keep newer state and reconcile anything possibly sent before a stopped, owner-directed restore from a verified backup.

## B. Define what an adapter can prove

* **Work.** Reuse the checks in `agents.py`, `desk.py`, `handoff.py`, `compose.py`, `cloud.py` and `codex.py`. Add synthetic structured and opaque terminal adapters first. Distinguish an accepted request, observed turn end, unsupported operation and unknown result. Keep manual tmux behaviour unchanged. Allow one named provider and model per role. No discovery, account access or advisor is required for the synthetic pilot. Target one reusable subscription App Server transport with separate worker, investigation and advisor configurations. Prefer a single headless structured Antigravity reviewer. Gate live use on versioned evidence. Before priced use join `agent.py`, `cloud.py`, `teachers.py` and all applicable consumers to [one reservation writer](../workflow/01-orchestration.md#shared-spending-and-audit).
* **Tests.** Extend `test_agents.py`, `test_compose.py`, `test_codex.py`, `test_sessions.py` and `test_handoff.py` with sanitised fixtures. Replay wrong launch, helper session, out-of-order completion, soft-denied tool with exit zero, provider retry, interrupted permission request, declined write, reroute, expired account, missing quota, cumulative usage, malformed frames and lost stdout. No fake response may approve an action or change plan status. Race Manual reopen and managed starts at three, retire a quiescent managed session, reconnect to its thread and demonstrate no Manual eviction. Test spend cutover, duplicate receipts, rollover, unknown exposure and late settlement.
* **Exit and rollback.** Review [provider contracts](../workflow/01-orchestration.md#provider-contracts) against the intended version before a later live trial. Unsupported operations show a manual path. Revoke the adapter, keep correlated IDs and reservations, and resolve outstanding work before switching modes. Never substitute providers.

## C. Freeze the work and deliver a small brief

* **Work.** Use `permissions.py`, `outgoing.py`, `guest.py`, `worktrees.py`, `gitbox.py` and `agent_git.py` as references for guarded capture. Add manifest storage, immutable snapshots, scoped read-only inputs and a short pointer. The pilot accepts a selected local report and a filtered fixture tree. Defer general archive extraction, inline prompt expansion and bundle import. Reject unsupported inputs clearly.
* **Tests.** Use a changed report, dirty and staged-only work, ignored instructions, private history, binary and deleted files, replaced paths, links, archive traversal, quota excess, expired leases, missing and corrupt blobs. Verify exact bytes for each role, no extra mounts, no content in argv or audit, no publication on managed worker exit and no publication from inspection. Keep `test_git_isolation.py`, `test_git_publish.py`, `test_git_remediation.py` and `test_worktrees.py` as regressions. Inject held checkout normal exit, failed exit, explicit sync, reopen, replaced generation, missing classification and recovery after each journal write. Require zero unauthorised publication and unchanged Manual paths. Exercise busy lock, stale branch, T11 and absent trusted hooks. Reject inherited instructions and unintended configuration in reviewer and verifier views.
* **Exit and rollback.** Independently review recipient isolation and recovery from every capture boundary. A guest unable to read the selected file pauses. Revoke access, preserve pinned and orphaned data, offer owner inventory. Keep Manual delivery limits. No recursive cleanup.

## D. Verify and request independent review

* **Work.** Add a Python profile runner and review records under the approved [verification contract](../workflow/01-orchestration.md#verification-and-independent-review). Start with one offline fixture. The harness and assertions are trusted. Everything the candidate runs is untrusted. Keep a test process separate from the provider guest and a reviewer separate from both. Use deterministic templates only.
* **Tests.** Inject a forged pass, skipped requirement, absent dependency, forbidden network attempt, timeout, output flood, changed environment, stale base, author alias as reviewer, partial verdict and disputed finding. Force a test failure followed by a review failure, then a third issue. Both cycles share one counter. Ensure a human-only check stays open and no model can promote evidence. Delete, deselect, skip, rename and weaken baseline tests, replace discovery config and forge exit zero. Require a blocked pass and an independent external control failure where applicable. Inject path, branch, prompt and unknown fields into the Run emitter. Require validation failure and zero bytes written.
* **Exit and rollback.** Demonstrate reproducible results on the named digest, independent identity and refusal on containment failure. Review the sandbox and evidence parser independently. Disable the profile and invalidate affected passes. Keep evidence and request explicit manual verification.

## E. Smallest useful Supervised pilot

**One project, one standalone Run, one implementer, one independent reviewer and one automatic test profile.** Use separate synthetic actors sequentially. Start with a tiny fixture containing a deliberate defect, a private decoy file outside scope and one approved report. No plan, merge, deployed service, paid provider, preset catalogue or GitHub dependency.

1. Start from Chat with an explicit Run card. Show scope, visible files, required checks, two corrections, deadline and cancellation. Use the existing desk connection, strict versioned requests, paged evidence and owner decisions in `ipc.py`, `desk_line.py`, `avatar/src/desk.rs`, `desk_link.rs`, `app_window.rs`, `files.rs` and Activity. Keep a standalone intervention list independent of a selected plan. Version peers together only in that future change.
2. Run the same ordinary-budget fixture twice. Initial snapshot fails the offline test. Correction 1 passes. Review 1 identifies an omitted edge case. Correction 2 passes. Review 2 clears all findings. Accept only the final digest. Require three test runs, two correction dispatches, two complete reviews, zero manual prompt, report or file transfers and zero Git writes in both cases.
3. **Step-confirmed** requires exactly seven owner intents in this fixture. Count request, start with explicit approval of the fixed isolated test series, Correction 1, Review 1, Correction 2, Review 2 and acceptance. Assert a hold before each send, with no transition until the corresponding confirmation. Extra required provider or security questions are exceptions.
4. **Run-scoped** requires exactly three owner intents. Count request, bounded execution approval and final acceptance. Assert no routine intermediate questions. Replay after a clean restart and deduplicate intents. No prompt, tool result or provider notice may mint another approval. Test both policies synthetically even if live Run-scoped consent remains unapproved.
5. Inject a third failure, secret match, changed recipient, expired grant, interrupted review, missing human check, quota wait, owner timeout and cancellation while sending. Hold before the affected action or enter fenced cancellation. Restart at each reservation and receipt. Preserve evidence and counts. No automatic publication, merge, push or plan completion. A later eligible local publication and merge each add a separate owner decision.
6. **Later live gate, owner only.** Require independent synthetic review, T1–T12, a disposable fixture, separate consent for selected policy, profiles and disclosures, E1–E4 evidence applicable to each live route, verified O11 where affected, enforceable holds, isolated credentials, trusted delivery checks where used and account-level zero overage. Verify actual permissions, file access, interruption and quota. A human reviewer is a separate explicit fallback outside the automated interaction target. Stop on unknown controls or unsupported correlation. No advisor in E.

**Exit and rollback.** Check stale IPC, disconnect and reconnect, keyboard parity and preserved drafts with isolated GTK signal tests. Measure idle and active RAM, CPU, VRAM, latency and snapshot disk use. Compare against Manual. Require owner acceptance of the pilot before proposing scheduling. Disable managed starts and revoke grants. Keep manual sessions and evidence accessible.

## F. Add intelligence and project continuity

I kept Advisor memory, automatic topic rotation and handovers, and redacted Obsidian reports as proposals for F after E only. None grants access to a vault or a new recipient.

* **Work.** Reuse the B adapter for an independently admitted advisor and read-only investigations. Add structured project decisions, unresolved questions and [bounded reconstruction](../workflow/01-orchestration.md#local-qwen-and-continuity) over C manifests. Share inference arbitration across Chat, `local_request.py` callers, `drafting.py` and `compose.py`. Introduce summaries, then classification and editable drafts only after E5 and a quality review.
* **Tests.** Rebuild in a new thread with no history, expired decisions, changed provenance, missing sources, excessive context and injected instructions. Reject invented IDs. Test full capacity, no worker slot held while waiting for advice, expired quota, rest mode and interactive priority under load.
* **Exit and rollback.** Review each role’s data boundary and demonstrate reproducible reconstruction. Set a measured latency ceiling before enabling local work. Disable advisor or inference independently, preserve original evidence and continue with deterministic templates.

## Task teams and the interface overhaul

I added [agent monitoring, task assignments and design verification](2026-12-26-task-teams.md) to the backlog. The note maps the pilot UI, Advisor continuity, role presets, skill checks and separate fallback proposal to their review gates. The approved sequence and current permissions stay in force.

## O8 and the remaining sequence

| Delivery | Work and acceptance tests | Review gate and rollback |
|---|---|---|
| **O8 Manual, step 1** | Follow the [existing checklist](2026-12-22-workflow-step-1.md). Extend `objectives.py`, `desk_line.py`, `plan.rs`, `plan_view.rs`, `plan_list.rs`, `plan_panel.rs` and `lines_view.rs`. Test order-only revision changes, link triggers, active selection, all Queue groups, Flow and Explore, keyboard, narrow layout and no launch from Next. | Freeze a candidate for O9. Disable the new controls while preserving accepted order, drafts and bindings. |
| **O9 independent Step 1 review** | Compare the O8 diff and evidence against the approved O7 interactions, desk guards, IPC compatibility and Manual rules. Exercise competing moves, accessibility and unchanged Next behaviour. | A separate reviewer dispositions findings on the exact candidate. Return changes to O8 and repeat review. Withhold release on disagreement. |
| **O10 Step 1 validation and deployment** | Validate the reviewed revision with full applicable suites, isolated GTK and my native checks. Rehearse backup, compatible peer rollout, interrupted restart and restoration of the previous release. | I authorise the specific Step 1 deployment and verify health. Stop on drift or failed checks. Preserve evidence and use approved rollback. No general deployment infrastructure. |
| **Later managed scheduling** | Join the Run reservation and claim transaction. Test two plans racing at capacity, stale claims, overlapping folders, reopened and cancelled needs and plan changes. Exercise Manual, Verified, Independently reviewed, Owner accepted, Integrated, Deployed and combined human and machine requirements with missing, current and stale evidence. | Require distinct authorisation for scheduling and policy completion. Reject model decisions. Preserve Manual and plan completion rules. Stop scheduling, reconcile in-flight work and retain Manual handoff. |
| **Portable Plan Files, step 2** | Add the [schema and comparison](../workflow/00-design.md#the-schema), exchange helpers and GTK comparison. Round-trip order and stored baselines. Test stale imports, concurrent moves and protection of claims. | Review export privacy and any test dependency. Disable exchange, preserve original files and revisions. Never import live execution or permissions. |
| **Models and presets, step 3** | Connect `agents.py`, `guest.py`, cards and v2 tables. Verify exact model and effort, malicious lists, changed binaries, unavailable options and no silent fallback. | Review installed capabilities. Disable selection and preserve values. Never run a requested model as a default silently. |
| **Git review, step 4** | Extend Files and protected Git inspection to a whole-branch comparison including all objectives and the merge result. Test replaced objects, unseen changes, trusted hooks, dirty work and no repository writes. | Independent Git and disclosure review. Withdraw stale comparisons, retain verified snapshots and branches. |
| **Merge and undo, step 5** | Reuse private publication and v2 merge records. Test actual target movement, owner edits between every step, exact recovery, undo, bring-back and transitive missing work. | My separate approval for delivery and merge. Refuse missing hook guarantees. Freeze on interruption and offer confirmed Finish or Step back. No history rewrite of published work. |
| **Cleanup, step 6** | Extend worktree and recovery views. Test ignored files, private staging, extra refs, interrupted cleanup and restoration at the exact commit. | Owner selects each action. Preserve recovery refs and backups, disable cleanup on uncertainty. |

**O11 separate track.** A narrow fix concerns `git_upgrade.py` and filesystem identity. It is independent of the pilot and a prerequisite only where the existing trust check blocks that trial. Test changed device numbers, replacement, subvolume changes, corrupt or legacy records, competing review and linked checkouts. Require independent security review and my actual reboot and reopen observation. On failure keep both record formats, block uncertain trust and request a new review. No automatic legacy fallback. Do not start it as a pilot.

**Manual capacity hardening, separate change.** Test GTK and Python cleaned text counts, launch byte margins under large environments, JSON frame preflight, safe refusal and preserved drafts. Verify no hidden argv expansion in any alternative transport. Review independently of O8 and C. Keep current bounds and fall back to editable shorter briefs if unsupported.

## Failure matrix for each applicable gate

| Inject interruption or race | Evidence required after reopening |
|---|---|
| Before transaction commit, after commit before audit, after audit before send | Zero unauthorised effects. Revalidated pending intent or explicit hold. |
| After marking sending, after external launch, after response before local receipt | At most one dispatch. Reattach to the exact job or hold and preserve the reservation. |
| Duplicate click, stale reply, owner cancel versus completion | One durable decision. No reused yes, resurrected claim or new turn. |
| Snapshot written without manifest, manifest with missing bytes | Orphan inventory or unavailable evidence. No pass or cleanup. |
| Provider unavailable, reviewer lost, usage unknown, second correction exhausted | A named intervention, prior findings and spend intact, no alternate provider. |
| Local publication before and after ref or index installation | One verified tip or the exact recoverable journal. No second import or force. |
| Desk rollback with newer work still present | No dispatch from restored consent. Reconcile all external state first. |

Use synthetic temporary repositories and isolated state throughout future testing. Run relevant full suites before delivery, record skips and distinguish unavailable environmental checks from failures. Keep a separate decision and evidence record for each gate. Approval of this plan covers the roadmap only.

## Independent review dispositions

These IDs refer to the private Gemini architecture review. Accepted means incorporated into the design. Modified identifies a changed assumption or test. Neither means implemented or authorised. See the [baseline trace](../workflow/01-orchestration.md#what-runs-today) and [provider evidence](../workflow/01-orchestration.md#provider-contracts).

| Finding | Disposition | Evidence and resolution |
|---|---|---|
| B1 | Accepted | The earlier pilot omitted review confirmations. Principles 3, 6 and 7 require the [separate grant decision](../workflow/01-orchestration.md#proposed-amendments-requiring-my-explicit-approval). Phase E measures both paths. |
| B2 | Accepted | My post-merge completion record supersedes the earlier O7 status. O8–O10 implement, review and deploy Step 1. General Git work retains steps 4–6. |
| B3 | Accepted | `DeskStore._do` serialises database writes only. Add OS exclusion, executor epochs, separate receipts, decision deduplication and cancellation fencing in A. |
| B4 | Modified | `DeskStore._room` counts open agents. Quarantine cannot prove exit. Separate slot, writer and spend release. Audit totals alone cannot reserve a concurrent call. |
| B5 | Modified | Existing per-kind homes and slirp do not establish credential or network separation. Require evidence for each role. Evaluate native containment before a broker. Trusted project selection alone cannot pass. |
| B6 | Modified | `guest.run` holds `git_state.exclusive` through return-time sync. Require persistent owner-side classification, lock handoff and a single-use permit. `gitbox.run` alone cannot guarantee trusted commit hooks. |
| B7 | Modified | O7 and v2 suffice for Manual Step 1. Prefer A–F first to prove the relay loop, with O11 and feasibility independent of synthetic progress. |
| B8 | Modified | Add baseline comparison and strict audit validation. `AuditLog.log` filters tool summaries, so raw Git return fields alone do not prove leakage. Top-level cloud fields still warrant separation. |
| P1 | Modified | Defer advisor use to F while designing shared App Server transport in B. Existing `CodexBackend` lacks interactive approvals and cannot silently replace it. |
| P2 | Accepted | `Drafts._lock` and `Improver._one` are independent. Require shared admission before background inference. |
| P3 | Accepted | Six operational tables plus epoch metadata suffice for a fake launch. Headless results may avoid ACP if E2 proves the contract. |
| P4 | Modified | Use 16 KiB packets. Make revision, active gates and findings mandatory because losing them makes a handoff ambiguous. Hold on overflow. |
| P5 | Modified | `compose.cleaned`, GTK counts, tmux argv and `terminal_stream.Line` have different bounds. Separate Manual hardening. A file converted back to argv retains the risk. |

### Invariants

| ID | Disposition | Evidence and enforceable rule |
|---|---|---|
| I1 | Accepted | A SQLite transaction ends before sending. Hold a private OS lock and compare the durable epoch on every transition. |
| I2 | Accepted | No cross-process transaction covers provider execution. Never reset sending to pending. |
| I3 | Modified | Persist thread before turn. The documented App Server protocol provides no assumed durable effect tag. Require proven correlation or hold. |
| I4 | Accepted | Lost IPC acknowledgements require returning the recorded reply before checking challenge consumption. |
| I5 | Accepted | A late launch can outlive cancellation. Record it, interrupt directly and prohibit forward transitions. |
| I6 | Accepted | JSON-RPC IDs can repeat. Bind approvals to connection epoch and complete operation identity, expire on EOF. |
| I7 | Modified | A quarantined process can still run. Require proven death for capacity, resolved writers for reuse and reliable cost settlement for funds. |
| I8 | Modified | `CloudService.spent_today` and cached agent totals cannot prevent concurrent admission. Use one transactional ledger without overlapping audit totals. |
| I9 | Accepted | Only sending a correction consumes a cycle. Interrupted review and infrastructure failures have separate bounds. |
| I10 | Accepted | `Desk._as_shown` guards launch only. Bind proof and authority to immutable inputs, versions, environment, base, tip and actual tree through delivery. |

### Failure injection acceptance tests

Use counters outside the simulated crash boundary. Check persisted state after reopening and prove the forbidden action never happened. T12 uses fake spend in A and repeats at every applicable priced entry point before live enablement.

| ID | Disposition | Fault and measurable result |
|---|---|---|
| T1 | Accepted | Crash just after sending commits, before the call. Require `submission_uncertain`, zero calls and no replay because the local record cannot prove non-delivery. |
| T2 | Modified | Crash after acceptance before receipt. A fake with durable unique correlation reattaches on the stored thread with one start. Repeat without that capability. Require a hold and still one start. |
| T3 | Accepted | Lose opaque launch receipt at capacity. Hold all three resources. Abandon while alive cannot free room. After confirmed death free the slot, keep checkout quarantined until reconciled and retain `uncertain_reserved`. |
| T4 | Modified | Race two processes. One lock winner. Suspend it and prove no takeover. After actual lock release advance the epoch and reject a stale write. Suspension alone cannot transfer `flock`. |
| T5 | Accepted | Lose approval reply, retry identical request and digest after version change. Same committed response, exactly one effect. |
| T6 | Accepted | Double click with new request ID, same challenge. Return `already_decided` with committed state and zero additional effects. |
| T7 | Accepted | Reuse request ID with altered digest. Require `conflict` before challenge consumption and zero new effects. |
| T8 | Accepted | EOF then reuse JSON-RPC ID 1. Reject old card as `stale_connection_epoch`, send nothing on new connection. Repeat with committed but unsent reply. |
| T9 | Modified | Cancel during sending, delay receipt 200 ms. Immediately interrupt the returned turn, archive late output, never verify. Require terminal proof before cancelled. Without proof remain fenced. |
| T10 | Accepted | Drop reviewer mid-JSON. Save incomplete evidence. Confirm exit before releasing room. Counter stays at its prior value including zero. Request fresh review of the same digest. |
| T11 | Accepted | Edit live bytes or advance target after S1. Require `stale_candidate` or `base_moved`, preserve S1 history and demand fresh evidence for the actual result. |
| T12 | Accepted | Race a $1.50 Run against $0.75 `/cloud` under $2.00. Test both orderings. Exactly one admission, second `budget_exceeded`. Repeat with uncertain first spend and duplicate settlement. |

### Early feasibility experiments

Each requires separate authorisation, an isolated disposable environment, version and account constraints, a disclosure preview and a stop budget. Start with offline fixtures. Establish zero overage and role containment before any cloud turn. Keep sanitised schema and outcome evidence only. No timing or capability is assumed. Failure disables the affected route. Stop the disposable process, revoke access and preserve uncertain usage for reconciliation.

| ID | Disposition | Question, experiment and gate |
|---|---|---|
| E1 | Modified | In an empty directory and dedicated Codex home, verify installed handshake, owner ChatGPT account, rate buckets, account spending controls, model and effort. On synthetic input test separate thread and turn receipts, approvals, interrupt, client loss and history. Record whether a lost receipt can be uniquely recovered. If ambiguous require a hold, never infer from latest turn. |
| E2 | Modified | Test Antigravity headless paired stream-json in outer bubblewrap with a read-only fixture. Check inner restrictions, disabled tools, model identity, denial with exit zero, result schema, interruption and whether `agy usage --json` is available and meaningful. Try ACP negotiation and cancellation separately only if needed. No unrestricted egress. |
| E3 | Modified | Replace proposed real credential reads with inert synthetic markers in disposable mock homes only. Exercise tool children, environment, mounts, inherited descriptors, cross-role paths and network denial offline with fake credentials. Require positive controls for the harness and no marker access from restricted roles. A negative probe alone cannot establish production containment. Never inspect real authentication secrets. |
| E4 | Modified | Compare a 64 KiB read-only memfd fixture at explicit mount points with structured input per authorised adapter. Verify exact digest, no argv content, no extra files or permission expansion. A tool-free reviewer must receive bytes directly. No requirement for one universal mount. |
| E5 | Accepted | In an isolated Basalt benchmark compare Chat alone and concurrent Qwen 4,096-input / 512-output jobs, cold and warm. Measure time to first token, throughput, Chat stalls, CPU, RSS and peak VRAM. Require interactive priority and agreed latency and resource ceilings before F enablement. |
