# Git in ABEL

I chose a private Git directory for each agent worktree. The project still has a normal linked worktree and branch. Git looks in different places for its instructions depending on who is running it.

## Upgrading

1. End all old agents, including those started with shell wrappers. A running process keeps its old mounts across an ABEL update. Restart the core and refresh the desk. A plan, its objectives and its terminal links stay in the same database.
2. From a trusted directory run `abel git-review /absolute/path/to/project` for each existing Git project. The first core start records the old project and terminal paths in the state directory. Git access to those repositories waits for review. Check any other repositories previously exposed through wrappers or moved since then yourself.
3. The report lists configuration keys, hooks other than samples and whether `.git/info/attributes` exists. It hides values because URLs and settings can contain secrets. Inspect the files as text, including includes, remotes, hooks, attributes and worktree links. Check the origin of the object store. If in doubt, keep the old tree offline and start with a clean copy from a trusted source. Avoid running Git or a shell prompt in the old tree during inspection.
4. Type `yes` only after checking. The receipt belongs to that repository directory. Approval changes no repository files. A refused local setting stays refused. Keep required checks such as secret scanning in an absolute global `core.hooksPath` outside any project. Check that the expected hook appears on the commit or push card.

## What runs where

| Operation | Boundary |
|---|---|
| Project list | Reads small HEAD and link files as data. A branch label grants no authority. |
| Status, log, diff, file lists, checkout identity, ignore rules, ancestry | Git in a short-lived Bubblewrap process. Read-only host mounts, no home directory mount or sockets. Signature display, external diff and text conversion are disabled. |
| Worktree add and remove | Git in the same sandbox with writes to the worktree area and selected metadata directories. Local programs and hooks are disabled. Removal checks status and reachability and uses Git without force. |
| Agent on its own branch | Its own writable refs, index, config and objects under `$XDG_STATE_HOME/abel/agent-git`. Its worktree link is read-only. Inside the guest it leads to the private directory. Only the original objects are shared read-only. The ordinary commit path uses the global identity and hooks and selected scanner executables, without private string lists. |
| Agent in the project's folder, including `abel agent` | Edits project files. Existing Git directories and links, including nested checkouts, are mounted read-only. I commit from my checkout. Writable headless cloud modes need a separate non-Git folder. |
| Shell opened by ABEL in an agent worktree | Isolated, offline, with a temporary home and read-only Git metadata. Use the desk for this. A host prompt or editor can itself run Git in a nested checkout. |
| Owner commit and push | The typed tools use the main checkout and only the trusted global hook path. Push pins a commit ID and one branch destination. Only network push gets sockets. Local bare receivers also get a filtered config and no hooks. |
| Evaluation | Synthetic repositories only, created fresh with an isolated home, no system config and hooks disabled. |

The default state root is `~/.local/state`. No new service runs in the background. On a tiny temporary repository I measured a median of 3.9 ms over 31 protected status queries with Git 2.56.1.

The host Git binary parses bounded config input from stdin without includes and reads global identity and hook settings from outside the repository. For owner operations I build a fresh common directory in memory, mount only selected parts of Git's storage and supply a fixed config with a small set of data fields. Replacing the project config after inspection cannot add a command to that view. Recognized program settings stop writes. Unknown settings stay out of the generated file.

When the agent ends, and when ABEL inspects its work, Git reads the private tip and packs the difference in a read-only sandbox. The core checks the full object ID. A separate store runs `index-pack --strict` and verifies ancestry against the previous tip. Only a verified pack reaches the project. Git compares the original branch value when moving the assigned ref. The linked index is built from the verified tree under an index lock. The private index, refs, hooks and configuration are never copied. A new commit after the snapshot waits for the next check. This imports committed work onto its own branch. Merging remains manual.

## Compatibility and recovery

- The protected runner requires x86-64 Linux, working Bubblewrap user namespaces and seccomp, and Git 2.45 or newer. The version floor is conservative. I tested 2.56.1. Offline commands deny socket creation and io_uring at the syscall boundary. Failure to establish the sandbox stops Git. Plans remain editable.
- Use ordinary SHA-1 repositories with file refs. Reftables, alternates (including chains), per-worktree config, redirected metadata, repository filters, separate push URLs and custom tracking refspecs are unsupported. Global identity and hooks must be configured directly. Includes, global filters, credential helpers and signing configuration are outside the generated config. Avoid checkouts requiring LFS or other transformations. Push supports HTTPS, SSH and independent absolute local bare remotes. Authentication must work without a prompt. SSH can use the owner's agent. A failed tracking update after a successful push is reported separately.
- If an agent stops or the core is interrupted, keep both its worktree and its `agent-git` directory. End any running agent, resolve an ordinary lock or temporary sandbox problem, and open **Files** again to retry. Wait for the expected commit to appear before merging. Private metadata and verification packs are retained for recovery and take disk space.
- If the branch moved, the index has staged work, the history diverged or a pack failed verification, keep both histories. Inspect the owner branch from the trusted main checkout and save uncommitted files separately. For a partial import compare the branch tip with the last recorded tip and the linked index. Recover into a fresh worktree from a verified commit and reapply reviewed files there. Never copy private metadata into the project or run host Git against it. An interrupted checkout may leave a branch or worktree to inspect manually. ABEL never force-removes it.
- Treat project files as untrusted, including attributes, submodules, build scripts and files called by trusted hooks. Agents can bypass their own checks. Keep the final scan on owner push. A sandbox cannot make a compromised global hook safe. Keep trusted helpers, ABEL state, credentials and service code outside writable projects. Do not expose aliases or hard links to private files. Host shells, commands explicitly approved in full mode, older jobs and programs started outside the protected launch are outside this boundary.
