# App mode, project terminals, the plan, and a new avatar: design

Status: approved by me on 2026-12-15. Part 3 (the avatar), the shells and the window
([plan](plans/2026-12-16-app-window.md)) are built, with the right button's menus and the Activity tab (the tool and how it went;
no page shows what it was given, so not which file). Agents in terminals, the composer and Files
([plan](plans/2026-12-16-agents.md)) are built and not yet tried with a real agent; the plan and hand-offs
([plan](plans/2026-12-17-project-plan.md)) are built, drawn as lines of light or as a list, not yet tried by me; "Summarise" is not built. The mockups are kept on my
machine (not in git): the window in three directions, the chosen one refined, and the avatar's storyboard.

## Intent

I work in many terminals for many projects and lose track of where they are. ABEL gets a real
window in which every project has its terminals in one place: ordinary shells and coding agents alike. For
work that is worth planning, a small plan says what is to be done, in what order, and which agent is on it.
This is for all my projects, not only for this one.

## Decisions (2026-12-15)

1. Points replace the mist everywhere: a loose cloud when she is calm, a sphere only while she thinks (part 3). The mist stays until the
   points are approved on the screen at both sizes.
2. The overlay is there at login, the app opens on a key. The overlay hides while the app has the focus, and
   its notices show in the app then. The app takes the place of the full-size chat; the small box stays.
3. One avatar process with two windows.
4. The owner types freely. ABEL may help write a prompt, and sends one only after a yes to its exact text.
   She never answers an agent's permission question.
5. tmux. Sessions survive a restart of ABEL. An agent works in a git worktree unless the owner picks the
   real folder.
6. No model reads a terminal unless the owner asks for it; nothing of it goes to a cloud brain by itself.
7. The local brain drafts the plan, or a cloud brain after a card; the owner approves, edits, and alone marks
   an objective done.
8. At most three agents at once. Shells do not count.
9. The window is direction B, "Projects" (part 2).
10. VTE draws the terminals.
11. Terminals that are open in other windows are listed too, with a click to go to them.
12. A notice about a terminal may have an "Open the app" button on the overlay.

ABEL's model gets **no new tool**: starting, sending and handing over are the owner's buttons, carried out by
the core. New on the machine: `tmux` (installed)
and VTE (the package `vte4` and its Rust binding).

## Part 1: terminals

### Two kinds, two rules

| | Shell | Agent |
|---|---|---|
| What runs | the owner's login shell in the project's folder | the agent's program itself, as an argument list, with **no shell under it** |
| Who types | the owner only. The core has no path by which ABEL's text could reach one | the owner; and a text the owner said yes to |
| State | running a program, at the prompt, ended | from the agent's hooks (below) |
| Limit | 24 in all | 3 in all |

When an agent ends, its terminal is dead, not a shell: nothing typed late can run as a command. tmux accepts
keys for a dead pane without an error (checked), so the core looks at `pane_dead` itself before every send.

A shell can have **a command of its own**, written by the owner when it is made: `ssh pve`, `cargo run -- view`. It runs at the start and again
on "Open again", so a home-lab project keeps its machines one click away, also after a lost connection or a reboot. It is the owner's text, kept and run as they wrote it through their own
shell; no model can write or change it. ABEL knows nothing of the machine at the other end: to her it is a shell like any other.

### A project

A name, a folder, and its terminals. The owner adds one by choosing a folder, or by opening a terminal in a
folder that is none yet. The core keeps projects, terminals and plans in `desk.db` beside the courses: names,
folders, states, the agent's own conversation id; never screen text.

A terminal: `id` (`t7`, never used again), `project`, `plan_id`, `kind`, `agent`, `title`, `folder`, `branch`,
`objective`, `state`, `started`, `ended`. Its tmux session is `abel-t7`.

### Where they run

tmux 3.8a with a socket and a configuration of ABEL's own, as a user service `abel-terminals.service`. It is started by
`systemd-run` with the first terminal, so no unit file is installed. It has to be a service of its own: systemd stops everything `abel-core` started when `abel-core` restarts
(`KillMode=control-group`). The service is never restarted by an update; its environment is the plain one of
the user's session, so no key the core holds reaches a terminal. Measured: 5.5 MB for the server.

- `remain-on-exit on`: a finished program stays readable until the owner closes it.
- No prefix key and no status line: every key goes to the program, and the window does the rest.
- 5,000 lines of history each.
- `ABEL_TERMINAL=t7` is set for what runs in it.

### Lifecycle

| Moment | What happens |
|---|---|
| **Start** | The owner's button. A shell starts at once. An agent shows a card: which agent, which folder (worktree and branch, or the real one), the first prompt if any. The core checks the limit, the folder (permission engine; a local-only folder is refused unless that agent's brain profile opens it), and that no other agent works in the same real folder. |
| **Name** | By default the agent or program and a number; the owner can rename it. |
| **Show** | The avatar opens a stream (below). Hiding the tab ends the stream, never the terminal. |
| **Open in my own terminal** | Opens the owner's terminal program attached to the same session: both show the same thing. So the owner is not tied to ABEL's window. `abel term [FOLDER]` does it from a prompt. |
| **Close** | A finished one closes at once. One that still runs something asks first, and says what. |
| **ABEL restarts** | The core lists the `abel-` sessions and matches them to its table: still there → shown again; gone → `ended`; one it does not know → listed as "found", never sent anything. |
| **Logout or reboot** | tmux ends with the login. The rows stay as `ended`, with "Open again": a shell in the same folder, an agent with its own resume option and the conversation id its hook reported. |

**Worktrees** live under ABEL's state folder, one branch each (`abel/dark-mode` after what the owner says it is for, `abel/o3-find-names` for an objective, else `abel/codex`). ABEL never removes one by
itself. "Remove" is a card and runs `git worktree remove` **without** `--force`: git itself refuses when
there is uncommitted work. The branch stays. A worktree lacks the files git ignores (an `.env`), except `AGENTS.md` and `CLAUDE.md`, which are copied: the
start card names the ignored instruction files that will be missing. **It is not a sandbox**: the agent has the
owner's rights and its own permission prompts.

**Terminals in other windows.** A terminal that already runs elsewhere cannot be moved into tmux. The list has a last group, "In other
windows": each with its name, its program and its workspace, and a click goes there. The core reads Hyprland's window
list when the app is shown or gets the focus, not all the time. The name is the folder of the shell in it when that can be told. It cannot when one
terminal program has several windows in one process (Ghostty does, checked): then it is the window's title. Nothing is read from such a window,
and nothing can be sent to it. Sessions of ABEL's that are only shown in the owner's terminal are left out, so nothing is listed twice.

### How the screen reaches the window

| | Snapshots (`capture-pane`) | Stream (tmux control mode) |
|---|---|---|
| Measured | 1.4 ms each | 0.6 ms from a key to its echo |
| While nothing changes | costs the same | costs nothing |
| Needs in the avatar | a terminal-screen drawer of our own | a terminal widget |
| Feels like | a picture of a terminal | a terminal: selection, scrolling, full-screen programs |
| Danger | jerky typing | a flood: `seq` made 2.7 MB in 3 s |

**Chosen: the stream for a terminal that is on screen, and nothing for the others.** Their rows need only the state,
which the hooks and tmux report. A flood is held back with tmux's `pause-after`: the core drops to a snapshot and goes on from there.

It is drawn by **VTE**, the terminal widget of GNOME's terminals (`vte4`: LGPL, 1.7 MB, packaged by Arch; the
Rust binding 0.10 fits our GTK 0.11). It is used without a process: the core's bytes are fed in, and what the
owner types comes out as bytes for the core. The avatar still starts nothing and touches nothing. Writing a
terminal emulator of our own would be more code than the whole avatar. VTE's links, clipboard-writing and
title sequences are switched off or ignored: a program's output must not act.

**VTE also answers programs' questions** ("where is the cursor?", "which colours?"), and so does tmux (tried on 2026-12-16). VTE's answers come out
like typed keys, so the window drops them; otherwise a program's question would end as text in the owner's shell.

### How typing travels

A stream is a connection of its own to the core's main socket (like `voice_levels`), so a flood cannot hold up a
confirmation card. Keys go up it as bytes; the core passes them to exactly that terminal. It takes keys only for a
terminal that this connection opened, and only while it is open. Nothing spoken can reach it.

**A text from ABEL's side** (a hand-off, or a prompt she helped write) has its own path:

1. **The composer is the card.** The owner writes a rough idea; "Improve it" has the local brain (or a cloud
   brain, with its own card) rewrite it; the owner edits it. The composer shows the whole text, the terminal it goes to
   and that agent's state. Its Send button is the yes. Nothing is sent that was not on screen in full.
2. **The core checks**: the terminal is an agent's and alive; its last reported state is `done` (it waits for
   its next prompt), not `working` or `waiting`; the owner has not left a half-typed line in it; the text is at most 8,000
   characters and does not begin with `!`, `/`, `#` or `-` (in these programs the first three are commands, and `!` is a shell command).
3. **It is cleaned**: every control character but the line break goes. An Escape in a pasted text ends the paste early, and tmux
   passes it on (checked).
4. **It is pasted as one block, and Enter follows only after the state was looked at again.** If the state
   changed in between, Enter is not sent and the owner is told that the text stands there unsent.
5. If no `working` is reported within 10 s, the window says that the agent may not have taken it.

The first prompt of a new agent needs none of this: it is given as an argument when the program starts.

**What is left as a risk.** Between the last look and Enter there are some milliseconds in which an agent could open
a question. An agent waiting for its next prompt does not do that by itself, but one with work in the
background might.

### Keys the window keeps for itself

Every other key goes to the program, so these few must be ones that terminal programs do not use: to leave the terminal for the chat and
back, to go to the next terminal that needs the owner, to switch terminals by name (the palette, Ctrl+K elsewhere in the window),
to split, to fold the chat, to go back to the overlay. They are Super or Ctrl+Shift chords, shown in the tooltips, and
listed in part 2. The pane that takes the typing has a border and a full cursor; no other has.

### State, from the hooks

`abel session EVENT` stays as it is and adds one field, `terminal`, from `ABEL_TERMINAL`: that ties a report to its
terminal. A session without it is one the owner started elsewhere; it is mirrored as today.

| Hook | Terminal shows | Objective shows |
|---|---|---|
| (started, nothing reported yet) | starting | in progress |
| `working` | working | in progress |
| `waiting` | **needs you** (also a notice) | in progress, needs you |
| `done` | your turn | in progress, **ready for your check** |
| `error` | failed | in progress, failed |
| `gone`, or the pane is dead | ended | in progress, nobody on it |

Claude Code and Codex have these hooks here already. Antigravity (since 2026-12-19) reports working, done and error, from hooks of its
own kind (`PreInvocation`, `Stop`) in its private home; it has none for a question, so while it asks for an OK it still reads "working".

### What ABEL reads

**States, not screens.** With a question from the owner the core gives the local brain one line a terminal: project, name, agent, state,
since when, objective. That is what lets her answer "what is everyone doing?" without a tool. Names and folders go to a cloud
brain only under the rules of its profile.

**Of the screens nothing**, by default. Two buttons on an agent's terminal: **Summarise** (the visible screen) and, on a selection, **Ask about this**.
The text goes to the local brain as untrusted text: a request without tools, which cannot start anything, and
whose answer is shown beside the terminal and not kept in a chat. "Send to a cloud brain" exists for a selection only, with the usual card, the
check for secrets, and the local-only rule of the folder.

### What is logged

`terminal_start`, `terminal_end`, `terminal_typed` (which one, how many bytes, once a minute at most),
`terminal_sent` (which one, length, whether a brain helped and which), `terminal_read` (length, which brain), `handoff`, `plan_change`.
Never the screen, the keys or the text.

### What this does not protect against

An agent runs as the owner, like any program they start. ABEL's sockets and tmux's are then within its reach: it could type into
another terminal, or answer a card. So the sockets move into a folder of their own, and an agent is started with that folder
hidden (bubblewrap; checked: it stays hidden when the core restarts, and a sandbox of the agent's own
still works inside). **This stops accidents, not intent:** a program can step around it through the
user's systemd (checked). What an agent may do is decided by its own permission prompts, which is why ABEL never answers them.

## Part 1b: the plan (OPPLAN-lite)

A project owns many [named plans](features.md#named-plans). They share the folder, repository configuration,
agent catalogue and limits. Each has a stable SQLite ID, a name unique in the project, a goal, instructions,
a revision, a status stamp and creation and modification times. A partial unique index allows one selected
plan per project. Selection survives restart independently of active, paused, completed or archived state.

An objective is addressed by **project ID, plan ID and objective key**. Future external links, including
those in the lab design, need all three. Plan IDs are never reused in the desk. A composite foreign key
checks project ownership. SQLite triggers mirror the parent and JSON dependencies into local links whose
foreign keys are checked at commit, allowing forward references. Status changes keep a per-plan history
in `progress`. Drafts remain temporary and keyed by plan ID. Only one local draft runs at a time.

Handoffs capture the plan before preparing a worktree. A late tie or release uses that same ID and claim
even when the selection has changed. A new branch includes the plan ID before the objective key in its
slug and uses the existing collision counter. Existing branch names and worktree paths stay unchanged.
A terminal keeps its binding even if an objective is reopened or its plan is deleted. This prevents a
resumed conversation from receiving another plan’s brief.

### Desk database upgrade and recovery

The core upgrades `desk.db` on first access, which may be the Git inventory at startup.
The database lives in `${XDG_STATE_HOME:-$HOME/.local/state}/abel`. Before deploying, allow
space there for a full copy per step plus SQLite's transaction files. Install the matching
core and CLI together and restart the core. Step 0 keeps protocol 28, the current
`agents.toml`, avatar and voice. When upgrading from before Git isolation, follow the
[Git upgrade and review procedure](workflow/git-security.md#upgrading) as well.

| Starting file | Result | Private recovery copies beside the database |
|---|---|---|
| Missing or empty | Build version 2 in one transaction | None |
| Supported unversioned desk | Convert to named plans, then upgrade to 2 | `desk.db.before-plans-*.bak` (original) and `desk.db.before-v2-*.bak` (version 1) |
| Version 1 | Upgrade in place to 2 | `desk.db.before-v2-*.bak` (version 1) |
| Version 2 | Open normally | None |
| Newer version | “This desk needs a newer ABEL.” | None |

Each step takes the SQLite writer lock with `BEGIN IMMEDIATE` and reads `user_version`
under that lock. A second connection copies the committed database with SQLite's backup
API, including committed pages in the write-ahead log. Before any change, the core checks
the copy's version, page count and `integrity_check`, publishes it under a new private
`.bak` name and syncs the directory. An interrupted attempt can leave a `.partial` file.
Only use a verified `.bak` for recovery. Keep these files private like the desk itself.

The first step adds missing legacy columns and a selected **Main** per project.
It keeps objective order, claims, revision markers and the next objective number.
Creation and modification times begin at migration. Progress starts with the recorded
states because the old desk had no transition history.

The [version 2 additions](workflow/00-design.md#storage) give each plan a persistent
UUID alongside its numeric id. Every new plan, including a duplicate, gets its own UUID.
The new objective and terminal fields start empty. Hand-offs use the same arguments as
before. The six new tables start empty. No plan, dependency, progress record, terminal,
session or worktree needs to be reconnected. Git metadata and review receipts stay separate.

**After a failure.** The schema change, data changes, foreign key check and new version
commit together. If a backup or step fails, the requested desk operation stops. Preserve
the database, its sidecars and any backups. Check free space, permissions and filesystem
support for hard links and directory sync. Retry after fixing the cause. The core resumes
from the last committed version and creates a new backup for each retried step. If the
file is newer, use a matching core. Never lower `user_version` by hand.

**To restore an earlier desk**

1. Finish running agents and stop all desk writers, including the core and CLI. Stop
   the avatar and voice for rollback. Preserve the current `desk.db` and any `-wal`,
   `-shm` and `-journal` sidecars together in a fresh private directory. Keep the
   worktrees, repositories, `agent-git` and `git-review` state safe too.
2. Choose a backup for the desired point in time and version using the table above.
   Inspect a private copy with SQLite. Require `PRAGMA integrity_check` to return
   only `ok`, `PRAGMA foreign_key_check` to return no rows and `PRAGMA user_version`
   to match the intended version. Keep the original backup intact.
3. With the old sidecars out of the way, copy the verified backup to `desk.db` with
   mode 0600. Install a matching build before restarting. A core that supports version
   2 will upgrade a restored version 1 file again and generate fresh UUIDs. An older
   core refuses version 2.
4. Check the selected plans, progress, terminals and worktree associations before
   resuming work. Rollback loses desk changes since the snapshot. It cannot rewind
   files, commits or running processes. Resolve discrepancies using the
   [Git recovery instructions](workflow/git-security.md) before resuming agents.

### Objective fields

**An objective**

| Field | Meaning |
|---|---|
| `id` | `O3`, never used again |
| `parent` | an objective it is part of, or none |
| `title`, `goal` | a short name; what is to be achieved |
| `done_when` | one to six checks by which the owner will judge it |
| `needs` | objectives that must be done first |
| `kind` | `build`, `fix`, `review`, `research`, `write` |
| `agent` | a named agent, or any |
| `status` | `pending`, `in-progress`, `done`, `blocked`, `cancelled` |
| `note` | why it is blocked or cancelled |
| `terminal`, `handed` | who is on it, and the revision it was handed over at |

**Status.** Only the owner, or a hand-off they said yes to, changes one:

| From | To |
|---|---|
| `pending` | `in-progress` (a hand-off, or "I do this myself"), `blocked`, `cancelled` |
| `in-progress` | `done`, `blocked`, `cancelled`, `pending` (taken back) |
| `blocked` | `pending`, `cancelled` |
| `done`, `cancelled` | `pending` (opened again) |

An objective with parts has no status of its own: it is done when all its parts are done or cancelled, with at least one done.

**Revision.** Every accepted change of content (title, goal, checks, needs, agent, an objective added or removed) raises it by one;
a status does not. An edit says which revision it was made on, and an older one is refused, not merged. Editing an
objective somebody is on is allowed: it then shows "changed since it was handed over", with "Tell the agent" (the composer).

**Who writes it.** The drafting works like a course's plan: the brain returns a structured proposal, the core checks it (ids exist,
no circles, at most 40 objectives, two levels), and the owner accepts or discards it. Agents never change
the plan; what one writes on its screen about being finished is not read.

### The hand-off

The button on an objective opens the card: the objective, the agent, the folder and branch, and the whole brief as it will be sent (goal, checks, what
was done before it, editable). On yes the core checks, in this order and in one transaction, and the first
failure is what the owner reads:

1. The plan's revision is the one the card was made from.
2. The objective is a leaf.
3. It is `pending`.
4. Everything in `needs` is `done`. (Cancelled is not done: the owner takes it out of `needs` first.)
5. The agent is the right one: the objective names it or names none; the owner's table (`agents.toml`) lists this `kind` for it; its
   program is installed; the project's folder is open to it.
6. There is room: fewer than three agents, and nobody else in the same real folder.
7. For a running agent: the checks of the composer.

Then the objective is `in-progress` and tied to the terminal. If the program does not start, both are undone.

`agents.toml` has one entry an agent: its command, the option for a first prompt, the option to resume, the kinds it may take. Commands
are argument lists, read from the owner's file, never from a model.

## New protocol messages (version 18)

The messages of the desk and its shells are built (2026-12-16); `ipc-protocol.md` has them as they are. They go over a connection of
their own, because the conversation's is not read while a question is answered.

**Avatar to core, main socket**

| Message | Carries | Answer |
|---|---|---|
| `desk_get` | | `desk` |
| `desk_watch` | `on` | `desk` and `activity` as they change |
| `project_new`, `project_forget` | `folder`; `project` (its terminals must have ended; no file is touched) | `desk` |
| `terminal_new` | `project`, `kind`, `agent`, `place` (`worktree`, `folder`), `prompt`, `command` (a shell's own) | a card for an agent, then `desk` |
| `terminal_close`, `terminal_rename`, `terminal_again`, `terminal_outside` | `terminal` (and `title`) | `desk` |
| `desk_files` | `terminal` | `desk_files`: what git says changed in an agent's worktree |
| `window_go` | `window`, one from the last `desk` | |
| `compose_improve` | `terminal` or `objective`, `text`, `brain` | `compose_text` |
| `compose_send` | `terminal`, `text` | `compose_sent` |
| `terminal_read` | `terminal`, `what` (`screen`, `selection`), `text`, `question`, `brain` | `terminal_answer` |
| `plan_get` | `project` | selected `oplan` and summaries |
| `plan_manage`, plan edits, drafts and objective operations | project, plan ID, revision, stamp and action fields | `oplan` |
| `handoff_card`, `handoff_start` | same scope, objective key and action fields | `handoff` or `handed` |

See the [wire format](ipc-protocol.md) for all required fields.

**Core to avatar**

| Message | Carries |
|---|---|
| `desk` | the projects, each with its terminals and their states; the terminals in other windows |
| `terminal_state` | one terminal's new state, so that the whole desk is not sent again |
| `activity` | one thing ABEL did: the tool, its words, the files read or changed |
| `compose_text`, `compose_sent` | the improved text; whether it was sent, and if not, why |
| `terminal_answer` | what the brain made of a screen, whole |
| `oplan` | the plan, its revision, who is on what, a proposal if there is one |
| `handoff` | the card: the brief, and which checks pass |

**The stream**, a connection of its own whose first line is `{"type": "terminal_stream", "terminal": "t7",
"columns": 120, "rows": 34}`. Then down: `{"out": BASE64}`, `{"gap": true}` (a flood was skipped; a fresh screen follows),
`{"end": CODE}`; up: `{"in": BASE64}`, `{"size": [COLUMNS, ROWS]}`.

**Notice socket:** `session` gains `terminal`; `overlay` gains the action `app` (`abel app`, the key that opens and leaves the app).

**The overlay** takes one more click than today: "Open the app", on a notice about a terminal and only while that notice shows. It opens
the window at that terminal and sends nothing to it. Everything else of the overlay still lets clicks through.

## Part 2: the window

### What was chosen, and against what

Three directions were drawn and reviewed by two independent reviewers (one for the design, one measuring contrast, clipping and target sizes).

| | Idea | Why not, or why |
|---|---|---|
| A. Desk | chat and workspace side by side, she above the chat | closest to the reference, but the terminals get a narrow column and their list is gone on the other tabs |
| **B. Projects** | every project and its terminals at the left, the terminal in the middle, the chat at the right | it answers the owner's question, "where is it, and which one needs me?", at all times |
| C. Orbit | she in the middle of one project's plan | the strongest picture, but one project at a time, and nothing without a plan |

B took two things from the others: her large figure where there is nothing else to show (A), and the count of waiting terminals on each project (C).

### The parts

- **The list (left, 248 px).** She with her state in words; under her what she has to say ("Codex in packet-lab needs your OK": Show it, Later); then the projects.
  A project folds, and shows how many of its terminals need the owner even when folded. A row has a name, what runs, and for an agent its state in a word and a shape,
  never in colour alone. At the bottom: a new project, and **Pages** (Teach, Library, Models, Settings, Log), which open in the middle as they are today.
  Since 2026-12-19 the list can be grouped: see [The list, grouped](#the-list-grouped).
- **The workspace (middle).** Four tabs: **Terminals**, **Plan**, **Activity** (what ABEL did: the tool, what it read or changed), **Files** (read by ABEL, changed by an agent, with the
  line counts git gives). The list stays on every tab.
- **The chat (right, 340 px).** The same conversation as the small box. It folds away. The steps of an answer stay folded under it.
- **The terminal's head:** name, agent, branch, the objective it is on, state, "Ask about this", "Open in my own terminal", and a menu (rename, close).
- **Under an agent's terminal** one quiet row, "Write a prompt with ABEL", which opens the composer. For an agent that asks for permission the row says instead that the answer is given in the terminal.
- **The plan** is the knowledge map's drawing, with the objective's number and who is on it; a list view beside it for long plans and for the keyboard. Under it the chosen objective, with its one next
  button: Hand over, Show terminal, Mark done, Open again.

**A notice never moves the terminal.** A strip above it would change its size, and with it redraw every program in it, so notices stand in the list.

### The list, grouped

The button over the list says how it is grouped. The choice, what is folded and the list's width (240 to 460 px, by its edge) are remembered.

| Grouping | Under a project |
|---|---|
| Projects | its terminals, as before |
| Worktrees (at first) | each checkout, then the terminals in it |
| Plans | each plan, then its checkouts, then the terminals; what is in no plan comes last |

- **Groups are only pictures.** Nothing is moved on the disk, and folding one or changing the grouping sends nothing to the core.
- **No step without a use.** With one checkout, or one plan and nothing beside it, the terminals stand one step higher.
- **A checkout is its folder**, not its branch. Its line has the objective's number and title, else the branch (without `abel/`), else "detached at" and the
  commit. The project's own is "Project folder", with whatever branch is out. The tooltip has the whole branch and path.
- **Nothing jumps.** Rows keep the order in which they were made, whatever their state. What has ended goes to one folded line, "3 ended", or is hidden.
- **What needs the owner shows through.** A folded group has the counts of what is in it, in a shape and a number. "1 needs you" over the list opens the one that has asked longest, and its groups with it.
- **Finding:** the magnifier, or `/` in the list. Enter opens the first match. Arrows go through the rows and fold them.
- The sizes of the changes (±3) stand on a checkout only after the Files tab has asked for them: the list never starts git.

A second agent may start in a worktree whose agent has ended, never beside one that works there. The card names the branch that is out
there now; if that changes before the start, nothing starts and the card has to be looked at again. A worktree stays in the list, with all
that can be done with it, as long as any terminal is in it, also when the agent it was made for was closed. Closing the last one asks first.

### States

| Where | Says |
|---|---|
| No project yet | her large figure, "Where are you working?", **Choose a folder** |
| A project without terminals | its row with "+", and the same choice of kinds in the middle |
| No plan | what a plan is for, **Start a plan** |
| No activity, no files | one sentence on what will be listed there |
| A terminal that ended | its last screen, what "Open again" will run, Close |
| Three agents run | the kinds of agent stay listed, with "End one to start another" |
| The core is away | the list as it was, dimmed, and that the terminals themselves go on |

### Sizes

| Width | What is shown |
|---|---|
| under 760 px | one thing at a time: a chooser in place of the list (with "1 needs you" on it), tabs without icons, the chat as a page, the plan as a list |
| 760 to 1180 px | list and workspace; the chat folded until asked for |
| over 1180 px | all three |
| split | two terminals, only on request and with a chosen second one. Each keeps at least 80 columns; on a window under 1500 px the chat folds for it |

Full screen is the same layout with more room. Widths are watched in code: plain GTK CSS has no rule for them.

### App and overlay

- `Super+A` opens the window (`abel app`). The same key inside it, its "Back to overlay", or closing the window brings the overlay back. Closing ends nothing.
- While the window has the focus the overlay and its card are hidden. When it is open without the focus, notices use the overlay.
- It is an ordinary window to Hyprland: tiled, moved, put on a workspace like any other. It remembers its size, the folded projects and the last terminal.
- The small box keeps `Super+Shift+M`. Today's full-size layer window goes. Escape no longer closes anything here: it belongs to the program in the terminal.

### Keys

| Keys | Does |
|---|---|
| `Ctrl+Shift+K` | go to a terminal, a project or a page by typing a part of its name; those that need the owner come first |
| `Ctrl+Shift+J` | the next terminal that needs the owner |
| `Ctrl+Shift+Space` | from the terminal to the chat line and back |
| `Ctrl+Shift+D` | split, and one terminal again |
| `Ctrl+Shift+B` | fold the chat, and show it |
| `Ctrl+Shift+C`, `Ctrl+Shift+V` | copy and paste in a terminal, as in other terminal programs. A paste of several lines into a shell shows its text first. A picture goes to an agent as a file; there `Ctrl+V` does it too |
| `Tab`, arrows | everything outside a terminal, the plan's points included |

### The card for a hand-off

It stands over the window and shows: the objective and the agent; a new worktree or the real folder; the branch and **what it starts from** (the branch of the objective it builds on, when that is not merged yet);
which instruction files will be missing there; who sees the text (the agent's maker); the whole brief, never cut; the checks that passed. Buttons: Edit the brief, Not now, Hand over. No key is set to yes.

### Look

The Crown look stays: near-black ground, one accent in the colour of the brain, Inter, the code face for terminals only. Amber means "you are needed" and nothing else. All text has a contrast of at least 4.5 to 1, and every target is at least 28 px high.

**Not buildable here, so not used:** blur behind a surface, masks, clipped shapes, text in a gradient. Two limits to know: a terminal's colours are set through VTE, not through CSS; and joined glyphs (`->`
drawn as an arrow), which the mockup's browser shows, are not promised.

## Part 3: the avatar

**A cloud that becomes a sphere to think.** Calm, she has no shape: points that wander, a mix of flat and deep (my choice, over a
sphere at all times). Thinking gathers the same points into a sphere, so that the form itself says she is at work.

Drawn on the CPU: for each picture the points are moved, sorted by depth and written into a picture that cairo puts on the screen. No GL, no video, no new library.

| State | What she does | Time | Pictures a second | Still version |
|---|---|---|---|---|
| Appear | the points light up one after another and drift in to the cloud | 900 ms, delays up to 350 ms, easing out | 30 | the cloud at once |
| Calm | a loose cloud; every point wanders on a path of its own, some near, some far | paths of about 12 to 22 s, never in step | 30 | the cloud, standing |
| Thinking | the points gather into the sphere; then quarter turns of one of three layers, like a cube, the other layers standing a little apart so that the cut is seen | 500 ms to gather; 350 ms a turn, 90 ms between, 2 to 4 in a row and never the same axis twice, then 800 ms of rest | 30 | the sphere, one layer stopped part of the way, lighter |
| Settle | the turn under way ends, then the sphere comes loose and is the cloud again | up to 350 ms, then 900 ms | 30 | the cloud, standing |
| Listening | the cloud ripples outwards with the loudness of the voice | follows the level | 30 | a fixed ripple |
| Speaking | a pulse for each word: 7% larger and lighter, at once up, easing down | 280 ms | 30 | a little larger and lighter |
| Trouble | the cloud sinks to a low layer and dims, and stays so | 500 ms | 30, then 0 | the low, dim layer |
| Leave | the dots drift apart and fade | 350 ms | 30 | gone at once |
| Hidden | nothing | | 0 | |

- **Depth** comes from three things: dots at the back are smaller (0.6 to 1.95 of the base size) and fainter (14% to 100%), those nearest to the eye are drawn in a lighter tint, and the front is 10% larger than the middle.
- **From any state to another** she goes through one number, from cloud (0) to sphere (1). A short thought gathers and loosens without a turn; no turn starts before the sphere is whole.
- **A turn keeps the sphere whole:** a layer turned by a quarter covers the same band, so nothing has to be put back afterwards.
- **On the overlay a soft dark shade** lies behind her, so that the pale points stay in sight over a white window. In the window there is none.
- **Still** holds for "less motion" in her settings and for GTK's own switch for animations. Every state then has a picture of its own, drawn once. Her state always stands beside her in words too.
- **Colour** is the brain's, as today: green, blue, red; a change fades over 400 ms.

| Size | Where | Dots | Cost of one picture | Moving (30) | Calm (10) |
|---|---|---|---|---|---|
| 200 px | nothing open, the overlay at its largest | 420 | 0.76 ms | 2.3% of one core | 0.8% |
| 150 px | the overlay | 280 | 0.46 ms | 1.4% | 0.5% |
| 72 px | above the list | 130 | 0.16 ms | 0.5% | 0.2% |
| 36 px | a small window | 60 | 0.06 ms | 0.2% | 0.1% |

Calm was designed with 10 pictures a second and has 30 as built, at my word. These are the figures of the design, with every dot filled by cairo. As built the dots are written by hand, at a tenth of that; what the whole
program costs is in `DECISIONS.md`. Measured with cairo alone on my machine; what GTK adds to put the picture on the screen is not in it and has to be measured when it is built. For comparison: the mist costs about 2% all the time she is shown.

## To be checked before building

These need a real agent, which an AI agent working on this does not start (2026-12-15): that each one takes a first prompt as an argument in a
folder it has not seen (it may ask first whether the folder is trusted); that a pasted block and Enter are taken as one prompt; what
each needs in memory. Antigravity was tried on 2026-12-19 (1.5.31, in the real sandbox, a throwaway repository): all of it holds, but before
1.5.32 a first prompt in a folder it does not trust yet runs in a conversation without the project, so ABEL asks for a newer one.

Also to be measured or tried when it is built: VTE fed by the core instead of a process, with full-screen programs, selection and scrolling; her whole cost on the screen; whether the cloud still reads as her at 36 px;
and the reserved keys against the programs I use.

## Asked for after this (2026-12-17)

- **A new look for the knowledge map and for a project's plan.** Chosen from three mockups: a galaxy for the map, lines of light for the plan
  ([plan](plans/2026-12-17-two-maps.md)). So the plan is no longer drawn by the knowledge map's drawing, as part 1b and part 2 above still say.
  Both are built. The plan's lines: one line from each first objective to the goal, an objective on the line it continues, a
  train where an agent is (it waits in amber when it needs the owner); a switch "Map | List" that is remembered, only the
  list under 760 px, and the chosen objective in the list's own place beside the picture, so every button is there once.
  A proposal is still read as a list.
- **A workspace for what agents open.** An agent that tries a program or takes a picture of a window opens it on the workspace
  I am looking at, and gets in my way. Such windows are to open somewhere else, without taking the focus, where I can look
  when I want to. To be designed after the plan and the hand-offs: how a window is known to come from an agent, and where it goes.
