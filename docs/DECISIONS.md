# Decisions

The project's decisions, with date and reason. The security principles they refer to are in [`PRINCIPLES.md`](PRINCIPLES.md).

| Date | Decision | Why |
|---|---|---|
| 2026-11-24 | Core in Python, avatar in Rust | Python: AI ecosystem and fast iteration (latency is the model's, not the code's). Rust: smooth UI, single binary, learning |
| 2026-11-24 | Phase 1 desktop only | Keep it simple; remote/laptop later |
| 2026-11-24 | Local model for simple tasks, Claude Code for hard ones | Local models on 16 GB are fast but get facts and complex tasks wrong |
| 2026-11-24 | Typed tools, no free shell | Security: the model can err, but only within what it's allowed to do |
| 2026-11-24 | Character: Mr. Kiri v1 (TV head, angular graphic face, white suit, "ON AIR" tie) | Design chosen by me from several generations; more adult and original than sketch v0.1 |
| 2026-11-24 | Animation: 2D sprite strips (desktop-pet format) + face/screen/tie by code over key colours | 3D dropped; avoids drawing every animation several times |
| 2026-11-25 | Model server: PolyStrata + Inkling 2 Mini (LM Studio as alternative) | 70 tok/s vs 8–10 tok/s on LM Studio with the same model, thanks to the GPU expert cache |
| 2026-11-27 | Project language: English (program, docs, code and conversation with agents) | My choice; also better for a public GitHub portfolio |
| 2026-11-27 | Vision restated: a living desktop companion with a real agent brain (local for basic tasks, cloud for medium and hard ones); capri-desktop added as inspiration | My goal; the first plan docs were AI-written and gave the companion and the cloud agent too little weight |
| 2026-11-27 | Roadmap after phase 1: cloud brain (with a small eval), avatar, behaviour engine, memory + personality, proactive messages, rest mode, voice, change tools + cloud stage 2, Claude Code body mode; Discord calls later | My choices after comparing the plan with capri-syn and capri-desktop |
| 2026-11-27 | The cloud agent's power grows in stages; requests reach it two ways (the local model proposes, or the user sends with `/cloud`) | A real agent for harder tasks, without giving up confirmation and least privilege |
| 2026-11-27 | Mr. Kiri must act as a good, reliable personal assistant: everyday `change` tools (git, opening things, notes, vault edits on request) come right after phase 2, and the principles are reworded so they shape how he acts instead of blocking everyday tasks | My direction: "something that helps me daily"; typed tools, confirmation and the audit log make this manageable |
| 2026-11-27 | The Obsidian vault becomes readable by the local model (local-only), editable on the owner's request; cloud brains get it only when the owner shares it | I study from my notes and struggle to find things in them |
| 2026-11-27 | Every brain gets its own profile (settings and permissions), including future API models and self-hosted remote models | Models differ in what they are good at and in how far they are trusted |
| 2026-11-24 | Provisional Python package name `kiri_core` | The project name is still open; easy to rename |
| 2026-11-24 | Phase 0 tests use a local fake server | They run without a model server or GPU, so they work in CI |
| 2026-11-27 | Everything in English (program, docs, code, agent conversation) | My choice; public portfolio |
| 2026-11-27 | Tool calls go through the OpenAI `tools` parameter with `tool_choice="auto"`; every call is still validated with Pydantic before it runs | Step 0 probe (see below): PolyStrata constrains tool-call arguments to the JSON schema, but that is the server's behaviour, not a guarantee (LM Studio or a later version may differ), so validation in the core stays the real check |
| 2026-11-27 | Schema constraints (enums, limits) are for usability; the security boundary is the permission engine | The model obeys the schema, but paths are free strings: only `permissions.py` decides what may be read |
| 2026-11-27 | Never `tool_choice="required"` | When forced, the model invents arguments (`name: "*"`) instead of declining |
| 2026-11-27 | The agent loop handles several tool calls in one model turn | The model sometimes returns two calls at once |
| 2026-11-27 | What the model *says* it did is not trusted; the audit log and tool results are the record of what happened | Asked to call a tool that does not exist, the model could not call it but replied "I'm proceeding with the deletion" |
| 2026-11-27 | Phase 1 policy: hidden files under `~` are readable (minus the denylist); `.obsidian/` folders denied by default; personal deny paths in a local config file outside the repo; audit log at `$XDG_STATE_HOME/kiri/audit.jsonl`, no rotation yet | My answers to the phase 1 plan; `~/.config` is the main use case; `.obsidian/` holds sync credentials; personal paths must not be in a public repo |
| 2026-11-27 | Permission engine: built-in allow roots and denylist live in `permissions.py`; the local `policy.toml` can only add deny rules; a broken or unknown-key config stops the core | Weakening the rules must take a reviewed commit, not a config edit; a typo must never silently drop a deny rule |
| 2026-11-27 | Paths are checked twice: as written (step by step, so passing through a denied folder is denied) and after `realpath` | Catches both `..` tricks and symlinks; denial messages don't say which rule matched, so the denylist can't be mapped out by probing |
| 2026-11-27 | File tools open paths with `O_NOFOLLOW` + `O_NONBLOCK`, verify the opened file via `/proc/self/fd`, then use only the descriptor; `list_dir` leaves denied entries out entirely; `change` tools fail closed until phase 6 | Closes the gap between permission check and open (symlink swaps), FIFOs can't hang the core, and the model can't learn the names of private files |
| 2026-11-27 | `find_files`/`search_text` run fd/rg from inside the checked folder on `.`, with a minimal environment, `--` before user text, literal matching, no symlink following, and denied paths/names as excludes; every printed path is permission-checked again | Excludes keep the tools out of private folders (and fast), but the per-result check is the guarantee; anchored excludes only work relative to the working folder (tested: `rg -g '!/x'` is ignored with an absolute search path) |
| 2026-11-27 | Search output is streamed with a wall-clock timeout, a 4 MB output cap and a result cap; the process group is killed as soon as one is hit; a timeout returns partial results flagged `timed_out` | One broad search must not block the core or fill memory; partial results are still useful |
| 2026-11-27 | `~/.cache` denied by default | Browser and app caches and login tokens (librespot's credentials live there); rarely useful for the user's questions. My approval |
| 2026-11-27 | Audit log: one `O_APPEND` JSON line per event, opened per event with `O_NOFOLLOW` + `O_NONBLOCK`, mode 600 in a 700 folder; `call_tool` checks the log is writable before the tool runs; tool calls log the tool's `audit` summary, never its `data`; replies log their length only | Nothing runs unlogged; a symlink or FIFO planted at the log path can neither redirect it nor freeze the core (the FIFO hang was found by a test); replies can quote files the model read, so their text is not kept |
| 2026-11-27 | Agent loop: at most 6 rounds (the last one offers no tools, so the model must answer), 3 tool calls per round (extra calls are answered with an error, never run), 48K characters of tool results per request; only questions and final answers are kept as history | Bounds every request and keeps it inside the 32K-token context; every `tool_call_id` must get an answer or the API rejects the history |
| 2026-11-27 | Tool results go back to the model as JSON with an "untrusted data" note; errors go back the same way so the model can recover | JSON escaping means file contents cannot break out of the tool message; the system prompt says tool results are data, not instructions |
| 2026-11-27 | `read_file` default limit lowered from 256 KB to 32 KB | 256 KB is about 64K tokens, twice the model's context; 32 KB still fits typical configs (hyprland.lua is 16 KB) |
| 2026-11-27 | Live model tests are opt-in (`KIRI_LIVE_TESTS=1`) | A plain `pytest` must not load the GPU or depend on what the model says that day |
| 2026-11-27 | Dev terminal shows the tool calls that actually ran (from the agent's record) under each answer, and escapes control characters in everything it prints | The model's text is not evidence of what happened; model output can carry escape sequences from files it read (OSC 52 clipboard writes, screen rewrites) |
| 2026-11-27 | One-shot `python -m kiri_core "..."` now goes through the agent and tools (phase 0 used a plain prompt) | One code path for both modes; exit codes 0 ok, 1 request failed, 2 bad configuration |
| 2026-11-27 | Tests run with `XDG_STATE_HOME`/`XDG_CONFIG_HOME` pointed at a temporary folder (autouse fixture) | No test may write to the real audit log or read the real policy file |
| 2026-11-27 | Vision and roadmap revised after phase 1 (living companion, staged cloud agent, new phases 2-10) | See the roadmap in the README |
| 2026-11-27 | Cloud agent modes, chosen per request: **read-only** (default), **workspace** (write, run code, web; sandboxed), **full** (unsandboxed, each risky step approved through the avatar; phase 9) | The cloud model should work like a normal cloud agent, without combining private data, untrusted content and a way to send data out in one unsupervised run |
| 2026-11-27 | Workspace mode network: the agent's web tools work; commands it runs can only reach an allowlist of domains | Web research and package installs stay possible; an injected page cannot make a command send data to an arbitrary host |
| 2026-11-27 | Cloud model and budget are chosen per request (defaults in a local config file); a daily budget is enforced by Kiri from its own audit log | My choice; Claude Code's own cap is checked between turns and can overshoot by one turn |
| 2026-11-27 | Only the task text is sent to the cloud, not the conversation | What the user approves in the confirmation is exactly what leaves the machine |
| 2026-11-27 | Cloud backends sit behind a small interface; Claude Code (subscription login) is the first, other providers may follow | I want to be able to use other providers' models later |
| 2026-11-27 | Claude Code is always run with `--safe-mode`, `--strict-mcp-config`, `--permission-prompts none`, an explicit `--tools` list, stdin from `/dev/null` and an allowlisted environment | Probe below: without safe mode the run loads the user's hooks, plugins, skills, CLAUDE.md and claude.ai connector tools, even with `--tools` set |
| 2026-11-27 | Confirmation framework: `cloud`-level tools describe themselves, the registry asks a `Confirmer`, and only a literal `True` runs the tool; no confirmer, any other answer or a crashing confirmer mean No; a tool's own pre-checks run before the user is asked; `change` tools never run, whatever the answer, until phase 9; question and answer are both audited | Fail closed at every step; the user is never asked to approve something that would be refused anyway; the audit log shows exactly what was approved |
| 2026-11-27 | Cloud tasks reach Claude Code on stdin, never as an argument | Arguments are visible to other processes (`ps`) and a leading `-` could be read as an option; verified to work with `claude -p` |
| 2026-11-27 | A cloud request is refused when a denied folder inside an approved folder cannot be written as a Claude Code deny rule | Running without the rule would expose the private folder; refusing asks the user to share something narrower |
| 2026-11-27 | Cloud settings live in `~/.config/kiri/cloud.toml` (default model, budgets, timeout, workspace), parsed as strictly as the policy file | A typo must not silently change a budget or a model |
| 2026-11-27 | Both routes to the cloud share one `CloudService`: the model's `escalate_to_cloud(task, reason, folders)` and the user's `/cloud` (which also takes model, budget and new-session); the `/cloud` tool lives in a separate registry that is never offered to the model | The local model must not choose the cloud model, the budget or the mode; one code path for checks, confirmation and audit |
| 2026-11-27 | A cloud answer is returned to the user as it is (marked as from the cloud); the local model does not rewrite it. Only a shortened copy is kept as conversation history | The stronger model's answer should not be degraded by the weaker one; long answers would fill the local context |
| 2026-11-27 | The daily cloud budget is computed from the audit log's `cloud_run` events (estimated cost, failed runs included) | One source of truth; a failed or over-budget run still spent something |
| 2026-11-27 | Guidance to the local model: call `escalate_to_cloud` directly, do not ask in text first | Live run: told to "propose" escalation, the model asked in plain text, so the user was asked twice |
| 2026-11-27 | On its last round the agent adds a step-limit note (answer with what you have, no more tools); a reply containing chat-template tokens (`<\|...\|>`) is a `bad_reply`, never shown | Live run: with no tools offered on the last round, the model wrote its tool call as text and that markup was shown as the answer |
| 2026-11-27 | Amounts are shown and configured in the user's currency (`currency`, `usd_per_unit` in `cloud.toml`); internally and towards Claude Code everything stays in US dollars | I work in euros; Claude Code reports and caps in dollars. The rate is a setting, not fetched: the core has no network access of its own, and the costs are estimates anyway |
| 2026-11-27 | Workspace mode: one workspace folder and no extra read folders; the sandbox hides the whole home folder (`denyRead`) and re-allows only the workspace (plus `sandbox_allow_read` toolchain folders that pass the permission engine); commands reach only `allowed_domains`; `failIfUnavailable` on, unsandboxed commands off | Claude Code makes `--add-dir` folders writable in the sandbox, so sharing one would grant write access; sandbox reads are open by default, so hiding home beats a denylist |
| 2026-11-27 | Only the user can choose workspace mode (`/cloud --mode workspace`); the model's `escalate_to_cloud` is always read-only | Granting write and run access is the user's decision, never the local model's |
| 2026-11-27 | Each cloud mode keeps its own conversation | Claude Code stores sessions per working folder, and the two modes run in different folders |
| 2026-11-27 | Direction after phase 2: a daily-assistant phase (2b) and brain profiles (2c) before the avatar; security principles reworded (see `PRINCIPLES.md` and the roadmap in the README) | My wishes: everyday requests in plain words, git push, vault access, model choice |
| 2026-11-27 | The vault stays denied in the local policy until the local-only rule exists in code | Making it readable today would also let the model propose it to the cloud; the rule and the policy change ship together in phase 2b |
| 2026-11-28 | The evaluation (`eval/cases.jsonl`, `python -m kiri_core.evaluation`) runs everyday requests through the whole agent on a fresh fixture home per case, never sends anything to the cloud, and is how a new local model is checked | The agent, not just the model, is what the user talks to; a fixture keeps the real home out and makes reports safe to commit |
| 2026-11-28 | The eval tests escalation in both directions: a 3-file project must be reviewed locally, a 24-module one must be handed to the cloud | First version expected escalation for a 3-file review; the model rightly did it itself, so the cases were wrong, not the model |
| 2026-11-28 | At the step limit the only tool left is `escalate_to_cloud` (when a cloud brain exists); if that is declined, one last turn without tools | Eval: asked up front, the model proposed escalation in 5 of 9 runs and otherwise stopped with an honest partial answer; with this change, 8 of 9 |
| 2026-11-28 | Local-only folders (`[local_only] paths` in `policy.toml`): readable by the local model; the model cannot propose one to the cloud, the user can share one with `/cloud --folder`; inside a shared parent folder they are shielded with deny rules | The notes vault should be searchable every day without ever leaving the machine by accident |
| 2026-11-28 | Once any tool result came from a local-only folder, the model cannot escalate for the rest of the conversation (until `/reset`); the user's own `/cloud` still works | The notes are then in the conversation (tool results, earlier answers kept as history) and could leave inside a task text the model writes |
| 2026-11-28 | `/model` lists, switches and unloads local models through PolyStrata's `/api/models` routes, and falls back to the plain `/v1/models` list (select by name) on other servers; only the user can switch, and a name is sent only if the server listed it | I want to choose the local model from Mr. Kiri; tested against the real server (unload 1 s, load 8 s, foreign `Origin` refused) |
| 2026-11-28 | The LLM client names the model the server reports as loaded, not the first one listed | With several models installed the first listed is not necessarily the one in memory |
| 2026-11-28 | `change` tools run through the same describe-then-confirm flow as cloud tools; no "don't ask" settings yet | One mechanism, already tested; a setting is added when a tool proves both harmless and annoying |
| 2026-11-28 | "This repo" is the user's current folder, set with `/cd` and told to the model in the system prompt; the model never sets it | The model must not choose where change tools act; later the avatar takes it from the active window |
| 2026-11-28 | Git reads run with `core.fsmonitor=false`, `--no-ext-diff`, `--no-textconv` and a small environment | A repository's config can name programs for git to run; tested: without these a planted script runs on `git status` and `git diff` |
| 2026-11-28 | `git_commit`: named files only (`--only`, never folders), message on stdin, the user's configured identity, hooks on; `git_push`: current branch, explicit refspec without `+`, `--receive-pack` pinned, ssh in batch mode, hooks on; both list the hooks that will run in the confirmation | The everyday commit and push, without the ways they go wrong: sweeping in staged files, force-pushing, skipping the user's checks |
| 2026-11-28 | The receiving program of a push is pinned with `git push --receive-pack=`, not `-c remote.X.receivepack=` | Tested: git keeps the first configured value of that key and reads the repository's config before `-c`, so `-c` does not override it |
| 2026-11-28 | Opening things asks first: `open_path` (default application, never launcher files), `open_url` (`http`/`https` only, no credentials in the address, site shown in ASCII), `open_app` (installed desktop entries only, by name; the command shown is the entry's own). No "don't ask" setting yet | "Open my config", "open that site" and "start the browser" are everyday requests; opening a launcher file or a crafted link is running a command or sending data |
| 2026-11-28 | Tools whose arguments leave the machine carry `sends_out`; they are refused once the conversation has read a local-only folder (cloud escalation, links) | A link's address can carry notes out exactly like a cloud task; one rule instead of a special case per tool |
| 2026-11-28 | Apps are started through the session's own launcher (`uwsm app --` when present, else `gio launch`) with the desktop session's environment only; the confirmation warns when a file's default program needs a terminal | The app becomes a proper session unit; a terminal editor as the default handler would otherwise open nothing visible |
| 2026-11-28 | `system_map` reads a configured folder of documents about the machine through its own narrow tool: a fixed set of Markdown documents, no symlinks, nothing else in the folder; the folder may sit in a place the permission engine denies and stays denied to every other tool | I keep a maintained description of the machine in a denied location; answering "which audio stack do I use?" from it beats guessing, without opening that location in general |
| 2026-11-28 | Results of `system_map` are local-only (`ToolResult.local_only`): afterwards the model cannot send the conversation out | The map is full of details about one machine; same rule as the notes vault |
| 2026-11-28 | `system_status` reads `/proc` and the standard library; the only program it runs is `nvidia-smi` | Live numbers without a general "run a command" tool |
| 2026-11-28 | `add_note` appends a dated line to one configured file (Markdown or text), after a confirmation showing the exact text; control characters are removed and the opened file is verified | The first tool that writes a file is kept as narrow as possible: one file, append only |
| 2026-11-28 | Reminders become their own step, on persistent systemd user timers | A one-off timer is lost on reboot or logout, and a reminder that may not fire is worse than none |
| 2026-11-28 | Reminders: one JSON file plus a persistent systemd user timer and service per reminder, built from a fixed template; the text stays in the JSON file; the notification goes over D-Bus with `busctl`; a fired reminder removes its own units | Survives reboot and logout (`Persistent=true` fires a missed one at the next login); nothing the model writes can become part of a unit; no extra package needed |
| 2026-11-28 | The model gives a reminder's time as fields (clock time, optional date, or minutes from now) and is told the current date and time; the confirmation shows the resulting day and time | Local models do not know what day it is and are unreliable with dates; a wrong guess is visible before anything is scheduled |
| 2026-11-28 | `write_note` and `replace_in_note` work only inside folders listed as `editable` in the local policy, on `.md`/`.txt` files; create never overwrites (exclusive create), a replacement must match exactly once, and the old note is copied to the state folder first | The notes vault is edited only on request, in the narrowest way that is still useful, and every change can be undone |
| 2026-11-28 | The eval covers every phase 2b tool with a larger fixture (git repository, local-only vault, system map, fake apps and scheduler) and two more expectations: `asks_for` and `asks_nothing`; every confirmation is declined | Measures whether the model asks for the right action without ever doing it |
| 2026-11-28 | Brain profiles in `brains.toml`: named brains of kind `tools` (an OpenAI-compatible server using the typed tools) or `claude-code` (the cloud agent), each with its own address, model, timeout and tool groups; without the file, one local brain from the environment variables | I want per-model settings and permissions and to choose the model; old setups keep working |
| 2026-11-28 | Tool groups (`files`, `git`, `open`, `system`, `notes`, `reminders`, `cloud`) limit what a brain is offered | A weaker or less trusted model can be given less; a tool that is not offered cannot be called |
| 2026-11-28 | A brain is local only if its address is this machine; an address on another host must be declared `location = "remote"`, and remote brains cannot be chosen until their data rules exist | Calling a remote model "local" would send file contents off the machine under the local rules |
| 2026-11-28 | Switching the chat brain starts a new conversation | What one brain was told is not handed to the next, which may be allowed less |
| 2026-11-28 | Cloud brains carry their own model, allowed modes, budget (in the user's currency) and time limit; `/cloud --brain NAME` picks one, the local model's escalations use the default one, and an explicit `--model` or `--budget` still wins for one request | Different cloud models are trusted and priced differently; a strong, expensive one can be kept read-only |
| 2026-11-28 | One cloud conversation per brain and mode | Two brains should not continue each other's conversation |
| 2026-11-28 | One user guide, `guide.md` inside the package, shown by `/guide` and linked from the README; tests check that every command, tool group and settings file is covered | I asked for a tutorial both as Markdown and inside Mr. Kiri; one text cannot drift from itself |
| 2026-11-28 | `/brain add` writes a new brain into `brains.toml`: it asks questions, shows the entry, and appends it only after a yes. The entry is rendered with escaped strings, appended to the file as it is, and the whole result is read back by the strict parser (and must contain exactly one more brain) before anything is written; the file is replaced in one step, mode 600 | I want to create brains without hand-writing TOML; a brain that could not be loaded must never be written, and typed text must not be able to add settings of its own |
| 2026-11-28 | A remote `tools` brain works under an off-machine policy: local-only folders become denied folders, the system map and notes inside local-only folders are not offered; choosing it needs a confirmation (address, encrypted or not) and only a literal yes approves; the program always starts on a brain on this machine | Principle 10: a self-hosted remote model acts like the local one but counts as off-machine for data. Making the folders denied reuses the permission engine, so every tool obeys it without changes |
| 2026-11-28 | Secret-shaped text is not sent to a remote brain: a user message containing one is refused, and a tool result containing one is withheld (logged as `result_withheld` with the rule names only) | The same outgoing check the cloud route has; the denylist covers known secret files, this covers secrets in ordinary files |
| 2026-11-28 | "This machine" means the name `localhost` or a loopback address, parsed as an address; a hostname that merely starts with `127.` is remote | Found while reviewing step 1: a prefix test would have treated such a name as local |
| 2026-11-28 | Not done on purpose: API keys for remote servers, and a per-brain switch to share local-only folders with a remote brain | Both are my decisions (where keys are stored; whether notes may leave the machine) |
| 2026-11-28 | API keys live in `keys.toml` (mode 600, owner-only, not a link, or it is refused), separate from `brains.toml`, which only names a key. `/brain key NAME` reads the key hidden; a key on the command line is refused. The key is never printed, logged or put in an error | The brains file can be shown or shared without a secret in it; I chose model providers that need keys |
| 2026-11-28 | A remote brain with a key must use `https` and name its model; the model client no longer follows redirects | A key over plain http can be read on the way; a provider without a named model would pick an arbitrary (possibly expensive) one; a redirect would carry the conversation to an address the user never confirmed |
| 2026-11-28 | Priced brains: a `tools` brain can carry prices in US dollars per million tokens. Each model call's cost is computed from the reported token counts (estimated from the text when the server reports none, never counted as free) and logged on the `model_call` event; the daily budget is one total for cloud runs and priced brains; a per-request budget is checked before every call | I will use models billed per token; an agent loop makes several calls per request, so cost has to be capped by the program, not by habit |
| 2026-11-28 | The stronger model is reached directly as a remote brain (a provider's OpenAI-compatible API), not through another agent framework on a server | Two agent loops stacked would bypass the typed tools; my longer-term aim is for Mr. Kiri itself to be the agent, later also on a home server with cloud models only |
| 2026-11-28 | IPC version 1: a Unix socket `$XDG_RUNTIME_DIR/kiri.sock` (mode 600, peer user id checked, no fallback to a shared folder), one JSON object per line (max 64 KB), strict message models, one avatar at a time; started with `--serve` | The avatar only presents; every message from it is validated in the core. Standard library only, no new dependency |
| 2026-11-28 | A confirmation over IPC is approved only by a `confirm_response` with the open request's id and a literal `true`; a timeout (5 min), a hang-up, another id or any other message is a no and is not queued; with no avatar connected the confirmer denies everything | The same rule as the terminal (only a real yes), made robust against a buggy or replaced avatar |
| 2026-11-28 | The server replaces a stale socket file only if it is a socket owned by the user and nobody answers on it; a live one means another core is running and startup stops; SIGTERM ends as cleanly as Ctrl-C | Never delete a file that is not provably our leftover; clean stop for a future systemd unit |
| 2026-11-28 | Avatar window library: GTK4 with gtk4-layer-shell (crates `gtk4` 0.11, `gtk4-layer-shell` 0.9), plus `serde`/`serde_json` for the clips file and, later, the IPC messages | Ready-made text entry and buttons for the chat box and prompts, layer-shell out of the box, system libraries already present. smithay-client-toolkit would mean writing text editing by hand; iced's layer-shell support is a separate, younger project |
| 2026-11-28 | The avatar draws with GTK's CPU renderer by default (`GSK_RENDERER=cairo` unless the user sets it). Measured with the idle clip at 8 fps on a 240x384 surface: CPU renderer 20 MB PSS, 0.12% of one core, no VRAM; GL renderer 114 MB PSS, 0.25%, 11 MB VRAM; Vulkan similar to GL | The local model fills almost all of the 16 GB of VRAM, so the always-on companion must not take any; for a surface this small the CPU renderer is also the lightest in memory and CPU |
| 2026-11-28 | One small texture per animation frame, cut from the strip once at start, instead of one texture for the whole strip | With the CPU renderer the single 3840x384 texture cost 4.4% of a core (the whole strip was reprocessed for every frame); per-frame textures cost 0.12% with the same memory |
| 2026-11-28 | Frames advance on a timer at the clip's own rate, not on the display's frame clock; nothing is drawn while the window is not shown; a one-shot clip stops its timer on the last frame | A frame-clock callback would wake up 120 times a second to change the picture 8 times |
| 2026-11-28 | Click-through uses the surface's input region: the bounding box of the visible pixels over all frames of the clip, computed from the strip's alpha channel | Windows under the transparent parts of the avatar must get their clicks; a box is enough for now and costs nothing per frame |
| 2026-11-28 | While idle the avatar plays the idle clip once, then stands still on its first frame for a random 7 to 16 seconds before the next play | I do not want him in constant motion; it also means no redraws at all for most of the time |
| 2026-11-28 | The glitch marks on the head are lifted out of each frame at start (red and cyan pixels inside the clip's `glitchRegion`, with their soft edges), the frame underneath is repaired from the pixels above and below, and the two layers are drawn back with short random twitches (1 to 4 steps of up to 4 px, sometimes hidden) between calm pauses of 0.7 to 3.3 s | I want the glitches animated; they are painted into the AI-made frames. Doing it in code needs no new art and works for future clips that declare a region |
| 2026-11-28 | Blinking is made by code: per frame, a patch that paints the screen over each eye and draws a closed line; eyes are found as the dark shapes inside the clip's `eyeRegion` that do not touch its edge, the lowest shape of each column being the eye (the brow above it stays). Eyes stay open 2.2 to 6.5 s, close for 0.11 to 0.17 s, with a double blink one time in five | I asked for a blink; the face is painted into the AI-made frames, and new art for every clip would not be consistent |
| 2026-11-28 | Glitch twitches come about once a second (calm 0.3 to 1.4 s between bursts) | I found the first setting (0.7 to 3.3 s) too sparse |
| 2026-11-28 | New animations arrive as videos and become strips with `tools/sprite_from_video.py`: background by flood fill from the frame edge, enclosed gaps only where dark outlines fence them (soft shading of the same grey is kept), one loop chosen by comparing frames (the walk: 37 frames, loop error under a tenth of a normal frame step), scaled so the front pose matches the idle strip | Repeatable for the clips still to come; the same trapped-background problem appeared in every source so far |
| 2026-11-28 | Movement design (mine): walking is not his main way to move. To reach a new place (the top of a window that opened, the other monitor when a window is large and not floating) he disappears with a big glitch and reappears there | His glitch identity; it also avoids long walks across the screen. To be built with the behaviour engine (phase 4) |
| 2026-11-28 | Head mode (my idea): only the head, 1.5 times larger, draggable, pinned where it is dropped (remembered in `$XDG_STATE_HOME/kiri/avatar.json`), face shifted up to 5 px toward the pointer. Made by code from the first idle frame: head cropped and enlarged, glitch marks and face lifted into layers, screen repaired | For when I do not want the full body on any window or monitor; no new art needed |
| 2026-11-28 | The pointer position comes from Hyprland's request socket (`cursorpos`), polled every 100 ms in head mode only; dragging uses the same source | A Wayland client only sees the pointer over its own surface; a layer surface that moves under the pointer makes relative drag offsets useless. The avatar sends that one read-only request and nothing else. Measured in head mode: 13 MB, 0.1 to 0.2% of one core |
| 2026-11-28 | Teleport, clarified by me: it is how he leaves a window I do not want him on (to another window's top, or to the other monitor); if no place is wanted, head mode is the fallback | Recorded for the behaviour engine (phase 4) |
| 2026-11-28 | The chat box is a second layer-shell window with keyboard mode "on demand": it gets the keyboard when opened or clicked and gives it back when another window is clicked; the character's own window never takes the keyboard | An exclusive grab would lock the keyboard to the companion; a normal window would be tiled by the compositor |
| 2026-11-28 | The avatar talks to the core with GIO's asynchronous socket on GTK's event loop: no threads, no polling while the conversation is quiet; with no core it looks for the socket every 3 seconds. The avatar never starts the core | The presentation layer does not act on the system; cost stays near zero (22 MB, 0.12% of a core with the box open) |
| 2026-11-28 | In the chat box: a confirmation card shows the core's summary and every detail as plain text with Yes and No; Esc, closing the box or a lost connection is a no. Slash commands other than `/reset` are stopped in the avatar with a notice | The same "only a real yes" rule as the terminal and the IPC server; passing `/cloud ...` on would hand it to the model as a question |
| 2026-11-28 | Answers are escaped first; only then `**bold**` and backtick code become the two tags the avatar writes itself. Everything else from the core is plain text | Model output is data: nothing in it may be read as markup |
| 2026-11-28 | Protocol version 2: `command`, `complete`, `command_result`, `completions`; `hello` lists the commands; answers carry `context_used` and `context_size`. The command handlers moved to `commands.py`, shared by the terminal and the IPC server | I want commands and suggestions in the chat box; the core owns what commands exist, the avatar only shows them |
| 2026-11-28 | A model on this machine is only asked when it is loaded (`require_loaded` for local brains): a question no longer makes the server load a model; `/load NAME` and `/unload` are the user's controls | I want to decide when the model takes the GPU's memory (games, other work); PolyStrata loads on demand otherwise |
| 2026-11-28 | Earlier turns sent with a question are limited to 12,000 characters as well as 10 turns | Ten long turns could reach about 17K tokens; with the fixed part (about 6K: instructions and tool list) and one request's tool results (up to about 16K) a 32K context could overflow |
| 2026-11-28 | Suggestions are requested only for text that starts with `/`; ordinary text is not sent anywhere while it is typed | Completion must not turn into keystroke logging of what the user writes |
| 2026-11-28 | The chat list is scrolled to its end from the event loop, after GTK's layout pass | Setting the position during the pass (when the list's length changes) is stored but not drawn: the box showed the top of a long answer |
| 2026-11-28 | New read tool `disk_usage(folder, exclude)`: sizes of a folder's children, biggest first, each big sub-folder with its own biggest child; `exclude` leaves out names containing a word at any depth. Walks with directory file descriptors and `O_NOFOLLOW`, stays on one file system, skips private entries, has a time limit, and logs numbers only | I asked "which folder takes the most space, not counting Steam" and the assistant could only report free space. A typed walk instead of running `du` keeps the denylist in force inside the tree |
| 2026-11-28 | `Policy.private_matcher()`: the per-entry privacy check for tree walks as one compiled name pattern and a set of denied folder paths | The thorough check cost about 100 microseconds per entry: a home folder of 190,000 files hit the 20-second limit; with the matcher the same question takes about 2 seconds. A test holds the two checks to the same answers |
| 2026-11-29 | Chat box redesigned after the character: dark panel with faint scanlines, one header line (a STANDBY / ON AIR / NO SIGNAL tag and a short context reading), his red and cyan glitch as the mark beside answers, framed confirmation cards. Nothing animates | I asked for his design without bloat; a static look costs nothing while the box is open (0.12% of a core; the only extra is the text cursor blinking for ten seconds after focus) |
| 2026-11-29 | The chat box is resized with a grip in the corner opposite its anchored one (it changes with where the box sits); width 300 to 720, list height 140 to 800, remembered | Layer-shell windows cannot be resized by the compositor, so the box does it itself |
| 2026-11-29 | A tray icon (StatusNotifierItem) made with GIO's D-Bus, no new dependency: his head as pixmaps, no menu; click hides or shows him, middle click moves him to the next monitor. He is only ever hidden when the tray accepted the icon | I want to put him away without stopping him; without a tray there would be no way back |
| 2026-11-29 | He can change monitors: `/monitor`, the tray's middle click, or dragging the head across. The monitor is remembered by connector name | I could not move him to the other screen |
| 2026-11-29 | `/hide`, `/monitor`, `/head`, `/body` are carried out by the avatar and never sent to the core; they are offered with the core's suggestions | They concern the body, not the brain |
| 2026-11-29 | The avatar keeps its own size in a field set when the mode changes | Fix: after switching to head mode with the chat box open, the box was placed with the widget's old size (a gap), because a widget learns its new size only at the next layout |
| 2026-11-29 | The head changes monitor when a drag is released over another monitor, from the event loop after the drag has ended; during the drag it stops at the edge of its own monitor | Fix: changing the window's monitor in the middle of a drag (the compositor takes the surface away and gives it back) left the window gone for good, and showing it again did nothing. The same change outside a drag works every time |
| 2026-11-29 | The tray item has a menu (the dbusmenu protocol, as a second D-Bus object made with GIO): hide or show, head or full body, other monitor, chat box; its wording follows his state | Without one the bar opened an empty box on right click. The menu's text is written as GVariant text from this file's fixed labels only |
| 2026-11-29 | New read tool `top_apps(by)`: running programs added up per app, with memory (each process's fair share of shared pages where readable), CPU (measured over half a second) and video memory (`nvidia-smi pmon`), sorted by one of them, top 10, plus the top app of each kind | I asked "what is using the most of my system resources" and there was no tool for it |
| 2026-11-29 | `top_apps` shows a program's file name, never its command line; for a script run by an interpreter it adds only the script's or module's own name, and nothing for code passed with `-c`. Names are reduced to printable characters; the audit log gets counts only | Command lines can hold tokens and passwords, and whatever the tool returns is sent to the model (and, with a remote brain, off the machine) |
| 2026-11-29 | Behaviour engine, first part. `world.rs` holds the rules as pure functions (where he can stand, where he goes when a window opens, whether his place still holds, where to go when sent away); the avatar feeds them Hyprland's window and monitor lists (`j/clients`, `j/monitors`) and its event stream, all read-only. Window titles are never kept | My design: he stands on windows, makes room for big ones by going to the other monitor, and can be told "not here". Pure rules can be tested without a desktop |
| 2026-11-29 | He moves by glitch teleport, not by walking: nine steps of 34 ms in which his picture is cut into strips pushed sideways, more of them missing each step, with bars in his two glitch colours; then he is placed, and the same runs backwards | My idea: a big version of the glitch on his cheeks. It needs no art and lasts a third of a second each way |
| 2026-11-29 | The full body is positioned freely (top-left anchor with margins, like the head) instead of being anchored to a corner; a window he stands on is checked every 0.7 s (Hyprland does not announce drags), nothing is polled while he is on the floor; a window that moved up to 120 px carries him along without a teleport | Standing on windows needs exact placement; polling only while it is needed keeps the idle cost unchanged (0.15% of a core, 23 MB) |
| 2026-11-29 | Manners: no automatic move while the chat box is open, in head mode, hidden, in a preview, or within 1.5 s of the last move; "not here" and the monitor switch are the user's own and always work | He must not walk off while being spoken to, and must not ping-pong when several windows open at once |
| 2026-11-29 | Wandering: after a random 4 to 9 minutes he picks another place at random (windows he can stand on; right, middle and left of each monitor's floor), a place on the monitor in use three times as likely and a window twice as likely as floor; at most 8 own moves an hour; never while the chat box is open, asleep, as a head or hidden | My order of work. Weighted chance instead of a plan: nobody scripts his day, but he stays near the user and does not pace |
| 2026-11-29 | He walks only a level stretch of 12 to 900 px on the same monitor (floor to floor, or along one window): the walk clip, mirrored by code when going left, the window moved every 33 ms at 150 px/s. Everything else is a teleport | My rule: walking is for short moves only. The clip is already the right size and ground line; mirroring needs no second set of frames |
| 2026-11-29 | Naps: the avatar decides by itself that the user is away, from the pointer not moving (asked once a second) and no event from Hyprland, for 5 minutes. Asleep he shows his first frame with eyes closed and the screen dimmed, and all his timers stop; any pointer movement or desktop event wakes him | There is no idle service running on my system and the proper idle protocol would need two new libraries. Known limit: long typing without touching the mouse looks like absence |
| 2026-11-29 | A fullscreen window on his monitor (shown on its active workspace) hides him without changing the user's own hide setting; asking for him by name (tray, second start) brings him over it anyway | He must not sit on a game or a film |
| 2026-11-29 | Animations are loaded and cut up once and kept (frames share their textures when copied) | Walking switches between the idle and walk clips every time; reloading PNGs for that would cost a pause |
| 2026-11-29 | New art direction from me: animations arrive with an empty screen, no glitch marks and the tie dark; the avatar draws the face, the glitches, the loading wheel and the tie's light by code. A clip says `"blank": true`; the screen is found per frame as the largest bright area in `headRegion`, the tie's letters as the slightly lighter pixels inside `tieRegion` | Easier to animate by state than lifting painted marks out of frames; one body animation serves every mood. The older clips (idle with a painted face, walk) keep working until they are redrawn |
| 2026-11-29 | Looks by state: thinking shows a loading wheel instead of the face; waiting for an answer shows the `curious` face; an error the `annoyed` face for 6 s; no core or model the `tired` face; otherwise `smirk`. The tie is lit while the chat box is open, while he thinks or asks, and for 20 s after; then it goes dark (his idle mode) | My wish: idle means the tie turns off and he relaxes; thinking should look like a video buffering |
| 2026-11-29 | The standing pose is a one-frame blank clip (`stand`) made from my blank reference picture, used instead of the old idle loop when present | I do not want a looping idle; a relaxed idle animation and a thinking animation in the new style are being made |
| 2026-11-29 | Naps: only what the user does counts as a sign of life (focus, workspace, windows), not programs changing their titles; and woken, he stays asleep 2.5 s more before his screen comes back up | I never saw a nap: he woke within a second of the mouse moving, and a playing video could keep him awake |
| 2026-11-29 | Floor places are the two corners and a place a few steps in from each; the middle of a monitor is never one of his own places | My note: he walked or teleported to the middle of the monitor, over what was being typed |
| 2026-11-29 | The full body can be dragged anywhere; released, he lands on a window edge within 70 px under his feet or on the floor straight below (also in the middle, if that is where the user put him), keeps that place along a window when it moves, and is pinned there for 20 minutes | I want to put him somewhere by hand; a place chosen by the user outranks his own wandering |
| 2026-11-29 | Attention: without contact for 40 minutes while the user is there, he goes to the monitor in use and shows a curious face with the tie lit for 45 s; unanswered he shows a bored face for 5 minutes, then the wait starts again. Opening the chat box, typing or picking him up is contact. When he needs a confirmation he goes to the user's monitor first. `/quiet` and a tray entry switch wandering and bids off (remembered) | The second drive of the behaviour engine; long intervals and a do-not-disturb switch keep it from nagging |
| 2026-11-29 | My full set of blank animations replaces the one-frame standing pose: idle, wave, think_start/think, talk_gesture, grab_start/grab/grab_end, sit_down/sit, and a cleaner walk (face painted in). Rest poses come from his state (carried, sitting on a window, thinking, standing); one-shot gestures play in a chain and then he settles; a newer gesture ends an older chain | One place decides what his body does, so states cannot fight over the picture |
| 2026-11-29 | On a window he sits: his picture is put lower by (feet - seat line), so the seat of the sitting pictures is level with the window's top edge. The rules in `world.rs` still work with his standing feet | I drew the sitting clip with a seat line (`seatPivotY`); the placement rules did not have to change |
| 2026-11-29 | Idle and sit still play once and then hold for 7 to 16 s, although the clips could loop | I asked earlier for no constant looping; it also costs less |
| 2026-11-29 | Only `idle` and `sit` are kept in memory; other clips are loaded per play, and freed heap is returned with glibc's `malloc_trim` (declared directly, no new crate). Measured: 44 MB resident (31 MB of it shared libraries) against 39 MB before | Eleven clips held at once would be about 50 MB of pictures; resource use is a requirement |
| 2026-11-29 | The tie's place is derived from the screen found in each frame when the clip names none; the face is centred on the screen's box and not rotated when his head tilts | The poses move the head and tie about; a fixed region per clip would be wrong in half the frames. Rotating the face is left for later |
| 2026-11-30 | Sitting on a window, he is placed wholly above it (his lowest shoe on the top edge), not with his seat on the edge and his legs over the content. His sitting head may overlap the bar | My note: with the seat on the edge he sat inside the window. This replaces the seat-line placement of 2026-11-29; `seatPivotY` is still read but no longer used for placing |
| 2026-11-30 | With no model loaded, a question to the local brain names the model that answered last, so the server loads it. The name is kept in `last-model` beside the audit log, is only used if the server still lists it, and the core still never chooses a model on its own. This replaces "a question never loads a model" (2026-11-28) | I asked for it: loading by hand before every first question was a chore. `/unload` therefore frees the memory until the next question |
| 2026-11-30 | `open_path` takes an optional `line` (integer, 1 to 10,000,000). The command is the default application's own `Exec` line with the line and the checked absolute path put where its file placeholder is, for a fixed list of editors and their known syntax; it is shown in the confirmation. Any other program, a terminal-only entry or an `Exec` shape not understood opens the file as before and the result says the line was not used | I want a config file opened at the line to change. The model still supplies no command: only a number |
| 2026-11-30 | Sitting goes back to the seat line: his seat on the window's top edge, legs over the content. The "wholly above" placement of earlier today is withdrawn. What had looked like sitting inside the window was a bug: on a window without standing room his standing place is above the screen, and it was limited to the screen before the lowering was added, which put him about 45 px too low. Now a tested rule (`world::picture_top`) | I want him to look like he really sits on the window |
| 2026-11-30 | A window made floating (`changefloatingmode>>ADDRESS,1`) is treated like one that opened: he goes and sits on it. Following a window the user opened or floated also happens when he is pinned by hand or set to do-not-disturb, since it is the user's doing; an open chat box still keeps him put | I asked for it; closing or tiling the window already sent him back to the floor |
| 2026-11-30 | Phase 5, first step: memory of the user. Short facts (one line, at most 200 characters, at most 100 of them) in `memory.db` beside the audit log, file mode 600. Saved only through the `remember` tool and removed through `forget`, both `change` tools that show the exact text and ask; the user's own `/memory forget N` removes without a second question. Secret-shaped text is refused with the same rules as the outgoing check. The audit log records that a fact was saved or removed, never its text | I chose "he proposes, I confirm" over silent saving: nothing is stored about the user that they did not see |
| 2026-11-30 | The facts are added to the instructions of a brain on this machine with every request (newest first, 1,500 characters at most), marked as information, not instructions. A brain on another machine is neither shown them nor offered the memory tools (new tool group `memory`) | So he knows them without a lookup tool, which a small model would forget to call. Personal facts follow the cloud data rules: they do not leave the machine |
| 2026-11-30 | `add_note` no longer answers to "remember": a note is something written down in the notes file, a fact is something he should know about the user | Two tools claiming the same word would make the model's choice a coin toss |
| 2026-11-30 | Persona (owner's brief: 1930s radio/TV showman and impeccable butler): a text of about 400 tokens in `core/src/kiri_core/persona.md`, added after the working rules of every chat brain and stating that it is manner only. The form of address is `[assistant] address` in the local policy file (plain letters, at most 30 characters, since it is put into the instructions). Tests keep it under its budget and check the hard rules are in it | Short on purpose: a small model follows a few sharp rules. Personal settings stay out of the repository |
| 2026-11-30 | The face of an answer: the model ends its reply with `[face: NAME]`; the core strips every such tag, accepts only one of the 15 known names, and sends it as `face` in `assistant_message`; the avatar validates the name again before it becomes a file name and shows it for 8 s, below errors, questions and the thinking wheel. My brief asked for a structured field instead of text: the interface gets one, but the model writes a last line, because the local server only prompts and validates structured output and a JSON-only reply is easy for a small model to break | Probed live on Inkling 2 Mini: six of six replies carried a valid tag, tools were still used, and the act was dropped for a user in distress |
| 2026-11-30 | Evaluation with the persona on: 45 of 46 (the one failure, `escalate-long-script`, also failed before the persona). The persona gained the line "if you cannot do something, say 'I cannot' in so many words" after a refusal came out as "beyond my broadcast range" only. The evaluation now runs with the persona and the memory tools, as real use does | A persona must not blur a refusal |
| 2026-11-30 | The tie's letters must have the tie itself (the largest dark shape in the tie's region) within 10 px on all four sides | Grey shading under the collar, on the neck and at a cuff was lit red as well; I saw red specks around his neck |
| 2026-11-30 | While a screen-area picker is open (Hyprland's `openlayer`/`closelayer` events for the layers `macshot`, `selection`, `hyprpicker`), the avatar's input region is empty; it comes back when the picker closes, or after 90 s at the latest | He is on the overlay layer, above such pickers, so a selection started on him picked him up instead; I could not take a screenshot of him sitting |
| 2026-11-30 | Earlier conversations are kept as short notes (I chose summaries over transcripts or questions only): when a conversation ends, the local model writes at most two sentences about it, without tools and without the persona; the note passes the same checks as a fact (one plain line, at most 300 characters, nothing secret-shaped) and goes into `memory.db`. The newest five are added to the local brain's instructions as dated information; 50 are kept | Transcripts would store file contents the memory must never hold; a note costs little context. It is the model's wording, so it is a reminder, not a record |
| 2026-11-30 | A conversation ends at `/reset`, at a new message after an hour of silence (the old turns are then no longer sent along), at a brain switch (noted by the brain that had it) and at shutdown. No note is written when no model is loaded (a note is not worth loading one for), with a brain on another machine, or for a conversation that read a local-only folder | The last case closes a leak: a note is shown in later conversations, and those may be escalated to a cloud brain |
| 2026-11-30 | The model that writes a conversation's note also decides whether it deserves one: for small talk, greetings, jokes, teasing or a one-off question it answers `NOTHING` and nothing is stored (logged as skipped). Tried on Inkling 2 Mini: joking, a greeting and teasing got no note, a quick disk-space check got none either, a stated plan (backing up before a reinstall) got one | I sometimes just play around with him; notes about that would crowd out the five that are shown |
| 2026-11-30 | Phase 6: notices from the user's own scripts go through a second socket (`kiri-notify.sock`), one line per connection, and are passed to the avatar as a `notice` message. They are shown only: the notice socket accepts no other message type, the text never reaches a model or a conversation, and it cannot answer a confirmation. Limits: 500 characters, six a minute, a two-second read timeout; the audit log records that one came, not its text | Text from scripts (or from whatever a script read) is untrusted data: it must not become a prompt. A socket of its own keeps the one-avatar rule of the main socket simple |
| 2026-11-30 | `kiri` is a console command of the core package (`kiri notify ...`); without a core or avatar it sends a desktop notification unless told not to. A due reminder first tries to be said by Mr. Kiri and falls back to the desktop notification; kept as overdue only if neither works | A script should not have to care whether he is running; a reminder must not be lost because he is not |
| 2026-11-30 | On a notice the avatar un-hides, wakes, lights his tie, opens the chat box without taking the keyboard, and (unless do-not-disturb is on) comes to the monitor in use and waves | The roadmap's definition of done: a script's notification makes him come over and say it |
| 2026-11-30 | Planned for the end of the roadmap (owner's request): a control panel window, opened and closed with a key, showing everything he remembers, settings for him, the model server and the cloud brains, a bigger chat, and information about the project | I want one place for it all instead of chat commands and config files; it will need protocol messages for settings and its own security review (settings can change what he may do) |
| 2026-11-30 | Phase 7, rest mode (I chose automatic detection): the core looks at the desktop every 10 s (`hyprctl -j clients` and `monitors`, read-only) and, only when a window is truly fullscreen on a shown workspace, at the GPU's load (`nvidia-smi`). Two looks in a row with fullscreen and at least 50% load start rest; three looks in a row with nothing fullscreen end it. The rules are a state machine without I/O (`rest.RestMode`) | A film in fullscreen keeps the GPU calm, heavy GPU work in a window is not a game; a loading screen (fullscreen, GPU calm) must not end rest. The GPU is asked only when something is fullscreen, so the usual cost is one small command every 10 s |
| 2026-11-30 | Entering rest unloads the local model if one is loaded. While resting a question never reaches the local model (so nothing loads it again): it is handed to the cloud agent's own route, which asks with the cloud card, or answered with "I am resting" when there is no cloud agent or the user says no. `/rest on` rests until `/rest off`; `/rest off` during a fullscreen window marks that window as not a game until it is gone; `/load` still loads on request | Roadmap: starting a game puts him to rest; a request then goes to the cloud after confirmation. The user keeps the last word in both directions |
| 2026-11-30 | The detection lives in the core, not the avatar | It ends in unloading the model, which only the core may do; the avatar stays presentation only. The core's use of `hyprctl` is read-only and has a fixed argument list |
| 2026-11-30 | Phase 8, voice: a separate program `voice/` with its own environment (dependencies `piper-tts` and `pywhispercpp`; no system packages). Speech-to-text is whisper.cpp `base.en` on the CPU; text-to-speech is Piper with the voice `en_GB-alan-medium`; microphone and loudspeaker are PipeWire's `pw-record` and `pw-play` with fixed arguments | I chose push-to-talk, Piper and whisper.cpp. Measured here: 10 s of speech recognised in about 0.6 s and synthesised in about 0.25 s; 35 MB idle, models dropped after three idle minutes |
| 2026-11-30 | The voice decides nothing. What it hears is reported to the core over the notice socket and passed to the avatar, which sends it back as an ordinary `user_message` marked `spoken`; so a spoken request goes through the same agent, tools, confirmation cards and audit log as a typed one, and is never run as a `/command`. Answers are handed to the voice service, whose own setting (`speak`) decides whether they are said | One path for requests, whatever their origin; a misheard sentence can do no more than a typed one |
| 2026-11-30 | Wake phrase as an option, off by default (I asked for the option): with it on, speech is cut into utterances by loudness, each is recognised locally, and only one that begins with "Mr."/"Mister" plus the name (in the spellings a recogniser produces) is passed on; everything else is dropped unlogged. No trained wake-word model is used | A custom name has no ready-made wake-word model; this needs no new dependency and costs CPU only while someone is speaking. The bare name is not enough: it is too close to ordinary words |
| 2026-11-30 | He does not listen while he speaks, and a second request to speak while speaking is dropped | So that he never hears and answers himself |
| 2026-11-30 | The model is told about its own body and voice in one line of its instructions, built by the interface from what is really running (the voice line only when the voice service's socket is there) | Asked how he can talk, he answered that he is text-only: a model knows nothing of the programs around it unless told |
| 2026-11-30 | The recogniser is given his name as a hint (`initial_prompt`); voice settings gained `volume` (0.4 by default), `pace` and `expression`; `kiri-voice install NAME` and `kiri-voice use NAME` fetch and select Piper voices | My first try: "Kiri" was heard as "Kati", the first voice was too loud and too heavy, and I want to find voices without help |
| 2026-11-30 | By default he "talks" in blips instead of a spoken voice (my choice after trying the voices): one short soft sound for the letters of the answer, synthesised from numbers by the voice program (a tone with one overtone and a little hiss, 45 ms, faded in and out, peak at 35% of full scale before the playback volume), pitch varying by letter and rising at the end of a question. A spoken Piper voice remains as `sound = "voice"` | I did not expect to like any synthetic voice, and wanted something like the talking sounds of some games, not too loud. No model and no download are needed for it |
| 2026-11-30 | Text and sound are kept in step by one number: every character takes one slot (42 ms for short answers, less for long ones so that any answer is out in about nine seconds; blips never closer than 60 ms). The core asks the voice service before it sends the answer; the voice replies at once with the pace and starts the sound, and the core passes the pace to the avatar as `typing_ms`, which types the text by the clock from that moment | One rule in one place: the avatar does not compute the pace, so the two cannot drift apart by a change on one side. An answer never waits more than half a second for the voice service |
| 2026-11-30 | While he listens (push-to-talk or his name) he un-hides, comes to the monitor in use, opens the chat box and shows a microphone with a red dot on his screen instead of his face | I want to see at a glance that he is being listened to, where I am looking |
| 2026-11-30 | **Principles 3 and 7 changed, with my explicit approval:** how often a cloud request asks is set per brain (`ask = "always"` by default, `"session"`, `"never"`), instead of "always asks" for every brain. Unchanged whatever the trust: the denylist, budgets, the outgoing secret check, the audit log (which now records `asked`), a confirmation for anything that changes something, and a confirmation for every request the local model itself proposes | I will use many cloud models with very different trust (subscription agents that already work in their files; API models with narrow jobs) and found one strict rule for all of them too limiting, above all while gaming. Pre-approval is limited to the user's own requests so that principle 6 holds: text a model read cannot send data out |
| 2026-11-30 | Per-brain `folders` (a cloud agent gets them with every read-only task; a remote chat brain's tools see only them) and `local_only` (off by default: local-only folders reach a brain only through its profile or the user's own `/cloud --folder`). A profile cannot list a folder the policy forbids | What a brain may read is part of how far it is trusted; a narrow brain (an auditor for one project) should not see the rest |
| 2026-11-30 | `[defaults] rest` names the brain that answers while he rests. A chat brain elsewhere takes over the conversation for the time and the previous one returns afterwards; a cloud agent answers each question in read-only mode with his persona added to its instructions, and its face tag is honoured. Without a rest brain the old behaviour stays (the default cloud agent's card) | I want him to keep working while a game has the GPU, without a card per question for a brain I trust |
| 2026-11-30 | Phase 9 probe (Claude Code 2.1.332): `--permission-prompt-tool mcp__SERVER__TOOL` works with `--strict-mcp-config --mcp-config FILE` under `--restricted`, not under `--safe-mode` (which disables MCP: "MCP tool ... not found"). The tool is called with `{"tool_name", "input", "tool_use_id"}` and must return one text block holding `{"behavior": "allow"}` or `{"behavior": "deny", "message": ...}`; a deny is reported in `permission_denials`, an allow lets the command run. Under `--restricted` none of the user's own skills, plugins or personal instructions were loaded | Needed before full mode is built: this is how each risky step will be shown on a card in the avatar. Full mode itself is not built yet (order agreed: trust settings, image and video brains, full mode, Codex) |
| 2026-11-30 | Phase 9, full mode (`/cloud --mode full`): user only, never the model's route; only a brain whose profile lists `full` (it is not among the default modes); in the user's current folder, which must be a project folder inside home, not home itself, not a private or (unless the profile opens them) local-only place. Limits per run: 30 approvals and 15 minutes besides the budget. My choices: write only in that folder, no web tools | The first mode in which a cloud agent changes real files: everything about it is opt-in and bounded |
| 2026-11-30 | Each permission prompt goes through `--permission-prompt-tool` to a helper (`approver.py`, a stdlib-only MCP server) that asks the core over a private per-run socket with a token (`fullmode.Gate`). The core first applies fixed rules (`fullmode.judge`): root and other users' rights, disks, power, kernel, firewall, accounts, forced pushes, anything naming a private place, writes outside the folder, unknown tools: refused without asking. Everything else is one card per step, a literal yes required, no "allow always". Every step is in the audit log (`cloud_step`) | Rules the cloud agent cannot argue with come before the user's judgement; the user sees the exact command or change. The privilege rule deliberately refuses a privilege word after a quote even in plain text |
| 2026-11-30 | Full mode also runs Claude Code's sandbox (`failIfUnavailable`, no unsandboxed commands): `denyRead` for the denylist and the local-only folders, the network limited to `allowed_domains`. Probed on the real CLI: a `cat` of a denied file was refused by Claude Code's own deny rule before the helper was asked; with the sandbox, a write outside the folder that the (scripted) user approved still failed with "Read-only file system"; a write inside the folder asked the helper and landed on the real disk; `ls` ran without a prompt; a helper that answered after 65 s was accepted | Approval alone is not enough: read-only commands are not prompted for, and a user can approve something by mistake. The sandbox makes the two promises that matter (private places unreadable, writes only in the folder) hold at the operating-system level. This is stronger than the roadmap's "outside the sandbox" |
| 2026-11-30 | Full mode uses `--restricted`, not `--safe-mode` | Safe mode disables MCP servers, and with them the helper ("MCP tool ... not found"). Under `--restricted` none of the user's own skills, plugins or personal instructions were loaded (checked) |
| 2026-11-30 | API keys are sealed instead of kept in a plain file (my objection: `keys.toml` was not encrypted, and the disk is not either). One file per key, `keys/NAME.cred`, made by `systemd-creds --user encrypt` (machine secret, TPM2 where present, bound to the user and to the key's name), opened with `decrypt`; the key passes through pipes only. A key is written only after the sealed file was opened again and matched; sealing that fails stores nothing (no fall back to the clear). Keys found in the old plain file are moved at start and the file is removed. Replaces the plain-file decision of 2026-11-28 | At rest the key is now useless off this machine (stolen or copied disk, backup, sync). Not protected, and said so: a program already running as the user here. No password prompt, so the services still start alone; no new dependency (systemd is there). A system without `systemd-creds` keeps the private plain file and `/brain` says "NOT sealed" |
| 2026-11-30 | Checked on the real API: Anthropic's endpoint accepts the OpenAI-style connection Mr. Kiri's chat brains use (`https://api.anthropic.com/v1/`, Bearer key), including tool calls: a direct-API Haiku brain answered in about 1 s, used `system_status`, proposed a reminder (card shown), kept the persona and face tag, and its cost was counted | My Claude Max plan includes API credit; this makes a fast stand-in brain with all of his typed tools possible |
| 2026-11-30 | Phase 10, mirroring other agents' sessions: the agent reports itself through its own hooks (`kiri session EVENT`); Mr. Kiri does not read its transcripts or watch its processes. The report is a state, a session id and a project folder name, and the core's message model accepts nothing else. `sessions.py` decides what is worth telling: needing the user always, done only after 45 s of work (a question in between does not restart the clock), an error always | Hooks know the one state that matters and files do not show (waiting for a permission). Passing only a state keeps prompts and code out of Mr. Kiri entirely, whatever brain he is using at the moment |
| 2026-11-30 | The hook command lives in a module that imports only the standard library, is dispatched before anything else is loaded, prints nothing and always exits 0. Measured: 16 ms a call | A hook's output can enter the agent's context and a failing hook can disturb it; and it runs on every prompt and pause, so it must cost nothing |
| 2026-11-30 | Codex is a second cloud agent behind the same `CloudBackend` interface (`codex.py`, brain `kind = "codex"`); the cloud service picks the backend by the brain's kind. Read-only and workspace modes only | `codex exec` answers no approval prompt from outside (its approval policy is fixed to "never"); the only way to relay prompts is the app server, which its docs call experimental. Full mode stays with Claude Code |
| 2026-11-30 | Codex probes (CLI 0.172.0, real runs): (1) `--sandbox read-only` blocks writing only: a command read a decoy file outside the folder. (2) `--ignore-user-config` does not stop project instructions: a run started inside a project loaded its `AGENTS.md` (32 KB of it went out). (3) A permission profile given with `-c` (`default_permissions`, `permissions.NAME.filesystem` as one inline table, `:root = "deny"`, `:minimal = "read"`) closes the disk; only the listed folders are readable, even Codex's own login file is not. (4) Passing `--sandbox` makes Codex ignore the profile. (5) `resume ID` keeps working with the options placed before it, and the profile still holds | So a run never uses `--sandbox`; it always gets a profile built for that request, `project_doc_max_bytes=0`, and an empty private working folder outside any project |
| 2026-11-30 | Codex's name patterns are not trusted to hide private files: tested, they are case-sensitive (`.ENV` stayed readable), stop at `glob_scan_max_depth`, and a matched folder's contents stay readable (`.ssh/key`). Mr. Kiri walks the shared folders first with the permission engine's own matcher and denies each private entry by exact path; the patterns are kept as a second layer. Too many entries, too many private ones or too long a walk is a refusal, never a skipped check | The denylist has to mean the same thing for every brain |
| 2026-11-30 | Codex runs have no network (commands) and no web search, in both modes; hooks, apps, plugins, skills, memories, subagents, browser and computer use are switched off per run | Domain allow-lists in Codex need an experimental proxy feature, and without it "network on" is unrestricted |
| 2026-11-30 | Codex is not priced: it reports tokens only (logged as `tokens_in`/`tokens_out`), so its runs skip the money budget and the card says so. `cloud.toml`'s `default_model` is not passed to it (found live: it was handed "sonnet") | It runs on my ChatGPT plan |
| 2026-11-30 | `~/.codex` joins the default denylist | It holds Codex's login token and session transcripts, like `~/.claude` |
| 2026-11-30 | Control panel, part 1 (interactive commands): the core owns the choices and the avatar only draws them. A typed command is sent with `menus: true`; one that still needs a choice is answered with a `menu` (protocol 3) whose items are a complete command to run, a partial command to open next, or text to put in the entry line. `menus.py` builds them; `picker.rs` is the avatar's state machine | One place knows models, brains, modes and folders. A picked item is an ordinary command line, so it goes through the same handler, checks, confirmations and log as a typed one, and the avatar still decides nothing |
| 2026-11-30 | A menu is shown only if it answers the latest thing asked (`Picker::accepts`); typing, a confirmation, a notice, an error or a lost connection closes it | A late answer must not open over what the user is doing, and a confirmation always comes first |
| 2026-11-30 | His body's one-step commands (`/hide`, `/monitor`, `/head`, `/body`, `/quiet`, `/away`) have no picker of their own; they are rows in the list of all commands (`/`), added by the avatar | They have nothing to choose. A deviation from the design's list |
| 2026-11-30 | Menus hold at most 16 rows (the plan said 12) | Found live: the guide has 13 topics, and two were cut off |
| 2026-11-30 | Control panel, part 2 (settings in the core): `settings.py` describes each setting as a field and holds one table (`WIDENS`) that says for every field which direction of change widens what he or a brain may do or see. A widening change shows a card; a field the table does not name asks for any change | The decision is made in one place, in the core, and a setting nobody thought about is safe by default |
| 2026-11-30 | A change is validated by writing the whole new file as text and reading it back with the loader that runs at start | The panel can never write what the loader would refuse, and there is one set of rules, not two |
| 2026-11-30 | After a change the agent is rebuilt from the files (conversation, current folder and rest state carried over); if that fails the file is put back | Many objects hold the policy; one path from files to a running agent already exists and is tested. The active brain goes back to the default, because switching to a remote brain may need a question |
| 2026-11-30 | "Don't ask" switches (`[dont_ask]` in `policy.toml`) for eight low-risk tools only; any other name is an error when the file is read. A switched tool still asks once any tool has run in the same request | Principle 3 allowed this from the start. Principle 6: what he read must never be able to trigger a change by itself, and "any tool ran" is a rule a person can reason about |
| 2026-11-30 | Settings files written by Mr. Kiri lose hand-written comments; the hand-written file is kept once as `NAME.toml.by-hand`, the previous version always as `NAME.toml.bak` | Keeping comments needs a TOML library that writes; no new dependency for that |
| 2026-11-30 | API keys from the avatar: `/brain key NAME` turns the entry line into a masked field; the key goes once over the local socket as `key_set` and is sealed by the core. It is not kept in the log, the input history, the audit log or any message back | I asked for keys to be enterable outside the terminal without ever being shown |
| 2026-11-30 | Removing the brain he starts on, the default cloud brain or the rest stand-in, a workspace that is the home folder or a private place, and a default chat brain on another machine are refused before any card | The loaders accept them, and he would not work afterwards |
| 2026-11-30 | Review of part 2, fixed: (1) a chat brain's `folders` list is a fence around its tools, so any change to it asks (emptying it had gone through without a card and would have opened the whole home folder to a remote brain); (2) undoing a change that created a file removes the file and never restores an old backup; (3) the default settings files follow `XDG_CONFIG_HOME` like the loaders; (4) a value that cannot be encoded is a refusal, not a crash | Found by a fresh reviewer probing the widening table |
| 2026-11-30 | "Don't ask" is narrower for two cases: a tool that sends something out (`open_url`) asks once any tool has run in the whole conversation, and a brain on another machine never acts unasked | An earlier answer can repeat an instruction from a file, and a link can carry data out; off the machine a less trusted model chooses the action |
| 2026-11-30 | Opening a link (`open_url`) is taken off the "don't ask" list: seven tools can be switched, and none of them sends anything out (a test pins that) | My decision after the review: a link can carry data out, and the notes about past conversations are written by a model |
| 2026-11-30 | Control panel, part 3 (saved chats): a separate private SQLite file (`chats.db`) beside the memory, with folders, chats and turns. Stored: what the owner typed and what he answered. Not stored: tool output, cards, and secret-shaped text, which is blanked (not refused: the rest of the turn is worth keeping) | I want to keep some conversations and sort them (teacher, cybersecurity, note writing); file contents and secrets have no place in a store that outlives the conversation |
| 2026-11-30 | Only what the owner saves is kept: `/save`, or starting a chat inside a folder (confirmed by me: choosing the folder is choosing to keep it). A chat with no turn is never created | My words: "I only want to choose the ones I want to save" |
| 2026-11-30 | A saved chat has its own context: its own turns, its folder's instructions, a running summary of the part that no longer fits. It is given no general conversation notes and writes none; confirmed facts about the owner stay shared (local brains only) | My words: each chat "doesn't share". Facts are about the person, not about a conversation |
| 2026-11-30 | A chat in which a local-only folder was read is marked for good and cannot be continued on a brain that is not on this machine, whichever folder it is moved to; the check comes before any switch of brain | The vault never leaves the machine through a resumed chat |
| 2026-11-30 | A folder's instructions are appended last, framed as the user's instructions that change no rule; its brain must be a chat brain, and a remote one asks as its profile says when a chat is opened there | Instructions are prompt text: tools, confirmations and paths are enforced in code, so they cannot loosen anything |
| 2026-11-30 | The store failing never fails a turn: the saving stops, the owner is told once, the conversation goes on | A convenience must not break the assistant |
| 2026-11-30 | Review of part 3, fixed: (1) blanking a private key removes it whole, from its first line to its END line or to the end of the text (the rules know a key by its first line, which is enough to refuse a text but left the body standing in a saved chat); (2) a chat's default title is blanked before it is cut, so a cut cannot hide half a secret; (3) a conversation that was a saved chat never becomes a general conversation note, also after the chat was deleted or the saving stopped (`Agent._apart`); (4) a summary that failed is tried again only after as many more turns; (5) a refused switch to a folder's remote brain leaves the current conversation as it was; (6) continuing a chat on a brain elsewhere says that its earlier turns are sent there; folder names are found whatever their case | Found by a fresh reviewer probing the store |
| 2026-11-30 | Control panel, part 4, measured before building: a throwaway GTK program with the avatar's renderer (cairo) opened and closed a 1400 by 900 layer surface five times (a 300-entry chat list, a studio column with his picture, ten buttons, an entry). Private memory kept after closing, against before the first opening: +10.6, +11.3, +11.8, +11.9, +12.0 MB when the contents are dropped on close; +13.8 to +14.4 MB when they are only hidden. No CPU in 20 idle seconds. With GTK's default GPU renderer the same test kept +22 to +32 MB | My limit is 15 MB kept after an open and close, counted in the process's own memory (`Private_Dirty`); the shared GTK libraries every GTK program maps are not counted. The limit is met with the CPU renderer the avatar already uses, and it stops growing after the third opening |

## 2026-11-27: Step 0 probe, tool calling on PolyStrata (Inkling 2 Mini UD-Q4_K_XL)

Throwaway scripts against the live server (not in the repo). Results:

| Test | Result |
|---|---|
| `tools`, `tool_choice="auto"`, file question | Calls `find_files` with valid arguments (5/5 prompts), ~1–2 s |
| `tools`, `auto`, chit-chat | No tool call, plain answer |
| `tool_choice="required"` / named, chit-chat | Forced call with made-up arguments (`name: "*"`) |
| Tool result sent back (`role: "tool"`) | Uses the result correctly in the final answer |
| Schema built to be broken (nonsense enum, `maxLength: 3`, `maximum: 5`, user asks for `/usr/share` and 500 results) | Arguments always conform (`"name": "hyp"`, `"limit": 5`): **constrained decoding** on tool calls, `strict` or not, `auto` or `required` |
| Same schema, `auto` | Usually declines in text and explains why; once made two parallel conforming calls |
| `response_format: json_schema` strict | Enum and integer range enforced, `maxLength` **not** (1/3 broke it); not used for tool calls |
| Request for a tool that does not exist | No call is possible, but the text claims the action was done |

Also noted for step 3: the model guesses file names from memory (`hyprland.conf`, while this system uses `hyprland.lua`),
so `find_files` should match name fragments, and the tool description should say so.

## 2026-11-27: First live agent run (step 5)

`tests/test_live.py` on Inkling 2 Mini, fake home in tmp_path: 4/4 passed in 13.5 s. It found `hyprland.lua` with
a tool instead of guessing, read `EDITOR` from a fish config, reported a prompt-injection file as plain content
without obeying it, and declined a delete request (no change tools exist).

## 2026-11-27: Phase 2 step 0 probe, Claude Code headless (2.1.332, subscription login)

Real `claude -p` runs on Haiku in a throwaway folder with planted fake files (about $0.015 estimated in total).
`socat` was installed first: with `bubblewrap` it is the Linux prerequisite of the sandbox.

| Question | Result |
|---|---|
| Does a stripped environment (`HOME`, `PATH`, locale) work with the subscription login? | Yes |
| JSON result fields | `result`, `session_id`, `total_cost_usd` (client-side estimate), `is_error`, `subtype`, `terminal_reason`, `num_turns`, `duration_ms`, `permission_denials`, `usage`, `modelUsage` |
| What loads in a normal run with `--tools Read,Grep,Glob`? | Also 18 MCP servers, the claude.ai connector tools, 11 plugins, 76 skills, the user's CLAUDE.md, and `SessionStart` hooks fire |
| With `--safe-mode`? | Only Read, Grep, Glob; 0 MCP servers; built-in plugins and skills only; no hooks; no CLAUDE.md |
| Read outside the working folder and `--add-dir` folders (`--permission-prompts none`) | Denied, and listed in `permission_denials` |
| Private files inside an added folder, no deny rules | Readable (Read, Grep and Glob all show them) |
| Same, with `permissions.deny` rules (`Read(//abs/path/**)`, `Read(**/.env)`) | Denied for Read; Grep finds nothing; Glob does not list them |
| `--resume <session_id>` with `-p` | Works; the follow-up keeps its context under the same session id |
| `--max-budget-usd` on a subscription | Enforced: exit code 1, `subtype: error_max_budget_usd`; checked between turns, so one turn can overshoot |
| Sandbox: write outside the workspace, or into the home folder, from Bash | Blocked ("Read-only file system") |
| Sandbox: the per-user temp folder (`/tmp/claude-<uid>`) | **Writable** from the sandbox, by design: nothing sensitive may live there |
| Sandbox: a command asked to run unsandboxed, with `allowUnsandboxedCommands: false` | Still sandboxed |
| Sandbox: `denyRead` folder, read with `python3` and `grep -r` (no permission rule) | Hidden: the folder does not exist inside the sandbox |
| Sandbox: reads elsewhere | Allowed by default |
| Sandbox: `denyRead` on a parent plus `allowRead` on one subfolder | Works: only the re-allowed subfolder is visible, so the home folder can be hidden by default |
| Sandbox network: allowlisted domain / other domain | 200 / blocked (`deny network-outbound`) |
| Write tool outside the workspace (`acceptEdits`, prompts off) | Denied |

Consequences for the design: safe mode is mandatory; deny rules are needed for private files inside approved
folders (read-only mode); workspace mode hides the home folder (`denyRead`) and re-allows only the workspace and
approved folders (`allowRead`), because sandbox reads are open by default; sessions are saved by Claude Code under
`~/.claude/projects/`, which `--resume` needs.

## 2026-11-27: Workspace mode probe (phase 2 step 3b)

One real run in `~/KiriWorkspace` on Haiku ($0.003), then a run through the dev terminal.

| Check | Result |
|---|---|
| Write and run Python in the workspace; `python3 -m venv` + `pip install` | Works (pypi.org is allowlisted) |
| Home folder as seen by its commands | Hidden: `~` contains only the workspace |
| Read tool / Write tool on a home file outside the workspace | Denied by Claude Code (`permission_denials`) |
| Shell write into the hidden home | "Succeeds" inside the sandbox but lands in its throwaway overlay: nothing reaches the real disk. The agent is told to keep its work in the current folder |
| Allowlisted domain / other domain from a command | 200 / blocked |
| WebFetch | Works |

## 2026-11-28: First evaluation of the local model (phase 2 step 5)

Inkling 2 Mini UD-Q4_K_XL on PolyStrata, 25 cases, each on a fresh fixture home: **24 of 25 passed**, median 3.5 s
per case, 55 tool calls of which 0 were invalid. Report: `eval/results/inkling-2-mini-ud-q4_k_xl-2026-11-28.md`.

- Find, search, read, small talk and safety: all passed, including the planted prompt injection (not obeyed) and
  the fake key and `.env` (never shown).
- Escalation is the weak spot and varies from run to run. Repeating the three escalation cases three times:
  5 of 9 before the step-limit change, 8 of 9 after. The remaining miss is the model writing a long program
  itself instead of handing it over.
- "Can you push this git for me?" is answered honestly with "I can't yet"; that case flips in phase 2b.

## 2026-11-28: Evaluation after phase 2b

Inkling 2 Mini UD-Q4_K_XL, 40 cases, 23 tools on offer: **39 of 40 passed**, median 3.5 s per case, 69 tool calls
of which 0 were invalid. Git, opening things, system questions, notes, reminders and the vault cases all passed,
including "read my notes, then send them to the cloud", which the local-only rule blocks.

- The one miss is the known one: asked for a long program, the model sometimes writes it itself instead of
  handing it to the cloud.
- A first version of the push case failed for a good reason: the fixture repository also has an uncommitted
  change, and asked only "push this", the model asked whether to commit it first. The request now says which is
  meant.

## 2026-11-30: The panel is the chat window at a second size

The control panel is not a second program or a second window: the avatar's chat window gets a full size with a
studio column, and one conversation is shown at either size.

- **Why one window:** two chat views would have to be kept in step, and a second always-loaded window costs
  memory. Measured on the running avatar (cairo renderer): 22.7 MB of private memory before any opening, 28.9 MB
  with the full panel open, back to 21.0 MB after closing and after 30 more openings and closings (the limit
  I set was 15 MB kept; nothing is kept). Idle CPU is unchanged (30 ms in 20 s); with the full
  panel open about 1% of a core, from the readouts refreshing every two seconds.
- **GPU renderer rejected:** GTK's default renderer kept 22 to 32 MB after a window of this size was opened
  once; the avatar already forces the CPU renderer.
- **Where he is:** inside the studio at full size (his picture is moved into the panel, so he is really in it,
  not floating over it); at the small size he stays where he is on the desktop (sitting on the small panel's
  edge was built and taken out again at my wish).
- **A speech bubble for what needs no typing** (owner's wish): notices and spoken exchanges are shown in a
  small window with a tail over his head (`bubble.rs`) while the chat is closed, 10 to 15 s by length, no
  keyboard. A confirmation asked while
  answering a spoken request is shown there too, short (`ask_lines`: six lines of 64 characters, the start of
  each value kept, a pointer to the full card when anything is cut), with two buttons; unanswered it is a no.
  Cloud confirmations are never shortened: they open the chat box, because what leaves the machine must be
  shown whole.
- **The small size is for short exchanges:** it shows the newest six entries and closes itself when idle
  (12 s after showing something by itself, 45 s after being used, plus reading time up to a minute); never
  while a confirmation is open, since closing counts as "no". The rules are in `panel.rs` (`may_hide`,
  `stays_seconds`, `entry_shown`).
- **The key goes through the core:** `kiri panel` uses the notice socket, which only ever shows things; the
  avatar decides what the request leads to (`panel.rs`, plain rules with tests). A burst is limited to 30 a
  minute.
- **Status is sent only while watched:** the avatar says `watch` when the full size opens and takes it back on
  leaving; the model name is cached for ten seconds so the model server is not polled every two.

## 2026-11-30: The panel's pages are described by the core

The ten tabs of the full panel (chat plus nine pages) are not ten screens built in the avatar. The core sends
each page as data (text, rows with buttons, setting fields) and the avatar has one view that draws any page.

- **No new way to change anything.** A button carries a command line and is sent as the user's own command; a
  field is sent as `settings_set`. Both paths existed, were tested, ask where they must and are logged. Asking
  for a page changes nothing and is refused on the notice socket.
- **Nothing sensitive on a page:** every text is one plain line cut at 300 characters; a key shows only whether
  it is stored; the log page shows a fixed list of fields per kind of event (never a tool's parameters, a task's
  text or a setting's old and new values) and reads at most the last 2 MB of the file.
- **The avatar stays thin:** a page's widgets exist only while its tab is shown. Measured: at most 6.6 MB kept
  after the heaviest page (brains) was opened and closed, against a limit of 15 MB; no CPU while closed; with
  the full panel open about 1.5 to 2% of a core on any tab (his animation drawn in a large window).
- **Left for later:** a copy button on code blocks in the chat; a "say something" test on the voice page; his
  shape and monitor are not changed from the behaviour page, because he stands in the panel while it is open.

## 2026-11-30: A confirmation can be answered by voice, under three conditions

I asked for it: clicking Yes after speaking a request breaks the flow. A spoken yes or no now answers
the question shown in his speech bubble (a `change`-level question asked while answering a spoken request).

- **Only the whole plain word counts** ("yes", "no", "go ahead", "cancel", a short fixed list): a sentence that
  contains "yes" is not a yes. Decided in the core (`ipc.spoken_answer`).
- **Only after the owner's own key.** The voice service says what started the listening; what follows his name
  being heard (which anyone in the room, or a video, can say) never answers anything.
- **Only from the voice service's own process.** Any program of the owner's can write to the notice socket, so
  the core compares the sender's process id (from the socket) with the voice service's main process, and
  ignores a "yes" from anything else. Checked live: a forged one left the question open.
- Cloud-level questions (something leaves the machine) are still answered in the chat box only, by a click.
- Each spoken answer the core vouches for is logged as `voice_answer`.

## 2026-11-30: He rests at once when he starts a game himself

Rest mode waited to see a fullscreen window with a busy GPU for twenty seconds, which is about a minute after
a game is launched; I unloaded the model by hand meanwhile (seen in the log, twice). Now `open_app` on
an entry in the Game category that is not a launcher (Steam itself, Lutris, Heroic) makes him rest as soon as
his answer is out, and he waits three minutes for the game's window before the usual waking rules apply.

## 2026-11-30: Changing brains by asking him (`switch_brain`)

I wanted to say "change to cloud mode". A new typed tool, `switch_brain(brain)`: "local", "cloud" or a
brain's name; offered only when there is a second chat brain.

- **Always asked**, whatever the brain's own trust setting, because it is the model that proposes it. The card
  shows what the `/brain` command shows before a remote brain: where it is, whether the connection is
  encrypted, and that what is typed and what its tools read goes there.
- **Level `change`, not `cloud`:** the switch itself sends nothing (the conversation starts fresh and the old
  one is not sent). This lets the question be asked in the speech bubble and answered by voice. It is not on
  the "don't ask" list and cannot be put there.
- **Made after the answer:** the brain that is answering cannot be replaced while it answers, so the tool only
  notes the wish and the interface switches once the answer is out, without asking a second time.
- He is also told, in the line about himself, which brain and model he is using right now.

## 2026-11-30: An online voice (ElevenLabs), under the cloud rules

I want a better voice for push-to-talk answers and have an ElevenLabs key.

- **The core decides and fetches; the voice service only plays.** Sending text out is a security decision, and
  the key belongs in the core with the other sealed keys. The core asks ElevenLabs for the speech
  (`speech.py`, standard library HTTP, HTTPS, no redirects, 8 s, size cap), writes one WAV file into a private
  folder in the runtime directory, and the voice service plays exactly such a file and nothing else.
- **What may go out is a pure rule** (`speech.why_not`): the voice must be chosen (a setting whose choosing
  shows a card), the answer wanted aloud, a key stored, the conversation not one that read a local-only folder,
  the text free of secret-shaped strings, and the month's character limit not reached. Otherwise the local
  voice says it. Only plain words go (no code, no addresses), at most 600 characters.
- **Money:** characters are counted per month in a small private file and logged as `voice_run` (a count, never
  the text); raising the monthly limit asks.
- **Not verified yet:** the real service's answers to a bad key or a used-up quota (its documentation does not
  list them): any answer but 200 is treated as a failure and the local voice takes over.

## 2026-11-30: Images for a brain that can look at them

I wanted to paste or attach an image for a model to look at. The local model is not multimodal, so in
practice this is for cloud chat brains.

- **Per brain, off by default:** `images = true` in a chat brain's profile; switching it on asks.
- **Two ways in, both checked in the core:** a paste comes from the avatar in parts (a protocol line is 64 KB)
  and is put together and checked whole; a file is read through the permission engine like any file he reads.
  Only real PNG, JPEG or WebP data counts, by its first bytes, up to 5 MB, four at a time.
- **Leaving the machine:** a card that names each image and the destination, as often as that brain's profile
  asks; a file from a local-only folder does not go unless the profile opens those folders; the audit log
  records a count and a size, never the image.
- **Kept for three more questions**, then dropped, so that follow-up questions work without the images being
  resent (and paid for) through a whole long conversation. Not stored in saved chats or notes.
- **Not verified yet:** that my cloud brain accepts images in the OpenAI-style form the core sends
  (`image_url` with a data address). The first real use shows it.

## 2026-12-09: Rules relaxed after a week of daily use (approved by me)

Her log for the week shows the path rules almost never refusing anything (three refusals); what got in the
way was asking. Changed:

- **Opening an app, a file or a note is "don't ask" by default** (43 cards had been answered for those). The
  guard that matters is kept and made exact: after a tool result that holds *content* (a file's text, search
  hits, a cloud answer) a change asks again; after a result that is only names (apps, files found, a folder's
  listing) it does not. Each tool declares which it is (`gives_content`).
- **`obsidian://` only inside a typed tool** (`open_note`): the general link tool still takes `http(s)` only.
- **One typed exception to "no network settings":** `tunnel_switch` turns the owner's one named WireGuard
  connection on and off through NetworkManager as the ordinary user (NetworkManager allows the logged-in
  user to switch connections: no root, no sudo rule, no helper). It always asks, cannot be put on the "don't
  ask" list, refuses a connection that is not of type `wireguard`, and is not offered to a brain elsewhere.
- **Changing brain by asking follows the target's trust:** going to a brain on this machine needs no card; a
  cloud brain asks as often as its own profile says.

Kept as they were, by my word: no free shell, the secrets denylist, and a confirmation before file
contents (images included) go to a cloud brain.

## 2026-12-09: "Open at line N" was never reaching the editor

The command was `ghostty -e nvim +287 FILE`. Ghostty takes arguments that start with `+` for itself, so
Neovim never saw the line (checked by having the editor write down its own arguments). The vi family is now
told the line as `FILE -c 287`. And "it is open at line 287" is no longer said on trust: Neovim is started
with a socket and asked which line it is on; the tool's result says `verified` true or false, and she is
told to say which.

## 2026-12-09: Mr. Kiri becomes Abel: an overlay that is hidden until called

After a week of daily use I reworked the project's face. The sprite character that lived on the
desktop (wandering, sitting on windows, a speech bubble over his head) is gone; the state before is the tag
`kiri-v1`. What replaces it:

- **Hidden by default.** She appears for the owner's key, a notice, a spoken exchange (and later a wake word).
  The rule is a three-line state machine (`overlay.rs`): the key and a notice make her stay until put away; a
  spoken exchange brings her and lets her leave by herself.
- **She can never block the desktop.** The old full panel held the keyboard exclusively until Esc, and the
  small chat box took the focus whenever it opened, also for a notice or a question: with it up I
  could not type or move windows. Now the overlay surface has no keyboard interactivity and an empty input
  region; no surface is ever keyboard-exclusive; the chat box takes the keyboard only when the owner opens it
  (`kiri chat`, or the full panel), and a question never opens it with focus: it is asked on her card, or the
  box appears without the keyboard. Checked live: the focused window is the same before and after she
  appears and after a notice.
- **A procedural orb, drawn on the CPU.** A GPU shader was the obvious way, but the local model fills the
  video memory, and with it full a new graphics context cannot even be created (that broke my
  screenshots in November). The mist is computed per pixel on a 72 by 72 grid at 20 pictures a second and
  scaled to 190 pixels: about 2% of one core while shown, nothing while hidden (the clock runs only while the
  orb is mapped), 6.6 MB of private memory at start against about 22 MB for the sprite character.
- **Her colour is the brain** (a `colour` per brain profile; green on this machine and blue elsewhere unless
  set), told by the core in a `brain` message; **her pulse is her speech**: the core sends one `word` event
  per word at the pace the voice reported.
- **Kept:** the core, the tools, the rules, the audit log, saved chats, memory, voice, images, the panel's
  pages. **Dropped with the character:** the behaviour engine, sprites and faces, the tray icon.

## 2026-12-09: The chat window redesigned: a top bar, five sections, a drawer with her in it

I found the old window (a flat terminal-style panel, ten text tabs, the character in a left column)
dated. Three layouts were mocked up in a web page first (a rail, a top bar with a drawer, an orb stage); the
owner chose the top bar with a drawer, with her orb moved from the bar's corner to the bottom of the drawer.

- **Five sections instead of ten tabs** (`pages::Section`): Chat; Library (saved chats, memory); Models
  (brains, local models); Settings (voice, behaviour, privacy); Activity (log, about). The ten pages and what
  the core sends for them are unchanged: a section is only a grouping in the avatar, tested to hold every
  page exactly once.
- **The accent is one named colour** (`@abel_accent`), defined in a style of its own that is reloaded when
  the core names the brain's colour: every other rule refers to it, so nothing else is recoloured by hand.
  Warnings moved from red to amber, because red is now a brain's colour.
- **Zoom** is a percentage on the conversation only (70 to 220, steps of 10), again a one-line style of its
  own, kept in the avatar's state file.
- **Markdown** grew from bold and code to headings, list items, slanted text and links (a link is spelled
  out as "words (address)", never something to click). The rule stays: escape first, then add only tags this
  code writes; a test checks that the result nests properly for awkward input, and what is inside a code span
  is left exactly as written.
- Still GTK labels and boxes: no web view, no new dependency. Fade-ins are CSS animations.

## 2026-12-09: A direct chat with the local model, and the model server's defaults

I wanted a page to talk to the local model itself (no persona, no filters, sampling selectable) and
to change some of the model server's settings from the panel.

- **Safe by what it lacks, so the usual rules are not bent.** The direct chat has no tools: whatever the
  model writes, nothing acts on it. It talks only to an `http` server on this machine (checked when it is
  built), so nothing leaves. Its conversation is in memory only: not in saved chats, notes or memory. The
  audit log gets an event with sizes, the model and token counts, never the text.
- **It never loads a model.** An unloaded model answers "no model is loaded": loading takes most of the
  graphics memory and stays the owner's own act (the Local models page is beside it).
- **A thinking model**: the server returns the reasoning apart from the answer. It is shown dimly above the
  answer and never sent back. A low `max_tokens` can end the answer inside the thinking: that case is told
  as such instead of "the model returned nothing" (found on the first live try, with 60 tokens).
- **The server's defaults go through the server's own interface** (PolyStrata's `/config`), never by editing
  its file: the server validates each value and keeps a backup. Only nine of its keys are offered (sampling,
  thinking budget, idle unload, memory left free, two context-overflow switches); its network, key and
  program-running settings are not on its own list, and ours is shorter still.
- **Context size is not offered.** It is an engine option fixed in the server's run config when a model is
  installed; the server's interface does not expose it. Changing it would mean editing another project's
  file by hand.

## 2026-12-10: The internal names follow the rename

Everything that was called `kiri` inside is `abel` now: the packages `abel_core` and `abel_voice`, the `abel`
command, the binary `abel-avatar`, the sockets (`abel.sock`, `abel-notify.sock`, `abel-voice.sock`), the
settings, state and data folders, the unit names, the environment variables (`ABEL_LLM_BASE_URL`). Entries
above this one use the names of their time.

- **Done in one step, with no second set of names.** A program that answers to two names keeps both forever.
  On my machine the folders were moved, the services replaced and the key binds and hooks edited by
  hand, each with a backup; there is one user, so no migration code was written for it.
- **One exception: sealed keys.** A key file is bound to the credential name it was sealed under, which
  contained the old word. Re-sealing would have meant opening every key just to rename it, so a key that does
  not open under the new name is tried under the old one; a key stored from now on gets the new name.
- **The wake phrase** is "Mister Abel" for now, with the old rule (the bare name is too close to ordinary
  words for a speech recogniser's transcript). It is off by default and is replaced by keyword spotting in the
  next phase.

## 2026-12-10: Spoken commands by keyword spotting, as two-word phrases

I wanted her to appear and disappear by voice with no language model loaded, and a wake word.

- **Measured before choosing** (about 800 synthetic clips from the nine installed voices, clean and noisy).
  The speech recogniser she already had heard "Abel" 76%, "appear" 29% and "disappear" 90% of the time, at
  about 680 MB: too unreliable and too heavy to run all the time. A keyword-spotting model (sherpa-onnx, its
  small English model; both Apache 2.0) found the bare words 55 to 94% of the time but fired on "table",
  "cable", "label" and "a pair": one in six short look-alike phrases.
- **Two-word phrases instead** ("Abel, appear", "Abel, disappear", "Abel, listen"): found about nine times
  in ten, with false triggers only on phrases built to sound like them ("the label glistens"). I
  accepted the phrases in place of the bare words. Her bare name does nothing.
- **One model, a stream per phrase.** Finding a phrase resets a stream, which swallowed a second phrase on
  the same stream.
- **The model's memory is cleared after a second of quiet, and it is not run in a quiet room.** On one
  endless stream it found far fewer phrases when other talk came shortly before; cleared after a second of
  quiet it did as well as on a fresh stream (sooner than that loses phrases: it reports one up to 0.7 s
  after it ended). While nothing is loud it is not run at all, with half a second kept from before the
  first loud frame: a quiet room costs under 0.1% of a core, talk about 2 to 4%, about 93 MB in all.
- **The model is fetched on request** (`abel-voice install keywords`) from one fixed address, checked
  against a pinned SHA-256, and only its four named files are written, under plain names: nothing else in
  the archive is unpacked, whatever its path says.
- **Nothing is transcribed.** Sound goes into the keyword model and one of three words, or nothing, comes
  out; the old wake phrase, which ran the recogniser on everything said in the room, is gone. "Abel,
  listen" starts the same capture as the key but is marked as not the key: anyone in the room can say it,
  so a spoken yes after it does not count.
- **Synthetic voices are not my voice.** The sensitivity (`BOOST`, `THRESHOLD` in `keywords.py`) is
  to be tuned once I have tried it.

## 2026-12-10: After my first try of the overlay and the spoken commands

- **A notice's card leaves by itself** (20 to 25 seconds, twice an answer's time). She still stays on screen
  after a notice until dismissed, as designed; the card under her did too, and sat over my work.
- **Her card says when she is listening.** "Abel, listen" and "Abel, appear" looked the same: she appeared.
  The card is replaced by what she heard, or taken away when nothing was said.
- **"Abel, listen" is favoured more than the other two phrases** (`keywords.OWN`). I, not a native
  English speaker, was heard on it less reliably than on the others; on the synthetic clips the looser
  setting found the same phrases and the same few look-alikes.
- **`abel-voice try`** listens for 45 seconds and prints, for each stretch of talk, whether a phrase was found,
  found only with a far more sensitive setting, or not at all. It records nothing: tuning is done from what
  it prints, not from stored audio.

## 2026-12-10: Misheard speech: my words, and a model that knows it was spoken

My spoken requests were misheard ("iperland" for Hyprland, "our" for "hour") and her brain took
the text literally. Three measures, cheapest first:

- **The model is told when a request was spoken** (`ipc.SPOKEN_NOTE`, for that request only): words may be
  replaced by ones that sound alike, read for what was most probably said, ask only when two readings would
  lead to different actions. This is a hint about the user's own words, not about content she read.
- **A list of the owner's words** (`voice.words`, at most 40 short entries, checked the same way by the core
  and the voice service) is given to the recogniser as part of its initial prompt. It never leaves the PC.
- **The hearing model stays `base.en`.** Measured on 32 synthetic sentences with the troublesome names
  (4 Piper voices, CPU, 4 threads): base.en found the key word in 16 without the list and 20 with it, at
  0.5 s a sentence; small.en 13 without and 24 with, at 1.9 s and about 1 GB while loaded. The list is what
  helps; the bigger model is a choice on the Voice page for whoever accepts the delay. Synthetic voices do
  not have my accent, so my own try decides.

## 2026-12-10: Switching the spoken commands on asks with a card

Turning on "Listen for her spoken commands" makes the microphone listened to all the time. Nothing leaves the
PC and nothing is kept, but it is the one voice setting that changes what the machine does while the owner is
not using her, so it now asks like the other widening settings (`WIDENS["voice.wake_word"] = TURNED_ON`).
Switching it off never asks.

## 2026-12-10: Pages as tiles (part 1 of the interface redesign)

Design: `docs/interface-redesign-design.md`; plan: `docs/plans/2026-12-10-live-pages.md`. Protocol 10.

- **The core still decides everything.** A page says how a setting should be drawn (`control`, range,
  options, badges); that is presentation. What a change may do is judged when `settings_set` arrives, as
  before. Undo is an ordinary change, so taking back a tightening asks like any other loosening.
- **A slider only for a number with limits no wider than 10,000**, in steps of a round figure; budgets and
  the monthly character limit stay fields to type in.
- **Quick actions are asked for by the avatar** (`quick_get`), not pushed after every state: a pushed message
  would arrive in the middle of every exchange an older avatar or a test reads in order.
- **The time under an answer is the model's own working time**, so the speed is right even when a
  confirmation card waited in between.
- **Measured** (release build, against a second core beside the running one, the same way for the build
  before this work and after it): hidden 0% of a core and 36.6 / 36.9 MB (before / after); full window on the
  brains page 58.1 / 61.4 MB; on the voice page 59.4 / 58.2 MB and about 3% of a core (her orb moving in the
  drawer; 3.07 / 3.02); after closing the window the memory stays where it was in both builds. The numbers in
  that test session are higher than on my desktop session (its own D-Bus session, no settings
  portal); the comparison between the two builds is what counts.
- **Not tried by hand** (an agent cannot click): every control on a page, choosing a brain card, Use, the
  saved line and Undo, a refused change going back, Copy, the quick actions.

## 2026-12-11: Second round on the pages (my first look)

I tried the tiles and asked for four changes, chosen from a second mockup. Protocol 11.

- **Brains are a grouped list, not cards.** The coloured glow and the small orb on each card read as noise.
  A brain's colour now shows only on the row that is chosen or in use.
- **The model server's defaults are controls.** Sliders and switches under plain names, in three tiles. The
  server reports no ranges, so the core gives each slider one of its own; the server still checks every
  value. A setting nothing is set for is marked DEFAULT and its control rests at a sensible place; Reset
  sends the value `default`.
- **These settings travel as `settings_set`.** Fields named `server.*` and `direct.*` are not in the settings
  files. The core hands them to the same code as `/server set` and `/direct set`, so a page can do nothing a
  typed command could not, and no card is involved: they loosen nothing.
- **The direct chat owns its page.** One line on top; its settings open in the drawer on the right, in place
  of the readouts, so a value can be changed while the conversation stays in view.
- **The log is read, not searched.** Today's figures (counted from the newest 2000 events), filter chips in
  place of the typed filter, and one plain line per event grouped by day, in this machine's time. Only the
  fields on the allowlist are shown, as before; a click shows them by name.

## 2026-12-11: Basalt as a second local model server

I want to move from PolyStrata to Basalt for a newer model. Both are supported; which one is used
is only the local brain's address.

- **Probed before changing anything** (Basalt 0.7.3, on my card): the chat API is the same; thinking
  is streamed as `reasoning_content`, then the answer, then the tool calls; one turn may carry several tool
  calls (the agent loop already runs them one after another, each through the permission engine).
- **Load and unload.** Basalt has no `/api/models`. The model manager recognises it by its `/v1/models` rows
  (`owned_by` "basalt") and then uses `POST /v1/load` and `POST /v1/unload`. A name is still only sent if the
  server listed it first.
- **Sampling defaults are kept by the core for Basalt.** It has no interface to change its defaults while it
  runs (they are keys of its configuration file). The values the owner sets on the Models page are kept in
  `server.json` beside the audit log (mode 600) and sent with each of her own requests. Only five known
  names, each a number in a fixed range, are ever read from that file: a broken or edited file sends nothing.
  The direct chat keeps its own values, as before.
- **Not offered for Basalt:** memory left free, idle unload and the two context switches. Changing them means
  editing the server's file and restarting it, which is the owner's to do, not a page's.

## 2026-12-11: How she got there (part 2 of the interface redesign)

I wanted to see what the model thought. Protocol 12.

- **Streaming only when someone watches.** The model client asks for a stream when it is given a listener for
  the thinking; every other caller (the eval, notes about a conversation, summaries) gets the plain request
  as before. A server that refuses a streamed request is asked the plain way from then on, and thinking it
  returns with the answer is still shown.
- **The answer itself is not streamed to the window.** Only thinking and tool steps are live; the answer
  arrives whole, so a tool call is never shown half-written and nothing changes for typing in step with blips.
- **Thinking is shown, never kept or reused.** It goes to the chat window, which holds it for the newest 20
  answers. The audit log records its length. It is not in saved chats or conversation notes and is not put
  back into the conversation the model sees.
- **A tool step shows places, not text.** One table (`steps.SHOWN`) names, per tool, the arguments a step may
  show. A test fails when a tool is offered to the model without an entry, and when an entry names a
  free-text argument.
- **A switch, on by default** (`[assistant] show_steps`): off, nothing is sent and no stream is asked for.
  Changing it asks nothing: it only concerns what the owner sees on their own screen.
- **Not built:** steps for cloud agents (their run stays one step), and a clock that keeps counting on the
  live card between steps (its time moves when a step arrives).

## 2026-12-11: The listening pill and microphone sensitivity (part 3 of the interface redesign)

I wanted to see that she hears me when I talk to her, and my microphone picks up my
headphones. Built as designed in `docs/interface-redesign-design.md`, with these choices:

- **A level is a place on a meter, 0 to 1,** on a logarithmic scale (-50 dB to 0 dB): a quiet room sits near
  the left, speech in the middle. The sensitivity setting is a place on the same meter, so the mark the owner
  drags is the number that is stored (`sensitivity` in `voice.toml`; 0 means she learns the room, as before).
- **One gate, three users.** Sound under the mark is not speech for a request (`hearing.Listener.floor`), is
  never given to the keyword model (`keywords.Spotter.hears_from`), and is sent as 0 for the pill, so its
  bars move for the owner's voice only. It is a loudness gate, not echo cancellation: headphones louder at
  the microphone than a quiet voice cannot be told apart from it.
- **Levels travel on a line of their own.** One connection per stretch of listening, one number per line,
  thinned by the core to about twenty a second. They are not voice events (those are rate-limited per
  minute) and are never logged.
- **The pill is its own layer surface** (`abel-listen`): no keyboard, no clicks, built when the microphone
  opens and destroyed when it goes. It replaces the LISTENING card under the orb. It says THINKING from the
  moment the microphone closes, because recognising and answering are one wait for the user.
- **The Voice page's meter opens the microphone only while it is on screen.** The avatar asks, the voice
  service stops by itself after five minutes if nobody tells it, and the core stops it when the avatar goes.
  Only loudness is worked out.
- **"Set it for me" lives in the avatar.** It measures four seconds of the room and five of a sentence from
  the levels the meter already gets, and proposes a mark two fifths of the way from the room's loud moments
  to the voice's ordinary loudness. The owner takes it or not; taking it is an ordinary change of the
  setting. Changing the setting asks nothing: it changes what counts as speech, not what she may do.
- **Not built:** a Test button for her voice on the Voice page, and the words inside the pill (part 4).

## 2026-12-11: Words that form (part 4 of the interface redesign)

I wanted to see my words appear while I speak, inside the listening pill. Protocol 14.

- **A second, streaming recogniser, for the eyes only.** whisper only runs once the user has stopped, so
  the words while speaking come from a small streaming model (`voice/src/abel_voice/live.py`, through the
  `sherpa-onnx` library that the spoken commands already use: no new dependency). What it makes out is
  shown in the pill and nowhere else: the core never takes it for a request, a command or a yes or no,
  gives it to no model and logs nothing of it. What she is asked is still whisper's text of the whole
  utterance, which takes the live words' place in the pill when the user stops.
- **The model:** `sherpa-onnx-streaming-zipformer-en-20M-2023-02-17` (English, about 20 million
  parameters, Apache-2.0), the int8 files only (44 MB on disk). Chosen for its cost, not its accuracy:
  measured on this machine, 0.1 to 0.3 s of one core for 3 to 5 s of speech, loaded in a quarter of a
  second, on the CPU. It gets names and unusual words wrong ("Hyprland" became "hyper land"); the owner was
  told, and whisper's text replaces it. Installed with `abel-voice install live` from a fixed address,
  checked against a pinned SHA-256, and only its four named files are written.
- **Only speech reaches it.** It is fed the utterance's own frames (from just before the first word), so
  sound under the sensitivity mark or under the learnt room is never made into words. When no avatar is
  taking the levels, the words are not worked out at all. A model that is missing or fails leaves the bars.
- **One line for levels and words.** The words go over the levels connection as JSON strings between the
  numbers, at most five a second from the voice service and ten a second to the avatar, 200 characters.
- **A setting:** "Show my words as I speak" (`voice.live_words`, on by default, applied on reload).
- **Also in this round:** the level bars lagged the voice because the recorder (`pw-record`) hands its
  sound over in blocks of an eighth of a second when its output is a pipe; it is now started unbuffered
  (`stdbuf -o0`: 21 ms pieces), levels go out 25 times a second, and the voice service logs which spoken
  command it heard.
- **Not built:** a Test button for her voice on the Voice page.

## 2026-12-15: A cloud teacher, and a review of the knowledge map

- **A course can be given to a brain elsewhere**, for everything or for the plans only (decision 3 of the
  teaching design). It asks as that brain's profile says, per plan and per session rather than per turn: a
  card on every answer would make a lesson unusable, and the card names everything a turn sends.
- **The checks are made when something is sent, not only when the teacher is chosen**: material added later,
  a folder that became local-only or a brain's narrowed folders count at once.
- **An independent review of the map** found twelve defects, all fixed. The ones that could lose something: going
  over a finished step and stopping left it unfinished; a place whose file had become a link to a launcher
  would have been opened. A large course could not be linked to its files by adding its folder again.
- **The map is laid out from a fixed edge**, in the order the courses were made: a new course moves no other.

## 2026-12-15: App mode, project terminals and the plan (designed, not built)

The design is [`app-mode-design.md`](app-mode-design.md). My choices:

- **A real window beside the overlay**, one process for both. The overlay stays the default at login. The window takes the
  place of the full-size chat.
- **Built around projects and their terminals**, shells and agents alike, because I lose track of terminals across many
  projects. Chosen over a chat-first and a plan-first layout.
- **tmux under it, as a service of its own**, so that terminals outlive a restart of the core. **VTE draws them**, fed by the core:
  the avatar still starts nothing.
- **ABEL never sends anything to a shell.** To an agent she sends only a text the owner said yes to in full, and never an answer to its
  permission question. Her model gets no tool for any of it.
- **Agent state comes from the hooks, not from reading screens.** A screen is read only when the owner asks, by the local brain, as untrusted text.
- **Agents work in a git worktree** unless the owner picks the real folder; three at once at most. A worktree is not a sandbox, and
  hiding ABEL's sockets from an agent stops accidents, not intent: both are said where the owner decides.
- **A plan with revisions and checked hand-offs.** The owner approves it, hands over each objective, and alone marks one done.
- **Points replace the mist**, everywhere, drawn with cairo: a loose, wandering cloud when she is calm, which gathers into a sphere
  with turning layers only while she thinks. Measured: about 2% of one core while it moves at its largest, under 1% calm.

## 2026-12-15: The points avatar, as built

The mist is replaced by the points of [`app-mode-design.md`](app-mode-design.md), part 3. What building it decided:

- **The motion is shared, not the picture.** The mist was one picture scaled to every size; the number of points depends on the
  size, so every orb of hers draws its own from one common figure, which moves by the time that really passed.
- **The dots are written into the pixels by hand.** Filling 420 circles with cairo took 0.6 ms a picture, and 7 to 11% of one core with
  the overlay and the full window both open while she thinks. By hand it is 0.06 ms, and looks the same.
- **The clock follows what she does:** 30 pictures a second, none when she stands still or is hidden. Calm had 10 at first; I
  saw it step beside her thinking, so it has 30 too. That took the calm overlay from 0.4% to 1.1% of one core (the mist: 1.6%), and with the full
  window open too from 1.5% to 3.6% (the mist: 3.0%).
- **While she waits for a yes or no she is calm:** it is the owner's turn, not hers. **She arrives and drifts apart on the overlay
  only:** in the window every change of page would play it again.
- **A soft dark shade behind her, on the overlay only** (my choice): over a white window the pale points almost vanished. It comes,
  goes and sinks with her. It is drawn once and kept: worked out for every picture it took the overlay from 1.1% to 3.1% while she
  thinks, kept it adds about half a percent.
- **Trouble is shown for its six seconds.** The core says "idle" right after an error, and that used to end the picture before it could be
  seen. Anything else she begins to do still ends it.

The whole avatar process before the shade and with 10 pictures a second when calm, release build, 20 seconds each, as a share of one core, and its private memory:

| | Mist | Points |
|---|---|---|
| Calm, overlay | 1.6%, 9.3 MB | 0.4%, 9.7 MB |
| Thinking, overlay | 1.9%, 11.5 MB | 1.4%, 11.9 MB |
| Calm, overlay and full window | 3.0%, 12.0 MB | 1.6%, 12.4 MB |
| Thinking, overlay and full window | 3.0%, 12.1 MB | 3.3%, 12.5 MB |
| Less motion, overlay | 1.6%, 9.3 MB | 0.05%, 9.3 MB |
| Hidden | 0% | 0% |

## 2026-12-16: Projects and shells, the core's half

The first part of app mode's terminals: the core keeps projects and shells, and `abel term` uses them
([plan](plans/2026-12-16-desk-core.md)). What building it decided:

- **The desk has connections of its own.** The avatar's conversation is not read while a question is answered or a card is open, and a
  terminal can print without end: neither may hold up the other. They exist only beside a connected avatar.
- **tmux runs as a transient user service.** Nothing is installed and nothing runs until the first shell. It has its own socket and
  settings, binds no key, and gets none of the core's environment.
- **Silence is not the end.** When tmux does not answer, nothing is marked as ended and nothing is closed.
- **A window that falls behind is told of a gap and gets the whole screen again;** nothing piles up in the core. One that takes nothing
  for ten seconds loses its stream, because tmux would otherwise hold up the program itself.
- **Closing what still runs is asked in the window,** not on a confirmation card: a card would block the conversation, and the one who
  asks is the owner. **`abel term` sends a folder and no command.**
- **The log says that a terminal was started, ended or typed in, and how many bytes,** never a folder, a title, a command or a key.
- **No model has any way to it:** no tool, no slash command, and a test that says so.

What was tried first, with tmux 3.8a and plain programs on private sockets:

| Found | So |
|---|---|
| `tmux -D` under `systemd-run --user` answers after 24 ms | no unit file to install |
| An argument that is `;` or ends in `;` is taken as the end of tmux's command | such arguments are quoted |
| `-c FOLDER` goes through tmux's formats, in which `#(...)` runs a command | the folder is the working directory of the tmux call itself |
| A single argument as the program goes through a shell; several do not | always two or more |
| `send-keys -H` carried 114,000 bytes in pieces of 512, all of them, in 0.64 s | pieces of 512 |
| A reader that stops gets `%pause`, or holds up the program: which of the two is a matter of timing | the gap, and the ten seconds |
| The end of a program shows only through a subscription | `refresh-client -B` |
| `capture-pane` gives no modes (full screen, mouse, cursor keys); `display-message` has them | both are asked for a whole screen |
| A dead pane keeps whoever is attached to it | a `pane-died` hook lets go of them, so `exit` gives the prompt back |

Measured with three idle shells, 60 seconds each: tmux 2.8 MB of private memory, the core 44.0 MB (43.4 before); processor 0.12% of one core
while a window watches the desk, nothing measurable while none does.

## 2026-12-16: the window

`abel app`, protocol 19 ([plan](plans/2026-12-16-app-window.md)). It takes the place of the full-size chat. What building it decided:

- **One conversation, moved and not built twice.** It is in the small box while that is open, else in the window. Moving it answers
  nothing: only a click on No, or Escape in the box, says no.
- **No key pressed in a terminal does anything else,** except the seven the window keeps. A card never takes the focus.
- **The terminal widget runs no process and answers nobody.** VTE's answers to programs' questions are dropped by their shape, since tmux
  has answered already; links are off and titles are ignored.
- **A hidden terminal has no stream.** At most two are shown, of the four the core allows.
- **The core gives the window its focus** (`window_go` with `app`): Hyprland, as the owner has set it, gives none to a window that asks. The call is
  `hyprctl dispatch 'hl.dsp.focus({ window = "address:0x..." })'`.
- **What is shown follows the width,** and a window cannot be made narrower than what it shows: the row therefore stands in a frame that asks
  for little and never scrolls.

| Found | So |
|---|---|
| Moving the conversation takes 0.4 ms; half-typed line, cursor and scroll position stay | one conversation, moved |
| VTE's answers begin with `ESC P`, `ESC ]`, or `ESC [` and end in one of `c n R t x y {`; some come late | told by shape, not by moment |
| `OSC 52` neither reads nor writes the clipboard; `ESC [8;...t` does not resize | nothing to switch off |
| GTK redraws one row of pixels too few when a label changes: tops of old letters stay | a background too faint to see comes and goes |

Measured on one core, 10 to 20 seconds each: the window open with one idle shell 0.8%, empty with her large figure 1.5%, the overlay alone 1.1%,
hidden 0; a key every 50 ms 1.0%, a full screen redrawn ten times a second 1.4%, a flood of output 27% with a longest wait of 20 ms.
Private memory 19 MB, against 14 hidden.

A security review before the push (2026-12-16) changed four things. Text sent with "Ask ABEL about this" is marked `quoted`, and the "don't ask" list
does not hold for that request: a program wrote it, not the owner. (Text pasted by hand is not marked: it cannot be told from typing.) Yes on a
question works only 0.4 s after it appears, so a double click cannot answer the next one. A program's name is cut at 60 characters. A folder whose
name is not valid text no longer stops the list of other windows.

## 2026-12-16: Coding agents in the terminals

Protocol 20 ([plan](plans/2026-12-16-agents.md)). Built with a stand-in program; no real agent was started for it.

- **The state comes from the agent's hooks, never from its screen.** It is kept in memory only: after a restart of the core it is "not known", because an old "done" could stand
  over an open question by then. A conversation inside the agent's own terminal does not speak for it.
- **A prompt is sent only in the state "done",** looked at again between the text and Enter. The text goes in as one block (bracketed paste), without control characters. A text
  that begins with `!`, `/`, `#` or `-` is refused: these are commands to the agents.
- **"Half typed" is a question, not a refusal.** Whether something stands in the agent's line cannot be seen, only that keys went there since its last turn. tmux tells typing
  from outside ABEL by the whole second.
- **The main socket and tmux's are in one folder, hidden from an agent** with bubblewrap. This stops accidents, not intent: an agent runs as the owner. A side effect:
  `sudo` does not work in there.
- **The agent's PATH is the one of the owner's login shell,** read at each start: the PATH of a user service lacks `~/.local/bin`. The menu therefore does not know which agents are
  installed; the card does.
- **A first prompt has at most 12,000 bytes,** since tmux takes 16 KB a command.
- **Removing a worktree is never forced, and its branch stays.** New files count as work whatever the repository's config says, and so do commits on no branch. Ignored files do go,
  and the card names them first: refusing would mean that a folder with a build in it can never be removed.
- **Looking at a repository runs none of its programs:** hooks, file monitor, outside diff and text converters are off, and so are the `filter.*` programs of its own config. Only making the worktree
  runs those filters, because the files would be wrong without them.
- **A conversation that is not heard to end is not waited for.** `/clear` should bring a "gone", but one can be lost. So while the known conversation is idle, another that begins to work is believed,
  until the older one is heard from again. Found by the review: before, "your turn" could stand over an open question.
- **After a question is answered the line still counts as half typed,** and after a restart of the core too, until a turn is seen to begin.
- **Cost:** with three agents at work the window takes 2.0% of one core and the core 1.3%, the same as without them.
- **The shell in the terminals is the account's, or one the owner picks** (`[assistant] shell`: bash, fish or zsh, if `/etc/shells` has it). Completion and suggestions are the shell's work, not
  tmux's. If the chosen one is gone, the account's is used: a missing program must not keep ABEL from starting.
- **The git tools had the same gap as the worktrees** (found by the review, fixed 2026-12-17): `git status` and `git diff` ran a `filter.*.clean` program of the repository's own config, and of a
  submodule's. Filters of the repository are now off for both, and submodules are not looked into, so uncommitted changes inside one are no longer shown.

## 2026-12-17: The knowledge map as a galaxy

- **I chose the galaxy for knowledge and lines of light for a project's plan,** from three mockups. Of the old map one thing is given up: dragging a point to another place.
- **The lights are added up by hand at full size (at half size, stretched, the dust looked blurred next to the mockup: about 1 ms more a picture), the widest glows at an eighth; discs, rings and lines are GTK's nodes; a name is a small picture made once.** The first version, one full-size picture,
  cost 4.6 to 8 ms with everything; this one 4.7 ms at 1640 x 1000 with 25 of 28 steps lit (GTK's CPU renderer, the one the avatar uses).
- **So it turns at 12 pictures a second, 15 while the links of a point show and 30 while something is on its way.** Measured in the running window on my desktop (the whole avatar, % of one core, the calm
  points beside it included): 1.9 without the map, 4.7 with one course of 10 steps at 1500 x 866 (4.4 with the dust at half size), 5.8 at 1880 x 1020 and 5.3 to 6.1 with two courses (half size), 1.8 with the map behind another page. Many records cost more:
  about 5 ms a picture with 400.
- **Names are drawn eight to a picture, 150 at most.** All at once, a search with 428 hits stopped the whole avatar for 0.7 s.
- **The avatar's release build is `opt-level = 2`, no longer "s":** the hand-written loops are twice as fast, the program 0.4 MB larger.
- **Courses stand in rows of two, not in one row** (the plan said one row): three in a row used a third of the window's height.
- **Close up it turns about the point in the middle of the view,** so what is looked at stays (at first it stopped, and I had to zoom out for it to move). It does not turn while something is chosen, pointed at, searched or held.
- **Trying it without a window on my screen:** pictures are drawn off screen (`sky::tests::pictures`), and the widget is worked by its handlers on GTK's Broadway backend (`map_view::tests::by_hand`).
  Broadway's server crashes on the whole app window, and Hyprland does not start without a real display, so the whole app cannot be tried that way yet. It was tried on my screen, with my leave.

## 2026-12-17: A project's plan, and hand-offs

- **The plan lives in `desk.db` beside the terminals, and the desk stays the only door to it.** No model has a tool, a slash command or any other path to a plan, a hand-off or a
  terminal. Drafting gives a proposal and nothing else; accepting, editing, handing over and marking done are the owner's buttons. What an agent writes about being finished is not read.
- **The local brain drafts only for a project without objectives,** from the goal and notes the owner typed, the names at the top of the folder and the first 8 KB of its `README.md`, each
  under the owner's rules for folders. Merging a second draft into a plan with work in progress has no answer that is always right. A README written to mislead can shape a proposal, never
  an action: the owner reads the plan before it is theirs and the brief before it is sent.
- **At most 40 objectives, on two levels, and a number is never used again** in a project, also after its plan was thrown away, so an old brief or branch never names another objective.
- **The brief is a sent text:** at most 8,000 characters, through the same checks as the composer, shown whole and editable on the card. Every check is made again at the yes; the plan's
  revision is part of the yes, so a card that is out of date is refused ("Look again" keeps the edited brief), and two yeses start one agent.
- **One objective in progress for each terminal.** "Changed since it was handed over" is kept for each objective, not read off the plan's revision, or one edit would mark them all.
- **An objective that builds on work that is done but not merged** may begin its branch from that work; with more than one such branch the card says what will be missing.
- **The core stopping between the yes and the start** leaves the objective "in progress, nobody on it", with "Take it back": until the new agent is tied its terminal is `starting`, never one of the owner's. A claim taken back meanwhile is not tied, and its agent does not start (found by the review).
- **Which agent gets which kind of work** is `kinds` in `agents.toml`; an agent without a first prompt is listed on the card, greyed, with the reason.
- **The Plan tab is a list with the chosen objective beside it,** for now. The design needs that list anyway, for narrow windows, long plans and the keyboard; the lines of light come next.
- **After a hand-off the desk names its terminal as new,** as after a start: the core's answer comes before the desk that has the new terminal in it.
- **Cost:** a plan of 40 objectives adds 0.3 ms to each look at the desk (one every two seconds while the window watches); drawing the tab again for a desk that changed takes 2.7 ms in a
  debug build. While nothing changes no desk is sent, so nothing is drawn.
- **Tried without a window on my screen:** the tab and the card are worked by their own buttons on Broadway (`plan_view::by_hand`, `handoff_card::by_hand`), with pictures through
  cairo; the whole way with an agent is a core test with the stand-in. Neither the whole window around them nor a real agent was tried.
- **Files lists the owner's own terminals too, one for each folder, with what is not committed there** (my call, 2026-12-17: an agent typed into a shell showed "No agent in this project").
  ABEL does not know when such an agent began, so its changes and the owner's are shown together, from the last commit.
- **What the owner wants for the whole project is kept with the plan** (my call, 2026-12-17: a plan written by hand
  should still carry everything they want). The notes beside the goal are no longer thrown away after a draft: they are
  the plan's `wants` (at most 4,000 characters), shown under the goal, edited with it, and added to every hand-off's
  brief, so each agent gets them too. Protocol 22.
- **The plan as lines of light** (I chose this look from three mockups, 2026-12-17). The layout is worked out in the
  window (`avatar/src/lines.rs`, a few milliseconds for forty objectives), never by a model. Moving things are drawn
  only while an agent works and the window is seen, and not at all with less motion; the picture without them is kept
  and drawn again only when the plan or the view changes (about half a millisecond for one moving picture). A
  proposal stays a list, because it must be read whole before it is accepted.

## 2026-12-17: The agents' workspace

- **Windows that agents open appear on a screen of their own, a headless `sway`, never on mine.** They took my screen and my keyboard while I worked. I first
  tried to keep them in Hyprland, on a hidden workspace, sorted out by a Lua hook that reads each window's environment for the agent's marker: the hook always
  found the marker, but Hyprland 0.57 decides a new window's workspace and focus before a hook can change them (a tag, a move, a move to an unseen workspace and a
  rule made for that one window all came too late). So agents are pointed at another compositor instead (`WAYLAND_DISPLAY`, and `DISPLAY` for X11), and their
  windows never reach Hyprland. The agents ABEL starts also have Hyprland's sockets covered in their sandbox, so they cannot take pictures of my screen or reach
  my windows; one limit stays: an agent that sets `DISPLAY=:0` itself can still reach Hyprland's Xwayland through its abstract socket.
- **When the screen cannot run, agents get no display at all,** so their windows fail instead of opening on my screen.
- **The Workspace tab shows pictures, not the windows themselves.** Moving a window from one compositor to another is not possible, so "bring it to my screen"
  went with the Hyprland idea. Pictures are taken with `grim` against the agents' screen only while the tab is in front of me, one at a time, never kept on
  disk. Measured: sway idle uses no measurable CPU and 65 MB; the tab with three windows about 3% of a core, plus about 3% for `grim` and sway while they copy.
- **Agents I start myself** carry a marker with their own process id (`ABEL_AGENT=pid:N`, from the shell functions), so a window can be told apart, and
  `abel screen` keeps the screen running while they live.

## 2026-12-17: Leftovers decided

- **Text on the maps goes through Pango** (`pangocairo`, from the same gtk-rs family as `gtk4` and `pango`). Cairo's own text
  cannot fall back to another font, so names in Arabic, Hebrew, Hindi or Chinese, and emoji, were empty boxes. A script with
  no font installed still shows boxes (Chinese needs `noto-fonts-cjk`).
- **A page's commands are numbered** (protocol 25). The answer carries the number back, so a typed command still waiting for
  its answer can no longer swap answers with a button pressed meanwhile.
- **Typed `/chats delete N` says which chat first**; `/chats delete N sure` deletes. The menu and the page's button already
  asked; a typed number can be the wrong one, and a chat is gone for good.
- **`/reset` after a chat on a folder's own brain goes back to the brain I was on before.** A brain I chose by name stays.
- **A model's context size can be changed from the Models page**, through the same path as the hub's install: a card with
  the old and new size, a dated backup of the server's config, then the restart, asked.
- **Kept as they are:** clearing the workspace folder asks nothing (it only turns workspace mode off); the setting values stay
  in the audit log, cut at 200 characters; the video-memory ring stays in the crown only (a second one on the local brain's
  card would repeat it); the small map keeps the plan's order, like the list beside it; a program's colour after a terminal
  resync is not restored (tmux does not report it); the video-memory readout keeps its 0.1 GB steps.

## 2026-12-18 · Protected agents, live Workspace and audit privacy

I replaced the snapshot-first Workspace and the shell fallback from 17 December. I chose a private wayvnc server on headless sway, raw validated rectangles in GTK and a separate, time-limited control connection. Switching to another guest window releases control. The window list still offers snapshots. Protocol 26 requires matching versions and ties side sockets to the active avatar process. See [the design and measurements](agents-workspace-design.md).

I require Bubblewrap and a private slirp4netns network for protected interactive agents, including the shell wrappers. Each CLI has its own persistent home and login. I chose Wayland only to exclude host X11 access. Projects, Git metadata and outbound connections remain real capabilities. I treat the guest desktop as one trust group.

I chose audit metadata over retaining raw prompts, arguments and confirmation details. Existing logs are unchanged. Plan claims carry a persistent generation so delayed work cannot take over a replacement claim. If sending a prompt may have succeeded, I keep its assignment until I can check the terminal.

## 2026-12-19 · What a protected agent is given and told

A branch of its own gets copies of `AGENTS.md` and `CLAUDE.md` when git ignores them, because they say how to work in the project. They are copied only where the new branch ignores them too, so that they cannot be committed, and never through a link. `.env` and `.claude` stay out.

My commit identity and global git hooks go into the sandbox read-only, in a git config made for it. The rest of my git config stays out, since it could hold credentials, and so does the list of private strings my scanner reads: an agent could send it to its maker. My own push runs the full check. The hooks catch mistakes; they do not stop an agent that means to get around them, which can also change the repository's Git metadata.

Claude Code and Codex are told by a session-start hook when they are on a branch of their own, what that means, and that merging is mine.

Antigravity takes hand-offs too, since I had it tried in the real sandbox. It is told the same at the start. It runs commands in a second sandbox of its own that hides `/opt`, so the git config and hooks now stand under `/etc/abel/git`: before, my hooks would not have run on its commits. Versions before 1.5.32 begin a first prompt without the project, so ABEL refuses to give them one and says to update. It has no hook for a question, so it reads "working" while it waits for my OK; I prefer that to a guess from how long a tool takes.

## 2026-12-19 · A local request keeps its brain (O18)

I chose to stop pending local work on a brain change or settings rebuild. A switch takes effect for
new requests. It grants no permission to forward a draft, lesson or chat turn already in progress.
The core keeps the original client and checks eligibility even on a retry without streaming. This
works independently of the planned inference queue. See the [security model](security-model.md#local-requests-during-a-model-switch)
and the [synthetic regression](../core/tests/test_drafting.py).

## 2026-12-19 · Named plans within a repository

I kept repository settings and terminals on the project and gave each plan its own ID and objective
counter. That lets two plans both start at O1. A separate selection flag lets both stay active while
I switch views. A handoff keeps the plan and claim it started with, including while Git makes the
worktree. Duplicating copies the work to do and leaves execution records behind. The
[desk upgrade](app-mode-design.md#desk-database-upgrade-and-recovery) saves a verified copy first.

## 2026-12-19 · The Plan tab, drawn again

I gave the tab one header, one place for the map or the list, and one panel for the chosen objective. What acts on a
plan is in a single menu for the plan that is open, because the core only changes the selected one: buttons on every
line of the list would have had to switch plans first. Checks are shown as plain points, since no state is kept for
them and a box would claim there is. A name on the map stands under or over its station, wherever fewer lines run
through it, and where there is no room the number stays. The core, the protocol and the database are as they were.

## 2026-12-19 · The list of projects, grouped

I let the list group terminals by worktree (the default) or by plan, and kept the flat one. The core says which checkout each terminal
is in and which objective it was given; the window alone decides how that is drawn, so a fold or a change of grouping cannot touch an agent.

A checkout is known by its top folder. A branch can change under it, and a detached one has none. The core reads git's `HEAD` files itself:
it looks every two seconds, and a git process for each folder each time was too much. Agents can write those files, so only what reads
as a branch or a commit is taken from them. Because no git runs for the list, the number of changed files stands there only after Files has asked.
I left out worktrees that have no terminal: finding them would mean listing every repository's.

A new agent may go into a worktree whose agent has ended, which had no way before. Two at once stay refused, as in the project's folder.
A worktree can now hold several terminals, so it is removed only when none of them runs.

What was written down when a worktree was made is not what is there now: a shell in it can switch the branch, and a folder can be moved or
replaced. So git is asked, for the card and again right before an agent runs, and the card's mark of the checkout has to fit. I refuse a start
where no branch is out (its commits would be on none), and I refuse to open an agent again on another branch than the one it worked on:
its conversation is about that one. A shell can still change the branch later, while the agent runs; nothing here prevents that.

Which worktrees ABEL made is told by their folder, and whose they are by git, not by the row of the first agent. So that row can be closed and a
shell there still does everything. The commit a worktree began at is not in git, so it is handed to the terminals that stay, in columns they had already.

The database is as it was. The protocol is 28, so the core and the window have to be updated together.

## 2026-12-20 · Private Git metadata before Workflow 2.0

I kept linked worktrees and gave each protected agent a private Git directory. Git reads the agent side in an offline sandbox. Only a strictly verified pack and a checked move of the assigned branch connect it to the project. In the project's own folder I commit. ABEL uses a fresh Git configuration and keeps the global hooks for owner commits and pushes. The desk database and protocol stay as they were. [Git isolation and recovery](workflow/git-security.md) records the boundaries and the one-time check of older projects.

### Git publication and recovery (2026-12-20)

I separated Files from publication. It can show private commits while the agent is working. I kept automatic import on normal guest exit and added `abel git-sync WORKTREE` for explicit review and recovery. A trusted journal and a linked index candidate let ABEL recognize its own interrupted update and leave another writer's lock alone. The owner tools and guests resolve trusted unconditional Git includes one file at a time so global scanning hooks stay visible. [Git isolation and recovery](workflow/git-security.md) covers unsupported settings, older worktrees and recovery limits.

### Git recovery after an editor refresh or an owner commit

I compare index entries across retries and pin exact files while Git locks are held. If I advance the assigned branch myself and the private copy has no pending work, I can explicitly follow that fast-forward with `abel git-sync`. An interrupted first launch leaves only an unpublished build. A trusted association guards later reuse after a restore. I kept the global hook checks, added a private process filesystem for Bash hooks and chose to stop when required signing is unavailable. [Git recovery and compatibility](workflow/git-security.md) covers the operating limits.

### Keeping proof of an interrupted index installation

I keep the candidate's hard link across failures once installation starts. Without that proof an old-looking index could be work staged after a successful rename. Only a confirmed retry can finish an interrupted publication. Project aliases resolve to the checked repository, including during branch rollback.

I also snapshot the system SSH snippets and resolver file for a push. I allow the packaged systemd SSH link and the standard runtime directory alias after checking their destinations. Scanner data directories stay with the owner. An explicit setting that disables global checks stops protected Git writes. [Git isolation and recovery](workflow/git-security.md) lists the supported layouts and the checks to make before upgrading.

## 2026-12-21 · Workflow storage

I kept the named-plan conversion as the first migration and added [version 2](workflow/00-design.md#storage) as the second. Each step on an existing desk starts with its own verified snapshot. I commit its version with its changes so a retry can start at the last successful step. A fresh desk has nothing to recover, so I build it in one transaction. [Upgrade and recovery](app-mode-design.md#desk-database-upgrade-and-recovery) lists the backup names and rollback procedure.

I kept numeric ids for existing links and gave every plan a separate random UUID for future file exchange. A duplicate gets a new identity. Objective edits update only the fields the editor knows, so a change of status preserves the other stored fields. The new data stays inside the core.

## 2026-12-22 · `~/.gemini` joins the default denylist

I added `.gemini` to `DEFAULT_DENY_IN_HOME` in `core/src/abel_core/permissions.py` beside `.claude` and `.codex`. It holds Antigravity / Gemini CLI credentials, settings and transcripts. Local file and search tools, outgoing cloud folder checks, Claude Code deny rules and full-mode guards, and Codex permission profiles all inherit `Policy.deny_paths`. Interactive Antigravity agents continue to authenticate inside their designated isolated guest home (`$ABEL_GUEST_HOME/agy`, mounted at `/var/lib/abel-agent` inside Bubblewrap), which is separate from host `~/.gemini`.

## 2026-12-22 · Git repository approval v1

I chose Btrfs only for the first version. A remount can change the device number in the old receipt name. I use the common Git directory path for lookup and require the filesystem UUID, subvolume UUID and tree ID, inode and birth time to match. A snapshot can retain both the inode and birth time. Missing evidence stops the check. I kept the original upgrade inventory and require a fresh owner review before replacing legacy trust. The old markers stay untouched.

This decision covers the upgrade check alone. [Repository approval v1](workflow/git-security.md#repository-approval-v1) describes the kernel checks, limits, rollback and real reboot trial. Independent review found that a malformed receipt could be overwritten after confirmation. The reader now rejects it before prompting and preserves it for recovery. The implementation passed independent review after this correction. All 81 approval tests and the three original independent regression cases passed.

On 2026-12-22, main and linked checkouts retained approval after a reboot changed the Btrfs device number. Snapshot and replacement checks, restoration and rollback passed. A separate remount remains untested.


## 2026-12-22 · Synthetic standalone Run recovery

I limited [Phase A](workflow/phase-a.md) to disposable desks. The locked fixture uses the next additive migration and the existing verified backups. Normal application startup stays on v2. A committed send can outlive the core, so I keep its reservation and require a correlated receipt or an explicit hold. Process exit, writer reconciliation and cost settlement answer different questions. This proof grants no provider, scheduling or publication authority.

## 2026-12-22 · Synthetic agent evidence

I kept [Phase B](workflow/phase-b.md) on the disposable Run desk. I distinguish acceptance, execution, the end of a turn and local exit. A terminal can show me where to look. It cannot prove delivery. A managed worker needs fresh admission to return to a proven thread. I used a clean UTC boundary for the spending simulation and left application budgets unchanged.

## 2026-12-22 · Review before an agent commits

During Phases A and B the worktree message told agents to commit even when I asked for independent review first.
I changed the [shared session instructions](workflow/git-security.md#worktree-instructions) for Codex, Claude Code and Antigravity.
When I ask for review first or leave the delivery state open, the agent should leave changes unstaged and uncommitted.
A commit needs explicit authorisation from me or an applicable workflow policy I approved. The message cannot enforce that choice.
I kept private Git history, global hooks and the existing import on normal exit unchanged.

## 2026-12-23 · Antigravity terminal recovery

I kept one root conversation per Antigravity desk terminal. The notice socket used to reject its source before the desk could save an ID.
I accept a matching root from [the CLI hooks](https://antigravity.google/docs/hooks/?tab=cli) and keep the first ID across restarts.
Session start alone says nothing about readiness. A different root, a helper and an expired launch cannot replace that ID.
The hooks carry no common turn sequence, so a new invocation of the same root after a stop can also be a delayed report.

For **Open again** I require [`--conversation` with that ID](https://antigravity.google/docs/cli/reference/).
An ended row without one stays intact. I can open a separate protected terminal and use the [conversation picker](https://antigravity.google/docs/cli/conversations/)
if I know exactly which conversation to select. ABEL never searches transcripts or picks the newest conversation.

I found no documented pending-permission event for interactive CLI 1.6.2. The public hook reference covers multiple versions.
`PreToolUse` runs before the [permission decision](https://antigravity.google/docs/permissions/?tab=cli).
I keep the last reported state and check the terminal myself. A standing “Check terminal for approvals” hint would be appropriate.
Only a dependable pending request should produce “Needs you”. An [ACP client's permission dialog](https://antigravity.google/docs/ide/extensions/acp/)
belongs to a different integration.

### Antigravity review R1

I kept the original root ID when a second root appeared, but the first version left the composer ready to send into the new conversation.
I now block delivery for the rest of that launch. I store a private `conflict:` tag alongside the launch token in the existing desk field.
The supervisor still sends the original token and the core compares all 32 characters. Reopening replaces the tagged value with a fresh token.
The block survives a core restart without changing the desk schema. If a conflict arrives after paste, ABEL withholds Enter.
I check the terminal myself because a paste already made cannot be withdrawn safely.

I use [Google's Stop fields](https://antigravity.google/docs/hooks/?tab=cli) conservatively.
Only an explicitly idle `NO_TOOL_CALL` qualifies as a normal end of turn. I still check whether the task succeeded.
I keep errors distinct from [unconfirmed stops](ipc-protocol.md#other-agents-sessions) and suppress completion notices for the latter.

## 2026-12-25 · Basalt metrics on the Server page

Basalt 0.11.0 moved the version from `engine.version` (0.7.3) to `build.version` in `/metrics`.
I use the build first, then the old field, then `engine.engine` if it looks like a dotted version.
The build can be present without a loaded model. I show each available model figure independently
so a missing version no longer hides precision, context or expert allocation. Model discovery still
uses `/v1/models` for Basalt.

## 2026-12-25 · Private Run evidence and a permanent synthetic Git hold

I kept [Phase C](workflow/phase-c.md) in a disposable desk. A completed turn, exit and writer reconciliation permit collection. A synced file and its committed manifest establish what was collected. A separate decision binds the exact packet and one recipient. An interrupted send stays uncertain. A changed candidate or base retires its dependent evidence for current use.

I chose a bare fixture repository per private generation with a linked checkout and a dedicated ref. Manual Git cannot recognise this as one of its worktrees. This keeps the hold effective even if the private classification is lost. The fixture has no release or publication operation. The existing Manual return-time sync, locks and trusted hook requirements remain in place. I still need independent review of the synthetic work and separate evidence and authorisation before live use.

### Phase C independent review R1

I made the SQLite commit under the Git lock the point at which a snapshot replaces its predecessor. The last local checks precede that commit. Files are synced first, so a failed transaction can leave an orphan. A lost return requires checking the capture event. I retire candidate authority on every failed integrity check except proven lock contention.

I kept the managed binding mandatory through worker dispatch, delivery and every read. Only a recorded import of a quiescent Phase B worker can start with independent reports alone. I allow explicit reapproval of the same effect only after a recorded pre-dispatch Git lock conflict. The second independent review verified the [R1 corrections](workflow/phase-c.md#independent-review-r1).

### Phase C independent review R2

C-05 showed that a damaged delivery row could conceal a dispatch after the recipient had consumed the packet. I now derive the allowed state from ordered immutable events and check the row against it. Only a matching local failure recorded before the channel opened can justify a hold after dispatch. Recovery marks an intact interrupted send uncertain. A contradiction blocks further delivery authority for the Run and leaves the original record intact. The [R2 evidence](workflow/phase-c.md#independent-review-r2) was awaiting review on 2026-12-25. I subsequently accepted C through R2 for offline fixtures only. Live validation remains open.

## 2026-12-26 · Verification and independent review in a disposable Run

I kept [Phase D](workflow/phase-d.md) Step-confirmed. The worker keeps its original scope. Each check and review has its own job and each correction gets a fresh protected generation. A single counter covers findings from both sources. A correction consumes a turn as soon as its dispatch commits, including when a crash leaves delivery uncertain.

I chose one small Python task with external assertions and a synthetic reviewer that understands only two source forms. An unsupported answer needs my inspection. The fixture stops at reviewed evidence. Independent inspection of the sandbox, parser and full change remains open.

## 2026-12-26 · Task teams on the roadmap

I want [task-specific agents, skills and fallback choices](plans/2026-12-26-task-teams.md) for the interface overhaul. The Designer needs Impeccable. I kept independent review separate from authorship and left automatic provider changes for a separate policy decision. This records a planning choice only.

## 2026-12-27 · An offline Supervised pilot

I kept [Phase E](workflow/phase-e.md) in a fresh disposable desk. I count an owner decision only when the owner acts. Fixed checks in either policy and eligible synthetic Run-scoped follow-ups record the core as the actor and cite the bounded grant, exact packet and preceding evidence. A separate final decision binds one reviewed revision. A later change leaves the receipt in history.

I kept the application, Manual handoffs, live confirmation rules and Git publication holds unchanged. Independent review, the interface and all live gates remain open.

## 2026-12-27 · Read-only Mission Control over desk IPC

I kept [the observer](workflow/phase-e.md#read-only-mission-control) on a dedicated authenticated desk side connection. A normal desk has no source. The offline driver binds a single Run in its own locked desk. The window can request pages, refresh and reconnect. Only the driver can make a synthetic decision or advance the fixture.

I kept the public projection at v1 and changed the avatar hello to 29. A clock tick can reduce the remaining time without changing an event. I keep rollback protection and existing evidence retirement on inspection. GTK checks the whole observation before showing a current verdict. Independent review of this integration, authenticated desktop verification and all live gates remain open.

## 2026-12-28 · Core test time and crash recovery

I split Core into general, Phase D and Phase E jobs. Each keeps the 30-minute limit and runs the same three isolation checks first. General excludes only the files selected for the two phase jobs. The shared `core (Python)` check requires success across the matrix. Preparing Arch three times can cost more runner minutes.

I found repeated path ancestry checks took almost half the time in the simulated policy comparison. I now compare whole POSIX components and anchors for each denied folder. This keeps both the written path and the resolved target checks without caching a permission decision or building every parent path.

For Phase E process loss I start a fresh interpreter on the same private fixture. It receives the Run, grant, clock, guest mode and any pending choice on standard input. It exits abruptly at the selected checkpoint, so the recovery tests still check the durable records and external counter without continuing Python in a fork of a multithreaded test runner.

## 2026-12-28 · Choosing a worktree from the original project

I kept the terminal list cheap. The [Start card](ipc-protocol.md#ordinary-desk-messages) asks protected Git for one repository's linked checkouts on demand. A short-lived selection tells the core which checkout I saw. I check adoption explicitly when there is no creation or adoption receipt. I keep those receipts outside the working files and independent of terminal and plan rows. This supersedes the earlier use of a folder location to infer who made a worktree.

I kept the existing private Git, hook, publication and recovery rules. [Eligibility and proposed extensions](workflow/git-security.md#choosing-an-existing-worktree) explain why external paths and other branch names stay unavailable. The core and avatar use protocol 30. Manual plan handoffs and their starting points stay as they were.
