"""Dev terminal for Mr. Kiri (phase 1). The real interface will be the avatar's chat box.

    uv run python -m kiri_core                      # interactive (REPL)
    uv run python -m kiri_core "where is my hyprland config?"   # one question

Under every answer it lists the tool calls that actually ran, from the agent's own
record: what the model *says* it did is not evidence (see docs/DECISIONS.md, step 0).

Everything printed is passed through ``sanitize``: model output can contain text from
files it read, and a terminal escape sequence in it could rewrite the screen or set the
clipboard (OSC 52). Control characters other than newline and tab are shown escaped.

Exit codes: 0 ok, 1 the request failed (e.g. model server down), 2 bad configuration.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import TextIO

from kiri_core.agent import Agent, AgentReply, ToolAction, build_registry
from kiri_core.audit import AuditLog
from kiri_core.llm import LLMConfig, LocalLLM
from kiri_core.permissions import Policy, PolicyError

MAX_INPUT_CHARS = 4000
_ARG_PREVIEW_CHARS = 120

HELP = """\
Commands:
  /help    show this help
  /reset   forget the conversation so far
  /quit    leave (Ctrl-D works too)
Anything else is sent to Mr. Kiri. Ctrl-C cancels the current question."""


def build_agent() -> Agent:
    policy = Policy.load()  # raises PolicyError on a broken policy file
    return Agent(LocalLLM(LLMConfig.from_env()), build_registry(policy), AuditLog())


def sanitize(text: str) -> str:
    """Escape C0/C1 control characters (ESC, BEL, CR, NUL, CSI, ...), keeping newline and tab."""
    out = []
    for ch in text:
        code = ord(ch)
        if ch in "\n\t" or not (code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F):
            out.append(ch)
        else:
            out.append(f"\\x{code:02x}")
    return "".join(out)


def main(
    argv: list[str] | None = None,
    *,
    agent_factory: Callable[[], Agent] = build_agent,
    input_fn: Callable[[str], str] = input,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    args = sys.argv[1:] if argv is None else argv
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    try:
        agent = agent_factory()
    except PolicyError as exc:
        print(f"[error] {sanitize(str(exc))}", file=err)
        return 2

    if args:
        reply = agent.handle(" ".join(args))
        _show(reply, out, err, prefix="")
        return 1 if reply.error_code else 0
    return _repl(agent, input_fn, out, err)


def _repl(agent: Agent, input_fn: Callable[[str], str], out: TextIO, err: TextIO) -> int:
    print("Mr. Kiri dev terminal. Type /help for commands.", file=out)
    if input_fn is input:
        try:
            import readline  # noqa: F401  (stdlib: line editing and history for input())
        except ImportError:
            pass
    while True:
        try:
            line = input_fn("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print(file=out)
            return 0
        if not line:
            continue
        if line.startswith("/"):
            if line in ("/quit", "/exit"):
                return 0
            if line == "/help":
                print(HELP, file=out)
            elif line == "/reset":
                agent.history.clear()
                print("Conversation forgotten.", file=out)
            else:
                print(f"Unknown command {sanitize(line.split()[0])!r}. Type /help.", file=out)
            continue
        if len(line) > MAX_INPUT_CHARS:
            print(f"That message is too long (max {MAX_INPUT_CHARS} characters).", file=out)
            continue
        try:
            reply = agent.handle(line)
        except KeyboardInterrupt:
            print("[interrupted]", file=out)
            continue
        _show(reply, out, err, prefix="kiri> ")


def _show(reply: AgentReply, out: TextIO, err: TextIO, prefix: str) -> None:
    for action in reply.actions:
        print(f"  · {_describe(action)}", file=out)
    if reply.error_code:
        print(f"[error] {sanitize(reply.text)}", file=err)
    else:
        print(f"{prefix}{sanitize(reply.text)}", file=out)


def _describe(action: ToolAction) -> str:
    try:
        parsed = json.loads(action.arguments)
        args = " ".join(f"{k}={v}" for k, v in parsed.items()) if isinstance(parsed, dict) else action.arguments
    except ValueError:
        args = action.arguments
    if len(args) > _ARG_PREVIEW_CHARS:
        args = args[:_ARG_PREVIEW_CHARS] + "…"
    result = "ok" if action.outcome == "ok" else action.error_code or action.outcome
    return sanitize(f"{action.tool} {args} → {result}")


if __name__ == "__main__":
    raise SystemExit(main())
