# Map critique and validation record

[Compare the maps](index.html) · [Design assessment](README.md) · [Interaction specification](interaction.md)

I used Prototype for the shared comparison route and reversible test scenarios, Codebase Design for the seam between pure layout and GTK interaction, and Impeccable’s Operate, craft, critique, audit and polish guidance. The design context came from the O7 brief, current Plan source, existing mockups and [workflow design](../../00-design.md). The optional local history file was absent.

## Independent critique

Two independent read-only assessments used the first hybrid-shell Map build and six browser captures, one of each direction at 1280×720 and 1920×1080. The visual reviewer assessed the designs without detector results. The technical reviewer inspected the markup, logic, source detector and captures. I tested the interactions separately in isolated Chromium. These scores describe the first pass. The final refinements have not received a second independent score.

| Nielsen heuristic, 0 to 4 | A Flow | B Lanes | C Explore |
|---|---:|---:|---:|
| Visibility of status | 3 | 2 | 3 |
| Match to real work | 3 | 2 | 3 |
| Control | 3 | 3 | 3 |
| Consistency | 3 | 3 | 3 |
| Error prevention | 3 | 3 | 3 |
| Recognition | 2 | 2 | 4 |
| Efficiency | 3 | 3 | 4 |
| Aesthetics | 3 | 2 | 3 |
| Recovery | 3 | 3 | 3 |
| Help | 3 | 2 | 3 |
| **Total** | **29/40** | **25/40** | **32/40** |

Explore led for tracing an individual problem. Flow was strongest for simultaneous dependencies. Lanes asked the reader to remember where each workstream belonged. The sidebar, existing work marks and one shared inspector made all three recognisable as ABEL. Each has more than four toolbar choices. Grouping by scope, trace and camera helps. For a keyboard user, the crucial test is selecting the intended branch without disturbing the current objective. For a release supervisor, it is seeing why deployment still waits after one route clears. At large scale a reader needs a full title without tracing lines through text.

| Priority | Observed issue | Final treatment |
|---|---|---|
| P1 | The initial 78% minimum cropped O3 and O10 and hid a lane on small windows. | Balance Flow columns and fit the default graph. The 1280×720 opening scales are approximately 91%, 67% and 81% for A, B and C. Larger graphs preserve readable context with a minimap when needed. |
| P1 | The blocked route could coincide with a selected vertical track. | Allocate separate bends to overlapping runs, stagger long-edge ports and keep arrowheads clear of node interiors. Crossings remain possible. |
| P1 | The absolutely positioned lane backing had zero width. | Give the plane measured dimensions. Use subtle band boundaries, group counts, direct isolation and fold actions. Remove distant synthetic endpoint tracks in B. |
| P1 | Dismissing another node’s impact preview changed the internal selection. | Compute the preview from its own key. Only the explicit highlight action changes selection. Rechecked through right-click and Escape. |
| P2 | Enter on a lane heading could operate on the selected node. | Restrict canvas activation to nodes and the canvas. Check the focused lane’s own Enter action. |
| P2 | Explore counted group members as ordinary prerequisites and missed a direct inherited link. | Keep direct group needs in the graph and label membership separately. Local exploration shows all direct connections. |
| P2 | Nearby and Overview were far apart. Fit cleared the scope. | Place the controls together. Fit frames the current scope. Fit plan expands everything. Centre lone neighbours above and below the pivot. |
| P2 | The blocked count was ambiguous and selection had no legend. | Use Blocks as a highlighting action. Label selection, dependency, part and blocked routes where room permits. Provide text in Shortcuts. |
| P2 | Plan switching could return to a stale objective or lost edits. | Save the plan’s scoped selection and in-memory data on every Map render. Check plan round trips. |
| P2 | Manual inspection found crowding in the long index and minimap overlap. | Prevent row shrink, choose a low-overlap corner when the minimap opens and keep it stable during panning. It can still cover content. M hides it. |

An earlier route check caught goal-bound paths intersecting an objective. Reserving extra space at the final bend fixed those fixtures. The last pass also reduced redundant membership tracks in Lanes. The independent assessments found meaningful issues despite an empty source detector report.

## Impeccable engine

The launcher was `/var/lib/abel-agent/.agents/skills/impeccable/scripts/impeccable`. `engine-probe` reported `impeccable-engine 0.1.51`. I retained the session’s existing context result. It found no shared product or visual brief and requested manual detection. No skill, hook or repository configuration was written.

The target was `docs/workflow/step-1/map-exploration/index.html`. The slug command returned `docs-workflow-step-1-map-exploration-index-html`. No project critique ignore file, persistent snapshot, trend, overlay injection or live server was used. The offline source and independent browser captures were the inspection surface. All screenshots and browser profiles were temporary and outside the worktree.

| Native operation | Final result |
|---|---|
| `detect --json --changed` and explicit `detect --json FILE` | Exit 0, empty arrays. The explicit path includes the untracked study. |
| `shot URL --viewport 1280x720 --out TEMP` | Three successful captures, one per local URL with `?variant=A`, B and C. |
| `measure align URL --viewport 1280x720 --json` | Exit 0 for each. 51, 51 and 68 pairs compared, zero findings. |
| `detect --json URL --viewport 1280x720` | Exit 0 and no findings for all three rendered pages. |
| `inspect FILE`, `validate FILE`, `critique FILE` | Each returned Unknown command, exit 1. I used the working screenshot, measurement and detector commands, Chromium inspection and the two-person critique method instead. |

Initially the Chromium pipe reset with ECONNRESET and native shot reported a denied crashpad socket option. Browser-dependent checks then ran under individual command approvals with fresh temporary profiles, preserving the existing ABEL isolation and configuration. No dependencies were installed. The detector results cover the initial visible state of each design at one size. They are not an accessibility or graph-correctness certificate.

## Final Chromium evidence

- **112 interaction and state assertions passed.** Chromium input events exercised pointer-centred wheel zoom and reversal, panning, minimap drag, zoom buttons, Fit and Fit plan, centring, layout reset, keyboard search, branch choice, chain and block highlighting, group folding, lane isolation, full canvas, inspection, context menu dismissal, status changes, hand-over preview, plan selection and List/Queue return. Some setup, inspection and state checks used page JavaScript. No real hand-over was sent.
- **1,248 layout combinations passed the measured checks.** Thirteen examples × three designs × four configurations × eight logical viewports. The configurations were the default allocation, sidebar hidden with full scope, Chat with details, and details with blocked paths. Narrow widths automatically collapse some panels. The viewports were 1280×720, 1366×768, 1600×900, 1920×1080 and 2560×1440 at scale 1, plus 1024×640 at 1.25, 900×600 at 1.5 and 720×540 at 1. I checked major surfaces for overflow, index and node text bounds, accessible button names, visible selection, project identity and available canvas size. I also checked initial framing and default label clamps. A separate set of screenshots covered sidebar, Chat, dense and narrow states for visual inspection.
- **144 diagram states, 2,123 routes, 185,270 sampled points.** The 12 nonempty plans were drawn in three layouts under normal, chain, folded and full scopes. The final test sampled rendered SVG paths every three diagram units and checked direction. Zero sampled points entered a node interior. Separate segment and rectangle tests checked node overlap and routing in the normal and full layouts at 1920×1080. The result is evidence for these fixtures. It does not exclude every near miss, crossing or shared segment in arbitrary plans.
- **Local render timing.** One final 1920×1080 run measured the synchronous redraw in milliseconds. It includes DOM construction and layout reads. It excludes compositor paint and is neither a frame-rate benchmark nor a prediction of GTK timing.

| Plan | A | B | C Nearby |
|---|---:|---:|---:|
| Workflow, 10 | 5.5 | 4.8 | 4.3 |
| Production limit, 40 | 21.9 | 13.4 | 6.1 |
| Stress only, 60 | 29.5 | 31.1 | 8.9 |

The heaviest measured redraw in that 1920×1080 sweep was 35.8 ms. Panning and wheel zoom update the transform and minimap without rebuilding the topology. Nearby draws fewer nodes, which helps explain its lower cost.

## Remaining limits

Wide joins can still produce crossings. Lanes uses more vertical space and abbreviates longer titles. At extreme fit levels, numbers and marks are orientation aids. Use Jump, Centre or the inspector to read the work. Live agent churn, stale snapshots, physical input, assistive technology, other browser engines, actual compositor scaling, native GTK gestures, Pango and Cairo performance have not been tested. There were no production changes or application suite runs. The study does not settle the pending List and Queue regression review or final O7 approval.
