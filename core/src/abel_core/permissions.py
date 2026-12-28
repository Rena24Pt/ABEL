"""Path permission engine: decides which paths the tools may read.

This is the security boundary for every file tool. The model's tool arguments are
schema-checked, but a path is just a string, so this module alone decides what may
be read. Rules, in order:

1. Reject malformed input (empty, NUL bytes, too long, ``~otheruser``).
2. Walk the path as written, step by step: passing *through* a denied folder is
   denied even if ``..`` leads back out (``~/.ssh/../notes.md``).
3. Resolve it with ``realpath`` (follow every symlink) and check the real target:
   - it must be inside an allowed root (home, /etc),
   - it must not be inside a denied folder,
   - no component may match a denied name pattern (``.env``, ``*.pem``, ...).

Known limits (documented, not hidden):
- A hard link to a secret under an innocent name cannot be detected from the path
  (name patterns such as ``id_ed25519*`` still catch the usual key files).
- A file can change between this check and the moment a tool opens it (TOCTOU).
  Tools that open files re-check the opened file descriptor (step 2 of phase 1).

The built-in rules live in this file, so changing them takes a reviewed commit. The
local config file (``$XDG_CONFIG_HOME/abel/policy.toml``) can only *add* denied paths
and names; it can never allow more. It can also mark folders as **local-only**
(``[local_only] paths``): the local model may read them, but they are never proposed to
a cloud brain, and a conversation that read from one cannot be escalated by the model.
Its ``[assistant]`` section names the places that single-purpose tools use: the system map
folder (read by ``system_map`` only), the notes file (appended to by ``add_note`` only) and
the folders where notes may be created and changed (``write_note``, ``replace_in_note``). A config file that cannot be parsed, or that has
unknown keys, is an error: failing closed beats silently dropping a deny rule.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

MAX_PATH_CHARS = 4096  # Linux PATH_MAX

# Folders and files under home that are never readable.
DEFAULT_DENY_IN_HOME: tuple[str, ...] = (
    ".ssh",
    ".gnupg",
    ".password-store",
    ".pki",
    ".local/share/keyrings",
    ".mozilla",
    ".librewolf",
    ".config/chromium",
    ".config/google-chrome",
    ".config/BraveSoftware",
    ".config/gh",  # GitHub CLI token
    ".aws",
    ".kube",
    ".docker",  # registry auth in config.json
    ".claude",  # Claude Code credentials and session transcripts
    ".codex",  # Codex login token and session transcripts
    ".gemini",  # Antigravity / Gemini CLI credentials, settings and transcripts
    ".cache",  # browser and app caches, login tokens (e.g. librespot); rarely useful, often private
    # ABEL's own files: its policy, audit log and memory are not for the model.
    ".config/abel",
    ".local/state/abel",
    ".local/share/abel",
)

# The low-risk actions the owner may set to "don't ask" (policy.toml, [dont_ask]). Nothing else can
# be: pushing, committing, editing the vault and anything sent to a cloud brain always ask, and so
# does opening a link (it can carry data out; the owner took it off this list).
SHELLS = ("bash", "fish", "zsh")  # that the owner may choose for ABEL's terminals
DONT_ASK_TOOLS: tuple[str, ...] = ("open_app", "open_path", "open_note", "add_reminder", "cancel_reminder", "add_note", "remember", "forget")
# Of those, the ones that are "don't ask" unless the owner says otherwise (2026-12-09: a week of
# use showed a card for every app and file opened, most of them answered yes).
DONT_ASK_BY_DEFAULT: frozenset[str] = frozenset({"open_app", "open_path", "open_note"})

# Files and folders under /etc that are never readable (most are root-only anyway;
# denying them here gives a clear audit entry instead of a permission error).
DEFAULT_DENY_IN_ETC: tuple[str, ...] = (
    "shadow",
    "shadow-",
    "gshadow",
    "gshadow-",
    "sudoers",
    "sudoers.d",
    "NetworkManager/system-connections",
    "wireguard",
)

# Name patterns matched (case-insensitively) against every component of the path.
DEFAULT_DENY_NAMES: tuple[str, ...] = (
    ".ssh",
    ".gnupg",
    ".obsidian",  # Obsidian plugin data, e.g. sync credentials
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.kdbx",
    "*.keystore",
    "*.jks",
    "*.nmconnection",
    "*.ovpn",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    "ssh_host_*_key",
    "*_history",  # .bash_history, fish_history, .python_history, ...
    ".netrc",
    ".pgpass",
    ".git-credentials",
    "credentials.json",
    ".credentials.json",
    ".claude.json",
)

DEFAULT_MAX_RESULTS = 50
DEFAULT_MAX_READ_BYTES = 32 * 1024  # about 8-10K tokens; the model context is 32K
DEFAULT_SUBPROCESS_TIMEOUT_S = 10.0

# Shown to the model and the user. Deliberately vague about *which* rule matched,
# so the denylist cannot be mapped out by probing.
_MESSAGES = {
    "invalid_path": "That is not a valid path.",
    "outside_allowed_folders": "That path is outside the folders I am allowed to read.",
    "denied_path": "That path is blocked by the privacy rules.",
}


class PolicyError(Exception):
    """The local policy file is invalid. The core must not start with a broken policy."""


class PathDenied(Exception):
    """A path may not be read. ``code`` is for the audit log, the message for the user."""

    def __init__(self, code: str) -> None:
        super().__init__(_MESSAGES[code])
        self.code = code


def _is_under(path: Path, folder: Path) -> bool:
    # Path.is_relative_to compares whole components, so /home2 is not under /home.
    return path == folder or path.is_relative_to(folder)


def shells(listed: Path = Path("/etc/shells")) -> dict[str, str]:
    """The shells the owner can choose from, by name: those the system lists and has."""
    try:
        paths = listed.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return {}
    found: dict[str, str] = {}
    for path in paths:
        if os.path.isabs(path) and os.path.basename(path) in SHELLS and os.access(path, os.X_OK):
            found.setdefault(os.path.basename(path), path)
    return found


@dataclass(frozen=True)
class Policy:
    home: Path
    read_roots: tuple[Path, ...]
    deny_paths: tuple[Path, ...]
    deny_names: tuple[str, ...]
    local_only_paths: tuple[Path, ...] = ()  # readable here, never proposed to a cloud brain
    system_map: Path | None = None  # folder of documents about this machine, for the system_map tool only
    notes_file: Path | None = None  # the one file add_note appends to
    models_folder: Path | None = None  # where the model hub puts a downloaded model pack (see hub.py); no tool writes there
    model_config: Path | None = None  # the model server's config file, which the hub may add a pack to (after asking)
    model_unit: str | None = None  # the model server's user service, which the hub may restart (after asking)
    editable_paths: tuple[Path, ...] = ()  # folders where the note-editing tools may write (after asking)
    address: str | None = None  # how ABEL addresses the user ("Creator" when not set)
    tunnel: str | None = None  # the name of the one VPN connection she may switch (see tools/tunnel.py)
    shell: str | None = None  # the shell in ABEL's terminals (see desk.py); None: the one of the owner's account
    terminal: tuple[str, ...] | None = None  # the owner's terminal program and its option to run something (see desk.py)
    show_steps: bool = True  # does the chat window show how she got to an answer (thinking, tool steps)?
    dont_ask: frozenset[str] = frozenset()  # tools that may run without the question (see DONT_ASK_TOOLS)
    max_results: int = DEFAULT_MAX_RESULTS
    max_read_bytes: int = DEFAULT_MAX_READ_BYTES
    subprocess_timeout_s: float = DEFAULT_SUBPROCESS_TIMEOUT_S

    # --- construction --------------------------------------------------------------

    @classmethod
    def default(cls, home: Path | None = None, etc: Path = Path("/etc")) -> Policy:
        """Built-in policy: read home and /etc, minus the denylist. ``home``/``etc`` are injectable for tests."""
        home = Path(home or Path.home()).resolve()
        etc = Path(etc).resolve()
        deny = [home / p for p in DEFAULT_DENY_IN_HOME] + [etc / p for p in DEFAULT_DENY_IN_ETC]
        for key in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
            root = Path(os.environ.get(key, ""))
            if root.is_absolute():
                deny.append(root / "abel")
        return cls(
            home=home,
            read_roots=(home, etc),
            deny_paths=_with_resolved(deny),
            deny_names=tuple(n.casefold() for n in DEFAULT_DENY_NAMES),
        )

    @classmethod
    def load(
        cls,
        home: Path | None = None,
        etc: Path = Path("/etc"),
        config_path: Path | None = None,
    ) -> Policy:
        """Built-in policy plus the extra deny rules from the local TOML file, if it exists."""
        base = cls.default(home=home, etc=etc)
        path = Path(config_path) if config_path is not None else _default_config_path(base.home)
        if not path.exists():
            return dataclasses.replace(base, dont_ask=DONT_ASK_BY_DEFAULT)  # no file: the defaults, as with an empty one
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise PolicyError(f"Cannot read the policy file {path}: {exc}") from exc
        extra_paths, extra_names, local_only, assistant = _parse_config(data, base.home, path)
        return dataclasses.replace(
            base,
            deny_paths=base.deny_paths + _with_resolved(extra_paths),
            deny_names=base.deny_names + extra_names,
            local_only_paths=_with_resolved(local_only),
            **assistant,
        )

    def off_machine(self) -> Policy:
        """This policy for a brain on another machine: what its tools read is sent away.

        Local-only folders become denied folders (they cannot be read, listed or searched), the
        system map is gone (it describes this machine), and so are a notes file and editable
        folders that lie inside a local-only folder.
        """
        notes = self.notes_file
        return dataclasses.replace(
            self,
            deny_paths=self.deny_paths + self.local_only_paths,
            local_only_paths=(),
            system_map=None,
            tunnel=None,  # this machine's network is not for a model somewhere else to switch
            notes_file=None if notes is not None and self.is_local_only(notes) else notes,
            editable_paths=tuple(p for p in self.editable_paths if not self.is_local_only(p)),
        )

    def limited_to(self, folders: tuple[str, ...] | list[str]) -> Policy:
        """This policy for a brain that may read only these folders. Each must itself be readable
        under this policy (so the denylist and the allowed folders still hold); what is denied
        inside them stays denied. Raises ``PathDenied`` for a folder that may not be read."""
        roots = tuple(dict.fromkeys(self.check_read(folder) for folder in folders))
        return dataclasses.replace(self, read_roots=roots)

    # --- checks --------------------------------------------------------------------

    def check_read(self, path: str | Path) -> Path:
        """Return the real (symlink-free) path if it may be read, else raise PathDenied."""
        expanded = self._expand(path)

        # 1. The path as written: deny passing through a denied folder or name.
        current = Path(expanded.anchor)
        for part in expanded.parts[1:]:
            current = Path(os.path.normpath(current / part))
            if part not in (".", "..") and self._name_denied(part):
                raise PathDenied("denied_path")
            if self._in_denied_folder(current):
                raise PathDenied("denied_path")

        # 2. The real target, after following every symlink.
        try:
            real = expanded.resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            raise PathDenied("invalid_path") from None
        if real.is_symlink():  # still a link after resolving: a symlink loop
            raise PathDenied("invalid_path")
        if not any(_is_under(real, root) for root in self.read_roots):
            raise PathDenied("outside_allowed_folders")
        if self._in_denied_folder(real) or any(self._name_denied(p) for p in real.parts[1:]):
            raise PathDenied("denied_path")
        return real

    def is_private(self, path: Path) -> bool:
        """Is this path denied by its place or its name? A check on the path as written, without
        touching the disk: for walking a tree that was entered through ``check_read`` and where
        links are never followed (so the written path is the real one)."""
        return self._in_denied_folder(path) or self._name_denied(path.name)

    def private_matcher(self) -> Callable[[str, str], bool]:
        """A fast version of ``is_private`` for walking a whole tree: ``matcher(folder, name)``.

        It gives the same answer as ``is_private(Path(folder) / name)`` for a walk that starts at a
        folder which passed ``check_read`` and never follows links: such a walk can only reach a
        denied folder through that folder's own path, so comparing the path itself is enough. The
        name patterns become one compiled expression. This turns about 100 microseconds per entry
        into a few, which matters when a home folder has hundreds of thousands of files.
        """
        denied_folders = frozenset(str(p) for p in self.deny_paths)
        names = re.compile("|".join(f"(?:{fnmatch.translate(pattern)})" for pattern in self.deny_names) or r"(?!)")

        def matcher(folder: str, name: str) -> bool:
            return names.match(name.casefold()) is not None or f"{folder.rstrip('/')}/{name}" in denied_folders

        return matcher

    def is_local_only(self, path: Path) -> bool:
        """Is this (real) path inside a local-only folder?"""
        return any(_is_under(Path(path), folder) for folder in self.local_only_paths)

    def is_editable(self, path: Path) -> bool:
        """Is this (real) path inside a folder the note-editing tools may write to?"""
        return any(_is_under(Path(path), folder) for folder in self.editable_paths)

    def is_readable(self, path: str | Path) -> bool:
        try:
            self.check_read(path)
        except PathDenied:
            return False
        return True

    # --- helpers -------------------------------------------------------------------

    def _expand(self, path: str | Path) -> Path:
        if isinstance(path, Path):
            path = str(path)
        if not isinstance(path, str) or not path.strip() or "\x00" in path or len(path) > MAX_PATH_CHARS:
            raise PathDenied("invalid_path")
        if path == "~" or path.startswith("~/"):
            return self.home / path[2:]
        if path.startswith("~"):  # ~otheruser: another user's home is never in scope
            raise PathDenied("invalid_path")
        if os.path.isabs(path):
            return Path(path)
        return self.home / path

    def _in_denied_folder(self, path: Path) -> bool:
        # Compare whole POSIX components without rebuilding path.parents for each
        # rule. The empty prefix (Path(".")) matches only relative paths.
        parts = path.parts
        for denied in self.deny_paths:
            prefix = denied.parts
            if parts[:len(prefix)] == prefix and path.anchor == denied.anchor:
                return True
        return False

    def _name_denied(self, name: str) -> bool:
        folded = name.casefold()
        return any(fnmatch.fnmatchcase(folded, pattern) for pattern in self.deny_names)


def _with_resolved(paths: list[Path]) -> tuple[Path, ...]:
    """Each denied path both as written and resolved, so a symlinked ~/.ssh is still covered."""
    out: list[Path] = []
    for p in paths:
        for candidate in (Path(os.path.normpath(p)), p.resolve(strict=False)):
            if candidate not in out:
                out.append(candidate)
    return tuple(out)


def _default_config_path(home: Path) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if os.path.isabs(xdg) else home / ".config"  # XDG spec: ignore relative values
    return base / "abel" / "policy.toml"


def _parse_config(
    data: dict, home: Path, path: Path
) -> tuple[list[Path], tuple[str, ...], list[Path], dict]:
    def fail(why: str) -> PolicyError:
        return PolicyError(f"Invalid policy file {path}: {why}")

    unknown = set(data) - {"deny", "local_only", "assistant", "dont_ask"}
    if unknown:
        raise fail(f"unknown section(s) {sorted(unknown)}; only [deny], [local_only], [assistant] and [dont_ask] are supported")
    switches = data.get("dont_ask", {})
    if not isinstance(switches, dict):
        raise fail("[dont_ask] must be a table")
    for name, on in switches.items():
        if name not in DONT_ASK_TOOLS:
            raise fail(f"{name} cannot be set to don't ask; only these can: {', '.join(DONT_ASK_TOOLS)}")
        if on is not True and on is not False:
            raise fail(f"dont_ask.{name} must be true or false")
    deny = data.get("deny", {})
    local_only = data.get("local_only", {})
    assistant = data.get("assistant", {})
    if not all(isinstance(section, dict) for section in (deny, local_only, assistant)):
        raise fail("[deny], [local_only] and [assistant] must be tables")
    unknown = set(assistant) - {"system_map", "notes_file", "models_folder", "model_config", "model_unit", "editable", "address", "tunnel", "show_steps", "terminal", "shell"}
    if unknown:
        raise fail(f"unknown key(s) {sorted(unknown)} in [assistant]; use 'system_map', 'notes_file', 'models_folder', 'model_config', 'model_unit', 'editable', 'address', 'tunnel', 'show_steps', 'terminal' and 'shell'")
    if "show_steps" in assistant and not isinstance(assistant["show_steps"], bool):
        raise fail("assistant.show_steps must be true or false")

    def place(key: str, value: object) -> Path:
        if not isinstance(value, str) or not (value.startswith("~/") or os.path.isabs(value)):
            raise fail(f"assistant.{key} must be a path starting with '/' or '~/'")
        return home / value[2:] if value.startswith("~/") else Path(value)

    places: dict = {key: place(key, assistant[key]) for key in ("system_map", "notes_file", "models_folder", "model_config") if key in assistant}
    if "address" in assistant:
        from abel_core.persona import check_address  # here: persona.py has no need of this module

        try:
            places["address"] = check_address(assistant["address"])
        except ValueError as exc:
            raise fail(f"assistant.address {exc}") from None
    if "tunnel" in assistant:
        from abel_core.tools.tunnel import check_name  # here: that module has no need of this one

        try:
            places["tunnel"] = check_name(assistant["tunnel"])
        except ValueError as exc:
            raise fail(f"assistant.tunnel {exc}") from None
    if "model_unit" in assistant:
        from abel_core.hub_config import check_unit  # here: that module has no need of this one

        try:
            places["model_unit"] = check_unit(assistant["model_unit"])
        except ValueError as exc:
            raise fail(f"assistant.model_unit {exc}") from None
    if "terminal" in assistant:
        given = assistant["terminal"]
        if not isinstance(given, list) or not 1 <= len(given) <= 8 or not all(isinstance(part, str) and part and part.isprintable() for part in given):
            raise fail('assistant.terminal must be a list like ["ghostty", "-e"]: the program, then its option to run something')
        places["terminal"] = tuple(given)
    if "shell" in assistant:
        if assistant["shell"] not in SHELLS:
            raise fail(f"assistant.shell must be one of {', '.join(SHELLS)}")
        places["shell"] = assistant["shell"]
    if "show_steps" in assistant:
        places["show_steps"] = assistant["show_steps"]
    if "editable" in assistant:
        if not isinstance(assistant["editable"], list):
            raise fail("assistant.editable must be a list of folders")
        places["editable_paths"] = _with_resolved([place("editable", entry) for entry in assistant["editable"]])
    unknown = set(deny) - {"paths", "names"}
    if unknown:
        raise fail(f"unknown key(s) {sorted(unknown)} in [deny]; use 'paths' and 'names'")
    unknown = set(local_only) - {"paths"}
    if unknown:
        raise fail(f"unknown key(s) {sorted(unknown)} in [local_only]; use 'paths'")

    def str_list(section: dict, name: str, key: str) -> list[str]:
        value = section.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            raise fail(f"{name}.{key} must be a list of non-empty strings")
        return value

    def folders(section: dict, name: str) -> list[Path]:
        found: list[Path] = []
        for entry in str_list(section, name, "paths"):
            if entry == "~" or entry.startswith("~/"):
                found.append(home / entry[2:])
            elif os.path.isabs(entry):
                found.append(Path(entry))
            else:
                raise fail(f"{name}.paths entry {entry!r} must start with '/' or '~/'")
        return found

    names = str_list(deny, "deny", "names")
    if any("/" in n for n in names):
        raise fail("deny.names are file or folder names, not paths (no '/')")
    # Opening things is done without the question unless the owner switched that back on.
    places["dont_ask"] = frozenset(name for name in DONT_ASK_TOOLS if switches.get(name, name in DONT_ASK_BY_DEFAULT) is True)
    return folders(deny, "deny"), tuple(n.casefold() for n in names), folders(local_only, "local_only"), places
