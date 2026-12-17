"""Opening things for the user: files, folders, links and installed apps. All of them ask first.

- ``open_path`` opens a file or folder with its default application (``xdg-open``). The path
  passes the permission engine; launcher files (``.desktop``) and anything that is not a
  regular file or folder are refused, because "opening" those means running a command. The
  confirmation names the program that will open it. With a ``line``, a text file opens at that
  line when its default application is an editor known to take one: the command is then the
  application's own ``Exec`` line with the line number (an integer) and the file added, shown
  in the confirmation; any other program opens the file as usual.
- ``open_url`` opens an ``http``/``https`` link in the default browser. No other schemes
  (``file:``, ``javascript:``, app-specific ones), no credentials in the address (they are
  used to disguise the real site), and the site name is shown in plain ASCII so look-alike
  letters are visible. A link's address can carry text out of the machine, so this tool
  counts as sending data out.
- ``open_app`` starts an installed application, chosen by name from the system's desktop
  entries. The model never supplies a command: the command is the entry's own ``Exec`` line,
  shown in the confirmation. Terminal programs are not supported.
- ``list_apps`` (read-only) lists what can be started.

Programs are started detached, with the desktop session's environment (they need it to show
a window) and nothing else from ABEL's own environment.
"""

from __future__ import annotations

import os
import secrets
import shlex
import shutil
import stat
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar
from urllib.parse import quote, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from abel_core.permissions import MAX_PATH_CHARS, PathDenied, Policy
from abel_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult

SAFE_PATH = "/usr/local/bin:/usr/bin:/bin"
MAX_URL_CHARS = 2000
MAX_LINE = 10_000_000
# Editors that can be told a line, by program name: "plus" takes ``+N FILE``, "line" takes
# ``--line N FILE``, "goto" takes ``--goto FILE:N``.
_EDITORS = {
    # The vi family is told the line as a command after the file, never as "+N": a terminal that
    # starts the editor may take a "+..." argument for itself (Ghostty does; found 2026-12-09: the
    # editor never saw the line, and the file opened at its top).
    "nvim": "command", "vim": "command", "vi": "command", "nano": "plus", "micro": "plus", "gedit": "plus",
    "kate": "line", "kwrite": "line",
    "code": "goto", "codium": "goto",
}  # fmt: skip
_FILE_CODES = {"%f", "%F", "%u", "%U"}
_START_WAIT_S = 3.0  # long enough to see an immediate failure; the opened program keeps running
_SESSION_ENV = (
    "WAYLAND_DISPLAY", "DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_TYPE", "XDG_SESSION_DESKTOP", "XDG_DATA_DIRS", "XDG_CONFIG_DIRS", "XDG_CONFIG_HOME",
    "XDG_DATA_HOME", "HYPRLAND_INSTANCE_SIGNATURE", "LANG", "LC_ALL",
)  # fmt: skip


@dataclass(frozen=True)
class App:
    id: str  # desktop file name without ".desktop"
    name: str
    exec_line: str
    path: Path
    terminal: bool
    categories: tuple[str, ...] = ()

    @property
    def is_game(self) -> bool:
        """A game itself, not a store or launcher that merely sells or lists them."""
        return "Game" in self.categories and self.id.lower() not in GAME_LAUNCHERS


# Programs in the Game category that are not themselves a game being played.
GAME_LAUNCHERS = frozenset({"steam", "lutris", "net.lutris.lutris", "heroic", "com.heroicgameslauncher.hgl", "bottles", "com.usebottles.bottles",
                            "itch", "io.itch.itch", "minigalaxy", "protonup-qt", "net.davidotek.pupgui2"})  # fmt: skip


class Opener:
    """Finds default handlers and installed apps, and starts programs for the user."""

    def __init__(
        self,
        policy: Policy,
        *,
        xdg_open: Path | str | None = None,
        xdg_mime: Path | str | None = None,
        launcher: list[str] | None = None,
        app_dirs: list[Path] | None = None,
    ) -> None:
        self.policy = policy
        self.xdg_open = xdg_open
        self.xdg_mime = xdg_mime
        self._launcher = launcher
        self._app_dirs = app_dirs

    # --- starting programs ---------------------------------------------------------

    def start(self, argv: list[str]) -> None:
        """Start a program detached from ABEL. Raises ``ToolError`` if it fails right away."""
        env = {"HOME": str(self.policy.home), "PATH": f"{self.policy.home}/.local/bin:{SAFE_PATH}"}
        env.update({k: os.environ[k] for k in _SESSION_ENV if k in os.environ})
        try:
            proc = subprocess.Popen(
                argv, env=env, cwd=self.policy.home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
            )  # fmt: skip
        except OSError:
            raise ToolError("open_failed", "The program that opens things could not be started.") from None
        try:
            code = proc.wait(timeout=_START_WAIT_S)
        except subprocess.TimeoutExpired:
            return  # still running: that is the opened program, or its launcher, doing its job
        if code != 0:
            raise ToolError("open_failed", "That could not be opened (the opener reported an error).")

    def open(self, target: str) -> None:
        binary = str(self.xdg_open) if self.xdg_open else shutil.which("xdg-open", path=SAFE_PATH)
        if not binary:
            raise ToolError("tool_unavailable", "xdg-open is not installed.")
        self.start([binary, target])

    def launch(self, app: App) -> None:
        if self._launcher is not None:
            prefix = self._launcher
        elif shutil.which("uwsm", path=SAFE_PATH):
            prefix = [shutil.which("uwsm", path=SAFE_PATH), "app", "--"]  # a proper session unit under uwsm
        elif shutil.which("gio", path=SAFE_PATH):
            prefix = [shutil.which("gio", path=SAFE_PATH), "launch"]
        else:
            raise ToolError("tool_unavailable", "No application launcher (uwsm or gio) is installed.")
        self.start([*prefix, str(app.path)])

    # --- what would open it --------------------------------------------------------

    def handler(self, target: str, *, scheme: str | None = None) -> tuple[str, bool]:
        """The default application for a file (or a URL scheme), and whether it needs a terminal."""
        binary = str(self.xdg_mime) if self.xdg_mime else shutil.which("xdg-mime", path=SAFE_PATH)
        if not binary:
            return "the default application", False
        kind = f"x-scheme-handler/{scheme}" if scheme else self._query([binary, "query", "filetype", target])
        default = self._query([binary, "query", "default", kind]) if kind else ""
        if not default:
            return (f"the default application for {kind}" if kind else "the default application"), False
        entry = next((a for a in self.apps() if a.id == default.removesuffix(".desktop")), None)
        return f"{default} (for {kind})", bool(entry and entry.terminal)

    def default_app(self, target: str) -> App | None:
        """The installed application that opens this file by default, if it can be told."""
        binary = str(self.xdg_mime) if self.xdg_mime else shutil.which("xdg-mime", path=SAFE_PATH)
        if not binary:
            return None
        kind = self._query([binary, "query", "filetype", target])
        default = self._query([binary, "query", "default", kind]) if kind else ""
        return next((a for a in self.apps() if a.id == default.removesuffix(".desktop")), None) if default else None

    def _query(self, argv: list[str]) -> str:
        try:
            done = subprocess.run(argv, env={"HOME": str(self.policy.home), "PATH": SAFE_PATH, "LANG": "C.UTF-8"},
                                  capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return done.stdout.strip().splitlines()[0] if done.returncode == 0 and done.stdout.strip() else ""

    # --- installed apps ------------------------------------------------------------

    def apps(self) -> list[App]:
        """Launchable applications from the desktop entries; a user's entry wins over a system one."""
        dirs = self._app_dirs if self._app_dirs is not None else [
            self.policy.home / ".local/share/applications",
            self.policy.home / ".local/share/flatpak/exports/share/applications",
            Path("/var/lib/flatpak/exports/share/applications"),
            Path("/usr/local/share/applications"),
            Path("/usr/share/applications"),
        ]  # fmt: skip
        found: dict[str, App | None] = {}
        for folder in dirs:
            try:
                entries = sorted(folder.glob("*.desktop"))
            except OSError:
                continue
            for path in entries:
                if path.stem not in found:  # earlier folders win, even when their entry is hidden
                    found[path.stem] = _read_entry(path)
        return sorted((a for a in found.values() if a is not None), key=lambda a: a.name.casefold())

    def find_app(self, wanted: str) -> App:
        apps = self.apps()
        key = wanted.strip().casefold().removesuffix(".desktop")
        exact = [a for a in apps if a.id.casefold() == key] or [a for a in apps if a.name.casefold() == key]
        matches = exact or [a for a in apps if key and (key in a.name.casefold() or key in a.id.casefold())]
        if not matches:
            raise ToolError("not_found", f"No installed application matches {wanted!r}. Use list_apps to see what exists.")
        if len(matches) > 1:
            names = ", ".join(a.name for a in matches[:8])
            raise ToolError("ambiguous", f"Several applications match {wanted!r}: {names}. Which one?")
        return matches[0]

    def short(self, path: Path) -> str:
        home = self.policy.home
        return f"~/{path.relative_to(home)}" if path.is_relative_to(home) and path != home else str(path)


def _read_entry(path: Path) -> App | None:
    """Parse the [Desktop Entry] group of a .desktop file. None: not a launchable, visible application."""
    try:
        if path.stat().st_size > 64 * 1024:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    keys: dict[str, str] = {}
    in_main = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_main = line == "[Desktop Entry]"
        elif in_main and "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            keys.setdefault(key.strip(), value.strip())
    if keys.get("Type", "Application") != "Application" or not keys.get("Name") or not keys.get("Exec"):
        return None
    if keys.get("NoDisplay", "").lower() == "true" or keys.get("Hidden", "").lower() == "true":
        return None
    categories = tuple(c for c in keys.get("Categories", "").split(";") if c)[:20]
    return App(path.stem, keys["Name"], keys["Exec"], path, keys.get("Terminal", "").lower() == "true", categories)


def editor_command(app: App, file: str, line: int, listen: str | None = None) -> list[str] | None:
    """The command that opens ``file`` at ``line`` with ``app``, or None when that application is
    not an editor known to take a line (or needs a terminal of its own, or its ``Exec`` line is
    not understood). The command is the entry's ``Exec`` line, with the line number and the file
    where the entry's file placeholder is. Nothing here comes from the model but an integer and
    an already checked absolute path.
    """
    if app.terminal or not os.path.isabs(file):
        return None
    try:
        tokens = shlex.split(app.exec_line)
    except ValueError:
        return None
    style = next((_EDITORS[os.path.basename(t)] for t in tokens if os.path.basename(t) in _EDITORS), None)
    if style is None:
        return None
    where = {"plus": [f"+{line}", file], "command": [file, "-c", str(line)], "line": ["--line", str(line), file],
             "goto": ["--goto", f"{file}:{line}"]}[style]  # fmt: skip
    argv: list[str] = []
    placed = False
    for token in tokens:
        if listen is not None and os.path.basename(token) == "nvim" and "--listen" not in argv:
            # Neovim can be asked afterwards where it is (see ``landed_on``): it listens on a
            # socket of ours for that.
            argv.extend([token, "--listen", listen])
            continue
        if token in _FILE_CODES:
            if not placed:
                argv.extend(where)
                placed = True
        elif len(token) == 2 and token[0] == "%" and token[1].isalpha():
            continue  # other field codes (icon, name, ...) mean nothing here
        elif "%" in token.replace("%%", ""):
            return None  # a placeholder inside a longer argument: not a shape handled here
        else:
            argv.append(token.replace("%%", "%"))
    if not placed:
        argv.extend(where)
    return argv


def landed_on(listen: str, *, wait_s: float = 5.0, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
              sleep: Callable[[float], None] = time.sleep) -> tuple[int, int] | None:  # fmt: skip
    """Ask the Neovim that was just started which line it is on, and how many lines the file has.
    None when it cannot be asked (not Neovim, not up in time). A fixed command; nothing is sent
    to the editor but a question."""
    binary = shutil.which("nvim", path=SAFE_PATH)
    if not binary:
        return None
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            done = run([binary, "--server", listen, "--remote-expr", "line('.') . ' ' . line('$')"], env={"PATH": SAFE_PATH, "LANG": "C.UTF-8"},
                       capture_output=True, text=True, timeout=2, stdin=subprocess.DEVNULL)  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            done = None
        words = (done.stdout if done is not None and done.returncode == 0 else "").split()
        if len(words) == 2 and all(w.isascii() and w.isdigit() for w in words) and int(words[0]) > 0:
            return int(words[0]), int(words[1])
        sleep(0.25)
    return None


# --- tools ---------------------------------------------------------------------------


class OpenPathParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1, max_length=MAX_PATH_CHARS,
                      description="The file or folder to open, e.g. '~/Documents/notes.md' or '~/Projects/demo'.")  # fmt: skip
    line: int | None = Field(default=None, ge=1, le=MAX_LINE,
                             description="For a text file: the line to open it at, e.g. the line number search_text reported.")  # fmt: skip


class OpenPath(Tool):
    """Open a file or a folder on the user's screen with its default application. The user is shown
    what will open and with which program, and asked for a yes first, so call this straight away
    when asked to open something. Find the exact path first if you are not sure of it. When the
    user wants to see or change a particular place in a text file (a setting, a key bind), find its
    line with search_text first and pass it as `line`, so the file opens right there.
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "open_path"
    level = PermissionLevel.CHANGE
    Params = OpenPathParams

    def __init__(self, opener: Opener) -> None:
        self.opener = opener

    def describe(self, params: OpenPathParams) -> tuple[str, list[tuple[str, str]]]:
        real, kind = self._check(params.path)
        program, needs_terminal = self.opener.handler(str(real))
        details = [("Path", self.opener.short(real)), ("Kind", kind), ("Opens with", program)]
        if params.line is not None:
            command = self._at_line(real, kind, params.line)
            details.append(("Line", str(params.line)))
            if command is None:
                details.append(("Note", "that program cannot be told a line: the file opens as usual"))
            else:
                details.append(("Command", shlex.join(command)))
        if needs_terminal:
            details.append(("Warning", "that program runs in a terminal, so it may not appear on screen"))
        return f"Open this {kind}?", details

    def run(self, params: OpenPathParams) -> ToolResult:
        real, kind = self._check(params.path)
        listen = self._listen_path() if params.line is not None else None
        command = self._at_line(real, kind, params.line, listen) if params.line is not None else None
        if command is not None:
            self.opener.start(command)
            # "Open at line 287" is only said when the editor itself confirms it. Neovim can be
            # asked; for any other editor the line was passed on and that is all that is known.
            where = self.check_line(listen) if listen is not None and "--listen" in command else None
            result = {"opened": str(real), "kind": kind, "line": params.line}
            if where is None:
                result.update(verified=False, note="The line was passed to the editor, but I could not check that it went there: say so.")
            elif where[0] == min(params.line, where[1]):
                result.update(verified=True, at_line=where[0])
            else:
                result.update(verified=False, at_line=where[0], note=f"The editor is at line {where[0]}, not {params.line}: say so.")
            return ToolResult(data=result, audit={k: v for k, v in result.items() if k != "note"})
        self.opener.open(str(real))  # an absolute path: it cannot be read as an option
        result = {"opened": str(real), "kind": kind}
        if params.line is not None:
            # Say so, so that the user is told which line to go to instead.
            return ToolResult(data={**result, "line_not_used": params.line,
                                    "note": "The program that opens this file cannot be told a line: tell the user the line number."},
                              audit={**result, "line_not_used": params.line})  # fmt: skip
        return ToolResult(data=result, audit=result)

    check_line = staticmethod(landed_on)  # tests put a stand-in here

    @staticmethod
    def _listen_path() -> str | None:
        """A private place for the editor's socket, or None when there is none."""
        runtime = os.environ.get("XDG_RUNTIME_DIR", "")
        if not os.path.isabs(runtime) or not os.path.isdir(runtime):
            return None
        return os.path.join(runtime, f"abel-editor-{secrets.token_hex(6)}.sock")

    def _at_line(self, real: Path, kind: str, line: int, listen: str | None = None) -> list[str] | None:
        if kind != "file":
            raise ToolError("bad_request", "A line only makes sense for a file, not for a folder.")
        app = self.opener.default_app(str(real))
        return editor_command(app, str(real), line, listen) if app is not None else None

    def _check(self, path: str) -> tuple[Path, str]:
        try:
            real = self.opener.policy.check_read(path)
        except PathDenied as exc:
            raise ToolError(exc.code, str(exc)) from None
        try:
            mode = real.stat().st_mode
        except FileNotFoundError:
            raise ToolError("not_found", "That path does not exist.") from None
        except OSError:
            raise ToolError("no_access", "I do not have permission to look at that.") from None
        if stat.S_ISDIR(mode):
            return real, "folder"
        if not stat.S_ISREG(mode) or real.suffix.lower() == ".desktop":
            raise ToolError("not_openable", "That is not something I open: only ordinary files and folders.")
        return real, "file"


class OpenNoteParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1, max_length=MAX_PATH_CHARS,
                      description="The note file, e.g. '~/Documents/Vault/Networking/WAN and LAN.md'. Find it first with find_files or search_text.")  # fmt: skip


class OpenNote(Tool):
    """Open a note in Obsidian, the user's notes app: a Markdown file (.md) that is inside their
    Obsidian vault. Use this, not open_path, whenever the user asks to open or show a note. Find the
    note's file first (find_files by its name, or search_text by what it is about), then pass its path.
    """

    gives_content = False  # "opened": nothing read from the note

    name = "open_note"
    level = PermissionLevel.CHANGE
    Params = OpenNoteParams

    def __init__(self, opener: Opener) -> None:
        self.opener = opener

    def describe(self, params: OpenNoteParams) -> tuple[str, list[tuple[str, str]]]:
        real, vault = self._check(params.path)
        return "Open this note in Obsidian?", [("Note", str(real.relative_to(vault))), ("Vault", self.opener.short(vault)),
                                               ("Opens with", self.opener.handler("", scheme="obsidian")[0])]  # fmt: skip

    def run(self, params: OpenNoteParams) -> ToolResult:
        real, vault = self._check(params.path)
        # Obsidian's own address for "open this file": built here from the checked path, every
        # character of it encoded, so nothing in a file's name can add to the address.
        self.opener.open(note_address(real))
        result = {"opened": str(real), "in": "Obsidian", "vault": vault.name}
        return ToolResult(data=result, audit=result)

    def _check(self, path: str) -> tuple[Path, Path]:
        """The note's real path and its vault. Refuses what is not a readable note in a vault."""
        try:
            real = self.opener.policy.check_read(path)
        except PathDenied as exc:
            raise ToolError(exc.code, str(exc)) from None
        try:
            mode = real.stat().st_mode
        except FileNotFoundError:
            raise ToolError("not_found", "That note does not exist.") from None
        except OSError:
            raise ToolError("no_access", "I do not have permission to look at that.") from None
        if not stat.S_ISREG(mode) or real.suffix.lower() != ".md":
            raise ToolError("not_a_note", "That is not a note: Obsidian notes are .md files.")
        vault = vault_of(real)
        if vault is None:
            raise ToolError("not_in_a_vault", "That file is not inside an Obsidian vault. open_path opens other files.")
        return real, vault


def vault_of(note: Path) -> Path | None:
    """The Obsidian vault a file is in: the nearest folder above it that holds Obsidian's own
    settings folder (and never that settings folder's own contents)."""
    for folder in note.parents:
        if folder.name == ".obsidian":
            return None
        try:
            if (folder / ".obsidian").is_dir():
                return folder
        except OSError:
            return None
    return None


def note_address(note: Path, heading: str = "") -> str:
    """Obsidian's address that opens this file (an absolute, already checked path), at a heading when one is given:
    then by vault and file, the form Obsidian documents for a heading (``file=Note%23Heading``)."""
    vault = vault_of(note) if heading else None
    if vault is None:
        return "obsidian://open?path=" + quote(str(note), safe="")
    inside = str(note.relative_to(vault).with_suffix(""))
    return f"obsidian://open?vault={quote(vault.name, safe='')}&file={quote(inside, safe='')}%23{quote(heading.lstrip('#').strip(), safe='')}"


def heading_line(file: Path, heading: str) -> int:
    """The line of a Markdown heading with these words in a text file; 0 when there is none."""
    wanted = heading.lstrip("#").strip().casefold()
    try:
        with file.open(encoding="utf-8", errors="replace") as text:
            for n, line in enumerate(text, 1):
                if n > MAX_LINE:
                    break
                if line.startswith("#") and line.lstrip("#").strip().casefold() == wanted:
                    return n
    except OSError:
        return 0
    return 0


class OpenUrlParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    url: str = Field(min_length=1, max_length=MAX_URL_CHARS, description="The complete link, starting with https:// or http://.")


class OpenUrl(Tool):
    """Open a web link in the user's browser. The user is shown the link and the site and asked for a
    yes first, so call this straight away when asked to open a link or a website.
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "open_url"
    level = PermissionLevel.CHANGE
    Params = OpenUrlParams
    sends_out: ClassVar[bool] = True  # the address itself can carry text to the site

    def __init__(self, opener: Opener) -> None:
        self.opener = opener

    def describe(self, params: OpenUrlParams) -> tuple[str, list[tuple[str, str]]]:
        url, site = _check_url(params.url)
        return "Open this link in the browser?", [
            ("Link", url),
            ("Site", site),
            ("Opens with", self.opener.handler(url, scheme=urlsplit(url).scheme)[0]),
            ("Note", "the site receives everything that is in the link"),
        ]

    def run(self, params: OpenUrlParams) -> ToolResult:
        url, site = _check_url(params.url)
        self.opener.open(url)  # starts with http(s)://: it cannot be read as an option
        return ToolResult(data={"opened": url, "site": site}, audit={"site": site, "chars": len(url)})


def _check_url(raw: str) -> tuple[str, str]:
    """Return (the link, its site name in ASCII), or raise ``ToolError``."""
    bad = ToolError("invalid_arguments", "That is not a link I can open: it must be a plain http(s) address.")
    url = raw.strip()
    if not url or len(url) > MAX_URL_CHARS or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url) or "\\" in url:
        raise bad
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise bad from None
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc:
        raise bad
    try:
        site = host.encode("idna").decode("ascii")  # look-alike letters become visible as xn--...
    except UnicodeError:
        raise bad from None
    return url, site


class OpenAppParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=100, description="The application's name, e.g. 'LibreWolf' or 'Obsidian'.")


class OpenApp(Tool):
    """Start an installed application for the user, by name. The user is shown which application and
    its command, and asked for a yes first, so call this straight away when asked to open or start an
    app. Use list_apps if you are not sure of the name. Terminal programs cannot be started.
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "open_app"
    level = PermissionLevel.CHANGE
    Params = OpenAppParams

    def __init__(self, opener: Opener) -> None:
        self.opener = opener

    def describe(self, params: OpenAppParams) -> tuple[str, list[tuple[str, str]]]:
        app = self._find(params.name)
        return "Start this application?", [
            ("App", app.name),
            ("Entry", self.opener.short(app.path)),
            ("Runs", app.exec_line),
        ]

    def run(self, params: OpenAppParams) -> ToolResult:
        app = self._find(params.name)
        self.opener.launch(app)
        return ToolResult(data={"started": app.name}, audit={"app": app.id, "entry": str(app.path), "game": app.is_game})

    def _find(self, name: str) -> App:
        app = self.opener.find_app(name)
        if app.terminal:
            raise ToolError("not_openable", f"{app.name} runs in a terminal, which I cannot start for you yet.")
        return app


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ListApps(Tool):
    """List the applications installed on this PC that can be started with open_app."""

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "list_apps"
    level = PermissionLevel.READ
    Params = NoParams

    def __init__(self, opener: Opener) -> None:
        self.opener = opener

    def run(self, params: NoParams) -> ToolResult:
        apps = self.opener.apps()[:200]
        return ToolResult(
            data={"apps": [{"name": a.name, "terminal": a.terminal} for a in apps]}, audit={"apps": len(apps)}
        )
