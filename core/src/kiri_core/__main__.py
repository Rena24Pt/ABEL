"""Phase 0 entry point: `uv run python -m kiri_core "question"`."""

from __future__ import annotations

import sys

from kiri_core.llm import LLMUnavailableError, LocalLLM

SYSTEM_PROMPT = (
    "You are Mr. Kiri, a local personal assistant. Answer in English, briefly and "
    "directly. If you are not sure about something, say you don't know."
)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    prompt = " ".join(args) or "Introduce yourself in one sentence."
    try:
        print(LocalLLM().ask(prompt, system=SYSTEM_PROMPT))
    except LLMUnavailableError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
