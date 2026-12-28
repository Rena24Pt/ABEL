# ABEL: user guide

How to use ABEL and how to set her up. Inside the dev terminal, `/guide` lists these topics and
`/guide TOPIC` shows one of them.

## Start

What you need running, and how to start a conversation.

1. Start your local model server (for example Basalt or PolyStrata) with a model loaded.
2. Start ABEL:

   ```bash
   cd core
   uv run python -m abel_core
   ```

   If you have no `brains.toml` yet (see `/guide brains`), tell her where the server is first:
   `export ABEL_LLM_BASE_URL=http://127.0.0.1:8080/v1`.
3. Type a question in plain words. Examples:
   - "Can you find my fish config file?"
   - "Do you know where the phrase movewindow is? In which file?"
   - "What's the state of this repo?" (after `/cd` into it)
   - "Remind me at 18:00 to call the dentist."
   - "Which folder takes the most space, not counting Steam and its games?"
   - "Which app is using the most of my system resources?"

Under each answer, the lines starting with `·` are the tools that actually ran. Those lines come from
ABEL's own record, not from what the model says: trust them over the text.

To ask one question without opening the terminal: `uv run python -m abel_core "where is my hyprland config?"`.

## Commands

Everything that starts with `/` is a command for ABEL herself; it is never sent to the model.

**Choosing instead of typing.** In the chat box, press Enter on a command that still needs something
(`/model`, `/brain`, `/cloud`, `/rest`, `/memory`, `/guide`, `/cd`, or just `/` for all of them) and she shows
the choices. Move with the up and down arrows, Enter picks, Backspace or the left arrow goes back a step, Esc
closes; a click works too. `/cloud` leads you through the brain, the mode and the folder, then leaves the line
ready for you to type the task. Start typing and the choices go away. Typing a whole command yourself still
works exactly as before, and a picked command is the same command: same checks, same confirmations, same log.

| Command | What it does |
|---|---|
| `/help` | the short list of commands |
| `/guide`, `/guide TOPIC` | this guide, or one topic of it |
| `/cd`, `/cd PATH` | show or set the current folder: what "here" and "this repo" mean |
| `/brain`, `/brain NAME` | list the brains, or switch the one you talk to (starts a new conversation) |
| `/brain add` | create a new brain: she asks a few questions and writes it after your yes |
| `/brain key NAME` | store an API key for brains that need one; typed hidden, never shown or logged |
| `/load`, `/load NAME` | list the local models, or load one. ABEL never picks a model herself: with none loaded, a question brings back the one you used last |
| `/unload` | free the model's memory (for a game, for example). It stays free until you ask her something or use `/load` |
| `/model`, `/model NAME`, `/model unload` | list the models on the current brain's server, switch, or free the GPU memory |
| `/hub`, `/hub search TEXT`, `/hub files OWNER/NAME`, `/hub get OWNER/NAME FILE`, `/hub cancel`, `/hub install FILE`, `/hub remove NAME`, `/hub context NAME TOKENS` | find model packs for the local server on Hugging Face, download one and put it on the server, each after your yes (see `/guide hub`) |
| `/course`, `/course new TITLE \| GOAL`, `/course add PATH`, `/course plan`, `/course accept` | your courses: a goal, your own material, and a plan of steps towards the goal (see `/guide courses`) |
| `/voice test` | hear how she sounds with the voice that is set (in her chat window; the Voice page has a button for it) |
| `/memory`, `/memory forget N` | what she remembers about you, each fact with its number; remove fact number N (see `/guide memory`) |
| `/rest`, `/rest on`, `/rest off` | is she resting? Rest now (the model leaves the GPU), or wake her. She rests by herself while a game runs: see `/guide rest` |
| `/cloud [options] TASK` | send a task straight to a cloud agent (see `/guide cloud`) |
| `/reset` | forget the conversation, including the cloud one |
| `/clear` | the same as `/reset`: the chat is wiped and the next message starts with an empty context |
| `/quit` | leave (Ctrl-D works too) |

Ctrl-C cancels the question that is running. It does not close the terminal.

## Confirmations

Reading never asks. Anything that changes something, or sends something out, asks first:

```text
┌ Confirm: Commit these files?
│ Repository: ~/Projects/demo
│ Files: modified: notes.txt
│ Message: Add dentist reminder to notes
│ Hooks: pre-commit, commit-msg (in ~/.config/git/hooks)
└ Go ahead? [y/N]
```

- Only `y` or `yes` means yes. Enter, anything else, Ctrl-D and Ctrl-C all mean no.
- The box shows exactly what will happen: the files, the text, the link, the command an app runs.
- Some requests are refused before you are asked, because they could never be allowed: a private file in
  a commit, a secret in a cloud task, a path outside the folders she may use.
- After a no, she tells the model you declined; nothing was done.

What asks: git commit and push, opening files, links and apps, notes, reminders, and every cloud task.

## Brains

A **brain** is a model ABEL can think with. Each brain has a name, its own settings and its own tools,
so you can give a small or less trusted model fewer abilities than your main one.

You can also just ask her: "change to cloud mode", "go back to the local model", "switch to NAME". She shows
where that brain is and what will be sent there, and asks first; the change comes right after her answer and
starts a fresh conversation. Asked which brain or model she is, she says the one she is really using.

There are two kinds:

- `kind = "tools"`: any server that speaks the OpenAI chat API (Basalt, PolyStrata, LM Studio, llama.cpp, Ollama).
  You talk to it directly, and it works through ABEL's typed tools.
- `kind = "claude-code"`: a cloud agent (Claude Code). You do not chat with it; you send it a task with
  `/cloud`, or the local model proposes one. See `/guide cloud`.
- `kind = "codex"`: a second cloud agent, OpenAI's Codex, on your ChatGPT login. Used the same way:
  `/cloud --brain codex TASK`. It has read-only and workspace modes, no full mode. What differs:
  - it sees **only** the folders you share (the rest of the disk is closed to it, not just the private
    places), and private files inside a shared folder are closed one by one before it starts;
  - its commands have no network and it has no web search, in either mode;
  - it reports tokens, not money, so its runs are not counted in the budget;
  - none of your own Codex setup is loaded: no config, AGENTS.md, hooks, plugins, skills or memories;
  - a very large folder, or one holding hundreds of private files, is refused: share a more specific one.

### Creating a brain

Brains live in `~/.config/abel/brains.toml`. Each `[brains.NAME]` block is one brain. A complete example:

```toml
[defaults]
chat = "main"                  # the brain you talk to when ABEL starts
cloud = "claude"               # the cloud agent used when none is named

[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.reader]                # a second brain that can only look, never change
kind = "tools"
url = "http://localhost:1234/v1"
model = "qwen-small"           # optional: a model name; empty means "whatever the server has loaded"
timeout_s = 30                 # optional: seconds to wait for an answer
tools = ["files", "system"]    # optional: the tool groups it gets; leave out for all of them

[brains.claude]
kind = "claude-code"
model = "sonnet"
budget_per_request = 0.50      # in your currency (see /guide settings)

[brains.strong]
kind = "claude-code"
model = "opus"
modes = ["read_only"]          # this one may only read, never work in the workspace
budget_per_request = 1.50
timeout_s = 600
```

The easy way to add a brain is `/brain add` (or `/brain add NAME`). ABEL asks what kind it is, its
address or model, which tool groups or modes it gets, and its limits; Enter skips an optional answer. She
then shows the block she would write and adds it to the file only after you answer `y`. The rest of the
file, your comments included, stays as it is, and the new brain can be used at once.

By hand: copy a block, give it a new name (lowercase letters, digits, `-` and `_`), change the values,
and start ABEL again. `/brain` then lists it and `/brain NAME` switches to it.

**From the chat box.** Enter on `/brain`, then "add a brain", and pick the kind; or write it in one line, the
name last:

```
/brain add --kind tools --url http://localhost:1234/v1 qwen
/brain add --kind tools --url https://api.example.com/v1 --model big-1 --key example bigone
/brain add --kind claude-code --model opus --modes read_only strong
/brain add --kind codex mycodex
```

She shows what will be written and adds it after your yes. `/brain remove NAME` takes one away, also after a
yes; the brain she starts on, the one for `/cloud` and the rest stand-in cannot be removed until you choose
another for that. An API key is stored with `/brain key NAME`: the line you type it in is masked.

### Tool groups

`tools = [...]` chooses what a `tools` brain is offered. A tool that is not offered cannot be called.

| Group | What it contains |
|---|---|
| `files` | find files, search inside files, read a file, list a folder |
| `git` | status, diff and log; commit and push (those two ask first) |
| `open` | open a file, folder, link or installed app (asks first); list the installed apps |
| `system` | memory, disk and GPU right now; what takes up the disk space in a folder; which apps use the most memory, CPU and video memory; the system map, if you have one |
| `notes` | add a note; create or change notes in your notes folder (asks first) |
| `reminders` | set, list and cancel reminders (setting and cancelling ask first) |
| `memory` | remember a fact about you, or forget one (both ask first). Only for brains on this PC |
| `cloud` | propose sending a hard task to the cloud agent (asks first) |

### Local and remote

A brain counts as **local** only if its address is this machine (`127.0.0.1`, `localhost`). If the server
is on another machine, even one you own, you must say so:

```toml
[brains.homelab]
kind = "tools"
url = "http://192.0.2.10:8080/v1"
location = "remote"
```

A remote brain works like a local one, with the same typed tools, but whatever it is told and whatever
its tools read is sent over the network. So the cloud rules apply to it:

- `/brain NAME` asks you to confirm first, and shows the address and whether the connection is encrypted
  (`https`) or not (`http`). Enter means no.
- Local-only folders do not exist for it: it cannot read, list or search them. It is not offered the
  system map, nor a notes file or notes folder that lies inside a local-only folder.
- Text shaped like a secret (a password line, a key, a token) is not sent: a message of yours that contains
  one is refused, and a tool result that contains one is withheld from the brain.
- ABEL always starts on a brain on this machine; `defaults.chat` cannot be a remote one.
- `/model` is not available while you talk to it.

Use `https`, or a private network such as a VPN, when the server is not on your own network.

### Trust

A brain that is not on this PC has a trust setting of its own. You decide which brains you trust and how far:

```toml
[brains.haiku]
kind = "claude-code"
model = "haiku"
ask = "never"                 # "always" (default), "session" or "never"
folders = ["~/Projects/demo"] # what it may read without being told each time
local_only = false            # true: it may be given your local-only folders too

[defaults]
rest = "haiku"                # who answers while ABEL rests (see /guide rest)
```

- `ask` is how often you get the "this leaves your machine" card for that brain: every time, the first
  time after ABEL starts, or never. It only covers sending *your own* request out. A request the local
  model proposes always asks, and anything that changes something still shows its own card.
- `folders`: for a cloud agent, folders shared with every read-only task; for a chat brain on another
  machine, the only folders its tools can see.
- `local_only`: off unless you turn it on for that brain.
- Always the same, whatever the trust: the privacy rules (keys, `~/.ssh`, browser profiles), the budgets,
  and the audit log, which records every request and whether you were asked.

### API keys

Some servers, such as a model provider on the internet, need an API key. The key never goes into
`brains.toml`. A brain only names it:

```toml
[brains.venice]
kind = "tools"
url = "https://api.example.org/v1"
location = "remote"
model = "big-model"            # a brain with a key must name its model
key = "venice"                 # the name of the key, not the key itself
```

Store the key with `/brain key venice`. ABEL asks for it and what you type or paste is not shown. It
is saved **sealed**, one file per key in `~/.config/abel/keys/`: encrypted by systemd with a secret of this PC
(its TPM chip, where it has one) and bound to your user. Such a file cannot be opened on another machine, from a
copied or stolen disk, or from a backup, and opening it here needs no password. The folder is one none of her
tools can read. A program that already runs as you on this PC could still ask for the key: nothing that lets
her use it unattended can prevent that. On a system that cannot seal, the key goes into a plain file
(`keys.toml`, readable only by you) and `/brain` says "NOT sealed".

The key is never printed or written to the audit log, and it is sent to that brain's address only: a remote
brain with a key must use `https`, and redirects to another address are not followed.

`/brain` shows for each brain whether its key is stored or missing. Several brains can share one key
name, for example two models at the same provider. To replace a key, run `/brain key NAME` again.

### Prices and budget

A model you pay for per token can be given its prices, as providers list them: US dollars per million
tokens, for what goes in and for what comes out.

```toml
[brains.venice]
# ... kind, url, location, model, key as above
usd_per_mtok_in = 0.50
usd_per_mtok_out = 2.00
budget_per_request = 0.10      # optional, in your currency; default: budget_per_request in cloud.toml
```

With prices set, ABEL counts every call to that brain and shows under each answer about what it
cost. Two caps apply, the same ones the cloud agent has:

- **per day:** `budget_per_day` in `cloud.toml` is shared by the cloud agent and all priced brains. Once
  it is reached, a priced brain is not asked again until tomorrow. Brains on your own machine cost
  nothing and keep working.
- **per request:** when one request (which can take several calls) reaches its budget, she stops and says
  so. The check is made between calls, so the last call can go a little over.

The amounts are estimates from the token counts the server reports; your provider's bill is what counts.
A brain with a key but without prices is not counted at all, and `/brain` says so.

### Rules worth knowing

- The file is read strictly. A typo in a key, an unknown kind or tool group, or a wrong address stops
  ABEL at start with a message saying what is wrong. Nothing is silently ignored.
- Switching brains starts a new conversation: what one brain was told is not handed to the next.
- With no `brains.toml` at all there is one brain called `local`, built from the `ABEL_LLM_BASE_URL`,
  `ABEL_LLM_MODEL` and `ABEL_LLM_TIMEOUT_S` environment variables, with every tool group.
- A new model is not automatically good at using tools. Check it first with the evaluation:
  `uv run python -m abel_core.evaluation --brain NAME` (without `--brain`: the model from the environment
  variables). It runs everyday requests on a made-up home folder, so none of your files are sent, and
  writes a report. On a paid brain it costs a little: about 40 short requests.

### Showing her an image

A brain whose model takes images can be shown one. Switch "Can look at images" on for that brain (the BRAINS
page; it asks once). Then, in the chat:

- the **+** beside the entry line opens the desktop's file window: choose up to four images (the chat steps
  aside while it is open and comes back when you have chosen or closed it);
- **Ctrl+V** with a picture on the clipboard (a screenshot, a copied image);
- typed instead: `/attach` opens the same file window, `/attach PATH` names a file, `/paste` takes the
  clipboard's picture, `/attach clear` drops what is waiting (so does the "drop" beside the waiting line).

What waits is shown above the entry line and goes with your next message. PNG, JPEG and WebP, up to 5 MB each,
up to four at a time. She still sees them for your next three questions, then they are let go; `/clear` lets
them go at once.

To a brain on another machine they are sent only after your yes, on a card that names each image and where it
goes (as often as that brain asks for anything). A file from one of the private places is refused, and one
from a local-only folder stays here unless that brain's profile opens those folders. A brain that cannot look
at images is not sent any: she says so, and the images keep waiting while you change brain. Images are not
kept in saved chats or notes.

## Cloud

For tasks that are too big for the local model, ABEL can use a cloud agent (Claude Code, with your
own login). Nothing is sent without a confirmation that shows exactly what leaves your machine.

Two ways to use it:

- The local model proposes it when a task is too big ("review all the code in this project"). You see a
  confirmation and decide.
- You send a task yourself:

  ```text
  /cloud --folder ~/Projects/demo review this code and list its design problems
  ```

Options for `/cloud`, all before the task text:

| Option | Meaning |
|---|---|
| `--brain NAME` | which cloud brain to use (default: `defaults.cloud` in `brains.toml`) |
| `--mode read-only`, `--mode workspace` or `--mode full` | see below (default: read-only) |
| `--model NAME` | another model for this one request |
| `--budget AMOUNT` | a spending cap for this one request, in your currency |
| `--folder PATH` | a folder it may read; repeat it for more folders (read-only mode) |
| `--new` | start a new cloud conversation instead of continuing the last one |

Choose a mode. **Writable cloud modes require a folder outside Git repositories with no nested Git metadata.**
This applies to the configured workspace for Claude Code and Codex and to the current folder for Claude Code full mode.
Use read-only mode for analysis, a separate non-Git workspace for scratch files, or a protected desk agent for project edits.

- **read-only**: it can read the folders you share and nothing else. It changes nothing.
- **workspace**: it can write files, run code and use the web, inside a sandbox. Its commands see and write
  only your workspace folder (`~/AbelWorkspace` by default); the rest of your home folder does not exist
  for them. Copy what it needs into the workspace first. Only you can choose this mode.
- **full mode**: a brain you trust works in your current non-Git folder (`/cd FOLDER` first). Only you
  can start it, and only with a brain whose profile lists it (`modes = ["read_only", "full"]`).
  - Every step that changes or runs something comes to you as a card with the exact command or file. Yes or
    no; no answer is a no; there is no "yes to everything". Commands that only read (`ls`, `cat`) run without a card.
  - Refused without asking, whatever you would say: root (`sudo`), system settings, disks and power, forced
    pushes, anything under the privacy rules, and writing outside that folder.
  - Its commands also run inside a sandbox: they cannot read the private places, cannot write outside the
    folder, and reach only the allowed domains.
  - A run ends after 30 approvals or 15 minutes, besides the money budget.

Money: every request has a cap, and there is a cap per day. The amounts shown are estimates. Once the
day's cap is reached, new cloud requests are refused until tomorrow.

### Notes, and the VPN tunnel

- "Open the note about WAN and LAN": she finds the note's file and opens it in Obsidian (`open_note`). It has
  to be a `.md` file inside your Obsidian vault.
- "Turn the VPN on", "is the tunnel up?": set the tunnel's name once (PRIVACY page, "VPN tunnel she may
  switch": the connection's name as NetworkManager shows it). Then she can say whether it is on, and turn it
  on or off after your yes. She can touch that one connection and nothing else about the network.
- Opening an app, a file or a note needs no yes any more, unless she has just read a file's content in the
  same request. The switches are on the PRIVACY page under "Don't ask first".

## Privacy

What ABEL may and may not touch.

- **Readable:** your home folder and `/etc`.
- **Never readable:** SSH and GPG keys, keyrings, browser profiles, caches, `.env` files, private key files,
  password stores, shell history, and whatever you add under `[deny]` in `policy.toml`.
- **Local-only folders** (`[local_only]`), typically your notes: the local model may read them, but they
  are never proposed to the cloud. After a conversation has read from one, the model can no longer send
  anything out from that conversation (no cloud task, no link) until you type `/reset`. You can still share
  such a folder yourself with `/cloud --folder`.
- **No shell.** The local model cannot run commands. It can only pick from the typed tools.
- **The audit log** (`~/.local/state/abel/audit.jsonl`) records every request, tool call, confirmation and
  cloud run with its cost. It never contains file contents or answers.

## Notes

Notes and reminders.

- "Note that the dentist is on Monday at 10" appends a dated line to your notes file.
- "Create a note about UDP in my vault" and "in my TCP note, change two-way to three-way" create or change
  notes inside the folders you marked as editable. A note is never overwritten; a change must match the
  old text exactly once; a copy of the old note is kept in `~/.local/state/abel/undo/`.
- "Remind me at 18:00 to call the dentist" or "remind me in 20 minutes" sets a reminder. At that time ABEL
  appears and shows it on her card; when she is not running you get a desktop notification
  instead. Reminders survive a restart: one you missed while the PC was off appears when you log in again. "Which reminders do I have?" lists them; "cancel the dentist reminder" removes one.

Where the notes file and the editable folders are is set in `policy.toml` (see `/guide settings`).

**Your own scripts can speak through her.** In a shell, a script or a cron job:

```
abel notify "The backup is done."
abel notify --title "Backup" "3 files could not be copied."
```

She appears on the monitor you are using and shows the text on her card, where it stays until you put her away. The text is only shown: it
is never read by a model and cannot start anything. Without her running, the same command sends an ordinary
desktop notification (`--no-fallback` turns that off). At most six notices a minute are shown, 500 characters
each. With do-not-disturb on (`/quiet`) the notice still appears in the chat box, but she stays where she is.

## Sessions

ABEL can mirror coding sessions in Claude Code, Codex and Antigravity.

- While one works, her chat box says so ("Claude Code is working in PROJECT").
- When Claude Code or Codex reports that it **needs your OK**, she appears and says so on her card.
- When one finishes a real piece of work (45 seconds or more) or fails, she tells you. A quick answer is not
  worth a word.
- Each hook reports the state, session ID and project folder name. Prompts, output and file contents stay out of these reports.
  Antigravity receives an empty JSON reply to a state report. Other session hooks stay silent.
- For Claude Code the hooks go into its settings file (`~/.claude/settings.json`), each as a background
  (`"async": true`) command: `UserPromptSubmit` and `PostToolUse` run `abel session working`,
  `PermissionRequest` runs `abel session waiting`, `Stop` runs `abel session done`, `StopFailure` runs
  `abel session error`, and `SessionEnd` runs `abel session gone`. `PostToolUse` is what tells her that you
  answered a permission question and the work goes on.

## Voice

Talking to ABEL and hearing her answer. Everything runs on this PC.

- **Push-to-talk.** Press the key bound to `abel listen`, say what you want, and stop talking: she takes it
  from there. Press again to end it early. What she heard appears in the chat box with a microphone mark and is
  handled exactly like a typed message (same confirmations). A spoken sentence is never run as a `/command`.
- **While she listens** she comes to the monitor you are on, opens the chat box, and shows a microphone on her
  screen.
- **How she "talks".** By default in blips: short soft sounds for the letters of her answer, while the chat
  box types the text out in step with them. `sound = "voice"` gives her a spoken voice instead. `speak`
  says which answers get sound at all. `abel hush` stops her at once; `abel say "text"` makes her say
  something.
- **Spoken commands (optional).** With `wake_word = true` the microphone is listened to all the time for three
  phrases: "Abel, appear" shows her, "Abel, disappear" hides her, "Abel, listen" makes her listen for a
  request, as the talk key does. They work with no model loaded: a small keyword model in the voice service
  finds them in the sound itself, nothing is transcribed and nothing that is heard is kept. Her bare name is
  not enough on purpose (it sounds like "table" and "label"). A request that began with "Abel, listen" is
  not the same as the key: anyone in the room can say it, so a spoken yes after it does not count. Install
  the model once with `abel-voice install keywords` (about 14 MB), switch it on, restart the voice service.
  **When she mishears you:** add the names and terms you say often (Hyprland, an app, a project) under
  Settings → Voice → "Words she should know when listening" (`words = [...]` in `voice.toml`, at most 40): the
  recogniser is told them beforehand and then hears and spells them right. Her brain is also told when a
  request was spoken, so that a word that only sounds right ("our" for "hour") is read as what you meant.
  A bigger hearing model (`small.en`, same page) hears better and takes about a second and a half longer.
  While she listens after "Abel, listen" (or the key) a pill at the bottom of the screen says LISTENING and
  its bars follow your voice; it says THINKING until her answer starts. Your words form beside the bars
  while you speak (a small model on this PC; install it once with `abel-voice install live`). They are only
  for you to see and are often a little wrong: what she is asked is what she hears when you stop, which
  then takes their place. Settings → Voice → "Show my words as I speak" switches them off.
  **When she hears your headphones:** Settings → Voice → "Microphone sensitivity" shows how loud the
  microphone is right now, with a mark on it. Sound left of the mark is ignored: by her when she listens
  to a request, by her spoken commands, and by the pill's bars. Drag the mark, or press "Set it for me":
  stay silent with your headphones playing, then say a sentence, and she proposes a mark between the two.
  With the mark at the far left she learns how loud the room is herself (`sensitivity = 0` in `voice.toml`).
  The meter needs the microphone while that page is open: only loudness is read, nothing is recognised or kept. To check how she hears you, run
  `abel-voice try`: it listens for 45 seconds and prints which phrases it found; nothing is recorded.
- **Settings** are in `voice.toml` next to the other settings files (all optional):

```toml
sound = "blips"               # "blips" (short sounds in step with the text) or "voice" (spoken)
blip_pitch = 300              # how high the blips are, in Hz: 150 (low) to 800 (high)
voice = "en_GB-alan-medium"   # for sound = "voice": a Piper voice installed in the voice data folder
wake_word = false             # true: listen all the time for "Abel, appear / disappear / listen"
speak = "spoken"              # which answers get sound: "spoken" (asked aloud), "all" or "none"
microphone = ""               # a PipeWire source name; empty: the default microphone
volume = 0.4                  # how loud she speaks, 0.05 to 1.0
pace = 1.0                    # 0.7 (fast) to 1.5 (slow)
expression = 0.667            # 0.2 (flat, steady) to 1.2 (lively, less even)
```

  After a change, restart the voice service.
- **Choosing her voice.** `abel voices` lists the installed voices (her is marked). `abel say --voice NAME
  "Good evening, sir."` says one sentence in another voice so you can compare. `abel-voice use NAME` makes
  one her (it sets `voice` in `voice.toml`).
- **More voices.** Her voice is a Piper voice: one model file per voice, each made from one speaker's
  recordings. The catalogue, with a sample of every voice to listen to, is at
  <https://rhasspy.github.io/piper-samples/>. `abel-voice install NAME` downloads one by the name shown there
  (for example `en_GB-cori-medium`). Names end in the quality: `low`, `medium` or `high`; `high` sounds
  better where a voice has it and is a little slower to make.
- If she hears nothing, check that the microphone is not muted (many have a button) and is the default input.

### The online voice (ElevenLabs)

Instead of the voice made on this machine, her spoken answers can be made by ElevenLabs. That sends the
answer's text to them and is billed by the character, so it is off until you choose it:

1. Store the key: `/brain key elevenlabs` (typed hidden, kept sealed, never shown).
2. On the VOICE page, set "Online voice: which one" to the voice's id from your ElevenLabs voice library.
3. Set "How she talks" to `elevenlabs`. This asks with a card, once.

What is sent: only answers she says aloud (with "those you asked by voice", only push-to-talk answers), as
plain words without code blocks, at most the first 600 characters. What is never sent: an answer from a
conversation that read your local-only folders, or one that carries something that looks like a secret; she
says those with the local voice. The same happens when the key is missing or refused, when ElevenLabs does
not answer within a few seconds, and when the month's characters (a setting, 20,000 unless you change it) are
used up: she tells you once and carries on with the local voice. The VOICE page shows how much of the month
is used. ElevenLabs keeps the text it is sent unless you are on a plan with its zero-retention mode.

## Hub

The model hub: finding and downloading model packs for the local model server. It is the HUB page in the
Models section, and the `/hub` command.

**What it does.** `/hub search TEXT` lists repositories on Hugging Face that hold packs for the server
(Basalt's `.basalt` files), most downloaded first. With no text (the Browse button) it lists all of them,
eight to a page: Next and Previous (`/hub next`, `/hub previous`) turn the pages. Each line says which
of its packs run on this machine: "fits", "tight" (it runs, with little memory left for everything else) or
"too large". That is an estimate from the file's size against your graphics card and memory, not a
measurement. Each line also has the repository's downloads and likes. `/hub files OWNER/NAME` lists one
repository's packs with sizes, and `/hub web OWNER/NAME` (the "Web page" button) opens its page on Hugging Face
in your browser.

**Downloading.** `/hub get OWNER/NAME FILE` (the Download button) always asks first and shows the repository
and who it is by, the file, its size and published SHA-256, where it goes and how much disk is left after.
One download runs at a time; the page shows how far it is, and `/hub cancel` stops it. What arrived is kept,
and Download goes on from there; `/hub discard FILE` throws it away. A file is only put into the models folder
when its SHA-256 is the one the site lists.

**Putting a pack on the server.** A downloaded pack appears under "In your models folder" with Install
(`/hub install FILE`, or `/hub install FILE NAME` to choose its name). After your yes she adds it to the model
server's config file, with the limits of the first model listed there, keeping your comments and a dated
backup beside the file. Then she asks whether to restart the server, which unloads a loaded model; say no and
the page keeps a "Restart it" button (`/hub restart`). "Only what runs here" (`/hub fits on`, `/hub fits off`) leaves out of the
list what is too large for this machine. A model on the server that no brain names yet has "Add a brain". Remove (`/hub remove NAME`) takes a model out of the
config the same way and moves its file to the trash; a file outside the models folder is left where it is.
A model's context size is changed with Context on its row of the Models page (`/hub context NAME TOKENS`): her card shows
the old and new size, the file keeps a dated backup, and the restart is asked next.

**What you need to set.** On the Privacy page, under her places: the models folder (the folder your model
server reads its packs from; without it she searches but cannot download), the model server's config file
(without it Install shows the entry for you to paste) and its service, for example `basalt.service` (without
it you restart the server yourself).

**What it never does.** These are your commands, not tools: no brain can search or download. Requests go only
to huggingface.co and its own file hosts, without a login, so only public repositories work. The search text
and the repository names leave the machine; nothing else does. A file larger than 80 GB, or one that would
leave less than 20 GB of disk, is refused.

**What the hash does not tell you.** It shows the file arrived whole and is the one the site lists, not that
whoever uploaded it can be trusted. Repositories by the server's author are marked.

## Courses

A course is something you want to learn towards a goal: your own material, and a plan of steps from the
basics to the goal. It is the Teach section of her window; everything there is a button, and the `/course`
commands below do the same things.

**Lessons.** "New lesson" (`/course lesson`) teaches the next step of the plan: she asks what you expect,
explains from your material, then checks with one question and says what she made of your answer. Answer in
your own words; "I don't know" is an answer too. When her judgement is wrong, say so: "That was right" and
"That was wrong" decide it at once. "Skip this step", "I know this" and "No prediction" are on the answer
card. When she explains something that is not in your material she says so, so that you can check it.

**What you already know.** "Find out what I know" (`/course measure`) asks from the goal backwards and marks
what you know, so that lessons start where your understanding ends. She does not teach or hint while she
asks: between questions she only says what she noted. "Stop here, teach the rest" keeps what was found. At
the end every step she decided is listed with one line on why, and a button to say otherwise.

**Practice.** "Practice" (`/course practice`) sets a problem on a step you have checked, the weakest first.
A hint is a nudge, then where to look, then the first step worked out; after a third the step goes back to
be repaired.

**A step of your choice.** `/course lesson STEP` starts a lesson at that step, when the steps it builds on
are behind you (she names them when they are not); `/course practice STEP` practises a step that was checked.
End an open lesson or practice first: she refuses until you did.

**Chains.** When the statements of a check build on each other, she keeps them as a chain of reasoning under
a short name, the base first. Forgetting a statement takes it out of its chain.

**One at a time.** A course has one open lesson, one open practice and one open measuring: the buttons take
you back into it, and a new one starts when it finished or you ended it. A session can be read from its
first line; "Show earlier" loads the older part of a long one.

**Records.** What you showed you understand, and what confused you, is kept as short plain statements on
the step: select a step in the plan to read them, forget one, or mark the step yourself. Sessions and
records stay on this machine, in her own store; the log keeps counts, never their text.

**Who teaches.** The brain on this machine, unless you choose another under "How it is taught": one of your
cloud brains for everything, or for the plans only (`/course teacher NAME`, `/course teacher NAME plan`,
`/course teacher local`). A card says what it will be sent before anything goes; after that it asks as often
as that brain's profile says (`ask`): for each plan and each session, once since ABEL started, or never. Your
records stay here. A course with local-only material cannot be given away, and its teacher is checked again at
every turn. The budget holds as for any cloud request.

**Finding a session.** The field over the sessions narrows the list as you type: a title, a day, "practice".

**Start one.** `/course new TITLE | GOAL`, for example `/course new Kerberos | Explain how a login works
without the password crossing the network`. Put `--pt` before the title for a course in Portuguese
(English otherwise): the plan's titles, and later the lessons, are in the course's language, and technical
terms stay as your material writes them. `/course language en` or `pt` changes it.

**Material.** `/course add PATH` adds a file or every usable file of a folder (a path with spaces goes in
quotes): PDF, Markdown and plain text; a picture is listed but not used by the local brain. Up to 100
files and 8 million characters a course. The text is copied into her own store, so a later change to the
file does not reach the course until you remove and add it again. A private place (your keys, password
files) is never read. Material from a local-only folder marks the course local-only: it stays with the
local brain. Without material a course is taught from the model's own knowledge, and the page says so.

**The plan.** `/course plan` has the course's teacher propose the steps: each with a line on why the goal
needs it, the steps it needs first, and where in your material it is taught. It is made beside the
conversation (a minute or two with a lot of material) and then waits on the page: nothing is kept until
`/course accept`; `/course discard` throws it away. The core checks what the model proposes: a step
must come after the steps it needs, must name a real place in your material, and a need that another
need already implies is dropped. Material too large to read at once is planned in two levels: the plan
is made of units from the outline of your files, and `/course unit STEP` (the "Plan its steps" button)
plans one unit's own steps from its text.

**Also.** `/course` lists them; `/course open N`, `/course close`; `/course goal TEXT`;
`/course remove N` takes a file out; `/course delete N` deletes a course after a yes (your own files
stay where they are). The log records that a course was made or planned, with counts, never its goal,
titles or text.

**Export and import.** "Export the plan" on a course writes its plan into a folder you choose (`/course export
FOLDER`): a Markdown file to read and a JSON file with the exact plan, after a card that says what they hold.
The files name files and headings of your material, so for a course made from private notes the card says so;
what you do with them is your decision. "Import a plan" (`/course import FILE`) reads such a JSON file back, for
example after someone else reviewed and edited it. It is checked exactly like a plan of hers (real files and
headings only, needs only to earlier steps, the same limits) and shown as a proposal with what it would change;
nothing is kept until you accept it. A step keeps what is on record for it when its id stays the same. A step's
title is a short name (70 characters at most; a longer one is refused, never cut) and its topics go in `covers`. The
format is described in `docs/course-plan-format.md`.

A plan is long work: with a lot of material it takes a minute or two. While it is written, its units or steps
appear one by one in the plan column, greyed, with a count. It is given up on only when the model
has been silent for two minutes, or is still writing after ten (`ABEL_LLM_SILENCE_S` and `ABEL_LLM_LONG_CAP_S`
in the core's environment change these, in seconds). If the model is not in memory it is loaded first, and
that wait does not count. A plan that fails says why and offers "Try again".

## Rest

Rest mode: while you play, ABEL gives the graphics card back.

- **By herself.** When a window is fullscreen and the GPU is busy for about 20 seconds, she takes it that a game
  is running: the local model is unloaded (its video memory is what the game needs) and she rests. A film in
  fullscreen does not do this: the GPU stays calm. About 30 seconds after nothing is fullscreen any more she is
  back; the model returns with your next question.
- **Asking her something meanwhile.** The model stays unloaded. If you named a rest brain (`rest = "NAME"`
  under `[defaults]` in `brains.toml`), that brain answers in her place: a chat brain on another machine takes
  over the conversation, a cloud agent answers each question in her manner. Whether you are asked first is that
  brain's own `ask` setting (see `/guide brains`). Without a rest brain, your question is offered to the default
  cloud agent with its usual card, and on a no she tells you she is resting.
- **You decide.** `/rest on` rests now and until `/rest off`. `/rest off` wakes her; if she was wrong about a
  game, she then leaves that fullscreen window alone until it is gone. `/rest` says which it is.
- `/load NAME` still loads a model whenever you say so, resting or not.

## Memory

What ABEL remembers about you from one conversation to the next.

- "Remember that my cat is called Miso" or "I prefer short answers, remember that": she shows you the exact
  sentence she would keep and asks for a yes. Nothing is ever saved without that yes.
- "Forget that I have a cat" removes a fact, again after a yes. `/memory` lists everything she remembers with
  its number, and `/memory forget 3` removes fact 3 straight away.
- A fact is one short sentence (at most 200 characters), and she keeps at most 100 of them. Passwords, keys and
  tokens are refused; longer things belong in a note.
- The facts live in `~/.local/state/abel/memory.db` on this PC. They are shown to a brain on this PC with
  every question, so she knows them without being asked; a brain on another machine never gets them and
  cannot save any. `/reset` forgets the conversation, not the memory.
- **Earlier conversations.** When a conversation ends (`/reset`, a new message after more than an hour of
  silence, switching brains, or ABEL shutting down), the local model writes a note of a sentence or two
  about what you wanted and what came of it. The newest five are shown to it in later conversations, so she
  knows what you talked about last time. They appear in `/memory` as `c1`, `c2`, ...; `/memory forget c2`
  removes one. She keeps the last 50. The model itself decides whether a conversation is worth a note: small
  talk, jokes and playing around get none. No note is written when no model is loaded at that moment, for a
  conversation that read your local-only folders, or with a brain on another machine. A note is the model's
  own wording, so it can be imprecise: it is a reminder of the topic, not a record.
- This is separate from notes: a note is something you wanted written down in your notes file; a fact is
  something she should simply know about you.
- `/memory add TEXT` writes a fact yourself (one short line, no secrets); the panel's memory page has a line
  for it.

## Chats

Saved chats: conversations you chose to keep, sorted into folders, each with its own context.

- **Saving is your choice.** `/save` keeps the conversation you are in and every turn after it; `/save TITLE`
  names it. A conversation you do not save ends as always. A chat you start inside a folder
  (`/chats new FOLDER`) is saved from your first message: choosing the folder is choosing to keep it.
- **What is stored**: what you typed and what she answered, with the time, in a file only you can read.
  What is not stored: the contents of files she read, the confirmation cards, and anything shaped like a
  password or key, which is blanked in the stored copy.
- **Each chat keeps to itself.** A saved chat sees its own turns and its folder's instructions. It is given
  none of her notes about other conversations and leaves none. Facts you confirmed with "remember" are
  still her to use (on brains on this machine, as always).
- **Folders** have a one-word name and, if you like, their own instructions and their own brain:

  ```
  /folder add networking
  /folder instructions networking You are my networking teacher. Quiz me after each topic.
  /folder brain networking haiku-daily
  /chats new networking
  ```

  The instructions are added after her own rules. They shape how she helps; they cannot switch off a
  confirmation or open a private folder. A folder's brain must be one you chat with, not a cloud agent; one
  that is not on this machine asks before a chat is opened there, as its own settings say.
- **Continuing**: `/chats` lists them, `/chats open N` continues one. For a long chat she sends the model the
  recent part and keeps a summary of the older part.
- **Local-only chats.** A chat in which she read a local-only folder (your notes vault) is marked for good. It
  can only be continued on a brain on this machine, even if you move it into a folder that uses another.
- **Managing**: `/chats rename N TITLE`, `/chats move N FOLDER` (or `unsorted`), `/chats delete N sure` (for good: without `sure` it says which chat first),
  `/folder rename NAME NEW`, `/folder delete NAME` (its chats become unsorted). In the chat box, Enter on
  `/chats` or `/folder` offers all of this as choices, and deleting asks first there.
- Limits: 500 chats, 50 folders, 2,000 turns in one chat, 2,000 characters of instructions.

## Panel

ABEL is hidden until she is called. On the screen she is a small cloud of points in a top corner, and nothing of that
overlay ever takes the keyboard or a click: you type and click through it as if it were not there.

- **Showing and hiding her:** `abel show` (bind it to a key) brings her to her corner on the monitor you are
  using; the same key puts her away again. She also appears by herself for a notice, and while you talk to
  her by voice. `abel hide` only puts her away. `/corner` (or the BEHAVIOUR page) moves her to the other top
  corner.
- **Her colour** is the brain that answers: green for one on this machine, blue for a cloud brain, red for a
  brain you gave that colour (a brain's "Her colour with this brain" setting). While she speaks, she
  swells a little with every word; while she thinks, her points gather into a sphere whose layers turn; when
  something is wrong, they sink and dim. `/motion` makes each of these a still picture.
- **Her readout**, two small lines under the orb: processor, memory, graphics load and video memory.
- **Her card:** a notice ("Claude Code is done") appears on a card under her and stays, with her, until you
  put her away with the key. What you say to her by voice appears there too (what she heard, then her answer
  as she speaks), and for that she comes and goes by herself: 10 to 15 seconds after the answer she is gone
  again, unless she was already there to stay. A long answer is cut short on the card and is whole in the
  chat. When something needs your yes ("open the hyprland config"), the question is on the card with a Yes
  and a No button; after a spoken request you can also press the talk key and say "yes" or "no" (only those
  plain words count, only after the key). No answer in a minute and a half is a no. A question about sending
  something off the machine, or one too long for the card, is shown in the chat box in full, which then
  appears without taking the keyboard.
- **The chat line:** `abel chat` (a second key) opens the chat box under her and puts the cursor in it. This
  is the only time she takes the keyboard, and Esc gives it back. The box shows the newest few messages and
  puts itself away about a minute after you last used it.
- **Her window** (`abel app`, bind it to a key; Ctrl+M in the chat box does it too) is an ordinary window with your
  projects and their terminals at the left, the chosen terminal or a page in the middle, and the conversation
  at the right: see TERMINALS. Its colour follows the brain that answers. While it has the focus she is not on the
  desktop as well. The key again, and you are back where you were; nothing in it ends when it is closed.
- **One conversation, in one place:** in the chat box while that is open, else in the window. Half-typed text and
  an open question move along.
- **Text size:** Ctrl and + or - (or Ctrl and the mouse wheel over the conversation) makes the
  conversation's text larger or smaller; Ctrl+0 puts it back. It is remembered.
- **How she got there:** while she works, a card shows her thinking as it is written and each tool as it
  runs. When the answer is there it folds away above it ("How she got there · 4 s · 3 steps"); click it to
  read the steps. A tool step shows places (a folder, a file), never text such as a note or a message. The
  steps stay in the window for the newest 20 answers and are kept nowhere else. Switch it off on the
  Behaviour page ("Show how she got there").
- **Under an answer:** a small line with the model that wrote it, how long it took and how fast it wrote;
  with the pointer on the answer, a Copy button for the answer's text.
- **Quick actions:** the small buttons above the entry line are commands worth one click right now (load
  the model you used last, wake her, your saved chats, a new conversation). A button is its command, typed.
- **Pages.** Settings stand in groups. A setting is changed in place: a switch, a few choices side by side, cards to pick
  from, a slider, or a chip per item of a list (the × removes one, "+ add" and Enter adds one). Text and
  numbers you type are applied with Enter or the Apply button beside them. Every other change
  is made at once; a line says what was saved, with Undo for a few seconds. A setting with a small
  shield shows a card before it loosens something, and when you say no the page goes back to what it was. AFTER A RESTART:
  it counts when the voice service starts again. On the Brains page the brains are a list at the left, grouped by
  where they run: click one to see its settings, "Use this brain" switches to it.
- **Sections:** in her window, at the bottom of the list: a click, Ctrl+2 to Ctrl+6, or Ctrl+Tab (page by page); Ctrl+1, or
  the same button again, goes back to the terminals. The pages of a section are tabs in the bar at the top. ACTIVITY, beside the terminals: what she did on this
  machine, tool by tool, newest first. LIBRARY: your saved chats by folder (a click opens one; its ⋯, or the right button, moves or
  deletes it; a folder's ⋯ has its instructions and brain), and memory: the facts and conversation notes she keeps, with a
  filter, a line to add a fact and a Forget button on each. MODELS: every brain's settings, its key (set,
  never shown), add and remove; and the local models, load and unload. Under the local models are the model
  server's own defaults (temperature, idle unload, memory left free: `/server`) as sliders and switches,
  changed through the server's own interface and used from the next load. One marked DEFAULT is not set;
  Reset hands a value back to the server. DIRECT CHAT, the last page there, talks straight to the local
  model: no persona, no rules, no tools, no memory. The Sampling button on its top line opens its own sampling
  values and system text beside the conversation (`/direct`); it has its
  own conversation that is kept nowhere. Its thinking and its answer show while they are written; "Thinking
  effort" there sets how hard it thinks (off, low, medium, high, max). It never loads a model by itself: the Load and Unload buttons on its
  top line do (`/direct load NAME`, `/direct unload`), without changing which model her own brain uses. A "?"
  beside a setting explains it when the pointer rests on it. SERVER, between them, shows what the model server
  says about itself: speed, requests, the graphics card, and a map of the model's experts. SETTINGS: voice (how she sounds and
  listens), behaviour (how she addresses you, rest mode, her corner), privacy (private places, local-only
  folders, budgets, and what she may do without asking). LOG: the log of what she did, newest first,
  with today's spend (read-only), and about: services, keys, where the settings files are, and this guide.
  A button does exactly what its command does when typed, and a setting that loosens something still shows
  its card first. Buttons that remove something are pressed twice ("Sure?"). A button that needs a word
  from you (New folder, Instructions) asks for it right there.
- **Closing the chat box:** Esc, or a click on her. A question left open when you press Esc counts as "no"; opening,
  closing or leaving the window answers nothing.
- `abel panel` is another name for `abel app`; `abel panel open` and `abel panel close` do only the one thing, for scripts.
- While the window is open the core reports its state every two seconds; closed, nothing is sent.

## Terminals

ABEL can keep your shells for you, so that closing a window, or restarting her, does not end them. Her window
(`abel app`) shows them by project; a project is a folder you work in.

- **New project** asks for the folder and opens a shell in it. **+** beside a project opens another at once; the right
  button on the project has one with a name or a command to start with, and "Forget this project" once its terminals have ended (no file is touched).
- **The right button on a terminal** (or the Menu key, or Shift+F10): open it beside the one you see, rename it, move it to another
  project (it stays in the folder it runs in), another one like it, open its folder or copy the folder's path, close it. The ⋯ over
  a terminal has the same.
- **The right button in a terminal's screen:** copy, paste, split, rename, close, and "Ask ABEL about this" for the text you selected:
  it goes into the chat line, and nothing is sent before you press Enter. In a shell's program that uses the mouse itself, hold Shift; in an agent you need not: a drag selects, and it still gets your clicks and the wheel.
  A program wrote that text, not you, so for that request she asks before any change, also for what you set to "don't ask".
- **The mark beside a terminal:** a ring is a shell at its prompt, a full dot is a program at work, a dotted ring has ended. The words under
  its name say the same.
- **A terminal that ended** keeps its last screen. "Open again" starts it as it was and says what that will run.
- **Closing** one in which something still runs asks first. Closing the window ends nothing.
- **Split** shows two side by side, when there is room for 80 columns each.
- **Open in my own terminal** shows the same terminal in a window of your terminal program as well.
- **In other windows** lists terminals that are open elsewhere; a click goes there. A running program cannot be moved
  in here, but the **+** beside one opens a terminal here in the same folder (its project is made if there is none); that window stays
  as it is, for you to close. There is no **+** when one window program holds several shells: which folder is meant cannot be told.
- **Coding agents** have a list of their own: see AGENTS.
- **Pasting a picture** works in an agent's terminal only: see AGENTS.
- **Pasting several lines** shows the text first, because a shell may run each line as it lands.
- **Keys.** In a terminal every key goes to its program, and no key there answers a question of hers. Only these are the window's:

| Keys | |
|---|---|
| Ctrl+Shift+K | find a terminal, a page or a setting |
| Ctrl+Shift+J | the agent that has waited longest for your answer, else the next terminal that has ended since you looked |
| Ctrl+Shift+Space | to the chat line and back |
| Ctrl+Shift+D | two side by side, or one |
| Ctrl+Shift+B | show or fold the conversation |
| Ctrl+Shift+C, Ctrl+Shift+V | copy, paste |

- **On a narrow window** one thing is shown at a time, with "Projects" and "Chat" to go between them. When she asks you something
  while a terminal is shown, the button says so.
- **When ABEL's core is away** the list is dimmed and the terminals go on. They are shown again when she is back.

Without the window:

- `abel term` starts a shell in the folder you are in (`abel term FOLDER`: in that one) and shows it right there. The
  folder becomes a project if it is not one yet. Close the window whenever you like: the shell goes on. `exit` ends it.
- It does not start inside another tmux, or inside one of ABEL's own terminals.
- The shells live in a tmux server of their own (`systemctl --user status abel-terminals`), which starts with the
  first one. Your own tmux and its settings have nothing to do with it, and no key is taken from your programs.
- They outlive ABEL and her updates, but not your login: logging out or switching the machine off ends them. At most 24
  run at once, in at most 30 projects.
- From any terminal, without her: `tmux -N -S "$XDG_RUNTIME_DIR/abel/tmux.sock" attach` (add `-t =abel-t7` for a certain one, `ls` in
  place of `attach` to list them).
- No model can see, type into or start a terminal: there is no tool and no slash command for it. The log says
  that one was started, ended or typed in, and how much, never what.
- **Which shell:** the one of your account, or another under Settings, Behaviour, "Shell in her terminals"; it holds for terminals opened from then on.
  Choose **fish** for suggestions as you type (→ takes one, Tab lists what fits). An agent's PATH is read from that shell too.
- To show a terminal in your own terminal program ABEL takes the first she finds of ghostty, kitty, foot and alacritty. Name
  another in `policy.toml`, as the program and its option to run something:

```toml
[assistant]
terminal = ["ghostty", "-e"]
```

## Agents

Claude Code, Codex or Antigravity (`agy`) can run in a terminal of ABEL's window, at most three at once. It is your own program, in a sandbox
with a login of its own: sign in once per program, by code (a device code, or a code to paste), finishing it in your
own browser or on another device, since a browser sign-in opens in the agents' desktop with none of your accounts. ABEL starts it, shows what it is doing, and helps you write to it. She never answers its questions.

- **Start one:** the **+** beside a project, "Start an agent". The card asks which one and where:
  - **New branch** makes a second folder of the repository (a git worktree) under `~/.local/state/abel/worktrees`. **What is it for?** names it. "dark mode" makes `abel/dark-mode`. Left empty it is `abel/codex`, then `abel/codex-2` (`abel-...` where a branch is called `abel` already). Your folder stays as it is. It
    starts from your last commit, without changes you have not committed and without files git ignores; the card names both. `AGENTS.md` and `CLAUDE.md` are
    copied into it when git ignores them (and so can reach the agent's maker). ABEL never copies an ignored `.env` or `.claude`.
    At session start ABEL tells the agent to stay in that worktree on its assigned branch. If you ask for independent review first or
    give no delivery instructions, the agent should leave changes unstaged and uncommitted. A commit needs explicit authorisation
    from you or an applicable workflow policy you approved. Merging and pushing each need separate permission.
    These instructions cannot prevent a commit. Check **Files** before accepting the work.
  - **Existing worktree** lists the repository's linked checkouts, including ones with no terminal. Use **Refresh** after changes.
    Check the branch and destination. The agent can edit the files already there. Your staged changes stay separate and may block import.
    A checkout without a creation or adoption record needs your explicit **Adopt and start**. Only managed folders with an
    assigned `abel/…` or `abel-…` branch can use private Git here. Unavailable rows explain why.
  - **Project folder** lets the agent edit your real files. Git metadata is read-only here. You commit. One at a time.
  - A first prompt, if you like. The agent may ask first whether it can trust the folder: answer that in its terminal.
- **What it is doing** stands under its name, and under that the branch it works on: starting, working, **needs you** (it asks you something), your turn, stopped with an error, ended. This comes
  from its hooks (see SESSIONS); without them its terminal works all the same, but she cannot tell and you cannot send from the composer. "Not known" comes after
  a restart of ABEL, until the agent's next step. When one needs you and the window is not in front, her card has "Open the app".
- **Write a prompt with ABEL** (under its terminal): write roughly what you want. "Improve it" has the local model make a clear prompt of it, on this machine; "Back
  to my text" undoes that. Nothing goes to the agent before you click **Send**, and only when it is your turn. Right after a start without a first prompt, or
  after `/clear`, type the first one in its terminal.
- **A picture:** copy it, then Ctrl+V or Ctrl+Shift+V in the agent's terminal (or Paste with the right button). ABEL saves it in the agent's own home
  (`~/.local/state/abel/agent-homes`, under `pasted`; at most 5 MB, kept until you delete it) and puts its path in the agent's line. Nothing is sent before you press Enter.
- **Files** (the tab beside Terminals): which files an agent has changed since it began, with lines added and removed. A terminal of yours is listed too (one for each folder), with what is not committed in its folder: so an agent you typed into a shell shows there, with your own changes beside its.
- **When it has ended:** "Open again" goes on with its last conversation if it can. "Remove its folder" in the menu takes the folder of its branch away; the
  branch stays, for you to merge or delete. With work in it that is not committed she refuses; files that git ignores there are named first, because they go too. "Close" only
  takes it off the list: its folder stays, and she says where.
- **Antigravity** reports work, completion and errors. Its interactive CLI has no documented hook for a pending permission request.
  Check its terminal for questions even while ABEL says "working". Answer there. A first prompt or hand-off needs version 1.5.32 or newer (`agy update`).
  “Your turn” means the CLI reported a normal, idle stop. Check the work yourself. After a cancellation, a limit or an unconfirmed stop,
  the state is “not known”. Check the terminal and start the next turn there.
- **Recovering an Antigravity conversation.** "Open again" asks for the exact root conversation saved for that terminal.
  If the ID is missing or unusable, ABEL leaves the ended terminal and its folder in place. She cannot reconstruct the ID from the folder or date.
  To recover manually, start a separate protected Antigravity agent in the same folder without a first prompt. Use the CLI's `/resume` picker
  only if you can identify the exact conversation. Check it before sending anything. Keep the original row. A different root cannot replace its saved ID.
- **If the conversation changes in a live terminal**, ABEL blocks the composer, hand-offs and image paste for that launch.
  A confirmation or a restart of ABEL cannot lift the block. Check the terminal for any text already pasted. Exit Antigravity there,
  then choose "Open again" to request the original conversation. Verify it before continuing.
- **Git isolation.** A branch of its own has private Git metadata. Files shows private commits without importing them. Normal agent exit imports verified commits. For pending work, stop the agent and run `abel git-sync WORKTREE` from a trusted terminal. Check the branch and both commit IDs before typing `yes`. Use the protected shell in the desk for that worktree. End older agents before upgrading and run `abel git-review FOLDER` for existing projects.
- **After interruption** keep the folder and ABEL state. Wait for other Git jobs to finish. `abel git-sync WORKTREE` can finish an interrupted update, reconnect matching restored state, or follow a clean owner fast-forward. Check which action it offers. After reconnecting, run it again. A new agent must wait until private commits are synchronized. If staging, extra branches or tags, or diverging histories block the action, save both histories and all edits before resolving them.
  Leave `index.lock` and the index candidate in place. ABEL may need both to finish an interrupted import. Fix any disk space or permission problem and retry. If the lock is missing and ABEL cannot verify the index, preserve all copies for manual review.
- **What it may do** also depends on the CLI's permission questions. A protected agent sees the project and has network access. Because of how that is done, `sudo` does not work in an agent's terminal. A project in a folder you keep
  local (see PRIVACY) cannot be given to one, unless that brain's profile opens the folder.
- **Its commits** carry your git name and e-mail and go through your global git hooks (`core.hooksPath`), both read-only. What a hook reads outside
  its own folder may be unavailable in the guest. Keep private patterns beside the hooks directory in a dedicated scanner folder. Keep the final scan on your own push. ABEL accepts unconditional global includes. Conditional settings, required signing or setting `core.hooksPath` or `GIT_CONFIG_GLOBAL` to `/dev/null` can block a Git session.
  A file-only session gets no owner identity or Git hooks. A successful Git command alone cannot certify a scan.
- No model can start, see or write to an agent: there is no tool and no slash command for it. The log says that one was started and that a prompt was sent, with its length, never the text.
- **Windows an agent opens** (a browser, an app it is trying) appear on a screen of the agents' own that no monitor shows, never on yours and never with your
  keyboard. It is a `sway` with no monitor (install `sway`), started when an agent needs it and stopped a minute after the last one ended. The **Workspace** tab (beside
  Files, listed while there are windows) shows live pictures of them with what each agent is doing; "Close this window" asks one to close. Pictures are taken only while
  the tab is in front of you, and none on a timer with less motion. Without sway an agent can open no window at all, rather than open it on your screen.
- **Agents you start in a terminal of your own** go there too once your shell loads `contrib/shell/abel-agents.sh` (bash) or `abel-agents.fish`: their `claude`,
  `codex` and `agy` ask `abel screen` where windows go. Without ABEL running they start as before. Links an agent opens in a browser that is already running open
  there, as a tab of yours: agents are told to start their own.

Another program, or other options, go into `~/.config/abel/agents.toml`:

```toml
[claude]
program = "/opt/claude/bin/claude"   # a name on your PATH, or a full path

[mine]                               # one more agent
name = "My agent"
program = "my-agent"
prompt = ["--prompt"]                # what stands before a first prompt; leave it out when it takes none
kinds = ["build", "fix"]             # the kinds of objective it is offered (see PLANS); all five when left out
```

## Plans

A project can have a plan: one goal, split into objectives that you hand to agents one by one. It is the **Plan** tab beside
Terminals (or "Its plan" in a project's menu).

- **Make one:** write the goal, and what you want for the whole project if you like (how it should be built, what to avoid,
  anything every agent should know). That text is kept with the plan: every hand-off's brief carries it after the goal, and
  you change it with **The goal, and what you want…** in the plan's **⋯** menu. **Draft it with ABEL** has the local model
  propose objectives; it reads your goal and that text, the names at the top of the project's folder and the first 8 KB of its `README.md`, each under your rules
  for folders. Only the brain on this machine drafts, and not while she rests. Read the proposal, then **Use this plan** or
  **Discard**. **Write it myself** starts an empty one. A proposal is only for a project with no objectives yet.
- **An objective** has a title (a result somebody can check), a goal, what makes it done (one check a line, at most six), what it
  needs first, the whole it is part of, its kind (build, fix, review, research, write) and, if you like, the agent it is for, chosen from a list. At most
  40 in a plan, on two levels: a part has no parts. Its number (O3) is never used again in the project, also after the plan was
  thrown away.
- **What each one is at** stands beside it in words and a mark: not begun, waits for O2, Codex 1 works on it, **needs you**, ready
  for your check, stopped with an error, nobody on it (its agent is gone: **Take it back**), you are on it, blocked or cancelled
  with your reason, done. Only you change it: an agent saying it is finished is not read. **Mark done** when you have checked it.
- **Hand over** opens a card: who takes it (a new agent, or one that runs and waits for its next prompt), where a new one works,
  and the branch it begins from. When the work it builds on is done but not merged, the card offers to begin from that branch, or
  says what will be missing. Below that the **whole brief** stands, and you may change it: it is sent as it stands, at most
  8,000 characters, to the agent and so to its maker. Everything the card shows is checked again when you say yes; when the plan
  changed meanwhile it says so, and **Look again** keeps your edited brief.
- **One objective for each terminal.** To give a running agent the next one, mark its last one done or take it back first.
- **Changed since it was handed over:** after you edit an objective someone is on, **Tell the agent** opens the composer with the
  new brief, to send when it is its turn.
- Forgetting the project takes its plan. No model can read, change or hand over a plan: drafting gives a proposal and nothing
  else. The log says that the plan changed and that an objective was handed over, with the brief's length, never a title or a
  word of it.

## Settings

Three optional files in `~/.config/abel/` (`agents.toml` is a fourth: see AGENTS). All are read strictly: a mistake stops ABEL at start and
tells you what is wrong.

**`policy.toml`**: what she may touch.

```toml
[deny]                                    # nobody reads these
paths = ["~/Documents/private"]
names = ["*.secret"]

[local_only]                              # the local model may read these; the cloud never gets them
paths = ["~/Documents/Notes"]

[assistant]
notes_file = "~/Documents/Notes/ABEL notes.md"   # where "note that ..." goes
editable = ["~/Documents/Notes"]                     # where notes may be created and changed
address = "Creator"                                  # how she addresses you (optional; "Creator" when left out)
system_map = "~/Documents/system-map"                # documents about this PC, for "how is my PC set up?"
```

**`cloud.toml`**: money and the workspace.

```toml
[cloud]
currency = "EUR"                # what you see and type
usd_per_unit = 1.13             # US dollars for one unit of your currency (your own estimate)
budget_per_request = 0.50       # used when a brain has no budget of its own
budget_per_day = 2.00
workspace = "~/AbelWorkspace"
# allowed_domains = ["pypi.org", "github.com"]   # what workspace-mode commands may reach
# sandbox_allow_read = ["~/.cargo"]              # extra folders the sandbox may read (toolchains)
```

**`brains.toml`**: the models. See `/guide brains`.

After changing a file, start ABEL again.

### Doing things without asking

For a few low-risk actions you can switch the card off, in `policy.toml`:

```toml
[dont_ask]
add_reminder = true
open_app = true
```

Only these can be switched: `open_app`, `open_path`, `add_reminder`, `cancel_reminder`, `add_note`,
`remember`, `forget`. Opening a link, pushing, committing, editing your vault and anything sent to a cloud brain always ask;
writing another name in `[dont_ask]` is an error, not a wish she grants. With a switch on, the action's own
checks still run, it is logged as done without asking, and she tells you what she did.

One exception, on purpose: once she has used any tool in the same request (read a file, searched, looked
something up), she asks again, switch or no switch. What a file says must never be able to make a change by
itself. So "remind me in 20 minutes" just happens, and "read my todo and add what it says" shows a card.

One thing is stricter still: a brain that is not on this machine never acts without the card, because there
a model you trust less chooses the action. And opening a link cannot be switched at all: a link can carry
data out.

### Changing settings from the avatar

The avatar can list every setting and change one at a time (the panel's pages use this). A change that
widens what she or a brain may do or see shows a card with the value now and after; tightening does not ask.
The first time she rewrites a file you wrote by hand, your version is kept beside it as `NAME.toml.by-hand`
(your comments do not survive a rewrite), and the previous version is always kept as `NAME.toml.bak`.

## Problems

What to check when something does not work.

| What you see | What to do |
|---|---|
| "Could not reach the local model server" | Start the model server and load a model. Check the brain's `url` with `/brain`. |
| "Invalid policy file", "Invalid brains file", "Invalid cloud config" | The message names the key or value that is wrong. Fix the file and start again. |
| "That path is blocked by the privacy rules" | The file is on the denylist. That is on purpose; see `/guide privacy`. |
| "This conversation has read local-only notes" | Type `/reset` to start a fresh conversation, or send the task yourself with `/cloud`. |
| "That would go over today's cloud budget" | Wait until tomorrow, lower `--budget`, or raise `budget_per_day` in `cloud.toml`. |
| "I could not finish that within my step limit" | Ask something more specific, or send it to the cloud with `/cloud`. |
| A program opens nothing | The confirmation showed which program was used. A terminal program set as the default for a file type shows nothing; set another default application for that type. |
| She says she did something but no `·` line shows it | She did not do it. Only the `·` lines are what really happened. |
