# Interface redesign: live pages, visible reasoning, the listening pill

Status: approved by the owner (2026-12-10). Parts 1 to 3 are built (see `docs/DECISIONS.md` for what
differs from this text); part 4, the words that form, is not.

## Intent

The owner finds the chat window "a bit dead", and is bothered most by how every setting looks: a label
with a drop-down, a row of buttons, or a text field with an Apply button. They want pages that are good to
look at and more interactive; to see how a model reasons, not only its answer; and, when they talk to ABEL,
to see that she hears them and to watch their words form.

Mockups the owner chose from are kept on the owner's machine (not in git): two styles for three screens
(chat, the voice page, the brains page) and three variants of the listening pill. The owner chose **style B,
"live tiles", for everything**, and **the pill with the words inside it**.

## Goals

1. Every page of the full window uses style B: tiles instead of plain rows, and a real control per kind of
   setting (switch, segmented choice, slider with its value, pick-cards, chips for lists).
2. A change is applied when the control is used; there is no Apply button for anything but free text.
3. Each answer in the chat can show how she got there: her thoughts and the tools she ran, in order, each
   with its time. While she works, the thoughts appear as they are produced.
4. While the microphone is open for a request, a pill at the bottom middle of the screen shows bars that
   follow the owner's voice, and the words form inside it as they are spoken.
5. A microphone sensitivity setting, so that quiet sound (headphones heard by a sensitive microphone) is
   not taken for speech.

## Non-goals

- No new page, no new setting other than the ones named here, no change to what any setting means.
- No change to the small chat box's behaviour, to the orb, or to when she appears.
- The answer text itself is not streamed: it still arrives whole and is typed out as today. Only the
  thoughts and tool steps are live.
- Echo cancellation. The sensitivity setting is a loudness gate; if headphone sound reaches the microphone
  as loudly as the voice, a gate cannot separate them. That would be a system change (PipeWire) and is a
  separate decision.
- Numbers that the mockup invented and nothing measures: "heard 9 of 10" per spoken command.

## Anti-goals (a failure even if it works)

- Anything that takes keyboard focus or clicks it was not given. The pill is like the orb: no keyboard, an
  empty input region.
- A setting changed in the avatar by a rule the core does not know. The core stays the only place that
  decides whether a change is allowed and whether it asks first (the `WIDENS` table in `settings.py`).
- Reasoning text, partial words or microphone levels written to the audit log, a saved chat, a
  conversation note, or sent to any model.
- A resident cost. Hidden, the avatar stays at 0% CPU; nothing new stays loaded while idle.

## Constraints

- No new dependency. GTK4 has every control needed (`Switch`, `Scale`, toggle buttons, `FlowBox`,
  `Expander`, CSS transitions and shadows). The speech library that live words need (`sherpa-onnx`) is
  already a dependency of the voice program; a model download is new (see part 4).
- Drawing stays on the CPU. GTK CSS has no backdrop blur; the look uses gradients, borders and shadows only.
- Low resource use is a requirement: each part is measured before and after (memory kept, CPU shown and
  hidden), and the numbers go into the decision log.
- Text from a model, a recogniser or a file is data: drawn escaped, never interpreted.
- The protocol is versioned; each part that adds messages raises it and updates `docs/ipc-protocol.md`.
  An avatar ignores block kinds and fields it does not know (it already does).

## Approaches

**Pages.** (a) The core keeps describing a page as data and gains richer parts; one generic view in the
avatar draws them. (b) Each page is built by hand in the avatar. (b) allows any layout but puts knowledge
of settings outside the core, where the checks live, and makes every new setting a change in two programs.
**Chosen: (a).**

**Reasoning.** (a) Ask the model server for a stream and pass thoughts and tool steps on as they happen.
(b) Keep the single request and show the reasoning after the answer. Probed on the owner's local server and
model (2026-12-10): a streamed request with tools sends the reasoning piece by piece first (81 pieces from
1.4 s), then the tool call; without tools, reasoning and then the answer. The model already reasons on
every request today and the core discards it, so showing it costs no extra time or context. (b) is
much less work but gives no live view. **Chosen: (a), with (b) as the fallback** for a server that does
not stream.

**Live words.** (a) A second, streaming recogniser (`sherpa_onnx.OnlineRecognizer`, present in the
installed library) for the words as they form; whisper still gives the final sentence, which is more
accurate. (b) Run whisper again every half second on what was said so far: no download, but more CPU and
more lag, and the text jumps more. **Chosen: (a).**

**Sensitivity.** (a) A fixed threshold the owner sets (with help), below which sound is ignored. (b) Echo
cancellation. **Chosen: (a)**; (b) is a non-goal above.

These were the writer's calls, made because the owner described outcomes and left the how; the owner saw
them listed before this document was written.

## Part 1: pages in style B

**The look** (from the chosen mockup): tiles with a soft diagonal gradient, 16 px corners, a border that
takes the accent colour on hover; the active choice glows in the accent colour; transitions of 150 to
200 ms. A page is a 12-column grid of tiles; a tile has a title, one line of help, and its controls. The
accent colour still follows the brain that answers.

**What the core sends.** `pages.py` gains, without removing what exists:

- A block may say `layout`: `"wide"` (the whole row), `"major"` (7 of 12) or `"minor"` (5 of 12); tiles
  fill rows in order. Without it a block is wide.
- A field may say `control`, chosen by the core from the field's kind and limits:
  - `switch`: a yes/no setting.
  - `segment`: a choice of at most four short options.
  - `pick`: a choice shown as cards, each with a title, a line of help and a `tone` (`plain`, or `out` for
    an option that sends data off the machine, drawn amber).
  - `slider`: a number with `min`, `max`, `step` and a `unit` for the shown value.
  - `chips`: a list; each item can be removed, and one chip adds an item (it opens a small text field).
  - `text`, `number`, `secret`: as today (free text keeps its Apply; a secret keeps the masked entry).
- A field may carry `badges`: `asks_first` (the `WIDENS` table says a change in some direction shows a
  card) and `restart` (it takes effect after the voice program restarts).
- A new block kind `cards`: one card per item with `title`, `sub`, `colour`, `badges`, an optional `stat`
  (a label and a percentage, drawn as a ring), `actions`, and `current`. Used for the brains. Clicking a
  card shows that brain's settings in a tile under the cards (the fields the core already sends per brain).
- A new block kind `level`: a live meter (see part 3), with an optional marker bound to a field.

**How a change travels.** Unchanged: `settings_set` with one field and its new value; the core answers
`settings_done`, or shows a card first when the change widens something. New: the avatar sends it when the
control is used (a slider when it is released), shows the control in its new position at once, and puts it
back if the core refuses or the owner says no on the card. After a change a small line at the bottom of the
window says what was saved, with an Undo for a few seconds. Undo is an ordinary `settings_set` of the value
the field had before, so it passes the same checks: undoing a change that had narrowed something asks with
a card like any other widening. (The core's `settings.undo` is an internal whole-file rollback and is not
used for this.)
- A `slider` is used only for a number that has limits in `settings.py`. Numbers without limits (the cloud
  budgets, the time limit) stay number fields with Apply; giving them limits is not part of this work.

**Which page gets what.**

| Page | Tiles |
|---|---|
| Voice | How she talks (pick-cards, volume, pitch, which answers get sound, a Test button); Listening (the live level with the sensitivity marker, the spoken-commands switch, the three phrases); Words she should know (chips); Hearing model (segment) |
| Brains | A card per brain (colour, model, badges for where it runs, its modes and how often it asks; a ring for the local brain's video memory; a paid brain shows its budget for one request as text, because the daily budget is one figure shared by all brains); a tile "Today" with the shared daily spend of the daily budget as a ring; the chosen brain's settings; Add a brain |
| Privacy, Behaviour, Local models, Direct chat, Memory, Saved chats, Log, About | The same parts: tiles, the right control per field, chips for lists of folders and names, cards where the page is a list of things. The builder lays each out from this table's examples; the owner sees a screenshot of every page before it is called done |

**The chat itself.** An answer card shows Copy on hover and, under the answer, a small line: model,
seconds, and tokens per second when the brain reports tokens. Above the entry line, up to four quick
actions the core suggests for the current state (for example `/load` when no model is loaded).

## Part 2: how she got there

- `llm.py` asks for a stream when the brain's server supports it. Pieces of reasoning and each tool call
  are passed to the avatar as they happen: a new message `step` with the request's id and one of
  `thought` (a piece of text to append), `tool` (name, how long it took, whether it worked, and a short
  summary of its arguments).
- **What a tool step shows of its arguments** is new (today's tools line carries only the tool's name and
  outcome) and is decided by one table in the core, like the log page's `_LOG_FIELDS`: per tool, the names
  of the arguments that may be shown. Places and switches are shown (a folder, a path, a file name, a
  repository, a flag, a count); free text never is (a note's text, a fact, a reminder's text, a commit
  message, a cloud task, a search text). A tool not in the table shows its name only. A test pins that
  every tool is either in the table or deliberately absent.
- The avatar shows a live card while she works ("Thinking… 3 s", the thought text growing). When the
  answer arrives, the card becomes the answer with a fold, "How she got there · 4 s · 4 steps", that opens
  a timeline: thought, tool, tool, thought, each with its time. Folded by default.
- **Where reasoning lives:** in the avatar's memory only, for the newest 20 answers, at most 8,000
  characters each (the rest is cut with a note). The audit log records that a request had reasoning and
  how long it was, never the text. It is not kept in saved chats or conversation notes and is not sent
  back to any model.
- **Which brains:** any brain whose server sends reasoning (the local server does; an API model when its
  endpoint does). A brain that sends none shows only the tool steps. Cloud agents (Claude Code, Codex)
  show nothing new: their run is one step, as today.
- A setting on the Behaviour page, "Show how she got there" (on by default), turns the live card and the
  fold off; nothing is then sent to the avatar.
- A spoken exchange shows no reasoning on her card under the orb; it is in the chat window afterwards.
- The Direct chat page is not changed: it already shows the model's thinking after each answer, through its
  own client.
- A server that cannot stream: one request as today; reasoning it returns with the answer is shown in the
  fold, without the live view.

## Part 3: the listening pill and microphone sensitivity

**The pill.** A new layer surface, `abel-listen`: bottom middle of the monitor in use, a little above the
edge; no keyboard, empty input region; shown while the microphone is open for a request (the talk key or
"Abel, listen"), from the moment it opens until her answer starts. It shows a state word (LISTENING, then
THINKING), eleven bars that follow the level, and the words (part 4). It replaces the LISTENING card
under the orb. Built on open, dropped on close.

**Levels.** While the microphone is open for a request, the voice program sends the loudness it already
measures to the core about 15 times a second, and the core passes it to the avatar (a `level` message,
one number from 0 to 1). Levels are never logged and are not sent at any other time.

**Sensitivity.** A new setting, `voice.sensitivity`: `0` means automatic (today's behaviour: the room's
noise is learnt), otherwise a level below which sound is ignored. It applies in every place that decides
"this is speech": the listener for a request, the spoken-commands spotter, the levels sent to the pill
(below it the bars stay flat), and the live recogniser. On the Voice page it is the marker on the live
level meter, dragged like a slider. A button, "Set it for me", measures a few seconds with the owner
silent and their headphones playing, then a sentence from the owner, proposes a marker between the two,
and the owner accepts or not. Changing it shows no card: it widens nothing she may do.

**The Voice page's live meter** needs the microphone while that page is shown. The page says so on the
tile; the microphone is opened only while the tile is visible, only loudness is computed, and nothing is
recognised or kept.

## Part 4: words that form

- A second recogniser in the voice program: a small English streaming model run by
  `sherpa_onnx.OnlineRecognizer`, on the CPU, loaded when a request starts being listened to and dropped
  when idle, like the other models. Which model: the builder picks one from the library's own published
  streaming models, records its origin and licence in `ASSETS.md`, and pins its hash as the keyword model
  is pinned; it is installed with `abel-voice install live`.
- While the owner speaks, the text so far is sent to the avatar a few times a second (at most 200
  characters) and shown in the pill, which grows with it. Early words may change as more is heard.
- When the owner stops, whisper transcribes the whole utterance as today; that text replaces the live
  words and is what goes to her. **The live words are for the eyes only:** never a request, never a
  command, never a yes or no, never logged.
- A setting, "Show my words as I speak" (on when the model is installed). Without the model the pill
  shows bars only and the sentence appears when the owner stops.

## Order

Four parts, each with its own plan, built and shown in this order: 1 (pages), 2 (reasoning), 3 (pill and
sensitivity), 4 (live words). Part 3 does not depend on 1 and 2 except for where the sensitivity marker is
drawn; until part 1 exists it would be a plain slider.

## Left to the builder

- The exact layout of each page not mocked, within the table above.
- Widget choices inside GTK (for example whether bars are drawn with cairo or are boxes), CSS values.
- Message and field names beyond the ones given, and how levels and partial words are rate-limited.
- The streaming model for part 4 and the numbers for "Set it for me".
- What is measured for the resource check, as long as memory kept and CPU shown/hidden are among it.
