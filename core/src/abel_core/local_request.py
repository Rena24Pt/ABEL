"""One local operation, including every retry. A switch can revoke it, never retarget it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from abel_core.brains import is_this_machine
from abel_core.llm import LLMUnavailableError, LocalLLM


@dataclass(frozen=True, repr=False)
class LocalRequest:
    agent: Any
    client: Any
    brain: Any
    config: Any
    endpoint: str | None
    model: str | None
    _bind_model: Callable[[str], None]
    cancelled: Callable[[], bool] | None

    @classmethod
    def capture(cls, agent: Any, cancelled: Callable[[], bool] | None = None) -> LocalRequest:
        client = getattr(agent, "llm", None)
        config = getattr(client, "config", None)
        model = getattr(config, "model", None)
        # Auto-selection happens on the worker, after /models. Bind its first choice once.
        selected = model

        def bind_model(name: str) -> None:
            nonlocal selected
            if selected is None:
                selected = name
            elif name != selected:
                raise LLMUnavailableError("The original local model is no longer available. Start again.")

        request = cls(agent, client, getattr(agent, "brain", None), config, getattr(config, "base_url", None), model, bind_model, cancelled)
        request.check()
        return request

    def check_model(self, name: str) -> None:
        self.check()
        self._bind_model(name)

    def check(self) -> None:
        if self.cancelled and self.cancelled():
            raise LLMUnavailableError("The local request was cancelled.")
        profiles = getattr(getattr(self.agent, "session", None), "brains", None)
        if getattr(getattr(self.agent, "rest", None), "active", False):
            raise LLMUnavailableError("I am resting. End rest mode before asking the local model again.")
        if (self.client is None or getattr(self.agent, "off_machine", False)
                or getattr(self.agent, "_retired", False)
                or getattr(self.agent, "llm", None) is not self.client
                or getattr(self.agent, "brain", None) is not self.brain
                or getattr(self.brain, "location", "local") != "local"
                or (profiles is not None and self.brain is not None and profiles.all.get(self.brain.name) != self.brain)
                or getattr(self.client, "config", None) is not self.config
                or getattr(self.config, "model", None) != self.model
                or getattr(self.config, "base_url", None) != self.endpoint
                or (self.endpoint is not None and not is_this_machine(self.endpoint))):
            raise LLMUnavailableError("The original local model is unavailable or has changed. Select a local model and try again.")

    def _call(self, method: Any, messages: list, **options: Any) -> Any:
        self.check()
        if isinstance(self.client, LocalLLM):
            options["before_send"] = self.check_model
        reply = method(messages, **options)
        self.check()
        return reply

    def chat(self, messages: list, **options: Any) -> Any:
        return self._call(self.client.chat, messages, **options)

    def chat_long(self, messages: list, **options: Any) -> Any:
        method = getattr(self.client, "chat_long", None)
        if method is None:
            options.pop("on_piece", None)
            options.pop("on_arguments", None)
            options.pop("on_text", None)
            return self.chat(messages, **options)
        return self._call(method, messages, **options)
