"""Images the user gives her to look at: pasted into the chat, or named as a file.

An image is sent to the brain that is answering, so:

- only what really is a PNG, JPEG or WebP image (by its first bytes, whatever it is called), of at
  most ``MAX_BYTES``, at most ``MAX_IMAGES`` at a time;
- a file is read through the permission engine like any file she reads (the private places are
  refused), and one from a local-only folder cannot go to a brain on another machine unless that
  brain's profile opens those folders;
- nothing here decides whether the user is asked first: the agent does that, by the brain's profile.

A pasted image comes from the avatar in parts (one protocol line carries about 48 KB); ``Pending``
puts them together and checks the whole.
"""

from __future__ import annotations

import base64
import binascii
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from abel_core.permissions import PathDenied, Policy

MAX_BYTES = 5 * 1024 * 1024
MAX_IMAGES = 4
MAX_OPEN_PASTES = 2  # pastes still arriving at the same time
MAX_PART_CHARS = 64_000


class AttachError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Attachment:
    name: str
    mime: str
    data: bytes
    source: str = "pasted"  # "pasted", or the real path of the file it was read from
    local_only: bool = False  # read from a local-only folder

    def data_url(self) -> str:
        return f"data:{self.mime};base64,{base64.b64encode(self.data).decode('ascii')}"


def _kind(data: bytes) -> str | None:
    if len(data) > 32 and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) > 32 and data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) > 32 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _clean(name: str) -> str:
    plain = "".join(c if c not in "\n\r\t" else " " for c in str(name))
    plain = "".join(c for c in plain if ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F)
    return " ".join(plain.split())[:80] or "image"


def check(data: bytes, name: str, *, source: str = "pasted", local_only: bool = False) -> Attachment:
    """These bytes as an image to send. Raises ``AttachError`` when they are not one, or too big."""
    if len(data) > MAX_BYTES:
        raise AttachError("too_big", f"That image is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    mime = _kind(data)
    if mime is None:
        raise AttachError("not_an_image", "That is not a PNG, JPEG or WebP image.")
    return Attachment(_clean(name), mime, bytes(data), source, local_only)


def from_path(policy: Policy, path: str) -> Attachment:
    """The image in this file, read as she reads any file: checked, opened without following a
    swapped link, and never more than the limit."""
    try:
        real = policy.check_read(path)
    except PathDenied as exc:
        raise AttachError(exc.code, str(exc)) from None
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOCTTY)
    except FileNotFoundError:
        raise AttachError("not_found", "That file does not exist.") from None
    except OSError:
        raise AttachError("no_access", "I could not open that file.") from None
    try:
        info = os.fstat(fd)
        import stat  # noqa: PLC0415

        if not stat.S_ISREG(info.st_mode):
            raise AttachError("not_an_image", "That is not an image file.")
        if info.st_size > MAX_BYTES:
            raise AttachError("too_big", f"That image is larger than {MAX_BYTES // (1024 * 1024)} MB.")
        with os.fdopen(os.dup(fd), "rb") as handle:
            data = handle.read(MAX_BYTES + 1)
    finally:
        os.close(fd)
    return check(data, real.name, source=str(real), local_only=policy.is_local_only(real))


def may_leave(images: list[Attachment], *, opens_local_only: bool) -> str | None:
    """Why these may NOT go to a brain on another machine (a sentence for the user), or None."""
    kept = [image.name for image in images if image.local_only]
    if kept and not opens_local_only:
        return f"{', '.join(kept)} is in a local-only folder, and this brain is on another machine, so it stays here."
    return None


def as_content(text: str, images: list[Attachment]) -> Any:
    """What the user's turn is for the model: the words, or the words and the images."""
    if not images:
        return text
    return [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": image.data_url()}} for image in images]


class Pending:
    """Pasted images on their way in, part by part."""

    def __init__(self) -> None:
        self.open: dict[str, tuple[int, list[bytes], int]] = {}  # id -> (next part, the parts, bytes so far)

    def part(self, paste: str, index: int, last: bool, data: str) -> Attachment | None:
        """One part of a paste. The finished image when ``last``, else None. Raises ``AttachError``;
        a paste that goes wrong is dropped whole."""
        try:
            if len(data) > MAX_PART_CHARS:
                raise AttachError("bad_part", "That part of the image is too long.")
            try:
                piece = base64.b64decode(data, validate=True)
            except (binascii.Error, ValueError):
                raise AttachError("bad_part", "That part of the image could not be read.") from None
            want, parts, size = self.open.get(paste, (0, [], 0))
            if index != want:
                raise AttachError("bad_part", "The image arrived out of order.")
            if paste not in self.open and len(self.open) >= MAX_OPEN_PASTES:
                raise AttachError("too_many", "Too many images are arriving at once.")
            size += len(piece)
            if size > MAX_BYTES:
                raise AttachError("too_big", f"That image is larger than {MAX_BYTES // (1024 * 1024)} MB.")
            parts.append(piece)
            if not last:
                self.open[paste] = (want + 1, parts, size)
                return None
            self.open.pop(paste, None)
            return check(b"".join(parts), "pasted image")
        except AttachError:
            self.open.pop(paste, None)
            raise
