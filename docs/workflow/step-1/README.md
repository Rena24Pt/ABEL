# Workflow 2.0 · Step 1 approved interface

**[Open the final interactive prototype](final.html)**. From a desktop browser use Ctrl+O and select `docs/workflow/step-1/final.html` in this worktree. Double-clicking the file also works. No server, install or network connection is needed. The design is approved. O7 remains open for review and merge.

I chose **List** for organising work, **Queue** for supervising parallel work and **Map** for following dependencies. They share one selection, one plan and one detail panel. I can check the project, folder and branch before acting. The compact Next control explains which ready objective comes first. The only place to change priority is the unfiltered List.

I approved the integrated List, Queue and Map design. I chose [Flow](final.html?view=Map) as the default Map because its columns give the plan a stable direction. [Explore](final.html?view=Explore) answers a smaller question about the selected objective. It puts prerequisites and parts above it, dependants and the parent below. It restores space for long labels and removes unrelated crossings. **E** switches between these two scales of inspection. Both use the same actions, data and selection. There is no separate Focus or Lanes workspace.

The [separate Map comparison](map-exploration/index.html) and its [evaluation](map-exploration/README.md) preserve the design history. The integrated file is the reference for current behaviour. Its URL parameters select only a synthetic starting example and view.

[Interaction specification](interactions.md) · [Critique, verification and independent review responses](review.md) · [O8 implementation plan](../../plans/2026-12-22-workflow-step-1.md) · [Workflow design](../00-design.md#order-and-what-comes-next)

Everything in the demonstration uses synthetic in-memory data. **Offline demo** at the top right switches examples or resets the current one. Both discard edits. Reloading returns to Workflow 2.0. Copy writes just the synthetic absolute path on request. The shell, readings and Chat provide layout context. Terminals and hand-overs are simulations. Nothing is launched, sent or saved.

## A five-minute review

| Try | Look for |
|---|---|
| Drag O9 above O7, then move O2 by its grip | Next becomes O9. O2 moves with O3 and O4. Drop O4 on O5 to see a refused move. Move O4 up with Alt+Up or Shift+F10. It still needs O3. |
| Collapse O2, select Review, then clear filters | O3 keeps its parent context. Search and filters hide grips and explain how to restore ordering. Use **Shortcuts** at any time. |
| Reset. Mark O3 done | O4 comes first. Inspect the other ready options. Open **Hand over O4** and cancel. O3 stays selected. Accepting a simulation requires a separate action. |
| Choose Cyber Lab and open Queue | Input for O9 and review of O3 come before the two ongoing decisions about starting and supervising work. Open O9’s terminal to simulate a reply. Use the list icon on a row to reveal it in manual order. |
| Try Three busy agents, then Working and idle agents | A ready objective remains ready. Compare the number of open sessions with available slots and the option to reuse an idle agent. |
| Select O8 in Workflow 2.0 | Compare reopening O6 with removing the need for it. In Cancelled group prerequisite try O4 and check which siblings the confirmation names. |
| Choose Reopened prerequisite | O7 waits. O3, O5 and O9 retain review, active and completed states with warnings. O4 waits for O3 and O1 in all views. Inspect O1 on the Map, press **E** and then Down, then return to List. |
| Choose Detached | Check the branch area in each view, reveal and copy the path, inspect the pencil editor and open the hand-over card. Compare a new worktree from the displayed commit with the eligible project-folder choice. |
| Try Empty, Small and No available work | Create an objective, inspect prerequisites and try the plan menu. Click **Nothing ready** to see why. |
| Compare 40 objectives with the 56-objective stress test | Add is disabled at the real limit. In the stress test filter the twelve ready items, use J to jump to O56, then inspect it with Chat open. |
| [Inspect a release at the limit](final.html?sample=limit&view=Map) and [stress Flow with 60 objectives](final.html?sample=large&view=Map) | Follow the O13 cancellation to O15. Inspect downstream impact. Fold a group, press **0** for the structure, then **C** or **Read O15** for detail. Jump to O40 or O60. Press **E** to follow direct links, Backspace to retrace and Escape to return. |
| [Branch and converge](final.html?sample=weave&view=Map) | From O5, use Left for a fork, Chain to isolate the connected work and the arrow beside Chain to trace one direction. Switch to Queue and back. |
| [Unbound session](final.html?sample=unbound&view=Queue) | Two sessions belong to this plan. A third is idle in the same project. Open Hand over for O7 and inspect reuse when global room is zero. |
| Working and idle agents | Enter 3,001 four-byte emoji in a new agent’s brief. Switch to reuse. The same draft now fits. Try a leading slash in a follow-up. |

## Assessment of today's Plan

I used the [current Plan screenshot](../../screenshots/plan.png), [app window](../../screenshots/agents.png), [app-mode design](../../app-mode-design.md), [December decisions](../../DECISIONS.md#2026-12-19--the-plan-tab-drawn-again) and the [security principles](../../PRINCIPLES.md). This is an inspection of the checkout, without opening a live ABEL session.

- The retained list buttons, selected-objective panel, plain checks, dependency links, compact switches and lines of light already work together. Keep the existing sidebar and one place for the selected plan's actions.
- `avatar/src/plan.rs::rows` sorts dependencies first. The core already reads by place. With the current sort a saved priority change could appear to disappear. List needs the person's order. Map can keep showing cause and effect.
- `plan_list.rs` gives one short description of execution or waiting. Its needs column uses direct edges, while the core also checks inherited needs. A pending leaf, a cancelled prerequisite and a busy agent call for different actions.
- `plan_head.rs` can hide the project at low widths. A project name alone cannot distinguish a checkout from a similarly named agent worktree. The existing desk data already describes the project folder and main checkout separately.
- `plan_panel.rs` explains ordinary waits. A cancelled prerequisite needs a decision. A link to its details alone leaves the recovery steps to memory.

## Earlier alternatives

The [original comparison](prototype.html) stays available separately with its original examples, toolbar and known defects. It is historical evidence. Use final.html for the current behaviour.

| Criterion | A · Outline | B · Readiness | C · Focus |
|---|---|---|---|
| Clarity | Position, agent, needs and readiness align by row | Immediately separates available work from problems | Strongest explanation of one item's context |
| Discoverability | Grips and menus are in the usual list | Ready work leads, ordering takes a mode change | Jump and Browse ready are explicit, strip needs exploration |
| Efficiency | Fastest for repeated moves | Fastest for choosing independent work | Fast for following links across distant objectives |
| Density | Ten compact rows fit a typical window | Group headings cost vertical space | Full descriptions take priority over simultaneous titles |
| Visual consistency | Closest to the current Plan | Uses familiar rows under new headings | Keeps the shell, changes the central layout most |
| Accessibility | Stable sequence and direct key equivalents | Group changes can move a focused row a long way | Keyboard jump avoids dragging, horizontal overflow needs cues |
| Scalability | Predictable hierarchy, more scrolling for sparse ready work | Useful when only a few of many are ready | Search scales better than a long horizontal strip |
| GTK4 feasibility | Extend existing List, Head and Panel | Additional grouped projection and focus restoration | Extra scroller, relation columns and adaptive focus management |
| Workflow alignment | Preference and eligibility coexist in one view | Separates choosing work from editing preference | Exposes dependencies well, priority is harder to survey |

I kept A’s stable order and added inline filters for quick triage. B earns a separate view by putting simultaneous requests, returned work and agent capacity together, with actions for each situation. That costs a view switch when changing priority. Every Queue row takes me to the exact place to make that change. C’s jump, inspection and relationship links survive without its horizontal strip or a separate mode.

## Native fit

The existing Objectives module is the right place for order, waits and readiness. One scoped operation hides sibling indexing, transactions and revision rules behind a small interface. The GTK list, panel and header consume the same result. Duplicating those rules in three views would make the advice disagree with hand-over checks. The browser's in-memory calculation is disposable.

The existing desk connection is the seam between the core and GTK. The current desk adapter already carries project and checkout identity. Reuse the native row buttons, menu, key controller, scrolled windows, header revealer, card and Cairo layout. Keep the GTK move calculation separate from permission and readiness decisions so pointer and keyboard input can be tested against identical destinations.

## Proposed reusable design context

For future design work I would record the following context if a shared design file is wanted. No project configuration is part of O7.

- ABEL is a local Linux desktop assistant. The Plan tab is for repeated decisions under changing conditions. Start with the current GTK page, its vocabulary and the project sidebar.
- Use the existing near-black surfaces, compact Adwaita Sans or Inter text, muted separators, current brain accent and amber requests for input. Keep selection, focus and a warning distinguishable without colour.
- Put the target and consequence next to the action. Preserve explicit confirmation, terminal ownership, keyboard parity and local-only boundaries. Recommendations never execute work.
- Check 1920×1080 and 1280×720 first, with both panels and a long title. Include narrower allocations, scaling, no work and saturated agents. Keep design experiments offline and disposable.

## Approved decisions and follow-up

I chose the integrated List, Queue and Map interface, with Flow as the default graph and Explore for focused navigation. At 1280×720 with Chat open, Map keeps Full Canvas on the toolbar. Try Explore at 73% to check the titles and status text. Fit plan still offers a compact structural overview.

I chose to deliver **Order and Next before Portable Plan Files**. The [implementation plan](../../plans/2026-12-22-workflow-step-1.md#1-confirm-the-delivery-boundary) records the implications. A separate roadmap update needs to reconcile the [published sequence](../00-design.md#order-of-building), the explanation of file exchange and the numbered references to those steps. The roadmap itself is unchanged here.

O8 has not started. Prompt capacity expansion and the Git approval persistence fix are separate work.
