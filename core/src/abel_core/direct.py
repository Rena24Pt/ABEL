"""The direct chat: straight to the local model, with nothing of ABEL's added.

The panel's "Direct" page talks to the model that is loaded on this machine's model server: no
persona, no working rules, no tools, no memory. What is sent is the conversation of that page and,
only when the owner set them, sampling values and a system text of their own. It is a way to see
what the model itself says.

What keeps it safe is what it lacks. It has no tools, so nothing the model writes can act; it
talks only to a server on this machine, so nothing leaves it; its conversation lives in memory
only (not in saved chats, notes or memory), and the audit log gets sizes, never the text.

``ServerSettings`` is the second half: a few of the model server's own defaults (PolyStrata's
``/config``: sampling, idle unload, memory left free), read and changed through the server's own
interface, which checks every value itself and keeps a backup of its file. Only keys on our short
list are offered: never its network, key or program-running settings.

Basalt has no such interface: its defaults are keys of its configuration file. For it the sampling
values are kept by the core instead (``server.json`` beside the audit log) and sent with each of
her requests (``llm.sampling``); the memory and context settings are not offered, because nothing
short of editing the server's file and restarting it changes them.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from abel_core.llm import SAMPLING, kept_sampling

MAX_QUESTION_CHARS = 8000
MAX_ANSWER_CHARS = 16000
MAX_HISTORY_CHARS = 24000  # of earlier turns sent along, when the model's context size is not known
HISTORY_SHARE, CHARS_A_TOKEN = 0.7, 3  # with a known context: earlier turns may fill this share of it (a token is at least about three characters)
MAX_SYSTEM_CHARS = 2000
MAX_THINKING_CHARS = 4000
REFUSED = (400, 413, 422)  # the request itself was not taken
MAX_STREAM_BYTES = 4_000_000  # of one streamed answer, as sent
DEFAULT_TIMEOUT_S = 180.0
THIS_MACHINE = ("127.0.0.1", "localhost", "::1")

# key: (kind, lowest, highest, what it is)
SETTINGS: dict[str, tuple[str, float, float, str]] = {
    "temperature": ("number", 0.0, 2.0, "How freely it chooses words (0: always the likeliest)"),
    "top_p": ("number", 0.01, 1.0, "Choose among the likeliest words that add up to this share"),
    "top_k": ("whole", 0, 200, "Choose among this many likeliest words (0: no limit)"),
    "min_p": ("number", 0.0, 1.0, "Drop words less than this share as likely as the best one"),
    "repetition_penalty": ("number", 0.5, 2.0, "Make recently used words less likely (1: off)"),
    "presence_penalty": ("number", -2.0, 2.0, "Take a fixed amount off words that already appeared (0: off)"),
    "frequency_penalty": ("number", -2.0, 2.0, "Take more off a word the more often it appeared (0: off)"),
    "thinking_temperature": ("number", 0.0, 2.0, "A temperature of its own for the thinking"),
    "reasoning_effort": ("choice", 0, 0, "How hard it thinks before answering"),
    "reasoning_budget_tokens": ("whole", 0, 100_000, "The most tokens it may think before answering (0: no thinking)"),
    "seed": ("whole", 0, 2**31 - 1, "Fix the random draws, so the same question gives the same answer"),
    "max_tokens": ("whole", 1, 8192, "The longest answer, in tokens"),
    "system": ("text", 0, MAX_SYSTEM_CHARS, "A system text of your own, sent before the conversation"),
}
UNSET = ("", "default", "none", "off")
# What a choice may be. "off" is sent as the server's own word for it.
CHOICES: dict[str, tuple[str, ...]] = {"reasoning_effort": ("off", "low", "medium", "high", "max")}
SENT_AS = {"reasoning_effort": {"off": "none"}}
PIECES_EVERY_S = 0.1  # the pieces of a streamed answer are handed on in batches this far apart
MAX_LIVE_CHARS = 40_000  # of one answer's thinking and text shown while they are written


@dataclass(frozen=True)
class Reply:
    text: str = ""
    error: str | None = None  # empty_question, too_long, no_model, unreachable, server_error, empty, cut
    thinking: str = ""  # what a thinking model reasoned before its answer, when the server gives it
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None

    def said(self) -> str:
        """The error in plain words (an empty string when there is none)."""
        return {
            None: "",
            "empty_question": "There was nothing to ask.",
            "too_long": f"That is longer than {MAX_QUESTION_CHARS} characters.",
            "resting": "I am resting. End rest mode to use the local model.",
            "no_model": "No model is loaded. Load one on this page first.",
            "unreachable": "The model server is not answering. Is it running?",
            "server_error": "The model server returned an error.",
            "empty": "The model returned nothing.",
            "cut": "The answer was cut off while the model was still thinking: max_tokens is too low for it. Raise it, or set it to default.",
        }[self.error]


def _local_root(base_url: str) -> str:
    parts = urlsplit(base_url)
    if parts.scheme != "http" or parts.hostname not in THIS_MACHINE:
        raise ValueError("the direct chat talks only to a model server on this machine (http://127.0.0.1 or localhost)")
    return base_url.rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _fetch(url: str, body: dict[str, Any] | None, timeout_s: float) -> tuple[int, Any]:
    """One JSON request to the local server. 0 as the status: it could not be reached."""
    request = urllib.request.Request(url, method="GET" if body is None else "POST")
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        request.add_header("Content-Type", "application/json")  # never an Origin header: the server refuses a foreign one
    try:
        with _LOCAL.open(request, data=payload, timeout=timeout_s) as response:  # noqa: S310 - http to this machine only
            return response.status, _parsed(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, _parsed(exc.read())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0, None


class _Pieces:
    """Hands the pieces of a streamed answer on in batches, a kind at a time, up to a limit.
    Whatever the listener raises is its own trouble, never the request's."""

    def __init__(self, tell: Callable[[str, str], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._tell, self._clock = tell, clock
        self._kind, self._waiting, self._sent_at, self._room = "", [], 0.0, MAX_LIVE_CHARS

    def add(self, kind: str, piece: str) -> None:
        if kind != self._kind:
            self.flush()
            self._kind = kind
        self._waiting.append(piece)
        if self._clock() - self._sent_at >= PIECES_EVERY_S:
            self.flush()

    def flush(self) -> None:
        text, self._waiting = "".join(self._waiting)[: self._room], []
        self._room -= len(text)
        if text:
            self._sent_at = self._clock()
            with contextlib.suppress(Exception):
                self._tell(self._kind, text)


def _streamed(url: str, body: dict[str, Any], timeout_s: float, on_piece: Callable[[str, str], None]) -> tuple[int, Any]:
    """The same request, read as it is written (server-sent events): the pieces go to ``on_piece``
    and the whole comes back in the shape of a plain answer. A server that answers plainly anyway is
    read plainly. 0 as the status: it could not be reached, or the stream broke off."""
    request = urllib.request.Request(url, method="POST")
    request.add_header("Content-Type", "application/json")
    payload = json.dumps({**body, "stream": True, "stream_options": {"include_usage": True}}).encode("utf-8")
    pieces = _Pieces(on_piece)
    said: dict[str, list[str]] = {"thought": [], "answer": []}
    finish, usage, size = None, None, 0
    try:
        with _LOCAL.open(request, data=payload, timeout=timeout_s) as response:  # noqa: S310 - http to this machine only
            if "text/event-stream" not in (response.headers.get("Content-Type") or ""):
                return response.status, _parsed(response.read())
            for raw in response:
                size += len(raw)
                if size > MAX_STREAM_BYTES:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                    continue
                event = _parsed(line[5:].strip().encode("utf-8"))
                if not isinstance(event, dict):
                    continue
                if isinstance(event.get("usage"), dict):
                    usage = event["usage"]
                choices = event.get("choices")
                first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
                finish = first.get("finish_reason") or finish
                delta = first.get("delta") if isinstance(first.get("delta"), dict) else {}
                for kind, found in (("thought", delta.get("reasoning_content") or delta.get("reasoning")), ("answer", delta.get("content"))):
                    if isinstance(found, str) and found:
                        said[kind].append(found)
                        pieces.add(kind, found)
            pieces.flush()
            return response.status, {"choices": [{"message": {"content": "".join(said["answer"]), "reasoning_content": "".join(said["thought"])},
                                                  "finish_reason": finish}], "usage": usage or {}}  # fmt: skip
    except urllib.error.HTTPError as exc:
        return exc.code, _parsed(exc.read())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0, None


def _parsed(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _value(key: str, text: str) -> tuple[Any, str | None]:
    """A typed setting as its value (None: unset), or why it is refused."""
    if key not in SETTINGS:
        return None, f"There is no setting called {key!r}. The settings: {', '.join(SETTINGS)}."
    kind, low, high, _ = SETTINGS[key]
    text = text.strip()
    if kind == "choice":
        if text.casefold() in CHOICES[key]:
            return text.casefold(), None
        if text.casefold() in ("", "default"):
            return None, None
        return None, f"{key} is one of: {', '.join(CHOICES[key])} (or 'default')."
    if text.casefold() in UNSET:
        return None, None
    if kind == "text":
        return (text, None) if len(text) <= high else (None, f"The system text may be {int(high)} characters at most.")
    try:
        number = int(text) if kind == "whole" else float(text)
    except ValueError:
        return None, f"{key} must be a {'whole ' if kind == 'whole' else ''}number from {low:g} to {high:g} (or 'default')."
    if not math.isfinite(number) or not low <= number <= high:
        return None, f"{key} must be from {low:g} to {high:g} (or 'default')."
    return number, None


class Direct:
    """One conversation with the local model and nothing else."""

    def __init__(self, base_url: str, file: Path, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        self._root = _local_root(base_url)
        self._file = file
        self._timeout = timeout_s
        self._history: list[tuple[str, str]] = []
        self._settings = self._load()
        self._used: int | None = None  # tokens the conversation took at its newest answer
        self._size: int | None = None  # the model's context, as the server said it then
        self.left_out = 0  # earlier turns no longer sent, since the conversation began

    @property
    def turns(self) -> int:
        return len(self._history)

    def clear(self) -> None:
        self._history = []
        self._used, self.left_out = None, 0

    @property
    def context(self) -> tuple[int | None, int | None]:
        """How full the model's context was at the newest answer: tokens used, and its size (None: not known)."""
        return (self._used if self._history else None), self._size

    def _load(self) -> dict[str, Any]:
        try:
            found = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        kept: dict[str, Any] = {}
        for key in SETTINGS:  # only our keys, each checked again: the file is not trusted
            raw = found.get(key) if isinstance(found, dict) else None
            if isinstance(raw, bool) or not isinstance(raw, str if SETTINGS[key][0] in ("text", "choice") else (int, float)):
                continue  # not the kind of value this setting has
            value, problem = _value(key, str(raw))
            if problem is None and value is not None:
                kept[key] = value
        return kept

    def set(self, key: str, text: str) -> str | None:
        """Change one setting ('default' or nothing unsets it). Returns why not, or None when done."""
        value, problem = _value(key.strip(), text)
        if problem:
            return problem
        changed = {k: v for k, v in self._settings.items() if k != key.strip()}
        if value is not None:
            changed[key.strip()] = value
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._file.with_suffix(".tmp")
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as out:
                json.dump(changed, out)
            os.chmod(temporary, 0o600)
            os.replace(temporary, self._file)
        except OSError:
            return "The setting could not be saved."
        self._settings = changed
        return None

    def value(self, key: str) -> Any:
        """What one setting is set to, or None while the model server's own holds."""
        return self._settings.get(key)

    def described(self) -> list[tuple[str, str, str]]:
        """Each setting: its name, its value as shown, what it is."""
        rows = []
        for key, (kind, _, _, what) in SETTINGS.items():
            value = self._settings.get(key)
            shown = ("none" if kind == "text" else "the model's own") if value is None else (str(value) if kind != "number" else f"{value:g}")
            rows.append((key, shown, what))
        return rows

    def model(self) -> str | None:
        """The model that is in memory right now (this page never loads one by itself)."""
        return self._loaded()[0]

    def _loaded(self) -> tuple[str | None, int | None]:
        """The model in memory and its context size in tokens, as far as the server says."""
        status, data = _fetch(self._root + "/models", None, min(self._timeout, 10.0))
        models = [m for m in data.get("data", []) if isinstance(m, dict) and isinstance(m.get("id"), str)] if isinstance(data, dict) and status == 200 else None
        if models is None:
            raise ConnectionError
        states = [(m["status"].get("value") if isinstance(m.get("status"), dict) else m.get("status")) for m in models]
        if any(state is not None for state in states):
            found = next((m for m, state in zip(models, states, strict=True) if state == "loaded"), None)
        else:
            found = models[0] if models else None
        if found is None:
            return None, None
        size = found.get("context_length")
        self._size = size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else None
        return found["id"], self._size

    def ask(self, question: str, on_piece: Callable[[str, str], None] | None = None, *, rest: Any = None) -> Reply:
        """Ask the model. With ``on_piece`` the answer is streamed: it gets ("thought" or "answer",
        text) in small batches while the model writes; the reply at the end is the same either way."""
        root = self._root
        if getattr(rest, "active", False):
            return Reply(error="resting")
        question = question.strip()
        if not question:
            return Reply(error="empty_question")
        if len(question) > MAX_QUESTION_CHARS:
            return Reply(error="too_long")
        try:
            model, size = self._loaded()
        except ConnectionError:
            return Reply(error="unreachable")
        if model is None:
            return Reply(error="no_model")
        # The oldest turns leave, whole, when the conversation is longer than the model's context
        # has room for (or, with a context of unknown size, than what is worth sending).
        room = max(MAX_HISTORY_CHARS, int(size * HISTORY_SHARE * CHARS_A_TOKEN)) if size else MAX_HISTORY_CHARS
        kept = list(self._history)
        while kept and sum(len(q) + len(a) for q, a in kept) > room:
            kept.pop(0)
        while True:
            messages: list[dict[str, str]] = []
            if self._settings.get("system"):
                messages.append({"role": "system", "content": self._settings["system"]})
            for asked, answered in kept:
                messages += [{"role": "user", "content": asked}, {"role": "assistant", "content": answered}]
            messages.append({"role": "user", "content": question})
            body: dict[str, Any] = {"model": model, **{k: SENT_AS.get(k, {}).get(v, v) for k, v in self._settings.items() if k != "system"}, "messages": messages}
            if getattr(rest, "active", False):
                return Reply(error="resting")
            if on_piece is not None:
                status, data = _streamed(root + "/chat/completions", body, self._timeout, on_piece)
            else:
                status, data = _fetch(root + "/chat/completions", body, self._timeout)
            if status not in REFUSED or not kept:
                break
            # Refused as it is (most likely too long for the context: text can take more tokens than
            # its length suggests). The older half of the conversation leaves and it is asked again,
            # so a full conversation never ends in a page that refuses every line.
            kept = kept[(len(kept) + 1) // 2 :]
        if status == 0:
            return Reply(error="unreachable", model=model)
        if status != 200 or not isinstance(data, dict):
            return Reply(error="server_error", model=model)
        text = None
        with contextlib.suppress(LookupError, TypeError, AttributeError):
            text = data["choices"][0]["message"]["content"]
        thinking = ""
        with contextlib.suppress(LookupError, TypeError, AttributeError):
            message = data["choices"][0]["message"]
            found = message.get("reasoning_content") or message.get("reasoning")
            thinking = found.strip()[:MAX_THINKING_CHARS] if isinstance(found, str) else ""
        if not isinstance(text, str) or not text.strip():
            # A thinking model that ran out of tokens before it began to answer.
            cut = bool(thinking) or (isinstance(data.get("choices"), list) and bool(data["choices"]) and isinstance(data["choices"][0], dict)
                                     and data["choices"][0].get("finish_reason") == "length")  # fmt: skip
            return Reply(error="cut" if cut else "empty", model=model, thinking=thinking)
        text = text.strip()
        if len(text) > MAX_ANSWER_CHARS:
            text = text[:MAX_ANSWER_CHARS] + "\n\n(the answer was cut here)"
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        count = lambda name: usage.get(name) if isinstance(usage.get(name), int) and not isinstance(usage.get(name), bool) else None  # noqa: E731
        self.left_out += len(self._history) - len(kept)
        self._history = [*kept, (question, text)]
        self._size = size
        self._used = (count("prompt_tokens") or 0) + (count("completion_tokens") or 0) or None
        return Reply(text=text, model=model, tokens_in=count("prompt_tokens"), tokens_out=count("completion_tokens"), thinking=thinking)


# --- the model server's own settings ------------------------------------------------------------------

# The keys of the server's /config that are offered here, and how a typed value is read. Its
# network, key and program-running settings are not on its own list either; this one is shorter still.
SERVER_KEYS: dict[str, str] = {
    "sampling.temperature": "number",
    "sampling.top_p": "number",
    "sampling.top_k": "whole",
    "sampling.min_p": "number",
    "reasoning_budget_tokens": "whole",
    "idle_unload_s": "number",
    "vram_reserve_mib": "whole",
    "drop_oldest": "bool",
    "fit_max_tokens": "bool",
}


@dataclass(frozen=True)
class ServerSetting:
    key: str
    value: str
    help: str
    raw: Any = None  # the value itself: a number, on or off, or None while the server's own default holds


class ServerSettings:
    def __init__(self, base_url: str, kept: Path | None = None, *, timeout_s: float = 10.0) -> None:
        root = _local_root(base_url)
        self._root = root[: -len("/v1")] if root.endswith("/v1") else root
        self._timeout = timeout_s
        self._kept = kept  # where the sampling values live for a server that keeps none itself
        self.kept = False  # are the listed settings kept here and sent with each request? Known after listed()

    def _own(self) -> dict[str, Any] | None:
        """Basalt's own defaults (``/props``), or None when this is not such a server."""
        if self._kept is None:
            return None
        status, data = _fetch(self._root + "/props", None, self._timeout)
        if status != 200 or not isinstance(data, dict) or "basalt" not in data:
            return None
        settings = data.get("default_generation_settings")
        params = settings.get("params") if isinstance(settings, dict) else None
        return params if isinstance(params, dict) else {}

    def listed(self) -> list[ServerSetting]:
        """The settings the server offers that are on our list (empty: it has no such interface)."""
        status, data = _fetch(self._root + "/config", None, self._timeout)
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            own = self._own()
            self.kept = own is not None
            if own is None:
                return []
            kept, found = kept_sampling(self._kept), []
            for key, (field, _, _, _) in SAMPLING.items():
                value, its = kept.get(key), own.get(field)
                theirs = f" The server's own: {its:g}." if isinstance(its, (int, float)) and not isinstance(its, bool) else ""
                found.append(ServerSetting(key, "not set" if value is None else f"{value:g}",
                                           "Kept by ABEL and sent with each of her requests." + theirs, value))  # fmt: skip
            return found
        self.kept = False
        found = []
        for entry in data["keys"]:
            if not isinstance(entry, dict) or entry.get("key") not in SERVER_KEYS:
                continue
            value = entry.get("value")
            shown = "not set" if value is None else ("on" if value is True else "off" if value is False else str(value))
            raw = value if isinstance(value, (bool, int, float)) and (isinstance(value, bool) or math.isfinite(value)) else None
            found.append(ServerSetting(entry["key"], shown[:60], str(entry.get("help") or "")[:240], raw))
        return found

    def set(self, key: str, text: str) -> str | None:
        """Change one of them ('default' unsets it). Returns why not, or None when the server took it."""
        kind = SERVER_KEYS.get(key) or (("whole" if SAMPLING[key][1] else "number") if key in SAMPLING else None)
        if kind is None:
            return f"That is not a setting that can be changed here. The settings: {', '.join(dict.fromkeys((*SERVER_KEYS, *SAMPLING)))}."
        lowest = SAMPLING[key][2] if key in SAMPLING else 0  # a sampling value has its own range; the rest are never negative
        text = text.strip()
        value: Any
        if text.casefold() in ("", "default", "none"):
            value = None
        elif kind == "bool":
            if text.casefold() not in ("on", "off", "true", "false", "yes", "no"):
                return f"{key} is on or off (or 'default')."
            value = text.casefold() in ("on", "true", "yes")
        else:
            try:
                value = int(text) if kind == "whole" else float(text)
            except ValueError:
                return f"{key} must be a {'whole ' if kind == 'whole' else ''}number (or 'default')."
            if not math.isfinite(value) or value < min(lowest, 0):
                return f"{key} must be {min(lowest, 0):g} or more (or 'default')."
        status, data = _fetch(self._root + "/config", {"set": {key: value}}, self._timeout)
        if status == 200:
            return None
        if status == 0:
            return "The model server is not answering."
        if status == 404 and self._own() is not None:
            return self._keep(key, value)
        if status == 404:
            return "This model server has no settings that can be changed from here."
        message = data.get("error", {}).get("message") if isinstance(data, dict) and isinstance(data.get("error"), dict) else None
        return f"The model server refused: {str(message)[:200]}" if message else "The model server refused that value."


    def _keep(self, key: str, value: Any) -> str | None:
        """Keep one sampling value here (None: forget it), for a server that keeps none itself."""
        if key not in SAMPLING or self._kept is None:
            return "This model server keeps that setting in its own configuration file; it cannot be changed from here."
        _, _, low, high = SAMPLING[key]
        if value is not None and not low <= value <= high:
            return f"{key} must be between {low:g} and {high:g} (or 'default')."
        changed: dict[str, Any] = dict(kept_sampling(self._kept))
        changed.pop(key, None)
        if value is not None:
            changed[key] = value
        try:
            self._kept.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._kept.with_suffix(".tmp")
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as out:
                json.dump(changed, out)
            os.chmod(temporary, 0o600)
            os.replace(temporary, self._kept)
        except OSError:
            return "The setting could not be saved."
        self.kept = True
        return None


# --- for the commands, the pages and the socket -------------------------------------------------------


# Settings a page changes that are not in the settings files: the model server's own defaults and
# the direct chat's. A page sends them as it sends any setting; they go where their commands go.
PAGE_PREFIXES = ("server.", "direct.")


def set_from_page(agent: Any, field: str, value: Any) -> str | None:
    """One of them, changed on a page: what ``/server set`` or ``/direct set`` would do with the
    same value ("default" unsets it). Returns why not, or None when it is done."""
    if isinstance(value, (list, dict)):
        return "That setting takes one value."
    if value is None:
        text = "default"
    elif isinstance(value, bool):
        text = "on" if value else "off"
    else:
        text = f"{value:g}" if isinstance(value, float) else str(value)
    place, _, key = field.partition(".")
    if place == "server":
        server = server_for(agent)
        if server is None:
            return "There is no model server on this machine."
        problem = server.set(key, text)
        agent.audit.log("server_setting", key=key[:40], value=text[:40], ok=problem is None)
        return problem
    chat = for_agent(agent)
    if chat is None:
        return "There is no model server on this machine to talk to directly."
    problem = chat.set(key, text)
    agent.audit.log("direct_setting", key=key[:40], ok=problem is None)  # the value stays out: a system text is the owner's writing
    return problem


def local_url(agent: Any) -> str | None:
    """The address of this machine's model server: the local chat brain's, whichever brain answers now."""
    session = getattr(agent, "session", None)
    if session is None:
        config = getattr(getattr(agent, "llm", None), "config", None)
        return getattr(config, "base_url", None)
    brains = [b for b in session.brains.all.values() if b.kind == "tools" and b.location == "local" and b.url]
    first = next((b for b in brains if b.name == session.brains.chat), brains[0] if brains else None)
    return first.url if first else None


def _kept(agent: Any, name: str, make: Any) -> Any:
    """One per session (or per agent without a session), made when first wanted; None: no local server."""
    holder = getattr(agent, "session", None) or agent
    if getattr(holder, name, None) is None:
        url = local_url(agent)
        try:
            setattr(holder, name, make(url) if url else None)
        except ValueError:
            return None
    return getattr(holder, name, None)


def for_agent(agent: Any) -> Direct | None:
    return _kept(agent, "_direct_chat", lambda url: Direct(url, agent.audit.path.parent / "direct.json"))


def server_for(agent: Any) -> ServerSettings | None:
    return _kept(agent, "_server_settings", lambda url: ServerSettings(url, agent.audit.path.parent / "server.json"))
