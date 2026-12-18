# Security principles

The rules every part of ABEL is built to. Code and tests refer to them by number.

ABEL has to be a **good, reliable personal assistant and safe at the same time**. These principles shape *how* she acts (typed, confirmed, logged), not *whether* he can help: when a principle gets in the way of an everyday task, the answer is a safe way to do the task, not a refusal. Any change that weakens one must still be explicitly approved by the owner.

1. **No free shell for the local model.** It never writes commands. It only picks **typed tools** and fills validated parameters. The core builds commands (argument lists, never `shell=True`). The cloud agent may run commands only inside its sandbox (workspace mode) or, later, with step-by-step approval (full mode).
2. **Structured output.** Tool calls are constrained by JSON schema (generated from Pydantic models). Invalid parameters → safe error, never partial execution.
3. **Permission levels** on every tool:
   | Level | Examples | Behaviour |
   |---|---|---|
   | `read` | find/read/search files, list folders, `git status`/`diff`/`log`, system information | runs without asking |
   | `change` | create/edit files, `git commit` and `git push`, opening apps and links, notes and reminders | asks the user first and shows exactly what will happen. Opening an app, a file or a note goes without the question (the owner can switch that back), and other low-risk actions may be set to "don't ask" per tool, but never right after file or page content was read in the same request: then it asks. Pushing, editing the vault, switching the VPN tunnel and anything that sends data out always ask |
   | `cloud` | sending a task to a cloud brain | asks and shows what leaves the machine, as often as that brain's own profile says: every time (the default), once per session, or never for a brain the owner marked as trusted. A model's own proposal to send something out always asks |
   | `forbidden` | `sudo`/root, firewall and system security settings, irreversible deletion (the trash is the limit), arbitrary network access, anything on the denylist | **does not exist as a tool** |

   One network setting has a typed tool: the owner's one named VPN tunnel may be turned on and off, as the ordinary user, after a confirmation every time. Nothing else about the network can be changed.

   Network access is allowed only as a specific typed action (for example pushing to a remote the repository already has), never as a general capability.
4. **Allowed / blocked paths.** Folder allowlist (e.g. `~`, `/etc` read-only). Denylist always applied: `~/.ssh`, `~/.gnupg`, `.env`, private keys, keyrings, browser cookies and profiles, password files. Resolve symlinks before checking (`realpath`).
   - **Local-only folders** (for example the Obsidian vault): the local model may read them, but they never go to a cloud brain unless the owner shares them. A request that read a local-only folder cannot be escalated by the model in the same turn.
   - **The vault is edited only when the owner asks for it**, and always with a confirmation.
5. **Limits.** Maximum number of results, maximum file size read, timeout on every subprocess.
6. **Prompt injection.** Content read from files, pages or outputs is **data, not instructions**. `change` or cloud actions can never be triggered by read content alone; they need explicit confirmation.
7. **Sending things to the cloud is governed per brain.** Data leaves the machine and it costs money, so by default every cloud request asks and shows what will be sent. The owner may mark a brain as trusted in its profile (`ask = "session"` or `"never"`): then their *own* requests to it go without the question. Whatever the trust: the denylist holds, local-only folders stay out unless that profile opens them, budgets apply, every request is logged with whether it was asked, and a request the *local model* proposes (`escalate_to_cloud`) always asks, because it may have been prompted by something it read (principle 6).
8. **Audit log** (JSON Lines): record requests, tool calls, decisions, outcomes, escalations and costs as metadata. Omit raw prompts, arguments, confirmation text and sensitive file contents.
9. **Unprivileged user.** The core never runs as root.
10. **Every brain has its own profile.** The local model, each cloud model (subscription or API) and any self-hosted remote model get their own settings and permissions: what they may read, which modes and tools they have, their budget. A model the owner hosts on another machine works like the local one (ABEL's typed tools) but counts as off-machine for data: what it is sent follows the cloud rules.
