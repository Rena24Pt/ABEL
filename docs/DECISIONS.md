# Decisions

The main decisions are in `AGENTS.md` (section 13). This file records new ones, with date and reason.

| Date | Decision | Why |
|---|---|---|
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
| 2026-11-27 | Vision and roadmap revised after phase 1 (living companion, staged cloud agent, new phases 2-10) | See `AGENTS.md` sections 1, 7, 9.5, 11 and 13 |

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
