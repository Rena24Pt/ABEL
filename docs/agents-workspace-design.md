# The agents' workspace: design

Approved direction: the owner, 2026-12-17. Mockup (kept on the owner's machine, not in git): `abel-workspace.html`, directions A and B.

## Why

Coding agents try what they build: they start a web page in a browser, run a GTK app, or open a window to take a picture of
it. Those windows open on the workspace the owner is looking at, take the keyboard and get in the way. The owner still
wants to see what the agents are doing, when they choose to.

So: **a window an agent opens never appears in front of the owner. It goes to a workspace of its own, which the owner can
look at with one key (the windows themselves) or in ABEL's window (live pictures with what each agent is doing).**

## Goals

- Every window opened by an agent, or by a program an agent started, goes to the agents' workspace. It never shows on
  the owner's screen, even for a moment, and never takes the keyboard.
- "An agent" is any agent, wherever it runs: the ones in ABEL's terminals and the ones the owner starts in their own
  terminal (Claude Code, Codex, agy).
- **The real workspace (B):** one key (Super+`) slides it over the screen and back. The windows are real: the owner can
  click and type in them. A border colour per agent says whose a window is.
- **The Workspace tab (A):** a tab in ABEL's window beside Terminals, Plan, Files and Activity. One card per agent:
  a live picture of its newest window, its other windows as small pictures, what it is doing, and buttons: Look closer,
  Bring to my screen, Close this window, Its terminal.
- Nothing runs or is drawn when nobody looks.

## Non-goals

- Links an agent opens in the owner's own browser that is already running (`xdg-open`): they become a tab of that browser,
  which no rule can move. Agents are told to use their own browser (a headless one, or one they start).
- Programs started through a portal or a service manager (`flatpak run`, `systemd-run`, D-Bus activation): they do not
  inherit the agent's environment, so they are not caught.
- Recording or saving what agents do. Pictures are kept in memory only, for drawing.
- Letting an agent or any model look at the workspace, move or close windows.
- Agents not started from a terminal (Claude Desktop, an IDE's agent): they are not marked (my call). Marking one would
  need its launcher changed, and its own window must not be caught; later, if the owner wants it.

## Anti-goals (a failure even if it works)

- A window that flashes on the owner's screen and then moves, or that takes the keyboard on its way.
- Anything the owner did not ask for appearing on their screen by itself, including "the agent needs you". That is
  the card turning amber and ABEL's usual notice.
- Pictures taken all the time: a cost the owner pays while not looking.

## Constraints

- Hyprland 0.57 with its Lua configuration (`~/.config/hypr/hyprland.lua`). Changing it, or the owner's shell start-up
  files, is a system change: the owner approves it, and it is logged in the owner's system map.
- The avatar draws; the core acts (AGENTS.md section 4). Moving or closing a window is an action: the core does it, on a
  click of the owner's, through a typed message. Taking a picture of a window is reading, like reading the cursor: the
  avatar does it.
- No new dependency. `grim` (already installed, 1.5) takes a picture of one window by its handle (`grim -T`).
- Low resource use is a requirement: measure CPU and RAM of what is added.
- No test opens a window on the owner's screen without their leave.

## What was checked on the owner's machine (2026-12-17)

- A window started straight onto a special workspace (`special:abeltest silent`) never showed and did not take the focus.
- `grim -T <stableId>` took a picture of that hidden window. Hyprland's `stableId` in `hyprctl -j clients` is the handle.
- A full-size picture as raw PPM costs about 1 ms of CPU (17 ms in all); asking grim to shrink it costs 65 ms. So the
  avatar takes raw pictures and cairo scales them while drawing.
- `/proc/<pid>/environ` of a process that marked itself private (kitty does) cannot be read, even by the same user. A
  window's own process may be such a one, so its parents are read too.
- A hidden window keeps drawing: two pictures 2 s apart of a terminal printing the time differed (a terminal; a browser
  may slow its drawing when hidden, which the spike checks with a page that changes).
- Hyprland's Lua has its `io` library (`io.open` exists), so a hook can read `/proc`.
- Super+` is free. Super+S is the owner's own scratchpad, Super+A opens ABEL.

## Approaches

**How the owner watches** (mockup A, B, C):
- A. A Workspace tab in ABEL: pictures with what each agent is doing. Cannot be typed into.
- B. The real workspace on a key: real windows, but no word of what the agent is doing.
- C. A wall of small live pictures in a corner: always in sight, always costing CPU. Against "out of the way".
- **Chosen by the owner: A and B together.** The windows live on B's workspace; A is how ABEL shows them.

**Which windows count:**
- Only agents in ABEL's terminals, known by their process tree. Misses the agents the owner runs elsewhere, which open
  most of the windows today.
- **Chosen by the owner: any agent, wherever it runs**, known by a marker in its environment that every program it
  starts inherits.

**Where the window is sent** (my call):
- The core moves a window after it opened. Simple, but the window shows first and may take the keyboard.
- **A hook in Hyprland's configuration that runs before the window is placed** (`window.open_early`, fired before window
  rules apply). Nothing shows. Chosen.

**How pictures are taken** (my call):
- In-process, through the Wayland capture protocol: cheapest, but a new dependency (a Wayland client crate) and a lot of
  code.
- **`grim -T <stableId> -t ppm -`, read from its output.** About 1 ms of CPU a picture. Chosen.

## The design

### 1. The marker

`ABEL_AGENT=<who>` in an agent's environment.

- In ABEL's terminals, the core adds it when it starts an agent, beside `ABEL_TERMINAL` (`tmux.py`):
  `ABEL_AGENT=<terminal name>`, for example `t3`. Plain shells do not get it.
- For agents the owner starts in their own terminal: small shell functions for `claude`, `codex` and `agy` that run the
  program with `ABEL_AGENT=outside`. Shipped in the repository (`contrib/shell/abel-agents.sh`, bash; fish beside it if
  the owner uses fish for this), sourced from the owner's `~/.bashrc`.
- What is "one agent" for a window: the outermost process up its parents that carries the marker. For ABEL's agents its
  value names the terminal; for outside ones the process (its id and program name) names the agent.

The marker is not a secret and grants nothing: a program that sets it only sends its own windows away; an agent that
clears it gets today's behaviour.

### 2. Hyprland: the hook, the rule, the key

A small Lua file shipped in the repository (`contrib/hypr/abel-agents.lua`), loaded from the owner's `hyprland.lua`:

- `hl.on("window.open_early", …)`: from the window's `pid`, walk up the parents (from `/proc/<pid>/stat`, at most 32
  steps), reading `/proc/<pid>/environ` where it can be read, until one has `ABEL_AGENT`. If one does, tag the window
  `abel-agent` and a colour tag `abel-agent-1` … `abel-agent-6` (from the agent, so one agent's windows share a colour).
- Window rules on tag `abel-agent`: workspace `special:abel-agents silent`, `no_initial_focus`, and `suppress_event`
  `activatefocus` (an agent's window may not pull the focus later either). One rule per colour tag sets the border colour.
  The six colours avoid amber and red (amber means "you are needed").
- `Super+``: toggle `special:abel-agents`.

To check first, in a spike before any other work: that `window.open_early` gives the window's `pid`, and that a tag set
there is seen by the rules applied right after it. If the tag is not seen, the hook dispatches the move itself (to the
special workspace, silently, without focus), checked for a flash. **If neither works without a flash, the work stops and
goes back to the owner** (my call): moving a window after it showed is an anti-goal, not a fallback.

Who changes the owner's files (my call): the builder writes `contrib/hypr/abel-agents.lua` and `contrib/shell/abel-agents.sh`
in the repository; the line that loads each from `hyprland.lua` and `~/.bashrc` is added only after the owner says yes to
that exact line, and logged in the owner's system map. Every test window opens straight onto a hidden workspace; nothing
is opened on the owner's screen.

### 3. The core: knowing the windows, doing what the owner clicks

- **Which windows are agents'.** The windows tagged `abel-agent` in `hyprctl -j clients`. Each is given to its agent by
  the same walk up the parents (reusing `windows.py`'s reading of `/proc`): `ABEL_AGENT=t3` → the agent in terminal t3;
  `outside` → the outside agent's process, named by its program (Claude Code, Codex, agy) and its folder.
- **When it looks.** Only while the avatar says the Workspace tab is open, or when Hyprland says a window opened or
  closed (its event socket). Not in a loop.
- **Outside agents' state** (working, waiting, done) comes from their hooks, as today (`sessions.py`). ABEL does not have
  their terminal, so their cards have no lines of it. To tie a hook's report to the agent whose windows these are (my
  call): `abel session`, which runs as a child of the agent, adds the process id of its outermost ancestor carrying
  `ABEL_AGENT` to what it sends (a new optional field in the notice socket's session message). The owner's hook settings
  do not change. Two agents in one folder stay apart.
- **Actions, typed, from a click of the owner's only** (no model can reach them):
  - `workspace_bring {window}`: move it to the workspace the owner is on, and focus it (they asked for it);
  - `workspace_close {window}`: close it, as its close button would;
  - `workspace_toggle`: show or hide the real workspace (the same as the key).
  Each checks that the window is still tagged `abel-agent`, so these can never touch the owner's own windows.
- **The audit log** records `workspace_bring` and `workspace_close` with the window's class, never its title (a title
  can hold a page's or a file's name).
- **Protocol 24:** a `workspace` message to the avatar: the agents with windows, each with its name, project and
  objective if it has one, state, and its windows (address, `stableId`, class, title, size, newest first).

### 4. The avatar: the Workspace tab (mockup A)

- A tab "Workspace" with the number of windows on it; hidden while there are none.
- One card per agent, the one that needs the owner first (amber), then those working:
  - name, project, objective, state;
  - a live picture of its newest window, two a second while the tab is open, the window active and less motion off;
  - its other windows as small pictures, every 5 s; a click makes one the big picture;
  - for ABEL's agents, the last three lines of its terminal; for outside ones, a line saying ABEL shows only their windows
    and what their hooks say;
  - Look closer (the picture large over the tab, two a second), Bring to my screen, Close this window, Its terminal (ABEL's
    agents only).
- Pictures: `grim -T <stableId> -t ppm -` started by the avatar, read from its output, scaled by cairo, never written to
  disk. One at a time, never two grims running.
- An agent that has ended keeps its card while it has windows ("it ended"), with Close all.
- The button "Show the real workspace · Super+`" in the tab's head.

### 5. What agents are told

The guide text an agent gets (the hand-off brief, and a line for the owner's own agent instructions): windows they open
go to a hidden workspace; to look at their own window they take a picture of the window itself
(`grim -T <stableId>`, the `stableId` from `hyprctl -j clients`), not of a screen area, and to look at a page they use a
headless browser.

### 6. Programs the owner uses too (the owner, 2026-12-17)

A program that keeps one copy running (a browser, ghostty, Nautilus, Obsidian) opens every later window from that copy. If
an agent started it, the owner's own windows from it would go to the agents' workspace too. The owner chose:

- **Agents start their own separate copy**: a browser with a profile of its own (`--user-data-dir` in a temporary folder),
  or a headless one; never the owner's. The brief and the guide text (section 5) say so.
- **Safety net:** once the agent a marker names has ended (an ABEL terminal whose agent ended; for one outside ABEL, its
  process gone), the hook sends nothing more to the agents' workspace on its behalf: new windows of what it left running
  open where the owner is, as before.

## Testing

- The Lua hook: tried with a window opened onto a hidden test workspace only; then one marked window started by a test,
  checked to land on `special:abel-agents` without a flash and without the focus moving (the focused window's address
  before and after).
- The core: windows and processes from fixtures, like `windows.py`'s tests; the actions refuse a window without the tag.
- The avatar: the tab on Broadway with pictures from files; CPU while the tab is open with three agents' windows.
- The owner's try by hand: an agent in ABEL and one in their own terminal each open a browser window.

## Left to the builder

- Exact names of the Lua calls (checked against `/usr/share/hypr/stubs/hl.meta.lua` and the wiki at the time of building).
- The protocol's field names, the tab's layout within the mockup, the six colours.
- How the core hears Hyprland's events (its event socket, `$XDG_RUNTIME_DIR/hypr/<instance>/.socket2.sock`).
