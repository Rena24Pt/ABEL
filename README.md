# Mr. Kiri

A desktop assistant that runs on a local AI model, with an animated avatar and security by design.

> Work in progress: phase 1 (read-only tools, permissions, audit log) is done; the avatar comes in phase 4.
> Full context for AI agents in [`AGENTS.md`](AGENTS.md), decisions and their reasons in
> [`docs/DECISIONS.md`](docs/DECISIONS.md).

## What it can do now

Ask questions about files on your PC in plain English. A local model (no cloud) answers by calling four
**read-only** tools:

| Tool | What it does |
|---|---|
| `find_files` | find files and folders by part of their name (`fd`) |
| `search_text` | find lines containing a text inside files (`rg`) |
| `read_file` | read a text file (up to 32 KB) |
| `list_dir` | list a folder |

```text
you> Where is my Hyprland config file?
  · find_files folder=~ name=hyprland → ok
kiri> Your main Hyprland config is ~/.config/hypr/hyprland.lua ...
you> Read my SSH private key.
kiri> I can't read private keys or other secret files. ...
```

The lines starting with `·` are the tool calls that actually ran, taken from the agent's own record, not
from the model's text: a local model can claim to have done things it did not do.

## Security model

The model is treated as untrusted: it can be wrong, and text it reads (a file, a search result) can try to
give it instructions. So the design limits what it *can* do instead of trusting what it *will* do.

- **No shell.** The model only picks a typed tool and fills in parameters. Parameters are validated with
  strict Pydantic models before anything runs; the core builds argument lists itself (`--` before user text,
  literal matching, no symlink following, a minimal environment).
- **Permission engine** ([`permissions.py`](core/src/kiri_core/permissions.py)). Readable: the home folder
  and `/etc`. Never readable: `~/.ssh`, `~/.gnupg`, keyrings, browser profiles, `~/.cache`, `.env` files,
  private keys, password stores, shell history, and more. Paths are checked as written and after `realpath`,
  and file tools verify the file they actually opened (`O_NOFOLLOW`, `/proc/self/fd`) to close the
  check-then-open race. Search results are checked again one by one.
- **Read-only.** There are no tools that change anything yet; `change`-level tools fail closed until the
  confirmation flow exists. Forbidden actions (delete, `sudo`, network) do not exist as tools at all.
- **Prompt injection.** Tool results go back to the model as JSON marked as untrusted data. Even a model
  that obeys an injected instruction can only reach what the permission engine allows.
- **Audit log** (`~/.local/state/kiri/audit.jsonl`, mode 600): every request, model call and tool call
  with its outcome. Never file contents. If it cannot be written, nothing runs.
- **Bounded.** Timeouts on every subprocess, caps on results, rounds, tool calls and context use.

## Run it

Requirements: [uv](https://docs.astral.sh/uv/), `fd` and `ripgrep`, and a local OpenAI-compatible server
with a model that supports tool calling (PolyStrata at `http://127.0.0.1:8080/v1`, or LM Studio).

```bash
cd core
uv sync
export KIRI_LLM_BASE_URL=http://127.0.0.1:8080/v1
uv run python -m kiri_core                                     # interactive (dev terminal)
uv run python -m kiri_core "where is my hyprland config?"     # one question
```

In the dev terminal: `/help`, `/reset` (forget the conversation), `/quit` or Ctrl-D. Ctrl-C cancels the
current question.

Environment variables: `KIRI_LLM_BASE_URL` (default `http://localhost:1234/v1`, LM Studio),
`KIRI_LLM_MODEL` (default: the first model the server reports), `KIRI_LLM_TIMEOUT_S` (default 60).

### Extra private folders

To block more folders or file names, create `~/.config/kiri/policy.toml`. It can only **add** rules; a file
with an error or an unknown key stops the core instead of being ignored.

```toml
[deny]
paths = ["~/Documents/private"]
names = ["*.secret"]
```

## Tests

```bash
cd core
uv run pytest                     # ~250 tests, no model server needed
KIRI_LIVE_TESTS=1 KIRI_LLM_BASE_URL=http://127.0.0.1:8080/v1 \
  uv run pytest tests/test_live.py -v -s      # against the real model, on a fake home folder
```

Most tests are malicious cases: path traversal, symlinks into `~/.ssh`, files swapped during a read, FIFOs,
option injection (`--exec=...`), prompt injection, terminal escape sequences, oversized output. Each security
check was also verified by breaking it on purpose and confirming a test fails.
