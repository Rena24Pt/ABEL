"""Brain profiles: every model Mr. Kiri can think with has a name, its own settings and its own tools.

``$XDG_CONFIG_HOME/kiri/brains.toml``::

    [defaults]
    chat = "local"                      # the brain you talk to

    [brains.local]
    kind = "tools"                      # an OpenAI-compatible server; it uses Mr. Kiri's typed tools
    url = "http://127.0.0.1:8080/v1"
    tools = ["files", "git", "system"]  # tool groups this brain is offered (default: all)

    [brains.claude]
    kind = "claude-code"                # the cloud agent
    model = "sonnet"

Without the file there is one brain, ``local``, taken from the ``KIRI_LLM_*`` environment
variables, with every tool group: what Mr. Kiri did before profiles existed.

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

from kiri_core.permissions import PolicyError

TOOL_GROUPS = ("files", "git", "open", "system", "notes", "reminders", "memory", "cloud")
KINDS = ("tools", "claude-code")
CLOUD_MODES = ("read_only", "workspace")
DEFAULT_URL = "http://localhost:1234/v1"
_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]/-]{0,95}$")
_URL_RE = re.compile(r"^[!-~]{1,2000}$")  # printable ASCII, no spaces
_RESERVED_NAMES = {"add", "key"}  # words the /brain command uses itself
_KEYS = {
    "tools": {"kind", "url", "model", "timeout_s", "tools", "location", "key", "budget_per_request",
              "usd_per_mtok_in", "usd_per_mtok_out"},
    "claude-code": {"kind", "model", "modes", "budget_per_request", "timeout_s"},
}


class BrainError(PolicyError):
    """A bad brains file, or a brain that cannot be used. ``code`` is for the audit log."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Brain:
    name: str
    kind: str  # "tools" or "claude-code"
    location: str = "local"  # "local": this machine. "remote": what it is sent leaves the machine
    url: str | None = None
    model: str | None = None
    timeout_s: float | None = None
    tools: tuple[str, ...] = TOOL_GROUPS  # tool groups a "tools" brain is offered
    modes: tuple[str, ...] = CLOUD_MODES  # what a "claude-code" brain may be used for
    budget_per_request: float | None = None  # in the user's currency; None: the cloud default
    key: str | None = None  # the name of this brain's API key in keys.toml (never the key itself)
    # What a "tools" brain costs, in US dollars per million tokens (how providers list prices).
    # None: not priced, so nothing is counted. Both are set, or neither.
    usd_per_mtok_in: float | None = None
    usd_per_mtok_out: float | None = None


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
    path: Path | None = None  # the brains file these came from (or would be written to)

    @classmethod
    def load(
        cls, config_path: Path | None = None, env: Mapping[str, str] | None = None, home: Path | None = None
    ) -> Brains:
        env = os.environ if env is None else env
        path = Path(config_path) if config_path is not None else _default_path(Path(home or Path.home()))
        if not path.exists():
            url = env.get("KIRI_LLM_BASE_URL", DEFAULT_URL)
            timeout = float(env["KIRI_LLM_TIMEOUT_S"]) if env.get("KIRI_LLM_TIMEOUT_S") else None
            local = Brain("local", "tools", "local" if is_this_machine(url) else "remote", url,
                          env.get("KIRI_LLM_MODEL") or None, timeout)  # fmt: skip
            return cls({"local": local}, chat="local", path=path)
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise BrainError("bad_config", f"Cannot read the brains file {path}: {exc}") from exc
        return _parse(data, path)


def _default_path(home: Path) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(xdg) if os.path.isabs(xdg) else home / ".config") / "kiri" / "brains.toml"


def _parse(data: dict, path: Path) -> Brains:
    def fail(why: str) -> BrainError:
        return BrainError("bad_config", f"Invalid brains file {path}: {why}")

    if set(data) - {"defaults", "brains"}:
        raise fail(f"unknown section(s) {sorted(set(data) - {'defaults', 'brains'})}")
    tables, defaults = data.get("brains", {}), data.get("defaults", {})
    if not isinstance(tables, dict) or not isinstance(defaults, dict) or not tables:
        raise fail("it must define at least one [brains.NAME]")
    if set(defaults) - {"chat", "cloud"}:
        raise fail(f"unknown key(s) {sorted(set(defaults) - {'chat', 'cloud'})} in [defaults]")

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
                    raise fail(f"brains.{name}.key must be the name of a key (the key itself goes in keys.toml)")
                if "model" not in table:
                    raise fail(f"brains.{name} uses a key, so it must name its model")
                if location == "remote" and parts.scheme != "https":
                    raise fail(f"brains.{name} uses a key, so its address must be https")
                values["key"] = table["key"]
            values["tools"] = _choices(table, "tools", TOOL_GROUPS, name, fail)
        else:
            values["location"] = "remote"  # a cloud agent is never on this machine
            values["modes"] = _choices(table, "modes", CLOUD_MODES, name, fail)
        brains[name] = Brain(**values)

    chat_brains = [b.name for b in brains.values() if b.kind == "tools"]
    cloud_brains = [b.name for b in brains.values() if b.kind == "claude-code"]
    chat = defaults.get("chat", chat_brains[0] if chat_brains else None)
    cloud = defaults.get("cloud", cloud_brains[0] if cloud_brains else None)
    if chat not in chat_brains:
        raise fail("defaults.chat must name a brain of kind 'tools' (there must be at least one)")
    if cloud is not None and cloud not in cloud_brains:
        raise fail("defaults.cloud must name a brain of kind 'claude-code'")
    return Brains(brains, chat=chat, cloud=cloud, path=path)


def _choices(table: dict, key: str, allowed: tuple[str, ...], name: str, fail) -> tuple[str, ...]:
    if key not in table:
        return allowed
    chosen = table[key]
    if not isinstance(chosen, list) or not chosen or not all(c in allowed for c in chosen):
        raise fail(f"brains.{name}.{key} must be a list from {list(allowed)}")
    return tuple(dict.fromkeys(chosen))


# --- adding a brain -----------------------------------------------------------------------

_KEY_ORDER = ("kind", "url", "location", "model", "key", "tools", "modes", "usd_per_mtok_in", "usd_per_mtok_out",
              "budget_per_request", "timeout_s")


def _toml(value: Any) -> str:
    """A TOML value. Text is written as a quoted, escaped string, so it cannot add lines of its own."""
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
    elif brain.modes != CLOUD_MODES:
        settings["modes"] = list(brain.modes)
    for key in ("model", "key", "usd_per_mtok_in", "usd_per_mtok_out", "budget_per_request", "timeout_s"):
        if getattr(brain, key) is not None:
            settings[key] = getattr(brain, key)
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
            "# Mr. Kiri's brains: the models he can think with. Explained in /guide brains.\n\n"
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
