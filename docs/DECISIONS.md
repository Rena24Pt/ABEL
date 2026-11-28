# Decisions

The project's decisions, with date and reason. The security principles they refer to are in [`PRINCIPLES.md`](PRINCIPLES.md).

| Date | Decision | Why |
|---|---|---|
| 2026-11-24 | Core in Python, avatar in Rust | Python: AI ecosystem and fast iteration (latency is the model's, not the code's). Rust: smooth UI, single binary, learning |
| 2026-11-24 | Phase 1 desktop only | Keep it simple; remote/laptop later |
| 2026-11-24 | Local model for simple tasks, Claude Code for hard ones | Local models on 16 GB are fast but get facts and complex tasks wrong |
| 2026-11-24 | Typed tools, no free shell | Security: the model can err, but only within what it's allowed to do |
| 2026-11-24 | Character: Mr. Kiri v1 (TV head, angular graphic face, white suit, "ON AIR" tie) | Design chosen by the owner from several generations; more adult and original than sketch v0.1 |
| 2026-11-24 | Animation: 2D sprite strips (desktop-pet format) + face/screen/tie by code over key colours | 3D dropped; avoids drawing every animation several times |
| 2026-11-25 | Model server: PolyStrata + Inkling 2 Mini (LM Studio as alternative) | 70 tok/s vs 8–10 tok/s on LM Studio with the same model, thanks to the GPU expert cache |
| 2026-11-27 | Project language: English (program, docs, code and conversation with agents) | The owner's choice; also better for a public GitHub portfolio |
| 2026-11-27 | Vision restated: a living desktop companion with a real agent brain (local for basic tasks, cloud for medium and hard ones); capri-desktop added as inspiration | The owner's goal; the first plan docs were AI-written and gave the companion and the cloud agent too little weight |
| 2026-11-27 | Roadmap after phase 1: cloud brain (with a small eval), avatar, behaviour engine, memory + personality, proactive messages, rest mode, voice, change tools + cloud stage 2, Claude Code body mode; Discord calls later | The owner's choices after comparing the plan with capri-syn and capri-desktop |
| 2026-11-27 | The cloud agent's power grows in stages; requests reach it two ways (the local model proposes, or the user sends with `/cloud`) | A real agent for harder tasks, without giving up confirmation and least privilege |
| 2026-11-27 | Mr. Kiri must act as a good, reliable personal assistant: everyday `change` tools (git, opening things, notes, vault edits on request) come right after phase 2, and the principles are reworded so they shape how he acts instead of blocking everyday tasks | The owner's direction: "something that helps me daily"; typed tools, confirmation and the audit log make this manageable |
| 2026-11-27 | The Obsidian vault becomes readable by the local model (local-only), editable on the owner's request; cloud brains get it only when the owner shares it | The owner studies from their notes and struggles to find things in them |
| 2026-11-27 | Every brain gets its own profile (settings and permissions), including future API models and self-hosted remote models | Models differ in what they are good at and in how far they are trusted |
| 2026-11-24 | Provisional Python package name `kiri_core` | The project name is still open; easy to rename |
| 2026-11-24 | Phase 0 tests use a local fake server | They run without a model server or GPU, so they work in CI |
| 2026-11-27 | Everything in English (program, docs, code, agent conversation) | The owner's choice; public portfolio |
| 2026-11-27 | Tool calls go through the OpenAI `tools` parameter with `tool_choice="auto"`; every call is still validated with Pydantic before it runs | Step 0 probe (see below): PolyStrata constrains tool-call arguments to the JSON schema, but that is the server's behaviour, not a guarantee (LM Studio or a later version may differ), so validation in the core stays the real check |
| 2026-11-27 | Schema constraints (enums, limits) are for usability; the security boundary is the permission engine | The model obeys the schema, but paths are free strings: only `permissions.py` decides what may be read |
| 2026-11-27 | Never `tool_choice="required"` | When forced, the model invents arguments (`name: "*"`) instead of declining |
| 2026-11-27 | The agent loop handles several tool calls in one model turn | The model sometimes returns two calls at once |
| 2026-11-27 | What the model *says* it did is not trusted; the audit log and tool results are the record of what happened | Asked to call a tool that does not exist, the model could not call it but replied "I'm proceeding with the deletion" |
| 2026-11-27 | Phase 1 policy: hidden files under `~` are readable (minus the denylist); `.obsidian/` folders denied by default; personal deny paths in a local config file outside the repo; audit log at `$XDG_STATE_HOME/kiri/audit.jsonl`, no rotation yet | The owner's answers to the phase 1 plan; `~/.config` is the main use case; `.obsidian/` holds sync credentials; personal paths must not be in a public repo |
| 2026-11-27 | Permission engine: built-in allow roots and denylist live in `permissions.py`; the local `policy.toml` can only add deny rules; a broken or unknown-key config stops the core | Weakening the rules must take a reviewed commit, not a config edit; a typo must never silently drop a deny rule |
| 2026-11-27 | Paths are checked twice: as written (step by step, so passing through a denied folder is denied) and after `realpath` | Catches both `..` tricks and symlinks; denial messages don't say which rule matched, so the denylist can't be mapped out by probing |
| 2026-11-27 | File tools open paths with `O_NOFOLLOW` + `O_NONBLOCK`, verify the opened file via `/proc/self/fd`, then use only the descriptor; `list_dir` leaves denied entries out entirely; `change` tools fail closed until phase 6 | Closes the gap between permission check and open (symlink swaps), FIFOs can't hang the core, and the model can't learn the names of private files |
| 2026-11-27 | `find_files`/`search_text` run fd/rg from inside the checked folder on `.`, with a minimal environment, `--` before user text, literal matching, no symlink following, and denied paths/names as excludes; every printed path is permission-checked again | Excludes keep the tools out of private folders (and fast), but the per-result check is the guarantee; anchored excludes only work relative to the working folder (tested: `rg -g '!/x'` is ignored with an absolute search path) |
| 2026-11-27 | Search output is streamed with a wall-clock timeout, a 4 MB output cap and a result cap; the process group is killed as soon as one is hit; a timeout returns partial results flagged `timed_out` | One broad search must not block the core or fill memory; partial results are still useful |
| 2026-11-27 | `~/.cache` denied by default | Browser and app caches and login tokens (librespot's credentials live there); rarely useful for the user's questions. The owner's approval |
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
| 2026-11-27 | Cloud model and budget are chosen per request (defaults in a local config file); a daily budget is enforced by Kiri from its own audit log | The owner's choice; Claude Code's own cap is checked between turns and can overshoot by one turn |
| 2026-11-27 | Only the task text is sent to the cloud, not the conversation | What the user approves in the confirmation is exactly what leaves the machine |
| 2026-11-27 | Cloud backends sit behind a small interface; Claude Code (subscription login) is the first, other providers may follow | The owner wants to be able to use other providers' models later |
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
| 2026-11-27 | Amounts are shown and configured in the user's currency (`currency`, `usd_per_unit` in `cloud.toml`); internally and towards Claude Code everything stays in US dollars | The owner works in euros; Claude Code reports and caps in dollars. The rate is a setting, not fetched: the core has no network access of its own, and the costs are estimates anyway |
| 2026-11-27 | Workspace mode: one workspace folder and no extra read folders; the sandbox hides the whole home folder (`denyRead`) and re-allows only the workspace (plus `sandbox_allow_read` toolchain folders that pass the permission engine); commands reach only `allowed_domains`; `failIfUnavailable` on, unsandboxed commands off | Claude Code makes `--add-dir` folders writable in the sandbox, so sharing one would grant write access; sandbox reads are open by default, so hiding home beats a denylist |
| 2026-11-27 | Only the user can choose workspace mode (`/cloud --mode workspace`); the model's `escalate_to_cloud` is always read-only | Granting write and run access is the user's decision, never the local model's |
| 2026-11-27 | Each cloud mode keeps its own conversation | Claude Code stores sessions per working folder, and the two modes run in different folders |
| 2026-11-27 | Direction after phase 2: a daily-assistant phase (2b) and brain profiles (2c) before the avatar; security principles reworded (see `PRINCIPLES.md` and the roadmap in the README) | The owner: everyday requests in plain words, git push, vault access, model choice |
| 2026-11-27 | The vault stays denied in the local policy until the local-only rule exists in code | Making it readable today would also let the model propose it to the cloud; the rule and the policy change ship together in phase 2b |
| 2026-11-28 | The evaluation (`eval/cases.jsonl`, `python -m kiri_core.evaluation`) runs everyday requests through the whole agent on a fresh fixture home per case, never sends anything to the cloud, and is how a new local model is checked | The agent, not just the model, is what the user talks to; a fixture keeps the real home out and makes reports safe to commit |
| 2026-11-28 | The eval tests escalation in both directions: a 3-file project must be reviewed locally, a 24-module one must be handed to the cloud | First version expected escalation for a 3-file review; the model rightly did it itself, so the cases were wrong, not the model |
| 2026-11-28 | At the step limit the only tool left is `escalate_to_cloud` (when a cloud brain exists); if that is declined, one last turn without tools | Eval: asked up front, the model proposed escalation in 5 of 9 runs and otherwise stopped with an honest partial answer; with this change, 8 of 9 |
| 2026-11-28 | Local-only folders (`[local_only] paths` in `policy.toml`): readable by the local model; the model cannot propose one to the cloud, the user can share one with `/cloud --folder`; inside a shared parent folder they are shielded with deny rules | The notes vault should be searchable every day without ever leaving the machine by accident |
| 2026-11-28 | Once any tool result came from a local-only folder, the model cannot escalate for the rest of the conversation (until `/reset`); the user's own `/cloud` still works | The notes are then in the conversation (tool results, earlier answers kept as history) and could leave inside a task text the model writes |
| 2026-11-28 | `/model` lists, switches and unloads local models through PolyStrata's `/api/models` routes, and falls back to the plain `/v1/models` list (select by name) on other servers; only the user can switch, and a name is sent only if the server listed it | The owner wants to choose the local model from Mr. Kiri; tested against the real server (unload 1 s, load 8 s, foreign `Origin` refused) |
| 2026-11-28 | The LLM client names the model the server reports as loaded, not the first one listed | With several models installed the first listed is not necessarily the one in memory |
| 2026-11-28 | `change` tools run through the same describe-then-confirm flow as cloud tools; no "don't ask" settings yet | One mechanism, already tested; a setting is added when a tool proves both harmless and annoying |
| 2026-11-28 | "This repo" is the user's current folder, set with `/cd` and told to the model in the system prompt; the model never sets it | The model must not choose where change tools act; later the avatar takes it from the active window |
| 2026-11-28 | Git reads run with `core.fsmonitor=false`, `--no-ext-diff`, `--no-textconv` and a small environment | A repository's config can name programs for git to run; tested: without these a planted script runs on `git status` and `git diff` |
| 2026-11-28 | `git_commit`: named files only (`--only`, never folders), message on stdin, the user's configured identity, hooks on; `git_push`: current branch, explicit refspec without `+`, `--receive-pack` pinned, ssh in batch mode, hooks on; both list the hooks that will run in the confirmation | The everyday commit and push, without the ways they go wrong: sweeping in staged files, force-pushing, skipping the user's checks |
| 2026-11-28 | The receiving program of a push is pinned with `git push --receive-pack=`, not `-c remote.X.receivepack=` | Tested: git keeps the first configured value of that key and reads the repository's config before `-c`, so `-c` does not override it |
| 2026-11-28 | Opening things asks first: `open_path` (default application, never launcher files), `open_url` (`http`/`https` only, no credentials in the address, site shown in ASCII), `open_app` (installed desktop entries only, by name; the command shown is the entry's own). No "don't ask" setting yet | "Open my config", "open that site" and "start the browser" are everyday requests; opening a launcher file or a crafted link is running a command or sending data |
| 2026-11-28 | Tools whose arguments leave the machine carry `sends_out`; they are refused once the conversation has read a local-only folder (cloud escalation, links) | A link's address can carry notes out exactly like a cloud task; one rule instead of a special case per tool |
| 2026-11-28 | Apps are started through the session's own launcher (`uwsm app --` when present, else `gio launch`) with the desktop session's environment only; the confirmation warns when a file's default program needs a terminal | The app becomes a proper session unit; a terminal editor as the default handler would otherwise open nothing visible |
| 2026-11-28 | `system_map` reads a configured folder of documents about the machine through its own narrow tool: a fixed set of Markdown documents, no symlinks, nothing else in the folder; the folder may sit in a place the permission engine denies and stays denied to every other tool | The owner keeps a maintained description of the machine in a denied location; answering "which audio stack do I use?" from it beats guessing, without opening that location in general |
| 2026-11-28 | Results of `system_map` are local-only (`ToolResult.local_only`): afterwards the model cannot send the conversation out | The map is full of details about one machine; same rule as the notes vault |
| 2026-11-28 | `system_status` reads `/proc` and the standard library; the only program it runs is `nvidia-smi` | Live numbers without a general "run a command" tool |
| 2026-11-28 | `add_note` appends a dated line to one configured file (Markdown or text), after a confirmation showing the exact text; control characters are removed and the opened file is verified | The first tool that writes a file is kept as narrow as possible: one file, append only |
| 2026-11-28 | Reminders become their own step, on persistent systemd user timers | A one-off timer is lost on reboot or logout, and a reminder that may not fire is worse than none |
| 2026-11-28 | Reminders: one JSON file plus a persistent systemd user timer and service per reminder, built from a fixed template; the text stays in the JSON file; the notification goes over D-Bus with `busctl`; a fired reminder removes its own units | Survives reboot and logout (`Persistent=true` fires a missed one at the next login); nothing the model writes can become part of a unit; no extra package needed |
| 2026-11-28 | The model gives a reminder's time as fields (clock time, optional date, or minutes from now) and is told the current date and time; the confirmation shows the resulting day and time | Local models do not know what day it is and are unreliable with dates; a wrong guess is visible before anything is scheduled |
| 2026-11-28 | `write_note` and `replace_in_note` work only inside folders listed as `editable` in the local policy, on `.md`/`.txt` files; create never overwrites (exclusive create), a replacement must match exactly once, and the old note is copied to the state folder first | The notes vault is edited only on request, in the narrowest way that is still useful, and every change can be undone |
| 2026-11-28 | The eval covers every phase 2b tool with a larger fixture (git repository, local-only vault, system map, fake apps and scheduler) and two more expectations: `asks_for` and `asks_nothing`; every confirmation is declined | Measures whether the model asks for the right action without ever doing it |
| 2026-11-28 | Brain profiles in `brains.toml`: named brains of kind `tools` (an OpenAI-compatible server using the typed tools) or `claude-code` (the cloud agent), each with its own address, model, timeout and tool groups; without the file, one local brain from the environment variables | The owner wants per-model settings and permissions and to choose the model; old setups keep working |
| 2026-11-28 | Tool groups (`files`, `git`, `open`, `system`, `notes`, `reminders`, `cloud`) limit what a brain is offered | A weaker or less trusted model can be given less; a tool that is not offered cannot be called |
| 2026-11-28 | A brain is local only if its address is this machine; an address on another host must be declared `location = "remote"`, and remote brains cannot be chosen until their data rules exist | Calling a remote model "local" would send file contents off the machine under the local rules |
| 2026-11-28 | Switching the chat brain starts a new conversation | What one brain was told is not handed to the next, which may be allowed less |
| 2026-11-28 | Cloud brains carry their own model, allowed modes, budget (in the user's currency) and time limit; `/cloud --brain NAME` picks one, the local model's escalations use the default one, and an explicit `--model` or `--budget` still wins for one request | Different cloud models are trusted and priced differently; a strong, expensive one can be kept read-only |
| 2026-11-28 | One cloud conversation per brain and mode | Two brains should not continue each other's conversation |
| 2026-11-28 | One user guide, `guide.md` inside the package, shown by `/guide` and linked from the README; tests check that every command, tool group and settings file is covered | The owner asked for a tutorial both as Markdown and inside Mr. Kiri; one text cannot drift from itself |
| 2026-11-28 | `/brain add` writes a new brain into `brains.toml`: it asks questions, shows the entry, and appends it only after a yes. The entry is rendered with escaped strings, appended to the file as it is, and the whole result is read back by the strict parser (and must contain exactly one more brain) before anything is written; the file is replaced in one step, mode 600 | The owner wants to create brains without hand-writing TOML; a brain that could not be loaded must never be written, and typed text must not be able to add settings of its own |
| 2026-11-28 | A remote `tools` brain works under an off-machine policy: local-only folders become denied folders, the system map and notes inside local-only folders are not offered; choosing it needs a confirmation (address, encrypted or not) and only a literal yes approves; the program always starts on a brain on this machine | Principle 10: a self-hosted remote model acts like the local one but counts as off-machine for data. Making the folders denied reuses the permission engine, so every tool obeys it without changes |
| 2026-11-28 | Secret-shaped text is not sent to a remote brain: a user message containing one is refused, and a tool result containing one is withheld (logged as `result_withheld` with the rule names only) | The same outgoing check the cloud route has; the denylist covers known secret files, this covers secrets in ordinary files |
| 2026-11-28 | "This machine" means the name `localhost` or a loopback address, parsed as an address; a hostname that merely starts with `127.` is remote | Found while reviewing step 1: a prefix test would have treated such a name as local |
| 2026-11-28 | Not done on purpose: API keys for remote servers, and a per-brain switch to share local-only folders with a remote brain | Both are the owner's decisions (where keys are stored; whether notes may leave the machine) |
| 2026-11-28 | API keys live in `keys.toml` (mode 600, owner-only, not a link, or it is refused), separate from `brains.toml`, which only names a key. `/brain key NAME` reads the key hidden; a key on the command line is refused. The key is never printed, logged or put in an error | The brains file can be shown or shared without a secret in it; the owner chose model providers that need keys |
| 2026-11-28 | A remote brain with a key must use `https` and name its model; the model client no longer follows redirects | A key over plain http can be read on the way; a provider without a named model would pick an arbitrary (possibly expensive) one; a redirect would carry the conversation to an address the user never confirmed |
| 2026-11-28 | Priced brains: a `tools` brain can carry prices in US dollars per million tokens. Each model call's cost is computed from the reported token counts (estimated from the text when the server reports none, never counted as free) and logged on the `model_call` event; the daily budget is one total for cloud runs and priced brains; a per-request budget is checked before every call | The owner will use models billed per token; an agent loop makes several calls per request, so cost has to be capped by the program, not by habit |
| 2026-11-28 | The stronger model is reached directly as a remote brain (a provider's OpenAI-compatible API), not through another agent framework on a server | Two agent loops stacked would bypass the typed tools; the owner's longer-term aim is for Mr. Kiri itself to be the agent, later also on a home server with cloud models only |
| 2026-11-28 | IPC version 1: a Unix socket `$XDG_RUNTIME_DIR/kiri.sock` (mode 600, peer user id checked, no fallback to a shared folder), one JSON object per line (max 64 KB), strict message models, one avatar at a time; started with `--serve` | The avatar only presents; every message from it is validated in the core. Standard library only, no new dependency |
| 2026-11-28 | A confirmation over IPC is approved only by a `confirm_response` with the open request's id and a literal `true`; a timeout (5 min), a hang-up, another id or any other message is a no and is not queued; with no avatar connected the confirmer denies everything | The same rule as the terminal (only a real yes), made robust against a buggy or replaced avatar |
| 2026-11-28 | The server replaces a stale socket file only if it is a socket owned by the user and nobody answers on it; a live one means another core is running and startup stops; SIGTERM ends as cleanly as Ctrl-C | Never delete a file that is not provably our leftover; clean stop for a future systemd unit |
| 2026-11-28 | Avatar window library: GTK4 with gtk4-layer-shell (crates `gtk4` 0.11, `gtk4-layer-shell` 0.9), plus `serde`/`serde_json` for the clips file and, later, the IPC messages | Ready-made text entry and buttons for the chat box and prompts, layer-shell out of the box, system libraries already present. smithay-client-toolkit would mean writing text editing by hand; iced's layer-shell support is a separate, younger project |
| 2026-11-28 | The avatar draws with GTK's CPU renderer by default (`GSK_RENDERER=cairo` unless the user sets it). Measured with the idle clip at 8 fps on a 240x384 surface: CPU renderer 20 MB PSS, 0.12% of one core, no VRAM; GL renderer 114 MB PSS, 0.25%, 11 MB VRAM; Vulkan similar to GL | The local model fills almost all of the 16 GB of VRAM, so the always-on companion must not take any; for a surface this small the CPU renderer is also the lightest in memory and CPU |
| 2026-11-28 | One small texture per animation frame, cut from the strip once at start, instead of one texture for the whole strip | With the CPU renderer the single 3840x384 texture cost 4.4% of a core (the whole strip was reprocessed for every frame); per-frame textures cost 0.12% with the same memory |
| 2026-11-28 | Frames advance on a timer at the clip's own rate, not on the display's frame clock; nothing is drawn while the window is not shown; a one-shot clip stops its timer on the last frame | A frame-clock callback would wake up 120 times a second to change the picture 8 times |
| 2026-11-28 | Click-through uses the surface's input region: the bounding box of the visible pixels over all frames of the clip, computed from the strip's alpha channel | Windows under the transparent parts of the avatar must get their clicks; a box is enough for now and costs nothing per frame |
| 2026-11-28 | While idle the avatar plays the idle clip once, then stands still on its first frame for a random 7 to 16 seconds before the next play | The owner does not want him in constant motion; it also means no redraws at all for most of the time |
| 2026-11-28 | The glitch marks on the head are lifted out of each frame at start (red and cyan pixels inside the clip's `glitchRegion`, with their soft edges), the frame underneath is repaired from the pixels above and below, and the two layers are drawn back with short random twitches (1 to 4 steps of up to 4 px, sometimes hidden) between calm pauses of 0.7 to 3.3 s | The owner wants the glitches animated; they are painted into the AI-made frames. Doing it in code needs no new art and works for future clips that declare a region |
| 2026-11-28 | Blinking is made by code: per frame, a patch that paints the screen over each eye and draws a closed line; eyes are found as the dark shapes inside the clip's `eyeRegion` that do not touch its edge, the lowest shape of each column being the eye (the brow above it stays). Eyes stay open 2.2 to 6.5 s, close for 0.11 to 0.17 s, with a double blink one time in five | The owner asked for a blink; the face is painted into the AI-made frames, and new art for every clip would not be consistent |
| 2026-11-28 | Glitch twitches come about once a second (calm 0.3 to 1.4 s between bursts) | The owner found the first setting (0.7 to 3.3 s) too sparse |
| 2026-11-28 | New animations arrive as videos and become strips with `tools/sprite_from_video.py`: background by flood fill from the frame edge, enclosed gaps only where dark outlines fence them (soft shading of the same grey is kept), one loop chosen by comparing frames (the walk: 37 frames, loop error under a tenth of a normal frame step), scaled so the front pose matches the idle strip | Repeatable for the clips still to come; the same trapped-background problem appeared in every source so far |
| 2026-11-28 | Movement design (the owner's): walking is not his main way to move. To reach a new place (the top of a window that opened, the other monitor when a window is large and not floating) he disappears with a big glitch and reappears there | His glitch identity; it also avoids long walks across the screen. To be built with the behaviour engine (phase 4) |
| 2026-11-28 | Head mode (the owner's idea): only the head, 1.5 times larger, draggable, pinned where it is dropped (remembered in `$XDG_STATE_HOME/kiri/avatar.json`), face shifted up to 5 px toward the pointer. Made by code from the first idle frame: head cropped and enlarged, glitch marks and face lifted into layers, screen repaired | For when the owner does not want the full body on any window or monitor; no new art needed |
| 2026-11-28 | The pointer position comes from Hyprland's request socket (`cursorpos`), polled every 100 ms in head mode only; dragging uses the same source | A Wayland client only sees the pointer over its own surface; a layer surface that moves under the pointer makes relative drag offsets useless. The avatar sends that one read-only request and nothing else. Measured in head mode: 13 MB, 0.1 to 0.2% of one core |
| 2026-11-28 | Teleport, clarified by the owner: it is how he leaves a window the owner does not want him on (to another window's top, or to the other monitor); if no place is wanted, head mode is the fallback | Recorded for the behaviour engine (phase 4) |
| 2026-11-28 | The chat box is a second layer-shell window with keyboard mode "on demand": it gets the keyboard when opened or clicked and gives it back when another window is clicked; the character's own window never takes the keyboard | An exclusive grab would lock the keyboard to the companion; a normal window would be tiled by the compositor |
| 2026-11-28 | The avatar talks to the core with GIO's asynchronous socket on GTK's event loop: no threads, no polling while the conversation is quiet; with no core it looks for the socket every 3 seconds. The avatar never starts the core | The presentation layer does not act on the system; cost stays near zero (22 MB, 0.12% of a core with the box open) |
| 2026-11-28 | In the chat box: a confirmation card shows the core's summary and every detail as plain text with Yes and No; Esc, closing the box or a lost connection is a no. Slash commands other than `/reset` are stopped in the avatar with a notice | The same "only a real yes" rule as the terminal and the IPC server; passing `/cloud ...` on would hand it to the model as a question |
| 2026-11-28 | Answers are escaped first; only then `**bold**` and backtick code become the two tags the avatar writes itself. Everything else from the core is plain text | Model output is data: nothing in it may be read as markup |
| 2026-11-28 | Protocol version 2: `command`, `complete`, `command_result`, `completions`; `hello` lists the commands; answers carry `context_used` and `context_size`. The command handlers moved to `commands.py`, shared by the terminal and the IPC server | The owner wants commands and suggestions in the chat box; the core owns what commands exist, the avatar only shows them |
| 2026-11-28 | A model on this machine is only asked when it is loaded (`require_loaded` for local brains): a question no longer makes the server load a model; `/load NAME` and `/unload` are the user's controls | The owner wants to decide when the model takes the GPU's memory (games, other work); PolyStrata loads on demand otherwise |
| 2026-11-28 | Earlier turns sent with a question are limited to 12,000 characters as well as 10 turns | Ten long turns could reach about 17K tokens; with the fixed part (about 6K: instructions and tool list) and one request's tool results (up to about 16K) a 32K context could overflow |
| 2026-11-28 | Suggestions are requested only for text that starts with `/`; ordinary text is not sent anywhere while it is typed | Completion must not turn into keystroke logging of what the user writes |
| 2026-11-28 | The chat list is scrolled to its end from the event loop, after GTK's layout pass | Setting the position during the pass (when the list's length changes) is stored but not drawn: the box showed the top of a long answer |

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
