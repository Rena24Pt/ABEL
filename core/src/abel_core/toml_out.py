"""Writing a settings file.

The standard library reads TOML and does not write it, so this is the small writer ABEL needs
for her own settings: plain tables of text, numbers, switches and lists of text. Text is always
written as a quoted, escaped string, so a value can never add a line, a key or a table of its own.

A file is replaced in one step (a private temporary file, then a rename), never through a link, and
what was there is kept: the previous version as ``NAME.bak`` every time, and a file the owner wrote
by hand (one that does not start with her header) once, as ``NAME.by-hand``, because their comments
do not survive a rewrite.
"""

from __future__ import annotations

import glob
import json
import math
import os
import re
from collections.abc import Mapping
from pathlib import Path

HEADER_MARK = "# Written by ABEL"
Value = bool | int | float | str | list[str]
_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def value(v: Value) -> str:
    """One TOML value."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return _text(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError("a number in a settings file must be finite")
        return repr(v)
    if isinstance(v, (list, tuple)) and all(isinstance(item, str) for item in v):
        return "[" + ", ".join(_text(item) for item in v) + "]"
    raise ValueError("a setting must be text, a number, true or false, or a list of text")


def _text(text: str) -> str:
    # JSON's escapes are TOML's too; the one character JSON leaves alone and TOML refuses is DEL.
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def dumps(tables: Mapping[str, Mapping[str, Value | None]], about: str) -> str:
    """The file's text: her header, ``about`` as comment lines, then each table in the order given."""
    lines = [HEADER_MARK] + [f"# {' '.join(line.split())}" for line in about.splitlines() if line.strip()]
    for position, (name, table) in enumerate(tables.items()):
        if name == "":  # keys of the file itself, outside any table: only before the first table
            if position != 0:
                raise ValueError("keys outside a table must be written first")
            lines.append("")
        elif not isinstance(name, str) or not all(_KEY_RE.fullmatch(part) for part in name.split(".")):
            raise ValueError(f"not a table name that can be written: {name!r}")
        else:
            lines += ["", f"[{name}]"]
        for key, v in table.items():
            if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
                raise ValueError(f"not a key that can be written: {key!r}")
            if v is not None:
                lines.append(f"{key} = {value(v)}")
    return "\n".join(lines) + "\n"


def _beside(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def _put(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` in one step: a private temporary file beside it, then a rename."""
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


def _sweep(path: Path) -> None:
    """Temporary files of this one that a writer left when it crashed: its process is gone."""
    for left in path.parent.glob(f".{glob.escape(path.name)}.*.tmp"):
        pid = left.name[len(path.name) + 2 : -4]
        if not (pid.isascii() and pid.isdigit()) or int(pid) == os.getpid() or Path(f"/proc/{int(pid)}").exists():
            continue
        left.unlink(missing_ok=True)


def write(path: Path, text: str) -> None:
    """Replace the settings file at ``path``, keeping what was there (see the module's text)."""
    path = Path(path)
    if path.is_symlink():
        raise OSError(f"{path} is a link: a settings file is never written through one")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _sweep(path)
    if path.exists():
        before = path.read_text(encoding="utf-8", errors="replace")
        by_hand = _beside(path, ".by-hand")
        if not before.startswith(HEADER_MARK) and not by_hand.exists() and not by_hand.is_symlink():
            _put(by_hand, before)
        _put(_beside(path, ".bak"), before)
    _put(path, text)


def restore(path: Path) -> None:
    """Put the previous version back (when a change could not be taken into use)."""
    path = Path(path)
    bak = _beside(path, ".bak")
    if bak.is_symlink() or not bak.is_file():
        raise OSError(f"there is no earlier version of {path} to put back")
    _put(path, bak.read_text(encoding="utf-8"))


