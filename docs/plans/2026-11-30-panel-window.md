# Panel Window Implementation Plan

> **History.** This document was written when the project was still Mr. Kiri, a sprite character, and uses
> the names of that time (`kiri`, "he", the studio, sitting on the panel). What it describes was built and
> most of it is still how ABEL works; the README and `docs/ipc-protocol.md` describe the present state.

**Goal:** The chat box becomes the panel: at its small size it is today's chat box with him sitting on its top edge; at its full size it is a large window, opened and closed with a key, with his studio on the left (he teleports inside), live readouts under him, and the chat wide on the right.

**Architecture:** There is one window and one conversation list: `chat.rs`'s layer surface gains a second size instead of a second window being built, so nothing is duplicated and switching size loses nothing. At full size the surface is re-anchored to the middle of the monitor, takes the keyboard, and shows a studio column; his one `SpriteView` is moved out of his own window into that column (and back), so every pose, face, mood and effect works there unchanged. The core gets two small additions: `kiri panel` reaches the avatar through the notice socket, and while a full panel is open the core sends brain, model and GPU memory every two seconds.

**Tech Stack:** Rust, GTK4, `gtk4-layer-shell` in `avatar/`; Python in `core/` for the two additions. No new dependencies.

**Spec:** `docs/control-panel-design.md`, "Part 3: the panel window" (and Goals 4, 7, 8; Anti-goals; Constraints). Layout A (a local mockup, not in git). This is plan 4 of 5; the pages other than the chat are plan 5.

**Not in this plan:** the other pages (memory, chats, brains, models, voice, behaviour, privacy, log, about) and the tab row that switches between them; pictures and video in the chat; any change to what the core decides.

**Measured before planning (2026-11-30):** a freshly started avatar, chat never opened, uses 18.5 MB of private memory (`Private_Dirty`; 26 MB proportional, 51 MB counting the shared GTK libraries that every GTK program maps). The chat window is already built at start, hidden. The design's "about 22 MB" is the private figure; the limit below is counted the same way.

## Global Constraints

- **Memory:** after the full panel was opened and closed, the avatar's private memory (`Private_Dirty` in `/proc/PID/smaps_rollup`) may be at most 15 MB above what it was before the first opening, and it uses no CPU while idle (under 0.5% of a core, as today). Task 1 measures this with a throwaway window before anything real is built. **If the limit cannot be met, stop and ask the owner.**
- The avatar still decides nothing and never acts on the system. It draws what the core sends and passes on what the owner typed or clicked.
- One conversation list, one entry line: nothing about the chat is built twice.
- Never change a layer surface's monitor during a gesture (a lesson already paid for). Size and place changes happen on a key or a click, never while something is dragged.
- At full size the behaviour engine does not move him. At the small size he behaves as on any floating window.
- Everything the chat box does today keeps working at both sizes: notices, cards, listening, the typing effect, pickers, the masked key field, input history, resizing by the grips (small size).
- No new dependencies. English everywhere; public files say "the owner"; no home paths in committed files.
- Commits: the owner is the only author; no attribution trailers; stage by name; read `git diff --cached`; never bypass the hooks.
- System changes (the key bind in `hyprland.lua`, Task 6) follow the system-map rules: backup beside the file, changelog entry, `refresh.sh`, commit of the skill's repo.
- Every guard in the pure logic is broken on purpose once to see a test catch it. Widget behaviour is checked by screenshot and reported honestly where a key press or a click could not be made.
- Run from `avatar/`: `cargo test`, `cargo clippy --release`, `cargo build --release`. From `core/`: `uv run pytest -q`.
- Do not restart the running services between Task 2 (core, protocol 5) and the first avatar build that speaks protocol 5 (Task 3).

## Review Focus

1. **The panel is opened on one monitor while he is on another, or a monitor is unplugged while it is open**: it opens on the monitor in use, he comes to it, and on a monitor change it closes cleanly with him on a floor. Pinned in Task 3 (layout arithmetic) and Task 5.
2. **Something needs the owner while the panel is at full size or closed** (a confirmation card, a notice, listening): it shows in whichever size is open; with the panel closed the small size opens as the chat box does today. Pinned in Task 5.
3. **He is in the studio and the avatar is hidden, put to head mode, napping, resting, or the core disconnects**: each has one defined result, and closing the panel always leaves him visible on a floor in the state he was in. Pinned in Task 4 (the state table) and Task 5.
4. **A small screen or a very large font**: the full size never exceeds the monitor and never falls below a usable size; the studio keeps room for his whole figure or shows him seated. Pinned in Task 3.
5. **The panel is opened and closed many times, quickly**: no growth beyond the limit, no second `SpriteView`, no leftover timers, the view always has exactly one parent. Pinned in Task 4 and measured in Task 6.

---

## File structure

| File | Responsibility |
|---|---|
| `dev-scratch/panel-spike/` (not in git) | the throwaway memory test of Task 1 |
| `core/src/kiri_core/ipc.py`, `cli.py`, `docs/ipc-protocol.md` | `kiri panel` → the avatar; the `status` readouts while a full panel is open |
| `avatar/src/panel.rs` (new) | pure logic: the two sizes and where each goes on a monitor, the state table (which size, where he is), the readout texts. No GTK |
| `avatar/src/chat.rs` | the window at two sizes: the studio column, the size switch, keyboard modes, the readouts |
| `avatar/src/main.rs` | him: into the studio and out, onto the small panel's top edge, the engine paused at full size |
| `avatar/src/protocol.rs` | the new messages |
| `avatar/src/head.rs` | the panel's size and last size remembered |
| `~/.config/hypr/hyprland.lua` (system) | the key that opens it |
| `core/src/kiri_core/guide.md`, `docs/DECISIONS.md`, `README.md` | how to use it; the decisions; part 4 done |

---

### Task 1: The memory test (throwaway)

**Files:**
- Create: `dev-scratch/panel-spike/` (a tiny Rust program using the avatar's own `gtk4` and `gtk4-layer-shell` versions; not in git, deleted from nothing: it stays as the record)

**Interfaces:** none; this task produces a number and a decision.

- [ ] **Step 1: Build the spike.** One GTK application that starts with a small hidden window (as the avatar does) and, on a timer, runs this five times: show a layer surface of 1400 by 900 holding a `ScrolledWindow` with 300 wrapped labels (a long chat), a 264-pixel column with a `Picture` of `assets/sprites/idle.png`, 10 buttons and an entry; keep it 2 seconds; hide it; drop every child; call `malloc_trim(0)`. It prints `Private_Dirty` and `Pss` from `/proc/self/smaps_rollup` before the first opening and after each closing, and its CPU time at the end after 20 idle seconds.
- [ ] **Step 2: Run it** on the owner's machine (`cargo run --release` in the spike folder) and record the table in the ledger.
- [ ] **Step 3: Decide.** Kept after the fifth closing minus before the first opening: at most 15 MB, and not still growing between the third and the fifth closing (less than 1 MB): continue. Otherwise try, in this order, and re-measure after each: (a) keep the window and its widgets and only hide it (no rebuild); (b) drop the chat list's old entries on close down to the last 50. If none meets the limit: **stop and ask the owner**, with the numbers.
- [ ] **Step 4: Record** in `docs/DECISIONS.md` which variant was measured and the numbers (the spike itself is not committed). Commit: `git add docs/DECISIONS.md` — "Measured: what the panel window may keep in memory".

---

### Task 2: The core's side: `kiri panel` and the readouts

**Files:**
- Modify: `core/src/kiri_core/ipc.py`, `core/src/kiri_core/cli.py`, `docs/ipc-protocol.md`
- Test: `core/tests/test_panel_ipc.py`

**Interfaces:**
- Produces (wire, protocol 5):
  - notice socket: `{"type": "panel", "action": "toggle" | "open" | "close"}` → the core answers `{"type": "panel_done", "shown": bool}` and, when an avatar is connected, sends it `{"type": "panel", "action": ...}`. Rate limit: 30 a minute.
  - main socket, from the avatar: `{"type": "watch", "on": bool}`. While on, the core sends `{"type": "status", "brain": NAME | null, "model": NAME | null, "gpu_used_mb": N | null, "gpu_total_mb": N | null, "resting": bool}` at once and then every `STATUS_EVERY_S = 2.0` seconds, from a thread of its own. It stops when told, and when the avatar disconnects.
  - `kiri panel [open|close]` in `cli.py` (default: toggle), silent on success, exit 1 when Mr. Kiri is not running.
- `gpu_*` come from the same code the `system_status` tool uses (one `nvidia-smi` call with its timeout); a machine without it reports null. `model` is the loaded local model's name or null; the model server is asked at most once per status, with a 1-second timeout, and a server that does not answer gives null.
- Nothing is watched, and no thread runs, while no panel is open.

- [ ] **Step 1: Write the failing tests** (server fixture as in `tests/test_settings_ipc.py`; inject a fake `status` source so no `nvidia-smi` runs)

```python
def test_kiri_panel_reaches_the_avatar(served)                  # notice socket {"type":"panel","action":"toggle"} -> panel_done shown True; the avatar gets {"type":"panel","action":"toggle"}
def test_without_an_avatar_it_says_so(served)                   # shown False; `cli.main(["panel"])` returns 1 when nothing listens, 0 when the core answered
@pytest.mark.parametrize("bad", [{"action": "explode"}, {}, {"action": "open", "extra": 1}])
def test_a_bad_panel_message_is_refused(served, bad)
def test_panel_messages_are_rate_limited(served, monkeypatch)
def test_status_comes_at_once_and_then_again_while_watched(served, monkeypatch):
    # STATUS_EVERY_S patched to 0.05: watch on -> a status within 0.5 s with the fake's values, then at least two more;
    # watch off -> no status for 0.3 s
def test_status_stops_when_the_avatar_goes(served, monkeypatch)  # disconnect while watching: the fake source is not called again after 0.3 s; a new avatar gets none until it asks
def test_a_status_source_that_fails_sends_nulls_not_errors(served, monkeypatch)
def test_watch_is_refused_on_the_notice_socket(served)
def test_the_version_is_5(served)
```

- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** `IpcServer(..., status: Callable[[], dict] | None = None)`; the default source reads the agent's brain and rest state, the model server and the GPU. Document both messages in `docs/ipc-protocol.md`.
- [ ] **Step 4: Run all tests** → pass (update the tests that pin protocol 4).
- [ ] **Step 5: Break on purpose**: keep sending after watch off; let a failing source kill the thread; accept `watch` on the notice socket. Each must fail a test.
- [ ] **Step 6: Commit** — "Protocol 5: kiri panel reaches the avatar, and the core reports its state while a panel watches"

---

### Task 3: The panel's logic without widgets

**Files:**
- Create: `avatar/src/panel.rs`
- Modify: `avatar/src/protocol.rs`, `avatar/src/head.rs`, `avatar/src/main.rs` (`mod panel;`)

**Interfaces:**
- Produces:
  ```rust
  // protocol.rs
  pub const VERSION: u32 = 5;
  FromCore::Panel { action: String }                       // "toggle" | "open" | "close"
  FromCore::Status { brain: Option<String>, model: Option<String>, gpu_used_mb: Option<u64>, gpu_total_mb: Option<u64>, resting: bool }
  ToCore::Watch { on: bool }

  // panel.rs
  pub const STUDIO_WIDTH: i32 = 264;                       // room for his 240-pixel picture and a margin
  pub const FULL_MIN: (i32, i32) = (1000, 620);
  pub const FULL_MAX: (i32, i32) = (1500, 950);

  #[derive(Clone, Copy, PartialEq, Debug)] pub enum Size { Closed, Small, Full }

  /// Where the full panel goes on a monitor of this size: (left, top, width, height), centred;
  /// 78% of the width and 80% of the height, within FULL_MIN and FULL_MAX, never larger than the monitor less 2 * 24.
  /// Sizes are rounded to the nearest pixel; left and top are the integer halves of what is left over.
  pub fn full_area(monitor: (i32, i32)) -> (i32, i32, i32, i32)
  /// Whether the full size fits at all: a monitor smaller than FULL_MIN plus the margins gets the small size only.
  pub fn full_fits(monitor: (i32, i32)) -> bool
  /// The studio shows him standing when his picture (height `figure`) fits above the readouts in a panel of this height, else seated.
  pub fn stands_in_studio(panel_height: i32, readouts_height: i32, figure: i32) -> bool

  /// What a request does, given what is open now. `full_fits` false turns Full into Small.
  pub fn next_size(now: Size, request: Request, full_fits: bool) -> Size
  pub enum Request { Toggle, Open, Close, Switch /* small <-> full */, Needed /* a card, a notice, listening */, Escape }
  //   Toggle: Closed -> Full, Small -> Full, Full -> Closed        (the key: it means "the panel")
  //   Open:   Closed|Small -> Full, Full -> Full;   Close: anything -> Closed
  //   Switch: Small -> Full, Full -> Small, Closed -> Closed
  //   Needed: Closed -> Small, Small -> Small, Full -> Full          (what needs the owner shows where they are)
  //   Escape: Full -> Closed, Small -> Closed, Closed -> Closed       (a picker or card open takes Escape first: chat.rs)

  /// Where he is while the panel has this size.
  pub enum Place { Desktop, OnPanel /* seated on the small panel's top edge */, Studio }
  pub fn place_for(size: Size, state: Him) -> Place
  pub struct Him { pub head_mode: bool, pub hidden: bool, pub room_above: bool }
  //   Full  -> Studio, whatever else (hidden or head mode: he is shown in the studio all the same, and goes back as he was)
  //   Small -> OnPanel when !head_mode && !hidden && room_above, else Desktop (as today: the box beside him or by the head)
  //   Closed -> Desktop

  /// The readout lines, top to bottom, from what is known (None: not shown).
  pub fn readouts(status: &Status, context: Option<(u64, u64)>, elsewhere: &str) -> Vec<Readout>
  pub struct Readout { pub label: &'static str, pub value: String, pub bar: Option<f64> /* 0.0..=1.0 */, pub warn: bool }
  //   BRAIN  "local · inkling-2-mini"  ("local · no model loaded", "haiku-daily")      resting: value "resting", warn
  //   GPU    "12.8 / 16.3 GB"  bar used/total, warn above 0.92                        absent when either number is missing
  //   CTX    "9.1K / 32K"      bar used/size, warn above 0.8                          absent until an answer told the numbers
  //   ELSEWHERE  the code-sessions line                                               absent when empty

  // head.rs: Remembered gains `panel_full: bool` (the size it had last) alongside the chat's width and height.
  ```

- [ ] **Step 1: Write the failing tests** (in `panel.rs` and `protocol.rs`)

```rust
#[test] fn the_full_size_is_centred_and_within_its_limits() {
    assert_eq!(full_area((2560, 1440)), (530, 245, 1500, 950));            // capped by FULL_MAX
    assert_eq!(full_area((1920, 1080)), (211, 108, 1498, 864));            // 78% and 80%
    assert_eq!(full_area((1280, 720)), (140, 50, 1000, 620));              // lifted to FULL_MIN
    let (l, t, w, h) = full_area((1100, 700));                             // never larger than the monitor less the margins
    assert!(l >= 24 && t >= 24 && l + w <= 1100 - 24 && t + h <= 700 - 24);
}
#[test] fn a_monitor_too_small_gets_the_small_size_only() { assert!(full_fits((1280, 720)) && !full_fits((1024, 600)) && !full_fits((800, 1200))); }
#[test] fn every_request_from_every_size() { /* the table above, all 18 pairs, and all again with full_fits false: Full never results */ }
#[test] fn where_he_is() { /* the three rules; Full is Studio even hidden or as head; Small without room is Desktop */ }
#[test] fn he_stands_in_the_studio_when_he_fits() { assert!(stands_in_studio(864, 120, 384) && !stands_in_studio(620, 260, 384)); }
#[test] fn the_readouts() {
    /* a full status: four lines in order, the GPU bar 12800/16300, CTX "9.1K / 32K";
       resting; no model; no GPU numbers (line absent); gpu above 92% warns; total 0 gives no bar and no panic;
       a brain name with odd characters is shown as it is (plain text); empty elsewhere is absent */
}
// protocol.rs
#[test] fn panel_and_status_are_read_and_watch_is_written() { /* each message; a status with every optional field missing; unknown action kept as text */ }
// head.rs
#[test] fn an_old_memory_file_reads_with_the_panel_small() { /* no panel_full key -> false */ }
```

- [ ] **Step 2: Run and see them fail** (`cargo test`: compile errors).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cargo test && cargo clippy --release` → pass, no warnings (the new module may carry `#![allow(dead_code)]` until Task 4 uses it, as `picker.rs` did).
- [ ] **Step 5: Break on purpose**: let `Toggle` from Small close instead of growing; let `next_size` return Full when it does not fit; place him in the studio only when not hidden; drop the cap to the monitor in `full_area`. Each must fail a test.
- [ ] **Step 6: Commit** — "The panel's sizes, places and readouts as plain logic"

---

### Task 4: The window at two sizes, with the studio

**Files:**
- Modify: `avatar/src/chat.rs`, `avatar/src/main.rs`

**Interfaces:**
- Consumes: Task 3's `panel` functions; `SpriteView` (one instance, owned by `main.rs`).
- Produces on `Chat`:
  ```rust
  pub fn size(&self) -> panel::Size
  pub fn request(self: &Rc<Self>, request: panel::Request)        // the one way the size changes; tells the body through Body::Panel
  pub fn studio(&self) -> &gtk::Box                               // the container his view is put into at full size
  pub fn top_edge(&self) -> Option<(i32, i32, i32)>               // small size: (left, top, width) of the window on its monitor, for him to sit on
  Body::Panel(panel::Size)                                        // sent after the size changed (the avatar moves him)
  ```
- What the window is at each size:

  | | Small | Full |
  |---|---|---|
  | Place | where the chat box is today (beside him, or by the head) | `panel::full_area` of the monitor in use |
  | Keyboard | on demand (as today) | exclusive |
  | Studio column | hidden | shown, `STUDIO_WIDTH` wide: stage on top (scanlines, floor line, the ON AIR tag lit when his tie is), readouts under it |
  | Chat list | its remembered height | fills the height |
  | Grips | as today | hidden (the full size is not resized by hand) |
  | Header | as today, plus a size button `▢` (tooltip "Full size · Ctrl+M") | the button shows `▫` ("Small size · Ctrl+M") |
  | Edge | as today | the glitch edge of the mockup: cyan on the left, red on the right, one pixel each |

- Keys, at both sizes, in the existing capture-phase handler after the masked-field and picker cases: `Ctrl+M` → `Request::Switch`; `Escape` → `Request::Escape` (it closes the window; today's behaviour at the small size).
- `FromCore::Panel { action }` → `Request::Toggle | Open | Close`. A confirmation card, a notice, `listening` → `Request::Needed` (today's code opens the box there: it now goes through `request`).
- On every change to Full: send `ToCore::Watch { on: true }`; on leaving Full or losing the connection: `Watch { on: false }` and the readouts are cleared. `FromCore::Status` and the context numbers and sessions line the chat already receives are drawn with `panel::readouts`.
- The size is remembered (`Remembered.panel_full`) when it changes by the owner's own request (not by `Needed`).
- **His view.** `main.rs` owns the view. On `Body::Panel(Full)`: `view.vanish(...)`, then hide his own window, take the view out of it, put it into `chat.studio()` (bottom centre, standing or seated as `panel::stands_in_studio` says), `view.appear(...)`. On leaving Full: the reverse, and he is placed on the floor of that monitor (`home()`), then shown as he was before (hidden stays hidden, head mode comes back as head). While in the studio: `may_wander`, `may_follow`, the attention drive and dragging are off; moods, faces, the tie, the wheel, the microphone, naps and rest show as always. The view has exactly one parent at every moment; a request that arrives during the vanish or appear effect is applied when the effect ends (the last one wins).

- [ ] **Step 1: Implement** the table, the keys and the view's move. Keep the drawing of the studio in one function (`fn draw_readouts(&self)`) that only reads state.
- [ ] **Step 2: Build and test.** `cargo test && cargo clippy --release && cargo build --release` → pass, no warnings; remove the `allow(dead_code)` from `panel.rs`.
- [ ] **Step 3: Check by screenshot** (services stopped; the avatar started by hand; the core running): `kiri panel` → full size with him in the studio and the readouts filled; `kiri panel close` → gone, he is on the floor; `kiri panel` twice quickly; a notice (`kiri notify "test"`) with the panel closed → small size; a notice at full size → the card in the full panel. Capture each with `grim` and read the pictures: sizes, his place, the readouts, the edges. Report what could not be triggered without a key press (`Ctrl+M`, `Escape`, the size button).
- [ ] **Step 4: Open and close it 30 times by script** (`kiri panel` in a loop with half a second between) and check: one `kiri-chat` layer at most at any time, he is visible on the floor at the end, `Private_Dirty` against the limit, no CPU after 20 idle seconds.
- [ ] **Step 5: Commit** — "The chat box grows into the panel: a full size with his studio"

---

### Task 5: Him on the small panel, and the cases around it

**Files:**
- Modify: `avatar/src/main.rs`, `avatar/src/world.rs`, `avatar/src/chat.rs`

**Interfaces:**
- Consumes: `Chat::top_edge`, `panel::place_for`, `world::Window`, the existing sitting (`perch_at`, `picture_top`, `Body.sits`).
- Produces: `world::PANEL: &str = "kiri-panel"` (the address of the panel as a pretend window) and `fn panel_window(edge: (i32, i32, i32), monitor: &Monitor) -> Window` (floating, not fullscreen, 1 pixel high: only its top edge matters).
- Behaviour:
  1. The small panel opens where the chat box opens today. If `panel::place_for` says `OnPanel` (not head mode, not hidden, and there is room above the panel for his seated figure on that monitor), he teleports onto its top edge and sits, a third of the way from its left end. The panel then stays where it is: `place_chat()` does not move it while he sits on it.
  2. The panel is added to the windows the standing check sees, under `world::PANEL`, so "the window he sits on is gone" works for it as for any window: when the panel closes he goes back to the floor.
  3. When the panel's height changes (a new entry, a card, the owner resizing it), he is re-placed on its edge without an effect (the same move a window that moved under him gets).
  4. From there he may wander off after a while, as from any window, and comes back for a card or a notice (`Needed`), sitting down on it again.
  5. Head mode and hidden: nothing changes from today (the box by the head; nobody to seat).
  6. The monitor he is on is unplugged, or the panel's monitor changes: the panel closes (`Request::Close`), and he is placed on a floor by the existing monitor handling.
  7. Fullscreen: he hides as today, and the small panel stays (it is the owner's chat); the full panel is not opened over a fullscreen window by `Needed`, only by the owner's own request.

- [ ] **Step 1: Write the failing tests** in `world.rs`: `panel_window` gives a window `perch_at` accepts and `picture_top` seats him on (his seat row on the panel's top edge, as the test for floating windows asserts today); no room above (the panel's top less than his seated height from the monitor's top) gives no perch; a panel partly off the monitor gives none.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement** the seven points.
- [ ] **Step 4: Build and test** → pass, no warnings.
- [ ] **Step 5: Check by screenshot**: open the small panel (`--chat`): he sits on its top edge, legs over it; send three notices so that it grows: he stays on the edge; `kiri panel` → he is in the studio; `kiri panel close` → the floor; head mode (`--head --chat`): as today. Capture and read each. Ask the owner about what needs hands: closing the small panel with Escape (he goes to the floor), resizing it by a grip while he sits on it.
- [ ] **Step 6: Break on purpose** (logic only): let `panel_window` be fullscreen; ignore `room_above`. Each must fail a test.
- [ ] **Step 7: Commit** — "He sits on the small panel and lives in the full one"

---

### Task 6: The key, the measurements, the docs

**Files:**
- Modify (system): `~/.config/hypr/hyprland.lua`
- Modify: `core/src/kiri_core/guide.md`, `docs/DECISIONS.md`, `README.md`, the system map

- [ ] **Step 1: The key.** Read the existing binds in `hyprland.lua` (and MacShell's) and check that `SUPER + M` is free. **If it is taken, stop and ask the owner which key they want.** Otherwise: back the file up beside itself, add the bind next to the existing `SUPER + K` → `kiri listen` one, running `$HOME/.local/bin/kiri panel`; reload Hyprland's config; confirm with `hyprctl binds` that it is there.
- [ ] **Step 2: Measure** on the real service, restarted first: private memory and CPU (a) before any opening, (b) small panel open, (c) full panel open, (d) after closing, (e) after 30 openings and closings, (f) 20 idle seconds after that. Record the table. (d) and (e) minus (a) must be at most 15 MB; (f) must show no CPU.
- [ ] **Step 3: Docs.** `guide.md`: a topic **Panel** (the key, the two sizes and how to switch, Escape, his studio, the readouts, what happens to notices and cards). `DECISIONS.md`: one window with two sizes instead of two windows; his one view moved between parents; the readouts sent only while watched; the measured numbers; what the limit is counted in. `README.md`: part 4 done. The system map: the changelog entry for the key bind, the reference file that lists binds, `refresh.sh`, commit.
- [ ] **Step 4: Run everything and commit**

Run: `cd core && uv run pytest -q` and `cd avatar && cargo test`

```bash
git add core/src/kiri_core/guide.md docs/DECISIONS.md README.md
git commit -m "The panel has a key, and its cost is measured"
```
