# What an agent adapter can prove

I limited [Phase B](../plans/2026-12-22-orchestration.md#b-define-what-an-adapter-can-prove) to the disposable Python desk. It has no application entry point. The strongest positive result here is **ready to collect**. A provider cannot verify an output, accept work, advance a plan, answer an owner question, publish a branch or start another turn.

## Trying the fixture

Run from `core/` with the locked environment. The full suite needs private local sockets for its existing stand-ins. Leave live tests off.

```sh
uv run --offline --locked pytest -q tests/test_run_adapters.py tests/test_phase_b_review.py tests/test_adapter_recovery.py tests/test_agents.py tests/test_compose.py tests/test_codex.py tests/test_sessions.py tests/test_handoff.py
uv run --offline --locked pytest -q tests/test_runs.py tests/test_run_recovery.py tests/test_phase_a_review.py tests/test_phase_a_r1_review.py tests/test_desk_migrations.py tests/test_desk_store.py tests/test_audit.py
uv run --offline --locked pytest -q -rs
```

[The test peer](../../core/tests/adapter_lab.py) supplies a clock, one independent list of calls, a history of effect receipts and versioned synthetic profiles. It can accept a call and withhold the response. Its history survives reopening the desk in the test process. [Phase A](phase-a.md) separately tests abrupt child process death with a synced external counter.

[AdapterRuns](../../core/src/abel_core/run_adapters.py) specialises the input types and writer of [Runs](../../core/src/abel_core/runs.py). Use a new private directory under `/tmp` per fixture. Keep using the same fixture type on reopen. Both use the locked v3 schema, a single executor generation, the existing owner decision transaction and the strict Run audit exporter. Ordinary desks stay at v2. No conversion of Phase A assignments or application data is supplied.

## Capabilities

[The contracts](../../core/src/abel_core/run_evidence.py) describe **fixture_1**. The version is a test contract, with no claim about an installed binary. The harness pins role, account, provider, mode, version, model and effort in the approved scope. It supplies independent account expiry, a quota window and evidence of included-only use for structured routes. Each role has one configured route. A different selection needs a new decision. An unsupported operation names a Manual recovery path.

| Fixture | Start and submit | Observations and permissions | Interruption, recovery and usage |
|---|---|---|---|
| Structured app worker | Separate thread and turn receipts. Exact resume on fresh admission. | Ordered turn and item events. Single-operation questions for inspection or reading a fixture. | Targeted interrupt, exact history, reconnect and cumulative counters. |
| Structured headless reviewer | One thread and turn in a fresh launch. | One bounded stream. Denials survive a reported completion and exit zero. No permission replies. | Local close only. No history or resume. Partial evidence needs a fresh review decision. Cumulative counters. |
| Opaque terminal | Process launch only. A draft can be checked for Manual use. | No managed follow-up, turn proof, permission replies or screen interpretation. | Local close only. No remote interrupt, history, resume or usage. Inspect the terminal and preserve the draft. |

The app contract can describe separate investigation and advisor profiles. Neither role can be started by this fixture. The cloud role is a synthetic spending competitor without a local slot. No App Server, Codex exec fallback, Antigravity client, sign-in or model discovery runs here. Existing Manual launch tokens, hook filtering, paste safeguards, claims and tmux behaviour stay in place.

## Evidence and recovery

1. The owner submits `Start` and an explicit `Decide`. Approval reserves the attempt and a pending effect. Every send goes through Phase A dispatch, audit and the committed sending ticket. The harness explicitly dispatches each forward effect. A thread receipt can prepare a turn under the existing grant. It cannot grant one.
2. A `Delivery` carries the entire ticket, a request ID derived from the effect, the returned identity where required and the independently reported profile. A structured receipt with no reported model stays unproven. A process receipt makes no model claim. Inspect `delivery` for request acceptance, process creation or an unknown outcome. The provider may have received data even if the response is rejected.
3. The trusted harness supplies a channel ticket separately from each untrusted newline JSON frame. The ticket pins Run, attempt, launch, executor, connection, effect, operation, prior identities and binding. A frame also names the request, turn, reported profile, event ID and next sequence. Limits are 8 KiB per frame and 128 positions per turn. Reject duplicate keys, unknown fields, wrong types, extra lines and invalid UTF-8. Malformed input on the bound channel holds the Run. Unrelated identities cannot consume the next position.
4. An exact repeated frame is inert. Conflicts, gaps, resets, reroutes and a completion before execution or with an open item require inspection. An item has one ID and operation from start to end. A question must match that open item. Permission requests create a card only. The owner reply binds the RPC number, operation, item, launch, thread, turn and connection. A denial cannot turn into success. An interrupted question loses its authority.
5. On stdout loss call `lost`. A send with no receipt stays uncertain. Use `reconcile` only with unique trusted history for the original effect. Never pick the newest session, echo a prompt, paste again or replay a yes. A reconnect requires the stored turn and fresh connection authority. Reconcile possibly delivered replies first. A truncated headless review keeps bounded partial data privately. Confirm exit and writers before requesting a fresh review on the pinned input.
6. Cancellation withdraws unsent work. A late live turn gets one targeted stop, including after local exit. A blocked interrupt remains pending for the original profile. Inspect the private stop reason. A stop acknowledgement or incomplete stream cannot prove remote cancellation. After takeover `terminal_history` accepts only correlated terminal evidence on the original ticket following cancellation or exit. It grants no live channel. Without proof keep the fence.
7. Only trusted supervisor callbacks report process exit and writer reconciliation. Exit frees a slot, writer proof frees the checkout, and an independent reliable charge settles money. For a completed quiescent worker `exited(..., retire=True)` records retirement. A new approved assignment can cite the prior turn effect in `resume` after collection is possible. It must match project and scope, reacquire room, prove the exact stored thread and receive a different turn ID. No concurrent fork from the same parent.

The harness is trusted for channel identity, history, profile evidence, supervisor facts, grants, billing and time. A transcript alone cannot supply any of these. Detailed receipts, counters, IDs and partial output stay in the private desk. Only the closed audit projection leaves the transaction for the private Run log. No prompt, provider identifier, credential, transcript or error detail belongs in that log. The fixture has no access to real credentials and implements no isolation proof for a live guest.

## Resources and spending

The existing writer counts open Manual agents and unreleased managed slots together against three. A saved thread costs no slot. The synthetic account reserves one unit per structured attempt through its fixed reset time, including provider retries. Only a proven never-sent cancellation returns a unit early. A missing, exhausted or expired allowance blocks admission. These units do not estimate a subscription bill.

Repeated cumulative token reports contribute only the increase in each counter. The last proven reading on the prior turn supplies the baseline for resume. Missing baselines or decreasing totals hold for inspection. A retry stays on the same turn and reservation. Tokens never settle cents.

I chose the clean UTC boundary option for the simulation. The harness attests that legacy writers stopped with zero outstanding calls and that Run, Chat, summary, cloud, escalation and teaching all use one writer. The boundary is pinned in the assignment. A partial cutover, a changed boundary or an unknown maximum cannot admit spending. No old audit total is added. The existing Run, role and shared ceilings count one maximum against each cap. Unknown exposure follows the operation across midnight. A trusted settlement replaces it once on the settlement day. A conflicting charge is refused and an overrun freezes admission.

| Production path examined | Remaining work before pricing |
|---|---|
| [agent.py](../../core/src/abel_core/agent.py) | Chat and summaries check cached daily and running totals. Reserve a bounded maximum before each send, including fallback calls. Reconcile reported and estimated usage separately. |
| [cloud.py](../../core/src/abel_core/cloud.py) | Preparation checks a budget against estimated audit spend since local midnight. Execution logs results later. Join direct requests and escalations atomically, choose the actual accounting day and units, and preserve questions, profiles and disclosure checks. |
| [teachers.py](../../core/src/abel_core/teachers.py) | Teaching checks current spend before a priced model call or uses cloud preparation and execution. Cover plans, lessons and follow-ups, including failures and retries. |

Production is unchanged. Before enabling a priced route, inventory all consumers, prove exclusive admission with operation IDs and enforceable maxima, reconcile outstanding exposure, rehearse a quiescent cutover or a deduplicated historical import with a watermark, and test both admission orders at each real entry point. Require durable settlement provenance, overrun handling, account-wide quota control and independently verified zero overage. A token count or a zero price field cannot establish free execution.

## Evidence for independent review

At `404d8f3` the full core suite had 3,477 passes and nine skips. The candidate had 3,547 passes and the same nine skips. All 70 additions passed. Three protected guest tests lacked sandbox prerequisites, five live tests stayed off and the test environment could not seal a user credential. The original Phase A tests are unchanged.

I sampled the disposable Python harness with a pending reservation for five seconds. The process had one thread and 75,164 KiB RSS at both ends, including the test helpers. The CPU clock advanced about 16 microseconds. The external counter stayed at zero. File sizes and modification times were unchanged. There is no polling, heartbeat, model or GPU work in the adapter. This short measurement says nothing about a live provider's resource use.

| Check | Synthetic evidence |
|---|---|
| Correlation and ordering | [Adapter tests](../../core/tests/test_run_adapters.py) alter launch, generation, connection, operation, request, thread, turn and item. They inject duplicated IDs and keys, malformed bytes, reroutes, unsupported versions, missing quota, expiry, soft denials and a declined write. |
| Recovery | Lose stdout, reopen during a send, reconcile with zero, one and two matches, reuse an RPC number, delay a receipt across cancellation and exit, and expire the account during a stop. Compare the independent call count and inspect the retained reservations. |
| Manual behaviour | [Agents](../../core/tests/test_agents.py) ignores helper completion. [Compose](../../core/tests/test_compose.py) preserves a checked draft. [Codex](../../core/tests/test_codex.py) distinguishes an exec answer from a managed turn. [Handoff](../../core/tests/test_handoff.py) protects an existing claim. [Sessions](../../core/tests/test_sessions.py) retires and resumes a worker at capacity. |
| Accounting | Race new Manual starts and reopens against managed admission. Race two quota consumers and each synthetic priced caller against a Run. Check retry totals, duplicate and conflicting settlements, midnight, late charges and a replacement review. |

### Independent review R1

I reproduced all seven [independent failures](../../core/tests/test_phase_b_review.py) at `512a551` alongside 203 passing Phase A cases and 70 passing Phase B cases. Six reached collection without a delivered permission reply. The seventh admitted another attempt against a spent quota unit.

**B-R1 · An unanswered question survives loss of its card.** I keep the requirement in the immutable turn frames. The adapter checks the latest question for each item before accepting an item end or turn completion. It matches a received reply in the same Run and attempt by executor, launch, connection, thread, turn, item, operation and RPC number. A committed choice alone settles nothing. A proven delivery on the old connection remains evidence for that question alone. A delivered denial prevents a successful result.

After EOF or takeover, reconcile uncertain deliveries and reconnect to the proven turn. For an unresolved item the provider must ask again on the fresh connection. Only a new owner decision and a matching delivery can answer that request. An answer for another item or an earlier use of the RPC number cannot clear it. A premature completion holds for inspection. Explicit failure, interruption and fenced cancellation remain available without a yes.

**B-R2 · Quota follows dispatch.** The cancellation transaction withdraws pending forward effects and checks the durable state of every effect on the attempt. Only when all are withdrawn does it release quota early alongside the unused slot and checkout. Even a thread start or an uncertain send retains the unit through its quota window. Settlement IDs, including `never_sent`, are opaque billing evidence. Neither a charge of zero nor local cleanup returns quota. At reset, fresh window evidence is required and the earlier reservation stays in history.

The corrected targeted suite passed all 304 cases, including the seven supplied probes and [24 additional orderings](../../core/tests/test_adapter_recovery.py). I also stopped two disposable Python processes abruptly. After a committed but unsent yes, recovery made zero calls and rejected the item end. A crash before the cancellation transaction committed left the original reservations intact. Retrying sent one stop and retained the consumed quota despite the colliding settlement ID.

The complete core suite passed 3,578 tests with the same nine skips. The supplied Phase A and Phase B review files retained their original SHA-256 digests.

The fixture still trusts the supervisor, provider history and billing inputs. These checks cover new transitions. They do not repair an earlier incorrect collection or refund in a saved fixture. Retain any such desk for inspection and use a fresh disposable desk for new trials.

### Disablement and rollback

Stop new dispatch and withdraw grants. Reopen with the same fixture and no forward grants. Keep the original route available solely for authorised interruption and reconciliation where possible. Inspect pending audit exports, uncertain effects, live slots, quarantined checkouts and unsettled costs. Preserve the desk, sidecars, executor lock, private log and external history. Resolve outstanding work before changing modes. Use the [Phase A restore procedure](phase-a.md#migration-and-rollback) only for an explicitly chosen stopped restore. No cleanup or downgrade is automatic.

### Checklist

- Compare all seven [Phase A corrections](phase-a.md#independent-review-r1) and the original review tests. Trace pending versus sending through takeover and audit failure.
- Challenge receipt provenance, missing model reports, repeated frames, interrupted permission replies, stream gaps and stale history. Verify no provider data can produce an owner decision.
- Check independent release proofs, both capacity races, exact resume, cutover coverage, late settlement and the strict audit field list.
- Confirm unchanged Manual, permission, credential, repository approval and Git paths. Check the absence of an application entry point, idle scheduling, live calls and publication.
- Keep live routes disabled pending separate authorisation and the applicable [feasibility gates](../plans/2026-12-22-orchestration.md#early-feasibility-experiments). Verify versioned schemas, effective account, model, effort, history retention, interruption, disclosure, tool containment, restricted egress, isolated homes and credential separation. Prove the headless reviewer independently or use human review. Artifact delivery and verification remain later phases.
