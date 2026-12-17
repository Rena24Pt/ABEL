"""ABEL's own commands (everything that starts with "/"): never sent to a model.

Used by the dev terminal and, through the IPC server, by the avatar's chat box. A command writes
what it has to say to ``out``; the ones that need a typed answer (``/brain add``) or a hidden
one (``/brain key``) only work in the terminal.
"""

from __future__ import annotations

import getpass
import io
import shlex
import time
from collections.abc import Callable
from typing import Any, TextIO

from abel_core import guide
from abel_core.agent import Agent
from abel_core import chat_commands
from abel_core.brains import CLOUD_MODES, CODEX_MODES, TOOL_GROUPS, BrainError, is_this_machine, prepare_brain, write_brains
from abel_core.keys import check_name, has_key, is_sealed, save_key
from abel_core.memory import MemoryError_
from abel_core.models import ModelError
from abel_core.text import sanitize

CLOUD_USAGE = (
    "Usage: /cloud [--brain NAME] [--mode read-only|workspace|full] [--model NAME] [--budget AMOUNT] "
    "[--folder PATH]... [--new] <task>"
)
_CLOUD_MODES = {"read-only": "read_only", "read_only": "read_only", "workspace": "workspace", "full": "full"}

HELP = f"""\
Commands:
  /help    show this help
  /guide   the user guide: how to use and set up ABEL; /guide TOPIC shows one topic
  /reset   forget the conversation so far (the cloud one too)
  /cloud   send a task straight to the cloud brain; you confirm before anything is sent
           {CLOUD_USAGE}
           --mode: read-only (default) reads the folders you share; workspace lets it write, run
                   code and use the web inside a sandbox, in your workspace folder only; full
                   lets a brain you trust work in your current folder (/cd), where you approve
                   every step that changes or runs something
           --folder: a folder it may read (repeatable, read-only mode)
           --new: start a new cloud conversation
  /cd      show the current folder; /cd PATH sets it ("this repo", "here")
  /brain   list the brains (models with their own settings and tools); /brain NAME switches;
           /brain add creates a new one: it asks a few questions and writes it after your yes
           /brain key NAME stores an API key (you type it hidden; it is never shown or logged)
  /memory  what ABEL remembers about you and of earlier conversations;
           /memory forget N removes fact N, /memory forget cN removes conversation note cN
  /save    keep this conversation as a saved chat (and every turn after); /save TITLE names it
  /chats   the saved chats: /chats open N continues one; /chats new FOLDER starts one in a folder;
           /chats rename N TITLE, /chats move N FOLDER, /chats delete N sure
  /folder  folders for saved chats: /folder add NAME; each can have its own instructions
           (/folder instructions NAME TEXT) and brain (/folder brain NAME BRAIN)
  /rest    is she resting (she does by herself while a game runs)? /rest on rests now,
           /rest off wakes her
  /load    load a local model: /load NAME; without a name it lists them
  /hub     find model packs for the local server on Hugging Face: /hub search TEXT,
           /hub files OWNER/NAME; /hub get OWNER/NAME FILE downloads one after your yes
  /unload  free the model's memory; your next question (or /load) loads a model again
  /model   list the local models; /model NAME switches; /model unload frees the memory
  /quit    leave (Ctrl-D works too)
Anything else is sent to ABEL. Ctrl-C cancels the current question."""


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
        print("  2  a cloud agent you send tasks to: Claude Code", file=out)
        print("  3  a cloud agent you send tasks to: Codex (uses your ChatGPT login; read-only and workspace modes)", file=out)
        kind = {"": "tools", "1": "tools", "2": "claude-code", "3": "codex"}.get(ask("Kind [1]: "))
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
            offered = CODEX_MODES if kind == "codex" else CLOUD_MODES
            modes = [m.replace("-", "_") for m in _words(ask(f"Modes, from: {', '.join(offered)} (Enter: read_only and workspace): "))]
            if modes:
                settings["modes"] = modes
            budget = "" if kind == "codex" else ask("Budget for one request, in your currency (Enter: the general one): ")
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
    sealed = is_sealed(name, agent.session.keys_path)
    how = "sealed: it can only be opened on this PC, by you" if sealed else "in a plain file only you can read: this system cannot seal keys"
    print(sanitize(f"Stored the key {name} in {path} ({how})."), file=out)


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
                how = ("stored, sealed" if is_sealed(brain.key, session.keys_path) else "stored, NOT sealed: in a plain file") if stored else ""
                details += f"  key: {brain.key} ({how if stored else f'missing: /brain key {brain.key}'})"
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
            print("Load one with /load NAME. Free the memory with /unload.", file=out)
        elif argument == "unload":  # a model of that name: /load unload, which is /model load unload
            agent.models.unload()
            agent.audit.log("model_unload", ok=True)
            print("Model unloaded: its memory is free. Your next question loads it again; /load NAME loads another.", file=out)
        else:
            argument = argument[5:].strip() if argument.startswith("load ") else argument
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


def _direct_command(agent: Agent, line: str, out: TextIO) -> None:
    """``/direct`` lists the direct chat's settings; ``/direct set KEY VALUE`` changes one
    ("default" unsets it); ``/direct clear`` forgets its conversation."""
    from abel_core import direct  # noqa: PLC0415

    chat = direct.for_agent(agent)
    if chat is None:
        print("There is no model server on this machine to talk to directly.", file=out)
        return
    _, _, rest = line.partition(" ")
    verb, _, more = rest.strip().partition(" ")
    if verb == "clear" and not more.strip():
        chat.clear()
        print("The direct conversation is forgotten.", file=out)
    elif verb == "set" and more.strip():
        key, _, value = more.strip().partition(" ")
        problem = chat.set(key, value)
        agent.audit.log("direct_setting", key=sanitize(key)[:40], ok=problem is None)  # the value stays out: a system text is the owner's writing
        print(sanitize(problem) if problem else f"Direct chat: {key} is now {dict((k, v) for k, v, _ in chat.described())[key]}.", file=out)
    elif verb in ("load", "unload") and (verb == "load") == bool(more.strip()):
        # The model in the server's memory, changed from the direct chat's page. ABEL's own brain is
        # not told: a brain that names its model takes it back with its next question.
        manager = getattr(agent, "models", None)
        if manager is None:
            print("No model server is set up that can load a model.", file=out)
            return
        try:
            if verb == "load":
                model = manager.switch(more.strip())
                print(f"{sanitize(model.id)} is loaded. The direct chat talks to it now.", file=out)
            else:
                manager.unload()
                print("The model is unloaded: its memory is free.", file=out)
            agent.audit.log("direct_model", action=verb, model=sanitize(more.strip())[:60], ok=True)
        except Exception as exc:  # noqa: BLE001  (ModelError and whatever the server did)
            agent.audit.log("direct_model", action=verb, model=sanitize(more.strip())[:60], ok=False)
            print(sanitize(str(exc))[:300] or "The model server refused.", file=out)
    elif not rest.strip():
        print("The direct chat talks straight to the local model: no persona, no tools, no memory.", file=out)
        for key, shown, what in chat.described():
            print(f"  {key}: {sanitize(shown)[:80]}  ({what})", file=out)
        print("Change one with /direct set KEY VALUE ('default' unsets it); /direct clear forgets its conversation;", file=out)
        print("/direct load NAME and /direct unload change the model in memory.", file=out)
    else:
        print("Usage: /direct [set KEY VALUE | clear | load NAME | unload]", file=out)


HUB_USAGE = "Usage: /hub search [TEXT] | /hub next | /hub previous | /hub files OWNER/NAME | /hub web OWNER/NAME | /hub get OWNER/NAME FILE | /hub cancel | /hub discard FILE | /hub install FILE [NAME] | /hub remove NAME | /hub context NAME TOKENS | /hub restart | /hub fits on|off | /hub back"


def _hub_command(agent: Agent, line: str, out: TextIO) -> None:
    """The model hub: the owner's own search and download of model packs (never a tool)."""
    import uuid  # noqa: PLC0415

    from abel_core import hub as hubs  # noqa: PLC0415
    from abel_core import hub_config as cfg  # noqa: PLC0415
    from abel_core.tools.base import ConfirmRequest, PermissionLevel  # noqa: PLC0415

    hub = hubs.for_agent(agent)
    words = line.split()[1:]
    verb, rest = (words[0] if words else ""), words[1:]
    log = agent.audit.log
    hub.problem = ""  # what went wrong before is not said again under a new command
    try:
        if verb in ("search", "next", "previous", "") and (verb in ("search", "") or not rest):
            text = " ".join(rest)
            found = hub.more() if verb == "next" else hub.less() if verb == "previous" else hub.search(text)
            log("hub_search", chars=len(hub.query), results=len(found), page=hub.at + 1)  # how much was asked, not what
            machine = hub.machine()
            print(f"{len(found)} repositor{'y' if len(found) == 1 else 'ies'} with model packs:" if found else "Nothing by that name has a model pack.", file=out)
            for repo in found:
                print(f"  {sanitize(repo.id)}  ({hubs.counts(repo)})  {hubs.best(repo, machine)}", file=out)
            if found and (hub.at or hub.has_more):
                print(f"Page {hub.at + 1}." + (" /hub next shows more." if hub.has_more else " That is the last one."), file=out)
        elif verb == "files" and len(rest) == 1:
            repo = hub.open(rest[0])
            machine = hub.machine()
            print(f"{sanitize(repo.id)}:" if repo.packs else f"{sanitize(repo.id)} has no model pack.", file=out)
            for pack in repo.packs or ():
                print(f"  {sanitize(pack.name)}  {hubs.size_text(pack.size)}  {hubs.fit(pack.size, machine).line}", file=out)
        elif verb == "web" and len(rest) == 1:
            # The owner's own click: the repository's page on the one site, in their browser. The
            # address is built here from a checked name, never taken from the site's answers.
            from abel_core.tools import opening  # noqa: PLC0415
            from abel_core.tools.base import ToolError  # noqa: PLC0415

            address = hubs.page_of(rest[0])
            try:
                opening.Opener(agent.policy).open(address)
            except ToolError as exc:
                raise hubs.HubError(str(exc)) from None
            log("hub_web", repo=hubs.repo_name(rest[0]))
            print(f"Opened {address} in your browser.", file=out)
        elif verb == "fits" and rest in (["on"], ["off"]):
            hub.only_fits = rest == ["on"]
            print("The list shows only what runs on this machine." if hub.only_fits else "The list shows every model pack.", file=out)
        elif verb == "back" and not rest:
            hub.back()
            print("Back to the list.", file=out)
        elif verb == "get" and len(rest) == 2:
            _hub_not_private(agent, hub.folder)
            repo, pack, already = hub.check(rest[0], rest[1])
            import shutil  # noqa: PLC0415

            free = shutil.disk_usage(hub.folder).free
            verdict = hubs.fit(pack.size, hub.machine())
            details = (("Repository", repo), ("By", repo.split("/", 1)[0] + (" (the model server's author)" if repo.startswith(hubs.ENGINE_MAKER + "/") else " (a third party)")),
                       ("File", pack.name), ("Size", hubs.size_text(pack.size) + (f", {hubs.size_text(already)} already here" if already else "")),
                       ("SHA-256", pack.sha256), ("On this machine", verdict.line), ("Into", str(hub.folder)),
                       ("Disk", f"{hubs.size_text(free)} free now, {hubs.size_text(free - (pack.size - already))} after"),
                       ("From", "huggingface.co, which sees this machine's address"))  # fmt: skip
            request = ConfirmRequest(uuid.uuid4().hex[:12], "hub_download", PermissionLevel.CHANGE, f"Download {pack.name} ({hubs.size_text(pack.size)}) from the internet?", details)
            if agent.confirmer.confirm(request) is not True:
                log("hub_download", repo=repo, file=pack.name, size=pack.size, outcome="declined")
                print("Nothing was downloaded.", file=out)
                return
            hub.start(repo, pack)
            log("hub_download", repo=repo, file=pack.name, size=pack.size, sha256=pack.sha256, outcome="started")
            print(f"Downloading {sanitize(pack.name)}.", file=out)
        elif verb == "cancel" and not rest:
            stopped = hub.cancel()
            if stopped:
                log("hub_cancel", file=hub.progress.file if hub.progress else "")
            print("Stopping. What arrived is kept, and Download goes on from there." if stopped else "No download is running.", file=out)
        elif verb == "discard" and len(rest) == 1:
            gone = hub.discard(hubs.file_name(rest[0]))
            log("hub_discard", file=sanitize(rest[0])[:160], ok=gone)
            print("The unfinished download is thrown away." if gone else "There is no unfinished download by that name (or one is running).", file=out)
        elif verb == "install" and len(rest) in (1, 2):
            _hub_install(agent, hub, rest, out)
        elif verb == "remove" and len(rest) == 1:
            _hub_remove(agent, hub, rest[0], out)
        elif verb == "context" and len(rest) == 2:
            _hub_context(agent, hub, rest[0], rest[1], out)
        elif verb == "restart" and not rest:
            _hub_restart(agent, hub, out)
        else:
            print(HUB_USAGE, file=out)
    except (hubs.HubError, cfg.ConfigError) as exc:
        hub.problem = sanitize(str(exc))[:300]
        print(hub.problem, file=out)


def _hub_not_private(agent: Agent, *places: Any) -> None:
    """The hub writes only where the owner's own rules let anything be read: a models folder or a
    config file set to one of the private places (keys, passwords) is refused, whatever the settings say."""
    from abel_core import hub as hubs  # noqa: PLC0415
    from abel_core.permissions import PathDenied  # noqa: PLC0415

    check = getattr(agent.policy, "check_read", None)
    for place in places:
        if place is None or check is None:
            continue
        try:
            check(place)
        except PathDenied as exc:
            if exc.code == "denied_path":  # outside the allowed folders is the owner's own choice; a private place is not
                raise hubs.HubError("That place is one of your private ones, so the hub does not write there. Choose another on the Privacy page.") from None


def _hub_asks(agent: Agent, action: str, summary: str, details: tuple[tuple[str, str], ...]) -> bool:
    import uuid  # noqa: PLC0415

    from abel_core.tools.base import ConfirmRequest, PermissionLevel  # noqa: PLC0415

    return agent.confirmer.confirm(ConfirmRequest(uuid.uuid4().hex[:12], action, PermissionLevel.CHANGE, summary, details)) is True


def _hub_install(agent: Agent, hub: Any, words: list[str], out: TextIO) -> None:
    """Name a downloaded pack in the model server's config file (after a yes), then offer the restart."""
    import json  # noqa: PLC0415

    from abel_core import hub as hubs  # noqa: PLC0415
    from abel_core import hub_config as cfg  # noqa: PLC0415

    name = hubs.file_name(words[0])
    if hub.folder is None or not (hub.folder / name).is_file():
        raise hubs.HubError(f"{name} is not in the models folder.")
    alias = cfg.check_alias(words[1]) if len(words) == 2 else cfg.alias_for(name)
    config = getattr(agent.policy, "model_config", None)
    if config is None:
        print("No config file is set for the model server: name it on the Privacy page, or add this to its list of models yourself and restart it.", file=out)
        print(json.dumps({"model": str(hub.folder / name), "alias": alias}, indent=2), file=out)
        return
    _hub_not_private(agent, config, hub.folder)
    old = cfg.read(config)
    entry = cfg.entry_for(old, cfg.written_as(config, hub.folder / name), alias)
    new = cfg.added(old, entry)
    details = (("File", name), ("Name on the server", alias), ("Entry", json.dumps(entry)), ("Config file", str(config)),
               ("Backup", "kept beside it, with today's date"), ("Then", "the server sees it after a restart: you are asked next"))  # fmt: skip
    if not _hub_asks(agent, "hub_install", f"Add {name} to the model server as {alias}?", details):
        agent.audit.log("hub_install", file=name, alias=alias, outcome="declined")
        print("Nothing was changed.", file=out)
        return
    backup = cfg.write(config, old, new)
    hub.restart_due = True
    agent.audit.log("hub_install", file=name, alias=alias, outcome="done", backup=backup.name)
    print(f"{alias} is in the model server's config file.", end=" ", file=out)
    _hub_restart(agent, hub, out)


def _hub_remove(agent: Agent, hub: Any, alias: str, out: TextIO) -> None:
    """Take a model out of the server's config file and move its pack to the trash (after a yes)."""
    from abel_core import hub as hubs  # noqa: PLC0415
    from abel_core import hub_config as cfg  # noqa: PLC0415

    config = getattr(agent.policy, "model_config", None)
    if config is None:
        raise hubs.HubError("No config file is set for the model server, so there is nothing to take a model out of.")
    _hub_not_private(agent, config, hub.folder)
    old = cfg.read(config)
    new, gone = cfg.removed(old, alias)
    file = cfg.model_path(config, str(gone.get("model", "")))
    # Only a pack in the models folder is moved to the trash; a file anywhere else is left where it is.
    ours = (hub.folder is not None and file.name.endswith(hubs.ENDING) and file.is_file() and not file.is_symlink()
            and file.parent.resolve() == hub.folder.resolve())  # fmt: skip
    # A file that another model of the server still uses stays, whatever folder it is in.
    shared = any(cfg.model_path(config, str(m.get("model", ""))).resolve() == file.resolve() for m in cfg.models(new))
    ours = ours and not shared
    what = "left where it is: another model on the server uses it" if shared else "moved to the trash, not deleted" if ours else "left where it is"
    details = (("Name on the server", alias), ("File", str(file)), ("The file", what),
               ("Config file", str(config)), ("Backup", "kept beside it, with today's date"), ("Note", "a brain that names this model will find it gone"))  # fmt: skip
    if not _hub_asks(agent, "hub_remove", f"Remove {alias} from the model server?", details):
        agent.audit.log("hub_remove", alias=alias, outcome="declined")
        print("Nothing was changed.", file=out)
        return
    backup = cfg.write(config, old, new)
    hub.restart_due = True
    trashed = cfg.trash(file, hub.run) if ours else False
    agent.audit.log("hub_remove", alias=alias, outcome="done", trashed=trashed, backup=backup.name)
    where = "its file is in the trash" if trashed else "its file was left where it is"
    print(f"{alias} is out of the model server's config file; {where}.", end=" ", file=out)
    _hub_restart(agent, hub, out)


def _hub_context(agent: Agent, hub: Any, alias: str, tokens: str, out: TextIO) -> None:
    """Set how long a model's context is in the server's config file (after a yes), then offer the restart."""
    from abel_core import hub as hubs  # noqa: PLC0415
    from abel_core import hub_config as cfg  # noqa: PLC0415

    size = int(tokens) if tokens.isascii() and tokens.isdigit() and len(tokens) <= 8 else -1
    config = getattr(agent.policy, "model_config", None)
    if config is None:
        raise hubs.HubError("No config file is set for the model server: name it on the Privacy page, or change max-context there yourself and restart it.")
    _hub_not_private(agent, config)
    old = cfg.read(config)
    new, before = cfg.with_context(old, alias, size)
    details = (("Model", alias), ("Context", f"{before:,} → {size:,} tokens" if before else f"{size:,} tokens (the server's own default before)"),
               ("Note", "a longer context takes more graphics memory: if it does not fit, the server says so when it loads the model. The backup puts it back"),
               ("Config file", str(config)), ("Backup", "kept beside it, with today's date"), ("Then", "the server reads it after a restart: you are asked next"))  # fmt: skip
    if not _hub_asks(agent, "hub_context", f"Give {alias} a context of {size:,} tokens?", details):
        agent.audit.log("hub_context", alias=alias, old=before, new=size, outcome="declined")
        print("Nothing was changed.", file=out)
        return
    backup = cfg.write(config, old, new)
    hub.restart_due = True
    agent.audit.log("hub_context", alias=alias, old=before, new=size, outcome="done", backup=backup.name)
    print(f"{alias} has a context of {size:,} tokens in the model server's config file.", end=" ", file=out)
    _hub_restart(agent, hub, out)


def _hub_restart(agent: Agent, hub: Any, out: TextIO) -> None:
    """Restart the model server's service: the one unit named in the settings, after a yes every time."""
    from abel_core import hub_config as cfg  # noqa: PLC0415

    unit = getattr(agent.policy, "model_unit", None)
    if unit is None:
        print("No service is set for the model server: restart it yourself for the change to count.", file=out)
        return
    details = (("Service", unit), ("Command", f"systemctl --user restart {unit}"), ("Note", "a loaded model is unloaded; your next question loads one again"))
    if not _hub_asks(agent, "hub_restart", "Restart the model server now?", details):
        agent.audit.log("hub_restart", unit=unit, outcome="declined")
        print("The model server reads the change after its next restart.", file=out)
        return
    try:
        cfg.restart(unit, hub.run)
    except cfg.ConfigError:
        agent.audit.log("hub_restart", unit=unit, outcome="failed")
        raise
    hub.restart_due = False
    agent.audit.log("hub_restart", unit=unit, outcome="done")
    print("The model server was restarted.", file=out)


def _server_command(agent: Agent, line: str, out: TextIO) -> None:
    """``/server`` lists the model server's own defaults; ``/server set KEY VALUE`` changes one."""
    from abel_core import direct  # noqa: PLC0415

    server = direct.server_for(agent)
    if server is None:
        print("There is no model server on this machine.", file=out)
        return
    _, _, rest = line.partition(" ")
    verb, _, more = rest.strip().partition(" ")
    if verb == "set" and more.strip():
        key, _, value = more.strip().partition(" ")
        problem = server.set(key, value)
        agent.audit.log("server_setting", key=sanitize(key)[:40], value=sanitize(value)[:40], ok=problem is None)
        when = "It is sent with each request from now on." if server.kept else "It is used from the next load of the model."
        print(sanitize(problem) if problem else f"Model server: {key} set to {sanitize(value) or 'default'}. {when}", file=out)
    elif not rest.strip():
        listed = server.listed()
        if not listed:
            print("This model server has no settings that can be changed from here (or it is not running).", file=out)
            return
        for setting in listed:
            print(f"  {setting.key}: {sanitize(setting.value)}  ({sanitize(setting.help)})", file=out)
        when = "It is sent with each request from now on." if server.kept else "It is used from the next load of the model."
        print(f"Change one with /server set KEY VALUE ('default' unsets it). {when}", file=out)
    else:
        print("Usage: /server [set KEY VALUE]", file=out)


def _rest_command(agent: Agent, line: str, out: TextIO) -> None:
    """``/rest`` says whether she rests; ``/rest on`` rests now; ``/rest off`` wakes her."""
    words = line.split()[1:]
    if words == ["on"]:
        agent.rest.rest()
    elif words == ["off"]:
        agent.rest.wake()
    elif words:
        print("Usage: /rest  or  /rest on  or  /rest off", file=out)
        return
    print(agent.rest.describe(), file=out)


def _memory_command(agent: Agent, line: str, out: TextIO) -> None:
    """``/memory`` lists what is remembered; ``/memory forget N`` removes one fact (the user's own
    command, so it is done without a further question, and logged)."""
    memory = agent.session.memory if agent.session is not None else agent.memory
    if memory is None:
        print("Memory is not set up.", file=out)
        return
    words = line.split()[1:]
    if not words:
        facts, notes = memory.facts(), memory.chat_notes()
        if not facts and not notes:
            print('I remember nothing about you yet. Tell me something and say "remember that".', file=out)
            return
        for fact in facts:
            print(sanitize(f"{fact.id:>3}  {fact.text}  ({fact.created})"), file=out)
        if notes:
            print(("\n" if facts else "") + "Earlier conversations:", file=out)
            for note in notes:
                print(sanitize(f"{'c' + str(note.id):>4}  {note.text}  ({note.created})"), file=out)
        print("Remove one with /memory forget N (a fact) or /memory forget cN (a conversation).", file=out)
        return
    if words[0] == "add":
        # A fact the user writes themselves: the same rules as one she proposes (short, no secrets),
        # and no model is involved. The audit line says that it happened, not what it says.
        text = line.split(None, 2)[2] if len(words) > 1 else ""
        try:
            fact = memory.add(text)
        except MemoryError_ as exc:
            agent.audit.log("memory_add", ok=False, error=exc.code)
            print(sanitize(str(exc)), file=out)
            return
        agent.audit.log("memory_add", fact=fact.id, ok=True)
        print(sanitize(f"Remembered: {fact.text}"), file=out)
        return
    number = words[1][1:] if len(words) == 2 and words[1][:1] == "c" else (words[1] if len(words) == 2 else "")
    if len(words) != 2 or words[0] != "forget" or not number.isascii() or not number.isdigit() or len(number) > 9:
        print("Usage: /memory  or  /memory add TEXT  or  /memory forget N  or  /memory forget cN", file=out)
        return
    if words[1][:1] == "c":
        try:
            note = memory.forget_chat_note(int(number))
        except MemoryError_ as exc:
            agent.audit.log("memory_forget", chat=int(number), ok=False, error=exc.code)
            print(sanitize(str(exc)), file=out)
            return
        agent.audit.log("memory_forget", chat=note.id, ok=True)
        print(sanitize(f"Forgotten: {note.text}"), file=out)
        return
    try:
        fact = memory.forget(int(words[1]))
    except MemoryError_ as exc:
        agent.audit.log("memory_forget", fact=int(words[1]), ok=False, error=exc.code)
        print(sanitize(str(exc)), file=out)
        return
    agent.audit.log("memory_forget", fact=fact.id, ok=True)
    print(sanitize(f"Forgotten: {fact.text}"), file=out)


BRAIN_ADD_USAGE = (
    "Usage: /brain add --kind tools --url URL [--model M] [--key KEYNAME] NAME\n"
    "       /brain add --kind claude-code [--model M] [--modes read_only,workspace] NAME\n"
    "       /brain add --kind codex [--model M] NAME\n"
    "The name comes last. Enter on /brain add alone shows the kinds."
)


def parse_brain_add(line: str) -> tuple[str, dict] | None:
    """The name and settings of a one-line ``/brain add``, or None when the line is not one.
    Options first, the name last. A server that is not on this machine is marked remote, as the
    terminal's question-by-question version does."""
    try:
        tokens = shlex.split(line)
    except ValueError:
        return None
    if tokens[:2] != ["/brain", "add"]:
        return None
    tokens, values = tokens[2:], {}
    while len(tokens) >= 2 and tokens[0].startswith("--"):
        flag, value, tokens = tokens[0][2:], tokens[1], tokens[2:]
        if flag not in ("kind", "url", "model", "key", "modes") or flag in values:
            return None
        values[flag] = [m.replace("-", "_") for m in value.split(",") if m] if flag == "modes" else value
    if len(tokens) != 1 or tokens[0].startswith("--") or values.get("kind") not in ("tools", "claude-code", "codex"):
        return None
    settings: dict = {"kind": values["kind"]}
    if "url" in values:
        settings["url"] = values["url"]
        if not is_this_machine(values["url"]):
            settings["location"] = "remote"
    settings.update({key: values[key] for key in ("model", "key", "modes") if key in values})
    return tokens[0], settings


def cloud_options(line: str) -> tuple[dict, str] | None:
    """The options of a ``/cloud`` line and the task after them (which may be empty), or None when an
    option is not valid. Options come first; everything after them is the task, so a task may contain dashes.
    """
    raw_task: str | None = None
    try:
        tokens = shlex.split(line)[1:]
    except ValueError:
        # An unbalanced quote. Usually it is an apostrophe in the task ("what's in here?"), after
        # options that are fine: read the options one by one, and take the task as it was typed.
        loose = _cloud_options_then_text(line)
        if loose is None:
            return None  # the quote that does not close is inside an option
        tokens, raw_task = loose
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
    if raw_task is not None:
        return (options, raw_task) if i == len(tokens) else None
    return options, " ".join(tokens[i:])


def _cloud_options_then_text(line: str) -> tuple[list[str], str] | None:
    """The leading options of a ``/cloud`` line as words (quotes resolved), and the rest as typed.
    None when an option's own value has a quote that does not close."""
    rest = line.strip().partition(" ")[2]
    words: list[str] = []
    while rest.lstrip().startswith("--"):
        flag, _, rest = rest.lstrip().partition(" ")
        words.append(flag)
        if flag == "--new":
            continue
        if flag not in ("--model", "--budget", "--folder", "--mode", "--brain"):
            return words, ""  # not an option of ours: the caller refuses the line
        reader = shlex.shlex(rest, posix=True)
        reader.whitespace_split, reader.commenters = True, ""
        try:
            value = reader.get_token()
        except ValueError:
            return None
        if value is None:
            return words, ""
        words.append(value)
        rest = reader.instream.read()
    return words, rest.strip()


def parse_cloud_command(line: str) -> dict | None:
    """Options and task of a ``/cloud`` line, or None when it is not valid (a task is required)."""
    parsed = cloud_options(line)
    if parsed is None or not parsed[1]:
        return None
    options, task = parsed
    options["task"] = task
    return options


# --- for the chat box (over IPC) --------------------------------------------------------------

MAX_SUGGESTIONS = 10

# What the chat box offers when the user types "/": (name, how it is used, what it does).
COMMANDS: tuple[tuple[str, str, str], ...] = (
    ("/help", "/help", "show the commands"),
    ("/guide", "/guide [TOPIC]", "the user guide, or one topic of it"),
    ("/reset", "/reset", "forget the conversation"),
    ("/attach", "/attach [PATH | clear]", "give her an image file to look at with your next message (or paste one into the chat)"),
    ("/clear", "/clear", "wipe the chat and start fresh, with an empty context (the same as /reset)"),
    ("/load", "/load [NAME]", "load a local model; without a name, list them"),
    ("/hub", "/hub [search TEXT | files REPO | get REPO FILE | cancel]", "find and download model packs for the local server; a download asks first"),
    ("/course", "/course [new TITLE | GOAL | open N | add PATH | plan | accept | delete N]", "your courses: a goal, your material and a plan of steps towards it"),
    ("/unload", "/unload", "free the model's memory"),
    ("/model", "/model [NAME|unload]", "list, switch or unload local models"),
    ("/brain", "/brain [NAME]", "list the brains, or switch the one you talk to"),
    ("/cd", "/cd [PATH]", "show or set the current folder"),
    ("/rest", "/rest [on|off]", "rest (free the GPU for a game) or wake up"),
    ("/direct", "/direct [set KEY VALUE | clear]", "the direct chat (the panel's Direct page): its sampling settings, or forget its conversation"),
    ("/server", "/server [set KEY VALUE]", "the model server's own defaults: temperature, idle unload, memory left free"),
    ("/voice", "/voice test", "hear how she sounds with the voice that is set"),
    ("/memory", "/memory [add TEXT | forget N]", "what she remembers about you; add or remove a fact"),
    ("/save", "/save [TITLE]", "keep this conversation as a saved chat"),
    ("/chats", "/chats [open N]", "saved chats: continue, rename, move or delete one"),
    ("/folder", "/folder [add NAME]", "folders for saved chats, with their own instructions and brain"),
    ("/cloud", "/cloud [options] TASK", "send a task to the cloud agent"),
)


def normalise(line: str) -> str:
    """``/load`` and ``/unload`` are the everyday names for ``/model``."""
    line = line.strip()
    word, _, rest = line.partition(" ")
    if word == "/load":
        return f"/model load {rest.strip()}" if rest.strip() else "/model"
    if word == "/unload" and not rest.strip():
        return "/model unload"
    return line


def run_text_command(agent: Agent, line: str) -> str:
    """Run a command whose answer is text, for an interface without a terminal. Returns what it says."""
    line = normalise(line)
    word, _, rest = line.partition(" ")
    out = io.StringIO()
    if not line.startswith("/"):
        return "Commands start with /."
    if word == "/brain" and rest.split()[:1] in (["add"], ["remove"]):
        return BRAIN_ADD_USAGE if rest.split()[:1] == ["add"] else "Usage: /brain remove NAME"
    if word in ("/quit", "/exit") or (word == "/brain" and rest.split()[:1] == ["key"]):
        return "That one only works in the terminal (python -m abel_core)."
    if word == "/help":
        return HELP
    if word == "/guide":
        _guide_command(line, out)
    elif word == "/cd":
        _cd_command(agent, line, out)
    elif word == "/model":
        _model_command(agent, line, out)
    elif word == "/brain":
        _brain_command(agent, line, out)
    elif word == "/memory":
        _memory_command(agent, line, out)
    elif word == "/rest":
        _rest_command(agent, line, out)
    elif word == "/direct":
        _direct_command(agent, line, out)
    elif word == "/server":
        _server_command(agent, line, out)
    elif word == "/hub":
        _hub_command(agent, line, out)
    elif word == "/course":
        from abel_core import course_commands  # noqa: PLC0415

        course_commands.run(agent, line, out)
    elif word == "/voice":
        print("Her voice is heard from her chat window: /voice test there, or `abel say TEXT` here." if line == "/voice test" else "Usage: /voice test", file=out)
    elif word in ("/save", "/chats", "/folder"):
        return chat_commands.run(agent, line)
    else:
        return f"Unknown command {sanitize(word)!r}. Type / to see the commands."
    return out.getvalue().rstrip("\n")


def complete(agent: Agent, typed: str) -> list[dict[str, str]]:
    """Suggestions for what the user has typed so far: commands, then what can follow some of them."""
    if not typed.startswith("/"):
        return []
    word, space, rest = typed.partition(" ")
    if not space:
        found = [{"text": name, "note": f"{usage}: {what}" if usage != name else what} for name, usage, what in COMMANDS
                 if name.startswith(word)]  # fmt: skip
        return found[:MAX_SUGGESTIONS]
    options: list[tuple[str, str]] = []
    if word in ("/load", "/model") and agent.models is not None:
        try:
            for m in agent.models.list():
                context = f"{m.context // 1024}K context" if m.context else ""
                options.append((m.id, ", ".join(x for x in (m.status, context, m.problem or "") if x)))
        except ModelError:
            return []
        if word == "/model":
            options.append(("unload", "free the model's memory"))
    elif word == "/guide":
        options = [(name, guide.summary(section)[:80]) for name, section in guide.topics().items()]
    elif word == "/brain" and agent.session is not None:
        options = [(b.name, "cloud agent" if b.kind != "tools" else ("this machine" if b.location == "local" else "another machine"))
                   for b in agent.session.brains.all.values() if b.kind == "tools"]  # fmt: skip
    wanted = rest.strip()
    found = [{"text": f"{word} {name}", "note": sanitize(note)} for name, note in options if name.startswith(wanted)]
    return found[:MAX_SUGGESTIONS]
