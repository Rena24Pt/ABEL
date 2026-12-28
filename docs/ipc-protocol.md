# IPC protocol: avatar ↔ core

Version 30. The core (Python) owns every decision. The avatar (Rust) shows things and passes on what the
user typed or clicked. They talk over a Unix socket.

- **Socket:** `$XDG_RUNTIME_DIR/abel/abel.sock`, in a folder of its own (mode 700, hidden from the coding agents ABEL starts), created by the core with mode 600. Start the core with
  `uv run python -m abel_core --serve`.
- **Framing:** one JSON object per line (UTF-8, `\n` at the end). The main and notice request limit is 64 KiB before LF. After desk or terminal handover the limit is 72 KiB. Core replies to GTK are bounded at 8 MiB. Voice commands and replies use a 64 KiB UTF-8 limit. Oversized replies produce an error or disconnect. A failed write ends the connection. The binary viewer stream below has separate framing.
- **One avatar at a time.** The server checks Linux peer credentials and the avatar executable in this checkout's release or debug target. The avatar waits for a matching hello before installing the connection. Side connections must come from the same PID and active connection generation. A second connection gets `{"type":"error","code":"busy",...}` and is closed, unless its
  first line, sent within a second, opens the desk, a viewer or a terminal (see "The desk").
- **Text is data.** Message texts can contain anything, including newlines and control characters (they are
  escaped by JSON on the wire). The avatar must draw them as plain text and never interpret them.

## Core → avatar

| Message | Fields | Meaning |
|---|---|---|
| `hello` | `protocol` (number), `state`, `commands` (list of `{name, usage, help}`) | first message after connecting |
| `state` | `value`: `idle`, `thinking`, `confirm_request`, `offline` | what ABEL is doing; drives the animation |
| `assistant_message` | `text`, `request_id`, `source` (`local`, `cloud`, ...), `actions`, `cost_usd` (number or null), `context_used` and `context_size` (tokens, or null), `face` (one of his expressions, or null) | the answer, how full the model's context is after it, and the expression he chose for it. With `typing_ms` (a number, or null) the avatar types the text out one character every that many milliseconds, in step with the blips the voice service plays for it; null: shown at once. Since version 10 also `seconds` (how long the model worked on it, or null; not measured for a cloud task), `tokens_out` (tokens written, or null) and `model` (the model that wrote it when that is known for sure, or null), shown as a small line under the answer. The core only sends a face from its fixed list; the avatar checks the name against its own list again before it becomes a file name |
| `command_result` | `text` | what one of ABEL's own commands had to say |
| `completions` | `for` (the typed text it answers), `items` (list of `{text, note}`) | suggestions for what is being typed |
| `panel` | `action`: `toggle`, `open` or `close` | the user asked for the window (`abel panel`, the older name of `abel app`); the avatar opens or closes it |
| `status` | `brain`, `model` (names or null), `gpu_used_mb`, `gpu_total_mb` (numbers or null), `resting` | the readouts for the panel's studio, sent only while the avatar watches (see "The panel") |
| `settings` | `sections`: list of `{id, title, fields}`; a field is `{id, label, kind, value, choices, help, asks}` | every setting as it is now (see "Settings") |
| `settings_done` | `field`, `ok` (true), `asked` (was a card shown?) | one change was made; a fresh `settings` follows |
| `menu` | `for` (the command it answers), `title`, `note`, `items` (list of `{label, detail}` plus exactly one of `run`, `more`, `fill`) | the choices a command still needs (see "Menus") |
| `confirm_request` | `id`, `action` (tool name), `level` (`change` or `cloud`), `summary`, `details` (list of `[label, value]`) | the user must say yes or no |
| `error` | `code`, `message`, sometimes `request_id` | a request failed, or a message was not accepted |
| `reset_done` | | the conversation was forgotten |
| `notice` | `text`, `title` (or null) | something one of the user's scripts, or a due reminder, wants said (see "Notices"). The avatar shows it; there is nothing to answer |

`actions` lists the tool calls that really ran, from the core's own record:
`[{"tool": "read_file", "outcome": "ok" | "error" | "skipped", "error_code": null | "..."}]`.

After every answer or error the core sends a `state`: `idle`, or `offline` when the model server could not be
reached.

## Avatar → core

| Message | Fields | Meaning |
|---|---|---|
| `user_message` | `text` (1 to 4000 characters), `spoken` and `quoted` (true or false; may be left out: false) | what the user typed. With `quoted` true it holds text off a terminal's screen: "don't ask" settings do not hold for that request |
| `confirm_response` | `id`, `approved` | the answer to the open `confirm_request` |
| `reset` | | forget the conversation |
| `command` | `text` (1 to 4000 characters, starts with `/`), `menus` (true or false; may be left out: false) | one of ABEL's own commands; the core runs it and never shows it to a model. With `menus` true, a command that still needs a choice is answered with `menu` and not run |
| `complete` | `text` (at most 200 characters) | what is typed so far; answered with `completions` |
| `watch` | `on` (true or false) | the window is open (or closed again): send `status` meanwhile |
| `settings_get` | | list the settings; answered with `settings` |
| `settings_set` | `field` (a field's id), `value` (true/false, a number, text, a list of text, or null for "not set") | change one setting (see "Settings") |
| `key_set` | `name` (lowercase, as in a brain's `key`), `value` (1 to 512 characters, one line) | store an API key; it is sealed and never sent back |

Messages are validated strictly: an unknown type, a missing or extra field or a wrong value type gets
`error` with code `bad_message`, and nothing else happens.

## Menus

Since version 3. The avatar sends a command with `"menus": true` when it can show choices. If the command
still needs one (`/model` without a name, `/cloud` without a brain, a bare `/`), the core answers with one
`menu` message and runs nothing:

```json
{"type": "command", "text": "/model", "menus": true}
{"type": "menu", "for": "/model", "title": "MODEL", "note": "",
 "items": [{"label": "small-q4", "detail": "loaded, 32K context", "run": "/model small-q4"},
           {"label": "unload", "detail": "free the model's memory", "run": "/model unload"}]}
```

Each item has exactly one of:

- `run`: a complete command. The avatar sends it as a `command` **without** `menus`, so it runs.
- `more`: a longer partial command. The avatar sends it with `menus` true and gets the next menu.
- `fill`: text for the entry line; the user types the rest (a task, a path) and sends it themselves.

A command that is complete, unknown, or whose menu cannot be built is simply run, as without the flag. The
core alone knows the choices; the avatar draws what it is sent. A picked item is an ordinary command line: it
goes through the same handler, checks, confirmations and log as a typed one. A menu has at most 16 items;
when more exist, `note` says how to reach them.

## The panel

Since version 5. `abel panel [open|close]` (meant for a key) sends `{"type": "panel", "action": ...}` to the
notice socket; the core answers `{"type": "panel_done", "shown": true|false}` and passes the message on to
the avatar, which shows or hides its panel. The core does nothing else with it, and at most 30 a minute.

While its window is open the avatar sends `{"type": "watch", "on": true}`. The core then sends `status`
at once and every two seconds: the brain in use, the loaded local model, the GPU's memory and whether he is
resting. A value that cannot be had is null, never an error. `{"type": "watch", "on": false}`, or the avatar
going away, ends it: while nobody watches nothing is looked up and no thread runs.

## Quick actions

Since version 10. `{"type": "quick_get"}` (this socket only) is answered with
`{"type": "quick", "items": [...]}`: at most four items, each a `label` and either `run` (a complete command,
sent as a `command` when clicked, so it is handled, asked about and logged as that command) or `fill` (the start
of a command, put in the entry line). The avatar asks after `hello` and whenever her state returns to `idle`,
`resting` or `offline`. Reading only: asking changes nothing; it is also answered while a confirmation is open.

An `error` that answers a `settings_set` (refused, declined, not applied, or dropped because a confirmation
is open) carries `field`, the setting it was about; no other error does.

## Pages

Since version 6. The window's pages are described by the core and drawn by the avatar.

- `{"type": "page_get", "page": NAME, "filter": TEXT}` (the filter is optional, at most 100 characters) is
  answered with `{"type": "page", "page": NAME, "blocks": [...]}`. The pages are `chats`, `memory`, `courses`, `brains`, `server` (the model server's own figures; the avatar asks for it again every three seconds while it is shown),
  `models`, `direct`, `hub`, `voice`, `behaviour`, `privacy`, `log`, `about` and `activity` (since version 19: what she did); any other name answers `error` with code
  `unknown_page`. It is accepted on this socket only, and also while a confirmation is open.
- **The `hub` page may arrive unasked.** While a download of a model pack runs, the core sends this page about
  once a second, so that the progress moves. Building it asks the site nothing: searching and opening a
  repository are commands (`/hub search`, `/hub files`), and a download starts only after a confirmation.
- **The `courses` page may arrive unasked** once, when a plan that was being made beside the conversation is
  ready (while that page is the one shown; otherwise a `notice` says so).
- **Asking for a page changes nothing.** A block is `text`, `rows` or `fields`, with a `title`, a `text`, a
  `tone` (`""`, `"warn"`, `"dim"`), and:
  - `rows`: each a `text`, a `note`, a `tone` and `actions`. An action is `{label, run, sure}`: `run` is a
    command line that the avatar sends as a `command`, so it is handled, asked about and logged like that
    command typed. The commands a page keeps off the chat (the hub's, the direct chat's, the memory's) are sent
    with `ask` and without `menus` (see "Numbered commands"); `sure` asks the avatar to have the button pressed twice.
  - `fields`: settings fields as in `settings`; a change is sent with `settings_set`.
  - `entry`: an optional action whose `run` ends in a space: a one-line input, sent as `run` + what was typed.
- **How it is laid out and drawn (since version 10).** Presentation only: what a change may do is still decided
  when `settings_set` arrives. An avatar ignores what it does not know.
  - Every block has a `layout`: `wide` (a whole row), `major` (7 of 12 columns) or `minor` (5 of 12), a `help`
    line for under its title, and `of`: when not empty, the block is shown only while the card with that id is
    the chosen one.
  - A block of kind `cards` has `cards`: each an `id`, a `title`, a `sub` line, a `colour` (`green`, `blue`,
    `red` or empty), up to six short `badges`, a `stat` (`{label, percent}` or null, drawn as a thin bar),
    `actions`, `current` (the one in use) and `group` (the heading it is listed under). Choosing a card is the
    avatar's own business; nothing is sent.
  - **Since version 11**, a block has a `look` for when it is not a plain tile: `list` (cards as one row each,
    under their `group`), `stats` (cards as figures side by side: `title`, the figure in `sub`, a note in the
    first badge), `filters` (the first row's actions as chips), `timeline` (rows under the block's title as a
    heading), `chips` (the rows' actions as chips in a tile), `bar` (one line above a conversation: title,
    text, `summary`, a button per `side` block, the first row's actions) and `side` (not on the page: shown in
    the drawer beside it while its button in the bar is pressed).
  - Two more looks draw a block's `numbers` (up to four lists of up to 1024 numbers): `map` (per cell: where
    it is, 0 to 3; how warm, 0 to 1; whether it is in use now, 0 or 1) and `chart` (bars side by side, one
    list per colour, the newest entry last). A field may carry `explain`: a longer text about what the setting
    does, shown when the pointer rests on its "?". An avatar that knows neither leaves them out.
  - Since version 11 a row may have `when` (a time of day), `mark` (a small light: `green`, `blue`, `violet`,
    `white`, `amber`, `off`), `result` (how it ended, at the right), `more` (details shown when the row is
    clicked) and `keys` (key caps at the right). An action may have `show` instead of a command: pressing it
    asks for the page again with that text as the filter; `on` marks the one that holds.
  - Since version 19 a row may have an `icon` (one of a fixed set of names; one the avatar does not know is left
    out) and `press`: the action a click on the row stands for, or null. The row's other `actions` are then in a
    menu. A block may have an `icon` before its title and a `menu` (actions about the whole block). The look
    `tools` is the first row's actions as buttons on the page itself. An action whose `run` ends in a space asks
    for the rest in place; its `kind` (`primary`, `secondary`, `quiet`, `danger`, or empty) says how it is drawn.
  - Since version 11 a field may be `unset` (its `value` is only where the control rests; nothing is set) and
    `resets` (the value `"default"` hands it back). Fields whose id begins with `server.` or `direct.` are
    not in the settings files: a `settings_set` for one does what `/server set` or `/direct set` does with
    the same value, is answered with `settings_done` or an `error` that names the field, and never asks.
  - Every field has a `control`: `switch`, `segment` (a few short choices side by side), `pick` (choices as
    cards: `options`, each `{value, title, help, tone}`, tone `out` for one that sends data off the machine),
    `slider` (with `min`, `max`, `step`, `unit`), `meter` (since version 13: a mark on the microphone's live
    level meter, with `min`, `max`, `step`; 0 means automatic), `chips` (a list, one chip per item), `list` (a drop-down),
    `text`, `number` or `secret`; and `badges`: `asks_first` (a change in some direction shows a card) and
    `restart` (it takes effect when the voice service restarts).
- Every text is one plain line of at most 300 characters; a block has at most 200 rows and says how many more
  there are. No key, no file content and no tool parameter is on any page; the log page shows a fixed list of
  fields per kind of event.

## Images

Since version 7. An image for the brain to look at waits in the core until the user's next message.

- A pasted image is sent as `{"type": "attach_part", "id": ID, "index": N, "last": BOOL, "data": BASE64}`, each
  part encoded by itself, in order. When the last part is in, the core checks the whole (PNG, JPEG or WebP by
  its first bytes, at most 5 MB). Accepted on this socket only.
- A file is attached with the command `/attach PATH` (read through the permission engine); `/attach clear`
  drops what waits.
- The core answers with `{"type": "attached", "images": [{"name", "kb"}, ...]}`: everything that waits now (an
  empty list: nothing). It is sent again, empty, when the images go with a message. Refusals are `error` with
  `not_an_image`, `too_big`, `too_many`, `bad_part`, or the permission engine's own code.

## The overlay

Since version 8. She is hidden until called.

- `abel show`, `abel hide`, `abel chat` and `abel app` (meant for keys) send `{"type": "overlay", "action": "toggle"|"show"|"hide"|"chat"|"app"}`
  to the notice socket; the core passes it to the avatar and answers `panel_done`. `toggle` shows her or puts
  her away (and a notice with her); `chat` opens the line to type to her; `app` (since version 19) opens her window, goes to it, or closes it when it has the focus. The core does nothing else with it.
- `{"type": "brain", "name", "colour", "where"}` tells the avatar which brain answers now: `colour` is `green`,
  `blue` or `red` (the profile's `colour`, else green on this machine and blue elsewhere), `where` is `local` or
  `cloud`. Sent when the avatar connects and whenever it changes.
- `status` (while watched) also carries `cpu_percent`, `gpu_percent`, `ram_used_mb` and `ram_total_mb`, each a
  number or null.
- `{"type": "word", "index", "of"}` is sent once per word while an answer is being spoken, at the moment the
  word is said (by the voice's own pace), so that her orb can pulse with it.

## Settings

Since version 4. These three messages are the user's own actions: they are accepted on this socket only (the
notice socket refuses them), and no tool can reach them, so a model cannot change a setting.

- `settings_get` is answered with `settings`. A field's `kind` is `switch`, `choice`, `number`, `text`, `list`,
  `folders` or `secret`; `asks` says in a few words when changing it shows a card (empty: never). A `secret`
  field's value is only `"stored, sealed"`, `"stored, not sealed"` or `"none"`.
- `settings_set` changes one field. The core writes the new file text and reads it back with the loader that
  runs at start; what that loader refuses is answered with `error` (`bad_value`), and nothing is written. Other
  refusals: `unknown_setting`, `unchanged`, `not_allowed` (it would leave him unable to work), `bad_file` (the
  file on disk cannot be read as it is).
- **A change that widens** what he or a brain may do or see is put to the user first, as a `confirm_request`
  with `action` `"setting"` and `level` `"change"`, showing the setting, its value now and after, and what it
  allows. Anything but yes answers `error` with code `declined`, and no file is touched. Which changes widen is
  a fixed table in the core (`settings.py`); a field it does not name asks for any change.
- After the write the change is taken into use at once: the agent is rebuilt from the files (the conversation
  and the current folder carry over), or for a voice setting the voice service is told to read its file again.
  If that fails, the file is put back and the answer is `error` with code `not_applied`.
- `key_set` stores a key sealed, as `/brain key` does. The value is never echoed, logged or sent back; a
  message that is not exactly right is refused as `bad_message` without quoting it.
- Each change is written to the audit log as `setting_changed` (field, asked, old and new value; for a key the
  field only), each refusal as `setting_refused`.

## Confirmations

```json
{"type": "state", "value": "confirm_request"}
{"type": "confirm_request", "id": "72b3a3cacfd9", "action": "add_note", "level": "change",
 "summary": "Save this note?", "details": [["File", "~/Notes/notes.md"], ["Note", "dentist on Monday"]]}
```

The avatar shows `summary` and every `details` pair exactly as sent, then answers:

```json
{"type": "confirm_response", "id": "72b3a3cacfd9", "approved": true}
```

Only this is a yes: the `id` of the open request and `approved` being the JSON value `true`. Everything else
is a no: `false`, any other value, another id, no answer within 5 minutes, a closed connection. While a
confirmation is open, other messages are answered with an error (`waiting_for_confirmation`,
`nothing_to_confirm` or `bad_message`) and dropped; they are not queued. With no avatar connected, nothing
can be confirmed.

## Example

```json
← {"type": "hello", "protocol": 30, "state": "idle", "commands": []}
→ {"type": "user_message", "text": "How much RAM is free?"}
← {"type": "state", "value": "thinking"}
← {"type": "assistant_message", "text": "About 16 GB of 30 GB.", "request_id": "61ff…", "source": "local",
   "actions": [{"tool": "system_status", "outcome": "ok", "error_code": null}], "cost_usd": null}
← {"type": "state", "value": "idle"}
```

## How she got there (protocol 12)

While a request runs, the core tells its steps as they happen. Each is one message, with the request's id
(the one the `assistant_message` will carry):

```json
← {"type": "step", "request_id": "61ff…", "kind": "thought", "text": "The user wants their notes folder. "}
← {"type": "step", "request_id": "61ff…", "kind": "tool", "tool": "list_dir", "ok": true, "ms": 12, "about": "folder: ~/notes"}
```

- `thought`: a piece of the model's thinking, to append to the pieces before it. The core gathers pieces for
  about a tenth of a second and stops after 8,000 characters per request; the last piece then has
  `"cut": true`.
- `tool`: a tool call that just ran, whether it worked and how long it took. `about` holds only the arguments
  a table in the core allows for that tool (`steps.SHOWN`): places and switches, never free text (a note's
  text, a commit message, a search text, a link, a cloud task).
- `answer`: a piece of what the model is writing as its answer, to append to the pieces before it
  (`{"kind": "answer", "text": "All calm, "}`), up to 12,000 characters. With `"reset": true` what was shown so
  far is taken away again: the model wrote a sentence and then called a tool, so that was not the answer.
  Shown only: the answer that counts is the whole one in `assistant_message`, which replaces it. These pieces
  are sent whether or not `show_steps` is on; thoughts and tools only while it is.
- The avatar shows them on a live card and, when the answer arrives, folds them under it. It keeps them in
  memory only, for the newest 20 answers. The core keeps nothing: the audit log gets the length of the
  thinking, never the text, and thinking is never sent back to a model.
- Sent only for a request typed or spoken to the main conversation. Thoughts and tools only while
  `[assistant] show_steps` is on (the default; a switch on the Behaviour page). A brain whose server sends no
  thinking shows its tool steps only.

## Commands and suggestions

A `command` whose answer is text (`/help`, `/guide`, `/cd`, `/brain`, `/model`, `/load`, `/unload`) is answered
with `state: thinking`, `command_result`, `state: idle`. `/reset` is answered with `reset_done`. `/cloud ...`
runs like a question: a `confirm_request` first, then `assistant_message` or `error`. `/brain add`,
`/brain key` and `/quit` need the terminal and say so.

**Numbered commands (since version 25).** A command sent by a page's button may carry `ask`, a number from 1 to
2^31 − 1 (`{"type": "command", "text": "/hub cancel", "ask": 3}`). The `command_result` or `error` that answers it
carries the same `ask`, so the page finds its own answer even when a typed command was still waiting for one. A
command without `ask` is answered without it.

While the user types a command, the avatar may send `complete` with the text so far. The core answers with the
commands that start that way, or with what can follow a command: model names with their state after `/load `
and `/model `, topics after `/guide `, brains after `/brain `. Text that does not start with `/` gets no
suggestions, and the avatar does not send it: what the user is writing to ABEL goes nowhere until Enter.

## Full mode steps

During a full-mode cloud run (`/cloud --mode full ...`) the core sends one `confirm_request` per step the cloud
agent wants to take, with `action` `cloud_step` and `level` `cloud`: the details hold the exact `Command` and
its folder, or the `File` and the change. They arrive while the `/cloud` command is still running, one at a
time, and are answered with `confirm_response` like any other. Steps that the core's own rules refuse are never
sent. No answer within the confirmation timeout is a no.

## Rest mode

The `state` value `resting` means he is resting while the user plays: the local model is unloaded and stays so. It
is sent when rest begins, in `hello` when an avatar connects meanwhile, and wherever `idle` would otherwise be
sent. A `user_message` in this state is not answered by the local model: with a cloud agent set up it becomes a
`confirm_request` of level `cloud` (as `/cloud TEXT` would), otherwise an `assistant_message` saying that he is
resting. `idle` is sent when rest ends.

## Other agents' sessions

A coding agent's hooks report its state with `abel session EVENT`, which sends one line to the notice socket:
`{"type": "session", "source": "antigravity", "event": "working", "id": "...", "project": "...", "terminal": "t7", "agent": "t7", "launch": "..."}`.
The last four fields depend on the caller. A protected terminal requires its current launch token. The relay supplies the marker
(`tN` or `pid:N`) and, for a desk agent, its terminal and launch. The core checks the configured source for a live desk agent.
Extra fields are refused. No prompt, tool result or transcript belongs in a report.

| Source | Accepted events |
|---|---|
| `claude-code`, `codex` | `working`, `waiting`, `done`, `error`, `gone` |
| `antigravity` | `started` (ID only), `working`, `done`, `error`, `stopped` (unconfirmed completion) |

Antigravity hooks require equal, nonempty `conversationId` and `rootConversationId`. The ID must be usable as one argument,
at most 80 characters, with no truncation or `default` placeholder. `SessionStart` can bind the ID without signalling activity or readiness.
`PreInvocation` reports work. Both hook entry points classify the [CLI Stop fields](https://antigravity.google/docs/hooks/?tab=cli) before relay.

| Termination reason | Report |
|---|---|
| `NO_TOOL_CALL` | `done` only with literal `fullyIdle: true`, `working` with `false`, otherwise `stopped` |
| `ERROR` | `error` regardless of idle status |
| `USER_CANCELED`, `MAX_INVOCATIONS`, `MAX_FORCED_INVOCATIONS`, `MAX_TOKEN_BUDGET_EXCEEDED` | `stopped` |
| `TERMINAL_STEP_TYPE`, `TERMINAL_CUSTOM_HOOK`, `INJECTED_RESPONSE`, missing or unfamiliar reason | `stopped` |

`stopped` clears the work timer, produces no completion notice and appears as `unknown` in the desk and Workspace.
A subsequent `done` alone cannot clear an interruption or error. Reports carry no per-turn sequence number.

Another root cannot replace the first ID bound to a desk terminal. It blocks delivery for the current launch, including after a core restart.
The desk shows `unknown`. Exit the agent and use **Open again** to start a new launch with the original ID.

The core answers `{"type": "session_done", "shown": true|false}`. Desk sessions update their own row and notices include the terminal.
For activity elsewhere the core sends the avatar
`{"type": "code_sessions", "line": "...", "working": N, "waiting": N}` (also right after `hello`, when someone
is at work), plus a `notice` when a session needs the user, finished at least 45 s of work, or failed.

## Voice

The voice service reports over the notice socket with `{"type": "voice", "event": ..., "text": ...}`; the core
passes it to the avatar: `listening` and `speaking` become the `state` values of the same name, `quiet` and
`spoken` the resting state (`idle` or `resting`), and `heard` (with the recognised text, at most 1000 characters)
becomes `{"type": "heard", "text": "..."}`. The avatar shows that text as the user's and sends it back as a
`user_message` with `"spoken": true`, so a spoken request takes exactly the path of a typed one; it is never
run as a command. After answering, the core hands the answer to the voice service's own socket
(`abel-voice.sock`: `{"type": "speak", "text": ..., "spoken": true|false}`), which decides by its settings
whether to say it. `Not in this version yet` no longer lists the `listening` and `speaking` states.

### How loud the microphone is (protocol 13)

So that the user can see she hears them, the voice service tells how loud the microphone is, as a place on
a meter from 0 to 1 (a logarithmic scale: a quiet room sits near 0, speech in the middle and above).

- **To the core.** A connection to the notice socket whose first line is
  `{"type": "voice_levels", "source": "talk"|"meter"}` stays open, and every line after it is one number
  (`0.412`). `talk`: a request is being listened to; the number says how strongly the voice stands out (from
  what just counts as speech up to the loudest the speaker has been lately), and what is not speech (below
  the sensitivity mark, or below the learnt room) is sent as `0`. `meter`: the Voice page shows its meter; the level is sent as it is. The
  core ends the line at the first thing that is not a number from 0 to 1, after 2 s of silence, after 45 s
  (`talk`) or 330 s (`meter`), when no avatar is connected, and for `meter` when no avatar asked for it. It
  listens to one line of each kind at a time and answers nothing.
- **To the avatar.** `{"type": "level", "source": "talk"|"meter", "value": 0.412}`, at most about thirty a
  second. When a `talk` line ends the avatar gets `{"type": "level", "source": "talk", "value": 0, "over": true}`:
  the microphone has closed.
- **The meter is asked for.** `{"type": "meter", "on": true|false}` (the avatar's own connection only) while
  the Voice page shows the meter. The core passes it to the voice service (`{"type": "meter", "action":
  "start"|"stop"}` on its socket), which opens the microphone for loudness only, recognises and keeps
  nothing, and stops by itself after five minutes or when the core stops taking the levels. The core also
  stops it when the avatar disconnects.

### The words as they form (protocol 14)

While the user speaks a request, a small streaming recogniser in the voice service makes out the words so
far (when its model is installed and "Show my words as I speak" is on). They are **for the eyes only**.

- **To the core.** On the `talk` levels line, a line that is a JSON string (`"Open my config"`) is the
  words so far, the whole text each time. Only sound that counts as speech reaches the recogniser. A string
  on a `meter` line ends that line.
- **To the avatar.** `{"type": "words", "text": "Open my config"}`, at most ten a second, cleaned like a
  notice, one line, at most 200 characters. The avatar shows the text in the listening pill and does nothing
  else with it. When the user has stopped, the pill shows the text of `heard` in its place.
- **What they are not.** The core never takes these words for a request, a command or an answer to a
  question, sends them to no model and writes them to no log. What she is asked is what the hearing model
  makes of the whole utterance afterwards (`heard`), as before.
- A level is shown and forgotten: it is not logged, reaches no model and can start nothing.

The avatar draws the `talk` levels as the bars of the listening pill (a layer surface `abel-listen`, bottom
middle of the monitor in use, no keyboard, no clicks), which shows from the `listening` state until her
answer starts, and the `meter` levels on the Voice page under the sensitivity mark.

- Since version 6, `heard` may carry `"answer": true|false`: the core adds it only for a plain yes or no that was
  said after the user's key and reported by the voice service's own process. The avatar applies it only to the
  question its speech bubble is showing; otherwise it is ignored. A `voice` event may say `"by": "key"|"wake"`.

- The core may hand the voice service speech it fetched itself (the online voice): `{"type": "play", "file": PATH,
  "chars": N}` on the voice socket. The file must be a real WAV file directly inside `$XDG_RUNTIME_DIR/abel-speech/`;
  anything else is refused. The answer carries `typing_ms` (the sound's length divided by the characters).

## The teaching workspace (protocol 15)

The Teach section of the window is drawn from one message, not from a page. Everything its buttons do is a
`/course` command sent as `command`; the dialog for a new course has a message of its own, because a title,
a goal of several lines and a list of places do not fit a command line well.

Avatar to core (main socket only):

```json
{"type": "teach_get"}
{"type": "teach_new", "title": "Algorithms", "goal": "Pass the exam", "language": "en", "paths": ["~/notes/algorithms"], "plan": true}
```

`language` is `en` or `pt`; `paths` (at most 40) are files and folders, each read through the permission
engine exactly like a path typed after `/course add`: a private place is refused and said. With `plan` the
plan is begun at once (local brain only, not while she rests).

Core to avatar, in answer to either, after any `/course` command, and when a plan is ready:

```json
{"type": "teach", "said": "4 files added.", "problem": "",
 "courses": [{"id": 1, "title": "Algorithms", "goal": "Pass the exam", "steps": 7, "files": 4}],
 "open": {"id": 1, "title": "Algorithms", "goal": "Pass the exam", "language": "en", "predict": true, "local_only": false,
          "files_count": 4, "chars": 51200, "large": false, "counted": "steps", "total": 7, "done": 2,
          "files": [{"id": 3, "name": "week1.md", "kind": "markdown", "note": "Markdown, 5 sections", "local_only": false}],
          "units": [{"key": "sorting", "title": "Sorting", "why": "...", "state": "checked", "needs": [], "size": 1800,
                     "places": [{"file": "week1.md", "heading": "Merge sort", "open": 4}], "steps": []}],
          "working": false, "draft": null, "teacher": "local"}}
{"type": "teach_ready", "text": "The plan is ready to look at."}
```

A place's `open` is the number of its file when the core knows where that file was read from, else 0. The
avatar's chip is then a button that sends the command `/course place COURSE FILE`; the path itself is never
sent. (Additive: the protocol number did not change.)

`open` is null while no course is open. `counted` says what `done` and `total` count (`units` for a course
planned in two levels, else `steps`): the same things `units` lists. A unit's own steps are in its `steps`.
`draft` is a plan she proposes (`unit`, `unit_title`, `notes`, `steps`), kept only when `/course accept` is
sent. `teach_ready` is for when the workspace is not on screen: the avatar shows it as a notice then.

While a plan is written, the core sends what has arrived of it, a few times a second at most:

```json
{"type": "teach_progress", "course": 1, "stage": "planning", "elapsed": 48, "what": "units", "unit_title": "",
 "titles": ["Keys", "Tickets"], "chars": 9120}
```

`titles` are the titles read so far out of the unfinished answer, in order (a shorter or different list means
she began again); `what` says what they are (`units` or `steps`), `unit_title` the unit whose steps are being
planned, `chars` how much has arrived, thinking included. The avatar adds them to what is on screen in place.
The same object is `open.progress` in `teach` while a plan is at work. It is shown only: never logged.

A proposed plan (`open.draft`) also carries `source` (`model` or `import`) and, when the course already has a
plan, `diff`: `added`, `removed`, `changed` (step titles, 40 at most each), `lost` (removed steps that have
something on record) and `same` (a count).

A step also carries `covers`: its topics, shown under its short title (empty when the title says it all).

### Sessions: lessons, practice, finding out what is known (protocol 16)

The open course also carries:

- `sessions`: its sessions, the newest first, each `{id, kind, title, status, when, ended}`; `kind` is
  `lesson`, `practice` or `measure`.
- `next`: what a new lesson would teach, `{kind, title, unit}`; `kind` is `step`, `plan` (a unit that needs
  steps of its own first), `done` or `blocked`.
- `can_practise`, `can_measure`: whether those buttons do anything.
- per step, `records`: what is kept about it, each `{id, kind, text, repaired}`; `kind` is `proposition`,
  `confusion` or `owner`.
- `lesson`: the session on screen, or null: `id`, `kind`, `title`, `ended`, `step`, `step_title`,
  `unit_title`, `places`, `phase` (`predict`, `explain`, `check`, `done`), `predicts`, `count`, `hints`,
  `turns` (each `{who, kind, text}`; `who` is `abel`, `you` or `note`, a line the core wrote), `earlier` (how
  many older turns are not sent), `awaiting` (`answer`, `go`, `next`, or empty while she writes), `working`
  (what she is doing, in words), `stage`, `elapsed`, `said` (the turn so far), `failed`, `can_disagree`.

Added since, without a new version number (a client that does not know them loses nothing):

- on the open course, `measured` and `checked`: how many of the plan's own steps measuring has decided, and
  how many a lesson has checked;
- on the open course, `teacher` (`local` or the name of a brain elsewhere), `plan_only` (that brain makes the
  plans only) and `teachers` (the names it can be given to; empty for a course with local-only material). The
  choice is sent as `/course teacher NAME [plan]`, and the core asks first;
- on `lesson`, `measure` (`{asked, left, decided}` while finding out what is known; `left` is an upper
  estimate) and `summary` (once that has ended: each decided step as `{key, title, found, state, why}`,
  where `found` is what measuring made of it and `state` what the plan says now);
- a step's `state` may be `to teach`;
- `turns` holds the newest 200 of a session until `/course earlier` asks for more; `earlier` counts the rest.

Avatar → core, main socket only:

```json
{"type": "teach_answer", "text": "Because only the KDC holds the key.", "dont_know": false}
```

The owner's answer in the open session (8,000 characters at most), or that they do not know. It is text of
theirs, so it is a message of its own and never part of a command line. Every other button of a session is
a `/course` command. The answer is the workspace (`teach`), with `problem` set when it was refused.

Core → avatar, while she writes a turn:

```json
{"type": "teach_piece", "session": 3, "text": "After the first exchange the client holds"}
```

The whole turn so far, a few times a second: shown in place, never logged. The workspace follows when the
turn is complete.

**The knowledge map** (version 17). Avatar to core, main socket only: `{"type": "map_get"}`. The core
answers with one `map` message for each course (`at` of `of`; `of` 0 and `course` null when there is none):

```json
{"type": "map", "at": 1, "of": 2, "problem": "", "course": {"id": 3, "title": "Algorithms", "open": true, "units": false,
  "steps": [{"key": "merge", "parent": "", "title": "Merge sort", "state": "checked", "stamp": "2026-12-14", "needs": ["split"],
             "places": [{"file": "week1.md", "heading": "Merge sort", "open": 4}]}],
  "records": [{"id": 7, "step": "merge", "kind": "proposition", "text": "Merging keeps both halves sorted.", "repaired": false,
               "day": "2026-12-14", "members": []},
              {"id": 9, "step": "merge", "kind": "chain", "text": "Why merge sort is n log n", "repaired": false,
               "day": "2026-12-14", "members": [7, 8]}]}}
```

`problem` says, in words for the owner, that the courses could not be read (`of` is 0 then): the avatar keeps
the map it has and shows the words. Courses come in the order they were made, so a map keeps its places.

Reading only and shown only. It carries titles, states, days and the records' own short texts, never the
material. A `chain` is a line of reasoning: `members` are the ids of the statements it links, the base first.
`needs` are step keys: the steps this one builds on. The owner's own marks (`owner` records) are left out.

## Notices

A second socket, `$XDG_RUNTIME_DIR/abel-notify.sock` (mode 600, same owner check), takes short messages from
the user's own scripts. It is what `abel notify "..."` and a due reminder use.

- One connection carries one line: `{"type": "notify", "text": "...", "title": "..."}` (`text` 1 to 500
  characters, `title` optional, at most 60). The core answers with one line, `{"type": "notify_done",
  "shown": true|false}`, or an `error`, and the connection ends.
- `shown` is true when an avatar was connected and the notice was passed to it as a `notice` message.
- The text is cleaned (plain text, line breaks kept) and passed on. It is **never shown to a model, never
  becomes part of a conversation, and cannot start a tool or answer a confirmation**: this socket accepts no
  other message type, and a `notify` message on the avatar's own socket is refused.
- More than six notices in a minute are dropped (`too_many`). A sender that says nothing is cut off after
  two seconds. The audit log records that a notice came and whether it was shown, not its text.

## The desk (protocol 18)

The owner's projects and their terminals. Only the owner's own clicks and keys come this way: no model has a tool, a
command or any other path to it.

**Connections of their own.** The avatar's conversation is not read while a question is answered, and a terminal can
print without end. So the desk has a connection of its own on the main socket, and so has each terminal that is shown.
They exist only beside a connected avatar, at most eight of them, and end when it goes. The terminals go on.

### Observing an offline pilot Run (protocol 29)

Version 30 requires a matching core and rebuilt avatar. Restart both together on deployment. The avatar checks the primary hello before opening any side connection. A version 29 hello fails this check. The observer, notice, voice and terminal formats are unchanged.

The first line on a dedicated desk side connection may instead select the read-only observer. The usual one-second handover, executable and Linux peer credentials, same PID, current primary generation, eight-connection limit and shutdown with the primary all apply. This line cannot open a subscription or a general desk session. Only further `run_observe` requests are valid on it. The ordinary desk line rejects them. There is no notice, model, terminal or primary conversation route.

```json
{"type":"run_observe","schema_version":1,"project":1,"run":"86828d9ddc2841229b808fca5883655a","request":1,"after":0}
```

All fields are required exactly once. Allow at most 1,024 UTF-8 bytes before LF. The schema version is integer 1, project and request are positive integers below 2⁵³, Run is 32 lower-case hex characters and `after` is an integer from 0 through 256. No extra fields, booleans as numbers, floating point or numeric strings. A malformed opener follows the existing busy/close path. Malformed subsequent messages end the line with `bad_message` or disconnect on a framing failure.

| Response | Exact fields |
|---|---|
| `run_view` | `type`, `request` echoed from this query and `view`, the complete [View v1](../core/src/abel_core/run_pilot_view.py) object |
| `run_error` | `type`, `request` and `code` equal to `unavailable` or `cursor` |

```json
{"type":"run_error","request":1,"code":"unavailable"}
```

The [private harness](workflow/phase-e.md#read-only-mission-control) supplies one preauthorised reader. It checks the pinned project and Run and joins the Run to its project under the synthetic executor lock before projection. A missing reader (including ordinary application desks), wrong membership, closed lab or failed projection returns the same unavailable response. Only an authorised reader can signal a cursor beyond the end. Exceptions, decisions to execute, private inputs and internal rows stay off this line.

Each reply fits 64 KiB before LF. A public view includes project, Run, schema version 1, event `version` (1–256), the current summary, up to 16 findings, eight historical job references and up to 32 ordered public events after the exclusive cursor. The next `cursor` is `after + len(events)`. At the end it equals `version`. Asking there returns an empty page with a fresh summary. Repetition reads again, with no request ledger or decision semantics.

Use one outstanding request and a fresh correlation number per page. A refresh has a 15-second deadline and at most 16 replies, including one restart from zero for a gap, stale cursor or changing version. Check identity, history, overlapping events and the final activity before publishing a complete version. A timeout, contradictory evidence, old connection or replaced selection cannot publish a current verdict. No automatic refresh follows failure.

The highest validated version belongs to the selected lab, project and Run. Retain it through EOF, timeout and reconnect, including when only the first page arrived. Keep incomplete evidence private. A new selection starts with no version or history, even if a different lab reused the public IDs.

Checkout contention can yield `held` with `hold="git_busy"` at the same event version. Both `acceptance_current` and `evidence_current` are false. The receipt and evidence remain in history. Read again from zero to verify the position after release. A change of verification status between pages uses the same bounded recovery pass. A permanent retirement cannot be reversed this way.

### Ordinary desk messages

**The desk's connection** begins with any of these messages and takes only these. Each is answered with `desk`, or with
an `error` (`code`, `message`, and the `terminal` or `project` it is about).

| Message | Fields | Does |
|---|---|---|
| `desk_get` | | |
| `desk_watch` | `on` | while on, the desk is looked at every two seconds and sent when it changed |
| `project_new` | `folder`, `name` (may be empty: the folder's own) | |
| `project_forget` | `project` | off the list, once its terminals have ended; no file is touched |
| `terminal_new` | `project`, `kind` (`shell`), `title`, `command` (the last two may be empty), `beside` (optional, since version 28: a terminal of that project) | in the project's folder, or in that terminal's. The answer has `new`, its id |
| `terminal_again` | `terminal` | one that has ended starts as it was. An agent with a branch of its own: only while that branch is out in its worktree, else `other_branch`, `no_branch` or `bad_folder` |
| `terminal_rename` | `terminal`, `title` | |
| `terminal_move` | `terminal`, `project` | to another project's list; it stays in the folder it runs in |
| `terminal_like` | `terminal` | another one with the same folder and command; the answer has `new` |
| `terminal_folder` | `terminal` | opens its folder in the owner's file manager |
| `terminal_outside` | `terminal` | shows it in the owner's own terminal program too |
| `terminal_close` | `terminal`, `sure` (false) | ends it and takes it off the list. While something runs in it: `still_running`, whose message names the program, until it is sent with `sure` true. For the last terminal in a worktree made for an agent: `keeps_folder` (see below) |

```json
{"type": "desk", "away": false,
 "projects": [{"id": 1, "name": "lab", "folder": "/srv/lab", "there": true, "terminals": [
   {"id": "t7", "kind": "shell", "title": "shell 1", "folder": "/srv/lab", "command": "", "state": "prompt",
    "program": "bash", "started": "2026-12-16T10:00:00+00:00", "ended": null, "code": null}]}],
 "found": [{"id": "t3", "program": "bash"}]}
```

`state` is `prompt` (the shell itself is in front), `running` or `ended`. `away`: tmux did not answer, so the states are as they were last seen.
`there`: whether the project's folder still exists. `found`: terminals that run but are not on the list; they are only shown.

**Where they are (since version 28).** Each project also carries `trees` and `plans`, and each terminal `tree` and `task`:

```json
{"trees": [{"id": "/srv/lab", "branch": "main", "commit": "", "git": true, "linked": false, "there": true, "made": false, "main": true},
           {"id": "/state/worktrees/lab-o2", "branch": "abel/o2-names", "commit": "", "git": true, "linked": true, "there": true, "made": true, "main": false}],
 "plans": [{"id": 4, "name": "Capture", "state": "active", "done": 1, "of": 3, "running": 1}],
 "terminals": [{"id": "t8", "tree": "/state/worktrees/lab-o2", "task": {"key": "O2", "title": "Find names", "status": "in-progress"}}]}
```

`trees` lists the project's own checkout first (`main`), then each one a terminal of it is in. Only the on-demand picker looks
for other worktrees. `id` is the checkout's top folder and stays when the branch changes. `commit`: the first characters, only when no branch is checked
out. `git`: false for a folder in no repository. `linked`: a git worktree. `there`: false when the folder is gone; a terminal in it keeps its `tree`.
`made` is the legacy location flag for the protected worktree area. It cannot establish who created a checkout.
They are read from git's own small files at each look, and no git is started (except where a repository keeps its refs in a table).
`plans`: every plan of the project, archived ones too, counted as in `oplan`. `task`: the objective the terminal was given last,
also once that is done; null for none. With `plan_id` it is the whole address: two plans may each have an O1.

**The agents' screen (since version 24).** Agents draw their windows on a screen of their own that no monitor shows (a
sway with no output of its own). When the core has one, `desk` carries `workspace`:

```json
"workspace": {"screen": "on", "display": "/run/user/1000/abel-agents/wayland-1",
  "windows": [{"id": 9, "capture": "54d7bfa2ff891d5e8b5a4e3d575354ab", "program": "chromium", "title": "a page", "width": 1920, "height": 1050, "agent": "t3"}],
  "outside": [{"agent": "pid:4242", "name": "Claude Code", "project": "lab", "state": "waiting", "ended": false}]}
```

`windows`: newest first, at most 60. `agent`: the marker of its agent (`t<N>`, one of ABEL's terminals; `pid:<N>`, an agent
started outside ABEL), "" when not known whose. `capture`: what `grim -T` takes to photograph it, against the agents'
screen: `display`, its Wayland socket as a full path the core checked ("" while it is off). The avatar runs `grim` only when
that path is a socket, never a link. `outside`: the agents started outside ABEL that
have windows, with what their hooks last said. Each window has a boolean `focused`. Both `workspace_focus` and `workspace_close` require a matching capture and window ID. For example `{"type":"workspace_close","window":9,"capture":"a7f9"}` asks that window to close, as its
own close button would, and is answered with a fresh `desk`, or `not_found` when it is gone. The log keeps its program,
never its title. A positive compositor reply means the close was requested. A failed command gives `close_failed`.

**Live viewer (26).** Open a dedicated side socket with one line such as
`{"type":"workspace_stream","capture":"a7f9","control":false}`. The capture must still exist. Control also requires current guest focus and an available lease. Each new stream is a new grant. On success the next four bytes are ASCII `VIEW` or `USE!`. An error or EOF ends the attempt. After this acknowledgement there is no JSON.

The output is fixed at 1280 × 720. Each rectangle is four unsigned big-endian 16-bit integers x, y, width and height followed by width × height × 4 bytes in BGRX row order. On a control stream only, send eight-byte packets. Key packets are 4, down (0 or 1), two zeros and a big-endian 32-bit keysym. Pointer packets are 5, button mask, two big-endian 16-bit coordinates and two zeros. Wheel events use temporary bits 3 and 4. Disconnect revokes input and releases held buttons and keys. Control expires after 300 seconds or a guest focus, open or close event. Hand back opens a new view-only stream. Reconnect never restores control.

Codes: `bad_message`, `bad_text`, `bad_folder`, `not_found`, `exists`, `full`, `still_running`, `no_tmux`, `no_terminal`,
`io_error`, `failed`, `unavailable`.

**The owner's other terminal windows (since version 19),** on the desk's connection: `{"type": "windows_get"}`, and
`{"type": "window_go", "window": ID}`, which gives that window the focus. Both are answered with
`{"type": "windows", "windows": [{"id": "0x55a1", "name": "~/lab", "program": "vim", "workspace": "3", "here": true}]}`. `{"type": "window_here", "window": ID}` opens a terminal of ABEL's in the
folder of that window's shell (its project is made if there is none) and is answered like `terminal_new`; the window itself is left as it
is. It works where `here` is true; else `bad_folder`. Only the compositor's list and
`/proc` are read, and only windows of known terminal programs are named. An `id` is taken only if it is on the list at that moment
(`not_found` otherwise). The `id` `app` is ABEL's own window: a compositor may refuse the focus to a window that asks for it itself.

**Coding agents (since version 20),** on the desk's connection:

| Message | Fields | Does |
|---|---|---|
| `agent_card` | `project`, optional `beside` terminal | what can be started there, answered with `agent_card`. With `beside`, `folder` is that terminal's destination |
| `agent_worktrees` | `project`, `agent`, `request` | one snapshot of linked checkouts. See version 30 below |
| `agent_start` | `project`, `agent`, `place`, optional `prompt`, `title`, `beside`, `seen`, `selection`, `adopt` | `worktree` makes a new branch named after `title` or the agent. `folder` uses the project's folder. `beside` uses a terminal's current checkout. `existing` uses a picker selection. All return `desk` with `new`, the terminal id |
| `worktree_remove` | `terminal`, `sure` (false) | removes the worktree this ended terminal is in, and its row; the branch stays. An agent's, or a shell's: the worktree may have outlived its agent's row. Never forced: `unsaved` when there is work in it, and `still_running` while any terminal runs in that worktree. Without `sure`: `not_sure`, whose message says what stays and which ignored files go |
| `desk_files` | `terminal` | answered with `desk_files`: for an agent, what differs from the commit it began at; for a shell, what is not committed in its folder (`branch` is then ""), or, in a worktree whose agent was closed, what changed since that was made |
| `desk_diff` | `terminal`, `path`, `commit` (optional) | (since version 23) one file of that list, its lines as they changed: answered with `desk_diff`. `commit`: one of `commits`' (its own change), "" (what is not committed yet), or left out (all since it began). `unknown` for a path the list does not hold, `private` for a file the denylist names (never shown), `not_text` |
| `terminal_image` | `terminal`, `index`, `last`, `data` | one part of a picture pasted into an agent, encoded and checked as under "Images"; part 0 drops one that never ended. Answered with its last part: the picture is a file in `pasted` in that agent's home, and its path stands in the agent's line, without Enter. `bad_message` for a shell, `not_ready` when the agent takes no paste just now |
| `compose_improve` | `terminal`, `n`, `text` | the local brain rewrites the text; `compose_text` with the same `n` comes when it is done, other answers may come before it. A new one ends the one before |
| `compose_stop` | | ends that; no answer |
| `compose_send` | `terminal`, `text`, `sure` (false), `helped` | puts the text into the agent's line and presses Enter: `compose_sent` |

```json
{"type": "agent_card", "project": 1, "folder": "/srv/lab", "own_branch": true, "repository": true, "from": "main", "missing": ["AGENTS.md"],
 "unsaved": 2, "submodules": 0, "taken": "", "room": 3, "under": "abel/", "seen": "5f1d0c9a7be34426.90ab12cd34ef5678", "agents": [{"key": "codex", "name": "Codex", "prompt": true, "why": ""}]}
{"type": "desk_files", "terminal": "t7", "branch": "abel/codex", "count": 412,
 "files": [{"path": "a.py", "added": 3, "removed": 1, "new": false}, {"path": "b.py", "added": null, "removed": null, "new": true}]}
{"type": "desk_diff", "terminal": "t7", "path": "a.py", "more": false, "lines": ["@@ -1,2 +1,2 @@", " import os", "-x = 1", "+x = 2"]}
{"type": "compose_text", "n": 4, "text": "...", "problem": ""}
{"type": "compose_sent", "terminal": "t7", "sent": true, "why": ""}
```

**Existing worktrees (version 30).** Only on the ordinary authenticated desk connection. Selecting **Existing worktree**, changing the agent there or pressing **Refresh** requests a snapshot. The avatar ignores replies for another project, agent or request. No discovery runs on a watch tick or a handoff.

```json
{"type":"agent_worktrees","project":1,"agent":"codex","request":3}
{"type":"agent_worktrees","project":1,"agent":"codex","request":3,"items":[{"folder":"/state/abel/worktrees/ci","branch":"abel/ci","detached":false,"modified":true,"origin":"unknown","terminals":[],"why":"","selection":"0123456789abcdef0123456789abcdef"}],"problem":"","more":0}
{"type":"agent_start","project":1,"agent":"codex","place":"existing","prompt":"","selection":"0123456789abcdef0123456789abcdef","adopt":true}
```

`request` is a positive integer below 2⁵³. `problem` explains a failed listing. Otherwise `items` can be empty, with at most 64 rows and `more` counting omitted rows. `folder` is the exact launch directory for an available row. An unavailable row can show the registered checkout path. `modified` describes Git status against the linked owner index, or null if unavailable. `terminals` gives up to four associated titles, ids and open or ended states. `why` explains a disabled row. Only available rows have a nonempty `selection`.

The core holds one snapshot. A selection is 32 lowercase hex characters, scoped to project, agent, checkout, branch, tip, destination and provenance. Refresh, restart or consumption invalidates it. No path is accepted from GTK. `existing` requires this selection and empty or omitted `title`, `beside` and `seen`. With `origin` equal to `unknown`, the owner must check adoption and send `adopt: true`. For `created` or `adopted` it must be false or absent. Other places cannot use a selection or request adoption. A failed start leaves the prompt available for refresh. See [eligibility and storage](workflow/git-security.md#choosing-an-existing-worktree).

**`seen`** is the core's mark of the checkout the card shows: which worktree of which repository, and which branch (or, with none out, which
commit). It is sent back as it came. The core asks git again when the start is asked for and once more right before the program runs; another branch,
another worktree or another repository in that folder by then gives `old_card`, and nothing is started. A new commit on the same branch does not
change it. `seen` is "" for a folder in no repository. It is required for `beside` and checked when supplied for `worktree` and `folder`.

With `beside`, `agent_card` also has `beside` and `branch` (what is checked out there now, "" for none), and `taken` is about that worktree: also why git does not take it for the one that was made. `agents[].why` says why one cannot be started. `taken`: why the real folder cannot be used now. `missing`: instruction files git ignores, which a worktree will not
have (`AGENTS.md` and `CLAUDE.md` are copied into it, and are named only when they are links). `unsaved`: changes that are not committed, which it will not have either (-1: git was too slow to count them). `submodules`: how many the
commit it starts from has; their folders are empty in a worktree until they are updated there. `files` holds at most 300, `count` is the true number; `added` and `removed` are null for what is not text; a new file has its lines in `added` (since version 23). `commits` (since version 23): the same, one commit at a time,
each `{"commit", "subject", "files", "count"}`, newest first, at most 30; what is not committed yet comes first with `commit` "", only when there is some. `desk_diff`'s
`lines` are git's, without its head: hunks (`@@`), then lines that begin with `+`, `-` or a space; a new file's are all `+`. At most 3,000
lines of at most 400 characters; `more` says that some were left out.

In `desk` such a terminal has `kind` `agent` and also `agent` (its name), `branch` (the one it was started on in a worktree; empty in the real folder), `on` (what is checked out where it works, "" for no branch; in the real folder only while it runs), `since` (when its state began) and `reports` (whether its
hooks tell anything). Its `state` is `starting`, `working`, `waiting`, `done`, `error`, `unknown` or `ended`, and `running` for one that reports nothing. After a restart of the core it is `unknown` until the next report.

`compose_send` is refused with `not_ready` unless the state is `done`, and with `half_typed` when the owner typed in the terminal since the agent's last turn (or may have: the core was restarted), until it is sent with `sure` true.
The confirmation only overrides `half_typed`. A conversation conflict blocks composer sends, hand-offs and image paste.
The core checks readiness again before paste and before Enter.
`sent` false: the text is in the line, Enter was not pressed, and `why` says what came between. A text has at most 8,000 characters, and does not begin
with `!`, `/`, `#` or `-`. `terminal_close` of the last terminal in a worktree made for an agent, be it the agent or a shell, answers `keeps_folder` until it is sent with `sure` true (also while something runs in it, which the message then says). While another terminal of the list is in that worktree there is no such question, and what is known of where it began goes to that one.
More codes: `no_agent`, `bad_agents`, `denied`, `busy_folder`, `no_commit`, `unsaved`, `git`; since version 28 `old_card`, `no_branch`, `other_branch`.

A `notice` about one of these terminals carries `terminal`, so that the window can show it.

**Named plans (version 27)** use the desk connection. Only the owner's clicks come this way.
A successful request returns `oplan` for the selection, including summaries of the project's plans.
Errors for valid requests carry `project` and, when supplied, `plan_id`.

**Scope** below means four required integer fields in the request itself, `project`, `plan_id`, `revision`
and `stamp`. Copy them from the last `oplan` (or the handoff card for its yes). IDs are positive.
The core rejects another selection or an outdated revision or stamp with `old_plan`. Read again before retrying.
The stamp in a summary is the stored stamp. The top-level stamp includes temporary draft updates too.

| Message | Fields | Does |
|---|---|---|
| `plan_get` | `project` | Read the saved selection and list of plans |
| `plan_manage` | scope, `action`, optional `name`, `target`, `confirm` | See the actions below |
| `plan_goal` | scope, `goal`, `wants` | the plan's goal: plain text, at most 1,000 characters; and (since version 22) what the owner wants for this plan, at most 4,000, "" for nothing |
| `plan_clear` | scope, `confirm` true | clears the goal, instructions and objectives. Their ids are never used again. Refused while one is in progress |
| `objective_save` | scope, `objective`: `{key, title, goal, done_when, needs, parent, kind, agent}` | `key` empty: a new one. Its status and who is on it stay as they were |
| `objective_drop` | scope, `key`, `confirm` true | refused while it is in progress or has parts; it is taken out of every `needs` |
| `objective_status` | scope, `key`, `status`, `note` | a step of the design's table; `blocked` and `cancelled` need a `note`. `in-progress` from here means the owner does it, with no terminal on it |
| `plan_draft` | scope, `goal`, `notes` | the brain on this machine proposes a plan; one at a time in the whole desk. Refused with `exists` when the plan has objectives, `not_ready` when that brain is not the one in use or rests |
| `plan_draft_stop` | scope | stops a proposal, or throws one away |
| `plan_accept` | scope | the proposal becomes the plan, its ids given then |

Actions `create`, `duplicate` and `rename` take a unique single-line name of up to 60 characters.
Creating or duplicating selects the new active plan. `select` takes the destination ID as `target`.
`pause` allows existing work to finish. `complete` requires all objectives done or cancelled.
`resume` reopens a paused or completed plan. `archive` and `delete` require `confirm: true` and
refuse outstanding work or drafts. Deletion also refuses live agents. `restore` makes an archive active.
Deleting the last plan creates an empty Main. No action removes a file, worktree or branch.

```json
{"type": "oplan", "project": 1, "plan_id": 3, "plans": [{"id":3,"name":"Main","state":"active","done":2,"of":8,"running":1,"revision":6,"stamp":11,"created":"2026-12-19T10:00:00+00:00","modified":"2026-12-19T10:30:00+00:00"}], "goal": "See who talked to whom", "wants": "Only Python.", "revision": 6, "stamp": 11,
 "agents": [{"key": "codex", "name": "Codex", "prompt": true}],
 "objectives": [{"key": "O3", "title": "Find names in DNS and TLS", "goal": "...", "done_when": ["..."], "needs": ["O2"], "parent": "",
                 "kind": "build", "agent": "", "status": "in-progress", "note": "", "terminal": "t7", "branch": "abel/packet-lab-names",
                 "leaf": true, "waits": [], "changed": false, "there": true}],
 "draft": null}
```

`revision` goes up with every change of content, and an edit names the revision it was made on: an older one is
refused with `old_plan`. `stamp` goes up with statuses too. `kind` is `build`, `fix`, `review`, `research` or `write`;
`status` is `pending`, `in-progress`, `done`, `blocked` or `cancelled`; the status of one with parts is worked out from them.
An objective's `agent` is the `key` of one of `agents`, or "" for any; one with `prompt` false cannot be handed an objective.
`draft`: null, or `{"goal", "working": true, "titles": [...], "objectives": [], "problem": ""}` while it is written;
then `working` is false and `objectives` is as in the plan, or empty with `problem` saying why. Nothing of a proposal is
kept until `plan_accept`, and the stamp also moves with it. The notes are kept as `wants` when it is accepted (if there are any).
`wants` goes into every hand-off's brief, after the goal. The brain gets the goal, the notes, the names at the top of
the folder and the first 8 KB of its README, each through the owner's rules for folders, and one tool that only proposes.
`waits`: what it needs that is not done. `changed`: edited since it was handed over. `there`: its terminal is still on the list. `terminal` is `starting` from the yes until a new agent is there (it stays so if the core stops in between: "Take it back").
At most 40 objectives, on two levels. Codes: `bad_plan` (its message names the objective), `old_plan`, `bad_status`.

**Handing an objective over**, on the same connection:

| Message | Fields | Does |
|---|---|---|
| `handoff_card` | scope, `key` | answered with `handoff`, the card |
| `handoff_start` | scope, `key`, `text`, `agent`, `place` (`worktree`), `start` (""), `terminal` (""), `sure` (false), `seen` (the card's, as in `agent_start`; not looked at with `start` or `terminal`) | the owner's yes: a new agent with `text` as its first prompt, or, with `terminal`, the text into a running agent's line. Answered with `handed`, then `desk` with its terminal as `new` |

```json
{"type": "handoff", "project": 1, "plan_id": 3, "stamp": 11, "key": "O5", "revision": 6, "objective": {"key": "O5", "title": "Draw the timeline", "status": "pending", "leaf": true},
 "brief": "Objective O5: Draw the timeline\n\nOne bar for each flow.",
 "folder": "/srv/lab", "agents": [{"key": "codex", "name": "Codex", "prompt": true, "why": ""}], "own_branch": true, "repository": true,
 "from": "main", "missing": [], "unsaved": 0, "submodules": 0, "taken": "", "room": 2, "under": "abel/", "seen": "5f1d0c9a7be34426.90ab12cd34ef5678",
 "running": [{"terminal": "t7", "title": "Codex 1", "why": ""}],
 "starts": [{"branch": "abel/o3-find-names", "says": "O3: abel/o3-find-names"}, {"branch": "", "says": "main"}],
 "notes": [], "checks": [{"says": "The plan is as you see it.", "ok": true}, {"says": "It waits for O3.", "ok": false}]}
{"type": "handed", "project": 1, "plan_id": 3, "key": "O5", "terminal": "t8", "sent": true, "why": ""}
```

The card has all that `agent_card` has; an agent's `why` also says when the objective is for another agent, when the
owner's `agents.toml` does not give it this kind of work (`kinds = ["review", "research"]`), or when it takes no first
prompt. `running`: the project's agents, `why` empty for one that waits for its next prompt and is on no objective.
`starts`: where a new branch may begin. The branch of an objective it builds on that is not merged comes first when
it is the only one; with more, what is checked out comes first and `notes` says what a new branch will miss. `start`
must be one of these. `checks`: the plan the card was made from, a leaf, waiting, what it needs done.

At the yes every check is made again, in this order, and the first failure is the answer: `old_plan`, `bad_status`
(it has parts), `not_ready` (not waiting, or it waits for another), `denied` (the wrong agent or kind, or the folder is
closed to it), `full`, `busy_folder`, and for a running agent `not_ready` and the composer's own. Then the objective is
`in-progress` and tied to the terminal, and the agent starts. If it does not start, the objective waits again and
nothing of it is left. `sent` false: the text stands in the agent's line, not sent; the objective stays taken.

Each project in `desk` carries a selected `plan` like `{"id": 3, "stamp": 11, "done": 2, "of": 8}`.
Counts include leaves except cancelled ones. Each terminal has `plan_id` (0 if unbound) and `objective`
(empty when idle). The window requests `plan_get` when either the ID or stamp changes.
A handoff can use an unbound agent or an agent of that plan. The binding survives finishing an objective.

Both kinds of connection exist only beside the conversation's. One that comes first (after a restart of the core, say) is told
`bad_message` and closed, so that the conversation finds its place free: open them after its `hello`, and again after each new one.

**A terminal's connection** begins with `{"type": "terminal_stream", "terminal": "t7", "columns": 120, "rows": 34}` (20 to
500 columns, 5 to 200 rows). It is answered with an `error`, or with the screen as it is and then whatever is printed:

| Down | |
|---|---|
| `{"out": BASE64}` | bytes for a terminal widget. A whole screen begins with a reset, so it can be fed like the rest |
| `{"gap": true}` | output was skipped, because the window did not keep up; a whole screen follows |
| `{"end": CODE}` | the program has ended (null: the code is not known, or the terminal was closed); the connection closes |

| Up | |
|---|---|
| `{"in": BASE64}` | keys, at most 48 KB at a time |
| `{"size": [COLUMNS, ROWS]}` | the new size, when it has settled; a whole screen follows |

Anything else ends the stream. So does a window that reads nothing for ten seconds: then there is no `end`, and the window
may open the stream again. At most four at a time. What passes is neither kept nor logged, only how many bytes were typed.

**A widget that answers programs' questions** (VTE does: "where is the cursor?", "which colours?") must not send those
answers up: tmux has answered already, and they would arrive as typed text.

**On the notice socket:** `{"type": "term", "folder": "/srv/lab"}` (`abel term`) starts a shell there and answers
`{"type": "term_ready", "terminal": "t7", "attach": ["tmux", ...]}`, the command that shows it; or an `error`. At most ten a minute. It
takes no command to run.
`{"type": "agents_screen", "agent": "pid:4242"}` (`abel screen`, since version 24; `agent` optional) starts the agents' screen
if need be and answers `{"type": "agents_screen", "env": {"WAYLAND_DISPLAY": ..., "DISPLAY": ..., "SWAYSOCK": ...}}`: the
settings that send an agent's windows there. All three are "" when it cannot run, so that the windows fail instead of
showing on the owner's screen. An agent named in `agent` keeps it running while its process lives.

Protected terminal session reports carry `launch`, a 32-character lowercase hexadecimal identifier set by the host supervisor. The guest hook forwards only event, source, session ID and project name through a private relay. A missing or stale launch cannot establish readiness. The public shell helpers call `abel agent KIND` and fail closed. `abel screen` alone supplies no sandbox.

## Not in this version yet

Cancelling a running request.

## The direct chat (protocol 9)

The panel's Direct page talks to the local model itself. Main socket only.

```json
{"type": "direct_message", "text": "What is a mutex?"}
{"type": "direct_reply", "text": "A lock that ...", "ok": true, "model": "inkling-2-mini", "tokens_out": 93, "thinking": "..."}
{"type": "direct_reply", "text": "No model is loaded. Load one on this page first.", "ok": false}
```

While the model writes, the core hands on what it writes in small batches (about ten a second), first the
thinking, then the answer: `{"type": "direct_piece", "kind": "thought" | "answer", "text": "..."}`. They are
for showing only and are never logged; the `direct_reply` that follows carries the whole and replaces them.
An avatar that does not know the message loses nothing but the live view.

The core sends the line to the model server on this machine with that page's conversation and nothing else
(no system prompt unless the owner set one for the page, no tools), and never loads a model for it.
`thinking` is what a thinking model reasoned first, when the server reports it; it is shown apart and is not
part of the conversation sent next time. The page's settings and its Clear button are ordinary commands
(`/direct set KEY VALUE`, `/direct clear`, and `/direct load NAME` / `/direct unload`, which change the model in the
server's memory without pointing her own brain at it); the model server's defaults are `/server set KEY VALUE`.
