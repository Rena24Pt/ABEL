"""Menus for commands: what a partial command still needs chosen.

Pressing Enter on ``/model`` in the chat box should not print a list to read and retype from; it
should offer the choices. This module turns a partial command into a small menu. Each item is one
of three things: a complete command to **run**, a longer partial command whose menu comes next
(**more**), or text to put in the entry line for the user to finish (**fill**, for the part only
they can type, such as a task).

The core owns the choices (models, brains, modes, folders); the avatar only draws what it is sent.
A picked item is a command line like any typed one, so it goes through the same handler, the same
checks and the same log. ``menu`` returns None when the command is complete or unknown: it then
simply runs, and says what it always said.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kiri_core import commands, guide
from kiri_core.brains import AGENT_KINDS
from kiri_core.models import ModelError
from kiri_core.tools import ToolError
from kiri_core.text import sanitize

if TYPE_CHECKING:
    from kiri_core.agent import Agent

MAX_ITEMS = 16
MAX_LABEL = 60
MAX_DETAIL = 80


def _clean(text: str, limit: int) -> str:
    return " ".join(sanitize(text).split())[:limit]


@dataclass(frozen=True)
class Item:
    label: str
    detail: str = ""
    run: str | None = None  # a complete command: run it
    more: str | None = None  # a partial command: open its menu
    fill: str | None = None  # put this in the entry line; the user types the rest

    def __post_init__(self) -> None:
        if sum(value is not None for value in (self.run, self.more, self.fill)) != 1:
            raise ValueError("a menu item is exactly one of: run, more, fill")
        object.__setattr__(self, "label", _clean(self.label, MAX_LABEL))
        object.__setattr__(self, "detail", _clean(self.detail, MAX_DETAIL))


@dataclass(frozen=True)
class Menu:
    title: str
    items: tuple[Item, ...]
    note: str = ""


def _menu(title: str, items: list[Item], note: str = "", last: Item | list[Item] | None = None, more: str = "type the name instead") -> Menu | None:
    """A menu of at most MAX_ITEMS rows; ``last`` is a fixed row (or rows) always kept. No rows: no menu."""
    fixed = [] if last is None else last if isinstance(last, list) else [last]
    room = MAX_ITEMS - len(fixed)
    left_out = max(0, len(items) - room)
    rows = items[:room] + fixed
    if not rows:
        return None
    if left_out:
        note = f"{left_out} more: {more}"
    return Menu(title, tuple(rows), _clean(note, 200))


def as_message(menu: Menu, line: str) -> dict:
    """The menu as the message the avatar gets."""
    items = []
    for item in menu.items:
        kind, value = next((k, v) for k, v in (("run", item.run), ("more", item.more), ("fill", item.fill)) if v is not None)
        items.append({"label": item.label, "detail": item.detail, kind: value})
    return {"type": "menu", "for": line, "title": menu.title, "note": menu.note, "items": items}


def menu(agent: Agent, line: str) -> Menu | None:
    """The menu for this partial command, or None when it should simply run."""
    line = line.strip()
    if not line.startswith("/"):
        return None
    word, _, rest = line.partition(" ")
    rest = rest.strip()
    if line == "/":
        return _root()
    builder = _BARE.get(word)
    if builder is not None and not rest:
        return builder(agent, word)
    if word == "/brain":
        return _brain_steps(agent, " ".join(line.split()))
    if word == "/cloud":
        return _cloud(agent, line)
    if word == "/memory":
        return _memory(agent, rest.split())
    return None


def _root() -> Menu | None:
    rows = [Item(name, what, more=name) if name in _WITH_MENU else Item(name, what, run=name) for name, _, what in commands.COMMANDS]
    return _menu("COMMANDS", rows)


def _models(agent: Agent, word: str) -> Menu | None:
    if agent.models is None:
        return None
    try:
        found = agent.models.list()
    except ModelError:
        return None  # the command itself then says that the server is down
    rows = []
    for m in found:
        context = f"{m.context // 1024}K context" if m.context else ""
        rows.append(Item(m.id, ", ".join(x for x in (m.status, context, m.problem or "") if x), run=f"{word} {m.id}"))
    last = Item("unload", "free the model's memory", run="/model unload") if word == "/model" else None
    return _menu("MODEL", rows, last=last)


def _brains(agent: Agent, word: str) -> Menu | None:
    if agent.session is None:
        return None
    rows = []
    for brain in agent.session.brains.all.values():
        if brain.kind == "tools":
            where = "this machine" if brain.location == "local" else "another machine"
            now = "talking to it now" if agent.brain is not None and agent.brain.name == brain.name else ""
            rows.append(Item(brain.name, ", ".join(x for x in (now, where, brain.model or "") if x), run=f"/brain {brain.name}"))
        else:
            rows.append(Item(brain.name, "cloud agent: send it a task", more=f"/cloud --brain {brain.name}"))
    fixed = [Item("add a brain", "a model server, Claude Code or Codex", more="/brain add"), Item("remove a brain", "", more="/brain remove")]
    return _menu("BRAIN", rows, last=fixed)


def _brain_steps(agent: Agent, line: str) -> Menu | None:
    """The steps after "add a brain" and "remove a brain". With anything more typed, the command runs."""
    if agent.session is None:
        return None
    if line == "/brain add":
        rows = [Item("a model server", "OpenAI-compatible: PolyStrata, LM Studio, Ollama, or one on the net", fill="/brain add --kind tools --url "),
                Item("Claude Code", "a cloud agent you send tasks to", fill="/brain add --kind claude-code "),
                Item("Codex", "a cloud agent on your ChatGPT login: read-only and workspace", fill="/brain add --kind codex ")]  # fmt: skip
        return _menu("ADD A BRAIN", rows, note="Then type what is left; the name you give it comes last.")
    if line == "/brain remove":
        brains = agent.session.brains
        keep = {brains.chat, brains.cloud, brains.rest}
        rows = [Item(name, brain.kind, run=f"/brain remove {name}") for name, brain in brains.all.items() if name not in keep]
        return _menu("REMOVE A BRAIN", rows, note="The brains he depends on are not listed.")
    return None


def _rest(agent: Agent, word: str) -> Menu | None:
    rows = [Item("rest now", "free the GPU for a game", run="/rest on"), Item("wake up", "use the local model again", run="/rest off")]
    return _menu("REST", rows, note=agent.rest.describe())


def _guide(agent: Agent, word: str) -> Menu | None:
    rows = [Item("overview", "the short guide", run="/guide")]
    rows += [Item(name, guide.summary(section), run=f"/guide {name}") for name, section in guide.topics().items()]
    return _menu("GUIDE", rows)


_MODE_ROWS = {
    "read_only": ("read-only", "it reads what you share and changes nothing"),
    "workspace": ("workspace", "it writes and runs code in the workspace folder only"),
    "full": ("full", "it works in your current folder; you approve each step"),
}


def _cloud(agent: Agent, line: str) -> Menu | None:
    """``/cloud`` step by step: which brain, which mode, what it may read. Then the user types the task.
    Anything already complete, or not valid, has no menu: the command runs and answers as always."""
    parsed = commands.cloud_options(line)
    if parsed is None or agent.cloud is None or agent.session is None:
        return None
    options, task = parsed
    if task or options["folders"] or {"model", "budget", "new_session"} & set(options):
        return None
    brains = agent.session.brains
    agents = [b for b in brains.all.values() if b.kind in AGENT_KINDS]
    name = options.get("brain")
    if name is None:
        if len(agents) > 1:
            rows = [Item(b.name, ", ".join(x for x in ("the default" if b.name == brains.cloud else "", b.kind, b.model or "") if x),
                         more=f"/cloud --brain {b.name}") for b in agents]  # fmt: skip
            return _menu("CLOUD · BRAIN", rows)
        if not agents:
            return None
        name = agents[0].name
    try:
        modes = agent.cloud.modes_of(name)
    except ToolError:
        return None
    so_far = f"/cloud --brain {name}"
    mode = options.get("mode")
    if mode is None:
        rows = []
        for m in modes:
            label, detail = _MODE_ROWS[m]
            rows.append(Item(label, detail, more=f"{so_far} --mode {m}") if m == "read_only" else Item(label, detail, fill=f"{so_far} --mode {m} "))
        return _menu("CLOUD · MODE", rows)
    if mode != "read_only" or mode not in modes:
        return None
    so_far += " --mode read_only"
    rows = [Item("no folder", "only the task text is sent", fill=f"{so_far} ")]
    here = agent.context.cwd if agent.context is not None else None
    if here is not None:
        rows.append(Item("this folder", agent._short(here), fill=f"{so_far} --folder {shlex.quote(str(here))} "))
    return _menu("CLOUD · MAY READ", rows)


def _memory(agent: Agent, words: list[str]) -> Menu | None:
    memory = agent.session.memory if agent.session is not None else agent.memory
    if memory is None:
        return None
    entries = [(str(f.id), f.text, f.created) for f in memory.facts()] + [(f"c{n.id}", n.text, n.created) for n in memory.chat_notes()]
    if not words:
        rows = [Item(f"{key}: {text}", created, more=f"/memory choose {key}") for key, text, created in entries]
        if not rows:
            return None
        return _menu("MEMORY", rows, last=Item("show all", "the whole list as text", run="/memory"), more='choose "show all"')
    # "choose" exists only as a step of the picker. A typed "/memory forget N" has no menu: it forgets
    # at once, as it always did.
    if len(words) == 2 and words[0] == "choose":
        for key, text, _ in entries:
            if key == words[1]:
                rows = [Item("forget it", "it is removed for good", run=f"/memory forget {key}"), Item("keep it", "back to the list", more="/memory")]
                return _menu("FORGET THIS?", rows, note=text)
    return None


def _cd(agent: Agent, word: str) -> Menu | None:
    if agent.context is None or agent.policy is None:
        return None
    rows = [Item(agent._short(path), "", run=f"/cd {path}") for path in agent.context.recent_folders(agent.policy)]
    rows = rows[: MAX_ITEMS - 2] + [Item("home", "your home folder", run="/cd ~"), Item("type a path", "", fill="/cd ")]
    now = agent._short(agent.context.cwd) if agent.context.cwd is not None else "no current folder"
    return _menu("FOLDER", rows, note=f"now: {now}")


# Commands that open a menu when entered with nothing after them.
_BARE = {"/model": _models, "/load": _models, "/brain": _brains, "/rest": _rest, "/guide": _guide, "/cd": _cd}
# Every command that has a menu (the list of all commands leads to it instead of running the command).
_WITH_MENU = {*_BARE, "/cloud", "/memory"}
