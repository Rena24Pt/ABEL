"""Dev terminal for ABEL (phase 1). The real interface will be the avatar's chat box.

    uv run python -m abel_core                      # interactive (REPL)
    uv run python -m abel_core "where is my hyprland config?"   # one question
    uv run python -m abel_core --serve              # no terminal: serve the avatar over the socket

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

import getpass
import os
import json
import shlex
import signal
import sys
from pathlib import Path
import threading
import time
from collections.abc import Callable
from typing import TextIO

from abel_core import guide, rest
from abel_core.agent import Agent, AgentReply, ToolAction, build_registry
from abel_core.audit import AuditLog
from abel_core.brains import CLOUD_MODES, TOOL_GROUPS, BrainError, Brains, is_this_machine, prepare_brain, write_brains
from abel_core.cloud import ClaudeCodeBackend, CloudConfig, CloudService
from abel_core.chats import Chats
from abel_core.codex import CodexBackend
from abel_core.settings import Files
from abel_core.commands import (  # noqa: F401  (HELP and the parser are part of this module's interface)
    CLOUD_USAGE,
    HELP,
    _brain_command,
    _cd_command,
    _memory_command,
    _rest_command,
    _guide_command,
    _model_command,
    normalise,
    parse_cloud_command,
)
from abel_core.confirm import TerminalConfirmer
from abel_core.context import Context
from abel_core.agents_screen import Screen
from abel_core.desk import Desk
from abel_core.desk_store import DeskStore
from abel_core.ipc import IpcError, IpcServer, default_notify_path, default_socket_path, default_voice_path, private_dir, runtime_dir
from abel_core.keys import check_name, has_key, keys_path, save_key
from abel_core.keys import migrate as migrate_keys
from abel_core.llm import LLMConfig, LocalLLM
from abel_core.memory import Memory
from abel_core.models import ModelError, ModelManager
from abel_core.permissions import Policy, PolicyError
from abel_core.reminders import Reminders
from abel_core.session import Session
from abel_core.text import sanitize
from abel_core.tmux import Tmux
from abel_core.tools.opening import Opener

MAX_INPUT_CHARS = 4000
_ARG_PREVIEW_CHARS = 120

def build_agent() -> Agent:
    policy = Policy.load()  # raises PolicyError on a broken policy file
    config = CloudConfig.load(policy.home)  # raises CloudConfigError (a PolicyError) on a broken cloud.toml
    audit = AuditLog()
    moved = migrate_keys(keys_path(policy.home))  # keys still in the plain file are sealed, where this machine can
    if moved:
        audit.log("keys_sealed", keys=moved)
    brains = Brains.load(home=policy.home)  # raises BrainError (a PolicyError) on a broken brains.toml
    cloud = CloudService(policy, config, ClaudeCodeBackend(policy, config), audit, brains=brains,
                         others=(CodexBackend(policy, config),))  # fmt: skip
    session = Session(policy=policy, audit=audit, brains=brains, context=Context(recent_file=audit.path.parent / "recent-folders"), cloud=cloud,
                      desktop=Opener(policy), reminders=Reminders(),
                      memory=Memory(audit.path.parent / "memory.db"), chats=Chats(audit.path.parent / "chats.db"))  # fmt: skip
    return session.agent()


def main(
    argv: list[str] | None = None,
    *,
    agent_factory: Callable[[], Agent] = build_agent,
    input_fn: Callable[[str], str] = input,
    secret_fn: Callable[[str], str] = getpass.getpass,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    args = sys.argv[1:] if argv is None else argv
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if os.geteuid() == 0:
        print("[error] Run ABEL as an ordinary user.", file=err)
        return 2
    try:
        agent = agent_factory()
    except PolicyError as exc:
        print(f"[error] {sanitize(str(exc))}", file=err)
        return 2
    if args == ["--serve"]:
        return serve(agent, out)
    if agent.confirmer is None:
        agent.confirmer = TerminalConfirmer(input_fn, out)

    if args:
        reply = agent.handle(" ".join(args))
        _show(reply, out, err, prefix="", money=_money(agent))
        return 1 if reply.error_code else 0
    return _repl(agent, input_fn, out, err, secret_fn)


def _avatar_process(pid: int) -> bool:
    target = Path(__file__).resolve().parents[3] / "avatar" / "target"
    for profile in ("release", "debug"):
        try:
            if Path(f"/proc/{pid}/exe").samefile(target / profile / "abel-avatar"):
                return True
        except OSError:
            continue
    return False


def serve(agent: Agent, out: TextIO) -> int:
    """--serve: no terminal; wait for the avatar on the Unix socket until Ctrl-C."""
    try:
        home = agent.policy.home if agent.policy is not None else Path.home()
        state = agent.audit.path.parent
        desk = Desk(DeskStore(state / "desk.db"), Tmux(private_dir() / "tmux.sock"), agent.audit,
                    terminal=agent.policy.terminal if agent.policy is not None else None, screen=Screen(runtime_dir() / "abel-agents"))  # fmt: skip
        server = IpcServer(agent, default_socket_path(), avatar_check=_avatar_process, notify_path=default_notify_path(),
                           voice_path=default_voice_path(),
                           files=Files.default(home), rebuild=build_agent, desk=desk)  # settings can be changed from the avatar
        server.start()
    except IpcError as exc:
        print(f"[error] {sanitize(str(exc))}", file=out)
        return 2
    print(sanitize(f"ABEL is listening on {server.path}. Ctrl-C stops her."), file=out, flush=True)

    def stop(signum: int, frame: object) -> None:  # a plain "stop" (systemd, kill) ends as cleanly as Ctrl-C
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, stop)
    watching = threading.Event()
    threading.Thread(target=rest.watch, args=(agent.rest, watching), daemon=True).start()  # is a game running?
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        watching.set()
        signal.signal(signal.SIGTERM, previous)
        server.close()  # removes the socket file
        desk.close()  # stop the private display before the core finishes its conversation
        agent.end_conversation()  # what the last conversation was about, if a model is there to say
    return 0


def _repl(
    agent: Agent, input_fn: Callable[[str], str], out: TextIO, err: TextIO,
    secret_fn: Callable[[str], str] = getpass.getpass,
) -> int:  # fmt: skip
    print("ABEL dev terminal. Type /help for commands.", file=out)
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
            line = normalise(line)  # /load and /unload are /model
            if line in ("/quit", "/exit"):
                return 0
            if line == "/help":
                print(HELP, file=out)
            elif line in ("/reset", "/clear"):
                agent.new_conversation()
                print("Conversation forgotten.", file=out)
            elif line == "/cd" or line.startswith("/cd "):
                _cd_command(agent, line, out)
            elif line == "/rest" or line.startswith("/rest "):
                _rest_command(agent, line, out)
            elif line == "/memory" or line.startswith("/memory "):
                _memory_command(agent, line, out)
            elif line == "/guide" or line.startswith("/guide "):
                _guide_command(line, out)
            elif line == "/brain" or line.startswith("/brain "):
                _brain_command(agent, line, out, input_fn, secret_fn)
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
                _show(reply, out, err, prefix="abel> ", money=_money(agent))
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
        _show(reply, out, err, prefix="abel> ", money=_money(agent))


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
        prefix = "abel (cloud)> " if prefix else prefix
    elif reply.cost_usd:  # an answer from a priced brain
        cost = money(reply.cost_usd) if money else f"${reply.cost_usd:.4f}"
        print(f"  · this answer: about {cost} (estimate)", file=out)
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
