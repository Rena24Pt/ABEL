# The Agents' Workspace: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every window a coding agent opens goes to a hidden workspace of its own, which I can slide over my screen with one key
or watch in a Workspace tab of ABEL's window, with what each agent is doing beside its windows.

**Architecture:** A marker in each agent's environment (`ABEL_AGENT`); a Lua hook in Hyprland that reads it from `/proc` before a
window is placed and sends the window to `special:abel-agents`; the core lists those windows, ties each to its agent and does
the three things a click may ask (bring, close, show the workspace); the avatar draws the tab and takes the pictures with `grim`.

**Tech Stack:** Lua 5.5 (Hyprland 0.57's configuration), Python 3.12 (core), Rust with GTK 4.14 and cairo (avatar), `grim` 1.5.
No new dependency. Protocol 24.

**Spec:** `docs/agents-workspace-design.md`. Mockup (local, not in git): `.superpowers/brainstorm/mockups/abel-workspace.html`,
directions A (the tab) and B (the real workspace) together.

## Global Constraints

- A window an agent opens never shows on my screen, not for a frame, and never takes the keyboard. If the spike (task 2) cannot
  do this, the work stops there and comes back to me: moving a window after it showed is not a fallback.
- Markers: `ABEL_AGENT=t<N>` for an agent ABEL starts in terminal t<N> (pattern `^t[1-9][0-9]{0,8}$`); `ABEL_AGENT=pid:<N>`
  for one started through the shell functions, `<N>` being the agent's own process id (pattern `^pid:[1-9][0-9]{0,9}$`).
  Anything else is no marker.
- A marker counts only while its agent lives: `t<N>` while it is listed in `$XDG_RUNTIME_DIR/abel/agents`, `pid:<N>` while
  `/proc/<N>` exists. Afterwards new windows of what it left running open where I am, as before.
- The special workspace is `special:abel-agents`; its key is Super+` (`grave`). Super+S (my scratchpad) and Super+A (ABEL)
  are not touched.
- Colours per agent: six, never amber or red (amber means "you are needed"): `#6fd3ff`, `#c79bff`, `#9be27a`, `#7fdbca`,
  `#f7a8d8`, `#a0b4ff`.
- Only my click moves or closes a window, through a typed message; no model, tool or agent can reach these. Every action
  first checks that the window is still tagged `abel-agent`, so my own windows can never be touched.
- Pictures: `grim -T <stableId> -t ppm -`, read from its output, never written to disk, one `grim` at a time. Two a second
  for the big picture, every 5 s for the small ones, and only while the Workspace tab is on screen, the window is the active
  one and less motion is off (then one picture when the tab opens and on "Look again").
- Changing `~/.config/hypr/hyprland.lua`, `~/.bashrc` or `~/.config/fish/` is a system change: I say yes to the exact line
  first, and it is logged in my system map (`~/.claude/skills/system-map`, its rules 1 and 2). The repository ships the files
  (`contrib/hypr/abel-agents.lua`, `contrib/shell/abel-agents.sh`, `contrib/shell/abel-agents.fish`); only a `dofile`/`source`
  line goes into my files.
- Every test window opens straight onto a hidden special workspace (`special:abeltest`); nothing opens on my screen. Never
  start Claude Code, Codex or agy to test: the stand-in `core/tests/stand_in.py` plays the agent.
- No surface takes the keyboard exclusively. No `RefCell` borrow is held in a `match`/`if let` scrutinee or across a call
  that may borrow again. Measure the CPU of the tab with pictures running (target: under 3% of one core for three windows).
- Commits: one short line, my git identity as configured, no trailers; stage by name, read `git diff --cached`, never bypass
  the hooks. Public docs: no names or personal data; written as the project's author.
- `cd core && uv run pytest`, `cd avatar && cargo test`; read the result before every commit.

## Review Focus

1. **A program the agent started before the safety net existed, still running after the agent ended** (a browser it
   launched): its new windows must open on my screen. Task 2's `catches()` test pins this.
2. **A window whose own process hides its environment** (kitty and others make `/proc/<pid>/environ` unreadable even to the
   same user): the walk goes on to its parents. Task 2's `marker_of()` test pins this.
3. **A window that is closed, or that I moved to my screen, between the tab's listing and my click:** the action answers
   `not_found` and the list refreshes, nothing else happens. Task 3's `test_an_action_on_a_window_that_left_does_nothing` pins it.
4. **`grim` missing, failing or slow** (the window closed while it was taken): the card says "No picture", the tab keeps
   working, and no second `grim` starts while one runs. Task 4's `shots` tests pin this.
5. **A marker that is not a marker** (`ABEL_AGENT=../x`, `pid:0`, `pid:1`, a 30-digit pid, `t0`): never caught, never sent on.
   Tasks 1 and 2 pin it.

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

### Task 2: The Hyprland hook, and the spike

**Files:**
- Create: `contrib/hypr/abel-agents.lua`, `contrib/hypr/test-abel-agents.lua`
- Test: `core/tests/test_hypr_hook.py` (runs `lua contrib/hypr/test-abel-agents.lua`; skipped when `lua` is not installed)

**Interfaces:**
- Consumes: the markers and `$XDG_RUNTIME_DIR/abel/agents` from task 1.
- Produces, in the Lua file, a table `M` returned at its end and also installed when Hyprland's `hl` exists:
  `M.marker_of(pid, read) -> string|nil` (`read(path) -> string|nil`; walks `/proc/<pid>/environ`, then the parent from
  `/proc/<pid>/stat` (the 4th field after the last `)`), at most 32 steps, stopping at pid 1);
  `M.catches(marker, read) -> boolean` (the "alive" rule of the Global Constraints); `M.colour(marker) -> 1..6` (stable: the
  marker's bytes summed, mod 6, plus 1). Window tags: `abel-agent` and `abel-agent-<colour>`.
- Produces for task 3: windows tagged `abel-agent` (Hyprland lists a tag set by a rule or dispatcher with a trailing `*`).

- [ ] **Step 1: Write the failing Lua test** with a fake `read` over a table of paths: a window whose own environ is
  unreadable and whose parent has `ABEL_AGENT=t3` gives `t3`; a chain with no marker gives `nil`; `ABEL_AGENT=../x` gives
  `nil`; a loop in parents stops; `catches("t3")` true only when the agents file lists `t3`; `catches("pid:77")` true only
  when `/proc/77/stat` reads; `colour` of the same marker twice is the same and is in 1..6.

- [ ] **Step 2: Run it to verify it fails**

Run: `cd core && uv run pytest tests/test_hypr_hook.py -q`
Expected: FAIL (`abel-agents.lua` missing).

- [ ] **Step 3: Implement the pure part** (`M` above), then the part that runs only inside Hyprland:
  `hl.on("window.open_early", …)` tags the window when `M.catches(M.marker_of(w.pid, read))`; window rules on tag
  `abel-agent`: `workspace = "special:abel-agents silent"`, `no_initial_focus = true`, `suppress_event = "activatefocus"`;
  one rule per colour tag setting the border colour; `hl.bind("SUPER + grave", hl.dsp.workspace.toggle_special("abel-agents"))`.
  Check every Lua name against `/usr/share/hypr/stubs/hl.meta.lua` and Hyprland's wiki; the rule effect names are not in
  the stubs.

- [ ] **Step 4: Run the Lua test**: Expected: PASS.

- [ ] **Step 5: STOP and ask me** for the exact line to add to `~/.config/hypr/hyprland.lua`
  (`dofile("<repo>/contrib/hypr/abel-agents.lua")`), with how to undo it (delete the line, `hyprctl reload`). After my yes:
  add it, `hyprctl reload`, log it in the system map (CHANGELOG, `references/desktop-hyprland.md`, `refresh.sh`, commit).

- [ ] **Step 6: The spike, with test windows only.** Start, through `hyprctl dispatch 'hl.dsp.exec_cmd("…", { workspace = "special:abeltest silent" })'`,
  `env ABEL_AGENT=pid:<a sleeping process of the test's> kitty …` and check, recording each in the ledger:
  `w.pid` is filled in `window.open_early`; the window lands on `special:abel-agents` with the tags; the focused window's
  address is the same before and after (`hyprctl -j activewindow`); with `hyprctl -j clients` sampled every 10 ms while it
  opens, it is never on a workspace that is not special. Then the same test window opened without `special:abeltest` (the
  hook's own work, the real check of "no flash"): only after telling me the test is about to run, since if the hook fails
  it shows on my screen for a moment.
  If the tag is not seen by the rules: the hook dispatches the move itself and the checks run again. If neither passes:
  **stop; the work comes back to me** (Global Constraints).

- [ ] **Step 7: Commit**

```bash
git add contrib/hypr/abel-agents.lua contrib/hypr/test-abel-agents.lua core/tests/test_hypr_hook.py
git commit -m "Agents' windows go to a workspace of their own"
```

### Task 3: The core: the windows, and what a click does

**Files:**
- Create: `core/src/abel_core/workspace.py`; Test: `core/tests/test_workspace.py`
- Modify: `core/src/abel_core/desk.py` (`view()` gains `"workspace"`), `desk_line.py` (three messages), `ipc.py` (protocol 24,
  `_session_event` passes `agent` on), `docs/ipc-protocol.md`, and the five tests that pin the protocol number.

**Interfaces:**
- Consumes: tags from task 2, markers and the session `agent` field from task 1, `windows.py`'s `_hyprctl` and its `/proc`
  reading (reuse, do not copy).
- Produces:
  - `@dataclass(frozen=True) class AgentWindow: address: str; stable_id: str; program: str; title: str; width: int; height: int; agent: str`
  - `class Workspace(run=_hyprctl, proc=Path("/proc"), changed: Callable[[], None] = lambda: None)` with
    `look() -> list[AgentWindow]` (the tagged windows, newest first by `stableId` as a hex number; cached; at most 60),
    `refresh() -> None` (reads Hyprland again, calls `changed` when the list differs),
    `heard(agent: str, source: str, state: str, folder: str) -> None` (an outside agent's state from its hook),
    `outside() -> list[dict]` (for each `pid:<N>` marker with windows: `{"agent", "name", "project", "state", "ended"}`; name
    from the source: "Claude Code" or "Codex", else the program of `/proc/<N>/comm`; project: the last part of
    `/proc/<N>/cwd`; ended when `/proc/<N>` is gone),
    `bring(address) -> None`, `close(address) -> None`, `toggle() -> None`, `listen() -> None` (a daemon thread on
    `$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock`: `openwindow`, `closewindow`, `movewindow`,
    `movewindowv2` lines call `refresh()`; it reconnects after 5 s when the socket goes).
  - `desk.view()["workspace"] = {"windows": [asdict(w) …], "outside": workspace.outside()}`; the existing `_tell(always=False)`
    sends it only when it changed.
  - Messages (avatar → core, desk connection): `workspace_bring {address}`, `workspace_close {address}`, `workspace_toggle {}`;
    each answered by a fresh `desk`, or `error` `not_found` when the address is not a tagged window now. `address` pattern
    `^0x[0-9a-f]{1,16}$`.
- Bring: move the window to the workspace I am on (`hyprctl -j activeworkspace`) and focus it. Close: Hyprland's polite
  close (the window's own close request), never a kill signal. The audit log gets `workspace_bring` / `workspace_close` with
  the window's `program` only, never its title.

- [ ] **Step 1: Write the failing tests**, with `run` and `proc` faked as `test_windows.py` fakes them:
  `test_only_tagged_windows_are_listed_newest_first`, `test_each_window_names_its_agent` (environ unreadable on the window's
  own pid, marker on its parent), `test_an_action_on_a_window_that_left_does_nothing` (not tagged now: `not_found`, no
  dispatch run), `test_bring_and_close_say_exactly_what_they_do` (the dispatched Lua lines), `test_the_audit_keeps_no_title`,
  `test_an_outside_agent_is_named_and_its_state_kept`, `test_a_gone_outside_agent_is_ended`,
  `test_the_desk_tells_the_workspace_only_when_it_changed` (through `desk_line` as `test_each_message_about_a_folder_does_what_it_says` does).

- [ ] **Step 2: Run to verify they fail.** Run: `cd core && uv run pytest tests/test_workspace.py -q`. Expected: FAIL (no module).

- [ ] **Step 3: Implement**, as in Interfaces. `PROTOCOL = 24`; write the three messages and the `workspace` part of `desk`
  into `docs/ipc-protocol.md` ("since version 24").

- [ ] **Step 4: Run the whole core suite.** Run: `cd core && uv run pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add core/src/abel_core/workspace.py core/tests/test_workspace.py core/src/abel_core/desk.py core/src/abel_core/desk_line.py core/src/abel_core/ipc.py docs/ipc-protocol.md core/tests/test_pages_ipc.py core/tests/test_chat_commands.py core/tests/test_menus.py core/tests/test_panel_ipc.py core/tests/test_settings_ipc.py
git commit -m "Core: the agents' windows, and bring, close, show"
```

### Task 4: The avatar: the Workspace tab

**Files:**
- Create: `avatar/src/shots.rs` (pictures), `avatar/src/workspace_view.rs` (the tab)
- Modify: `avatar/src/pages.rs` (`Tab::Workspace`, in `Section::Chat` after `Tab::Files`, icon "window"), `desk.rs` (the
  `workspace` part and the three asks), `protocol.rs` (`VERSION = 24`), `app_window.rs` (showing it, as `Files` is shown)

**Interfaces:**
- Consumes: `desk.view()["workspace"]` and the three messages from task 3.
- Produces: `shots::parse_ppm(bytes: &[u8]) -> Option<cairo::ImageSurface>` (P6, maxval 255, any size up to 8192 × 8192;
  `None` for anything else); `Shots` with `take(stable_id: &str, done: impl FnOnce(Option<cairo::ImageSurface>))` that
  starts `grim -T <id> -t ppm -` through `gio::Subprocess` only when none runs (else it answers `None` at once) and gives up
  after 2 s; `WorkspaceView::new(act: impl Fn(Act)) -> Rc<WorkspaceView>`, `show(&self, desk: &Desk)`, `set_live(&self, live: bool)`.
  `Act::{Bring(String), Close(String), Toggle, Terminal(String)}`.

The tab follows the mockup's direction A within what GTK draws: the head line ("Windows that agents open come here: never
on your screen, never with your keyboard." and the button "Show the real workspace · Super+`"); one card per agent, the one
that needs me first (amber border), then working, then the rest; in a card: the agent's colour square, name, project,
objective chip, state; the big picture (a `DrawingArea` that scales the surface to fit, keeping its shape); the small
pictures (click: that one becomes the big one); for an ABEL agent the last three lines of its terminal (from the pane text
the desk already has), for an outside one "Started outside ABEL: ABEL shows only its windows and what its hooks say."; the
buttons Look closer (the picture large over the tab, Esc or a click closes it), Bring to my screen, Close this window, Its
terminal (ABEL agents only). An ended agent's card says "It ended" and has "Close all". The tab is listed only while there
are windows, with their count.

- [ ] **Step 1: Write the failing tests**: `ppm_is_read_and_anything_else_refused` (a 2 × 1 P6; a P3, maxval 65535, a short
  body, a 100000-wide header: `None`), `one_grim_at_a_time` (with a fake starter), `cards_come_in_the_order_that_matters`,
  `the_newest_window_is_the_big_picture`, `the_tab_is_listed_only_with_windows`, `the_asks_are_written_as_the_protocol_says`.

- [ ] **Step 2: Run to verify they fail.** Run: `cd avatar && cargo test`. Expected: compile errors for the missing items.

- [ ] **Step 3: Implement**, as in Interfaces. Pictures run on a `glib` timer started by `set_live(true)` and stopped by
  `set_live(false)`; `app_window` calls it from the tab's visibility, the window's `is-active` and the less-motion setting.

- [ ] **Step 4: Run the suite, then the tab off screen**: `cargo test`, then a `#[ignore]` `by_hand` test on Broadway (as
  `files::by_hand`: `gtk4-broadwayd :7`, a headless Chromium on `http://127.0.0.1:8087/`, both stopped by pid afterwards)
  with pictures from PPM files, saving the tab at 1500 and 1000 wide. Look at both.
  Expected: all pass; the pictures match the mockup's direction A.

- [ ] **Step 5: Measure** with three test windows on `special:abeltest` tagged by hand (`hl.dsp.window.tag`) and the tab on
  a private instance (`dev-scratch/shots/try/try.sh`): CPU of the avatar over 30 s, with the tab and without. Ledger it.
  Expected: under 3% of one core more with the tab.

- [ ] **Step 6: Commit**

```bash
git add avatar/src/shots.rs avatar/src/workspace_view.rs avatar/src/pages.rs avatar/src/desk.rs avatar/src/protocol.rs avatar/src/app_window.rs
git commit -m "The Workspace tab: the agents' windows and their work"
```

### Task 5: What agents are told, and the docs

**Files:**
- Modify: `core/src/abel_core/handoff.py` (`brief` gains the lines below), `core/tests/test_handoff.py`,
  `core/src/abel_core/guide.md`, `README.md` (the Workspace tab, the key, the two `contrib` files), `docs/DECISIONS.md`.

The lines every brief ends with:

```
Windows you open go to a hidden workspace; you cannot see them on the screen. To look at your own window, take a picture
of the window itself (grim -T <stableId>, the stableId from hyprctl -j clients), never of a screen area. For a web page,
use a headless browser. Start your own copy of a browser or app (its own profile in a temporary folder), never one that
is already running.
```

- [ ] **Step 1: Write the failing test** `test_a_brief_says_where_windows_go` (the last paragraph of `brief()` is the text above).
- [ ] **Step 2: Run it**: `cd core && uv run pytest tests/test_handoff.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, and write the guide, README and DECISIONS entries (decision: windows of agents go to a
  workspace of their own; why: they took my screen and my keyboard).
- [ ] **Step 4: Run the whole core suite.** Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add core/src/abel_core/handoff.py core/tests/test_handoff.py core/src/abel_core/guide.md README.md docs/DECISIONS.md
git commit -m "Agents are told where their windows go"
```

## After the last task

- Ask me for the `source` line of `contrib/shell/abel-agents.sh` in `~/.bashrc` (and the fish one, if I want it), as in
  task 2 step 5, logged in the system map.
- The final whole-branch review (the most capable model), then merging when I say so. I build and restart:
  `cargo build --release`, then `systemctl --user restart abel-core abel-avatar abel-voice` (protocol 24).
- My try by hand: an agent in ABEL and one in my own terminal each open a browser window and a GTK window; I watch the tab,
  press Super+`, bring one over, close one.
