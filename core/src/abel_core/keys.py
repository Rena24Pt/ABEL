"""API keys for brains whose server needs one.

A brain refers to a key by name (``key = "provider"``), so the brains file can be shown, copied
or shared without a secret in it. The keys themselves are kept **sealed**:

- each key is one file, ``$XDG_CONFIG_HOME/abel/keys/NAME.cred``, encrypted by systemd
  (``systemd-creds --user``) with a secret of this machine (its TPM chip where there is one) and
  bound to this user. Such a file is useless on another machine, on a copied or stolen disk, or
  in a backup: it can only be opened here, by this user. Opening needs no password, so ABEL
  can start by herself;
- what this does *not* do: stop a program that already runs as this user on this machine. No
  scheme that lets her use the key unattended can;
- where systemd cannot seal (another system), keys fall back to the plain file
  ``keys.toml`` (``[keys]`` section, mode 600), and ``/brain`` says that they are not sealed;
- a key found in the plain file on a machine that can seal is moved into sealed storage
  (``migrate``) and taken out of the file;
- a key is read when its brain is chosen and handed to the model client only: it is never
  printed, logged or put in an error message, and the folder is on the permission engine's
  denylist, so no tool can read it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path

from abel_core.brains import BrainError, write_brains

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_VALUE_RE = re.compile(r"^[!-~]{8,512}$")  # printable ASCII without spaces
_MAX_FILE_BYTES = 64 * 1024


def keys_path(home: Path | None = None) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(xdg) if os.path.isabs(xdg) else Path(home or Path.home()) / ".config") / "abel" / "keys.toml"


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


# --- sealing ----------------------------------------------------------------------------------


OLD_SEAL_PREFIX = "ki" + "ri-key-"  # the name keys were sealed under before the rename


class SystemdSealer:
    """Encrypts and opens a key with ``systemd-creds --user``. The key goes in and out through
    pipes, never through an argument or the environment."""

    def __init__(self, binary: str) -> None:
        self.binary = binary

    def _run(self, argv: list[str], data: bytes) -> bytes | None:
        try:
            done = subprocess.run([self.binary, "--user", *argv], input=data, capture_output=True, timeout=20,
                                  env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout if done.returncode == 0 else None

    def seal(self, name: str, value: str) -> bytes | None:
        return self._run(["encrypt", f"--name=abel-key-{name}", "-", "-"], value.encode("utf-8"))

    def open(self, name: str, sealed: bytes) -> str | None:
        """The key, or None when this file cannot be opened here (another machine, another user, not
        the file for this name, damaged)."""
        plain = self._run(["decrypt", f"--name=abel-key-{name}", "-", "-"], sealed)
        if plain is None:
            # Sealed before the project was renamed: the name inside the file is the old one. It is
            # opened as it is; a key stored again is sealed under the new name.
            plain = self._run(["decrypt", f"--name={OLD_SEAL_PREFIX}{name}", "-", "-"], sealed)
        try:
            return plain.decode("utf-8") if plain is not None else None
        except UnicodeDecodeError:
            return None


def sealer() -> SystemdSealer | None:
    """How keys are sealed on this machine, or None when they cannot be (then the plain file is used)."""
    binary = shutil.which("systemd-creds", path="/usr/bin:/bin")
    return SystemdSealer(binary) if binary else None


def _sealed_file(name: str, path: Path) -> Path:
    return path.parent / "keys" / f"{check_name(name)}.cred"


def _read_sealed(name: str, path: Path) -> bytes | None:
    """The sealed file for a key, if there is one that is ours and private."""
    target = _sealed_file(name, path)
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise BrainError("bad_key_file", f"The sealed key {target} cannot be used: it must be a plain file only you can read.")
        raw = handle.read(_MAX_FILE_BYTES + 1)
    return raw if len(raw) <= _MAX_FILE_BYTES else None


def _write_plain(path: Path, keys: dict[str, str]) -> None:
    """The plain file with exactly these keys; no keys, no file."""
    if not keys:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            raise BrainError("bad_key_file", f"The keys file {path} could not be removed.") from None
        return
    text = "# ABEL's API keys. Keep this file private (mode 600). Managed by /brain key.\n\n[keys]\n"
    text += "".join(f"{key} = {json.dumps(secret)}\n" for key, secret in keys.items())
    write_brains(path, text)


def read_key(name: str, path: Path | None = None) -> str:
    path = path or keys_path()
    sealed = _read_sealed(name, path)
    if sealed is not None:
        how = sealer()
        value = how.open(name, sealed) if how is not None else None
        if value is None or not _VALUE_RE.fullmatch(value):
            raise BrainError("bad_key_file", f"The sealed key {name!r} cannot be opened on this machine. Store it again with /brain key {name}.")
        return value
    keys = _load(path)
    if name not in keys:
        raise BrainError("no_key", f"There is no key called {name!r} yet. Store it with /brain key {name}.")
    return keys[name]


def has_key(name: str, path: Path | None = None) -> bool:
    path = path or keys_path()
    try:
        return _read_sealed(name, path) is not None or name in _load(path)
    except BrainError:
        return False


def is_sealed(name: str, path: Path | None = None) -> bool:
    """Is this key kept sealed (not in the plain file)?"""
    try:
        return _read_sealed(name, path or keys_path()) is not None
    except BrainError:
        return False


def save_key(name: str, value: str, path: Path | None = None) -> Path:
    """Store (or replace) one key, keeping the others. Returns the path of the file that holds it.

    Sealed where this machine can seal: then the key is written only after the sealed file was
    opened again and gave back the same key, and it is taken out of the plain file if it was there.
    Sealing that fails is an error; it never falls back to writing the key in the clear."""
    path = path or keys_path()
    check_name(name)
    if not isinstance(value, str) or not _VALUE_RE.fullmatch(value):
        raise BrainError("bad_key", "That does not look like a key (8 to 512 characters, no spaces).")
    how = sealer()
    if how is None:
        _write_plain(path, {**_load(path), name: value})
        return path
    sealed = how.seal(name, value)
    if sealed is None or how.open(name, sealed) != value:
        raise BrainError("seal_failed", "The key could not be sealed on this machine, so it was not stored.")
    target = _sealed_file(name, path)
    try:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.parent.chmod(0o700)
        temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(sealed)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, target)
    except OSError:
        raise BrainError("bad_key_file", f"The sealed key could not be written to {target.parent}.") from None
    plain = _load(path)
    if name in plain:  # the copy in the clear goes, now that the sealed one is there and was checked
        del plain[name]
        _write_plain(path, plain)
    return target


def migrate(path: Path | None = None) -> list[str]:
    """Move every key that still sits in the plain file into sealed storage. Returns their names.
    Does nothing where this machine cannot seal. A key that cannot be sealed stays where it is."""
    path = path or keys_path()
    if sealer() is None:
        return []
    try:
        plain = _load(path)
    except BrainError:
        return []
    moved = []
    for name, value in plain.items():
        try:
            save_key(name, value, path)
            moved.append(name)
        except BrainError:
            continue
    return moved
