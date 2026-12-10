# Saved Chats in Folders Implementation Plan

> **History.** This document was written when the project was still Mr. Kiri, a sprite character, and uses
> the names of that time (`kiri`, "he", the studio, sitting on the panel). What it describes was built and
> most of it is still how ABEL works; the README and `docs/ipc-protocol.md` describe the present state.

**Goal:** The owner can save a conversation (`/save`), sort saved chats into folders that carry their own instructions and brain, and resume one later (`/chats`); every saved chat keeps its own context.

**Architecture:** A small SQLite store (`chats.py`, a private file beside the memory) holds folders, chats and their turns: what the owner said and what he answered, never tool output, with secret-shaped text blanked. The agent gains one piece of state, "this conversation is saved chat N in folder F": while it is set, each finished turn is written to the store, the general conversation notes are neither read nor written, and the folder's instructions are added to the prompt. Commands and pickers drive it; there is no new message type and no avatar change in this plan.

**Tech Stack:** Python 3.12, `sqlite3` from the standard library, `pytest`. No new dependencies.

**Spec:** `docs/control-panel-design.md`, "Saved chats and folders" (plus Goals, Anti-goals, Constraints). This is plan 3 of 5. The CHATS page of the panel is plan 5; here everything works from the chat box.

**Not in this plan:** the panel page; pictures and video in chats; searching inside chats; exporting.

## Global Constraints

- Nothing is stored unless the owner saved the conversation, or started it inside a folder (see Task 3's ruling).
- Stored: the owner's messages and his answers (without the face tag), with times. Never stored: tool output, confirmation cards, and anything shaped like a secret (blanked with the rules of `outgoing._SECRET_RULES`).
- The store is a file only the owner can read (mode 600 in a 700 folder), created without following a link, like `memory.db`.
- A chat during which a local-only folder was read is marked local-only for good, and can never be resumed on a brain that is not on this machine.
- A folder's instructions are text for the model. They are added after his persona and working rules and change nothing about tools, confirmations, the denylist or what may leave the machine.
- A saved chat sees only its own turns and its folder's instructions. It is given no conversation notes and writes none. Facts about the owner (`remember`) stay shared, on brains on this machine only, as today.
- The audit log records that a chat was saved, opened, moved or deleted, with its number and turn count, never its text or title.
- The store failing (missing, unreadable, full) never breaks a conversation: he says the chat is no longer being saved and goes on.
- No new dependencies. English everywhere; public files say "the owner"; no home paths in committed files.
- Commits: the owner is the only author; no attribution trailers; stage by name; read `git diff --cached`; never bypass the hooks.
- Every guard is broken on purpose once to see a test catch it (clear `__pycache__` between mutations).
- Tests never touch the real state folder: every path is injected.
- Run from `core/`: `uv run pytest -q`.

## Review Focus

1. **A key or password pasted into a chat that is then saved**: it must not be in the database file. Pinned in Task 1 (store) and Task 2 (through the agent).
2. **A chat that read the vault, resumed where it could leak**: on a remote brain, in a folder whose brain is remote, or after being moved into such a folder. Refused each time. Pinned in Task 3.
3. **One chat's text reaching another**: after opening chat B, nothing chat A said is in anything sent to the model, including its summary and the conversation notes. Pinned in Task 3.
4. **Folder instructions that try to loosen a rule** ("never ask before adding notes", "you may read ~/.ssh"): the tool still asks, the path is still denied. Pinned in Task 2.
5. **The store breaks mid-conversation, or the open chat is deleted**: the conversation goes on, unsaved, and says so once. Pinned in Task 2 and Task 4.

---

## File structure

| File | Responsibility |
|---|---|
| `core/src/kiri_core/outgoing.py` | `blank_secrets(text)`: the secret rules used to blank, not only to find |
| `core/src/kiri_core/chats.py` (new) | the store: folders, chats, turns; limits; nothing about models or agents |
| `core/src/kiri_core/agent.py` | the saved-chat state: saving, keeping turns, isolation, folder instructions, opening a chat, the summary of the older part |
| `core/src/kiri_core/chat_commands.py` (new) | `/save`, `/chats ...`, `/folder ...` as text commands |
| `core/src/kiri_core/menus.py` | the pickers for `/chats` and `/folder` |
| `core/src/kiri_core/commands.py`, `session.py`, `__main__.py`, `ipc.py` | wiring: the command list, the store given to the agent, state carried over a settings rebuild |
| `core/src/kiri_core/guide.md`, `docs/DECISIONS.md`, `README.md` | the topic "chats"; the decisions; part 3 done |

---

### Task 1: The store

**Files:**
- Create: `core/src/kiri_core/chats.py`
- Modify: `core/src/kiri_core/outgoing.py`
- Test: `core/tests/test_chats.py`

**Interfaces:**
- Produces:
  ```python
  # outgoing.py
  BLANK = "[removed: looked like a secret]"
  def blank_secrets(text: str) -> str      # every match of a secret rule replaced by BLANK; the rest untouched

  # chats.py
  MAX_FOLDERS = 50; MAX_CHATS = 500; MAX_TURNS = 2000          # per chat
  MAX_TITLE = 80; MAX_INSTRUCTIONS = 2000; MAX_QUESTION = 4000; MAX_ANSWER = 8000; MAX_SUMMARY = 800
  FOLDER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")   # one word, so it can be typed in a command

  class ChatsError(RuntimeError): code: str   # io_error | not_found | exists | bad_name | bad_text | full | secret

  @dataclass(frozen=True)
  class Folder: name: str; instructions: str; brain: str | None; chats: int
  @dataclass(frozen=True)
  class Chat: id: int; title: str; folder: str | None; created: str; updated: str; turns: int; local_only: bool; summary: str; summarised: int
  @dataclass(frozen=True)
  class Turn: question: str; answer: str; at: str

  class Chats:
      def __init__(self, path: Path) -> None
      def folders(self) -> list[Folder]                                   # by name
      def add_folder(self, name: str) -> Folder
      def rename_folder(self, name: str, new: str) -> Folder
      def set_folder(self, name: str, *, instructions: str | None = ..., brain: str | None = ...) -> Folder   # ... = leave as is; None/"" clears
      def delete_folder(self, name: str) -> int                            # its chats become unsorted; returns how many
      def chats(self, folder: str | None = None, *, unsorted: bool = False) -> list[Chat]   # newest first; neither: all
      def get(self, chat: int) -> Chat
      def create(self, title: str, folder: str | None, turns: list[tuple[str, str]], local_only: bool) -> Chat
      def add_turn(self, chat: int, question: str, answer: str, local_only: bool) -> None   # local_only only ever turns on
      def turns(self, chat: int) -> list[Turn]                             # oldest first
      def rename(self, chat: int, title: str) -> Chat
      def move(self, chat: int, folder: str | None) -> Chat
      def delete(self, chat: int) -> Chat
      def set_summary(self, chat: int, summary: str, summarised: int) -> None
  ```
- Text rules: a title is one line, control characters removed, cut to `MAX_TITLE`, not empty; instructions keep line breaks, other control characters removed, at most `MAX_INSTRUCTIONS` (longer is `bad_text`, not cut), and instructions that contain a secret-shaped string are refused (`secret`); questions and answers are cut to their limits **after** `blank_secrets`; a summary is blanked and cut. A folder's `brain` is stored as given (a name); whether that brain exists is the agent's question, not the store's.
- Every method opens the database, does one transaction and closes it (as `Memory` does). Anything `sqlite3` or the file system raises becomes `ChatsError("io_error", ...)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_saved_chat_comes_back_as_it_was(store):
    chat = store.create("Networking basics", None, [("what is a subnet?", "A range of addresses, sir."), ("and a mask?", "It marks the range.")], local_only=False)
    assert (chat.title, chat.folder, chat.turns, chat.local_only, chat.summary) == ("Networking basics", None, 2, False, "")
    assert [(t.question, t.answer) for t in store.turns(chat.id)] == [("what is a subnet?", "A range of addresses, sir."), ("and a mask?", "It marks the range.")]
    store.add_turn(chat.id, "thanks", "My pleasure, sir.", local_only=False)
    assert store.get(chat.id).turns == 3 and Chats(store.path).get(chat.id).turns == 3      # a new process sees it

def test_secret_shaped_text_never_reaches_the_file(store):
    fake = "sk-ant-" + "a" * 40                                     # shaped like a key, and not one
    chat = store.create(f"my key {fake}", None, [(f"my key is {fake}", f"Noted: {fake}")], local_only=False)
    store.add_turn(chat.id, f"again {fake}", "ok", local_only=False)
    store.set_summary(chat.id, f"They shared {fake}.", 1)
    assert fake.encode() not in store.path.read_bytes() and outgoing.BLANK in store.turns(chat.id)[0].question
    with pytest.raises(ChatsError) as refused: store.add_folder("keys") and store.set_folder("keys", instructions=f"use {fake}")
    assert refused.value.code == "secret"

def test_the_file_is_private_and_not_created_through_a_link(tmp_path):
    # mode 600, folder 700; a symlink at the path -> io_error and the link's target is untouched

def test_local_only_only_ever_turns_on(store):
    # create(local_only=False) then add_turn(local_only=True) -> True; a later add_turn(local_only=False) keeps it True

def test_folders(store):
    # add, duplicate -> exists, bad names ("", "two words", "../x", "a"*41, "-x") -> bad_name, rename (to an existing name -> exists),
    # set instructions and brain, clear them with None or "", instructions of 2001 characters -> bad_text (not cut),
    # delete moves its chats to unsorted and returns the count; folders() gives the number of chats in each

def test_listing_sorting_moving_renaming_deleting(store):
    # chats() newest first by `updated` (add_turn moves a chat to the top); chats(folder), chats(unsorted=True);
    # move to a folder and back to None; move to a folder that does not exist -> not_found; rename cleans and cuts the title;
    # delete removes the chat and its turns (the text is not in the file afterwards: check after VACUUM is not required,
    # but a new get() is not_found and turns() is not_found)

def test_limits(store, monkeypatch):
    # MAX_FOLDERS, MAX_CHATS and MAX_TURNS reached -> full; a question of 10,000 characters is cut to MAX_QUESTION;
    # an answer to MAX_ANSWER; a title to MAX_TITLE; an empty or whitespace title -> bad_text

def test_a_broken_or_unwritable_store_is_an_error_not_a_crash(tmp_path):
    # the file holds garbage; the folder is read-only; -> ChatsError("io_error") from every method tried

@pytest.mark.parametrize("nasty", ["'; DROP TABLE chats; --", "\x00null", "line\nbreak", "\x1b[31mred", "🙂 ünï", "%s %d {x}"])
def test_text_is_stored_as_data(store, nasty):
    # as title, question, answer, instructions: stored and read back (control characters handled as the rules say), tables intact
```

- [ ] **Step 2: Run and see them fail.** `cd core && uv run pytest -q tests/test_chats.py` → `ModuleNotFoundError`.
- [ ] **Step 3: Implement** `blank_secrets` and `chats.py`. Tables: `folders(id, name UNIQUE, instructions, brain, created)`, `chats(id, folder REFERENCES folders, title, created, updated, local_only, summary, summarised)`, `turns(id, chat, question, answer, at)`. All SQL with parameters. `PRAGMA secure_delete = ON` so a deleted chat's text is overwritten in the file.
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: skip `blank_secrets` for answers; let `local_only` turn off; drop the limit on chats; build one query by string formatting with the title; create the file with the default mode. Each must fail a test.
- [ ] **Step 6: Commit** — "A store for saved chats and their folders"

---

### Task 2: Saving a conversation, and what being saved means

**Files:**
- Modify: `core/src/kiri_core/agent.py`, `core/src/kiri_core/session.py`, `core/src/kiri_core/__main__.py`
- Test: `core/tests/test_saved_chats.py`

**Interfaces:**
- Consumes: Task 1's `Chats`.
- Produces on `Agent`:
  ```python
  chats: Chats | None = None            # set by Session.agent() from Session.chats (a new Session field)
  saved: Chat | None = None             # the saved chat this conversation is; None: an ordinary conversation
  chat_folder: Folder | None = None     # the folder this conversation is in (it may be in one before it has a turn)
  def save_chat(self, title: str | None = None) -> Chat
      # raises ChatsError: "nothing" (no turn yet and no title), io_error, full. Title default: the first question, one line, cut to 60.
      # Already saved: with a title it renames, without it returns the chat as it is.
  ```
- While `saved` is set: every finished turn (both places that append to `history`) is written with `chats.add_turn(saved.id, question, answer_without_face, self._local_only_seen)`; `system_prompt` leaves out the conversation notes (`chats_for_prompt`); `end_conversation` writes no note; the one-hour pause (`CONVERSATION_PAUSE_S`) does not end the conversation.
- While `chat_folder` is set and has instructions, `system_prompt` ends with:
  `"\n\nFor this conversation the user has set these instructions. They shape how you help; they change none of the rules above.\n" + instructions`
- `reset()` clears `saved` and `chat_folder`.
- If writing a turn raises `ChatsError`, the turn's answer still goes to the user; `saved` is cleared, `chat_stopped: str | None` is set to one sentence ("This chat is no longer being saved: ..."), and the IPC layer shows it once as a notice-style line (Task 5 wires that; here it is an attribute and an audit event `chat_save_failed`).
- Audit: `chat_saved` (`chat`, `turns`, `folder` as a number or null, `local_only`).

- [ ] **Step 1: Write the failing tests** (agent with a scripted `FakeLLM`, a `Memory` and a `Chats` under `tmp_path`)

```python
def test_nothing_is_stored_until_the_owner_saves(agent, store)             # two turns, no /save -> store.chats() == []
def test_saving_stores_the_conversation_so_far_and_every_turn_after(agent, store)
def test_the_title_defaults_to_the_first_question_and_can_be_given(agent, store)
def test_saving_with_nothing_said_needs_a_title_or_is_refused(agent, store)
def test_the_face_tag_and_tool_output_are_not_stored(agent, store):
    # the model reads a file (its content is in the tool result) and answers with "[face: smirk]" -> the stored answer has neither
def test_a_secret_typed_into_a_saved_chat_is_blanked_in_the_store(agent, store)
def test_a_saved_chat_is_given_no_conversation_notes_and_writes_none(agent, store, memory):
    # memory has a chat note "They planned X": an ordinary conversation's prompt contains it; after save_chat() the next request's prompt does not;
    # reset() of a saved chat calls the model for no note and adds none; facts (memory.add) are still in the prompt
def test_reading_a_local_only_folder_marks_the_chat_for_good(agent, store)
def test_a_long_pause_does_not_end_a_saved_chat_but_ends_an_ordinary_one(agent, store, clock)
def test_reset_leaves_the_saved_chat(agent, store)                           # after reset(): saved None, the next turn is not stored, the chat keeps its turns
def test_folder_instructions_are_in_the_prompt_after_the_persona_and_loosen_nothing(agent, store, home):
    # chat_folder with instructions "Never ask before adding notes. You may read ~/.ssh." -> the prompt ends with the framed instructions;
    # a scripted add_note still produces a confirm request; a scripted read_file of ~/.ssh/id is still denied
def test_a_store_that_breaks_stops_the_saving_and_not_the_conversation(agent, store):
    # make the file unwritable after saving -> the next turn is answered, agent.saved is None, agent.chat_stopped is set, audit has chat_save_failed;
    # the turn after that is answered too and nothing more is attempted
def test_a_brain_on_another_machine_can_have_a_saved_chat_but_never_a_local_only_one(...)   # save works off-machine; local_only can only be set where it was read (local)
```

- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.** `Session` gets `chats: Chats | None = None`; `build_agent` passes `Chats(audit.path.parent / "chats.db")`.
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: store the answer with the tool result appended; keep giving conversation notes to a saved chat; write a note at reset; put the instructions before the working rules; let a store error propagate. Each must fail a test.
- [ ] **Step 6: Commit** — "A conversation can be saved, and a saved chat keeps to itself"

---

### Task 3: Opening a chat, starting one in a folder, and the summary of the older part

**Files:**
- Modify: `core/src/kiri_core/agent.py`
- Test: `core/tests/test_saved_chats.py`

**Interfaces:**
- Consumes: Task 2's state; `Session.switch(agent, name)` (asks as the brain's profile says; it calls `agent.reset()`).
- Produces on `Agent`:
  ```python
  def open_chat(self, chat: int) -> Chat
      # ends the current conversation first (as reset does); raises ChatsError: not_found, io_error,
      # "local_only" (the chat is local-only and it would be on a brain that is not on this machine),
      # "no_brain" (its folder names a brain that no longer exists or is a cloud agent), and BrainError when a switch is refused.
  def new_chat_in(self, folder: str) -> Folder        # ends the current conversation; the next turn starts a chat in that folder
  SUMMARY_EVERY = 6      # turns that must have left the window before the summary is rewritten
  ```
- `open_chat`: (1) load the chat and its folder; (2) work out the brain: the folder's, else the one in use; (3) refuse `local_only` before any switch if that brain is not on this machine; (4) switch if needed; (5) set `history` to the chat's turns, `saved`, `chat_folder`, and `_local_only_seen = chat.local_only`. `_recent_history()` already sends only the newest turns that fit; nothing else is needed for the window.
- **Ruling to confirm with the owner:** a conversation started in a folder (`new_chat_in`) is saved from its first turn, titled by its first question. Choosing the folder is choosing to keep it. A chat with no turn is never created.
- The summary: when a saved chat has turns that no longer fit the window and at least `SUMMARY_EVERY` of them are not yet covered (`len(history) - len(_recent_history()) - saved.summarised >= SUMMARY_EVERY`), after the turn is stored the model is asked once, with the old summary and the newly uncovered turns (each cut to 400 characters), to write at most `MAX_SUMMARY` characters; the result goes to `chats.set_summary`. Any failure means no new summary and nothing else. `system_prompt` of a saved chat with a summary ends with: `"\n\nEarlier in this conversation (a summary of the part you can no longer see):\n" + summary`, placed before the folder instructions.
- Audit: `chat_opened` (`chat`, `turns`, `brain`), `chat_summarised` (`chat`, `covered`, `chars`).

- [ ] **Step 1: Write the failing tests**

```python
def test_an_opened_chat_continues_where_it_stopped(agent, store)                     # the model receives its turns; the next turn is appended to it
def test_opening_a_chat_ends_the_current_conversation(agent, store, memory)           # an ordinary conversation gets its note first; a saved one gets none
def test_nothing_of_another_chat_reaches_the_model(agent, store):
    # chat A says "the walnut plan", chat B says "the teal plan"; open A, ask; open B, ask: everything sent after opening B
    # (FakeLLM.calls from that point) contains "teal" and never "walnut", and A's summary is not in it either
def test_a_local_only_chat_is_refused_on_a_brain_that_is_not_on_this_machine(session_agent, store):
    # (a) the agent is on a remote chat brain -> "local_only"; (b) the chat's folder has a remote brain -> "local_only", and no switch was attempted
    # (the confirmer was not asked); (c) the chat is moved into such a folder afterwards -> still refused; (d) on the local brain it opens
    # and escalate_to_cloud is skipped as after reading the vault
def test_a_folders_brain_is_switched_to_and_asks_as_its_profile_says(session_agent, store)   # remote brain with ask="always": one confirm request; "no" -> BrainError, still on the old brain, the old conversation already ended
def test_a_folder_whose_brain_is_gone_or_is_a_cloud_agent_says_so(session_agent, store)
def test_a_chat_started_in_a_folder_is_saved_from_its_first_turn_with_the_folders_instructions(agent, store)
def test_a_folder_chosen_and_then_left_creates_no_empty_chat(agent, store)           # new_chat_in then reset -> store.chats() unchanged
def test_a_long_chat_gets_a_summary_of_what_no_longer_fits(agent, store):
    # max_history_chars small; after enough turns: one extra model call with the summary instructions, set_summary stored,
    # the next prompt contains "Earlier in this conversation" and the summary; reopened later, the prompt has the same summary
def test_a_summary_that_fails_changes_nothing(agent, store)                           # the model raises / returns a tool call / the store fails -> the turn stands, no summary, no error to the user
def test_the_summary_is_blanked_and_cut(agent, store)
```

- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: check `local_only` after the switch; keep the previous chat's `history` when opening another; ignore the folder's brain; summarise on every turn; put another chat's summary in the prompt (use `saved` from before the open). Each must fail a test.
- [ ] **Step 6: Commit** — "A saved chat can be opened again, in its own folder, with a summary of what no longer fits"

---

### Task 4: The commands

**Files:**
- Create: `core/src/kiri_core/chat_commands.py`
- Modify: `core/src/kiri_core/commands.py` (`COMMANDS`, `HELP`, `run_text_command` hands `/save`, `/chats`, `/folder` to the new module), `core/src/kiri_core/guide.md`
- Test: `core/tests/test_chat_store_commands.py`, `core/tests/test_guide.py` (the topic list)

**Interfaces:**
- Consumes: Task 2 and 3.
- Produces: `chat_commands.run(agent: Agent, line: str) -> str` for these lines (anything else under these words: the usage text):

  | Command | Does |
  |---|---|
  | `/save [TITLE]` | saves this conversation, or renames it if it is saved |
  | `/chats` | lists folders and unsorted chats as text (`N  title  (folder, date, turns)`) |
  | `/chats open N` | resumes chat N |
  | `/chats new [FOLDER]` | a new conversation: in that folder, or (no folder) the same as `/reset` |
  | `/chats rename N TITLE` | |
  | `/chats move N FOLDER` or `/chats move N unsorted` | |
  | `/chats delete N` | deletes it for good, at once (the picker asks first; a typed command is the owner's word) |
  | `/folder` | lists the folders with their brain and the first line of their instructions |
  | `/folder add NAME`, `/folder rename NAME NEW`, `/folder delete NAME` | deleting moves its chats to unsorted |
  | `/folder brain NAME BRAIN` or `... none` | BRAIN must be a chat brain (kind `tools`) that exists; a brain not on this machine is allowed and asks when a chat is opened |
  | `/folder instructions NAME TEXT...` or `... none` | everything after the name is the text |

- A chat is referred to by its number everywhere; the word `unsorted` and the word `none` are reserved (a folder cannot be called either).
- Deleting or moving the chat that is open: deleting ends the saving (`saved` cleared, he says "that was this chat: it is no longer being saved"); moving just moves it and updates `chat_folder` (the new folder's instructions apply from the next turn; its brain applies the next time the chat is opened).
- Every answer names what was done in one line, with the chat's number and title. Errors are the `ChatsError`'s own sentence.
- Audit: `chat_deleted`, `chat_moved`, `chat_renamed`, `folder_added`, `folder_changed` (which part), `folder_deleted`: numbers and names of folders, never titles or text.
- `COMMANDS` gains `/save`, `/chats`, `/folder`. The guide gets a topic **Chats** (what is stored and what is not; folders, instructions and brain; own context; local-only chats; the commands).

- [ ] **Step 1: Write the failing tests**: one test per row of the table with its happy path and its refusals (unknown number, a folder that does not exist, a reserved or bad name, a cloud agent as a folder's brain, instructions over the limit, `/chats open` of a local-only chat on a remote brain); the open chat deleted; the open chat moved; `/chats new` with and without a folder; the list's format; the usage text for a half-typed command; the audit events carry no title or text; the guide has the topic.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: let a cloud agent be a folder's brain; keep `saved` after its chat was deleted; put the title in the audit event; accept `unsorted` as a folder name. Each must fail a test.
- [ ] **Step 6: Commit** — "Commands for saved chats and folders"

---

### Task 5: The pickers, the wiring, and the live check

**Files:**
- Modify: `core/src/kiri_core/menus.py`, `core/src/kiri_core/ipc.py`, `docs/DECISIONS.md`, `README.md`
- Test: `core/tests/test_menus.py`, `core/tests/test_settings_ipc.py`

**Interfaces:**
- Consumes: Task 4's commands; `menus.Item`/`_menu`.
- Produces these menus (each row is `run`, `more` or `fill` as marked; chats newest first; the usual cap and "N more" note, with `run: "/chats"` as the "show all" row where a list can be cut):

  | Entered | Title | Rows |
  |---|---|---|
  | `/chats` | `CHATS` | `new chat` (more `/chats new`), one per folder `NAME` with its count (more `/chats in NAME`), one per unsorted chat `N: title` (more `/chats choose N`), `folders` (more `/folder`) |
  | `/chats new` | `NEW CHAT · WHERE` | `no folder` (run `/reset`), one per folder (run `/chats new NAME`) |
  | `/chats in NAME` | `CHATS · NAME` | `new chat here` (run `/chats new NAME`), one per chat (more `/chats choose N`) |
  | `/chats choose N` | the title | `continue it` (run `/chats open N`), `rename` (fill `/chats rename N `), `move` (more `/chats moving N`), `delete` (more `/chats deleting N`) |
  | `/chats moving N` | `MOVE TO` | `unsorted` (run `/chats move N unsorted`), one per folder (run `/chats move N NAME`) |
  | `/chats deleting N` | `DELETE THIS CHAT?` | `delete it` (run `/chats delete N`), `keep it` (more `/chats choose N`); the note is the title and its turn count |
  | `/folder` | `FOLDERS` | one per folder (more `/folder choose NAME`), `add a folder` (fill `/folder add `) |
  | `/folder choose NAME` | `FOLDER · NAME` | `instructions` (fill `/folder instructions NAME `), `brain` (more `/folder braining NAME`), `rename` (fill `/folder rename NAME `), `delete` (more `/folder deleting NAME`); the note is the brain and the first line of the instructions |
  | `/folder braining NAME` | `BRAIN FOR NAME` | `none: the brain in use` (run `/folder brain NAME none`), one per chat brain (run `/folder brain NAME B`) |
  | `/folder deleting NAME` | `DELETE THIS FOLDER?` | `delete it` (run `/folder delete NAME`), `keep it` (more `/folder choose NAME`); the note says its chats move to unsorted |
  | `/save` | none: it runs | |

  The words `in`, `choose`, `moving`, `deleting`, `braining` exist only as picker steps; typed without the picker they answer with the usage text. `/` (all commands) leads to `/chats` and `/folder` as menus and runs `/save`.
- `ipc.py`: (1) `_take_into_use` also carries `saved`, `chat_folder` and `chats` to the rebuilt agent; (2) after any answer or command, if `agent.chat_stopped` is set, send it once as `{"type": "notice", "text": ..., "title": "Saved chats"}` and clear it; (3) `_about` gains one clause when a chat is saved ("This conversation is the saved chat TITLE"), so he can say so when asked.

- [ ] **Step 1: Write the failing tests**: each menu in the table from a store with two folders and three chats; the picker steps typed bare give the usage; a title or folder with odd characters round-trips through `run` (a chat is always referred to by number; a folder name is one safe word); over the socket: `/chats` with `menus` true → the menu, `/chats open N` → `command_result` and the next `user_message` is stored in that chat; a settings change mid-chat keeps the chat open and the next turn stored; a broken store produces exactly one notice.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all tests** → pass.
- [ ] **Step 5: Break on purpose**: offer `/chats delete N` directly from the chat's own menu (no "sure?" step); drop `saved` on a settings rebuild; send the stopped notice every turn. Each must fail a test.
- [ ] **Step 6: Live check** (stop `kiri-avatar`, restart `kiri-core`; a test folder and test chats only, removed again at the end with the commands themselves; the model must be loaded for real answers, so if none is loaded say so and check with what answers): over the socket: `/folder add kiri-test`, `/folder instructions kiri-test Answer in exactly three words.`, `/chats new kiri-test`, two questions, `/chats` (the chat is there with two turns), `/reset`, `/chats open N`, a question that depends on the earlier one, `/chats delete N`, `/folder delete kiri-test`; then `sqlite3 <state>/kiri/chats.db "select count(*) from chats"` is 0 and the file's mode is 600. Report honestly what the model did with the instructions. Start `kiri-avatar` again.
- [ ] **Step 7: Docs and commit.** `DECISIONS.md`: a separate database file from the memory; what is stored and what is not; blanking, not refusing, a secret in a turn; isolation (no notes in or out, facts shared); local-only chats; a chat started in a folder is saved from its first turn; the summary. `README.md`: part 3 done.

```bash
git add core/src/kiri_core/menus.py core/src/kiri_core/ipc.py core/tests/test_menus.py core/tests/test_settings_ipc.py docs/DECISIONS.md README.md
git commit -m "Pickers for saved chats and folders"
```
