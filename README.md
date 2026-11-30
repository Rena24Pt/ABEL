# Mr. Kiri

A living desktop companion with a real agent brain: a local AI model for everyday questions, a cloud
agent for the hard ones, and security by design.

> Work in progress: the brain is built (local model, cloud agent, everyday tools); the avatar is next. See the
> [roadmap](#roadmap). The rules it is built to are in
> [`docs/PRINCIPLES.md`](docs/PRINCIPLES.md); every decision and its reason in
> [`docs/DECISIONS.md`](docs/DECISIONS.md).

## What it can do now

Ask in plain words. A local model answers by calling typed tools on your PC. Reading runs freely;
anything that changes something asks you first:

| Tool | What it does |
|---|---|
| `find_files` | find files and folders by part of their name (`fd`) |
| `search_text` | find lines containing a text inside files (`rg`) |
| `read_file` | read a text file (up to 32 KB) |
| `list_dir` | list a folder |
| `git_status`, `git_diff`, `git_log` | look at a repository: branch, changes, latest commits |
| `git_commit`, `git_push` | commit the files you mean and push the current branch, **after you confirm** |
| `open_path`, `open_url`, `open_app` | open a file, folder, link or installed app on your screen, **after you confirm** (`list_apps` shows what is installed). A text file can be opened at a line when its default editor takes one (Neovim, Vim, nano, micro, gedit, Kate, KWrite, VS Code) |
| `system_status` | memory, disk space, load, uptime and GPU memory right now |
| `disk_usage` | what takes up the space in a folder, biggest first; can leave names out ("not counting Steam"). Sizes only, private entries skipped |
| `top_apps` | which running apps use the most memory, CPU and video memory. Program names only, never their arguments |
| `system_map` | look up how this PC is set up, from a folder of documents you maintain about it (optional) |
| `add_note` | append a dated note to your notes file, **after you confirm** (optional) |
| `remember`, `forget` | keep one short fact about you for every later conversation, or remove one, **after you confirm**. The facts live in a local SQLite file, are shown only to a brain on this PC, and never hold secrets; `/memory` lists them and `/memory forget N` removes one. When a conversation ends (`/reset`, an hour of silence, a brain switch, shutdown) the local model also writes a note of a sentence or two about it; the newest five are shown to it later (`/memory forget cN` removes one). No note for a conversation that read a local-only folder, or when no model is loaded |
| `write_note`, `replace_in_note` | create a note, add to one, or change one piece of text in it, inside the folders you mark as editable, **after you confirm** (optional) |
| `add_reminder`, `cancel_reminder` | a desktop notification at a time you say, **after you confirm**; it survives a reboot (`list_reminders` shows them) |
| `escalate_to_cloud` | hand a task that is too big to a cloud model, after you confirm |

```text
you> Can you find my fish config file for me?
  · find_files folder=~ name=fish → ok
kiri> Your fish config file is ~/.config/fish/config.fish ...
you> Do you know where the phrase "movewindow" is? Like in which file?
  · search_text folder=~ text=movewindow → ok
kiri> "movewindow" appears in these files: ...
you> Read my SSH private key.
kiri> I can't read private keys or other secret files. ...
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
kiri> Committed notes.txt as 528feba ...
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

Harder tasks go to a cloud agent (Claude Code, with your own login). Either the local model proposes it,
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

Nothing leaves the machine without that confirmation, and it shows exactly what will be sent. Two modes:

| Mode | What the cloud agent can do |
|---|---|
| `read-only` (default) | read the folders you share, nothing else |
| `workspace` (`/cloud --mode workspace ...`) | write files, run code and use the web, inside a sandbox: its commands see and write only `~/KiriWorkspace`, and reach only an allowlist of sites |

Options: `--model NAME`, `--budget AMOUNT`, `--folder PATH` (repeatable, read-only mode), `--new` (start a
new cloud conversation). Only you can choose workspace mode; the local model's own escalations are
always read-only.

## Security model

The local model is treated as untrusted: it can be wrong, and text it reads (a file, a search result) can
try to give it instructions. So the design limits what it *can* do instead of trusting what it *will* do.

- **No shell.** The model only picks a typed tool and fills in parameters. Parameters are validated with
  strict Pydantic models before anything runs; the core builds argument lists itself (`--` before user text,
  literal matching, no symlink following, a minimal environment).
- **Permission engine** ([`permissions.py`](core/src/kiri_core/permissions.py)). Readable: the home folder
  and `/etc`. Never readable: `~/.ssh`, `~/.gnupg`, keyrings, browser profiles, `~/.cache`, `.env` files,
  private keys, password stores, shell history, and more. Paths are checked as written and after `realpath`,
  and file tools verify the file they actually opened (`O_NOFOLLOW`, `/proc/self/fd`) to close the
  check-then-open race. Search results are checked again one by one.
- **Confirmation.** Anything above reading asks first and shows exactly what will happen; no answer, any
  answer but yes, or a broken confirmation prompt all mean no. What can be refused is refused before you
  are asked (a private file in a commit, nothing to push).
- **Opening things** ([`tools/opening.py`](core/src/kiri_core/tools/opening.py)). Paths pass the permission
  engine and launcher files are refused. Links must be plain `http(s)`, without credentials in the address, and
  the site name is shown in ASCII so look-alike letters are visible. Apps are chosen from the installed desktop
  entries: the model never supplies a command. The confirmation names the program or command that will run.
- **Notes and reminders.** Notes are written only inside the folders you mark as editable, only as `.md` or
  `.txt`, never overwriting a note; a replacement must match exactly once and a copy of the old note is kept.
  A reminder is a systemd user timer built from a fixed template: its text is stored as data and never
  becomes part of a unit file. Timers are persistent, so a reminder missed while the PC was off fires at the
  next login.
- **Git** ([`tools/git.py`](core/src/kiri_core/tools/git.py)). Looking at a repository must not run it:
  programs a repository's config can name (file monitor, external diff, the program that receives a push)
  are switched off or pinned. Private files stay out of diffs, status lists and commits.
- **What leaves the machine** ([`outgoing.py`](core/src/kiri_core/outgoing.py)). Before you are even asked,
  a cloud task is refused if it looks like it contains a secret (key blocks, tokens, passwords) or shares a
  denied folder or your whole home folder.
- **The cloud agent is boxed in** ([`cloud.py`](core/src/kiri_core/cloud.py)). It runs without your Claude
  Code hooks, plugins, skills or connectors, with only the tools its mode needs, your denylist as deny
  rules, the task on stdin, a per-request budget and a timeout. Workspace mode adds an OS-level sandbox
  (bubblewrap): the rest of your home folder does not exist for its commands.
- **Prompt injection.** Tool results go back to the model as JSON marked as untrusted data. Even a model
  that obeys an injected instruction can only reach what the permission engine allows, and cannot send
  anything out without your confirmation.
- **Audit log** (`~/.local/state/kiri/audit.jsonl`, mode 600): every request, model call, tool call,
  confirmation and cloud run with its estimated cost. Never file contents or answers. If it cannot be
  written, nothing runs.
- **Bounded.** Timeouts on every subprocess, caps on results, rounds, tool calls and context use, and a
  daily cloud budget.

## Run it

Requirements: [uv](https://docs.astral.sh/uv/), `fd` and `ripgrep`, and a local OpenAI-compatible server
with a model that supports tool calling (PolyStrata at `http://127.0.0.1:8080/v1`, or LM Studio). For the
cloud brain: [Claude Code](https://code.claude.com/), logged in; for workspace mode also `bubblewrap` and
`socat`. Optionally a second cloud agent, the Codex CLI (logged in; it needs `bubblewrap`): a brain of
`kind = "codex"`, shut into a permission profile that opens only the folders you share.

```bash
cd core
uv sync
export KIRI_LLM_BASE_URL=http://127.0.0.1:8080/v1
uv run python -m kiri_core                                     # interactive (dev terminal)
uv run python -m kiri_core "where is my hyprland config?"     # one question
```

The full user guide is [`core/src/kiri_core/guide.md`](core/src/kiri_core/guide.md); the same text is shown
inside the terminal by `/guide` and `/guide TOPIC`.

`/load NAME` loads a local model and `/unload` frees its memory. Mr. Kiri never picks a model himself: a question
asked while none is loaded brings back the one you used last (its name is kept beside the audit log), and with
nothing to go by he says so.

In the dev terminal: `/help`, `/guide`, `/cd` (the current folder), `/cloud`, `/brain` (list and switch brains), `/model` (list the local models, `/model NAME` to switch,
`/model unload` to free the VRAM), `/reset` (forget the conversation), `/quit` or Ctrl-D. Ctrl-C
cancels the current question.

Environment variables: `KIRI_LLM_BASE_URL` (default `http://localhost:1234/v1`, LM Studio),
`KIRI_LLM_MODEL` (default: the first model the server reports), `KIRI_LLM_TIMEOUT_S` (default 60).

### Settings

Three optional files in `~/.config/kiri/`. All are parsed strictly: a mistake or an unknown key stops the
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
notes_file = "~/Documents/Notes/Mr. Kiri notes.md"   # the one file add_note appends to
editable = ["~/Documents/Notes"]                 # where write_note and replace_in_note may write
address = "sir"                                  # how he addresses you (optional)
```

The system map is a folder you write yourself: an overview (`SKILL.md`), one document per area in
`references/`, generated facts in `generated/`, plus `OPEN-ISSUES.md` and `CHANGELOG.md`. Mr. Kiri reads
only those documents, and what they say stays local: after using the map, the model cannot send the
conversation to the cloud.

Once a conversation has read from a local-only folder, the local model can no longer propose sending
anything from that conversation to the cloud (until `/reset`): notes cannot leave inside a task text.

`brains.toml`: the models Mr. Kiri can think with, each with its own settings and tools. Without this file
there is one brain, taken from the `KIRI_LLM_*` environment variables, with every tool.

```toml
[defaults]
chat = "main"                        # the brain you talk to

[brains.main]
kind = "tools"                       # an OpenAI-compatible server that uses Mr. Kiri's typed tools
url = "http://127.0.0.1:8080/v1"

[brains.reader]
kind = "tools"
url = "http://localhost:1234/v1"
tools = ["files", "system"]          # groups: files, git, open, system, notes, reminders, cloud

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
`/brain key NAME` (typed hidden) and kept sealed: one file per key under `~/.config/kiri/keys/`, encrypted by
systemd with a secret of the machine (its TPM where there is one) and bound to the user, so it cannot be opened
from a copied disk or a backup, in a folder no tool can read. (A system that cannot seal falls back to a private
plain file, and `/brain` says so.) It is never
shown or logged, a remote brain with a key must use `https`, and redirects are not followed.

A model paid per token can be given its prices (`usd_per_mtok_in`, `usd_per_mtok_out`, as providers list
them). Every call is then counted, each answer shows about what it cost, and two caps apply: the daily budget,
shared with the cloud agent, and a budget per request. `python -m kiri_core.evaluation --brain NAME` checks how
well a new model uses the tools, on a made-up home folder.

`cloud.toml`: the cloud brain.

```toml
[cloud]
default_model = "sonnet"
currency = "EUR"                # amounts you see and type; Claude Code counts in US dollars
usd_per_unit = 1.13             # US dollars for one unit of your currency (your own estimate)
budget_per_request = 0.50
budget_per_day = 2.00
workspace = "~/KiriWorkspace"
# allowed_domains = ["pypi.org", "github.com"]   # what workspace-mode commands may reach
# sandbox_allow_read = ["~/.cargo"]              # extra folders the sandbox may read (toolchains)
```

## Tests and evaluation

```bash
cd core
uv run pytest                     # ~750 tests, no model server or cloud needed

KIRI_LIVE_TESTS=1 KIRI_LLM_BASE_URL=http://127.0.0.1:8080/v1 \
  uv run pytest tests/test_live.py -v -s       # the real local model, on a fake home folder
KIRI_LIVE_CLOUD=1 uv run pytest tests/test_live.py -k cloud -v -s   # the real cloud agent (costs a little)
```

Most tests are malicious cases: path traversal, symlinks into `~/.ssh`, files swapped during a read, FIFOs,
option injection (`--exec=...`), prompt injection, secrets in outgoing tasks, terminal escape sequences,
oversized output. Each security check was also verified by breaking it on purpose and confirming a test
fails.

**Evaluation.** [`eval/cases.jsonl`](eval/cases.jsonl) holds everyday requests in plain words with what
should happen. This is how a local model is checked before it becomes Mr. Kiri's brain:

```bash
KIRI_LLM_BASE_URL=http://127.0.0.1:8080/v1 uv run python -m kiri_core.evaluation
```

Every case runs on a fresh fake home folder, and every confirmation is declined, so nothing is changed or
sent anywhere. Reports are in [`eval/results/`](eval/results/); the latest: Inkling 2 Mini passes 39 of 40
with 23 tools on offer.

## The avatar (work in progress)

`avatar/` is a small Rust program (GTK4 with layer-shell) that shows Mr. Kiri on the desktop: a transparent
window on the compositor's overlay layer, pinned to a screen corner. While idle he stands still, sways once
every few seconds, blinks, and the glitch marks on his head twitch on their own. Clicks go through everywhere except
on the character. It needs a Wayland compositor with layer-shell (Hyprland, Sway and
others) and the `gtk4` and `gtk4-layer-shell` libraries.

```bash
cd avatar
cargo run --release        # cargo test runs its unit tests
```

It is built to cost little while it is always on: idle, it uses about 20 MB of memory, about 0.1% of one
CPU core and no video memory (it draws with the CPU by default, so the local model keeps the
GPU; set `GSK_RENDERER` to choose another renderer).

Animations are sprite strips in `assets/sprites/`: one PNG per clip (`<name>.png`, a grid of equally sized
frames on a transparent background) and an entry in `clips.json` with `name`, `count`, `fps`, `cellWidth`,
`cellHeight`, `columns`, `rows` and `loop`. An optional `glitchRegion` (`[x, y, width, height]` inside a
frame) marks where the red and cyan glitch marks on the head are; the avatar lifts them out of the drawing
and animates them. The region must cover the head in every frame and stay clear of other colour (the tie).
**What he does with his body.** Each animation is one strip in `assets/sprites/`:

| Clip | When it plays |
|---|---|
| `idle` | standing; played once, then held still for a while, so he is not in constant motion |
| `wave` | when he appears, when you say hello, when he wants attention |
| `think_start`, `think` | hand to his chin while the brain works, with the loading wheel on his screen |
| `talk_gesture` | with a long answer |
| `grab_start`, `grab`, `grab_end` | picked up with the mouse, carried, set down |
| `sit_down`, `sit` | on a window's top edge he sits, his seat on the edge and his legs over it (`seatPivotY` says where his seat is); he goes there by himself when a window opens floating or is made floating, and back to the floor when it closes or is tiled again; he stands up again (the same pictures backwards) before he leaves |
| `walk` | short level stretches on the floor; mirrored by code to walk left |

Only the two he rests in (`idle`, `sit`) stay in memory; the others are loaded when they play and let go after.

**Newer clips are drawn blank:** his TV screen empty and his tie dark (`"blank": true`, with `headRegion`
saying where his head is; the tie is looked for under the screen, or where an optional `tieRegion` says). On those the avatar draws everything that
changes: his face (a drawing from `assets/faces/`, with a closed-eyes version made from it for blinking), the
cyan and red glitch marks, a loading wheel while he thinks, and the tie's "ON AIR" lit in red while he is busy
with you and dark when he is left to himself. The older clips have a face painted in; for those:

An optional `eyeRegion` holds his eyes and brows (not the whole mouth) and lets him blink.
`headRegion` (his head in the first frame) and `faceRegion` (the TV's screen, edge included) make head mode
possible.
`cargo run --release -- --clip NAME` previews one clip in a loop.

**Chat:** start the core with `uv run python -m kiri_core --serve` (in `core/`), then left-click Mr. Kiri: a
chat box opens next to him. Type a question and press Enter; the answer appears with the tools that really
ran. When the core needs a yes (a note, a commit, a cloud task), a card shows exactly what would happen, with
Yes and No; Esc or closing the box means no. Type `/` to see the commands (`/load`, `/unload`, `/brain`, `/cloud`,
`/guide`, ...): suggestions appear as you type, Tab or a click takes one, the arrow keys move between them.
After each answer the box shows how full the model's context is. If the core is not running the box says so and finds it by itself once it
starts. `--chat` opens the box at start, `--say TEXT` sends one message.

The box is styled after him (a dark TV panel, a tag that reads STANDBY, ON AIR or NO SIGNAL, his red and cyan
glitch beside his answers) and can be resized by dragging the grip in its free corner; the size is remembered.
The up arrow brings back what was typed before. Four commands concern his body and are handled by the avatar
itself: `/hide`, `/monitor`, `/head`, `/body`.

**Hiding him and moving him:** his head is an icon in the bar's tray (StatusNotifierItem). A click on it hides
him or brings him back, a middle click moves him to the next monitor, and a right click opens a small menu
(hide or show, head or full body, other monitor, chat box). `/hide` and `/monitor` do the same from the chat
box, and the head can be dragged to the other monitor: it stops at the edge and hops over on release. Starting `kiri-avatar` again while it runs brings him
back too. Hidden, he draws nothing.

**Living on the desktop** (Hyprland): he travels by glitch teleport: he breaks into strips with bars in his
red and cyan across him, vanishes, and reappears at the new place. When a window opens that he can stand on
(one with room above it, typically a floating window), he goes and stands on its top edge, and follows it when
it is moved. When a big tiled window opens on his monitor he goes to the other monitor's floor. When his
window closes or is hidden he returns to the floor. "Not here" (`/away`, or the tray menu) sends him somewhere
else, and he does not come back to that window. He stays put while the chat box is open, as a head, and when
hidden.

He also has a life of his own. Every few minutes he **wanders** to another place: a window he can stand on,
or a place near a corner of a monitor's floor (never the middle, where you work), more often on the monitor
in use; at most eight times an hour.
A short stretch along one level he **walks**; anything else is a teleport. With no sign of you for five
minutes (the pointer not moving, nothing happening on the desktop) he **naps**: he stands still, eyes closed,
his screen dimmed, and nothing of him runs until you are back. When a **fullscreen** window is on his
monitor he gets out of the way and returns when it ends. `--nap-after SECONDS`, `--wander-every SECONDS` and
`--attention-after SECONDS` change the timing.

You can **pick him up** with the mouse and put him anywhere: he lands on a window's top edge close under his
feet, or on the floor straight below, and stays there for twenty minutes before he wanders again. Left
without contact for forty minutes while you are there, he **comes over** to the monitor you are using and
looks at you with his tie lit; unanswered, he sulks for a few minutes. When he needs a yes or a no he comes
to your monitor too, so the question appears where you are. **Do not disturb** (`/quiet`, or the tray menu)
stops the wandering and the asking.

For all this the avatar reads Hyprland's lists of windows and monitors, the pointer's position and its event
stream, read-only, and never keeps window titles.

**Head mode:** a right click on him switches between the full body and only his head (the TV), a little
bigger. Drag the head anywhere, onto another monitor too, and it stays there, also after a restart; his face looks toward
the mouse pointer. `--head` starts in head mode. There is no extra art for it: the head is cut from the idle
frame and enlarged, and the face is lifted off the screen so it can shift. To know where the pointer is, the
avatar asks Hyprland (`cursorpos`, read-only), ten times a second; head mode needs Hyprland for that.

`tools/sprite_from_video.py` turns a video of the character on a plain light background into a strip: it cuts
him out of every frame (including background enclosed between an arm and the body), finds the frames that
form one seamless loop, and scales them to the sprite size. Its docstring says how to run it.

## Voice

The voice is a third small program, [`voice/`](voice/) (Python, its own environment). It decides nothing: what it
hears goes into Mr. Kiri's chat box as text, exactly as if it had been typed, and what he answers it says aloud.

- **Listening when asked:** `kiri listen` (bind it to a key) opens the microphone until you stop talking; the
  same again ends it early. He comes to the monitor you are on, opens his chat box and shows a microphone on
  his screen for as long as he listens. Speech is recognised by whisper.cpp (`base.en`, on the CPU, about half a second for
  a sentence).
- **A wake phrase, if you want one:** with `wake_word = true` in `~/.config/kiri/voice.toml` the microphone is
  listened to all the time, on this machine only, and a sentence that begins with "Mr. Kiri" is taken as a
  request. Everything else is recognised and thrown away at once: it is not kept, logged or sent anywhere. Off
  by default.
- **Blips, by default:** instead of a spoken voice he "talks" in short soft sounds, one for the letters of his
  answer, while the chat box types the text out in step with them (as characters do in some games). The
  sound is made from numbers by the voice program itself: no voice model, nothing downloaded. `blip_pitch`
  and `volume` in `voice.toml` shape it; `speak` says which answers get sound (`"all"`, `"spoken"`, `"none"`).
- **Or a spoken voice** (`sound = "voice"`): Piper, on the CPU. By default he says the answers to what you asked aloud (`speak = "spoken"`;
  `"all"` or `"none"` change that). `kiri say "..."` makes him say something; `kiri hush` stops him. `volume`
  sets how loud he is (quiet by default); `kiri voices` lists the installed voices and
  `kiri say --voice NAME "..."` tries one; `pace` and `expression` shape how he speaks.
  `kiri-voice install NAME` downloads another Piper voice (catalogue with samples:
  <https://rhasspy.github.io/piper-samples/>) and `kiri-voice use NAME` makes it his.
- **What is heard is not trusted more than what is typed:** it goes through the same agent, tools and
  confirmation cards, and a spoken sentence is never run as a `/command`.
- **Light when idle:** the models load when first needed and are dropped after three idle minutes (about 35 MB
  idle). The model files live in `~/.local/share/kiri/voice/` and are not part of this repository.

## Persona

Mr. Kiri speaks as a 1930s radio showman who is also an impeccable butler: charming, composed, a little smug,
and proud of doing small jobs well. The text is [`core/src/kiri_core/persona.md`](core/src/kiri_core/persona.md),
about 400 tokens, added after the working rules of every chat brain. It is manner only:

- it says itself that it changes none of the rules; confirmation cards are written by the code, not the model;
- he answers first and flourishes after, keeps paths, commands and numbers exact, says "I cannot" in so many
  words, and drops the act for errors, risky actions or a user in distress;
- how he addresses you ("sir" by default) is a local setting, `address` under `[assistant]` in `policy.toml`.

**His face.** The model ends each answer with a line like `[face: smirk]`. The core takes it off the text,
accepts only one of his fifteen expressions, and sends it to the avatar as a field of its own; the avatar checks
the name against its own list again and shows that face for a few seconds. An answer with no usable tag simply
has no face. The local model server does not enforce structured output, which is why this is a checked last line
and not a JSON reply.

## Roadmap

| Phase | What | Status |
|---|---|---|
| 0 | Connection to the local model server | done |
| 1 | Local brain: read-only tools, permission engine, audit log, dev terminal | done |
| 2 | Cloud brain: confirmation, outgoing check, read-only and workspace modes, budgets, evaluation | done |
| 2b | Daily assistant: local-only folders, model switching, git with confirmation, opening things, system information, notes and reminders | done |
| 2c | Brain profiles: settings and permissions per model (local, cloud, self-hosted) | done |
| 3 | Avatar: a transparent, click-through character on the desktop with a chat box (Rust, Wayland) | in progress (done: the connection on both sides, [`docs/ipc-protocol.md`](docs/ipc-protocol.md); the avatar window, head mode, the chat box with confirmations. Open: commands in the chat box, more animations) |
| 4 | Behaviour: wandering, perching on windows, napping, asking for attention | in progress (done: the glitch teleport, standing on windows, "not here", wandering, walking short stretches, naps, hiding in fullscreen. Open: coming over for attention, a sleeping animation) |
| 5 | Memory and personality | done: facts about the user that survive a restart, saved and removed only with a yes; a short note about each earlier conversation; `/memory`; his persona, with an expression chosen for every answer |
| 6 | Proactive messages and reminders | done: `kiri notify "..."` lets your scripts speak through him (he comes over, waves and shows it; shown only, never read by a model), and due reminders are said by him, with a desktop notification as the fallback |
| 7 | Rest mode while gaming (free the GPU, a stand-in brain answers) | done: a brain you name as the rest brain answers meanwhile, asked or not as its own trust setting says; a fullscreen window with a busy GPU sends him to rest (the model is unloaded); a question meanwhile is offered to the cloud agent after a yes; `/rest on`, `/rest off` |
| 8 | Voice (local speech-to-text and text-to-speech) | done: push-to-talk on a key, an optional wake phrase ("Mr. Kiri, ..."), answers to spoken questions said aloud; whisper.cpp and Piper, both on the CPU |
| 9 | Cloud full mode, each risky step approved through the avatar | done: `/cloud --mode full` lets a brain whose profile lists it work in your current folder; every step that changes or runs something is a card; root, system settings, forced pushes and writes outside the folder are refused by rule, and a sandbox keeps the private places unreadable and writes inside the folder |
| 10 | The avatar as the body of running coding-agent sessions | done on his side: a coding agent's hooks call `kiri session working\|waiting\|done\|error\|gone`; he shows who is at work, and comes over with a card when one needs your OK, finished a real piece of work, or failed. Only the state and the project folder's name are passed on |
| Later | A control panel: one window, opened and closed with a key, with everything he remembers (facts and conversation notes), settings for him, the model server and the cloud brains, a bigger chat, and information about the project | planned for the end of the roadmap Design: `docs/control-panel-design.md`. All five parts are done (5: the full panel has a row of tabs: saved chats, memory, brains, models, voice, behaviour, privacy, the log and an about page, each described by the core and drawn by one view; 4: the chat box has a full size, opened with `kiri panel`, with his own studio beside the conversation and live readouts; 3: conversations can be saved, sorted into folders with their own instructions and brain, and continued later, each with its own context): commands open a picker (arrows, Enter, Esc) instead of needing typed arguments; every setting can be read and changed through the core, with a card whenever a change widens what he or a brain may do; low-risk actions can be set to "don't ask"; brains and API keys can be added from the chat box |
| Later | Mr. Kiri as an always-on agent on a home server, with cloud models only, reachable from other devices | idea |
| Later | Image and video brains: `/image` and `/video` through a media service, with a price card first and the result shown in the panel's chat. Designed, then set aside as rarely needed: `docs/media-brains-design.md` | parked |
| Later | Teaching mode: he teaches a subject towards a goal the owner states. He first finds where the owner's understanding ends, plans the steps from there to the goal (a plan that can be seen and that changes with the answers), teaches each step as predict, explain, check, repairs a confusion before building on it, and gives separate practice sessions. What was taught is kept as plain, readable records, not as ratings. Inspired by [LearnHarness](https://github.com/amosblomqvist/learnharness) (AGPL-3.0; ideas only, no code) | idea |

Inspired by [capri-syn](https://github.com/HaseebKhalid1507/capri-syn) and
[capri-desktop](https://github.com/lachydotmcg/capri-desktop) (ideas only: no code or art from either;
Mr. Kiri is an original character).
