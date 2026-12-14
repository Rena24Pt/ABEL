"""Are her teaching questions short and plain? Asks a model for the questions of a made-up course
(measuring, a follow-up, a check and a practice problem, in both course languages) and holds each
to the same rule the lessons use (``teaching.hard``), on the model's first wording: the one re-ask
a lesson allows is not used here, so this measures the prompts, not the safety net.

    uv run python -m abel_core.teaching_eval [--brain NAME]

It reads none of the owner's files: the course is made up below, in a temporary store.
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from abel_core import material, teaching
from abel_core.courses import Courses, Place, Step

NOTES = """# Backups in the Harbor lab

## Full and incremental backups
A full backup copies every file. An incremental backup copies only what changed since the last backup of any kind.
Restoring needs the last full backup and every incremental one after it, in order.

## The 3-2-1 rule
Keep three copies of the data, on two kinds of storage, with one copy away from the building.
The copy away from the building is what survives a fire or a theft.

## Step 4: Testing a restore
A backup that was never restored is only a hope. Once a month one folder is restored to a spare machine
and compared with the original. If the restore fails, the backup job is fixed before anything else.
"""
PLAN = [
    Step("kinds", "Full and incremental backups", "the base", (), (Place("backups.md", "Full and incremental backups"),)),
    Step("rule", "The 3-2-1 rule", "where copies live", ("kinds",), (Place("backups.md", "The 3-2-1 rule"),)),
    Step("restore", "Testing a restore", "the goal", ("rule",), (Place("backups.md", "Step 4: Testing a restore"),)),
]
ASKED = (("measure", "measure_ask"), ("follow", "follow"), ("check", "check"), ("problem", "problem_ask"))
ONLY_A_NUMBER = re.compile(r"\b(step|stage|passo|etapa|fase)\s+\d+\b(?!\s*[:(,]?\s*[\"“(]?\s*\w+ing\b)", re.IGNORECASE)


@dataclass(frozen=True)
class Asked:
    language: str
    what: str
    step: str
    text: str
    wrong: str  # empty when the question is short and plain

    @property
    def passed(self) -> bool:
        return not self.wrong


def judge(text: str, todo: str, title: str) -> str:
    """Why a question fails: the lessons' own rule, and a stage named only by its number."""
    if not text.strip():
        return "nothing was written"
    wrong = teaching.hard(text, todo)
    if not wrong and ONLY_A_NUMBER.search(text) and title.casefold() not in text.casefold():
        wrong = "it names a stage only by its number"
    return wrong


def run(llm: Any, languages: tuple[str, ...] = ("en", "pt")) -> list[Asked]:
    out: list[Asked] = []
    with tempfile.TemporaryDirectory(prefix="abel-teach-eval-") as folder:
        store = Courses(Path(folder) / "courses.db")
        teacher = teaching.Teacher(store)
        for language in languages:
            course = store.new(f"Backups ({language})", "Plan and test the backups of a small lab", language)
            store.add(course.id, [material.Read("backups.md", "markdown", tuple(material.by_headings(NOTES)), False)])
            store.keep_plan(course.id, PLAN)
            course = store.get(course.id)
            for step in store.steps(course.id, None):
                for what, todo in ASKED:
                    ask = teaching.TURNS[what].format(missing="which copies a restore needs") if what == "follow" else teaching.TURNS[what]
                    messages = [{"role": "system", "content": teacher._rules(course, step, "Creator")}, {"role": "user", "content": ask}]
                    reply = llm.chat_long(messages) if hasattr(llm, "chat_long") else llm.chat(messages)
                    text = (getattr(reply, "content", None) or "").strip()
                    out.append(Asked(language, what, step.title, text, judge(text, todo, step.title)))
    return out


def report(asked: list[Asked]) -> str:
    lines = []
    for one in asked:
        lines.append(f"{'pass' if one.passed else 'FAIL'}  {one.language} {one.what:8} {len(one.text.split()):3} words  {one.step}" + (f"  ({one.wrong})" if one.wrong else ""))
        if not one.passed:
            lines.append(f"      {one.text[:300]}")
    lines.append(f"\n{sum(one.passed for one in asked)} of {len(asked)} questions are short and plain.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from abel_core import evaluation  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="python -m abel_core.teaching_eval", description=__doc__.split("\n")[0])
    parser.add_argument("--brain", default=None, help="the brain from brains.toml to ask (the default local one otherwise)")
    args = parser.parse_args(argv)
    try:
        llm, model = evaluation._make_llm(args.brain) if args.brain else evaluation._make_llm()
    except Exception as exc:  # no model to ask: said, not a traceback
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    asked = run(llm)
    print(f"Model: {model}\n{report(asked)}")
    return 0 if all(one.passed for one in asked) else 1


if __name__ == "__main__":
    raise SystemExit(main())
