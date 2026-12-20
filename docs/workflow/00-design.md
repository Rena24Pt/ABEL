# Workflow 2.0: design

**Status: the design is decided, nothing is built (2026-12-20).** Written from ABEL's code (protocol 28, `desk.db` version 1), from experiments with git 2.56.1 in throwaway
repositories, and from the documentation of the three agents' command lines. What I decided stands in the next section; what is the builder's call is marked as such.

Workflow 2.0 takes a plan the whole way: written or brought in from a file, worked through in an order, handed to the right agent at the right strength, reviewed, merged, tidied up, and
recoverable at every step. Today it stops at the hand-off: what an agent made is looked at in Files and merged by hand in a terminal.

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

- The core decides, the avatar shows. No model gets a tool, a command or any other way to a plan, a review, a merge or a recovery.
- What an agent writes about being finished is not read. Only I mark an objective done.
- Nothing is forced: no `--force`, no history rewritten that has been pushed, no folder removed with work in it.
- Every yes names what was shown. If that has changed, the answer is "look again", never a best guess.
- Files, branches and worktrees belong to git, plans to `desk.db`. Neither is ever repaired silently to fit the other.

**Not part of this:** pull requests and anything else on GitHub; pushing (the existing `git_push` with its question stays the only way); running a project's tests or any of its code;
several machines; an agent that plans or merges; more than three agents at once.

## What exists, and what is reused

| Part | Today | In Workflow 2.0 |
|---|---|---|
| Named plans, objectives (`objectives.py`) | Up to 40 objectives on two levels; `check` refuses circles; a `revision` for content, a `stamp` for everything; one transaction for each change | Kept. `check` judges imports and restored revisions too, with rules beside it for work under way |
| Order | A `place` column, set when an objective is made. Nothing can change it | Gets one operation, and a meaning |
| Dependencies | `needs`, `waits_for`, links with foreign keys checked at commit | Kept. "Ready" is worked out from them |
| Hand-off (`handoff.py`) | The card, every check again at the yes, an atomic claim, `tie` and `release` | Kept. The card gains model and effort |
| Agents (`agents.py`, `agents.toml`) | Program, first prompt, resume, kinds. No model, no effort | Five more settings, all optional |
| Sandbox (`guest.py`) | Bubblewrap and slirp4netns; a home for each kind of agent; **the repository's `.git` is writable** | Kept, with a second, shorter way in for list commands |
| Worktrees (`worktrees.py`) | Make, find, compare, list commits, diff, remove without force. No merge | Kept. Reviewing and merging go into a module of their own |
| Files (`files.rs`) | Files, commits and diffs of an agent | Its drawing is reused in the review |
| Course files (`course_files.py`) | Strict JSON out and in, Markdown out, a difference, a proposal that is accepted or not | The model for plan files; its file helpers are shared, not copied |
| Secrets (`outgoing.py`), denied names (`permissions.py`) | `find_secrets` names the rule, never the text | Used on export, import and review |
| Desk line (`desk_line.py`) | Strict messages, a scope on every plan request, answers with the whole plan | Kept. New messages follow the same rules |
| `desk.db` (`desk_store.py`) | `user_version` 1; one upgrade, with a verified backup; a newer file is refused | Version 2, see [Storage](#storage) |
| Window (`plan_view.rs`, `plan_head.rs`, `plan_panel.rs`, `handoff_card.rs`) | Map, List, the chosen objective's panel, cards over the window | Extended in place. No new tab |

### Found on the way: the shared `.git` is a way out of the sandbox

An agent needs `.git` to commit, so it can also write `.git/config`, `.git/info/attributes` and `.git/hooks`. There it can name programs that git runs later, as me and outside the sandbox. I tried it:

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

The last line is how Workflow 2.0 works ([ABEL's own git folder](#abels-own-git-folder)). The holes of today are closed before it, in [the fix](#order-of-building).

## The portable plan file (version 1)

An export writes two files, by the rules of the [course plan file](../course-plan-format.md): `NAME-plan.json`, the exact structure, and `NAME-plan.md`, to read. ABEL never reads the Markdown back.

```json
{
  "format": "abel-plan",
  "version": 1,
  "comment": "Optional, ignored by ABEL.",
  "plan": {
    "uid": "6f0f3c52-6c1e-4d0c-9a55-2f1d3b1f7a10",
    "revision": 6,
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
| `format`, `version` | exactly `"abel-plan"` and a version this ABEL knows |
| `comment` | optional, at most 4,000 characters, ignored |
| `plan.uid` | a random UUID that says which plan a file came from. It names no project, folder or person |
| `plan.revision` | the revision it was written at, so that changes made here since then can be told |
| `plan.name` | one line, at most 60 characters. Used for a new plan; an update never renames |
| `plan.goal`, `plan.instructions` | at most 1,000 and 4,000 characters (`goal` and `wants` in the code) |
| `objectives` | 1 to 40. **Their order in the file is the plan's order** |
| `id` | a letter, then letters, digits, `-` or `_`, at most 40 characters, unique in the file. ABEL writes `O1`; somebody adding an objective may write `new-parser` |
| `title`, `goal`, `done_when`, `kind` | the limits of `objectives.py`: 80 and 1,000 characters; 1 to 6 checks of 200; build, fix, review, research or write |
| `needs`, `part_of` | ids in this file. Two levels, no circles: `check` decides |
| `agent` | optional. `key` as in `agents.toml`, `model`, `effort`; each "" for "not said" |
| `progress` | optional; `status` and `note` only |

**Never in a file, whatever is ticked:** the project's name and folder, terminals, branches, commits, conversation ids, claims, times, presets, and what `agents.toml` holds.

**Versions.** The number goes up with any change, also an added field, because unknown fields are refused. ABEL reads every version up to its own, lifting an older file step by step in memory, and writes only the
newest. A newer one is refused with "This file was made by a newer ABEL". Each version keeps a sample file in the tests for good.

**Markdown.** Goal, instructions, then each objective with its id, checks, needs, kind and agent, parts under their whole, and the progress when ticked. Text is escaped, so that it can bring in no heading, link, image or
HTML of its own.

### Exporting

The plan's menu (**⋯**) has "Export…". The preview shows the finished Markdown and the tick "Progress too" (off), then asks for a folder. The core builds and writes the files.

- **Text that looks like a secret stops it.** The message names the objective, the field and the kind of secret, never the text.
- **Warnings, not refusals:** my home folder or user name in the text, and a chosen folder inside a git repository, where the file could be committed and published.
- Files are written as `course_files._new_file` does: mode 600, only where nothing of that name exists, never through a link. The JSON comes first. If the Markdown then fails, the message says that the JSON is there.

### Importing

A file is **data from a stranger**, whoever made it. Its text can end up in a brief, and a brief is an instruction to an agent with a network. So it can become a proposal and nothing more, and everything in it is shown.

In this order, the first failure being the answer, with the place in the file:

1. The path passes the folder rules (`policy.check_read`). It is an ordinary file, opened without following a link, at most 1 MB. It is read once.
2. It is UTF-8 and JSON, with no key twice in one object and no `NaN` or `Infinity`. Python's parser accepts both, so they are refused explicitly.
3. The format and version are known. The strict models fit, and no field is left over.
4. Text is plain. `isprintable` refuses control characters and those that turn the reading direction, but lets some invisible ones pass (variation selectors, U+034F, U+115F, U+1160, U+3164, U+FFA0, U+2800: tried). In a file these are refused by a list of their own, since they can carry words nobody sees.
5. `check` passes: links, levels, circles, limits. It knows nothing of work under way; that is the update's own rule, below.
6. No text looks like a secret.
7. An `agent.key` not known here is dropped with a note. A model name is taken only if it fits the pattern for names, so that it can never be an option; one that is not in the list here is kept and marked "not known here".

Nothing of this is stored. The core keeps the checked proposal in memory, so a file that changes on the disk afterwards changes nothing. One proposal at a time; a restart forgets it. There is no signature
or checksum: it would say that a file is unchanged, not that its author means well.

**As a new plan.** It gets a new `uid`. Ids of the form `O3` are kept, so that text which mentions them stays right, and the counter goes on after the highest. Others get the next numbers, and links follow.

**As an update of the open plan.** Objectives are matched by id. An objective that came from a file under another id remembers that one (`file_id`), so `new-parser`, which became O8, is O8 again when the same file comes back edited. A file that names one
objective both ways is refused.

| In the file | In the plan | Result |
|---|---|---|
| same objective, same content | any status | nothing |
| same objective, other content | pending, blocked, cancelled | **changed**. Status and note stay |
| same objective, other content | in progress, done | **kept as it is**, and the comparison says so |
| one the plan does not have | | **added**, pending, with the next free number. This holds too for an `O5` that was dropped here: a number never comes back for something else |
| a part, new or moved, of one without parts that is not pending | | **the update is refused**: that objective would lose its status, its agent and its branch. `save` has this rule today, `check` does not |
| absent | pending, blocked, cancelled | **removed** |
| absent | in progress, done | **kept as it is** |

A whole with a part that is in progress or done counts as such. The result, with what was kept, goes through `check` again; if it does not hold together, the update is refused with the sentence that names the objective.
Those kept but absent from the file stay behind the one they stood behind. Progress in a file is shown and never applied.

A file with another `uid` gets a warning above the comparison: "This file comes from another plan, so O3 may mean something else there". If the plan has moved on since the file's `revision`, changes made here since then are marked,
because an accepted update would take them back. The content at revision 5 is the oldest stored one from 5 on: a rename or a pause raises the number too, but stores nothing. With none stored the comparison says that it cannot tell.

### The comparison

It stands in the Plan tab where the plan stands, with one line that counts and two buttons.

```
 Import into "Capture"                  2 added · 1 changed · 1 removed · 1 kept as it is
 ( ) A new plan, named [Capture 2     ]     (•) Update this plan
 ─────────────────────────────────────────────────────────────────────────────────────────
 [ Changes | Everything | Map ]
 ~ Instructions   these words go into every brief from now on
     Only Python [-and scapy-]{+and its standard library+}.
 + O7  Draw the timeline                 after O2 · build · Codex, high
 ~ O4  Group packets into flows
     Done when   [-A flow has two ends-]{+Both directions make one flow+}
     Model       not said  →  gpt-6.2-sol      not known here
 - O5  Read old capture files
 = O3  Find names                        the file changes it, but it is in progress: kept as it is
 ─────────────────────────────────────────────────────────────────────────────────────────
                                                        [ Throw it away ]  [ Update the plan ]
```

- **Nothing is shortened.** A long text has its own scroll, and the button works only once the list of changes was shown.
- Old and new stand together: words taken out struck through, words added underlined, each with its sign, so that colour is never the only difference.
- **Map** draws the result with the lines of today: added stations with a plus, changed with a tilde, removed ones dashed. The core sends the result as an ordinary list of objectives, so `lines_view.rs` draws it.
- The yes carries the plan's scope and the proposal's id. If the plan changed meanwhile the comparison is made again.

**The same view** shows what restoring an older revision would change.

## Order, and what comes next

**Order is my preference, dependencies are the rule.** `place` is the order of the list, of the file and of suggestions. An objective may stand above one it needs; it then simply waits.

- One operation: move an objective before another one with the same parent, or to the end. Parts move with their whole and stay under it. To another parent is an edit, as today.
- With the mouse: drag in the List, by a handle that shows on the line. With the keyboard: Alt+Up and Alt+Down on the chosen one. "Move up" and "Move down" are in its menu.
- It is a change of content: the revision goes up by one, all places are written again in one transaction. "Changed since it was handed over" does not light up, since the brief is the same.

**Ready** is worked out, never stored: the plan is active, the objective has no parts, is pending, and all it needs is done. **Next** is the first ready one in the order.

When one becomes done the header shows one line: "O3 is done. Ready now: O4 Group packets, O6 Write the guide", with "Hand over O4" and the other as a link. The button opens the card and nothing else. With three agents at work it says
"when an agent is free". The line goes when something is handed over or it is closed. It comes only from my own step, never from what an agent reports.

**Stuck is said too.** An objective that needs a cancelled one can never become ready. Its panel then says "O2 was cancelled. Open it again, or take it out of what O5 needs", with both as buttons.

States and steps stay as they are ([app mode](../app-mode-design.md#objective-fields)). A merge is not a status. It stands beside it, from the last settled merge that lists the objective: merged, undone, or nothing. git alone cannot say this: a branch whose merge was
undone by a commit still counts as merged there. If my branch no longer holds a merge's commit, because I moved it by hand, the window says "no longer in master".

**Done but undone.** An objective that is done and whose merge was undone still counts as done. The card of one that needs it says "O4's merge was undone: its work is missing", and offers O4's branch to begin from. `Worktrees.merged` takes a branch that is gone for merged; for these
the stored merge is asked instead.

## Which agent, which model, how hard it thinks

Three values belong together: the agent's key, a model, an effort. Each may be "not said".

**What counts, first to last:** what I pick on the card; what the objective says; the preset for its kind of work; nothing, and then the agent uses its own default and the card says "its own default". ABEL never guesses a model.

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
| An effort the model lacks | falls to the next lower one | not found | not documented for the option |
| A wrong model name | not refused at the start | not found | not found |

Sources: [Claude Code options](https://code.claude.com/docs/en/cli-reference.md) and [models](https://code.claude.com/docs/en/model-config.md); Codex [options](https://learn.chatgpt.com/docs/developer-commands?surface=cli),
[app server](https://learn.chatgpt.com/docs/app-server) and [settings](https://learn.chatgpt.com/docs/config-file/config-reference); Antigravity [options](https://antigravity.google/docs/cli/reference) and
[effort](https://antigravity.google/docs/cli/commands/effort.md).

**Finding them.** "Look for models" on the card and in Settings starts the agent's list command, at a click and never else.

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

**On the card**, under the agent: Model and Effort as two lists, with the preset's name when it is one. The efforts are those of the chosen model where they are known. At the yes the core checks again: a pair the list
says cannot be is refused (`bad_choice`); a name that is not on the list goes through with a note. A running agent keeps what it has, so for it both are only shown. The terminal's row keeps what it was started with, for "Open again" and for the
list. The log gets agent, model and effort.

## Review

**What is reviewed is a branch**, not an objective: the branch of a worktree ABEL made. A running agent may have done O4 and then O5 on it, or O5's branch may have begun from O4's. Work that was started without an objective is reviewed and merged in the same way.

"Review" is the next step of an objective whose agent is done, and a button in Files. It shows **what would land in my branch**, not what the agent did one step at a time (that is Files' work).

```
 Review  abel/p3-o4-flows  →  master
 4 commits · 5 files  +212 −18                                    merges cleanly
 Work in it
   [x] O4  Group packets into flows      mark it done
   [ ] O5  Find names                    in progress: what is committed so far comes along
 Look at these first
   .github/workflows/tests.yml     runs on GitHub's machines after a push
   tools/run.sh                    a new program file
 O4 is done when
   Both directions make one flow.      A flow without an end is shown as open.
 ─────────────────────────────────────────────────────────────────────────────────────────
 core/flows.py            +140 −6       @@ -12,6 +12,9 @@ …
 tests/test_flows.py       +66 −0
 ─────────────────────────────────────────────────────────────────────────────────────────
 Message [Merge O4: Group packets into flows      ]
                                   [ Tell the agent ]  [ Not now ]  [ Merge into master ]
```

**Work in it** lists every objective of the project's plans whose branch is this one, or whose branch is wholly contained in it, and whose work is not merged. One whose agent has finished its turn is ticked; one that is still worked on is not; one that is done already is only named.

### ABEL's own git folder

Each project gets a bare git folder in ABEL's state folder (`git/PROJECT.git`), which no agent can reach. Its config is ABEL's. **Every commit, tree and difference of a review and a merge is made there.**

| Step | Runs against | Reads the repository's config |
|---|---|---|
| Take in the commits it does not have yet: `pack-objects --revs` with the repository as a plain store of objects, into `index-pack --strict` | own folder | no |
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
| An earlier merge of this branch that was undone by a commit | "Bring it back" comes first (`undone_before`). See [Undoing](#undoing-a-merge) |
| Nothing new | "There is nothing to merge". The objective can still be marked done |

**ABEL runs none of the code** and says so: "Tests were not run by ABEL". "Open a shell there" leads to the worktree. An agent that worked in the project's own folder has nothing to merge; its review only lists what changed.

### Merging

At the yes, one merge at a time for each repository, and outside the desk's lock, so that a large repository does not stop the window. Before anything is written:

1. My branch, my commit, the agent's commit, the merged tree and the objectives' states are the ones on the card.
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
| 4 | My files and index go from MINE to the result | See below |
| 5 | `update-ref refs/heads/BRANCH RESULT MINE`, in the repository: only if the branch is still where it was | Step 4 is taken back |
| 6 | The row says `settled`. The ticked objectives are marked done | The merge stands, and the message says what did not follow |

After a stop between 4 and 5 the files are new and the branch is old. The next look finds the row, compares branch and index with both commits and offers "Finish" or "Step back". It never chooses by itself.

The commit is mine: name and address from my global git config, shown on the card, since an agent could have changed the repository's. The message is "Merge O4: TITLE", one line I can edit; with several objectives "Merge O4, O5: TITLE OF THE FIRST", with none the branch's name. My git hooks for commits do not run on it. An agent's
commits meet them in the sandbox, but it can go around them, so what counts is that the review looks for secrets and that a push runs my global hooks. **Nothing is pushed.**

### Conflicts

My folder is never left half merged, because a conflict is known before anything is written there. The review lists the files and offers:

- **Tell the agent.** A prepared text, shown whole and editable, sent as any text to an agent: which files clash, and the one command it may run in its own worktree, `git merge COMMIT` with my commit's number, then resolve, test and commit. It says
  that this is the one merge I ask for, because an agent is otherwise told to merge nothing. If that agent has ended, another can be started in its worktree (`beside`).
- **Open a shell there,** to do it myself.

Then the review starts again from the new commit. The agent's merge is reviewed like the rest: what is shown is always the difference to my branch.

## Cleaning up, and the way back

### After a merge

"Clean up" shows, before it asks: the folder that goes, the ignored files in it by name (they cannot be brought back), the branch, the number of terminals that go off the list, and that their conversations cannot be opened again from there.

It is offered only when the branch still points at the merged commit, the worktree has nothing that is not committed, and nothing runs in it. The folder goes with `git worktree remove`, without force and with the repository's filters blanked. Then the branch goes, only if it is still at
that commit (`update-ref -d` with the old value). An objective that is still in progress on that branch holds it back. If the folder cannot be removed, the branch stays too. Everything else keeps today's rule: "Remove its folder" leaves the branch, and an unmerged branch is never offered.

### Undoing a merge

| When | How |
|---|---|
| The merge is the last commit of the branch and in no remote branch known here | The branch steps back to where it was, by the steps of a merge in reverse. History looks as before, and the branch can simply be merged again |
| Anything came after it, or it was pushed | A new commit that takes its changes out again: `merge-tree --merge-base=MERGE TIP BEFORE`. It can conflict with later work; then nothing is done and the files are named |

An undo takes out the whole merge, so it names all objectives in it, each with "Open again", ticked. Opening one again clears its agent and branch, as today. The merge's own row still knows the branch, so the work is found by Recovery, by the review of that branch, and by the card of the next
hand-off, which offers it as a place to begin.

**Bring it back.** After an undo by a commit git holds the old commits for merged. Merging the branch again brings nothing back, and with newer commits on it a false conflict (both tried). So the undo is undone first, by one more commit, and newer work then merges as usual (tried). This is
an operation like the other two: its own question, its own row, the same steps.

### Recovery

"Recovery…" in the plan's menu has two parts, newest first:

- **Merges of the project,** whatever plan they were for, also a deleted one: the branch, its objectives, the day; undo or bring back; and for a branch that is gone "Restore the branch". It returns under its own name, or the next free one, at the recorded commit. A worktree can be made for it.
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
| Proposals, open reviews, waiting answers | The core's memory | The core. Gone after a restart |
| What was exported | Where I put it | Me. ABEL does not remember the place |

**`desk.db`, version 2.** Only additions:

```sql
ALTER TABLE plans ADD COLUMN uid TEXT NOT NULL DEFAULT '';            -- filled with a UUID for each plan in the upgrade
ALTER TABLE objectives ADD COLUMN model TEXT NOT NULL DEFAULT '';
ALTER TABLE objectives ADD COLUMN effort TEXT NOT NULL DEFAULT '';
ALTER TABLE objectives ADD COLUMN file_id TEXT NOT NULL DEFAULT '';     -- its id in the file it came from, when that was another
ALTER TABLE terminals ADD COLUMN model TEXT NOT NULL DEFAULT '';
ALTER TABLE terminals ADD COLUMN effort TEXT NOT NULL DEFAULT '';
CREATE TABLE plan_revisions (plan INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
    made TEXT NOT NULL, what TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(plan, revision));
CREATE TABLE presets (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE, agent TEXT NOT NULL,
    model TEXT NOT NULL, effort TEXT NOT NULL, kinds TEXT NOT NULL);
CREATE TABLE agent_models (agent TEXT PRIMARY KEY, found TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE merges (id INTEGER PRIMARY KEY AUTOINCREMENT, project INTEGER NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL CHECK(kind IN ('merge','undo','again')), of INTEGER REFERENCES merges(id),       -- what it undoes or brings back
    state TEXT NOT NULL CHECK(state IN ('writing','settled','dropped')),
    target TEXT NOT NULL, before TEXT NOT NULL, result TEXT NOT NULL,                                   -- my branch, from, to
    branch TEXT NOT NULL, tip TEXT NOT NULL, since TEXT NOT NULL, cleaned INTEGER NOT NULL DEFAULT 0, recorded TEXT NOT NULL);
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

On the desk's connection, strict, and only from my clicks. **Scope** is `project`, `plan_id`, `revision`, `stamp`, as today. A path crosses the socket, never a file's content: requests are limited to 72 KiB. What may take long is answered when it is ready, as
`compose_improve` is, so the line goes on.

| Message | Fields | Answer |
|---|---|---|
| `objective_move` | scope, `key`, `before` (a key with the same parent, or "" for the end) | `oplan` |
| `plan_export_card` | scope, `progress` | `plan_export_card`: the Markdown, warnings |
| `plan_export` | scope, `progress`, `folder` | `plan_exported`: the two names |
| `plan_import_read` | scope, `path` | `plan_compare` |
| `plan_compare_revision` | scope, `of` (a revision) | `plan_compare` |
| `plan_compare_accept` | scope, `proposal`, `into` (`new`, `update`), `name` | `oplan` |
| `plan_compare_drop` | scope, `proposal` | `oplan` |
| `agent_models` | `agent`, `look` (false: what is kept) | `agent_models` |
| `preset_save`, `preset_drop` | `preset` (`id` 0: a new one); `id`, `confirm` | `presets` |
| `handoff_start`, `agent_start` | as today, and `model`, `effort` | as today |
| `review_get` | `project`, `branch` | `review` |
| `review_diff` | `project`, `branch`, `seen`, `path` | `desk_diff`, for the pinned commits |
| `review_merge` | `project`, `branch`, `seen`, `message`, `done` (pairs of plan and key), `sure` | `merged`, then `desk` |
| `merge_settle` | `project`, `merge`, `how` (`finish`, `back`) | `merged` |
| `merge_undo`, `merge_again` | `project`, `merge`, `seen`, `reopen` (pairs; only for an undo), `sure` | `merged`. Without `sure`: `not_sure`, with the way it would go, the objectives and `seen` |
| `merge_clean` | `project`, `merge`, `sure` | `desk`. Without `sure`: `not_sure`, with what goes |
| `branch_restore` | `project`, `merge`, `worktree` | `desk` |
| `recovery_get` | `project`, `plan_id` (for its revisions) | `recovery` |

A review has no scope of one plan, since a branch can hold work of several. `seen` covers the objectives' states instead. `branch` must be one of a worktree ABEL made, or of a row in `merges`.

`oplan` gains `ready` (keys, in order), and each objective `model`, `effort`, `merge` (`""`, `merged`, `undone`) and `stuck` (the cancelled ones it needs). `handoff` gains `model`, `effort`, `preset` and, for each agent, `models`.

```json
{"type": "objective_move", "project": 1, "plan_id": 3, "revision": 6, "stamp": 11, "key": "O6", "before": "O4"}

{"type": "plan_import_read", "project": 1, "plan_id": 3, "revision": 6, "stamp": 11, "path": "/srv/lab/capture-plan.json"}
{"type": "plan_compare", "project": 1, "plan_id": 3, "revision": 6, "stamp": 11, "proposal": "b1946ac92492d234", "from": "file", "name": "Capture",
 "same_plan": true, "file_revision": 5, "counts": {"added": 1, "changed": 1, "removed": 0, "kept": 1},
 "notes": ["O4 names the model gpt-6.2-sol, which is not known here."],
 "plan": [{"field": "instructions", "words": [["=", "Only Python "], ["-", "and scapy"], ["+", "and its standard library"], ["=", "."]], "since": false}],
 "changes": [{"what": "added", "key": "", "file_id": "new-timeline", "title": "Draw the timeline", "fields": [], "why": ""},
             {"what": "changed", "key": "O4", "file_id": "O4", "title": "Group packets into flows",
              "fields": [{"field": "model", "words": [["+", "gpt-6.2-sol"]], "since": false}], "why": ""},
             {"what": "kept", "key": "O3", "file_id": "O3", "title": "Find names", "fields": [], "why": "It is in progress."}],
 "objectives": []}
{"type": "plan_compare_accept", "project": 1, "plan_id": 3, "revision": 6, "stamp": 11, "proposal": "b1946ac92492d234", "into": "update", "name": ""}

{"type": "agent_models", "agent": "codex", "look": true}
{"type": "agent_models", "agent": "codex", "from": "found", "found": "2026-12-20T10:00:00+00:00", "left_out": 0, "problem": "",
 "models": [{"name": "gpt-6.2-sol", "label": "GPT-6.2 Sol", "efforts": ["low", "medium", "high"], "effort": "medium", "default": true}]}

{"type": "review_get", "project": 1, "branch": "abel/p3-o4-flows"}
{"type": "review", "project": 1, "branch": "abel/p3-o4-flows", "target": "master", "terminal": "t7", "seen": "5f1d0c9a7be34426",
 "state": "clean", "conflicts": [], "refused": "", "unsaved": 0, "as": "Me <me@example.org>", "message": "Merge O4: Group packets into flows",
 "objectives": [{"plan_id": 3, "key": "O4", "title": "Group packets into flows", "status": "in-progress", "done_when": ["Both directions make one flow."], "tick": true},
                {"plan_id": 3, "key": "O5", "title": "Find names", "status": "in-progress", "done_when": ["The three known names are shown."], "tick": false}],
 "files": [{"path": "core/flows.py", "added": 140, "removed": 6, "new": false}], "count": 1,
 "commits": [{"commit": "9c1e", "subject": "Group packets", "files": [], "count": 1}],
 "first": [{"path": ".github/workflows/tests.yml", "why": "It runs on GitHub's machines after a push."}], "ask": []}
{"type": "review_merge", "project": 1, "branch": "abel/p3-o4-flows", "seen": "5f1d0c9a7be34426",
 "message": "Merge O4: Group packets into flows", "done": [{"plan_id": 3, "key": "O4"}], "sure": false}
{"type": "merged", "project": 1, "merge": 7, "kind": "merge", "state": "settled", "commit": "4132", "done": [{"plan_id": 3, "key": "O4"}], "problem": ""}
{"type": "merge_undo", "project": 1, "merge": 7, "seen": "", "reopen": [{"plan_id": 3, "key": "O4"}], "sure": false}
```

Commits are shortened here; on the wire they are whole. `objectives` of `plan_compare` is the result as in `oplan`, for the map. `state` of a review: `clean`, `conflict`, `refused`, `nothing`, `folder` (it worked in the project's own). `seen` is the core's mark of both
commits, the branch, the merged tree and the objectives' states. `ask`: why merging wants `sure`.

**New codes:** `bad_file`, `newer_file`, `secret`, `bad_choice`, `no_list`, `old_review`, `conflict`, `programs`, `in_the_way`, `open_operation`, `unsettled` (a merge waits for "Finish" or "Step back"), `undone_before`. The existing ones keep their meaning.

## Trust and privacy

| Boundary | Danger | Answer |
|---|---|---|
| A plan file | Instructions meant for an agent; hidden characters; a circle; a huge file | The seven checks, the comparison shown whole, then the brief shown whole before it is sent |
| An exported file | Secrets, private paths, notes on why something failed | Secret check, preview, warnings, progress off |
| A list of models | Text an agent may have planted; an argument that is really an option | Pattern, limits, one placeholder in a fixed argument list |
| The repository's config, attributes and hooks | Programs that run as me | Not read for reviewing and merging: ABEL's own git folder. Refused where a file depends on one. Only my global hooks run |
| The repository's store of objects | False content under a true name | Every object's name is worked out again when it is taken in |
| An agent that commits while I read | Merging what nobody saw | Pinned commits, `seen`, compare-and-swap on the branch |
| The agent's changes | Workflows, hooks, rules for agents, secrets | "Look at these first"; my eyes. ABEL does not say that code is safe |

**To the cloud** goes only what goes today, the brief after my yes, and the list command's own request to its maker. No review, diff or comparison is given to any model. A local model that sums up a diff would be a feature of its own.

**The log** gets `plan_export`, `plan_import`, `plan_restore`, `agent_models`, `merge`, `merge_undo`, `merge_clean`, `branch_restore`, with ids, counts, outcome and seconds. No title, path, branch or message: branch names are made from titles. `AuditLog.log` strips only certain field names,
so these events pass no words at all. A merge whose first log line cannot be written does not begin.

**What this does not protect against.** An agent can still plant a program in `.git` that runs when **I** use git in that repository by hand. ABEL can only keep her own git from it, and name such a setting in the review. `git worktree remove` has to read the repository's
config: the filters known at that moment are blanked, but an agent at work in another worktree could add one in the same instant. Code I merge runs with my rights when I run it.

## When something fails

| What | What is seen | What is left |
|---|---|---|
| A file that cannot be used | The place and the reason | Nothing |
| The plan changed during a comparison | It is made again, with a line that says so | The proposal |
| A folder that cannot be written | The reason, and which file is there | At most the JSON |
| The list command hangs, or prints something else | "Codex gave no list", the time of the older one | The older list |
| git is too slow (10 s to look, 60 s to write) | "git took too long" | Nothing for a look. For a write, the row in `merges` |
| The core stops during a merge | "A merge of O4 was not finished", "Finish" or "Step back". Until then no other merge there | Both commits |
| I commit in a terminal during a merge | `old_review`, or step 5 fails and step 4 is taken back | My commit |
| The project's folder was moved | "That folder is not there any more" | All rows |
| `desk.db` cannot be upgraded | The core says so; the desk stays closed | The old file and its backup |

## Order of building

Each step is useful alone, is merged alone, and starts with its own plan in `docs/plans/`. Steps with something to see start with a mockup.

| Step | What | Where | Done when |
|---|---|---|---|
| Fix | **The holes of today, before and apart from Workflow 2.0.** Every call of git in the core is gone through for settings that name a program. `remove` blanks the repository's filters; `_log` gets `--no-show-signature`; `make` blanks them too and refuses where a file it writes needs one; `git_push` and `git_commit` run only the hooks of my global config and no `gpg.program` of the repository's | `worktrees.py`, `tools/git.py`, `docs/security-model.md` | For each call, a planted filter, hook, signature program and merge driver leave no marker; my global hooks still run |
| 0 | **Ground.** The list of upgrade steps, and version 2 | `desk_store.py` | A version 1 file with plans, agents and progress opens unchanged |
| 1 | **Order and next.** `objective_move`, `ready`, `stuck` | `objectives.py`, `plan_list.rs`, `plan_head.rs` | Order survives a restart; a suggestion never starts anything |
| 2 | **Files and revisions.** Export, import, the comparison, stored revisions | new `plan_files.py`, shared helpers out of `course_files.py`; new `plan_compare.rs` | Out and in again gives the same plan; every bad sample is refused with its reason |
| 3 | **Models and presets** | `agents.py`, `guest.py`, `handoff.py`, the cards | A stand-in gets exactly the arguments expected; a hostile list gives no option |
| 4 | **ABEL's own git folder, and the review**, without merging | new `own_git.py`, `review.py`, `review_view.rs` | The repository is byte for byte the same after a review; a replaced object is refused |
| 5 | **Merge and undo** | `review.py` | Each stop between two steps can be finished or stepped back; nothing of mine is ever overwritten |
| 6 | **Clean up and recovery** | `worktrees.py`, `review.py`, `plan_head.rs` | A cleaned branch comes back at the same commit |

The settings to go through for the fix, at least: `filter.*`, `merge.*.driver`, `diff.*.command` and `textconv`, `diff.external`, `gpg.program` and `gpg.*.program`, `core.hooksPath`, `core.fsmonitor`, `core.sshCommand`, `core.alternateRefsCommand`,
`gc.recentObjectsHook`, `credential.helper`, `remote.*.uploadpack` and `receivepack`, `core.editor`, `core.pager`.

1, 2 and 3 need only 0 and can be built side by side. 4 to 6 follow each other. Slash commands come last, as other names for the buttons.

**Tests.** Real git in temporary folders, as `test_worktrees.py` does, with every planted program writing a marker that must not appear. For a merge, the core is stopped after each step in turn. A test compares the documented examples with the code, as the hand-off's does.
The window is tried with the methods of the Plan tab (Broadway, drawn pictures), never on my screen. Real agents are mine to try.

**Cost.** Nothing new runs all the time, and `ready` is worked out from rows that are read anyway. To be measured: a review of a large repository, the size of `git/PROJECT.git`, which holds the whole history once more, and the time of the first review that copies it, and the comparison with 40 objectives.

## Builder's calls, and what to check first

Mine to overrule, chosen because something had to be:

- In a review an objective whose agent has finished its turn is ticked as done; after an undo "Open again" is ticked.
- A restored revision brings back numbers and finished states; an import never does.
- An objective remembers its id from a file, so the same file can be edited and brought in again.
- 50 revisions for each plan, 20 presets, 100 models; 20 seconds for a list command.
- Presets are copied, not linked, and live in `desk.db`, not in `agents.toml`, because they are made with the mouse.
- `ultracode`, which Claude Code also takes as an effort, is not offered: it is a way of working, not a strength.
- The file is called `abel-plan`. Ids in a file may be words; in ABEL they are always `O` and a number.

Not tried, and to be settled at the start of the step that needs it:

| Step | Check |
|---|---|
| 3 | The exact fields of Codex's `model/list` and its handshake, and what Claude Code does with an effort a model lacks (both read from summaries of the pages, not word for word); whether Codex answers without a project |
| 3 | What `agy models` prints, and whether `--model` and `--effort` go together with a first prompt and with resuming. The same for `--effort` with `claude --resume` and `-m` with `codex resume` |
| 4 | The oldest git that has all that is used. Only 2.56.1 was tried; the core should ask for the version and say what is missing |
| 5 | Git LFS with ABEL's own git folder: its files lie in the repository's `.git/lfs`, so `lfs.storage` has to point there. Until it is tried, a changed LFS file is refused |
| 5 | Line endings and file modes that only the repository's config sets (`core.autocrlf`, `core.fileMode`): ABEL's folder does not read them, so they have to be read as plain values and passed on, or refused |

## Open questions for the owner

None. Eleven questions were put to me with recommendations on 2026-12-20: eight before this was written, three after a first reading of it against the code. The answers are the table at the top.
