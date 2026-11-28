"""API keys for brains whose server needs one.

Keys live in their own file, ``$XDG_CONFIG_HOME/kiri/keys.toml``, never in ``brains.toml``::

    [keys]
    provider = "..."

A brain refers to a key by name (``key = "provider"``), so the brains file can be shown,
copied or shared without a secret in it. Rules:

- the file must be a regular file owned by the user that nobody else can read (mode 600);
  anything else is refused, not repaired;
- a key is read when its brain is chosen and handed to the model client only: it is never
  printed, logged or put in an error message;
- the folder is on the permission engine's denylist, so no tool can read the file.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tomllib
from pathlib import Path

from kiri_core.brains import BrainError, write_brains

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_VALUE_RE = re.compile(r"^[!-~]{8,512}$")  # printable ASCII without spaces
_MAX_FILE_BYTES = 64 * 1024


def keys_path(home: Path | None = None) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(xdg) if os.path.isabs(xdg) else Path(home or Path.home()) / ".config") / "kiri" / "keys.toml"


def check_name(name: str) -> str:
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise BrainError("bad_key", "A key name is lowercase letters, digits, - and _ (starting with a letter).")
    return name


def _load(path: Path) -> dict[str, str]:
    """Every key in the file ({} when there is no file). Never puts file contents in an error."""

    def bad(why: str) -> BrainError:
        return BrainError("bad_key_file", f"The keys file {path} cannot be used: {why}.")

    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    except OSError:
        raise bad("it cannot be opened (it must be a plain file, not a link)") from None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise bad("it is not a plain file")
        if info.st_uid != os.geteuid():
            raise bad("it belongs to another user")
        if info.st_mode & 0o077:
            raise bad("others can read it; make it private with: chmod 600")
        raw = handle.read(_MAX_FILE_BYTES + 1)
    if len(raw) > _MAX_FILE_BYTES:
        raise bad("it is too large")
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise bad("it is not valid TOML") from None
    keys = data.get("keys", {})
    if set(data) - {"keys"} or not isinstance(keys, dict):
        raise bad("it may only have a [keys] section")
    for name, value in keys.items():
        if not _NAME_RE.fullmatch(name) or not isinstance(value, str) or not _VALUE_RE.fullmatch(value):
            raise bad("it has an entry that is not a valid name or key")
    return keys


def read_key(name: str, path: Path | None = None) -> str:
    keys = _load(path or keys_path())
    if name not in keys:
        raise BrainError("no_key", f"There is no key called {name!r} yet. Store it with /brain key {name}.")
    return keys[name]


def has_key(name: str, path: Path | None = None) -> bool:
    try:
        return name in _load(path or keys_path())
    except BrainError:
        return False


def save_key(name: str, value: str, path: Path | None = None) -> Path:
    """Store (or replace) one key, keeping the others. Returns the file's path."""
    path = path or keys_path()
    check_name(name)
    if not isinstance(value, str) or not _VALUE_RE.fullmatch(value):
        raise BrainError("bad_key", "That does not look like a key (8 to 512 characters, no spaces).")
    keys = {**_load(path), name: value}
    text = "# Mr. Kiri's API keys. Keep this file private (mode 600). Managed by /brain key.\n\n[keys]\n"
    text += "".join(f"{key} = {json.dumps(secret)}\n" for key, secret in keys.items())
    write_brains(path, text)
    return path
