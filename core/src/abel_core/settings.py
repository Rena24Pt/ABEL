"""ABEL's settings as described fields, changed one at a time.

The avatar's control panel draws what this module tells it and holds no knowledge of the files:
``snapshot`` lists every setting (a label, a kind, its value, its choices, a line of help), and
``plan`` works out what changing one of them would do. Three things are decided here and nowhere
else:

- **Is the new value valid?** The whole new file is written as text and read back by the same strict
  loader that reads it when ABEL starts. What that loader would refuse cannot be written.
- **Does the change widen** what she, or a brain, may do or see? A fixed table (``WIDENS``) says so
  for every field. A field the table does not name asks in both directions.
- **What is written.** ``plan`` writes nothing; ``write`` replaces the file in one step and keeps the
  previous version, and ``undo`` puts it back.

Asking the owner, logging and taking the change into use are the caller's part (ipc.py). Nothing here
is a tool: a model has no way to reach it.
"""

from __future__ import annotations

import copy
import dataclasses
import re
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from abel_core import keys, toml_out
from abel_core.brains import (
    COLOURS,
    AGENT_KINDS,
    ASK_CHOICES,
    CLOUD_MODES,
    CODEX_MODES,
    DEFAULT_CLOUD_MODES,
    TOOL_GROUPS,
    BrainError,
    Brains,
    prepare_brain,
)
from abel_core.cloud import _DEFAULT_BUDGET_PER_DAY, _DEFAULT_BUDGET_PER_REQUEST, DEFAULT_ALLOWED_DOMAINS, CloudConfig, workspace_folder
from abel_core.permissions import DONT_ASK_BY_DEFAULT, DONT_ASK_TOOLS, Policy, PolicyError, shells
from abel_core.tools import ToolError


class SettingsError(PolicyError):
    """A change that cannot be made. ``code``: unknown_setting, bad_value, not_allowed, unchanged, bad_file, changed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Field:
    id: str
    label: str
    kind: str  # switch | choice | number | text | list | folders | secret
    value: Any
    choices: tuple[str, ...] = ()
    help: str = ""
    asks: str = ""  # when a change shows a card; empty: never
    limits: tuple[float, float] | None = None  # for a number: lowest and highest
    restart: bool = False  # takes effect only after the voice service restarts


# Settings the voice service reads only when it starts.
RESTART = frozenset({"voice.wake_word", "voice.model"})


def _limits(spec: Any) -> tuple[float, float] | None:
    """A number's lowest and highest, for the page that shows it (a list's limits count its items)."""
    return (float(spec.limits[0]), float(spec.limits[1])) if spec.kind == "number" and spec.limits else None


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    fields: tuple[Field, ...]


@dataclass(frozen=True)
class Files:
    """Where the settings live."""

    policy: Path
    cloud: Path
    brains: Path
    voice: Path
    keys: Path

    @classmethod
    def default(cls, home: Path) -> Files:
        folder = keys.keys_path(Path(home)).parent  # XDG_CONFIG_HOME when set, as every loader reads it
        return cls(folder / "policy.toml", folder / "cloud.toml", folder / "brains.toml", folder / "voice.toml", folder / "keys.toml")


@dataclass(frozen=True)
class Planned:
    field: str
    widens: bool
    summary: str
    details: tuple[tuple[str, str], ...]
    old: Any
    new: Any
    files: tuple[tuple[Path, str], ...]  # each file's whole new text, already read back by its loader
    # each file as it was when this was planned (None: none): a card stays open a while, and a hand edit meanwhile is not overwritten
    before: tuple[str | None, ...] = dataclasses.field(default=(), compare=False)

    def __post_init__(self) -> None:
        if not self.before:
            object.__setattr__(self, "before", tuple(_text_of(path) for path, _ in self.files))


def _text_of(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


# --- which change widens ---------------------------------------------------------------------------

Rule = Callable[[Any, Any], bool]
_ASK_ORDER = {"always": 0, "session": 1, "never": 2}


def _items(value: Any) -> set:
    return set(value or ())


def NEVER(old: Any, new: Any) -> bool:  # noqa: N802  (the rules read as names in the table)
    return False


def BOTH(old: Any, new: Any) -> bool:  # noqa: N802
    return old != new


def ADDED(old: Any, new: Any) -> bool:  # noqa: N802
    return bool(_items(new) - _items(old))


def REMOVED(old: Any, new: Any) -> bool:  # noqa: N802
    return bool(_items(old) - _items(new))


def TURNED_ON(old: Any, new: Any) -> bool:  # noqa: N802
    return new is True and old is not True


def RAISED(old: Any, new: Any) -> bool:  # noqa: N802
    """A limit that grows, is taken away, or replaces a default nobody can compare it with."""
    if old == new:
        return False
    return old is None or new is None or new > old


def LESS_ASKING(old: Any, new: Any) -> bool:  # noqa: N802
    return _ASK_ORDER.get(new, 0) > _ASK_ORDER.get(old or "always", 0)


def SET(old: Any, new: Any) -> bool:  # noqa: N802
    """Set, or moved to another value. Clearing it does not ask."""
    return new is not None and new != old


def ONLINE_VOICE(old: Any, new: Any) -> bool:  # noqa: N802
    """The voice that is made on another machine: choosing it asks; going back does not."""
    return new == "elevenlabs" and new != old


_ASKS = {ONLINE_VOICE: "asks when you choose the online voice", NEVER: "", BOTH: "asks for any change", ADDED: "asks when you add one", REMOVED: "asks when you remove one",
         TURNED_ON: "asks when you switch it on", RAISED: "asks when you raise it or take the limit away",
         LESS_ASKING: "asks when she would ask you less often", SET: "asks when you set or move it"}  # fmt: skip

# Field id -> rule. "*" stands for one name (a brain's, a tool's, a voice setting's). Anything not
# found here is BOTH: a setting nobody thought about asks whichever way it changes.
WIDENS: dict[str, Rule] = {
    "assistant.address": NEVER,
    "assistant.show_steps": NEVER,  # what the owner sees on their own screen: nothing is loosened
    "assistant.shell": NEVER,  # which of the system's own shells the owner types in
    "assistant.editable": ADDED,
    "assistant.notes_file": SET,
    "assistant.models_folder": SET,
    "assistant.model_config": SET,
    "assistant.model_unit": SET,
    "assistant.tunnel": SET,
    "deny.paths": REMOVED,
    "deny.names": REMOVED,
    "local_only.paths": REMOVED,
    "dont_ask.*": TURNED_ON,
    "defaults.chat": NEVER,
    "defaults.cloud": SET,
    "defaults.rest": SET,
    "cloud.allowed_domains": ADDED,
    "cloud.budget_per_request": RAISED,
    "cloud.budget_per_day": RAISED,
    "cloud.workspace": SET,
    "brains.*.modes": ADDED,
    "brains.*.folders": ADDED,
    "brains.*.local_only": TURNED_ON,
    "brains.*.images": TURNED_ON,
    "brains.*.budget_per_request": RAISED,
    "brains.*.ask": LESS_ASKING,
    "brains.*.url": SET,
    "brains.*.colour": NEVER,
    "voice.sound": ONLINE_VOICE,
    "voice.wake_word": TURNED_ON,
    "voice.eleven_monthly_chars": RAISED,
    "voice.*": NEVER,
}
_NAME = r"[A-Za-z0-9_-]+"
_PATTERNS = [(re.compile("^" + re.escape(key).replace(r"\*", _NAME) + "$"), rule) for key, rule in WIDENS.items()]


def rule_for(field: str) -> Rule:
    for pattern, rule in _PATTERNS:
        if pattern.fullmatch(field):
            return rule
    return BOTH


# What a widening change allows, for the card. Matched like the table; the last line is the fallback.
_LETS = {
    "assistant.editable": "She may write notes in that folder (after asking each time).",
    "assistant.notes_file": "Quick notes are added to that file.",
    "assistant.model_config": "On the Hub page she may add a model pack to that file, or take one out (asking each time, a backup is kept).",
    "assistant.model_unit": "On the Hub page she may restart that service (asking each time).",
    "assistant.models_folder": "Model packs you download on the Hub page are put into that folder (each download still asks).",
    "assistant.tunnel": "She may turn that VPN tunnel on and off when you ask (asking each time), and say whether it is on.",
    "deny.paths": "She, and any brain you share a parent folder with, can read what was private until now.",
    "deny.names": "Files with such names are no longer hidden from her or from cloud brains.",
    "local_only.paths": "That folder may be sent to cloud brains like any other.",
    "dont_ask.*": "She does this without showing you a card first (not right after reading something).",
    "voice.wake_word": "The microphone is listened to all the time for her three spoken commands. The sound stays on this PC and is not kept.",
    "defaults.cloud": "Tasks sent with /cloud go to this brain when you name none.",
    "defaults.rest": "While she rests, your questions go to this brain, which is not on this machine.",
    "cloud.allowed_domains": "Commands of a cloud agent in workspace or full mode can reach that site.",
    "cloud.budget_per_request": "One cloud task may cost more.",
    "cloud.budget_per_day": "Cloud tasks may cost more in a day.",
    "cloud.workspace": "Cloud agents in workspace mode write and run code there. Choose a folder without Git metadata.",
    "brains.*.modes": "This brain may be used in that mode. Full mode works step by step in a folder without Git metadata.",
    "brains.*.folders": "This brain is given that folder with every task, or may read it with its tools.",
    "brains.*.local_only": "Your local-only folders (the notes vault) may be sent to this brain.",
    "brains.*.images": "Images you paste or attach are sent to this brain (asked first, as often as it asks for anything).",
    "brains.*.budget_per_request": "One task for this brain may cost more.",
    "brains.*.ask": "Your own requests to this brain go out without the card that shows what is sent.",
    "brains.*.url": "Everything this brain is sent goes to that address instead.",
    "voice.sound": "The text of answers she says aloud is sent to ElevenLabs, which makes the voice and keeps the text. It is billed by the character.",
    "voice.eleven_monthly_chars": "More text may be sent to ElevenLabs in a month, which costs more.",
}
_LETS_OTHERWISE = "This changes what she or a brain may do or see: check that it is what you want."


def _lets(field: str) -> str:
    for key, text in _LETS.items():
        if re.fullmatch(re.escape(key).replace(r"\*", _NAME), field):
            return text
    return _LETS_OTHERWISE


# --- the fields -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Spec:
    id: str
    section: str
    label: str
    kind: str
    file: str  # which of Files
    table: str  # dotted, in that file
    key: str
    help: str
    choices: tuple[str, ...] = ()
    default: Any = None  # what applies when the file says nothing (None: see ``empty``)
    optional: bool = True  # may it be "not set"?
    rule: Any = None  # this field's own rule, when the table's rule for its id does not fit it
    limits: tuple[float, float] | None = None  # for a number: lowest and highest
    pattern: re.Pattern | None = None  # for text: what it must look like

    @property
    def empty(self) -> Any:
        """The value that is not written to the file: what applies anyway."""
        if self.default is not None:
            return self.default
        return {"switch": False, "list": [], "folders": []}.get(self.kind)


_SECTION_TITLES = {"assistant": "Her and her places", "deny": "Private: never readable", "local_only": "Local only: never sent out",
                   "dont_ask": "Don't ask first"}  # fmt: skip
_DONT_ASK_LABELS = {"open_app": "Opening an app", "open_path": "Opening a file or folder", "open_note": "Opening a note in Obsidian",
                    "add_reminder": "Adding a reminder", "cancel_reminder": "Cancelling a reminder", "add_note": "Adding a line to your notes file",
                    "remember": "Remembering a fact about you", "forget": "Forgetting a fact"}  # fmt: skip

_POLICY_SPECS: tuple[_Spec, ...] = (
    _Spec("assistant.address", "assistant", "How she addresses you", "text", "policy", "assistant", "address", 'A word such as "sir" or your name. Not set: "sir".'),
    _Spec("assistant.show_steps", "assistant", "Show how she got there", "switch", "policy", "assistant", "show_steps",
          "Her thinking and each tool step, live while she works and folded under the answer. Kept only in the chat window.", default=True),
    _Spec("assistant.shell", "assistant", "Shell in her terminals", "choice", "policy", "assistant", "shell",
          "For terminals you open from now on. fish suggests commands as you type. Not set: the shell of your account.", choices=tuple(shells())),
    _Spec("assistant.notes_file", "assistant", "Notes file", "text", "policy", "assistant", "notes_file", "The one file quick notes are added to."),
    _Spec("assistant.model_config", "assistant", "Model server's config file", "text", "policy", "assistant", "model_config", "The file your model server reads its models from. Not set: the Hub page shows the entry for you to paste."),
    _Spec("assistant.model_unit", "assistant", "Model server's service", "text", "policy", "assistant", "model_unit", "Its user service, for example basalt.service. Not set: you restart the server yourself."),
    _Spec("assistant.models_folder", "assistant", "Models folder", "text", "policy", "assistant", "models_folder", "The folder your model server reads its packs from. Not set: the Hub page cannot download."),
    _Spec("assistant.editable", "assistant", "Folders she may write notes in", "folders", "policy", "assistant", "editable", "Only .md and .txt files, and only after a yes."),
    _Spec("assistant.system_map", "assistant", "Documents about this machine", "text", "policy", "assistant", "system_map", "A folder of notes about this PC that she may consult."),
    _Spec("assistant.tunnel", "assistant", "VPN tunnel she may switch", "text", "policy", "assistant", "tunnel", "The name of your WireGuard connection in NetworkManager. Not set: she cannot touch the network."),
    _Spec("deny.paths", "deny", "Extra private folders and files", "folders", "policy", "deny", "paths", "Added to the built-in private places, which cannot be changed."),
    _Spec("deny.names", "deny", "Extra private file names", "list", "policy", "deny", "names", 'Name patterns such as "*.secret", private wherever they are.'),
    _Spec("local_only.paths", "local_only", "Local-only folders", "folders", "policy", "local_only", "paths", "She may read these; they are never sent to a cloud brain unless you share them."),
    *(_Spec(f"dont_ask.{tool}", "dont_ask", _DONT_ASK_LABELS[tool], "switch", "policy", "dont_ask", tool, "On: done without a card, and logged.",
            default=True if tool in DONT_ASK_BY_DEFAULT else None) for tool in DONT_ASK_TOOLS),
)  # fmt: skip

_CLOUD_SPECS: tuple[_Spec, ...] = (
    _Spec("cloud.budget_per_request", "cloud", "Budget for one cloud task", "number", "cloud", "cloud", "budget_per_request", "In your currency. An estimate, not a bill.", default=_DEFAULT_BUDGET_PER_REQUEST),
    _Spec("cloud.budget_per_day", "cloud", "Budget for a day", "number", "cloud", "cloud", "budget_per_day", "In your currency, counted from the log.", default=_DEFAULT_BUDGET_PER_DAY),
    _Spec("cloud.currency", "cloud", "Currency", "text", "cloud", "cloud", "currency", "A three-letter code such as EUR. Other than USD needs the rate below.", default="USD"),
    _Spec("cloud.usd_per_unit", "cloud", "US dollars for one unit of your currency", "number", "cloud", "cloud", "usd_per_unit", "Cloud agents count in dollars; this converts."),
    _Spec("cloud.workspace", "cloud", "Workspace folder", "text", "cloud", "cloud", "workspace", "Where a cloud agent in workspace mode may write. Inside your home folder. Empty: workspace mode is off."),
    _Spec("cloud.allowed_domains", "cloud", "Sites a cloud agent's commands may reach", "list", "cloud", "cloud", "allowed_domains", "For workspace and full mode.", default=list(DEFAULT_ALLOWED_DOMAINS)),
    _Spec("cloud.sandbox_allow_read", "cloud", "Extra folders the sandbox may read", "folders", "cloud", "cloud", "sandbox_allow_read", "Toolchains such as ~/.cargo, for workspace mode."),
    _Spec("cloud.default_model", "cloud", "Model for Claude Code when a brain names none", "text", "cloud", "cloud", "default_model", "For example sonnet."),
    _Spec("cloud.timeout_s", "cloud", "Time limit for a cloud task, in seconds", "number", "cloud", "cloud", "timeout_s", "A task that takes longer is ended.", default=300.0),
)  # fmt: skip

_SECTION_TITLES.update({"cloud": "Cloud tasks: budgets and the workspace", "defaults": "Which brain does what"})
_ABOUT = {
    "policy": "What she may and may not touch, her places, and what she does without asking.\nExplained in /guide privacy.",
    "cloud": "Budgets, the workspace folder and limits for cloud tasks.\nExplained in /guide cloud.",
    "brains": "The models she can think with, and how far each is trusted.\nExplained in /guide brains.",
    "voice": "How she sounds and when she listens.\nExplained in /guide voice.",
}


# The voice service's own settings (voice/src/abel_voice/engines.py). The core does not import that
# package, so the keys and limits are repeated here; a test keeps the two in step.
_VOICE_NAME = re.compile(r"^[A-Za-z]{2}_[A-Za-z]{2}-[A-Za-z0-9_]+-(x_low|low|medium|high)$")
_ELEVEN_ID = re.compile(r"^[A-Za-z0-9]{8,64}$")
_ELEVEN_MODEL = re.compile(r"^[a-z0-9_]{3,40}$")
_SOURCE_NAME = re.compile(r"^[A-Za-z0-9_.:+-]{1,200}$")


def _voice(key: str, label: str, kind: str, help_: str, **more: Any) -> _Spec:
    return _Spec(f"voice.{key}", "voice", label, kind, "voice", "", key, help_, **{"optional": False, **more})


_HEARD_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .'+-]{0,29}")  # the voice service checks the same (engines._WORD_RE)
_VOICE_SPECS: tuple[_Spec, ...] = (
    _voice("sound", "How she talks", "choice", "Blips in step with the text, or a spoken voice.", choices=("blips", "voice", "elevenlabs"), default="blips"),
    _voice("eleven_voice", "Online voice: which one", "text", "The voice's id at ElevenLabs (from its voice library). Needed for the online voice.", optional=True, pattern=_ELEVEN_ID),
    _voice("eleven_model", "Online voice: model", "text", "ElevenLabs' model id. The fast ones cost less.", default="eleven_flash_v2_5", pattern=_ELEVEN_MODEL),
    _voice("eleven_monthly_chars", "Online voice: characters a month", "number", "After this many she uses the local voice until next month.", default=20000, limits=(0, 2_000_000)),
    _voice("blip_pitch", "How high the blips are", "number", "In hertz: 150 (low) to 800 (high).", default=300.0, limits=(150, 800)),
    _voice("voice", "Her spoken voice", "text", "An installed Piper voice, such as en_GB-alan-medium.", default="en_GB-alan-medium", pattern=_VOICE_NAME),
    _voice("volume", "How loud she is", "number", "0.05 to 1.0 (1.0 is as loud as the system volume allows).", default=0.4, limits=(0.05, 1.0)),
    _voice("pace", "How slowly she speaks", "number", "0.7 (fast) to 1.5 (slow). For the spoken voice.", default=1.0, limits=(0.7, 1.5)),
    _voice("expression", "How much her tone varies", "number", "0.2 (flat) to 1.2 (lively). For the spoken voice.", default=0.667, limits=(0.2, 1.2)),
    _voice("speak", "Which answers she says aloud", "choice", "Those you asked by voice, all of them, or none.", choices=("spoken", "all", "none"), default="spoken"),
    _voice("wake_word", "Listen for her spoken commands", "switch", "On: the microphone is listened to all the time, on this PC only, for \"Abel, appear\", \"Abel, disappear\" and \"Abel, listen\". Needs the keyword model (abel-voice install keywords). Off: she listens only when you press the key. Takes effect when the voice service restarts."),
    _voice("live_words", "Show my words as I speak", "switch", "While you talk to her, the words made out so far form in the pill. A small model on this PC does it (abel-voice install live); it gets words wrong, and what she is asked is what the hearing model hears when you stop.", default=True),
    _voice("sensitivity", "Microphone sensitivity", "number", "Sound quieter than the mark is ignored, so headphones heard by the microphone are not taken for you. At 0 she learns how loud the room is herself.", default=0.0, limits=(0, 0.95)),
    _voice("microphone", "Microphone", "text", "A PipeWire source name. Not set: the default microphone.", optional=True, pattern=_SOURCE_NAME),
    _voice("words", "Words she should know when listening", "list", "Names and terms you say often that she mishears, such as Hyprland: the recogniser is told them beforehand. At most 40, short.", pattern=_HEARD_WORD, limits=(0, 40)),
    _voice("model", "Hearing model", "choice", "Bigger hears better and is slower. Takes effect when the voice service restarts.", choices=("tiny.en", "base.en", "small.en"), default="base.en"),
)  # fmt: skip
_SECTION_TITLES["voice"] = "Her voice"


def _voice_specs(home: Path) -> tuple[_Spec, ...]:
    """The voice settings; the voice is a choice among the installed ones when they can be listed."""
    try:
        installed = tuple(sorted(p.stem for p in (home / ".local/share/abel/voice/piper").glob("*.onnx") if _VOICE_NAME.fullmatch(p.stem)))
    except OSError:
        installed = ()
    if not installed:
        return _VOICE_SPECS
    return tuple(dataclasses.replace(spec, kind="choice", choices=installed) if spec.key == "voice" else spec for spec in _VOICE_SPECS)


def _brains(files: Files) -> Brains | None:
    """The brains as the file has them; None when there is no brains file yet."""
    if not files.brains.exists():
        return None
    try:
        return Brains.load(config_path=files.brains, env={})
    except BrainError as exc:
        raise SettingsError("bad_file", f"The brains file cannot be read as it is: {_plain(exc, files.brains)}") from None


def _plain(exc: Exception, *paths: Path) -> str:
    """An error's text without the name of a file the owner never saw."""
    text = str(exc)
    for path in paths:
        text = text.replace(f"Invalid brains file {path}: ", "").replace(f"Invalid cloud config {path}: ", "").replace(str(path), "the settings file")
    return text


def _brain_specs(brains: Brains) -> list[_Spec]:
    names = list(brains.all)
    chat = tuple(n for n in names if brains.all[n].kind == "tools" and brains.all[n].location == "local")
    agents = tuple(n for n in names if brains.all[n].kind in AGENT_KINDS)
    away = tuple(n for n in names if brains.all[n].location != "local")
    specs = [
        _Spec("defaults.chat", "defaults", "The brain she starts on", "choice", "brains", "defaults", "chat", "A brain on this machine.", chat, default=brains.chat, optional=False),
        _Spec("defaults.cloud", "defaults", "The brain for /cloud", "choice", "brains", "defaults", "cloud", "Used when a cloud task names no brain.", agents, default=brains.cloud, optional=False),
        _Spec("defaults.rest", "defaults", "The stand-in while she rests", "choice", "brains", "defaults", "rest", "Answers while a game has the GPU. None: she says she is resting.", away),
    ]  # fmt: skip
    for name, brain in brains.all.items():
        def field(key: str, label: str, kind: str, help_: str, **more: Any) -> _Spec:
            return _Spec(f"brains.{name}.{key}", f"brains.{name}", label, kind, "brains", f"brains.{name}", key, help_, **more)  # noqa: B023

        fields = [field("model", "Model", "text", "The model's name. Not set: the server's or the agent's own default."),
                  field("colour", "Her colour with this brain", "choice", "Not set: green on this machine, blue elsewhere. Red is yours to give.", choices=COLOURS)]  # fmt: skip
        if brain.kind == "tools":
            fields += [
                field("url", "Address", "text", "The server's address (an OpenAI-compatible API)."),
                field("tools", "Tool groups", "list", "Which of her tools this brain is offered.", choices=TOOL_GROUPS, default=list(TOOL_GROUPS)),
                field("key", "Name of its API key", "text", "The key itself is stored with /brain key NAME."),
                field("usd_per_mtok_in", "Price of a million input tokens, in US dollars", "number", "Set both prices, or neither: without them nothing is counted."),
                field("usd_per_mtok_out", "Price of a million output tokens, in US dollars", "number", "Set both prices, or neither."),
                field("budget_per_request", "Budget for one request", "number", "In your currency. Not set: the general one."),
                field("images", "Can look at images", "switch", "On when its model takes images: what you paste or attach is then sent to it."),
            ]  # fmt: skip
        else:
            modes = CODEX_MODES if brain.kind == "codex" else CLOUD_MODES
            fields.append(field("modes", "Modes it may work in", "list", "read_only, workspace, and for some agents full.", choices=modes, default=list(DEFAULT_CLOUD_MODES)))
            if brain.kind != "codex":
                fields.append(field("budget_per_request", "Budget for one task", "number", "In your currency. Not set: the general one."))
        if brain.location != "local":
            fields += [
                field("ask", "How often she asks before sending", "choice", "always, once after each start (session), or never.", choices=ASK_CHOICES, default="always", optional=False),
                field("local_only", "May be sent your local-only folders", "switch", "Off unless you trust this brain with your notes."),
            ]  # fmt: skip
        # For a cloud agent the list is what it is handed: more is more. For a chat brain it is a fence
        # around its tools: with the list gone they read the whole allowed home folder. So there any
        # change asks.
        fence = BOTH if brain.kind == "tools" else None
        fields += [
            field("folders", "Folders it is given", "folders", "A cloud agent gets these with every task; a chat brain's tools see only these.", rule=fence),
            field("timeout_s", "Time limit, in seconds", "number", "Not set: the general one."),
        ]
        if brain.key:
            fields.append(field("key_stored", f"API key {brain.key!r}", "secret", "Stored with /brain key. Never shown."))
        specs += fields
        _SECTION_TITLES[f"brains.{name}"] = f"Brain: {name}"
    return specs


def _specs(files: Files, home: Path) -> tuple[_Spec, ...]:
    brains = _brains(files)
    return (*_POLICY_SPECS, *_CLOUD_SPECS, *(_brain_specs(brains) if brains is not None else ()), *_voice_specs(home))


# --- reading and writing the files -------------------------------------------------------------------


def _read(path: Path) -> dict:
    """The file as it is on disk now ({} when there is none)."""
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise SettingsError("bad_file", f"The settings file {path.name} cannot be read as it is ({type(exc).__name__}): fix or remove it first.") from None


def _table(raw: dict, dotted: str, create: bool = False) -> dict | None:
    table: Any = raw
    for part in dotted.split(".") if dotted else ():
        if not isinstance(table, dict):
            return None
        if part not in table:
            if not create:
                return None
            table[part] = {}
        table = table[part]
    return table if isinstance(table, dict) else None


def _get(raw: dict, spec: _Spec) -> Any:
    table = _table(raw, spec.table)
    value = table.get(spec.key, spec.empty) if table is not None else spec.empty
    return copy.deepcopy(value)


def _with(raw: dict, spec: _Spec, value: Any) -> dict:
    changed = copy.deepcopy(raw)
    table = _table(changed, spec.table, create=True)
    if table is None:
        raise SettingsError("bad_file", f"The settings file has something else where [{spec.table}] should be.")
    if value == spec.empty:
        table.pop(spec.key, None)  # "not set" leaves no key behind
    else:
        table[spec.key] = value
    return changed


def _tables(raw: dict) -> dict[str, dict]:
    """The file's tables by dotted name, as the writer wants them (brains are one table each)."""
    loose = {name: value for name, value in raw.items() if not isinstance(value, dict)}
    out: dict[str, dict] = {"": loose} if loose else {}  # keys outside any table (the voice file) go first
    for name, table in raw.items():
        if not isinstance(table, dict):
            continue
        if name == "brains" and isinstance(table, dict) and all(isinstance(v, dict) for v in table.values()):
            out.update({f"brains.{brain}": settings for brain, settings in table.items()})
        else:
            out[name] = table
    return out


def _text(raw: dict, file: str) -> str:
    try:
        text = toml_out.dumps(_tables(raw), _ABOUT.get(file, "ABEL's settings."))
        text.encode("utf-8")  # a lone surrogate, for one, is text that no file can hold
        return text
    except (ValueError, AttributeError, TypeError):
        raise SettingsError("bad_value", "That value cannot be written into a settings file.") from None


def _load_policy(text: str, home: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="abel-settings-") as folder:
        candidate = Path(folder) / "policy.toml"
        candidate.write_text(text, encoding="utf-8")
        try:
            Policy.load(home=home, config_path=candidate)
        except PolicyError as exc:
            raise SettingsError("bad_value", str(exc).replace(f"Invalid policy file {candidate}: ", "").replace(str(candidate), "the policy file")) from None


def _load_cloud(text: str, home: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="abel-settings-") as folder:
        candidate = Path(folder) / "cloud.toml"
        candidate.write_text(text, encoding="utf-8")
        try:
            CloudConfig.load(home, config_path=candidate)
        except PolicyError as exc:
            raise SettingsError("bad_value", _plain(exc, candidate)) from None


def _load_brains(text: str, home: Path) -> Brains:
    with tempfile.TemporaryDirectory(prefix="abel-settings-") as folder:
        candidate = Path(folder) / "brains.toml"
        candidate.write_text(text, encoding="utf-8")
        try:
            return Brains.load(config_path=candidate, env={})
        except PolicyError as exc:
            raise SettingsError("bad_value", _plain(exc, candidate)) from None


def _load_voice(text: str, home: Path) -> None:
    """The same checks the voice service makes when it reads its file."""
    data = tomllib.loads(text)
    known = {spec.key: spec for spec in _VOICE_SPECS}
    if set(data) - set(known):
        raise SettingsError("bad_value", f"The voice file has setting(s) the voice service does not know: {sorted(set(data) - set(known))}.")
    for key, value in data.items():
        _check_kind(known[key], value)


_LOADERS: dict[str, Callable[[str, Path], Any]] = {"policy": _load_policy, "cloud": _load_cloud, "brains": _load_brains, "voice": _load_voice}


def _refuse_what_would_break_him(spec: _Spec, value: Any, files: Files, home: Path) -> None:
    """Changes the loaders accept but that would leave her unable to work: refused before any card."""
    if spec.id == "defaults.chat":
        brains = _brains(files)
        chosen = brains.all.get(value) if brains is not None and isinstance(value, str) else None
        if chosen is not None and chosen.location != "local":
            raise SettingsError("not_allowed", f"She starts on a brain on this machine, and {value} is on another one.")
    if spec.id == "cloud.workspace" and isinstance(value, str):
        folder = home if value == "~" else home / value[2:] if value.startswith("~/") else Path(value)
        try:
            policy = Policy.load(home=home, config_path=files.policy)
            workspace_folder(policy, CloudConfig(workspace=folder))
        except (ToolError, PolicyError) as exc:
            raise SettingsError("not_allowed", str(exc)) from None


def _check_kind(spec: _Spec, value: Any) -> None:
    def bad(what: str) -> SettingsError:
        return SettingsError("bad_value", f"{spec.label}: {what}.")

    if value is None and not spec.optional:
        raise bad("this cannot be left empty")
    if spec.kind == "switch":
        if value is not True and value is not False:
            raise bad("this is a switch, on or off")
    elif spec.kind in ("list", "folders"):
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value) or len(value) > 200:
            raise bad("this is a list of text")
        if spec.limits is not None and not spec.limits[0] <= len(value) <= spec.limits[1]:
            raise bad(f"at most {spec.limits[1]:g} entries")
        if spec.pattern is not None and not all(spec.pattern.fullmatch(item) for item in value):
            raise bad("an entry does not look right: short, and only letters, digits, spaces and . ' + -")
    elif spec.kind == "number":
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise bad("this is a number")
        if value is not None and spec.limits is not None and not spec.limits[0] <= value <= spec.limits[1]:
            raise bad(f"it must be from {spec.limits[0]:g} to {spec.limits[1]:g}")
    elif spec.kind == "choice":
        if (value is None and not spec.optional) or (value is not None and value not in spec.choices):
            raise bad(f"choose one of: {', '.join(spec.choices) or 'nothing fits yet'}")
    elif spec.kind == "text":
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 4096):
            raise bad("this is a line of text")
        if value is not None and spec.pattern is not None and not spec.pattern.fullmatch(value):
            raise bad("that is not a name of the right form")
    else:
        raise SettingsError("not_allowed", f"{spec.label} cannot be changed this way.")


def _shown(value: Any) -> str:
    if value is None or value == []:
        return "nothing" if value == [] else "not set"
    if value is True or value is False:
        return "on" if value else "off"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


# --- the three things callers use ---------------------------------------------------------------------


def snapshot(files: Files, home: Path) -> tuple[Section, ...]:
    """Every setting as it is now."""
    raw: dict[str, dict] = {}
    sections: dict[str, list[Field]] = {}
    for spec in _specs(files, home):
        if spec.file not in raw:
            raw[spec.file] = _read(getattr(files, spec.file))
        if spec.kind == "secret":  # only whether it is there, never what it is
            name = _get(raw[spec.file], dataclasses.replace(spec, key="key"))
            stored = isinstance(name, str) and keys.has_key(name, files.keys)
            value: Any = ("stored, sealed" if keys.is_sealed(name, files.keys) else "stored, not sealed") if stored else "none"
            field = Field(spec.id, spec.label, spec.kind, value, (), spec.help, "", _limits(spec), spec.id in RESTART)
        else:
            field = Field(spec.id, spec.label, spec.kind, _get(raw[spec.file], spec), spec.choices, spec.help, _ASKS[spec.rule or rule_for(spec.id)],
                          _limits(spec), spec.id in RESTART)
        sections.setdefault(spec.section, []).append(field)
    return tuple(Section(name, _SECTION_TITLES.get(name, name), tuple(fields)) for name, fields in sections.items())


def plan(files: Files, home: Path, field: str, value: Any) -> Planned:
    """What changing this one setting would do. Writes nothing. Raises ``SettingsError``."""
    spec = next((s for s in _specs(files, home) if s.id == field), None) if isinstance(field, str) else None
    if spec is None:
        raise SettingsError("unknown_setting", "There is no such setting.")
    _refuse_what_would_break_him(spec, value, files, home)
    _check_kind(spec, value)
    path = getattr(files, spec.file)
    raw = _read(path)  # the file as it is now: a hand edit made since the last look is kept
    old = _get(raw, spec)
    if value == old:
        raise SettingsError("unchanged", f"{spec.label} is already set to that.")
    text = _text(_with(raw, spec, value), spec.file)
    _LOADERS[spec.file](text, home)
    widens = (spec.rule or rule_for(spec.id))(old, value) is True
    details = [("Setting", spec.label), ("Now", _shown(old)), ("After", _shown(value))]
    if widens:
        details.append(("This lets", _lets(spec.id)))
    return Planned(spec.id, widens, f"Change this setting: {spec.label}?", tuple(details), old, value, ((path, text),))


def write(planned: Planned) -> None:
    for (path, _), was in zip(planned.files, planned.before, strict=False):
        if _text_of(path) != was:
            raise SettingsError("changed", f"{path.name} was changed by hand while you were asked, so nothing was written. Look at the setting again.")
    for path, text in planned.files:
        if not path.exists():
            # A new file: a backup lying there from long ago is not "the version before this change",
            # and must not be what ``undo`` puts back.
            path.with_name(path.name + ".bak").unlink(missing_ok=True)
        toml_out.write(path, text)


def undo(planned: Planned) -> None:
    for path, _ in planned.files:
        if path.with_name(path.name + ".bak").exists():
            toml_out.restore(path)
        else:  # there was no file before this change
            path.unlink(missing_ok=True)


# --- adding and removing a brain ---------------------------------------------------------------------


def plan_add_brain(files: Files, home: Path, name: str, values: dict[str, Any]) -> Planned:
    """What adding this brain would do. It widens when the brain is not on this machine."""
    try:
        text, block, after = prepare_brain(Brains.load(config_path=files.brains, env={}), name, dict(values))
    except (BrainError, KeyError, TypeError, AttributeError) as exc:
        raise SettingsError("bad_value", _plain(exc, files.brains) or "That brain cannot be written.") from None
    brain = after.all[name]
    widens = brain.location != "local"
    details = [("Brain", name), ("Will be written", block.strip())]
    if widens:
        details.append(("This lets", "What you send to this brain will leave your machine (it asks first, unless you change that later)."))
    return Planned(f"brains.{name}", widens, f"Add the brain {name}?", tuple(details), None, block, ((files.brains, text),))


def _roles(brains: Brains, name: str) -> list[str]:
    roles = []
    if brains.chat == name:
        roles.append("she starts on it")
    if brains.cloud == name:
        roles.append("it is the brain for /cloud")
    if brains.rest == name:
        roles.append("it is the stand-in while she rests")
    return roles


def removable(files: Files, home: Path) -> list[str]:
    """The brains that may be removed: the ones she does not depend on."""
    brains = _brains(files)
    return [name for name in brains.all if not _roles(brains, name)] if brains is not None else []


def plan_remove_brain(files: Files, home: Path, name: str) -> Planned:
    brains = _brains(files)
    if brains is None or not isinstance(name, str) or name not in brains.all:
        raise SettingsError("unknown_setting", "There is no brain of that name.")
    roles = _roles(brains, name)
    if roles:
        raise SettingsError("not_allowed", f"{name} cannot be removed: {' and '.join(roles)}. Choose another brain for that first.")
    raw = _read(files.brains)
    changed = copy.deepcopy(raw)
    changed.get("brains", {}).pop(name, None)
    text = _text(changed, "brains")
    _load_brains(text, home)
    brain = brains.all[name]
    details = (("Brain", name), ("Kind", brain.kind), ("Note", "Its stored API key, if it has one, is kept."))
    return Planned(f"brains.{name}", False, f"Remove the brain {name}?", details, brain.kind, None, ((files.brains, text),))
