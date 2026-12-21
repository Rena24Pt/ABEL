# Workflow 2.0 step 0 — desk storage

I limited this step to [Storage](../workflow/00-design.md#storage) and the existing
ways to create and edit plans. The starting revision is `62461b2`, with Git isolation
in place. No new commands, messages, settings, dependencies or background work.

## Implementation plan

1. Make the current unversioned conversion the first entry in an ordered list.
   Reserve the SQLite writer before reading the version. For each existing schema,
   verify and publish a private backup of the committed state before changing it.
   Commit each step with its number, recheck under the lock, and refuse unknown
   versions. Build a fresh desk in one transaction without intermediate backups.
2. Append the approved version 2 additions. Fill every existing plan with a random
   UUID. Use one creation path for Main, new plans, duplicates and the replacement
   Main. Keep existing ids, counters, order, progress, links and terminal bindings.
   Keep the extra fields internal and preserve them when editing existing rows.
3. Use synthetic SQLite files to compare all old columns and relationships before
   and after each upgrade. Check the schema against the design, stable identities,
   repeated and concurrent access, newer versions, failed backup and migration,
   retry and recovery from a copy. Exercise ordinary plan and agent bookkeeping
   without starting agents or touching a real repository.
4. Update the recovery guide and decision log. Run focused tests and the full
   isolated core suite including Git isolation. Record results, limits and rollout
   requirements. Leave installation and service changes to a separate operation.

## Verification report

I checked the Python core against synthetic data on Python 3.14.10 and SQLite
3.55.0. The suite used a temporary home, private runtime and state directories,
test sockets and stand-in agents. The command sandbox blocked the private tmux
socket, so the full runs used those isolated directories outside that sandbox.

- The final `uv run --offline --locked pytest -q -rs` in `core` passed 3,240
  tests with 9 skips and no failures. All 292 tests across Git isolation,
  publication, remediation, Git tools and worktrees passed. Three network
  helper tests needed slirp4netns, five live model or cloud tests were off,
  and one sealing test needed a reachable TPM or host key.
- All 95 tests in `test_desk_migrations.py`, `test_named_plans.py` and
  `test_objectives.py` passed. The schema check applies the design SQL to a
  version 1 database in memory and compares it with both installation paths.
  The tests cover the original columns, ordering, links, claims, progress, Git
  inventory, UUID lifetime, backup failures, concurrency, retry and refusal of
  newer versions. A test-only third step exercises extension of the list.
- In a separate compatibility check I used the code from `62461b2` to create
  a version 1 desk with an active claim. The upgraded desk returned the same
  plan and agent. The previous code refused version 2 and reopened a copy of
  the backup with the original plan intact.
- I also stopped a test process abruptly after writing version 2 inside the
  transaction, before commit. Both SQLite rollback journal and write-ahead
  log modes recovered version 1, passed the integrity check and upgraded on
  retry. This simulates a process crash. Physical storage failure remains
  untested.

For rollout, follow [desk upgrade and recovery](../app-mode-design.md#desk-database-upgrade-and-recovery).
I left the installed services, real data, real agents, UI and IPC untouched.
The scope of verification was the core. There was no manual desktop trial.
