# Git in ABEL

I chose a private Git directory for each agent worktree. The project still has a normal linked worktree and branch. Git looks in different places for its instructions depending on who is running it.

## Upgrading

1. End all old agents, including those started with shell wrappers. A running process keeps its old mounts across an ABEL update. The worktree picker uses protocol 30. Deploy the matching core, CLI and rebuilt avatar together. A plan, its objectives and its terminal links stay in the same database.
2. From a trusted directory run `abel git-review /absolute/path/to/project` for each existing Git project. The first core start records the old project and terminal paths in the state directory. Git access to those repositories waits for review. Check any other repositories previously exposed through wrappers or moved since then yourself.
3. The report lists configuration keys, hooks other than samples and whether `.git/info/attributes` exists. It hides values because URLs and settings can contain secrets. Inspect the files as text, including includes, remotes, hooks, attributes and worktree links. Check the origin of the object store. If in doubt, keep the old tree offline and start with a clean copy from a trusted source. Avoid running Git or a shell prompt in the old tree during inspection.
4. Type `yes` only after checking. **Repeat this once for older approvals when moving to v1.** ABEL preserves the empty legacy markers but never uses them. Approval changes no repository files. A refused local setting stays refused. Keep required checks such as secret scanning in an absolute global `core.hooksPath` outside any project. Check that the expected hook appears on the commit or push card.
5. Existing linked worktrees keep their branches, files, plans and terminal associations. A first protected launch starts private history and a private index from the assigned branch tip. Preserve staged changes in the old linked index first. They stay on the owner side and block import. Existing private checkouts reuse the same record. Check for pending work with `abel git-sync` before reopening. Older interrupted imports have no journal, so a mismatch needs manual inspection. A running terminal never acquires new mounts in place.

## Choosing an existing worktree

From the original project choose **Start an agent → Existing worktree**. I use **Refresh** after adding a checkout by hand. This asks protected Git for that repository's linked checkouts once. The normal desk watcher still reads only the project and its terminals. The picker shows at most 64 registrations from a bounded 1 MiB listing, including unavailable checkouts. A shell or an ended agent can share the folder. An open agent reserves the whole checkout, even under another project. Three agents can be open in total.

I check the branch, working files and full destination before starting. For a project inside a repository the same subfolder has to exist in the linked checkout. A redirect, a nested repository there or a missing folder stops the launch. The project still needs its usual privacy and agent permissions. The desk can mount the selected managed working folder without opening the rest of ABEL state. Destination exclusions and local-only restrictions still apply. The card checks repository approval, the full checkout, trusted global Git settings, the checkout lock and any private history. It checks again at launch.

The desk sends the selected checkout identity, branch and full starting commit to the supervisor. Under its own checkout lease the supervisor verifies the selection when preparing new or existing private Git state and rechecks the branch and commit before starting the sandbox. If another writer advances the branch in between, I refresh the worktrees and choose again. A refresh can show that the previous private history needs recovery. Reopening an existing session still follows its assigned branch.

**Adoption.** A manually added worktree needs an attached `abel/…` or `abel-…` branch accepted by the existing [private Git setup](../../core/src/abel_core/agent_git.py) and a real folder directly under `$XDG_STATE_HOME/abel/worktrees`. The usual default is `~/.local/state/abel/worktrees`. I tick **Adopt this worktree for protected agents** and choose **Adopt and start**. This records the decision after the last checks, before requesting a terminal. The decision can survive a terminal start failure. A failed start never rolls back an existing folder or branch. Closing a terminal keeps both. The separate explicit removal confirmation still applies.

I keep creation and adoption receipts in the private `worktree-origins` directory beside `worktrees` and `agent-git`. Preserve all three together. A receipt uses the canonical checkout and Git paths, their inode numbers, the checkout link and the linked `commondir` stamp. Ordinary branch edits and terminal moves leave it intact. Reusing a name alone gives no receipt. Older checkouts without this evidence require explicit adoption in the picker, even when they have private history. A damaged receipt blocks that choice. A changed identity can require a fresh decision. Restoring old state and all matching identities together cannot be detected by these receipts. They cannot approve a repository, replace the private association, repair history or authorize removal.

**Explicit removal.** I can request **Remove its folder** from an ended agent terminal, or from an ended shell if the project has no agent row left for that worktree. The same rules apply to manually created, adopted and ABEL-created checkouts in the managed area. Adoption changes no removal rights. The picker has no removal action. All associated terminals must have ended. The core verifies the repository, worktree links, clean status, commit reachability and any private history. I have to confirm the preview, including any ignored files that will go too. Removal takes the whole checkout and the selected terminal row, retires matching private state and keeps the branch. Closing a terminal alone keeps the checkout.

The clean or modified label describes the linked checkout as seen through protected owner status. It includes staged, unstaged and visible untracked files. Ignored files and private staging can still exist. Review those separately. The agent can read and edit the working files as they stand. Starting here never copies project instructions over them, switches branches, stashes edits or resets an index. Owner staging stays separate and can block [publication](#viewing-and-importing-commits). Pending private commits, a publication journal or an uncertain association still require [recovery](#recovery-decisions).

### Possible extensions awaiting approval

I left external folders unavailable. Private storage and `git-sync` currently depend on the managed location, and the desk protects shells there. Supporting other roots would require an explicit owner grant for the exact checkout, an independent registry under trusted state that resolves the same identity for launch, shell isolation, inspection, locking and recovery, and privacy checks on both the original and new paths. I would keep removal outside that grant.

I also left other branch names unavailable. Publication can advance the assigned ref automatically on normal return. Extending it would need an explicit per-repository and per-ref permission, a check for protected or shared branches, and the same recorded assignment enforced during setup, publication and journal recovery. Neither extension has a direct owner Git fallback.

## Repository approval v1

I kept this check limited to the upgrade inventory. It applies when the main checkout overlaps a project or terminal path in `$XDG_STATE_HOME/abel/git-review/previous`. Linked worktrees share the common Git directory. A project outside this inventory still has all the ordinary Git isolation and confirmation checks. Review grants no permission to run an agent, publish a commit, merge, push or approve a Workflow Run.

The old lookup included the device number. A new number after mounting the same subvolume could hide an existing approval. The old filename alone cannot identify its repository reliably. I use the SHA-256 of the canonical common directory path as a lookup key in `repo-<digest>.json`. A match requires the entire v1 record including that key and all of the following fields.

- Linux x86-64 Btrfs, checked with `fstatfs`, and the filesystem UUID from `BTRFS_IOC_FS_INFO`.
- The local subvolume UUID and tree ID from `BTRFS_IOC_GET_SUBVOL_INFO`. The ID must agree with `statx`. A [Btrfs snapshot](https://btrfs.readthedocs.io/en/latest/Subvolumes.html#inode-numbers) can preserve inode numbers and creation times in another subvolume.
- The directory inode and nanosecond birth time from [statx](https://man7.org/linux/man-pages/man2/statx.2.html) on the same open directory. Linux 6.10 introduced the subvolume field. ABEL checks the returned capabilities even on newer kernels. Normal edits can change directory modification and change times, so neither is part of the receipt.

ABEL validates the complete v1 record before asking for confirmation. Missing or extra fields, an invalid filesystem name, malformed or zero UUIDs, and incorrect numeric types or ranges stop review. ABEL leaves the original bytes untouched for recovery. A valid record with a different repository identity still requires a fresh inspection and an explicit `yes`.

The original directory stays open while I answer. ABEL checks the metadata, running agents and layout again, then reopens the directory by name and compares identities. The device number participates only in a live comparison. A single writer locks the private review directory (0700). New files use 0600. ABEL flushes a new file in that directory, atomically replaces the record and flushes the directory. A leftover temporary file grants nothing.

The audit event `git_review` records time, version and outcome only. `confirmed` records my decision before publication. A later `review_failed` can mean the write failed. Check the command result and look for `verified` on protected access. Audit failure blocks the decision. No paths, stable identifiers, settings, hook names or answers enter the event.

| What stopped | What I check |
|---|---|
| Review required | Confirm the CLI and core use the same private state root. End older agents and inspect the repository again. Never rename an old marker to match. |
| Identity changed | Stop writers. Check the mount, snapshot history and repository origin. Restore the original checkout or inspect the replacement from scratch before giving a new yes. |
| Missing capabilities or UUIDs | Check the actual common directory mount, kernel support and permissions. Unsupported filesystems and subvolumes without usable UUIDs stay blocked. There is no path-only exception. |
| Invalid state, unknown version or uncertain durability | Stop Git activity. Preserve the inventory and both receipt formats. Check space, owner, modes and links. Use the matching version or a consistent trusted backup. If only a receipt is damaged, archive it outside the active directory before a fresh review. Never edit a record to make it match. |

This assumes trusted owner state, kernel and mounts. A block-level clone preserving **all** identifiers, rollback of the trusted state itself or rewriting contents inside the original directory can escape identity comparison. The check cannot stop a privileged mount change after the check returns. Keep writers stopped during review. The private checkout association, publication journal, isolation and per-action checks remain essential.

### Rollback

1. Stop the core, agents, wrappers and other Git writers. Preserve the checkout, desk, worktrees, private Git state, journals and entire review directory together. Keep backups private and preserve hard links. Never mix CLI and core versions.
2. Prefer keeping Git access stopped until a corrected v1 build is available. An older build ignores v1 and can silently accept an old marker if the device number matches again.
3. If a downgrade is essential, with everything stopped move the whole review directory into private offline storage. In its place create a real owner-only 0700 directory containing **only** a verified 0600 copy of the unchanged `previous` inventory. Verify its contents and the state root before starting the older pair. If the inventory is uncertain, keep Git offline. Never regenerate it from a possibly changed project list.
4. Verify access is blocked before any fresh manual review on the older build. Its device-number limitation returns. On returning to v1, archive the downgrade state separately and repeat with the verified inventory and a fresh review. Keep all copies for investigation.

### Owner acceptance on a real reboot

After independent security review, use an isolated persistent test home and XDG state on the intended machine. Keep the state outside a disposable Btrfs subvolume containing a synthetic main checkout. Set `GIT_CONFIG_GLOBAL` to an independent, owner-controlled synthetic file outside the checkout and ABEL state. Use the same reviewed build, private environment and absolute paths throughout. Keep real projects, services and agent logins out of the trial.

1. Seed a disposable desk with that project **before** its initial inventory. Confirm protected status refuses it. An empty inventory or a successful first status invalidates the trial. Run the matching `abel git-review FOLDER` from a trusted directory and inspect the fixture before typing `yes`.
2. Verify protected status on the main and a linked checkout using the core's `gitbox.run(folder, ["status"])`. Record the build, kernel, mount, device number, inode, birth time, receipt checksum and audit outcome privately. Stop all test processes.
3. Reboot normally. Reopen the same protected checkouts without reviewing again. Require successful status, a new `verified` event and an unchanged receipt. Repeat after a safe remount of the test volume. Record whether the device number actually changed. A stable number leaves live renumbering unproven.
4. With test processes stopped, keep the original and substitute a snapshot at the same path. Require refusal without a prompt granting trust or receipt changes. Repeat with a fresh repository at that path. Restore the original and require success. Stop on any unexpected result and retain the evidence. Exercise rollback separately on a copy of the disposable state.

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

The default state root is `~/.local/state`. No new service runs in the background. Git operations run on demand. The earlier timing predates the additional global configuration checks.

The host Git binary parses bounded config input from stdin with automatic include expansion disabled. ABEL resolves trusted global includes separately as described below. For owner operations I build a fresh common directory in memory, mount only selected parts of Git's storage and supply a fixed config with a small set of data fields. Replacing the project config after inspection cannot add a command to that view. Recognized program settings stop writes. Unknown settings stay out of the generated file.

## Global hooks and secret scanning

I use a dedicated directory for global commit and push hooks. The owner tools and the guest supervisor resolve the same settings. They read `$XDG_CONFIG_HOME/git/config` (normally `~/.config/git/config`) followed by `~/.gitconfig`, or the explicit absolute `GIT_CONFIG_GLOBAL` file. An unconditional `[include]` with `path` is read at that point in the file. Relative includes start beside the including file. Absolute and `~/` paths work. The last applicable value wins. ABEL selects identity, hook location, signing requirement and ignore settings. It never gives the guest the original global configuration. Keep the launch environment consistent between the core, tmux and your shell.

Use an absolute or `~/` global `core.hooksPath`. Use regular files and directories controlled by the account or root, outside Git checkouts, ABEL state and agent-writable folders. Avoid symlinks, hard links and shared write access. A symlinked `~/.gitconfig` can point to a separately checked file. A home repository alone is allowed when the selected project is separate from the settings. Keep the home checkout under your exclusive control. ABEL stops on missing includes, cycles, conditional includes, named hooks, relative hook directories, or an empty or unusable installation. Move required hooks into an unconditional, trusted configuration. A change to the checked settings or hooks after confirmation requires a fresh review. Local hooks stay disabled.

An explicit global `core.hooksPath=/dev/null` disables scanning. ABEL refuses protected Git sessions, owner commits and pushes with that setting. An environment override of `GIT_CONFIG_GLOBAL=/dev/null` can also hide required signing and other trusted paths. ABEL refuses those operations and protected file sessions with that override. Status can still read ignore rules under the selected profile. Use the same trusted global profile in the CLI and the core. ABEL's own internal configuration for isolated Git processes is separate.

I keep a scanner in a dedicated directory with this layout.

```text
scanner/
    hooks/pre-commit
    hooks/pre-push
    scan
    patterns/rules.txt
```

The guest receives the hooks directory read-only. Hook scripts can reference a regular executable sibling as `/../scan` and private rules as `/../patterns/rules.txt`. ABEL recognizes literal sibling names, not arbitrary shell expressions. It shares only the directly referenced executable helpers. Keep private data outside the hooks directory and never mark a direct data file executable. A referenced sibling directory stays private, including its executable descendants. The trust check covers up to 512 entries across those directories. Use regular files and real directories without shared write access. Changes between confirmation and revalidation stop the operation.

Owner tools can read the entire dedicated parent. Keep unrelated files out of it. For hooks directly under the home directory only the hooks directory and identified executable helpers are mounted. Move sibling data directories and hooks together to a dedicated location. Hook dependencies elsewhere may be absent. System Git settings, credential helpers, signing programs and global filters are outside this configuration. Without a configured global hook path there is no global scan. ABEL cannot infer a missing policy or verify what arbitrary scripts scan. Verify required pre-commit and pre-push checks with a synthetic match before relying on them. A guest can deliberately bypass a hook. Keep the complete check on the owner's push.

Owner hooks run with a private process filesystem inside a PID namespace. Bash process substitution and `/dev/stdin` work there. The hook launcher forwards arguments and standard input, preserves failures and rejects common missing-command and runtime diagnostics even on zero exit. Git decides which hooks can veto an action. A post-commit hook cannot undo a commit. Tool results include bounded, redacted Git diagnostics. The audit contains metadata only. The diagnostic checks can mistake ordinary text for an error and cannot detect a hook that hides failures. Test with synthetic matches, and make the scanner return failure if a dependency or required pattern list is missing.

The protected shell also gets private process information, a single local account entry and a UTF-8 locale. It remains offline with a temporary home. Project-specific toolchains, user initialization and most of `/etc` are absent. A plain file session without Git gets no owner identity or global scanning hooks. ABEL checks possible configuration paths for overlap, including conditional profile files. Unreadable or unsafe paths can still prevent launch.

A global `commit.gpgSign` requirement blocks protected commits and Git agent setup. Use your own trusted signing environment. Owner status, untracked lists and removal checks apply a validated `core.excludesFile` or the XDG Git ignore file. The guest receives no mount for either ignore file. Check the ignored files named on removal. Changes to the listed selection require another confirmation. Keep backups of ignored directories, including their contents. A global ignore alone never authorizes copying private instructions to an agent.

## Worktree instructions

For the three built-in agents, [the supervisor](../../core/src/abel_core/guest.py) installs a synchronous `SessionStart` command.
[The command](../../core/src/abel_core/guest_hook.py) gives worktree instructions only when the private Git mounts include `/opt/abel/own-branch`.
It reads the branch with `git branch --show-current`. If the name is unavailable, the same rules still apply. Project-folder sessions and
`abel agent` receive no worktree message.

| Agent | How the message arrives |
|---|---|
| Codex | The private home's `.codex/hooks.json` calls `abel context`. Trust the hook in `/hooks`. It returns plain text. |
| Claude Code | The launcher's `--settings` supplies the same command. It returns plain text. |
| Antigravity | The `abel` entry in the private home's `.gemini/config/hooks.json` calls `abel context --source antigravity`. It uses the event's `cwd` and returns JSON under `injectSteps[0].systemMessage.systemMessage`. |

I ask the agent to stay in its assigned worktree and branch and report changed files, test commands, results and Git status.
If I request independent review first or give no delivery instructions, it should leave changes unstaged and uncommitted.
A commit needs explicit authorisation from me or an applicable workflow policy I approved. Switching branches, merging, rebasing,
deleting branches and pushing each need their own explicit authorisation.

These are instructions. The agent can still write its private index and history. Check the first prompt, plan brief and project instructions
(including copied `AGENTS.md` and `CLAUDE.md`) for conflicting directions. A resumed conversation may still contain the old instruction.
The [normal import on exit](#viewing-and-importing-commits) still applies even if I asked for review first.

### Future enforcement

To enforce review before staging or committing, I would keep the editor away from writable Git metadata and have a trusted process
check explicit authority against the exact reviewed changes, base and assigned branch before writing the index or creating a commit.
Preventing publication would also require a durable hold across exit, sync, reopen and recovery until separately authorised.
The [orchestration design](01-orchestration.md#from-private-work-to-an-isolated-commit) describes this future work.

## Viewing and importing commits

Files reads private commits and diffs in a read-only, offline sandbox. Ancestry and checkout checks on the owner side describe the published history. Inspection, reopening and removal never import commits. The supervisor synchronizes when the agent returns normally. To import pending commits or finish an interruption, stop the agent and run the following command in a trusted terminal outside the checkout.

```sh
abel git-sync /absolute/path/to/managed/worktree
```

Check the worktree, repository, assigned branch and full old and new commit IDs. Only type `yes` if they match what you reviewed. ABEL rechecks the selection under a per-worktree lock. A later private commit needs its own synchronization. This command never merges, pushes, changes project files, or copies private staging. It needs a managed linked checkout under the same ABEL state root. Project and state root aliases must resolve to the original directories. Keep `worktrees` and `agent-git` together under that root. Redirecting just `worktrees` is unsupported. Reopening or removing a worktree with pending commits stops with a reminder. Removal also stops for private staged changes or additional refs.

Git packs a pinned private tip in the read-only sandbox. A separate store runs `index-pack --strict` and verifies ancestry against the recorded tip. A trusted `publishing` journal beside the private directory records the assigned ref, old and new IDs, original linked index identity and digest, and the verified pack and its digest before writing owner objects. Git builds a fresh linked index from the verified tree. ABEL saves its name and fingerprint before taking `index.lock` with a hard link. A matching inode identifies a surviving ABEL lock. Git compares the original branch value before advancing it. ABEL records that step, flushes the directory containing the hard link and saves the installation checkpoint before replacing the linked index. It then updates the synchronization record atomically and retires the journal. A later writer keeps its own lock.

**An interrupted installation can deliberately leave Git busy.** Keep `index.lock`, the `abel-index-*` candidate, the journal and the linked index together. Preserve hard links in backups. Check free space and permissions before retrying with `abel git-sync WORKTREE`. The retry checks the branch, index contents and lock identity again. If replacement finished, ABEL can recognize the new index even after a stat refresh. If the checkpoint exists but the index still looks old and the matching lock is gone, stop. Earlier versions could leave this state. It is indistinguishable from staging the old tree after a successful replacement. Never recreate the lock or edit the journal to force a retry. Preserve staging and both histories for manual recovery.

## Recovery decisions

1. Stop other writers and preserve the linked folder, the common Git directory and ABEL state together. Keep the complete `agent-git` directory, including old generations and hidden initialization directories. Check that the CLI and the core use the same state location. If the common Git directory changed, check [repository approval](#repository-approval-v1) first.
2. Run `abel git-sync WORKTREE` from outside the checkout. The command can offer different actions. Read the prompt. After an interrupted import it finishes the exact journaled commit. After a busy lock it can retry once the other operation finishes. Never remove a lock merely because it exists.
3. If I committed on the assigned branch or fast-forwarded it, ABEL checks ancestry. When the private tip still equals the last published commit and private staging and extra refs are clear, removal can proceed through normal checks. To reopen, confirm the private update in `git-sync`. It builds a new private index and history at the owner tip, switches the active generation and retains the old one. Owner staging and files stay untouched.
4. A new launch builds private state separately and publishes it only after writing the record. A failed build can be retried. For a legacy incomplete directory, `git-sync` can archive a verified unused skeleton after confirmation. A directory with possible refs, staging or objects needs manual inspection and its matching backup.
5. The linked Git entry carries a trusted `abel-private` association. A changed `commondir` stamp or a lost association stops reuse. With a single matching candidate, `git-sync` can offer reconnection after checking the recorded path, assigned branch and history. Only confirm when you know this is the same checkout. Run it again to review publication. Missing or ambiguous state requires restoring a consistent backup. A recreated directory name alone proves nothing. Losing all records of a prior checkout cannot be detected reliably.
6. If both histories advanced, the private branch was rewritten after publication, or extra branches or tags exist, keep all private storage. Use isolated recovery to preserve those refs and staged content. Reapply reviewed changes as new descendants of the published history. Do not run host Git against the private directory, force a reset, or prune before accounting for all work. A private tag is never imported automatically.

## Compatibility and limits

- The protected runner requires x86-64 Linux, working Bubblewrap user namespaces and seccomp, and Git 2.45 or newer. The version floor is conservative. I tested 2.56.1. Offline commands deny socket creation and io_uring at the syscall boundary. Failure to establish the sandbox stops Git. Plans remain editable.
- Use ordinary SHA-1 repositories with file refs. Standard single-branch fetch mappings work. Shallow and standard sparse checkouts support inspection. Use a full checkout before starting private branch work. Reftables, alternates, redirected metadata, repository filters, separate push URLs, arbitrary tracking mappings and other per-worktree settings remain unsupported for writes. Avoid checkouts requiring LFS or other transformations.
- Push supports independent absolute local bare remotes, `https://`, `ssh://` and the `user@host:path` SSH form. A bare `alias:path` is unsupported. Authentication must work without prompts or Git credential helpers. HTTPS gets no SSH credentials from transport setup. A failed tracking update after a successful push is reported separately.
- SSH uses strict host-key checking, the user's SSH configuration and the agent socket if supplied. ABEL snapshots the regular system SSH client config and the files in `/etc/ssh/ssh_config.d` read-only with a mapped owner. The one supported snippet link is `20-systemd-ssh-proxy.conf` pointing directly to the same filename under `/usr/lib/systemd/ssh_config.d`. A canonical absolute or relative link works. Other includes and proxy tools may be unavailable.
- The resolver may be a regular `/etc/resolv.conf` or a direct link to a regular file under `/etc` or `/run`. A path through `/var/run` works when that directory is a trusted link to `/run`. Only the selected runtime file is supplied read-only. The host runtime directory stays private.
- System files and directories must deny group and other writes. Root or the current account must own them and their links, with one exception for systemd-resolved. When the target is `/run/systemd/resolve/stub-resolv.conf` or `/run/systemd/resolve/resolv.conf`, the system account `systemd-resolve` may own the selected file, its immediate directory or both. ABEL checks the account through the operating system. If lookup fails, only root or the current account qualifies. The exception never covers links, higher directories, neighboring files or SSH configuration. Additional link chains remain unsupported.
- After an interruption preserve the linked worktree, owner metadata and matching `$XDG_STATE_HOME/abel/agent-git` folder together. Keep the private directory, record, journal, incoming packs and any linked index candidate. Wait for other Git jobs to finish. Retry with `abel git-sync`. Recovery uses the journal's exact tip, accepts only the expected branch and index states, and completes missing steps. Do not remove locks to force it. Git may leave its own locks if killed mid-command. Inspect those separately. Recovery assumes normal Git lock discipline and a filesystem supporting hard links, atomic rename and fsync.
- Journal recovery accepts stat-cache refreshes and device changes across attempts. It compares every pathname, mode, object and supported entry flag and pins exact files while locked. Standard v2/v3 SHA-1 indexes up to 128 MiB are supported. Conflicts, intent-to-add, skip-worktree, assume-unchanged, split indexes, unknown extensions and damaged checksums stop publication. Legacy journals require byte-equivalent indexes. Keep all copies if Git cannot establish equivalence.
- If the branch diverged, staging changed, or verification failed, stop. Preserve staged changes and private-only commits. Save edited files separately. Compare the owner branch from the trusted main checkout with the recorded IDs. Use Files to review private content. For unresolved mismatches, restore the matching state from a trusted backup or recover reviewed changes into a fresh checkout from a verified commit. Keep the original until all work, including staged-only content, is accounted for. Never copy private metadata into the project or run host Git against it. ABEL has no forced recovery or automatic rollback. Private metadata, verification packs and interrupted temporary files can take disk space.
- Regression tests use temporary repositories, shell stand-ins, synthetic scanner rules and local bare receivers. They do not establish compatibility with a particular live scanner, private pattern list, real agent session, remote authentication or abrupt power loss.
- Treat project files as untrusted, including attributes, submodules, build scripts and files called by trusted hooks. Agents can bypass their own checks. Keep the final scan on owner push. A sandbox cannot make a compromised global hook safe. Keep trusted helpers, ABEL state, credentials and service code outside writable projects. Do not expose aliases or hard links to private files. Host shells, commands explicitly approved in full mode, older jobs and programs started outside the protected launch are outside this boundary.
