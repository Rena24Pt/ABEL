# The agents' workspace: design

Approved direction: 2026-12-17; reworked the same day after trying it in Hyprland (below). Mockup (kept on my machine,
not in git): `abel-workspace.html`, direction A.

## Why

Coding agents try what they build: they start a web page in a browser, run a GTK app, or open a window to take a picture of
it. Those windows open on the workspace I am looking at, take the keyboard and get in the way. I still want to see what
the agents are doing, when I choose to.

So: **a window an agent opens never appears on my screen. It opens on a screen of the agents' own, which no monitor
shows, and ABEL's window shows it to me: live pictures of each agent's windows beside what the agent is doing.**

## Goals

- Every window opened by an agent, or by a program an agent started, opens on the agents' screen. It never shows on my
  screen, not for a frame, and never takes my keyboard.
- "An agent" is any agent, wherever it runs: the ones in ABEL's terminals and the ones I start in my own terminal
  (Claude Code, Codex, agy).
- **The Workspace tab:** a tab in ABEL's window beside Terminals, Plan, Files and Activity. One card per agent: a live
  picture of its newest window, its other windows as small pictures, what it is doing, and buttons: Look closer, Close
  this window, Its terminal.
- Nothing runs or is drawn when nobody needs it: the agents' screen runs only while an agent does, and pictures are
  taken only while the tab is on screen.

## Non-goals

- Using an agent's window with my mouse and keyboard. The windows live on another screen; ABEL shows pictures of them. A
  live viewer of that screen may come later.
- Links an agent opens in my own browser that is already running (`xdg-open`), and programs started through D-Bus, a
  portal or the service manager: they open where those already run, on my screen. Agents are told to start their own
  copy of a browser or app, never one of mine.
- Recording or saving what agents do. Pictures are kept in memory only, for drawing.
- Letting an agent or any model look at the tab, or close windows.
- Agents not started from a terminal (Claude Desktop, an IDE's agent): not caught; later, if I want it.

## Anti-goals (a failure even if it works)

- A window that flashes on my screen, or that takes the keyboard on its way.
- Anything I did not ask for appearing on my screen by itself, including "the agent needs you". That is the card turning
  amber and ABEL's usual notice.
- A cost I pay while no agent runs, or pictures taken while I am not looking.

## Constraints

- No GPU memory: a loaded model fills the VRAM. The agents' screen is drawn on the CPU.
- The avatar draws; the core acts (AGENTS.md section 4). The core starts and stops the agents' screen and closes a window
  on my click, through a typed message. Taking a picture is reading: the avatar does it.
- One new package, `sway` (approved 2026-12-17), used only as a compositor with no monitor. Xwayland and `grim` are
  installed already.
- Low resource use is a requirement: measure CPU and RAM of the agents' screen and of the tab.
- No test opens a window on my screen. With this design no test needs to.

## What was tried first, and why it changed (2026-12-17)

The first design kept the agents' windows in Hyprland, on a hidden special workspace, sorted out by a Lua hook that read
each new window's environment for the agent marker. Tried on my machine with test windows, the hook always found the
marker, but Hyprland 0.57 decides a new window's workspace and focus before a Lua hook can change them:

| Tried | Result |
|---|---|
| A tag set in `window.open_early`, and window rules on that tag | The window opened on my workspace, with the focus: the tag comes too late for the rules |
| The hook also moves the window to the special workspace | The special workspace opened over my second monitor, with the focus |
| The hook moves it to workspace 99, which no monitor shows | The monitor switched to workspace 99, with the focus |
| A one-time rule for that window, made in `window.open_early` | Not applied to that window |

Also learned: a window on a hidden workspace keeps drawing and `grim -T` can take its picture; Hyprland's Lua has `io` and
`os`. The hook was taken out of my config again. So the windows must never reach Hyprland.

## Approaches

**How I watch** (mockup A, B, C):
- A. A Workspace tab in ABEL: pictures with what each agent is doing.
- B. The real windows on a workspace I slide over my screen with a key: not possible without them reaching Hyprland.
- C. A wall of small live pictures in a corner: always in sight, always costing CPU.
- **Chosen: A.** (A and B together were chosen first; B went with Hyprland.)

**Which windows count:** any agent, wherever it runs (chosen), known by a marker in its environment that every program it
starts inherits.

**Where the windows go:**
- Hyprland, sorted out by a hook: tried, it cannot be done (above).
- **A compositor of the agents' own with no monitor (sway, headless): chosen.** The agent's environment points its
  programs there, so their windows never reach Hyprland. Also a security gain: for agents ABEL starts, Hyprland's socket is
  hidden, so they cannot take pictures of my screen or read my clipboard.
- A virtual X server (Xvfb): X11 programs only; most of what agents start speaks Wayland.

## The design

### 1. The marker (built)

`ABEL_AGENT=<who>` in an agent's environment: `t<N>` for the agent ABEL started in terminal t<N>, `pid:<N>` for one
started through the shell functions in `contrib/shell` (`<N>` its own process id). Every program it starts inherits it.
ABEL keeps a list of its living agents (`$XDG_RUNTIME_DIR/abel/agents`), and `abel session` sends the marker with an
agent's state. The marker names whose a window is; the display settings below decide where it opens.

### 2. The agents' screen

- The core runs `sway` with the headless backend (`WLR_BACKENDS=headless`, `WLR_RENDERER=pixman`, no input devices), its
  own configuration written by the core (one output of 1920 × 1080, no bar, no keys, Xwayland on, every window floating at
  its own size and on its own workspace so each can be photographed whole), and its own runtime folder for its IPC socket.
- It starts when an agent starts or when the shell functions ask for it (`abel screen`), and stops 60 s after the last
  agent has ended. A crash is noticed and it starts again on the next need.
- What a program needs to reach it is written to `$XDG_RUNTIME_DIR/abel-agents/env` (`WAYLAND_DISPLAY`, `DISPLAY`,
  `SWAYSOCK`): a folder agents can read, unlike ABEL's private one.

### 3. Agents use it

- **Agents ABEL starts:** their terminal gets `WAYLAND_DISPLAY`, `DISPLAY` and `SWAYSOCK` of the agents' screen, and loses
  `HYPRLAND_INSTANCE_SIGNATURE`. The bubblewrap they run in also hides Hyprland's socket and its `hypr` folder, as it
  hides ABEL's own sockets.
- **Agents I start in my own terminal:** the shell functions run `abel screen`, which starts the screen if needed and
  prints its settings, and start the agent with them and its marker. Without ABEL running, the agent starts as before.
- **What agents are told** (the hand-off brief, and a line for my own agent instructions): windows they open are on a
  screen of their own; to look at one they take a picture with `grim` (it photographs their screen, never mine); use a
  headless browser for pages, or start their own copy of a browser with its own profile, never one that already runs.

### 4. The core: knowing the windows, closing one

- **Which windows there are:** sway's tree (`swaymsg -t get_tree`, through its socket): each window's id, title, program,
  size and process id. Each is given to its agent by the marker in its process's environment, or its first readable
  parent's; a window without a marker is "an agent's" with no name.
- **When it looks:** sway's events (`swaymsg -t subscribe '["window"]'`), not a loop.
- **Outside agents' state** comes from their hooks, as today; `abel session` adds the marker, so a report finds its windows.
- **Closing,** typed and from my click only: `workspace_close {window}` asks sway to close that window politely. It is
  logged with the program's name, never the title.
- **Protocol 24:** the `desk` message gets a `workspace` part: the agents with windows (name, project, objective, state)
  and their windows (id, program, title, size, newest first).

### 5. The avatar: the Workspace tab

- A tab "Workspace" with the number of windows on it; listed only while there are windows.
- One card per agent, the one that needs me first (amber), then those working: name, project, objective, state; a live
  picture of its newest window; its other windows as small pictures (a click makes one the big one); for ABEL's agents the
  last three lines of its terminal, for outside ones a line saying ABEL shows only their windows and what their hooks
  say; Look closer (the picture large over the tab), Close this window, Its terminal (ABEL's agents only).
- Pictures: `grim` against the agents' screen, of one window (by its sway id, with `-T` if sway offers window capture,
  else the output cropped to the window), read from its output, never written to disk, one at a time: two a second for
  the big picture, every 5 s for the small ones, only while the tab is on screen, the window is active and less motion is
  off.
- An agent that has ended keeps its card while it has windows ("It ended"), with Close all.

## Testing

- The screen: started by a test with its own runtime folder, test windows opened on it only (`foot` or a GTK test program
  with its `WAYLAND_DISPLAY`), its tree read, a window closed, stopped; CPU and RAM measured idle and with three windows.
- The core: trees and processes from fixtures; closing refuses a window that is not on the agents' screen.
- The avatar: the tab on Broadway with pictures from files; CPU while the tab is open with three windows.
- My try by hand: an agent in ABEL and one in my own terminal each open a browser window and a GTK window; I watch the tab
  and close one. Nothing appears on my screen.

## Tried before building (2026-12-17)

Sway 1.12 with the headless backend and the pixman renderer runs without a seat. Its tree gives each window's process and
a capture identifier, and `grim -T` photographs one window even when it is not shown, because it keeps drawing. Sway used
65 MB of memory and no GPU memory, no measurable CPU with three windows, and about 2% of a core while two pictures a second
were taken. Each window gets about the whole screen (tabbed), as it would on a real one. When Xwayland cannot start, agents
get no `DISPLAY` at all rather than mine, so an X11 program fails instead of opening on my screen.

## Left to the builder

- The protocol's field names and the tab's layout within the mockup.
