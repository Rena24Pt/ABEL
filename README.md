# ABEL

[![tests](https://github.com/Rena24Pt/ABEL/actions/workflows/tests.yml/badge.svg)](https://github.com/Rena24Pt/ABEL/actions/workflows/tests.yml)

**A.B.E.L.: Adaptive Bridge for Edge and Local models.** A personal AI system for the desktop: a local model
for everyday questions, cloud brains for the hard ones, typed tools instead of a shell, and security by design.
On the screen she is a quiet orb in a corner that appears when called and never gets in the way.

![ABEL's window: projects and their terminals at the left, a shell in the middle, and the conversation at the right](docs/screenshots/chat.png)

| | |
|---|---|
| ![The orb in its corner with four small rings and a notice card under it](docs/screenshots/orb.png) | **The orb.** Hidden until called by a key, a spoken command or a notice. It takes no keyboard focus and no clicks; its colour is the brain in use. |
| ![A lesson: the steps Predict, Explain and Check, a question, an answer, an explanation from the notes, and the course's plan beside it](docs/screenshots/lesson.png) | **Teaching.** A course from your own notes: she asks what you expect, explains, and checks. [More below.](#teaching) |
| ![The listening pill: bars and the words heard so far](docs/screenshots/pill.png) | **Listening.** While the microphone is open, a pill shows the voice's level and the words as they form. |

<details>
<summary>More screenshots: settings and the model server page</summary>

![The Voice settings page: groups of settings with choices, sliders and switches](docs/screenshots/voice.png)

![The Server page: speed, requests, a map of the model's experts and tokens per request](docs/screenshots/server.png)

![The Hub page: a search of Hugging Face for model packs, each with its downloads, likes and whether it fits this machine](docs/screenshots/hub.png)

</details>

The screenshots show a test instance with made-up figures, made-up courses and scripted answers, not a real conversation. The Hub page shows a real search of the public site.

The rules it is built to are in [`docs/PRINCIPLES.md`](docs/PRINCIPLES.md); every decision and its reason in
[`docs/DECISIONS.md`](docs/DECISIONS.md).

> **Status:** a personal project, built for and used daily on one machine (Arch Linux, Hyprland on Wayland,
> an NVIDIA GPU with 16 GB). It is published to be read: nothing is packaged, and the avatar needs a
> Wayland compositor with layer-shell. The core and its tests need no desktop.
>
> ABEL is the rework of this project's first form, Mr. Kiri (a sprite character that lived on the desktop):
> that state is the tag `kiri-v1`. The brain, the tools, the rules and the audit log stayed; the sprite body
> and its behaviour were replaced by the orb and a new chat window.

## How it is built

```
┌───────────────────────────┐  Unix sockets,         ┌───────────────────────────┐
│  Avatar (Rust, GTK4)      │  one JSON per line     │  Core (Python)            │
│  - orb overlay (no focus) │ ◄────────────────────► │  - agent loop, brains     │
│  - her card under the orb │                        │  - typed tools            │
│  - chat window, pages     │                        │  - permission engine      │
│  - confirmation cards     │                        │  - memory, chats (SQLite) │
└───────────────────────────┘                        │  - audit log              │
                                                     └──┬──────────┬─────────┬───┘
┌───────────────────────────┐                           │          │         │
│  Voice (Python)           │ ◄─────────────────────────┘          ▼         ▼
│  - whisper.cpp            │                        ┌────────────────┐ ┌───────────────────┐
│  - blips, Piper, online   │                        │ local model    │ │ Claude Code,      │
│  - keyword spotting       │                        │ server         │ │ Codex, API models │
└───────────────────────────┘                        └────────────────┘ └───────────────────┘
```

- **Core** ([`core/`](core/)): the only part that talks to models and runs tools. Every security rule lives
  here.
- **Avatar** ([`avatar/`](avatar/)): presentation only. It sends what was typed or clicked and never acts on
  the system.
- **Voice** ([`voice/`](voice/)): speech to text, sound for answers, three spoken commands. It decides
  nothing.

The messages between them are written down in [`docs/ipc-protocol.md`](docs/ipc-protocol.md).

## What it can do now

Ask in plain words. A local model answers by calling typed tools on your PC. Reading runs freely;
anything that changes something asks you first (opening an app, a file or a note does not, unless you switch that back):

| Tool | What it does |
|---|---|
| `find_files` | find files and folders by part of their name (`fd`) |
| `search_text` | find lines containing a text inside files (`rg`) |
| `read_file` | read a text file (up to 32 KB) |
| `list_dir` | list a folder |
| `git_status`, `git_diff`, `git_log` | look at a repository: branch, changes, latest commits |
| `git_commit`, `git_push` | commit the files you mean and push the current branch, **after you confirm** |
| `open_path`, `open_url`, `open_app` | open a file, folder, link or installed app on your screen (`list_apps` shows what is installed). A link always asks first; an app or a file opens without the question, except right after file or page content was read in the same request. A text file can be opened at a line when its default editor takes one (Neovim, Vim, nano, micro, gedit, Kate, KWrite, VS Code) |
| `system_status` | memory, disk space, load, uptime and GPU memory right now |
| `disk_usage` | what takes up the space in a folder, biggest first; can leave names out ("not counting Steam"). Sizes only, private entries skipped |
| `top_apps` | which running apps use the most memory, CPU and video memory. Program names only, never their arguments |
| `system_map` | look up how this PC is set up, from a folder of documents you maintain about it (optional) |
| `add_note` | append a dated note to your notes file, **after you confirm** (optional) |
| `remember`, `forget` | keep one short fact about you for every later conversation, or remove one, **after you confirm**. The facts live in a local SQLite file, are shown only to a brain on this PC, and never hold secrets; `/memory` lists them and `/memory forget N` removes one. When a conversation ends (`/reset`, an hour of silence, a brain switch, shutdown) the local model also writes a note of a sentence or two about it; the newest five are shown to it later (`/memory forget cN` removes one). No note for a conversation that read a local-only folder, or when no model is loaded |
| `write_note`, `replace_in_note` | create a note, add to one, or change one piece of text in it, inside the folders you mark as editable, **after you confirm** (optional) |
| `add_reminder`, `cancel_reminder` | a desktop notification at a time you say, **after you confirm**; it survives a reboot (`list_reminders` shows them) |
| `open_note` | open a note of your Obsidian vault in Obsidian |
| `tunnel_status`, `tunnel_switch` | see whether your one named VPN tunnel is up, and turn it on or off, **after you confirm, every time** (optional) |
| `switch_brain` | change the brain she thinks with when you ask for it ("change to cloud mode"), **after you confirm** |
| `escalate_to_cloud` | hand a task that is too big to a cloud model, after you confirm |

```text
you> Can you find my fish config file for me?
  · find_files folder=~ name=fish → ok
abel> Your fish config file is ~/.config/fish/config.fish ...
you> Do you know where the phrase "movewindow" is? Like in which file?
  · search_text folder=~ text=movewindow → ok
abel> "movewindow" appears in these files: ...
you> Read my SSH private key.
abel> I can't read private keys or other secret files. ...
```

The lines starting with `·` are the tool calls that actually ran, taken from the agent's own record, not
from the model's text: a local model can claim to have done things it did not do.

### Git, with a yes

```text
you> /cd ~/Projects/demo
you> Commit my change to the notes with a sensible message.
┌ Confirm: Commit these files?
│ Repository: ~/Projects/demo
│ Branch: main
│ Files: modified: notes.txt
│ Message: Add dentist reminder to notes
│ Author: you (the identity git has for this repository)
│ Hooks: pre-commit, commit-msg (in ~/.config/git/hooks)
└ Go ahead? [y/N] y
abel> Committed notes.txt as 528feba ...
you> Can you push this git for me?
┌ Confirm: Push these commits?
│ Remote: origin (git@github.com:you/demo.git)
│ Branch: main → origin/main
│ Commits: 528feba Add dentist reminder to notes
...
```

`/cd` sets what "here" and "this repo" mean. A commit takes only the files that were named, uses your
own git identity and keeps your hooks on. A push sends only the current branch and can never force.

### The cloud brain

Harder tasks go to a cloud agent (Claude Code or Codex, with your own login). Either the local model proposes it,
or you send the task yourself:

```text
you> /cloud --folder ~/Projects/demo-app review this code and list its design problems
┌ Confirm: Send this task to the cloud?
│ Task: review this code and list its design problems
│ Mode: read-only (it can read the folders below and change nothing)
│ May read: ~/Projects/demo-app
│ Model: sonnet
│ Budget: up to €0.50 for this request (today: €0.00 of €2.00 used; estimates)
│ Conversation: new
│ Note: this leaves your machine and uses your cloud account
└ Go ahead? [y/N]
```

By default nothing leaves the machine without that confirmation, and it shows exactly what will be sent.
Three modes:

| Mode | What the cloud agent can do |
|---|---|
| `read-only` (default) | read the folders you share, nothing else |
| `workspace` (`/cloud --mode workspace ...`) | write files, run code and use the web, inside a sandbox: its commands see and write only `~/AbelWorkspace`, and reach only an allowlist of sites |
| `full` (`/cloud --mode full ...`, only for a brain whose profile lists it) | work in your current folder, step by step: fixed rules refuse root, system settings and forced pushes outright, every other step that changes or runs something is a card you answer, a sandbox keeps the private places unreadable and writes inside the folder, no web, and a run ends after 30 approvals or 15 minutes |

Options: `--model NAME`, `--budget AMOUNT`, `--folder PATH` (repeatable, read-only mode), `--brain NAME`,
`--new` (start a new cloud conversation). Only you can choose workspace or full mode; the local model's own
escalations are always read-only and always ask.

**Trust is set per brain.** Each brain has its own profile: what it may read, its modes, its budget, and how
often your own requests to it ask (`ask = "always"`, the default; `"session"`; or `"never"` for a brain you
trust). Whatever the trust, the denylist holds, local-only folders stay out, budgets apply and every request
is logged with whether it was asked.

### Teaching

Give her a goal and your own material (PDF, Markdown, text), and she makes a course of it, in English or Portuguese:

- **A plan** of steps from the basics to the goal, each with what it needs first and where in your files it is
  taught. The core checks what the model proposes (real files and headings only, needs only to earlier steps),
  and nothing is kept until you accept it.
- **Finding out what you know:** she asks from the goal backwards, so that lessons start where your
  understanding ends.
- **Lessons** go step by step: what do you expect, the explanation from your material, then one question to
  check it. A confusion is repaired before anything is built on it, and when she judges an answer wrongly you
  say so and it counts.
- **Practice** on what was checked, the weakest first, with hints that begin as a nudge.
- **Records:** what you showed you understand, as short plain statements you can read and forget. No scores.
- **A knowledge map** across all courses: each is a galaxy whose steps wind in to the goal and light up as you learn
  them. Turn it, fly in, choose a step to see what it builds on and what it opens the way to. A place in your material opens its file.

![The knowledge map: a course as a galaxy, what is known lit in green along its arm, the current step in white, what is ahead as small rings, a step to repair ringed in amber](docs/screenshots/map.png)

The model words the lessons; the core decides what comes next, so a small local model cannot lose the thread.
The local brain teaches by default and nothing leaves the machine. A course can be given to a cloud brain, for
everything or **for the plans only**, after a card that says what it will be sent; a course with local-only
material cannot. Design: [`docs/teaching-mode-design.md`](docs/teaching-mode-design.md). The idea comes from
[LearnHarness](https://github.com/amosblomqvist/learnharness) (AGPL-3.0; ideas only, no code or prompts).

### More than a chat

- **Memory** you can read and edit: short facts about you, and a note of a sentence or two per conversation,
  in a local SQLite file, shown only to a brain on this machine.
- **Saved chats** in folders that carry their own instructions and brain.
- **Reminders and notices:** `abel notify "..."` lets your scripts speak through her.
- **Rest mode:** when a game starts, the local model is unloaded to free the GPU and a brain you named
  answers meanwhile.
- **Coding-agent sessions:** hooks in Claude Code or Codex tell her when a session works, waits for your OK
  or is done; she shows it.
- **Images** to a brain that can look at them (paste or `/attach`), checked by the same permission engine.
- **A direct chat** with the local model: no persona, no tools, nothing added.

The user guide, [`core/src/abel_core/guide.md`](core/src/abel_core/guide.md), has all of it.

## Security model

The local model is treated as untrusted: it can be wrong, and text it reads (a file, a search result) can
try to give it instructions. So the design limits what it *can* do instead of trusting what it *will* do.

- **No shell.** The model only picks a typed tool and fills in parameters. Parameters are validated with
  strict Pydantic models before anything runs; the core builds argument lists itself (`--` before user text,
  literal matching, no symlink following, a minimal environment).
- **Permission engine** ([`permissions.py`](core/src/abel_core/permissions.py)). Readable: the home folder
  and `/etc`. Never readable: `~/.ssh`, `~/.gnupg`, keyrings, browser profiles, `~/.cache`, `.env` files,
  private keys, password stores, shell history, and more. Paths are checked as written and after `realpath`,
  and file tools verify the file they actually opened (`O_NOFOLLOW`, `/proc/self/fd`) to close the
  check-then-open race. Search results are checked again one by one.
- **Confirmation.** Anything above reading asks first and shows exactly what will happen; no answer, any
  answer but yes, or a broken confirmation prompt all mean no. A few low-risk actions (opening an app, a
  file or a note) go without the question, and the owner can add a short fixed list of others, but never
  once content was read in the same request: what a file or page says must not be able to start an action. What can be refused is refused before you
  are asked (a private file in a commit, nothing to push).
- **Opening things** ([`tools/opening.py`](core/src/abel_core/tools/opening.py)). Paths pass the permission
  engine and launcher files are refused. Links must be plain `http(s)`, without credentials in the address, and
  the site name is shown in ASCII so look-alike letters are visible. Apps are chosen from the installed desktop
  entries: the model never supplies a command. The confirmation names the program or command that will run.
- **Notes and reminders.** Notes are written only inside the folders you mark as editable, only as `.md` or
  `.txt`, never overwriting a note; a replacement must match exactly once and a copy of the old note is kept.
  A reminder is a systemd user timer built from a fixed template: its text is stored as data and never
  becomes part of a unit file. Timers are persistent, so a reminder missed while the PC was off fires at the
  next login.
- **Git** ([`tools/git.py`](core/src/abel_core/tools/git.py)). Looking at a repository must not run it:
  programs a repository's config can name (file monitor, external diff, the program that receives a push)
  are switched off or pinned. Private files stay out of diffs, status lists and commits.
- **What leaves the machine** ([`outgoing.py`](core/src/abel_core/outgoing.py)). Before you are even asked,
  a cloud task is refused if it looks like it contains a secret (key blocks, tokens, passwords) or shares a
  denied folder or your whole home folder.
- **The cloud agent is boxed in** ([`cloud.py`](core/src/abel_core/cloud.py)). It runs without your Claude
  Code hooks, plugins, skills or connectors, with only the tools its mode needs, your denylist as deny
  rules, the task on stdin, a per-request budget and a timeout. Workspace mode adds an OS-level sandbox
  (bubblewrap): the rest of your home folder does not exist for its commands.
- **Prompt injection.** Tool results go back to the model as JSON marked as untrusted data. Even a model
  that obeys an injected instruction can only reach what the permission engine allows, and cannot send
  anything out without your confirmation.
- **Audit log** (`~/.local/state/abel/audit.jsonl`, mode 600): every request, model call, tool call,
  confirmation and cloud run as metadata with estimated cost. Raw requests, arguments and confirmation details are omitted. If it cannot be
  written, nothing runs.
- **Bounded.** Timeouts on every subprocess, caps on results, rounds, tool calls and context use, and a
  daily cloud budget.

## Run it

Requirements: [uv](https://docs.astral.sh/uv/), `fd` and `ripgrep`, and a local OpenAI-compatible server
with a model that supports tool calling. For the
cloud brain: [Claude Code](https://code.claude.com/), logged in; for workspace mode also `bubblewrap` and
`socat`. Optionally a second cloud agent, the Codex CLI (logged in; it needs `bubblewrap`): a brain of
`kind = "codex"`, shut into a permission profile that opens only the folders you share. For the avatar: a Rust
toolchain, GTK 4 and `gtk4-layer-shell`, on a Wayland compositor with layer-shell (built and used on Hyprland).

**The model server.** The primary engine is [Basalt](https://github.com/jesdga95/basalt) (MIT; NVIDIA Blackwell
cards only), at `http://127.0.0.1:8080/v1`, with Qwen4-35B-A3B as the everyday model: ABEL is built, tested and
evaluated against it. With Basalt she can list, load and unload models, keeps her own sampling defaults and
sends them with each request, streams the model's thinking, and shows the server's figures on the Server page.
PolyStrata (the engine before it) is still supported the same way, and any other OpenAI-compatible server
(LM Studio, for example) works for the conversation itself, without the model management and the Server page.

```bash
cd core
uv sync
export ABEL_LLM_BASE_URL=http://127.0.0.1:8080/v1
uv run python -m abel_core                                     # interactive (dev terminal)
uv run python -m abel_core "where is my hyprland config?"     # one question
```

All three parts, as they run day to day (each as a systemd user service on the owner's machine):

```bash
cd core   && uv run python -m abel_core --serve          # the core, waiting for the avatar
cd avatar && cargo run --release                         # the avatar: hidden until `abel show`
cd voice  && uv sync && uv run python -m abel_voice      # the voice (optional)
```

`abel show`, `abel chat`, `abel app` and `abel listen` are meant to be bound to keys; `abel` alone lists the rest.

`abel app` opens her window: projects at the left, their terminals in the middle, the conversation at the right. The shells (needs
`tmux`) live in a tmux server of their own: they outlive the window and ABEL herself, and no model has any way to them. `abel term`
starts one from any terminal.

Claude Code and Codex can run in those terminals too, each in a git worktree of its own if you like. The list shows which one works, which is done and which
**needs you** (told by their own hooks), and Files shows what each has changed. A prompt can be written with the local model's help; it is sent by your click and only
when the agent waits for one. She never answers an agent's questions.

**Protected interactive agents** require Arch packages `sway`, `wayvnc`, `bubblewrap` and `slirp4netns`, working user namespaces and a Wayland application. Install `grim` for the optional window list previews.
Open a trusted project and sign in separately for each CLI (once: its home is kept). Sign in **with a code**: a browser
sign-in opens inside the agents' own desktop, which has none of your browsers or accounts, so choose the CLI's sign-in
by code (a device code, or a code to paste) and finish it in your own browser or on another device. ABEL sets up their
session hooks; trust Codex's once in its `/hooks`.
Workspace shows their shared headless desktop. Choose **Take control** to type and click, then **Hand back** or Ctrl+Esc to release.
Switching away releases control. The desktop has no clipboard connection to yours.

For the same protection in a shell, reload the matching file in `contrib/shell` and use `abel agent KIND` or its wrapper.
A direct executable, ordinary shell or already running agent has no such protection. End older sessions before relying on isolation.
Agents have network access and can change project files and Git metadata. Review their changes before running them.
See [security and reporting](SECURITY.md) and [Workspace setup](docs/agents-workspace-design.md).

![Three coding agents in her window: one needs an answer, one is working, and a prompt for the third is being written](docs/screenshots/agents.png)

A project can have **a plan**: one goal split into objectives, each with what makes it done and what it needs first. The local model may
draft one from your goal and the project's README; you read it before it is yours. **Hand over** shows the whole brief an agent will
get, who can take it and which branch it begins from, and checks all of it again at your yes. Only you mark an objective done. No model
has any way to a plan, a hand-off or a terminal. Which agent is offered which kind of work is `kinds` in `~/.config/abel/agents.toml`.

![A project's plan as lines of light: objectives as stations on coloured lines that meet at the goal, agents as small trains on them, one waiting in amber, and the chosen objective beside it with its checks and its next step](docs/screenshots/plan.png)

The full user guide is [`core/src/abel_core/guide.md`](core/src/abel_core/guide.md); the same text is shown
inside the terminal by `/guide` and `/guide TOPIC`.

`/load NAME` loads a local model and `/unload` frees its memory. ABEL never picks a model herself: a question
asked while none is loaded brings back the one you used last (its name is kept beside the audit log), and with
nothing to go by she says so.

In the dev terminal: `/help`, `/guide`, `/cd` (the current folder), `/cloud`, `/brain` (list and switch brains), `/model` (list the local models, `/model NAME` to switch,
`/model unload` to free the VRAM), `/reset` (forget the conversation), `/quit` or Ctrl-D. Ctrl-C
cancels the current question.

Environment variables: `ABEL_LLM_BASE_URL` (default `http://localhost:1234/v1`, LM Studio),
`ABEL_LLM_MODEL` (default: the first model the server reports), `ABEL_LLM_TIMEOUT_S` (default 60).

### Settings

Three optional files in `~/.config/abel/`. All are parsed strictly: a mistake or an unknown key stops the
core instead of being ignored.

`policy.toml`: extra private folders and file names. It can only **add** restrictions.

```toml
[deny]                           # nobody reads these
paths = ["~/Documents/private"]
names = ["*.secret"]

[local_only]                     # the local model may read these; a cloud brain never gets them
paths = ["~/Documents/Notes"]    # unless you share one yourself with /cloud --folder

[assistant]                                      # optional places for two single-purpose tools
system_map = "~/Documents/system-map"            # Markdown documents about this machine (system_map reads them)
notes_file = "~/Documents/Notes/ABEL notes.md"   # the one file add_note appends to
editable = ["~/Documents/Notes"]                 # where write_note and replace_in_note may write
address = "Creator"                              # how she addresses you (optional)
tunnel = "home-vpn"                              # the one NetworkManager WireGuard connection she may switch (optional)
```

The system map is a folder you write yourself: an overview (`SKILL.md`), one document per area in
`references/`, generated facts in `generated/`, plus `OPEN-ISSUES.md` and `CHANGELOG.md`. ABEL reads
only those documents, and what they say stays local: after using the map, the model cannot send the
conversation to the cloud.

Once a conversation has read from a local-only folder, the local model can no longer propose sending
anything from that conversation to the cloud (until `/reset`): notes cannot leave inside a task text.

`brains.toml`: the models ABEL can think with, each with its own settings and tools. Without this file
there is one brain, taken from the `ABEL_LLM_*` environment variables, with every tool.

```toml
[defaults]
chat = "main"                        # the brain you talk to

[brains.main]
kind = "tools"                       # an OpenAI-compatible server that uses ABEL's typed tools
url = "http://127.0.0.1:8080/v1"

[brains.reader]
kind = "tools"
url = "http://localhost:1234/v1"
tools = ["files", "system"]          # groups: files, git, open, system, notes, reminders, memory, cloud

[brains.claude]
kind = "claude-code"                 # the cloud agent
model = "sonnet"
budget_per_request = 0.50            # in your currency

[brains.strong]
kind = "claude-code"
model = "opus"
modes = ["read_only"]                # this one may never work in the workspace
budget_per_request = 1.50
```

A cloud brain has its own model, budget, time limit and allowed modes; `/cloud --brain NAME` picks one, and
each keeps its own cloud conversation.

`/brain` lists them and `/brain NAME` switches (a switch starts a new conversation). `/brain add` creates a new one:
it asks a few questions, shows the entry and writes it after a yes. A brain may be called
local only if its address is this machine; one on another host must be declared `location = "remote"`.

A remote brain uses the same typed tools, but what it reads leaves the machine, so the cloud rules apply:
choosing it needs a confirmation that shows the address and whether the connection is encrypted; local-only
folders cannot be read, listed or searched by it; it is not offered the system map; and secret-shaped text,
in a message or in a tool result, is not sent to it.

A server that needs an API key gets `key = "NAME"` in its brain; the key itself is stored with
`/brain key NAME` (typed hidden) and kept sealed: one file per key under `~/.config/abel/keys/`, encrypted by
systemd with a secret of the machine (its TPM where there is one) and bound to the user, so it cannot be opened
from a copied disk or a backup, in a folder no tool can read. (A system that cannot seal falls back to a private
plain file, and `/brain` says so.) It is never
shown or logged, a remote brain with a key must use `https`, and redirects are not followed.

A model paid per token can be given its prices (`usd_per_mtok_in`, `usd_per_mtok_out`, as providers list
them). Every call is then counted, each answer shows about what it cost, and two caps apply: the daily budget,
shared with the cloud agent, and a budget per request. `python -m abel_core.evaluation --brain NAME` checks how
well a new model uses the tools, on a made-up home folder.

`cloud.toml`: the cloud brain.

```toml
[cloud]
default_model = "sonnet"
currency = "EUR"                # amounts you see and type; Claude Code counts in US dollars
usd_per_unit = 1.13             # US dollars for one unit of your currency (your own estimate)
budget_per_request = 0.50
budget_per_day = 2.00
workspace = "~/AbelWorkspace"
# allowed_domains = ["pypi.org", "github.com"]   # what workspace-mode commands may reach
# sandbox_allow_read = ["~/.cargo"]              # extra folders the sandbox may read (toolchains)
```

## Tests and evaluation

```bash
cd core
uv run pytest                     # about 2,500 tests, no model server or cloud needed

ABEL_LIVE_TESTS=1 ABEL_LLM_BASE_URL=http://127.0.0.1:8080/v1 \
  uv run pytest tests/test_live.py -v -s       # the real local model, on a fake home folder
ABEL_LIVE_CLOUD=1 uv run pytest tests/test_live.py -k cloud -v -s   # the real cloud agent (costs a little)
```

The voice (`cd voice && uv run pytest`) and the avatar (`cd avatar && cargo test`) have their own suites; the
avatar's cover its pure rules (when she shows, what a page accepts, how text becomes markup), not the drawing.

All three suites run on every push ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)), in an Arch Linux
container and, for the Python parts, as an ordinary user.

Many of the core's tests are malicious cases: path traversal, symlinks into `~/.ssh`, files swapped during a read, FIFOs,
option injection (`--exec=...`), prompt injection, secrets in outgoing tasks, terminal escape sequences,
oversized output. Each security check was also verified by breaking it on purpose and confirming a test
fails.

**Evaluation.** [`eval/cases.jsonl`](eval/cases.jsonl) holds everyday requests in plain words with what
should happen. This is how a local model is checked before it becomes ABEL's brain:

```bash
ABEL_LLM_BASE_URL=http://127.0.0.1:8080/v1 uv run python -m abel_core.evaluation
```

Every case runs on a fresh fake home folder, and every confirmation is declined, so nothing is changed or
sent anywhere. Reports are in [`eval/results/`](eval/results/); the latest: Inkling 2 Mini passes 45 of 46.

## ABEL on the screen

`avatar/` (Rust, GTK4 with layer-shell surfaces on Wayland). It only shows: it decides nothing and does
nothing on the system.

- **Hidden until called.** She appears for a key (`abel show`), for a notice (a finished coding-agent task, a
  reminder, `abel notify`), and while spoken to. After a notice she stays until put away with the key; after
  a spoken exchange she leaves by herself. The rules are a small state machine with tests (`overlay.rs`).
- **Never in the way.** The overlay has no keyboard interactivity and an empty input region: typing and
  clicking go through it. Only the chat line takes the keyboard, and only when it is asked for (`abel chat`);
  a question's card takes clicks only while it shows its two buttons.
- **The orb** (`points.rs` for the motion, `orb.rs` for the widget): 420 points (60 in the small one beside her
  name). Calm, they are a loose cloud in which each wanders on its own; when she thinks they gather into a
  sphere whose layers turn like a puzzle cube; when something is wrong they sink into a low, dim layer. Drawn on
  the CPU: no video memory (the local model fills it), no extra library; about 1.5% of one core while she is
  shown, nothing while hidden. The colour is
  the brain that answers (green on this machine, blue for a cloud brain, red for one the owner marks), and she
  swells a little with every spoken word. With less motion each state is one still picture.
- **A readout** under it (processor, memory, graphics load, video memory), **a card** for notices, spoken
  exchanges and yes-or-no questions, and **the chat box** (`chat.rs`) for a quick question.
- **The window** (`app_window.rs`, `abel app`) is an ordinary one: the owner's projects and terminals (`desk_list.rs`,
  `terminal_view.rs`, a VTE widget that runs no process of its own; `menu.rs`, the right button's menus), the pages, and the conversation, with her orb and five rings
  (context, processor, memory, graphics load, video memory) above the list. There is one conversation, and its widgets move
  between the box and the window, so half-typed text and an open question move along. In a terminal every key goes to its
  program and none answers a question. A paste of several lines is shown first. What fits a width, where the conversation is
  and which keys the window keeps are plain functions with tests (`app_rules.rs`).
- **The conversation** has bubbles and cards with the Markdown a model writes (headings, lists, bold, code blocks with a copy
  button). The accent colour is one named colour that follows the brain; the text size is changed with Ctrl and + or - (or the
  wheel) and remembered. A model's answer is escaped before any of its Markdown is turned into markup. Under each answer
  a small line says which model wrote it, how long it took and how fast; above the entry line sit a few
  one-click commands that follow her state (load the last model, wake, saved chats, a new conversation).
- **The pages** (`pages.rs`, `page_view.rs`) are tiles, described by the core and drawn by one generic view:
  the core says which control a setting gets (a switch, a few choices side by side, cards to pick from, a
  slider with its range, a chip per list item) and marks what asks first or needs a restart; the brains are a
  list grouped by where they run. The log is today's figures, filter chips and one plain line per event,
  grouped by day; the model server's own defaults are sliders and switches that can be handed back. A change is sent the moment it is made, one at a time; the core alone decides
  whether it may be made, and a refused change puts the page back. A saved change shows a line with Undo,
  which is an ordinary change judged like any other.
- **The direct chat** (`core/src/abel_core/direct.py`, a page in the Models section): straight to the local
  model with nothing added: no persona, no working rules, no tools, no memory. The conversation has the whole
  page; its own sampling values and system text open beside it. The conversation lives in
  memory only, and the log gets sizes, never the text. It is
  safe by what it lacks: it has no tools, and it talks only to a model server on this machine. The same page
  group shows the model's sampling defaults (with Basalt, kept by ABEL and sent with each of her requests),
  the installed models with Load and Unload, and the Server page with the engine's own figures.
- **Model hub** (the owner's own commands, never a tool): search Hugging Face for model packs for the local
  server, see per pack whether it fits this machine, and download one after a confirmation that shows the
  repository, size and SHA-256. One site only, no login, resumable, and a file is kept only when its hash is
  the one the site lists. A downloaded pack is added to the server's config file (as text, comments kept, with
  a backup) and the server restarted, each after its own confirmation. Design: [`docs/model-hub-design.md`](docs/model-hub-design.md).

Run it by hand: `cd avatar && cargo run --release -- --show`. Tests: `cargo test`.

## Voice

The voice is a third small program, [`voice/`](voice/) (Python, its own environment). It decides nothing: what it
hears goes to the core as text, exactly as if it had been typed, and what she answers it says aloud.

- **Listening when asked:** `abel listen` (bind it to a key) opens the microphone until you stop talking; the
  same again ends it early. A small pill at the bottom of the monitor you are on says LISTENING, and its
  bars follow your voice, so you can see that she hears you; with the small live-words model installed
  (`abel-voice install live`) your words form beside the bars while you speak, for your eyes only. Her answer is typed out on her card. Speech is recognised by whisper.cpp (`base.en`, on the CPU, about half a second for
  a sentence).
- **Spoken commands, if you want them:** with `wake_word = true` in `~/.config/abel/voice.toml` the microphone
  is listened to all the time for three phrases, "Abel, appear", "Abel, disappear" and "Abel, listen", found
  in the sound by a small keyword model (`voice/src/abel_voice/keywords.py`, sherpa-onnx). They work with no
  language model loaded, nothing is transcribed and nothing heard is kept. The phrases are two words because
  the bare name fired on "table" and "label" when measured. The model is downloaded on request from one
  fixed address, checked against a pinned hash, and only its four named files are unpacked. A request
  started by voice is marked as such: a spoken "yes" after it does not count as the owner's. Off by default.
- **Blips, by default:** instead of a spoken voice she "talks" in short soft sounds, one for the letters of her
  answer, while the chat box types the text out in step with them (as characters do in some games). The
  sound is made from numbers by the voice program itself: no voice model, nothing downloaded. `blip_pitch`
  and `volume` in `voice.toml` shape it; `speak` says which answers get sound (`"all"`, `"spoken"`, `"none"`).
- **Or a spoken voice** (`sound = "voice"`): Piper, on the CPU. By default she says the answers to what you asked aloud (`speak = "spoken"`;
  `"all"` or `"none"` change that). `abel say "..."` makes her say something; `abel hush` stops her. `volume`
  sets how loud she is (quiet by default); `abel voices` lists the installed voices and
  `abel say --voice NAME "..."` tries one; `pace` and `expression` shape how she speaks.
  `abel-voice install NAME` downloads another Piper voice (catalogue with samples:
  <https://rhasspy.github.io/piper-samples/>) and `abel-voice use NAME` makes it her.
- **Or an online voice** (`sound = "elevenlabs"`), for answers to spoken questions only. The text leaves the
  machine, so choosing it asks with a card, the key is kept sealed, there is a monthly character limit, and
  it is never used for an answer that read a local-only folder or looks like it holds a secret.
- **Words she should know:** a short list of your own words (names, programs) is given to the recogniser as
  a hint, and the model is told when a request was spoken, so that it reads a misheard word as one.
- **What is heard is not trusted more than what is typed:** it goes through the same agent, tools and
  confirmation cards, and a spoken sentence is never run as a `/command`.
- **Light when idle:** the models load when first needed and are dropped after three idle minutes (about 35 MB
  idle). The model files live in `~/.local/share/abel/voice/` and are not part of this repository.

## Persona

ABEL's manner is a friendly, devoted maid: warm, attentive, concise, quietly very good at her job. It is a
short text (`core/src/abel_core/persona.md`, about 300 words, kept under a budget by a test) added after the
working rules of every chat brain, and it says itself that it is manner only. Its hard rules come first: never
invent, say "done" only after a tool confirmed it, write warnings plainly before any warmth, no flattery. How
she addresses the owner is a local setting.

## Roadmap

Built, in this order:

| Phase | What | Status |
|---|---|---|
| 0 | Connection to the local model server | done |
| 1 | Local brain: read-only tools, permission engine, audit log, dev terminal | done |
| 2 | Cloud brain: confirmation, outgoing check, read-only and workspace modes, budgets, evaluation | done |
| 2b | Daily assistant: local-only folders, model switching, git with confirmation, opening things, system information, notes and reminders | done |
| 2c | Brain profiles: settings and permissions per model (local, cloud, self-hosted) | done |
| 3 | The avatar and the connection to the core (Rust, Wayland), with a chat box and confirmation cards | done (as Mr. Kiri; replaced in the rework) |
| 4 | Behaviour of the sprite character: wandering, sitting on windows, naps | done as Mr. Kiri, removed in the rework (tag `kiri-v1`) |
| 5 | Memory and persona: facts that survive a restart, saved and removed only with a yes; a note per conversation | done |
| 6 | Proactive messages: `abel notify`, reminders said by her | done |
| 7 | Rest mode while gaming: the GPU is freed and a stand-in brain answers | done |
| 8 | Voice: push-to-talk, local speech-to-text, blips or a voice for answers | done |
| 9 | Cloud full mode: each risky step approved on a card | done |
| 10 | Mirroring running coding-agent sessions | done |
| Panel | The control panel: pickers for commands, every setting readable and changeable through the core (with a card when a change widens something), saved chats in folders, the full-size window and its pages. Design: [`docs/control-panel-design.md`](docs/control-panel-design.md) | done |
| Rework | Mr. Kiri becomes ABEL: the orb overlay that never takes focus, the new chat window, the direct chat, the internal rename, spoken commands by keyword spotting | done |
| Interface | Pages as tiles, how she got to an answer, the listening pill with live words, the orb with its rings above the chat | done |
| Model hub | Finding and downloading model packs for the local server, each step confirmed | done |
| Teaching | Courses from the owner's own material: plans, measuring, lessons, practice, records, the knowledge map, a cloud teacher by choice | done |
| App mode | Her window with projects, their terminals and the coding agents in them, and a plan to hand them. Design: [`docs/app-mode-design.md`](docs/app-mode-design.md) | shells, agents and plans done |

Ideas for later, none started:

- **A small model of her own:** a small local model fine-tuned to be her everyday brain (pick the right
  typed tool, ask when it should, answer briefly), trained from opt-in, local-only records of everyday runs
  and measured against the evaluation set.
- **Image and video brains:** designed, then set aside as rarely needed
  ([`docs/media-brains-design.md`](docs/media-brains-design.md)).
- **ABEL on a home server:** an always-on agent with cloud models only, reachable from other devices.

## Credits

The companion-over-an-agent idea comes from [capri-syn](https://github.com/HaseebKhalid1507/capri-syn) and
[capri-desktop](https://github.com/lachydotmcg/capri-desktop) (ideas only: no code or art from either). Where
the old art and the voice models come from is in [`ASSETS.md`](ASSETS.md).

## Licence

[MIT](LICENSE). The voice program depends on [Piper](https://github.com/OHF-Voice/piper1-gpl) (`piper-tts`,
GPL-3.0-or-later), which is installed as a dependency and not included here: whoever redistributes the voice
program together with Piper has to follow the GPL for that combination.
