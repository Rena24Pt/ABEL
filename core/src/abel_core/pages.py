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
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from abel_core import guide, settings

PAGES: tuple[str, ...] = ("chats", "memory", "brains", "models", "direct", "voice", "behaviour", "privacy", "log", "about")
MAX_ROWS = 200
MAX_TEXT = 300
LOG_ROWS = 150
LOG_FILTERS = {"cloud": {"cloud_run", "cloud_step"}, "confirmations": {"confirm_request", "confirm_response"},
               "settings": {"setting_changed", "setting_refused"}, "tools": {"tool_call"}}  # fmt: skip
# What a log line may show of an event, by kind. Anything else in the event stays in the file.
_LOG_FIELDS = {
    "cloud_run": ("brain", "mode", "model", "asked", "ok", "error_code"),
    "cloud_step": ("tool", "outcome"),
    "confirm_request": ("tool", "action", "level"),
    "confirm_response": ("approved",),
    "setting_changed": ("field", "asked"),
    "setting_refused": ("field", "code"),
    "tool_call": ("tool", "outcome", "error_code", "asked"),
    "memory_add": ("ok", "error"),
    "memory_forget": ("ok", "error"),
}


def clean(text: object, limit: int = MAX_TEXT) -> str:
    """One plain line: no control characters, runs of space as one, cut with a mark."""
    if text is None:
        return ""
    plain = "".join(c if c not in "\n\r\t" else " " for c in str(text))
    plain = "".join(c for c in plain if ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F)
    plain = " ".join(plain.split())
    return plain if len(plain) <= limit else plain[: limit - 1] + "…"


@dataclass(frozen=True)
class Action:
    label: str
    run: str  # the command line; one that ends in a space takes what the user types after it
    sure: bool = False  # the avatar asks "sure?" in place first; the command still decides


@dataclass(frozen=True)
class Row:
    text: str
    note: str = ""
    actions: tuple[Action, ...] = ()
    tone: str = ""  # "", "warn" or "dim"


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


MAX_BADGES, MAX_BADGE_CHARS, MAX_CARDS = 6, 24, 24
LAYOUTS = ("wide", "major", "minor")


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


def shown_as(field: settings.Field) -> dict[str, Any]:
    """How the avatar should draw one setting: the control, with what that control needs.
    Presentation only: what a change may do is decided when it is sent (settings.plan)."""
    badges = (["asks_first"] if field.asks else []) + (["restart"] if field.restart else [])
    shown: dict[str, Any] = {"control": "text", "badges": badges}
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


def _text(text: str, tone: str = "", title: str = "") -> Block:
    return Block("text", title=title, text=clean(text, 1000), tone=tone)


def as_message(page: str, blocks: list[Block]) -> dict[str, Any]:
    out = []
    for block in blocks:
        rows = [asdict(row) for row in block.rows[:MAX_ROWS]]
        if len(block.rows) > MAX_ROWS:
            rows.append(asdict(Row(f"… {len(block.rows) - MAX_ROWS} more", tone="dim")))
        fields = [{"id": f.id, "label": f.label, "kind": f.kind, "value": f.value, "choices": list(f.choices), "help": f.help, "asks": f.asks,
                   **shown_as(f)} for f in block.fields]  # fmt: skip
        cards = [{"id": clean(c.id, 60), "title": clean(c.title, 60), "sub": clean(c.sub, 80), "colour": c.colour if c.colour in ("green", "blue", "red") else "",
                  "badges": [clean(b, MAX_BADGE_CHARS) for b in c.badges[:MAX_BADGES]],
                  "stat": {"label": clean(c.stat[0], 40), "percent": max(0, min(100, int(c.stat[1])))} if c.stat else None,
                  "actions": [asdict(a) for a in c.actions], "current": c.current} for c in block.cards[:MAX_CARDS]]  # fmt: skip
        out.append({"kind": block.kind, "title": block.title, "text": block.text, "tone": block.tone, "rows": rows, "fields": fields,
                    "entry": asdict(block.entry) if block.entry else None, "folded": block.folded, "summary": clean(block.summary, 160),
                    "layout": block.layout if block.layout in LAYOUTS else "wide", "of": clean(block.of, 60), "help": clean(block.help, 200),
                    "cards": cards})  # fmt: skip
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


def _chat_row(chat: Any) -> Row:
    turns = f"{chat.turns} turn" + ("" if chat.turns == 1 else "s")
    note = f"{turns} · {clean(chat.updated)}" + (" · local only" if chat.local_only else "")
    actions = (Action("Open", f"/chats open {chat.id}"), Action("Move to", f"/chats move {chat.id} "), Action("Delete", f"/chats delete {chat.id}", sure=True))
    return Row(clean(chat.title), note, actions)


def _chats(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    store = getattr(agent, "chats", None)
    if store is None:
        return [_text("Saved chats are not set up here.", "warn")]
    blocks = [_text("Conversations you chose to keep. Each has its own context; /save keeps the one you are in.")]
    saved = getattr(agent, "saved", None)
    if saved is not None:
        blocks.append(Block("rows", "Open now", rows=(Row(clean(saved.title), "every turn is kept with it", (Action("Rename to", "/save "),)),)))
    for folder in store.folders():
        about = f"Brain: {clean(folder.brain)}. " if folder.brain else ""
        about += f"Instructions: {clean(folder.instructions, 200)}" if folder.instructions else "No instructions."
        rows = tuple(_chat_row(c) for c in store.chats(folder.name))
        rows += (Row("This folder", "", (Action("New chat here", f"/chats new {folder.name}"), Action("Instructions", f"/folder instructions {folder.name} "),
                                         Action("Brain", f"/folder brain {folder.name} "), Action("Delete folder", f"/folder delete {folder.name}", sure=True)), "dim"),)  # fmt: skip
        blocks.append(Block("rows", clean(folder.name), about, rows))
    loose = tuple(_chat_row(c) for c in store.chats(unsorted=True))
    blocks.append(Block("rows", "Unsorted", "" if loose else "No chats outside a folder.", loose, entry=Action("New folder", "/folder add ")))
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
                () if current else (Action("Use", f"/brain {brain}"),), current)  # fmt: skip


def _today(agent: Any) -> Block | None:
    """What the cloud brains cost today, of the one daily budget they share."""
    cloud = getattr(agent, "cloud", None)
    if cloud is None:
        return None
    spent, cap, money = cloud.spent_today(), cloud.config.budget_per_day_usd, cloud.config.money
    percent = round(100 * spent / cap) if cap > 0 else 0
    card = Card("", "Cloud spend", f"{money(spent)} of {money(cap)}", "", (), ("of today's budget", percent))
    return Block("cards", "Today", cards=(card,), layout="minor", help="All cloud brains share one budget for the day.")


def _brains(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    sections = _sections(files, home)
    if sections is None:
        return [_text(_NO_SETTINGS, "warn")]
    blocks = [Block("fields", "Which brain does what", fields=sections["defaults"].fields,
                    help="Loosening what a brain may see or do asks first, with a card.")] if "defaults" in sections else []  # fmt: skip
    cards, own = [], []
    for name, section in sections.items():
        if not name.startswith("brains."):
            continue
        brain = name.removeprefix("brains.")
        cards.append(_brain_card(agent, brain, section.fields))
        rows = (Row("This brain", "", (Action("Set key", f"/brain key {brain}"), Action("Remove", f"/brain remove {brain}")), "dim"),)
        own.append(Block("fields", section.title, fields=section.fields, rows=rows, of=brain))
    blocks.append(Block("cards", "Brains", cards=tuple(cards), help="Choose a card to see and change that brain's settings."))
    blocks.extend(own)
    more = Block("rows", "More", rows=(Row("Another brain", "a local server, a remote one, Claude Code or Codex", (Action("Add a brain", "/brain add"),)),),
                 layout="major")  # fmt: skip
    today = _today(agent)
    blocks.extend([more, today] if today is not None else [more])
    return blocks


_PHRASES = ('"Abel, appear"', '"Abel, disappear"', '"Abel, listen"')
_VOICE_TILES = (
    ("How she talks", "major", "Blips are made on this machine. The online voice sends the answer's text out.",
     ("sound", "volume", "blip_pitch", "speak", "pace", "expression", "voice")),
    ("Listening", "minor", "The talk key always works. Her spoken commands keep the microphone open.", ("wake_word", "microphone")),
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
    rows = {"Listening": tuple(Row(phrase, tone="dim") for phrase in _PHRASES), "Online voice": online}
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
    places = settings.Section("assistant", sections["assistant"].title, tuple(f for f in sections["assistant"].fields if f.id != "assistant.address"))
    tiles = (("deny", "major", "What nobody reads: not her, not any brain."), ("local_only", "minor", "What never leaves this machine."),
             ("assistant", "major", "Her own places."), ("dont_ask", "minor", "What she may do without asking first."),
             ("cloud", "wide", "What cloud tasks may cost and reach."))  # fmt: skip
    blocks = []
    for name, layout, help_ in tiles:
        section = places if name == "assistant" else sections.get(name)
        if section is not None:
            blocks.append(Block("fields", section.title, fields=section.fields, layout=layout, help=help_))
    return blocks


def _behaviour(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    blocks: list[Block] = []
    sections = _sections(files, home)
    if sections is not None and "assistant" in sections:
        blocks.append(Block("fields", "With you", fields=tuple(f for f in sections["assistant"].fields if f.id == "assistant.address"), layout="major"))
    rest = getattr(agent, "rest", None)
    if rest is not None:
        blocks.append(Block("rows", "Rest mode", clean(rest.describe()), (Row("Rest now, or wake", "", (Action("Rest", "/rest on"), Action("Wake", "/rest off"))),),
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
        rows.append(Row(clean(model.name), " · ".join(parts), (action,) if loaded or (nameable and not model.problem) else (), "warn" if model.problem else ""))
    blocks = [_text("The models the server has. Loading one takes a few seconds and most of the graphics memory."),
              Block("rows", "Installed", "" if rows else "The server lists no models.", tuple(rows))]  # fmt: skip
    # The server's own defaults, changed through its own interface (which checks each value itself).
    from abel_core import direct  # noqa: PLC0415

    server = direct.server_for(agent)
    listed = server.listed() if server is not None else []
    if listed:
        defaults = tuple(Row(clean(s.key), f"{clean(s.value)} · {clean(s.help, 200)}",
                             (Action("Change", f"/server set {s.key} "), Action("Default", f"/server set {s.key} default")))
                         for s in listed)  # fmt: skip
        blocks.append(Block("rows", "Model server defaults", "For every request that sets nothing itself. Used from the next load of the model.",
                            defaults, folded=True, summary=f"{len(defaults)} settings of the server itself"))  # fmt: skip
        context = next((f"{m.context} tokens" for m in found if m.status == "loaded" and m.context), None)
        if context:
            blocks.append(_text(f"Context size of the loaded model: {context}. It is fixed when the model is installed and cannot be changed from here.", "dim"))
    return blocks


def _direct(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    from abel_core import direct  # noqa: PLC0415

    chat = direct.for_agent(agent)
    if chat is None:
        return [_text("There is no model server on this machine to talk to directly.", "warn")]
    try:
        model = chat.model()
        now = clean(model) if model else "none loaded: load one under Local models"
    except ConnectionError:
        now = "the model server is not answering"
    rows = tuple(Row(key, f"{clean(shown, 120)} · {what}", (Action("Change", f"/direct set {key} "), Action("Default", f"/direct set {key} default")))
                 for key, shown, what in chat.described())  # fmt: skip
    turns = f"{chat.turns} turn" + ("" if chat.turns == 1 else "s")
    return [
        _text("Straight to the local model: no persona, no working rules, no tools, no memory. What you type below goes to it "
              "as it is, with this page's conversation. Nothing here is saved, and nothing leaves this machine."),
        Block("rows", "Now", rows=(Row("Model", now), Row("This conversation", turns, (Action("Clear", "/direct clear"),)))),
        Block("rows", "Sampling", "Sent only when set; otherwise the model server's own defaults apply.", rows, folded=True,
              summary=" · ".join(f"{key} {shown}" for key, shown, _ in chat.described() if key != "system" and shown != "the model's own") or "the model's own"),  # fmt: skip
    ]


# --- the log and the rest ----------------------------------------------------------------------------


def _log_row(event: dict[str, Any]) -> Row:
    kind = str(event.get("event", ""))
    when = clean(event.get("ts", ""))[:19].replace("T", " ")
    shown = [f"{name}: {clean(event[name], 80)}" for name in _LOG_FIELDS.get(kind, ()) if event.get(name) not in (None, "")]
    cost = event.get("cost_usd")
    if kind == "cloud_run" and isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
        shown.append(f"about ${cost:.4f}")
    bad = event.get("ok") is False or event.get("outcome") == "error" or event.get("approved") is False
    return Row(f"{clean(kind).replace('_', ' ')}  ·  {when}", " · ".join(shown), tone="warn" if bad else "")


def _log(agent: Any, files: Any, home: Path, wanted: str) -> list[Block]:
    kinds = LOG_FILTERS.get(wanted)
    events = agent.audit.newest(LOG_ROWS, frozenset(kinds) if kinds else frozenset(_LOG_FIELDS))
    blocks = []
    cloud = getattr(agent, "cloud", None)
    if cloud is not None:
        try:
            config = cloud.config
            blocks.append(_text(f"Today: {config.money(cloud.spent_today())} of {config.money(config.budget_per_day_usd)} (estimates)."))
        except Exception:
            pass
    blocks.append(_text("Filters: cloud, confirmations, settings, tools. The file itself holds more; nothing here can change it.", "dim"))
    blocks.append(Block("rows", "Newest first", "" if events else "Nothing logged yet.", tuple(_log_row(e) for e in events)))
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
    services = (Row("Core", "running (it is answering you)"), Row("Voice", "running" if _is_socket(runtime / "abel-voice.sock") else "not running"),
                Row("Local model", model))  # fmt: skip
    keys = (Row("Show or hide her", "the key bound to `abel show`"), Row("Open the chat", "the key bound to `abel chat`"),
            Row("Talk to her", "the key bound to `abel listen`"), Row("Small and full size", "Ctrl+M"),
            Row("Sections", "Ctrl+1 to Ctrl+5, Ctrl+Tab"), Row("Text size", "Ctrl and +, - or 0; Ctrl and the wheel"), Row("Close", "Esc"))  # fmt: skip
    blocks = [_text(f"ABEL {version}, protocol {PROTOCOL}. A desktop companion with a local brain and cloud brains you choose."),
              Block("rows", "Services", rows=services), Block("rows", "Keys", rows=keys)]  # fmt: skip
    if files is not None:
        where = tuple(Row(label, _short(path, home)) for label, path in (("Permissions and places", files.policy), ("Brains", files.brains),
                      ("Cloud budgets", files.cloud), ("Voice", files.voice), ("Keys (sealed)", files.keys)))  # fmt: skip
        blocks.append(Block("rows", "Settings files", rows=where))
    blocks.append(Block("rows", "Guide", rows=tuple(Row(name.capitalize(), "", (Action("Read", f"/guide {name}"),)) for name in guide.topics())))
    return blocks


_BUILDERS = {"chats": _chats, "memory": _memory, "brains": _brains, "models": _models, "direct": _direct, "voice": _voice, "behaviour": _behaviour,
             "privacy": _privacy, "log": _log, "about": _about}  # fmt: skip
