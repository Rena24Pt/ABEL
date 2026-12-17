"""The model server's config file, for the model hub: add a model pack to its ``models`` list or take
one out, as text, so that the owner's comments and layout stay (see docs/model-hub-design.md).

The file is JSON with ``//`` comments. Nothing here writes: ``added`` and ``removed`` return the new
text, checked to still parse, and ``write`` (given that text) keeps a dated backup and replaces the
file in one step.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import secrets
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

MAX_CONFIG_BYTES = 256 * 1024
UNIT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@_.-]{0,79}\.service$")
ALIAS = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
# What a new entry takes over from the first model already listed: its limits, never its file or name.
_OWN = ("model", "alias")
_RESTART_S = 60


class ConfigError(Exception):
    """Something the owner is told in one plain sentence."""


def check_unit(name: object) -> str:
    """A user service's name as the settings may hold it. Raises ``ValueError``."""
    if not isinstance(name, str) or not UNIT.fullmatch(name):
        raise ValueError("must be the name of a user service, ending in .service")
    return name


def alias_for(file: str) -> str:
    """A name proposed from a pack's file name: lower case, plain characters."""
    base = file[: -len(".basalt")] if file.endswith(".basalt") else file
    name = re.sub(r"[^a-z0-9._-]+", "-", base.lower()).strip("-._")[:40].rstrip("-._")
    return name or "model"


def check_alias(name: str) -> str:
    if not ALIAS.fullmatch(name):
        raise ConfigError("A model's name is lower-case letters, digits, dots, dashes and underscores, at most 40.")
    return name


# --- reading it -------------------------------------------------------------------------------------


def bare(text: str) -> str:
    """The text with every ``//`` comment turned into spaces (same length, so places still match).
    Slashes inside a string are left alone."""
    out, i, quoted = [], 0, False
    while i < len(text):
        ch = text[i]
        if quoted:
            out.append(ch)
            if ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
            out.append(ch)
        elif ch == "/" and text[i + 1 : i + 2] == "/":
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            out.append(" " * (end - i))
            i = end
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def parsed(text: str) -> dict:
    try:
        data = json.loads(bare(text))
    except ValueError:
        raise ConfigError("The model server's config file cannot be read as it is, so it was left alone.") from None
    if not isinstance(data, dict) or not isinstance(data.get("models"), list) or not all(isinstance(m, dict) for m in data["models"]):
        raise ConfigError("The model server's config file has no list of models, so it was left alone.")
    return data


def _closing(plain: str, start: int) -> int:
    """Where the bracket opened at ``start`` closes."""
    depth, i, quoted = 0, start, False
    while i < len(plain):
        ch = plain[i]
        if quoted:
            if ch == "\\":
                i += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ConfigError("The model server's config file cannot be read as it is, so it was left alone.")


def _list(text: str) -> tuple[str, int, int, list[tuple[int, int]]]:
    """The comment-free text, where the top-level ``models`` list opens and closes, and each entry's span."""
    parsed(text)
    plain = bare(text)
    top = plain.index("{")
    depth, i, quoted, key_at = 0, top, False, -1
    while i < len(plain):
        ch = plain[i]
        if quoted:
            if ch == "\\":
                i += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            if depth == 1 and plain.startswith('"models"', i) and plain[i + 8 :].lstrip().startswith(":"):
                key_at = i
                break
            quoted = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        i += 1
    if key_at < 0:
        raise ConfigError("The model server's config file has no list of models, so it was left alone.")
    opens = plain.index("[", key_at)
    closes = _closing(plain, opens)
    spans, i = [], opens + 1
    while i < closes:
        if plain[i] == "{":
            end = _closing(plain, i)
            spans.append((i, end))
            i = end
        i += 1
    return plain, opens, closes, spans


def models(text: str) -> list[dict]:
    return list(parsed(text)["models"])


def _rest(text: str) -> dict:
    """Everything in the file but its list of models: an edit of that list must leave it as it was."""
    return {key: value for key, value in parsed(text).items() if key != "models"}


def entry_for(text: str, model: str, alias: str) -> dict:
    """The entry a new pack gets: its file, its name, and the limits of the first model listed."""
    first = models(text)[0] if models(text) else {}
    limits = {key: value for key, value in first.items() if key not in _OWN and isinstance(value, (str, int, float, bool))}
    return {"model": model, "alias": check_alias(alias), **limits}


# --- changing it (as text) --------------------------------------------------------------------------


def added(text: str, entry: dict) -> str:
    """The text with one more entry at the end of the models list."""
    listed = models(text)
    if any(m.get("alias") == entry["alias"] for m in listed):
        raise ConfigError(f"The model server already has a model named {entry['alias']}.")
    if any(m.get("model") == entry["model"] for m in listed):
        raise ConfigError("The model server already lists that file.")
    plain, opens, closes, spans = _list(text)
    if spans:
        line_start = plain.rfind("\n", 0, spans[-1][0]) + 1
        pad = plain[line_start : spans[-1][0]] if not plain[line_start : spans[-1][0]].strip() else "    "
    else:
        pad = "    "
    inner = pad + "  "
    lines = [f"{inner}{json.dumps(key)}: {json.dumps(value)}" for key, value in entry.items()]
    block = pad + "{\n" + ",\n".join(lines) + "\n" + pad + "}"
    if spans:
        at = spans[-1][1] + 1
        eol = plain.find("\n", at)
        if eol >= 0 and not plain[at:eol].strip():
            # What follows the last entry on its line (a comment of its own) stays with that entry.
            new = text[:at] + "," + text[at:eol] + "\n" + block + text[eol:]
        else:
            new = text[:at] + ",\n" + block + text[at:]
    else:
        tail = plain.rfind("\n", 0, closes) + 1
        closing_pad = plain[tail:closes] if not plain[tail:closes].strip() else "  "
        new = text[: opens + 1] + "\n" + block + "\n" + closing_pad + text[closes:]
    if models(new) != [*listed, entry] or _rest(new) != _rest(text):
        raise ConfigError("The entry could not be added safely, so the config file was left alone.")
    return new


def removed(text: str, alias: str) -> tuple[str, dict]:
    """The text without the entry of that name, and the entry that went."""
    listed = models(text)
    found = [n for n, m in enumerate(listed) if m.get("alias") == alias]
    if len(found) != 1:
        raise ConfigError(f"The model server has no model named {alias}." if not found else f"More than one model is named {alias}: edit the config file by hand.")
    plain, _opens, _closes, spans = _list(text)
    n = found[0]
    start, end = spans[n][0], spans[n][1] + 1
    line = plain.rfind("\n", 0, start) + 1  # where the entry's own line begins
    own_line = not plain[line:start].strip()
    if n + 1 < len(spans):
        # Not the last: it goes with the comma after it, and with its own lines when it has them
        # (a comment on its last line is its own and goes too).
        nxt = spans[n + 1][0]
        next_line = plain.rfind("\n", 0, nxt) + 1
        new = text[:line] + text[next_line:] if own_line and next_line > end else text[:start] + text[nxt:]
    elif n > 0:
        # The last of several: the comma before it goes; a comment on the line of the entry before stays there.
        eol = plain.find("\n", end)
        if own_line and eol >= 0 and not plain[end:eol].strip():
            end = eol  # its own comment goes with it
        comma = plain.index(",", spans[n - 1][1] + 1, start)
        new = text[:comma] + (text[comma + 1 : line - 1] if own_line and comma < line else "") + text[end:]
    else:
        new = text[:start] + text[end:]
    if models(new) != listed[:n] + listed[n + 1 :] or _rest(new) != _rest(text):
        raise ConfigError("The entry could not be taken out safely, so the config file was left alone.")
    return new, listed[n]


CONTEXT_SIZES = (32768, 65536, 131072, 262144)  # offered in the menu; any size in the range may be typed
_MIN_CONTEXT, _MAX_CONTEXT = 2048, 1048576


def with_context(text: str, alias: str, size: int) -> tuple[str, int | None]:
    """The text with that model's ``max-context`` set to ``size`` (its number replaced where it is, or
    the key added as the entry's first), and the size it had."""
    if isinstance(size, bool) or not isinstance(size, int) or not _MIN_CONTEXT <= size <= _MAX_CONTEXT:
        raise ConfigError(f"A context size is a number of tokens from {_MIN_CONTEXT:,} to {_MAX_CONTEXT:,}.")
    listed = models(text)
    found = [n for n, m in enumerate(listed) if m.get("alias") == alias]
    if len(found) != 1:
        raise ConfigError(f"The model server has no model named {alias}." if not found else f"More than one model is named {alias}: edit the config file by hand.")
    n = found[0]
    old = listed[n].get("max-context")
    if old is not None and (isinstance(old, bool) or not isinstance(old, int)):
        raise ConfigError(f"{alias}'s max-context is not a whole number in the config file: change it there by hand.")
    plain, _opens, _closes, spans = _list(text)
    start, end = spans[n]
    keys = list(re.finditer(r'"max-context"\s*:\s*(-?\d+)', plain[start:end]))
    if len(keys) == 1:
        at, until = start + keys[0].start(1), start + keys[0].end(1)
        new = text[:at] + str(size) + text[until:]
    elif not keys and "max-context" not in listed[n]:
        line = plain.rfind("\n", 0, start) + 1
        pad = plain[line:start] if not plain[line:start].strip() else "    "
        new = text[: start + 1] + f'\n{pad}  "max-context": {size},' + text[start + 1 :]
    else:
        raise ConfigError("That model's context could not be found safely, so the config file was left alone.")
    wanted = [dict(m, **{"max-context": size}) if k == n else m for k, m in enumerate(listed)]
    if models(new) != wanted or _rest(new) != _rest(text):
        raise ConfigError("The context could not be changed safely, so the config file was left alone.")
    return new, old if isinstance(old, int) and not isinstance(old, bool) else None


# --- the file ---------------------------------------------------------------------------------------


def read(path: Path) -> str:
    try:
        if path.is_symlink() or not path.is_file():
            raise ConfigError("The model server's config file is not where the settings say.")
        if path.stat().st_size > MAX_CONFIG_BYTES:
            raise ConfigError("The model server's config file is too large to be the right file.")
        return path.read_bytes().decode("utf-8")  # as it is on disk: line ends are not changed by reading
    except (OSError, UnicodeDecodeError):
        raise ConfigError("The model server's config file could not be read.") from None


def backup_name(path: Path, today: datetime.date | None = None) -> Path:
    day = (today or datetime.date.today()).isoformat()
    taken = lambda name: os.path.lexists(name)  # noqa: E731  (a dangling link counts: it is never written through)
    first = path.with_name(f"{path.name}.bak-{day}-hub")
    if not taken(first):
        return first
    for n in range(2, 1000):
        if not taken(other := path.with_name(f"{path.name}.bak-{day}-hub-{n}")):
            return other
    raise ConfigError("There are too many backups of the config file from today: clear some away first.")


def _create(path: Path, text: str, mode: int) -> None:
    """A new file with this text. Refuses a name that exists, and never writes through a link."""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode), "wb") as out:
        out.write(text.encode("utf-8"))


def write(path: Path, old: str, new: str) -> Path:
    """Replace the file in one step, after keeping what it was. Refuses when the file changed since
    it was read. Returns the backup's path."""
    parsed(new)
    if read(path) != old:
        raise ConfigError("The config file changed while you were asked, so it was left alone. Try again.")
    backup = backup_name(path)
    tmp = path.with_name(f"{path.name}.hub-{secrets.token_hex(6)}.tmp")
    try:
        mode = path.stat().st_mode & 0o777
        _create(backup, old, mode)
        _create(tmp, new, mode)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise ConfigError("The config file could not be written; it is as it was.") from None
    return backup


def model_path(config: Path, model: str) -> Path:
    """Where an entry's file is: as written, or beside the config file when it is not a full path."""
    return Path(model) if os.path.isabs(model) else config.parent / model


def written_as(config: Path, file: Path) -> str:
    """How an entry names a file: from the config file's folder when it lies under it."""
    try:
        return file.resolve().relative_to(config.parent.resolve()).as_posix()
    except ValueError:
        return str(file.resolve())


# --- the server and the trash -----------------------------------------------------------------------

_ENV_KEPT = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "HOME", "XDG_DATA_HOME")
_PATH = "/usr/local/bin:/usr/bin:/bin"


def _env() -> dict[str, str]:
    return {"PATH": _PATH, **{key: os.environ[key] for key in _ENV_KEPT if key in os.environ}}


def restart(unit: str, run: Callable[..., Any] = subprocess.run) -> None:
    """``systemctl --user restart UNIT``: a fixed argument list, the one unit named in the settings."""
    try:
        done = run(["systemctl", "--user", "restart", check_unit(unit)], env=_env(), stdin=subprocess.DEVNULL, capture_output=True, timeout=_RESTART_S, check=False)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise ConfigError("The model server could not be restarted.") from None
    if done.returncode != 0:
        raise ConfigError("The model server could not be restarted (systemctl reported an error).")


def trash(file: Path, run: Callable[..., Any] = subprocess.run) -> bool:
    """Move a file to the trash (never delete it). False when that could not be done."""
    try:
        return run(["gio", "trash", "--", str(file)], env=_env(), stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
