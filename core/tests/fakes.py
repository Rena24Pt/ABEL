"""Shared test doubles: a scripted fake model and helpers to build its replies."""

from __future__ import annotations

import copy
import json

from kiri_core.llm import ChatReply, ToolCall


class FakeLLM:
    def __init__(self, *script) -> None:
        self.script = list(script)
        self.calls: list[dict] = []

    def chat(self, messages, tools=None) -> ChatReply:
        self.calls.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        step = self.script.pop(0)
        if isinstance(step, BaseException):  # includes KeyboardInterrupt
            raise step
        return step

    def sent(self) -> str:
        """Everything the model ever received, as one string."""
        return json.dumps([c["messages"] for c in self.calls])


def text(content: str) -> ChatReply:
    return ChatReply(content=content, finish_reason="stop", model="fake", prompt_tokens=10, completion_tokens=2)


def calls(*pairs: tuple[str, dict | str]) -> ChatReply:
    return ChatReply(
        content=None,
        tool_calls=[
            ToolCall(id=f"call_{i}", name=name, arguments=args if isinstance(args, str) else json.dumps(args))
            for i, (name, args) in enumerate(pairs)
        ],
        finish_reason="tool_calls",
        model="fake",
    )
