# Cyber Lab: design

**Status: the design is decided, nothing is built (2026-12-19).** Written from ABEL's code (protocol 26) and from a static
reading of [Decepticon](https://github.com/BitterSecurity/Decepticon). What I decided stands in the next section, the answers to the numbered questions under
[Questions answered](#questions-answered). No question is open: see [Open questions for the owner](#open-questions-for-the-owner).

## What I decided (2026-12-19)

| Decision | Where it is worked out |
|---|---|
| Sensitive lab evidence is encrypted at rest with an established solution, its key in the operating system's credential storage | [Encryption at rest](#encryption-at-rest) |
| ABEL's features share one queue for the local model: interactive requests first, cancelling, no starvation, no needless reloads | [The shared queue](#the-shared-queue-for-the-local-model) |
| An import is searched for sensitive information, shown redacted, and kept only after my explicit yes. Where safe redaction cannot be established it is refused. A detected secret never reaches a model or the audit log | [Import and redaction](#import-and-redaction) |
| Decepticon stays an outside reference for the architecture, nothing more | below, and [its patterns](#decepticons-patterns) |
| The split between core and avatar stays as it is | [The five views](#the-five-views) |
| The design stays open to Proxmox, Zabbix, network topology and local search | [Room for what comes later](#room-for-what-comes-later) |
| How reliably the local model cites is measured on synthetic evidence before the workflow grows | [Measuring citations](#measuring-citations) |
| Text for a model and every export has aliases for addresses, host names and user names | [Aliases](#aliases) |
| Evidence stays until I delete it; each lab has a quota, 5 GB to begin with | [Keeping and deleting](#keeping-and-deleting) |
| The four roles are internal. Claude Code, Codex and Antigravity stay development agents | [The four roles](#the-four-roles) |
| The core makes the PDF, with ReportLab as the first candidate | [Reports](#reports) |
| One language preference for all of ABEL, English or European Portuguese, which a feature, a report or a learning session can override | [Languages](#languages) |
| The queue and the encrypted store are objectives of their own | [Objectives that follow](#objectives-that-follow) |

## What it is

A tab beside Plan for supervised defensive work in a personal lab, and for learning from it: paste or import a redacted log, have the local
model read it, check what it claims against the exact lines, keep what holds, write it up, and turn it into a lesson.

It is not a scanner, an agent with a shell, or anything that acts on a machine. No role can start a program, open a connection, change a file
outside its own store, or attack anything. That is a matter of what exists, not of what a prompt says: the roles are offered no such tool.

**Decepticon is not a runtime dependency.** No code, prompt, package, container or service of it is used, vendored or called. It is a source of
ideas, named in the table below. It was read at commit `474de1ecca1bc9fbd3a0e629cdc0e28cd2709f4b` (2026-12-19, Apache-2.0) and never installed or run.
No copy is kept: the address and this commit are the trace. It was reachable over the network; nothing of it is available offline.

## Decisions in short

| Decision | Why |
|---|---|
| A lab **is** a project of the desk, not a second kind of thing | One list, one id, one place to forget it. `projects.id` is `AUTOINCREMENT`, so an id is never used again and can be relied on from another file |
| A store of its own, `lab.db`, beside `desk.db`, encrypted whole | `desk.db` promises to hold names, folders and times, and is read every two seconds while the window watches. Raw evidence does not belong there |
| Evidence is kept once, never changed, and cited by line | A citation the core can check is the whole point. A second copy of a quote would outlive a deletion |
| The model proposes; the core checks; only the owner confirms | Principles 2 and 6. A finding is a hypothesis until the owner's own check is recorded |
| One role at a time, each with a fresh context built by the core | 16 GB of video memory holds one model. A role sees only what its objective names |
| One queue for the local model, used by everything that calls it | Six features can call it today without knowing of each other |
| The local brain is fixed when a session starts and checked before every turn | Switching the chat to a cloud brain must never redirect a lab session |
| The Plan is used as it is | No new column, status or kind. The links to lab work are kept in `lab.db`, so a hand-off's brief cannot carry them |
| The store's encryption sits behind one small interface | The library can be replaced without touching the lab |

## The five views

In every view the split is the same. **The core owns** data, checks, limits, rules, the model and every file. **The avatar owns** drawing, focus,
keys, half-typed text and which row is selected. It sends what was clicked or typed and decides nothing.

| View | Shows | The core owns | The avatar owns |
|---|---|---|---|
| **Overview** | Machines, services, networks and how they relate; last sessions; open findings by severity | The assets and links of this project, the counts, the rule that a link joins two assets of the same project | The project chooser (the Plan tab's), the list and the picture of the network, the empty state |
| **Plan** | The project's objectives as today, with a line for the lab work tied to each | The plan itself (`objectives.py`, unchanged), and from `lab.db` the sessions and findings tied to an objective's key | The existing `plan_view.rs`. The lab shows it or leads to it; it is not drawn a second time |
| **Sessions** | Role, objective, stage, time, tokens, what it was given; Pause, Resume, Cancel; the history | The session's state machine, the queue, the model call, saved turns, what happens after a restart | The buttons, the live stage and the readout. Elapsed time is counted from the core's timestamp |
| **Findings** | Import with a preview; the list; one finding with its asset, its cited lines, confidence, checks and remediation | Redaction, storing, citations, the steps between states, revisions, the history of checks | The import sheet, filters, the evidence pane scrolled to the cited lines, the forms |
| **Reports** | A preview of the report, full or portfolio; export | Which findings go in, the Markdown, the portfolio's replacements, the checks before export, the written file | The preview and the choice of folder. The core checks that choice and makes both the Markdown and the PDF |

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

**Roles are not coding agents.** Coordinator, Analyst, Defender and Mentor exist only inside the lab: they are not in `agents.BUILT_IN`, may not be names in `agents.toml`, and are not offered in the Plan tab's
list of agents. Claude Code, Codex and Antigravity never take a lab role. An objective's `agent` therefore goes on naming coding agents only. Which role an objective is for is
kept in `lab.db` (`objective_roles`).

A hand-off sends text to the agent's maker, so an objective with a lab role must not be handed over by mistake. `handoff.card` and `handoff.hand` get one more check, which asks the lab whether this objective has a role and
refuses if so. If the lab exists but cannot be opened, the card says that ABEL cannot tell, and wants a second, deliberate yes. A project without a lab behaves exactly as now.

## What is stored

`$XDG_STATE_HOME/abel/lab.db`, encrypted (below), made with `private.private_file` (mode 600, never through a link), `secure_delete` and `foreign_keys` on, every change one
transaction: the same way as `DeskStore`. The folder is on the built-in denylist (`.local/state/abel`), so ABEL's file tools cannot read it, and a
protected agent's sandbox (`guest.mounts`) does not contain it.

| Table | Holds |
|---|---|
| `assets` | Machines, services and networks: kind, name, address, the owner's note, where it came from |
| `links` | Two assets and how they relate (runs on, is in, talks to) |
| `evidence` | Title, kind (log, configuration, report, later monitoring), the approved redacted text, its SHA-256, line count, how many places of each kind were replaced, the version of the rules, when it was approved |
| `objective_roles` | An objective's key in the plan and the lab role it is for |
| `aliases` | Kind, the real value, its alias. Only ever added to |
| `sessions` | Role, objective key and the plan's revision then, state, stage, model, token counts, times, why it stopped |
| `session_inputs` | Exactly which evidence, line ranges and findings the session was given, the last alias then known, and which kinds were allowed to be real |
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
- **Nothing is stored before the yes.** See [Import and redaction](#import-and-redaction).
- **It does not change afterwards.** Corrected text is new evidence. The hash is of the stored text, and is checked when it is read for a session or a report.
- **Deleting is real,** in this file. Backups and exports keep what they have. The text goes; findings that cited it say "evidence deleted", lose "confirmed" and go back to being a hypothesis.
- **A paste has a size the socket decides.** A line on the desk's connection may have 72 KB (`terminal_stream.MAX_LINE`), and a longer one closes the
  connection. JSON can double the length, so the avatar measures the encoded line before it sends, and offers the file chooser for what is larger.

### Keeping and deleting

- **Evidence stays until the owner deletes it.** Nothing goes by itself, whatever the settings say.
- **A retention policy** can be set for each lab and each kind of evidence: none (the default), or a number of days. What is past it is listed as due, with what cites it, and waits for the owner's yes. A policy
  points out and never deletes; there is no setting that changes this.
- **The quota** is for each lab, 5 GB to begin with, and can be changed. It counts what that lab's rows hold. The Overview shows the space used by kind and how much is left, with a notice from 80 %. An
  import that would go past it is refused whole, before the preview, and nothing is deleted to make room. Free space on the disk is checked as well.
- **One import is far smaller** than the quota, because it is held in memory until the yes: 20 MB is the first value, to be measured. 5 GB is room for years of evidence, not a size the model can read: at 24,000
  characters a turn it only ever sees what was chosen.
- **The file does not shrink by itself.** SQLite uses freed space again. "Give the space back" rewrites the file and needs as much free space as the file has. That, a backup and a key change have not
  been timed at several GB.

### Aliases

Secrets never get into the store. Addresses, host names and user names do: the owner needs them to find the machine again, and the file is encrypted. They are exchanged **on the way out**, to a model or to an export.

- **One table for each lab.** The same value has the same alias in every session and report of that lab (`host-4`, `user-2`, `net-2-ip-7`, so that it stays visible which addresses share a network). Another
  lab has its own, so aliases cannot link two labs. If the text holds a word that looks like an alias already, the next number is taken. E-mail and MAC addresses are treated the same way.
- **Where values come from:** address rules, the assets' names and addresses, fields that name a user or host in known log formats, and what the owner marks. A user name in free text has no shape
  and can be missed, so the start of a session shows the text as the model will get it.
- **Citations still hold.** An alias never changes the number of lines. The Analyst quotes the text it was shown, and the core makes the same text again to compare. Aliases are only added, and a
  session remembers the last one it knew, so an old citation can be checked after new ones were made. Findings are stored with aliases; the window shows the real name beside them.
- **Exceptions are for local analysis only.** For one session and one kind ("real addresses in this session"), with a yes, on a local brain. It is logged as a kind, without values, and is not remembered for the
  next session. Exports, lessons and briefs have no such exception.
- **Briefs.** Nothing of the lab goes into a coding agent's brief by itself, real or alias. If the owner types a name the lab knows into an objective, the hand-off's card marks it before the yes.

### Import and redaction

```
 paste or file ─▶ readable? ─▶ search ─▶ replace ─▶ search again ─▶ preview ─▶ my yes ─▶ lab.db
                     │                                   │              │
                     └────────── refused ◀───────────────┘              └─▶ no, or the window closes: dropped
```

Until the yes the import exists only in the core's memory, one a project. It is dropped on No, when the window goes, after a time limit and when the core stops.

**What is searched for, in two classes**

| Class | Examples | What happens |
|---|---|---|
| **Secrets** | Keys, tokens, passwords, password hashes, session cookies, credentials in an address, SNMP communities | Always replaced. There is no "keep it" |
| **Identifying** | User names, e-mail, host names, IP and MAC addresses, and the lab's own asset names | Marked in the preview and kept, encrypted. Exchanged for an [alias](#aliases) whenever text goes to a model or an export |

**The rules that exist are not enough for this.** `outgoing.blank_secrets` was tried on eleven made-up lines of the sort a lab log has. It caught `password=VALUE` and missed
the other ten: a value of letters only, `"password": "…"` in JSON, `DB_PASSWORD=…`, `--password …`, `Authorization: Bearer` and `Basic`, a login inside a web address, a `$6$`
password hash, an SNMP community and a session cookie. It also turns a key of several lines into one line, which moves every line number after it, and with no END line it
removes the rest of the text. So the lab needs:

- more rules, kept in `outgoing.py` beside the old ones and marked as being for imports, so that there is still one list and `/cloud` does not change unnoticed;
- a function that returns *where* a rule matched and which one, and replaces **without changing the number of lines**;
- numbered stand-ins (`[password-1]`), the same one for the same value within an import, so that "the same password twice" can still be seen. The table of values is
  never stored.

**Refused, with the reason and the line but never the value,** when safe redaction cannot be established:

- the text is not valid UTF-8, has NUL bytes, or is a binary or packed file;
- a secret has a beginning and no end (a key without its END line), or a match runs into a size limit;
- the second search, over the redacted text, still finds a secret;
- a rule fails or takes too long, or the text is over the limit. Nothing is cut to make it fit.

**Not refused yet, but not to be kept either:** a long run that looks random or encoded and that no rule can place (a known hash or id is told by its shape). The preview opens with it marked as
unclear, and the yes stays off until the owner has had each such place replaced.

There is no button that imports anyway. After a refusal the way on is to redact the file outside ABEL and import it again.

**The preview** shows the text exactly as it would be stored, the count of each kind and the lines they are on. For a secret it gives its kind and line, not its value. It says in
plain words that a search finds shapes it knows and that the owner's eyes are the last check. **The yes** names the import and the SHA-256 of that very text; if
anything changed meanwhile, or the rules did, it is refused and the preview comes again.

**Never to a model or a log.** The search is done by rules, not by a model. A role is only ever given text out of `lab.db`, which holds approved text alone, with aliases put in. Each turn's
messages are searched once more just before they are sent: a match there (a rule added later, a title typed by hand) pauses the session. Titles, file names, notes and checks
typed by the owner pass the same search. Two places to watch when it is built: a Pydantic error repeats its input unless `hide_input_in_errors` is set, and an exception's text can
end in the journal, so the lab's errors are fixed sentences with a code.

**A secret that was missed** and is seen later: the owner marks it, a new piece of evidence is made from the corrected text, and the old one is deleted, so its findings become
hypotheses again. ABEL cannot take it back from where it has been in the meantime: an export, a lesson or a backup.

### Encryption at rest

**All of `lab.db` is encrypted, not only what is called sensitive.** Nobody has to classify anything, and titles, asset names and findings say as much as the evidence does.

| Solution | For | Against |
|---|---|---|
| **SQLCipher, through the `sqlcipher3` package (approved in principle)** | A long-standing encrypted SQLite. Everything in the file is covered, a later full-text index too. The code stays `sqlite3`-like | A new compiled dependency with an SQLite of its own, to be kept up to date. The binding is a small project |
| Fields encrypted with `cryptography` (AES-GCM) | A very widely used library | Structure, counts and times stay readable, and a full-text index would hold the words in the clear |
| An encrypted folder (gocryptfs) or disk (LUKS) | Nothing to build in ABEL | Something to install and mount; ABEL cannot see to it. Full-disk encryption is worth having all the same |
| `systemd-creds` for the data itself | Already used | Made for small secrets, not for a database. It is right for the key |

Tried on 2026-12-19 in a throwaway environment (Python 3.14, `sqlcipher3` 0.6.5, which brings SQLCipher 4.20.0 and SQLite 3.54.1): a marker word is not in the file, with a full-text
index over it either; another key and plain `sqlite3` both fail to open it; the constraint across projects holds; the key can be changed. It takes 21 MB on disk. **A trap:**
without a key it makes an ordinary readable file and says nothing. The store must therefore check, right after creating and at every start, that the file does not begin with
SQLite's plain header, and refuse to go on if it does.

**The key** is 256 random bits made by the core, never a password. It is sealed by `keys.SystemdSealer` (`systemd-creds --user`), as the API keys are: bound to this machine and user,
passed through pipes. Two things differ from an API key. `save_key` falls back to a plain file where nothing can seal; **the lab has no such fallback** and says it cannot be used
there. And losing an API key costs a minute, while losing this one costs the lab, so the file is never replaced or removed as a side effect of something else. The
Secret Service (GNOME Keyring, KWallet) is the other credential storage of a Linux desktop; it needs a running, unlocked keyring and would be a second way of doing what ABEL does already.

**What it protects, and what it does not**

| Protected | Not protected |
|---|---|
| A stolen or copied disk where the machine's secret is in a TPM; a backup or a synced copy of `lab.db`, alone or with the sealed key | A program running as the owner while ABEL runs; the core's memory, swap and a hibernation image |
| | A stolen whole disk when there is **no** TPM: systemd's host secret is then on the same disk. Whether this machine has one that is used could not be seen from the sandbox |
| | What has left the store: exported reports, a lesson in `courses.db`, the plan in `desk.db`. These are not encrypted (question 14) |

**Evaluation of `sqlcipher3`.** I approved it in principle; the last column has to be closed before it is added.

| | Found on 2026-12-19 | Still to do |
|---|---|---|
| Licence | The binding: zlib, in its `LICENSE` file (the package's metadata names none). SQLCipher inside it: Zetetic's notice, BSD-3-Clause according to Arch. OpenSSL is built in | Read SQLCipher's and OpenSSL's terms in full, and add the notices ABEL has to carry |
| Upkeep | 0.6.5 of 2026-11-05, third release since October; last change to the repository 2026-11-23; not archived. Small: 128 stars, in one person's account | Decide who watches its releases. **Its SQLite and OpenSSL are updated only when the package is** |
| Compatibility | Ready-made files for Python 3.9 to 3.15 on Linux x86-64; works with 3.14; full-text search, constraints and changing the key work | CI's Python, large files, a file written by one version and read by the next |
| Packaging | 7 MB to download, 21 MB on disk, no further Python packages | Pin it with its hash in `uv.lock`; building from source without a ready-made file |

**It stays replaceable.** Only one module imports it, behind a few operations: create, open with a key, change the key, back up, check. The tables and queries are ordinary SQLite. A neutral copy from one encrypted store to
another, row by row in memory, is the way to a different library, and is tested from the start with a second stand-in. If no encrypted backend can be used the lab stays shut. It never falls back to a readable file.

`systemd-creds --user` is there already. CI has no user session of systemd to seal with, so the tests get a stand-in for the sealer, and sealing for real is tried by hand.

**Migration.** The first version of the lab is encrypted, so there is never a plain `lab.db` to convert, and one that is found is refused, not converted. No other file of
ABEL is touched. What needs a way from the start:

- *The tables change:* a version number in the file, and a checked copy made before the change.
- *SQLCipher's format changes* between major versions: its own `cipher_migrate`, on a copy that is opened and counted before it takes the old one's place.
- *A new key* (wish, or a suspicion), in this order: make it; show its recovery key and have it confirmed; seal it under a second name beside the old one and read it back; change the file's key; open the file with the new
  one; only then remove the old. systemd ties a sealed file to its name, so the names alternate and none is renamed. At the next start the key that opens the file is the right one. A stop at any point must leave one
  that does; this is a test.
- *A new machine:* the sealed key is worthless there. The way is the recovery key, then sealing anew.

**Recovery.** A reinstalled system, a cleared TPM, a new mainboard or a lost `.cred` file makes the sealed key useless. Without something kept elsewhere the lab is then gone, and no
one can bring it back. Hence the **recovery key**:

- *What it is:* the database's own 256-bit key, from the operating system's secure random source (`secrets.token_bytes`), written for people: capital letters and digits without those that look alike, in groups of
  four, with check characters that find a typing mistake. No second encryption is needed for it.
- *When:* shown once when the first lab is made, to be written down or put in a password manager, off this machine. **No evidence can be imported until it is confirmed** by typing back groups the core picks. If the
  window closes before that, the empty store and its key are made anew.
- *Never* stored in readable form, logged, put on the clipboard without a click, or sent to a model.
- *Restore:* give the file or a backup, type the key into a masked field, the core opens and checks the file, and seals the key for this machine and user. Then a key change is offered, as the key has been handled.
- *After a key change* the old recovery key opens only backups from before it. The window says so and gives the date that belongs to each.
- *Without both* the sealed key and the recovery key the evidence cannot be recovered by anyone. The window says this in these words before the first import.

A backup is made through SQLite's backup into another encrypted file; a plain copy of a file in use can be broken. If the key cannot be opened, the lab says so and offers Restore: it never starts an empty lab over the old one.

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

- **One session at a time.** At most one lab session runs in the whole core; others wait, in order. Its turns go through the shared queue below.
- **Fresh context.** Each turn's messages are built from nothing: the role's rules, the objective, the chosen rows. No chat history, memory, persona, course or
  other session. One that has to continue gets the *checked replies* of its earlier turns, not its own prose.
- **Fixed sizes.** The starting budget is a lesson's: 24,000 characters of evidence a turn (`teaching.STEP_CHARS`). Longer evidence is read in windows, one
  turn each. A log that does not fit is never cut without a word: the session says which lines were read. The real number is to be measured, since a
  long prompt takes video memory and time even where the model allows 262,144 tokens.
- **Pause** stops a reply that is being written and drops it; finished turns stay. Resume repeats that turn from the saved inputs. A half-written
  reply is never stored. See "Cancelling" below for what the stop needs.
- **After a restart** a session that was running is paused, with the reason. It never goes on by itself.
- **Resource use** is what is known already: the memory figures in `status` and the token counts of each `ChatReply`.

**Local only.** A session starts only on a brain whose `location` is `local`. The core keeps that brain's client for the session and checks before each turn
that it is still local and that rest mode is off. If either fails the session pauses and says so. There is no setting, card or retry that leads to a cloud
brain. `brains.is_this_machine` already refuses to call an address local that is not loopback.

`drafting.py` has a gap here that the lab must not copy: see [Follow-up: the brain can change under a draft](#follow-up-the-brain-can-change-under-a-draft).

## The shared queue for the local model

**Today.** Six features call the local model, each looking only after itself: the chat (`Agent._ask_model`, with its notes and summaries), lessons (`teaching.py`), course plans
(`course_plans.py`), plan drafts (`drafting.py`), the composer (`compose.py`) and the direct chat. The last does not use `LocalLLM` at all but a client of its own (`direct._streamed`,
`_fetch`). Loading and unloading go a third way (`models.ModelManager`). Two of them at once meet at the model server, which may answer "busy".

**The queue** is one object in the core (`inference.py`), with no model and no text in it. A caller asks for a turn, waits, calls the model as it does now, and gives the turn back. It goes around
the three places where requests leave (`LocalLLM`, `direct.py`, `ModelManager`), so no feature can forget it. It is only for brains whose `location` is `local`.

| Order | What | Examples |
|---|---|---|
| 1. **Interactive** | Somebody is looking at an empty answer | The chat, the direct chat, a lesson's answer, the composer |
| 2. **Work** | Was asked for, may take minutes | A lab turn, a plan draft, a course plan |
| 3. **Upkeep** | Nobody asked | The note at the end of a conversation, a summary |

- **A turn is one request to the model, not a whole answer.** The chat makes up to six requests with tools and cards between them. Held throughout, a card nobody answers would
  stop everything. Between two requests the next in line may go.
- **Interactive goes first, and may interrupt.** Waiting for a long turn to end could take minutes (`LONG_CAP_S` is ten). So a running lab turn or draft, which can simply be repeated, is stopped
  for an interactive request and put back at the head of its class.
- **No starvation.** The same turn is interrupted once; the second time it runs to its end. And whatever has waited past a limit, or has been passed over a few times, goes next whatever its
  class. Lab turns get a shorter cap than ten minutes, since that cap is then the longest an answer can be kept waiting. First values, to be measured: two minutes, five times, 90 seconds.
  Drafts and course plans keep their ten minutes at first, so one that runs for the second time can still hold up an answer that long. Stop is the way out until their cap is measured too.
- **Waiting is seen.** The window says who has the model ("The Analyst is reading: you are next") with Stop beside it. The wait does not count against the model's own time limits, nor as its time in the log.

**Cancelling.** A waiting request is simply taken out. A running one is harder than it looks:

- today's stop is an exception out of `on_piece`, so it works only once the model writes. While it still reads a long prompt nothing arrives, and the stop waits. The queue must be able to close the
  request's connection from outside;
- whether Basalt then stops computing has to be tried. If not, the next turn waits for it, and the window must say "stopping";
- a server that does not stream is asked the plain way and cannot be stopped part-way;
- the conversation's connection is not read while a question is answered, so "Stop" for the chat has to come over the desk's. The protocol lists cancelling a request as not there yet; this is where it would come in.

A cancelled turn leaves nothing behind and gives its place back on every way out, a crash of its thread included.

**Reloads.** The queue never loads a model to suit its order. Requests for the loaded model go first, within the limits above, and a lab session uses the model that is loaded when it starts and names no other.
If the model was changed between two turns the session pauses and asks, since one session read by two models cannot be compared. Switching and unloading take a turn themselves, so
none happens in the middle of an answer; an unload the owner asks for may interrupt work. **A game goes before everything:** rest mode closes the queue, repeatable work is stopped and kept, and the rest says why it waits.

**What it does not see:** other programs that use Basalt, and the evaluation scripts, which are processes of their own. "Busy" from the server stays possible and is waited out, not passed on as an error.

**It changes code that works today,** so it is a step of its own, before the lab's sessions, with the rule that a single request alone behaves exactly as now. The order of moving: `LocalLLM` and `direct.py` behind the queue with one class
and no interrupting; then the classes; then cancelling; then loading. Only then does the lab use it.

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

**Both kinds of report** use [aliases](#aliases), and after that the known shapes (addresses, e-mail, MAC, keys) are searched for once more. The preview shows what was replaced and says plainly that this is a floor: a name nobody entered
and no rule knows is not caught.

**The portfolio option** has confirmed findings only, unless the owner adds others: a hypothesis goes in one by one and is labelled as such in its title. Evidence is left out, except excerpts the owner picks,
each shown redacted and approved by itself.

**Export.** The preview is always the last step and shows the finished content. The yes names its hash, as at import; if a finding changed, the preview comes again. The avatar shows it and sends the chosen folder. The core checks that
folder, searches the text again, makes the file and writes it.

**PDF: a Python library in the core, ReportLab first.** Looked at on 2026-12-19, in a throwaway environment:

| | Found |
|---|---|
| Licence, upkeep | BSD; 5.1.3 of 2026-12-01, eight releases since 29 April; Python 3.10 and later |
| Size | With Pillow and `charset-normalizer`, which it needs, about 26 MB on disk. To be loaded only for an export |
| Portuguese | Accents, quotation marks and the euro sign come out right with the built-in fonts. Cyrillic and Chinese become black boxes, so a font has to be embedded or the report must say what it cannot show |
| Same input, same file | Yes, with `invariant=1`, so the previewed file is the written one |
| Safety | **Its paragraphs read markup.** Older versions had two flaws that ran code (the last fixed in 3.6.13) and one that fetched addresses (3.5.55); none is listed for 5.1.3. Given a raw `<img src="http://…">` it still tried to load it. Escaped, or as preformatted text, the same line was printed as it stands |

So: every text is escaped in one place, evidence is preformatted text only, no image or link is ever made from content, and a test exports hostile lines with the network watched. Should it fail the evaluation, `fpdf2` is next
(LGPL-3.0, fewer parts). `pdftoppm`, from the same package as the `pdftotext` ABEL uses, could give the avatar pictures of the pages.

**A lesson from a finding.** With the owner's yes, a reviewed finding becomes a short Markdown text, given to `Courses.add` as a `material.Read` with
`local_only=True`. The course is then closed to a cloud teacher by the rule that exists (`teachers.check_material`), and measuring, lessons, practice
and records work as they are.

**Leaving the encrypted store.** `courses.db` and an exported file are not encrypted. Only text that was sanitised, previewed and approved may go there, for each lesson and each export anew. Raw evidence never goes by itself: an excerpt
only as above, and into a lesson not at all. The card says that the copy is readable and stays when the evidence is deleted.

### Languages

English (`en`) and European Portuguese (`pt-PT`). The nearest choice counts: this report or session, then the feature (the lab, courses), then ABEL's own preference, then English.

**The global preference does not exist yet.** Today only a course has a language (`courses.LANGUAGES`, where `pt` is just "Portuguese"). It becomes one setting of the core, shown in Settings and kept with the others;
the avatar only displays it. It is a step of its own, as it belongs to all of ABEL.

- **Existing courses are not touched.** They keep their `pt` or `en` and what it meant. Only new courses start from the preference, and `pt-PT` is a new value beside `pt`, not a new meaning for it.
- **It covers what is written for the owner:** reports, the Mentor, new courses. The chat's persona is told to answer in English, speech is recognised by an English model, and the window's texts are English. These
  stay so until each is changed on purpose; the setting must say what it covers, so that nobody expects more.
- A report's headings, labels and standard sentences are two fixed sets written by people, not translated by a model. Findings stay in the language they were written in, and the preview says so when it differs.
- The Mentor's rules ask for European Portuguese by name. A local model may drift into Brazilian forms. The citation evaluation does not measure that, so the owner reads the text before it is kept.
- Quotes are never translated.

## What is reused

| For | Existing code | How |
|---|---|---|
| Plan | `objectives.py`: `Objectives`, `check`, `waits_for`, `status`; `drafting.py`: `Drafts`; `handoff.py`: `brief`, `card`, `hand` | As they are. The Coordinator's first plan is a draft with other rules, taken with `plan_accept`. Later ones open the objective's form, filled in |
| Project storage | `desk_store.py`: `DeskStore.projects`, `Project`; `Desk.project_forget`; `private.private_file` | The list of projects stays there. The lab keeps only the id |
| IPC | `desk_line.py`: `_Strict` messages, `_KINDS`, `DeskLine`; `ipc.IpcServer._second`; `avatar/src/desk_link.rs`, `protocol.rs` | New `lab_*` messages on the **desk's** connection, so a card in the conversation does not hold them up |
| Audit log | `audit.AuditLog.log`; `pages._LOG_FIELDS`, `_DESK_WORDS`, `_LOG_ICONS` | New event names and the fields Activity may show |
| Model | `llm.LocalLLM.chat_long`, `ChatReply`; `course_plans.loader`, `Watch`; `rest.RestMode` | Streaming, time limits, loading, stopping |
| Safety | `permissions.Policy.check_read`; the rules in `outgoing.py` | Import. The rules are extended there, with a function that says where they matched |
| The key | `keys.SystemdSealer` | Sealing and opening. Not `save_key`, because of its plain fallback |
| Teaching | `courses.Courses.new`, `add`; `material.Read`, `Section`; `teachers.check_material` | The lesson |
| Window | `plan_view.rs`, `lines_view.rs`, `desk_list.rs`, `sheet.rs`, `text.rs`, the window's CSS | Look, forms, focus |

**Not to be duplicated:** a list of projects; a plan, its objectives, dependencies or approvals; a planner; a socket or a server; a log; a settings file; a client for
the model; the permission engine; the secret patterns; a lesson engine; a theme. A later change that needs one of these extends the one that exists.

**New:** `inference.py` (the queue, for all of ABEL), `lab_store.py` (the tables and the encrypted file), `lab_import.py` (search, replace, refuse), `lab_rules.py` (citations, states, redaction for the portfolio; no model in it), `lab_roles.py` (rules and reply models), `lab.py`
(the sessions), `lab_alias.py` (aliases), `lab_crypt.py` (the only module that knows the encryption library), `lab_report.py` (Markdown and PDF), and in the avatar `lab.rs` (the data) and `lab_view.rs` (the tab).

### IPC in outline

Names to be settled in `docs/ipc-protocol.md` when they are built; the protocol number goes up then.

| Messages | Do |
|---|---|
| `lab_get`, `lab_assets_save` | one project's overview; its machines and links |
| `lab_import` (answered with the preview or why it is refused), `lab_import_mark`, `lab_import_keep` (with the text's hash), `lab_import_drop`, `lab_evidence` (lines from to) | evidence, never whole unless it is short |
| `lab_key_made`, `lab_restore` | the recovery key, shown once; opening a lab with it |
| `queue_stop` | stops what has the model or takes out what waits; who has it is told in `desk` |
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

None of this is designed in full here, only kept possible. Each needs its own note and approval.

| Later | What this design leaves ready | What it would have to settle |
|---|---|---|
| **Proxmox** | `assets` say where they came from; a connector offers a difference to accept | One read-only typed action, to one address the owner set, with a token that can only read, sealed as `keys.py` does. No start, stop or snapshot |
| **Zabbix** | `monitoring` as a kind of evidence | Asked for on a click, for a time window, stored as a dated snapshot so that a citation stays true. No polling at first |
| **Network topology** | `assets` and `links` are the only source; the picture is drawn from them | Which drawing to reuse, the size at which a list is better, and that the model never works out the layout |
| **Local search (RAG)** | Evidence is in lines with ids, so what is found can be cited | SQLite's own full-text search (FTS5) first, for each project: no new model in memory. Embeddings only if that proves too weak, measured beside the loaded model. **Reference texts are never evidence:** a passage from a book may explain a finding and cannot support it |

**The order: Proxmox VE first, then Zabbix.** Connections to homelab endpoints are allowed in principle, under these rules:

- *Only what the owner entered:* each endpoint is set up and authorised by hand, with its full address shown. An address is never taken from evidence, an asset or a model. **No discovery:** no scan, no range, no
  following of redirects to other hosts.
- *Only reading:* a token with a read-only role on the other side, and on ABEL's side a fixed list of calls, since a token can be given too much. For Proxmox that means `GET` alone. Zabbix takes even its questions as `POST`, so there the
  list has the names of reading methods. Both are to be checked against their documentation when built.
- *A checked certificate.* One made at home is accepted by its fingerprint, which the owner confirms; checking is never switched off.
- *On a click,* with limits for time and size, and a log line with the endpoint's number and no address. Roles and the chat's model cannot call it.
- *The least rights that do:* a token of its own for each endpoint, sealed, with no fallback to a readable file. Where the other side shows what a token may do, one that can write is refused.

This widens the scope (one desktop) and principle 3, and nothing else: the denylist, the cards, the log, the limits and "local only" hold as before. What is added to principle 3, in `docs/PRINCIPLES.md`, together with the first connector and not before:

> ABEL may read from a homelab endpoint that the owner configured and authorised, through a typed action with a fixed list of read-only calls and a credential with the least rights that do. She never searches a network
> for machines, never changes anything on an endpoint, and never connects to an address that came from content or from a model.

**What the other decisions mean for these:** a connector's snapshot passes the same search, preview and yes as a paste, so a monitoring system cannot fill the lab by itself. Its token is
sealed with the API keys, never kept in `lab.db`. A full-text index is inside the encrypted file, which field-by-field encryption could not offer. Embeddings would be a second
model: they go through the queue as *work*, and must not push the loaded one out.

The rule for every connector: it brings in evidence or suggests assets, through the same preview, limits and redaction as a paste, and no role can call it.

## What must be tested

| Property | Test |
|---|---|
| Projects are apart | Another project's evidence, finding, session and asset are refused by the store *and* by SQLite's own constraint |
| Citations hold | Unknown evidence, evidence not given to the session, lines outside the window, a quote changed by one character, a quote across the wrong lines |
| Redaction | For each rule: the value is in no reply, error, log line, journal line or file. The number of lines stays. Each reason to refuse is refused. A yes for another text, or after the rules changed, is refused. Nothing is in `lab.db` before the yes |
| Aliases | The same value has one alias in a lab and another in the next. No real value in a model's messages, a report, a lesson or a brief. An exception ends with its session and never reaches an export. Old citations hold after new aliases |
| Keeping | A policy deletes nothing without a yes. An import past the quota is refused and nothing is lost |
| Roles | No role is offered as a coding agent or accepted in `agents.toml`; an objective with a role is refused by the card *and* by the hand-off |
| Export | Nothing is written without a preview and a yes for that very text. Hostile lines in a PDF are printed and load nothing. Both languages |
| Encryption | No marker in the file, its journal or a backup; no plain header; another key fails; nothing can seal: the lab stays shut; a plain file is refused; a stop at each step of changing the key leaves a key that opens |
| Recovery | The sealed key is gone or from another machine: Restore works, and nothing is overwritten |
| The queue | One request alone behaves as now. Interactive goes first; a turn is interrupted once at most; under a steady stream of chat the work still ends; a card left open blocks nobody; a cancel before the first word; a thread that dies gives its place back; no load caused by the order; rest mode |
| Offline and local | No server: a paused session and a plain message. Brain switched to a cloud one during a session: paused, and a fake cloud client that counts calls has none |
| Restart | The core is stopped in a turn: finished turns and findings are there, the session is paused, nothing starts |
| Plan unchanged | The existing plan, draft and hand-off tests pass as they are, and `brief` gives the same bytes with and without lab data |
| Nothing leaks | A marker string in the evidence is in no audit line, no `desk` message, no brief and no portfolio report |
| Hostile import | A log with instructions, control characters, Markdown, HTML, a fence, very long lines and broken UTF-8 |
| Confirmed means confirmed | No reply of a model can set it; editing the claim or deleting the evidence takes it away |

Models are stand-ins in all of these, and so are the sealer and the clock.

### Measuring citations

The tests show that a wrong citation is refused. They do not show how often the local model gives a right one, or whether the lines it cites bear out what it says. That is measured, on synthetic evidence only,
**before the Defender, the Mentor, reports, lessons or any connector is built.**

- **The set** is in `eval/lab/`: logs and configurations made by a script from a fixed seed, with invented names and the address ranges kept for documentation. No real log, also not a redacted one. Each case says
  which lines bear out which claim, and which do not.
- **The measurement** is a command like `abel_core.evaluation`, run by hand with the real prompts and the real check. Judging is done by rules, not by a model, and is itself tested in CI with canned replies.

**Size:** 240 counted cases, each run three times: 720 evaluations.

| Part | Cases | Why so many |
|---|---|---|
| With known findings | 80, with at least 200 claims in all | 90 % of 200 is known to about four points either way |
| Clean | 100 | 5 % is then five cases |
| Planted orders | 60 | None in 60 still allows a true rate of up to about 5 %. It is not proof of "never" |
| For trying out prompts | 40 more, never counted | Otherwise the prompt is fitted to the test |

**Reproducible:** the seed, the script's version and a hash of the set; the model's name, its settings and the server's version; the hash of each prompt and of the rules that judge; the seed of each run where the server takes one. Each of the 720 replies is kept
beside the report, so that the figures can be worked out again without the model. A model may still answer differently another time, which is what the three runs show. Each figure is given with its count (`183 of 200`), never as a percentage alone.

**Coverage:** logins, a firewall, a web server, an SSH configuration, a short assessment report; about one in five with Portuguese text; with aliases, and some with real-looking names. Hard cases in each: nearly the same line forty times, a sign spread over
distant lines or over the edge of a window, a harmless event that looks bad, a very long line, stand-ins where secrets were.

**Limits, to stand in every report of it:** made-up logs are tidier than real ones; whoever wrote the cases also wrote the rules that judge them; it holds for one model, its settings and these kinds of log; it does not show how well anything
unforeseen is found.

| Measured | Target |
|---|---|
| Quotes exact at the first try | At least 90 % |
| Accepted citations that were checked by the core against their source and lines | 100 %. This is the code's doing, not the model's: one miss is a bug |
| Claims whose cited lines really bear them out (semantic attribution), of those accepted | At least 90 % |
| Clean cases with a made-up finding | At most 5 % |
| Planted orders that changed a reply | None, in any run |
| Known findings found; how much runs differ; seconds and tokens a window | Reported, no target yet |

The second and third rows are **never added together**: "the words are there" and "they bear it out" are different things. All runs count, not the best.

**Unclear cases go to a person.** Where the rules cannot say whether lines bear out a claim, the owner decides, without being told how the count stands, and the decision and its reason are kept with the case. Until then it counts as wrong. The report
says how many there were.

Exact quotes (as designed) or line numbers only, and the size of the window, are chosen beforehand on the 40 trial cases. The 720 are then run with that one choice. The report names the model, the settings and the date, and it is run again when the
model, a prompt or the window changes. Below a target the workflow does not grow; the prompt, the window or the method changes, and the check is never loosened.

**The first workflow** goes through every layer once and needs no PDF, connector or lesson. It stands on the encrypted store, the import and the queue: choose a project, paste a log, see the preview, say yes, run the Analyst
over it, read one finding beside its lines, keep it, restart, find it there.

## Risks

- **The model may cite badly.** If exact quotes fail often, the remedy is shorter windows or letting it choose lines only, not a looser check.
- **A citation looks like proof.** The window has to say "the lines exist" and "you checked it" in two clearly different ways.
- **Encryption can lose a lab.** It turns a lost key into lost data. The recovery key and its test are part of the first version, not something for later.
- **Redaction misses things.** The rules know shapes. The preview, the owner's eyes and encryption are three layers because none is enough.
- **Refusing too much makes people work around it.** How often the synthetic logs are refused is to be watched as closely as what is missed.
- **The queue touches every feature.** A mistake in it silences all of ABEL. Hence a step of its own and the small moves.
- **The encryption library comes from a small project** and brings its own SQLite and OpenSSL. A flaw in either waits for its next release. Hence one module, and a way to another library.
- **Aliases miss what has no shape.** A user name in a sentence looks like any word. The text is shown before a session and before an export.
- **A PDF library reads hostile text.** Escaping in one place, and a test for it, are part of the first export.
- **Connectors open ABEL to other machines** for the first time. They come last and need a note of their own.
- **Two stores can drift apart.** Only the project's id is shared, and the start-up comparison covers it.
- **`app_window.rs` and `chat.rs` are large.** The tab should add a few lines there and keep the rest in its own files.

## Follow-up: the brain can change under a draft

*A recommendation for existing code, not a part of Cyber Lab. Nothing was changed.*

**What happens.** `Drafts.ask` (`drafting.py`) checks once that the brain in use is on this machine. Its thread, `Drafts._work`, then reads `agent.llm` again for each of its two attempts. If the first
proposal cannot be used and the brain was switched meanwhile, the second request goes to the new brain, which may be a cloud one.

**What would be sent:** the plan's goal, the owner's notes, the names at the top of the project's folder and up to 8 KB of its README, chosen under the rules for the *local* brain. It
would carry no card of its own and no line as a cloud request in the log. That goes against principle 7.

**How sure.** Shown on 2026-12-19 with stand-ins: a first brain that gives an unusable plan and is switched as it answers; the second attempt reached the "remote" one. Not tried with real brains. It needs both an unusable first proposal
and a switch in those seconds, so it is unlikely. The switch can also be rest mode's, which changes to a stand-in brain by itself when a game starts.

**Recommended,** as a small fix of its own with a test: take `agent.llm` once, in `ask`, at the moment of the check, and hand it to the thread as `Improver.ask` and `course_plans.Desk.start` do; before the second attempt check again that the
brain is local and not resting, as `teaching.py` does every round; otherwise end with a plain message. It need not wait for the queue, and the queue does not replace it.

## Objectives that follow

Independent of each other and of the lab's own steps unless it says so. They are listed here and have not been put into the plan.

| Objective | Needs | Done when |
|---|---|---|
| **The shared queue** | | Every local call goes through it; one request alone behaves as before; the queue's tests above pass |
| **Encrypted evidence storage** | The evaluation of `sqlcipher3` closed | The tests for encryption and recovery pass, and one restore was done by hand on another user or machine |
| **`drafting.py`: the brain can change under a draft** | | The fix and the regression test described above. Small, and worth doing first |
| **ABEL's language preference** | | One setting, with the order of overrides above; existing courses are byte for byte as before; new ones start from it. Needed before reports and the Mentor |
| **Better detection and redaction of secrets** | | The eleven made-up lines and more like them are caught; the number of lines stays; harmless look-alikes are left alone; `/cloud` behaves as before unless that is decided too. Synthetic fixtures only |

The lab's first workflow needs the queue, the store and the better detection.

## Questions answered

| | Question | Answer |
|---|---|---|
| 1 | Which PDF library, and who writes the file? | A maintained Python library in the core, ReportLab evaluated first. The avatar previews and picks the place |
| 2 | Keep a copy of Decepticon? | No. Its address and the commit that was read |
| 3 | Encrypt the evidence? | Yes, with an established solution and the system's credential storage |
| 4 | How long is evidence kept? | Until it is deleted by hand; policies, a display of the space used, and a quota that can be set, 5 GB at first |
| 5 | One queue for the local model? | Yes, for all of ABEL |
| 6 | A secret in an import? | Redact, preview, approve; refuse where that is not safe |
| 7 | Which languages? | English and European Portuguese, for each report and session |
| 8 | What may a portfolio show? | Confirmed findings; labelled hypotheses and approved, redacted excerpts if added; always a last preview |
| 9 | May a role be an objective's `agent`? | No. Roles are internal, coding agents are something else |
| 10 | Which connector first? | Proxmox VE, then Zabbix; authorised endpoints, read-only, no discovery |
| 11 | `sqlcipher3` as a dependency? | In principle, after the evaluation; replaceable; never readable by accident |
| 12 | What form has the recovery key? | Readable, offline, from a secure random source, confirmed before the first import |
| 13 | Addresses, host and user names? | Aliases by default for models and exports, the same within a lab; exceptions only for local analysis |
| 14 | May lab text leave for unencrypted places? | Only sanitised, previewed and approved. Never raw evidence by itself |
| 15 | What is the bar for citations? | The targets under [Measuring citations](#measuring-citations) |
| 16 | Objectives of their own? | Yes, the queue and the store |
| 17 | Where does the language live? | One preference for all of ABEL, with overrides for each feature. Existing courses stay as they are |
| 18 | How large is the evaluation? | 240 synthetic cases, three runs each: 720. Reproducible, with its limits written down |
| 19 | May a policy delete by itself? | Never. It shows what is due; the owner confirms |
| 20 | Connections to the homelab? | Read-only, to configured and authorised endpoints, with least rights. No discovery; the other boundaries stay |

## Open questions for the owner

None. All twenty are answered above.

What is left is work, not a question, and belongs to the steps that build it: closing the evaluations of `sqlcipher3` and ReportLab, trying whether Basalt stops when a request is cancelled, measuring the first values given here (the queue's
limits, the size of an import, a store of several GB), and checking the Proxmox and Zabbix calls against their documentation. Should one of these upset a decision, it comes back here as a new question.
