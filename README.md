# Mr. Kiri

A living desktop companion with a real agent brain: a local AI model for everyday questions, a cloud
agent for the hard ones, and security by design.

> Work in progress. Done: the local brain (phase 1) and the cloud brain (phase 2). Next: everyday action
> tools such as git and opening things (phase 2b), then the avatar. Full context for AI agents in
> [`AGENTS.md`](AGENTS.md); decisions and their reasons in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## What it can do now

Ask in plain words. A local model answers by calling **read-only** tools on your PC:

| Tool | What it does |
|---|---|
| `find_files` | find files and folders by part of their name (`fd`) |
| `search_text` | find lines containing a text inside files (`rg`) |
| `read_file` | read a text file (up to 32 KB) |
| `list_dir` | list a folder |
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
- **Confirmation.** Anything above reading asks first; no answer, any answer but yes, or a broken
  confirmation prompt all mean no. Tools that change things do not exist yet and fail closed.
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
`socat`.

```bash
cd core
uv sync
export KIRI_LLM_BASE_URL=http://127.0.0.1:8080/v1
uv run python -m kiri_core                                     # interactive (dev terminal)
uv run python -m kiri_core "where is my hyprland config?"     # one question
```

In the dev terminal: `/help`, `/cloud`, `/model` (list the local models, `/model NAME` to switch,
`/model unload` to free the VRAM), `/reset` (forget the conversation), `/quit` or Ctrl-D. Ctrl-C
cancels the current question.

Environment variables: `KIRI_LLM_BASE_URL` (default `http://localhost:1234/v1`, LM Studio),
`KIRI_LLM_MODEL` (default: the first model the server reports), `KIRI_LLM_TIMEOUT_S` (default 60).

### Settings

Two optional files in `~/.config/kiri/`. Both are parsed strictly: a mistake or an unknown key stops the
core instead of being ignored.

`policy.toml`: extra private folders and file names. It can only **add** restrictions.

```toml
[deny]                           # nobody reads these
paths = ["~/Documents/private"]
names = ["*.secret"]

[local_only]                     # the local model may read these; a cloud brain never gets them
paths = ["~/Documents/Notes"]    # unless you share one yourself with /cloud --folder
```

Once a conversation has read from a local-only folder, the local model can no longer propose sending
anything from that conversation to the cloud (until `/reset`): notes cannot leave inside a task text.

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
uv run pytest                     # ~490 tests, no model server or cloud needed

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

Every case runs on a fresh fake home folder and nothing is sent to the cloud. Reports are in
[`eval/results/`](eval/results/); the first one: Inkling 2 Mini passes 24 of 25.
