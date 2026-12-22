# Security model

The rules it is built to are in [`PRINCIPLES.md`](PRINCIPLES.md); every decision and its reason in [`DECISIONS.md`](DECISIONS.md).

The local model is treated as untrusted: it can be wrong, and text it reads (a file, a search result) can
try to give it instructions. So the design limits what it *can* do instead of trusting what it *will* do.

- **No shell.** The model only picks a typed tool and fills in parameters. Parameters are validated with
  strict Pydantic models before anything runs; the core builds argument lists itself (`--` before user text,
  literal matching, no symlink following, a minimal environment).
- **Permission engine** ([`permissions.py`](../core/src/abel_core/permissions.py)). Readable: the home folder
  and `/etc`. Never readable: `~/.ssh`, `~/.gnupg`, keyrings, browser profiles, agent CLI credential
  folders (`~/.claude`, `~/.codex`, `~/.gemini`), `~/.cache`, `.env` files, private keys, password stores,
  shell history, and more. Paths are checked as written and after `realpath`,
  and file tools verify the file they actually opened (`O_NOFOLLOW`, `/proc/self/fd`) to close the
  check-then-open race. Search results are checked again one by one.
- **Confirmation.** Anything above reading asks first and shows exactly what will happen; no answer, any
  answer but yes, or a broken confirmation prompt all mean no. A few low-risk actions (opening an app, a
  file or a note) go without the question, and the owner can add a short fixed list of others, but never
  once content was read in the same request: what a file or page says must not be able to start an action. What can be refused is refused before you
  are asked (a private file in a commit, nothing to push).
- **Opening things** ([`tools/opening.py`](../core/src/abel_core/tools/opening.py)). Paths pass the permission
  engine and launcher files are refused. Links must be plain `http(s)`, without credentials in the address, and
  the site name is shown in ASCII so look-alike letters are visible. Apps are chosen from the installed desktop
  entries: the model never supplies a command. The confirmation names the program or command that will run.
- **Notes and reminders.** Notes are written only inside the folders you mark as editable, only as `.md` or
  `.txt`, never overwriting a note; a replacement must match exactly once and a copy of the old note is kept.
  A reminder is a systemd user timer built from a fixed template: its text is stored as data and never
  becomes part of a unit file. Timers are persistent, so a reminder missed while the PC was off fires at the
  next login.
- **Git** ([`tools/git.py`](../core/src/abel_core/tools/git.py)). Looking at a repository must not run it:
  programs a repository's config can name (file monitor, external diff, the program that receives a push)
  are switched off or pinned. Private files stay out of diffs, status lists and commits.
- **What leaves the machine** ([`outgoing.py`](../core/src/abel_core/outgoing.py)). Before you are even asked,
  a cloud task is refused if it looks like it contains a secret (key blocks, tokens, passwords) or shares a
  denied folder or your whole home folder.
- **The cloud agent is boxed in** ([`cloud.py`](../core/src/abel_core/cloud.py)). It runs without your Claude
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

## Local requests during a model switch

A local plan draft may contain the project goal, notes, file names and up to 8 KB of README text.
Changing brains does not authorise sharing any of it. The same rule covers prompt improvement,
local course planning and teaching, and the model calls in a local chat turn, including its summary.
Conversation notes also require a local brain. An explicit `/cloud` task can save its answer
without asking any chat model to summarise earlier turns. A due summary waits for the next
regular chat turn, which supplies its own client. This keeps old history away from a rest
stand-in even if the switch is in progress when the cloud task finishes.

The core captures a frozen [LocalRequest](../core/src/abel_core/local_request.py) before handing work
to a thread. It keeps the original client, brain profile, endpoint and configuration. If the server
selects a model automatically, the first model ID resolved for the request binds later attempts.
Checks run before each call, before each completion send (including a retry without streaming),
and on return. A changed client, revoked profile, settings rebuild, different model or active rest
mode stops the work. The user can start again when the local model is available. Optional notes
and summaries are skipped on failure.

Direct chat uses its own loopback client. It keeps the same server and model ID when shortening a
conversation to retry and checks rest mode again. Both HTTP clients bypass environment proxies
for local inference and refuse redirects.

**Limits.** ABEL trusts the process listening on the configured loopback address to serve the named
model locally. It cannot detect a local relay or recall a request already sent. A switch racing with
a send can still leave work running on the original local server. An ordinary new chat message
entered during rest can use the configured stand-in. Explicit cloud tasks, approved escalations and
a separately selected cloud teacher retain their own permission checks. None is a retry destination
for local work.

## Named plans and agent conversations

The core checks the selected project and plan, revision and change stamp on each plan mutation and
handoff. Plan management is owner-only on the desk connection. It adds no model tools. A stale card
cannot dispatch a brief to a different plan with the same objective number. A bound terminal cannot move
to another project or take work from a different plan, even after its objective finishes. Switching the
selection never starts, pauses or kills a process.

Plans share repository files and the existing permission engine. Separate plans do not isolate filesystem
access. Check the full brief before sending it. The audit log records IDs and action metadata without
plan names, goal text, instructions or briefs. The desk database and its private migration backup contain
the original text and must be protected alike. See [recovery](app-mode-design.md#desk-database-upgrade-and-recovery).
