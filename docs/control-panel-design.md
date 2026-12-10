# Control panel and interactive commands: design

> **History.** This document was written when the project was still Mr. Kiri, a sprite character, and uses
> the names of that time (`kiri`, "he", the studio, sitting on the panel). What it describes was built and
> most of it is still how ABEL works; the README and `docs/ipc-protocol.md` describe the present state.

Status: approved by the owner. Built in five parts; the plans are in `docs/plans/`.

## Intent

Today Mr. Kiri is controlled by typed chat commands (`/model NAME`, `/brain`, `/memory forget 3`) and by
hand-edited files in `~/.config/kiri/`. The owner wants one place for all of it: a panel opened with a key and
closed with Esc, which is also his chat, only bigger and more complete, and in which he himself has a place.
Image and video brains come after this, and will show their results in the panel's chat.

## Goals

1. **Interactive commands.** Most commands open a picker (arrow keys, Enter, click) instead of needing typed
   arguments. Works in the small chat box and in the panel.
2. **Every setting reachable from the panel**: him, the brains, PolyStrata's models, voice, behaviour, privacy
   and budgets. Anything that widens what he or a brain may do or see asks with a confirmation card and is logged.
3. **Memory in view**: every fact and conversation note, removable; facts can be added by hand.
4. **A better chat**: wide, scrollable history of the conversation, cards and pickers inline, room for pictures
   and video later.
5. **Saved chats in folders.** The owner chooses which conversations to keep, sorts them into folders
   (teacher, cybersecurity, note writing), and resumes one later. Each chat keeps its own context.
6. **"Don't ask" for low-risk actions**: a switch per kind of action, so that for example a reminder is just
   added. The risky ones cannot be switched.
7. **His place.** At full size he glitch-teleports into a studio inside the panel; at the small floating size he
   sits on the panel's top edge; when it closes he teleports back to the floor.
8. **Costs next to nothing when closed.** Never opened, the avatar's idle footprint stays as it is (about
   22 MB, 0.1% of a core). After the panel has been opened and closed, it may keep at most 15 MB more (GTK's
   font and style caches) and no CPU. This is measured with a throwaway test window before the real one is
   built; if it cannot be met, the work stops and the owner is asked, because the fix would be approach 2.

## Non-goals

- Image and video brains (the next project; the chat only leaves room for them).
- Editing PolyStrata's own launch files (context size, VRAM reserve): they belong to another project. The
  panel lists, loads and unloads models and shows the server's state.
- Remote access, themes, a settings search, Codex's own session hooks.
- Role-play characters. A folder's instructions shape how he helps (a teacher who quizzes), on top of his own
  persona; they do not replace him.
- Saving every conversation. Only the ones the owner saves are kept.
- A core that does two things at once. It handles one request at a time, as today (see "While he is busy").

## Anti-goals (it has failed if)

- one click, or anything a model does, can loosen a security setting without the card;
- a setting can be changed by a model: settings messages are the user's own actions only, no tool exposes them;
- the avatar program writes configuration files or acts on the system (it still only shows and asks; the core
  validates and writes);
- an API key is ever displayed, logged or sent back to the avatar;
- the panel costs memory or CPU while closed.

## Constraints

- The security principles (`docs/PRINCIPLES.md`) hold as they are. This design changes none of them.
- One avatar connection to the core, as today.
- No new dependencies. (Anything that turns out to need one is asked first.)
- Low resource use is a requirement: measured before and after, open and closed.
- English everywhere; public files say "the owner".

## Approaches considered

1. **Inside the avatar program (chosen).** A second window of the Rust/GTK4 program that already draws him.
   He appears in the panel with the same drawing code (face, tie, moods, teleport), the chat is the same
   component as the small box, the one core connection is reused, no new libraries. Built on open, dropped on
   close.
2. **A separate app.** Isolated from the avatar, but the core would have to serve two programs, and showing him
   inside another program's window needs the two to coordinate a teleport. Much more work, same result.
3. **A web page in an embedded browser.** Easiest rich layout and video, but a browser engine costs hundreds of
   MB and a local web server is reachable by other programs: against the resource rule and the security design.

The owner chose 1, with layout A (studio on the left, channels across the top, chat on the right), from a mockup
kept on the owner's machine (not in git).

## Decided by the owner

- Every setting is changeable from the panel; widening asks with a card and is logged; tightening does not ask.
- Interactive pickers for most commands, like a model picker in a coding assistant.
- The panel is his chat too.
- Two sizes: small floating (he sits on its top edge) and full (he is inside, in his studio). Closing: back to
  the floor.
- The small size stays open while the owner works, and it **replaces today's chat box**: a left click on him
  opens it. Only the full size behaves like a launcher.
- At most 15 MB kept after the panel was opened and closed.
- "Don't ask" switches, with this split. May be switched: opening apps and files; adding and cancelling
  reminders; adding a line to the notes file; remembering and forgetting a fact. Always ask, no switch:
  pushing, committing, editing the vault, anything sent to a cloud brain.
- Saved chats: only the ones the owner chooses; folders that fit a personal assistant (so: with their own
  instructions and brain); each chat has its own context and does not share it.
- Layout A. The look: his style (dark, near-monochrome, red and cyan accents, broadcast-desk idea: pages are
  channels, ON AIR lamp, the glitch edge).

## The design

### Part 1: interactive commands

The core already answers `complete` with `completions` while a command is typed. That grows into a menu:

- The avatar asks for the options of a partial command (`/model`, `/cloud --brain codex`). The core answers
  with a title and items; each item has a label, a short detail (for a model: its size and whether it is
  loaded), and either the full command it runs or the longer partial command it leads to. So a picker is a
  small tree, walked one request at a time, and the core stays the only place that knows the choices.
- A step may be free text (the task of `/cloud`, a folder): the picker then hands back to the entry line with
  the command filled in so far.
- Enter on a bare command opens its picker; typing arguments by hand still works exactly as today.
- Pickers: `/model` (models, unload), `/load`, `/brain` (switch; add; key), `/cloud` (brain, mode, folders, then
  the task), `/rest` (on, off, automatic), `/memory` (the list, forget), `/guide` (topics), `/cd` (recent
  folders), and the avatar's own `/monitor`, `/head`, `/body`, `/quiet`, `/away`, `/hide`.
- A picked command goes through the same handler as a typed one: same checks, same cards, same log.

### Part 2: settings in the core

Two new kinds of message from the avatar, both the user's own actions:

- **Read:** the core returns the settings as sections of described fields (key, label, kind: switch, choice,
  number, text, list of folders; current value; allowed choices; a one-line explanation). The panel draws
  what it is told; it holds no knowledge of the files.
- **Change one field:** the core validates it with the same code that reads the files (so the panel can never
  write something the loader would refuse), decides whether it widens, asks if so, writes the file atomically
  with a backup of the previous version, logs `setting_changed` (which key, by whom; old and new value unless
  it is a secret), and applies it to the running session.

**What widens** (decided in the core by a fixed table; a field not in the table counts as widening):

| Asks with a card | Does not ask |
|---|---|
| a brain asked less often (`ask` toward "session"/"never") | a brain asked more often |
| a brain given a mode (above all `full`), a folder, or `local_only = true` | a mode, folder or `local_only` taken away |
| a new brain that is not on this machine; a remote brain's address changed | a brain removed |
| the rest stand-in or the default cloud brain changed | |
| a denylist entry or a local-only folder removed; an editable folder or the notes file added or moved | a denylist entry or local-only folder added |
| a budget raised; an allowed network domain added; the workspace folder moved | a budget lowered; a domain removed |
| a "don't ask" switch turned on | turned off |
| | voice, looks, behaviour timings, how he addresses the owner, which local model is loaded |

Fields the table does not name ask in both directions, because the direction that widens is not obvious: a
brain's tool groups, model, time limit and token prices, the currency rate, the sandbox's extra readable
folders, the system-map folder. (A lower price or a higher rate quietly raises what the budget buys.)

"Denylist entry removed" can only mean one the owner added in `policy.toml`: the built-in list is not editable
from anywhere.

The card shows the setting in plain words, before and after, and what it lets him or that brain do that it
could not before. A refused card leaves the file untouched.

API keys: the panel has a masked field per key name. The key travels once over the local socket (readable by
the owner's user only) to the core, which seals it as `/brain key` does; it is never echoed, logged or sent
back. The panel only ever learns "stored, sealed" or "none".

**While he is busy.** The core reads nothing from the avatar while a request runs (up to 15 minutes in full
mode) and refuses other messages while a card is open. So the panel loads every page's data when it opens and
when he becomes idle, shows that copy while he is busy with a "busy" mark, and holds a change made meanwhile
until he is idle, then sends it (the card, if one is due, appears then). My call; serving both at once is a
larger rebuild kept for later.

Settings messages travel on the main socket only (one avatar, same user checked); the notice socket keeps
refusing everything but notices, voice and session events.

My calls here:
- Files the owner wrote by hand lose their comments when the core rewrites them (the standard TOML reader
  drops comments). The core keeps the hand-written original once as `NAME.toml.by-hand` and writes a file with
  a standard explanatory header. Keeping comments would need a new library.
- Voice settings are written by the core to `voice.toml` and the voice service is told to re-read them (a new
  message on the voice socket; it has none today).
- `/brain add` and `/brain key` ask their questions on a terminal today; they are rebuilt as steps so that the
  panel and the pickers can drive them. The files are written by a small writer of our own (the standard
  library only reads TOML), as `brains.py` already does.
- Looks and behaviour that live in the avatar's own state file (nap, wander and attention timings, quiet, head
  or body, monitor) are changed by the avatar itself; they are not security settings.

### "Don't ask" switches

A new `[dont_ask]` part of `policy.toml`: one switch per tool, accepted only for the tools the owner listed
(`open_app`, `open_path`, `add_reminder`, `cancel_reminder`, `add_note`, `remember`, `forget`; opening a link was
on the list at first and was taken off by the owner after the review, because a link can carry data out); any
other name in it is an error when the file is read, so a hand edit cannot switch off the card for pushing. With
a switch on, the tool's own checks still run (what it refuses, it still refuses), the action is logged with
`asked: false`, and his answer says what he did. A call that the model makes in a turn that read a file or a
page still asks, whatever the switch says: read content must never be able to trigger a change by itself
(principle 6). My call, and the one place where "don't ask" is narrower than it sounds.

### Saved chats and folders

- **Saving is the owner's act**: a Save button on the chat, or `/save [TITLE]`. An unsaved conversation ends as
  it does today (a short note at most). A saved one keeps being saved as it goes on.
- **What is stored**: what the owner said and what he answered, with times, in a local database beside his
  memory (owner-only file). Not stored: tool output (file contents he read), cards, and anything shaped like a
  secret, which is blanked the same way his memory refuses secrets. A chat during which a local-only folder
  was read is marked local-only.
- **A folder** has a name and, optionally, its own instructions (up to 2,000 characters, the owner's words:
  "you are my networking teacher; quiz me after each topic") and its own brain. A new chat started in a folder
  begins with both. The instructions are added after his persona and working rules; they are text for the
  model and change nothing about tools, confirmations, the denylist or what may leave the machine. A folder
  whose brain is not on this machine asks as that brain's profile says, like any switch to it.
- **Each chat has its own context.** A saved chat sees its own history and its folder's instructions, not other
  chats. It writes no conversation note into his general memory and is given none. Facts about the owner
  (the ones confirmed with `remember`) stay shared, on local brains only as today (my call: they are about
  the person, not about a conversation).
- **Resuming**: `/chats` (a picker: folders, then chats) or the CHATS page. The current conversation ends
  first. The model gets the chat's recent part, within the same history limit as today, and a summary of the
  older part, written when the chat outgrows the limit. A chat marked local-only cannot be resumed on a brain
  that is not on this machine.
- **Managing**: rename, move to another folder, delete (asks "sure?", then it is gone for good); folders can
  be created, renamed and deleted (their chats move to "Unsorted").

### Part 3: the panel window

- Opened and closed by `kiri panel` (bound to a key; proposed Super+M, to be checked against the owner's
  existing binds; adding the bind edits `hyprland.lua`, which is asked at that step). Esc closes it; with a
  picker or card open, Esc closes that first.
- An overlay surface, not a normal window (Hyprland would tile one), on the monitor in use. Two sizes, switched
  by a corner button and a key:
  - **small** (about 560 by 360, resizable, size and place remembered): stays open while the owner works. It
    takes the keyboard only when clicked into, as the chat box does today; Esc closes it when it has the
    keyboard. It opens where the chat box opens today, by him, placed so that there is room above it for him
    to sit. It replaces the chat box: a left click on him opens it, and everything the chat box did (notices,
    cards, listening, typing effect) happens in it.
  - **full** (most of the monitor): like a launcher, it holds the keyboard until closed.
- One conversation log in the avatar; both sizes draw from it, so switching size loses nothing.
- **Him.** Full size: he tears out of the desktop and into the studio (left column), where the same sprite
  view draws him with face, tie, moods, loading wheel, microphone and talk gesture. Small size: he teleports
  onto the panel's top edge and sits, with the existing sitting logic. Close: he teleports to the floor of
  that monitor. At full size the behaviour engine does not move him. At the small size he behaves as on any
  floating window today: he sits on it, may wander off after a while and come back for a card or a notice,
  and naps and rest mode show as usual.
- **Readouts under him:** state tag (STANDBY, ON AIR, NO SIGNAL, BE RIGHT BACK), brain and model, GPU memory,
  context used, coding sessions at work elsewhere. The core sends these numbers only while a panel is open
  (the avatar subscribes on open and unsubscribes on close), every two seconds.
- Built when opened, dropped when closed, memory handed back; measured.

### Part 4: the pages (channels)

1. **CHAT**: the conversation, wide; tool lines; cards and pickers inline; code blocks with a copy button; a
   message can hold a media tile (unused until the image and video brains exist).
2. **CHATS**: saved chats by folder: resume, rename, move, delete; a folder's instructions and brain.
3. **MEMORY**: facts (add by hand, forget) and conversation notes (forget), with a filter box. Forgetting asks
   "sure?" in place; it is the owner's own click, so no model is involved.
4. **BRAINS**: one block per brain: kind, model, where it is, how often it asks, modes, folders, local-only,
   budget, key state; which brain is the default for chat, for cloud tasks and for rest; add and remove a brain.
5. **MODELS**: PolyStrata's installed models with size and state, load and unload, the server's state, the
   last model used.
6. **VOICE**: blips or voice, pitch, volume, which voice (with a "say something" test), when he speaks, wake
   word, microphone.
7. **BEHAVIOUR**: how he addresses the owner, nap, wander and attention timings, do not disturb, head or body,
   monitor, rest mode (automatic, on, off).
8. **PRIVACY**: the denylist additions, local-only folders, editable folders, notes file, budgets, currency,
   workspace folder, allowed network domains, the "don't ask" switches. Most of the cards live here.
9. **LOG**: the audit log, newest first, filtered by kind (cloud runs with cost and tokens, confirmations and
   their answers, setting changes); today's spend. Read-only.
10. **ABOUT**: the guide's topics, key binds, the state of his services (core, voice, PolyStrata), where the
   settings files are, version.

## Build order

Each part is usable on its own and is committed separately, with tests and a live check:

1. Interactive commands (improves the small chat box at once).
2. Settings in the core, with the widening table and its tests; the "don't ask" switches.
3. Saved chats and folders in the core (`/save`, `/chats`), usable from the chat box before the panel exists.
4. The panel window: studio, big chat, two sizes, teleports.
5. The pages, one at a time, in the order above.

## Testing

- Core: for every field, valid and invalid values; for every row of the widening table, that it asks, that a
  refusal leaves the file byte-for-byte unchanged, and that tightening does not ask; that settings messages are
  refused from anything but the avatar's own connection; that no key appears in any message or log. Each guard
  is broken on purpose once to see a test catch it.
- "Don't ask": that only the listed tools can be switched, that a switched tool still refuses what it refused,
  that a turn which read content still asks, and that every unasked action is logged as such.
- Saved chats: that nothing is stored unless saved, that tool output and secret-shaped text never reach the
  database, that one chat never sees another's text, that a local-only chat is refused on an off-machine
  brain, and that a folder's instructions cannot switch off a confirmation.
- Avatar: protocol parsing, the picker's walk through a tree, and the layout arithmetic as pure functions;
  the look by screenshots.
- Live: each part tried through the real services; memory and CPU measured closed, open small and open full.

## Left to the builder

Exact message names and field names (recorded in `docs/ipc-protocol.md`), widget structure, sizes and spacing
within layout A, the key for switching sizes, how many recent folders `/cd` offers.
