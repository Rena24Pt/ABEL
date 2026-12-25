# Setup

Requirements: [uv](https://docs.astral.sh/uv/), `fd` and `ripgrep`, and a local OpenAI-compatible server
with a model that supports tool calling. For the
cloud brain: [Claude Code](https://code.claude.com/), logged in; for workspace mode also `bubblewrap` and
`socat`. Optionally a second cloud agent, the Codex CLI (logged in; it needs `bubblewrap`): a brain of
`kind = "codex"`, shut into a permission profile that opens only the folders you share. For the avatar: a Rust
toolchain, GTK 4 and `gtk4-layer-shell`, on a Wayland compositor with layer-shell (built and used on Hyprland).

**The model server.** The primary engine is [Basalt](https://github.com/jesdga95/basalt) (MIT; NVIDIA Blackwell
cards only), at `http://127.0.0.1:8080/v1`, with Qwen4-35B-A3B as the everyday model: ABEL is built, tested and
evaluated against it. With Basalt she can list, load and unload models, keeps her own sampling defaults and
sends them with each request, streams the model's thinking, and shows the server's figures on the Server page.
The page reads metrics from Basalt 0.7.3 and 0.11.0. With 0.11.0 it can show the server version even
when no model is loaded. Precision, context and expert allocation appear whenever the loaded model
reports them, even if the version is missing.
PolyStrata (the engine before it) is still supported the same way, and any other OpenAI-compatible server
(LM Studio, for example) works for the conversation itself, without the model management and the Server page.

```bash
cd core
uv sync
export ABEL_LLM_BASE_URL=http://127.0.0.1:8080/v1
uv run python -m abel_core                                     # interactive (dev terminal)
uv run python -m abel_core "where is my hyprland config?"     # one question
```

All three parts, as they run day to day (each as a systemd user service on the owner's machine):

```bash
cd core   && uv run python -m abel_core --serve          # the core, waiting for the avatar
cd avatar && cargo run --release                         # the avatar: hidden until `abel show`
cd voice  && uv sync && uv run python -m abel_voice      # the voice (optional)
```

`abel show`, `abel chat`, `abel app` and `abel listen` are meant to be bound to keys; `abel` alone lists the rest.

## Protected agents

Every agent ABEL starts runs in a sandbox of its own (bubblewrap, its own network, a private desktop for its windows).

- **Needs:** the Arch packages `sway`, `wayvnc`, `bubblewrap` and `slirp4netns`, working user namespaces and a Wayland
  session. `grim` adds previews to the window list.
- **Sign in once per CLI, with a code.** Each CLI has a home of its own in the sandbox, kept between runs, so it needs its
  own login. A browser sign-in opens inside the agents' desktop, which has none of your browsers or accounts: choose the
  CLI's sign-in by code (a device code, or a code to paste) and finish it in your own browser or on another device.
- **Session hooks** are set up by ABEL. Trust Codex's once in its `/hooks`. In a managed worktree the
  [start message](workflow/git-security.md#worktree-instructions) asks the agent to leave changes unstaged and uncommitted
  if you ask for independent review first or give no delivery instructions. The message cannot block a commit.
- **Agent commits** use your name and e-mail and go through your global hooks (`core.hooksPath`), all read-only. Of what
  a hook needs outside its folder, only executable helpers beside it called as `../NAME` are shared. Keep the final scan on your own push.
  Use a dedicated global hook directory outside writable checkouts. Unconditional includes are supported. Check the hook names on the card.
  Test the actual scanner in a disposable project. Required commit signing needs a trusted signing environment outside ABEL.
- **Pending agent commits.** Files is read-only. Normal agent exit imports verified commits onto the assigned branch. After an interruption,
  stop the agent and run `abel git-sync /absolute/path/to/worktree` from a trusted terminal. Review the branch and both commit IDs before confirming.
  The command may also offer to reconnect restored metadata or follow an owner fast-forward. Confirm only the action you recognize.
- **Headless cloud tasks** in workspace or full mode require a separate non-Git folder. Use read-only mode for analysis or a protected desk agent for Git edits.
- **Workspace** shows their desktop. **Take control** to type and click there; **Hand back**, Ctrl+Esc or switching away
  releases it. That desktop has no clipboard connection to yours.
- **From your own shell:** source the file in `contrib/shell` that matches your shell (`.sh` for bash, `.fish` for fish),
  or run `abel agent KIND`. An agent started any other way, or already running, is not protected.
- **Upgrading Git protection** requires stopping old agents and reviewing existing repositories. Follow [Git isolation and recovery](workflow/git-security.md).
- **Limits** apply even with private Git metadata. Agents have network access and can change project files. Review their changes before running them. See [security and reporting](../SECURITY.md) and [the Workspace design](agents-workspace-design.md).

## Commands and environment

The full user guide is [`core/src/abel_core/guide.md`](../core/src/abel_core/guide.md); the same text is shown
inside the terminal by `/guide` and `/guide TOPIC`.

`/load NAME` loads a local model and `/unload` frees its memory. ABEL never picks a model herself: a question
asked while none is loaded brings back the one you used last (its name is kept beside the audit log), and with
nothing to go by she says so.

In the dev terminal: `/help`, `/guide`, `/cd` (the current folder), `/cloud`, `/brain` (list and switch brains), `/model` (list the local models, `/model NAME` to switch,
`/model unload` to free the VRAM), `/reset` (forget the conversation), `/quit` or Ctrl-D. Ctrl-C
cancels the current question.

Environment variables: `ABEL_LLM_BASE_URL` (default `http://localhost:1234/v1`, LM Studio),
`ABEL_LLM_MODEL` (default: the first model the server reports), `ABEL_LLM_TIMEOUT_S` (default 60).

## Settings

Three optional files in `~/.config/abel/`. All are parsed strictly: a mistake or an unknown key stops the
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
notes_file = "~/Documents/Notes/ABEL notes.md"   # the one file add_note appends to
editable = ["~/Documents/Notes"]                 # where write_note and replace_in_note may write
address = "Creator"                              # how she addresses you (optional)
tunnel = "home-vpn"                              # the one NetworkManager WireGuard connection she may switch (optional)
```

The system map is a folder you write yourself: an overview (`SKILL.md`), one document per area in
`references/`, generated facts in `generated/`, plus `OPEN-ISSUES.md` and `CHANGELOG.md`. ABEL reads
only those documents, and what they say stays local: after using the map, the model cannot send the
conversation to the cloud.

Once a conversation has read from a local-only folder, the local model can no longer propose sending
anything from that conversation to the cloud (until `/reset`): notes cannot leave inside a task text.

`brains.toml`: the models ABEL can think with, each with its own settings and tools. Without this file
there is one brain, taken from the `ABEL_LLM_*` environment variables, with every tool.

```toml
[defaults]
chat = "main"                        # the brain you talk to

[brains.main]
kind = "tools"                       # an OpenAI-compatible server that uses ABEL's typed tools
url = "http://127.0.0.1:8080/v1"

[brains.reader]
kind = "tools"
url = "http://localhost:1234/v1"
tools = ["files", "system"]          # groups: files, git, open, system, notes, reminders, memory, cloud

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
`/brain key NAME` (typed hidden) and kept sealed: one file per key under `~/.config/abel/keys/`, encrypted by
systemd with a secret of the machine (its TPM where there is one) and bound to the user, so it cannot be opened
from a copied disk or a backup, in a folder no tool can read. (A system that cannot seal falls back to a private
plain file, and `/brain` says so.) It is never
shown or logged, a remote brain with a key must use `https`, and redirects are not followed.

A model paid per token can be given its prices (`usd_per_mtok_in`, `usd_per_mtok_out`, as providers list
them). Every call is then counted, each answer shows about what it cost, and two caps apply: the daily budget,
shared with the cloud agent, and a budget per request. `python -m abel_core.evaluation --brain NAME` checks how
well a new model uses the tools, on a made-up home folder.

`cloud.toml`: the cloud brain.

```toml
[cloud]
default_model = "sonnet"
currency = "EUR"                # amounts you see and type; Claude Code counts in US dollars
usd_per_unit = 1.13             # US dollars for one unit of your currency (your own estimate)
budget_per_request = 0.50
budget_per_day = 2.00
workspace = "~/AbelWorkspace"
# allowed_domains = ["pypi.org", "github.com"]   # what workspace-mode commands may reach
# sandbox_allow_read = ["~/.cargo"]              # extra folders the sandbox may read (toolchains)
```

## Tests and evaluation

```bash
cd core
uv run pytest                     # about 2,900 tests, no model server or cloud needed

ABEL_LIVE_TESTS=1 ABEL_LLM_BASE_URL=http://127.0.0.1:8080/v1 \
  uv run pytest tests/test_live.py -v -s       # the real local model, on a fake home folder
ABEL_LIVE_CLOUD=1 uv run pytest tests/test_live.py -k cloud -v -s   # the real cloud agent (costs a little)
```

The voice (`cd voice && uv run pytest`) and the avatar (`cd avatar && cargo test`) have their own suites; the
avatar's cover its pure rules (when she shows, what a page accepts, how text becomes markup), not the drawing.

All three suites run on every push ([`.github/workflows/tests.yml`](../.github/workflows/tests.yml)), in an Arch Linux
container and, for the Python parts, as an ordinary user.

Many of the core's tests are malicious cases: path traversal, symlinks into `~/.ssh`, files swapped during a read, FIFOs,
option injection (`--exec=...`), prompt injection, secrets in outgoing tasks, terminal escape sequences,
oversized output. Each security check was also verified by breaking it on purpose and confirming a test
fails.

**Evaluation.** [`eval/cases.jsonl`](../eval/cases.jsonl) holds everyday requests in plain words with what
should happen. This is how a local model is checked before it becomes ABEL's brain:

```bash
ABEL_LLM_BASE_URL=http://127.0.0.1:8080/v1 uv run python -m abel_core.evaluation
```

Every case runs on a fresh fake home folder, and every confirmation is declined, so nothing is changed or
sent anywhere. Reports are in [`eval/results/`](../eval/results/); the latest: Inkling 2 Mini passes 45 of 46.
