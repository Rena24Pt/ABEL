"""The model hub: find model packs for the local server on Hugging Face, say whether one fits this
machine, and download it (see docs/model-hub-design.md).

These are the owner's own actions, never tools: no brain can search, download or install a model.
Requests go to one site over HTTPS, a download may be redirected only to that site's own file
hosts, no token or cookie is ever sent, and a file is kept only when its SHA-256 is the one the
site lists for it.

The pure parts (names, hosts, the fit estimate, reading the site's answers) are plain functions;
``Hub`` holds what the page shows and the one download that may run.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SITE = "https://huggingface.co"
# The only hosts a request may go to or be redirected to: the site and its own file hosts.
HOSTS = ("huggingface.co",)
HOST_ENDINGS = (".huggingface.co", ".hf.co")
# The author of the model server: their repositories are marked on the page.
ENGINE_MAKER = "jesdga"
TAG = "basalt"
ENDING = ".basalt"

RESULTS = 8
MAX_ANSWER_BYTES = 2 * 1024 * 1024
MAX_SEARCH_CHARS = 80
MAX_FILE_BYTES = 80 * 1000**3
KEEP_FREE_BYTES = 20 * 1000**3
ASK_TIMEOUT_S = 15
PIECE = 1024 * 1024
NET_PIECE = 256 * 1024  # read from the site in pieces of at most this, so that Stop is noticed soon
TELL_EVERY_S = 0.5
ASK_WITHIN_S = 30  # a whole answer of the site, however slowly it comes
PARTIAL = ".partial"

_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,150}\.basalt$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_FREER = re.compile(r"uncensored|abliterat|unbound|unfiltered", re.IGNORECASE)
_CURSOR = re.compile(r"^[A-Za-z0-9%_=.~+/-]{1,2000}$")
MAX_PAGES = 40  # of one list: how far "Next" goes
FILE_PAGES = 10  # of one repository's file list (the site sends it in pages too)
_PRECISION = re.compile(r"(NVFP4|MXFP8|MXFP4|FP8|FP16|INT8|MX8)", re.IGNORECASE)


class HubError(Exception):
    """Something the owner is told in one plain sentence."""


# --- names and hosts -------------------------------------------------------------------------------


def repo_name(text: str) -> str:
    """``owner/name`` as the site writes it, or a HubError."""
    text = text.strip()
    if not _REPO.fullmatch(text) or ".." in text:
        raise HubError("A repository is written owner/name, in letters, digits, dots, dashes and underscores.")
    return text


def file_name(text: str) -> str:
    """A model pack's plain file name (no folders, no leading dot), or a HubError."""
    text = text.strip()
    if not _FILE.fullmatch(text) or ".." in text:
        raise HubError(f"Only model packs can be downloaded: a plain file name that ends in {ENDING}.")
    return text


def allowed(url: str) -> bool:
    """Whether a request may go to this address: HTTPS, the site or one of its file hosts, the usual
    port, nobody's name or password in it."""
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or port not in (None, 443):
        return False
    if not re.fullmatch(r"[a-z0-9.-]{1,253}", host):
        return False  # a plain host name only: nothing another reader of the address could take differently
    return host in HOSTS or any(host.endswith(ending) and len(host) > len(ending) for ending in HOST_ENDINGS)


class _OnlyTheSite(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, PLR0913
        if not allowed(newurl):
            raise HubError("The site sent the request somewhere else: stopped.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def opener() -> urllib.request.OpenerDirector:
    """Follows redirects only within the site, goes through no proxy (not the environment's either)
    and keeps no cookies."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _OnlyTheSite)


# --- what the site says ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Pack:
    name: str
    size: int
    sha256: str

    @property
    def precision(self) -> str:
        found = _PRECISION.search(self.name)
        return found.group(1).upper() if found else ""


@dataclass(frozen=True)
class Repo:
    id: str
    downloads: int = 0
    likes: int = 0
    tags: tuple[str, ...] = ()
    packs: tuple[Pack, ...] | None = None  # None: its files were not listed (yet, or the site did not answer)

    @property
    def author(self) -> str:
        return self.id.split("/", 1)[0]

    @property
    def official(self) -> bool:
        return self.author == ENGINE_MAKER

    @property
    def freer(self) -> bool:
        """Its name or tags say it answers without the usual refusals."""
        return bool(_FREER.search(self.id) or any(_FREER.search(tag) for tag in self.tags))


def read_repos(answer: Any) -> list[Repo]:
    """The site's search answer as repositories; anything oddly shaped is left out."""
    repos = []
    for item in answer if isinstance(answer, list) else []:
        if not isinstance(item, dict) or item.get("private") is True:
            continue
        try:
            name = repo_name(str(item.get("id", "")))
        except HubError:
            continue
        number = lambda key: item[key] if isinstance(item.get(key), int) and item[key] >= 0 else 0  # noqa: E731
        tags = tuple(str(tag)[:40] for tag in item.get("tags", []) if isinstance(tag, str))[:30] if isinstance(item.get("tags"), list) else ()
        repos.append(Repo(name, number("downloads"), number("likes"), tags))
    return repos[:RESULTS]


def next_cursor(link: str | None) -> str:
    """From the site's ``Link`` header, the mark that continues a list ("" when it ends here). Only the
    mark is taken: the next address is built by us, never followed as the site wrote it."""
    for part in (link or "").split(","):
        address, _, rest = part.strip().partition(">")
        if not address.startswith("<") or 'rel="next"' not in rest:
            continue
        try:
            marks = urllib.parse.parse_qs(urllib.parse.urlsplit(address[1:]).query).get("cursor", [])
        except ValueError:
            return ""
        return marks[0] if len(marks) == 1 and _CURSOR.fullmatch(marks[0]) else ""
    return ""


def read_packs(answer: Any) -> list[Pack]:
    """The model packs in a repository's file list: only files with a size and a SHA-256."""
    packs = []
    for item in answer if isinstance(answer, list) else []:
        if not isinstance(item, dict) or item.get("type") not in (None, "file"):
            continue
        lfs = item.get("lfs") if isinstance(item.get("lfs"), dict) else {}
        size, sha = lfs.get("size", item.get("size")), str(lfs.get("oid", ""))
        try:
            name = file_name(str(item.get("path", "")))
        except HubError:
            continue
        if isinstance(size, int) and not isinstance(size, bool) and size > 0 and _SHA.fullmatch(sha):
            packs.append(Pack(name, size, sha))
    return sorted(packs, key=lambda pack: pack.size)


# --- does it fit this machine ----------------------------------------------------------------------


@dataclass(frozen=True)
class Machine:
    vram_mb: int | None
    ram_mb: int | None
    reserve_mb: int = 3072  # video memory left for the desktop


@dataclass(frozen=True)
class Fit:
    verdict: str  # "fits", "tight", "too_large" or "unknown"
    line: str


# Of a pack's size, about this much is held in memory once loaded (measured on one 34 GB pack: 27 GB).
HELD = 0.85
# The share of the machine's memory a model may take beside a desktop: comfortably, and at most.
RAM_EASY, RAM_MOST = 0.40, 0.60


def fit(size: int, machine: Machine) -> Fit:
    """An estimate, from sizes only: what does not find room on the graphics card is held in memory."""
    if not machine.vram_mb or not machine.ram_mb or size <= 0:
        return Fit("unknown", "this machine's memory is not known")
    gigabytes = lambda megabytes: megabytes / 1024  # noqa: E731
    need = size * HELD / 1024**3
    card = max(0.0, min(need, gigabytes(machine.vram_mb - machine.reserve_mb)))
    memory = need - card
    share = memory / gigabytes(machine.ram_mb)
    where = f"about {card:.0f} GB on the card" + (f", {memory:.0f} GB in memory" if memory >= 0.5 else "")
    if share <= RAM_EASY:
        return Fit("fits", f"fits: {where}")
    if share <= RAM_MOST:
        return Fit("tight", f"tight: {where}, which is {share:.0%} of this machine's memory")
    return Fit("too_large", f"too large: it needs {memory:.0f} GB of memory beside the card, this machine has {gigabytes(machine.ram_mb):.0f}")


def best(repo: Repo, machine: Machine) -> str:
    """One line for a repository in a list: which of its packs run here."""
    if repo.packs is None:
        return "files not listed"
    if not repo.packs:
        return "no model pack in it"
    words = {"fits": "fits", "tight": "tight", "too_large": "too large", "unknown": "size unknown"}
    # A pack is named by its precision, or by what tells its file name from the others in the repository.
    names = [pack.name for pack in repo.packs]
    common = ""
    if len(names) > 1:  # what all the names begin with, letter by letter
        first, last = min(names), max(names)
        same = next((at for at, (a, b) in enumerate(zip(first, last)) if a != b), min(len(first), len(last)))
        common = first[:same]
    shared = max(common.rfind(mark) for mark in "-_.") + 1  # back to the start of a word
    name = lambda pack: pack.precision or pack.name[shared : -len(ENDING)].strip("-_.")[:24] or "pack"  # noqa: E731
    return ", ".join(f"{name(pack)} {pack.size / 1000**3:.0f} GB: {words[fit(pack.size, machine).verdict]}" for pack in repo.packs[:4])


def page_of(repo: str) -> str:
    """The repository's own page on the site, for the owner's browser."""
    return f"{SITE}/{repo_name(repo)}"


def counts(repo: Repo) -> str:
    return f"{repo.downloads:,} download{'' if repo.downloads == 1 else 's'}, {repo.likes:,} like{'' if repo.likes == 1 else 's'}"


def size_text(size: float) -> str:
    return f"{size / 1000**3:.1f} GB" if size >= 1000**3 else f"{size / 1000**2:.0f} MB"


# --- the download ----------------------------------------------------------------------------------


@dataclass
class Progress:
    repo: str
    file: str
    size: int
    done: int = 0
    speed: float = 0.0  # bytes a second, lately
    state: str = "running"  # "running", "checking", "done", "cancelled" or "failed"
    problem: str = ""
    code: str = ""  # why it failed, as one word for the log ("wrong_hash", "too_large", …)

    @property
    def line(self) -> str:
        if self.state == "checking":
            return "checking what is already here"
        if self.state != "running":
            return self.problem or self.state
        text = f"{size_text(self.done)} of {size_text(self.size)}"
        if self.speed > 0:
            left = (self.size - self.done) / self.speed
            text += f", {self.speed / 1000**2:.0f} MB/s, about {left / 60:.0f} min left" if left >= 90 else f", {self.speed / 1000**2:.0f} MB/s, under two minutes left"
        return text

    @property
    def percent(self) -> int:
        return max(0, min(100, int(self.done * 100 / self.size))) if self.size > 0 else 0


def room_for(folder: Path, size: int, already: int = 0) -> None:
    """A HubError unless the file is allowed and the disk has room for the rest of it."""
    if size > MAX_FILE_BYTES:
        raise HubError(f"That file is {size_text(size)}: more than the {size_text(MAX_FILE_BYTES)} a download may be.")
    free = shutil.disk_usage(folder).free
    if free - (size - already) < KEEP_FREE_BYTES:
        raise HubError(f"Not enough room: {size_text(free)} are free, and {size_text(KEEP_FREE_BYTES)} must stay free after the download.")


def _hang_up(answer: Any) -> None:
    """End the connection under a download's answer, so that a read waiting on it returns at once."""
    sock = getattr(getattr(getattr(answer, "fp", None), "raw", None), "_sock", None)  # http.client's own socket
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


@dataclass
class Hub:
    """What the hub's page shows, and the one download. ``ask`` fetches an address as JSON and
    ``fetch`` opens one for reading from a byte on: both are replaced in tests."""

    folder: Path | None
    machine: Callable[[], Machine] = lambda: Machine(None, None)
    site: str = SITE
    shown: tuple[str, str] = ("", "")  # ("search", text), ("repo", id) or nothing
    query: str = ""  # the text of the newest search
    lists: list[list[Repo]] = field(default_factory=list)  # the pages of that list fetched so far
    at: int = 0  # which of them is shown
    onward: str = ""  # the site's mark for the page after the last one fetched
    found: list[Repo] = field(default_factory=list)
    opened: Repo | None = None
    problem: str = ""
    progress: Progress | None = None
    only_fits: bool = False  # the list leaves out what is too large for this machine
    restart_due: bool = False  # the server's config was changed and the server has not been restarted since
    run: Callable[..., Any] = subprocess.run  # starts systemctl and the trash (replaced in tests)
    log: Callable[..., None] | None = None  # the audit log's writer, for how a download ended
    tell: Callable[[], None] | None = None  # called when the progress changed (not more than once a second)
    _thread: threading.Thread | None = None
    _stop: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _answer: Any = None  # the download's open answer from the site, for a cancel to hang up

    # -- asking the site

    def _open(self, url: str, headers: dict[str, str] | None = None):  # noqa: ANN202
        if not allowed(url) and self.site == SITE:
            raise HubError("That address is not the site's.")
        request = urllib.request.Request(url, headers={"User-Agent": "abel-hub", "Accept-Encoding": "identity", **(headers or {})})  # noqa: S310
        return opener().open(request, timeout=ASK_TIMEOUT_S)

    def ask(self, path: str) -> Any:
        return self.ask_on(path)[0]

    def ask_on(self, path: str) -> tuple[Any, str]:
        """The site's answer as JSON, and the mark that continues the list (see ``next_cursor``)."""
        try:
            with self._open(self.site + path) as answer:
                onward = next_cursor(answer.headers.get("Link"))
                data, until = b"", time.monotonic() + ASK_WITHIN_S
                while len(data) <= MAX_ANSWER_BYTES:
                    piece = answer.read1(65536)
                    if not piece:
                        break
                    data += piece
                    if time.monotonic() > until:
                        raise HubError("The site answered too slowly.")
        except HubError:
            raise
        except urllib.error.HTTPError as exc:
            raise HubError("The site knows no such repository." if exc.code in (401, 403, 404) else f"The site answered with an error ({exc.code}).") from None
        except (OSError, ValueError):
            raise HubError("The site did not answer.") from None
        if len(data) > MAX_ANSWER_BYTES:
            raise HubError("The site's answer was too long.")
        try:
            return json.loads(data), onward
        except ValueError:
            raise HubError("The site's answer could not be read.") from None

    def packs(self, repo: str) -> list[Pack]:
        path, files, cursor = f"/api/models/{repo_name(repo)}/tree/main", [], ""
        for page in range(FILE_PAGES):
            try:
                answer, cursor = self.ask_on(path + ("?" + urllib.parse.urlencode({"cursor": cursor}) if cursor else ""))
            except HubError:
                if page == 0:
                    raise
                break  # what the earlier pages listed still stands
            files += answer if isinstance(answer, list) else []
            if not cursor:
                break
        return read_packs(files)  # in one order over all the pages

    def search(self, text: str) -> list[Repo]:
        """Repositories tagged as packs for the local server that match the text, most downloaded
        first, each with its packs (so that the list can say what runs here)."""
        from abel_core import outgoing  # noqa: PLC0415

        if outgoing.find_secrets(text):  # the whole text, before it is cut: half a key is still a key
            raise HubError("That looks like a key or a password: it was not sent.")
        text = " ".join(text.split())[:MAX_SEARCH_CHARS]
        repos, onward = self._list(text, "")
        self.shown, self.query, self.found, self.opened, self.problem = ("search", text), text, repos, None, ""
        self.lists, self.at, self.onward = [repos], 0, onward
        return repos

    def more(self) -> list[Repo]:
        """The next page of the list that is shown (kept once fetched, so going back asks nothing)."""
        if not self.lists:
            return self.search("")  # nothing listed yet: the first page
        if self.at + 1 >= len(self.lists):
            if not self.onward or len(self.lists) >= MAX_PAGES:
                raise HubError("That is the end of the list.")
            repos, self.onward = self._list(self.query, self.onward)
            if not repos:
                self.onward = ""
                raise HubError("That is the end of the list.")
            self.lists.append(repos)
        self.at += 1
        return self._turned()

    def less(self) -> list[Repo]:
        if self.at <= 0:
            raise HubError("That is the first page.")
        self.at -= 1
        return self._turned()

    def _turned(self) -> list[Repo]:
        self.found, self.opened, self.problem, self.shown = self.lists[self.at], None, "", ("search", self.query)
        return self.found

    @property
    def has_more(self) -> bool:
        return self.at + 1 < len(self.lists) or (bool(self.onward) and len(self.lists) < MAX_PAGES)

    def _list(self, text: str, cursor: str) -> tuple[list[Repo], str]:
        """One page of repositories with their packs: all of them when no text is given."""
        query = {"filter": TAG, "sort": "downloads", "direction": "-1", "limit": str(RESULTS)}
        if text:
            query["search"] = text
        if cursor:
            query["cursor"] = cursor
        answer, onward = self.ask_on("/api/models?" + urllib.parse.urlencode(query))
        repos = read_repos(answer)

        def with_packs(repo: Repo) -> Repo:
            try:
                return Repo(repo.id, repo.downloads, repo.likes, repo.tags, tuple(self.packs(repo.id)))
            except HubError:
                return repo

        with ThreadPoolExecutor(max_workers=4) as pool:
            repos = list(pool.map(with_packs, repos))
        return repos, onward

    def open(self, repo: str) -> Repo:
        name = repo_name(repo)
        known = next((one for one in self.found if one.id == name), Repo(name))
        self.opened = Repo(name, known.downloads, known.likes, known.tags, tuple(self.packs(name)))
        self.shown, self.problem = ("repo", name), ""
        return self.opened

    def back(self) -> None:
        """From a repository back to the list it was opened from."""
        self.opened, self.problem = None, ""
        self.shown = ("search", self.query) if self.found else ("", "")

    # -- the download

    def installed(self) -> list[tuple[str, int]]:
        """The packs in the models folder, by name, with their sizes."""
        if self.folder is None or not self.folder.is_dir():
            return []
        return sorted((path.name, path.stat().st_size) for path in self.folder.iterdir() if path.is_file() and path.name.endswith(ENDING))

    def partial(self, name: str) -> Path:
        assert self.folder is not None
        return self.folder / PARTIAL / (file_name(name) + ".part")

    def running(self) -> bool:
        # By its state, not only by its thread: the page sent as a download ends already shows it as over.
        return self._thread is not None and self._thread.is_alive() and self.progress is not None and self.progress.state in ("running", "checking")

    def check(self, repo: str, name: str) -> tuple[str, Pack, int]:
        """Everything that can be refused before the owner is asked. Returns the repository, the
        pack as the site lists it now, and how much of it is already here."""
        if self.folder is None:
            raise HubError("No models folder is set: name it on the Privacy page (the folder your model server reads its packs from).")
        if not self.folder.is_dir():
            raise HubError("The models folder does not exist.")
        if self.running():
            raise HubError("One download at a time: another is still running.")
        repo, name = repo_name(repo), file_name(name)
        pack = next((one for one in self.packs(repo) if one.name == name), None)
        if pack is None:
            raise HubError("That repository has no such model pack.")
        if (self.folder / name).exists():
            raise HubError(f"{name} is already in the models folder.")
        part = self.partial(name)
        already = part.stat().st_size if part.is_file() else 0
        if already > pack.size:
            already = 0
        room_for(self.folder, pack.size, already)
        return repo, pack, already

    def start(self, repo: str, pack: Pack) -> None:
        with self._lock:
            if self.running():
                raise HubError("One download at a time: another is still running.")
            self._stop = threading.Event()
            self.progress = Progress(repo, pack.name, pack.size, state="checking")
            self._thread = threading.Thread(target=self._run, args=(repo, pack, self._stop), name="abel-hub-download", daemon=True)
            self._thread.start()

    def cancel(self) -> bool:
        if not self.running():
            return False
        self._stop.set()
        _hang_up(self._answer)  # a read waiting on a slow site ends now, not at its timeout
        return True

    def wait(self, seconds: float = 30) -> None:
        if self._thread is not None:
            self._thread.join(seconds)

    def discard(self, name: str) -> bool:
        """Throw away what a stopped download left. Never while one runs."""
        if self.folder is None or self.running():
            return False
        part = self.partial(name)
        if part.is_file():
            part.unlink()
            return True
        return False

    def leftovers(self) -> list[tuple[str, int]]:
        if self.folder is None or not (self.folder / PARTIAL).is_dir():
            return []
        return sorted((path.name[: -len(".part")], path.stat().st_size) for path in (self.folder / PARTIAL).iterdir() if path.is_file() and path.name.endswith(ENDING + ".part"))

    def _told(self) -> None:
        if self.tell is not None:
            try:
                self.tell()
            except Exception:  # noqa: BLE001, S110  (showing it is a convenience: the download goes on)
                pass

    def _run(self, repo: str, pack: Pack, stop: threading.Event) -> None:
        progress = self.progress
        assert progress is not None and self.folder is not None
        try:
            self._fetch(repo, pack, stop, progress)
        except HubError as exc:
            progress.state, progress.problem = ("cancelled" if stop.is_set() else "failed"), str(exc)
        except Exception:  # noqa: BLE001
            progress.state, progress.problem = "failed", "The download broke off. What arrived is kept: Download goes on from there."
        if self.log is not None:
            try:  # how it ended, for the audit log: the hash that did not match is the one worth having
                self.log("hub_download", repo=repo, file=pack.name, size=pack.size, sha256=pack.sha256, outcome=progress.state, arrived=progress.done, why=progress.code)
            except Exception:  # noqa: BLE001, S110
                pass
        self._told()

    def _fetch(self, repo: str, pack: Pack, stop: threading.Event, progress: Progress) -> None:
        assert self.folder is not None
        part = self.partial(pack.name)
        part.parent.mkdir(mode=0o700, exist_ok=True)
        if part.parent.is_symlink() or not part.parent.is_dir():
            raise HubError("The folder for unfinished downloads is not a plain folder: nothing was written.")
        if part.is_symlink():
            part.unlink()  # never written through: a link here is not ours
        digest = hashlib.sha256()
        have = part.stat().st_size if part.is_file() else 0
        if have > pack.size:
            part.unlink()
            have = 0
        if have:
            # What is already here is hashed again: the file's hash is over all of it.
            with part.open("rb") as old:
                while piece := old.read(PIECE):
                    if stop.is_set():
                        raise HubError("Stopped. What arrived is kept.")
                    digest.update(piece)
        progress.done, progress.state = have, "running"
        self._told()
        if have < pack.size:
            url = f"{self.site}/{repo}/resolve/main/{urllib.parse.quote(pack.name)}"
            try:
                answer = self._open(url, {"Range": f"bytes={have}-"} if have else None)
            except urllib.error.HTTPError as exc:
                raise HubError(f"The site refused the file ({exc.code}).") from None
            except OSError:
                raise HubError("The site did not answer. What arrived is kept.") from None
            self._answer = answer
            if stop.is_set():
                _hang_up(answer)
            with answer:
                if have and answer.status != 206:
                    # The site sent the whole file again: start over.
                    have, digest = 0, hashlib.sha256()
                    progress.done = 0
                elif not have and answer.status != 200:
                    raise HubError("The site sent something else than the file.")
                told, since, counted = time.monotonic(), time.monotonic(), have
                flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_APPEND if have else os.O_TRUNC)
                with os.fdopen(os.open(part, flags, 0o600), "ab" if have else "wb") as out:
                    while True:
                        if stop.is_set():
                            raise HubError("Stopped. What arrived is kept.")
                        try:
                            piece = answer.read1(NET_PIECE)
                        except (OSError, ValueError):
                            piece = b""  # hung up by a cancel, or the site went: said below
                        if stop.is_set():
                            raise HubError("Stopped. What arrived is kept.")
                        if not piece:
                            break
                        have += len(piece)
                        if have > pack.size:
                            out.close()
                            part.unlink(missing_ok=True)
                            progress.code = "too_large"
                            raise HubError("The file is larger than the site said: nothing was kept.")
                        out.write(piece)
                        digest.update(piece)
                        progress.done = have
                        now = time.monotonic()
                        if now - told >= TELL_EVERY_S:
                            progress.speed = (have - counted) / (now - since)
                            told, since, counted = now, now, have
                            self._told()
        if have != pack.size:
            raise HubError("The download broke off. What arrived is kept: Download goes on from there.")
        if digest.hexdigest() != pack.sha256:
            part.unlink(missing_ok=True)
            progress.code = "wrong_hash"
            raise HubError("The file is not the one the site lists (its SHA-256 differs): nothing was kept.")
        final = self.folder / pack.name
        part.chmod(0o644)
        try:
            os.link(part, final)  # refuses a name that is taken, where a move would write over it
        except FileExistsError:
            progress.code = "name_taken"
            raise HubError(f"A file named {pack.name} appeared in the models folder meanwhile. The checked download is kept under Unfinished: move that file away and download again, or discard it.") from None
        part.unlink()
        progress.state, progress.problem = "done", f"{pack.name} is in the models folder."


_machine: Machine | None = None  # looked at once: it does not change while the core runs


def this_machine() -> Machine:
    """This machine's memory and its first graphics card's, in megabytes; what cannot be read is left out."""
    global _machine  # noqa: PLW0603
    if _machine is None or not _machine.vram_mb or not _machine.ram_mb:
        _machine = _look()
    return _machine


def _look() -> Machine:
    from abel_core.tools import system  # noqa: PLC0415

    ram = vram = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii", errors="replace").splitlines():
            if line.startswith("MemTotal:") and line.split()[1].isdigit():
                ram = int(line.split()[1]) // 1024
    except OSError:
        pass
    try:
        cards = system._gpus()
        vram = round(cards[0]["memory_total_gb"] * 1024) if cards else None
    except Exception:  # noqa: BLE001
        vram = None
    return Machine(vram, ram)


def for_agent(agent: Any) -> Hub:
    """The one hub of this session (kept on the agent, like the direct chat)."""
    hub = getattr(agent, "_hub", None)
    audit = getattr(agent, "audit", None)
    folder = getattr(getattr(agent, "policy", None), "models_folder", None)
    if hub is None:
        hub = Hub(Path(folder) if folder else None, machine=this_machine)
        agent._hub = hub
    elif not hub.running():
        hub.folder = Path(folder) if folder else None
    if audit is not None:
        hub.log = audit.log
    return hub
