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
_CHECKS = {"pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "pre-push", "post-index-change", "reference-transaction"}


@dataclass(frozen=True)
class Settings:
    identity: str
    hooks: Path
    helpers: tuple[Path, ...]
    events: tuple[str, ...]
    signing: bool
    ignores: bytes
    # Compare the selected files again at confirmation and at each write.
    stamps: tuple


def _trusted(path: Path, repo: Path, home: Path):
    if (not path.is_absolute() or path.is_relative_to(repo) or repo.is_relative_to(path)
            or ".git" in path.parts or ".." in path.parts):
        raise Unsafe("Keep global Git config, includes and hooks outside the project. Use absolute paths.")
    if path.is_relative_to(default_audit_path().parent.resolve()):
        raise Unsafe("Keep global Git settings and hooks outside ABEL state and guest homes.")
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if (stat.S_ISLNK(info.st_mode) or info.st_uid not in (0, os.getuid())
                or (info.st_mode & 0o022 and not (part != path and info.st_mode & stat.S_ISVTX))):
            raise Unsafe("Use real, owner-controlled global Git files and directories without shared write access or symlinks.")
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise Unsafe("Use independent files for global Git settings and hooks, without hard links.")
        if stat.S_ISDIR(info.st_mode) and part != home:
            mark = part / ".git"
            if mark.is_file() or mark.is_symlink() or (mark / "HEAD").exists():
                raise Unsafe("Move global Git settings and hooks outside Git checkouts.")
    return info


def _path(value: str, home: Path) -> Path:
    if not value or not value.isprintable() or value.startswith(("%(", "~")) and not value.startswith("~/"):
        raise Unsafe("Use a plain path or ~/ in global Git settings.")
    return home / value[2:] if value.startswith("~/") else Path(value)


def dedicated_parent(hooks, home):
    parent = hooks.parent
    return not home.is_relative_to(parent) and parent not in (Path("/tmp"), Path("/usr"), Path("/etc"))


def _helpers(hooks, home, names, check):
    # Only direct regular executables are shared. Validate sibling data
    # separately, even when a hook constructs a rule filename at runtime.
    remaining = 512
    for name in sorted(names):
        path = hooks.parent / name.decode()
        info = check(path)
        if stat.S_ISREG(info.st_mode):
            if os.access(path, os.X_OK):
                yield path
            continue
        if not stat.S_ISDIR(info.st_mode) or not dedicated_parent(hooks, home):
            raise Unsafe(f"Use a dedicated scanner folder for hooks, helpers and private data at {str(path)!r}.")
        pending = [path]
        while pending:
            children = []
            for entry in pending.pop().iterdir():
                remaining -= 1
                if remaining < 0:
                    raise Unsafe("Keep scanner data directories small. ABEL checks up to 512 entries.")
                children.append(entry)
            for entry in sorted(children):
                info = check(entry)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(entry)
                elif not stat.S_ISREG(info.st_mode):
                    raise Unsafe(f"Use regular files for private scanner data at {str(entry)!r}.")


def read(home: Path, repo: Path, *, ignores_only=False, file_only=False) -> Settings:
    """Honor XDG then ~/.gitconfig, or the owner's explicit global file."""
    values = {}
    stamps = []
    stack = set()

    def check(path):
        try:
            info = _trusted(path, repo, home)
        except Unsafe as exc:
            raise Unsafe(f"Global Git path {str(path)!r}. {exc}") from None
        except OSError:
            raise Unsafe(f"Cannot access global Git path {str(path)!r}. Check the file and permissions.") from None
        stamps.append((path, info.st_dev, info.st_ino, info.st_ctime_ns))
        return info

    def load(path):
        if ".." in path.parts:
            normalized = Path(os.path.abspath(path))
            if normalized != path.resolve(strict=True):
                raise Unsafe("Use Git include paths without symlink traversal.")
            path = normalized
        relative_to = path.parent
        if path.is_symlink() and path == home / ".gitconfig":
            info = home.lstat()
            if stat.S_ISLNK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise Unsafe("Check ownership and permissions of the home directory for the global Git link.")
            stamps.append((path, path.lstat().st_ino, path.lstat().st_ctime_ns))
            path = path.resolve(strict=True)
        if path in stack or len(stack) >= 10 or len(stamps) >= 64:
            raise Unsafe("Global Git includes are cyclic or too deep. Simplify the include chain.")
        if not stat.S_ISREG(check(path).st_mode):
            raise Unsafe("Global Git includes must be regular files.")
        stack.add(path)
        for key, value in fields(regular(path)):
            if key == "include.path" or file_only and key.startswith("includeif.") and key.endswith(".path"):
                # File sessions receive no Git setup. Check every possible
                # include for overlap without selecting a conditional profile.
                load(relative_to / _path(value, home))
            elif file_only and key in ("core.hookspath", "core.excludesfile"):
                target = _path(value, home)
                if target != DISABLED:
                    check(target)
            elif key.startswith("includeif.") or key.startswith("hook."):
                raise Unsafe(f"Conditional Git includes or named hooks in {str(path)!r} cannot be verified. Use unconditional global settings.")
            elif key in ("user.name", "user.email", "core.hookspath", "commit.gpgsign", "core.excludesfile"):
                values[key] = value
        stack.remove(path)

    try:
        # A policy with its own home (e.g. evaluation) never inherits the real user's settings.
        env = os.environ if home == Path.home() else {}
        xdg = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        if "GIT_CONFIG_GLOBAL" in env:
            explicit = _path(env["GIT_CONFIG_GLOBAL"], home)
            if not explicit.is_absolute():
                raise Unsafe("Set GIT_CONFIG_GLOBAL to an absolute, trusted file.")
            if explicit == DISABLED:
                if not ignores_only:
                    raise Unsafe("GIT_CONFIG_GLOBAL=/dev/null hides trusted hook and signing settings. "
                                 "Use the owner's trusted global configuration for protected sessions and writes.")
            else:
                load(explicit)
        else:
            if not xdg.is_absolute():
                raise Unsafe("Use an absolute XDG_CONFIG_HOME for Git.")
            for path in (xdg / "git/config", home / ".gitconfig"):
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                load(path)

        if file_only:
            return Settings("", DISABLED, (), (), False, b"", tuple(stamps))
        hooks, helpers, events = DISABLED, (), []
        ignore = xdg / "git/ignore"
        if "core.excludesfile" in values:
            ignore = _path(values["core.excludesfile"], home)
        ignores = b""
        if ignore != DISABLED and ("core.excludesfile" in values or os.path.lexists(ignore)):
            if not stat.S_ISREG(check(ignore).st_mode):
                raise Unsafe("Global core.excludesFile must name a trusted regular file.")
            ignores = regular(ignore)
        signing = values.get("commit.gpgsign", "false").lower() not in ("no", "false", "off", "0", "")
        if "core.hookspath" in values and not ignores_only:
            hooks = _path(values["core.hookspath"], home)
            if hooks == DISABLED:
                raise Unsafe("Global core.hooksPath=/dev/null explicitly disables scanning. "
                             "Configure a trusted global hook directory before protected Git sessions or writes.")
            if not stat.S_ISDIR(check(hooks).st_mode):
                raise Unsafe("Set global core.hooksPath to a trusted directory of executable hooks.")
            siblings = set()
            for entry in sorted(hooks.iterdir()):
                info = check(entry)
                if entry.name not in _CHECKS:
                    continue
                if not stat.S_ISREG(info.st_mode) or not os.access(entry, os.X_OK):
                    raise Unsafe(f"Global {entry.name} must be a regular executable. Check its permissions.")
                events.append(entry.name)
                # The guest can only share explicitly referenced sibling programs.
                with entry.open("rb") as stream:
                    body = stream.read(1_048_577)
                if body.startswith(b"#!"):
                    if len(body) > 1_048_576:
                        raise Unsafe("Use a smaller global Git hook script.")
                    siblings.update(re.findall(rb"/\.\./([A-Za-z0-9_][\w.-]*)", body))
            helpers = tuple(_helpers(hooks, home, siblings, check))
            if not events:
                raise Unsafe("No executable commit or push hooks found. Check global core.hooksPath and scanner installation.")
        identity = "".join(setting(key, values[key]) for key in ("user.name", "user.email") if key in values)
        return Settings(identity, hooks, helpers, tuple(events), signing, ignores, tuple(stamps))
    except Unsafe:
        raise
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise Unsafe("Cannot verify global Git settings. Check the global files, include paths and hook permissions.") from exc
