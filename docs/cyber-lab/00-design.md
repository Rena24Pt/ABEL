# Cyber Lab: design

**Status: a proposal, waiting for approval.** Nothing here is built. Written 2026-12-19 from ABEL's code (protocol 26) and from a static
reading of [Decepticon](https://github.com/BitterSecurity/Decepticon). What is still undecided stands under
[Open questions for the owner](#open-questions-for-the-owner). Where the text below proposes something that a question is about, the answer wins.

## What it is

A tab beside Plan for supervised defensive work in a personal lab, and for learning from it: paste or import a redacted log, have the local
model read it, check what it claims against the exact lines, keep what holds, write it up, and turn it into a lesson.

It is not a scanner, an agent with a shell, or anything that acts on a machine. No role can start a program, open a connection, change a file
outside its own store, or attack anything. That is a matter of what exists, not of what a prompt says: the roles are offered no such tool.

**Decepticon is not a runtime dependency.** No code, prompt, package, container or service of it is used, vendored or called. It is a source of
ideas, named in the table below. It was read at commit `474de1ecca1bc9fbd3a0e629cdc0e28cd2709f4b` (2026-12-19, Apache-2.0) and never installed or run.

## Decisions in short

| Decision | Why |
|---|---|
| A lab **is** a project of the desk, not a second kind of thing | One list, one id, one place to forget it. `projects.id` is `AUTOINCREMENT`, so an id is never used again and can be relied on from another file |
| A store of its own, `lab.db`, beside `desk.db` | `desk.db` promises to hold names, folders and times, and is read every two seconds while the window watches. Raw evidence does not belong there |
| Evidence is kept once, never changed, and cited by line | A citation the core can check is the whole point. A second copy of a quote would outlive a deletion |
| The model proposes; the core checks; only the owner confirms | Principles 2 and 6. A finding is a hypothesis until the owner's own check is recorded |
| One role at a time, each with a fresh context built by the core | 16 GB of video memory holds one model. A role sees only what its objective names |
| The local brain is fixed when a session starts and checked before every turn | Switching the chat to a cloud brain must never redirect a lab session |
| The Plan is used as it is | No new column, status or kind. The links to lab work are kept in `lab.db`, so a hand-off's brief cannot carry them |

## The five views

In every view the split is the same. **The core owns** data, checks, limits, rules, the model and every file. **The avatar owns** drawing, focus,
keys, half-typed text and which row is selected. It sends what was clicked or typed and decides nothing.

| View | Shows | The core owns | The avatar owns |
|---|---|---|---|
| **Overview** | Machines, services, networks and how they relate; last sessions; open findings by severity | The assets and links of this project, the counts, the rule that a link joins two assets of the same project | The project chooser (the Plan tab's), the list and the picture of the network, the empty state |
| **Plan** | The project's objectives as today, with a line for the lab work tied to each | The plan itself (`objectives.py`, unchanged), and from `lab.db` the sessions and findings tied to an objective's key | The existing `plan_view.rs`. The lab shows it or leads to it; it is not drawn a second time |
| **Sessions** | Role, objective, stage, time, tokens, what it was given; Pause, Resume, Cancel; the history | The session's state machine, the queue, the model call, saved turns, what happens after a restart | The buttons, the live stage and the readout. Elapsed time is counted from the core's timestamp |
| **Findings** | Import with a preview; the list; one finding with its asset, its cited lines, confidence, checks and remediation | Redaction, storing, citations, the steps between states, revisions, the history of checks | The import sheet, filters, the evidence pane scrolled to the cited lines, the forms |
| **Reports** | A preview of the report, full or portfolio; export | Which findings go in, the Markdown, the portfolio's replacements, the checks before export, the written file | The preview and the choice of folder. Who draws the PDF is [open](#open-questions-for-the-owner) (question 1) |

**Where it goes in the window.** A `Tab::Lab` in `avatar/src/pages.rs`, after `Tab::Plan` in `Section::Chat`, with the five views as a row inside it.
One tab, not five: the bar already folds its words when narrow (`fit_bar`). Under 760 px one view shows at a time, as elsewhere. Every action is a
button first; a slash command may follow as an alias. State is said in words and shape, never in colour alone, and the network picture always has
the list beside it, which is also the way in for the keyboard and a screen reader.

## The four roles

A role is a short set of rules, one typed reply and a list of what it may be shown. All four use the one loaded local model. They are not processes
and do not talk to each other: what one leaves behind is a row in `lab.db` that the owner has seen.

| Role | Does | Is shown | May propose | The core owns | The avatar owns |
|---|---|---|---|---|---|
| **Coordinator** | Suggests objectives and which role fits each | The goal and wants, the objectives and their states, counts of findings. **Never evidence or text taken from it** | Objectives, as a draft | The draft, the plan's rules (`objectives.check`), the check that no evidence text is in it | The draft to read, accept or discard, as the Plan tab does |
| **Analyst** | Says what the evidence shows, and what speaks against it | The evidence the owner chose, with line numbers, and the assets it concerns | Findings, each with citations | Which lines are sent, every check of a citation | The proposal beside its lines; Keep, Edit, Discard |
| **Defender** | Recommends a mitigation and a check that would show it works | One finding and its cited lines | A remediation and steps for the owner to carry out | That it attaches to that finding and changes nothing else | The recommendation, Accept, and the form to record a check |
| **Mentor** | Explains the idea behind a finding and asks a question | One finding the owner has reviewed | An explanation, questions, and a lesson to make | What may go into a lesson, and the hand-over to Teaching | The text, the owner's answer, "Make a lesson of this" |

A mitigation is text. ABEL never applies it, and the Defender's steps are never offered as something to run.

**Roles are not coding agents.** An objective for a lab role must not be handed to Claude Code or Codex by mistake, because a hand-off sends text to the
agent's maker. The plan can already say this: an objective whose `agent` is `Analyst` is refused for every coding agent by `handoff._kind_why`
("O5 is for Analyst."). So no change to the plan's table is needed. The role names must not be allowed as names in `agents.toml`.

## What is stored

`$XDG_STATE_HOME/abel/lab.db`, made with `private.private_file` (mode 600, never through a link), `secure_delete` and `foreign_keys` on, every change one
transaction: the same way as `DeskStore`. The folder is on the built-in denylist (`.local/state/abel`), so ABEL's file tools cannot read it, and a
protected agent's sandbox (`guest.mounts`) does not contain it.

| Table | Holds |
|---|---|
| `assets` | Machines, services and networks: kind, name, address, the owner's note, where it came from |
| `links` | Two assets and how they relate (runs on, is in, talks to) |
| `evidence` | Title, kind (log, configuration, report, later monitoring), the stored text, its SHA-256, line count, how many secrets were blanked, when |
| `sessions` | Role, objective key and the plan's revision then, state, stage, model, token counts, times, why it stopped |
| `session_inputs` | Exactly which evidence, line ranges and findings the session was given |
| `turns` | Each finished turn: its number and the checked reply |
| `findings` | Claim, asset, severity, confidence and its reason, what speaks against it, remediation, state, status, revision |
| `citations` | Evidence, first and last line, the role of the citation (supports, speaks against). **No copy of the quote** |
| `checks` | The owner's manual checks, only ever added to: method, result, note, the finding's revision it was made on |

### Isolation between projects

1. Every table has `project`, and its key is `(project, id)`. A reference carries both columns, so SQLite itself refuses a citation, link or session
   that joins two projects. This does not depend on a query remembering its `WHERE`.
2. The store has no function that takes an id without a project. One in another project answers `not_found`, the same as one that never existed.
3. A session may cite only what stands in its own `session_inputs`, not everything in its project.
4. `Desk.project_forget` forgets the lab too. They are two files, so the lab's rows go first; anything left by a crash is removed at the next start
   by comparing with the desk's list. The question before it must name what goes: evidence, findings and sessions.

### Evidence

- **In:** pasted text, or a file through `Policy.check_read` and the limits in the style of `material.read_file`. PDF reports go through the existing
  `pdftotext` path. Logs and configurations need a wider list of endings than a course's material; that list is the lab's, not the courses'.
- **The preview comes before the save.** It shows the text as it would be stored, with everything `outgoing.blank_secrets` matched already replaced, and
  how many places that was. Only that replaced text waits for the owner's "Keep"; the original is never stored.
- **That is a net with holes, and the window must say so.** It knows the shapes of keys and tokens and `password = value` where the value has letters
  *and* digits. It does not know user names, addresses, host names, or a password written any other way. Redacting is the owner's job; this catches slips.
- **It does not change afterwards.** Corrected text is new evidence. The hash is of the stored text, and is checked when it is read for a session or a report.
- **Deleting is real.** The text goes; findings that cited it say "evidence deleted", lose "confirmed" and go back to being a hypothesis.
- **A paste has a size the socket decides.** A line on the desk's connection may have 72 KB (`terminal_stream.MAX_LINE`), and a longer one closes the
  connection. JSON can double the length, so the avatar measures the encoded line before it sends, and offers the file chooser for what is larger.

### A finding

Three things are kept apart, because mixing them is how a guess becomes a fact:

| | Values | Who sets it |
|---|---|---|
| **State** | proposed, hypothesis, confirmed, refuted | A model can only make *proposed*. "Keep" makes it a hypothesis. Only a manual check by the owner confirms or refutes |
| **Confidence** | low, medium, high, with the reason in words | Proposed by the Analyst, the owner may change it. High confidence is still a hypothesis |
| **Status** | open, being fixed, fixed, risk accepted | The owner. "Fixed" needs a check whose result is *fixed*; not being able to reproduce it is *inconclusive* |

Severity is a word with a reason (informational to critical). No number is asked of a model. A changed claim, asset or citation raises the finding's
revision, and a confirmation made on an older revision no longer counts: the finding is a hypothesis again until it is checked anew.

### A citation

The core numbers the lines it sends (`E3:120| …`). The Analyst returns the evidence, the first and last line, and the quote. The core then checks:

1. the evidence is one this session was given, and so one of this project;
2. the lines are inside the range that was sent;
3. the quote stands, character for character, inside those lines of the stored text.

One failure refuses the whole finding, not only the citation. The model is told which check failed and asked once more. What fails twice is counted and shown
("2 were refused: their quotes are not in the log") and not kept. The quote is then thrown away, and what the window shows is read from the evidence
itself. **This proves that the words are there, not that they mean what the claim says.** That judgement is the manual check.

## Sessions and context

```
            start             turn ends, nothing left
 queued ─────────▶ running ───────────────────────────▶ review ──▶ closed
    │               │   ▲                               (owner reads the proposals)
    │         pause │   │ resume
    │               ▼   │
    └──────────▶ paused ◀── the core stopped, the game began, the model went away
 cancel, from any of these ──▶ cancelled
```

- **One lane.** At most one lab session runs in the whole core. Others wait, in order.
- **There is no shared lane today, and this matters.** The chat, lessons, course plans, plan drafts and the composer each look only after themselves, and
  could reach the model server at the same moment. The lab must not add a sixth. It should begin a turn only when none of them is working, and
  the owner's chat goes first. Whether to build one small shared gate for all of them is question 5.
- **Fresh context.** Each turn's messages are built from nothing: the role's rules, the objective, the chosen rows. No chat history, memory, persona, course or
  other session. One that has to continue gets the *checked replies* of its earlier turns, not its own prose.
- **Fixed sizes.** The starting budget is a lesson's: 24,000 characters of evidence a turn (`teaching.STEP_CHARS`). Longer evidence is read in windows, one
  turn each. A log that does not fit is never cut without a word: the session says which lines were read. The real number is to be measured, since a
  long prompt takes video memory and time even where the model allows 262,144 tokens.
- **Pause** stops a reply that is being written and drops it; finished turns stay. Resume repeats that turn from the saved inputs. A half-written
  reply is never stored. The stop uses the way drafts are stopped now (an exception out of `chat_long`'s `on_piece`).
- **After a restart** a session that was running is paused, with the reason. It never goes on by itself.
- **Resource use** is what is known already: the memory figures in `status` and the token counts of each `ChatReply`.

**Local only.** A session starts only on a brain whose `location` is `local`. The core keeps that brain's client for the session and checks before each turn
that it is still local and that rest mode is off. If either fails the session pauses and says so. There is no setting, card or retry that leads to a cloud
brain. `brains.is_this_machine` already refuses to call an address local that is not loopback.

One detail of `drafting.py` is **not** to be copied: `Drafts._work` reads `agent.llm` anew for each attempt, after checking once at the start that the brain is local.
From reading the code (not tried), switching brains in between could send the second attempt elsewhere. `teaching.py` holds the client and checks again every round.

## Trust

| What | Treated as | So |
|---|---|---|
| Imported text, names in it | Hostile data | Marked as data in the prompt; shown as plain text, never as markup; a role that obeys it can only write a bad proposal |
| A model's reply | Unchecked input | Validated with a strict Pydantic model (`extra="forbid"`), limits on every field; wrong twice is an error, never half a result |
| Text in a Markdown report | Could carry links, images or HTML | Escaped when it is written; evidence goes into fenced blocks whose fence it cannot close |
| Assets from a future connector | Claims of that system | Shown as a difference to accept, never written over the owner's own |

**Typed replies, not tools.** Each role has one reply schema, offered as a function as `drafting.TOOL` is, whose only effect is a proposal. It does not go into
`ToolRegistry`, so the chat's model has no way to the lab, as it has none to the desk. If a role later needs to ask for more lines, that is a real tool:
level `read`, a Pydantic model, tests with hostile input, and limited to the session's own inputs.

**The way out that is easy to miss: the plan.** A hand-off's brief is the objective's text plus the plan's goal and wants, and a coding agent's maker receives it.
Nothing in `lab.db` reaches `handoff.brief`, which is made from the plan alone and stays so. But text could travel there by way of a *title*: evidence
becomes a finding, a finding becomes an objective, the objective is handed over. Therefore:

- the Coordinator is given counts and ids of findings, never their words;
- a proposed objective that shares a longer run of characters with stored evidence is refused, with the reason;
- an objective made from a finding starts as "Look at finding F4", and what else it says is typed by the owner;
- the brief is still shown whole before it is sent, as now.

**The audit log** gets `lab_import`, `lab_session`, `lab_turn`, `lab_finding`, `lab_check`, `lab_export` and `lab_lesson`, with ids, counts, sizes, outcomes and seconds.
`AuditLog.log` strips only certain field names (`text`, `arguments`, `details`, `message`, `task`, `prompt`); a field called `title` or `quote` would be written
as it is. So the lab passes no words at all: no title, host name, address, file name or path, and no hash of evidence either, since a hash of a short text can be guessed.

## Reports

The core writes Markdown from the findings with a fixed template and no model: summary, scope, findings, recommendations, lessons learned, what was not
looked at. Hypotheses stand under a heading of their own and are never mixed with what was confirmed. A model may propose the summary's
wording; the owner accepts it like any other proposal. Files are written as `course_files._new_file` does: only where nothing of that name exists, never through a link.

**The portfolio option** replaces rather than hopes to recognise. The lab knows its own names: each asset's name and address becomes a steady stand-in
(`server-1`, `10.0.0.x` → `address-1`), then the known shapes (addresses, e-mail, MAC, keys) are replaced. Evidence lines are left out unless the owner adds one.
The preview shows what was replaced. It says plainly that this is a floor: a name nobody entered as an asset is not caught.

**A lesson from a finding.** With the owner's yes, a reviewed finding becomes a short Markdown text, given to `Courses.add` as a `material.Read` with
`local_only=True`. The course is then closed to a cloud teacher by the rule that exists (`teachers.check_material`), and measuring, lessons, practice
and records work as they are. The card shows the text first; raw evidence lines are not in it.

## What is reused

| For | Existing code | How |
|---|---|---|
| Plan | `objectives.py`: `Objectives`, `check`, `waits_for`, `status`; `drafting.py`: `Drafts`; `handoff.py`: `brief`, `card`, `hand` | As they are. The Coordinator's first plan is a draft with other rules, taken with `plan_accept`. Later ones open the objective's form, filled in |
| Project storage | `desk_store.py`: `DeskStore.projects`, `Project`; `Desk.project_forget`; `private.private_file` | The list of projects stays there. The lab keeps only the id |
| IPC | `desk_line.py`: `_Strict` messages, `_KINDS`, `DeskLine`; `ipc.IpcServer._second`; `avatar/src/desk_link.rs`, `protocol.rs` | New `lab_*` messages on the **desk's** connection, so a card in the conversation does not hold them up |
| Audit log | `audit.AuditLog.log`; `pages._LOG_FIELDS`, `_DESK_WORDS`, `_LOG_ICONS` | New event names and the fields Activity may show |
| Model | `llm.LocalLLM.chat_long`, `ChatReply`; `course_plans.loader`, `Watch`; `rest.RestMode` | Streaming, time limits, loading, stopping |
| Safety | `permissions.Policy.check_read`; `outgoing.find_secrets`, `blank_secrets` | Import |
| Teaching | `courses.Courses.new`, `add`; `material.Read`, `Section`; `teachers.check_material` | The lesson |
| Window | `plan_view.rs`, `lines_view.rs`, `desk_list.rs`, `sheet.rs`, `text.rs`, the window's CSS | Look, forms, focus |

**Not to be duplicated:** a list of projects; a plan, its objectives, dependencies or approvals; a planner; a socket or a server; a log; a settings file; a client for
the model; the permission engine; the secret patterns; a lesson engine; a theme. A later change that needs one of these extends the one that exists.

**New:** `lab_store.py` (the tables), `lab_rules.py` (citations, states, redaction for the portfolio; no model in it), `lab_roles.py` (rules and reply models), `lab.py`
(the sessions), `lab_report.py`, and in the avatar `lab.rs` (the data) and `lab_view.rs` (the tab).

### IPC in outline

Names to be settled in `docs/ipc-protocol.md` when they are built; the protocol number goes up then.

| Messages | Do |
|---|---|
| `lab_get`, `lab_assets_save` | one project's overview; its machines and links |
| `lab_import` (preview, then keep), `lab_evidence` (lines from to) | evidence, never whole unless it is short |
| `lab_session_start`, `_pause`, `_resume`, `_cancel` | sessions |
| `lab_finding_save`, `lab_finding_keep`, `lab_check_add` | findings, with the revision they were made on (`old_finding`, as `old_plan`) |
| `lab_report` (preview), `lab_export`, `lab_lesson` | what comes out |

`desk` gets one small entry a project, `lab: {stamp, open, running}`, as it has for the plan. The view asks again when the stamp moves. Evidence is never part of `desk`.

## Decepticon's patterns

Read: its documentation on agents, plan graph, files, knowledge graph, security controls, run controls, Blue Cell and redaction, and the matching
source (`types/engagement.py`, `tools/reporting/`, `tools/evidence/`, `middleware/`, `artifacts/models.py`, the verifier, reporter and forensic prompts). *Adopted*: the idea as it is, in
ABEL's own code. *Adapted*: the idea with another mechanism.

| Pattern in Decepticon | Decision | The ABEL reason |
|---|---|---|
| A fresh context for each objective; state on disk, not in the conversation | **Adopted** | It is what a small model needs, and it makes a session repeatable from saved inputs |
| Findings apart from raw evidence, pointing at it | **Adopted** | Evidence stays out of prompts, briefs and reports unless it is asked for |
| The strongest case against a finding is a required field; low confidence needs a reason (`finding_epistemics.py`) | **Adopted** | Cheap to ask of a local model that gets facts wrong, and good teaching |
| Checks are only added to; "could not reproduce" is never "fixed" (`retest.py`) | **Adopted** | The honest reading of a manual check |
| A verdict is tied to a revision of the claim (`artifacts/models.py`) | **Adopted** | The plan's revisions already work like this: an old yes does not cover new words |
| Specialist roles: an orchestrator and well over a dozen specialists, most by phase of an attack | **Adapted** | Four defensive roles, one model, one after another. Attack phases have no place here |
| A verifier independent of the finder | **Adapted** | With one model the second opinion is the same opinion. The core checks the citation, the owner checks the claim |
| Evidence references validated without trusting the author (`evidence_contract.py`) | **Adapted** | Theirs shows that a file exists. A line and a quote can be checked exactly, so ABEL does that |
| SHA-256 and a hash chain with a key over evidence (`_chain.py`) | **Adapted** | A plain hash finds damage. A chain proves something to a third party only if the key is elsewhere, and here one person owns all of it |
| Untrusted output in an envelope with a risk score (`untrusted_output.py`) | **Adapted** | Data is marked as data, as ABEL does now. The score is left out: a "low" invites trust, and safety comes from the missing tools |
| Plan as a graph with revisions, ready objectives and facts that can be withdrawn | **Adapted** | `objectives.py` has the graph, revisions and readiness. From the withdrawn facts comes one rule: deleted evidence un-confirms its findings |
| Result kept apart from status ("no finding" is a result) | **Adapted** | Kept on the lab session, so that the plan's table does not change |
| Step budget that ends with an answer instead of a crash (`step_budget.py`) | **Adapted** | A fixed number of windows and one retry, counted by the core. There is no open loop to limit |
| Large output spilled to a file, with a short preview (`output_bounds.py`) | **Adapted** | Evidence is in the store from the start; the model is sent windows with line numbers |
| Pause, resume and saved conversations | **Adapted** | Rows in SQLite and turns that can be repeated, without a checkpoint library |
| An event log of summaries for each engagement | **Adapted** | `turns` and `sessions` are the history. Theirs goes on when the log fails; ABEL's audit log refuses to act, and that stays |
| Human approval for risky actions, off by default (`hitl.py`) | **Adapted** | Always on and not a setting. It is about keeping and confirming, since there are no risky actions |
| Scope written by the operator and read-only to agents (rules of engagement) | **Adapted** | The scope is the project and the evidence chosen for the session. There is no target to authorise |
| Redaction from declared names first, patterns second, called a floor | **Adapted** | The portfolio option, with the lab's assets as the declared names. No second pass by a model in the cloud |
| Typed graph of hosts, services and findings | **Adapted** | Two SQLite tables for assets and links. Attack paths and credentials are not among the kinds |
| Forensic role: analysis only, on copies, a hash first | **Adapted** | Part of the Analyst |
| Methods loaded on demand from skill files | **Adapted**, later | Four short texts are enough now. With local search, a lab's own notes could fill the role |
| A cell that watches live sensors (Blue Cell, now the separate AutoBot) | **Rejected** for now | Something always on, with its own collectors. Read-only connectors come first |
| Attack, defend, attack again (Offensive Vaccine; planned there too) | **Rejected** | Autonomous offensive action. The defensive half remains: a mitigation, then the owner's own check |
| Shell in a Kali sandbox, command and control, exploits, credential stores | **Rejected** | Principle 1 and the goal of this tab |
| Neo4j, PostgreSQL, LiteLLM, LangGraph, Docker Compose | **Rejected** | Services that are always on, for a few hundred rows on one machine |
| Chain of fallback models across providers | **Rejected** | Lab data stays local. No model means "paused", not "somewhere else" |
| A model that judges whether two findings are the same (`finding_dedupe.py`) | **Rejected** for now | Same asset and overlapping lines can be shown as "perhaps the same" by a fixed rule |
| CVSS scores | **Rejected** for now | A log rarely supports the metrics. A word with a reason is more honest |
| Telemetry, opt-in | **Rejected** | Nothing about a lab leaves the machine |
| Parallel specialists | **Rejected** | One model in video memory |

## Room for what comes later

None of this is designed here, only kept possible. Each needs its own note and approval. A connection to another machine is also a change to the present
scope (one desktop) and to principle 3, which allows network access only as a specific typed action.

| Later | What this design leaves ready | What it would have to settle |
|---|---|---|
| **Proxmox** | `assets` say where they came from; a connector offers a difference to accept | One read-only typed action, to one address the owner set, with a token that can only read, sealed as `keys.py` does. No start, stop or snapshot |
| **Zabbix** | `monitoring` as a kind of evidence | Asked for on a click, for a time window, stored as a dated snapshot so that a citation stays true. No polling at first |
| **Network topology** | `assets` and `links` are the only source; the picture is drawn from them | Which drawing to reuse, the size at which a list is better, and that the model never works out the layout |
| **Local search (RAG)** | Evidence is in lines with ids, so what is found can be cited | SQLite's own full-text search (FTS5) first, for each project: no new model in memory. Embeddings only if that proves too weak, measured beside the loaded model. **Reference texts are never evidence:** a passage from a book may explain a finding and cannot support it |

The rule for every connector: it brings in evidence or suggests assets, through the same preview, limits and redaction as a paste, and no role can call it.

## What must be tested

| Property | Test |
|---|---|
| Projects are apart | Another project's evidence, finding, session and asset are refused by the store *and* by SQLite's own constraint |
| Citations hold | Unknown evidence, evidence not given to the session, lines outside the window, a quote changed by one character, a quote across the wrong lines |
| Offline and local | No server: a paused session and a plain message. Brain switched to a cloud one during a session: paused, and a fake cloud client that counts calls has none |
| Restart | The core is stopped in a turn: finished turns and findings are there, the session is paused, nothing starts |
| Plan unchanged | The existing plan, draft and hand-off tests pass as they are, and `brief` gives the same bytes with and without lab data |
| Nothing leaks | A marker string in the evidence is in no audit line, no `desk` message, no brief and no portfolio report |
| Hostile import | A log with instructions, control characters, Markdown, HTML, a fence, very long lines and broken UTF-8 |
| Confirmed means confirmed | No reply of a model can set it; editing the claim or deleting the evidence takes it away |

Models are stand-ins in all of these. How well the local model really finds and cites is a separate measurement, in the way of `evaluation.py`, and should come before more than the first workflow is built on it.

**The first workflow** goes through every layer once and needs no PDF, connector or lesson. Questions 3, 5 and 6 concern it and should be answered before it is built: choose a project, paste a log, see the preview, keep it, run the Analyst
over it, read one finding beside its lines, keep it, restart, find it there.

## Risks

- **The model may cite badly.** If exact quotes fail often, the remedy is shorter windows or letting it choose lines only, not a looser check.
- **A citation looks like proof.** The window has to say "the lines exist" and "you checked it" in two clearly different ways.
- **`lab.db` is as private as the disk.** Mode 600 keeps other users out, not a program that runs as the owner. It is not encrypted.
- **Two stores can drift apart.** Only the project's id is shared, and the start-up comparison covers it.
- **`app_window.rs` and `chat.rs` are large.** The tab should add a few lines there and keep the rest in its own files.

## Open questions for the owner

These are not answered here, and no later work should assume an answer.

1. **Which PDF library, and which PDF toolchain, may the avatar rely on?** Today the avatar has none, and the core only *reads* PDFs (`pdftotext`). Found on this machine:
   - *GTK's own print export, or Cairo's PDF surface, in the avatar.* Cairo 1.18.6 with PDF is installed, and `cairo-rs` is in `Cargo.lock` through GTK. Whether its PDF
     support has to be switched on as a feature was not checked, as the crate's source is not in the sandbox. The avatar would then produce a file's content.
   - *`groff` with `gropdf`, called by the core.* Both are installed (1.24.2). They are not named in `docs/setup.md` or in CI.
   - *A Python library in the core*, for example ReportLab. Not installed; a new dependency.
   - *Chromium without a window, Typst, Pandoc or WeasyPrint.* Chromium is installed but is no declared dependency; the other three are not installed.

   Which of these do you accept as a dependency? And if the avatar draws it, may the avatar write the file, or must it hand the bytes to the core? (It blocks the PDF export only. Markdown does not wait for it.)
2. **Is a copy of Decepticon wanted for offline reference?** It was reachable on 2026-12-19 over the network, and was read from a shallow clone in a temporary folder that will go.
   ABEL's repository holds no copy, so offline it is *not* reachable; only this note and the commit id remain. Is that enough, or do you want a pinned clone outside the repository?
3. **May the stored evidence be unencrypted?** The proposal is a private file (mode 600) like the chats and courses. Is that enough for your lab's logs, or should it be sealed with a key?
4. **What happens to evidence over time?** Kept until you delete it, or should old evidence ask to be deleted? Is there a size at which a project's lab is full?
5. **Should there be one shared gate for the local model?** It would order the chat, lessons, drafts and the lab, and it changes code that works today. Or should the lab alone step aside for the others?
6. **May a blanked secret be kept at all?** The proposal stores the text with the secret replaced and says how many there were. Would you rather have such an import refused, so that you redact it yourself?
7. **In which language are reports and the Mentor?** ABEL speaks English and courses may be in Portuguese. English only, or a choice for each report?
8. **What may a portfolio report show?** Only confirmed findings, or hypotheses too when marked? May it quote a line of evidence if you pick it by hand?
9. **Is `Analyst` as an objective's `agent` acceptable?** It stops coding agents from being given lab work without changing the plan, but the Plan tab's list of agents would have to offer the four roles.
10. **Which connector comes first, if any, and may ABEL reach another machine for it?** Proxmox and Zabbix both need your approval of a change to the scope and of a new kind of typed network action.
