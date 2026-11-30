"""Mr. Kiri's settings as described fields, changed one at a time.

The avatar's control panel draws what this module tells it and holds no knowledge of the files:
``snapshot`` lists every setting (a label, a kind, its value, its choices, a line of help), and
``plan`` works out what changing one of them would do. Three things are decided here and nowhere
else:

- **Is the new value valid?** The whole new file is written as text and read back by the same strict
  loader that reads it when Mr. Kiri starts. What that loader would refuse cannot be written.
- **Does the change widen** what he, or a brain, may do or see? A fixed table (``WIDENS``) says so
  for every field. A field the table does not name asks in both directions.
- **What is written.** ``plan`` writes nothing; ``write`` replaces the file in one step and keeps the
  previous version, and ``undo`` puts it back.

Asking the owner, logging and taking the change into use are the caller's part (ipc.py). Nothing here
is a tool: a model has no way to reach it.
"""

from __future__ import annotations

import copy
import re
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kiri_core import toml_out
from kiri_core.permissions import DONT_ASK_TOOLS, Policy, PolicyError


class SettingsError(PolicyError):
    """A change that cannot be made. ``code``: unknown_setting, bad_value, not_allowed, unchanged, bad_file."""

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
        folder = Path(home) / ".config" / "kiri"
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


_ASKS = {NEVER: "", BOTH: "asks for any change", ADDED: "asks when you add one", REMOVED: "asks when you remove one",
         TURNED_ON: "asks when you switch it on", RAISED: "asks when you raise it or take the limit away",
         LESS_ASKING: "asks when he would ask you less often", SET: "asks when you set or move it"}  # fmt: skip

# Field id -> rule. "*" stands for one name (a brain's, a tool's, a voice setting's). Anything not
# found here is BOTH: a setting nobody thought about asks whichever way it changes.
WIDENS: dict[str, Rule] = {
    "assistant.address": NEVER,
    "assistant.editable": ADDED,
    "assistant.notes_file": SET,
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
    "brains.*.budget_per_request": RAISED,
    "brains.*.ask": LESS_ASKING,
    "brains.*.url": SET,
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
    "assistant.editable": "He may write notes in that folder (after asking each time).",
    "assistant.notes_file": "Quick notes are added to that file.",
    "deny.paths": "He, and any brain you share a parent folder with, can read what was private until now.",
    "deny.names": "Files with such names are no longer hidden from him or from cloud brains.",
    "local_only.paths": "That folder may be sent to cloud brains like any other.",
    "dont_ask.*": "He does this without showing you a card first (not right after reading something).",
}
_LETS_OTHERWISE = "This changes what he or a brain may do or see: check that it is what you want."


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

    @property
    def empty(self) -> Any:
        return {"switch": False, "list": [], "folders": []}.get(self.kind)


_SECTION_TITLES = {"assistant": "Him and his places", "deny": "Private: never readable", "local_only": "Local only: never sent out",
                   "dont_ask": "Don't ask first"}  # fmt: skip
_DONT_ASK_LABELS = {"open_app": "Opening an app", "open_path": "Opening a file or folder", "open_url": "Opening a link",
                    "add_reminder": "Adding a reminder", "cancel_reminder": "Cancelling a reminder", "add_note": "Adding a line to your notes file",
                    "remember": "Remembering a fact about you", "forget": "Forgetting a fact"}  # fmt: skip

_POLICY_SPECS: tuple[_Spec, ...] = (
    _Spec("assistant.address", "assistant", "How he addresses you", "text", "policy", "assistant", "address", 'A word such as "sir" or your name. Not set: "sir".'),
    _Spec("assistant.notes_file", "assistant", "Notes file", "text", "policy", "assistant", "notes_file", "The one file quick notes are added to."),
    _Spec("assistant.editable", "assistant", "Folders he may write notes in", "folders", "policy", "assistant", "editable", "Only .md and .txt files, and only after a yes."),
    _Spec("assistant.system_map", "assistant", "Documents about this machine", "text", "policy", "assistant", "system_map", "A folder of notes about this PC that he may consult."),
    _Spec("deny.paths", "deny", "Extra private folders and files", "folders", "policy", "deny", "paths", "Added to the built-in private places, which cannot be changed."),
    _Spec("deny.names", "deny", "Extra private file names", "list", "policy", "deny", "names", 'Name patterns such as "*.secret", private wherever they are.'),
    _Spec("local_only.paths", "local_only", "Local-only folders", "folders", "policy", "local_only", "paths", "He may read these; they are never sent to a cloud brain unless you share them."),
    *(_Spec(f"dont_ask.{tool}", "dont_ask", _DONT_ASK_LABELS[tool], "switch", "policy", "dont_ask", tool, "On: done without a card, and logged.") for tool in DONT_ASK_TOOLS),
)  # fmt: skip

_ABOUT = {"policy": "What he may and may not touch, his places, and what he does without asking.\nExplained in /guide privacy."}


def _specs(files: Files, home: Path) -> tuple[_Spec, ...]:
    return _POLICY_SPECS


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
    for part in dotted.split("."):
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
    out: dict[str, dict] = {}
    for name, table in raw.items():
        if name == "brains" and isinstance(table, dict) and all(isinstance(v, dict) for v in table.values()):
            out.update({f"brains.{brain}": settings for brain, settings in table.items()})
        else:
            out[name] = table
    return out


def _text(raw: dict, file: str) -> str:
    try:
        return toml_out.dumps(_tables(raw), _ABOUT.get(file, "Mr. Kiri's settings."))
    except (ValueError, AttributeError, TypeError):
        raise SettingsError("bad_value", "That value cannot be written into a settings file.") from None


def _load_policy(text: str, home: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="kiri-settings-") as folder:
        candidate = Path(folder) / "policy.toml"
        candidate.write_text(text, encoding="utf-8")
        try:
            Policy.load(home=home, config_path=candidate)
        except PolicyError as exc:
            raise SettingsError("bad_value", str(exc).replace(f"Invalid policy file {candidate}: ", "").replace(str(candidate), "the policy file")) from None


_LOADERS: dict[str, Callable[[str, Path], None]] = {"policy": _load_policy}


def _check_kind(spec: _Spec, value: Any) -> None:
    def bad(what: str) -> SettingsError:
        return SettingsError("bad_value", f"{spec.label}: {what}.")

    if spec.kind == "switch":
        if value is not True and value is not False:
            raise bad("this is a switch, on or off")
    elif spec.kind in ("list", "folders"):
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value) or len(value) > 200:
            raise bad("this is a list of text")
    elif spec.kind == "number":
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise bad("this is a number")
    elif spec.kind == "choice":
        if value is not None and value not in spec.choices:
            raise bad(f"choose one of: {', '.join(spec.choices)}")
    elif spec.kind == "text":
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 4096):
            raise bad("this is a line of text")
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
        field = Field(spec.id, spec.label, spec.kind, _get(raw[spec.file], spec), spec.choices, spec.help, _ASKS[rule_for(spec.id)])
        sections.setdefault(spec.section, []).append(field)
    return tuple(Section(name, _SECTION_TITLES.get(name, name), tuple(fields)) for name, fields in sections.items())


def plan(files: Files, home: Path, field: str, value: Any) -> Planned:
    """What changing this one setting would do. Writes nothing. Raises ``SettingsError``."""
    spec = next((s for s in _specs(files, home) if s.id == field), None) if isinstance(field, str) else None
    if spec is None:
        raise SettingsError("unknown_setting", "There is no such setting.")
    _check_kind(spec, value)
    path = getattr(files, spec.file)
    raw = _read(path)  # the file as it is now: a hand edit made since the last look is kept
    old = _get(raw, spec)
    if value == old:
        raise SettingsError("unchanged", f"{spec.label} is already set to that.")
    text = _text(_with(raw, spec, value), spec.file)
    _LOADERS[spec.file](text, home)
    widens = rule_for(spec.id)(old, value) is True
    details = [("Setting", spec.label), ("Now", _shown(old)), ("After", _shown(value))]
    if widens:
        details.append(("This lets", _lets(spec.id)))
    return Planned(spec.id, widens, f"Change this setting: {spec.label}?", tuple(details), old, value, ((path, text),))


def write(planned: Planned) -> None:
    for path, text in planned.files:
        toml_out.write(path, text)


def undo(planned: Planned) -> None:
    for path, _ in planned.files:
        if path.with_name(path.name + ".bak").exists():
            toml_out.restore(path)
        else:  # there was no file before this change
            path.unlink(missing_ok=True)
