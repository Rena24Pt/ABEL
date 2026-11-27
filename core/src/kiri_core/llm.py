"""Client for the local model server (OpenAI-compatible API: PolyStrata or LM Studio).

Phase 0: send a prompt, get text back, and fail with a clear message when the
server is down (e.g. the model was unloaded to play games).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import openai
from openai import OpenAI

DEFAULT_BASE_URL = "http://localhost:1234/v1"
DEFAULT_TIMEOUT_S = 60.0


class LLMUnavailableError(RuntimeError):
    """The local model server could not be reached or returned no usable answer."""


@dataclass(frozen=True)
class LLMConfig:
    base_url: str = DEFAULT_BASE_URL
    model: str | None = None  # None = use the first model the server reports as loaded
    timeout_s: float = DEFAULT_TIMEOUT_S

    @classmethod
    def from_env(cls) -> "LLMConfig":
        return cls(
            base_url=os.environ.get("KIRI_LLM_BASE_URL", DEFAULT_BASE_URL),
            model=os.environ.get("KIRI_LLM_MODEL") or None,
            timeout_s=float(os.environ.get("KIRI_LLM_TIMEOUT_S", DEFAULT_TIMEOUT_S)),
        )


class LocalLLM:
    def __init__(self, config: LLMConfig | None = None) -> None:
        self.config = config or LLMConfig.from_env()
        # Local servers ignore the API key, but the client requires a value.
        self._client = OpenAI(
            base_url=self.config.base_url,
            api_key="local",
            timeout=self.config.timeout_s,
            max_retries=0,
        )

    def loaded_models(self) -> list[str]:
        try:
            return [m.id for m in self._client.models.list().data]
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(
                f"Could not reach the local model server at {self.config.base_url}. "
                "Check that the server is running and a model is loaded."
            ) from exc

    def _model(self) -> str:
        if self.config.model:
            return self.config.model
        models = self.loaded_models()
        if not models:
            raise LLMUnavailableError("The model server is running but no model is loaded.")
        return models[0]

    def ask(self, prompt: str, system: str | None = None) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        try:
            resp = self._client.chat.completions.create(model=self._model(), messages=messages)
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(
                f"Lost the connection to the local model server at {self.config.base_url}."
            ) from exc
        except openai.APITimeoutError as exc:
            raise LLMUnavailableError(
                f"The model did not answer within {self.config.timeout_s:.0f} s."
            ) from exc
        content = resp.choices[0].message.content if resp.choices else None
        if not content:
            raise LLMUnavailableError("The model returned an empty reply.")
        return content.strip()
