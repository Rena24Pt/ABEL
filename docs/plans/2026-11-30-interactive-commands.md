# Interactive Commands Implementation Plan

> **History.** This document was written when the project was still Mr. Kiri, a sprite character, and uses
> the names of that time (`kiri`, "he", the studio, sitting on the panel). What it describes was built and
> most of it is still how ABEL works; the README and `docs/ipc-protocol.md` describe the present state.

**Goal:** Pressing Enter on a command that still needs a choice (`/model`, `/brain`, `/cloud`, `/rest`, `/memory`, `/guide`, `/cd`, or a bare `/`) opens a picker in the chat box (arrow keys, Enter, click, Esc) instead of printing a list or a usage line.

**Architecture:** The core is the only place that knows the choices. It turns a partial command into a small menu (`menus.py`); each item either runs a full command, opens the next menu, or fills the entry line for free text. The avatar sends the command with `menus: true`, gets either a `menu` or the command's normal result, and walks menus with a pure state machine (`picker.rs`) drawn where suggestions are drawn today. A picked command goes through the same handler as a typed one.

**Tech Stack:** Python 3.12 (`uv`, `pytest`, Pydantic) in `core/`; Rust (GTK4, `gtk4-layer-shell`, serde) in `avatar/`. No new dependencies.

**Spec:** `docs/control-panel-design.md`, "Part 1: interactive commands". This is plan 1 of 5 (the others: settings in the core, saved chats, the panel window, the pages).

**Not in this plan** (and where it goes): the `/brain add` and `/brain key` steps (plan 2, with the settings they
write); `/save` and `/chats` (plan 3); the same picker inside the panel (plan 4 reuses it). `/rest` has two
states today, on and off, so its picker has two rows; the avatar's own one-step commands get no picker.

## Global Constraints

- No new dependencies in either component.
- The avatar never acts on the system and holds no knowledge of the choices: it draws the menu the core sends.
- A picked command goes through the same handler as a typed one: same checks, same cards, same log. Typing arguments by hand still works exactly as today.
- The model can never cause a menu or a command: both come only from the avatar's own connection, as the user's action.
- Everything user-facing is English. Public files say "the owner", never a name. No home paths in committed files (tests use `tmp_path` or `/srv/work/...`).
- Commits: the owner is the only author; no attribution trailers, no tool or model names. Stage files by name; read `git diff --cached` before committing. Never bypass the git hooks.
- Every guard gets broken on purpose once to see a test catch it (clear `__pycache__` between mutations).
- Run from `core/`: `uv run pytest -q`. Run from `avatar/`: `cargo test`, `cargo clippy --release`, `cargo build --release`.
- Live checks: `systemctl --user stop kiri-avatar` before driving the socket by script, start it again after. After code changes: `systemctl --user restart kiri-core`, and for the avatar `cargo build --release` then `systemctl --user restart kiri-avatar`.

## Review Focus

1. **A name with a space or a quote in a `run` command** (a model file, a folder such as `Mr. Kiri`): picking it must run on exactly that name. Pinned in Task 1 (model) and Task 2 (folder).
2. **A menu that arrives late**: the user typed on, or closed the chat, before the answer came. It must not open over what they are doing. Pinned in Task 4 (`Picker::accepts`).
3. **The model server is down or slow** when `/model` is entered: no hang, no empty picker; the command's normal message appears. Pinned in Task 1.
4. **More choices than fit** (40 models, 100 facts): the list is cut at the cap and says how many are not shown. Pinned in Task 1 and Task 2.
5. **Something else needs the chat while a picker is open** (a confirmation card, a notice, the core disconnecting): the picker closes and the other thing shows. Pinned in Task 5.

---

## File structure

| File | Responsibility |
|---|---|
| `core/src/kiri_core/menus.py` (new) | `menu(agent, line)`: the menu for a partial command, or `None` when the command is complete |
| `core/src/kiri_core/context.py` | also remembers recent folders (for `/cd`) |
| `core/src/kiri_core/ipc.py` | `command` takes `menus`; answers with a `menu` message |
| `core/tests/test_menus.py` (new) | the menus and the IPC path |
| `avatar/src/protocol.rs` | `Menu`, `MenuItem`, `Step`; `ToCore::Command { menus }` |
| `avatar/src/picker.rs` (new) | the picker's state: levels, the chosen row, what a key does. No GTK |
| `avatar/src/chat.rs` | draws the picker, routes Enter and the keys, closes it when something else needs the chat |
| `docs/ipc-protocol.md`, `core/src/kiri_core/guide.md`, `docs/DECISIONS.md` | the new messages; how to use pickers; why the core owns the choices |

---

### Task 1: The menu model and the simple menus

**Files:**
- Create: `core/src/kiri_core/menus.py`
- Test: `core/tests/test_menus.py`

**Interfaces:**
- Consumes: `commands.COMMANDS`, `commands.normalise(line)`, `agent.models.list()` (raises `ModelError`), `agent.session.brains`, `agent.rest.describe()`, `guide.topics()`, `guide.summary(section)`, `text.sanitize`.
- Produces:
  ```python
  MAX_ITEMS = 12; MAX_LABEL = 60; MAX_DETAIL = 80

  @dataclass(frozen=True)
  class Item:
      label: str
      detail: str = ""
      run: str | None = None    # a complete command: run it
      more: str | None = None   # a partial command: open its menu
      fill: str | None = None   # put this in the entry line; the user types the rest

  @dataclass(frozen=True)
  class Menu:
      title: str                # upper case, one or two words: "MODEL"
      items: tuple[Item, ...]
      note: str = ""            # one line under the title, e.g. "28 more: type the name instead"

  def menu(agent: Agent, line: str) -> Menu | None
  def as_message(menu: Menu, line: str) -> dict   # {"type": "menu", "for": line, "title", "note", "items": [...]}
  ```
  Every `Item` has exactly one of `run`, `more`, `fill` (checked in `__post_init__`, `ValueError` otherwise). `label` and `detail` are passed through `sanitize` and cut to the limits. A `run`, `more` or `fill` built from a name uses `shlex.quote` for `/cloud` options and the raw rest-of-line for `/model`, `/brain`, `/cd` (those handlers take the rest of the line as one value).

- [ ] **Step 1: Write the failing tests** in `core/tests/test_menus.py`. Build the agent as `tests/test_chat_commands.py` does (its `start` fixture and fake model list); reuse, do not copy, its helpers by import.

```python
def test_a_complete_command_has_no_menu(agent):
    for line in ["/model Inkling", "/rest on", "/reset", "/help", "/unload", "/guide cloud", "hello", "", "/nosuch"]:
        assert menus.menu(agent, line) is None

def test_the_bare_slash_lists_every_command(agent):
    m = menus.menu(agent, "/")
    assert m.title == "COMMANDS"
    by_label = {i.label: i for i in m.items}
    assert by_label["/model"].more == "/model" and by_label["/reset"].run == "/reset" and by_label["/help"].run == "/help"
    assert set(by_label) == {name for name, _, _ in commands.COMMANDS}

def test_model_menu_offers_each_model_and_unload(agent_with_models):  # models: "Inkling 2 Mini" (loaded), "gpt-oss-20b"
    m = menus.menu(agent_with_models, "/model")
    assert m.title == "MODEL"
    assert [(i.label, i.run) for i in m.items] == [("Inkling 2 Mini", "/model Inkling 2 Mini"), ("gpt-oss-20b", "/model gpt-oss-20b"), ("unload", "/model unload")]
    assert "loaded" in m.items[0].detail
    assert menus.menu(agent_with_models, "/load").items[:2] == m.items[:2] and len(menus.menu(agent_with_models, "/load").items) == 2

def test_picking_a_model_with_a_space_in_its_name_loads_that_model(agent_with_models):
    item = menus.menu(agent_with_models, "/model").items[0]
    commands.run_text_command(agent_with_models, item.run)
    assert agent_with_models.models.loaded == "Inkling 2 Mini"   # the fake's record of the last load

def test_a_model_server_that_is_down_gives_no_menu(agent_models_down):
    assert menus.menu(agent_models_down, "/model") is None        # the command then runs and says so, as today

def test_a_long_list_is_cut_and_says_so(agent_with_40_models):
    m = menus.menu(agent_with_40_models, "/model")
    assert len(m.items) == menus.MAX_ITEMS and m.items[-1].run == "/model unload"
    assert m.note == "29 more: type the name instead"            # 40 models, 11 shown, then "unload"

def test_brain_menu_switches_chat_brains_and_leads_cloud_agents_to_cloud(agent_with_brains):  # local, haiku-daily (tools); claude, codex (agents)
    by = {i.label: i for i in menus.menu(agent_with_brains, "/brain").items}
    assert by["local"].run == "/brain local" and by["haiku-daily"].run == "/brain haiku-daily"
    assert by["claude"].more == "/cloud --brain claude" and by["codex"].more == "/cloud --brain codex"
    assert "now" in by["local"].detail and "cloud agent" in by["codex"].detail

def test_rest_and_guide_menus(agent):
    assert [(i.label, i.run) for i in menus.menu(agent, "/rest").items] == [("rest now", "/rest on"), ("wake up", "/rest off")]
    g = menus.menu(agent, "/guide")
    assert g.items[0] == menus.Item("overview", "the short guide", run="/guide") and any(i.run == "/guide cloud" for i in g.items)

def test_an_item_is_exactly_one_kind_and_is_cleaned():
    for bad in [dict(), dict(run="/a", more="/b"), dict(more="/b", fill="/c ")]:
        with pytest.raises(ValueError):
            menus.Item("x", **bad)
    item = menus.Item("a\x1b[31m" + "b" * 100, "c\nd" + "e" * 200, run="/x")
    assert "\x1b" not in item.label and len(item.label) <= menus.MAX_LABEL and "\n" not in item.detail and len(item.detail) <= menus.MAX_DETAIL

def test_a_menu_as_a_message(agent):
    message = menus.as_message(menus.menu(agent, "/rest"), "/rest")
    assert message == {"type": "menu", "for": "/rest", "title": "REST", "note": message["note"],
                       "items": [{"label": "rest now", "detail": message["items"][0]["detail"], "run": "/rest on"},
                                 {"label": "wake up", "detail": message["items"][1]["detail"], "run": "/rest off"}]}
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd core && uv run pytest -q tests/test_menus.py`
Expected: FAIL (`ModuleNotFoundError: kiri_core.menus`).

- [ ] **Step 3: Implement `menus.py`** with the interface above and these menus: `/` (title `COMMANDS`; a command that has a menu gets `more`, the others `run`; the detail is the third field of `COMMANDS`), `/model` and `/load` (title `MODEL`; detail as `commands.complete` builds it; `/load` has no "unload" row), `/brain` (title `BRAIN`; detail: where it is, its model, and "talking to it now" for the active one), `/rest` (title `REST`; `note` is `agent.rest.describe()`), `/guide` (title `GUIDE`). A command not in this list, or one with anything after its name, returns `None` (Task 2 adds the rest). `ModelError` returns `None`. When the choices exceed `MAX_ITEMS`, keep the first rows that fit together with any fixed last row, and set `note` to `"N more: type the name instead"`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `cd core && uv run pytest -q tests/test_menus.py` then `uv run pytest -q`
Expected: all pass.

- [ ] **Step 5: Break the guards on purpose**: (a) drop the exactly-one check in `Item`, (b) return an empty `Menu` instead of `None` on `ModelError`, (c) remove the `MAX_ITEMS` cut, (d) skip `sanitize`. Each must fail a test; restore after each.

- [ ] **Step 6: Commit**

```bash
git add core/src/kiri_core/menus.py core/tests/test_menus.py
git commit -m "Menus for commands: the choices a partial command still needs"
```

---

### Task 2: The stepped menus: `/cloud`, `/memory`, `/cd`

**Files:**
- Modify: `core/src/kiri_core/menus.py`, `core/src/kiri_core/context.py`
- Test: `core/tests/test_menus.py`, `core/tests/test_context.py` (the existing test file for `Context`; if it has another name, the one that tests `Context.change`)

**Interfaces:**
- Consumes: Task 1's `Menu`, `Item`, `menu`; `commands.parse_cloud_command`; `Brain.kind`, `Brain.modes`, `brains.AGENT_KINDS`; `agent.cloud.backends` and `agent.cloud.backend` (each has `.modes`); `Memory.facts()`, `Memory.chat_notes()`; `agent._short(path)`.
- Produces: `Context.recent: list[Path]` (newest first, at most `MAX_RECENT_FOLDERS = 8`, no repeats, the current folder not listed), kept across restarts in `<state>/kiri/recent-folders` (one path per line, file mode 600) when `Context` is built with `recent_file: Path | None`; `Context.change` records the folder it leaves.

- [ ] **Step 1: Write the failing tests**

```python
def test_cloud_asks_for_the_brain_then_the_mode_then_the_folder(agent_with_brains, tmp_path):
    # brains: claude (read_only, workspace, full), codex (read_only, workspace); current folder tmp_path / "Mr. Kiri"
    first = menus.menu(agent_with_brains, "/cloud")
    assert first.title == "CLOUD · BRAIN" and [i.more for i in first.items] == ["/cloud --brain claude", "/cloud --brain codex"]
    modes = menus.menu(agent_with_brains, "/cloud --brain codex")
    assert modes.title == "CLOUD · MODE" and [i.label for i in modes.items] == ["read-only", "workspace"]      # no full mode for codex
    assert modes.items[0].more == "/cloud --brain codex --mode read_only" and modes.items[1].fill == "/cloud --brain codex --mode workspace "
    assert [i.label for i in menus.menu(agent_with_brains, "/cloud --brain claude").items] == ["read-only", "workspace", "full"]
    folders = menus.menu(agent_with_brains, "/cloud --brain codex --mode read_only")
    assert folders.title == "CLOUD · MAY READ"
    assert folders.items[0] == menus.Item("no folder", "only the task text is sent", fill="/cloud --brain codex --mode read_only ")
    assert folders.items[1].label == "this folder" and folders.items[1].fill == f"/cloud --brain codex --mode read_only --folder '{tmp_path}/Mr. Kiri' "

def test_the_filled_cloud_line_parses_back_to_the_same_choices(agent_with_brains, tmp_path):
    fill = menus.menu(agent_with_brains, "/cloud --brain codex --mode read_only").items[1].fill
    assert commands.parse_cloud_command(fill + "what is in here?") == {
        "folders": [f"{tmp_path}/Mr. Kiri"], "brain": "codex", "mode": "read_only", "task": "what is in here?"}

def test_cloud_with_a_task_or_a_bad_option_has_no_menu(agent_with_brains):
    for line in ["/cloud explain this", "/cloud --brain codex explain", "/cloud --brain nosuch", "/cloud --mode sideways", "/cloud --brain codex --mode full"]:
        assert menus.menu(agent_with_brains, line) is None       # the command runs and answers as today (usage, refusal)

def test_one_cloud_brain_skips_the_first_step(agent_with_one_cloud_brain):
    assert menus.menu(agent_with_one_cloud_brain, "/cloud").title == "CLOUD · MODE"

def test_memory_lists_facts_and_notes_and_a_pick_offers_to_forget(agent_with_memory):  # facts 1, 2; note c1
    m = menus.menu(agent_with_memory, "/memory")
    assert m.title == "MEMORY" and [i.more for i in m.items] == ["/memory forget 1", "/memory forget 2", "/memory forget c1"]
    sure = menus.menu(agent_with_memory, "/memory forget 2")
    assert sure.title == "FORGET THIS?" and [(i.label, i.run, i.more) for i in sure.items] == [("forget it", "/memory forget 2 yes", None), ("keep it", None, "/memory")]
    assert sure.note == agent_with_memory.session.memory.facts()[1].text
    assert menus.menu(agent_with_memory, "/memory forget 99") is None and menus.menu(agent_with_memory, "/memory forget 2 yes") is None

def test_forget_with_yes_is_the_same_command_as_without(agent_with_memory):
    assert "Forgotten" in commands.run_text_command(agent_with_memory, "/memory forget 2 yes")
    assert len(agent_with_memory.session.memory.facts()) == 1

def test_an_empty_memory_has_no_menu(agent):
    assert menus.menu(agent, "/memory") is None

def test_cd_offers_recent_folders_home_and_typing_a_path(agent_with_recent):  # cwd a/, recent b/ then "c d/"
    m = menus.menu(agent_with_recent, "/cd")
    assert m.title == "FOLDER" and "now:" in m.note
    assert [(i.label, i.run, i.fill) for i in m.items][-2:] == [("home", "/cd ~", None), ("type a path", None, "/cd ")]
    assert m.items[1].run.endswith("/c d")                        # a space needs no quoting: /cd takes the rest of the line
    commands.run_text_command(agent_with_recent, m.items[1].run)
    assert agent_with_recent.context.cwd.name == "c d"

def test_recent_folders_are_kept_newest_first_without_repeats_and_survive_a_restart(tmp_path, policy):
    # change through 10 folders, two of them twice: recent has 8, newest first, no repeats, never the current one;
    # a new Context with the same recent_file has the same list; the file is mode 600;
    # a line in the file that is no longer an allowed folder is dropped when read
```

(The last test is specified in words: write it with real folders under `tmp_path` and assert each clause.)

- [ ] **Step 2: Run them and see them fail**

Run: `cd core && uv run pytest -q tests/test_menus.py`
Expected: FAIL (menus return `None`; `Context` has no `recent`).

- [ ] **Step 3: Implement.**
  - `/cloud`: parse the line's options with the same rules as `parse_cloud_command` (factor the option loop out of it into `commands.cloud_options(line) -> tuple[dict, str] | None`, returning the options and the remaining task text, and have `parse_cloud_command` use it). A task, an unknown brain, a mode that brain or its backend does not have, `--folder`, `--model` or `--budget` already present: `None`. Steps: brain (skipped when there is one cloud agent, or `--brain` is given), mode (workspace and full go straight to `fill`), folders (read-only only: "no folder", "this folder" when there is a current one, quoted with `shlex.quote`).
  - `/memory`: rows are `"N  text"` / `"cN  text"` with the date as detail. `/memory forget X` with a known X is the "FORGET THIS?" menu. `commands._memory_command` accepts a trailing `yes` word and ignores it (so the picker's confirmed pick and the typed command are one path).
  - `/cd`: `Context` gains `recent` and `recent_file` as in Interfaces; `__main__.build_agent` passes `audit.path.parent / "recent-folders"`.

- [ ] **Step 4: Run all tests**

Run: `cd core && uv run pytest -q`
Expected: all pass (the existing `/cloud` and `/memory` tests unchanged).

- [ ] **Step 5: Break the guards on purpose**: (a) offer `full` for a brain without it, (b) build the folder `fill` without quoting, (c) let `/memory forget 99` open the confirm menu, (d) keep a denied path read from `recent-folders`. Each must fail a test.

- [ ] **Step 6: Commit**

```bash
git add core/src/kiri_core/menus.py core/src/kiri_core/context.py core/src/kiri_core/commands.py core/src/kiri_core/__main__.py core/tests/test_menus.py core/tests/test_context.py
git commit -m "Stepped menus for /cloud, /memory and /cd; recent folders are remembered"
```

---

### Task 3: The protocol: a command may be answered with a menu

**Files:**
- Modify: `core/src/kiri_core/ipc.py` (`_Command`, `_command`), `docs/ipc-protocol.md`
- Test: `core/tests/test_menus.py` (IPC section, using `test_ipc.Client` and the server fixture pattern of `tests/test_sessions.py`)

**Interfaces:**
- Consumes: `menus.menu`, `menus.as_message`.
- Produces (wire): `{"type": "command", "text": "/model", "menus": true}`. `menus` defaults to `false`. With `menus` true and a menu for that text, the core answers with exactly one message, `{"type": "menu", "for": TEXT, "title", "note", "items": [{"label", "detail", and one of "run" | "more" | "fill"}]}`, and runs nothing. Otherwise it behaves exactly as today. The protocol version in `hello` becomes 3.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_command_that_needs_a_choice_is_answered_with_a_menu_and_nothing_runs(running):
    him = Client(server.path); him.until("hello")
    him.send({"type": "command", "text": "/rest", "menus": True})
    answer = him.next()
    assert answer["type"] == "menu" and answer["for"] == "/rest" and [i["run"] for i in answer["items"]] == ["/rest on", "/rest off"]
    assert agent.rest.resting is False

def test_without_the_flag_and_for_a_complete_command_nothing_changes(running):
    # {"type": "command", "text": "/rest"} -> state thinking, command_result, state (as today)
    # {"type": "command", "text": "/rest on", "menus": True} -> the same three messages, and he rests

def test_a_menu_that_fails_to_build_falls_back_to_running_the_command(running, monkeypatch):
    monkeypatch.setattr(menus, "menu", lambda *a: 1 / 0)
    # {"type": "command", "text": "/rest", "menus": True} -> command_result, no error message, the server keeps serving

def test_hello_says_version_3_and_a_menus_value_that_is_not_a_boolean_is_refused(running):
    # "menus": "yes" -> error bad_message
```

- [ ] **Step 2: Run and see them fail.** Run: `cd core && uv run pytest -q tests/test_menus.py`. Expected: FAIL (`menus` is an unknown field: `bad_message`).

- [ ] **Step 3: Implement**: `_Command.menus: bool = False` (strict boolean); in `_command`, before anything else, when `menus` is true try `menus.menu(self.agent, line)` inside `try/except Exception` and send `as_message` if it is not `None`. Bump the version constant. Update `docs/ipc-protocol.md` (both message tables and a short "Menus" section with the three item kinds).

- [ ] **Step 4: Run all tests.** Run: `cd core && uv run pytest -q`. Expected: all pass; fix any test that pinned version 2.

- [ ] **Step 5: Break on purpose**: send the menu *and* run the command; must fail the first test.

- [ ] **Step 6: Commit**

```bash
git add core/src/kiri_core/ipc.py core/tests/test_menus.py docs/ipc-protocol.md
git commit -m "Protocol 3: a command that needs a choice is answered with a menu"
```

---

### Task 4: The avatar's side without widgets: messages and the picker's state

**Files:**
- Modify: `avatar/src/protocol.rs`, `avatar/src/main.rs` (add `mod picker;`)
- Create: `avatar/src/picker.rs`

**Interfaces:**
- Consumes: the wire format of Task 3.
- Produces:
  ```rust
  // protocol.rs
  pub struct MenuItem { pub label: String, pub detail: String, pub run: Option<String>, pub more: Option<String>, pub fill: Option<String> }
  pub enum Step { Run(String), More(String), Fill(String), Nothing }   // Nothing: not exactly one of the three
  impl MenuItem { pub fn step(&self) -> Step }
  pub struct Menu { pub typed: String /* "for" on the wire */, pub title: String, pub note: String, pub items: Vec<MenuItem> }
  FromCore::Menu(Menu)
  ToCore::Command { text: String, menus: bool }        // `menus` is written only when true
  pub fn is_command(entry: &str) -> bool               // starts with '/', and is not one of BODY_COMMANDS

  // picker.rs
  pub enum Key { Up, Down, Enter, Back, Close }        // Back: Left arrow or Backspace; Close: Esc
  pub enum Action { None, Redraw, Ask(String), Run(String), Fill(String), Closed }
  pub struct Picker { /* levels: Vec<(Menu, usize)>, waiting: Option<String> */ }
  impl Picker {
      pub fn new() -> Self
      pub fn expect(&mut self, typed: &str)             // the avatar just asked for this text's menu
      pub fn accepts(&self, menu: &Menu) -> bool        // true only for the answer to the latest `expect`
      pub fn open(&mut self, menu: Menu)                // pushes a level; an empty menu is ignored
      pub fn is_open(&self) -> bool
      pub fn title(&self) -> &str; pub fn note(&self) -> &str; pub fn items(&self) -> &[MenuItem]; pub fn chosen(&self) -> usize
      pub fn key(&mut self, key: Key) -> Action
      pub fn click(&mut self, index: usize) -> Action   // choose that row, then as Enter
      pub fn close(&mut self)                           // forget everything, including what is expected
  }
  ```
  `key` rules: Up and Down move with wrap-around and return `Redraw`. Enter on a `Run` item closes the picker and returns `Run`; on `More` it calls `expect` and returns `Ask` (the picker stays open on the current level until the answer comes); on `Fill` it closes and returns `Fill`; on `Nothing` returns `None`. Back pops one level (`Redraw`), or closes at the first level (`Closed`). Close always closes (`Closed`).

- [ ] **Step 1: Write the failing tests** (in each file's `#[cfg(test)] mod tests`)

```rust
// protocol.rs
#[test] fn a_menu_is_read_and_each_item_is_one_step() {
    let m = parse(r#"{"type":"menu","for":"/rest","title":"REST","note":"awake","items":[
        {"label":"rest now","detail":"","run":"/rest on"},{"label":"x","more":"/a"},{"label":"y","fill":"/b "},
        {"label":"both","run":"/a","more":"/b"},{"label":"none"}]}"#);
    let Some(FromCore::Menu(menu)) = m else { panic!() };
    assert_eq!((menu.typed.as_str(), menu.title.as_str(), menu.note.as_str()), ("/rest", "REST", "awake"));
    let steps: Vec<Step> = menu.items.iter().map(MenuItem::step).collect();
    assert_eq!(steps, vec![Step::Run("/rest on".into()), Step::More("/a".into()), Step::Fill("/b ".into()), Step::Nothing, Step::Nothing]);
}
#[test] fn a_command_asks_for_menus_only_when_told() {
    assert_eq!(to_line(&ToCore::Command { text: "/model".into(), menus: true }), r#"{"type":"command","text":"/model","menus":true}"#);
    assert_eq!(to_line(&ToCore::Command { text: "/model x".into(), menus: false }), r#"{"type":"command","text":"/model x"}"#);
}
#[test] fn his_body_commands_are_not_sent_as_commands() {
    assert!(is_command("/model") && is_command("/") && !is_command("/hide") && !is_command("hello") && !is_command(""));
}

// picker.rs  (helper: menu(typed, &[("label", Step)]) builds a Menu)
#[test] fn a_late_or_unasked_menu_is_not_accepted() {
    let mut p = Picker::new();
    assert!(!p.accepts(&menu("/model", &[])));                 // nothing was asked
    p.expect("/model"); p.expect("/brain");
    assert!(!p.accepts(&menu("/model", &[])) && p.accepts(&menu("/brain", &[])));   // only the latest
    p.close();
    assert!(!p.accepts(&menu("/brain", &[])));                 // the chat was closed meanwhile
}
#[test] fn arrows_wrap_and_enter_does_what_the_row_says() { /* 3 rows Run/More/Fill: Down x3 wraps to 0; Up from 0 goes to 2;
    Enter on Run -> Action::Run and !is_open; on More -> Action::Ask("/a") and still open; on Fill -> Action::Fill and !is_open */ }
#[test] fn back_goes_up_one_level_and_out_at_the_top() { /* open A, Enter on More, open B (accepted): title is B;
    Back -> Redraw, title is A, the chosen row is the one that led to B; Back -> Closed */ }
#[test] fn an_empty_menu_and_a_row_that_is_nothing_do_nothing() { /* open(empty) -> !is_open; Enter on a Nothing row -> Action::None, still open */ }
#[test] fn a_click_chooses_and_enters_and_a_click_outside_the_list_is_ignored() { /* click(1) on a Run row -> Run; click(9) -> Action::None */ }
```

- [ ] **Step 2: Run and see them fail.** Run: `cd avatar && cargo test`. Expected: compile errors for the missing items.

- [ ] **Step 3: Implement** the types and `Picker` as specified. Update every existing `ToCore::Command { text }` construction to pass `menus: false`.

- [ ] **Step 4: Run.** `cd avatar && cargo test && cargo clippy --release`. Expected: all pass, no warnings.

- [ ] **Step 5: Break on purpose**: make `accepts` return true for any menu; make Up not wrap. Each must fail a test.

- [ ] **Step 6: Commit**

```bash
git add avatar/src/protocol.rs avatar/src/picker.rs avatar/src/main.rs
git commit -m "The picker's state: levels, the chosen row, what each key does"
```

---

### Task 5: The picker in the chat box, the docs, and the live check

**Files:**
- Modify: `avatar/src/chat.rs`, `core/src/kiri_core/guide.md`, `docs/DECISIONS.md`, `README.md` (the roadmap row for the control panel: "part 1 of 5 done")
- Test: `core/tests/test_guide.py` (only if a topic list changes)

**Interfaces:**
- Consumes: Task 4's `Picker`, `Key`, `Action`, `Menu`, `is_command`.
- Produces: nothing for later tasks. The panel (plan 4) reuses `Picker` and the drawing function; keep the drawing in one function `fn draw_picker(&self)` that only reads the `Picker`.

Behaviour to build (there is no unit test for widgets; the live check below is the test):

1. **Enter** in the entry: if `protocol::is_command(text)`, call `picker.expect(text)` and send `ToCore::Command { text, menus: true }`; everything else as today.
2. **`FromCore::Menu`**: if `picker.accepts(&menu)`, `open` it and draw; else drop it.
3. **Drawing**: in the place of the suggestion list (the two never show together: opening the picker hides suggestions). A head line `TITLE · ↑↓ ENTER · ESC` in cyan monospace, the `note` under it in grey when not empty, then one row per item: label left, detail right in grey; the chosen row has the red left bar and the dark red background used for cards. New CSS classes `kiri-picker`, `kiri-picker-head`, `kiri-picker-row`, `.chosen`.
4. **Keys while the picker is open** (in the existing capture-phase key handler, before the suggestion and history cases): Up, Down, Enter, Left and Backspace (Back), Esc (Close) go to `picker.key`. Any other key closes the picker and is handled normally, so typing continues in the entry. Esc with the picker open closes only the picker, not the chat.
5. **Actions**: `Ask(text)` sends `Command { text, menus: true }`; `Run(text)` shows the text as the user's line in the log, exactly as a typed command is shown, and sends `Command { text, menus: false }`; `Fill(text)` puts it in the entry with the cursor at the end and focuses the entry; `Redraw` redraws; `Closed` hides the list.
6. **A click** on a row calls `picker.click(index)`.
7. **Something else needs the chat**: a confirmation card, a notice, an error, the connection closing, or the chat closing all call `picker.close()` first.

- [ ] **Step 1: Implement** the seven points.

- [ ] **Step 2: Build and test.** `cd avatar && cargo test && cargo clippy --release && cargo build --release`. Expected: all pass, no warnings.

- [ ] **Step 3: Live check by script** (stop `kiri-avatar` first, restart `kiri-core`): over the socket, send `{"type":"command","text":"/model","menus":true}` and print the menu; send its first item's `run` with `menus` false and confirm the model answer; walk `/cloud` to the folder step and check the `fill`; send `/memory` with an empty and a non-empty memory. Start `kiri-avatar` again.

- [ ] **Step 4: Live check by screenshot**: with the real avatar, `--chat --type "/model"` style flags if they can press Enter; otherwise open the chat and ask the owner to press Enter on `/model`. Capture the chat layer with `grim` and read the picture: head line, rows, chosen row. Report honestly which keys could not be pressed by script (the owner tries those: arrows, Enter, Esc, Backspace, a click, typing through an open picker).

- [ ] **Step 5: Measure**: the avatar's memory (`ps -o rss=`) idle before and after opening and closing a picker ten times. Expected: no growth beyond 1 MB.

- [ ] **Step 6: Docs.** `guide.md`, topic "Commands": one paragraph: Enter on a command opens its choices; arrows, Enter, Esc, Backspace to go back; typing the whole command still works. `DECISIONS.md`: one row: the core owns the choices and the avatar draws them (why: one place that knows models, brains and modes; a picked command is the typed command); the avatar's own one-step commands (`/hide`, `/monitor`, `/head`, `/body`, `/quiet`, `/away`) have no picker because they have nothing to choose (a deviation from the design's list, to be told to the owner).

- [ ] **Step 7: Run everything and commit**

Run: `cd core && uv run pytest -q` and `cd avatar && cargo test`

```bash
git add avatar/src/chat.rs core/src/kiri_core/guide.md docs/DECISIONS.md README.md
git commit -m "Commands open a picker: choose with the arrows instead of typing"
```
