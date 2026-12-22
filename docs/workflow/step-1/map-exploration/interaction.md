# Map interaction and implementation notes

[Open comparison](index.html) · [Design choices](README.md) · [Validation](verification.md)

## Reading the diagram

I use a node’s position for dependency progression and its words for execution. The number identifies the objective. Readiness is computed from an active plan, pending leaf, completed direct and inherited needs, and absence of known missing work under the [workflow rules](../../00-design.md#order-and-what-comes-next). Missing merge information belongs to a later delivery. The demo has no merge data.

**Next** means the first ready leaf in manual plan order. Ready marks work that can begin from a dependency standpoint. A new agent also needs capacity and a valid destination. An open session can be idle. Agent activity, assignment, a request for input and returned work have separate meanings. No recommendation launches work.

| Signal | Meaning |
|---|---|
| Solid arrow | Prerequisite toward dependant. Left to right in A and B, top to bottom in C. |
| Teal route and outlined node | Selection and connected paths. A separate white outline marks keyboard focus. |
| Purple dots ending in a diamond | Part contributing to group completion. A child also names its parent. |
| Red long dashes | Blocked route. Read the status and inspect effective needs to identify the cause. |
| Play, running mark, underlined check | Ready, active, review awaiting a decision. A check on completed work is subdued. |
| Amber exclamation, minus, broken link, slash | Needs input, explicit block, cancelled dependency, cancelled objective. |
| Warning triangle and Check | A running, returned or completed objective has an unmet prerequisite. Its status remains intact. |
| Group count | Done parts over non-cancelled parts. All cancelled yields Cancelled. Groups have no assignment. |

Start and Goal in Flow and vertically expanded Explore are orientation points. In Lanes, entry and outcome nodes serve that purpose. A link to Goal has no execution semantics. There is no duration model or critical-path calculation. A crossing without an arrowhead is never a junction.

The full graph retains explicit, inherited and membership relations. The drawing omits dependency edges already implied by another path. Lanes also suppresses redundant membership tracks. The lane, child label and inspector retain that information. Nearby shows direct links even when another route implies them. The inspector prioritises unfinished prerequisites, reports upstream causes and provides reverse links. **If reopened** previews direct and possible downstream effects. It leaves the plan untouched. Reopening a prerequisite is a separate status action. An indirect dependant may be unaffected if its immediate prerequisite stays complete.

## Navigation

| Input | Result |
|---|---|
| Click a node | Select it and trace connections. Explore moves the centre to the neighbour. Hover exposes full text. Enter opens inspection. |
| Jump, J or / | Search the plan by key or title. Enter selects the first visible result. A jump reveals a folded part. |
| Drag empty canvas | Pan. A middle-button drag also works over a node. Shift+arrows pan with canvas focus. |
| Wheel, + or − | Zoom around the pointer or, from the keyboard, the viewport centre. Ctrl+wheel stays with the browser. The percentage or 1 restores actual size. |
| Fit | Frame the current diagram and retain its scope. |
| Fit plan or 0 | Expand the entire graph and frame it, including previously folded parts. |
| Crosshair or C | Centre the selection at readable size. |
| M | Toggle the minimap. It appears automatically for overflow unless manually overridden. Click or drag its viewport to navigate. |
| R | Restore the layout, remove tracing and expand groups. Keep the plan and selection. |
| Arrow keys on a node | Follow incoming and outgoing links horizontally in Flow and Lanes or vertically in Explore. The other axis visits neighbours on the same level. Choose from a searchable list at a fork. Home and End use plan order. |
| Backspace | Retrace selected objectives. Explore also provides a Back button. |
| Groups or G | Fold or expand the selected group or a part’s parent. The group represents folded children. The group picker works from anywhere. |
| Chain or T | Isolate the complete upstream and downstream neighbourhood. The adjacent menu offers one direction and impact preview. Ready and Blocks highlight across the plan. |
| I, F, Escape | Toggle details, toggle full canvas, or leave the active dialog, trace, full canvas or details in that order. |
| Right-click or Shift+F10 | Inspect, trace, preview downstream impact or use applicable simulated objective actions. |
| Tab | Reach the inspector, comparison, view controls and actions. Horizontal keys change designs only on the comparison buttons. |

The canvas deliberately has no draggable nodes or connection handles. Panning, tracing, changing layout and isolating a lane cannot edit needs, status or priority. Use **Reveal in List** for manual ordering and structural changes. A cancelled need offers reopening or a route to the existing confirmation in List. Changing group visibility leaves readiness and progress unchanged. If a fold would introduce a cycle in the simplified view, the prototype expands the groups. Native handling should explain that case and refuse only the conflicting fold.

Views keep the same objective and plan. Camera state belongs to the layout. Switching back restores the camera when the displayed graph is unchanged. Changing visibility or following a link in Nearby can reframe it. Ordinary List and Queue actions use their existing interactions. These controls live only in the local copy. The previous deliverables remain independent.

## Accessibility and allocation

Use a roving focus target on the selected node, complete accessible names, labelled buttons, pressed or expanded state, a status region and an explicit action menu. Selection, keyboard focus and status are separate. A non-graphical path through Jump, List, Queue and the inspector reaches the same work. Use short labels on the canvas, then show the complete title and description through inspection. Preserve keyboard focus by scoped key during native refresh. Never redirect a key to another objective after a preview is dismissed.

Above about 1170 logical pixels of remaining Plan width, A and B open with inspection alongside. C prioritises the plan index when space permits. With narrower allocations, details are optional and can overlay the canvas. The sidebar and Chat can overlay at 980 window pixels or less. Full canvas reclaims both panels. Toolbars wrap and the persistent legend yields to Shortcuts when necessary.

The opening camera favours readable scale on a large graph. At very small scales the node reduces to a number and state sign. Below 94% the title and key receive proportionally more space. Normal scale includes state and agent. At 132% Flow and the expanded vertical graph add prerequisite text. Lanes keeps a short row. Nearby gives the centre extra context. Long labels can be ellipsised. Tiny overview targets require zoom or the standard-size Jump and inspection controls. The diagram does not require continuous animation. Reduced motion removes node transitions.

## Native feasibility

I would keep the existing seam between [layout](../../../../avatar/src/lines.rs) and [drawing and input](../../../../avatar/src/lines_view.rs). The former computes a scene from immutable plan data and display choices. The latter owns the camera, focus and GTK events. The layout module earns its depth by returning measured bounds, directional paths, membership, visible neighbours and hit regions together. A visual and a keyboard caller should never have to reconstruct the graph independently.

- **Core.** Keep [objectives.py](../../../../core/src/abel_core/objectives.py) authoritative for order, waits and derived groups. Reuse scoped snapshots, terminal state and current card checks. No extra storage, permission, polling, model, contract or worktree access is implied by these visualisations.
- **Plan.** Reuse [plan_view.rs](../../../../avatar/src/plan_view.rs), [plan.rs](../../../../avatar/src/plan.rs), the header, picker, panel and hand-over card. Store selection by project, plan and objective key. Release mutable borrows before callbacks that can re-enter GTK. A status refresh updates marks and labels without replacing the graph if topology and measured sizes are unchanged.
- **Flow.** Start with `needs_of` and `lay_out`. Retain the full typed edges before reduction so membership stays distinct. Use longest prerequisite depth, stable plan-order tie breaks, bounded neighbour-order passes and measured row slots. Balance only where dependencies permit. Allocate separate gutter channels for overlapping vertical runs. Long routes use row gaps. Round corners and reserve arrowhead and label clearance.
- **Lanes.** Group by the existing parent key. Pack each column into the band height needed by its busiest column. Keep one completion node at the end of the group. Recompute band heights on folding. Anchor scrolling to a visible key and preserve any unrelated band that can stay put. Sparse plans have a larger scroll extent.
- **Explore.** Keep forward and reverse adjacency on the full graph. Project one hop around a stable centre, retaining part and dependency types. The complete graph and transitive closure stay available for impact preview. Keep a short, plan-scoped back stack and drop missing keys after refresh. Rotate traversal with the diagram. A native index can reuse retained plan rows.
- **Rendering.** Continue with GTK4 DrawingArea, Cairo and Pango. Measure shaped text with the current font and scale. Cache layouts by text, style, available width and scale. Cache stationary tracks separately from selection and existing train activity. Cull offscreen nodes. Limit redraws to gestures, changes and visible work, and keep the existing reduced-motion and inactive-window pacing.
- **Input.** Convert screen coordinates to scene coordinates using the inverse camera transform. For a zoom at pointer p, keep the old world point under p by setting the new translation to p minus that point times the new scale. Use measured bounds for hits and focus. At 40 objectives a linear bounds scan is adequate to try first. Provide GTK-accessible nodes or a synchronised accessible list because Cairo pixels do not expose semantic controls.
- **Tests.** Exercise the layout interface with directed acyclic fixtures, duplicate effective needs, transitive edges, multiple entry points, cancelled parents, diamonds, very long titles, missing keys and invalid cycles. Check deterministic placements, no node intersections, endpoint direction, focus restoration, coordinate round trips and non-mutating navigation. Verify real GTK signal handling on the approved isolated display, Pango at display scales, assistive technology and redraw cost before delivery.

**Possible O8 subset, subject to approval.** One chosen projection, readable nodes, distinct directional links, shared inspection and return navigation, readiness, blockers, Next, zoom, fit, centring, keyboard equivalents and group visibility. Retain native checks for status changes and hand-overs. This study authorises no implementation.

**Later options.** Lane isolation, a global minimap, retained per-plan cameras, local history and more sophisticated obstacle routing can be agreed separately. A layered layout library could improve crossing minimisation and routing for much larger graphs. At today’s limit I would benchmark the existing Rust implementation first. Free positioning, dependency editing, persistent coordinates and automated scheduling need separate design decisions. No dependency or web runtime is proposed.
