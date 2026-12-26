# Workflow 2.0: design

**2026-12-22 · baseline `d881c11` · orchestration architecture and preferred delivery sequence approved.** The [Git prerequisite](git-security.md) and [step 0](../plans/2026-12-21-workflow-storage.md) are implemented. The desk is at version 2 and IPC at 28. I chose the [O7 interface](step-1/README.md#approved-decisions-and-follow-up) and **Order and Next before Portable Plan Files**. That supersedes the original file-first order.

**History.** O1 recorded the design at `7b9d7a9`. O2 and the subsequent Git isolation, recovery and display work landed in `62461b2`, storage and migration fixes in `45e23ac`, O7 design in `edbbbcf` and CI PR #1 in `d881c11`. **O1–O7 are complete.** I explicitly marked O7 done after merging. Its [review record](step-1/review.md) describes the earlier state. Preserve those records and progress. Examples with numbered objectives below belong to sample plans.

**Next objectives.** O8 implements Step 1 ordering, readiness and suggestions. O9 independently reviews Step 1. O10 validates and deploys Step 1. O8 has not started. The independent [O11 Git approval change](git-security.md#repository-approval-v1) landed before Phase A.

I approved the [architectural direction](01-orchestration.md) and [phased roadmap](../plans/2026-12-22-orchestration.md) after independent review. By 2026-12-25 I had accepted synthetic [A](phase-a.md) and [B](phase-b.md). I subsequently accepted [C through R2](phase-c.md) for offline fixtures only. [D](phase-d.md) awaits independent review. Security policy and live-provider decisions remain open.

The December 20 decisions and experiments below record the starting point at desk version 1. “Today” in those sections refers to that baseline. For current Git behaviour use the [Git guide](git-security.md). The remaining file, model, review and merge sections describe intended work. Manual handoff is still the default.

## What I decided (2026-12-20)

| Question | Decision | Left aside, and why |
|---|---|---|
| How far ABEL goes after an objective is done | She **suggests** what is ready, with a button that opens the filled-in card. Every agent starts at my yes | Opening the card by itself (it may be the wrong one while agents work side by side); starting agents alone (text leaves the machine and money is spent without a yes: principles 3 and 7) |
| Where reviewed work is merged | Into **the branch that is out in the project's folder**, as a merge commit | A branch for each plan (a second merge, later conflicts); any branch (dependencies become hard to judge) |
| What an import may do to a plan | **A new plan, or a whole update** of the open one after a comparison. What is in progress or done is never touched | New plans only (an edited file could not come back); change by change (half an import breaks dependencies) |
| What happens after a merge | **One clean-up step** offers the worktree and the merged branch together, and keeps a way back | Worktree only (merged branches pile up); by itself (ignored files would go unseen) |
| What an export holds | **The work.** Progress only when I tick it | Always with progress (notes would travel with every shared plan) |
| How models are found | **The agent's own list command, at my click**, in the agents' sandbox. `agents.toml` adds to a list or replaces it | Only `agents.toml` (goes stale); at every start (starts programs nobody asked for) |
| Who resolves a conflict | **The agent, in its own worktree**, from a text I read and send. A shell there is offered too | An editor in ABEL (a large part of its own); only by hand |
| Programs named in a repository's own git config | **Never run. Refused and shown** | Asking each time (one careless yes runs an agent's program as me); a list of trusted ones |
| Hooks that lie in a repository | **Only the hooks of my global git config run**, also for ABEL's push and commit | Warning when one changed; naming them on the card, as today |
| What one review and one merge cover | **The whole branch**, with every objective whose work is in it | One objective for each branch (a running agent could take no second one); up to a chosen commit (much more to keep track of) |
| When the holes in today's code are closed | **First, on their own**, before anything of Workflow 2.0 | Together with step 0 (open for longer) |

## What stays true

- The core decides, the avatar shows. In Manual mode no model gets access to plan actions, branch review, merge or recovery.
- In Manual mode only I mark an objective done. An agent’s claim to have finished never establishes success.
- Nothing is forced: no `--force`, no history rewritten that has been pushed, no folder removed with work in it.
- Every yes names what was shown. If that has changed, the answer is "look again", never a best guess.
- Files, branches and worktrees belong to git, plans to `desk.db`. Neither is ever repaired silently to fit the other.

**Original Manual scope.** GitHub publication, executing project tests, model review, multiple machines and more than three agents were excluded. Keep the existing confirmed `git_push` path. The [proposed modes](01-orchestration.md#consent-and-threat-model) would add isolated checks and scoped assistance only after separate decisions. The suggestion-only rule, my control of starts, objective completion and integration still apply. No proposal gives a model control of a plan or security policy.

**Proposed exceptions, awaiting my decision.** Step-confirmed Supervised keeps the existing questions. Run-scoped Supervised would let Python advance one authorised Run under a [bounded grant](01-orchestration.md#consent-and-threat-model), including independently checked disclosures. Neither policy changes Next. A [later scheduling extension](01-orchestration.md#objective-completion-policies) would separately require my explicit authority to start eligible leaves or complete them against current evidence. Manual remains the default. Verified, Independently reviewed, Owner accepted, Integrated, Deployed or combined machine and human requirements confer no permission to perform the underlying actions. Models never complete objectives.

## What exists, and what is reused

| Part | At the CI merge | In Workflow 2.0 |
|---|---|---|
| Named plans, objectives (`objectives.py`) | Up to 40 objectives on two levels; `check` refuses circles; a `revision` for content, a `stamp` for everything; one transaction for each change | Kept. `check` judges imports and restored revisions too, with rules beside it for work under way |
| Order | A `place` column, set when an objective is made. Nothing can change it | Gets one operation, and a meaning |
| Dependencies | `needs`, `waits_for`, links with foreign keys checked at commit | Kept. "Ready" is worked out from them |
| Hand-off (`handoff.py`) | The card, every check again at the yes, an atomic claim, `tie` and `release` | Kept. The card gains model and effort |
| Agents (`agents.py`, `agents.toml`) | Program, first prompt, resume, kinds. No model, no effort | Five more settings, all optional |
| Sandbox (`guest.py`) | Bubblewrap, slirp4netns and a home per kind. [Private Git metadata](git-security.md) supersedes shared writable metadata. | A narrower launch for model list commands |
| Worktrees (`worktrees.py`) | Make, find, compare, list commits, diff, remove without force. No merge | Kept. Reviewing and merging go into a module of their own |
| Files (`files.rs`) | Files, commits and diffs of an agent | Its drawing is reused in the review |
| Course files (`course_files.py`) | Strict JSON out and in, Markdown out, a difference, a proposal that is accepted or not | The model for plan files; its file helpers are shared, not copied |
| Secrets (`outgoing.py`), denied names (`permissions.py`) | `find_secrets` names the rule, never the text | Used on export, import and review |
| Desk line (`desk_line.py`) | Strict messages, a scope on every plan request, answers with the whole plan | Kept. New messages follow the same rules |
| `desk.db` (`desk_store.py`) | [Version 2](#storage), verified backups and refusal of newer files | Proposed additive Run migration only after review |
| Window (`plan_view.rs`, `plan_head.rs`, `plan_panel.rs`, `handoff_card.rs`) | Map, List, the chosen objective's panel, cards over the window | O7 keeps the Plan tab and adds Queue, Flow and Explore |

### Found on the way: the shared `.git` is a way out of the sandbox

**Historical experiments before Git isolation.** “Today” in this table means the pre-isolation code. An agent could write `.git/config`, `.git/info/attributes` and `.git/hooks` and name programs that Git would run later as me outside the sandbox.

| Tried, with a planted program | Result |
|---|---|
| **Today:** `git worktree remove`, hardened as `Worktrees.remove` does it | **The filter ran** |
| **Today:** `git log` as `Worktrees._log` calls it, with `log.showSignature` and `gpg.program` planted and a signed commit | **The program ran.** Not with `--no-show-signature` |
| **Today:** a push with a hook in `.git/hooks` | **The hook ran.** `git_push` and `git_commit` leave hooks on by design and name them on the card |
| **Today:** `Worktrees.make` | Runs the repository's filters on purpose, because files would be wrong without them. Decided before agents could write to that config |
| `git merge-tree --write-tree`, which changes no file, also with `--attr-source=<empty tree>` | **The merge driver ran** |
| `git merge --ff-only` | **The filter and a `post-merge` hook ran** |
| A loose object replaced by another one under the same name | git showed the false content without a word |
| Objects taken into a git folder of ABEL's own, and all work done there | Nothing of the repository's ran; a filter of my global config did, as it should; the replaced object was refused |

## Before anything else: who may write git's metadata

This is an objective of its own, before Workflow 2.0 and apart from it. It starts with an investigation, because the table above shows symptoms. The cause is one: **agents write a folder that git, running as me, reads as instructions.**

Switching off known settings is not an answer to that. Git has hundreds of settings, each version brings more, and no list can be shown to be complete. Such a list stays as a second line of defence and proves nothing.

| Way | Do agents still commit? | What stays open |
|---|---|---|
| Switch off known settings in every git call of ABEL's | Yes | Whatever the list misses; a setting changed between the look and the use; my own git by hand |
| `config`, `hooks` and `info` read-only on top of the writable `.git` | Yes (tried) | **Not enough (tried).** The agent pointed the `.git` file of its worktree at metadata of its own, and in a second try the `commondir` of its entry in `.git/worktrees`. Both times its program ran as me. My branches can be moved and deleted too |
| **A git folder of the agent's own**, mounted where the repository's is; of the repository only the objects can be read | Yes (tried): commits, `git gc` and `pack-refs` work, and the repository's `.git` stays byte for byte the same | ABEL has to bring the commits over. Files of the project itself, see below |
| A separate clone for each agent | Yes | The same as above, and worktrees, branches and the clean-up all change |

**Recommended: the third**, with these rules:

1. No sandbox gets the repository's `.git` writable. An agent's own git folder holds its branch, its index and its config.
2. ABEL never opens an agent's side with git on the host. What she wants to know of it (status, log, differences, the commit of its branch) is asked by git **in a box**: everything read-only, no network, no home, a time limit. The answer is data and is checked for its form. A program planted there runs in that box at most (tried).
3. Commits come over as objects only. They are packed in the box, every name is worked out again in [ABEL's own git folder](#abels-own-git-folder) (`index-pack --strict`), and only then they go to the repository. There one name moves: the branch ABEL made for this agent, with its old value compared.
4. **What cannot be established is refused.** No box, an answer of another form, time over, a git that is too old, a repository not yet looked at (below): then there is no review, no merge, no clean-up and no removal, and the reason is said. Plans can still be read and edited.

**Implemented since this design.** An agent in the project's own folder gets read-only Git metadata. It can change files and I commit. Managed worktrees use private Git metadata and a checked local publication path.

**What an agent can change all the same: files that git runs.** Hooks in the project itself (`core.hooksPath` pointing into the work tree, as some tools set it), `.gitattributes` that switch on a filter, files that a config includes, submodules, a nested repository. These are content and travel with a commit. With the config read-only, a hook in `.githooks` still ran
at my commit by hand (tried). So the review names them, first those that my repository's config points at. Only my global hooks run in ABEL's own git.

### Changes at the same time, and my own git by hand

| Case | Answer |
|---|---|
| An agent changes metadata while ABEL works | It has only its own. What ABEL took in is pinned |
| An agent commits during a review or a merge | `old_review`. Nothing of the new commit is in what was shown |
| **I** commit, switch, pull or rebase in a terminal during a merge | Git's own locks decide: ABEL holds the branch and `HEAD` while files change, and my command fails with git's message (tried). Before that moment the compared old value refuses |
| I change `.git/config` by hand at the same time | ABEL's own folder does not read it. Where a command must run in the repository it names no program, and hooks are off |
| **I use git by hand in the project's folder** | Safe from an agent's metadata once rule 1 holds. Not from files I merged without looking |
| **I use git by hand in an agent's worktree**, also through a prompt that shows the branch | Not safe: the agent can replace the `.git` file there or put a repository into a subfolder. So "Open a shell there" opens a protected one, and ABEL says this where she shows the folder's path |
| A repository that agents could write before this | May be prepared already. Once for each repository ABEL shows its settings that are not git's defaults, its hooks and `info/attributes`, and waits for my yes. She repairs nothing by herself |

**To find out in that objective:** every git call in the core, with the folder it runs in; the repository's index of a worktree after commits came over, so that `git status` there tells the truth; repositories that keep names as a reftable, and alternates of alternates; what becomes of agents that run during the upgrade; the time one question in a box takes; the oldest git that will do.

**It may say afterwards:** "no agent can write metadata that git reads as me, in these places, shown by these tests". It may not say that everything git can run is known.

## The portable plan file (version 1)

An export writes two files, by the rules of the [course plan file](../course-plan-format.md): `NAME-plan.json`, the exact structure, and `NAME-plan.md`, to read. ABEL never reads the Markdown back.

```json
{
  "$schema": "https://raw.githubusercontent.com/Rena24Pt/ABEL/master/core/src/abel_core/schemas/abel-plan-1.schema.json",
  "format": "abel-plan",
  "version": 1,
  "comment": "Leave uid, revision, mark and existing ids as they are. Give a new objective a word as its id. Return the whole file.",
  "plan": {
    "uid": "6f0f3c52-6c1e-4d0c-9a55-2f1d3b1f7a10",
    "revision": 6,
    "mark": "5d41402abc4b2a76b9719d911017c592",
    "name": "Capture",
    "goal": "See who talked to whom in a capture file.",
    "instructions": "Only Python and its standard library."
  },
  "objectives": [
    {
      "id": "O1",
      "title": "Read capture files",
      "goal": "Read pcap and pcapng into one list of packets.",
      "done_when": ["Both sample files give the same packets.", "A damaged file gives an error, not a crash."],
      "needs": [],
      "part_of": "",
      "kind": "build",
      "agent": {"key": "codex", "model": "gpt-6.2-sol", "effort": "high"}
    },
    {
      "id": "O2",
      "title": "Find names in DNS and TLS",
      "goal": "Give each address the names it was asked for by.",
      "done_when": ["The sample capture shows the three known names."],
      "needs": ["O1"],
      "part_of": "",
      "kind": "build",
      "agent": {"key": "", "model": "", "effort": ""}
    }
  ]
}
```

With "Progress too" ticked, each objective without parts also has `"progress": {"status": "blocked", "note": "The sample file is missing."}`.

| Field | Rule |
|---|---|
| `$schema`, `comment` | optional and ignored; the address is never opened. ABEL writes the three rules for whoever edits the file into `comment` |
| `format`, `version` | exactly `"abel-plan"` and a version this ABEL knows |
| `plan.uid`, `revision`, `mark` | which plan, which revision, and ABEL's mark of the content at that revision (the first 32 hex digits of a SHA-256 over the content in a fixed form, without name and progress). All three or none. They name no project, folder or person. A plan written from nothing has none |
| `plan.name` | one line, at most 60 characters. Used for a new plan; an update never renames |
| `plan.goal`, `plan.instructions` | at most 1,000 and 4,000 characters (`goal` and `wants` in the code) |
| `objectives` | 1 to 40. **Their order in the file is the plan's order** |
| `id` | `O` and a number is ABEL's. A new objective gets a **word**: a letter, then letters, digits, `-` or `_`, at most 40 characters, such as `new-parser` |
| `title`, `goal`, `done_when`, `kind` | the limits of `objectives.py`: 80 and 1,000 characters; 1 to 6 checks of 200; build, fix, review, research or write |
| `needs`, `part_of` | ids in this file. Two levels, no circles: `check` decides |
| `agent` | `key` as in `agents.toml`, `model`, `effort`; each "" for "not said" |
| `progress` | optional; `status` and `note` only |

All other fields are required, also when they are empty. So a field that got lost on the way is an error, not an empty one.

**Never in a file, whatever is ticked:** the project's name and folder, terminals, branches, commits, conversation ids, claims, times, presets, and what `agents.toml` holds.

### The schema

The proposed **JSON Schema, Draft 2020-12**, has one file per format version. Step 2, Portable Plan Files, would publish `core/src/abel_core/schemas/abel-plan-1.schema.json`. Until then the [schema below](#the-schema-of-version-1) is the draft. The example URL is illustrative. The format version is independent of build order, IPC and desk storage.

The core does not read it to judge a file. It has strict Pydantic models, as for courses, so it needs no new library when it runs. **Tests hold the two together:**

- The schema is valid by its own draft. Every sample gets the same answer from schema and models, and the one written next to it.
- From the schema itself the tests make files that are just right and just wrong: each required field missing, each with a stranger beside it, each length at and over its limit, each type and each choice wrong. A rule added on one side alone fails.
- The limits are those of `objectives.py`. What an export writes always passes. The example above is read from this document and tried.
- A published schema never changes: its checksum stands in the tests.
- Patterns use only what Python and JavaScript read alike. Each ends in `(?![\s\S])`, because `$` lets a line break pass in Python.

This needs `jsonschema` as a library **for the tests only**. A new dependency waits for my yes.

**What a schema cannot say,** and the core checks itself:

| Rule | Why not in the schema |
|---|---|
| No key twice, no `NaN`, at most 1 MB, UTF-8 | Gone or decided before a schema sees the file |
| `1.0` is no version and no revision | For JSON Schema it is a whole number |
| Ids are unique; `needs` and `part_of` name objectives of the file; two levels; nothing needs its whole or its part; no circle | They compare objectives with each other |
| `progress` only on objectives without parts | The same |
| No invisible characters, no turned reading direction, no half characters | Regular expressions differ between languages here |
| Nothing looks like a secret | A judgement of ABEL's |
| The agent, the model and the effort exist | Depends on this computer and the day |
| Which plan it is, whether it is stale, what is protected | Depends on the plan here |

**Samples** lie in `core/tests/plan_files/1/`, each bad one with its reason and who finds it:

| File | Answer |
|---|---|
| as exported; with progress; from nothing, with words as ids and no `uid`; 40 objectives, texts at their limits, in several scripts | valid |
| `needs` missing; a field `priority`; `"version": 2`; `"version": "1"`; `uid` without `mark`; id `O01` or `O1b`; id with a line break behind it; empty title; title of 81; no checks; the same need twice; model `--yolo`; 41 objectives | the schema and the core refuse |
| a key twice; `"version": 1.0`; the same id twice; a need that is not there; a circle; a part of a part; an invisible character; something like a secret | the schema lets it pass, the core refuses |

**Versions.** Whatever changes the files that are accepted, in either direction, is a new version with a schema of its own; also an added field, because unknown fields are refused. ABEL reads every version up to its own, lifting an older file step by step in memory, and writes only the
newest. A newer one is refused with "This file was made by a newer ABEL". Schemas and samples of all versions stay for good.

### Out, edited by an assistant, and back

The format is meant for this: give the file to an assistant elsewhere, let it change the plan, bring it back. What goes wrong there by experience is planned for:

| What an assistant does | What happens |
|---|---|
| Wraps the file in Markdown or adds words around it | Refused, with "There is text around the JSON" |
| Loses a field or invents one | Refused, with its place |
| Returns only some of the objectives | The comparison asks whether the missing ones stay or go. Neither is chosen beforehand |
| Raises `revision`, or changes `mark` | The two no longer belong to one revision here, so ABEL cannot tell what is stale: every difference asks |
| Changes or loses `uid` | Then it is another plan, and only a new one is offered |
| Gives a new objective the number `O9` | Taken under that number if the plan has never used it. If `O9` was given to something else here since, ABEL asks. A number far beyond the others is refused: "Give a new objective a word as its id" |
| Writes long after I went on working here | [Both changes are compared](#when-the-plan-went-on-in-the-meantime) |

All errors of form are listed at once, up to twenty, each with its path (`/objectives/3/title`), and can be copied, so that the assistant can put them right in one go.

### The Markdown

Goal, instructions, then each objective with its id, checks, needs, kind and agent, parts under their whole, and the progress when ticked. Text is escaped, so that it can bring in no heading, link, image or
HTML of its own.

### Exporting

The plan's menu (**⋯**) has "Export…". The preview shows the finished Markdown and the ticks "Progress too" and "With the schema" (both off), then asks for a folder. The core builds and writes the files.

- **Text that looks like a secret stops it.** The message names the objective, the field and the kind of secret, never the text.
- **Warnings, not refusals:** my home folder or user name in the text, and a chosen folder inside a git repository, where the file could be committed and published.
- Files are written as `course_files._new_file` does: mode 600, only where nothing of that name exists, never through a link. The JSON comes first. If the Markdown then fails, the message says that the JSON is there.

### Importing

A file is **data from a stranger**, whoever made it. Its text can end up in a brief, and a brief is an instruction to an agent with a network. So it can become a proposal and nothing more, and everything in it is shown.

In this order; a step that fails ends it, with the places in the file:

1. The path passes the folder rules (`policy.check_read`). It is an ordinary file, opened without following a link, at most 1 MB. It is read once.
2. It is UTF-8 and JSON, with no key twice in one object and no `NaN` or `Infinity`. Python's parser accepts both, so they are refused explicitly.
3. The format and version are known. The strict models fit, which say what [the schema](#the-schema) says, and no field is left over.
4. Text is plain. `isprintable` refuses control characters and those that turn the reading direction, but lets some invisible ones pass (variation selectors, U+034F, U+115F, U+1160, U+3164, U+FFA0, U+2800: tried). In a file these are refused by a list of their own, since they can carry words nobody sees.
5. `check` passes, with numbers standing in for words, since it knows only `O` and a number: links, levels, circles, limits. It knows nothing of work under way; that is the update's own rule, below.
6. No text looks like a secret.
7. The names of agent, model and effort fit their patterns, so that none can ever be an option. One that is not known here is kept as it is, marked "from a file, not checked", and never exchanged for another. Handing over then waits until I choose an agent there is.

Nothing of this is stored. The core keeps the checked proposal in memory, so a file that changes on the disk afterwards changes nothing. One proposal at a time; a restart forgets it. There is no signature
or checksum: it would say that a file is unchanged, not that its author means well.

**New plan or update?** ABEL goes by `uid`, never by ids that happen to be the same:

| The file | What is offered |
|---|---|
| has no `uid`, or one ABEL does not know | **A new plan**, and nothing else. `O3` there has nothing to do with `O3` here |
| has the `uid` of the open plan | The update, with "a new plan" as the other choice |
| has the `uid` of another plan here | A new plan, and "This file belongs to Capture", with a button that opens that one |

**As a new plan.** It gets a `uid` of its own. Ids of the form `O3` are kept, so that text which mentions them stays right, and the counter goes on after the highest; numbers above 999 get the next free ones. Words get the next numbers in the order of the file. Links follow.

**As an update.** Objectives are matched by id, and by nothing else; a title that is alike never counts. A word stands for the objective that once came from a file under it: the plan remembers it (`file_id`), so `new-parser`, which became O8, is O8 again when the same file comes back edited. A file that names one objective
both ways is refused.

| In the file | In the plan | Result |
|---|---|---|
| same objective, same content | any | nothing |
| same objective, other content | not protected | **changed**, unless I changed the same here since ([next section](#when-the-plan-went-on-in-the-meantime)). Status and note stay |
| same objective, other content | protected | **kept as it is**, and the comparison says so |
| a word the plan does not know | | **added**, pending, with the next free number |
| `O` and a number the plan has never used | | **added** under that number, if it is among the next forty; refused beyond |
| `O` and a number that was used and dropped | | unchanged since the file was written: it stays dropped, and the comparison says so. Otherwise it asks, and comes back only under a new number |
| a part, new or moved, of a protected one without parts | | **the update is refused**: that objective would lose its status, its agent and its branch. `save` has this rule today, `check` does not |
| absent | not protected | **asks**, once for all of them: "Keep them" or "Remove them". One I changed here since asks on its own |
| absent | protected | **kept as it is** |

**Protected** is an objective that is in progress or done, that is just being handed over, whose merge is not settled, or that has such a part. Its words, links and place under its whole come from the plan, never from the file.

**The order** is worked out the same way every time. The objectives in the file stand as they do there, protected ones too, since a place is no content. Each one that is kept though the file lacks it comes directly after the one it followed here, or first if it followed none; several in their present order. Parts stay under their whole. What
moved is marked with the fewest moves that explain it.

The result goes through `check` again; if it does not hold together, the update is refused with the sentence that names the objective. Progress in a file is shown and never applied.

### When the plan went on in the meantime

`mark` and `revision` together find the revision the file was written from: the present one, or a stored one. With it every field has three versions: then, here, and in the file.

| Changed here since | Changed in the file | Result |
|---|---|---|
| no | yes | the file's |
| yes | no | **mine stays**, and the comparison says so |
| yes | yes, to the same | nothing |
| yes | yes, differently | **asks**: mine or the file's, both shown whole. Nothing is chosen beforehand |

A field is one of the plan's goal, its instructions, the order, and an objective's title, goal, checks, needs, whole, kind, and agent with model and effort together. The same holds for an objective that one side changed and the other removed, and for a number that both sides gave to something new: there the choices are mine, the file's, or both.

**Without a known revision** (older than the last 50, or a mark that fits none) ABEL cannot tell who changed what. Then every difference asks. "All of mine" and "All of the file's" answer the rest at once; both are my click, and the button to update works only when nothing is left open.

This keeps the whole update I chose. A choice exists only where two changes meet, and the result must hold together as one.

### Applying it

One transaction, or nothing:

1. Revision and stamp are still those of the comparison. A status that changed meanwhile is enough to make it again.
2. The plan as it is now is stored as a revision. **If that fails, nothing is changed.**
3. Only content is written: words, links, order, kind, agent, model, effort. Status, note, terminal, branch, claim and the handed revision are no part of the statement, and neither are merges.
4. These are read again for every objective that stays, and must be what they were.
5. `check`, the foreign keys, the new revision.

"Undo this import" in the line that follows restores the stored revision, by the rules of [Recovery](#recovery).

### The comparison

It stands in the Plan tab where the plan stands, with one line that counts and two buttons.

```
 Import into "Capture"             1 added · 1 changed · 1 absent · 1 kept as it is · 2 to decide
 (•) Update this plan     ( ) A new plan, named [Capture 2     ]
 Written from revision 5. Since then you changed 3 things here.
 ─────────────────────────────────────────────────────────────────────────────────────────
 [ To decide 2 | Changes | Everything | Map ]
 ? O4  Group packets into flows          done when: changed here and in the file
     Then        A flow has two ends.
     ( ) Mine    A flow has two ends and a time.
     ( ) File    Both directions make one flow.
 ? Not in the file: O5 Read old capture files             ( ) Keep it    ( ) Remove it
 ~ Instructions   these words go into every brief from now on
     Only Python [-and scapy-]{+and its standard library+}.
 + O7  Draw the timeline                 after O2 · build · Codex, high
 ~ O6  Write the guide
     Model       not said  →  gpt-6.2-sol      not checked
 = O3  Find names                        the file changes it, but it is in progress: kept as it is
 ─────────────────────────────────────────────────────────────────────────────────────────
                                                        [ Throw it away ]  [ Update the plan ]
```

- **Nothing is shortened.** A long text has its own scroll, and the button works only once the list of changes was shown and everything under "To decide" is answered.
- Old and new stand together: words taken out struck through, words added underlined, each with its sign, so that colour is never the only difference.
- **Map** draws the result with the lines of today: added stations with a plus, changed with a tilde, removed ones dashed. The core sends the result as an ordinary list of objectives, so `lines_view.rs` draws it.
- The yes carries the plan's scope and the proposal's id. If the plan changed meanwhile the comparison is made again.

**The same view** shows what restoring an older revision would change.

## Order, and what comes next

**Order is my preference, dependencies are the rule.** `place` is the order of the list, of the file and of suggestions. An objective may stand above one it needs; it then simply waits.

- One operation: move an objective before another one with the same parent, or to the end. Parts move with their whole and stay under it. To another parent is an edit, as today.
- With the mouse: drag in the List, by a handle that shows on the line. With the keyboard: Alt+Up and Alt+Down on the chosen one. "Move up" and "Move down" are in its menu.
- It is a change of content: the revision goes up by one, all places are written again in one transaction. "Changed since it was handed over" does not light up, since the brief is the same.

**Ready** is worked out, never stored: the plan is active, the objective has no parts, is pending, all it needs is done, and **no work it builds on is missing** (below). **Next** is the first ready one in the order.

**O7 supersedes the original header sketch.** Keep a compact Next link and an editable hand-over card. Only my own Mark done opens the completion line. Show alternatives and usable idle sessions even at capacity. No click on a suggestion schedules a later launch. Follow the [List, Queue, Flow and Explore rules](step-1/interactions.md) for warnings, cancellation and keyboard access. The missing-work checks below arrive with step 5.

**Stuck is said too.** An objective that needs a cancelled one can never become ready. Its panel then says "O2 was cancelled. Open it again, or take it out of what O5 needs", with both as buttons.

States and steps stay as they are ([app mode](../app-mode-design.md#objective-fields)). A merge is not a status. It stands beside it, from the last settled merge that lists the objective: merged, undone, or nothing. git alone cannot say this: a branch whose merge was
undone by a commit still counts as merged there. If my branch no longer holds a merge's commit, because I moved it by hand, the window says "no longer in master".

**Done, but its work is gone.** When O4 is done and its merge was undone, or is no longer in my branch, O4 keeps its status, but what needs it is **not ready** and is not suggested; nor is what needs that in turn. The panel says "Waits for O4: its merge was undone", with the ways out:

- **Bring O4's work back,** or **open O4 again,** and it is worked on once more.
- **Take O4 out of what O5 needs,** if it no longer does.
- **Begin from O4's branch,** on O5's card, if the branch is still there. The work is then in the new branch, though not in mine.
- **Go on without it,** on the card: a tick that names O4, for this one hand-over. The brief then says that O4's work is missing.

The core checks this at the yes (`undone_need`), not only the window. Work that is done and was never merged is another case, and stays as today: it can be handed over, and the card offers that branch to begin from.

## Which agent, which model, how hard it thinks

Three values belong together: the agent's key, a model, an effort. Each may be "not said".

**What counts, first to last:** what I pick on the card; what the objective says; the preset for its kind of work; nothing, and then the agent uses its own default and the card says "its own default, not known here". ABEL never guesses a model, and **never puts another one in its place**: what was asked for is passed on exactly, or nothing starts.

**How sure ABEL is** stands beside every choice, in words:

| State | When | At the yes |
|---|---|---|
| **found** | In the last list this agent's own program gave, the model and this effort for it, and the program has not changed since (its path, size and time) | Goes |
| **yours** | From `agents.toml`, or typed by me | Not checked. Asks once |
| **documented** | From the built-in list for an agent that gives none (Claude Code) | Not checked. Asks once |
| **from a file** | Came with an import and is on no list here | Not checked. Asks once, and says where it came from |
| **not possible** | The agent's own list has the model without that effort, or the choice has no way to be passed on | Refused (`bad_choice`), with the efforts there are. Nothing else is chosen for me |

"Asks once" is a tick on the card, with the exact names: "Not checked: gpt-6.2-sol, high. Start with it anyway". It is remembered for this agent, model and effort, until its program or its list changes. A preset does not count as that tick. When a list is found and lacks a model, that is said ("not on Codex's list of 20 December"), and still asks: a list can be behind.

**Presets** are mine and hold for all projects: a name, the three values, and the kinds of work it is the first choice for (a kind has at most one). Choosing one in an objective's form **copies** its values. So changing a preset
later changes no plan behind my back, and a file needs no presets. They are made on the card and in the form ("Keep as a preset…") and managed in Settings. At most 20.

```json
{"id": 2, "name": "Deep work", "agent": "codex", "model": "gpt-6.2-sol", "effort": "high", "kinds": ["build", "fix"]}
```

**What each command line offers**, from its documentation on 2026-12-20:

| | Claude Code | Codex | Antigravity |
|---|---|---|---|
| Model | `--model`, an alias or a full name | `-m` | `--model` |
| Effort | `--effort`: low, medium, high, xhigh, max | `-c model_reasoning_effort="high"`; levels depend on the model | `--effort`: low to max, depending on the model |
| A list of models | none | `model/list` of its app server: each with its efforts and default. Also `codex debug models` | `agy models`, in a form that is not documented |
| An effort the model lacks | runs at the highest one at or below it | not documented | it lists those the model has; for the option at the start not documented |
| A wrong model name | not refused at the start; the first request fails | not documented | not documented |
| Another model than asked for | see below | the service can send a request to another one | not documented |

Sources: [Claude Code options](https://code.claude.com/docs/en/cli-reference.md) [models](https://code.claude.com/docs/en/model-config.md) and [hooks](https://code.claude.com/docs/en/hooks.md); Codex [options](https://learn.chatgpt.com/docs/developer-commands?surface=cli),
[app server](https://learn.chatgpt.com/docs/app-server) and [settings](https://learn.chatgpt.com/docs/config-file/config-reference); Antigravity [options](https://antigravity.google/docs/cli/reference) and
[effort](https://antigravity.google/docs/cli/commands/effort.md).

### What the provider may still change

Found, ticked and passed on exactly does not mean that it is what runs. That is decided by the program and its maker, and ABEL cannot prevent it:

- **Claude Code.** An alias such as `opus` moves to a newer version with time; a full name does not. A model that an organisation's settings do not allow is replaced by the default at the start. With a chain of replacements set, an overloaded model gives way to the next, and requests to some models can be flagged and answered by another. It
  says so in its own window. A setting in the environment outranks `--effort`; ABEL's sandbox passes none on.
- **Codex.** Its app server has a message for this, `model/rerouted`. The program in the terminal shows none that is documented.
- **Antigravity.** Nothing about it is documented.

So ABEL keeps two things apart. **Asked for** is what she passed on. **Says it runs** is what the agent's hooks report: Claude Code can name the model at the start of a session and the effort with each tool use. If they differ, the terminal's row says "Asked for opus, high. It says it runs sonnet, high", and the objective's panel too. Nothing is stopped
or started for that; whether to go on is my decision. Where nothing is reported it says "Asked for gpt-6.2-sol, high. What runs is not reported". A hook's word comes out of the sandbox, so it is a hint and no proof. ABEL never writes "runs with" for something she only asked for.

For an alias the card says "moves with its maker". `agents.toml` can name full names instead.

### Finding models

"Look for models" on the card and in Settings starts the agent's list command, at a click and never else.

- It runs through `guest.py` with the same sandbox and home (that is where the sign-in is), but in an empty folder, with no project, no screen and no hooks. No prompt is sent and no model is asked. It may reach its maker's server.
- It has 20 seconds and 1 MB of output, then it is stopped.
- **The answer is untrusted:** an agent can write to that home. At most 100 models and 12 efforts each; a name must fit the pattern, a label is one plain line of at most 80 characters. What does not fit is left out and counted.
- Codex is asked with `model/list`, whose fields are documented. From Antigravity only the first word of each line that fits the pattern is taken. Claude Code has a built-in list: its documented aliases and five efforts.
- The last good answer is kept with its time. A failure says why and keeps the older list. A name can always be typed.

**In `agents.toml`** (all optional; a file of today stays valid):

```toml
[codex]
models = ["gpt-6.2-sol", "gpt-6.1-terra"]                  # instead of what was found
efforts = ["low", "medium", "high"]
model_option = ["-m", "{model}"]
effort_option = ["-c", "model_reasoning_effort={effort}"]
list = "codex"                                             # how to ask: "codex", "lines", or false
```

Options are argument lists with one placeholder, which is filled only with a name that fits the pattern. An agent of my own without `model_option` is offered no choice of model.

**On the card**, under the agent: Model and Effort as two lists, each choice with its state, and the preset's name when it is one. The efforts are those of the chosen model where they are known. The core works the state out again at the yes; if it has become worse, the card says so and asks again. A running agent keeps what it has, so for it both
are only shown. The terminal's row keeps what was asked for, for "Open again" and for the list. The log gets agent, model, effort and state.

## Review

**What is reviewed is a branch**, not an objective: the branch of a worktree ABEL made. A running agent may have done O4 and then O5 on it, or O5's branch may have begun from O4's. Work that was started without an objective is reviewed and merged in the same way.

"Review" is the next step of an objective whose agent is done, and a button in Files. It shows **what would land in my branch**, not what the agent did one step at a time (that is Files' work).

```
 Review  abel/p3-o4-flows  →  master
 4 commits · 5 files  +212 −18                                    merges cleanly
 Work in it
   O4  Group packets into flows          its agent has finished a turn
         Both directions make one flow.
         A flow without an end is shown as open.
         [ ] I have checked this: mark O4 done
   O5  Find names                        in progress: what is committed so far comes along
         The three known names are shown.
         [ ] I have checked this: mark O5 done
 Look at these first
   .github/workflows/tests.yml     runs on GitHub's machines after a push
   tools/run.sh                    a new program file
 ─────────────────────────────────────────────────────────────────────────────────────────
 core/flows.py            +140 −6       @@ -12,6 +12,9 @@ …
 tests/test_flows.py       +66 −0
 ─────────────────────────────────────────────────────────────────────────────────────────
 Message [Merge O4: Group packets into flows      ]
                                   [ Tell the agent ]  [ Not now ]  [ Merge into master ]
```

**Work in it** lists every objective of the project's plans whose branch is this one, or whose branch is wholly contained in it, and whose work is not merged, each with its checks in full. One that is done already is only named.

**No box is ever ticked for me,** whatever an agent reports. That it has finished a turn is shown as just that. Merging and marking done are two decisions: without a tick the branch is merged and the objective stays in progress, with "merged, not marked done" beside it and the same box in its panel. A tick counts for the checks and the commit that were on
the screen; if either changed, the yes is refused with `old_review`.

### ABEL's own git folder

Each project gets a bare git folder in ABEL's state folder (`git/PROJECT.git`), which no agent can reach. Its config is ABEL's. **Every commit, tree and difference of a review and a merge is made there.**

| Step | Runs against | Reads the repository's config |
|---|---|---|
| Take in the commits it does not have yet: `pack-objects --revs` with the repository as a plain store of objects, into `index-pack --strict`. An agent's commits are packed in the box, from its own git folder | own folder | no |
| `merge-tree`, `commit-tree`, `diff-tree`, secrets, attributes | own folder | no |
| Hand the new commit back: `pack-objects`, into `unpack-objects` writing to the repository's store | own folder | no |
| My files and index: `update-index --refresh`, `read-tree -m -u`, with the repository's index and work tree named | own folder | no |
| Names: `update-ref`, always with the old value | **the repository** | yes, but no setting of this command names a program, and hooks are off |

Taking in works out every object's name again, so what the review showed is what is merged, whatever happens to the repository's store afterwards. `git fetch` would be shorter, but in the repository it reads settings that name programs
(`core.alternateRefsCommand`, `gc.recentObjectsHook`; known from git's own description, not tried). The way in the table was tried on 2026-12-20, with a replaced object too.

**Everything is pinned.** The agent's commit and mine are read once and taken in, the merged tree is worked out from them, and every line of the review comes from these three. An agent that goes on committing changes nothing on the card; the yes is then refused with `old_review`.

Attributes such as `merge=union` count as **my** commit has them (`--attr-source=MINE`; without it they do not count at all: tried). The agent's version of `.gitattributes` does not decide how its own work is merged.

**What the review looks for,** and shows without judging the code:

| Found | Result |
|---|---|
| Conflicts | The files, and no merge button. See [below](#conflicts) |
| A filter or merge driver on a changed file that only the repository's config names | Refused (`programs`), with the setting's name. Filters of my global config work |
| Something that looks like a secret in an added line | File, line and kind, never the text. Merging asks once more |
| A file the denylist names | Named, never shown. Merging asks once more |
| Files that run or steer something: workflows, hooks, `.gitattributes`, `.gitmodules`, `AGENTS.md`, `CLAUDE.md`, `.claude`, `.codex`, new program files, links that lead out of the repository | "Look at these first" |
| A changed submodule | Refused at first: its folder would not follow |
| Work in the worktree that is not committed | Named. Merging asks once more, because it stays behind |
| An earlier merge of this branch that was undone | "Bring it back" comes first (`undone_before`). See [Undoing](#undoing-a-merge) |
| Nothing new | "There is nothing to merge". The objective can still be marked done |

**Manual review** runs no project code. Show “Tests were not run by ABEL” unless a separately authorised [verification profile](01-orchestration.md#verification-and-independent-review) produced current evidence. Show its scope, skips and limits. A project-folder change still has no separate branch to merge.

### Merging

At the yes, one merge at a time for each repository, and outside the desk's lock, so that a large repository does not stop the window. Before anything is written:

1. My branch, my commit, the agent's commit, the merged tree, the objectives' states and their checks are the ones on the card.
2. The project's folder has a branch out and no merge, rebase or other operation open, and nothing else holds its index.
3. No agent works in the project's own folder. Agents in worktrees go on.
4. No changed file uses a program that only the repository's config names.
5. **Nothing of mine is in the way.** Changed files I have not committed, and files git does not know or **ignores**, where the merge would write. Git itself refuses the first two and overwrites an ignored one without a word
   (tried), so ABEL looks for that itself: no path the merge adds may exist already. Other unsaved work stays as it is.
6. The folder uses neither a sparse checkout nor a split index. Those are refused at first, not half supported.

| Step | What | If it stops here |
|---|---|---|
| 1 | The merged commit is made in ABEL's folder and kept there by a name, `refs/kept/ID` | Nothing has happened |
| 2 | A row in `merges`: state `writing`, both commits, the result, and what is to be marked done | "Step back" only closes the row |
| 3 | The commit is handed back to the repository | Some unused objects there, which git clears by itself |
| 4 | `update-ref --stdin` in the repository: `start`, the move of the branch from MINE to the result, `prepare`. Git now holds the branch and `HEAD`, so that neither can change under the files | Git lets go by itself. If git was killed, its lock files stay, see below |
| 5 | Index and files are looked at once more, then go from MINE to the result | See below |
| 6 | `commit` to the waiting `update-ref`: the branch moves | Files are new, the branch is old: see below |
| 7 | The row says `settled`. Objectives I ticked are marked done | The merge stands, and the message says what did not follow |

**After a stop** the next look finds the row and offers "Finish" or "Step back". It never chooses by itself, and it trusts no file to be where the merge left it. For each path the merge changes it compares the file with both commits:

- It is what it was before, or what the merge makes of it: this side is ABEL's to move, either way.
- **It is neither: then it is mine,** changed since, gone, or cut off in the middle. Nothing at all is moved until I have chosen for it: "Keep this file as it is", or "Take the merge's version", and then the file is first put aside in ABEL's state folder, not deleted.

From this an index is made that says for each path which side it is on. With it git finishes or steps back without touching anything else (tried, both ways, and with a file edited in between). Each file is compared once more directly before it is replaced; what is left is the moment any `git switch` has too. Calling the same git command again without it is refused: "not uptodate" (tried). A lock left by a killed git is named with its age and removed only at my click, and
only while no git runs there.

**Original merge proposal, unresolved hook decision.** Show my global identity and editable merge message. The earlier plumbing design omitted commit hooks on the merge itself. Before enabling it, preserve required trusted checks on the actual result or refuse the merge. An agent’s hook result alone is insufficient. Keep the full owner push checks. Nothing is pushed by merging.

### Conflicts

My folder is never left half merged, because a conflict is known before anything is written there. The review lists the files and offers:

- **Tell the agent.** A prepared text, shown whole and editable, sent as any text to an agent: which files clash, and the one command it may run in its own worktree, `git merge COMMIT` with my commit's number, then resolve, test and commit. It says
  that this is the one merge I ask for, because an agent is otherwise told to merge nothing. If that agent has ended, another can be started in its worktree (`beside`).
- **Open a shell there,** to do it myself.

Then the review starts again from the new commit. The agent's merge is reviewed like the rest: what is shown is always the difference to my branch.

## Cleaning up, and the way back

### After a merge

"Clean up" is one card with **two choices, each for itself**:

| Choice | Shown before | Condition |
|---|---|---|
| **Remove its folder** | The folder; the ignored files in it by name and size (they cannot be brought back); the terminals that go off the list, and that their conversations cannot be opened again from there | Nothing in it that is not committed, nothing runs in it |
| **Delete its branch** | The branch and its commit, and that Recovery can bring it back | The branch points at the merged commit, the merge is in my branch, no other objective is in progress on it |

Folder alone: the branch stays, as "Remove its folder" does today. Branch alone: the folder stays and stands at the same commit without a branch; it is put there first (`update-ref --no-deref HEAD`, through the repository's entry for that worktree and not through the folder: tried), so that it never points at a name that is gone. The card says that a new agent there needs a new branch. Both: first the folder, then the branch; if the
folder cannot be removed, the branch stays too. An unmerged branch is never offered.

**Everything is looked at again directly before each of the two,** not only when the card opened: the branch's exact commit, what is not committed, the list of ignored files with size and time, the terminals. If anything is not as shown, nothing is done (`old_review`) and the card is made again. From the yes on, ABEL starts no terminal in that folder. The
folder goes with `git worktree remove` and never with force, and git refuses by itself if the agent changed the folder's `.git` file (tried); the branch with `update-ref -d` and the commit that was shown, which git refuses if the branch moved (tried). What another program writes into the folder in the moment between the look and the removal is not covered, and the card says "Close what else is open there".

### Undoing a merge

**An undo is a new commit** that takes the merge's changes out again: `merge-tree --merge-base=MERGE TIP BEFORE`. No history is rewritten, so it is right whether or not somebody has the merge already. It can conflict with later work; then nothing is done and the files are named.

**Stepping back instead,** so that the merge disappears from history, is a second choice, never the first, and is offered only when all of this holds: the merge is the last commit of the branch; no other branch, tag or worktree holds it; the repository has **no remote at all**; and I tick "I have not sent this anywhere".

With a remote ABEL does not offer it, also when no remote branch known here has the merge. Those names say what was seen at the last fetch, not what is there now, and a push to an address leaves no trace in them (tried). Asking the remote would say what its branches hold today, not who fetched yesterday. What cannot be known counts as published.

An undo takes out the whole merge, so it names all objectives in it, each with "Open again", ticked. Opening one again clears its agent and branch, as today. The merge's own row still knows the branch, so the work is found by Recovery, by the review of that branch, and by the card of the next
hand-off, which offers it as a place to begin.

**Bring it back.** After an undo git holds the old commits for merged. Merging the branch again brings nothing back, and with newer commits on it a false conflict (both tried). So the undo is undone first, by one more commit, and newer work then merges as usual (tried). This is
an operation like the other two: its own question, its own row, the same steps.

### Recovery

"Recovery…" in the plan's menu has two parts, newest first:

- **Merges of the project,** whatever plan they were for, also a deleted one: the branch, its objectives, the day; undo or bring back; and for a branch that is gone "Restore the branch". It returns under its own name, or the next free one, at the recorded commit. A worktree can be made for it. An undo, a stepping back and a bring-back use the steps of a merge, so a stop in the middle is found and settled in the same way.
- **Revisions of this plan:** what changed, the day, "Compare", "Restore".

**A plan's revisions.** Each change of content first stores the plan as it was: the last 50 for each plan, an empty one too. A stored revision is ABEL's own, not an export: it also holds each objective's status and note, and never a terminal or a branch. Restoring shows the same comparison, with rules of its own:

- an objective that is gone returns **under its own number**, since it is the same one. If it was done, blocked or cancelled then, it is so again; in progress becomes pending;
- one that is there keeps its present status, and one in progress or done now is not touched;
- one that was added since is removed unless it is in progress or done.

It makes a new revision, so it can be undone too. Clearing a plan can be undone this way. Deleting a plan takes its revisions with it, and says so; an export is the way to keep one.

**What the way back does not cover.** Ignored and uncommitted files of a removed worktree. The agent's commits themselves are safe from an agent: each merge keeps its result, and with it the branch's last commit, by a name in ABEL's own folder. A restore hands them back if the repository lost them.

## Storage

**Who owns what**

| Data | Where | Who writes |
|---|---|---|
| Plans, objectives, order, revisions, presets, merges, lists of models | `desk.db` | The core, at my click |
| Agents and their options | `agents.toml` | Me |
| Commits, branches, worktrees, what is merged | The repository | git. `desk.db` holds numbers of commits as notes, and git is asked again before they are used |
| Commits taken in, kept results | `git/PROJECT.git` in ABEL's state folder, mode 700 | The core. Without it merges cannot be brought back once the repository has cleared them, so it belongs in a backup beside `desk.db` |
| Manual file comparisons and open cards | The core's memory | The core. Gone after a restart. Proposed Run decisions and pending actions have separate [durability rules](01-orchestration.md#persistence-and-recovery). |
| What was exported | Where I put it | Me. ABEL does not remember the place |

**`desk.db`, version 2.** Only additions:

```sql
ALTER TABLE plans ADD COLUMN uid TEXT NOT NULL DEFAULT '';            -- filled with a UUID for each plan in the upgrade
ALTER TABLE objectives ADD COLUMN model TEXT NOT NULL DEFAULT '';
ALTER TABLE objectives ADD COLUMN effort TEXT NOT NULL DEFAULT '';
ALTER TABLE objectives ADD COLUMN chosen TEXT NOT NULL DEFAULT '';      -- who said model and effort: '' (me), 'file'
ALTER TABLE objectives ADD COLUMN file_id TEXT NOT NULL DEFAULT '';     -- the word it had in a file; one for each plan
ALTER TABLE terminals ADD COLUMN model TEXT NOT NULL DEFAULT '';
ALTER TABLE terminals ADD COLUMN effort TEXT NOT NULL DEFAULT '';
ALTER TABLE terminals ADD COLUMN says TEXT NOT NULL DEFAULT '';        -- what it says it runs, as JSON: model, effort, time
CREATE UNIQUE INDEX file_ids ON objectives(plan, file_id) WHERE file_id != '';
CREATE TABLE plan_revisions (plan INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
    mark TEXT NOT NULL, made TEXT NOT NULL, what TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(plan, revision));
CREATE TABLE presets (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE, agent TEXT NOT NULL,
    model TEXT NOT NULL, effort TEXT NOT NULL, kinds TEXT NOT NULL);
CREATE TABLE agent_models (agent TEXT PRIMARY KEY, found TEXT NOT NULL, program TEXT NOT NULL, data TEXT NOT NULL);   -- program: path, size, time
CREATE TABLE model_acks (agent TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL, program TEXT NOT NULL, given TEXT NOT NULL,
    PRIMARY KEY(agent, model, effort));
CREATE TABLE merges (id INTEGER PRIMARY KEY AUTOINCREMENT, project INTEGER NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL CHECK(kind IN ('merge','undo','again')), of INTEGER REFERENCES merges(id),       -- what it undoes or brings back
    state TEXT NOT NULL CHECK(state IN ('writing','settled','dropped')),
    target TEXT NOT NULL, before TEXT NOT NULL, result TEXT NOT NULL,                                   -- my branch, from, to
    branch TEXT NOT NULL, tip TEXT NOT NULL, since TEXT NOT NULL,
    folder_gone INTEGER NOT NULL DEFAULT 0, branch_gone INTEGER NOT NULL DEFAULT 0, recorded TEXT NOT NULL);
CREATE TABLE merge_objectives (merge INTEGER NOT NULL REFERENCES merges(id) ON DELETE CASCADE, plan INTEGER NOT NULL, key TEXT NOT NULL,
    becomes TEXT NOT NULL CHECK(becomes IN ('','done','pending')), PRIMARY KEY(merge, plan, key));      -- the ticks, for "Finish"
```

Each operation on my branch is a row of its own, so an undo that was interrupted is never taken for a merge that was. `merge_objectives.plan` is no foreign key on purpose: deleting a plan must not delete the way back for its branches. Forgetting a project deletes its rows, and the question says so
and names the git folder that stays on the disk.

**The upgrade.** `_do` gets a list of steps in place of "0, 1 or refused". Before each step on a file with content the verified backup of today is made, named `desk.db.before-v2-*.bak`. The step and the new number are one transaction. An older core already refuses
version 2 with "This desk needs a newer ABEL". Going back is the [procedure of today](../app-mode-design.md#desk-database-upgrade-and-recovery) with that backup.

**Compatibility.** Plans keep their ids, numbers, order and bindings. An objective without model and effort starts exactly as today. A new `agents.toml` with the new settings is refused by an older ABEL, which says which one it does not know. The protocol goes up with each step that changes a message;
core and avatar are updated together, as now.

## Messages

These proposed Manual messages await a future revision of the [current protocol](../ipc-protocol.md). The [Run proposal](01-orchestration.md#one-transition-and-one-external-action) separates durable decisions and pending effects from transient cards. Any later change must version the affected peers together.

On the desk's connection, strict, and only from my clicks. **Scope** is `project`, `plan_id`, `revision`, `stamp`, as today. A path crosses the socket, never a file's content: requests are limited to 72 KiB. What may take long is answered when it is ready, as
`compose_improve` is, so the line goes on.

| Message | Fields | Answer |
|---|---|---|
| `objective_move` | scope, `key`, `before` (a key with the same parent, or "" for the end) | `oplan` |
| `plan_export_card` | scope, `progress` | `plan_export_card`: the Markdown, warnings |
| `plan_export` | scope, `progress`, `schema` (a copy of it too), `folder` | `plan_exported`: the names |
| `plan_import_read` | scope, `path` | `plan_compare` |
| `plan_compare_revision` | scope, `of` (a revision) | `plan_compare` |
| `plan_compare_accept` | scope, `proposal`, `into` (`new`, `update`), `name`, `choices` (an answer for each item to decide) | `oplan`. With one unanswered: `undecided` |
| `plan_compare_drop` | scope, `proposal` | `oplan` |
| `agent_models` | `agent`, `look` (false: what is kept) | `agent_models` |
| `preset_save`, `preset_drop` | `preset` (`id` 0: a new one); `id`, `confirm` | `presets` |
| `handoff_start`, `agent_start` | as today, and `model`, `effort`, `unchecked` (my tick for exactly these); for a hand-off `without` (the undone ones I go on without) | as today, or `not_checked`, `undone_need` |
| `review_get` | `project`, `branch` | `review` |
| `review_diff` | `project`, `branch`, `seen`, `path` | `desk_diff`, for the pinned commits |
| `review_merge` | `project`, `branch`, `seen`, `message`, `done` (pairs of plan and key), `sure` | `merged`, then `desk` |
| `merge_settle` | `project`, `merge`, `seen`, `how` (`look`, `finish`, `back`), `files` (for each that is neither: `keep` or `take`) | `merged`, with the files that are neither |
| `merge_undo`, `merge_again` | `project`, `merge`, `seen`, `reopen` (pairs; only for an undo), `step_back` (false; true is my tick that it was sent nowhere), `sure` | `merged`. Without `sure`: `not_sure`, with the way it would go, the objectives and `seen` |
| `merge_clean` | `project`, `merge`, `seen`, `folder`, `delete_branch` (each true or false), `sure` | `desk`. Without `sure`: `not_sure`, with what goes and `seen` |
| `branch_restore` | `project`, `merge`, `worktree` | `desk` |
| `recovery_get` | `project`, `plan_id` (for its revisions) | `recovery` |

A review has no scope of one plan, since a branch can hold work of several. `seen` covers the objectives' states instead. `branch` must be one of a worktree ABEL made, or of a row in `merges`.

Step 1 adds ordered `ready` keys and per-objective `stuck` to `oplan`. Step 3 adds `model` and `effort`, with `preset` and per-agent `models` on the handoff card. Step 5 adds `merge` and `missing` with the corresponding handoff checks.

```json
{"type": "objective_move", "project": 1, "plan_id": 3, "revision": 6, "stamp": 11, "key": "O6", "before": "O4"}

{"type": "plan_import_read", "project": 1, "plan_id": 3, "revision": 6, "stamp": 11, "path": "/srv/lab/capture-plan.json"}
{"type": "plan_compare", "project": 1, "plan_id": 3, "revision": 6, "stamp": 11, "proposal": "b1946ac92492d234", "from": "file", "name": "Capture",
 "same_plan": true, "from_revision": 5, "counts": {"added": 1, "changed": 1, "absent": 1, "kept": 1, "open": 2},
 "notes": ["O6 names the model gpt-6.2-sol, which is not checked here."],
 "plan": [{"field": "instructions", "words": [["=", "Only Python "], ["-", "and scapy"], ["+", "and its standard library"], ["=", "."]]}],
 "changes": [{"what": "added", "key": "", "file_id": "new-timeline", "title": "Draw the timeline", "fields": [], "why": ""},
             {"what": "changed", "key": "O6", "file_id": "O6", "title": "Write the guide",
              "fields": [{"field": "agent", "words": [["+", "gpt-6.2-sol"]]}], "why": ""},
             {"what": "kept", "key": "O3", "file_id": "O3", "title": "Find names", "fields": [], "why": "It is in progress."}],
 "open": [{"id": "O4/done_when", "then": "A flow has two ends.", "mine": "A flow has two ends and a time.", "file": "Both directions make one flow.", "answers": ["mine", "file"]},
          {"id": "absent", "keys": ["O5"], "answers": ["keep", "remove"]}],
 "objectives": []}
{"type": "plan_compare_accept", "project": 1, "plan_id": 3, "revision": 6, "stamp": 11, "proposal": "b1946ac92492d234", "into": "update", "name": "",
 "choices": {"O4/done_when": "mine", "absent": "keep"}}

{"type": "agent_models", "agent": "codex", "look": true}
{"type": "agent_models", "agent": "codex", "found": "2026-12-20T10:00:00+00:00", "program_changed": false, "left_out": 0, "problem": "",
 "models": [{"name": "gpt-6.2-sol", "state": "found", "label": "GPT-6.2 Sol", "efforts": ["low", "medium", "high"], "effort": "medium", "default": true}]}

{"type": "review_get", "project": 1, "branch": "abel/p3-o4-flows"}
{"type": "review", "project": 1, "branch": "abel/p3-o4-flows", "target": "master", "terminal": "t7", "seen": "5f1d0c9a7be34426",
 "state": "clean", "conflicts": [], "refused": "", "unsaved": 0, "as": "Me <me@example.org>", "message": "Merge O4: Group packets into flows",
 "objectives": [{"plan_id": 3, "key": "O4", "title": "Group packets into flows", "status": "in-progress", "done_when": ["Both directions make one flow."], "agent": "waiting"},
                {"plan_id": 3, "key": "O5", "title": "Find names", "status": "in-progress", "done_when": ["The three known names are shown."], "agent": "working"}],
 "files": [{"path": "core/flows.py", "added": 140, "removed": 6, "new": false}], "count": 1,
 "commits": [{"commit": "9c1e", "subject": "Group packets", "files": [], "count": 1}],
 "first": [{"path": ".github/workflows/tests.yml", "why": "It runs on GitHub's machines after a push."}], "ask": []}
{"type": "review_merge", "project": 1, "branch": "abel/p3-o4-flows", "seen": "5f1d0c9a7be34426",
 "message": "Merge O4: Group packets into flows", "done": [{"plan_id": 3, "key": "O4"}], "sure": false}
{"type": "merged", "project": 1, "merge": 7, "kind": "merge", "state": "settled", "commit": "4132", "done": [{"plan_id": 3, "key": "O4"}], "problem": ""}
{"type": "merge_undo", "project": 1, "merge": 7, "seen": "", "reopen": [{"plan_id": 3, "key": "O4"}], "step_back": false, "sure": false}
{"type": "merge_clean", "project": 1, "merge": 7, "seen": "c1d2e3f4a5b60718", "folder": false, "delete_branch": true, "sure": true}
```

Commits are shortened here; on the wire they are whole. `objectives` of `plan_compare` is the result as in `oplan`, for the map. `state` of a review: `clean`, `conflict`, `refused`, `nothing`, `folder` (it worked in the project's own). `seen` is the core's mark of both
commits, the branch, the merged tree, the objectives' states and their checks. `agent` of an objective is only what its agent reports. `ask`: why merging wants `sure`.

**New codes:** `bad_file`, `newer_file`, `secret`, `bad_choice`, `no_list`, `old_review`, `conflict`, `programs`, `in_the_way`, `open_operation`, `unsettled` (a merge waits for "Finish" or "Step back"), `undone_before`, `undone_need`, `undecided`, `not_checked`, `not_safe` (what safety needs cannot be established). The existing ones keep their meaning.

## Trust and privacy

| Boundary | Danger | Answer |
|---|---|---|
| A plan file | Instructions meant for an agent; hidden characters; a circle; a huge file | The seven checks, the comparison shown whole, a new plan unless `uid` is the same, then the brief shown whole before it is sent |
| An exported file | Secrets, private paths, notes on why something failed | Secret check, preview, warnings, progress off |
| A list of models, and what an agent says it runs | Text an agent may have planted; an argument that is really an option; a false claim | Pattern, limits, one placeholder in a fixed argument list; shown as its word, not as fact |
| Git's metadata: config, attributes, hooks, the `.git` file of a worktree | Programs that run as me | Agents write none that git reads as me: [the security objective](#before-anything-else-who-may-write-gits-metadata). Reviews and merges run in ABEL's own git folder. Only my global hooks run |
| The repository's store of objects | False content under a true name | Every object's name is worked out again when it is taken in |
| An agent that commits while I read | Merging what nobody saw | Pinned commits, `seen`, compare-and-swap on the branch |
| The agent's changes | Workflows, hooks, rules for agents, secrets | "Look at these first"; my eyes. ABEL does not say that code is safe |

**Manual disclosure.** The original design sends a confirmed brief or an explicitly requested model lookup. A protected terminal can also disclose files it can read. No automatic review sharing follows from a launch. Local summaries, isolated tests, an independent cloud reviewer and the optional advisor each require the [separate controls proposed here](01-orchestration.md#consent-and-threat-model).

**The log** gets `plan_export`, `plan_import`, `plan_restore`, `agent_models`, `merge`, `merge_undo`, `merge_again`, `merge_settle`, `merge_clean`, `branch_restore`, with ids, counts, outcome and seconds. No title, path, branch or message: branch names are made from titles. `AuditLog.log` strips only certain field names,
so these events pass no words at all. A merge whose first log line cannot be written does not begin.

**What this does not protect against.**

- **Files that git or other tools run,** once I have merged them. The review names those it knows; it does not know all.
- **My own git, by hand, in an agent's worktree.** See [above](#changes-at-the-same-time-and-my-own-git-by-hand).
- **An agent that breaks out of the sandbox,** or another program that runs as me. Then no rule here holds.
- **Code I merge** runs with my rights when I run it.

Switched-off settings and the list in "Order of building" narrow what is left. They are not the reason why this is safe; that is who can write where.

## When something fails

| What | What is seen | What is left |
|---|---|---|
| A file that cannot be used | The place and the reason | Nothing |
| A file is stale | What both sides changed, with the two versions | The plan, until I have decided |
| The plan cannot be stored before an update | "The plan was not changed", with the reason | The plan and the proposal |
| The plan changed during a comparison | It is made again, with a line that says so | The proposal |
| A folder that cannot be written | The reason, and which file is there | At most the JSON |
| The list command hangs, or prints something else | "Codex gave no list", the time of the older one | The older list |
| git is too slow (10 s to look, 60 s to write) | "git took too long" | Nothing for a look. For a write, the row in `merges` |
| The core stops during a merge | "A merge of O4 was not finished", "Finish" or "Step back". Until then no other merge there | Both commits |
| I commit in a terminal during a merge | `old_review` before step 4; after it, git refuses my command until the merge is through | My commit, or the merge |
| A file was edited after a merge stopped | "This one is neither: it is yours", with the two choices | My file, in any case |
| Agents' git data cannot be read safely | `not_safe`, with the reason. No review, merge or clean-up | Everything |
| The project's folder was moved | "That folder is not there any more" | All rows |
| `desk.db` cannot be upgraded | The core says so; the desk stays closed | The old file and its backup |

## Order of building

**Approved change to steps 1 and 2.** The [O7 plan](../plans/2026-12-22-workflow-step-1.md#1-confirm-the-delivery-boundary) supersedes the original order. That dated plan describes the old table as it stood when written. Its “Step 1” now matches this table. Steps 3–6 retain their original scope. The orchestration phases are separate.

| Step | Work and dependencies | Acceptance |
|---|---|---|
| First | Git isolation and recovery, implemented in `gitbox.py`, `agent_git.py`, `guest.py` and related modules | [Private metadata, trusted hooks and recovery](git-security.md) |
| 0 | Desk v2, implemented in `desk_store.py` | [Upgrade and rollback record](../plans/2026-12-21-workflow-storage.md) |
| 1 | **Order and Next** after 0. O8 covers `objectives.py`, desk projections, List, Queue and Map with project identity | Sibling order survives restart. Ready and stuck agree with handoff. Capacity never changes logical readiness. Next starts nothing. |
| 2 | **Portable Plan Files** after 1. Schema, export, import, comparisons and stored revisions | Round-trip manual order, compare order-only changes, reject stale writes and preserve protected work. No Run history, permissions or receipts travel. |
| 3 | **Models and presets** on v2 and the cards | Stand-ins receive exact validated choices. Untrusted lists cannot inject options. |
| 4 | **Git review** after isolation | Whole branch and resulting tree pinned. No write or preselected approval. |
| 5 | **Merge and undo** after review | Owner confirmation, recovery at every interruption and transitive missing-work checks. |
| 6 | **Cleanup and recovery** after 5 | Worktree and branch choices remain independent. Restore the exact commit. |

**Why order comes first.** The desk already has scoped keys, places, edges, claims, revisions and stamps. The file format can now follow one authoritative order. I give up early import and enter objectives manually until step 2. Keep imported model and effort as unused values until step 3. No file may grant permission to execute.

**Approved preferred sequence.** Architecture acceptance → independent O11 hotfix and separately authorised feasibility work → A recoverable standalone Runs → B structured adapters → C artifacts, context and private delivery controls → D verification and independent review → E synthetic then separately authorised live Supervised pilot → F advisor, local intelligence and project continuity → O8 → O9 → O10 → later managed scheduling and remaining Workflow steps. See the [dependencies and review gates](../plans/2026-12-22-orchestration.md#sequence-and-trade-offs).

O11 can proceed independently of synthetic work. Step 1 needs v2 and the O7 design. Putting the pilot first gives me evidence about recovery and interventions before investing in the full interface. Only the exact model checks, frozen comparison and local delivery protections needed for that proof come forward. Keep general Git review, merge, undo and cleanup in steps 4–6. Keep Manual prompt hardening separate.

Settings for the second line of defence, known today and not complete: `filter.*`, `merge.*.driver`, `diff.*.command` and `textconv`, `diff.external`, `gpg.program` and `gpg.*.program`, `core.hooksPath`, `core.fsmonitor`, `core.sshCommand`, `core.alternateRefsCommand`,
`gc.recentObjectsHook`, `credential.helper`, `remote.*.uploadpack` and `receivepack`, `core.editor`, `core.pager`.

Step 1 has no file dependency. Step 3 can use v2 independently of exchange. Steps 4–6 require the Git prerequisite and follow each other. Slash commands remain aliases for buttons.

**Tests.** Real git in temporary folders, as `test_worktrees.py` does, with every planted program writing a marker that must not appear. For a merge, the core and git are stopped after each step in turn, and a file is edited before going on. A test compares the documented examples with the code, as the hand-off's does.
The window is tried with the methods of the Plan tab (Broadway, drawn pictures), never on my screen. Real agents are mine to try.

**Cost.** Nothing new runs all the time, and `ready` is worked out from rows that are read anyway. To be measured: a review of a large repository, the size of `git/PROJECT.git`, which holds the whole history once more, and the time of the first review that copies it, and the comparison with 40 objectives.

## Builder's calls, and what to check first

Mine to overrule, chosen because something had to be:

- After an undo "Open again" is ticked. In "Clean up" both choices start ticked, the folder's not if it holds ignored files.
- Where two changes meet, the choice is for a field, not for a whole objective.
- A choice of model that is not checked asks once and is remembered, so that it does not turn into a tick nobody reads.
- A restored revision brings back numbers and finished states; an import never does.
- An objective remembers its id from a file, so the same file can be edited and brought in again.
- 50 revisions for each plan, 20 presets, 100 models; 20 seconds for a list command.
- Presets are copied, not linked, and live in `desk.db`, not in `agents.toml`, because they are made with the mouse.
- `ultracode`, which Claude Code also takes as an effort, is not offered: it is a way of working, not a strength.
- The file is called `abel-plan`. Ids in a file may be words; in ABEL they are always `O` and a number.

Checks for the revised build order follow. These are engineering checks for later work.

| Step | Check |
|---|---|
| First | Keep the [implemented Git limits and regression cases](git-security.md#compatibility-and-limits). O11 needs separate evidence. |
| 1 | Check order, inherited waits, capacity, stale cards and O7 interaction parity against the [O8 checklist](../plans/2026-12-22-workflow-step-1.md). |
| 2 | Validate the version 1 schema, export order, concurrent moves, comparison baselines and import protection. |
| 3 | The exact fields of Codex's `model/list` and its handshake; what Claude Code does with an effort a model lacks, with flagged requests and in its hooks' fields (read from summaries of the pages, not word for word); whether Codex answers without a project |
| 3 | What `agy models` prints, and whether `--model` and `--effort` go together with a first prompt and with resuming. The same for `--effort` with `claude --resume` and `-m` with `codex resume` |
| 4 | The oldest git that has all that is used. Only 2.56.1 was tried; the core should ask for the version and say what is missing |
| 5 | Git LFS with ABEL's own git folder: its files lie in the repository's `.git/lfs`, so `lfs.storage` has to point there. Until it is tried, a changed LFS file is refused |
| 5 | Line endings and file modes that only the repository's config sets (`core.autocrlf`, `core.fileMode`): ABEL's folder does not read them, so they have to be read as plain values and passed on, or refused |

## Open questions for the owner

The original eleven answers stand above. Git isolation has shipped. Step 2 still needs my decision on `jsonschema` for tests only. No dependency is added here.

The [decision register](01-orchestration.md#decision-register) separates design approval from permission to build. Once independently authorised, synthetic Phase A can proceed while decisions on live providers, isolation, billing, disclosure and policy amendments remain open. No principle changes here.

## The schema of version 1

The original draft was tried with a Draft 2020-12 validator. Step 2 would move it to its file and replace this section with a link.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://raw.githubusercontent.com/Rena24Pt/ABEL/master/core/src/abel_core/schemas/abel-plan-1.schema.json",
  "title": "ABEL plan, version 1",
  "description": "A plan to take elsewhere, edit and bring back. Every field is required, also when it is empty, so that a lost one is noticed. To edit an exported plan: leave plan.uid, plan.revision, plan.mark and all existing ids as they are, give a new objective a word as its id, and return the whole file.",
  "type": "object",
  "additionalProperties": false,
  "required": ["format", "version", "plan", "objectives"],
  "properties": {
    "$schema": {"type": "string", "maxLength": 300, "description": "For editors. ABEL ignores it and never opens it."},
    "format": {"const": "abel-plan"},
    "version": {"type": "integer", "const": 1},
    "comment": {"type": "string", "maxLength": 4000, "description": "For people and assistants. ABEL ignores it."},
    "plan": {
      "type": "object",
      "additionalProperties": false,
      "required": ["name", "goal", "instructions"],
      "dependentRequired": {"uid": ["revision", "mark"], "revision": ["uid", "mark"], "mark": ["uid", "revision"]},
      "properties": {
        "uid": {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![\\s\\S])", "description": "Which plan this is. Written by ABEL. Never change it; leave uid, revision and mark out of a plan written from nothing."},
        "revision": {"type": "integer", "minimum": 1, "maximum": 2147483647, "description": "The revision this file was written from. Never raise it: ABEL counts."},
        "mark": {"type": "string", "pattern": "^[0-9a-f]{32}(?![\\s\\S])", "description": "ABEL's mark of the content at that revision. Never change it."},
        "name": {"$ref": "#/$defs/line", "maxLength": 60},
        "goal": {"$ref": "#/$defs/lines", "maxLength": 1000},
        "instructions": {"$ref": "#/$defs/lines", "maxLength": 4000, "description": "Goes into the brief of every objective."}
      }
    },
    "objectives": {
      "type": "array", "minItems": 1, "maxItems": 40,
      "description": "In the order of the plan. One that is left out is proposed for removal.",
      "items": {"$ref": "#/$defs/objective"}
    }
  },
  "$defs": {
    "line": {"type": "string", "pattern": "^(?=[\\s\\S]*\\S)[^\\u0000-\\u001f\\u007f-\\u009f\\u2028\\u2029]*(?![\\s\\S])"},
    "lines": {"type": "string", "pattern": "^[^\\u0000-\\u0009\\u000b-\\u001f\\u007f-\\u009f\\u2028\\u2029]*(?![\\s\\S])"},
    "id": {
      "type": "string",
      "pattern": "^(?:O[1-9][0-9]{0,5}|(?!O[0-9])[A-Za-z][A-Za-z0-9_-]{0,39})(?![\\s\\S])",
      "description": "O and a number is ABEL's own id. A new objective gets a word, such as new-parser."
    },
    "objective": {
      "type": "object",
      "additionalProperties": false,
      "required": ["id", "title", "goal", "done_when", "needs", "part_of", "kind", "agent"],
      "properties": {
        "id": {"$ref": "#/$defs/id"},
        "title": {"$ref": "#/$defs/line", "maxLength": 80},
        "goal": {"allOf": [{"$ref": "#/$defs/lines"}, {"pattern": "\\S"}], "maxLength": 1000},
        "done_when": {"type": "array", "minItems": 1, "maxItems": 6, "items": {"$ref": "#/$defs/line", "maxLength": 200}},
        "needs": {"type": "array", "maxItems": 39, "uniqueItems": true, "items": {"$ref": "#/$defs/id"}, "description": "Objectives of this file that must be done before."},
        "part_of": {"anyOf": [{"const": ""}, {"$ref": "#/$defs/id"}], "description": "The objective this is a part of, or empty. A part has no parts."},
        "kind": {"enum": ["build", "fix", "review", "research", "write"]},
        "agent": {
          "type": "object",
          "additionalProperties": false,
          "required": ["key", "model", "effort"],
          "description": "A wish. Empty means not said. ABEL checks each before anything starts.",
          "properties": {
            "key": {"type": "string", "pattern": "^(?:[a-z][a-z0-9_-]{0,19})?(?![\\s\\S])"},
            "model": {"type": "string", "pattern": "^(?:[A-Za-z0-9][A-Za-z0-9._:/@\\[\\]-]{0,79})?(?![\\s\\S])"},
            "effort": {"type": "string", "pattern": "^(?:[a-z][a-z0-9_-]{0,19})?(?![\\s\\S])"}
          }
        },
        "progress": {
          "type": "object",
          "additionalProperties": false,
          "required": ["status", "note"],
          "description": "To read. An import never applies it.",
          "properties": {
            "status": {"enum": ["pending", "in-progress", "blocked", "done", "cancelled"]},
            "note": {"$ref": "#/$defs/lines", "maxLength": 300}
          }
        }
      }
    }
  }
}
```
