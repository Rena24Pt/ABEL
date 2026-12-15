"""A course's material: the owner's own files, read once and kept as sections.

A file reaches a course only by the owner's ``/course add``, and only through the permission engine:
a denied place is refused, and a file from a local-only folder marks the course local-only. A Markdown
or text file is cut at its headings, a PDF at its pages (``pdftotext``, as an argument list with a
time limit). An image is listed and not read. Nothing here talks to a model.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_FILES = 100  # in one course
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_CHARS = 8_000_000  # of text, in one course
MAX_PAGES = 3000
MAX_HEADING = 160
PDF_SECONDS = 90
TEXT_KINDS = {".md": "markdown", ".markdown": "markdown", ".txt": "text"}
IMAGE_KINDS = (".png", ".jpg", ".jpeg", ".webp")

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_MARKS = re.compile(r"[*_`\[\]]")


class MaterialError(RuntimeError):
    """``code``: not_found, denied, not_usable, too_large, no_text, tool_missing, too_many, too_much."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Section:
    level: int  # a heading's level (1 to 6); 0 for what stands before the first heading, and for a page
    heading: str  # "" before the first heading; "page 12" in a PDF
    text: str  # with its heading line


@dataclass(frozen=True)
class Read:
    name: str  # as the course knows it: the path below the folder that was added, or the file's name
    kind: str  # markdown, text, pdf, image
    sections: tuple[Section, ...]
    local_only: bool
    source: str = ""  # where it was read from, so that the owner can open it again; never sent to a brain

    @property
    def chars(self) -> int:
        return sum(len(section.text) for section in self.sections)


def plain_heading(text: str) -> str:
    """A heading as it is compared: without its marks, in lower case, single spaces. The model writes
    "## **Name**" for what the outline lists as "Name"."""
    text = re.sub(r"^\s*#+\s*", "", text)
    return " ".join(_MARKS.sub("", text).split()).casefold()


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in text if c in "\n\t" or (ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F))


def by_headings(text: str) -> tuple[Section, ...]:
    """Markdown cut at its headings; a ``#`` line inside a code fence is not one."""
    sections: list[Section] = []
    level, heading, lines, fenced = 0, "", [], False
    for line in _clean(text).split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        found = None if fenced else _HEADING.match(line)
        if found:
            if lines and (heading or "".join(lines).strip()):
                sections.append(Section(level, heading, "\n".join(lines).strip("\n")))
            level, heading, lines = len(found.group(1)), " ".join(_MARKS.sub("", found.group(2)).split())[:MAX_HEADING], [line]
        else:
            lines.append(line)
    if lines and (heading or "".join(lines).strip()):
        sections.append(Section(level, heading, "\n".join(lines).strip("\n")))
    return tuple(sections)


def by_pages(raw: str) -> tuple[Section, ...]:
    """What ``pdftotext`` wrote, cut at its page breaks."""
    pages = raw.split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return tuple(Section(0, f"page {number}", _clean(page).strip("\n")) for number, page in enumerate(pages[:MAX_PAGES], start=1))


def _pdf_text(path: Path, run: Any) -> str:
    try:
        done = run(["pdftotext", "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=PDF_SECONDS, check=False, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise MaterialError("tool_missing", "Reading a PDF needs pdftotext (the poppler package), which is not installed.") from None
    except subprocess.TimeoutExpired:
        raise MaterialError("not_usable", f"{path.name} took too long to read.") from None
    if done.returncode != 0:
        raise MaterialError("not_usable", f"{path.name} could not be read as a PDF.")
    return done.stdout.decode("utf-8", errors="replace")


def read_file(policy: Any, path: Path, name: str, run: Any = subprocess.run) -> Read:
    """One file as the course keeps it. ``path`` goes through the permission engine here."""
    from abel_core.permissions import PathDenied  # noqa: PLC0415

    try:
        real = policy.check_read(path)
    except PathDenied as exc:
        if exc.code == "denied_path":
            raise MaterialError("denied", f"{Path(path).name} is in a private place: it is not read.") from None
        raise MaterialError("denied", f"{Path(path).name} is outside the folders I may read.") from None
    try:
        if not real.is_file():
            raise MaterialError("not_found", f"There is no file {Path(path).name}.")
        size = real.stat().st_size
    except OSError:
        raise MaterialError("not_found", f"{Path(path).name} could not be read.") from None
    suffix = real.suffix.lower()
    local = bool(policy.is_local_only(real))
    if suffix in IMAGE_KINDS:
        return Read(name, "image", (), local, str(real))
    if suffix not in TEXT_KINDS and suffix != ".pdf":
        raise MaterialError("not_usable", f"{real.name} is not a PDF, Markdown, text or picture file.")
    if size > MAX_FILE_BYTES:
        raise MaterialError("too_large", f"{real.name} is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    if suffix == ".pdf":
        sections = by_pages(_pdf_text(real, run))
        if sum(len(section.text.strip()) for section in sections) < 200:
            raise MaterialError("no_text", f"{real.name} has no text in it (a scan?): it cannot be used.")
        return Read(name, "pdf", sections, local, str(real))
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise MaterialError("not_found", f"{real.name} could not be read.") from None
    if b"\x00" in raw[:4096]:
        raise MaterialError("not_usable", f"{real.name} is not a text file.")
    text = raw.decode("utf-8", errors="replace")
    sections = by_headings(text) if TEXT_KINDS[suffix] == "markdown" else ((Section(0, "", _clean(text).strip("\n")),) if text.strip() else ())
    if not sections:
        raise MaterialError("no_text", f"{real.name} is empty.")
    return Read(name, TEXT_KINDS[suffix], sections, local, str(real))


def usable(path: Path) -> bool:
    return path.suffix.lower() in TEXT_KINDS or path.suffix.lower() == ".pdf" or path.suffix.lower() in IMAGE_KINDS


def gather(policy: Any, place: str | Path, room: int = MAX_FILES, run: Any = subprocess.run) -> tuple[list[Read], list[str]]:
    """The file at ``place``, or every usable file of that folder (links are not followed), read.
    Returns what was read and one line for each file that was left out."""
    from abel_core.permissions import PathDenied  # noqa: PLC0415

    try:
        root = policy.check_read(place)
    except PathDenied as exc:
        raise MaterialError("denied", "That is in a private place: it is not read." if exc.code == "denied_path" else "That is outside the folders I may read.") from None
    if root.is_file():
        return [read_file(policy, root, root.name, run)], []
    if not root.is_dir():
        raise MaterialError("not_found", "There is no file or folder there.")
    found: list[Path] = []
    for folder, folders, names in os.walk(root, followlinks=False):
        folders[:] = sorted(name for name in folders if not name.startswith("."))
        found += [Path(folder) / name for name in sorted(names) if not name.startswith(".") and usable(Path(name))]
        if len(found) > 5000:
            break
    if not found:
        raise MaterialError("not_found", "That folder has no PDF, Markdown, text or picture file.")
    if len(found) > room:
        raise MaterialError("too_many", f"That folder has {len(found)} usable files; a course takes {MAX_FILES} ({room} more here). Add a smaller folder.")
    reads, left = [], []
    for path in found:
        if path.is_symlink():
            left.append(f"{path.name}: a link, not followed")
            continue
        try:
            reads.append(read_file(policy, path, str(path.relative_to(root)), run))
        except MaterialError as exc:
            left.append(str(exc))
    return reads, left
