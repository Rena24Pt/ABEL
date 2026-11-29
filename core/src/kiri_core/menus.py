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

from dataclasses import dataclass
from typing import TYPE_CHECKING

from kiri_core import commands, guide
from kiri_core.models import ModelError
from kiri_core.text import sanitize

if TYPE_CHECKING:
    from kiri_core.agent import Agent

MAX_ITEMS = 12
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


def _menu(title: str, items: list[Item], note: str = "", last: Item | None = None) -> Menu | None:
    """A menu of at most MAX_ITEMS rows; ``last`` is a fixed row that is always kept. No rows: no menu."""
    room = MAX_ITEMS - (1 if last is not None else 0)
    left_out = max(0, len(items) - room)
    rows = items[:room] + ([last] if last is not None else [])
    if not rows:
        return None
    if left_out:
        note = f"{left_out} more: type the name instead"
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
    return None


def _root() -> Menu | None:
    rows = [Item(name, what, more=name) if name in _BARE else Item(name, what, run=name) for name, _, what in commands.COMMANDS]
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
    return _menu("BRAIN", rows)


def _rest(agent: Agent, word: str) -> Menu | None:
    rows = [Item("rest now", "free the GPU for a game", run="/rest on"), Item("wake up", "use the local model again", run="/rest off")]
    return _menu("REST", rows, note=agent.rest.describe())


def _guide(agent: Agent, word: str) -> Menu | None:
    rows = [Item("overview", "the short guide", run="/guide")]
    rows += [Item(name, guide.summary(section), run=f"/guide {name}") for name, section in guide.topics().items()]
    return _menu("GUIDE", rows)


# Commands that open a menu when entered with nothing after them.
_BARE = {"/model": _models, "/load": _models, "/brain": _brains, "/rest": _rest, "/guide": _guide}
