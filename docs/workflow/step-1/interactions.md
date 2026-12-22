# Plan interactions and states

[Final offline demonstration](final.html) · [Review guide](README.md) · [Implementation plan](../../plans/2026-12-22-workflow-step-1.md)

## One plan, three views

In the approved design I start in List. The workspace tabs stay above a single row containing project, plan, folder, branch, progress when space permits, the three views and plan actions. In List and Queue the goal shares its line with instructions, open sessions, Next, Jump and expand. Map uses that space for navigation, tracing, Next and inspection. Only a completion adds a recommendation line. The selected objective opens alongside the work, or alone with Back in a narrow allocation. Expand uses that same inspection surface.

Switching views keeps the project, plan and objective key, even when a group has no Queue row. Restore horizontal and vertical offsets separately for each view. When the selection changes elsewhere, reveal it on return, opening its parent or section if necessary. Direct navigation to a filtered-out item clears conflicting filters. A change of plan resets the view and restores its own selection. Treat the key as scoped to the project and plan.

The pickers switch projects and named plans. The plan menu provides goal and instructions, rename, duplicate, pause or resume, complete, archive or restore, clear and delete as applicable. Create through the plan picker. Duplicating a plan copies objective definitions and order, resets each objective to pending and clears agent preferences and assignments. The source plan keeps its sessions. The objective menu keeps the existing state-specific actions, including editing Kind, Agent, parent, checks and needs. Removing an objective previews affected references. Editing a running brief leaves the agent’s copy untouched. Show the terminal to inspect ongoing work. Offer **Tell the agent** on returned work. Warn before releasing a live assignment. Taking back, blocking, cancelling or finishing it leaves its session open.

### Project identity

List, Queue, Map and the editors use the project folder even when it is below the Git root. Read the displayed project and its main checkout from the same desk snapshot. An agent’s worktree, recorded start branch or selected terminal must never replace them.

- Show a home-relative label with middle ellipsis. Press it to reveal a wrapping, selectable absolute path. Copy takes the full original value even while collapsed. Announce success or reveal and select the value for manual copy on failure. Paths and branch names are plain text. An unusually long branch needs a full accessible name and a way to reveal it with the path.
- Keep the folder visible for non-Git projects. Distinguish “No Git repository”, “Branch unavailable” and “Folder missing” from a known detached commit. Show “Checking project…” while identity is unresolved and avoid displaying a previous project's branch. Block actions whose target is unknown. Use the same detached commit from the displayed project in the header, editors, destination choices and hand-over warning. The existing card determines valid destinations.
- Pin an edit to project, plan, revision and stamp. A branch change refreshes the label. An edit never transfers to another plan. Keep unsaved text, explain a stale response and offer to review the current plan. A stale card needs fresh checks and a fresh yes. No silent retries.

## Read the work

| Signal | Question it answers | Example |
|---|---|---|
| Position | Which would I prefer first? | O9 can move above O7 |
| Needs | What must be done first? | O4 needs O3 and inherits O1 from O2 |
| Status and agent | What is happening? | Claude Code has O3 in progress and its work needs checking |
| Availability | What can start? | O7 and O9 can proceed independently |
| Next | Which ready leaf comes first? | O7 initially, O4 after finishing O3 |
| Capacity | Can I open another agent? | Three agents can be open even after one task finishes |

A pending leaf is ready when the plan is active, all direct and inherited needs are done and there is no known missing prerequisite work. The core supplies the answer. Reopened means pending again and subject to the same checks. The demo shows the history cue explicitly. In GTK use it only if known, otherwise show Pending. An explicit block carries the owner's note. A pending objective that waits for work keeps its pending status. An agent requesting review never marks its own work done.

Parents have no hand-over action. If all parts are cancelled the parent is cancelled. If all parts are done or cancelled and at least one is done, the parent is done. Otherwise follow the current derived group status. Progress counts leaves excluding cancelled ones. Paused plans offer Resume, completed plans offer Resume and archived plans offer Restore. Allow finishing existing work according to the current paused-plan rules. No inactive plan suggests a start.

### Order by mouse or keyboard

1. Drag the six-dot grip in List. A click on the title selects instead. Show the key and before/after destination under the pointer. The upper half inserts before, the lower half after. After a group means below its final part. Scroll at the visible edges. While dragging a root, its target is another root and its entire block. The top half of the parent means before. The lower half or any visible part means after the last visible part.
2. Keep siblings together. Move a parent with all its parts. A part can move only among its siblings. A different parent gives a dashed error outline and an explanation. Changing parent remains an edit. Dropping outside, Escape or losing the gesture leaves the order untouched.
3. Alt+Up or Alt+Down moves one sibling in the order view. The ellipsis, right-click, Menu or Shift+F10 offers Move up, Move down and Move to end. At an endpoint announce “O3 is already first within O2.” In Queue and Map use **Reveal in List** first. Alt+Up or Down explains the restriction and stays in the current view. Never imply dragging between groups can change readiness.
4. All routes resolve to the sibling that should follow the moved item, or the end. For a move down this is the item **after** the next sibling. Suppress no-ops. Keep selection on the moved key. Announce position, unchanged dependencies and any new first choice. If the destination changed during the gesture, clear the marker and ask for a new move.
5. Native behaviour waits for the scoped result, with a pending indication and no duplicate submission. On rejection restore the last accepted order and focus, refresh the plan if stale and explain how to retry. An objective may stand above its prerequisite. Map still draws the prerequisite first.

### Find work and supervise it

- **List** has All, Ready, Review, Active and Attention. Counts describe the plan. Active includes returned and input-waiting assignments. Attention includes explicit blocks, cancelled prerequisites, input requests and affected work. Filters may overlap. Search matches objective number or title within a filter. Parents stay visible to locate matching children. Collapse states return when the filter clears. A reduced list has neither grips nor menu moves. Use **Clear filters to reorder**.
- **Queue** puts each leaf in exactly one nonempty, collapsible section. Keep manual order within each section. Show the parent and effective needs on each row. Each row supports inspection, contextual actions and a direct route to full List order. This lets me compare work across agents while leaving the reasons for waiting in view.
- **Map** opens in Flow with a readable neighbourhood and a route to the whole plan. The inspector, contextual actions and state changes are shared with List and Queue. See [Dependency navigation](#dependency-navigation).

| Queue section in priority order | Contents and next action |
|---|---|
| Needs your attention | A request for input or active or completed work with a reopened prerequisite. Inspect the terminal or impact. Keep the actual status visible. |
| Ready for review | An agent has returned work. Inspect it, follow up or mark it done. Affected returned work stays here with a warning. |
| Ready to start | Eligible leaves, even at capacity. Inspect the hand-over card or take one personally. |
| In progress | Other assigned work, including my own. |
| Blocked | Explicit block or cancelled need. Read the note or resolve the dependency. |
| Waiting | Ordinary unfinished needs or an inactive plan. Follow links to prerequisites. |
| Finished and cancelled | Settled leaves without outstanding warnings. Reopen deliberately. |

A filtered status change selects a remaining match or returns focus to search. With Queue detail visible, an action that regroups work keeps the reading position and focuses its inspection heading. For native asynchronous changes, anchor the top visible key and offset, keep the focused item available until focus moves and announce its new section. Never transfer an action to a replacement row. The demo has no live refresh.

### Decide what to do next

Next explains the first ready leaf in manual plan order and lists independent alternatives. It is advisory, even when a session is idle. After my own accepted Mark done, the completion line replaces the small link and names the new choice, other available work and **Hand over** when possible. Keep the just-completed work selected in the full plan. Recompute the choices as readiness changes. Dismiss, hand over or change plan to clear the line. An agent event never creates that line. With nothing ready, explain the reason. Start an empty active plan with Add objective.

**Open** counts agent sessions across projects. A plain shell does not count. Queue shows working, idle, waiting for input and awaiting review in this plan separately from free slots across all projects. The sample has three slots. A returned result still has an assignment until I decide what to do. After acceptance its session can be idle and still occupy a slot. With all slots occupied, a compatible idle session bound to this plan or unbound in this project may take another assignment. The capacity strip names the ready selection, falling back to Next. A reusable count is specific to that leaf. An unbound agent contributes to the global count and only joins the plan count on an accepted claim. Exclude another plan’s sessions, ended sessions, shells, unknown or incompatible kinds, occupied agents and agents still assigned to review. A project can have multiple open terminals and no free launch slot. Otherwise manual work remains possible. Inspect sessions across plans. Only a separate, confirmed close ends a simulated idle session. In GTK retain the existing terminal controls and worktree protections.

**Hand over** opens an editable card only. A second explicit action accepts the displayed brief and destination. Never enqueue a future start. The simulation restricts new sessions by room, folder occupancy and selected agent. Detached HEAD still permits an eligible project-folder launch. It affects that checkout directly. A separate new worktree may start at the shown commit. Explain the missing branch for a later merge. Overlapping occupied agent folders are unavailable. Starting beside an existing worktree still requires its checked-out branch. A protected worktree reopen still checks its recorded branch. Those last two terminal flows are outside the mock card. Keep the real card’s complete checks, prompts, permitted kinds, branch choices, warnings and validation on acceptance. Never infer eligibility solely from the counters.

### Briefs and follow-ups

Apply `compose.cleaned` before measuring. Convert CRLF and CR to LF, expand each tab to four spaces, remove other C0 controls, C1 controls, DEL and lone surrogates, trim whitespace at both ends, then skip whitespace and Unicode format characters at the start. Preserve internal line breaks and combining sequences. Count Unicode code points, including separate combining marks. Never slice by UTF-16 units. Reject empty results and leading `!`, `/`, `#` or `-` after cleaning. The draft stays editable in its original form.

Every destination, including **Tell**, accepts up to 8,000 cleaned characters. Both new-agent destinations also require at most 12,000 UTF-8 bytes. Existing sessions have only the character cap. Update counts, explanation, error and accessible invalid state on input and destination changes. Report the excess and a remedy. Recheck on acceptance. Failure leaves the draft and destination in place. Keep limits together so a separately approved transport change can replace them later. No increase is part of O8.

### Resolve a cancelled prerequisite

O8 says “O6 was cancelled. O8 still needs it.” Offer both routes next to the explanation.

- **Open O6 again** makes O6 pending. O8 waits until O6 is done. Recheck O6's own prerequisites. If the cancelled item is a group, link to its cancelled parts to reopen an individual leaf.
- **Remove need for O6** previews exactly which edge will be removed. Confirm once, keep O6 cancelled and recompute all remaining waits. For an inherited edge name the parent and affected parts first. If a need is direct and inherited, remove the direct link first. The inherited need remains visible for its own decision. Confirm an edit that drops a cancelled need too. A rejected edit leaves every edge intact.

Show multiple cancelled prerequisites separately. For an indirect wait, link through the intermediate objective. Reopening a prerequisite never rolls back a completed dependant or interrupts a running agent. Future undone merges require their own explanations and recovery, as specified in the workflow design.

## Dependency navigation

**Flow.** Arrows lead left to right from prerequisite to dependant. Dotted lines terminate in a diamond at a group. Long red dashes identify a blocked route. A highlight follows the selected branch. A warning preserves Review, Working or Done and names a prerequisite to check. The inspector exposes full titles, explicit reasons, cancelled edges and unresolved blockers further upstream. Part links explain group completion. A single cancelled part does not block a group whose remaining work is complete.

Flow ranks by dependency depth and breaks ties with manual order and adjacent positions. A redundant direct link can be suppressed visually if another drawn route reaches the same objective. The inspector and Explore keep every effective relationship, including inherited ones. Chain restricts the diagram to the selection and its transitive connections. The adjacent menu highlights all upstream or downstream work. **Ready** highlights independent choices. **Blocks** highlights hard stops and individual check warnings. Propagate blocked routes from explicit blocks and cancelled prerequisites through unfinished dependencies. A check warning alone stays on the affected leaf. Never use it to start a blocked route. Skip cancelled parts when calculating progress for a group with remaining work.

In the reopened example O3 remains in Review with Check O1. O4 waits on O3 and its inherited O1 in List, Queue and Map. O3’s warning cannot turn O4 into “Blocked via O3”. Keep O5 working and O9 done with their own warnings. O6’s cancellation still prevents O8 from starting. Clear returns to the ordinary Flow graph. The drawing makes no duration or critical-path claim.

**Explore.** E or Explore puts the selection between its immediate incoming and outgoing links. A click or arrow follows a neighbour. Incoming and Outgoing show counts and reach even offscreen neighbours. A fork opens a searchable choice. Large allocations include a manual-order index with one Tab stop and Up/Down movement. The neighbourhood uses the actual child endpoints even if their groups were folded in Flow. Backspace or the back arrow retraces selected objectives. E, Flow or Escape returns to the horizontal graph. If the selection changed, reveal it at the saved scale. History resets on changing plan or resetting layout. An impact preview shows direct and indirect connections, including possible consequences of reopening. Only explicit lifecycle actions change work.

**Camera.** Drag empty space to pan, use the wheel around the pointer or + and − about the centre. Shift+arrows pan. Fit frames the current scope. Fit plan or 0 opens all of Flow and expands groups. Flow keeps the compact ID and symbol overview below 78%. Explore uses the space available on its wider cards. Keep the two-line title and status while a standard card has at least 155 × 70 rendered pixels, including at 73%. Switch to the compact overview below that space budget. Measure with the actual Pango font and scale in GTK. Click a card or use C / Read O… to restore readable detail. 1 restores 100% on the selection. At 132% and above cards also show prerequisite information. Initial large graphs start at 98% or more, with a draggable minimap when content exceeds the canvas. M toggles it. F expands the workspace. R resets layout while retaining selection. Camera changes never edit order or relationships.

**Keys and focus.** Arrows follow links horizontally in Flow and vertically in Explore. The other axis moves along the current column or row. Home and End follow plan order. On a node G toggles its group in Flow, T isolates the chain, Enter inspects and Shift+F10 opens actions. I toggles details. J or / jumps. Esc closes an overlay first. A group can also be toggled from Groups or its inspector. Folding a selected child selects its parent. If contracting a group would introduce a cycle in the drawing, retain a valid expanded graph. The full relation list stays available without colour, pointer precision or graph traversal.

## Access and layout

- Use the existing Adwaita Sans / Inter family, near-black surfaces, 13–14 px rows, 19 px detail heading, muted secondary text and the local brain accent. Use amber for a request for attention. Pair each state with a shape and words. Maintain a distinct focus outline, a selected background and at least 28 px high targets. Avoid animation-dependent cues. Honor reduced motion.
- The plan name is the main heading. Workspace navigation, named regions, list items, pressed controls and expanded states expose structure. Tab reaches the selected row and its actions. Both j and J open Jump outside editing controls, with Ctrl, Meta and Alt reserved. / focuses List search. Left and Right fold and unfold groups. Up/Down, Home/End and Page Up/Down navigate without changing order. Enter moves to the panel action or opens detail on a small allocation. A second activation is required. Escape dismisses the active menu, card or drag. Keep editing and terminal shortcuts local. List provides a complete non-graphical path. Map arrows follow edges horizontally and nearby rows vertically. When paths branch, a keyboard-searchable chooser lists every valid destination. Restore focus by key after redraw. Announce errors and changes without stealing focus.
- Base the layout on space left after the sidebar and optional Chat. At 665 px of List width, move needs into inspection. At 585 px stack status and agent below wrapping titles and keep Queue actions in the panel and menu. Keep the accessible name complete. Below 760 px of Plan width show one surface with Back. At short heights keep actions reachable while reading long text. Chat and projects can overlay the workspace at 980 px window width or less.
- At 1280×720 with the sidebar and Chat open, fit every Map control on one row including Full Canvas. Use the allocated toolbar width. Reduce gaps and padding before wrapping. Hide optional text beside Details and Groups icons while preserving accessible names, tooltips, shortcuts and at least 28 px targets. Allow wrapping in smaller allocations. Reserve the inspector’s upper-right corner for Close even when the status wraps.
- The Map inspector defaults beside Flow at a workspace width of 1,170 px. It overlays the right edge below 790 px when requested. Use the close button, I or Escape to reclaim the canvas. Explore makes room for the objective index above 930 px if there is enough space beside inspection. The legend yields below 840 px of canvas width. Shortcuts retains the key to line types. Keep an accessible List fallback in native GTK when the allocation cannot accommodate the graph.
