"""The core's side of the connection to the avatar: a Unix socket, one JSON object per line.

The avatar shows things and passes on what the user typed or clicked. It decides nothing:
every message it sends is validated here, and a confirmation is approved only by a
``confirm_response`` with the right id and a literal ``true``. The protocol is described in
``docs/ipc-protocol.md``.

Safety properties of the server:

- the socket lives in ``$XDG_RUNTIME_DIR`` (a per-user folder), is created with mode 600, and a
  connection from another user id is dropped (``SO_PEERCRED``);
- one avatar at a time; a second connection is told the core is busy;
- lines are limited in length; a bad message gets an error and never reaches the model;
- no avatar connected, a hang-up, a timeout or anything unexpected during a confirmation
  all mean "no".
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import math
import os
import shutil
import select
import socket
from abel_core.framing import reply_line
import stat
import subprocess
import struct
import threading
import time
import tomllib
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from abel_core import attachments, commands, desk_line, direct, keys, pages, persona, settings, speech
from abel_core import menus as command_menus
from abel_core.agents import resumable
from abel_core.brains import AGENT_KINDS
from abel_core.agent import Agent, AgentReply
from abel_core.confirm import DenyAll
from abel_core.desk import Desk
from abel_core.desk_store import DeskError
from abel_core.sessions import Sessions
from abel_core.terminal_stream import Line
from abel_core.tools.base import ConfirmRequest, PermissionLevel
from abel_core.text import sanitize
from abel_core.tools import system as system_tools

PROTOCOL = 29
MAX_TYPED_CHARS = 200  # how much typed text a suggestion request may carry
CONTEXT_SIZE_TTL_S = 30.0
MAX_LINE_BYTES = 64 * 1024
MAX_TEXT_CHARS = 4000  # the same limit as the dev terminal
DEFAULT_CONFIRM_TIMEOUT_S = 300.0
SOCKET_NAME = "abel.sock"
# A second socket for short messages from the user's own scripts ("the backup is done"), which the
# avatar shows. It takes one line per connection and nothing else: no question to a model, no tool.
NOTIFY_SOCKET_NAME = "abel-notify.sock"
MAX_NOTICE_CHARS = 500
MAX_NOTICE_TITLE_CHARS = 60
NOTICES_PER_MINUTE = 6  # more than that is a script gone wrong
NOTIFY_READ_TIMEOUT_S = 2.0
VOICE_SOCKET_NAME = "abel-voice.sock"  # the voice service's own socket: answers go there to be said aloud
MAX_HEARD_CHARS = 1000
VOICE_EVENTS_PER_MINUTE = 60
SESSION_EVENTS_PER_MINUTE = 120
PANEL_EVENTS_PER_MINUTE = 30
TERMS_PER_MINUTE = 10
FIRST_LINE_S = 1.0  # a connection beside the avatar's says at once what it is for
MAX_BESIDE = 8  # such connections: the desk's, and one for each terminal that is shown
STATUS_EVERY_S = 2.0  # how often a watching panel is told the brain, the model and the GPU memory
STATUS_MODEL_TTL_S = 10.0  # the model server is asked which model is loaded at most this often
LEVELS_AT_MOST_S = {"talk": 45.0, "meter": 330.0}  # a line of levels is dropped after this long, whoever sends it
LEVEL_WAIT_S = 2.0  # a line that sends nothing for this long is dropped
WORDS_GAP_S = 0.1  # and at most ten times a second the words made out so far
MAX_LIVE_CHARS = 200
LEVEL_GAP_S = 0.03  # at most about thirty levels a second reach the avatar
VOICE_ANSWER_TIMEOUT_S = 0.5  # the voice only has to say what it will do; an answer never waits longer for it
VOICE_TROUBLE_AFTER_S = 16.0  # after the answer's speech bubble has gone


class IpcError(Exception):
    """The IPC server cannot start."""


def runtime_dir() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isabs(runtime):
        # No fallback to a shared folder such as /tmp: another user could put a socket there first.
        raise IpcError("XDG_RUNTIME_DIR is not set, so there is no private place for the socket.")
    return Path(runtime)


def private_dir() -> Path:
    """Where the sockets are that can answer a card or type into a terminal (tmux's too). A coding agent is started with it hidden."""
    return runtime_dir() / "abel"


def default_socket_path() -> Path:
    return private_dir() / SOCKET_NAME


def default_notify_path() -> Path:
    """Not in the private folder: the agents' own hooks report here, and it can only show and report."""
    return runtime_dir() / NOTIFY_SOCKET_NAME


def default_voice_path() -> Path:
    return runtime_dir() / VOICE_SOCKET_NAME


def clean_notice(text: str) -> str:
    """A notice as it is shown: plain text, line breaks kept, nothing that controls a terminal."""
    kept = "".join(c for c in text if c == "\n" or (ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F))
    return "\n".join(line.rstrip() for line in kept.splitlines()).strip()


# --- messages from the avatar ------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _UserMessage(_Strict):
    type: Literal["user_message"]
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    spoken: bool = False  # said aloud (heard by the voice service): the answer may be said aloud too
    quoted: bool = False  # it holds text off a terminal's screen: not the user's own words


class _ConfirmResponse(_Strict):
    type: Literal["confirm_response"]
    id: str = Field(min_length=1, max_length=64)
    approved: Any = None  # kept as sent: only a literal true approves, and that is checked by identity


class _Reset(_Strict):
    type: Literal["reset"]


class _Command(_Strict):
    """One of ABEL's own commands ("/load ..."), typed in the chat box. Never sent to a model."""

    type: Literal["command"]
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    # The chat box can show choices: a command that still needs one is answered with a `menu`
    # instead of being run (see menus.py).
    menus: bool = False
    # A page's button numbers its command; the answer carries the number back (since version 25), so it
    # finds its page even when a typed command was still waiting for its own.
    ask: int | None = Field(default=None, ge=1, le=2**31 - 1)


class _Complete(_Strict):
    """What the user has typed so far; the core answers with suggestions."""

    type: Literal["complete"]
    text: str = Field(max_length=MAX_TYPED_CHARS)


class _Notify(_Strict):
    """A short message from one of the user's scripts, for the avatar to show. Never sent to a model."""

    type: Literal["notify"]
    text: str = Field(min_length=1, max_length=MAX_NOTICE_CHARS)
    title: str | None = Field(default=None, max_length=MAX_NOTICE_TITLE_CHARS)


class _Voice(_Strict):
    """What the voice service reports: it started or stopped listening or speaking, or it heard
    something. Like a notice, it comes over the notice socket and is passed to the avatar."""

    type: Literal["voice"]
    event: Literal["listening", "quiet", "heard", "speaking", "spoken"]
    text: str | None = Field(default=None, max_length=MAX_HEARD_CHARS)
    by: Literal["key", "wake"] | None = None  # what started the listening: the user's key, or her name


_YES_WORDS = frozenset({"yes", "yeah", "yep", "yes please", "yes do it", "do it", "go ahead", "confirm", "sure", "ok", "okay", "yes sir"})
_NO_WORDS = frozenset({"no", "nope", "no thanks", "no thank you", "cancel", "stop", "dont", "do not", "never mind", "nevermind"})


# Said to the model with a request that was spoken. The recogniser is small and the user's accent is
# not what it was trained on: without this a misheard name is taken literally ("iperland").
SPOKEN_NOTE = (
    "The user's message this time was SPOKEN and turned into text by a speech recogniser that mishears: a word may "
    "have been replaced by one that sounds alike (\"iperland\" for Hyprland, \"our\" for hour, \"right\" for write), "
    "and names of apps, files and tools suffer most. Read the message for what they most probably said, given this "
    "PC, its apps and the conversation, and act on that reading without remarking on the mistake. Only when two "
    "readings would lead to different actions, ask which one they meant."
)


def spoken_answer(text: str) -> bool | None:
    """Is what was heard a plain yes or a plain no? Only the whole utterance counts ("yes", "No.",
    "go ahead"): a sentence that merely contains the word is neither, and so is anything unclear."""
    words = "".join(c for c in text.lower() if c.isalnum() or c == " ")
    words = " ".join(words.split())
    return True if words in _YES_WORDS else False if words in _NO_WORDS else None


class _Machine:
    """How busy this machine is, for the readout: processor (since the last look), memory, graphics
    card. Read from /proc and one fixed ``nvidia-smi`` query; anything that cannot be had is left out."""

    def __init__(self) -> None:
        self._before: tuple[int, int] | None = None

    @staticmethod
    def _cpu_times(text: str) -> tuple[int, int] | None:
        """(busy, total) from the first line of /proc/stat."""
        words = text.split("\n", 1)[0].split()
        if len(words) < 5 or words[0] != "cpu" or not all(w.isdigit() for w in words[1:]):
            return None
        numbers = [int(w) for w in words[1:]]
        idle = numbers[3] + (numbers[4] if len(numbers) > 4 else 0)
        return sum(numbers) - idle, sum(numbers)

    @staticmethod
    def _memory(text: str) -> tuple[int, int] | None:
        """(used, total) megabytes from /proc/meminfo."""
        found = {}
        for line in text.splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable") and rest.split()[:1] and rest.split()[0].isdigit():
                found[key] = int(rest.split()[0])
        if len(found) != 2 or found["MemTotal"] <= 0:
            return None
        return (found["MemTotal"] - found["MemAvailable"]) // 1024, found["MemTotal"] // 1024

    def look(self, stat: str | None = None, meminfo: str | None = None, gpu: Callable[[], int | None] | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {}
        try:
            now = self._cpu_times(stat if stat is not None else Path("/proc/stat").read_text(encoding="ascii", errors="replace"))
            before, self._before = self._before, now
            if now is not None and before is not None and now[1] > before[1]:
                out["cpu_percent"] = max(0.0, min(100.0, 100.0 * (now[0] - before[0]) / (now[1] - before[1])))
            memory = self._memory(meminfo if meminfo is not None else Path("/proc/meminfo").read_text(encoding="ascii", errors="replace"))
            if memory is not None:
                out["ram_used_mb"], out["ram_total_mb"] = memory
            load = (gpu or _gpu_percent)()
            if load is not None:
                out["gpu_percent"] = load
        except Exception:  # noqa: BLE001  (a readout that cannot be had is simply not shown)
            pass
        return out


def _gpu_percent() -> int | None:
    binary = shutil.which("nvidia-smi", path="/usr/bin:/bin")
    if not binary:
        return None
    try:
        done = subprocess.run([binary, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"], env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                              capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    word = done.stdout.strip().splitlines()[0].strip() if done.returncode == 0 and done.stdout.strip() else ""
    return int(word) if word.isascii() and word.isdigit() and int(word) <= 100 else None


def voice_service_pid() -> int | None:
    """The process that is the voice service right now (its user unit's main process), or None."""
    systemctl = shutil.which("systemctl", path="/usr/bin:/bin")
    if not systemctl:
        return None
    try:
        out = subprocess.run([systemctl, "--user", "show", "-p", "MainPID", "--value", "abel-voice.service"], capture_output=True, text=True,
                             timeout=2, check=False, env={"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR", "")}).stdout.strip()  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    return int(out) if out.isascii() and out.isdigit() and int(out) > 1 else None


class _SessionEvent(_Strict):
    """A coding agent somewhere on this PC reports its state (see sessions.py): a state and a project
    name, nothing of what it is working on."""

    type: Literal["session"]
    launch: str = Field(default="", pattern=r"^[a-f0-9]{32}\z")
    source: Literal["claude-code", "codex", "antigravity"]
    event: Literal["started", "working", "waiting", "done", "error", "gone", "stopped"]
    id: str = Field(min_length=1, max_length=80)
    project: str | None = Field(default=None, max_length=200)
    terminal: str | None = Field(default=None, pattern=r"^t[1-9][0-9]{0,8}\z")  # one of ABEL's, when it runs in one
    agent: str | None = Field(default=None, pattern=r"^(t[1-9][0-9]{0,8}|pid:([2-9]|[1-9][0-9]{1,9}))\z")  # its marker (markers.py)

    @model_validator(mode="after")
    def supported_report(self):
        if self.source == "antigravity":
            if self.event in ("waiting", "gone") or not resumable(self.id):
                raise ValueError("Unsupported Antigravity report")
        elif self.event in ("started", "stopped"):
            raise ValueError("Unsupported session event for this provider")
        return self


class _SettingsGet(_Strict):
    """The control panel asks what the settings are."""

    type: Literal["settings_get"]


class _Direct(_Strict):
    """A line for the direct chat (see direct.py): to the local model as it is, nothing added."""

    type: Literal["direct_message"]
    text: str = Field(min_length=1, max_length=8000)


class _PageGet(_Strict):
    """The panel asks for one of its pages (see pages.py). Reading only."""

    type: Literal["page_get"]
    page: str = Field(max_length=40)
    filter: str = Field(default="", max_length=100)


class _TeachGet(_Strict):
    """The teaching workspace asks how its courses stand. Reading only."""

    type: Literal["teach_get"]


class _MapGet(_Strict):
    """The knowledge map asks for every course's steps and records. Reading only."""

    type: Literal["map_get"]


class _TeachAnswer(_Strict):
    """The owner's answer in a course session (or "I don't know"): text of theirs, so never a command line."""

    type: Literal["teach_answer"]
    text: Annotated[str, Field(max_length=8000)] = ""
    dont_know: bool = False


class _TeachNew(_Strict):
    """The new-course dialog: a course made in one step (see course_view.create). The places are read
    through the permission engine like a typed path."""

    type: Literal["teach_new"]
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=2000)
    language: Literal["en", "pt"] = "en"
    paths: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(default_factory=list, max_length=40)
    plan: bool = True


class _QuickGet(_Strict):
    """The chat asks which quick actions to offer right now (menus.quick). Reading only."""

    type: Literal["quick_get"]


class _SettingsSet(_Strict):
    """The user changes one setting (see settings.py). The core decides whether it must ask first."""

    type: Literal["settings_set"]
    field: str = Field(min_length=1, max_length=200)
    value: bool | int | float | str | list[str] | None


class _KeySet(_Strict):
    """An API key the user typed into the avatar's masked field. Stored sealed; never echoed, never logged."""

    type: Literal["key_set"]
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    value: str = Field(min_length=1, max_length=512, repr=False)

    @field_validator("value")
    @classmethod
    def _one_plain_line(cls, value: str) -> str:
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("a key is one line of plain characters")  # the value itself is never put in a message
        return value


class _Panel(_Strict):
    """``abel panel``: open, close or toggle the avatar's panel. Passed on to the avatar, which decides nothing else."""

    type: Literal["panel"]
    action: Literal["toggle", "open", "close"]


class _Overlay(_Strict):
    """``abel show`` / ``abel chat`` / ``abel app``: show or hide her overlay, open her chat line, or open and leave her window. Passed on to the avatar."""

    type: Literal["overlay"]
    action: Literal["toggle", "show", "hide", "chat", "app"]


class _Term(_Strict):
    """``abel term``: a shell in this folder. It takes no command: whoever may send this can run programs anyway."""

    type: Literal["term"]
    folder: str = Field(max_length=4096)


class _AgentsScreen(_Strict):
    """``abel screen``: the agents' screen, started if need be. ``agent``: the marker of an agent started outside ABEL."""

    type: Literal["agents_screen"]
    agent: str = Field(default="", pattern=r"^(pid:[1-9][0-9]{0,9})?\z")


class _AttachPart(_Strict):
    """One part of an image the user pasted into the chat (see attachments.py)."""

    type: Literal["attach_part"]
    id: str = Field(pattern=r"^[a-z0-9]{1,16}$")
    index: int = Field(ge=0, le=1000)
    last: bool
    data: str = Field(max_length=64_000)


class _Levels(_Strict):
    """The first line of a line of levels from the voice service: how loud the microphone is, as a
    place on a meter (0 to 1), one number per line from then on. ``talk``: a request is being
    listened to; ``meter``: the settings page shows its meter. Passed to the avatar, never logged.
    On a ``talk`` line a line may also be a JSON string: the words made out so far while the user
    speaks, shown in the listening pill and nowhere else."""

    type: Literal["voice_levels"]
    source: Literal["talk", "meter"]


class _Meter(_Strict):
    """The avatar shows the microphone's meter (or stopped showing it): the voice service is asked
    to send the levels meanwhile."""

    type: Literal["meter"]
    on: bool


class _Watch(_Strict):
    """The avatar's full panel is open (or closed again): send it the readouts meanwhile."""

    type: Literal["watch"]
    on: bool


_INCOMING = {"user_message": _UserMessage, "confirm_response": _ConfirmResponse, "reset": _Reset, "command": _Command,
             "complete": _Complete, "notify": _Notify, "voice": _Voice, "session": _SessionEvent, "term": _Term, "agents_screen": _AgentsScreen,
             "settings_get": _SettingsGet, "settings_set": _SettingsSet, "key_set": _KeySet,
             "panel": _Panel, "watch": _Watch, "page_get": _PageGet, "attach_part": _AttachPart, "overlay": _Overlay,
             "direct_message": _Direct, "quick_get": _QuickGet, "voice_levels": _Levels, "meter": _Meter,
             "teach_get": _TeachGet, "map_get": _MapGet, "teach_new": _TeachNew, "teach_answer": _TeachAnswer}  # fmt: skip
# What only the avatar's own connection may send; the notice socket refuses these.
_MAIN_ONLY = (_SettingsGet, _SettingsSet, _KeySet, _PageGet, _AttachPart, _Direct, _QuickGet, _Meter, _TeachGet, _TeachNew, _TeachAnswer, _MapGet)


def _parse(line: bytes) -> _Strict | None:
    """The message in this line, or None when it is not one the core accepts."""
    try:
        data = json.loads(line.decode("utf-8"))
        return _INCOMING[data["type"]].model_validate(data)
    except (UnicodeDecodeError, ValueError, KeyError, TypeError, RecursionError, ValidationError):
        return None


# --- one connection ----------------------------------------------------------------------


class _TooLong(Exception):
    pass


SEND_TIMEOUT_S = 10.0  # a write that cannot go out in this long is dropped: the avatar is stuck or gone


class _Link:
    """Line-based reading and writing on one connection."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buffer = b""
        self._write_lock = threading.Lock()
        self.state = ""  # the last work state sent (not the voice's listening or speaking), as the avatar was told
        self.asking: tuple[int, int] | None = None  # (thread, number): the numbered command that thread is answering
        # One timeout for the socket, set once: the reader waits with select, so a writer on another thread never gets its deadline.
        sock.settimeout(SEND_TIMEOUT_S)

    def read_line(self, timeout: float | None) -> bytes | None:
        """The next line; None when the other side hung up. Raises ``TimeoutError`` or ``_TooLong``."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while b"\n" not in self._buffer:
            if len(self._buffer) > MAX_LINE_BYTES:
                raise _TooLong
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise TimeoutError
            try:
                waiting = select.poll()  # not select(): it fails on a descriptor above 1023
                waiting.register(self._sock, select.POLLIN)
                if not waiting.poll(None if remaining is None else math.ceil(remaining * 1000)):
                    raise TimeoutError
                chunk = self._sock.recv(65536)
            except TimeoutError:
                if remaining is None:
                    continue  # readable, then nothing came within the socket's own timeout: wait on
                raise
            except (OSError, ValueError):
                return None
            if not chunk:
                return None
            self._buffer += chunk
        line, _, self._buffer = self._buffer.partition(b"\n")
        if len(line) > MAX_LINE_BYTES:
            raise _TooLong
        return line

    def handed_over(self) -> Line:
        """The same connection for the desk or a terminal, with what was read of it already. This one is not used after it."""
        return Line(self._sock, self._buffer)

    def send(self, message: dict[str, Any]) -> None:
        asking = self.asking
        if asking is not None and asking[0] == threading.get_ident() and message.get("type") in ("command_result", "error"):
            message = {**message, "ask": asking[1]}
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        if len(data) > 8 * 1024 * 1024:
            replacement = _error("too_large", "Reply exceeds 8 MiB.")
            if "ask" in message:
                replacement["ask"] = message["ask"]
            data = (json.dumps(replacement) + "\n").encode()
        if message.get("type") == "state" and message.get("value") not in ("listening", "speaking"):
            self.state = str(message.get("value", ""))  # her work's state: the voice's own come and go over it
        with self._write_lock:
            try:
                self._sock.sendall(data)
            except OSError:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


class _IpcConfirmer:
    """Asks the avatar. Anything but a matching ``confirm_response`` with a literal true is a no."""

    def __init__(self, link: _Link, timeout_s: float, watching: Callable[[_Link, bool], None] | None = None,
                 page: Callable[[_Link, _PageGet], None] | None = None,
                 quick: Callable[[_Link], None] | None = None, meter: Callable[[bool], None] | None = None) -> None:  # fmt: skip
        self._meter = meter  # and the microphone's meter may be closed
        self._link = link
        self._timeout_s = timeout_s
        self._watching = watching  # the panel may start or stop watching while a card is open
        self._page = page  # and a page may be looked at: reading changes nothing
        self._quick = quick  # the quick actions too

    def confirm(self, request: ConfirmRequest) -> bool:
        self._link.send({"type": "state", "value": "confirm_request"})
        self._link.send({
            "type": "confirm_request", "id": request.id, "action": request.action, "level": request.level.value,
            "summary": request.summary, "details": [[label, value] for label, value in request.details],
        })  # fmt: skip
        approved = self._wait(request.id)
        self._link.send({"type": "state", "value": "thinking"})
        return approved

    def _wait(self, request_id: str) -> bool:
        asking, self._link.asking = self._link.asking, None  # what is refused meanwhile is not the waiting command's answer
        try:
            return self._wait_for(request_id)
        finally:
            self._link.asking = asking

    def _wait_for(self, request_id: str) -> bool:
        deadline = time.monotonic() + self._timeout_s
        while True:
            try:
                line = self._link.read_line(max(deadline - time.monotonic(), 0.0))
            except (TimeoutError, _TooLong):
                return False
            if line is None:
                return False
            message = _parse(line)
            if isinstance(message, _ConfirmResponse) and message.id == request_id:
                return message.approved is True
            if isinstance(message, _Watch) and self._watching is not None:
                self._watching(self._link, message.on)  # the panel's size changed: no question, nothing to refuse
            elif isinstance(message, _PageGet) and self._page is not None:
                self._page(self._link, message)
            elif isinstance(message, _QuickGet) and self._quick is not None:
                self._quick(self._link)
            elif isinstance(message, _Meter) and self._meter is not None:
                self._meter(message.on)
            elif isinstance(message, _ConfirmResponse):
                self._link.send(_error("nothing_to_confirm", "That is not the confirmation that is open."))
            elif message is None:
                self._link.send(_error("bad_message", "That message is not valid."))
            else:  # a new question or a reset while a confirmation is open: dropped, never queued
                named = {"field": message.field} if isinstance(message, _SettingsSet) else {}
                if isinstance(message, _Command) and message.ask is not None:
                    named["ask"] = message.ask
                self._link.send(_error("waiting_for_confirmation", "Answer the open confirmation first.", **named))


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"type": "error", "code": code, "message": message, **extra}


# --- the server ----------------------------------------------------------------------------


def _logged_value(value: Any, most: int = 200) -> Any:
    """A setting's value as the log keeps it: whole when short, cut to ``most`` characters when long."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return value if len(text) <= most else text[:most] + "… (cut)"


def _carry_brain(old: Any, new: Any) -> bool:
    """After a settings change: she goes on with the brain she was thinking with (a folder's, or her rest stand-in), when
    the new settings still have it and it needs no new yes. False: the new agent stays on its default brain."""
    if old.brain is None or new.brain is None or old.brain.name == new.brain.name:
        return True
    if getattr(new, "session", None) is None:
        return False
    name = old.brain.name
    if getattr(old, "session", None) is not None:
        new.session._asked |= old.session._asked  # the yeses of this run of ABEL still hold
        if name == old.session.default_brain():
            return False  # she was on the default: the new settings say which that is now
        if name == old.session.stand_in():
            name = new.session.stand_in() or name  # resting: on the stand-in the new settings name
            if name == new.brain.name:
                return True
    try:
        brain = new.session._chat_brain(name)
        remote = brain.location != "local"
        if remote and new.session._must_ask(brain):
            return False
        new.session.switch(new, brain.name, asked=remote)
    except Exception:  # noqa: BLE001  (gone from the settings, or its key: the default brain answers)
        return False
    return True


class IpcServer:
    def __init__(
        self,
        agent: Agent,
        path: Path,
        *,
        confirm_timeout_s: float = DEFAULT_CONFIRM_TIMEOUT_S,
        allowed_uid: int | None = None,
        notify_path: Path | None = None,
        voice_path: Path | None = None,
        files: settings.Files | None = None,
        rebuild: Callable[[], Agent] | None = None,
        status: Callable[[], dict] | None = None,
        desk: Desk | None = None,
        avatar_check: Callable[[int], bool] | None = None,
        observer: desk_line.Observer | None = None,
    ) -> None:
        if observer is not None and avatar_check is None:
            raise ValueError("A pilot observer requires avatar executable validation.")
        self.avatar_check = avatar_check
        self.observer = observer
        self.desk = desk  # the owner's projects and terminals; None: this core has none
        if desk is not None:
            desk.host = lambda: self.agent  # looked up each time: changed settings make a new one
        self._beside: set[socket.socket] = set()  # the connections beside the avatar's
        self._term_times: list[float] = []
        # Where the readouts of a watching panel come from (tests give their own).
        self._status_source = status if status is not None else self._look
        self._watch: threading.Event | None = None  # set to end the readouts that are being sent
        self._status_model: tuple[float, str | None] = (0.0, None)
        self._panel_times: list[float] = []
        self.agent = agent
        # Where the settings live, and how a new agent is made from them after one changed. Without
        # the files, settings cannot be read or changed from the avatar.
        self.files, self.rebuild = files, rebuild
        self.path = Path(path)
        self.notify_path = Path(notify_path) if notify_path is not None else None
        self._notify_listener: socket.socket | None = None
        self._avatar: _Link | None = None  # the connected avatar, for notices
        self.voice_path = Path(voice_path) if voice_path is not None else None
        self._voice_times: list[float] = []
        self._level_lines: set[str] = set()  # the kinds of level line that are open now: one of each at most
        self._metering = False  # the avatar asked for the microphone's meter
        self.sessions = Sessions()  # coding agents at work elsewhere on this PC, as they report themselves
        self._session_times: list[float] = []
        self._notice_times: list[float] = []
        self._notice_lock = threading.Lock()
        self._before_rest: str | None = None  # the brain she had before a chat brain stood in for her rest
        agent.rest.on_change = self._rest_changed
        agent.about = self._about
        self._spoken_now = False
        self.confirm_timeout_s = confirm_timeout_s
        self._brain_told: dict[str, Any] | None = None  # the last brain message the avatar was sent
        self._pulse = 0  # which answer's words are being counted out
        self._machine = _Machine()  # processor, memory and graphics load, for the overlay's readout
        self._attached: list[attachments.Attachment] = []  # images waiting for the user's next message
        self._pastes = attachments.Pending()
        self._voice_told: set[str] = set()  # kinds of trouble with the online voice already told
        self.voice_pid: Callable[[], int | None] = voice_service_pid  # who is believed about a spoken yes
        self.allowed_uid = os.geteuid() if allowed_uid is None else allowed_uid
        self._listener: socket.socket | None = None
        self._avatar_pid = None
        self._active = threading.Lock()  # held while an avatar is connected
        self._current: socket.socket | None = None
        self._closed = False
        self._context_size: tuple[float, int | None] = (0.0, None)  # (when it was asked, the answer)

    def start(self) -> None:
        """Create the socket. Raises ``IpcError`` when the path is taken or is not ours to replace."""
        folder = self.path.parent
        try:
            folder.mkdir(mode=0o700, exist_ok=True)
            info = os.lstat(folder)
        except OSError as exc:
            raise IpcError(f"Cannot create the folder {folder}: {exc}") from exc
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise IpcError(f"{folder} is not a folder of yours; it was left alone.")
        if folder.name == "abel":
            folder.chmod(0o700)
        self._listener = self._bind(self.path)
        if self.notify_path is not None:
            try:
                self._notify_listener = self._bind(self.notify_path)
            except IpcError:
                self.close()
                raise
            threading.Thread(target=self._serve_notices, daemon=True).start()
        self.agent.confirmer = DenyAll()  # until an avatar connects there is nobody to ask

    def _bind(self, path: Path) -> socket.socket:
        self._clear_stale(path)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)  # the socket file is born with mode 600
        try:
            listener.bind(str(path))
        except OSError as exc:
            listener.close()
            raise IpcError(f"Cannot create the socket {path}: {exc}") from exc
        finally:
            os.umask(old_umask)
        listener.listen(4)
        return listener

    @staticmethod
    def _clear_stale(path: Path) -> None:
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
            raise IpcError(f"{path} exists and is not a socket of yours; it was left alone.")
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(1)
        try:
            probe.connect(str(path))
        except (ConnectionRefusedError, FileNotFoundError):
            pass  # nobody listens: a leftover from a core that did not exit cleanly
        except OSError as exc:
            raise IpcError(f"Cannot tell whether {path} is in use: {exc}") from exc
        else:
            raise IpcError(f"ABEL is already running (something is listening on {path}).")
        finally:
            probe.close()
        os.unlink(path)

    # --- notices from the user's scripts -----------------------------------------------------

    def _serve_notices(self) -> None:
        listener = self._notify_listener
        while not self._closed and listener is not None:
            try:
                conn, _ = listener.accept()
            except OSError:
                break  # closed
            threading.Thread(target=self._handle_notice, args=(conn,), daemon=True).start()

    def _handle_notice(self, conn: socket.socket) -> None:
        """One connection, one line, one answer. The text goes to the avatar's screen and nowhere
        else: it is never shown to a model and can start nothing."""
        with conn:
            try:
                pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            except OSError:
                return
            if uid != self.allowed_uid:
                return  # another user: not a word
            link = _Link(conn)
            try:
                line = link.read_line(NOTIFY_READ_TIMEOUT_S)
            except (TimeoutError, _TooLong):
                link.send(_error("bad_message", "Send one line: a notify message."))
                return
            message = _parse(line) if line is not None else None
            if isinstance(message, _Voice):
                link.send(self._voice_event(message, pid))
                return
            if isinstance(message, _Levels):
                # While the voice service runs as its unit, only its own process is believed about the
                # microphone: another program of the user's could otherwise hold the line and show
                # words of its own in the pill. (No such unit running: a voice service started by hand.)
                service = self.voice_pid()
                if service is not None and pid != service:
                    link.send(_error("refused", "Only the voice service reports levels."))
                    return
                self._pass_levels(link, message.source)
                return
            if isinstance(message, _SessionEvent):
                link.send(self._session_event(message))
                return
            if isinstance(message, (_Panel, _Overlay)):
                link.send(self._panel_event(message))
                return
            if isinstance(message, _Term):
                link.send(self._term(message))
                return
            if isinstance(message, _AgentsScreen):
                link.send(self._agents_screen(message))
                return
            text = clean_notice(message.text) if isinstance(message, _Notify) else ""
            if not text:
                link.send(_error("bad_message", "That is not a notice I can show."))
                return
            title = clean_notice(message.title or "").replace("\n", " ") or None
            now = time.monotonic()
            with self._notice_lock:
                self._notice_times = [t for t in self._notice_times if now - t < 60.0]
                too_many = len(self._notice_times) >= NOTICES_PER_MINUTE
                if not too_many:
                    self._notice_times.append(now)
            if too_many:
                link.send(_error("too_many", f"More than {NOTICES_PER_MINUTE} notices in a minute: this one was dropped."))
                return
            avatar, shown = self._avatar, False
            if avatar is not None:
                try:
                    avatar.send({"type": "notice", "text": text, "title": title})
                    shown = True
                except OSError:
                    shown = False
            try:
                self.agent.audit.log("notice", chars=len(text), shown=shown)
            except Exception:  # noqa: BLE001  (a notice is not worth failing over the log)
                pass
            link.send({"type": "notify_done", "shown": shown})

    def serve_forever(self) -> None:
        assert self._listener is not None, "start() first"
        while not self._closed:
            try:
                conn, _ = self._listener.accept()
            except OSError:
                break  # closed
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for sock in (self._listener, self._notify_listener, self._current):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()
        for listener, path in ((self._listener, self.path), (self._notify_listener, self.notify_path)):
            if listener is not None and path is not None:
                try:
                    if stat.S_ISSOCK(os.lstat(path).st_mode):
                        os.unlink(path)
                except OSError:
                    pass

    # --- one avatar ------------------------------------------------------------------------

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            try:
                pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            except OSError:
                return
            if uid != self.allowed_uid or (self.avatar_check and not self.avatar_check(pid)):
                return
            link = _Link(conn)
            if not self._active.acquire(blocking=False):
                primary = self._avatar
                if pid != self._avatar_pid or primary is None:
                    link.send(_error("busy", "Another avatar is already connected."))
                    return
                self._second(conn, link, primary)
                return
            try:
                self._avatar_pid = pid
                self._current = conn
                self._avatar = link
                self._brain_told = None  # a new avatar knows nothing yet
                self.agent.audit.log("ipc_connect")
                self.agent.confirmer = _IpcConfirmer(link, self.confirm_timeout_s, self._watching, self._page, self._quick, self._meter)
                self._hub_tells(link)
                self._course_tells(link)
                self._converse(link)
            finally:
                self.agent.confirmer = DenyAll()
                self._hub_tells(None)
                self._course_tells(None)
                self._avatar_pid = None
                self._current = None
                with self._notice_lock:
                    self._avatar = None
                    beside = list(self._beside)
                for other in beside:  # what was opened beside her ends with her; the terminals go on
                    try:
                        other.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                self._watching(link, False)  # nobody is looking at the readouts any more
                self._meter(False)  # nor at the microphone's meter
                try:
                    self.agent.audit.log("ipc_disconnect")
                except Exception:  # an unwritable audit log must not keep the lock held
                    pass
                self._active.release()

    def _second(self, conn: socket.socket, link: _Link, primary: _Link) -> None:
        """A connection beside the avatar's: the desk, or one terminal. Its first line says which; any
        other, or none, is a second avatar."""
        try:
            first = link.read_line(FIRST_LINE_S)
        except (TimeoutError, _TooLong):
            first = None
        asked = desk_line.parse(first) if first is not None else None
        with self._notice_lock:
            room = asked is not None and self._avatar is primary and len(self._beside) < MAX_BESIDE
            if room:
                self._beside.add(conn)
        if not room:
            link.send(_error("busy", "Another avatar is already connected."))
            return
        try:
            line = link.handed_over()
            if isinstance(asked, desk_line.RunObserve):
                desk_line.watch_run(self.observer, line, asked)
            elif self.desk is None:
                line.send(desk_line.error("unavailable", "This core has no terminals.", asked))
            elif isinstance(asked, desk_line.WorkspaceStream):
                from abel_core.bridge import watch
                watch(self.desk, conn, asked.capture, asked.control)
            elif isinstance(asked, desk_line.StreamOpen):
                desk_line.show(self.desk, line, asked)
            else:
                desk_line.DeskLine(self.desk, line).run(asked)
        except OSError:
            pass  # it has gone
        finally:
            with self._notice_lock:
                self._beside.discard(conn)

    def _term(self, message: _Term) -> dict[str, Any]:
        """``abel term``: start a shell there and say how to attach to it."""
        if self.desk is None:
            return _error("unavailable", "This core has no terminals.")
        now = time.monotonic()
        with self._notice_lock:
            self._term_times = [t for t in self._term_times if now - t < 60.0]
            if len(self._term_times) >= TERMS_PER_MINUTE:
                return _error("too_many", "Too many terminals in a minute: this one was not started.")
            self._term_times.append(now)
        try:
            name = self.desk.terminal_in(message.folder).name
        except DeskError as exc:
            return _error(exc.code, str(exc))
        except Exception:  # noqa: BLE001  (an unwritable log, say)
            return _error("failed", "That did not work: see the core's log.")
        return {"type": "term_ready", "terminal": name, "attach": self.desk.attach_argv(name)}

    def _agents_screen(self, message: _AgentsScreen) -> dict[str, Any]:
        """The agents' screen's settings; empty ones when it cannot run, so that an agent's windows fail instead of showing."""
        if self.desk is None or self.desk.screen is None:
            return _error("unavailable", "This core has no agents' screen.")
        try:
            env = self.desk.screen.need(message.agent)
        except DeskError:
            env = {"WAYLAND_DISPLAY": "", "DISPLAY": "", "SWAYSOCK": ""}
        return {"type": "agents_screen", "env": env}

    def _converse(self, link: _Link) -> None:
        link.send({
            "type": "hello", "protocol": PROTOCOL, "state": self._at_ease(),
            "commands": [{"name": name, "usage": usage, "help": what} for name, usage, what in commands.COMMANDS],
        })  # fmt: skip
        self._tell_brain(link)
        if self.sessions.line(time.monotonic()):
            link.send(self._sessions_status(time.monotonic()))  # who is at work elsewhere right now
        while not self._closed:
            try:
                line = link.read_line(None)
            except _TooLong:
                link.send(_error("line_too_long", "That message is too long."))
                return
            if line is None:
                return
            message = _parse(line)
            if message is None or isinstance(message, (_Notify, _Voice, _SessionEvent, _Levels, _Term, _AgentsScreen)):  # those have a socket of their own
                link.send(_error("bad_message", "That message is not valid."))
                if message is None and desk_line.parse(line) is not None:
                    return  # the desk or a terminal, back before her after a restart: it must not hold her place
            elif isinstance(message, _ConfirmResponse):
                link.send(_error("nothing_to_confirm", "There is no open confirmation."))
            elif isinstance(message, _Reset):
                self.agent.new_conversation()
                link.send({"type": "reset_done"})
                self._tell_brain(link)
            elif isinstance(message, _Complete):
                try:
                    items = commands.complete(self.agent, message.text)
                except Exception:  # suggestions are a convenience: never worth an error
                    items = []
                link.send({"type": "completions", "for": message.text, "items": items})
            elif isinstance(message, (_Panel, _Overlay)):
                link.send(_error("bad_message", "That message is not valid."))  # it comes over the notice socket
            elif isinstance(message, _Watch):
                self._watching(link, message.on)
            elif isinstance(message, _Meter):
                self._meter(message.on)
            elif isinstance(message, _PageGet):
                self._page(link, message)
            elif isinstance(message, _QuickGet):
                self._quick(link)
            elif isinstance(message, (_TeachGet, _TeachNew, _TeachAnswer)):
                self._teach(link, message)
            elif isinstance(message, _MapGet):
                self._map(link)
            elif isinstance(message, _AttachPart):
                self._attach_part(link, message)
            elif isinstance(message, _Direct):
                self._direct(link, message.text)
            elif isinstance(message, _MAIN_ONLY):
                self._settings(link, message)
            elif isinstance(message, _Command):
                link.asking = None if message.ask is None else (threading.get_ident(), message.ask)
                try:
                    self._command(link, message.text.strip(), menus=message.menus)
                finally:
                    link.asking = None
            else:
                self._answer(link, message.text, spoken=message.spoken, quoted=message.quoted)
            self._tell_brain(link)  # a command may have changed the brain: her colour follows
            if self.agent.chat_stopped:
                # Saving a chat had to stop (the file of saved chats failed): said once, and the talk goes on.
                link.send({"type": "notice", "text": self.agent.chat_stopped, "title": "Saved chats"})
                self.agent.chat_stopped = None

    def _command(self, link: _Link, line: str, menus: bool = False) -> None:
        if menus:
            try:
                menu = command_menus.menu(self.agent, line)
            except Exception:  # a menu is a convenience: without one the command simply runs
                menu = None
            if menu is not None:
                link.send(command_menus.as_message(menu, line))
                return
        if line in ("/reset", "/clear"):
            self._attached = []
            self.agent.new_conversation()
            link.send({"type": "reset_done"})
            self._tell_brain(link)  # after a folder's brain, she may be back on the one before
            return
        if line == "/voice test":
            # Her voice as it is set, on a sentence of ours. With the online voice chosen it is that one
            # (counted against the month like an answer); otherwise what the voice service is set to.
            words = "This is how I sound."
            said = None if self.voice_path is None else (self._speak_online(words, True) or self._ask_voice({"type": "speak", "text": words, "force": True}))
            heard = isinstance(said, dict) and said.get("ok") is not False
            link.send({"type": "command_result", "text": "That is how I sound." if heard else "The voice service is not answering, so there is nothing to hear."})
            return
        if line == "/attach" or line.startswith("/attach "):
            self._attach_command(link, line[len("/attach"):].strip())
            return
        if self.files is not None and line.split()[:2] in (["/brain", "add"], ["/brain", "remove"]) and len(line.split()) > 2:
            self._brain_change(link, line)
            return
        if line == "/cloud" or line.startswith("/cloud "):
            options = commands.parse_cloud_command(line)
            if options is None:
                link.send({"type": "command_result", "text": commands.CLOUD_USAGE})
                return
            task = options.pop("task")
            if "budget" in options:  # typed in the user's currency; the cloud brain counts in dollars
                amount = options.pop("budget")
                options["budget_usd"] = self.agent.cloud.config.to_usd(amount) if self.agent.cloud else amount
            link.send({"type": "state", "value": "thinking"})
            try:
                reply = self.agent.handle_cloud(task, **options)
            except Exception:
                link.send(_error("internal_error", "Something went wrong inside ABEL."))
                link.send({"type": "state", "value": self._at_ease()})
                return
            self._send_reply(link, reply)
            return
        link.send({"type": "state", "value": "thinking"})  # loading a model takes a few seconds
        try:
            text = commands.run_text_command(self.agent, line)
        except Exception:
            text = "That command failed unexpectedly."
        link.send({"type": "command_result", "text": text})
        if line == "/course" or line.startswith("/course "):
            self._teach(link, None)  # the workspace follows what its command did
        link.send({"type": "state", "value": self._at_ease()})

    def _teach(self, link: _Link, message: Any) -> None:
        """The teaching workspace as it stands; first the dialog's new course, when that is what was sent."""
        from abel_core import course_view  # noqa: PLC0415

        try:
            if isinstance(message, _TeachNew):
                course_view.create(self.agent, message.title, message.goal, message.language, list(message.paths), message.plan)
            elif isinstance(message, _TeachAnswer):
                course_view.answer(self.agent, message.text, message.dont_know)
            link.send(course_view.workspace(self.agent))
        except Exception:
            link.send(_error("internal_error", "The courses could not be read."))

    def _map(self, link: _Link) -> None:
        """The knowledge map, a course to a message. Shown only; nothing of it is logged."""
        from abel_core import course_view  # noqa: PLC0415

        try:
            for part in course_view.map_parts(self.agent):
                link.send(part)
        except Exception:
            # Not as an error: to one of those the page is asked for again, and this would go round.
            link.send({"type": "map", "at": 0, "of": 0, "course": None, "problem": "The map could not be read."})

    def _model_context(self) -> int | None:
        """The loaded model's context size in tokens, asked from the model server now and then."""
        asked, size = self._context_size
        if time.monotonic() - asked < CONTEXT_SIZE_TTL_S:
            return size
        size = None
        try:
            if self.agent.models is not None:
                size = next((m.context for m in self.agent.models.list() if m.current), None)
        except Exception:
            size = None
        self._context_size = (time.monotonic(), size)
        return size

    def running_on(self) -> dict[str, str] | None:
        """What she is really running on right now: the model, the backend and the mode. Asked of the
        backend for every request (the local server is asked which model is in memory; a cloud
        brain's own answers say which model made them), never taken from memory or guessed."""
        agent, brain = self.agent, self.agent.brain
        if brain is None:
            return None
        host = sanitize((brain.url or "").split("://", 1)[-1].split("/", 1)[0].split("@")[-1])[:80]
        if brain.location == "local":
            model = "unknown (the model server did not answer)"
            self._cold = False
            try:
                if agent.models is not None:
                    found = agent.models.list()
                    loaded = next((m.id for m in found if m.status == "loaded"), None)
                    # None in memory: this answer loads one. Its time then says nothing about speed.
                    self._cold = loaded is None
                    last = getattr(agent.llm, "remembered_model", None)
                    coming = last([m.id for m in found]) if loaded is None and callable(last) else None
                    model = loaded or (f"{coming} (it was not in memory and is loaded for this answer)" if coming
                                       else "not known yet (none was in memory; one is loaded for this answer)")
            except Exception:  # noqa: BLE001  (the server is down: said as it is)
                pass
            backend, mode = f"the local model server at {host}", "local"
        else:
            reported = agent.model_reported
            model = reported or f"{brain.model} (as configured; not yet confirmed by an answer)" if (reported or brain.model) else "not named by the backend"
            backend, mode = f"a cloud service at {host}", "cloud"
        if agent.rest.active:
            mode += ", standing in while the local model rests for a game" if brain.location != "local" else ", resting for a game"
        return {"model": sanitize(str(model))[:120], "backend": backend, "mode": mode, "brain": sanitize(brain.name)}

    def _about(self) -> str:
        """What the model is told about its own body and voice (true of this running setup)."""
        text = (
            "About yourself, for when the user asks: you appear on their desktop as a soft glowing orb in a "
            "corner of the screen (green on a local model, blue on a cloud one), with a card under it and a "
            "chat window, and you get everything as text."
        )
        try:
            has_voice = self.voice_path is not None and stat.S_ISSOCK(os.lstat(self.voice_path).st_mode)
        except OSError:
            has_voice = False
        running = self.running_on()
        if running is not None:
            text += (f" Right now you are running on the model {running['model']} (backend: {running['backend']}; mode: {running['mode']};"
                     f" brain profile {running['brain']!r}). This was read from the backend just now: if the user asks which model, brain or"
                     " mode you are, say exactly this and nothing you remember or guess.")  # fmt: skip
        if self.agent.saved is not None:
            text += f" This conversation is the saved chat {self.agent.saved.title!r}: every turn is kept with it, and it has its own context."
        if has_voice:
            text += (
                " You do have a voice: the user can talk to you with a push-to-talk key (or a wake phrase, if "
                "they turned it on), and your answers to spoken questions are said aloud. Their speech is turned "
                "into text by whisper.cpp and your answers into speech by a Piper text-to-speech voice, both "
                "running on this PC. Which voice, how loud, how fast and how lively is set in "
                "~/.config/abel/voice.toml (voice, volume, pace, expression), a file only the user edits. In a "
                "terminal: `abel voices` lists the installed voices, `abel say --voice NAME \"text\"` tries one, "
                "`abel-voice install NAME` downloads another Piper voice and `abel-voice use NAME` makes it yours."
            )
        else:
            text += " You have no voice right now: the voice service is not running."
        if self._spoken_now:
            text += " " + SPOKEN_NOTE
        return text

    # --- other agents' sessions -----------------------------------------------------------------

    def _session_event(self, message: _SessionEvent) -> dict[str, Any]:
        """A coding agent reports its state. The avatar is told who is at work and who waits; what is
        worth a word (it needs the user, it finished a real piece of work, it failed) becomes a notice."""
        desk = self.desk
        if isinstance(desk, Desk) and message.terminal:
            with desk.report_lock:
                if not desk.accepts_report(message.terminal, message.launch, message.source):
                    return _error("denied", "This report does not belong to this launch.")
                return self._apply_session(message)
        return self._apply_session(message)

    def _apply_session(self, message):
        now = time.monotonic()
        desk, name = self.desk, message.terminal
        if desk is not None and name and desk.states.repeats(name, message.id, message.event):
            return {"type": "session_done", "shown": True}
        with self._notice_lock:
            self._session_times = [t for t in self._session_times if now - t < 60.0]
            if len(self._session_times) >= SESSION_EVENTS_PER_MINUTE:
                if isinstance(desk, Desk) and name:
                    desk.dropped_report(name, message.source, message.id)
                elif desk is not None and name:
                    desk.states.lost(name)
                    desk.changed()
                return _error("too_many", "Too many session events in a minute: this one was dropped.")
            self._session_times.append(now)
        mine = desk.report(name, message.source, message.id, message.event) if desk is not None and name else None
        if mine is not None:  # one of the desk's agents: its list shows the state, and only what is worth a word is said
            title, say = mine
            avatar = self._avatar
            if avatar is not None and say:
                try:
                    avatar.send({"type": "notice", "text": say, "title": title, "terminal": name})
                except OSError:
                    pass
            return {"type": "session_done", "shown": avatar is not None}
        if message.event == "started":  # identity only, no activity to mirror
            return {"type": "session_done", "shown": False}
        with self._notice_lock:
            say = self.sessions.update(message.source, message.id, message.event, message.project, now)
            if desk is not None and message.agent:
                state = self.sessions.state(message.source, message.id) if message.source == "antigravity" else message.event
                desk.workspace.heard(message.agent, message.source, "unknown" if state == "stopped" else state, message.project or "")
            status = self._sessions_status(now)
        avatar = self._avatar
        if avatar is not None:
            try:
                avatar.send(status)
                if say:
                    avatar.send({"type": "notice", "text": say, "title": "At work elsewhere"})
            except OSError:
                pass
        return {"type": "session_done", "shown": avatar is not None}

    def _sessions_status(self, now: float) -> dict[str, Any]:
        working, waiting = self.sessions.counts(now)
        return {"type": "code_sessions", "line": self.sessions.line(now), "working": working, "waiting": waiting}

    # --- voice ----------------------------------------------------------------------------------

    def _voice_event(self, message: _Voice, pid: int = 0) -> dict[str, Any]:
        """The voice service says what it is doing. The avatar shows it; what was heard goes into the
        chat box as the user's own words (the avatar sends it back as an ordinary message, so it is
        confirmed, logged and answered exactly like a typed one)."""
        now = time.monotonic()
        with self._notice_lock:
            self._voice_times = [t for t in self._voice_times if now - t < 60.0]
            if len(self._voice_times) >= VOICE_EVENTS_PER_MINUTE:
                return _error("too_many", "Too many voice events in a minute: this one was dropped.")
            self._voice_times.append(now)
        avatar = self._avatar
        if avatar is None:
            return {"type": "voice_done", "shown": False}
        heard = clean_notice(message.text or "").replace("\n", " ") if message.event == "heard" else ""
        if message.event == "heard" and not heard:
            return _error("bad_message", "Nothing was heard.")
        out = {
            "listening": {"type": "state", "value": "listening"},
            "speaking": {"type": "state", "value": "speaking"},
            # the voice is done, she may not be: a request at work keeps its live steps
            "quiet": {"type": "state", "value": avatar.state if avatar.state in ("thinking", "confirm_request") else self._at_ease()},
            "spoken": {"type": "state", "value": avatar.state if avatar.state in ("thinking", "confirm_request") else self._at_ease()},
            "heard": {"type": "heard", "text": heard},
        }[message.event]
        if message.event == "heard" and message.by == "key":
            # A plain yes or no, said after the user's own key, and reported by the voice service's
            # own process (any program of the user's can write to this socket; only that one is
            # believed about a yes): the avatar may take it as the answer to the question it shows.
            answer = spoken_answer(heard)
            if answer is not None and pid > 1 and pid == self.voice_pid():
                out["answer"] = answer
                self.agent.audit.log("voice_answer", answer=answer)
        try:
            avatar.send(out)
        except OSError:
            return {"type": "voice_done", "shown": False}
        return {"type": "voice_done", "shown": True}

    def _speak(self, text: str, spoken: bool) -> float | None:
        """Hand an answer to the voice service, which decides by its own settings whether to voice it.
        It answers at once (the sound is made afterwards). When it will "talk" in blips, it says how
        long each character should take to appear, so that the chat box types the text in step with
        the sound: that number is returned (milliseconds), else None. No voice service is no error."""
        if self.voice_path is None:
            return None
        reply = self._speak_online(text, spoken)  # the online voice, when it is chosen and this answer may go out
        if reply is None:
            reply = self._ask_voice({"type": "speak", "text": text[:8000], "spoken": spoken})
        pace = reply.get("typing_ms") if isinstance(reply, dict) else None
        if isinstance(pace, bool) or not isinstance(pace, (int, float)) or not 1.0 <= pace <= 200.0:
            return None
        return float(pace)

    def _pass_levels(self, link: _Link, source: str) -> None:
        """Pass a line of levels on to the avatar: a number from 0 to 1 per line, until the sender
        stops, sends something else, or has had its time. A level is shown and forgotten: it is not
        logged, reaches no model and can start nothing."""
        with self._notice_lock:
            if source in self._level_lines:
                return  # one line of each kind: a second sender is not listened to
            self._level_lines.add(source)
        started, last, last_words = time.monotonic(), 0.0, 0.0
        try:
            while not self._closed and time.monotonic() - started < LEVELS_AT_MOST_S[source]:
                try:
                    line = link.read_line(LEVEL_WAIT_S)
                except (TimeoutError, _TooLong):
                    break
                if line is None:
                    break
                if line[:1] == b'"' and source == "talk":
                    # The words so far, for the eyes only: shown in the pill, never taken for a request,
                    # a command or an answer, never logged. What she is asked comes later, as `heard`.
                    try:
                        words = json.loads(line[: MAX_LIVE_CHARS * 8].decode("utf-8")) if len(line) <= MAX_LIVE_CHARS * 8 else None
                    except (UnicodeDecodeError, ValueError):
                        words = None
                    if not isinstance(words, str):
                        break
                    avatar, now = self._avatar, time.monotonic()
                    if avatar is None:
                        break
                    if now - last_words < WORDS_GAP_S:
                        continue
                    last_words = now
                    try:
                        avatar.send({"type": "words", "text": clean_notice(words).replace("\n", " ")[:MAX_LIVE_CHARS]})
                    except OSError:
                        break
                    continue
                if len(line) > 12:
                    break
                try:
                    value = float(line.decode("ascii"))
                except (UnicodeDecodeError, ValueError):
                    break
                if not 0.0 <= value <= 1.0:  # also: not a number at all
                    break
                avatar, now = self._avatar, time.monotonic()
                if avatar is None or (source == "meter" and not self._metering):
                    break  # nobody to show it to: the sender finds its line closed and stops
                if now - last < LEVEL_GAP_S:
                    continue
                last = now
                try:
                    avatar.send({"type": "level", "source": source, "value": round(value, 3)})
                except OSError:
                    break
        finally:
            with self._notice_lock:
                self._level_lines.discard(source)
            avatar = self._avatar
            if source == "talk" and avatar is not None:
                try:
                    avatar.send({"type": "level", "source": "talk", "value": 0.0, "over": True})  # the microphone has closed
                except OSError:
                    pass

    def _meter(self, on: bool) -> None:
        """The avatar shows the microphone's meter, or no longer does: tell the voice service."""
        if on == self._metering and not on:
            return
        self._metering = on
        if self.voice_path is not None:
            self._ask_voice({"type": "meter", "action": "start" if on else "stop"})

    def _ask_voice(self, request: dict[str, Any]) -> dict[str, Any] | None:
        """One request to the voice service and its answer; None when it is not there."""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(VOICE_ANSWER_TIMEOUT_S)
                sock.connect(str(self.voice_path))
                sock.sendall(json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n")
                reply = reply_line(sock)
        except (OSError, ValueError):
            return None
        return reply if isinstance(reply, dict) else None

    def _speak_online(self, text: str, spoken: bool) -> dict[str, Any] | None:
        """Say this answer with the online voice (see speech.py): fetch the sound, hand the file to
        the voice service. None whenever that is not to be or did not work: the caller then asks
        the voice service to say it itself, with the voice that is on this machine."""
        if self.files is None:
            return None
        try:
            chosen = tomllib.loads(self.files.voice.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if chosen.get("sound") != "elevenlabs":
            return None
        usage = speech.Usage(self.agent.audit.path.parent / "speech-usage.json")
        why = speech.why_not(chosen, text=text, spoken=spoken, has_key=keys.has_key(speech.KEY_NAME, self.files.keys),
                             local_only=bool(getattr(self.agent, "_local_only_seen", False)), used=usage.used())  # fmt: skip
        if why is not None:
            self._voice_trouble(why)
            return None
        words = speech.spoken_text(text)
        path = None
        try:
            sound = speech.fetch(keys.read_key(speech.KEY_NAME, self.files.keys), chosen["eleven_voice"], chosen.get("eleven_model", "eleven_flash_v2_5"), words)
            usage.add(len(words))  # billed once it was made, whether or not it is then heard
            self.agent.audit.log("voice_run", chars=len(words), model=chosen.get("eleven_model", "eleven_flash_v2_5"), ok=True)
            path = speech.save(sound, self.voice_path.parent / "abel-speech")
            reply = self._ask_voice({"type": "play", "file": str(path), "chars": len(words)})
        except speech.SpeechError as exc:
            self.agent.audit.log("voice_run", chars=0, ok=False, error_code=exc.code, reason=exc.reason)
            self._voice_trouble(exc.code, str(exc))
            return None
        except Exception:  # noqa: BLE001  (no key after all, no room for the file: the local voice says it)
            reply = None
        if (reply is None or reply.get("ok") is not True) and path is not None:
            path.unlink(missing_ok=True)  # nobody will play it
            return None
        return reply

    _VOICE_TROUBLES = {
        "no_key": "The online voice has no key yet (/brain key elevenlabs), so I am using my local voice.",
        "no_voice": "The online voice has no voice chosen yet (the VOICE page), so I am using my local voice.",
        "over_limit": "This month's characters for the online voice are used up, so I am using my local voice.",
    }

    def _voice_trouble(self, code: str, message: str | None = None) -> None:
        """Tell the user, once per kind of trouble, why the local voice is speaking instead. The
        quiet reasons (this answer stays on the machine, nothing to say) are not trouble."""
        text = message or self._VOICE_TROUBLES.get(code)
        if text is None or code in self._voice_told:
            return
        self._voice_told.add(code)

        def tell() -> None:
            avatar = self._avatar
            if avatar is not None:
                try:
                    avatar.send({"type": "notice", "title": "Voice", "text": sanitize(text)})
                except OSError:
                    pass

        # Said a while after the answer, not with it: the answer's own speech bubble would cover it
        # at once (seen with the owner: the reason was there and gone before it could be read).
        timer = threading.Timer(VOICE_TROUBLE_AFTER_S, tell)
        timer.daemon = True
        timer.start()

    # --- the panel ------------------------------------------------------------------------------

    def _panel_event(self, message: _Panel | _Overlay) -> dict[str, Any]:
        """``abel panel``, ``abel show``, ``abel chat``: pass it on to the avatar. The core does nothing else with it."""
        now = time.monotonic()
        with self._notice_lock:
            self._panel_times = [t for t in self._panel_times if now - t < 60.0]
            if len(self._panel_times) >= PANEL_EVENTS_PER_MINUTE:
                return _error("too_many", "Too many panel requests in a minute: this one was dropped.")
            self._panel_times.append(now)
        avatar = self._avatar
        if avatar is not None:
            try:
                avatar.send({"type": message.type, "action": message.action})
            except OSError:
                avatar = None
        return {"type": "panel_done", "shown": avatar is not None}

    def _watching(self, link: _Link, on: bool) -> None:
        """Start or stop sending the readouts to this avatar. Nothing is looked up while nobody watches."""
        if self._watch is not None:
            self._watch.set()
            self._watch = None
        if not on:
            return
        stop = self._watch = threading.Event()

        def send() -> None:
            while not stop.is_set() and not self._closed and self._avatar is link:
                try:
                    link.send(self._status())
                except OSError:
                    return
                stop.wait(STATUS_EVERY_S)

        threading.Thread(target=send, daemon=True).start()

    def _status(self) -> dict[str, Any]:
        """The readouts as a message: only the five things, each of the right kind, or nothing."""
        try:
            found = self._status_source()
        except Exception:  # a readout that cannot be had is shown as missing, never as an error
            found = {}
        found = found if isinstance(found, dict) else {}

        def name(key: str) -> str | None:
            value = found.get(key)
            return sanitize(value)[:80] if isinstance(value, str) and value else None

        def megabytes(key: str) -> int | None:
            value = found.get(key)
            return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 10_000_000 else None

        def percent(key: str) -> int | None:
            value = found.get(key)
            return round(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100 else None

        return {"type": "status", "brain": name("brain"), "model": name("model"), "gpu_used_mb": megabytes("gpu_used_mb"),
                "gpu_total_mb": megabytes("gpu_total_mb"), "resting": found.get("resting") is True,
                "cpu_percent": percent("cpu_percent"), "gpu_percent": percent("gpu_percent"),
                "ram_used_mb": megabytes("ram_used_mb"), "ram_total_mb": megabytes("ram_total_mb")}  # fmt: skip

    def _look(self) -> dict[str, Any]:
        """The real readouts: the brain in use, the loaded local model, the GPU's memory, resting or not."""
        agent = self.agent
        asked, model = self._status_model
        if time.monotonic() - asked >= STATUS_MODEL_TTL_S:
            model = None
            try:
                if agent.models is not None:
                    # Only a model that is really in memory: the server also names the one it would load.
                    model = next((m.id for m in agent.models.list() if m.current and m.status == "loaded"), None)
            except Exception:
                model = None
            self._status_model = (time.monotonic(), model)
        used = total = None
        try:
            gpus = system_tools._gpus()
            if gpus:
                used, total = round(gpus[0]["memory_used_gb"] * 1024), round(gpus[0]["memory_total_gb"] * 1024)
        except Exception:
            used = total = None
        return {"brain": agent.brain.name if agent.brain is not None else None, "model": model,
                "gpu_used_mb": used, "gpu_total_mb": total, "resting": agent.rest.active, **self._machine.look()}  # fmt: skip

    # --- settings -------------------------------------------------------------------------------

    def _home(self) -> Path:
        return self.agent.policy.home if self.agent.policy is not None else Path.home()

    # --- images to look at -----------------------------------------------------------------------

    def _attached_message(self) -> dict[str, Any]:
        return {"type": "attached", "images": [{"name": sanitize(image.name), "kb": max(1, len(image.data) // 1024)} for image in self._attached]}

    def _take(self, link: _Link, image: attachments.Attachment) -> None:
        if len(self._attached) >= attachments.MAX_IMAGES:
            link.send(_error("too_many", f"At most {attachments.MAX_IMAGES} images go with one message."))
            return
        self._attached.append(image)
        link.send(self._attached_message())

    def _attach_part(self, link: _Link, message: _AttachPart) -> None:
        """A part of a pasted image. When the last part is in, the image waits for the next message."""
        try:
            image = self._pastes.part(message.id, message.index, message.last, message.data)
        except attachments.AttachError as exc:
            link.send(_error(exc.code, str(exc)))
            return
        if image is not None:
            self._take(link, image)

    def _attach_command(self, link: _Link, rest: str) -> None:
        """``/attach PATH`` adds an image file to the next message; ``/attach clear`` drops them;
        ``/attach`` says what is waiting. The file is read as she reads any file: the private places
        are refused."""
        if rest == "clear":
            self._attached = []
            link.send(self._attached_message())
            return
        if rest:
            path = rest[1:-1] if len(rest) > 1 and rest[0] == rest[-1] and rest[0] in "\"'" else rest
            policy = self.agent.policy
            try:
                if policy is None:
                    raise attachments.AttachError("not_available", "Files cannot be attached here.")
                image = attachments.from_path(policy, path)
            except attachments.AttachError as exc:
                link.send(_error(exc.code, str(exc)))
                return
            self._take(link, image)
            return
        waiting = ", ".join(f"{image.name} ({max(1, len(image.data) // 1024)} KB)" for image in self._attached)
        link.send({"type": "command_result", "text": sanitize(f"Waiting to go with your next message: {waiting}." if waiting
                   else "No image is waiting. Paste one into the chat, or /attach PATH. /attach clear drops them.")})  # fmt: skip

    def _direct(self, link: _Link, text: str) -> None:
        """The direct chat: the line goes to the local model with nothing of hers added (no persona,
        no tools, no memory), and the answer comes back as it is. The log gets sizes, not the text."""
        from abel_core import direct  # noqa: PLC0415

        chat = direct.for_agent(self.agent)
        if chat is None:
            link.send({"type": "direct_reply", "text": "There is no model server on this machine to talk to directly.", "ok": False})
            return
        link.send({"type": "state", "value": "thinking"})

        def piece(kind: str, words: str) -> None:
            # What the model writes, while it writes: shown only, never logged.
            link.send({"type": "direct_piece", "kind": kind, "text": sanitize(words)})

        try:
            reply = chat.ask(text, piece, rest=self.agent.rest)
        except Exception:
            reply = direct.Reply(error="server_error")
        with contextlib.suppress(Exception):
            self.agent.audit.log("direct_chat", chars_in=len(text), chars_out=len(reply.text), model=reply.model, error_code=reply.error,
                                 tokens_in=reply.tokens_in, tokens_out=reply.tokens_out)  # fmt: skip
        link.send({"type": "direct_reply", "text": reply.text if reply.error is None else reply.said(), "ok": reply.error is None,
                   "model": reply.model, "tokens_out": reply.tokens_out, "thinking": reply.thinking})  # fmt: skip
        link.send({"type": "state", "value": self._at_ease()})

    def _hub_tells(self, link: _Link | None) -> None:
        """While an avatar is connected, a running download sends it the hub page as it changes (about
        once a second; the avatar draws it only while that page is the one shown)."""
        from abel_core import hub as hubs  # noqa: PLC0415

        hub = hubs.for_agent(self.agent)
        if link is None:
            hub.tell = None
            return

        state = {"building": False, "again": False}
        guard = threading.Lock()

        def send_page() -> None:
            while True:
                try:
                    link.send(pages.as_message("hub", pages.build(self.agent, self.files, self._home(), "hub")))
                except Exception:  # noqa: BLE001, S110  (showing it is a convenience)
                    pass
                with guard:
                    if not state["again"]:
                        state["building"] = False
                        return
                    state["again"] = False  # it changed while this one was made: once more, so the last change is shown

        def tell() -> None:
            # Called on the download's thread: the page is made on a thread of its own, so the download never waits for it.
            if getattr(self, "_page_shown", "") != "hub":  # only while that page is the one she was last asked for
                return
            with guard:
                if state["building"]:
                    state["again"] = True
                    return
                state["building"] = True
            threading.Thread(target=send_page, name="abel-hub-page", daemon=True).start()

        hub.tell = tell

    def _course_tells(self, link: _Link | None) -> None:
        """A plan that was made beside the conversation shows in the teaching workspace when it is ready."""
        from abel_core import course_plans  # noqa: PLC0415

        desk = course_plans.for_agent(self.agent)
        from abel_core import teaching  # noqa: PLC0415

        teacher = teaching.for_desk(desk)
        if link is None:
            desk.tell = desk.changed = desk.live = None
            teacher.tell = teacher.live = None
            return

        def taught() -> None:
            from abel_core import course_view  # noqa: PLC0415

            link.send(course_view.workspace(self.agent))  # a turn began, ended or failed

        def writing(session: int, text: str) -> None:
            link.send({"type": "teach_piece", "session": session, "text": text[:8000]})  # the turn as it is written: shown only

        teacher.tell, teacher.live = taught, writing

        def live() -> None:
            from abel_core import course_view  # noqa: PLC0415

            now = course_view.progress(self.agent)  # titles as they arrive: shown only, never logged
            if now is not None:
                link.send(now)

        def changed() -> None:
            from abel_core import course_view  # noqa: PLC0415

            link.send(course_view.workspace(self.agent))  # the model is loaded: now the plan

        def tell() -> None:
            from abel_core import course_view  # noqa: PLC0415

            link.send(course_view.workspace(self.agent))  # drawn when the workspace is up; otherwise she says so
            if getattr(self, "_page_shown", "") == "courses":
                link.send(pages.as_message("courses", pages.build(self.agent, self.files, self._home(), "courses")))
            link.send({"type": "teach_ready", "text": "The plan is ready to look at." if desk.draft is not None else "The plan could not be made. The Teach section says why."})

        desk.changed = changed
        desk.live = live
        desk.tell = tell

    def _page(self, link: _Link, message: _PageGet) -> None:
        """One of the panel's pages, as it is now. Nothing is changed by asking."""
        self._page_shown = message.page
        try:
            blocks = pages.build(self.agent, self.files, self._home(), message.page, message.filter)
        except KeyError:
            link.send(_error("unknown_page", "There is no such page."))
            return
        link.send(pages.as_message(message.page, blocks))

    def _settings(self, link: _Link, message: _Strict) -> None:
        """The user's own actions on the settings: list them, change one, store a key."""
        # A change that is not made says which setting it was, so the page that waits for it knows.
        named = {"field": message.field} if isinstance(message, _SettingsSet) else {}
        if isinstance(message, _SettingsSet) and message.field.startswith(direct.PAGE_PREFIXES):
            # The model server's defaults and the direct chat's settings: not in the settings files.
            # They go where their commands (/server set, /direct set) go, and loosen nothing.
            try:
                problem = direct.set_from_page(self.agent, message.field, message.value)
            except Exception:
                problem = "That could not be done, and nothing was changed."
            link.send(_error("bad_value", sanitize(problem)[:300], **named) if problem else {"type": "settings_done", "field": message.field, "ok": True, "asked": False})
            return
        if self.files is None:
            link.send(_error("not_available", "Settings cannot be read or changed here.", **named))
            return
        try:
            if isinstance(message, _SettingsGet):
                self._send_settings(link)
            elif isinstance(message, _SettingsSet):
                self._apply(link, settings.plan(self.files, self._home(), message.field, message.value))
            elif isinstance(message, _KeySet):
                self._store_key(link, message)
        except settings.SettingsError as exc:
            link.send(_error(exc.code, str(exc), **named))
        except Exception:  # a bug or an odd value must not take the connection down; nothing was promised
            link.send(_error("not_applied", "That could not be done, and nothing was changed.", **named))

    def _send_settings(self, link: _Link) -> None:
        sections = settings.snapshot(self.files, self._home())
        link.send({"type": "settings", "sections": [
            {"id": s.id, "title": s.title, "fields": [
                {"id": f.id, "label": f.label, "kind": f.kind, "value": f.value, "choices": list(f.choices), "help": f.help, "asks": f.asks}
                for f in s.fields]}
            for s in sections]})  # fmt: skip

    def _brain_change(self, link: _Link, line: str) -> None:
        """``/brain add ...`` and ``/brain remove NAME`` from the chat box: always with a card that shows
        what will be written or removed."""
        try:
            if line.split()[1] == "add":
                parsed = commands.parse_brain_add(line)
                if parsed is None:
                    link.send({"type": "command_result", "text": commands.BRAIN_ADD_USAGE})
                    return
                name = parsed[0]
                planned = settings.plan_add_brain(self.files, self._home(), name, parsed[1])
                kind = parsed[1]["kind"]
                done = f"Added the brain {name}. " + (f"Talk to it with /brain {name}." if kind == "tools" else f"Send it a task with /cloud --brain {name} TASK.")
                if parsed[1].get("key"):
                    done += f" Store its key with /brain key {parsed[1]['key']}."
            else:
                words = line.split()
                if len(words) != 3:
                    link.send({"type": "command_result", "text": "Usage: /brain remove NAME"})
                    return
                planned = settings.plan_remove_brain(self.files, self._home(), words[2])
                done = f"Removed the brain {words[2]}."
        except settings.SettingsError as exc:
            link.send({"type": "command_result", "text": str(exc)})
            return
        if self._apply(link, planned, always_ask=True):
            link.send({"type": "command_result", "text": done})

    def _apply(self, link: _Link, planned: settings.Planned, always_ask: bool = False) -> bool:
        """Make one planned change: ask first when it widens, write, take it into use, log. Anything
        short of all of that leaves the files as they were."""
        log = self.agent.audit.log
        if planned.widens or always_ask:
            request = ConfirmRequest(uuid.uuid4().hex[:12], "setting", PermissionLevel.CHANGE, planned.summary, planned.details)
            approved = _IpcConfirmer(link, self.confirm_timeout_s, self._watching, self._page, self._quick, self._meter).confirm(request) is True
            link.send({"type": "state", "value": self._at_ease()})
            if not approved:
                log("setting_refused", field=planned.field, code="declined")
                link.send(_error("declined", "Nothing was changed.", field=planned.field))
                return False
        try:
            settings.write(planned)
        except settings.SettingsError as exc:
            log("setting_refused", field=planned.field, code=exc.code)
            link.send(_error(exc.code, str(exc), field=planned.field))
            return False
        except OSError:
            log("setting_refused", field=planned.field, code="not_applied")
            link.send(_error("not_applied", "The settings file could not be written, so nothing was changed.", field=planned.field))
            return False
        try:
            self._take_into_use(planned)
        except Exception:  # the new settings do not make a working ABEL: back to the old ones
            try:
                settings.undo(planned)
            except OSError:
                log("setting_refused", field=planned.field, code="undo_failed")
                link.send(_error("not_applied", "That change could not be taken into use, and the settings file could not be put back: check it (the previous version is beside it, ending in .bak).", field=planned.field))
                return False
            log("setting_refused", field=planned.field, code="not_applied")
            link.send(_error("not_applied", "That change could not be taken into use, so it was put back.", field=planned.field))
            return False
        asked = planned.widens or always_ask
        log("setting_changed", field=planned.field, asked=asked, old=_logged_value(planned.old), new=_logged_value(planned.new))
        link.send({"type": "settings_done", "field": planned.field, "ok": True, "asked": asked})
        self._send_settings(link)
        return True

    def _take_into_use(self, planned: settings.Planned) -> None:
        if planned.field.startswith("voice."):
            self._voice_reload()
            return
        if self.rebuild is None:
            raise RuntimeError("no way to rebuild the agent")
        old, new = self.agent, self.rebuild()
        carried = _carry_brain(old, new)  # first: the new agent has no conversation yet that a switch would note
        # The same conversation, the same folder, the same rest state: only the settings are new.
        new.history, new._local_only_seen, new.confirmer, new.about = old.history, old._local_only_seen, old.confirmer, self._about
        if getattr(old, "_hub", None) is not None:
            new._hub = old._hub  # a running download belongs to the session, not to one build of the agent
        if getattr(old, "_courses", None) is not None:
            new._courses = old._courses  # so do the open course, a proposed plan, and a lesson at work
        if old.context is not None and new.context is not None:
            new.context.cwd, new.context._visited = old.context.cwd, old.context._visited
        new.rest = old.rest  # the object the game watcher and the avatar's state follow
        # A saved chat that is open stays open: the same chat, the same folder.
        new.saved, new.chat_folder, new._folder_chat_failed = old.saved, old.chat_folder, old._folder_chat_failed
        new._before_folder = getattr(old, "_before_folder", None) if carried else None  # /reset still goes back after a rebuild
        new._apart, new._noted, new._summary_tried, new.chat_stopped = old._apart, old._noted, old._summary_tried, old.chat_stopped
        if new.chats is None:
            new.chats = old.chats
        old._retired = True  # revoke outstanding local work before publishing the replacement
        self.agent = new
        if not carried:
            self._before_rest = None  # the stand-in, or a folder's brain, is gone with the old settings

    def _voice_reload(self) -> None:
        """Tell the voice service to read its settings again. One that is not running reads them when it starts."""
        if self.voice_path is None:
            return
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(VOICE_ANSWER_TIMEOUT_S)
                sock.connect(str(self.voice_path))
                sock.sendall(b'{"type": "reload"}\n')
                sock.recv(4096)
        except OSError:
            pass

    def _store_key(self, link: _Link, message: _KeySet) -> None:
        try:
            keys.save_key(message.name, message.value, self.files.keys)
        except Exception:  # whatever went wrong, the key is not put into a message or the log
            self.agent.audit.log("setting_refused", field=f"keys.{message.name}", code="not_applied")
            link.send(_error("not_applied", "The key could not be stored safely, so it was not stored."))
            return
        self.agent.audit.log("setting_changed", field=f"keys.{message.name}", asked=False)
        link.send({"type": "settings_done", "field": f"keys.{message.name}", "ok": True, "asked": False})
        self._send_settings(link)

    # --- rest mode ------------------------------------------------------------------------------

    def _at_ease(self) -> str:
        """The state she is in when nothing is being asked of her."""
        return "resting" if self.agent.rest.active else "idle"

    def _rest_brain(self):
        """The brain that answers while she rests, if the user named one (``[defaults] rest``)."""
        session = self.agent.session
        name = session.brains.rest if session is not None else None
        return session.brains.all.get(name) if name else None

    def _rest_changed(self, active: bool) -> None:
        """She starts or stops resting. Resting, the local model leaves the GPU; the avatar is told.
        With a rest brain that is a chat brain, she thinks with that one meanwhile and with the one
        she had before again afterwards."""
        unloaded = False
        if active and self.agent.models is not None and not self.agent.off_machine:
            try:
                ready = getattr(self.agent.llm, "is_loaded", None)
                if ready is None or ready():
                    self.agent.models.unload()
                    unloaded = True
            except Exception:  # noqa: BLE001  (a server that cannot unload: she rests all the same)
                unloaded = False
        stand_in = self._rest_brain()
        session = self.agent.session
        try:
            if active and stand_in is not None and stand_in.kind == "tools" and session is not None:
                before = self.agent.brain.name if self.agent.brain is not None else None
                session.switch(self.agent, stand_in.name)  # asks, or not, as that brain's profile says
                self._before_rest = before
            elif not active and self._before_rest is not None and session is not None:
                before, self._before_rest = self._before_rest, None
                session.switch(self.agent, before)
        except Exception:  # noqa: BLE001  (no yes, no key, no such brain: she rests without a stand-in)
            pass
        try:
            self.agent.audit.log("rest", active=active, forced=self.agent.rest.forced, model_unloaded=unloaded,
                                 stand_in=stand_in.name if stand_in is not None else None)  # fmt: skip
        except Exception:  # noqa: BLE001
            pass
        self._tell_brain()  # a stand-in may be answering now
        avatar = self._avatar
        if avatar is not None:
            try:
                avatar.send({"type": "state", "value": "resting" if active else "idle"})
            except OSError:
                pass

    def _rest_note(self) -> str:
        """How a cloud agent standing in for her is told to answer: in her manner, and plainly."""
        manner = self.agent.persona or ""
        return (manner + "\n\n" if manner else "") + (
            "You are answering in place of the local model, which is resting while the user plays a game. "
            "Answer the user directly and briefly. You can read but change nothing here: if they ask for a "
            "change, say what to do, step by step."
        )

    def _answer_resting(self, link: _Link, text: str, spoken: bool = False) -> None:
        """A question while she rests: the local model stays unloaded. It goes to the cloud brain, which
        asks for a yes and shows what would be sent, as always; without one, she says she is resting."""
        stand_in = self._rest_brain()
        if stand_in is not None and stand_in.kind in AGENT_KINDS and self.agent.cloud is not None:
            # The rest brain is a cloud agent: it answers in her manner, asked or not as its profile says.
            link.send({"type": "state", "value": "thinking"})
            try:
                reply = self.agent.handle_cloud(text, brain=stand_in.name, note=self._rest_note())
            except Exception:
                link.send(_error("internal_error", "Something went wrong inside ABEL."))
                link.send({"type": "state", "value": self._at_ease()})
                return
            if not reply.error_code:
                said, face = persona.split_face(reply.text)
                reply = dataclasses.replace(reply, text=said or reply.text, face=face)
                self._send_reply(link, reply, typing_ms=self._speak(reply.text, spoken))
                return
            if reply.error_code != "declined":
                self._send_reply(link, reply)
                return
            reply = AgentReply("Then it waits: I am resting while your game runs. /rest off wakes me and loads the model again.",
                               reply.request_id, None, actions=reply.actions, face="tired")  # fmt: skip
            self._send_reply(link, reply)
            return
        if self.agent.cloud is None:
            link.send({
                "type": "assistant_message", "source": "local", "actions": [], "cost_usd": None, "request_id": "",
                "context_used": None, "context_size": None, "face": "tired", "seconds": None, "tokens_out": None, "model": None,
                "text": "I am resting while your game runs, so the model is not loaded, and there is no cloud "
                        "brain set up to answer instead. /rest off wakes me.",
            })  # fmt: skip
            link.send({"type": "state", "value": self._at_ease()})
            return
        link.send({"type": "state", "value": "thinking"})
        try:
            reply = self.agent.handle_cloud(text)
        except Exception:
            link.send(_error("internal_error", "Something went wrong inside ABEL."))
            link.send({"type": "state", "value": self._at_ease()})
            return
        if reply.error_code == "declined":
            reply = AgentReply("Then it waits: I am resting while your game runs. /rest off wakes me and loads the model again.",
                               reply.request_id, None, actions=reply.actions, face="tired")  # fmt: skip
        self._send_reply(link, reply)

    def _answer(self, link: _Link, text: str, spoken: bool = False, quoted: bool = False) -> None:
        chat_stand_in = self._before_rest is not None  # resting, but thinking with the rest brain meanwhile
        if self.agent.rest.active and not chat_stand_in:
            return self._answer_resting(link, text, spoken)
        link.send({"type": "state", "value": "thinking"})
        taken = self._attached
        if taken:
            # The images that were waiting go with this message (and the list is empty again).
            self.agent.pending_images, self._attached = taken, []
            link.send(self._attached_message())
        try:
            self._spoken_now = spoken  # for this request only: the model is told that the words were heard, not typed
            # What happens is told as it happens (see steps.py): her answer as it is written, and, unless
            # the owner switched that off, how she gets there (a piece of thinking, a tool that ran).
            # Nothing of it is kept on this side.
            self.agent.on_step = lambda step: link.send({"type": "step", **step})
            try:
                reply = self.agent.handle(text, quoted=quoted)
            finally:
                self._spoken_now = False
                self.agent.on_step = None
            if taken and reply.error_code == "no_images":
                # This brain cannot see them: they wait on, so that after changing brain the same
                # message can simply be sent again.
                self._attached = taken
                link.send(self._attached_message())
        except Exception:  # a bug in the core: say so, stay up
            link.send(_error("internal_error", "Something went wrong inside ABEL."))
            link.send({"type": "state", "value": self._at_ease()})
            return
        typing_ms = self._speak(reply.text, spoken) if not reply.error_code else None
        self._send_reply(link, reply, typing_ms=typing_ms)
        if typing_ms is not None:
            self._pulse_words(link, reply.text, typing_ms)
        session = self.agent.session
        wanted = session.switch_wanted if session is not None else None
        if wanted is not None:
            # She was asked to think with another brain, and the user said yes to the card: done now
            # that her answer is out. The conversation starts fresh on the new one.
            session.switch_wanted = None
            try:
                brain = session.switch(self.agent, wanted, asked=True)
                where = "on this machine" if brain.location == "local" else "on another machine"
                link.send({"type": "reset_done"})
                link.send({"type": "command_result", "text": sanitize(f"Now thinking with {brain.name} ({where}). A fresh conversation.")})
                self._tell_brain(link)
            except Exception as exc:  # no key, no such brain any more: she stays as she is, and says so
                link.send(_error("not_switched", sanitize(f"I could not switch: {exc}")))
        if self.agent.game_opened:
            # She just started a game for the user: its memory is wanted now, so she rests at once
            # (after her answer, so that the model is not loaded again to say it).
            self.agent.game_opened = False
            self.agent.rest.game_started()

    def _tell_brain(self, link: _Link | None = None) -> None:
        """Tell the avatar which brain answers now, for her colour: sent when it connects and whenever
        it may have changed. Only a name, a colour and "local or cloud": nothing of the profile."""
        link = link if link is not None else self._avatar
        brain = self.agent.brain
        if link is None or brain is None:
            return
        message = {"type": "brain", "name": sanitize(brain.name), "colour": brain.tint, "where": "local" if brain.location == "local" else "cloud"}
        if message == self._brain_told:
            return
        try:
            link.send(message)
            self._brain_told = message
        except OSError:
            pass

    def _pulse_words(self, link: _Link, text: str, ms_per_character: float) -> None:
        """While she speaks, one small event per word at the moment it is said (by the pace the
        voice gave), so that her orb can pulse with her speech. Sent from a thread of its own;
        it ends by itself, and at once when the avatar is gone or another answer starts."""
        words = speech.spoken_text(text).split()[:400]
        if not words or not 1.0 <= ms_per_character <= 200.0:
            return
        self._pulse += 1
        mine, began, at = self._pulse, time.monotonic(), 0

        def run() -> None:
            position = at
            for index, word in enumerate(words):
                wait = began + position * ms_per_character / 1000.0 - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                if self._closed or self._avatar is not link or self._pulse != mine:
                    return
                try:
                    link.send({"type": "word", "index": index, "of": len(words)})
                except OSError:
                    return
                position += len(word) + 1

        threading.Thread(target=run, name="abel-words", daemon=True).start()

    def _quick(self, link: _Link) -> None:
        try:
            link.send(command_menus.quick_message(self.agent))
        except Exception:  # noqa: BLE001  (a convenience: never worth an error)
            link.send({"type": "quick", "items": []})

    def _answered_by(self, reply: AgentReply) -> str | None:
        """The model that wrote this answer, when that is known for sure; else nothing is said."""
        agent, brain = self.agent, self.agent.brain
        if brain is None or reply.source != "local":
            return None
        try:
            if brain.location == "local":
                name = next((m.id for m in agent.models.list() if m.status == "loaded"), None) if agent.models is not None else None
            else:
                name = agent.model_reported or brain.model
        except Exception:  # noqa: BLE001  (the server did not say)
            return None
        return sanitize(str(name))[:80] if name else None

    def _send_reply(self, link: _Link, reply: AgentReply, typing_ms: float | None = None) -> None:
        self._tell_brain(link)
        if reply.error_code:
            link.send(_error(reply.error_code, reply.text, request_id=reply.request_id))
            link.send({"type": "state", "value": "offline" if reply.error_code == "llm_unavailable" else "idle"})
            return
        cold, self._cold = getattr(self, "_cold", False), False
        link.send({
            "type": "assistant_message", "text": reply.text, "request_id": reply.request_id, "source": reply.source,
            "actions": [{"tool": a.tool, "outcome": a.outcome, "error_code": a.error_code} for a in reply.actions],
            "cost_usd": reply.cost_usd,
            "context_used": reply.context_tokens,
            "face": reply.face,
            "typing_ms": typing_ms,
            "context_size": self._model_context() if reply.context_tokens is not None else None,
            # An answer that had to load the model first: the time is mostly the loading, so no time
            # and no speed are shown for it.
            "seconds": None if cold else reply.seconds, "tokens_out": None if cold else reply.tokens_out,
            "model": self._answered_by(reply),
        })  # fmt: skip
        link.send({"type": "state", "value": self._at_ease()})
