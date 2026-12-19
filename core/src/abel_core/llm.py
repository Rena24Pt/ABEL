"""Client for the local model server (OpenAI-compatible API: PolyStrata or LM Studio).

- ``ask``: one prompt in, text out (phase 0 smoke test).
- ``chat``: a full message list plus tool definitions in, a typed ``ChatReply`` out
  (text and/or tool calls). Used by the agent loop.

Errors: ``LLMUnavailableError`` when the server cannot be reached or has no model loaded
(e.g. it was unloaded to play games); ``LLMError`` for any other server failure. Both
carry a message that is safe to show the user.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
import json
import math
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openai
from openai import OpenAI

from abel_core.brains import is_this_machine

DEFAULT_BASE_URL = "http://localhost:1234/v1"
DEFAULT_TIMEOUT_S = 60.0
MAX_MODEL_NAME_CHARS = 200


# Sampling defaults kept by the core: the name of each setting, the field of a request it becomes,
# whether it is a whole number, and the range a kept value must be in (a value outside it is not sent:
# a server that refused it would refuse every request).
SAMPLING: dict[str, tuple[str, bool, float, float]] = {
    "sampling.temperature": ("temperature", False, 0.0, 2.0),
    "sampling.top_p": ("top_p", False, 0.0, 1.0),
    "sampling.top_k": ("top_k", True, 0, 1000),
    "sampling.min_p": ("min_p", False, 0.0, 1.0),
    "sampling.repetition_penalty": ("repetition_penalty", False, 0.5, 2.0),
    "sampling.presence_penalty": ("presence_penalty", False, -2.0, 2.0),
    "sampling.frequency_penalty": ("frequency_penalty", False, -2.0, 2.0),
    "sampling.penalty_last_n": ("penalty_last_n", True, 0, 4096),
    "sampling.thinking_temperature": ("thinking_temperature", False, 0.0, 2.0),
    "sampling.seed": ("seed", True, 0, 2**31 - 1),
    # Not here: tfs, typical, top_a, xtc_*, dynatemp_*, smoothing_*. Basalt refuses a request that sets one
    # (HTTP 400) unless it was started with `more-samplers` on, so a kept value would break every request.
    "reasoning_budget_tokens": ("reasoning_budget_tokens", True, 0, 100_000),
}
MAX_SAMPLING_BYTES = 4096


def kept_sampling(path: Path | None) -> dict[str, float | int]:
    """The kept defaults by setting name: only known names with a number in range. A missing,
    unreadable or malformed file is no defaults at all."""
    if path is None:
        return {}
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read(MAX_SAMPLING_BYTES + 1)[:MAX_SAMPLING_BYTES].decode("utf-8"))
    except (OSError, ValueError):
        return {}
    kept: dict[str, float | int] = {}
    for name, (_, whole, low, high) in SAMPLING.items():
        value = data.get(name) if isinstance(data, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        if whole and int(value) != value:
            continue
        if low <= value <= high:
            kept[name] = int(value) if whole else float(value)
    return kept


def sampling(path: Path | None) -> dict[str, float | int]:
    """The kept defaults as fields of a request."""
    return {SAMPLING[name][0]: value for name, value in kept_sampling(path).items()}


class LLMError(RuntimeError):
    """The model server failed to give a usable answer."""


# Long work (a course's plan, a lesson): the answer may take minutes, so it is streamed and given up on
# only when nothing has arrived for a while, or when it has gone on for longer than anything sensible.
# Both can be set in the core's environment (ABEL_LLM_SILENCE_S, ABEL_LLM_LONG_CAP_S).
LONG_SILENCE_S = 120.0  # the longest silence measured inside a real plan was 40 s (2026-12-14)
LONG_CAP_S = 600.0


def long_limits() -> tuple[float, float]:
    """(seconds of silence, seconds in all) that long work is given."""

    def read(name: str, default: float) -> float:
        try:
            value = float(os.environ.get(name, default))
        except ValueError:
            return default
        return value if 5 <= value <= 7200 else default

    return read("ABEL_LLM_SILENCE_S", LONG_SILENCE_S), read("ABEL_LLM_LONG_CAP_S", LONG_CAP_S)


class _TooLong(Exception):
    """A stream that went past its overall cap."""


class LLMUnavailableError(LLMError):
    """The local model server could not be reached or returned no usable answer."""


@dataclass(frozen=True)
class LLMConfig:
    base_url: str = DEFAULT_BASE_URL
    model: str | None = None  # None = use the first model the server reports as loaded
    timeout_s: float = DEFAULT_TIMEOUT_S
    api_key: str | None = field(default=None, repr=False)  # for servers that need one; never printed
    # Only ask a model that is loaded right now. A server like PolyStrata loads a model by itself when
    # a request names it; with this set, an unloaded model means "say so", not "load it": loading is
    # the user's decision (it takes most of the GPU's memory).
    require_loaded: bool = False
    # Where the name of the model that answered last is kept. With it, a question asked while no
    # model is loaded names that model again, and the server loads it: the user's own last choice,
    # never a model picked by the core. Without it, "no model loaded" stays an error.
    last_model_file: Path | None = None
    # Sampling defaults the owner set for a server that has no way to keep them itself (see
    # ``direct.ServerSettings``): read for every request and sent with it. None: nothing is sent.
    sampling_file: Path | None = None

    @classmethod
    def from_env(cls) -> "LLMConfig":
        return cls(
            base_url=os.environ.get("ABEL_LLM_BASE_URL", DEFAULT_BASE_URL),
            model=os.environ.get("ABEL_LLM_MODEL") or None,
            timeout_s=float(os.environ.get("ABEL_LLM_TIMEOUT_S", DEFAULT_TIMEOUT_S)),
        )


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text from the model; validated later by the tool registry


@dataclass(frozen=True)
class ChatReply:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    model: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning: str | None = None  # the model's thinking, when its server sends it: shown, never sent back


# A server that answers a streamed request with one of these does not stream: asked the plain way from then on.
_NO_STREAM_STATUSES = {400, 404, 405, 415, 422, 501}
MAX_REASONING_CHARS = 64_000  # kept of one reply's thinking


class LocalLLM:
    streams = True  # ``chat`` takes ``on_thought`` and tells it the thinking as it is written
    says = True  # … and ``on_text``, for what it writes as its answer

    def __init__(self, config: LLMConfig | None = None) -> None:
        self.config = config or LLMConfig.from_env()
        self._remembered: str | None = None
        self._no_stream = False
        self._has_streamed = False
        # Local servers ignore the API key, but the client requires a value.
        # Redirects are not followed: the conversation (and the key) go to the configured address only.
        self._client = OpenAI(
            base_url=self.config.base_url,
            api_key=self.config.api_key or "local",
            timeout=self.config.timeout_s,
            max_retries=0,
            http_client=openai.DefaultHttpxClient(follow_redirects=False, trust_env=not is_this_machine(self.config.base_url)),
        )

    def loaded_models(self) -> list[str]:
        try:
            return [m.id for m in self._client.models.list().data]
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(
                f"Could not reach the local model server at {self.config.base_url}. "
                "Check that the server is running and a model is loaded."
            ) from exc

    def is_loaded(self) -> bool:
        """Is a model in memory right now? For work that is worth doing only if it costs no loading
        (a note about a finished conversation). A server that does not report states counts as
        loaded when it lists a model; one that cannot be reached does not."""
        try:
            models = self._client.models.list().data
        except openai.OpenAIError:
            return False
        states = []
        for model in models:
            status = getattr(model, "status", None)
            states.append(status.get("value") if isinstance(status, dict) else status)
        if any(state is not None for state in states):
            return "loaded" in states
        return bool(models)

    def use_model(self, name: str) -> None:
        """Name this model in every request from now on (after the user switched models)."""
        self.config = dataclasses.replace(self.config, model=name)
        self._remember(name)

    def _model(self) -> str:
        if self.config.model and not self.config.require_loaded:
            return self.config.model
        try:
            models = self._client.models.list().data
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(
                f"Could not reach the local model server at {self.config.base_url}. "
                "Check that the server is running and a model is loaded."
            ) from exc
        if not models:
            raise LLMUnavailableError("The model server is running but no model is loaded.")
        # With several models installed the first one listed is not necessarily the one in memory:
        # prefer the model the server reports as loaded.
        states = {}
        for model in models:
            status = getattr(model, "status", None)
            states[model.id] = status.get("value") if isinstance(status, dict) else status
        loaded = [name for name, state in states.items() if state == "loaded"]
        reports_states = any(state is not None for state in states.values())
        if self.config.require_loaded and reports_states:
            if not loaded:
                last = self._last_model(list(states))
                if last is None:
                    raise LLMUnavailableError("No model is loaded. Load one with /load NAME (/load lists them).")
                return last  # naming it makes the server load it: the model the user had last
            if self.config.model and self.config.model not in loaded:
                # Another model is in memory and this brain names its own: naming it makes the server
                # change over (one model is loaded at a time), which is what choosing this brain asked for.
                if self.config.model not in states:
                    raise LLMUnavailableError(f"The model {self.config.model} is not installed on the model server (/load lists what is).")
                self._remember(self.config.model)
                return self.config.model
        name = self.config.model or (loaded[0] if loaded else models[0].id)
        self._remember(name)
        return name

    def remembered_model(self, installed: list[str]) -> str | None:
        """The model a question would bring back when none is loaded, of those the server has."""
        return self._last_model(installed)

    def _last_model(self, installed: list[str]) -> str | None:
        """The model to bring back when none is loaded: the one this brain names, else the one that
        answered last. Only a model the server still has; None when there is nothing to go by."""
        if self.config.last_model_file is None:
            return None
        if self.config.model:
            return self.config.model if self.config.model in installed else None
        try:
            with open(self.config.last_model_file, encoding="utf-8") as f:
                remembered = f.read(MAX_MODEL_NAME_CHARS + 1).strip()
        except (OSError, UnicodeDecodeError):
            return None
        return remembered if remembered in installed else None

    def _remember(self, name: str) -> None:
        path = self.config.last_model_file
        if path is None or name == self._remembered or len(name) > MAX_MODEL_NAME_CHARS:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.write_text(name + "\n", encoding="utf-8")
        except OSError:
            return  # not being able to remember is no reason not to answer
        self._remembered = name

    def ask(self, prompt: str, system: str | None = None) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        reply = self.chat(messages)
        if not reply.content or not reply.content.strip():
            raise LLMUnavailableError("The model returned an empty reply.")
        return reply.content.strip()

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
             on_thought: Callable[[str], None] | None = None, on_text: Callable[[str], None] | None = None,
             *, before_send: Callable[[str], None] | None = None) -> ChatReply:  # fmt: skip
        """One turn. With ``on_thought`` the reply is streamed and each piece of the model's thinking
        is handed to it as it arrives (and each piece of what it writes to ``on_text``, when given);
        the reply returned is the same either way."""
        model = self._model()
        extra: dict[str, Any] = {}
        if tools:
            # "auto", never "required": when forced, the model invents arguments (step 0 probe).
            extra = {"tools": tools, "tool_choice": "auto"}
        fields = sampling(self.config.sampling_file)
        if fields:
            extra["extra_body"] = fields
        try:
            if on_thought is not None and not self._no_stream:
                try:
                    if before_send is not None:
                        before_send(model)
                    reply = self._streamed(model, messages, extra, on_thought, on_text, deadline=time.monotonic() + self.config.timeout_s)
                    self._has_streamed = True
                    return reply
                except openai.APIStatusError as exc:
                    if exc.status_code not in _NO_STREAM_STATUSES:
                        raise
                    # Asked again below, the plain way. A server that has never streamed for us is not
                    # asked to again; one that has refused this request for another reason (too long, say).
                    self._no_stream = not self._has_streamed
            if before_send is not None:
                before_send(model)
            resp = self._client.chat.completions.create(model=model, messages=messages, **extra)
        except _TooLong:
            raise LLMUnavailableError("The model exceeded its response time limit.") from None
        except openai.APITimeoutError as exc:  # subclass of APIConnectionError: check it first
            raise LLMUnavailableError(f"The model did not answer within {self.config.timeout_s:.0f} s.") from exc
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(
                f"Lost the connection to the local model server at {self.config.base_url}."
            ) from exc
        except openai.APIStatusError as exc:
            raise LLMError(f"The model server returned an error (HTTP {exc.status_code}).") from exc

        return self._plain(resp, model)

    @staticmethod
    def _plain(resp: Any, model: str) -> ChatReply:
        if not resp.choices:
            raise LLMUnavailableError("The model returned an empty reply.")
        choice = resp.choices[0]
        calls = [
            ToolCall(
                id=tc.id or f"call_{uuid.uuid4().hex[:12]}",
                name=tc.function.name,
                arguments=tc.function.arguments or "{}",
            )
            for tc in (choice.message.tool_calls or [])
            if getattr(tc, "function", None) is not None
        ]
        usage = resp.usage
        thinking = getattr(choice.message, "reasoning_content", None)
        return ChatReply(
            reasoning=thinking[:MAX_REASONING_CHARS] if isinstance(thinking, str) and thinking else None,
            content=choice.message.content,
            tool_calls=calls,
            finish_reason=choice.finish_reason,
            model=resp.model or model,
            prompt_tokens=usage.prompt_tokens if usage else None,
            completion_tokens=usage.completion_tokens if usage else None,
        )

    def chat_long(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                  on_piece: Callable[[int], None] | None = None, silence_s: float | None = None, cap_s: float | None = None,
                  on_arguments: Callable[[str], None] | None = None, on_text: Callable[[str], None] | None = None,
                  *, before_send: Callable[[str], None] | None = None) -> ChatReply:  # fmt: skip
        """One turn of long work. Always streamed, so that how long it takes in all does not matter:
        it is given up on when nothing has arrived for ``silence_s``, or when it is still going after
        ``cap_s``. ``on_piece`` is told the size of each piece (thinking, text or a tool call's
        arguments) as it arrives: that it is alive, never what it says. ``on_arguments`` is handed
        each piece of a tool call's arguments, for a caller that shows its own work as it forms;
        ``on_text`` each piece of the answer's text, for one that shows the answer as it is written."""
        quiet, cap = long_limits()
        quiet, cap = silence_s or quiet, cap_s or cap
        model = self._model()
        extra: dict[str, Any] = {}
        if tools:
            extra = {"tools": tools, "tool_choice": "auto"}
        fields = sampling(self.config.sampling_file)
        if fields:
            extra["extra_body"] = fields
        minutes = f"{cap / 60:.0f} minutes" if cap >= 120 else f"{cap:.0f} s"
        try:
            try:
                # The client's timeout counts between two arrivals, not the whole answer.
                if before_send is not None:
                    before_send(model)
                return self._streamed(model, messages, extra, lambda _piece: None, on_text=on_text, client=self._client.with_options(timeout=quiet),
                                      deadline=time.monotonic() + cap, on_piece=on_piece, on_arguments=on_arguments)  # fmt: skip
            except openai.APIStatusError as exc:
                if exc.status_code not in _NO_STREAM_STATUSES:
                    raise
            # A server that will not stream: asked the plain way, with the whole cap to answer in.
            if before_send is not None:
                before_send(model)
            return self._plain(self._client.with_options(timeout=cap).chat.completions.create(model=model, messages=messages, **extra), model)
        except _TooLong:
            raise LLMUnavailableError(f"The model was still writing after {minutes}, so I stopped it.") from None
        except openai.APITimeoutError as exc:
            raise LLMUnavailableError(f"The model went silent for {quiet:.0f} s, so I stopped waiting.") from exc
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(f"Lost the connection to the local model server at {self.config.base_url}.") from exc
        except openai.APIStatusError as exc:
            raise LLMError(f"The model server returned an error (HTTP {exc.status_code}).") from exc
        except LLMError:
            raise
        except Exception as exc:  # the transport's own errors while a stream is read
            if "timeout" in type(exc).__name__.casefold() or "timed out" in str(exc).casefold():
                raise LLMUnavailableError(f"The model went silent for {quiet:.0f} s, so I stopped waiting.") from exc
            raise LLMUnavailableError(f"Lost the connection to the local model server at {self.config.base_url}.") from exc

    def _streamed(self, model: str, messages: list[dict[str, Any]], extra: dict[str, Any], on_thought: Callable[[str], None],
                  on_text: Callable[[str], None] | None = None, client: Any = None, deadline: float | None = None,
                  on_piece: Callable[[int], None] | None = None, on_arguments: Callable[[str], None] | None = None) -> ChatReply:  # fmt: skip
        """The same request as a stream: pieces are put together again, and the thinking is told as it comes."""
        stream = (client or self._client).chat.completions.create(model=model, messages=messages, stream=True,
                                                                  stream_options={"include_usage": True}, **extra)  # fmt: skip
        content: list[str] = []
        thinking: list[str] = []
        kept = 0
        calls: dict[int, dict[str, str]] = {}
        finish, said_model, usage, any_choice = None, "", None, False
        remaining = 2 * 1024 * 1024

        def count(*parts: str | None) -> None:
            nonlocal remaining
            # Bound small fragments too. Charging the JSON envelope per token
            # would prematurely cut off long answers with fine-grained deltas.
            remaining -= 8 + sum(len(value.encode("utf-8")) for value in parts if isinstance(value, str))
            if remaining < 0:
                raise LLMUnavailableError("The streamed reply exceeded 2 MiB.")

        try:
            for chunk in stream:
                if deadline is not None and time.monotonic() > deadline:
                    raise _TooLong
                usage = getattr(chunk, "usage", None) or usage
                said_model = getattr(chunk, "model", None) or said_model
                for choice in getattr(chunk, "choices", None) or []:
                    any_choice = True
                    finish = choice.finish_reason or finish
                    delta = choice.delta
                    if delta is None:
                        continue
                    piece = getattr(delta, "reasoning_content", None)
                    count(piece, delta.content)
                    if isinstance(piece, str) and piece:
                        if kept < MAX_REASONING_CHARS:
                            thinking.append(piece)
                            kept += len(piece)
                        on_thought(piece)
                        if on_piece is not None:
                            on_piece(len(piece))
                    if isinstance(delta.content, str) and delta.content:
                        if on_piece is not None:
                            on_piece(len(delta.content))
                        content.append(delta.content)
                        if on_text is not None:
                            on_text(delta.content)
                    for part in delta.tool_calls or []:
                        count(part.id)
                        call = calls.setdefault(part.index if isinstance(part.index, int) else len(calls), {"id": "", "name": "", "arguments": ""})
                        call["id"] = part.id or call["id"]
                        function = getattr(part, "function", None)
                        if function is not None:
                            count(function.name, function.arguments)
                            call["name"] += function.name or ""
                            call["arguments"] += function.arguments or ""
                            if on_piece is not None and function.arguments:
                                on_piece(len(function.arguments))
                            if on_arguments is not None and function.arguments:
                                on_arguments(function.arguments)
        finally:
            stream.close()
        if not any_choice:
            raise LLMUnavailableError("The model returned an empty reply.")
        return ChatReply(
            content="".join(content) or None,
            tool_calls=[ToolCall(id=c["id"] or f"call_{uuid.uuid4().hex[:12]}", name=c["name"], arguments=c["arguments"] or "{}")
                        for _, c in sorted(calls.items()) if c["name"]],  # fmt: skip
            finish_reason=finish,
            model=said_model or model,
            prompt_tokens=usage.prompt_tokens if usage else None,
            completion_tokens=usage.completion_tokens if usage else None,
            reasoning="".join(thinking)[:MAX_REASONING_CHARS] or None,
        )
