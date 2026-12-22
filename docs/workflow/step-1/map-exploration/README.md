# O7 · Map exploration

[Open the offline comparison](index.html) · [Interaction and native design](interaction.md) · [Critique and verification](verification.md)

I want to know what can move forward, who needs me and what a change might affect. These three layouts answer those questions from the same plan. **My recommendation for review is A · Flow as the default, with C · Explore available for following one chain.** B · Lanes is the strongest candidate if named workstreams are the main way I supervise a release.

This is a disposable design study. The decision remains open. There is no change to the [hybrid prototype](../final.html), [original alternatives](../prototype.html), O8 scope or production application.

## Preview

Open `docs/workflow/step-1/map-exploration/index.html` directly with Ctrl+O in a desktop browser. The file contains the shell, diagrams, interactions and synthetic examples. It needs no server, dependency installation or network connection.

- Switch **A Flow / B Lanes / C Explore** at the bottom left. Selection and sample data travel with you. Links can end in `?variant=A`, `?variant=B&sample=teams` or `?variant=C&sample=large`.
- **Demo** in the top bar changes examples or resets the current one. This discards in-memory edits. **Reset layout** on the canvas changes only the presentation.
- List and Queue in this file are local copies of the previous design for return navigation. The comparison buttons bring you back to Map. This study makes no proposal to change those views.
- A session, return of work, approval card or plan action here is a simulation. Copy writes a synthetic path only on request. No agent, repository, database or service is connected.

## Compare the same decisions

| Question | Try it |
|---|---|
| What can start in parallel? | Open Workflow 2.0 in A. **Ready** highlights O5 and O7. **Next** picks O5 because of manual order. O3 awaits review and O4 is working. Their parent O2 has no agent. |
| Why does deployment wait? | Select O10 and open Details. O8 needs cancelled O6. Follow the links or open **Chain**. Try **Blocks** and inspect the other outstanding prerequisites. |
| Which lane needs help? | In B choose **Parallel workstreams**. Compare three groups. Isolate Desktop, then restore all. Collapse Storage. View the cancelled implementation in Documentation and the remaining non-cancelled count. |
| Who needs me? | Choose Cyber Lab. Follow amber O9 to the terminal simulation. Compare it with the review on O3 and active work on O4. The Ready set survives exhausted session capacity. |
| What if a prerequisite changes? | In A, inspect completed O1 and choose **If reopened**. Dismiss the preview. Use **Open again** separately, or load **Reopened prerequisite**. O3, O5 and O9 keep their existing results or assignments and gain warnings. |
| Can I read one relationship without the rest? | In C, select O2. Compare the incoming prerequisite with its two parts. Follow a neighbour, go back, then compare Nearby, Overview and Chain. |
| How does it scale? | Compare Linear release and Branch and converge. In the 40-objective plan and 60-objective stress test, try **Fit plan**, jump to O15, then **C** to centre it. Switch designs. Try Chat, hide the sidebar, expand the canvas and inspect a long title in Detached. |

Other examples cover an inherited cancelled prerequisite, no available work, an empty plan and one objective. The 60-objective example deliberately exceeds the unchanged production maximum of 40. The synthetic Workflow 2.0 plan uses different branches of work from the prior prototype so that all three maps have forks and joins to explore.

## Assessment of the current Map

The existing GTK design gives each chain a line and objectives a station. It already has camera maths, a working-agent train, previews and keyboard navigation. The [December decisions](../../../DECISIONS.md) allow labels to move above or below a station or fall back to a number when crowded. The reservation of amber for intervention, single inspector, project identity and explicit hand-over are worth keeping.

In the earlier O7 HTML, text beside a small circle competes with the line underneath it. A reader must infer direction. A group can look like another downstream task. On the stress plan, following a distant blocker involves scrolling past unrelated text. Two zoom settings give little control over which point remains in view. The native implementation has more navigation functionality than this earlier HTML. The experiment addresses readability and meaning in both contexts.

I used three established ideas as starting points. [Blender’s node editor](https://docs.blender.org/manual/en/5.4/interface/controls/nodes/node_editors.html), [Blueprint navigation](https://dev.epicgames.com/documentation/en-us/unreal-engine/blueprint-editor-cheat-sheet-in-unreal-engine) and [n8n’s canvas shortcuts](https://docs.n8n.io/keyboard-shortcuts/) informed selection, framing and zoom. [GitKraken’s branch isolation](https://help.gitkraken.com/gitkraken-desktop/hiding-and-soloing/) suggested a reversible way to isolate a workstream. [Obsidian’s local graph](https://obsidian.md/help/plugins/graph) suggested changing the amount of visible context around the selected item. The layouts, artwork, routing and state rules here are specific to ABEL.

## Three different ways to read a plan

### A · Flow

Start on the left. Follow arrows toward the goal. The layout distributes independent objectives across columns with spare room while keeping every prerequisite before its dependant. Station bounds include the title and status. Rounded routes run through the gaps. A selected objective exposes its upstream and downstream paths. The diagram stays put as I compare siblings.

This is the best overview of a fork that joins again. It shows multiple agents and the cancelled path to O10 simultaneously. Long chains still need panning. A vertical sequence of nodes does not imply a manual priority or duration.

### B · Lanes

Start with the names down the left. A group owns a horizontal band with its parts and completion point. Other work occupies supporting bands for milestones, plan objectives or outcomes. The headings outside named groups are derived for display. Nested work keeps its actual parent. **Isolate lane** includes direct connections across its edges. Folding hides the parts and retains the summary.

The 15-objective parallel release is its strongest case. A plan with few groups gains less. Tall lanes, wide empty spaces and long connectors cost more than in Flow. On large plans I would reserve this treatment for deliberate workstream inspection.

### C · Explore

Start with the selected objective. Read downward from immediate prerequisites and parts, through the selected objective, into dependants and its parent. A compact index provides plan order on wider screens. The middle node explains current constraints or group progress. Choose a neighbour to make it the new centre. Back retraces the visit. Overview shows all levels vertically.

This has the lowest reading burden for a single question. Nearby omits unrelated objectives by design. A local view can hide another urgent branch, so Ready, Blocks and Fit plan remain reachable. A very wide fan still calls for zoom or Jump.

## Comparison

| Criterion | A · Flow | B · Lanes | C · Explore |
|---|---|---|---|
| Whole-plan clarity | Best for paths and joins | Strong for grouped work | Requires Overview |
| Discoverability | Familiar left-to-right arrows | Explicit lane actions | Visible index and backtracking |
| Efficiency | Compare several routes in place | Isolate a team or phase quickly | Fastest for following one link |
| Density | Balanced columns | Tallest with many groups | Fewest visible nodes in Nearby |
| Visual consistency | Closest to existing line map | Adds band headings | Adds plan index and central summary |
| Keyboard access | Horizontal traversal and fork selection | Same plus focusable lane controls | Vertical traversal, chooser and Back |
| Scale | More crossings at high density | Most sensitive to group count | Local view scales with degree |
| Native feasibility | Best reuse of existing graph layout | Extra packing and isolation state | Extra history and direction handling |
| Workflow fit | Best general planning companion | Strongest for parallel workstreams | Best blocker diagnosis |

## Decisions still open

1. Which should lead when Map opens, Flow, Lanes or Explore?
2. If Flow leads, should inspection stay in its side panel, or also offer Explore’s reversible local view?
3. Is lane isolation valuable enough to justify a separate layout, or should group folding and chain tracing cover the first delivery?

The A/B/C switch is for this comparison only. I would take one direction into the next design revision after review. O7 remains open.
