"""Dev terminal for Mr. Kiri (phase 1). The real interface will be the avatar's chat box.

    uv run python -m kiri_core                      # interactive (REPL)
    uv run python -m kiri_core "where is my hyprland config?"   # one question

In the REPL, ``/cloud <task>`` sends a task straight to the cloud brain (after a
confirmation that shows exactly what leaves the machine).

Under every answer it lists the tool calls that actually ran, from the agent's own
record: what the model *says* it did is not evidence (see docs/DECISIONS.md, step 0).

Everything printed is passed through ``sanitize`` (``text.py``): model output can contain
text from files it read, and a terminal escape sequence in it could rewrite the screen or
set the clipboard (OSC 52). Control characters other than newline and tab are shown escaped.

Actions above the read level ask for a yes in the terminal first (``TerminalConfirmer``).

Exit codes: 0 ok, 1 the request failed (e.g. model server down), 2 bad configuration.
"""

from __future__ import annotations

import json
import shlex
import sys
import time
from collections.abc import Callable
from typing import TextIO

from kiri_core import guide
from kiri_core.agent import Agent, AgentReply, ToolAction, build_registry
from kiri_core.audit import AuditLog
from kiri_core.brains import BrainError, Brains
from kiri_core.cloud import ClaudeCodeBackend, CloudConfig, CloudService
from kiri_core.confirm import TerminalConfirmer
from kiri_core.context import Context
from kiri_core.llm import LLMConfig, LocalLLM
from kiri_core.models import ModelError, ModelManager
from kiri_core.permissions import Policy, PolicyError
from kiri_core.reminders import Reminders
from kiri_core.session import Session
from kiri_core.text import sanitize
from kiri_core.tools.opening import Opener

MAX_INPUT_CHARS = 4000
_ARG_PREVIEW_CHARS = 120

CLOUD_USAGE = (
    "Usage: /cloud [--brain NAME] [--mode read-only|workspace] [--model NAME] [--budget AMOUNT] "
    "[--folder PATH]... [--new] <task>"
)
_CLOUD_MODES = {"read-only": "read_only", "read_only": "read_only", "workspace": "workspace"}

HELP = f"""\
Commands:
  /help    show this help
  /guide   the user guide: how to use and set up Mr. Kiri; /guide TOPIC shows one topic
  /reset   forget the conversation so far (the cloud one too)
  /cloud   send a task straight to the cloud brain; you confirm before anything is sent
           {CLOUD_USAGE}
           --mode: read-only (default) reads the folders you share; workspace lets it write, run
                   code and use the web inside a sandbox, in your workspace folder only
           --folder: a folder it may read (repeatable, read-only mode)
           --new: start a new cloud conversation
  /cd      show the current folder; /cd PATH sets it ("this repo", "here")
  /brain   list the brains (models with their own settings and tools); /brain NAME switches
  /model   list the local models; /model NAME switches; /model unload frees the memory
  /quit    leave (Ctrl-D works too)
Anything else is sent to Mr. Kiri. Ctrl-C cancels the current question."""


def build_agent() -> Agent:
    policy = Policy.load()  # raises PolicyError on a broken policy file
    config = CloudConfig.load(policy.home)  # raises CloudConfigError (a PolicyError) on a broken cloud.toml
    audit = AuditLog()
    brains = Brains.load(home=policy.home)  # raises BrainError (a PolicyError) on a broken brains.toml
    cloud = CloudService(policy, config, ClaudeCodeBackend(policy, config), audit, brains=brains)
    session = Session(policy=policy, audit=audit, brains=brains, context=Context(), cloud=cloud,
                      desktop=Opener(policy), reminders=Reminders())  # fmt: skip
    return session.agent()


def _guide_command(line: str, out: TextIO) -> None:
    """/guide: list the guide's topics, or show one."""
    topics = guide.topics()
    wanted = line.split(maxsplit=1)[1].strip().lower() if " " in line.strip() else ""
    if wanted in topics:
        print(topics[wanted], file=out)
        return
    if wanted:
        print(sanitize(f"There is no topic called {wanted!r}."), file=out)
    print("The guide has these topics:", file=out)
    for name, section in topics.items():
        print(f"  /guide {name:14} {guide.summary(section)}", file=out)


def _brain_command(agent: Agent, line: str, out: TextIO) -> None:
    """/brain: list the brain profiles, or switch the one you are talking to."""
    session = agent.session
    if session is None:
        print("Brain profiles are not available here.", file=out)
        return
    argument = line.split(maxsplit=1)[1].strip() if " " in line.strip() else ""
    if argument:
        try:
            brain = session.switch(agent, argument)
        except BrainError as exc:
            agent.audit.log("brain_switch", brain=argument, ok=False, error=exc.code)
            print(sanitize(str(exc)), file=out)
            return
        agent.audit.log("brain_switch", brain=brain.name, ok=True)
        print(sanitize(f"Now talking to {brain.name}. This is a new conversation."), file=out)
        return
    for brain in session.brains.all.values():
        mark = "*" if agent.brain is not None and brain.name == agent.brain.name else " "
        if brain.kind == "tools":
            where = "this machine" if brain.location == "local" else "another machine"
            details = f"{brain.url} ({where})  tools: {', '.join(brain.tools)}"
        else:
            budget = f"  budget: {brain.budget_per_request:g} per request" if brain.budget_per_request else ""
            default = "  (default for /cloud)" if brain.name == session.brains.cloud else ""
            details = f"cloud agent  model: {brain.model or 'default'}  modes: {', '.join(brain.modes)}{budget}{default}"
        print(sanitize(f"{mark} {brain.name}  [{brain.kind}]  {details}"), file=out)
    print("Switch with /brain NAME. Cloud agents are used with /cloud.", file=out)


def _cd_command(agent: Agent, line: str, out: TextIO) -> None:
    """/cd: show or set the folder that "here" and "this repo" refer to."""
    if agent.context is None or agent.policy is None:
        print("A current folder is not available here.", file=out)
        return
    argument = line.split(maxsplit=1)[1].strip() if " " in line.strip() else ""
    if argument:
        try:
            agent.context.change(agent.policy, argument)
        except ValueError as exc:
            print(sanitize(str(exc)), file=out)
            return
    if agent.context.cwd is None:
        print("No current folder. Set one with /cd PATH.", file=out)
    else:
        print(sanitize(f"Current folder: {agent._short(agent.context.cwd)}"), file=out)


def _model_command(agent: Agent, line: str, out: TextIO) -> None:
    """/model: list the local models, switch to one, or unload the current one."""
    if agent.models is None:
        print("Choosing a model is not available: no model server is configured.", file=out)
        return
    argument = line.split(maxsplit=1)[1].strip() if " " in line.strip() else ""
    try:
        if not argument:
            for m in agent.models.list():
                context = f"{m.context // 1024}K context" if m.context else ""
                vram = f"VRAM {m.vram_gb[0]:g}-{m.vram_gb[1]:g} GB" if m.vram_gb else ""
                details = "  ".join(x for x in (m.status, context, vram, m.problem or "") if x)
                print(sanitize(f"{'*' if m.current else ' '} {m.id}  ({m.name})  {details}"), file=out)
            print("Switch with /model NAME. Free the memory with /model unload.", file=out)
        elif argument == "unload":
            agent.models.unload()
            agent.audit.log("model_unload", ok=True)
            print("Model unloaded: its memory is free. The next question loads it again.", file=out)
        else:
            print(sanitize(f"Loading {argument}... (this can take a while)"), file=out)
            start = time.monotonic()
            try:
                info = agent.models.switch(argument)
            except ModelError as exc:
                agent.audit.log("model_switch", model=argument, ok=False, error=exc.code)
                raise
            use_model = getattr(agent.llm, "use_model", None)
            if use_model is not None:
                use_model(info.id)
            agent.audit.log("model_switch", model=info.id, ok=True, duration_ms=int((time.monotonic() - start) * 1000))
            print(sanitize(f"Now using {info.id} ({info.name})."), file=out)
    except ModelError as exc:
        print(sanitize(str(exc)), file=out)


def parse_cloud_command(line: str) -> dict | None:
    """Options and task of a ``/cloud`` line, or None when it is not valid.

    Options come first; everything after them is the task, so a task may contain dashes.
    """
    try:
        tokens = shlex.split(line)[1:]
    except ValueError:  # an unbalanced quote: fall back to plain words
        tokens = line.split()[1:]
    options: dict = {"folders": []}
    i = 0
    while i < len(tokens) and tokens[i].startswith("--"):
        flag = tokens[i]
        if flag == "--new":
            options["new_session"] = True
            i += 1
            continue
        if flag not in ("--model", "--budget", "--folder", "--mode", "--brain") or i + 1 >= len(tokens):
            return None
        value = tokens[i + 1]
        if flag == "--model":
            options["model"] = value
        elif flag == "--brain":
            options["brain"] = value
        elif flag == "--mode":
            if value not in _CLOUD_MODES:
                return None
            options["mode"] = _CLOUD_MODES[value]
        elif flag == "--folder":
            options["folders"].append(value)
        else:
            try:
                options["budget"] = float(value)  # in the user's currency
            except ValueError:
                return None
        i += 2
    task = " ".join(tokens[i:])
    if not task:
        return None
    options["task"] = task
    return options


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
    if agent.confirmer is None:
        agent.confirmer = TerminalConfirmer(input_fn, out)

    if args:
        reply = agent.handle(" ".join(args))
        _show(reply, out, err, prefix="", money=_money(agent))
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
                agent.reset()
                print("Conversation forgotten.", file=out)
            elif line == "/cd" or line.startswith("/cd "):
                _cd_command(agent, line, out)
            elif line == "/guide" or line.startswith("/guide "):
                _guide_command(line, out)
            elif line == "/brain" or line.startswith("/brain "):
                _brain_command(agent, line, out)
            elif line == "/model" or line.startswith("/model "):
                try:
                    _model_command(agent, line, out)
                except KeyboardInterrupt:
                    print("[interrupted]", file=out)
            elif line == "/cloud" or line.startswith("/cloud "):
                options = parse_cloud_command(line)
                if options is None:
                    print(CLOUD_USAGE, file=out)
                    continue
                task = options.pop("task")
                if "budget" in options:  # the user types their own currency; the cloud brain counts in dollars
                    amount = options.pop("budget")
                    options["budget_usd"] = agent.cloud.config.to_usd(amount) if agent.cloud else amount
                try:
                    reply = agent.handle_cloud(task, **options)
                except KeyboardInterrupt:
                    print("[interrupted]", file=out)
                    continue
                _show(reply, out, err, prefix="kiri> ", money=_money(agent))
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
        _show(reply, out, err, prefix="kiri> ", money=_money(agent))


def _money(agent: Agent) -> Callable[[float], str]:
    """Format a dollar amount in the user's currency (plain dollars when no cloud brain is set up)."""
    return agent.cloud.config.money if agent.cloud else (lambda usd: f"${usd:.2f}")


def _show(
    reply: AgentReply, out: TextIO, err: TextIO, prefix: str, money: Callable[[float], str] | None = None
) -> None:
    for action in reply.actions:
        print(f"  · {_describe(action)}", file=out)
    if reply.error_code:
        print(f"[error] {sanitize(reply.text)}", file=err)
        return
    if reply.source == "cloud":
        cost = "cost unknown"
        if reply.cost_usd is not None:
            cost = "about " + (money(reply.cost_usd) if money else f"${reply.cost_usd:.4f}")
        print(f"  · cloud run: {cost} (estimate)", file=out)
        prefix = "kiri (cloud)> " if prefix else prefix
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
