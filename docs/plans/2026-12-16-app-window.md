# The App Window, Projects and Shells: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A real window, opened with Super+A, with the projects and their shells at the left, the chosen terminal in the middle and the conversation at the right; it takes the place of the full-size chat.

**Architecture:** The avatar stays one process and gains a second, ordinary window. There is still one conversation and one set of pages: their widgets are moved between the small box and the window, not built twice. The desk and every shown terminal have connections of their own to the core (built: protocol 18). Rules and parsing stand in files without any GTK in them, so that they are tested without a screen.

**Tech Stack:** Rust, GTK 4 (0.11), `vte4` 0.10 (new, approved by the owner, package installed), Python core as it is.

**Spec:** `docs/app-mode-design.md`, "How the screen reaches the window", "Keys the window keeps for itself" and part 2. Messages: `docs/ipc-protocol.md`, "The desk".

**Not in this plan:** agents, worktrees, composer, hand-offs, the Plan, Activity and Files tabs, a notice's "Open the app" button (it is about agents). With one thing to show the middle has no row of tabs; it comes with the second.

## Global Constraints

- The avatar decides nothing and starts nothing. No model gets a path to a terminal; nothing of a screen is kept, logged or given to one.
- No surface takes the keyboard exclusively. The overlay lets every click and key through, as now.
- **No key pressed in a terminal does anything else:** it never answers a card, never reaches the conversation. A card that opens never takes the focus. No key is set to yes.
- VTE runs no process. Its answers to programs' questions are dropped. Links off, titles ignored, cursor does not blink.
- At most 4 streams. A hidden terminal has none. Sizes 20 to 500 by 5 to 200, sent 150 ms after the last change. Keys go up in pieces of at most 48 KB.
- Escape closes nothing in the window except an open palette, dialog or list of choices that has the focus.
- All text at least 4.5 to 1, targets at least 28 px high. Amber means "you are needed" and nothing else. Never colour alone.
- Never hold a `RefCell` borrow in a `match`/`if let` scrutinee or across a call that may borrow again.
- Protocol 19, the same number in `ipc.py` and `protocol.rs`, raised once (task 1). Five core tests and one of the avatar name it.
- Live tries only through `dev-scratch/shots/shot.sh`; never the owner's services, never their tmux, never an agent program. Nothing is deleted recursively. In there the private core starts its tmux as a child of its own (`Tmux(launch=…)`), because the sandbox has no systemd.
- Branch `window`. One short line a commit, the owner as the only author, no trailers; stage by name, read `git diff --cached`, never bypass the hooks. Public files say "the owner".

## What was tried first (2026-12-16, GTK's virtual display, `vte4` 0.10, VTE 0.84.3)

| Found | So |
|---|---|
| Moving the conversation from one window to another takes 0.4 ms; the half-typed line, the cursor's place and the scroll position stay; 80 moves in a row are fine | one conversation, moved |
| 31 questions were fed to VTE: answers begin with `ESC P`, `ESC ]`, or `ESC [` and end in `c n R t x y {`; some come later than the question | `is_answer` in task 2, by shape and not by moment |
| `OSC 52` can neither read nor write the clipboard, `ESC [8;…t` does not resize | nothing to switch off |
| `paste_text` makes an Escape in the text harmless and brackets it when the program asked for that | pastes go through it |
| VTE takes about 1 MB of private memory empty; 1.2 MB of text was fed within 21 ms | |
| **Not known:** what drawing costs on the processor with our cairo renderer on the real screen | measured first, with a stop rule (task 2) |

## Review Focus

1. **A card opens, or the conversation moves, while the owner types in a terminal.** Every key still reaches the terminal; nothing is answered or sent. Tasks 4, 5.
2. **A question is open when the window opens, closes, gains or loses the focus.** It moves with the conversation. It is never answered "no" by that. Task 5.
3. **The core restarts with the window open.** The list stays, dimmed; then the shown terminal comes back by itself. Tasks 2, 3.
4. **A program floods the shown terminal, or asks a terminal's questions.** The window stays usable; nothing is typed into the shell. Task 2.
5. **Two terminals with the same name, names of 60 characters, 30 projects, a project whose folder is gone, a window 500 px wide.** All readable and reachable. Tasks 3, 6, 7.

## Choices the spec leaves open

- **Where the conversation is.** In the small box while that is open, else in the window. When the window gets the focus the small box closes and the conversation is back in the window. While it is away its place says "The conversation is in the small box" with a button, Bring it here.
- **`abel panel`** stays as another name for `abel app`, so that a key the owner has bound goes on working. Ctrl+M in the small box opens the window.
- **Teach folds the chat** while it is open: it has a conversation of its own and needs the width. Leaving it puts the chat back as it was.
- **Middle click** pastes like Ctrl+Shift+V does, with the same question for several lines.
- **"In other windows"** is asked for when the window gets the focus, with a message of its own (`windows_get`), not as a part of `desk`: so watching the desk costs no look at the window list.

## Files

| File | Change |
|---|---|
| `avatar/src/terminal_rules.rs` | new, pure: the stream's lines, what is an answer, sizes, pastes |
| `avatar/src/terminal_view.rs` | new: one VTE and its stream |
| `avatar/src/desk.rs` | new, pure: the desk as told, the rows to draw, what a click asks for |
| `avatar/src/desk_link.rs` | new: the desk's connection |
| `avatar/src/desk_list.rs` | new: the list at the left |
| `avatar/src/app_rules.rs` | new, pure: who is shown when, where the conversation is, what fits a width |
| `avatar/src/app_window.rs` | new: the window, its three parts, its keys |
| `avatar/src/chat.rs` | its one column becomes two parts that can be moved; the full size goes |
| `avatar/src/panel.rs`, `overlay.rs`, `main.rs`, `state.rs`, `palette.rs`, `protocol.rs` | follow |
| `core/src/abel_core/windows.py` | new: the owner's other terminal windows |
| `core/src/abel_core/ipc.py`, `desk_line.py`, `cli.py`, `pages.py` | protocol 19, `abel app` |
| `.github/workflows/tests.yml` | `vte4` in the avatar's job |
| `docs/`, `README.md`, `guide.md` | |

---

### Task 1: The core's part (protocol 19)

**Files:** Create `core/src/abel_core/windows.py`, `core/tests/test_windows.py`; modify `ipc.py`, `desk_line.py`, `cli.py`, `avatar/src/protocol.rs`; tests `test_desk_ipc.py`, `test_panel_ipc.py`, `test_term.py` and those that name the number.

**Interfaces, produced:**
- Notice socket: `{"type": "overlay", "action": "app"}`, passed on like the others. `abel app` sends it.
- Desk line: `{"type": "windows_get"}` → `{"type": "windows", "windows": [{"id": "0x55…", "name", "program", "workspace"}]}`; `{"type": "window_go", "window": "0x55…"}` → `windows`, or `error` `not_found`.
- `windows.py`: `@dataclass(frozen=True) Window(id, name, program, workspace)`; `class Windows(desk: Desk, run=…)` with `look() -> list[Window]` and `go(window: str) -> None`.

Rules: the programs known as terminals are a fixed set of window classes (ghostty, kitty, foot, alacritty, wezterm, GNOME's and KDE's). A window that only shows one of ABEL's sessions is left out: a client process of `tmux list-clients -F '#{client_pid}'` descends from its `pid`. The name is the last part of the working folder of its one shell, when its process has exactly one window and exactly one child with a terminal; else the title, cleaned and cut to 60. `id` must match `^0x[0-9a-f]{1,16}\z` and be in a fresh look, or nothing is done.

- [ ] **Step 1:** Find out how this Hyprland (0.57, Lua) focuses a window by address: the stubs in `/usr/share/hypr/stubs`, then one try on a window of the sandbox. Write the exact call into `DECISIONS.md`. Do not guess it.
- [ ] **Step 2: Write the failing tests**

```python
def test_only_terminals_are_listed()                       # a browser is not
def test_one_window_of_its_own_is_named_by_its_folder()    # fake /proc tree
def test_several_windows_in_one_process_keep_their_titles()
def test_one_that_shows_a_session_of_abels_is_left_out()
def test_go_takes_only_what_a_fresh_look_has(bad)          # "0x1;exec x", "", "0xzz", an address that is gone: run was not called
def test_no_hyprland_is_an_empty_list()
def test_abel_app_is_passed_on()                           # and limited with the others
def test_windows_get_and_window_go_on_the_desk_line()      # and bad_message on the avatar's and the notice socket
```

- [ ] **Step 3:** Run, see them fail. **Step 4:** implement; numbers to 19 on both sides. **Step 5:** the whole core suite and `cargo test` pass.
- [ ] **Step 6:** Commit `App window: protocol 19`.

### Task 2: One terminal

**Files:** Create `avatar/src/terminal_rules.rs`, `avatar/src/terminal_view.rs`; modify `Cargo.toml`, `Cargo.lock`, `main.rs` (modules, `--terminal NAME` for tries), `.github/workflows/tests.yml`.

**Interfaces, produced:**

```rust
// terminal_rules.rs
pub enum Down { Out(Vec<u8>), Gap, End(Option<i32>), Refused { code: String, message: String } }
pub fn down(line: &str) -> Option<Down>;
pub fn opening(terminal: &str, size: (i64, i64)) -> Option<String>;      // None: not a size the core takes
pub fn size_line(size: (i64, i64)) -> Option<String>;
pub fn key_lines(bytes: &[u8]) -> Vec<String>;                           // pieces of at most 48 KB
pub fn is_answer(bytes: &[u8], after_shift_f3: bool) -> bool;
pub fn asks_before_paste(text: &str) -> bool;                            // more than one line
pub fn again_after(tries: u32) -> Duration;                              // 1, 2, 4, then 8 s
// terminal_view.rs
pub enum Told { Ended(Option<i32>), Refused(String), Away, Back, AskPaste(String) }
impl TerminalView {
    pub fn new(terminal: &str, on: impl Fn(Told) + 'static) -> Rc<TerminalView>;
    pub fn widget(&self) -> &gtk::Widget;
    pub fn focus(&self);
    pub fn paste(&self, text: &str);       // after the owner said yes, or one line
    pub fn close(&self);                   // ends the stream; the terminal goes on
}
```

A stream that closes without `end` is opened again after `again_after`, for as long as the view is shown. The tries start at 0 again with the first `out`. Input while there is no stream is dropped, never saved up. VTE does not say how much it still has to show, so at most 256 KB are read from the socket and fed every 16 ms. A faster flood waits in the socket, and that is what makes the core send a gap. The clock is a timer and not the window's frames: a window on another workspace gets no frames, and the core gives up a stream that nobody reads for ten seconds.

- [ ] **Step 1: Measure before building on it.** A throwaway `--terminal` window in the sandbox, about 110 by 50: the process's share of one core and its private memory, 20 s each, while idle, with one key every 50 ms, with `seq 99999999`, and with a full-screen program that redraws ten times a second. **Expected: idle under 0.5%, typing under 5%, ten redraws a second under 15%, a flood under 100% with the rest of the window still answering clicks. If idle or typing misses it, or the flood freezes the window: stop and bring the figures to the owner** (the way out would be another renderer, and that costs video memory).
- [ ] **Step 2: Write the failing tests**

```rust
fn the_streams_lines_are_read_and_odd_ones_are_nothing()      // out, gap, end 3, end null, error; bad base64, two keys, 17
fn a_size_the_core_refuses_is_not_sent()                      // 19x24, 80x4, 501x50
fn a_long_paste_goes_in_pieces_and_whole()                    // 100,000 bytes: three lines, the same bytes
fn vtes_answers_are_dropped()                                 // every answer seen in the table's try, word for word
fn keys_are_not_answers()                                     // arrows with and without modifiers, F1 to F12, ESC, Alt+[ Alt+] Alt+P, mouse reports, a bracketed paste, é
fn shift_f3_passes_only_right_after_the_key()
fn it_tries_again_ever_more_slowly()
```

- [ ] **Step 3:** Run, see them fail. **Step 4:** implement; `vte4` into CI's `pacman` line. **Step 5:** tests pass.
- [ ] **Step 6:** A try in the sandbox with a canned stream: text, a gap, an end, a connection that drops and comes back. Pictures looked at.
- [ ] **Step 7:** Commit `App window: a terminal`.

### Task 3: The desk, as the window knows it

**Files:** Create `avatar/src/desk.rs`, `avatar/src/desk_link.rs`.

**Interfaces, produced:**

```rust
// desk.rs
pub struct Terminal { pub id: String, pub title: String, pub folder: String, pub command: String, pub state: State, pub program: String, pub code: Option<i32> }
pub enum State { Prompt, Running, Ended }
pub struct Project { pub id: i64, pub name: String, pub folder: String, pub there: bool, pub terminals: Vec<Terminal> }
pub struct Other { pub id: String, pub name: String, pub program: String, pub workspace: String }
pub enum Message { Desk { desk: Desk, new: Option<String> }, Windows(Vec<Other>), Error { code: String, message: String, terminal: Option<String>, project: Option<i64> } }
pub fn parse(line: &str) -> Option<Message>;
pub enum Ask { Get, Watch(bool), ProjectNew(String), ProjectForget(i64), New { project: i64, title: String, command: String }, Again(String), Rename(String, String), Outside(String), Close { terminal: String, sure: bool }, WindowsGet, WindowGo(String) }
pub fn line(ask: &Ask) -> String;
pub enum Row { Project { id, name, folded, there, running: usize }, Shell { id, title, says: String, ended: bool }, OtherHead { folded, count }, Other { id, name, says: String } }
pub fn rows(desk: &Desk, others: &[Other], folded: &HashSet<i64>) -> Vec<Row>;
pub fn after_close(desk: &Desk, closed: &str) -> Option<String>;        // the neighbour to show next
// desk_link.rs
impl DeskLink { pub fn new(on: impl Fn(Told) + 'static) -> Rc<DeskLink>; pub fn ask(&self, ask: Ask); pub fn watch(&self, on: bool); }
pub enum Told { Message(Message), Away, Back }
```

What a row says: `Prompt` "at the prompt", `Running` the program's name, `Ended` "ended" or "ended, code 3". The link is opened only beside a connected conversation, and watches only while the window is visible. After `Away` it is opened again when the conversation has its `hello`.

- [ ] **Step 1: Write the failing tests**

```rust
fn the_protocols_own_example_is_read()           // the JSON in ipc-protocol.md
fn an_unknown_state_or_field_does_not_lose_the_rest()
fn every_ask_is_the_line_the_core_takes()        // word for word, all eleven
fn rows_are_folded_and_counted()
fn a_folder_that_is_gone_is_said()
fn after_closing_the_neighbour_is_next()         // last, first, only one
```

- [ ] **Step 2:** Run, see them fail. **Step 3:** implement. **Step 4:** pass. **Step 5:** Commit `App window: the desk`.

### Task 4: The conversation and the pages as parts (nothing looks different)

**Files:** Modify `avatar/src/chat.rs`.

Today one column, `panel`, holds her crown, the tabs, the conversation, the pages, the question and the entry line. It becomes three boxes that hold them: `crown`, `talk` (detail, code, earlier, the log, question, waiting, quick, suggestions, the entry line) and `paper` (tabs, filter, page, teaching, map, direct chat, and the drawer `studio` beside them). The header and the scrim stay with the window that holds them.

**Interfaces, produced:**

```rust
impl Chat {
    pub fn talk(&self) -> &gtk::Box;
    pub fn paper(&self) -> &gtk::Box;
    pub fn crown(&self) -> &gtk::Box;
    pub fn key(&self, key: gdk::Key, modifiers: gdk::ModifierType, focused: Option<gtk::Widget>) -> glib::Propagation;   // what the key handler did, for any window
}
```

`key` answers `Proceed` at once unless `focused` is inside `talk`, `paper` or the scrim. That one line is what keeps a terminal's keys out of the conversation.

- [ ] **Step 1:** Pictures of the small box and of every page before, with the sandbox.
- [ ] **Step 2:** The move, with no other change. `cargo test` passes.
- [ ] **Step 3:** The same pictures after. Expected: the same, apart from figures that move. Any other difference is a mistake of this task.
- [ ] **Step 4:** Commit `Chat: the conversation and the pages as parts`.

### Task 5: The window

**Files:** Create `avatar/src/app_rules.rs`, `avatar/src/app_window.rs`; modify `chat.rs`, `main.rs`, `overlay.rs`, `panel.rs`, `state.rs`, `protocol.rs`.

**Interfaces, produced:**

```rust
// app_rules.rs
pub struct App { pub open: bool, pub focused: bool }
pub fn overlay_shows(shown: Shown, app: App) -> bool;                    // she is called for, and the app has not the focus
pub enum Home { Box, Window }
pub fn home(box_open: bool, app: App) -> Home;
pub enum Key { Open, Leave, Focus }
pub fn key(app: App) -> Key;                                             // closed: Open; focused: Leave; open elsewhere: Focus
pub enum Middle { Terminal(String), Page(Tab), Nothing }
// app_window.rs
impl AppWindow { pub fn new(app: &gtk::Application, chat: Rc<Chat>, orb: &Rc<Orb>) -> Rc<AppWindow>; pub fn happened(&self, key: app_rules::Key); pub fn show_page(&self, tab: Tab); pub fn show_terminal(&self, id: &str); }
```

What goes: `panel::Size::Full` and what belongs to it (`full_area`, `full_fits`, `become_full`, `lay_out_full`, the corner arrows). What was tied to it (readouts, the microphone's meter, the server page's timer, the pages) is tied to "the window is open". The machine's figures stand small under her in the list. Text width follows the place the conversation is in.

A question that comes while the window has the focus unfolds the chat and stands there; the focus stays where it is. Closing the window with a question open moves it to the overlay, where it is shown as it is today.

- [ ] **Step 1: Write the failing tests**

```rust
fn the_overlay_hides_only_while_the_app_has_the_focus()   // all combinations, also with a notice and a spoken exchange
fn the_conversation_is_in_one_place()                     // all combinations
fn the_key_opens_goes_there_and_leaves()
fn an_old_state_file_still_reads()                        // and the new fields: width, height, folded projects, last terminal, chat folded
```

- [ ] **Step 2:** Run, see them fail. **Step 3:** implement; pass.
- [ ] **Step 4:** Tries in the sandbox, with pictures: open, close, the small box while the window is open, and **an open question through every move**: after each one the core's log has no `confirm_response`. Text half typed in the line survives each move.
- [ ] **Step 5:** Commit `App window: the window`.

### Task 6: The list, and what can be done with a shell

**Files:** Create `avatar/src/desk_list.rs`; modify `app_window.rs`.

The list as the spec has it (248 px): she with her state in words; the projects, folding; "In other windows"; at the bottom a new project and the pages (Teach, Library, Models, Settings, Log). The terminal's head: name, what runs, Open in my own terminal, a menu (Rename, Close).

| Done | What happens |
|---|---|
| "+" on a project | a shell at once; the arrow beside it asks for a name and a command first |
| New project | GTK's folder chooser; then the project is there with one shell |
| Close, `still_running` | "`sleep` still runs in it. Close it anyway?" over the terminal, Close it and Keep it, the focus on Keep it |
| A terminal that ended | its last screen, "Open again" with what that will run, Close |
| Forget a project | only when all its terminals ended; says that no file is touched |
| A paste of several lines | its text, Paste and Cancel, the focus on Cancel |
| An error of the core | its sentence, in the list, until the next click |

First use: her large figure, "Where are you working?", Choose a folder. The core away: the list as it was, dimmed, and "ABEL's core is away. Your terminals go on."

- [ ] **Step 1:** Failing tests for what is a rule and not a widget: the question's sentence with a program's name that is empty or has markup in it; the last terminal, gone, gives its neighbour. **Step 2:** implement; pass.
- [ ] **Step 3:** Tries in the sandbox, a picture of every line of the table and of both empty states; 30 projects; names of 60 characters. The buttons' signals are emitted by a throwaway build, because nobody can click in there.
- [ ] **Step 4:** Contrast and target sizes measured from the pictures. **Step 5:** Commit `App window: the list`.

### Task 7: Keys, narrow windows, two terminals

**Files:** Modify `app_rules.rs`, `app_window.rs`, `palette.rs`.

```rust
pub struct Layout { pub list: bool, pub chat: bool, pub chooser: bool, pub split: bool }
pub fn layout(width: i32, wants_chat: bool, wants_split: bool, columns_fit: bool, on_teach: bool) -> Layout;
pub enum Chord { Palette, Next, ChatLine, Split, FoldChat, Copy, Paste }
pub fn chord(key: gdk::Key, modifiers: gdk::ModifierType) -> Option<Chord>;
```

Keys as in the spec's table. `Ctrl+Shift+J` goes to the next terminal that has ended since it was last looked at, until there are agents to need the owner. The palette also finds terminals and projects. Ctrl+K and the other keys of today go on working outside a terminal only.

- [ ] **Step 1: Write the failing tests**

```rust
fn what_fits_a_width()                           // 500, 759, 760, 1180, 1181, 1499, 1500, with and without the wishes
fn only_the_seven_chords_are_taken_from_a_terminal()   // Ctrl+C, Ctrl+K, Ctrl+Shift+T, Alt+1, Escape, Tab are not
fn the_palette_finds_terminals_by_part_of_a_name()
```

- [ ] **Step 2:** See them fail, implement, pass. **Step 3:** pictures at 500, 900, 1300 and 1900 px, one and two terminals.
- [ ] **Step 4:** Commit `App window: keys and widths`.

### Task 8: The documents, the figures

- [ ] **Step 1:** Guide: "Panel" and "Terminals" rewritten for the window, the keys (also on the About page in `pages.py`); README: the paragraph on the chat window, the new files, new screenshots; `ipc-protocol.md` version 19; `app-mode-design.md` status; `DECISIONS.md` with the table above and what was measured.
- [ ] **Step 2:** Measure the whole avatar for 20 s each, against the build before this plan: hidden; overlay calm; window open with an idle terminal; the same while she thinks. Expected: hidden 0%, overlay unchanged, window with an idle terminal no more than the full size of today (3.6%).
- [ ] **Step 3:** Commit `App window: the guide and the figures`.

## After the last task

- All three suites. A fresh reviewer on the whole branch, with "Review Focus".
- **The key:** Super+A is free in the owner's Hyprland settings. Binding it changes the system: ask first, follow `system-map`, log it there.
- **By the owner, before the merge** (nobody else can click or type in it): typing, selecting, copying and pasting in a terminal; `vim`, `htop`, `less`; the wheel; dragging the window's edge; a click on a window in "In other windows"; a question while typing in a terminal; the small box with the window open; Teach.

## For the plan after this one

Agents (`terminal_new` with `kind: agent`, worktrees, states from the hooks, the notice's button), then the composer, then the plan and the hand-off. Each brings its own tab or row; nothing here is built ahead for them.
