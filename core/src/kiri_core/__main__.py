"""Dev terminal for Mr. Kiri (phase 1). The real interface will be the avatar's chat box.

    uv run python -m kiri_core                      # interactive (REPL)
    uv run python -m kiri_core "where is my hyprland config?"   # one question
    uv run python -m kiri_core --serve              # no terminal: serve the avatar over the socket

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
import json
import shlex
import signal
import sys
import time
from collections.abc import Callable
from typing import TextIO

from kiri_core import guide
from kiri_core.agent import Agent, AgentReply, ToolAction, build_registry
from kiri_core.audit import AuditLog
from kiri_core.brains import CLOUD_MODES, TOOL_GROUPS, BrainError, Brains, is_this_machine, prepare_brain, write_brains
from kiri_core.cloud import ClaudeCodeBackend, CloudConfig, CloudService
from kiri_core.confirm import TerminalConfirmer
from kiri_core.context import Context
from kiri_core.ipc import IpcError, IpcServer, default_socket_path
from kiri_core.keys import check_name, has_key, keys_path, save_key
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
  /brain   list the brains (models with their own settings and tools); /brain NAME switches;
           /brain add creates a new one: it asks a few questions and writes it after your yes
           /brain key NAME stores an API key (you type it hidden; it is never shown or logged)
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


class _Cancelled(Exception):
    """The user gave up on /brain add, or an answer cannot be used."""


def _words(answer: str) -> list[str]:
    return [word for word in answer.replace(",", " ").split() if word]


def _number(answer: str, what: str) -> float:
    try:
        return float(answer.replace(",", "."))
    except ValueError:
        raise _Cancelled(f"{answer!r} is not a number ({what}).") from None


def _brain_add(agent: Agent, name: str, input_fn: Callable[[str], str], out: TextIO) -> None:
    """/brain add: ask what the new brain is, show the entry, and write it after a yes."""
    session = agent.session

    def ask(question: str) -> str:
        try:
            return input_fn(question).strip()
        except (EOFError, KeyboardInterrupt):
            print(file=out)
            raise _Cancelled("Cancelled.") from None

    try:
        name = name or ask("Name for the new brain (lowercase, for example qwen): ")
        if not name:
            raise _Cancelled("No name given.")
        prepare_brain(session.brains, name, {"kind": "claude-code"})  # the name alone: valid and free?
        print("What kind of brain is it?", file=out)
        print("  1  a model server you talk to (OpenAI-compatible: PolyStrata, LM Studio, llama.cpp, Ollama)", file=out)
        print("  2  a cloud agent you send tasks to (Claude Code)", file=out)
        kind = {"": "tools", "1": "tools", "2": "claude-code"}.get(ask("Kind [1]: "))
        if kind is None:
            raise _Cancelled("That is not one of the kinds.")
        settings: dict = {"kind": kind}
        if kind == "tools":
            settings["url"] = ask("Address of the server (for example http://localhost:1234/v1): ")
            if not is_this_machine(settings["url"]):
                settings["location"] = "remote"
            model = ask("Model name (Enter: whatever the server has loaded): ")
            key = ask("Name for its API key, if the server needs one (for example venice; Enter: none): ")
            if key:
                settings["key"] = key
                price_in = ask("Price of 1 million input tokens in US dollars (Enter: not counted in the budget): ")
                if price_in:
                    settings["usd_per_mtok_in"] = _number(price_in, "the input price")
                    price_out = ask("Price of 1 million output tokens in US dollars: ")
                    settings["usd_per_mtok_out"] = _number(price_out, "the output price")
                    budget = ask("Budget for one request, in your currency (Enter: the general one): ")
                    if budget:
                        settings["budget_per_request"] = _number(budget, "the budget")
            groups = _words(ask(f"Tool groups, from: {', '.join(TOOL_GROUPS)} (Enter: all of them): "))
            if groups:
                settings["tools"] = groups
        else:
            model = ask("Model (for example sonnet or opus; Enter: the default one): ")
            modes = [m.replace("-", "_") for m in _words(ask(f"Modes, from: {', '.join(CLOUD_MODES)} (Enter: both): "))]
            if modes:
                settings["modes"] = modes
            budget = ask("Budget for one request, in your currency (Enter: the general one): ")
            if budget:
                settings["budget_per_request"] = _number(budget, "the budget")
        if model:
            settings["model"] = model
        timeout = ask("Seconds to wait for an answer (Enter: the usual): ")
        if timeout:
            settings["timeout_s"] = _number(timeout, "the seconds to wait")
        text, block, brains = prepare_brain(session.brains, name, settings)
        print(sanitize(f"This will be added to {session.brains.path}:\n\n{block}"), file=out)
        if settings.get("location") == "remote":
            print("That address is another machine, so it is marked remote: what this brain reads is sent there.", file=out)
        if ask("Write it? [y/N] ").lower() not in ("y", "yes"):
            raise _Cancelled("Not confirmed.")
        write_brains(session.brains.path, text)
    except (_Cancelled, BrainError, OSError) as exc:
        agent.audit.log("brain_add", brain=name, ok=False, error=getattr(exc, "code", "cancelled"))
        print(sanitize(f"{exc} Nothing was written."), file=out)
        return
    session.use(brains)
    agent.audit.log("brain_add", brain=name, kind=kind, location=brains.all[name].location, ok=True)
    how = f"/brain {name}" if kind == "tools" else f"/cloud --brain {name} TASK"
    print(sanitize(f"Added {name}. Use it with {how}."), file=out)
    needs = brains.all[name].key
    if needs and not has_key(needs, session.keys_path):
        print(sanitize(f"First store its key with /brain key {needs}."), file=out)


def _brain_key(agent: Agent, argument: str, secret_fn: Callable[[str], str], out: TextIO) -> None:
    """/brain key NAME: store an API key. It is typed hidden and goes to the keys file only."""
    parts = argument.split()
    if len(parts) != 2:  # also when a key was typed on the command line: that would end up on the screen
        print("Usage: /brain key NAME   (you are then asked for the key; what you type is not shown)", file=out)
        return
    name = parts[1]
    try:
        check_name(name)
        try:
            value = secret_fn(f"Key for {name} (not shown while you type or paste): ").strip()
        except (EOFError, KeyboardInterrupt):
            value = ""
        if not value:
            raise BrainError("cancelled", "No key given.")
        path = save_key(name, value, agent.session.keys_path)
    except (BrainError, OSError) as exc:
        agent.audit.log("brain_key", key=name, ok=False, error=getattr(exc, "code", "os_error"))
        print(sanitize(f"{exc} Nothing was saved."), file=out)
        return
    agent.audit.log("brain_key", key=name, ok=True)
    print(sanitize(f"Stored the key {name} in {path} (only you can read it)."), file=out)


def _brain_command(
    agent: Agent, line: str, out: TextIO, input_fn: Callable[[str], str] = input,
    secret_fn: Callable[[str], str] = getpass.getpass,
) -> None:  # fmt: skip
    """/brain: list the brain profiles, switch the one you are talking to, or add one."""
    session = agent.session
    if session is None:
        print("Brain profiles are not available here.", file=out)
        return
    argument = line.split(maxsplit=1)[1].strip() if " " in line.strip() else ""
    if argument == "add" or argument.startswith("add "):
        _brain_add(agent, argument[3:].strip(), input_fn, out)
        return
    if argument == "key" or argument.startswith("key "):
        _brain_key(agent, argument, secret_fn, out)
        return
    if argument:
        try:
            brain = session.switch(agent, argument)
        except BrainError as exc:
            agent.audit.log("brain_switch", brain=argument, ok=False, error=exc.code)
            print(sanitize(str(exc)), file=out)
            return
        agent.audit.log("brain_switch", brain=brain.name, ok=True, location=brain.location)
        where = "" if brain.location == "local" else " It runs on another machine: what you type is sent there."
        print(sanitize(f"Now talking to {brain.name}. This is a new conversation.{where}"), file=out)
        return
    for brain in session.brains.all.values():
        mark = "*" if agent.brain is not None and brain.name == agent.brain.name else " "
        if brain.kind == "tools":
            where = "this machine" if brain.location == "local" else "another machine"
            details = f"{brain.url} ({where})  tools: {', '.join(brain.tools)}"
            if brain.key:
                stored = has_key(brain.key, session.keys_path)
                details += f"  key: {brain.key} ({'stored' if stored else f'missing: /brain key {brain.key}'})"
            if brain.usd_per_mtok_in is not None:
                details += f"  price: ${brain.usd_per_mtok_in:g}/${brain.usd_per_mtok_out:g} per million tokens"
            elif brain.key:
                details += "  price: not set (not counted in the budget)"
        else:
            budget = f"  budget: {brain.budget_per_request:g} per request" if brain.budget_per_request else ""
            default = "  (default for /cloud)" if brain.name == session.brains.cloud else ""
            details = f"cloud agent  model: {brain.model or 'default'}  modes: {', '.join(brain.modes)}{budget}{default}"
        print(sanitize(f"{mark} {brain.name}  [{brain.kind}]  {details}"), file=out)
    print("Switch with /brain NAME. Cloud agents are used with /cloud. Create one with /brain add.", file=out)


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
        why = "this brain runs on another machine" if agent.off_machine else "no model server is configured"
        print(f"Choosing a model is not available: {why}.", file=out)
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
    secret_fn: Callable[[str], str] = getpass.getpass,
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
    if args == ["--serve"]:
        return serve(agent, out)
    if agent.confirmer is None:
        agent.confirmer = TerminalConfirmer(input_fn, out)

    if args:
        reply = agent.handle(" ".join(args))
        _show(reply, out, err, prefix="", money=_money(agent))
        return 1 if reply.error_code else 0
    return _repl(agent, input_fn, out, err, secret_fn)


def serve(agent: Agent, out: TextIO) -> int:
    """--serve: no terminal; wait for the avatar on the Unix socket until Ctrl-C."""
    try:
        server = IpcServer(agent, default_socket_path())
        server.start()
    except IpcError as exc:
        print(f"[error] {sanitize(str(exc))}", file=out)
        return 2
    print(sanitize(f"Mr. Kiri is listening on {server.path}. Ctrl-C stops him."), file=out, flush=True)

    def stop(signum: int, frame: object) -> None:  # a plain "stop" (systemd, kill) ends as cleanly as Ctrl-C
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous)
        server.close()  # removes the socket file
    return 0


def _repl(
    agent: Agent, input_fn: Callable[[str], str], out: TextIO, err: TextIO,
    secret_fn: Callable[[str], str] = getpass.getpass,
) -> int:  # fmt: skip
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
