# O7 design critique and validation

**Target** [final.html](final.html) · **Method** two independent read-only assessments, followed by refinement and a separate browser retest. **Status** design approved, O7 open. All observations refer to synthetic data. I kept the original comparison intact.

## Final acceptance and correction pass

I approved List, Queue and Map with Flow and contextual Explore, and chose Order and Next before Portable Plan Files. The independent Gemini acceptance review reported **Approve with minor follow-ups** and no design blockers. The reported Nielsen scores were List 39/40, Queue 39/40, Map 37/40 and integrated 38/40. The earlier independent draft critiques below refer to different revisions.

| Follow-up | Reproduction and correction | Retest |
|---|---|---|
| F1 · Reopened prerequisite | The affected set was also seeding blocked routes. O3’s Review warning made Map show “Blocked via O3” on O4. Only explicit blocks and cancelled or stuck prerequisites now seed propagation. Blocks can still highlight individual warnings. | List, Queue, Flow and Explore agree. O4 waits for O3 and inherited O1. O3 retains Review and Check O1. Tested true blocks, inherited cancellation and multi-hop propagation separately. |
| F2 · Toolbar | At 1280×720 with both panels open, the toolbar had 798 px. Full Canvas began at y=40 instead of y=6 within the toolbar. Compact spacing now applies before the inspector changes layout. Optional text stays available to assistive technology. | All 170 nonempty scenario, Map mode and desktop-size combinations kept the toolbar in one row with Chat open, with at least 28 px controls and no measured horizontal clipping. Full Canvas and its F shortcut worked. |
| F3 · Numeric type | Corrected the invalid property to `font-variant-numeric`. | Chromium computed `tabular-nums` on the root. |
| F4 · Parity | The original duplicate kept Codex. The copy now clears each agent, following the duplicate query in `objectives.py`. The branch display and detached warning use the same synthetic checkout. Close has a reserved position. | Checked the copy and unchanged source, substituted a second synthetic commit, and verified the Close control’s upper-right bounds and activation beside a wrapped Review status. |
| Explore at 73% | The shared threshold hid everything except identifiers and marks. Explore now measures the projected card size. | All 85 Explore cases at 73% retained titles and status. I inspected the reopened example at 1280×720 with Chat, and the default example at 1920×1080. The smaller 60% view and Fit plan on 60 objectives kept compact marks. Read restored detail. |

**Final offline rerun.** The 20 focused assertions and the prior 120 interaction and state assertions passed. The nine-size layout sweep repeated all 1,944 combinations. The 409 graph arrangements again had zero overlapping card pairs, backward objective links or sampled card-interior crossings across 3,933 placements and 5,726 paths. The 30-selection browser timing sample was 369 ms at 40 and 828 ms at 60. I also reviewed the corrected toolbar, inspector and Explore captures by eye.

Impeccable 0.1.51 source detection and changed-file detection returned empty arrays. Five rendered shot, detector and alignment runs exited 0 with no findings. The checks compared 75 pairs in List, 85 in the unbound Queue, 50 in reopened Flow, 66 in Explore and 76 in 60-objective Flow. The measurements below are from the preceding integration pass.

These checks cover the synthetic HTML reference in isolated headless Chromium. Native GTK4, Cairo and Pango behaviour, AT-SPI announcements, compositor scaling, live refresh, SQLite integrity and core hand-over enforcement still require the [implementation tests](../../plans/2026-12-22-workflow-step-1.md). Current production limits remain 8,000 cleaned characters for every destination and 12,000 UTF-8 bytes additionally for new launches. Prompt expansion and Git approval persistence are separate work.

## Integrated design · preceding verification

I used the Prototype workflow for an offline, disposable reference, Codebase Design to separate native layout and presentation from core authority, and Impeccable for hierarchy, keyboard access, responsive inspection, independent critique and refinement. The accepted layouts for List and Queue remain. Map now pairs Flow with contextual Explore. See [the integrated file](final.html) and [review steps](README.md#a-five-minute-review). All results in this section concern the integrated file. The earlier assessment below explains the design history.

### Regression disposition

The supplied Gemini summary reported 13 resolved, three superseded and one partially resolved. I used the supplied findings and checked the relevant code at `45e23ac`. The separate regression report was unavailable. The original independent report remains separate and unchanged.

| Finding | Disposition and evidence |
|---|---|
| Dense relationships | Addressed through Flow ranking, distinct ports, directed links, separate dotted membership, emphasis, selective suppression of implied lines and Explore’s explicit one-hop view. Long crossings can remain. Impact and Details retain direct evidence. See the geometry checks below. |
| N1 · Text | Corrected the Tell field’s 1,000 limit and the hand-over card’s blanket byte restriction. Checked `compose.cleaned`, `checked`, `handoff.hand` and `desk.compose_send`. All messages count cleaned code points up to 8,000. Only new launches check 12,000 UTF-8 bytes. Live counters, destination changes, invalid submit and intact drafts were exercised. Tests covered 8,000/8,001 characters, 12,000/12,001 launch bytes, 8,000 four-byte emoji for reuse and Tell, tabs, line endings, invisible prefixes, controls, empty text, lone surrogate removal and all four command guards. No future increase is assumed. |
| N2 · Jump | Verified j and Shift+J with List, Queue and Map, Ctrl/Alt suppression, text entry, dialogs and preserved Alt ordering. Composition and editable controls keep their keys. |
| N3 · Detached checkout | Corrected the over-restrictive mock. Verified an allowed project-folder simulation and detached warning. `desk.agent_start` applies checkout freshness and folder exclusion there. The separate beside-worktree branch guard and worktree reopen protection remain unchanged. I inspected those paths in source only. |
| N4 · Lifecycle | `objectives.py` rejects completion with an empty plan or unfinished work. The mock rejects empty completion, allows a finished single objective, suppresses zero-count messages and counts newly introduced waits on reopening. Take-back leaves the session open. |
| N5 · O9 | O1 is the reopened prerequisite. O9 is a completed dependant with a check warning. O3 remains in review, O5 active and O7 waiting. Tested the fixture and reopening O1 through the lifecycle action. |
| Capacity | `desk.py` reports missing bindings as plan 0. `handoff._running` permits a compatible unassigned idle agent in this project with no binding. Tested one such agent with all slots occupied, a kind mismatch, reuse on confirmation and exclusion of another plan’s sessions. Readiness stayed independent of launch room. |

### Independent critique and changes

Two read-only reviewers inspected the integrated draft. The visual reviewer used eight Chromium captures and the rubric without detector results. The technical reviewer compared the prototype and core, checked six captures and received the initial detector result. I ran the live browser interactions separately.

- **Visual hierarchy and legibility.** The visual review scored the draft 31/40. It identified a clipped Review label, ambiguous green selection on waiting work and a missing immediate dependant at 1280 px. I put execution before the warning, named the changed prerequisite, adjusted sidebar colour, separated focus from selection and framed neighbours where space permits. Compact Flow now shows both endpoints in the default 1280×720 example. Two-line titles survive deep zoom. Unrelated membership routes recede.
- **Understanding capacity and controls.** Queue now names unbound reuse alongside available global slots. Text controls preserve their visible names with supplementary descriptions. Icon controls have accessible names. Explore’s index has one Tab stop and arrow navigation. Incoming and Outgoing counts provide a direct route to neighbours on short canvases.
- **Graph and state correctness.** The technical review found that folding O11 could put O21’s incoming O12 link below it in Explore. Explore now uses original endpoints. The group disclosure stays available when folded parts are ready. Simulated agent names are unique in the project, occupied paths are checked across projects and warning counts compare previous waits. I also corrected a 28 px scroll loss when leaving the bottom of List for Map by recording the offset before changing the header.
- **Remaining trade-off.** Flow favours stable orientation and overview. Explore changes positions as the centre changes. The index, back history and retained Flow camera support return. Fit plan is a structural overview on long graphs. Selecting a card, Jump or Read restores detail. Dense paths can still cross or share short segments. Use Explore to disambiguate them.

### Fresh runtime checks

Impeccable native `engine-probe` returned `impeccable-engine 0.1.51`. Context ran against the target. No persisted project brief or hook was installed. Source `detect --json --changed` and explicit file detection both returned `[]`. The rendered detector first flagged tight leading on O9. I increased title line height and adjusted the compact card spacing. The following final `shot`, rendered `detect --json` and `measure align --json` runs all exited 0 with a PNG, zero detector findings and zero alignment findings.

| File URL starting state | Viewport | Alignment pairs |
|---|---|---:|
| List | 1280×720 | 75 |
| Queue with unbound agent | 1280×720 | 85 |
| Flow | 1280×720 | 50 |
| Explore | 1366×768 | 66 |
| Flow with 60 objectives | 1920×1080 | 74 |

I inspected the actual renders, including the reopened warnings, a large overview, narrow Explore, full canvas, scaled detached prompt and Chat beside the inspector. The command sandbox blocked the first Chromium crashpad socket and reset the debugging pipe. The authorised reruns used fresh temporary browser homes and profiles inside ABEL isolation. No sandbox setting changed. The engine’s standalone `inspect`, `validate` and `critique` verbs were unavailable in earlier probes. Inspection here used shots, browser geometry, the skill rubric and independent review. There is no claim of an engine-generated critique.

- **120 interaction and state assertions** across three scripted batches in isolated headless Chromium. Browser pointer and keyboard events covered grips, insertion feedback, invalid child escape, atomic group movement, Alt and menu moves, search, filters, Jump, selection, return scroll, branch navigation, fold/unfold, pan, cursor-centred zoom, minimap, fit, history and keyboard inspection. DOM actions and form submissions also exercised life cycles, recovery, agents and prompt boundaries. One combined harness stopped on a missing helper in its last batch. I corrected the temporary harness and reran that batch and the geometry checks successfully.
- **1,944 layout combinations** across 18 scenarios, List, Queue, Flow and Explore, three panel arrangements and nine sizes. Sizes were 1280×720, 1366×768, 1600×900, 1920×1080, 2560×1440, 1024×576 at device scale 1.25, 900×600 at 1.5, 720×540 and 640×540. Compared defaults, sidebar and inspector hidden where applicable, and Chat with details. Narrow layouts automatically overlay or hide panels, so some combinations coincide. Checked major container overflow excluding intentional scrolling, visible button naming, branch and folder elements, selected-card bounds and minimum title line room. No flagged cases on the final pass.
- **409 graph arrangements** across the examples, individual group folds, Explore centred on each objective and five tracing choices. Checked 3,933 card placements and 5,726 rendered paths, including endpoint tracks. No overlapping rectangles, backwards objective edges or sampled paths inside cards. I sampled every three graph units with a one-unit interior margin. This does not prove all possible graphs or exclude crossing lines.
- **Large-plan check.** Thirty sequential selections with forced layout at 1920×1080 took 407 ms for 40 objectives and 821 ms for 60 in one headless run. These figures describe scripted browser redraws only. Production remains limited to 40. The 56 and 60 fixtures bypass only the demonstration’s initial size check.

No physical input, screen reader, native GTK or compositor scaling, clipboard readback, live race, Git checkout, service, database, IPC or agent was exercised in this pass. Browser emulation cannot verify those paths. The [implementation plan](../../plans/2026-12-22-workflow-step-1.md) carries the native checks. No production suite was needed to exercise this offline design.

## Independent review of the original alternatives

I read the full independent report, compared its claims with the original HTML and the current source, and reran representative browser cases. Exact pixel counts depend on fonts and allocation. My baseline differed slightly from the report. The findings below use my measurements. The ID column follows the independent review.

| ID | Evidence and disposition in the final proposal |
|---|---|
| D1 | Confirmed false personal ownership in B and the shared description. Derive groups before terminal ownership. Test initial progress, both parts done and all cancelled. Groups never enter the execution queue as separate assignments. |
| D2 | Confirmed pause bars and identical alert paths. Working now has a running mark, Review an underlined check, Needs you an amber exclamation, Blocked a minus and a cancelled need a broken link. Status words remain visible. Review and active work use the local accent. |
| D3 | Reopening O1 in A left O3 and O5 without warnings. Recompute pending waits and warn on affected active, returned or completed work. Preserve every assignment and result. The reopened example also covers completed O9. |
| D4 | Confirmed vertical shortcuts on a horizontal strip. Removed that strip with standalone Focus. The sole reorder axis is vertical. |
| D5 | The old comparison listened for horizontal arrows on rows. Removed that handler. List owns group disclosure and Map owns traversal. |
| D6 | Confirmed missing main heading and inaccessible mock navigation. The plan name is an h1, with named navigation, regions, lists, actual controls and a live status line. Surrounding preview controls identify their limited scope. |
| D7 | The old hit test treated the first child as a foreign target for a root. The exact failing pixel varies. Root drags now resolve the whole block. Tested near the parent’s lower edge and over its first child, plus invalid child escape. |
| D8 | The old guard applied after entry. Show the count from 38, disable Add at 40 and label 56 and 60 as stress only. The production limit stays at 40. |
| U1 | At 1280×720 the first List row moved from y=257.39 to 201.39. Identity shares the plan bar. Next shares the goal line. Absolute paths and long instructions open without displacing rows. |
| U2 | I measured 7 of 10 titles clipped in A and zero in the new default List. Wrapping and reflow keep agent identity available with Chat. A fixed minimum title width would squeeze the inspector. |
| U3 | Confirmed B grouped review with running work. Keep Queue for parallel supervision, with input and review first, session counts, contextual actions and explicit Reveal in List. Alt moves stay in the current view and explain where to reorder. |
| U4 | The old stress strip reached 6,612 px. Replace it with Jump, expandable details, direct relations and Explore. |
| U5 | Restored project and plan pickers, plan state and menu, manual ownership, terminal inspection, follow-up, take-back, blocking, editing, cancellation, reopening and removal. Future file exchange and branch review remain separate work. |
| U6 | Ready filters the whole plan in place, including the 12 ready leaves in the stress example. Parent context stays visible. |
| U7 | Parent placement after its parts is intentional in the native graph. Distinguish membership from dependency with dots and labels, trace selection, mark Next, use long dashes for blocked paths and restrict to neighbours on demand. A dense graph can still have crossings. |
| U8 | Confirmed equally dim needs. Use the existing unmet-first convention for effective needs, with a dim check for completed ones. |
| U9 | A persistent Shortcuts button survives transient feedback. Menus repeat the move keys. |

**Design opinions.** I departed from O1 on the view count. List filters can find one category quickly. Queue lets me see simultaneous input, review, capacity and progress without running separate searches. O2 and O3 informed the consolidated header and semantic colours. For O4, inspect a session and confirm any close. A completion can offer a card and never sends it. The detached warning explains the missing destination for a future merge.

**Source check.** I used `avatar/src/plan.rs` for mark, steps, counts and current topological order, `plan_list.rs` for needs, `plan_head.rs`, `plan_picker.rs`, `plan_panel.rs` and `plan_view.rs` for lifecycle and layout, and `lines.rs` for group placement. The core’s `objectives.py` supplies effective prerequisites, validation and the limit. In `handoff.py`, eligible existing sessions, new starts and final acceptance have separate checks. I followed the separate launch and reopen paths in `desk.py`. The project-folder correction below supersedes the earlier conservative behaviour.

**Native risks.** R1 needs a single outstanding move per plan with stamp checks. R2 needs focus and scroll anchoring during live events. R3 needs a private GTK gesture test on Wayland as well as button and key alternatives. R4 needs Pango middle ellipsis, full accessible names and tests for Unicode, bidirectional paths and long branches. These remain explicit [O8 checks](../../plans/2026-12-22-workflow-step-1.md), beyond the offline simulation.

## Impeccable critique of the first combined design

**Design health · 28/40, Good.** This score describes the hybrid before the final fixes. I have not assigned it a new independent score. The sidebar, points avatar, worktree identity, terminal states and shared inspector make it recognisably ABEL. Its strongest interaction is being able to inspect a destination before handing anything over. Its greatest risk was that a filtered result could leave the actions for an entirely different objective in view.

| Nielsen heuristic | /4 | Where to gain the next point |
|---|---:|---|
| Visibility | 3 | F3, F5 |
| Match to real work | 3 | F5, F6 |
| Control | 3 | F4 |
| Consistency | 3 | F3, F7 |
| Error prevention | 2 | F1, F4 |
| Recognition | 2 | F2, F3 |
| Efficiency | 3 | F1 |
| Visual simplicity | 3 | F2, F7 |
| Recovery | 3 | F4 |
| Help | 3 | F5, F8 |

Cognitive load was moderate. Hierarchy, number of choices and working memory accounted for three concerns in eight checks. Five filters, up to seven sections and up to eleven menu commands make stable grouping important. A frequent keyboard user needs the selected result and action to agree. A keyboard-only reader needs every branch reachable. An operator with three sessions needs a clear distinction between actionable work and capacity. The shared panel and explicit recovery choices reduce the amount to remember.

| Finding | Priority | Refinement and evidence |
|---|---|---|
| F1 · stale filtered action | P1 | Both assessments found this. Synchronise selection before exposing an action. Search for O3 under Review, press Enter twice and focus its terminal. An empty result has no stale inspector. |
| F2 · sidebar labels collide | P1 | Stack icons over labels and allocate width to longer names. Check each label against its own button. |
| F3 · a ready row says it needs completed work | P2 | Show completed needs as checked and label a fully satisfied set Done in Queue. |
| F4 · releasing active work | P2 | Explain that a session continues before confirming release. Retain the session in the session list. |
| F5 · ready with no free agent | P2 | Name the suggestion Next ready. Explain unavailable capacity beside it and keep personal work available. |
| F6 · singular counts | P3 | Distinguish one slot and one agent needing input from plural counts. |
| F7 · Map text and routes overlap | P2 | Reserve station height, shorten secondary labels, clamp titles, route the selected long connection away from intervening stations and retain full inspection. Crossings remain possible in complex graphs. |
| F8 · only one keyboard path | P2 | Offer searchable alternatives at a branch. Verified O1 to O9 and back. |

The technical assessment also found incomplete reverse links for inherited dependencies and inconsistent capacity across plans. Use effective needs in both directions. Count free slots globally, and working, idle, input and review sessions per plan. Open other plans from Sessions. Reuse an eligible idle agent or explicitly confirm closing it.

## Historical verification before Map integration

I used the Prototype skill to compare the original alternatives and exercise the combined flow. I used Codebase Design to separate core rules from GTK presentation and Impeccable’s Operate, craft, critique, audit and polish guidance for the visual and interaction passes.

**Impeccable native engine.** The installed launcher was `/var/lib/abel-agent/.agents/skills/impeccable/scripts/impeccable`. In the table, FILE is `docs/workflow/step-1/final.html` and URL is its absolute local file URL.

| Command | Observed result |
|---|---|
| `engine-probe` | `impeccable-engine 0.1.51`, exit 0 |
| `context --target FILE` | Exit 0. Target exists. No PRODUCT.md, visual authority or surface brief. Automatic visual implementation detection was false. Manual detector required, hook absent. Used the explicit brief and native reference. |
| `critique-storage slug FILE` | `docs-workflow-step-1-final-html`. No project ignore list or previous snapshot found. |
| `detect --json --changed` and `detect --json FILE` | Both exit 0, empty arrays. The explicit path covers the untracked file regardless of changed-file discovery. |
| `shot URL --viewport 1280x720 --out TEMP` | Exit 0 with a PNG of the final List. |
| `measure align URL --viewport 1280x720 --json` | Exit 0, 75 pairs compared and zero final findings. An earlier suggestion to inset the full-width footer by 15 px compared its outside edge with an inset button. Kept the content inset and full-width divider. |
| `detect --json URL --viewport 1280x720` | Initially exit 2 with weak type hierarchy and a stray word. Revised wrapping, copy and selected heading to 19 px. Final exit 0 with an empty array. |
| `inspect FILE`, `validate FILE`, `critique FILE` | Each returned Unknown command, exit 1. Inspection used shot and Chromium. Validation used both detector paths, measurement and interaction assertions. Critique used the skill rubric and two independent assessments. |

The initial browser-backed commands returned exit 1 when Chromium could not set a crashpad socket option in the command sandbox. The direct browser pipe also reset. The reruns used individually authorised commands with temporary browser homes and fresh profiles within the isolated ABEL environment. No sandbox configuration, hooks or dependencies changed. Both reviewers used five first-pass captures and source. I exercised the controls in Chromium separately. No live overlay, server, project-wide setup, persisted skill snapshot or score trend. The offline page restricts external scripts. Temporary profiles and captures stayed outside the worktree.

**Earlier Chromium results.** The pre-integration pass ran 70 interaction and state assertions and 972 layout combinations. All passed. These are scripted browser and DOM checks, including pointer and keyboard events. They do not establish native accessibility conformance.

- Twelve scenarios × three views × three panel settings × nine viewports. Settings were normal, sidebar hidden and Chat open. Narrow windows collapse the sidebar automatically, so some combinations coincide. Viewports were 1280×720, 1366×768, 1600×900, 1920×1080, 2560×1440, 1024×720, 960×640, 720×640 and 640×540. A separate 1024×576 pass at device scale 1.25 exercised the detached editor and completion line.
- Inspected representative renders and checked major container overflow, first-row height offset, title width, project and branch presence, identity clipping, visible button names and minimum 28 px height, sidebar label bounds and Map station bottoms. List titles wrap. The Map deliberately scrolls and shortens labels.
- Exercised drag feedback, cancellation, root and sibling moves, group disclosure, rejected drops, menu and keyboard moves, search, empty matches, filter persistence, status changes, group outcomes, direct and inherited recovery, cycle refusal, session events, capacity, idle reuse and explicit close, card cancellation and acceptance, plan switching, pause and resume, editor save, Jump, Map branches, scroll restoration, narrow Back and the clipboard success message. No clipboard readback.
- No physical pointer, touchscreen, screen reader, other browser, native compositor scaling, live IPC refresh, Git validation, backend persistence or real agent. The simulation covers representative destinations and two agent types. Native error, startup and missing-agent states, full hand-over policy and race behaviour need the O8 tests. Production suites were outside this design pass.

The final decisions are in the [review guide](README.md#approved-decisions-and-follow-up). O7 is open.
