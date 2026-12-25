"""The panel's pages, described as data.

The core says what a page shows and what a click on it means; the avatar only draws it. A page is a
list of blocks: text, rows (each with buttons), and setting fields. Nothing here changes anything:

- a button carries a command line, which the avatar sends as the user's own command, so it runs
  through the same handler, asks where that command asks, and is logged as it always was;
- a field is changed with ``settings_set``, which decides by itself whether a card is needed.

Every text is one plain, cut line (``clean``); no key, no file content and no tool parameter is
ever put on a page.
"""

from __future__ import annotations

import math
import os
import re
import stat
import time
from dataclasses import asdict, dataclass, field as _extra_field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from abel_core import guide, settings

PAGES: tuple[str, ...] = ("chats", "memory", "courses", "brains", "models", "server", "direct", "hub", "voice", "behaviour", "privacy", "log", "about", "activity")
MAX_ROWS = 200
MAX_TEXT = 300
LOG_ROWS = 150
LOG_FILTERS = {"cloud": {"cloud_run", "cloud_step"}, "confirmations": {"confirm_request", "confirm_response"},
               "settings": {"setting_changed", "setting_refused"}, "tools": {"tool_call"}}  # fmt: skip
# What a log line may show of an event, by kind. Anything else in the event stays in the file.
_LOG_FIELDS = {
    "cloud_run": ("brain", "mode", "model", "asked", "ok", "error_code"),
    "cloud_step": ("tool", "outcome"),
    "project_new": ("project",), "project_forget": ("project",),
    "terminal_start": ("terminal", "kind"), "terminal_end": ("terminal", "code"), "terminal_typed": ("terminal", "bytes"),
    "compose_send": ("terminal", "chars", "helped", "sent"), "compose_improve": ("chars",), "worktree_remove": ("terminal",),
    "confirm_request": ("tool", "action", "level"),
    "confirm_response": ("approved",),
    "setting_changed": ("field", "asked"),
    "setting_refused": ("field", "code"),
    "tool_call": ("tool", "outcome", "error_code", "asked"),
    "memory_add": ("ok", "error"),
    "memory_forget": ("ok", "error"),
}


def clean(text: object, limit: int = MAX_TEXT) -> str:
    """One plain line: no control characters, nothing that is no text (a file name's odd bytes), runs of space as one, cut with a mark."""
    if text is None:
        return ""
    plain = "".join(c if c not in "\n\r\t" else " " for c in str(text))
    plain = "".join(c for c in plain if ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F and not 0xD800 <= ord(c) <= 0xDFFF)
    plain = " ".join(plain.split())
    return plain if len(plain) <= limit else plain[: limit - 1] + "…"


@dataclass(frozen=True)
class Action:
    label: str
    run: str  # the command line; one that ends in a space takes what the user types after it
    sure: bool = False  # the avatar asks "sure?" in place first; the command still decides
    show: str | None = None  # not a command: the page is asked for again with this filter (``run`` is empty)
    on: bool = False  # the one of several that holds now
    kind: str = ""  # how it is drawn, when not by what it does: "primary", "secondary", "quiet" or "danger"


@dataclass(frozen=True)
class Row:
    text: str
    note: str = ""
    actions: tuple[Action, ...] = ()
    tone: str = ""  # "", "warn" or "dim"
    when: str = ""  # a time of day, shown before the text
    mark: str = ""  # a small light before the text: "green", "blue", "violet", "white", "amber" or "off"
    result: str = ""  # how it ended, shown at the right
    more: str = ""  # details, shown when the row is clicked
    keys: tuple[str, ...] = ()  # keys to press, shown as key caps at the right
    icon: str = ""  # one of ICONS, before the text
    press: Action | None = None  # what a click on the row does; its ``actions`` are then in a menu


@dataclass(frozen=True)
class Card:
    """One thing among several of its kind, shown as a card (a brain). Blocks whose ``of`` is this
    card's id are shown while it is the chosen one."""

    id: str
    title: str
    sub: str = ""
    colour: str = ""  # "green", "blue", "red", or none
    badges: tuple[str, ...] = ()  # a few plain words each
    stat: tuple[str, int] | None = None  # a label and a percentage, drawn as a ring
    actions: tuple[Action, ...] = ()
    current: bool = False  # the one in use now
    group: str = ""  # cards shown as a list are grouped under this heading


MAX_BADGES, MAX_BADGE_CHARS, MAX_CARDS = 6, 40, 24
LAYOUTS = ("wide", "major", "minor")
# How a block is drawn when not as a plain tile:
#   list      cards as one row each, grouped by ``Card.group``
#   stats     cards as figures side by side: title, the figure (``sub``), a note (the first badge), a bar (``stat``)
#   filters   the first row's actions as chips; the one that is ``on`` is marked
#   timeline  rows with a time, a light, a result and details, under the block's title as a heading
#   chips     the rows' actions as chips, in a tile
#   bar       one line above a conversation: title, text, the summary, a button per "side" block, the first row's actions
#   side      not on the page: in the drawer beside it, when its button in the bar is pressed
#   map       ``numbers`` as a field of cells: per cell where it is (0 to 3), how warm (0 to 1), and whether it is in use now
#   chart     ``numbers`` as bars side by side: one list per colour, a bar per entry, the newest last
#   tools     the first row's actions as buttons, on the page itself
LOOKS = ("", "tools", "list", "stats", "filters", "timeline", "chips", "bar", "side", "map", "chart")
ICONS = ("act", "app", "ask", "brain", "chat", "check", "clock", "cloud", "file", "folder", "git", "link", "memory", "pen", "search", "set", "shield", "term")
MAX_NUMBERS = 1024  # per list of a map or a chart


@dataclass(frozen=True)
class Block:
    kind: str  # "text", "rows", "fields" or "cards"
    title: str = ""
    text: str = ""
    rows: tuple[Row, ...] = ()
    fields: tuple[settings.Field, ...] = ()
    entry: Action | None = None  # a one-line input: its text is put after ``entry.run``
    tone: str = ""
    # A block that is shown closed, as one line (its title and this summary), until it is opened:
    # for pages with much on them, so that the page is first a list and only then the details.
    folded: bool = False
    summary: str = ""
    # How much of a row the block's tile takes: all of it, the larger part, or the smaller part.
    layout: str = "wide"
    of: str = ""  # shown only while the card with this id is the chosen one
    help: str = ""  # one line under the tile's title
    cards: tuple[Card, ...] = ()
    look: str = ""  # one of LOOKS
    # More about some of its fields, by field id: "unset" (the value shown is only where the control
    # rests: nothing is set), "resets" (it can be handed back with the value "default"), "step", "unit".
    extras: dict[str, dict[str, Any]] = _extra_field(default_factory=dict)
    numbers: tuple[tuple[float, ...], ...] = ()  # what a map or a chart draws
    icon: str = ""  # one of ICONS, before the title
    menu: tuple[Action, ...] = ()  # what can be done with the whole block, in a menu beside its title


# A choice shown as cards to pick from: per value its title, a line of help, and a tone
# ("out": choosing it sends data off this machine).
PICKS: dict[str, dict[str, tuple[str, str, str]]] = {
    "voice.sound": {
        "blips": ("Blips", "Soft sounds in step with the text. Made here.", "plain"),
        "voice": ("Voice", "A spoken voice, on the CPU.", "plain"),
        "elevenlabs": ("Online", "ElevenLabs. Text leaves the machine; asks first.", "out"),
    },
}
UNITS = {"voice.blip_pitch": "Hz"}
SEGMENT_CHOICES, SEGMENT_CHARS = 4, 40
SLIDER_WIDEST = 10_000  # a range wider than this is typed, not dragged


def _step(low: float, high: float) -> float:
    """About a hundredth of the range, as a round figure: 1, 2 or 5 times a power of ten
    (0.0095 -> 0.01, 0.008 -> 0.01, 6.5 -> 5)."""
    rough = (high - low) / 100
    power = 10.0 ** math.floor(math.log10(rough))
    nearest = min((1, 2, 5, 10), key=lambda times: abs(times * power - rough))
    return round(nearest * power, 10)


METER = "voice.sensitivity"


# Settings that name a place on this machine, and whether that is a folder or a file.
CHOSEN = {"assistant.models_folder": "folder", "assistant.model_config": "file", "assistant.notes_file": "file", "assistant.system_map": "folder"}


def shown_as(field: settings.Field) -> dict[str, Any]:
    """How the avatar should draw one setting: the control, with what that control needs.
    Presentation only: what a change may do is decided when it is sent (settings.plan)."""
    badges = (["asks_first"] if field.asks else []) + (["restart"] if field.restart else [])
    shown: dict[str, Any] = {"control": "text", "badges": badges}
    if field.id in CHOSEN:
        shown["choose"] = CHOSEN[field.id]  # a place on this machine: the avatar offers its file window beside the text
    if field.kind == "switch":
        shown["control"] = "switch"
    elif field.kind == "choice":
        picks = PICKS.get(field.id)
        if picks and all(choice in picks for choice in field.choices):
            shown["control"] = "pick"
            shown["options"] = [{"value": c, "title": picks[c][0], "help": picks[c][1], "tone": picks[c][2]} for c in field.choices]
        elif len(field.choices) <= SEGMENT_CHOICES and sum(len(c) for c in field.choices) <= SEGMENT_CHARS:
            shown["control"] = "segment"
        else:
            shown["control"] = "list"
    elif field.id == METER:
        # The mark on a live level meter (the avatar asks for the levels while it shows this).
        shown.update(control="meter", min=field.limits[0], max=field.limits[1], step=0.01)
    elif field.kind == "number":
        shown["control"] = "number"
        value, limits = field.value, field.limits
        if limits and isinstance(value, (int, float)) and not isinstance(value, bool) and limits[0] < limits[1] \
                and limits[0] <= value <= limits[1] and limits[1] - limits[0] <= SLIDER_WIDEST:
            shown.update(control="slider", min=limits[0], max=limits[1], step=_step(*limits), unit=UNITS.get(field.id, ""))
    elif field.kind in ("list", "folders"):
        shown["control"] = "chips"
    elif field.kind == "secret":
        shown["control"] = "secret"
    return shown


def _extras(field: settings.Field, extra: dict[str, Any] | None) -> dict[str, Any]:
    """What a block adds about one of its fields, checked: only the known parts, each of its kind."""
    if not extra:
        return {}
    out: dict[str, Any] = {"unset": extra.get("unset") is True, "resets": extra.get("resets") is True}
    step, unit = extra.get("step"), extra.get("unit")
    if field.limits and isinstance(step, (int, float)) and not isinstance(step, bool) and 0 < step < field.limits[1] - field.limits[0]:
        out["step"] = step
    if isinstance(unit, str):
        out["unit"] = clean(unit, 12)
    if isinstance(extra.get("explain"), str):
        out["explain"] = clean(extra["explain"], 500)  # shown when the pointer rests on the setting's "?"
    return out


def _text(text: str, tone: str = "", title: str = "") -> Block:
    return Block("text", title=title, text=clean(text, 1000), tone=tone)


def as_message(page: str, blocks: list[Block]) -> dict[str, Any]:
    out = []
    for block in blocks:
        rows = [asdict(row) for row in block.rows[:MAX_ROWS]]
        if len(block.rows) > MAX_ROWS:
            rows.append(asdict(Row(f"… {len(block.rows) - MAX_ROWS} more", tone="dim")))
        fields = [{"id": f.id, "label": f.label, "kind": f.kind, "value": f.value, "choices": list(f.choices), "help": f.help, "asks": f.asks,
                   **shown_as(f), **_extras(f, block.extras.get(f.id))} for f in block.fields]  # fmt: skip
        cards = [{"id": clean(c.id, 60), "title": clean(c.title, 60), "sub": clean(c.sub, 80), "colour": c.colour if c.colour in ("green", "blue", "red") else "",
                  "badges": [clean(b, MAX_BADGE_CHARS) for b in c.badges[:MAX_BADGES]],
                  "stat": {"label": clean(c.stat[0], 40), "percent": max(0, min(100, int(c.stat[1])))} if c.stat else None,
                  "actions": [asdict(a) for a in c.actions], "current": c.current, "group": clean(c.group, 40)} for c in block.cards[:MAX_CARDS]]  # fmt: skip
        out.append({"kind": block.kind, "title": block.title, "text": block.text, "tone": block.tone, "rows": rows, "fields": fields,
                    "entry": asdict(block.entry) if block.entry else None, "folded": block.folded, "summary": clean(block.summary, 160),
                    "icon": block.icon, "menu": [asdict(a) for a in block.menu], "layout": block.layout if block.layout in LAYOUTS else "wide", "of": clean(block.of, 60), "help": clean(block.help, 200),
                    "cards": cards, "look": block.look if block.look in LOOKS else "",
                    "numbers": [[round(n, 3) for n in one[:MAX_NUMBERS] if _num(n) is not None] for one in block.numbers[:4]]})  # fmt: skip
    return {"type": "page", "page": page, "blocks": out}


def build(agent: Any, files: settings.Files | None, home: Path, page: str, filter: str = "") -> list[Block]:
    """The page as it is now. Raises ``KeyError`` for a page that does not exist."""
    builder = _BUILDERS[page]
    try:
        return builder(agent, files, home, clean(filter, 100))
    except Exception:  # a page is for looking: whatever is broken behind it, the panel still gets an answer
        return [_text("This page cannot be shown right now.", "warn")]


# --- what she keeps ---------------------------------------------------------------------------------


def _memory_of(agent: Any) -> Any:
    session = getattr(agent, "session", None)
    return session.memory if session is not None else getattr(agent, "memory", None)


def _memory(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    memory = _memory_of(agent)
    if memory is None:
        return [_text("Memory is not set up here.", "warn")]
    has = (lambda text: wanted.casefold() in text.casefold()) if wanted else (lambda text: True)
    facts = tuple(Row(clean(f.text), clean(f.created), (Action("Forget", f"/memory forget {f.id}", sure=True),)) for f in memory.facts() if has(f.text))
    notes = tuple(Row(clean(n.text), clean(n.created), (Action("Forget", f"/memory forget c{n.id}", sure=True),))
                  for n in reversed(memory.chat_notes()) if has(n.text))  # fmt: skip
    return [
        _text("What she knows about you, and her notes about earlier conversations. Only the local brain is ever shown these."),
        Block("rows", "Facts", "Nothing yet." if not facts else "", facts, entry=Action("Add a fact", "/memory add ")),
        Block("rows", "Conversation notes", "None yet." if not notes else "", notes),
    ]


def _chat_row(chat: Any, folders: list[str], today: datetime) -> Row:
    turns = f"{chat.turns} turn" + ("" if chat.turns == 1 else "s")
    places = [(f"Move to {name}", name) for name in folders if name != chat.folder] + ([("Move out of the folder", "unsorted")] if chat.folder else [])
    actions = tuple(Action(label, f"/chats move {chat.id} {place}") for label, place in places)
    return Row(clean(chat.title), turns + (" · stays on this machine" if chat.local_only else ""), (*actions, Action("Delete", f"/chats delete {chat.id} sure", sure=True)),
               result=_day(_when(chat.updated), today), icon="chat", press=Action("Open", f"/chats open {chat.id}"))  # fmt: skip


def _chats(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    store = getattr(agent, "chats", None)
    if store is None:
        return [_text("Saved chats are not set up here.", "warn")]
    saved = getattr(agent, "saved", None)
    here = Action("Rename this chat", "/save ") if saved is not None else Action("Save this chat", "/save", kind="primary")
    open_now = f"Open now: {clean(saved.title)}. Every turn is kept with it." if saved is not None else ""
    blocks = [Block("rows", text=open_now, rows=(Row("", actions=(Action("New folder", "/folder add "), here)),), look="tools")]
    today, folders = datetime.now().astimezone(), store.folders()
    names = [folder.name for folder in folders]
    has = lambda chat: wanted.casefold() in chat.title.casefold()  # noqa: E731
    for folder in folders:
        about = [f"Brain: {clean(folder.brain)}." if folder.brain else "", f"Instructions: {clean(folder.instructions, 200)}" if folder.instructions else ""]
        rows = tuple(_chat_row(c, names, today) for c in store.chats(folder.name) if has(c))
        menu = (Action("New chat in it", f"/chats new {folder.name}"), Action("Instructions", f"/folder instructions {folder.name} "),
                Action("Brain", f"/folder brain {folder.name} "), Action("Delete the folder", f"/folder delete {folder.name}", sure=True))  # fmt: skip
        if rows or not wanted:
            blocks.append(Block("rows", clean(folder.name), " ".join(part for part in about if part) or ("" if rows else "No chats in it yet."), rows,
                                summary=str(len(rows)) if rows else "", icon="folder", menu=menu))  # fmt: skip
    loose = tuple(_chat_row(c, names, today) for c in store.chats(unsorted=True) if has(c))
    if loose:
        blocks.append(Block("rows", "Unsorted", rows=loose, summary=str(len(loose)), icon="folder"))
    if len(blocks) == 1:
        blocks.append(_text(f"No chat is called anything like {wanted}." if wanted else "No chats are kept yet. Save the one you are in, and you can go on with it another day.", "dim"))
    return blocks


# --- settings --------------------------------------------------------------------------------------


def _sections(files: settings.Files | None, home: Path) -> dict[str, settings.Section] | None:
    if files is None:
        return None
    return {section.id: section for section in settings.snapshot(files, home)}


_NO_SETTINGS = "The settings files cannot be read or changed here."


def _value(field: settings.Field) -> str:
    """A setting's value as a few words, for a summary line."""
    value = field.value
    if field.kind == "secret":
        return str(value)
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (list, tuple)):
        return "none" if not value else (str(value[0]) if len(value) == 1 else f"{len(value)} entries")
    return "not set" if value in (None, "") else str(value)


def _summary(fields: tuple[settings.Field, ...], *wanted: str) -> str:
    """The named fields (by the end of their id) as "label: value" pieces; without names, how many are set."""
    if not wanted:
        switches = [f for f in fields if f.kind == "switch"]
        if switches and len(switches) == len(fields):
            on = sum(1 for f in switches if f.value is True)
            return f"{on} of {len(switches)} on"
        return " · ".join(f"{f.label}: {_value(f)}" for f in fields[:3])
    found = [f for end in wanted for f in fields if f.id.endswith("." + end)]
    return " · ".join(_value(f) if f.id.endswith(".model") or f.id.endswith(".kind") else f"{f.label.lower()}: {_value(f)}" for f in found)


def _brain_summary(fields: tuple[settings.Field, ...]) -> str:
    """A brain in one line: where it is, its model, how often she asks, and whether its key is stored."""
    by_end = {f.id.rsplit(".", 1)[-1]: f for f in fields}
    parts = ["on another machine" if "ask" in by_end else "on this machine"]
    model = by_end.get("model")
    parts.append(f"model {_value(model)}" if model is not None and model.value else "the server's own model")
    if "ask" in by_end:
        parts.append({"always": "asks every time", "session": "asks once a session", "never": "never asks"}.get(str(by_end["ask"].value), "asks every time"))
    if "key_stored" in by_end:
        parts.append(f"key {_value(by_end['key_stored'])}")
    elif "key" in by_end and "ask" in by_end:
        parts.append("no key")
    return " · ".join(parts)


def _fields(sections: dict[str, settings.Section], *names: str, folded: bool = False) -> list[Block]:
    return [Block("fields", sections[name].title, fields=sections[name].fields, folded=folded, summary=_summary(sections[name].fields) if folded else "")
            for name in names if name in sections]  # fmt: skip


def _brain_card(agent: Any, brain: str, fields: tuple[settings.Field, ...]) -> Card:
    by_end = {f.id.rsplit(".", 1)[-1]: f for f in fields}
    remote = "ask" in by_end
    chosen = by_end.get("colour")
    colour = str(chosen.value) if chosen is not None and chosen.value in ("green", "blue", "red") else ("blue" if remote else "green")
    model, kind = by_end.get("model"), by_end.get("kind")
    sub = " · ".join(part for part in (_value(model) if model is not None and model.value else "the server's own model",
                                       _value(kind) if kind is not None else "") if part)  # fmt: skip
    current = getattr(getattr(agent, "brain", None), "name", None) == brain
    badges = tuple(part for part in _brain_summary(fields).split(" · ") if "model" not in part)
    return Card(brain, brain, sub, colour, badges, None,
                () if current else (Action("Use this brain", f"/brain {brain}", kind="primary"),), current, "Cloud and remote" if remote else "On this machine")  # fmt: skip


def _today(agent: Any) -> Block | None:
    """What the cloud brains cost today, of the one daily budget they share."""
    cloud = getattr(agent, "cloud", None)
    if cloud is None:
        return None
    spent, cap, money = cloud.spent_today(), cloud.config.budget_per_day_usd, cloud.config.money
    percent = round(100 * spent / cap) if cap > 0 else 0
    card = Card("", "Cloud today", money(spent), "", (f"of {money(cap)}",), ("", percent))
    return Block("cards", "Today", cards=(card,), layout="minor", help="All cloud brains share one budget for the day.", look="stats")


def _brains(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    sections = _sections(files, home)
    if sections is None:
        return [_text(_NO_SETTINGS, "warn")]
    cards, own = [], []
    for name, section in sections.items():
        if not name.startswith("brains."):
            continue
        brain = name.removeprefix("brains.")
        cards.append(_brain_card(agent, brain, section.fields))
        rows = (Row("This brain", "", (Action("Set key", f"/brain key {brain}"), Action("Remove", f"/brain remove {brain}")), "dim"),)
        own.append(Block("fields", section.title, fields=section.fields, rows=rows, of=brain))
    # The list and what is under it; then the chosen one's own settings; then what is about all of them.
    blocks = [Block("cards", "Brains", cards=tuple(cards), rows=(Row("", actions=(Action("Add a brain", "/brain add"),)),), look="list"), *own]
    if "defaults" in sections:
        blocks.append(Block("fields", "Which brain does what", fields=sections["defaults"].fields, help="Loosening what a brain may see or do asks first, with a card."))
    today = _today(agent)
    return [*blocks, today] if today is not None else blocks


_PHRASES = ('"Abel, appear"', '"Abel, disappear"', '"Abel, listen"')
_VOICE_TILES = (
    ("How she talks", "major", "Blips are made on this machine. The online voice sends the answer's text out.",
     ("sound", "volume", "blip_pitch", "speak", "pace", "expression", "voice")),
    ("Listening", "minor", "The talk key always works. Her spoken commands keep the microphone open. While this page is open the microphone "
     "is read for the meter: only how loud it is, nothing is recognised or kept.", ("wake_word", "sensitivity", "live_words", "microphone")),
    ("Words she should know", "major", "Names and terms the recogniser gets wrong.", ("words",)),
    ("Hearing model", "minor", "Bigger hears better and answers later.", ("model",)),
    ("Online voice", "wide", "", ("eleven_voice", "eleven_model", "eleven_monthly_chars")),
)  # fmt: skip


def _voice(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    sections = _sections(files, home)
    if sections is None or "voice" not in sections:
        return [_text(_NO_SETTINGS, "warn")]
    fields = {f.id.removeprefix("voice."): f for f in sections["voice"].fields}
    # The online voice: whether its key is stored (never the key), and how much of this month is used.
    from abel_core import keys, speech  # noqa: PLC0415

    values = {name: f.value for name, f in fields.items()}
    stored = keys.has_key(speech.KEY_NAME, files.keys)
    state = ("stored, sealed" if keys.is_sealed(speech.KEY_NAME, files.keys) else "stored, not sealed") if stored else "none"
    used = speech.Usage(agent.audit.path.parent / "speech-usage.json").used()
    chosen = "in use" if values.get("sound") == "elevenlabs" else "not chosen (set \"How she talks\" to Online)"
    online = (Row("ElevenLabs", f"{chosen} · key: {state}", (Action("Set key", f"/brain key {speech.KEY_NAME}"),)),
              Row("This month", f"{used} of {values.get('eleven_monthly_chars', 20000)} characters sent", tone="dim"),
              Row("What is sent", "only answers you asked for by voice, as plain words, at most 600 characters each; never one from your local-only notes", tone="dim"))  # fmt: skip
    rows = {"Listening": tuple(Row(phrase, tone="dim") for phrase in _PHRASES), "Online voice": online,
            "How she talks": (Row("Hear it", "one sentence, with what is set above", (Action("Test", "/voice test"),)),)}
    placed = {name for _, _, _, names in _VOICE_TILES for name in names}
    blocks = []
    for title, layout, help_, names in _VOICE_TILES:
        mine = tuple(fields[name] for name in names if name in fields)
        if title == "Online voice":  # a setting added later and placed nowhere still shows, here
            mine += tuple(f for name, f in fields.items() if name not in placed)
        blocks.append(Block("fields", title, fields=mine, rows=rows.get(title, ()), layout=layout, help=help_))
    return blocks


def _privacy(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    sections = _sections(files, home)
    if sections is None:
        return [_text(_NO_SETTINGS, "warn")]
    places = settings.Section("assistant", sections["assistant"].title, tuple(f for f in sections["assistant"].fields if f.id not in _WITH_YOU))
    tiles = (("deny", "major", "What nobody reads: not her, not any brain."), ("local_only", "minor", "What never leaves this machine."),
             ("assistant", "major", "Her own places."), ("dont_ask", "minor", "What she may do without asking first."),
             ("cloud", "wide", "What cloud tasks may cost and reach."))  # fmt: skip
    blocks = []
    for name, layout, help_ in tiles:
        section = places if name == "assistant" else sections.get(name)
        if section is not None:
            blocks.append(Block("fields", section.title, fields=section.fields, layout=layout, help=help_))
    return blocks


_WITH_YOU = ("assistant.address", "assistant.show_steps", "assistant.shell")  # on the Behaviour page, not with her places


def _behaviour(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    blocks: list[Block] = []
    sections = _sections(files, home)
    if sections is not None and "assistant" in sections:
        blocks.append(Block("fields", "With you", fields=tuple(f for f in sections["assistant"].fields if f.id in _WITH_YOU), layout="major"))
    rest = getattr(agent, "rest", None)
    if rest is not None:
        blocks.append(Block("rows", "Rest mode", clean(rest.describe()), (Row("Let the model back in" if rest.active else "Free the model's memory", "", (Action("Wake up", "/rest off") if rest.active else Action("Rest now", "/rest on"),)),),
                            layout="minor"))  # fmt: skip
    return blocks or [_text("Nothing to set here on this side.", "dim")]


def _models(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    manager = getattr(agent, "models", None)
    if manager is None:
        return [_text("No model server is set up for this brain.", "warn")]
    try:
        found = list(manager.list())
    except Exception:
        return [_text("The model server is not answering. Is it running?", "warn")]
    rows = []
    sized = getattr(getattr(agent, "policy", None), "model_config", None) is not None  # its config can be changed from here
    for model in found:
        parts = [model.status + (", in use" if model.current and model.status == "loaded" else "")]
        if model.context:
            parts.append(f"{model.context // 1000}K context")
        if model.vram_gb:
            parts.append(f"{model.vram_gb[0]:.1f} to {model.vram_gb[1]:.1f} GB of graphics memory")
        if model.problem:
            parts.append(clean(model.problem, 120))
        loaded = model.status == "loaded"
        action = Action("Unload", "/unload") if loaded else Action("Load", f"/load {model.id}")
        # A name that is not one plain word of sensible length gets no button: the line it would
        # send could not name it.
        nameable = isinstance(model.id, str) and 0 < len(model.id) <= 120 and model.id == clean(model.id) and " " not in model.id
        actions = ((action,) if loaded or (nameable and not model.problem) else ()) + ((Action("Context", f"/hub context {model.id} ", kind="quiet"),) if sized and nameable else ())
        rows.append(Row(clean(model.name), " · ".join(parts), actions, "warn" if model.problem else ""))
    blocks = [_text("The models the server has. Loading one takes a few seconds and most of the graphics memory."),
              Block("rows", "Installed", "" if rows else "The server lists no models.", tuple(rows))]  # fmt: skip
    # The server's own defaults, changed through its own interface (which checks each value itself).
    from abel_core import direct  # noqa: PLC0415

    server = direct.server_for(agent)
    listed = server.listed() if server is not None else []
    if listed:
        how = ("Sampling for her own requests: kept by ABEL and sent with each one, from the next question on. The direct chat has its own."
               if server.kept else "Model server defaults: for every request that sets nothing itself. Used from the next load of the model.")
        blocks.append(_text(how, title=""))
        blocks.extend(_server_tiles(listed))
        context = next((f"{m.context} tokens" for m in found if m.status == "loaded" and m.context), None)
        if context:
            blocks.append(_text(f"Context size of the loaded model: {context}." + (" Change it with Context on its row (the server restarts)." if sized else " Name the server's config file on the Privacy page to change it from here."), "dim"))
    return blocks


# The model server's own defaults as a page shows them: the name, the tile, the kind, and for a
# number its range, where the control rests while nothing is set, its step and its unit. The server
# checks every value itself; these ranges only say how far a slider goes.
_SERVER_SHOWN: dict[str, tuple[str, str, str, tuple[float, float] | None, Any, float | None, str]] = {
    "sampling.temperature": ("Temperature", "Sampling", "number", (0.0, 2.0), 1.0, 0.05, ""),
    "sampling.top_p": ("Top P", "Sampling", "number", (0.0, 1.0), 1.0, 0.01, ""),
    "sampling.top_k": ("Top K", "Sampling", "number", (0, 64), 0, 1, ""),
    "sampling.min_p": ("Min P", "Sampling", "number", (0.0, 1.0), 0.0, 0.01, ""),
    "sampling.repetition_penalty": ("Repetition penalty", "Repetition", "number", (0.5, 2.0), 1.0, 0.01, ""),
    "sampling.presence_penalty": ("Presence penalty", "Repetition", "number", (-2.0, 2.0), 0.0, 0.05, ""),
    "sampling.frequency_penalty": ("Frequency penalty", "Repetition", "number", (-2.0, 2.0), 0.0, 0.05, ""),
    "sampling.penalty_last_n": ("Penalty window", "Repetition", "number", (0, 4096), 64, 16, "tokens"),
    "sampling.thinking_temperature": ("Thinking temperature", "Thinking", "number", (0.0, 2.0), 1.0, 0.05, ""),
    "sampling.seed": ("Seed", "Sampling", "number", None, None, None, ""),
    "fit_max_tokens": ("Shorten an answer that would not fit", "Context", "switch", None, True, None, ""),
    "drop_oldest": ("Drop the oldest turns when full", "Context", "switch", None, False, None, ""),
    "reasoning_budget_tokens": ("Thinking budget, in tokens", "Thinking", "number", None, None, None, ""),
    "vram_reserve_mib": ("Graphics memory left free", "Memory", "number", (0, 8192), 704, 64, "MiB"),
    "idle_unload_s": ("Unload when idle for", "Memory", "number", (0, 7200), 0, 60, "s"),
}
_SERVER_TILES = (("Sampling", "major", "How it chooses words."), ("Thinking", "minor", "Before it answers."), ("Context", "minor", "When a conversation gets long."),
                 ("Repetition", "major", "Against saying the same thing again."), ("Memory", "wide", "Graphics memory, and when the model lets go of it."))  # fmt: skip
_SERVER_FOLDED: tuple[str, ...] = ()
# What each of them does, for the "?" beside its name. The model picks every next word (token) from a
# list of candidates with a probability each; most of these settings shape that list.
_EXPLAINED = {
    "sampling.temperature": "How adventurous the choice of each next word is. 0 always takes the likeliest word (the same answer every time); around 0.6 to 1.0 is ordinary; higher gets more varied and, past about 1.3, starts to ramble.",
    "sampling.top_p": "Keeps only the likeliest words that together make up this share of the probability, and drops the long tail of unlikely ones. 0.95 drops the least likely 5%; 1 switches it off. Lower is safer and plainer.",
    "sampling.top_k": "Keeps only this many of the likeliest words at each step. 20 to 40 is common; 0 switches it off.",
    "sampling.min_p": "Drops every word that is less than this share as likely as the best one. 0.05 means: at least a twentieth as likely as the top word. 0 switches it off. It adapts by itself: strict when the model is sure, loose when it is not.",
    "sampling.repetition_penalty": "Makes words that were used recently (inside the penalty window) less likely, by dividing their score. 1 is off; 1.05 to 1.15 is a gentle push against loops; much higher makes text strange, and it also hurts code, where repeating names is right.",
    "sampling.presence_penalty": "Takes a fixed amount off every word that has appeared at all in the window, however often: a nudge towards new subjects. 0 is off; below 0 does the opposite.",
    "sampling.frequency_penalty": "Takes more off a word the more often it has appeared in the window: against a word or phrase said over and over. 0 is off.",
    "sampling.penalty_last_n": "How many of the newest tokens the three penalties look back over. 64 is the server's default; 0 switches the penalties off.",
    "sampling.thinking_temperature": "A temperature of its own for the model's thinking, before the answer. Lower makes the reasoning steadier while the answer keeps the ordinary temperature. Left at default, thinking uses the ordinary one.",
    "reasoning_budget_tokens": "The most tokens the model may spend thinking before it must answer. 0 means no thinking at all (fastest); a few thousand is plenty for everyday requests. Left at default the server decides.",
    "sampling.seed": "A number that fixes the random draws, so that the same request gives the same answer again. Only useful for comparing settings or reproducing something. Left at default every answer is drawn freshly.",
    "fit_max_tokens": "When an answer would not fit in what is left of the context, the server shortens the answer's allowed length instead of refusing the request.",
    "drop_oldest": "When the conversation no longer fits, the server drops its oldest turns to make room. Off, a conversation that is too long is refused.",
    "vram_reserve_mib": "How much graphics memory the model server leaves free for the desktop, the browser and games. More left free means more of the model sits in ordinary memory, which is slower.",
    "idle_unload_s": "After this many seconds without a request the model is unloaded and its memory given back. 0 keeps it loaded.",
}  # fmt: skip


def _server_tiles(listed: list[Any]) -> list[Block]:
    by_key = {s.key: s for s in listed}
    tiles = []
    for title, layout, help_ in _SERVER_TILES:
        fields, extras = [], {}
        for key, (label, tile, kind, limits, rests, step, unit) in _SERVER_SHOWN.items():
            setting = by_key.get(key)
            if tile != title or setting is None:
                continue
            unset = setting.raw is None
            value = rests if unset else setting.raw
            if kind == "switch" and not isinstance(value, bool):
                continue
            field = settings.Field(f"server.{key}", label, kind, value, help=clean(setting.help, 200), limits=limits)
            fields.append(field)
            extras[field.id] = {"unset": unset, "resets": True, "step": step, "unit": unit, "explain": _EXPLAINED.get(key)}
        if fields:
            folded = title in _SERVER_FOLDED
            tiles.append(Block("fields", title, fields=tuple(fields), layout=layout, help=help_, extras=extras, folded=folded,
                               summary=f"{sum(1 for f in fields if not extras[f.id]['unset'])} set" if folded else ""))  # fmt: skip
    return tiles


# The direct chat's settings on its page: per key the name, where a slider rests while nothing is set, and its step.
_DIRECT_SHOWN: dict[str, tuple[str, Any, float | None]] = {
    "temperature": ("Temperature", 0.7, 0.05), "top_p": ("Top P", 1.0, 0.01), "top_k": ("Top K", 0, 1),
    "max_tokens": ("Longest answer, in tokens", None, None), "system": ("System text", "", None),
    "min_p": ("Min P", 0.0, 0.01), "repetition_penalty": ("Repetition penalty", 1.0, 0.01), "presence_penalty": ("Presence penalty", 0.0, 0.05),
    "frequency_penalty": ("Frequency penalty", 0.0, 0.05), "thinking_temperature": ("Thinking temperature", 1.0, 0.05),
    "reasoning_budget_tokens": ("Thinking budget, in tokens", None, None), "seed": ("Seed", None, None),
    "reasoning_effort": ("Thinking effort", None, None),
}  # fmt: skip
_DIRECT_EXPLAINED = {
    "reasoning_effort": "How hard the model thinks before it answers. Off: no thinking at all, the fastest. Low to max: more and longer thinking, which helps with hard questions and costs time and tokens. Left at default the model's own level holds (high for this one). The thinking budget below caps it in tokens whatever the level.",
    "max_tokens": "The most tokens one answer may be, thinking included. A thinking model that runs out before it starts to answer gives nothing: raise this, or lower the thinking budget. Left at default the rest of the context is free.",
    "system": "A text of your own that the model gets before the conversation: who it should be, how it should answer. Nothing is added to it: no persona, no tools, no memory.",
}  # fmt: skip


def _hub_named(agent: Any, hub: Any) -> tuple[dict[str, str], bool]:
    """The packs of the models folder that the server's config names (file name -> its name there),
    and whether that config could not be read."""
    from abel_core import hub_config as cfg  # noqa: PLC0415

    config = getattr(getattr(agent, "policy", None), "model_config", None)
    named: dict[str, str] = {}
    if config is None or hub.folder is None:
        return named, False
    try:
        for entry in cfg.models(cfg.read(config)):
            file = cfg.model_path(config, str(entry.get("model", "")))
            if file.parent.resolve() == hub.folder.resolve():
                named[file.name] = str(entry.get("alias", ""))
    except (cfg.ConfigError, OSError):
        return {}, True
    return named, False


_STEP_LIGHT = {"known": "green", "checked": "green", "assumed": "white", "teaching": "blue", "to repair": "amber", "not reached": "off"}


def _step_rows(steps: list[Any], titles: dict[str, str], outline: Any, units: bool, button: Any = None) -> tuple[Row, ...]:
    rows = []
    for number, step in enumerate(steps, start=1):
        needs = ", ".join(clean(titles.get(need, need), 40) for need in step.needs)
        where = "; ".join(clean(f"{place.file}: {place.heading}" if place.heading else place.file, 90) for place in step.places)
        size = sum(outline.size(place) for place in step.places) if outline is not None else 0
        note = (f"needs: {needs}" if needs else "needs nothing before it") + (f"   {size:,} characters of material" if units and size else "")
        more = clean(step.why, 240) + (f"\nTaught in: {where}" if where else "")
        rows.append(Row(f"{number}. {clean(step.title, 140)}", note, button(step) if button else (), mark=_STEP_LIGHT.get(step.state, "off"),
                        result="" if step.state == "not reached" else step.state, more=more))  # fmt: skip
    return tuple(rows)


def _courses(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    """The courses, or the one that is open: its goal, its material and its plan. Reading only."""
    from abel_core import course_plans  # noqa: PLC0415
    from abel_core import courses as store  # noqa: PLC0415

    desk = course_plans.for_agent(agent)
    blocks: list[Block] = []
    try:
        found = desk.courses.all()
        course = desk.courses.get(desk.opened) if desk.opened is not None else None
    except store.CourseError as exc:
        if exc.code != "not_found":
            return [_text(str(exc), "warn")]
        desk.opened, course, found = None, None, desk.courses.all()
    if desk.problem:
        blocks.append(_text(desk.problem, "warn"))
    elif desk.said:
        blocks.append(_text(desk.said))
    if course is None:
        blocks.append(Block("rows", "Start a course", entry=Action("New course", "/course new "),
                            help="Type a title, then | and what you want to be able to do: Kerberos | Explain how a login works without the password crossing the network. "
                                 "Put --pt before the title for a course in Portuguese."))  # fmt: skip
        rows = tuple(Row(clean(c.title, 80), clean(c.goal, 160) or "no goal yet", (Action("Open", f"/course open {c.id}"), Action("Delete", f"/course delete {c.id}")),
                         result=f"{c.steps} steps" if c.steps else "no plan yet") for c in found)  # fmt: skip
        blocks.append(Block("rows", "Your courses", "" if rows else "None yet. A course has a goal, your own material, and a plan of steps towards the goal.", rows,
                            help="She plans from your material and teaches from it; lessons and practice come in the next part."))  # fmt: skip
        return blocks
    listed = desk.courses.files(course.id)
    outline = desk.courses.outline(course.id)
    language = store.LANGUAGES[course.language]
    other = "pt" if course.language == "en" else "en"
    blocks.append(Block("rows", clean(course.title, 80), rows=(
        Row("Goal", clean(course.goal, 400) or "none yet: say what you want to be able to do", ()),
        Row("Language", f"{language}; technical terms stay as your material writes them", (Action(f"Use {store.LANGUAGES[other]}", f"/course language {other}"),)),
        Row("Back to the list", actions=(Action("Back", "/course close"),)),
    ), entry=Action("Change the goal", "/course goal ")))  # fmt: skip
    rows = tuple(Row(clean(f.name, 120), ("a picture: listed, not used by the local brain" if f.kind == "image" else f"{f.kind}, {f.sections} {'pages' if f.kind == 'pdf' else 'sections'}, {f.chars:,} characters")
                     + (", local-only" if f.local_only else ""), (Action("Remove", f"/course remove {f.id}", sure=True),)) for f in listed[:60])  # fmt: skip
    total = f"{len(listed)} files, {course.chars:,} characters" + (f" (the first 60 are listed)" if len(listed) > 60 else "")
    blocks.append(Block("rows", "Material", "" if rows else "None: this course would be taught from the model's own knowledge. Check important facts, or add your notes.", rows,
                        entry=Action("Add a file or folder", "/course add "), folded=len(rows) > 8, summary=total if rows else "",
                        help="PDF, Markdown, text. A path with spaces goes in quotes." + (" Part of it is from a local-only folder: this course stays with the local brain." if course.local_only else "")))  # fmt: skip
    every = desk.courses.steps(course.id, None)
    plan = [step for step in every if not step.parent]
    titles = {step.key: step.title for step in every}
    large = outline.chars > store.WHOLE
    if desk.working and desk.working[0] == course.id:
        blocks.append(Block("rows", "The plan", rows=(Row("Working on it", "with a lot of material this takes a minute or two; you can go on with something else", (Action("Stop", "/course discard"),), mark="blue"),)))
    draft = desk.draft if desk.draft is not None and desk.draft.course == course.id else None
    if draft is not None:
        what = f"Proposed steps of the unit \"{clean(titles.get(draft.parent, draft.parent), 60)}\"" if draft.parent else "Proposed plan"
        notes = [f"{len(draft.steps)} steps, made in {round(draft.seconds)} s"]
        if draft.asked_again:
            notes.append("asked for twice (the first did not pass the rules)")
        if draft.notes.get("needs_dropped"):
            notes.append(f"{draft.notes['needs_dropped']} needs left out as already implied")
        if draft.notes.get("places_dropped"):
            notes.append(f"{draft.notes['places_dropped']} places left out as not in the material")
        blocks.append(Block("rows", what, rows=(Row("Keep this plan?", "; ".join(notes), (Action("Accept", "/course accept"), Action("Discard", "/course discard"))),)
                            + _step_rows(draft.steps, {s.key: s.title for s in draft.steps}, outline, large and not draft.parent),
                            help="Nothing is kept until you accept. Click a step for why it is there and where it is taught."))  # fmt: skip
    if plan:
        def button(step: Any) -> tuple[Action, ...]:
            has = any(s.parent == step.key for s in every)
            return (Action("Plan its steps again" if has else "Plan its steps", f"/course unit {step.key}"),) if large and step.places and not desk.working else ()

        blocks.append(Block("rows", "The plan" + (" (units)" if large else ""), rows=_step_rows(plan, titles, outline, large, button),
                            help=("Your material is large, so the plan is made of units; each unit gets its own steps when you ask. " if large else "")
                                 + "Click a step for why it is there and where it is taught."))  # fmt: skip
        for unit in plan:
            inner = [step for step in every if step.parent == unit.key]
            if inner:
                blocks.append(Block("rows", clean(unit.title, 100), rows=_step_rows(inner, titles, outline, False), folded=True, summary=f"{len(inner)} steps"))
        if not desk.working:
            blocks.append(Block("rows", "", rows=(Row("A new plan", "replaces this one when you accept it", (Action("Make a new plan", "/course plan"),)),)))
    elif not desk.working and draft is None:
        blocks.append(Block("rows", "The plan", rows=(Row("No plan yet", "she proposes the steps from your goal" + (" and the outline of your material" if large else " and your material" if listed else ""),
                                                          (Action("Make the plan", "/course plan"),)),)))  # fmt: skip
    return blocks


_HUB_LIGHT = {"fits": "green", "tight": "amber", "too_large": "off", "unknown": "off"}


def _hub(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    """The model hub as it stands: nothing is asked of the site by drawing the page (searching and
    opening a repository are commands)."""
    from abel_core import hub as hubs  # noqa: PLC0415

    hub = hubs.for_agent(agent)
    machine = hub.machine()
    blocks: list[Block] = []
    if hub.problem:
        blocks.append(_text(hub.problem, "warn"))
    going = hub.progress
    if going is not None and going.state in ("running", "checking"):
        card = Card("download", f"Downloading {clean(going.file, 80)}", clean(going.line, 120), stat=("", going.percent), actions=(Action("Cancel", "/hub cancel", sure=True),))
        blocks.append(Block("cards", "", cards=(card,), look="stats"))
    elif going is not None and going.state == "done":
        # Downloaded is not yet usable: say what comes next, where it cannot be missed.
        named, broken = _hub_named(agent, hub)
        here = hub.folder is not None and (hub.folder / going.file).is_file()
        if here and not broken and going.file not in named:
            blocks.append(Block("rows", "Downloaded", rows=(Row(clean(going.file, 120), "next: put it on the model server, so that it can be loaded",
                                                                   (Action("Install", f"/hub install {going.file}"),), mark="green"),)))  # fmt: skip
    elif going is not None:
        blocks.append(_text(f"{going.file}: {going.problem or going.state}", "warn"))
    blocks.append(Block("rows", "Find a model pack", entry=Action("Search", "/hub search "),
                        help="Packs for your model server on Hugging Face. The search text is sent there when you press Enter."))  # fmt: skip
    if hub.shown[0] == "repo" and hub.opened is not None:
        repo = hub.opened
        rows = []
        for pack in repo.packs or ():
            verdict = hubs.fit(pack.size, machine)
            here = (hub.folder / pack.name).exists() if hub.folder is not None else False
            actions = () if here or hub.running() else (Action("Download", f"/hub get {repo.id} {pack.name}"),)
            rows.append(Row(clean(pack.name, 120), clean(f"{hubs.size_text(pack.size)}, {verdict.line}", 200), actions, tone="dim" if verdict.verdict == "too_large" else "",
                            mark=_HUB_LIGHT[verdict.verdict], result="installed" if here else ""))  # fmt: skip
        by = "by the model server's author" if repo.official else "by a third party"
        freer = ", answers without the usual refusals" if repo.freer else ""
        blocks.append(Block("rows", clean(repo.id, 120), "" if rows else "This repository has no model pack.", tuple(rows),
                            help=clean(f"{by}{freer}; {hubs.counts(repo)}. Whether it runs here is an estimate from its size.", 200)))  # fmt: skip
        blocks.append(Block("rows", "", rows=(Row("More about it", "its page on Hugging Face, in your browser", (Action("Open its page", f"/hub web {repo.id}"),)),
                                              Row("Back to the list", actions=(Action("Back", "/hub back"),)))))  # fmt: skip
    elif hub.shown[0] == "search":
        rows, hidden = [], 0
        for repo in hub.found:
            verdicts = [hubs.fit(pack.size, machine).verdict for pack in repo.packs or ()]
            if hub.only_fits and not ({"fits", "tight"} & set(verdicts)):
                hidden += 1
                continue
            light = "green" if "fits" in verdicts else "amber" if "tight" in verdicts else "off"
            who = "server's author" if repo.official else ("uncensored" if repo.freer else "")
            rows.append(Row(clean(repo.id, 120), clean(f"{hubs.counts(repo)}   {hubs.best(repo, machine)}", 200),
                            (Action("Files", f"/hub files {repo.id}"), Action("Web page", f"/hub web {repo.id}")), mark=light, result=who))  # fmt: skip
        title = f"Found for \"{clean(hub.shown[1], 60)}\"" if hub.shown[1] else "All model packs, most downloaded first"
        empty = "" if rows else ("Nothing on this page runs on this machine: try the next one." if hidden else "Nothing by that name has a model pack.")
        blocks.append(Block("rows", title, empty, tuple(rows),
                            help="Green: a pack fits this machine. Amber: it runs, with little memory left. An estimate from sizes."))  # fmt: skip
        switch = Action("Show all", "/hub fits off") if hub.only_fits else Action("Only what runs here", "/hub fits on")
        blocks.append(Block("rows", "", rows=(Row("Showing only what runs on this machine" if hub.only_fits else "Showing every model pack",
                                                  f"{hidden} left out on this page" if hidden else "", (switch,)),)))  # fmt: skip
        turns = ((Action("Previous", "/hub previous"),) if hub.at > 0 else ()) + ((Action("Next", "/hub next"),) if hub.has_more else ())
        if turns:
            blocks.append(Block("rows", "", rows=(Row(f"Page {hub.at + 1}", "" if hub.has_more else "the last one", turns),)))
    elif not hub.shown[0]:
        blocks.append(Block("rows", "", rows=(Row("Browse all model packs", "most downloaded first, eight to a page", (Action("Browse", "/hub search"),)),)))
    left = tuple(Row(clean(name, 120), f"{hubs.size_text(size)} arrived", (Action("Discard", f"/hub discard {name}", sure=True),)) for name, size in hub.leftovers()
                 if going is None or going.state not in ("running", "checking") or going.file != name)  # fmt: skip
    if left:
        blocks.append(Block("rows", "Unfinished", rows=left, help="Download the same file again and it goes on from here."))
    if hub.folder is None:
        blocks.append(_text("No models folder is set, so nothing can be downloaded yet. Name it on the Privacy page, under her places: the folder your model server reads its packs from.", "warn", "In your models folder"))
    else:
        brains = list(getattr(getattr(getattr(agent, "session", None), "brains", None), "all", {}).values())
        used = {brain.model for brain in brains if brain.model}
        local_url = next((brain.url for brain in brains if brain.kind == "tools" and brain.location == "local" and brain.url and " " not in brain.url), "")
        cfg_alias = lambda alias: bool(alias) and not any(ch.isspace() for ch in alias)  # noqa: E731  (a name the command line can carry)
        named, broken = _hub_named(agent, hub)
        if broken:
            blocks.append(_text("The model server's config file cannot be read, so Install and Remove are not offered.", "warn"))
        have = []
        for name, size in hub.installed():
            if broken:
                have.append(Row(clean(name, 120), hubs.size_text(size)))
            elif name in named and not cfg_alias(named[name]):
                have.append(Row(clean(name, 120), clean(f"{hubs.size_text(size)}, on the server as \"{named[name]}\" (a name she cannot type: take it out by hand)", 200), mark="green"))
            elif name in named:
                # A model no brain names yet: offer the brain (her own "/brain add", left for the name to be typed).
                brain = () if named[name] in used or not local_url else (Action("Add a brain", f"/brain add --kind tools --url {local_url} --model {named[name]} "),)
                have.append(Row(clean(name, 120), clean(f"{hubs.size_text(size)}, on the server as {named[name]}", 160), (*brain, Action("Remove", f"/hub remove {named[name]}")), mark="green"))
            else:
                have.append(Row(clean(name, 120), f"{hubs.size_text(size)}, not on the server yet",
                                (Action("Install", f"/hub install {name}"), Action("Install as", f"/hub install {name} ")), mark="off"))  # fmt: skip
        if hub.restart_due:
            blocks.append(Block("rows", "", rows=(Row("The model server has not read the change yet", "it does after a restart", (Action("Restart it", "/hub restart"),), tone="warn"),)))
        blocks.append(Block("rows", "In your models folder", "" if have else "No model pack yet.", tuple(have),
                            help="Install names a pack in the model server's config file and restarts the server; Remove takes it out and moves the file to the trash. Each asks first."))  # fmt: skip
    return blocks


def _direct(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    from abel_core import direct  # noqa: PLC0415

    chat = direct.for_agent(agent)
    if chat is None:
        return [_text("There is no model server on this machine to talk to directly.", "warn")]
    try:
        model = chat.model()
        now = clean(model) if model else "no model loaded"
    except ConnectionError:
        now = "the model server is not answering"
    fields, extras = [], {}
    for key, (kind, low, high, what) in direct.SETTINGS.items():
        label, rests, step = _DIRECT_SHOWN.get(key, (key, None, None))
        value = chat.value(key)
        unset = value is None
        slider = kind in ("number", "whole") and step is not None
        if kind == "choice":
            field = settings.Field(f"direct.{key}", label, "choice", value, choices=direct.CHOICES[key], help=clean(what, 200))
        else:
            field = settings.Field(f"direct.{key}", label, "text" if kind == "text" else "number", rests if unset and (slider or kind == "text") else value,
                                   help=clean(what, 200), limits=(low, high) if slider else None)  # fmt: skip
        fields.append(field)
        explain = _DIRECT_EXPLAINED.get(key) or _EXPLAINED.get(f"sampling.{key}") or _EXPLAINED.get(key)
        extras[field.id] = {"unset": unset, "resets": True, "step": step, "unit": "", "explain": explain}
    turns = f"{chat.turns} turn" + ("" if chat.turns == 1 else "s")
    # How full the model's context is: what the conversation took at its newest answer, of the size the server gives.
    used, size = chat.context
    if used is not None and size:
        turns += f" · context {used:,} of {size:,} tokens ({max(1, round(used * 100 / size))}%)"
    elif used is not None:
        turns += f" · context {used:,} tokens"
    elif size:
        turns += f" · context {size:,} tokens" + (", empty" if not chat.turns else "")
    if chat.left_out:
        turns += f" · {chat.left_out} older turn{'' if chat.left_out == 1 else 's'} no longer sent"
    # Loading and unloading from here, by a button: a model each that is installed and not in memory.
    switches: list[Action] = []
    manager = getattr(agent, "models", None)
    try:
        found = list(manager.list()) if manager is not None else []
    except Exception:
        found = []
    if found and manager.can_load:
        switches = [Action(f"Load {clean(m.id, 40)}", f"/direct load {m.id}") for m in found[:6] if m.status != "loaded" and m.status != "unavailable"]
        if any(m.status == "loaded" for m in found):
            switches.append(Action("Unload", "/direct unload"))
    set_now = " · ".join(f"{key} {shown}" for key, shown, _ in chat.described() if key != "system" and shown != "the model's own")
    return [
        Block("rows", now, f"{turns} · no persona, no tools, no memory · nothing is saved, nothing leaves this machine",
              rows=(Row("", actions=(*switches, Action("Clear", "/direct clear"))),), summary=set_now or "the model's own sampling", look="bar"),
        Block("fields", "Sampling", fields=tuple(fields), help="For the direct chat only. What is left at default is not sent.", extras=extras, look="side"),
    ]


# --- the log and the rest ----------------------------------------------------------------------------


_DESK_WORDS = {"project_new": "Project added", "project_forget": "Project forgotten", "terminal_start": "Terminal started",
               "terminal_end": "Terminal ended", "terminal_typed": "You typed in a terminal",
               "compose_send": "You sent a text to an agent", "compose_improve": "Improved a text of yours", "worktree_remove": "An agent's folder removed"}  # fmt: skip
_LOG_MARKS = {"tool_call": "green", "cloud_run": "blue", "cloud_step": "blue", "confirm_request": "white", "confirm_response": "white",
              "setting_changed": "violet", "setting_refused": "violet", "memory_add": "green", "memory_forget": "green"}  # fmt: skip


# What each tool did, in words, and its picture.
_DID = {
    "read_file": ("Read a file", "file"), "list_dir": ("Looked into a folder", "folder"), "find_files": ("Looked for files", "search"),
    "search_text": ("Searched in files", "search"), "git_status": ("Looked at a repository", "git"), "git_diff": ("Looked at changes", "git"),
    "git_log": ("Read a history", "git"), "git_commit": ("Made a commit", "pen"), "git_push": ("Pushed to a remote", "cloud"),
    "open_path": ("Opened a file or folder", "app"), "open_note": ("Opened a note", "app"), "open_url": ("Opened a link", "link"), "open_app": ("Opened an app", "app"),
    "list_apps": ("Looked at the apps", "app"), "system_status": ("Checked the machine", "act"), "disk_usage": ("Measured a folder", "act"),
    "top_apps": ("Looked at what is busy", "act"), "system_map": ("Read the system map", "file"), "add_note": ("Added a note", "pen"),
    "write_note": ("Wrote a note", "pen"), "replace_in_note": ("Changed a note", "pen"), "remember": ("Remembered a fact", "memory"),
    "forget": ("Forgot a fact", "memory"), "add_reminder": ("Set a reminder", "clock"), "cancel_reminder": ("Cancelled a reminder", "clock"),
    "list_reminders": ("Looked at the reminders", "clock"), "tunnel_status": ("Looked at the tunnel", "shield"), "tunnel_switch": ("Switched the tunnel", "shield"),
    "switch_brain": ("Changed her brain", "brain"), "escalate_to_cloud": ("Asked a cloud brain", "cloud"), "cloud": ("Sent a task to the cloud", "cloud"),
}  # fmt: skip
_LOG_ICONS = {"confirm_request": "ask", "confirm_response": "ask", "cloud_run": "cloud", "cloud_step": "cloud", "setting_changed": "set", "setting_refused": "set",
              "memory_add": "memory", "memory_forget": "memory", "project_new": "folder", "project_forget": "folder", "terminal_start": "term",
              "terminal_end": "term", "terminal_typed": "term", "compose_send": "term", "compose_improve": "pen", "worktree_remove": "folder"}  # fmt: skip


def _local(event: dict[str, Any]) -> datetime | None:
    """When an event was logged, in this machine's time."""
    return _when(event.get("ts", ""))


def _when(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text)).astimezone()
    except ValueError:
        return None


def _is_bad(event: dict[str, Any]) -> bool:
    return event.get("ok") is False or event.get("outcome") == "error" or event.get("approved") is False or event.get("event") == "setting_refused"


def _log_row(event: dict[str, Any]) -> Row:
    """One event as a plain line: what happened, about what, and how it ended. Only the fields on
    the allowlist are ever shown; the details (``more``) are those same fields by name."""
    kind = str(event.get("event", ""))
    get = lambda name: clean(event.get(name), 60) if name in _LOG_FIELDS.get(kind, ()) and event.get(name) not in (None, "") else ""  # noqa: E731
    bad = _is_bad(event)
    failed = f"failed: {get('error_code')}" if get("error_code") else "failed"
    if kind == "tool_call":
        words = _DID.get(str(event.get("tool")), ("", ""))[0] or get("tool").replace("_", " ").capitalize() or "A tool"
        text, about, result = words, "asked first" if event.get("asked") is True else "", failed if bad else "ok"
    elif kind == "confirm_request":
        text, about, result = "Asked you", " · ".join(part for part in (get("tool") or get("action"), get("level")) if part), ""
    elif kind == "confirm_response":
        text, about, result = ("You said no", "", "declined") if bad else ("You said yes", "", "")
    elif kind == "cloud_run":
        cost = event.get("cost_usd")
        paid = f"about ${cost:.4f}" if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0 else ""
        text, about, result = "Sent to a cloud brain", " · ".join(part for part in (get("brain"), get("mode").replace("_", " ")) if part), failed if bad else paid
    elif kind == "cloud_step":
        text, about, result = "Cloud step", get("tool"), failed if bad else get("outcome")
    elif kind == "setting_changed":
        text, about, result = "Setting changed", get("field"), "you said yes" if event.get("asked") is True else ""
    elif kind == "setting_refused":
        text, about, result = "Setting not changed", get("field"), get("code")
    elif kind in ("memory_add", "memory_forget"):
        text, about, result = ("Remembered a fact" if kind == "memory_add" else "Forgot a fact"), "", failed if bad else ""
    elif kind in _DESK_WORDS:
        text, about, result = _DESK_WORDS[kind], get("terminal"), f"code {get('code')}" if get("code") else f"{get('bytes')} bytes" if get("bytes") else ""
    else:
        text, about, result = clean(kind).replace("_", " ").capitalize(), "", ""
    at = _local(event)
    icon = _DID.get(str(event.get("tool")), ("", "act"))[1] if kind == "tool_call" else _LOG_ICONS.get(kind, "act")
    more = " · ".join(f"{name}: {clean(event[name], 80)}" for name in _LOG_FIELDS.get(kind, ()) if event.get(name) not in (None, ""))
    return Row(text, about, tone="warn" if bad else "", when=at.strftime("%H:%M") if at else "", mark="amber" if bad else _LOG_MARKS.get(kind, "white"),
               result=result, more=more, icon=icon)  # fmt: skip


def _day(at: datetime | None, today: datetime) -> str:
    if at is None:
        return "Earlier"
    if at.date() == today.date():
        return "Today"
    if at.date() == (today - timedelta(days=1)).date():
        return "Yesterday"
    return f"{at.day} {at.strftime('%B')}" + ("" if at.year == today.year else f" {at.year}")


LOG_COUNTED = 2000  # how many of the newest events today's figures are counted from


# --- the model server's own figures ------------------------------------------------------------------

SERVER_REQUESTS = 12
_STATES = {"idle": "Ready", "unloaded": "Unloaded", "loading": "Loading", "busy": "Working", "generating": "Working", "prefill": "Reading"}


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _count(value: Any) -> str:
    number = _num(value)
    return "–" if number is None else f"{int(number):,}"


def _gib(value: Any) -> str:
    number = _num(value)
    return "–" if number is None else f"{number / 2**30:.1f} GB"


def _span(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s"
    return f"{seconds / 60:.0f} min" if seconds < 5400 else f"{seconds / 3600:.1f} h"


def _rate(value: Any) -> str:
    number = _num(value)
    return "–" if number is None or number <= 0 else f"{number:,.1f} tok/s"


def _per_second(tokens: Any, ms: Any) -> float | None:
    tokens, ms = _num(tokens), _num(ms)
    return tokens * 1000 / ms if tokens and ms else None


def _share(part: Any, whole: Any) -> int:
    part, whole = _num(part), _num(whole)
    return max(0, min(100, round(100 * part / whole))) if part is not None and whole else 0


def _server_request(entry: dict) -> Row:
    at, took = _num(entry.get("time")), _num(entry.get("duration_s"))
    when = datetime.fromtimestamp(at).astimezone().strftime("%H:%M") if at else ""
    ended = clean(str(entry.get("finish") or ""), 20)
    first = _num(entry.get("ttft_s"))
    more = [f"{_count(entry.get('prompt_tokens'))} tokens read, {_count(entry.get('reused'))} of them from the cache"]
    if first is not None:
        more.append(f"first word after {first:.2f} s")
    if ended:
        more.append(f"ended: {ended}")
    return Row(f"{_count(entry.get('output_tokens'))} tokens written at {_rate(entry.get('decode_tok_s'))}", when=when,
               mark="green" if ended in ("stop", "tool_calls", "") else "amber", result="" if took is None else f"{took:.1f} s", more=", ".join(more))  # fmt: skip


def _experts(found: dict) -> Block | None:
    """The server's sample of the model's experts as a map: where each lives (0 graphics memory, 1
    another card, 2 ordinary memory, 3 the disk), how often it was looked up lately (0 to 1, against
    the busiest), and whether it is being looked up right now."""
    tier, recent, routed = (found.get(name) if isinstance(found.get(name), list) else [] for name in ("tier", "recent", "routed"))
    if not tier or not (len(tier) == len(recent) == len(routed)):
        return None
    where = tuple(float(min(3, max(0, int(_num(t) or 0)))) for t in tier)
    busiest = max((_num(r) or 0.0 for r in recent), default=0.0)
    warm = tuple((_num(r) or 0.0) / busiest if busiest > 0 else 0.0 for r in recent)
    now = tuple(1.0 if (_num(r) or 0.0) > 0 else 0.0 for r in routed)
    off_card = sum(1 for t in where if t > 0)
    return Block("rows", "Experts", layout="major", look="map", numbers=(where, warm, now),
                 help=f"{len(where)} of the model's {_count(found.get('total'))} experts, sampled evenly. Brighter: looked up more lately. "
                      f"Warm colour: kept outside the graphics memory ({off_card} of these) and in use now.")  # fmt: skip


def _basalt_version(build: dict, engine: dict) -> str:
    """Prefer the server build. The engine can also give a name instead of a version."""
    for value in (build.get("version"), engine.get("version"), engine.get("engine")):
        if isinstance(value, str) and re.fullmatch(r"[vV]?[0-9]+(?:\.[0-9]+)+(?:[-+][0-9A-Za-z][0-9A-Za-z.+-]*)?", value.strip()):
            return clean(value, 20)
    return ""


def _engine_rows(build: dict, engine: dict, state: str) -> list[Row]:
    version = _basalt_version(build, engine)
    rows = [Row("Basalt", result=version)] if version else []
    if state == "unloaded":
        return rows

    def count(name: str, minimum: int = 1) -> int | None:
        value = engine.get(name)
        # _count formats via float. Keep only whole counts it can represent exactly.
        if type(value) in (int, float) and minimum <= value < 2**53 and value.is_integer():
            return int(value)
        return None

    quant = engine.get("quant")
    if isinstance(quant, str) and (precision := clean(quant, 20)):
        rows.append(Row("Precision", result=precision))
    if context := count("context"):
        rows.append(Row("Context", result=f"{context:,} tokens"))
    slots, total = count("expert_slots", 0), count("expert_total")
    if slots is not None or total is not None:
        rows.append(Row("Experts on the card", result=f"{_count(slots)} of {_count(total)}"))
    return rows


def _server(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    """What the model server says about itself: state, speed, its newest requests and the hardware.
    Figures only: the server reports sizes and times of requests, never their text."""
    manager = getattr(agent, "models", None)
    if manager is None:
        return [_text("No model server is set up for this brain.", "warn")]
    try:
        figures = manager.figures()
    except Exception:
        return [_text("The model server is not answering. Is it running?", "warn")]
    if figures is None:
        return [_text("This model server reports no figures about itself.", "dim")]
    part = lambda name: figures.get(name) if isinstance(figures.get(name), dict) else {}  # noqa: E731
    live, totals, engine, hardware = part("live"), part("totals"), part("engine"), part("hardware")
    requests = [r for r in figures.get("requests") or [] if isinstance(r, dict)]
    requests.sort(key=lambda r: _num(r.get("time")) or 0.0, reverse=True)
    state = str(live.get("state") or "")
    slots = live.get("slots") if isinstance(live.get("slots"), dict) else {}
    since = _num(totals.get("since"))
    newest = requests[0] if requests else {}
    reused = _share(totals.get("reused"), totals.get("prompt"))
    now = _num(live.get("tok_s"))
    cards = (
        Card("", "State", _STATES.get(state, clean(state, 20).capitalize() or "–"), badges=(clean(str(engine.get("model") or "no model"), 24),
             f"{_count(slots.get('active'))} working, {_count(live.get('queued'))} waiting")),
        Card("", "Speed", _rate(now if now else newest.get("decode_tok_s")), badges=(("now" if now else "last") + f", average {_rate(_per_second(totals.get('written'), totals.get('decode_ms')))}",)),
        Card("", "Requests", _count(totals.get("requests")), badges=("since it started " + (_span(max(0.0, time.time() - since)) + " ago" if since else ""),)),
        Card("", "Tokens", _count(totals.get("written")), badges=(f"written; {_count(totals.get('prompt'))} read", f"{reused}% from the cache"), stat=("", reused)),
    )  # fmt: skip
    blocks = [Block("cards", cards=cards, look="stats")]
    experts = _experts(part("experts_map"))
    if experts is not None:
        blocks.append(experts)
    oldest_first = requests[:SERVER_REQUESTS][::-1]
    if oldest_first:
        read = tuple(max(0.0, (_num(r.get("prompt_tokens")) or 0.0) - (_num(r.get("reused")) or 0.0)) for r in oldest_first)
        blocks.append(Block("rows", "Tokens per request", layout="minor", look="chart", help="Grey: read from the prompt (what the cache did not have). Coloured: written. Oldest left.",
                            numbers=(read, tuple(_num(r.get("output_tokens")) or 0.0 for r in oldest_first))))  # fmt: skip
    rows = tuple(_server_request(entry) for entry in requests[:SERVER_REQUESTS])
    blocks.append(Block("rows", "Recent requests", rows=rows, look="timeline") if rows else _text("No request since the server started.", "dim", "Recent requests"))
    gpus = [g for g in hardware.get("gpus") or [] if isinstance(g, dict)]
    names = [g for g in part("hardware_static").get("gpus") or [] if isinstance(g, dict)]
    for place, gpu in enumerate(gpus[:2]):
        parts = gpu.get("vram_parts") if isinstance(gpu.get("vram_parts"), dict) else {}
        card = [Row("Load", result=f"{_count(gpu.get('util'))}%"), Row("Temperature", result=f"{_count(gpu.get('temp'))} °C"),
                Row("Power", result=f"{_count(gpu.get('power'))} of {_count(gpu.get('power_limit'))} W"),
                Row("Video memory", result=f"{_gib(gpu.get('mem_used'))} of {_gib(gpu.get('mem_total'))}")]  # fmt: skip
        if parts:
            card.append(Row("of it the model", result=f"{_gib((_num(parts.get('experts')) or 0) + (_num(parts.get('kv')) or 0))}", tone="dim"))
        name = clean(str(names[place].get("name") or ""), 40) if place < len(names) else ""
        blocks.append(Block("rows", "Graphics card", rows=tuple(card), layout="minor", help=name))
    ram = hardware.get("ram_parts") if isinstance(hardware.get("ram_parts"), dict) else {}
    machine = [Row("Processor", result=f"{_count(hardware.get('cpu'))}%"), Row("Memory", result=f"{_gib(hardware.get('ram_used'))} of {_gib(hardware.get('ram_total'))}")]
    if _num(ram.get("experts")):
        machine.append(Row("of it the model", result=_gib(ram.get("experts")), tone="dim"))
    blocks.append(Block("rows", "This PC", rows=tuple(machine), layout="minor"))
    about = _engine_rows(part("build"), engine, state)
    if about:
        blocks.append(Block("rows", "Engine", rows=tuple(about), layout="minor"))
    return blocks


def _log_stats(agent: Any, today: datetime) -> Block:
    """Today in four figures, counted from the newest events of the log."""
    events = [e for e in agent.audit.newest(LOG_COUNTED, frozenset({"tool_call", "confirm_response", "cloud_run"}))
              if (at := _local(e)) is not None and at.date() == today.date()]  # fmt: skip
    of = lambda kind: [e for e in events if e.get("event") == kind]  # noqa: E731
    tools, answers, sent = of("tool_call"), of("confirm_response"), of("cloud_run")
    cards = []
    cloud = getattr(agent, "cloud", None)
    if cloud is not None:
        try:
            spent, cap, money = cloud.spent_today(), cloud.config.budget_per_day_usd, cloud.config.money
            cards.append(Card("", "Cloud today", money(spent), badges=(f"of {money(cap)}",), stat=("", round(100 * spent / cap) if cap > 0 else 0)))
        except Exception:
            pass
    failed, declined = sum(_is_bad(e) for e in tools), sum(_is_bad(e) for e in answers)
    cards += [Card("", "Tool calls today", str(len(tools)), badges=(f"{failed} failed" if failed else "none failed",)),
              Card("", "Questions to you", str(len(answers)), badges=(f"{declined} declined" if declined else "none declined",)),
              Card("", "Sent off the machine", str(len(sent)), badges=("request" if len(sent) == 1 else "requests",))]  # fmt: skip
    return Block("cards", cards=tuple(cards), look="stats")


_LOG_CHIPS = (("", "All"), ("tools", "Tools"), ("confirmations", "Questions"), ("cloud", "Cloud"), ("settings", "Settings"), ("failed", "Failed or declined"))


def _days(events: list[dict[str, Any]], today: datetime) -> list[Block]:
    days: dict[str, list[Row]] = {}
    for event in events:
        days.setdefault(_day(_local(event), today), []).append(_log_row(event))
    return [Block("rows", day, rows=tuple(rows), look="timeline") for day, rows in days.items()]


def _activity(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    """What she did on this machine: her tools' own lines of the log, and nothing else."""
    found = _days(agent.audit.newest(LOG_ROWS, frozenset({"tool_call"})), datetime.now().astimezone())
    # That it went well needs no word here: only what did not is marked.
    return [replace(day, rows=tuple(replace(row, result="" if row.result == "ok" else row.result) for row in day.rows)) for day in found] or [
        _text("Nothing yet. What she does on this machine (a file read, a commit made, an app opened) is listed here.", "dim")]


def _log(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    wanted = wanted if wanted in LOG_FILTERS or wanted == "failed" else ""
    kinds = LOG_FILTERS.get(wanted)
    events = agent.audit.newest(LOG_COUNTED if wanted == "failed" else LOG_ROWS, frozenset(kinds) if kinds else frozenset(_LOG_FIELDS))
    if wanted == "failed":
        events = [e for e in events if _is_bad(e)][:LOG_ROWS]
    today = datetime.now().astimezone()
    blocks = [_log_stats(agent, today),
              Block("rows", rows=(Row("", actions=tuple(Action(label, "", show=name, on=name == wanted) for name, label in _LOG_CHIPS)),), look="filters")]  # fmt: skip
    blocks.extend(_days(events, today))
    if not events:
        blocks.append(_text("Nothing of that kind is logged." if wanted else "Nothing logged yet.", "dim"))
    blocks.append(_text("Click a line for its details. The file itself holds more; nothing here can change it.", "dim"))
    return blocks


def _is_socket(path: Path) -> bool:
    try:
        return stat.S_ISSOCK(os.lstat(path).st_mode)
    except OSError:
        return False


def _short(path: Path, home: Path) -> str:
    try:
        return "~/" + str(Path(path).relative_to(home))
    except ValueError:
        return str(path)


def _about(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    from importlib.metadata import PackageNotFoundError, version as _version  # noqa: PLC0415

    from abel_core.ipc import PROTOCOL  # noqa: PLC0415

    try:
        version = _version("abel-core")
    except PackageNotFoundError:
        version = "(development copy)"
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent"))
    # From the model manager, whose requests are short; the brain's own client may wait a minute.
    manager = getattr(agent, "models", None)
    try:
        model = "not set up" if manager is None else ("a model is loaded" if any(m.status == "loaded" for m in manager.list()) else "no model is loaded")
    except Exception:
        model = "not answering"
    voice = _is_socket(runtime / "abel-voice.sock")
    services = (Row("Core", "running", mark="green"), Row("Voice", "running" if voice else "not running", mark="green" if voice else "off"),
                Row("Local model", model, mark="green" if model == "a model is loaded" else "off"))  # fmt: skip
    keys = (Row("Show or hide her", keys=("abel show",)), Row("Open the chat", keys=("abel chat",)), Row("Talk to her", keys=("abel listen",)),
            Row("Her window", keys=("abel app",)), Row("Her window, from the chat box", keys=("Ctrl", "M")), Row("Find a page or a setting", keys=("Ctrl", "K")), Row("The same, in a terminal", keys=("Ctrl", "Shift", "K")), Row("Sections", keys=("Ctrl", "1 … 6")), Row("Next page", keys=("Ctrl", "Tab")),
            Row("Text size", keys=("Ctrl", "+", "-", "0")), Row("Close the chat box", keys=("Esc",)))  # fmt: skip
    blocks = [_text(f"ABEL {version}, protocol {PROTOCOL}. A desktop companion with a local brain and cloud brains you choose."),
              Block("rows", "Services", rows=services, layout="minor", help="What is running right now."),
              Block("rows", "Keys", rows=keys, layout="major", help="Those that begin with abel are commands: bind each to a key in your desktop's settings. The keys for terminals are in the guide (/guide terminals)."),
              Block("rows", "Guide", rows=(Row("", actions=tuple(Action(name.capitalize(), f"/guide {name}") for name in guide.topics())),),
                    layout="major", help="Short pages on how she works.", look="chips")]  # fmt: skip
    if files is not None:
        where = tuple(Row(label, result=_short(path, home)) for label, path in (("Permissions and places", files.policy), ("Brains", files.brains),
                      ("Cloud budgets", files.cloud), ("Voice", files.voice), ("Keys (sealed)", files.keys)))  # fmt: skip
        blocks.append(Block("rows", "Settings files", rows=where, layout="minor", help="Where the settings on these pages are kept."))
    return blocks


_BUILDERS = {"chats": _chats, "memory": _memory, "courses": _courses, "brains": _brains, "models": _models, "server": _server, "direct": _direct, "hub": _hub, "voice": _voice, "behaviour": _behaviour,
             "privacy": _privacy, "log": _log, "about": _about, "activity": _activity}  # fmt: skip
