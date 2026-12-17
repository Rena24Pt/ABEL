# The Agents' Workspace: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every window a coding agent opens appears on a screen of the agents' own that no monitor shows, never on mine, and
ABEL's window has a Workspace tab with live pictures of those windows beside what each agent is doing.

**Architecture:** A marker in each agent's environment (`ABEL_AGENT`, built in task 1) says whose a window is. The core runs
`sway` with no monitor (the agents' screen) while agents run, and points agents at it (`WAYLAND_DISPLAY`, `DISPLAY`), so their
windows never reach Hyprland. The core lists that screen's windows from sway, ties each to its agent and closes one on my
click; the avatar draws the tab and takes the pictures with `grim` against the agents' screen.

**Tech Stack:** Python 3.12 (core), Rust with GTK 4.14 and cairo (avatar), sway 1.12 (new package, approved 2026-12-17),
Xwayland and `grim` 1.5 (installed). Protocol 24.

**Spec:** `docs/agents-workspace-design.md` (reworked 2026-12-17 after the Hyprland tries it records). Mockup (local, not in
git): `.superpowers/brainstorm/mockups/abel-workspace.html`, direction A.

## Global Constraints

- A window an agent opens never shows on my screen and never takes my keyboard: agents' programs get the agents' screen's
  `WAYLAND_DISPLAY` and `DISPLAY`, and nothing of this work touches Hyprland or my config.
- Markers: `ABEL_AGENT=t<N>` (pattern `^t[1-9][0-9]{0,8}$`) and `ABEL_AGENT=pid:<N>` (`^pid:[1-9][0-9]{0,9}$`, not `pid:1`);
  `abel_core.markers` (task 1) is the one place they are checked.
- The agents' screen: `sway` with `WLR_BACKENDS=headless`, `WLR_RENDERER=pixman`, `WLR_LIBINPUT_NO_DEVICES=1`, a configuration
  the core writes (no bar, no key bindings, no input, `xwayland enable`), one output of 1920 × 1080, its own runtime folder
  `$XDG_RUNTIME_DIR/abel-agents/` (mode 700) holding its sockets and the `env` file. Started on need, stopped 60 s after the
  last agent ended; at most one. No GPU memory: the spike measures it.
- Colours per agent: six, never amber or red (amber means "you are needed"): `#6fd3ff`, `#c79bff`, `#9be27a`, `#7fdbca`,
  `#f7a8d8`, `#a0b4ff`, chosen by the marker's bytes summed, mod 6.
- Only my click closes a window, through a typed message; no model, tool or agent can reach it. It acts only on a window of
  the agents' screen, found again by its id at the time of the click.
- Pictures: `grim` against the agents' screen (its `WAYLAND_DISPLAY`), read from its output, never written to disk, one
  `grim` at a time. Two a second for the big picture, every 5 s for the small ones, only while the Workspace tab is on screen,
  the window is the active one and less motion is off (then one picture when the tab opens and on "Look again").
- Changing `~/.bashrc` or `~/.config/fish/` is a system change: I say yes to the exact line first, and it is logged in my
  system map. The repository ships `contrib/shell/abel-agents.sh` and `.fish`; only a `source` line goes into my files.
- Tests open windows only on a private agents' screen they start themselves, never on mine. Never start Claude Code, Codex or
  agy to test: the stand-in `core/tests/stand_in.py` plays the agent.
- No surface takes the keyboard exclusively. No `RefCell` borrow is held in a `match`/`if let` scrutinee or across a call
  that may borrow again. Measure CPU and RAM of the agents' screen and of the tab (target: the tab under 3% of one core with
  three windows; the screen idle under 1%).
- Commits: one short line, my git identity as configured, no trailers; stage by name, read `git diff --cached`, never bypass
  the hooks. Public docs in my own voice, with no names or personal data.
- `cd core && uv run pytest`, `cd avatar && cargo test`; read the result before every commit.

## Review Focus

1. **The agents' screen crashes or is killed while agents run:** windows are gone, the tab says so, and the next need starts
   it again; agents already running keep the old settings (their programs then fail to open a window, never open on mine).
   Task 2's `test_a_dead_screen_starts_again` pins the restart.
2. **A window whose own process hides its environment** (kitty and others make `/proc/<pid>/environ` unreadable): its first
   readable parent decides. Task 3's `test_each_window_names_its_agent` pins it.
3. **A window closed between the tab's listing and my click:** the close answers `not_found`, nothing else happens. Task 3's
   `test_closing_a_window_that_left_does_nothing` pins it.
4. **`grim` missing, failing or slow:** the card says "No picture", the tab keeps working, and no second `grim` starts while
   one runs. Task 4's `shots` tests pin it.
5. **`abel screen` when ABEL is not running, or answers with something odd:** the agent starts as before, and nothing but
   `export NAME='value'` lines for the three known names is ever printed for the shell to run. Task 2's tests pin it.

---

### Task 1: The marker

**Files:**
- Modify: `core/src/abel_core/tmux.py` (`start` takes `env: dict[str, str] | None = None`, each pair passed as `-e KEY=VALUE`)
- Modify: `core/src/abel_core/desk.py` (`_start` passes `{"ABEL_AGENT": row.name}` when `row.kind == "agent"`; after every
  change of an agent's state, `_alive()` rewrites `$XDG_RUNTIME_DIR/abel/agents`)
- Modify: `core/src/abel_core/session_hook.py`, `core/src/abel_core/ipc.py` (`_SessionEvent.agent`)
- Create: `core/src/abel_core/markers.py`; `contrib/shell/abel-agents.sh`; `contrib/shell/abel-agents.fish`
- Test: `core/tests/test_markers.py`, `core/tests/test_agents.py`, `core/tests/test_session_hook.py`

**Interfaces:**
- Produces: `markers.MARKER: re.Pattern` (both forms), `markers.valid(value: str) -> bool`,
  `markers.ALIVE_FILE = "agents"` (in `ipc.private_dir()`), `Desk._alive() -> None` (one marker per line, `t<N>` of every agent
  row whose `ended is None`; written to a temporary file in the same folder and renamed over; mode 600).
- Produces: the session message's optional `agent` field (a valid marker), read by task 3.

- [ ] **Step 1: Write the failing tests**

```python
def test_only_a_marker_is_a_marker():
    assert [valid(v) for v in ("t3", "pid:4242", "t0", "pid:0", "pid:1", "pid:" + "9" * 11, "../x", "t3\n", "")] == \
        [True, True, False, False, False, False, False, False, False]

def test_an_agent_carries_its_marker_and_a_shell_does_not(desk, lab, log):   # in test_agents.py
    row = desk.agent_start(lab, "claude", "worktree")
    shell = desk.terminal_new(lab)
    assert tmux_env(row.name)["ABEL_AGENT"] == row.name and "ABEL_AGENT" not in tmux_env(shell.name)

def test_the_living_agents_are_written_down(desk, lab, log, runtime):
    row = desk.agent_start(lab, "claude", "worktree")
    assert (runtime / "abel" / "agents").read_text().split() == [row.name]
    end(desk, row.name)
    assert (runtime / "abel" / "agents").read_text().split() == []

def test_the_hook_says_which_agent_it_is(monkeypatch, notify_socket):   # in test_session_hook.py
    monkeypatch.setenv("ABEL_AGENT", "pid:4242")
    assert sent(...)["agent"] == "pid:4242"
    monkeypatch.setenv("ABEL_AGENT", "../x")
    assert "agent" not in sent(...)
```

`tmux_env(name)`: read with `tmux show-environment -t =abel-<name>` on the test's own tmux socket, as the other tests in
`test_agents.py` reach it.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd core && uv run pytest tests/test_markers.py tests/test_agents.py tests/test_session_hook.py -q`
Expected: FAIL (no module `abel_core.markers`, no `ABEL_AGENT`, no `agent` field).

- [ ] **Step 3: Implement**, as in Interfaces. `_SessionEvent.agent: str | None` uses the same pattern. Shell functions, each
  for `claude`, `codex` and `agy`, running the real program through `sh` so the marker can name the program's own pid:

```sh
claude() { command sh -c 'export ABEL_AGENT="pid:$$"; exec "$@"' sh claude "$@"; }
```

  The fish file does the same with `function claude --wraps claude; command sh -c '…' sh claude $argv; end`. Each file
  starts with a comment saying what it is for and how to load it (one `source` line).

- [ ] **Step 4: Run the tests and the whole core suite**

Run: `cd core && uv run pytest -q`
Expected: all pass. Then `bash -c 'source contrib/shell/abel-agents.sh; type claude'` prints the function.

- [ ] **Step 5: Commit**

```bash
git add core/src/abel_core/markers.py core/src/abel_core/tmux.py core/src/abel_core/desk.py core/src/abel_core/session_hook.py core/src/abel_core/ipc.py core/tests/test_markers.py core/tests/test_agents.py core/tests/test_session_hook.py contrib/shell/abel-agents.sh contrib/shell/abel-agents.fish
git commit -m "Agents carry a marker"
```


### Task 2: The agents' screen

**Files:**
- Create: `core/src/abel_core/agents_screen.py`; Test: `core/tests/test_agents_screen.py`
- Modify: `core/src/abel_core/desk.py` (agents get the screen's settings), `core/src/abel_core/agents.py` (`argv` hides
  Hyprland's folder), `core/src/abel_core/cli.py` (`abel screen`), the main connection's handler (message `agents_screen`),
  `contrib/shell/abel-agents.sh`, `contrib/shell/abel-agents.fish`

**Interfaces:**
- Consumes: `markers`, the alive list and `Desk._alive()` from task 1.
- Produces:
  - `class Screen(folder: Path, start=_start_sway, now=time.monotonic)` with `need() -> dict[str, str]` (starts sway if it is
    not running, waits up to 5 s for the `env` file, returns `{"WAYLAND_DISPLAY": <absolute socket path>, "DISPLAY": ":<N>",
    "SWAYSOCK": <path>}`; raises `DeskError("no_screen", …)` when sway is missing or does not come up),
    `settle(agents_running: bool) -> None` (called from `Desk._look()`: stops sway 60 s after the last agent ended),
    `alive() -> bool`, `stop() -> None` (stops the process it started, by its pid, `SIGTERM` then after 2 s `SIGKILL`).
  - Sway's configuration ends with `exec` of a one-line `sh -c` that writes `WAYLAND_DISPLAY`, `DISPLAY` and `SWAYSOCK` to
    `<folder>/env` through a temporary file and `mv`; `need()` reads it and checks each value (`WAYLAND_DISPLAY` a socket
    inside `<folder>` or a bare `wayland-<N>` made absolute with it, `DISPLAY` `^:[0-9]{1,3}$` or empty when Xwayland did not
    start, `SWAYSOCK` inside `<folder>`). An empty `DISPLAY` reaches agents as unset (`abel screen` prints `unset DISPLAY`),
    never as mine, so an X11 program fails instead of opening on my screen. The configuration has `workspace_layout tabbed`.
  - Agents ABEL starts: `tmux.start(env=…)` gains these three and `HYPRLAND_INSTANCE_SIGNATURE=` (empty); `agents.argv`
    adds `--tmpfs $XDG_RUNTIME_DIR/hypr` so they cannot reach Hyprland's sockets.
  - `abel screen` (cli, on the main socket as `abel term` is): sends `{"type": "agents_screen"}`, the core answers
    `{"ok": true, "env": {...}}`; it prints one `export NAME='value'` line per name (values checked again, quoted with
    `shlex.quote`) plus `unset HYPRLAND_INSTANCE_SIGNATURE`; prints nothing and exits 1 when ABEL does not answer in 3 s.
  - Shell functions: `claude() { command sh -c 'export ABEL_AGENT="pid:$$"; eval "$(abel screen 2>/dev/null)"; exec "$@"' sh claude "$@"; }`
    (and codex, agy; fish the same through `sh`).

- [ ] **Step 1: The spike** (the package must be installed; ledger every answer): start sway as above with a scratch folder,
  open `foot` or a GTK test program and an X11 program (`xterm` or `xeyes` if installed, else note it) on it; record the
  socket names sway picks, whether `DISPLAY` is set with `xwayland enable`, whether `swaymsg -t get_tree` gives each window's
  `pid` and a `foreign_toplevel_identifier`, whether `grim -T <that>` takes one window's picture (also a window on a
  workspace not shown), else what `grim -o`/`-g` gives; CPU and RAM of sway and Xwayland idle and with three windows;
  `nvidia-smi` lists neither. Stop everything by pid. **If a window can be photographed neither by `grim -T` nor by
  cropping the output**, rule how (one headless output per window with `swaymsg create_output`, or windows floating side by
  side on a larger output) and ledger it.
- [ ] **Step 2: Write the failing tests**, with `start` faked as a process that writes the `env` file:
  `test_the_screen_starts_once_and_says_how_to_reach_it`, `test_a_bad_env_file_is_refused` (a path outside the folder, a
  `DISPLAY` of `:0; rm`), `test_it_stops_a_minute_after_the_last_agent`, `test_a_dead_screen_starts_again`,
  `test_an_agent_gets_the_screen_and_not_hyprland` (the tmux `-e` lines and the bwrap `--tmpfs`, as task 1's tmux test reads
  them), `test_abel_screen_prints_only_exports` (a fake core answering with an extra name and a value with `'`: only the
  three names, quoted), `test_abel_screen_without_abel_prints_nothing`. Shell: in `test_markers.py`, the bash function with a
  fake `abel` on `PATH` passes `WAYLAND_DISPLAY` and the marker to the program.
- [ ] **Step 3: Run them to verify they fail.** Run: `cd core && uv run pytest tests/test_agents_screen.py tests/test_markers.py -q`.
  Expected: FAIL (no module `screen`).
- [ ] **Step 4: Implement**, as in Interfaces.
- [ ] **Step 5: Run the whole core suite.** Run: `cd core && uv run pytest -q`. Expected: all pass.
- [ ] **Step 6: Try it for real**, with a private ABEL core (own runtime folder, `ABEL_LLM_BASE_URL=http://127.0.0.1:9/v1`):
  the stand-in agent in a terminal of ABEL's starts `foot`; `swaymsg -t get_tree` on the agents' screen lists it; Hyprland's
  `hyprctl clients` does not. Everything stopped by pid.
- [ ] **Step 7: Commit**

```bash
git add core/src/abel_core/agents_screen.py core/tests/test_agents_screen.py core/src/abel_core/desk.py core/src/abel_core/agents.py core/src/abel_core/cli.py core/src/abel_core/ipc.py core/tests/test_markers.py contrib/shell/abel-agents.sh contrib/shell/abel-agents.fish
git commit -m "Agents get a screen of their own"
```

### Task 3: The core: the windows, and closing one

**Files:**
- Create: `core/src/abel_core/workspace.py`; Test: `core/tests/test_workspace.py`
- Modify: `core/src/abel_core/desk.py` (`view()` gains `"workspace"`), `desk_line.py` (one message), `ipc.py` (protocol 24,
  `_session_event` passes `agent` on), `docs/ipc-protocol.md`, and the five tests that pin the protocol number.

**Interfaces:**
- Consumes: `Screen` from task 2 (its `SWAYSOCK`), markers and the session `agent` field from task 1, `windows.py`'s `/proc`
  reading (reuse, do not copy).
- Produces:
  - `@dataclass(frozen=True) class AgentWindow: id: int; capture: str; program: str; title: str; width: int; height: int; agent: str`
    (`id` sway's container id; `capture` its `foreign_toplevel_identifier`, 32 hex, for `grim -T`; `agent` the marker, or
    `""` when none is found).
  - `class Workspace(swaymsg=_swaymsg, proc=Path("/proc"), changed: Callable[[], None] = lambda: None)` with `look() ->
    list[AgentWindow]` (from `get_tree`, newest first by id, at most 60, cached), `refresh()` (calls `changed` when the list
    differs), `heard(agent, source, state, folder)`, `outside() -> list[dict]` (for each `pid:<N>` marker with windows:
    `{"agent", "name", "project", "state", "ended"}`; name from the source, "Claude Code" or "Codex", else
    `/proc/<N>/comm`; project the last part of `/proc/<N>/cwd`; ended when `/proc/<N>` is gone), `close(id) -> None`
    (`swaymsg [con_id=<id>] kill`, which asks the window to close; `not_found` when the id is not in the tree now),
    `listen()` (a daemon thread on `swaymsg -t subscribe -m '["window"]'`, each event calls `refresh()`; started with the
    screen, ends with it).
  - `desk.view()["workspace"] = {"windows": [...], "outside": [...], "screen": "on" | "off"}`, sent only when it changed.
  - Message (avatar → core, desk connection): `workspace_close {"window": <int>}`, answered by a fresh `desk` or `error`
    `not_found`. The audit log gets `workspace_close` with the program only, never the title.

- [ ] **Step 1: Write the failing tests**, with `swaymsg` and `proc` faked: `test_the_windows_come_from_the_agents_screen_newest_first`,
  `test_each_window_names_its_agent` (environ unreadable on the window's pid, marker on its parent),
  `test_closing_a_window_that_left_does_nothing`, `test_close_says_exactly_what_it_does`, `test_the_audit_keeps_no_title`,
  `test_an_outside_agent_is_named_and_its_state_kept`, `test_a_gone_outside_agent_is_ended`,
  `test_the_desk_tells_the_workspace_only_when_it_changed`.
- [ ] **Step 2: Run to verify they fail.** Run: `cd core && uv run pytest tests/test_workspace.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, as in Interfaces. `PROTOCOL = 24`; document the message and the `workspace` part ("since version 24").
- [ ] **Step 4: Run the whole core suite.** Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add core/src/abel_core/workspace.py core/tests/test_workspace.py core/src/abel_core/desk.py core/src/abel_core/desk_line.py core/src/abel_core/ipc.py docs/ipc-protocol.md core/tests/test_pages_ipc.py core/tests/test_chat_commands.py core/tests/test_menus.py core/tests/test_panel_ipc.py core/tests/test_settings_ipc.py
git commit -m "Core: the agents' windows, and closing one"
```

### Task 4: The avatar: the Workspace tab

**Files:**
- Create: `avatar/src/shots.rs` (pictures), `avatar/src/workspace_view.rs` (the tab)
- Modify: `avatar/src/pages.rs` (`Tab::Workspace`, after `Tab::Files`, icon "window"), `desk.rs` (the `workspace` part and
  the ask), `protocol.rs` (`VERSION = 24`), `app_window.rs` (showing it, as `Files` is shown)

**Interfaces:**
- Consumes: `desk.view()["workspace"]` and `workspace_close` from task 3; the screen's `WAYLAND_DISPLAY`, read from
  `$XDG_RUNTIME_DIR/abel-agents/env` (task 2) and checked as the core checks it.
- Produces: `shots::parse_ppm(bytes) -> Option<cairo::ImageSurface>` (P6, maxval 255, up to 8192 × 8192; `None` otherwise);
  `Shots::take(capture: &str, done: impl FnOnce(Option<cairo::ImageSurface>))` that runs `grim` (arguments as the spike ruled,
  `-t ppm -`, with the agents' `WAYLAND_DISPLAY`) through `gio::Subprocess` only when none runs (else `None` at once) and
  gives up after 2 s; `WorkspaceView::new(act) -> Rc<WorkspaceView>`, `show(&self, desk)`, `set_live(&self, live)`.
  `Act::{Close(i64), Terminal(String)}`.

The tab follows the mockup's direction A within what GTK draws, without the "real workspace" button: the head line
("Windows that agents open come here: never on your screen, never with your keyboard."); one card per agent, the one that
needs me first (amber border), then working, then the rest; in a card: the agent's colour square, name, project, objective
chip, state; the big picture (a `DrawingArea` scaling the surface to fit, keeping its shape); small pictures (a click makes
one the big one); for an ABEL agent the last three lines of its terminal, for an outside one "Started outside ABEL: ABEL
shows only its windows and what its hooks say."; buttons Look closer (the picture large over the tab, Esc or a click closes
it), Close this window, Its terminal (ABEL agents only). Windows with no agent found share one card, "Not known whose".
An ended agent's card says "It ended" and has "Close all". Listed only while there are windows, with their count.

- [ ] **Step 1: Write the failing tests**: `ppm_is_read_and_anything_else_refused`, `one_grim_at_a_time`,
  `cards_come_in_the_order_that_matters`, `the_newest_window_is_the_big_picture`, `the_tab_is_listed_only_with_windows`,
  `the_close_is_written_as_the_protocol_says`.
- [ ] **Step 2: Run to verify they fail.** Run: `cd avatar && cargo test`. Expected: compile errors for the missing items.
- [ ] **Step 3: Implement**, as in Interfaces. Pictures run on a `glib` timer started by `set_live(true)` and stopped by
  `set_live(false)`; `app_window` calls it from the tab's visibility, the window's `is-active` and the less-motion setting.
- [ ] **Step 4: Run the suite, then the tab off screen**: `cargo test`, then a `#[ignore]` `by_hand` test on Broadway (as
  `files::by_hand`) with pictures from PPM files, saving the tab at 1500 and 1000 wide. Look at both.
- [ ] **Step 5: Measure** with three test windows on a private agents' screen and the tab on a private instance: CPU of the
  avatar over 30 s with the tab and without. Ledger it. Expected: under 3% of one core more with the tab.
- [ ] **Step 6: Commit**

```bash
git add avatar/src/shots.rs avatar/src/workspace_view.rs avatar/src/pages.rs avatar/src/desk.rs avatar/src/protocol.rs avatar/src/app_window.rs
git commit -m "The Workspace tab: the agents' windows and their work"
```

### Task 5: What agents are told, and the docs

**Files:**
- Modify: `core/src/abel_core/handoff.py` (`brief` gains the lines below), `core/tests/test_handoff.py`,
  `core/src/abel_core/guide.md`, `README.md` (the Workspace tab and the `contrib/shell` files), `docs/DECISIONS.md`.

The lines every brief ends with:

```
Windows you open appear on a screen of your own, not on the user's. To look at one, take a picture with grim (it sees only
your screen). For a web page, use a headless browser. Start your own copy of a browser or app (its own profile in a
temporary folder), never one that is already running.
```

- [ ] **Step 1: Write the failing test** `test_a_brief_says_where_windows_go`.
- [ ] **Step 2: Run it**: `cd core && uv run pytest tests/test_handoff.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, and write the guide, README and DECISIONS entries (decision: agents' windows open on a headless
  sway of their own; why: in Hyprland 0.57 a hook cannot place a window before it shows, tried four ways).
- [ ] **Step 4: Run the whole core suite.** Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add core/src/abel_core/handoff.py core/tests/test_handoff.py core/src/abel_core/guide.md README.md docs/DECISIONS.md
git commit -m "Agents are told where their windows go"
```

## After the last task

- Ask me for the `source` line of `contrib/shell/abel-agents.sh` in `~/.bashrc` (and the fish one, if I want it), logged in
  the system map.
- The final whole-branch review (the most capable model), then merging when I say so. I build and restart:
  `cargo build --release`, then `systemctl --user restart abel-core abel-avatar abel-voice` (protocol 24).
- My try by hand: an agent in ABEL and one in my own terminal each open a browser window and a GTK window; nothing appears
  on my screen; I watch the tab and close one.
