# What ABEL can do

The [README](../README.md) is the short version; the full user guide is [`core/src/abel_core/guide.md`](../core/src/abel_core/guide.md).

## Ask in plain words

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

## Git, with a yes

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

## The cloud brain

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

## Teaching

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

![The knowledge map: a course as a galaxy, what is known lit in green along its arm, the current step in white, what is ahead as small rings, a step to repair ringed in amber](screenshots/map.png)

The model words the lessons; the core decides what comes next, so a small local model cannot lose the thread.
The local brain teaches by default and nothing leaves the machine. A course can be given to a cloud brain, for
everything or **for the plans only**, after a card that says what it will be sent; a course with local-only
material cannot. Design: [`docs/teaching-mode-design.md`](teaching-mode-design.md). The idea comes from
[LearnHarness](https://github.com/amosblomqvist/learnharness) (AGPL-3.0; ideas only, no code or prompts).

## More than a chat

- **Memory** you can read and edit: short facts about you, and a note of a sentence or two per conversation,
  in a local SQLite file, shown only to a brain on this machine.
- **Saved chats** in folders that carry their own instructions and brain.
- **Reminders and notices:** `abel notify "..."` lets your scripts speak through her.
- **Rest mode:** when a game starts, the local model is unloaded to free the GPU and a brain you named
  answers meanwhile.
- **Coding-agent sessions.** Claude Code, Codex and Antigravity report their activity through hooks.
  Claude Code and Codex can also tell her when they need your OK.
- **Images** to a brain that can look at them (paste or `/attach`), checked by the same permission engine.
- **A direct chat** with the local model: no persona, no tools, nothing added.

## Her window: projects, terminals and agents

`abel app` opens her window: projects at the left, their terminals in the middle, the conversation at the right. The shells (needs
`tmux`) live in a tmux server of their own: they outlive the window and ABEL herself, and no model has any way to them. `abel term`
starts one from any terminal.

Claude Code, Codex and Antigravity can run in those terminals too, each in a git worktree of its own if you like.
Choose **New branch**, **Existing worktree** or **Project folder** on the project's Start card.
The [worktree picker](workflow/git-security.md#choosing-an-existing-worktree) finds linked checkouts even without a terminal or plan.
This [Start card example](screenshots/worktree-picker.png) shows a modified checkout awaiting adoption and a second one already in use.
The list shows each agent's last reported state. Check Antigravity's terminal for permission questions even while it says **working**.
**Open again** needs the exact saved Antigravity conversation ID. If it is missing, ABEL keeps the old terminal and explains how to recover manually.
Files shows what each has changed. A prompt can be written with the local model's help. It is sent by your click and only
when the agent waits for one. She never answers an agent's questions.

The list at the left can be grouped by **worktree** or by **plan**, or stay flat: the button over it changes that. A worktree has the name of
the objective it is for, and a right-click on any line offers what can be done there: a shell or another agent in the same worktree, its
changed files and commits, its objective and plan, its branch and path to copy. Folded groups still count who needs you, and the search finds a project,
a branch, an objective or a terminal. Grouping only changes the picture: no folder is moved and no agent is stopped.

How they run sandboxed: [setup](setup.md#protected-agents) and [security](security-model.md).

![Three coding agents in her window: one needs an answer, one is working, and a prompt for the third is being written](screenshots/agents.png)

### Named plans

In **Plan**, the header names the project and the plan, with how much is done and, while there are any, the
agents that are open. Press the plan's name to change plan: type part of a name and press Enter for the first
match, or go through them with the arrows. Counts leave out cancelled objectives and objectives with parts.
The selection survives a restart.

**New plan** stands under the list of plans. What can be done with the plan you are in is in the menu at the end
of the header (**⋯**).

- **New plan** starts empty. **Rename** changes only the name. **Duplicate** copies the goal, instructions,
  objectives, checks and links. Work starts pending with no agent, branch, terminal or completion history.
- Several plans can be active. Switching plans leaves agents running. Their terminal buttons take you
  back to their own objectives. The map and list remember your place while the tab lives.
- **Pause** prevents new work. You can finish current objectives. Use **Complete** once
  every objective is done or cancelled. **Resume** reopens either state.
- **Archive** keeps a read-only plan. Choose **Show archived** under the list of plans, pick one and use **Restore**.
  Archive and delete ask first. Finish or take back work and discard any draft first. Close the plan’s
  agents before deleting it. **Delete** permanently removes the plan and its history. Files, branches,
  worktrees and terminal records stay in place. Deleting the last plan leaves an empty Main.

Existing plans open as **Main**. See [migration and recovery](app-mode-design.md#desk-database-upgrade-and-recovery).

The goal stands under the header, with the instructions folded away until you open them; the pen edits both.
**Map** and **List** show the same objectives. On the map a white station is done, a bright ring can begin, a dim one
waits for others, a red one is blocked or stopped, and agents are trains. Point at a station for a preview, or choose it for
its description, its checks and what it hangs on, where each linked objective can be pressed. The checks have no ticks:
nobody has said which of them hold.

Each plan has one goal split into objectives, each with what makes it done and what it needs first. The local model may
draft one from your goal and the project's README; you read it before it is yours. **Hand over** shows the whole brief an agent will
get, who can take it and which branch it begins from, and checks all of it again at your yes. Only you mark an objective done. No model
has any way to a plan, a hand-off or a terminal. Which agent is offered which kind of work is `kinds` in `~/.config/abel/agents.toml`.

![A project's plan as lines of light: objectives as stations on coloured lines that meet at the goal, agents as small trains on them, one waiting in amber, and the chosen objective beside it with its checks and its next step](screenshots/plan.png)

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
  a backup) and the server restarted, each after its own confirmation. Design: [`docs/model-hub-design.md`](model-hub-design.md).

Run it by hand: `cd avatar && cargo run --release -- --show`. Tests: `cargo test`.

## Voice

The voice is a third small program, [`voice/`](../voice/) (Python, its own environment). It decides nothing: what it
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
