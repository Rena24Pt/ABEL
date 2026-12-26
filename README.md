# ABEL

[![tests](https://github.com/Rena24Pt/ABEL/actions/workflows/tests.yml/badge.svg)](https://github.com/Rena24Pt/ABEL/actions/workflows/tests.yml)

**A.B.E.L.: Adaptive Bridge for Edge and Local models.** A personal AI system for the desktop: a local model
for everyday questions, cloud brains for the hard ones, typed tools instead of a shell, and security by design.
On the screen she is a quiet orb in a corner that appears when called and never gets in the way.

![ABEL's window: projects and their terminals at the left, a shell in the middle, and the conversation at the right](docs/screenshots/chat.png)

| | |
|---|---|
| ![The orb in its corner with four small rings and a notice card under it](docs/screenshots/orb.png) | **The orb.** Hidden until called by a key, a spoken command or a notice. It takes no keyboard focus and no clicks; its colour is the brain in use. |
| ![A lesson: the steps Predict, Explain and Check, a question, an answer, an explanation from the notes, and the course's plan beside it](docs/screenshots/lesson.png) | **Teaching.** A course from your own notes: she asks what you expect, explains, and checks. [More.](docs/features.md#teaching) |
| ![The listening pill: bars and the words heard so far](docs/screenshots/pill.png) | **Listening.** While the microphone is open, a pill shows the voice's level and the words as they form. |

<details>
<summary>More screenshots: settings and the model server page</summary>

![The Voice settings page: groups of settings with choices, sliders and switches](docs/screenshots/voice.png)

![The Server page: speed, requests, a map of the model's experts and tokens per request](docs/screenshots/server.png)

![The Hub page: a search of Hugging Face for model packs, each with its downloads, likes and whether it fits this machine](docs/screenshots/hub.png)

</details>

The screenshots show a test instance with made-up figures, made-up courses and scripted answers, not a real conversation. The Hub page shows a real search of the public site.

> **Status:** a personal project, built for and used daily on one machine (Arch Linux, Hyprland on Wayland,
> an NVIDIA GPU with 16 GB). It is published to be read: nothing is packaged, and the avatar needs a
> Wayland compositor with layer-shell. The core and its tests need no desktop.
>
> ABEL is the rework of this project's first form, Mr. Kiri (a sprite character that lived on the desktop):
> that state is the tag `kiri-v1`. The brain, the tools, the rules and the audit log stayed; the sprite body
> and its behaviour were replaced by the orb and a new chat window.

## What it does

- **Answers with typed tools.** Ask in plain words; a local model finds files, searches text, reads git, shows what
  uses the disk or memory, opens apps and links, keeps notes and reminders. Reading runs freely; anything that changes
  something asks first and shows exactly what will happen.
- **Git with a yes.** Commits only the files you mean, with your identity and trusted global hooks. Pushes only the current
  branch, never forced. See [Git isolation and upgrade instructions](docs/workflow/git-security.md).
- **Cloud brains when needed.** Claude Code or Codex take the hard tasks, read-only by default, inside a sandbox when
  they may write, with a budget, and only after a card that shows what leaves the machine. Trust is set per brain.
  Writable headless modes need a separate non-Git folder. Use a protected desk agent for project edits.
- **Teaching.** A course from your own notes and PDFs: a plan, lessons that ask, explain and check, practice, plain
  records of what you know, and a knowledge map.
- **Her window.** Projects, their shells, and coding agents (Claude Code, Codex) running sandboxed beside them, with
  their state, their changes and [named plans](docs/features.md#named-plans) to hand them work.
- **Voice.** Push-to-talk with local speech-to-text; answers in soft blips, a local voice or an online one.
- **Never in the way.** The orb takes no keyboard and no clicks, and uses about 1.5% of one core while shown.

All of it in detail: [**features**](docs/features.md). The full user guide: [`guide.md`](core/src/abel_core/guide.md).

## Security in short

The local model is treated as untrusted: it can be wrong, and what it reads can try to give it instructions. So the
design limits what it *can* do instead of trusting what it *will* do.

- **No shell.** It only picks typed tools; strict Pydantic models check every parameter, and the core builds the commands.
- **A permission engine.** `~/.ssh`, keyrings, browser profiles, `.env` files, private keys and more are never readable,
  checked after `realpath` and on the file actually opened.
- **Confirmation.** Anything above reading asks first, and never only because of something a file or page said.
- **What leaves the machine** is checked for secrets before you are asked, and costs a budget you set.
- **An audit log** of every request, tool call and decision, as metadata only.

The whole model: [**security**](docs/security-model.md). The rules: [`PRINCIPLES.md`](docs/PRINCIPLES.md). Every
decision and its reason: [`DECISIONS.md`](docs/DECISIONS.md). Reporting a problem: [`SECURITY.md`](SECURITY.md).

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

## Quick start

Needs [uv](https://docs.astral.sh/uv/), `fd`, `ripgrep` and a local OpenAI-compatible server with a model that calls
tools (built against [Basalt](https://github.com/jesdga95/basalt) and Qwen4-35B-A3B).

```bash
export ABEL_LLM_BASE_URL=http://127.0.0.1:8080/v1
cd core && uv sync && uv run python -m abel_core   # a dev terminal to try her in

# or the whole thing, each in its own terminal (Wayland with layer-shell for the avatar):
cd core && uv run python -m abel_core --serve
cd avatar && cargo run --release                    # then `abel show` or `abel app`
```

Everything else (the cloud brains, protected agents, the voice, settings): [**setup**](docs/setup.md).

## Tests

```bash
cd core && uv run pytest        # about 2,900 tests, no model server or cloud needed
cd voice && uv run pytest
cd avatar && cargo test
```

All three run on every push. Many of the core's tests are attacks: path traversal, symlinks into `~/.ssh`, option and
prompt injection, secrets in outgoing tasks. How a model is evaluated before it becomes her brain:
[setup](docs/setup.md#tests-and-evaluation).

## Roadmap

<details>
<summary>Built so far</summary>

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
| App mode | Her window with projects, their terminals and the coding agents in them, and multiple plans per project. Design: [`docs/app-mode-design.md`](docs/app-mode-design.md) | shells, agents and plans done |

</details>

The [orchestration roadmap](docs/plans/2026-12-22-orchestration.md) starts with offline Python fixtures. I accepted [Run recovery](docs/workflow/phase-a.md), [synthetic adapters](docs/workflow/phase-b.md) and [private artifact delivery through R2](docs/workflow/phase-c.md) for offline fixtures only. [Verification and independent review](docs/workflow/phase-d.md) awaits independent inspection. These experiments have no application entry point.

I added [task teams and the interface overhaul](docs/plans/2026-12-26-task-teams.md) to the roadmap. I want to follow each agent, select models and skills per task, and check a redesign against the features I already use. The pilot keeps its existing scope.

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
