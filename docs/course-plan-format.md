# The course plan file (version 1)

ABEL can write a course's plan to a folder ("Export the plan" on a course's overview) and read one back
("Import a plan"). An export is two files:

- `NAME-plan.md`: the plan to read (units, their steps, why, needs, places). ABEL never reads it back.
- `NAME-plan.json`: the exact structure, described here. This is the file to edit and import.

This page is written so that it can be handed to a reviewer (a person or another AI) together with the
two files.

## The file

```json
{
  "format": "abel-course-plan",
  "version": 1,
  "course": {"title": "Kerberos in the lab", "goal": "Explain a login step by step.", "language": "en"},
  "comment": "optional free text from whoever edited the file; ABEL ignores it",
  "plan": {
    "steps": [
      {
        "id": "secrets",
        "title": "Symmetric keys and shared secrets",
        "covers": "symmetric keys, long-term keys, why a password is never sent",
        "why": "Everything later seals a message with a key two parties share.",
        "needs": [],
        "where": [{"file": "slides-week3.md", "heading": "Recap"}]
      },
      {
        "id": "tickets",
        "title": "Tickets",
        "why": "A login is an exchange of tickets.",
        "needs": ["secrets"],
        "where": [{"file": "02-tickets.md", "heading": ""}],
        "steps": [
          {"id": "tgt", "title": "The ticket-granting ticket", "why": "Why the password is typed once.",
           "needs": [], "where": [{"file": "02-tickets.md", "heading": "The ticket-granting ticket"}]}
        ]
      }
    ]
  }
}
```

| Field | Meaning |
|---|---|
| `format`, `version` | Exactly `"abel-course-plan"` and `1`. Anything else is refused. |
| `course` | For the reader only. Importing never changes the course's title, goal or language. |
| `comment` | Optional, at most 4,000 characters, ignored. |
| `plan.steps` | The course's steps in teaching order, 1 to 40. For a course with a lot of material these are its units. |
| `id` | A short name: lower-case letters, digits, `-` and `_`, at most 40 characters, unique among its siblings. **A step keeps what is on record for it (checked, known, to repair) only if its `id` stays the same.** |
| `title` | A short name for the step: one line, at most 70 characters. A longer title is refused, never cut. Not a list of topics. |
| `covers` | Optional: the topics the step covers, separated by commas, at most 400 characters. Shown under the title. |
| `why` | One line, at most 240 characters: why the goal needs this step. |
| `needs` | The `id`s of the steps without which this one cannot be understood. Only steps **earlier in the same list**; not "what comes before", only real prerequisites, usually one to three. |
| `where` | Where the step is taught in the course's material: a `file` exactly as the export names it, and a `heading` of that file (empty for the whole file; `page 12` or `pages 12-20` for a PDF). At most six. |
| `steps` (inside a step) | Optional: that unit's own steps, 1 to 40, same fields but no further nesting. Their `needs` name steps of the same unit; their `where` must lie inside the unit's own `where`. |

No other fields are allowed anywhere except inside `course`.

## What an import checks

A file is treated exactly like a plan the local model proposed. It is refused, with the reason, when:

- it is not JSON, is larger than 1 MB, has another `format` or `version`, or has a field not listed above;
- a list is longer than its limit, an `id` is not a short name or appears twice;
- a step `needs` a step that does not come before it in the same list (so a cycle is impossible);
- the course has material and a step names no place in it.

A `where` that names a file or heading the course does not have is **left out**, not trusted: a plan can
only point at the owner's own material as it is. A need already implied by another need is dropped.
More than six places are cut to six.

Nothing is kept by the import itself. The plan is shown as a proposal with what it would change (steps
added, removed, changed, and removed steps that have something on record), and only "Accept" keeps it.
A unit whose own `steps` the file leaves out keeps the steps it has.

## For a reviewer

Useful changes: reorder steps, split or merge them, fix `needs`, correct titles and reasons, remove steps
that are revision, notes about the notes, or about an exam itself (its format, scoring, how to study) rather than
lessons. Keep titles short and put topic lists in `covers`. Keep the `id` of a step that stays the
same step. Do not invent files or headings: use only the ones the export contains.
