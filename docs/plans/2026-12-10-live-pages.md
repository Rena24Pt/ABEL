# Live Pages Implementation Plan

**Goal:** Every page of the full chat window is drawn as tiles with a real control per kind of setting
(switch, segmented choice, pick-cards, slider, chips), a change is applied when the control is used, the
brains are cards, and the chat's answers get a Copy button, a facts line and quick actions.

**Architecture:** The core keeps describing a page as data (`pages.py`) and gains presentation hints: a
`layout` per block, a `control` with its limits and badges per field, and a `cards` block. The avatar's one
generic view (`page_view.rs`) draws them; the decisions that can be tested without a screen (which control,
how tiles fill rows, what a chip change sends) live in `pages.rs` as pure functions. A change still travels
as `settings_set` and is still judged only by the core.

**Tech stack:** Python 3.12+ (`core/`, pytest), Rust 2024 with GTK4 0.11 and cairo (`avatar/`, `cargo test`).
No new dependency.

**Spec:** `docs/interface-redesign-design.md`, "Part 1: pages in style B" (and its Goals 1 and 2, Anti-goals,
Constraints). This is plan 1 of 4. The `level` block (the live microphone meter with the sensitivity marker)
belongs to plan 3 and is not built here: the Voice page's Listening tile shows the spoken-commands switch and
the three phrases only.

## Global constraints

- No new dependency. Drawing on the CPU. No surface takes the keyboard that does not take it today.
- The core stays the only judge of a change: the avatar never decides that a change is allowed or needs no
  card. Every change is one `settings_set` with one field id and its new value.
- Text from the core is drawn plain (`gtk::Label::new`, never markup).
- The avatar ignores a block kind, a control or a field key it does not know, and a core that sends none of
  the new keys still gets a usable page (today's rows).
- Protocol version becomes 10; `docs/ipc-protocol.md` is updated in the task that changes a message.
- Public files say "the owner"; she/her for ABEL; English.
- Low resource use is a requirement: measured in task 8 (memory kept after opening every page and closing;
  CPU with the full window open on a settings page, and hidden: 0%).
- After Python changes: `systemctl --user restart abel-core`. After Rust changes: `cargo build --release`,
  then `systemctl --user restart abel-avatar`. For a live test, stop both services first and start them
  again afterwards.

## Review focus

1. A slider dragged fast: one `settings_set` on release, not one per pixel (task 4 test
   `a_slider_reports_once_when_it_is_let_go`, via the pure `pages::slider_value`; the widget connects to the
   gesture's end, checked by hand in task 8).
2. The core refuses a change, or the owner says no on the card: the control goes back to the value the core
   holds (task 6 test `a_refused_change_puts_the_control_back`).
3. Two brains' settings on one page have fields with the same ending (`.ask`, `.model`): a change must carry
   the full id of the chosen brain (task 5 test `a_card_shows_only_its_own_fields`).
4. A list with an item that contains a comma or a space, removed or added by chip: the value sent is a list
   of whole items (task 3 test `chips_send_whole_items`).
5. A number whose value in the file lies outside its limits, or a slider field whose limits are missing:
   the field is shown as a number entry, never a slider clamped to a wrong value (task 1 test
   `a_number_outside_its_limits_is_not_a_slider`, task 3 test `a_slider_without_limits_is_a_number_field`).

---

### Task 1: the core says how each field is shown

**Files:**
- Modify: `core/src/abel_core/settings.py` (`Field`, where a `Field` is made from a `_Spec`)
- Modify: `core/src/abel_core/pages.py` (`as_message`, new `shown_as`)
- Test: `core/tests/test_pages.py`, `core/tests/test_settings.py`

**Interfaces:**
- Produces: `settings.Field` gains `limits: tuple[float, float] | None = None` (copied from the spec) and
  `restart: bool = False` (true for `voice.wake_word` and `voice.model`).
- Produces: `pages.shown_as(field: settings.Field) -> dict[str, Any]` with keys `control` (one of `switch`,
  `segment`, `pick`, `slider`, `chips`, `text`, `number`, `secret`, `list`), and where they apply `min`,
  `max`, `step`, `unit`, `options` (list of `{"value", "title", "help", "tone"}`), `badges` (list of
  `asks_first`, `restart`).
- Produces: every field in a `page` message carries those keys beside the existing ones.

Rules `shown_as` follows (the decisions):
- kind `switch` → `switch`.
- kind `choice` → `pick` when the field id is in `pages.PICKS`; else `segment` when it has at most 4 choices
  and their labels total at most 40 characters; else `list` (today's drop-down).
- `pages.PICKS = {"voice.sound": {"blips": ("Blips", "Soft sounds in step with the text. Made here.", "plain"),
  "voice": ("Voice", "A spoken voice, on the CPU.", "plain"), "elevenlabs": ("Online", "ElevenLabs. Text leaves the machine; asks first.", "out")}}`.
- kind `number` → `slider` when `limits` is set and the value is a number within them; else `number`.
  `step` is `(max - min) / 100` rounded to one significant digit; `unit` from `pages.UNITS = {"voice.blip_pitch": "Hz"}`, else `""`.
- kinds `list` and `folders` → `chips`. kind `text` → `text`. kind `secret` → `secret`.
- `badges`: `asks_first` when `field.asks` is not empty; `restart` when `field.restart`.

- [ ] **Step 1: Write the failing tests** in `core/tests/test_pages.py`:

```python
def test_each_kind_of_field_gets_its_control():
    f = lambda **k: settings.Field(**{"id": "x.y", "label": "L", "kind": "text", "value": "", **k})
    assert pages.shown_as(f(kind="switch", value=True))["control"] == "switch"
    assert pages.shown_as(f(kind="choice", value="a", choices=("a", "b", "c")))["control"] == "segment"
    assert pages.shown_as(f(kind="choice", value="a", choices=tuple("abcde")))["control"] == "list"
    assert pages.shown_as(f(kind="list", value=["a"]))["control"] == "chips"
    assert pages.shown_as(f(kind="folders", value=[]))["control"] == "chips"
    assert pages.shown_as(f(kind="secret", value="stored"))["control"] == "secret"

def test_a_number_with_limits_is_a_slider_with_its_range():
    shown = pages.shown_as(settings.Field("voice.volume", "How loud she is", "number", 0.4, limits=(0.05, 1.0)))
    assert (shown["control"], shown["min"], shown["max"]) == ("slider", 0.05, 1.0) and 0 < shown["step"] <= 0.01

def test_a_number_outside_its_limits_is_not_a_slider():
    for value in (7.0, None, "abc", True):
        assert pages.shown_as(settings.Field("voice.volume", "L", "number", value, limits=(0.05, 1.0)))["control"] == "number"
    assert pages.shown_as(settings.Field("cloud.budget_per_day", "L", "number", 2.0))["control"] == "number"

def test_the_way_she_talks_is_picked_from_cards_and_the_online_one_is_marked():
    shown = pages.shown_as(settings.Field("voice.sound", "How she talks", "choice", "blips", choices=("blips", "voice", "elevenlabs")))
    assert shown["control"] == "pick" and [o["value"] for o in shown["options"]] == ["blips", "voice", "elevenlabs"]
    assert [o["tone"] for o in shown["options"]] == ["plain", "plain", "out"]

def test_badges_say_what_asks_first_and_what_needs_a_restart():
    assert pages.shown_as(settings.Field("a.b", "L", "switch", False, asks="when switched on", restart=True))["badges"] == ["asks_first", "restart"]
```

and in `core/tests/test_settings.py`: `test_fields_carry_their_limits_and_restart` (a snapshot's
`voice.volume` has `limits == (0.05, 1.0)`; `voice.wake_word` and `voice.model` have `restart is True`, every
other field `False`).

- [ ] **Step 2:** Run `cd core && uv run pytest tests/test_pages.py tests/test_settings.py -q`. Expected: the new tests fail (`shown_as` missing, unexpected keyword `limits`).
- [ ] **Step 3:** Add the two attributes to `Field` and fill them where fields are built from specs; write `shown_as`, `PICKS`, `UNITS`; merge `shown_as(f)` into each field dict in `as_message`.
- [ ] **Step 4:** Run the same command. Expected: all pass. Run `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit (`git add` the four files by name).

### Task 2: tiles, cards and the pages rebuilt

**Files:**
- Modify: `core/src/abel_core/pages.py`, `core/src/abel_core/ipc.py` (`PROTOCOL = 10`), `docs/ipc-protocol.md`
- Test: `core/tests/test_pages.py`, `core/tests/test_pages_ipc.py`

**Interfaces:**
- Produces: `Block` gains `layout: str = "wide"` (`wide`, `major`, `minor`) and `of: str = ""` (the id of the
  card this block belongs to; the avatar shows it only while that card is chosen), `help: str = ""` (one line
  under the tile's title), and `cards: tuple[Card, ...] = ()`.
- Produces: `@dataclass(frozen=True) class Card: id: str; title: str; sub: str = ""; colour: str = ""`
  (`green`, `blue`, `red` or empty); `badges: tuple[str, ...] = ()` (plain words, at most 6); `stat: tuple[str, int] | None = None`
  (a label and 0..100); `actions: tuple[Action, ...] = ()`; `current: bool = False`.
- Produces: block kind `"cards"`; `as_message` sends `layout`, `of`, `help`, `cards` for every block.

Pages (the decisions; titles are exact):

| Page | Blocks, in order |
|---|---|
| voice | `fields` "How she talks" `major` (sound, volume, blip_pitch, speak, pace, expression, voice); `fields` "Listening" `minor` (wake_word) with rows for the three phrases `"Abel, appear"`, `"Abel, disappear"`, `"Abel, listen"` (tone `dim`); `fields` "Words she should know" `major` (words); `fields` "Hearing model" `minor` (model); `fields` "Online voice" `wide` (eleven_voice, eleven_model, eleven_monthly_chars) with today's three rows |
| brains | `fields` "Which brain does what" `wide` (the `defaults` section); `cards` "Brains" (one card per brain: id = brain name, title = name, sub = "model · kind", colour = the brain's colour, badges from `_brain_summary`'s parts, `current` for the brain in use, action "Use" → `/brain NAME` unless current; stat `("video memory", percent)` for the brain in use when it is local and the GPU reading exists); one `fields` block per brain with `of` = its name, title = the section title, rows "Set key" / "Remove" as today; `rows` "Today" `minor` with one row "Cloud spend" and stat row text `"€X of €Y"` from `CloudService.spent_today()` and the daily budget (omitted when there is no cloud service); `rows` "More" `minor` (Add a brain) |
| privacy | as today's five groups, each a `fields` tile, not folded: deny `major`, local_only `minor`, assistant places `major`, dont_ask `minor`, cloud `wide` |
| behaviour | "With you" `major`, "Rest mode" `minor` |
| models, direct, memory, chats, log, about | unchanged blocks, each `wide` (their rows are drawn as a tile by the avatar) |

- [ ] **Step 1: Write the failing tests** in `core/tests/test_pages.py` (use the file's existing fixtures for an agent and settings files):
  - `test_the_voice_page_is_four_tiles_and_the_online_voice`: titles in order are `["How she talks", "Listening", "Words she should know", "Hearing model", "Online voice"]`, layouts `["major", "minor", "major", "minor", "wide"]`, and every `voice.*` field appears exactly once across the blocks.
  - `test_the_brains_page_has_a_card_per_brain_and_its_fields_belong_to_it`: the `cards` block has one card per brain in `brains.toml`; exactly one is `current`; for each card there is one `fields` block with `of == card.id` whose field ids all start with `brains.<id>.`; the current card has no "Use" action and the others have `Action("Use", "/brain <id>")`.
  - `test_a_card_never_carries_a_key`: no card title, sub or badge contains the stored key's value (store a fake key first).
  - `test_as_message_sends_the_new_parts`: a block with `layout="minor"`, `of="x"`, `help="h"` and one `Card` round-trips through `as_message` with those values, `stat` as `{"label", "percent"}` or `None`, and at most 6 badges of at most 24 characters.
  - in `test_pages_ipc.py`: `test_hello_says_protocol_10`.
- [ ] **Step 2:** Run `uv run pytest tests/test_pages.py tests/test_pages_ipc.py -q`. Expected: the new tests fail.
- [ ] **Step 3:** Implement: the `Block` and `Card` changes, `as_message`, the builders per the table, `PROTOCOL = 10`.
- [ ] **Step 4:** Update `docs/ipc-protocol.md`: version 10; in "Pages", the new block keys, the `cards` kind and the field keys from task 1.
- [ ] **Step 5:** Run `uv run pytest -q`. Expected: all pass (fix tests that pinned the old voice, brains and privacy block lists to the new lists).
- [ ] **Step 6:** Commit.

### Task 3: the avatar reads the new parts and decides without a screen

**Files:**
- Modify: `avatar/src/protocol.rs` (`Field`, `Block`, new `Card`, `PickOption`, `Stat`; `PROTOCOL`), `avatar/src/pages.rs`
- Test: in the same files (`#[cfg(test)]`)

**Interfaces:**
- Produces in `protocol.rs`: `Field` gains `control: String`, `min: Option<f64>`, `max: Option<f64>`, `step: Option<f64>`, `unit: String`, `options: Vec<PickOption>`, `badges: Vec<String>`; `Block` gains `layout: String`, `of: String`, `help: String`, `cards: Vec<Card>`; `Card { id, title, sub, colour, badges: Vec<String>, stat: Option<Stat>, actions: Vec<PageAction>, current: bool }`; `Stat { label: String, percent: u8 }`; `PickOption { value, title, help, tone }`. All `#[serde(default)]`.
- Produces in `pages.rs`:
  - `pub enum Control { Switch, Segment, Pick, Slider { min: f64, max: f64, step: f64 }, Chips, Text, Number, Secret, List }`
  - `pub fn control_of(field: &Field) -> Control`: from `field.control`; when it is empty or unknown, from `field.kind` as today's view does (`switch`→Switch, `choice`→Segment if at most 4 choices else List, `number`→Number, `text`→Text, `list`/`folders`→Chips, else Secret); `slider` without both `min` and `max`, or with `min >= max`, is Number.
  - `pub fn slider_value(field: &Field, at: f64) -> serde_json::Value`: `at` snapped to `step` and clamped to the range; a whole number when the step is whole.
  - `pub fn chips_without(field: &Field, item: &str) -> serde_json::Value` and `pub fn chips_with(field: &Field, item: &str) -> Option<serde_json::Value>` (None for an empty item or one already present; the item trimmed, kept whole).
  - `pub fn tile_rows(layouts: &[&str]) -> Vec<Vec<(usize, u8)>>`: block indexes with their column spans (`wide` 12, `major` 7, `minor` 5, unknown 12), in order, a new row whenever the next span does not fit in 12; a `major` or `minor` left alone in its row gets 12.
  - `pub fn shown_blocks(blocks: &[Block], chosen: &str) -> Vec<usize>`: every block whose `of` is empty or equals `chosen`.
  - `pub fn first_card(blocks: &[Block]) -> String`: the id of the `current` card, else of the first card, else empty.

- [ ] **Step 1: Write the failing tests** in `pages.rs`:
  - `the_core_names_the_control_and_an_old_core_still_gets_one` (each `control` string; empty control with each kind).
  - `a_slider_without_limits_is_a_number_field` (`control: "slider"` with `min: None`, and with `min == max`).
  - `a_slider_reports_once_when_it_is_let_go`: `slider_value` for `min 0.05, max 1.0, step 0.01` at `0.403` is `0.4`, at `7.0` is `1.0`; for `min 150, max 800, step 10` at `304.0` is the integer `300`.
  - `chips_send_whole_items`: with value `["a b", "c,d"]`, `chips_without(.., "c,d")` is `["a b"]`; `chips_with(.., " e f ")` is `["a b", "c,d", "e f"]`; `chips_with(.., "a b")` and `chips_with(.., "  ")` are `None`.
  - `tiles_fill_rows_of_twelve`: `["major","minor","major","minor","wide"]` → `[[(0,7),(1,5)],[(2,7),(3,5)],[(4,12)]]`; `["minor","wide"]` → `[[(0,12)],[(1,12)]]`; `["hologram"]` → `[[(0,12)]]`.
  - `a_card_shows_only_its_own_fields`: blocks with `of` `""`, `"local"`, `"haiku"`; `shown_blocks(.., "haiku")` is `[0, 2]`; the shown fields' ids all start with `brains.haiku.`; `first_card` prefers the current card.
  - in `protocol.rs`: `a_page_with_cards_and_controls_is_read` (a JSON line with every new key parses; a line with none of them parses to defaults; an unknown block kind and a card with a missing id are kept without a crash).
- [ ] **Step 2:** Run `cd avatar && cargo test`. Expected: compile errors for the missing items.
- [ ] **Step 3:** Implement the structs and the six functions; set the avatar's protocol constant to 10.
- [ ] **Step 4:** Run `cargo test`. Expected: all pass.
- [ ] **Step 5:** Commit.

### Task 4: tiles and controls on the screen

**Files:**
- Modify: `avatar/src/page_view.rs` (`CSS`, `build`, `field`, new `tile`, `control`), `avatar/src/chat.rs` (only where `page_view::build` is called, if its signature changes)

**Interfaces:**
- Consumes: `pages::{control_of, slider_value, chips_with, chips_without, tile_rows, shown_blocks}`, `page_view::Act::Set`.
- Produces: `page_view::build` draws blocks as tiles in a `gtk::Grid` of 12 columns per `tile_rows`; its signature gains `chosen: &str` (the chosen card's id) after `blocks`.

What is drawn (the decisions; values from the chosen mockup, `abel-pages.html`, style B):
- Tile: class `abel-tile`; background `linear-gradient(160deg, #191c24, #15171d 60%)`, border `1px solid #262a35`, radius 16 px, padding `16px 18px`, border colour `alpha(@abel_accent, 0.38)` on hover, transition 200 ms. Title 14 px bold; `help` under it in `#8d92a3`, 12 px. Grid gaps 14 px.
- A field inside a tile: its label (and help) on the left, its control on the right; a `pick` and `chips` take the tile's full width under the label.
- `Switch`: `gtk::Switch`, sends `true`/`false` on `state-set`. `Segment`: linked `gtk::ToggleButton`s in one group, class `abel-seg`. `Pick`: one button per option holding title and help, class `abel-pick`, `on` for the chosen, `out` (amber help text `#ffb347`) for tone `out`. `Slider`: `gtk::Scale` without drawn value, a monospace label beside it with the value and unit; the value is sent when the drag or key press ends (a `GestureClick` `released` on the scale and `value-changed` from the keyboard debounced 400 ms), never while dragging. `Chips`: a `gtk::FlowBox` of labels with a remove button each and a last chip "+ add" that turns into a `gtk::Entry` (Enter adds, Esc cancels). `Text`, `Number`, `Secret`, `List`: as drawn today.
- Badges after the label: `ASKS FIRST` amber outline, `NEEDS A RESTART` grey outline; the field's `asks` text stays as the tooltip of the badge.
- A control keeps the widget name `field:<id>` for typed fields (`typed`/`retype` must keep working).
- Rows, entry lines and folds inside a block are drawn inside its tile as today.

- [ ] **Step 1:** Write the widgets and CSS as above; pure decisions come from task 3 (no new untested rule in this file).
- [ ] **Step 2:** Run `cargo test` (all pass) and `cargo build --release`.
- [ ] **Step 3:** Stop both services; start the core (`cd core && uv run python -m abel_core --serve`) and the avatar with `--page voice`, then `privacy`, `behaviour`; take a screenshot of each and compare with the mockup: tiles in two columns, each control kind present, no text cut. Start the services again.
- [ ] **Step 4:** Commit.

### Task 5: brain cards

**Files:**
- Modify: `avatar/src/page_view.rs` (new `cards`, `ring`), `avatar/src/chat.rs` (`Chat` gains `card_chosen: RefCell<HashMap<String, String>>` per page name; `act`)

**Interfaces:**
- Consumes: `protocol::Card`, `pages::{first_card, shown_blocks}`.
- Produces: `Act::Choose { card: String }` (a card was clicked: remembered for that page, page redrawn from the blocks it already has, nothing sent to the core).

What is drawn: a `gtk::FlowBox` (3 across at full width) of cards, class `abel-card`; background `linear-gradient(170deg, alpha(C, 0.13), #15171d 55%)` where `C` is `#4df28c`, `#4d9eff` or `#ff4d57` for `green`, `blue`, `red` (no colour: `#8d92a3`); the chosen card has border colour `C`; the `current` card shows a badge `IN USE`; a small round gradient in `C` (32 px) stands for the orb; title 15 px bold, `sub` monospace 12 px grey; badges as small outlined labels; the stat as a ring drawn with cairo in a 46 px `gtk::DrawingArea` (track `#262a35`, arc in `C`, the percentage as text in the middle) with its label beside it; actions as buttons (`Act::Run`). The chosen card is `card_chosen[page]`, else `pages::first_card`.

- [ ] **Step 1:** Add the failing test in `pages.rs`: `choosing_a_card_is_remembered_per_page` for a small pure helper `pub fn chosen_card(remembered: Option<&str>, blocks: &[Block]) -> String` (the remembered id when a card with it still exists, else `first_card`).
- [ ] **Step 2:** Run `cargo test`. Expected: fails (missing function).
- [ ] **Step 3:** Implement `chosen_card`, the card widgets, `Act::Choose` and its handling in `Chat::act`.
- [ ] **Step 4:** Run `cargo test`; build; live check with `--page brains`: one card per brain in its colour, clicking a card swaps the settings tile under the cards, "Use" switches the brain (a card asks first when its profile says so). Screenshot.
- [ ] **Step 5:** Commit.

### Task 6: applied at once, put back when refused, a saved line with Undo

**Files:**
- Modify: `avatar/src/pages.rs`, `avatar/src/chat.rs` (`act`, the `settings_done` handler, `refresh_page`), `avatar/src/page_view.rs` (the saved line)
- Test: `avatar/src/pages.rs`

**Interfaces:**
- Produces in `pages.rs`: `pub struct Change { pub field: String, pub before: serde_json::Value, pub after: serde_json::Value }`; `pub fn saved_line(label: &str, change: &Change) -> String` ("Saved: <label> → <value_text of after>", at most 80 characters); `pub fn undo_of(change: &Change) -> (String, serde_json::Value)` (the field and `before`).
- Behaviour: on `Act::Set` the chat keeps the `Change` (the field's value on the page as `before`) and sends `settings_set`. On `settings_done` with success: the page is refreshed and the saved line is shown for 6 s with an "Undo" button that sends `settings_set` with `undo_of` (an ordinary change: the core may show a card). On refusal, an error, or a declined card: the page is refreshed from the core, so every control shows what the core holds, and the refusal's text is shown in the page's "said" line. A second change while one is open is sent after the first is answered (one at a time, in order).

- [ ] **Step 1: Write the failing tests** in `pages.rs`: `the_saved_line_names_the_setting_and_its_new_value`; `undo_sends_the_value_from_before`; `a_refused_change_puts_the_control_back` for `pub fn after_answer(ok: bool, change: &Change) -> AfterAnswer` where `AfterAnswer::Saved(String)` carries the saved line and `AfterAnswer::PutBack` means refresh and show the core's text.
- [ ] **Step 2:** Run `cargo test`. Expected: fails.
- [ ] **Step 3:** Implement; wire into `Chat`.
- [ ] **Step 4:** Run `cargo test`; build; live: change the volume (saved line, Undo puts it back), switch the spoken commands on and say no on the card (the switch goes back off). Use a copy of the owner's settings files restored afterwards byte for byte, as earlier plans did.
- [ ] **Step 5:** Commit.

### Task 7: the chat: Copy, the facts line, quick actions

**Files:**
- Modify: `core/src/abel_core/agent.py` or `ipc.py` (`_send_reply`: `seconds`, `tokens_out`, `model`), `core/src/abel_core/menus.py` (`quick`), `core/src/abel_core/ipc.py` (send `quick`), `docs/ipc-protocol.md`
- Modify: `avatar/src/protocol.rs`, `avatar/src/panel.rs` (pure `facts_line`), `avatar/src/chat.rs` (`answer_card`, the quick row)
- Test: `core/tests/test_menus.py`, `core/tests/test_ipc.py`, `avatar/src/panel.rs`, `avatar/src/protocol.rs`

**Interfaces:**
- Produces (core): `assistant_message` gains `seconds` (float, time from the request to the answer), `tokens_out` (int or null) and `model` (the name `running_on` reports, or null).
- Produces (core): `menus.quick(agent) -> list[Item]`, at most 4, each a `run` or `fill` item: no model loaded and a last model known → `("Load <name>", run "/load")`; resting → `("Wake", run "/rest off")`; always `("Saved chats", run "/chats")` and `("New conversation", run "/reset")` to fill up to 4. Message `{"type": "quick", "items": [{"label", "run" | "fill"}]}` sent after `hello`, after every answer and every state change that alters the list (not sent when unchanged).
- Produces (avatar): `panel::facts_line(model: Option<&str>, seconds: Option<f64>, tokens_out: Option<u32>, source: &str) -> String`: parts joined by `" · "`: the model, `"5.2 s"`, `"71 tok/s"` (only when both seconds > 0.2 and tokens are known), the source; empty when nothing is known.

- [ ] **Step 1: Write the failing tests:** `test_quick_actions_follow_her_state` (no model + last model → first label starts with "Load"; resting → contains "Wake"; never more than 4; every item has exactly one of run/fill); `test_an_answer_says_how_long_it_took` (the message has `seconds >= 0` and the three keys); Rust `the_facts_line_shows_only_what_is_known` (`facts_line(Some("Inkling 2 Mini"), Some(5.2), Some(369), "local") == "Inkling 2 Mini · 5.2 s · 71 tok/s · local"`; without tokens no speed; all unknown and empty source → `""`); `a_quick_message_is_read` (and one with five items keeps four).
- [ ] **Step 2:** Run both test suites. Expected: the new tests fail.
- [ ] **Step 3:** Implement. In `answer_card`: a "Copy" button shown on hover (the answer's plain text to the clipboard, as the code-block copy does) and the facts line under the answer (class `abel-facts`: monospace 11 px, `#6c7182`). A row of quick-action buttons above the entry line at both sizes (class `abel-quick`: outlined pills, 12 px), hidden when the list is empty; a `run` item is sent as a command, a `fill` item is put in the entry line.
- [ ] **Step 4:** Update `docs/ipc-protocol.md` (the three answer keys, the `quick` message).
- [ ] **Step 5:** Run `uv run pytest -q` and `cargo test`. Expected: all pass. Live check with `--chat --say "hello"` and a screenshot.
- [ ] **Step 6:** Commit.

### Task 8: every page seen, measured, written down

**Files:**
- Modify: `README.md` ("The chat window" paragraph), `core/src/abel_core/guide.md` ("Panel" section: tiles, controls applied at once, Undo, brain cards, quick actions), `docs/DECISIONS.md` (one entry with the measurements)

- [ ] **Step 1:** With the services stopped and the real core running, open each page with `--page NAME` (`chats`, `memory`, `brains`, `models`, `direct`, `voice`, `behaviour`, `privacy`, `log`, `about`) and take a screenshot of each. Check on each: every block is a tile, nothing overlaps or is cut at zoom 100 and at zoom 150, the accent follows a blue brain.
- [ ] **Step 2:** Measure on the release build: memory at start, with the full window on the brains page, and after opening all ten pages and closing (kept memory at most 8 MB above the start); CPU hidden (0%) and with the full window open on the voice page for 60 s.
- [ ] **Step 3:** Fix what the screenshots and numbers show; re-run `uv run pytest -q`, `cargo test`.
- [ ] **Step 4:** Update the three documents; record what was and was not tried by hand (clicks and drags cannot be done by an agent: list them for the owner).
- [ ] **Step 5:** Commit. Show the owner the ten screenshots before calling part 1 done (the spec requires it).
