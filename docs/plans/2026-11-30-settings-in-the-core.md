# Settings in the Core Implementation Plan

> **History.** This document was written when the project was still Mr. Kiri, a sprite character, and uses
> the names of that time (`kiri`, "he", the studio, sitting on the panel). What it describes was built and
> most of it is still how ABEL works; the README and `docs/ipc-protocol.md` describe the present state.

**Goal:** The core can list every setting and change one at a time on request from the avatar, asking with a confirmation card whenever a change widens what he or a brain may do or see; plus the "don't ask" switches, and `/brain add` and `/brain key` usable from the chat box.

**Architecture:** One new module, `settings.py`, describes each setting as a field (id, label, kind, value, choices, help) and holds a fixed table that says for every field which direction of change widens. A change is planned (validated by writing the new file text and reading it back with the same strict loader that runs at start), confirmed if it widens, written atomically with a backup, logged, and taken into use by rebuilding the agent from the files. The avatar gets three new messages; it still decides nothing and never sees a key.

**Tech Stack:** Python 3.12 (`uv`, `pytest`, Pydantic, stdlib `tomllib` for reading and a small writer of our own) in `core/` and `voice/`; Rust + GTK4 in `avatar/` for the masked key entry only. No new dependencies.

**Spec:** `docs/control-panel-design.md`: "Part 2: settings in the core" and "Don't ask switches" (plus Goals, Anti-goals, Constraints). This is plan 2 of 5. The panel that draws these settings is plan 4 and 5; here everything is reachable over the socket and tested there.

**Not in this plan:** the panel's pages; looks and behaviour kept in the avatar's own state file (the avatar changes those itself, plan 5); editing PolyStrata's launch files (a non-goal of the design).

**While he is busy** needs nothing here: the core already reads no message while a request runs, so a change
simply waits its turn; the panel (plan 4) shows its last copy meanwhile.

**Order matters for the running services:** Task 6 moves the core to protocol 4 and Task 8 moves the avatar. Do
not restart `kiri-core` or `kiri-avatar` between those two tasks, or the avatar will refuse the core's version.

## Global Constraints

- The security principles in `docs/PRINCIPLES.md` are not changed. Principle 3 already allows "don't ask" per tool for low-risk actions; this plan builds it.
- No new dependencies.
- Settings messages are the user's own actions: accepted on the main socket only, never offered as a tool, never reachable by a model.
- The built-in denylist is not editable from anywhere. Only entries the owner added in `policy.toml` can be removed, with a card.
- An API key is never displayed, logged, echoed in an error, kept in input history, or sent back to the avatar. The avatar only learns "stored, sealed", "stored, not sealed" or "none".
- A refused or unanswered card, a failed validation and a failed write all leave every file byte-for-byte unchanged.
- A field the widening table does not name asks in both directions.
- Files are written atomically (private temporary file, `fsync`, rename), mode 600 in a 700 folder, never through a symlink.
- English everywhere; public files say "the owner"; no home paths in committed files (tests use `tmp_path`).
- Commits: the owner is the only author; no attribution trailers; stage by name; read `git diff --cached`; never bypass the hooks.
- Every guard is broken on purpose once to see a test catch it (clear `__pycache__` between mutations).
- Tests never touch the real `~/.config/kiri`: every path is injected (`tests/conftest.py` already isolates XDG folders and real key sealing).
- Run from `core/`: `uv run pytest -q`. From `voice/`: `uv run pytest -q`. From `avatar/`: `cargo test`, `cargo clippy --release`, `cargo build --release`.

## Review Focus

1. **The file changed by hand since it was read.** A change is applied to the file as it is on disk now, and validated against that; a newer hand edit elsewhere in the file is kept, never overwritten from a stale copy. Pinned in Task 3.
2. **A change the loader accepts but that would break him**: removing the brain he starts on, the default cloud brain or the rest stand-in; a workspace that is the home folder; a default chat brain that is not on this machine. Refused with the reason, before any card. Pinned in Task 4.
3. **The write succeeds but taking it into use fails** (the rebuilt agent cannot start): the previous file is put back and the old agent keeps running. Pinned in Task 6.
4. **A key in transit**: empty, over-long, with a line break, or in a message with an extra field. It is refused without the value appearing in the error, the audit log or the server's log. Pinned in Task 6.
5. **The card is refused, times out, or the avatar disconnects while it is open**: nothing is written. Pinned in Task 6.

---

## File structure

| File | Responsibility |
|---|---|
| `core/src/kiri_core/toml_out.py` (new) | write a settings file: TOML text from plain data, atomic replace, one backup, the hand-written original kept once |
| `core/src/kiri_core/permissions.py` | `[dont_ask]` in `policy.toml`; `Policy.dont_ask` |
| `core/src/kiri_core/tools/base.py`, `agent.py`, `audit.py` | a switched tool runs unasked when nothing was read from a tool in this turn; logged `asked: false` |
| `core/src/kiri_core/settings.py` (new) | the fields, the widening table, planning and applying one change, adding and removing a brain |
| `core/src/kiri_core/ipc.py` | messages `settings_get`, `settings_set`, `key_set`; the card; the audit; rebuilding the agent |
| `core/src/kiri_core/commands.py`, `menus.py` | `/brain add ...` as one line, its picker steps, `/brain remove NAME` |
| `voice/src/kiri_voice/__main__.py`, `service.py` | a `reload` message: read `voice.toml` again |
| `avatar/src/protocol.rs`, `chat.rs` | `/brain key NAME` turns the entry into a masked field and sends `key_set` |
| `docs/ipc-protocol.md`, `docs/PRINCIPLES.md` (wording of principle 3 only if needed), `core/src/kiri_core/guide.md`, `docs/DECISIONS.md` | the messages, how to use the switches, the decisions |

---

### Task 1: Writing a settings file

**Files:**
- Create: `core/src/kiri_core/toml_out.py`
- Modify: `core/src/kiri_core/brains.py` (use `toml_out` for `_toml` and `write_brains`; behaviour unchanged)
- Test: `core/tests/test_toml_out.py`

**Interfaces:**
- Produces:
  ```python
  HEADER_MARK = "# Written by Mr. Kiri"          # first line of every file he writes
  Value = bool | int | float | str | list[str]

  def value(v: Value) -> str                      # one TOML value; text is quoted and escaped, never raw
  def dumps(tables: Mapping[str, Mapping[str, Value]], about: str) -> str
      # tables keyed by dotted name ("cloud", "brains.claude"); keys and tables in the order given;
      # None values left out; `about` is one or two comment lines under HEADER_MARK
  def write(path: Path, text: str) -> None
      # atomic, mode 600, folder 700, refuses a symlink at `path`; before replacing an existing file:
      # if it does not start with HEADER_MARK and `<name>.by-hand` does not exist, copy it there (once);
      # always copy the previous version to `<name>.bak`
  def restore(path: Path) -> None                 # put `<name>.bak` back (used when taking a change into use fails)
  ```
  Raises `ValueError` for a value it cannot write (a nested list, a dict, a float that is not finite, a table or key name that is not `[A-Za-z0-9_.-]+`).

- [ ] **Step 1: Write the failing tests**

```python
def test_what_is_written_reads_back_the_same(tmp_path):
    tables = {"cloud": {"currency": "EUR", "budget_per_day": 2.0, "workspace": "~/Kiri Work", "allowed_domains": ["a.example", "b.example"], "skip": None},
              "brains.claude": {"kind": "claude-code", "local_only": False}}
    text = toml_out.dumps(tables, "Budgets and the workspace. Explained in /guide cloud.")
    assert text.startswith(toml_out.HEADER_MARK + "\n# Budgets and the workspace.")
    assert tomllib.loads(text) == {"cloud": {"currency": "EUR", "budget_per_day": 2.0, "workspace": "~/Kiri Work", "allowed_domains": ["a.example", "b.example"]},
                                   "brains": {"claude": {"kind": "claude-code", "local_only": False}}}

@pytest.mark.parametrize("nasty", ['a"b', "a\\b", "line\nbreak", "tab\there", "[section]", "x = 1", "é ünï", "", "#", "'''", "\x00\x1b[31m"])
def test_text_cannot_add_lines_or_keys_of_its_own(nasty):
    back = tomllib.loads(toml_out.dumps({"t": {"k": nasty, "l": [nasty]}}, "x"))
    assert back == {"t": {"k": nasty, "l": [nasty]}}

@pytest.mark.parametrize("bad", [{"t": {"k": {"a": 1}}}, {"t": {"k": [1, 2]}}, {"t": {"k": float("nan")}}, {"t": {"bad key": 1}}, {"bad table!": {"k": 1}}, {"t": {"k": [["a"]]}}])
def test_what_cannot_be_written_safely_is_refused(bad):
    with pytest.raises(ValueError):
        toml_out.dumps(bad, "x")

def test_the_first_write_keeps_the_hand_written_file_once_and_every_write_keeps_the_last_version(tmp_path):
    path = tmp_path / "cfg" / "cloud.toml"; path.parent.mkdir()
    path.write_text("# my own notes\n[cloud]\ncurrency = \"EUR\"\n")
    toml_out.write(path, toml_out.dumps({"cloud": {"currency": "USD"}}, "x"))
    assert (path.parent / "cloud.toml.by-hand").read_text().startswith("# my own notes")
    assert (path.parent / "cloud.toml.bak").read_text().startswith("# my own notes")
    toml_out.write(path, toml_out.dumps({"cloud": {"currency": "GBP"}}, "x"))
    assert (path.parent / "cloud.toml.by-hand").read_text().startswith("# my own notes")      # not replaced
    assert 'currency = "USD"' in (path.parent / "cloud.toml.bak").read_text()
    assert (path.stat().st_mode & 0o777) == 0o600 and (path.parent / "cloud.toml.bak").stat().st_mode & 0o777 == 0o600
    toml_out.restore(path); assert 'currency = "USD"' in path.read_text()

def test_a_symlink_in_the_way_is_refused_and_a_failed_write_leaves_the_file(tmp_path, monkeypatch):
    # path is a symlink to another file -> OSError/ValueError, target untouched
    # os.replace raising -> the original text is still there and no temporary file is left behind
    # a missing file is simply created (no .bak, no .by-hand)
```

- [ ] **Step 2: Run and see them fail.** `cd core && uv run pytest -q tests/test_toml_out.py` → `ModuleNotFoundError`.
- [ ] **Step 3: Implement `toml_out.py`**; make `brains._toml` call `toml_out.value` and `brains.write_brains` call `toml_out.write` only if their existing tests stay green unchanged (a brains file appended to by `/brain add` keeps its comments: `prepare_brain` is not changed here).
- [ ] **Step 4: Run all tests.** `uv run pytest -q` → all pass.
- [ ] **Step 5: Break on purpose**: write strings unquoted; skip the symlink check; overwrite `.by-hand` every time; write non-atomically (open the real path). Each must fail a test.
- [ ] **Step 6: Commit** `git add core/src/kiri_core/toml_out.py core/src/kiri_core/brains.py core/tests/test_toml_out.py` — "A writer for settings files: atomic, with a backup, the hand-written original kept"

---

### Task 2: The "don't ask" switches

**Files:**
- Modify: `core/src/kiri_core/permissions.py`, `core/src/kiri_core/tools/base.py`, `core/src/kiri_core/agent.py`, `core/src/kiri_core/audit.py` (only if `call_tool` must pass the flag through)
- Test: `core/tests/test_dont_ask.py`

**Interfaces:**
- Produces:
  ```python
  # permissions.py
  DONT_ASK_TOOLS = ("open_app", "open_path", "open_url", "add_reminder", "cancel_reminder", "add_note", "remember", "forget")
  Policy.dont_ask: frozenset[str] = frozenset()      # from [dont_ask] in policy.toml: NAME = true|false
  # tools/base.py
  ToolRegistry.call(name, arguments, confirm=None, unasked: bool = False) -> ToolResult
      # unasked=True skips the question for a CHANGE tool; describe() (the tool's own checks) still runs;
      # ignored (the question is asked) for any tool whose name is not in DONT_ASK_TOOLS, and for the CLOUD level
  ToolResult.asked: bool                              # False when it ran without a question (for the audit and the reply)
  ```
  `[dont_ask]` with any key outside `DONT_ASK_TOOLS`, or a value that is not `true`/`false`, is a `PolicyError` when the file is read ("git_push cannot be set to don't ask").
- Agent rule: the agent passes `unasked=True` only when the tool is in `policy.dont_ask` **and no tool result has been given to the model earlier in this request** (a counter reset at the start of each request, raised after every tool call that ran, whatever its level). The audit's tool event carries `asked: false`; the tool message returned to the model says `"note": "done without asking, as the owner set"` so his answer says what he did.

- [ ] **Step 1: Write the failing tests** (agent built as in `tests/test_assistant_tools.py`, with a scripted `FakeLLM` and a recording confirmer)

```python
def test_a_switched_tool_runs_without_a_question_and_is_logged_as_unasked(...):
    # policy.dont_ask = {"add_note"}; the model calls add_note first -> no confirm request, the note is written,
    # audit tool event has asked False, the reply's action outcome is "ok"

def test_a_tool_that_is_not_switched_still_asks(...)            # add_reminder with only add_note switched
def test_after_anything_was_read_in_this_turn_it_asks_again(...) # read_file then add_note in one request -> one confirm request
def test_the_next_request_starts_clean(...)                      # request 1: read_file; request 2: add_note alone -> no question
def test_the_tools_own_refusals_still_hold(...)                  # add_note with no notes file configured -> error, nothing written, no question
@pytest.mark.parametrize("name", ["git_push", "git_commit", "write_note", "replace_in_note", "escalate_to_cloud", "cloud", "read_file", "nosuch"])
def test_only_the_listed_tools_can_be_switched(tmp_path, name):  # policy.toml "[dont_ask]\n{name} = true" -> PolicyError naming it
def test_a_switch_must_be_true_or_false(tmp_path)                # "open_app = 1", "open_app = \"yes\"" -> PolicyError
def test_the_registry_ignores_unasked_for_other_tools(...)       # registry.call("git_push", ..., unasked=True) still asks; cloud level still asks
def test_a_switch_set_to_false_is_off(tmp_path)                  # open_app = false -> not in policy.dont_ask
```

- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement** as in Interfaces. `_parse_config` accepts the section `dont_ask`; `Policy.off_machine()` and `limited_to()` keep `dont_ask`.
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: drop the "nothing read this turn" condition; accept any tool name in `[dont_ask]`; skip `describe()` when unasked; let `unasked` apply to `git_push` in the registry. Each must fail a test.
- [ ] **Step 6: Commit** — "Don't-ask switches for low-risk actions, never after something was read"

---

### Task 3: The settings model: fields, the widening table, one change to `policy.toml`

**Files:**
- Create: `core/src/kiri_core/settings.py`
- Test: `core/tests/test_settings.py`

**Interfaces:**
- Consumes: `toml_out`, `Policy.load`, `permissions._parse_config` (through `Policy.load` on a candidate text).
- Produces:
  ```python
  @dataclass(frozen=True)
  class Field:
      id: str            # "assistant.address", "deny.paths", "dont_ask.open_app", "cloud.budget_per_day", "brains.codex.ask", "voice.volume"
      label: str         # "How he addresses you"
      kind: str          # "switch" | "choice" | "number" | "text" | "list" | "folders" | "secret"
      value: Any         # for "secret": "stored, sealed" | "stored, not sealed" | "none"; never the key
      choices: tuple[str, ...] = ()
      help: str = ""     # one line
      asks: str = ""     # one line saying when a change shows a card ("asks when you remove one")

  @dataclass(frozen=True)
  class Section:
      id: str; title: str; fields: tuple[Field, ...]

  @dataclass(frozen=True)
  class Files:           # where the settings live; every path injectable for tests
      policy: Path; cloud: Path; brains: Path; voice: Path; keys: Path

  @dataclass(frozen=True)
  class Planned:
      field: str
      widens: bool
      summary: str                          # "Remove a folder from the local-only list?"
      details: tuple[tuple[str, str], ...]  # ("Setting", label), ("Now", old), ("After", new), ("This lets", what it allows that it did not)
      old: Any; new: Any
      files: tuple[tuple[Path, str], ...]   # each file's whole new text, already read back by its loader

  class SettingsError(PolicyError): code: str   # "unknown_setting" | "bad_value" | "not_allowed" | "unchanged"

  def snapshot(files: Files, home: Path) -> tuple[Section, ...]
  def plan(files: Files, home: Path, field: str, value: Any) -> Planned       # writes nothing
  def write(planned: Planned) -> None                                          # toml_out.write for each file
  def undo(planned: Planned) -> None                                           # toml_out.restore for each file
  ```
- The widening table, as data in `settings.py` (`WIDENS: dict[str, Rule]`, matched by field id with `*` for a brain's name; a field not found is `BOTH`):

  | Rule | Meaning | Fields |
  |---|---|---|
  | `NEVER` | no card | `assistant.address`, `defaults.chat`, every `voice.*` |
  | `ADDED` | card when an entry is added | `assistant.editable`, `cloud.allowed_domains`, `brains.*.modes`, `brains.*.folders` |
  | `REMOVED` | card when an entry is removed | `deny.paths`, `deny.names`, `local_only.paths` |
  | `TURNED_ON` | card for false → true | `dont_ask.*`, `brains.*.local_only` |
  | `RAISED` | card when the number grows, or a limit is taken away | `cloud.budget_per_request`, `cloud.budget_per_day`, `brains.*.budget_per_request` |
  | `LESS_ASKING` | card when moving along always → session → never | `brains.*.ask` |
  | `SET` | card when set or moved to another value; clearing it does not ask | `assistant.notes_file`, `cloud.workspace`, `defaults.cloud`, `defaults.rest`, `brains.*.url` |
  | `BOTH` | card for any change | everything else: `assistant.system_map`, `cloud.default_model`, `cloud.currency`, `cloud.usd_per_unit`, `cloud.timeout_s`, `cloud.sandbox_allow_read`, `brains.*.model`, `brains.*.tools`, `brains.*.timeout_s`, `brains.*.usd_per_mtok_in`, `brains.*.usd_per_mtok_out`, `brains.*.key` |

- This task implements `snapshot`, `plan`, `write`, `undo` for the **policy file** sections: `assistant`, `deny`, `local_only`, `dont_ask`. `plan` reads the file as it is now, changes the one value in the parsed data, writes the candidate text with `toml_out.dumps`, and loads it with `Policy.load(config_path=<a temporary file>)`; a `PolicyError` becomes `SettingsError("bad_value", <the loader's message>)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_snapshot_describes_every_policy_setting(files, home):
    sections = {s.id: s for s in settings.snapshot(files, home)}
    assert {"assistant", "deny", "local_only", "dont_ask"} <= set(sections)
    ids = [f.id for s in sections.values() for f in s.fields]
    assert "assistant.address" in ids and "deny.paths" in ids and [i for i in ids if i.startswith("dont_ask.")] == [f"dont_ask.{t}" for t in DONT_ASK_TOOLS]
    assert all(f.label and f.kind in {"switch", "choice", "number", "text", "list", "folders", "secret"} for s in sections.values() for f in s.fields)
    # the built-in denylist is not in the snapshot's values: deny.paths holds only the owner's additions

@pytest.mark.parametrize(("field", "old", "new", "widens"), [
    ("assistant.address", "sir", "boss", False),
    ("deny.paths", ["~/secret", "~/old"], ["~/secret"], True), ("deny.paths", ["~/secret"], ["~/secret", "~/more"], False),
    ("deny.names", ["*.bak"], [], True), ("local_only.paths", ["~/Vault"], [], True), ("local_only.paths", [], ["~/Vault"], False),
    ("dont_ask.open_app", False, True, True), ("dont_ask.open_app", True, False, False),
    ("assistant.editable", ["~/Vault"], ["~/Vault", "~/Notes"], True), ("assistant.editable", ["~/Vault", "~/Notes"], ["~/Vault"], False),
    ("assistant.notes_file", None, "~/notes.md", True), ("assistant.notes_file", "~/notes.md", None, False), ("assistant.notes_file", "~/a.md", "~/b.md", True),
    ("assistant.system_map", "~/map", "~/other", True), ("assistant.system_map", "~/map", None, True),
])
def test_the_table_says_which_changes_widen(files, home, field, old, new, widens):
    # start from a policy.toml holding `old`, plan `new`: planned.widens is `widens`, planned.old/new are as given,
    # and when it widens the details carry ("Now", ...), ("After", ...) and a "This lets" line

def test_a_field_the_table_does_not_know_asks_in_both_directions():
    assert settings.rule_for("cloud.something_new") is settings.BOTH and settings.rule_for("brains.x.something_new") is settings.BOTH

def test_planning_writes_nothing_and_writing_then_undoing_restores_the_bytes(files, home): ...
def test_a_value_the_loader_would_refuse_is_refused_with_its_reason(files, home):
    # assistant.editable = ["relative/path"]; assistant.address = "x" * 500; dont_ask.open_app = "yes"; deny.paths = "not a list"
    # -> SettingsError("bad_value") and the file is unchanged
def test_an_unknown_setting_and_an_unchanged_value_are_refused(files, home):
    # "dont_ask.git_push", "nosuch.key", "deny" -> unknown_setting; same value as now -> unchanged
def test_a_hand_edit_made_after_the_snapshot_is_kept(files, home):
    # snapshot; then append a [deny] entry to the file by hand; plan + write assistant.address
    # -> the new file has both the new address and the hand-added deny entry
def test_the_built_in_denylist_cannot_be_reached(files, home):
    # planning deny.paths = [] with no owner additions -> unchanged; ~/.ssh is still denied by the loaded policy after any write
```

- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement** the model and the policy sections. `details` values are written with `~/` for the home folder. The "This lets" line comes from a short sentence per field kept beside the table.
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: make `REMOVED` behave as `ADDED`; make an unknown field `NEVER`; skip reading the candidate back through `Policy.load`; plan from a cached copy of the file instead of the file as it is now. Each must fail a test.
- [ ] **Step 6: Commit** — "Settings as described fields, and the table that says which change widens"

---

### Task 4: Cloud and brain settings; adding and removing a brain

**Files:**
- Modify: `core/src/kiri_core/settings.py`, `core/src/kiri_core/brains.py` (a whole-file writer for brains: `brains.dump(brains: Brains) -> str` built on `toml_out.dumps`)
- Test: `core/tests/test_settings.py`

**Interfaces:**
- Consumes: Task 3's model; `CloudConfig.load(home, config_path)`, `Brains.load(config_path, env)`, `brains._settings_of`, `brains.prepare_brain` (the validation of a new brain's settings), `keys.has_key`, `keys.is_sealed`.
- Produces:
  ```python
  def plan_add_brain(files: Files, home: Path, name: str, values: Mapping[str, Any]) -> Planned
      # field "brains.NAME"; widens when the brain is not on this machine (a cloud agent, or location remote)
  def plan_remove_brain(files: Files, home: Path, name: str) -> Planned    # never widens
  ```
  `snapshot` gains the sections `cloud` (every key of `[cloud]`), `defaults` (`chat`, `cloud`, `rest`; choices are the brain names that fit) and one section per brain (`brains.NAME`, with only the keys that brain's kind has; the key's field is `kind="secret"` and its id is `brains.NAME.key_stored`, read-only here). `plan` handles them.
- Refused before any card, as `SettingsError("not_allowed", reason)`: removing the brain that is `defaults.chat`, `defaults.cloud` or `defaults.rest`; a `defaults.chat` that is not on this machine; a `cloud.workspace` that is the home folder, outside it, or a denied place (the loader's own rule); changing a brain's `kind` or `location` (remove it and add it again).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("field", "old", "new", "widens"), [
    ("brains.claude.ask", "always", "session", True), ("brains.claude.ask", "session", "never", True), ("brains.claude.ask", "never", "always", False),
    ("brains.claude.modes", ["read_only"], ["read_only", "full"], True), ("brains.claude.modes", ["read_only", "workspace"], ["read_only"], False),
    ("brains.claude.folders", [], ["~/project"], True), ("brains.claude.folders", ["~/project"], [], False),
    ("brains.claude.local_only", False, True, True), ("brains.claude.local_only", True, False, False),
    ("brains.claude.budget_per_request", 0.5, 1.0, True), ("brains.claude.budget_per_request", 1.0, 0.5, False), ("brains.claude.budget_per_request", 0.5, None, True),
    ("brains.far.url", "https://a.example/v1", "https://b.example/v1", True),
    ("brains.claude.model", "sonnet", "opus", True), ("brains.far.tools", ["files", "git"], ["files"], True), ("brains.claude.timeout_s", 300.0, 60.0, True),
    ("cloud.budget_per_day", 2.0, 5.0, True), ("cloud.budget_per_day", 5.0, 2.0, False),
    ("cloud.allowed_domains", ["a.example"], ["a.example", "b.example"], True), ("cloud.allowed_domains", ["a.example", "b.example"], ["a.example"], False),
    ("cloud.workspace", "~/ws", "~/other", True), ("cloud.usd_per_unit", 1.1, 1.2, True), ("cloud.usd_per_unit", 1.2, 1.1, True), ("cloud.currency", "EUR", "USD", True),
    ("defaults.rest", None, "haiku", True), ("defaults.rest", "haiku", None, False), ("defaults.cloud", "claude", "codex", True), ("defaults.chat", "local", "local2", False),
])
def test_the_table_for_cloud_and_brain_settings(files, home, field, old, new, widens): ...

def test_codex_cannot_be_given_full_mode_and_has_no_budget_field(files, home):
    # brains.codex.modes = [..., "full"] -> bad_value (the loader's message); "brains.codex.budget_per_request" not in the snapshot -> unknown_setting

def test_adding_a_brain(files, home):
    # a local tools brain -> widens False; a remote tools brain, a claude-code brain, a codex brain -> widens True with "This lets" saying data leaves the machine
    # a name that exists, a bad name, an unknown key, a remote brain with a key and http:// -> SettingsError, file unchanged
def test_removing_a_brain_is_refused_for_the_ones_he_depends_on(files, home):
    # chat default, cloud default, rest stand-in -> not_allowed naming the role; another brain -> planned, widens False, and it is gone after write
def test_a_default_chat_brain_must_be_on_this_machine(files, home)
def test_the_key_field_says_only_whether_a_key_is_stored(files, home):
    # with a stored key: value "stored, sealed" or "stored, not sealed"; without: "none"; the key text appears nowhere in snapshot()
def test_the_whole_brains_file_reads_back_as_the_same_brains(files, home):
    # brains.dump(Brains.load(...)) loaded again equals the first, for a file with every kind of brain and every optional key
```

- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** A brain or cloud change rewrites its whole file from the loaded data (`brains.dump`, `toml_out.dumps`); adding a brain goes through `prepare_brain`'s validation and then the same whole-file writer.
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: reverse `LESS_ASKING`; let `RAISED` ignore a limit being removed; allow removing the default chat brain; put the key's text in the snapshot. Each must fail a test.
- [ ] **Step 6: Commit** — "Cloud and brain settings, adding and removing a brain"

---

### Task 5: Voice settings

**Files:**
- Modify: `core/src/kiri_core/settings.py`, `voice/src/kiri_voice/__main__.py`, `voice/src/kiri_voice/service.py`
- Test: `core/tests/test_settings.py`, `voice/tests/test_service.py` (the file that tests `Voice`; use its existing fakes)

**Interfaces:**
- Consumes: the keys and allowed values of `kiri_voice.engines.Config` (read them from that file; the core does not import the voice package: it repeats the keys in a table `VOICE_FIELDS` with the same limits, and a core test loads `voice/src/kiri_voice/engines.py` as a file to check that the two lists of keys agree).
- Produces: the section `voice` in `snapshot` (`sound` choice blips|voice, `blip_pitch` number, `voice` choice of the installed voice names found in `~/.local/share/kiri/voice/` or text when none can be listed, `volume`, `pace`, `expression` numbers, `speak` choice, `wake_word` switch, `microphone` text); all `NEVER` in the table. Voice socket message `{"type": "reload"}` → `{"type": "reloaded"}`: the service reads `voice.toml` again and uses it from the next utterance; a file it cannot read keeps the old settings and answers `{"type": "error", "message": ...}`.

- [ ] **Step 1: Write the failing tests**: every voice field is in the snapshot with its current value; a change is planned with `widens False` and reads back; out-of-range numbers and unknown choices are `bad_value`; the two key lists agree; in `voice/`: `reload` picks up a changed volume and sound, and a broken file changes nothing.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd core && uv run pytest -q` and `cd voice && uv run pytest -q` → pass.
- [ ] **Step 5: Break on purpose**: make `reload` keep the old config silently; drop a key from `VOICE_FIELDS`. Each must fail a test.
- [ ] **Step 6: Commit** — "Voice settings can be read and changed, and the voice service re-reads them"

---

### Task 6: Over the socket: read, change, store a key

**Files:**
- Modify: `core/src/kiri_core/ipc.py`, `core/src/kiri_core/__main__.py`, `docs/ipc-protocol.md`
- Test: `core/tests/test_settings_ipc.py`

**Interfaces:**
- Consumes: `settings.snapshot/plan/write/undo/plan_add_brain/plan_remove_brain`, `keys.save_key/check_name`, `_IpcConfirmer`, `AuditLog.log`.
- Produces (wire, protocol 4):
  - `{"type": "settings_get"}` → `{"type": "settings", "sections": [{"id", "title", "fields": [{"id", "label", "kind", "value", "choices", "help", "asks"}]}]}`
  - `{"type": "settings_set", "field": ID, "value": V}` → (a `confirm_request` first when it widens: `action` "setting", `level` "change") → `{"type": "settings_done", "field": ID, "ok": true, "asked": bool}` followed by a fresh `settings`; or `{"type": "error", "code": "unknown_setting" | "bad_value" | "not_allowed" | "unchanged" | "declined" | "not_applied", "message"}`
  - `{"type": "key_set", "name": NAME, "value": KEY}` → `{"type": "settings_done", "field": "keys.NAME", "ok": true, "asked": false}`; `value` 1 to 512 characters, no control characters.
  - `IpcServer(agent, path, ..., files: settings.Files | None = None, rebuild: Callable[[], Agent] | None = None)`. Without `files` the three messages answer `error not_available`.
- Taking a change into use: after `settings.write`, a voice field sends `reload` to the voice socket (a voice service that is not running is not an error); any other field calls `rebuild()` and swaps the agent, carrying over `history`, the `Context` object, the `RestMode` object and `_local_only_seen`. If `rebuild()` raises, `settings.undo` puts the file back, the old agent stays, and the answer is `error not_applied` with the reason. `__main__.serve` passes `rebuild=build_agent`.
- Audit: `setting_changed` with `field`, `asked`, `old`, `new` (for `key_set`: `field` only); `setting_refused` with `field` and `code` when a card is declined or a change is not applied.

- [ ] **Step 1: Write the failing tests** (server fixture as in `tests/test_menus.py`, with `Files` under `tmp_path` and a `rebuild` that builds an agent from those files)

```python
def test_the_settings_are_listed(served)                       # settings_get -> sections incl. dont_ask, with ids and values
def test_a_change_that_does_not_widen_is_made_at_once(served)   # dont_ask.open_app true->false; assistant.address: no confirm_request, file changed, settings_done asked False, a fresh `settings` follows
def test_a_change_that_widens_asks_and_yes_makes_it(served)     # dont_ask.open_app false->true: confirm_request with Now/After; approved -> file changed, asked True, audit setting_changed
def test_no_makes_nothing_happen(served)                        # declined -> error declined, file bytes identical, audit setting_refused
def test_no_answer_and_a_lost_connection_make_nothing_happen(served)   # confirm timeout (short timeout in the fixture); client closes while the card is open -> file identical
def test_the_change_is_in_use_right_away(served)                # switch dont_ask.add_note on (approve), then a user_message whose scripted model calls add_note -> no confirm_request
def test_the_conversation_survives_a_change(served)             # history before == history after; the current folder too
def test_a_change_that_cannot_be_taken_into_use_is_put_back(served, monkeypatch)   # rebuild raises -> error not_applied, file bytes identical to before, the server still answers
def test_bad_requests_are_refused_without_side_effects(served)  # unknown field, wrong value type, extra field, missing value, a field id of 5000 chars
def test_a_key_is_stored_and_never_comes_back(served, tmp_path):
    # key_set name "venice" value "sk-not-a-real-key-123": settings_done; keys.has_key true; the text "sk-not-a-real-key-123"
    # is in no message received afterwards (settings_get included), not in the audit file, not in the server's captured log
@pytest.mark.parametrize("bad", [{"name": "venice", "value": ""}, {"name": "venice", "value": "x" * 513}, {"name": "venice", "value": "a\nb"},
                                 {"name": "Bad Name", "value": "k"}, {"name": "venice", "value": "k", "extra": 1}, {"name": "venice"}])
def test_a_bad_key_message_is_refused_and_the_value_is_not_echoed(served, bad)     # error; "value" text absent from the error and the audit
def test_settings_messages_are_refused_on_the_notice_socket(served)               # settings_set and key_set sent to kiri-notify.sock -> error, nothing changes
def test_no_tool_can_change_a_setting(agent)                    # no tool in build_registry(...) has "setting" or "key" in its name; the registry's tools are exactly today's list
def test_without_settings_files_the_messages_say_so(start)      # IpcServer without `files` -> error not_available
```

- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** The three message models are strict (`extra="forbid"`); `key_set`'s validation error must be built without the value (catch the validation error for this type before the generic `bad_message` path, which may quote input). Bump `PROTOCOL` to 4 and `avatar/src/protocol.rs` `VERSION` with it (the avatar's hello check) in Task 8.
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: write before asking; skip `undo` when `rebuild` fails; log the key's value; accept `settings_set` on the notice socket; treat a declined card as yes. Each must fail a test.
- [ ] **Step 6: Commit** — "Protocol 4: settings can be read and changed from the avatar, with a card when a change widens"

---

### Task 7: `/brain add` and `/brain remove` from the chat box

**Files:**
- Modify: `core/src/kiri_core/commands.py`, `core/src/kiri_core/menus.py`, `core/src/kiri_core/ipc.py` (route these two through the card), `core/src/kiri_core/guide.md`
- Test: `core/tests/test_menus.py`, `core/tests/test_settings_ipc.py`

**Interfaces:**
- Consumes: `settings.plan_add_brain`, `settings.plan_remove_brain`, Task 6's confirm-write-rebuild path (factor it into `IpcServer._apply(link, planned) -> bool` and use it for all three).
- Produces: the one-line forms
  `/brain add --kind tools --url URL [--model M] [--key KEYNAME] NAME`, `/brain add --kind claude-code [--model M] [--modes a,b] NAME`, `/brain add --kind codex [--model M] NAME`, `/brain remove NAME`;
  `commands.parse_brain_add(line) -> tuple[str, dict] | None` (name and settings; `shlex`; options first, the name last; `location` is worked out from the URL as today).
  Adding always shows a card with the block that will be written (as the terminal's `/brain add` does today); removing shows a card too. The terminal's question-by-question `/brain add` keeps working.
- Menus: `/brain` gets two fixed last rows, `add a brain` (`more: "/brain add"`) and `remove a brain` (`more: "/brain remove"`). `/brain add` → menu `ADD A BRAIN` with three rows that `fill`: `/brain add --kind tools --url `, `/brain add --kind claude-code `, `/brain add --kind codex `. `/brain remove` → one row per brain that may be removed (`run: "/brain remove NAME"`), none for the ones he depends on.

- [ ] **Step 1: Write the failing tests**: the parse of each form, including a URL and a name with odd characters and a missing name; the menus above; over the socket: add a codex brain → card → yes → it is in `/brain`'s menu and in the file; no → not there; remove → card → gone; removing the default chat brain → the refusal text, no card.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** Update the guide's "Creating a brain" part: the one-line form and the picker.
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: write the brain before the card is answered; offer the default chat brain for removal. Each must fail a test.
- [ ] **Step 6: Commit** — "Brains can be added and removed from the chat box"

---

### Task 8: `/brain key NAME` in the chat box: a masked field

**Files:**
- Modify: `avatar/src/protocol.rs`, `avatar/src/chat.rs`, `core/src/kiri_core/guide.md`, `docs/DECISIONS.md`, `README.md` (the control panel row: "part 2 of 5 done")
- Test: in `avatar/src/protocol.rs`

**Interfaces:**
- Consumes: Task 6's `key_set` and `settings_done`.
- Produces:
  ```rust
  pub const VERSION: u32 = 4;
  ToCore::KeySet { name: String, value: String }             // {"type":"key_set","name":..,"value":..}
  FromCore::SettingsDone { field: String, ok: bool }           // other fields ignored
  pub fn key_command(entry: &str) -> Option<String>            // "/brain key venice" -> Some("venice"); a name is [a-z][a-z0-9_-]{0,31}
  pub fn key_value(typed: &str) -> Option<String>              // trimmed; None when empty, over 512 characters, or with a control character
  ```
- Behaviour in `chat.rs`: Enter on `/brain key NAME` sends nothing. The entry becomes a masked field (`set_visibility(false)`, placeholder `Paste the key for NAME · Enter stores it · Esc cancels`), suggestions and the picker are off, and a grey line in the log says `Key for NAME: type or paste it below.` The next Enter sends `KeySet`, clears the entry, and puts it back to normal; Esc cancels the same way. The key is never added to the log or to the up-arrow input history, and the line `/brain key NAME` itself is. `SettingsDone` for `keys.NAME` adds the line `Key NAME: stored.`; an `error` shows as errors do. A masked entry that loses the connection or the chat box closing clears itself.

- [ ] **Step 1: Write the failing tests**

```rust
#[test] fn the_key_command_is_recognised_and_nothing_else_is() {
    assert_eq!(key_command("/brain key venice"), Some("venice".into()));
    assert_eq!(key_command("  /brain key my-key_2  "), Some("my-key_2".into()));
    for other in ["/brain key", "/brain key Bad Name", "/brain key a b", "/brain keys x", "/brain venice", "brain key x", "/brain key ../x"] { assert_eq!(key_command(other), None, "{other}"); }
}
#[test] fn a_key_is_sent_whole_and_a_bad_one_is_not_sent() {
    assert_eq!(key_value("  sk-not-real-123  "), Some("sk-not-real-123".into()));
    for bad in ["", "   ", "a\nb", "a\tb", &"x".repeat(513)] { assert_eq!(key_value(bad), None); }
    assert_eq!(ToCore::KeySet { name: "venice".into(), value: "k".into() }.line(), "{\"type\":\"key_set\",\"name\":\"venice\",\"value\":\"k\"}\n");
}
#[test] fn settings_done_is_understood() { /* {"type":"settings_done","field":"keys.venice","ok":true,"asked":false} */ }
```

- [ ] **Step 2: Run and see them fail.** `cd avatar && cargo test` → compile errors.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cargo test && cargo clippy --release && cargo build --release` → pass, no warnings; `cd core && uv run pytest -q` → pass.
- [ ] **Step 5: Break on purpose**: accept a name with a space in `key_command`; accept an empty key. Each must fail a test.
- [ ] **Step 6: Live check** (services stopped for the scripted part, restarted after; a fake key only, and a key name made for the test that is removed again at the end by deleting its `.cred` file by its absolute path):
  - by script over the socket: `settings_get`; switch `dont_ask.open_app` off (no card), on (card, answer yes), check `policy.toml`, `policy.toml.bak` and `policy.toml.by-hand`; then put the owner's file back exactly (`policy.toml.by-hand` → `policy.toml`) so that nothing of theirs is changed by the test;
  - `key_set` with the fake key; confirm it is sealed and that the text is in no log;
  - by screenshot: the masked field after `--say "/brain key kiri-test"`.
  Report what could not be done without key presses.
- [ ] **Step 7: Docs and commit.** `guide.md`: a "Settings" paragraph on the switches (which tools, the one exception after reading) and on storing a key from the chat box. `DECISIONS.md`: the table as data with `BOTH` as the default; changes validated by reading the candidate file back with the loader; the agent rebuilt from the files after a change (why: many objects hold the policy, and one path from files to a running agent already exists and is tested); "don't ask" never after a tool result in the same turn (principle 6); comments are not kept, the hand-written file is kept once.

```bash
git add avatar/src/protocol.rs avatar/src/chat.rs core/src/kiri_core/guide.md docs/DECISIONS.md docs/ipc-protocol.md README.md
git commit -m "A key can be stored from the chat box, in a masked field"
```
