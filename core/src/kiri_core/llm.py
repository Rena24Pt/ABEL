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
import os
import uuid
from dataclasses import dataclass, field
from typing import Any

import openai
from openai import OpenAI

DEFAULT_BASE_URL = "http://localhost:1234/v1"
DEFAULT_TIMEOUT_S = 60.0


class LLMError(RuntimeError):
    """The model server failed to give a usable answer."""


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

    @classmethod
    def from_env(cls) -> "LLMConfig":
        return cls(
            base_url=os.environ.get("KIRI_LLM_BASE_URL", DEFAULT_BASE_URL),
            model=os.environ.get("KIRI_LLM_MODEL") or None,
            timeout_s=float(os.environ.get("KIRI_LLM_TIMEOUT_S", DEFAULT_TIMEOUT_S)),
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


class LocalLLM:
    def __init__(self, config: LLMConfig | None = None) -> None:
        self.config = config or LLMConfig.from_env()
        # Local servers ignore the API key, but the client requires a value.
        # Redirects are not followed: the conversation (and the key) go to the configured address only.
        self._client = OpenAI(
            base_url=self.config.base_url,
            api_key=self.config.api_key or "local",
            timeout=self.config.timeout_s,
            max_retries=0,
            http_client=openai.DefaultHttpxClient(follow_redirects=False),
        )

    def loaded_models(self) -> list[str]:
        try:
            return [m.id for m in self._client.models.list().data]
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(
                f"Could not reach the local model server at {self.config.base_url}. "
                "Check that the server is running and a model is loaded."
            ) from exc

    def use_model(self, name: str) -> None:
        """Name this model in every request from now on (after the user switched models)."""
        self.config = dataclasses.replace(self.config, model=name)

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
                raise LLMUnavailableError("No model is loaded. Load one with /load NAME (/load lists them).")
            if self.config.model and self.config.model not in loaded:
                raise LLMUnavailableError(f"The model {self.config.model} is not loaded. Load it with /load {self.config.model}.")
        if self.config.model:
            return self.config.model
        return loaded[0] if loaded else models[0].id

    def ask(self, prompt: str, system: str | None = None) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        reply = self.chat(messages)
        if not reply.content or not reply.content.strip():
            raise LLMUnavailableError("The model returned an empty reply.")
        return reply.content.strip()

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> ChatReply:
        model = self._model()
        extra: dict[str, Any] = {}
        if tools:
            # "auto", never "required": when forced, the model invents arguments (step 0 probe).
            extra = {"tools": tools, "tool_choice": "auto"}
        try:
            resp = self._client.chat.completions.create(model=model, messages=messages, **extra)
        except openai.APITimeoutError as exc:  # subclass of APIConnectionError: check it first
            raise LLMUnavailableError(f"The model did not answer within {self.config.timeout_s:.0f} s.") from exc
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(
                f"Lost the connection to the local model server at {self.config.base_url}."
            ) from exc
        except openai.APIStatusError as exc:
            raise LLMError(f"The model server returned an error (HTTP {exc.status_code}).") from exc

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
        return ChatReply(
            content=choice.message.content,
            tool_calls=calls,
            finish_reason=choice.finish_reason,
            model=resp.model or model,
            prompt_tokens=usage.prompt_tokens if usage else None,
            completion_tokens=usage.completion_tokens if usage else None,
        )
