"""Phase 0 entry point: `uv run python -m kiri_core "pergunta"`."""

from __future__ import annotations

import sys

from kiri_core.llm import LLMUnavailableError, LocalLLM

SYSTEM_PROMPT = (
    "És o Mr. Kiri, um assistente pessoal local. Respondes em português de Portugal, "
    "de forma curta e direta. Se não souberes algo com certeza, dizes que não sabes."
)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    prompt = " ".join(args) or "Apresenta-te numa frase."
    try:
        print(LocalLLM().ask(prompt, system=SYSTEM_PROMPT))
    except LLMUnavailableError as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
