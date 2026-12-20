"""Resolve a small part of the owner's global Git config without repository discovery.

Parse each file separately. Git's --includes would open the next file before we
could verify its location. No other values are exported to a guest or to Git.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from abel_core.audit import default_audit_path
from abel_core.gitbox import Unsafe, fields, regular, setting

DISABLED = Path("/dev/null")
_CHECKS = {"pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "pre-push"}


@dataclass(frozen=True)
class Settings:
    identity: str
    hooks: Path
    helpers: tuple[Path, ...]
    # Compare the selected files again at confirmation and at each write.
    stamps: tuple


def _trusted(path: Path, repo: Path):
    if (not path.is_absolute() or path.is_relative_to(repo) or repo.is_relative_to(path)
            or ".git" in path.parts or ".." in path.parts):
        raise Unsafe("Keep global Git config, includes and hooks outside the project. Use absolute paths.")
    if path.is_relative_to(default_audit_path().parent):
        raise Unsafe("Keep global Git settings and hooks outside ABEL state and guest homes.")
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if (stat.S_ISLNK(info.st_mode) or info.st_uid not in (0, os.getuid())
                or (info.st_mode & 0o022 and not (part != path and info.st_mode & stat.S_ISVTX))):
            raise Unsafe("Use real, owner-controlled global Git files and directories without shared write access or symlinks.")
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise Unsafe("Use independent files for global Git settings and hooks, without hard links.")
        if stat.S_ISDIR(info.st_mode):
            mark = part / ".git"
            if mark.is_file() or mark.is_symlink() or (mark / "HEAD").exists():
                raise Unsafe("Move global Git settings and hooks outside Git checkouts.")
    return info


def _path(value: str, home: Path) -> Path:
    if not value or not value.isprintable() or value.startswith(("%(", "~")) and not value.startswith("~/"):
        raise Unsafe("Use a plain path or ~/ in global Git settings.")
    return home / value[2:] if value.startswith("~/") else Path(value)


def read(home: Path, repo: Path) -> Settings:
    """Honor XDG then ~/.gitconfig, or the owner's explicit global file."""
    values = {}
    stamps = []
    stack = set()

    def check(path):
        info = _trusted(path, repo)
        stamps.append((path, info.st_dev, info.st_ino, info.st_ctime_ns))
        return info

    def load(path):
        if ".." in path.parts:
            normalized = Path(os.path.abspath(path))
            if normalized != path.resolve(strict=True):
                raise Unsafe("Use Git include paths without symlink traversal.")
            path = normalized
        if path in stack or len(stack) >= 10 or len(stamps) >= 64:
            raise Unsafe("Global Git includes are cyclic or too deep. Simplify the include chain.")
        if not stat.S_ISREG(check(path).st_mode):
            raise Unsafe("Global Git includes must be regular files.")
        stack.add(path)
        for key, value in fields(regular(path)):
            if key == "include.path":
                load(path.parent / _path(value, home))
            elif key.startswith("includeif.") or key.startswith("hook."):
                raise Unsafe("Conditional Git includes or named hooks cannot be verified. Use an unconditional global core.hooksPath.")
            elif key in ("user.name", "user.email", "core.hookspath"):
                values[key] = value
        stack.remove(path)

    try:
        # A policy with its own home (e.g. evaluation) never inherits the real user's settings.
        env = os.environ if home == Path.home() else {}
        if "GIT_CONFIG_GLOBAL" in env:
            explicit = _path(env["GIT_CONFIG_GLOBAL"], home)
            if not explicit.is_absolute():
                raise Unsafe("Set GIT_CONFIG_GLOBAL to an absolute, trusted file.")
            load(explicit)
        else:
            xdg = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
            if not xdg.is_absolute():
                raise Unsafe("Use an absolute XDG_CONFIG_HOME for Git.")
            for path in (xdg / "git/config", home / ".gitconfig"):
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                load(path)

        hooks, helpers = DISABLED, set()
        if "core.hookspath" in values:
            hooks = _path(values["core.hookspath"], home)
            if not stat.S_ISDIR(check(hooks).st_mode):
                raise Unsafe("Set global core.hooksPath to a trusted directory of executable hooks.")
            active = False
            for entry in sorted(hooks.iterdir()):
                info = check(entry)
                if entry.name not in _CHECKS:
                    continue
                if not stat.S_ISREG(info.st_mode) or not os.access(entry, os.X_OK):
                    raise Unsafe(f"Global {entry.name} must be a regular executable. Check its permissions.")
                active = True
                # The guest can only share explicitly referenced sibling programs.
                with entry.open("rb") as stream:
                    body = stream.read(1_048_577)
                if body.startswith(b"#!"):
                    if len(body) > 1_048_576:
                        raise Unsafe("Use a smaller global Git hook script.")
                    for name in re.findall(rb"/\.\./([A-Za-z0-9_][\w.-]*)", body):
                        helper = hooks.parent / name.decode()
                        if not stat.S_ISREG(check(helper).st_mode):
                            raise Unsafe("Check the helper beside the global Git hooks directory.")
                        if os.access(helper, os.X_OK):
                            helpers.add(helper)
            if not active:
                raise Unsafe("No executable commit or push hooks found. Check global core.hooksPath and scanner installation.")
        identity = "".join(setting(key, values[key]) for key in ("user.name", "user.email") if key in values)
        return Settings(identity, hooks, tuple(sorted(helpers)), tuple(stamps))
    except Unsafe:
        raise
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise Unsafe("Cannot verify global Git settings. Check the global files, include paths and hook permissions.") from exc
