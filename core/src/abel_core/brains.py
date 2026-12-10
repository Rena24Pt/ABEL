"""Brain profiles: every model ABEL can think with has a name, its own settings and its own tools.

``$XDG_CONFIG_HOME/abel/brains.toml``::

    [defaults]
    chat = "local"                      # the brain you talk to

    [brains.local]
    kind = "tools"                      # an OpenAI-compatible server; it uses ABEL's typed tools
    url = "http://127.0.0.1:8080/v1"
    tools = ["files", "git", "system"]  # tool groups this brain is offered (default: all)

    [brains.claude]
    kind = "claude-code"                # the cloud agent
    model = "sonnet"

Without the file there is one brain, ``local``, taken from the ``ABEL_LLM_*`` environment
variables, with every tool group: what ABEL did before profiles existed.

**Trust is set per brain** (for brains that are not on this machine):

    [brains.haiku]
    kind = "claude-code"
    model = "haiku"
    ask = "never"                       # "always" (default), "session" or "never": how often the
                                        # "this leaves your machine" question is asked for it
    folders = ["~/Projects/demo"]       # what it may read: for a cloud agent, shared with every
                                        # task; for a "tools" brain, the only folders its tools see
    local_only = true                   # it may be given your local-only folders (default: false)

    [defaults]
    rest = "haiku"                      # the brain that answers while ABEL rests (a game runs)

``ask`` covers only *sending the question out*. Whatever a brain is trusted with, the denylist
holds, changes still show their own confirmation, every request is logged, and budgets apply.

Two rules are enforced when the file is read:

- strict parsing: an unknown key, kind, tool group or mode is an error, never ignored;
- **a brain is "local" only if its address is this machine.** An address on another host must
  be declared ``location = "remote"``: what such a brain is sent leaves the machine, so it is
  treated by the cloud rules, and it cannot be chosen until those rules exist for it.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from abel_core.permissions import PolicyError

TOOL_GROUPS = ("files", "git", "open", "system", "notes", "reminders", "memory", "cloud")
KINDS = ("tools", "claude-code", "codex")
AGENT_KINDS = ("claude-code", "codex")  # cloud agents: tasks are sent to them (/cloud); they are not chatted with
CLOUD_MODES = ("read_only", "workspace", "full")
# What a cloud agent may be used for when its profile does not say: full mode (it works in a real
# folder of the user's) is never a default, it has to be written into the profile.
DEFAULT_CLOUD_MODES = ("read_only", "workspace")
CODEX_MODES = ("read_only", "workspace")  # Codex cannot hand its permission prompts to ABEL: no full mode
DEFAULT_URL = "http://localhost:1234/v1"
_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]/-]{0,95}$")
_URL_RE = re.compile(r"^[!-~]{1,2000}$")  # printable ASCII, no spaces
_RESERVED_NAMES = {"add", "key"}  # words the /brain command uses itself
ASK_CHOICES = ("always", "session", "never")
MAX_BRAIN_FOLDERS = 8
_TRUST_KEYS = {"ask", "folders", "local_only", "colour"}
COLOURS = ("green", "blue", "red")  # what her orb looks like while this brain answers
_KEYS = {
    "tools": {"kind", "url", "model", "timeout_s", "tools", "location", "key", "budget_per_request",
              "usd_per_mtok_in", "usd_per_mtok_out", "images"} | _TRUST_KEYS,
    "claude-code": {"kind", "model", "modes", "budget_per_request", "timeout_s"} | _TRUST_KEYS,
    "codex": {"kind", "model", "modes", "timeout_s"} | _TRUST_KEYS,  # no budget: it reports tokens, not money
}


class BrainError(PolicyError):
    """A bad brains file, or a brain that cannot be used. ``code`` is for the audit log."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Brain:
    name: str
    kind: str  # "tools", "claude-code" or "codex"
    location: str = "local"  # "local": this machine. "remote": what it is sent leaves the machine
    url: str | None = None
    model: str | None = None
    timeout_s: float | None = None
    tools: tuple[str, ...] = TOOL_GROUPS  # tool groups a "tools" brain is offered
    modes: tuple[str, ...] = DEFAULT_CLOUD_MODES  # what a "claude-code" brain may be used for
    budget_per_request: float | None = None  # in the user's currency; None: the cloud default
    key: str | None = None  # the name of this brain's API key (kept sealed, see keys.py; never the key itself)
    # What a "tools" brain costs, in US dollars per million tokens (how providers list prices).
    # None: not priced, so nothing is counted. Both are set, or neither.
    usd_per_mtok_in: float | None = None
    usd_per_mtok_out: float | None = None
    # Trust, for a brain that is not on this machine. How often the user is asked before something
    # is sent to it: "always" (every cloud task; every switch to a remote chat brain), "session"
    # (the first time after ABEL starts) or "never".
    ask: str = "always"
    # What it may read. A cloud agent is given these folders with every read-only task; a "tools"
    # brain's tools see only these (empty: the usual allowed folders). Written as typed ("~/x").
    folders: tuple[str, ...] = ()
    # May it be given local-only folders (the notes vault)? Off unless the user says so here.
    local_only: bool = False
    images: bool = False  # this brain's model can look at images (pasted or attached ones are sent to it)
    colour: str | None = None  # her orb's colour while this brain answers; None: by where the brain is

    @property
    def tint(self) -> str:
        """The orb's colour for this brain: the owner's choice, else green on this machine and blue elsewhere."""
        return self.colour or ("green" if self.location == "local" else "blue")


def is_this_machine(url: str) -> bool:
    """Is the server at ``url`` on this machine? Only ``localhost`` and loopback addresses are."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback  # 127.x.x.x or ::1; a name like 127.example.org is not
    except ValueError:
        return False


@dataclass(frozen=True)
class Brains:
    all: dict[str, Brain]
    chat: str  # the default brain to talk to (a "tools" brain)
    cloud: str | None = None  # the default cloud agent, if any
    rest: str | None = None  # the brain that answers while she rests (a game runs), if any
    path: Path | None = None  # the brains file these came from (or would be written to)

    @classmethod
    def load(
        cls, config_path: Path | None = None, env: Mapping[str, str] | None = None, home: Path | None = None
    ) -> Brains:
        env = os.environ if env is None else env
        path = Path(config_path) if config_path is not None else _default_path(Path(home or Path.home()))
        if not path.exists():
            url = env.get("ABEL_LLM_BASE_URL", DEFAULT_URL)
            timeout = float(env["ABEL_LLM_TIMEOUT_S"]) if env.get("ABEL_LLM_TIMEOUT_S") else None
            local = Brain("local", "tools", "local" if is_this_machine(url) else "remote", url,
                          env.get("ABEL_LLM_MODEL") or None, timeout)  # fmt: skip
            return cls({"local": local}, chat="local", path=path)
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise BrainError("bad_config", f"Cannot read the brains file {path}: {exc}") from exc
        return _parse(data, path)


def _default_path(home: Path) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(xdg) if os.path.isabs(xdg) else home / ".config") / "abel" / "brains.toml"


def _parse(data: dict, path: Path) -> Brains:
    def fail(why: str) -> BrainError:
        return BrainError("bad_config", f"Invalid brains file {path}: {why}")

    if set(data) - {"defaults", "brains"}:
        raise fail(f"unknown section(s) {sorted(set(data) - {'defaults', 'brains'})}")
    tables, defaults = data.get("brains", {}), data.get("defaults", {})
    if not isinstance(tables, dict) or not isinstance(defaults, dict) or not tables:
        raise fail("it must define at least one [brains.NAME]")
    if set(defaults) - {"chat", "cloud", "rest"}:
        raise fail(f"unknown key(s) {sorted(set(defaults) - {'chat', 'cloud', 'rest'})} in [defaults]")

    brains: dict[str, Brain] = {}
    for name, table in tables.items():
        if not _NAME_RE.fullmatch(name) or not isinstance(table, dict):
            raise fail(f"{name!r} is not a valid brain name (lowercase letters, digits, - and _)")
        if name in _RESERVED_NAMES:
            raise fail(f"a brain cannot be called {name!r}: /brain uses that word itself")
        kind = table.get("kind")
        if kind not in KINDS:
            raise fail(f"brains.{name}.kind must be one of {list(KINDS)}")
        if set(table) - _KEYS[kind]:
            raise fail(f"unknown key(s) {sorted(set(table) - _KEYS[kind])} in [brains.{name}]")
        values: dict[str, Any] = {"name": name, "kind": kind}
        if "colour" in table:
            if table["colour"] not in COLOURS:
                raise fail(f"brains.{name}.colour must be one of {', '.join(COLOURS)}")
            values["colour"] = table["colour"]
        for key in ("model", "url", "location"):
            if key in table and not isinstance(table[key], str):
                raise fail(f"brains.{name}.{key} must be text")
        if "model" in table:
            if not _MODEL_RE.fullmatch(table["model"]):
                raise fail(f"brains.{name}.model is not a valid model name")
            values["model"] = table["model"]
        for key in ("timeout_s", "budget_per_request"):
            if key in table:
                number = table[key]
                if isinstance(number, bool) or not isinstance(number, (int, float)) or number <= 0:
                    raise fail(f"brains.{name}.{key} must be a positive number")
                values[key] = float(number)
        for key in ("usd_per_mtok_in", "usd_per_mtok_out"):
            if key in table:
                number = table[key]
                if isinstance(number, bool) or not isinstance(number, (int, float)) or number < 0:
                    raise fail(f"brains.{name}.{key} must be a number, zero or more")
                values[key] = float(number)
        if ("usd_per_mtok_in" in table) != ("usd_per_mtok_out" in table):
            raise fail(f"brains.{name} needs both usd_per_mtok_in and usd_per_mtok_out, or neither")
        if kind == "tools":
            url = table.get("url", "")
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.netloc or not _URL_RE.fullmatch(url):
                raise fail(f"brains.{name}.url must be an http(s) address")
            location = table.get("location", "local")
            if location not in ("local", "remote"):
                raise fail(f"brains.{name}.location must be 'local' or 'remote'")
            if location == "local" and not is_this_machine(url):
                raise fail(f"brains.{name} is on another machine ({parts.hostname}): declare it with location = \"remote\"")
            values.update(url=url, location=location)
            if "key" in table:
                if not isinstance(table["key"], str) or not _NAME_RE.fullmatch(table["key"]):
                    raise fail(f"brains.{name}.key must be the name of a key (the key itself is stored with /brain key)")
                if "model" not in table:
                    raise fail(f"brains.{name} uses a key, so it must name its model")
                if location == "remote" and parts.scheme != "https":
                    raise fail(f"brains.{name} uses a key, so its address must be https")
                values["key"] = table["key"]
            values["tools"] = _choices(table, "tools", TOOL_GROUPS, name, fail)
            if "images" in table:
                if table["images"] not in (True, False):
                    raise fail(f"brains.{name}.images must be true or false")
                values["images"] = table["images"]
        else:
            values["location"] = "remote"  # a cloud agent is never on this machine
            allowed = CODEX_MODES if kind == "codex" else CLOUD_MODES
            values["modes"] = _choices(table, "modes", allowed, name, fail, DEFAULT_CLOUD_MODES)
        if values["location"] == "local" and _TRUST_KEYS & set(table) - {"folders", "colour"}:
            raise fail(f"brains.{name} is on this machine: ask and local_only are for brains that are not")
        if "ask" in table:
            if table["ask"] not in ASK_CHOICES:
                raise fail(f"brains.{name}.ask must be one of {list(ASK_CHOICES)}")
            values["ask"] = table["ask"]
        if "local_only" in table:
            if table["local_only"] not in (True, False):
                raise fail(f"brains.{name}.local_only must be true or false")
            values["local_only"] = table["local_only"]
        if "folders" in table:
            folders = table["folders"]
            good = isinstance(folders, list) and 0 < len(folders) <= MAX_BRAIN_FOLDERS and all(
                isinstance(f, str) and 0 < len(f) <= 500 and (f == "~" or f.startswith("~/") or f.startswith("/"))
                and "\x00" not in f and "\n" not in f for f in folders)  # fmt: skip
            if not good:
                raise fail(f"brains.{name}.folders must be a list of up to {MAX_BRAIN_FOLDERS} folders starting with '/' or '~/'")
            values["folders"] = tuple(dict.fromkeys(folders))
        brains[name] = Brain(**values)

    chat_brains = [b.name for b in brains.values() if b.kind == "tools"]
    cloud_brains = [b.name for b in brains.values() if b.kind in AGENT_KINDS]
    chat = defaults.get("chat", chat_brains[0] if chat_brains else None)
    cloud = defaults.get("cloud", cloud_brains[0] if cloud_brains else None)
    if chat not in chat_brains:
        raise fail("defaults.chat must name a brain of kind 'tools' (there must be at least one)")
    if cloud is not None and cloud not in cloud_brains:
        raise fail("defaults.cloud must name a cloud agent (kind 'claude-code' or 'codex')")
    rest = defaults.get("rest")
    if rest is not None and (rest not in brains or brains[rest].location == "local"):
        raise fail("defaults.rest must name a brain that is not on this machine (the local model is what rests)")
    return Brains(brains, chat=chat, cloud=cloud, rest=rest, path=path)


def _choices(table: dict, key: str, allowed: tuple[str, ...], name: str, fail, default: tuple[str, ...] | None = None) -> tuple[str, ...]:
    if key not in table:
        return allowed if default is None else default
    chosen = table[key]
    if not isinstance(chosen, list) or not chosen or not all(c in allowed for c in chosen):
        raise fail(f"brains.{name}.{key} must be a list from {list(allowed)}")
    return tuple(dict.fromkeys(chosen))


# --- adding a brain -----------------------------------------------------------------------

_KEY_ORDER = ("kind", "url", "location", "model", "key", "tools", "modes", "ask", "folders", "local_only",
              "usd_per_mtok_in", "usd_per_mtok_out", "budget_per_request", "timeout_s")


def _toml(value: Any) -> str:
    """A TOML value. Text is written as a quoted, escaped string, so it cannot add lines of its own."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(float(value))
    if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        return "[" + ", ".join(json.dumps(item) for item in value) + "]"
    raise BrainError("bad_config", "A brain setting must be text, a number or a list of words.")


def _block(name: str, settings: Mapping[str, Any]) -> str:
    lines = [f"[brains.{name}]"]
    lines += [f"{key} = {_toml(settings[key])}" for key in _KEY_ORDER if key in settings]
    return "\n".join(lines) + "\n"


def _settings_of(brain: Brain) -> dict[str, Any]:
    """A brain back as the settings that would produce it (defaults left out)."""
    settings: dict[str, Any] = {"kind": brain.kind}
    if brain.kind == "tools":
        settings["url"] = brain.url
        if brain.location == "remote":
            settings["location"] = "remote"
        if brain.tools != TOOL_GROUPS:
            settings["tools"] = list(brain.tools)
    elif brain.modes != DEFAULT_CLOUD_MODES:
        settings["modes"] = list(brain.modes)
    for key in ("model", "key", "usd_per_mtok_in", "usd_per_mtok_out", "budget_per_request", "timeout_s"):
        if getattr(brain, key) is not None:
            settings[key] = getattr(brain, key)
    if brain.ask != "always":
        settings["ask"] = brain.ask
    if brain.folders:
        settings["folders"] = list(brain.folders)
    if brain.local_only:
        settings["local_only"] = True
    return settings


def prepare_brain(brains: Brains, name: str, settings: Mapping[str, Any]) -> tuple[str, str, Brains]:
    """What adding the brain ``name`` would do: (the whole new file, the new block, the brains after).

    Writes nothing. The new block is appended to the file as it is (comments and all), and the
    result is read back by the same strict parser that reads the file at start, so a brain that
    could not be loaded cannot be written. Raises ``BrainError``.
    """
    if brains.path is None:
        raise BrainError("not_available", "These brains do not come from a brains file, so none can be added.")
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise BrainError("bad_config", "A brain name is lowercase letters, digits, - and _ (up to 32, starting with a letter).")
    if name in brains.all:
        raise BrainError("exists", f"There is already a brain called {name}.")
    unknown = set(settings) - set(_KEY_ORDER)
    if unknown:
        raise BrainError("bad_config", f"Unknown brain setting(s) {sorted(unknown)}.")
    block = _block(name, settings)
    if brains.path.exists():
        try:
            base = brains.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise BrainError("bad_config", f"Cannot read the brains file {brains.path}: {exc}") from exc
    else:  # no file yet: write down the brains in use first, so they stay as they are
        defaults = [f"chat = {_toml(brains.chat)}"] + ([f"cloud = {_toml(brains.cloud)}"] if brains.cloud else [])
        base = (
            "# ABEL's brains: the models she can think with. Explained in /guide brains.\n\n"
            "[defaults]\n" + "\n".join(defaults) + "\n\n"
            + "\n".join(_block(b.name, _settings_of(b)) for b in brains.all.values())
        )  # fmt: skip
    text = base.rstrip("\n") + "\n\n" + block
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise BrainError("bad_config", f"That brain cannot be written: {exc}") from exc
    after = _parse(data, brains.path)
    if list(after.all) != [*brains.all, name]:  # exactly one brain more, and it is this one
        raise BrainError("bad_config", "That brain cannot be written.")
    return text, block, after


def write_brains(path: Path, text: str) -> None:
    """Replace the brains file in one step (a private temporary file, then a rename)."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
