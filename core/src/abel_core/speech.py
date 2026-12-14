"""The online voice: an answer's text is sent to ElevenLabs, which sends back her voice.

This is text leaving the machine and it is billed by the character, so the rules of a cloud brain
apply, decided here in the core (the voice service only plays the file it is handed):

- only when the owner chose this voice (a setting whose choosing shows a card);
- never an answer from a conversation that read a local-only folder, and never one that carries
  something secret-shaped: those are said with the local voice instead;
- only the plain words (no code blocks, no addresses), at most the first ``MAX_SPOKEN`` characters;
- at most so many characters a month (a setting); past that, the local voice.

The key is read sealed, used for the one request, and is in no message, log or error.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import urllib.error
import urllib.request
import wave
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from abel_core.outgoing import find_secrets

API = "https://api.elevenlabs.io/v1"
KEY_NAME = "elevenlabs"  # stored with /brain key elevenlabs
MAX_SPOKEN = 600  # characters of one answer that are said online; the text itself is on screen
MAX_SOUND_BYTES = 12 * 1024 * 1024  # about four minutes at 24 kHz, 16 bit, one channel
RATE = 24000
TIMEOUT_S = 8.0  # longer than this and she says it with the local voice instead of keeping the answer waiting
_VOICE_ID = re.compile(r"^[A-Za-z0-9]{8,64}$")
_MODEL = re.compile(r"^[a-z0-9_]{3,40}$")
_CODE = re.compile(r"```.*?(```|\Z)", re.S)
_LINK = re.compile(r"https?://\S+")

Send = Callable[[str, dict[str, str], bytes, float], tuple[int, bytes]]


class SpeechError(Exception):
    def __init__(self, code: str, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.reason = reason  # the service's own short word for it, when it gave one (for the log)


def spoken_text(text: str) -> str:
    """What is said of an answer: its plain words. Code blocks are left out, an address is "the
    link", marks of bold and code go, and a long answer is cut at the end of a sentence."""
    words = _LINK.sub("the link", _CODE.sub(" ", text))
    words = " ".join(words.replace("**", "").replace("`", "").replace("#", "").split())
    words = words.replace("ABEL", "Abel")  # her name is written in capitals and said as a word, not spelled out
    if len(words) <= MAX_SPOKEN:
        return words
    cut = words[:MAX_SPOKEN]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end >= MAX_SPOKEN // 3 else cut.rsplit(" ", 1)[0]


def why_not(settings: dict[str, Any], *, text: str, spoken: bool, has_key: bool, local_only: bool, used: int) -> str | None:
    """Why this answer is NOT said with the online voice, or None when it may be. No I/O."""
    if settings.get("sound") != "elevenlabs":
        return "not_chosen"
    speak = settings.get("speak", "spoken")
    if not (speak == "all" or (speak == "spoken" and spoken)):
        return "not_wanted"
    if not _VOICE_ID.fullmatch(str(settings.get("eleven_voice") or "")):
        return "no_voice"
    if not has_key:
        return "no_key"
    if local_only:
        return "local_only"
    if find_secrets(text):
        return "secret"
    words = spoken_text(text)
    if not any(c.isalnum() for c in words):
        return "nothing_to_say"
    limit = settings.get("eleven_monthly_chars", 20000)
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or used + len(words) > limit:
        return "over_limit"
    return None


def _send(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, bytes]:
    """One HTTPS request; the answer's first ``MAX_SOUND_BYTES`` and no more. Redirects are not followed."""

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: Any, **kwargs: Any) -> None:
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(MAX_SOUND_BYTES + 1)
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read(4096)  # a refusal says why, in a few words
        except Exception:  # noqa: BLE001  (cut short, or closed: the status is what counts)
            return exc.code, b""


def _reason(body: bytes) -> str:
    """The service's short word for a refusal ("quota_exceeded", …), if its answer has one. Never its sentence."""
    try:
        detail = json.loads(body).get("detail")
    except (ValueError, AttributeError):
        return ""
    word = (detail.get("status") or detail.get("code")) if isinstance(detail, dict) else None
    return word if isinstance(word, str) and re.fullmatch(r"[a-z0-9_]{1,60}", word) else ""


def fetch(key: str, voice: str, model: str, text: str, *, send: Send = _send, timeout: float = TIMEOUT_S) -> bytes:
    """The speech for this text: raw sound (16 bit, one channel, 24 kHz). Raises ``SpeechError``."""
    if not _VOICE_ID.fullmatch(voice) or not _MODEL.fullmatch(model) or not text:
        raise SpeechError("bad_settings", "The online voice is not set up: its voice or model name is not usable.")
    url = f"{API}/text-to-speech/{voice}?output_format=pcm_{RATE}"
    body = json.dumps({"text": text, "model_id": model}).encode("utf-8")
    try:
        status, sound = send(url, {"xi-api-key": key, "Content-Type": "application/json"}, body, timeout)
    except (OSError, ValueError):
        raise SpeechError("unreachable", "The online voice could not be reached.") from None
    if status != 200:
        code, what = {401: ("bad_key", "its key was not accepted"), 402: ("payment", "the service asks for payment: this voice is not in your plan (on a free plan, voices from its library cannot be used with a key), or the plan's quota is used up"), 403: ("bad_key", "its key may not do this"),
                      422: ("refused", "it refused the text or the voice"), 429: ("busy", "it is busy")}.get(status, ("failed", f"it answered {status}"))  # fmt: skip
        raise SpeechError(code, f"The online voice did not work: {what}.", _reason(sound))
    if len(sound) < 480 or len(sound) > MAX_SOUND_BYTES or len(sound) % 2:
        raise SpeechError("failed", "The online voice sent back something that is not speech.")
    return sound


def save(sound: bytes, folder: Path) -> Path:
    """The sound as a WAV file of its own in the private speech folder (for the voice service to play)."""
    folder.mkdir(mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    path = folder / f"{secrets.token_hex(8)}.wav"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as raw, wave.open(raw, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(sound)
    return path


def month(now: datetime | None = None) -> str:
    return (now or datetime.now().astimezone()).strftime("%Y-%m")


class Usage:
    """How many characters went to the online voice this month: one small file, private."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def used(self, of: str | None = None) -> int:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            count = data.get("chars") if isinstance(data, dict) and data.get("month") == (of or month()) else 0
        except (OSError, ValueError):
            return 0
        return count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else 0

    def add(self, chars: int, of: str | None = None) -> None:
        of = of or month()
        text = json.dumps({"month": of, "chars": self.used(of) + max(0, int(chars))})
        temp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(temp, self.path)
