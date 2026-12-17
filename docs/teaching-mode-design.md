# Teaching mode: design

Status: approved by the owner (2026-12-14) and built. Where the build differs from the design, the sections
"as built" near the end hold.

## What it is

ABEL teaches a subject towards a goal the owner states ("understand Kerberos well enough to explain a golden
ticket attack", "pass the networks exam in January"). She finds where the owner's understanding ends, lays out
the steps from there to the goal, teaches each step as predict, explain, check, and repairs a confusion before
building on it. Practice is a separate kind of session. What was taught is kept as plain statements the owner
can read, not as a rating of the owner.

The idea comes from LearnHarness (AGPL-3.0). Only the idea is taken: none of its code or prompts.

## Why it needs a design first

Three things make it more than a prompt:

1. **A local model forgets the plan and drifts.** If the model is trusted to remember where the course is, a
   long course falls apart. So the course lives in the core as data, and the core tells the model on every turn
   where it is and what this turn is for.
2. **A local model gets facts wrong.** Teaching from a model's memory teaches its mistakes with confidence. So
   a course is taught from material the owner gives it wherever there is some, and says plainly when there is
   none.
3. **It keeps a record of what the owner knows and does not know.** That is personal, and a cloud teacher
   would be sent it.

## Rules

1. **The core holds the course; the model holds the words.** The plan, the current step, the phase of the
   lesson and every record are data in the core. The model never decides on its own which step comes next: it
   reports what happened in a turn through one typed tool, and fixed rules in the core move the course on.
2. **A lesson has no desktop tools.** While a lesson or practice session is open, the teaching brain is offered
   only the course's own tools (below). It cannot open, write, commit, remember, send or escalate. Course
   material is read as data (principle 6): the most a hostile PDF could do is spoil that course's plan, which
   the owner sees and can undo.
3. **The course tools write only into the course.** They change the plan, the step states and the records of
   the open course, nothing else on the machine. They do not ask with a card each time (a card per teaching
   turn would make lessons unusable); instead every change is shown in the chat as one line, listed on the
   course's page and can be undone there. The first plan of a course is the exception: it is shown and needs
   the owner's yes.
4. **Material goes through the permission engine.** A file is added by the owner's command, read under the
   usual allowed and denied places, and a file in a local-only folder marks the course local-only: such a
   course cannot be taught by a brain that is not on this machine.
5. **A cloud teacher is the owner's choice per course, and asks.** Choosing a brain that is not on this
   machine shows a card saying what it will be sent on every turn: the goal, the plan, the records, the pages
   of material in use and the owner's answers. It follows that brain's own trust profile and budget.
   A course can also be set to **"cloud for the plan only"**: a stronger brain makes the plan (it is sent the
   goal, what the measuring found and the material's outline, after the same card), and the local brain
   teaches every lesson. A local-only course cannot use either.
6. **Records are statements, not grades.** A record is a proposition ("a TGT is encrypted with the krbtgt
   key"), a chain of reasoning in order, or a confusion and whether it was repaired. A step's state is what
   happened to it (reached, taught, checked on a date, to repair), never a score.
7. **Nothing is kept that the owner cannot see.** One page shows everything of a course; any record can be
   removed; deleting a course deletes its records and sessions.
8. **The audit log gets events and sizes**, as everywhere: a session started, a step checked, a record added
   (its kind and length), never the text of a record, an answer or the material.

## A course

| Part | What it is |
|---|---|
| Goal | One or two sentences, the owner's words. |
| Language | English or Portuguese, chosen when the course is made (English unless said). Plan titles, lessons, checks and practice are in it; technical terms stay as the material writes them. Everything outside courses stays English. |
| Material | Files the owner added, one by one or a whole folder: PDF, Markdown, plain text, images. Optional. Up to 100 files. |
| Plan | Up to 40 steps. Each has a title, one line on why it is needed, the steps it needs first, and where in the material it is taught (required when there is material). |
| Step state | not reached, known (measured), assumed (not asked; below a known step), teaching, checked (with the date), to repair. |
| Records | Propositions, chains, confusions; each belongs to a step. Up to 400 per course, 300 characters each. |
| Sessions | Saved chats of the course: lessons and practice sessions. |
| Teacher | The brain that teaches it. The local one unless the owner chooses another; or another brain for the plan only. |
| Predict | Whether lessons start each step with a prediction. On unless the owner switches it off for this course. |

Stored in `<state>/abel/courses.db` (SQLite, mode 600, secure delete), like the saved chats. Up to 30 courses.
A course's sessions are ordinary saved chats in a folder of the course's name, so opening, renaming, the
summary of older turns and deletion work as they do today.

## How a course starts

The first probe (2026-12-14) showed that the local model plans well and judges answers well, but does not steer
its own questioning: it stopped after one to three questions and guessed about what it had not asked. So the
plan comes first, and the core steers the measuring.

1. `/course new` asks for a title and the goal. Material can be added now or later.
2. **The plan.** From the goal and the material's outline she proposes the steps to the goal, each with where
   in the material it is taught (required: a step without a place in the material is refused, unless the
   course has no material). It is shown as a card and on the page; the owner says yes, or says what to change.
3. **Measuring, steered by the core.** The core walks the plan from the goal backwards. For each step it has
   her ask one question that only someone who understands the step can answer (never yes/no, no teaching, no
   hints), and she judges the answer. Then fixed rules decide:
   - **Answered well:** the step is known. The steps it needs are assumed known, after one **spot-check**: a
     question on the nearest of them not yet asked. If the spot-check fails, the assumption is dropped and
     measuring goes on down that branch, step by step.
   - **Not answered well** ("partly" counts as not): the step is to be taught, and each step it needs is
     measured in turn.
   - A step is only ever marked by an answer. A step nobody asked about is "assumed" (below a known step whose
     spot-check passed), shown as such on the page, and the owner can mark it either way.
   "I don't know" is an answer. The owner can stop the measuring at any time: what was not asked is then taught.
4. The first lesson starts at the first step to be taught whose needed steps are all known or assumed.

**A large body of material is planned in two levels.** Forty steps cannot each be one lesson when the notes
run to hundreds of pages. The course's plan is then made of units, from the outline (files and headings);
when a unit is reached, its own steps are planned from its text. (See the probe's second run for how the
plan held on real notes.)

## A lesson

The core picks the step: the first that is not checked and whose needed steps are. Each step goes through
three phases, and the core tells the model which one this turn is:

| Phase | What she does | What ends it |
|---|---|---|
| Predict | Asks what the owner expects before explaining ("what would happen if …?"). No teaching yet. | Any answer. |
| Explain | Explains the step, from the material when there is some (naming the page), tied to what the owner predicted. Short. | The owner says go on, or asks questions first. |
| Check | Asks for an explanation in the owner's own words, or a small problem. Never yes/no. | Her judgement of the answer. |

After a check the model reports one of three outcomes, and the rule that follows is the core's:

- **Understood:** the step is checked, its propositions are recorded, the next step is picked.
- **Partly:** she says exactly what is missing from the answer (never only "almost"), explains that part
  another way and checks again (at most twice, then it counts as a confusion).
- **Confused:** the confusion is recorded, the step is marked to repair, and the lesson goes back to the
  needed step the confusion points to, or to a new small step inserted before this one. Nothing that needs
  this step is taught until it is checked.

The owner can always say "stop", "skip this" (the step is marked skipped by the owner, not checked), "I know
this" (she checks it at once, without teaching), "no prediction" (this step starts at the explanation; for
easy steps and revision), or ask anything on the side.

**The owner's word beats her judgement.** Right after a check the owner can say "I disagree, that was right"
or "that was wrong": the outcome is changed at once, by the core, without arguing (the record keeps that the
owner decided it). The same can be done later on the course's page.

**What is not in the material is said to be so.** When she explains something the course's material does not
contain, she says it in one short line ("This isn't in your notes; it's from my own knowledge, so double-check
it").

## Practice

A separate session (`/course practice`), never mixed into a lesson, and it teaches nothing new.

- The core picks from the checked steps: those checked longest ago first, and those that had a confusion.
- She sets a problem that is not the one from the lesson: other numbers, another setting, or two steps
  combined.
- **Hints by level.** "Hint" gives a nudge; again, where to look; a third time, the first step worked out.
  The core counts the level and tells the model which kind to give, so a hint never becomes the solution.
- Solved without a hint keeps the step checked with today's date. Not solved, or solved only at the third
  hint, marks it to repair: the next lesson starts there.

## The course's tools

Offered only inside a session of a course, and only these:

| Tool | Level | What it does |
|---|---|---|
| `read_material(name, pages)` | read | Text of some pages of one of the course's files; at most 24,000 characters a call. |
| `course_plan(steps)` | change | Proposes the plan, or a change to it. The first plan asks; a later change is shown as a line. |
| `lesson_note(step, phase, outcome, record, confusion)` | change | What happened in this turn: the phase that ended, the outcome of a check, a proposition or chain to keep, a confusion found. |
| `practice_note(step, solved, hints)` | change | How a practice problem ended. |

Each has a strict Pydantic model, limits, and tests with hostile input, as every tool. `lesson_note` is
refused when it does not fit where the course is (a check reported for a step that was never explained).

## Material

- `/course add PATH` adds a file or every usable file of a folder: PDF, `.md`, `.txt`, PNG, JPEG or WebP. At most 100 files a course, 50 MB each, 8 million characters of text in all. A Markdown file is kept by its headings, a PDF by its pages.
- A PDF's text is taken out with `pdftotext` (from poppler, already installed; run as an argument list with a
  time limit), page by page, and kept in the course's store. A scanned PDF with no text is refused with a
  plain message. No new Python dependency.
- When the plan is made she reads the table of contents and first pages and notes which pages serve which
  step. In a lesson the pages for the step are put into the prompt, within a budget of the context; she can
  ask for more with `read_material`.
- An image is shown only to a brain that can look at images (today: cloud brains with that switched on).
  With the local brain an image is listed but not used, and the page says so.
- **A course with no material is allowed and labelled:** "taught from the model's own knowledge: check
  important facts". For such a course she recommends adding material or a stronger teacher.

## Where it shows

Teaching has a section of its own in her window, **Teach**, and everything in it is done with the mouse.
The commands further down are aliases of its buttons, never the other way round.

- **No course yet:** one card that says what a course is, with "Create your first course".
- **New course:** a dialog with the title, the goal, the language (English or Português), and the material
  (dropped onto it, or chosen with "Add files" and "Add folder").
- **The sidebar (left):** the open course's name with its count, which opens the overview; "New lesson" and
  "Practice"; the course's sessions with an All / Teaching / Practice filter, each with its status and time;
  "All courses" and "New course" at the foot. One session of a kind is open at a time: "New lesson" goes
  back into the open lesson, and a new one starts only after that one finished or was ended.
- **The overview (middle, when no session is open):** progress, the goal, one filled button for what moves
  the course on ("Make the plan", "Accept the plan", "Continue with a lesson", or "Plan the next unit's
  steps"), "Find out what I know", the material, export and import of the plan, the language, the
  prediction switch, and "Delete this course".
- **A session (middle):** the course, the unit and the step as its head; for a lesson a quiet Predict ›
  Explain › Check stepper; chips naming the file and heading the step comes from; then everything said,
  from the first line on. The view follows the newest line, also while she writes; scrolled up, it stays
  where it is and a small "New" button jumps back down. A long session shows its newest 200 lines and a
  "Show earlier" button for the rest: what the model's context holds never limits what can be read.
- **The answer card (foot of a session):** a large field, "I don't know", and "Submit answer" as the one
  filled button; in a lesson also "Skip this step", "I know this" and "No prediction"; in practice "Hint"
  with how many of three are used; after her judgement "That was right" / "That was wrong" and "Next step".
- **While finding out what is known:** "Question 28, about 7 left" with a thin bar, and "Stop here, teach
  the rest" on the card. Between two questions there is one neutral line and nothing else: "Noted: you know
  this." / "Noted: to be taught." when a step is decided, "One more on this step:" before the one follow-up
  after a partly right answer. Nothing is taught or hinted at. At the end a summary lists every step that
  was decided, with what was found and one line on why, and a button on each to say otherwise.
- **The plan (right):** every step with a dot for its state, each state with a look of its own (nothing
  known yet, to be taught, known, taken as known, being taught, checked, to repair, skipped), changed the
  moment a step is decided; the step the open session is about is marked. The count reads "35 measured,
  0 checked" once measuring has found anything. A row's tooltip gives the whole title; the strip between
  session and plan is dragged to make the plan wider. A selected step shows why the goal needs it, what it
  needs, its places in the material, what is on record for it (each with a forget button), and "I know
  this" / "Teach me this".
- **In lessons and practice** every judgement is shown before the next question: what she made of the
  answer and, on "partly", exactly what was missing.
- **By voice:** nothing is built for it yet.

## Questions

Her questions are short and plain: everyday words, one idea when measuring (one sentence, one question
mark, under 25 words), a stage named by its name and never only by its number, and never a question about
how the notes word something. The rule is in the prompt, and the core holds each question to it
(`teaching.hard`): one that is too long, asks two things or uses a word from a short list is asked for once
more, and what comes then is taken. `python -m abel_core.teaching_eval --brain NAME` asks a model for the
questions of a made-up course in both languages and reports which fail the rule on their first wording
(Qwen4, 2026-12-14: 18 of 18 measuring, follow-up and check questions passed; practice problems run long,
23 of 24 in all).

## Commands

Each is what a button sends. `/course` lists the courses.

- **Courses:** `new [--pt] TITLE | GOAL`, `open N`, `close`, `goal TEXT`, `language en|pt`, `predict on|off`,
  `delete N` (asks).
- **Material and plan:** `add PATH`, `remove N`, `plan`, `unit STEP`, `accept`, `discard`, `export FOLDER`
  (asks), `import FILE`.
- **Sessions:** `measure`, `lesson`, `practice` (each opens the open session of its kind, or starts one),
  `session N`, `leave`, `stop`, `drop N`, `earlier`.
- **In a session:** `answer TEXT`, `dontknow`, `go`, `next`, `skip`, `known`, `nopredict`, `hint`, `right`,
  `wrong`, `retry`.
- **Steps and records:** `mark STEP known|teach`, `forget RECORD`.

## Protocol

Version 16; `docs/ipc-protocol.md` has every field. The workspace is one message, `teach`, sent after
every `/course` command and whenever a turn ends. Beside it: `teach_new` (the dialog), `teach_answer` (the
owner's answer: text of theirs, so never part of a command line), `teach_progress` (a plan as it is
written) and `teach_piece` (a turn as it is written). The last two are shown only and never logged.

## Pieces

- `core/src/abel_core/courses.py`: the store and the rules (which step is next, what an outcome does, the
  hint level), all pure and tested without a model.
- `core/src/abel_core/tools/course.py`: the four tools.
- `core/src/abel_core/material.py`: adding a file, `pdftotext`, pages.
- `core/src/abel_core/teaching.md` + a few lines in `agent.py`: the teaching rules given to the model in
  place of the everyday persona's working rules (her manner stays), and what this turn is for.
- `course_commands.py`, the page in `pages.py`, the `lesson` message in `ipc.py`.
- Avatar: `Tab::Courses`, the line under the top bar.
- `eval/`: cases for a teacher (below).

## Seeing a plan form, and plans as files (2026-12-14)

- While a plan is written, the titles that have arrived are read out of the unfinished answer
  (`course_plans.Watch`) and shown greyed in the plan column with a count; before the first title, how much
  has arrived. Shown only, a few times a second at most.
- Export: the owner's own action, after a card. Two files into a folder they choose, never over an existing
  file: Markdown to read, JSON with the exact plan (`docs/course-plan-format.md`). Allowed for a local-only
  course, and the card says the files name places in those notes.
- Import: a JSON file is treated exactly like a plan the model proposed (`course_files.imported` calls
  `courses.checked` level by level), may bring units' own steps, and becomes a proposal shown with its
  difference to the plan there is (added, removed, changed, and removed steps with something on record).
  Only accepting keeps it; a step whose id stays keeps its state.

- A step's `title` is a short name (70 characters at most; longer is refused and asked for again, never cut);
  its topics go in `covers`, shown under the title and exported. Steps about an exam itself (format, scoring,
  how to study) are not lessons, like revision sections.

## Long work (2026-12-14)

A plan, and later a lesson or a measuring turn over long material, is asked for as long work
(`LocalLLM.chat_long`): always streamed, given up on after 120 s without a piece or 10 minutes in all, never
under the chat's 60 s timeout. Measured on a real course of 2.2 million characters: 90 s for the plan, the first
piece after 10 s, the longest silence 40 s. Loading the model is a stage of its own before that clock starts.
Every model call of part 2 uses the same request.

## What the probes showed (2026-12-14, Qwen4 on this machine)

Three throwaway probes, on five pages of made-up notes with planted differences and on the owner's own notes
for a certification (51 files, 1.6 million characters).

| Part | Result | What the design takes from it |
|---|---|---|
| Judging a check (ten prepared answers, twice) | 20 of 20 as expected, reported through the tool every time; "partly" always named what was missing | Kept as designed. |
| Predict without explaining | 3 of 3 | Kept. |
| The notes against her memory | 3 of 3 used the notes' figures | Kept. |
| Saying when it is not in the notes | 3 of 3 said so; no needless warning | Kept. |
| Measuring, steered by herself | Stopped after one to three questions and guessed the rest | **Dropped.** The core steers (above). |
| Measuring, steered by the core | 34 of 44 steps placed right; with one follow-up on "partly", 40 of 44; no step ever wrongly marked known | A "partly" gets one follow-up question on exactly what was missing, without a hint, before the step is decided. A measuring question is bound to the step's own places in the material. The tool is not on offer in a turn that is for asking. |
| The plan, small notes | 3 of 3 complete and ordered | Kept. |
| The plan, large real notes (from the outline) | All references real; but 40 steps of about 31,000 characters each; one run a 26-step chain; revision sections and notes about the notes turned into steps | Two levels. `needs` is defined in her instructions (only what a step cannot be understood without; one to three; direct ones only). No steps from revision sections, question banks, summaries, indexes or notes about the notes. The core drops a need that another already implies and asks once for a new plan when most of it is one chain. A step names at most six places; headings are matched with their marks stripped. |
| The plan again, with those rules | 3 of 3: 36 to 37 steps, six deep, no such steps, titles in the course's language | Built this way. |

Limits of the probes: few runs of each case; the learners were played by the same model; nobody has yet read
a whole plan against the subject as a teacher would. The owner's own use is the real test.

## Build order

0. The probe (done, above).
1. The store, `/course` commands, material, the Courses page (a course with a plan written by her, and a
   unit's own steps on request; no lessons yet; the local brain only).
2. Measuring and lessons.
3. Practice with hints.
4. Export, the line in the chat's top bar, polish.

Each part is usable alone and ends with tests, a review of the result on screen, and the owner's look.

## Part 2 as built (2026-12-14)

Measuring, lessons, records and practice are built on the Teach workspace. Where the build differs from the
sections above, this section holds.

- **The core moves, the model words.** `lessons.py` holds the rules as plain functions: which step comes
  next, how measuring walks the plan backwards, what follows a judged check, which step to practise and
  which hint is due. `teaching.py` asks the model for one turn at a time, and for a judgement through one
  typed note (`lesson_note`, `measure_note`, `practice_note`). A note that does not validate is asked for
  once more; a second failure is shown as a failed turn with "Try again". Every call is long work.
- **Sessions live in the course store**, not in saved chats: tables `sessions`, `turns` and `records` in
  `courses.db`. A session keeps where it is, so it can be left and opened again. Deleting a course deletes
  them; a plan accepted anew keeps the records of steps whose id stays and deletes those of steps that go.
- **A session has no desktop tools**, as designed, and no tools of its own either: the material of the step
  (up to its places) is put into the prompt by the core. `read_material` is not built.
- **A unit is taught through steps of its own.** In a large course the owner plans a unit's steps and
  accepts them before its lesson; "New lesson" says so, and the overview offers that as the one thing to do.
- **Records:** up to three propositions after a check that was understood; a confusion when an answer
  shows one, or when a check is still only partly right after two more explanations; marked repaired when the
  step is checked later (and open again, with the propositions of that check taken back, when the owner says
  the check was wrong); an `owner` line when the owner overrules her or
  marks a step by hand. Each can be forgotten from the step's panel.
- **The owner's word wins without a model call:** "That was right" / "That was wrong" after a judgement,
  "I know this" / "Teach me this" on any step, "Skip this step" (kept as skipped, never as checked).
- **Practice** picks a checked step, confusions first and then the one checked longest ago; hints go nudge,
  where to look, first step worked out; a third hint or a wrong answer sends the step back to be repaired.
- **After the first real use (2026-12-14):** measuring marks a step the moment it is decided ("to teach" is a
  state of its own, and a step found out once is not asked again), keeps one line on why for each, and ends
  with the summary; one session of a kind is open at a time; a turn cut off by a restart can be tried again.
- **Not built:** a plan change from inside a lesson (inserting a step), the line in the chat's
  top bar, voice answers, attached images, an exam date.

## A teacher elsewhere, as built (2026-12-15)

`teachers.py` holds it. A course carries its teacher and whether that brain makes the plans only.

- **Who can teach:** any brain of the owner's that is not on this machine: a chat brain, or Claude Code or
  Codex, which are then given a request with no folders, whose conversation is not kept for resuming.
- **Choosing it is a card**, with what is sent for a plan and on each turn, and the cost. After that the
  brain's own `ask` holds: `always` for each plan and each session, `session` once since the core started,
  `never` not at all.
- **One place everything passes** (`Away.chat_long`), at the moment of sending: the teacher is still the one
  chosen, the course is not local-only, the brain may read every file the material came from, anything shaped
  like a secret is blanked, the budget has room. The log gets the brain, the sizes and the cost, never the text.
- **Records stay here**; they are not part of what is sent.

## The knowledge map (2026-12-14)

One map across every course: steps and the records kept about them as points, grouped by unit, with arrows
from what comes first to what builds on it. Built so far, in the core:

- **Chains of reasoning** are a record kind of their own: `lesson_note.chain` names the statements of that
  check as one line of reasoning, in the order given; the core keeps it only when at least two of them are
  real statements of that step. Forgetting a statement takes it out of its chain; a chain of one goes.
- **`map_get` / `map`** (protocol 17): one message for each course, reading only, without the material.
- **A step of the owner's choice:** `/course lesson STEP` and `/course practice STEP` (the map's "Continue
  here" and "Practice this"). A lesson is refused when the step builds on steps that are not behind the
  owner, and names them; practice takes only a checked step.

In the avatar, since 2026-12-17, **a galaxy** (the owner's choice from three mockups). `galaxy.rs` says where
everything is, `map.rs` makes the points and links, `sky.rs` paints them, `map_view.rs` is the widget.

- **A course is one long arm.** It begins at the rim with what needs nothing first and winds in to the middle, all
  steps equally far apart. A place therefore means something, so a point can no longer be dragged elsewhere. A
  unit's own steps go round it, and so do the records of a step. Courses are galaxies beside each other, in
  rows of two; a new one moves none of those there.
- **What is known is lit**, with its stretch of the arm; what is ahead is a ring in cold dust; a mistake to repair has
  an amber ring; the current step is white, with orbits. Each time the map opens the light comes in from the rim, and
  a step that became known since lights up after it.
- **Links show only for the point that is chosen or pointed at:** white from what it builds on, in the brain's
  colour to what builds on it, each with an arrowhead. The panel names both.
- **By hand:** drag turns, Shift or the middle button moves, the wheel zooms, a click chooses, a click on the middle of a
  galaxy shows that course alone. With the keyboard: left and right along the arm, up to what a step builds on, down
  to what builds on it, plus, minus and 0.
- It turns slowly while nothing is chosen, pointed at or searched, and only in the window that is being used; close up
  about what is in the middle, so that it stays there. With
  less motion it is one still picture. Names are written whole or not at all, and not over each other; of a search with
  very many hits the first 150 have their names.
- Close up, a drag turns it about the chosen point, else about the one nearest to the middle of the map.
- A picked chain goes round one step, so its points have numbers only, and the statements are beside the map in that order.

The list of courses (one can be shown alone), the chains (a picked one is joined and numbered, the base first),
the search, and the panel with its buttons, each a `/course` command of the open course, are as before. No places
are kept any more: `map4.json` is neither read nor written.

The plan column has a switch between its list and a small map along the same kind of arm, in the plan's order and seen from above: a dot a step in
the list's states, the one being asked white, a click chooses a step as a click on its row does.

A place opens its file. A course keeps where each file was read from (`files.source`, in the store only:
never sent to a brain, the avatar or a plan file). A place's chip in the plan, a lesson or the map is a
button when that is known; it runs `/course place COURSE FILE`, which checks the path again with the
permission engine and opens the file: a note of an Obsidian vault in Obsidian, anything else with the
desktop's opener. The file opens at its top, not at the heading. A course from before this was kept is
linked by adding its folder again: a file of the same name and size gets its origin, nothing is read twice.

## Not in this design

- Spaced repetition by a fixed schedule (practice simply prefers what was checked longest ago).
- A drawn graph of the plan (a list with "needs" first; a drawing can come later).
- Several learners, sharing a course, or importing somebody's course.
- Making flashcards, or a link to Anki.
- Reading scanned PDFs (OCR).
- Later, not now (the owner): an optional exam date per course, which practice uses to choose what comes
  first.

## Decisions (the owner, 2026-12-14)

1. Course tools run without a card per turn; the first plan asks, every change is shown and can be undone.
2. No desktop tools during a lesson.
3. The local brain teaches by default; any other brain per course after a card; and the option "cloud for the
   plan only". Local-only material blocks both.
4. Records stay in ABEL's own store and go to the vault only on the export command.
5. A course with no material is allowed, with its label.
