"""Tool framework: the only way the model can make the core do anything.

A tool is a class with:
- ``name``: what the model calls it (lowercase, ``snake_case``);
- ``level``: a ``PermissionLevel`` (there is no tool without one);
- ``Params``: a Pydantic model with ``extra="forbid"``; its JSON schema is what the
  model is given, and every call is validated against it before anything runs;
- a docstring: the description the model reads to decide when to use the tool;
- ``run(params)``: the code, which only ever receives validated parameters.

The registry is the single entry point (``call``). Invalid JSON, unknown tools, extra
or wrongly typed fields all stop there, so a bad call never partially executes.
``change`` tools fail closed until the confirmation flow exists (phase 6).
"""

from __future__ import annotations

import inspect
import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, ClassVar

from pydantic import BaseModel, ValidationError

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class PermissionLevel(StrEnum):
    READ = "read"  # runs without asking
    CHANGE = "change"  # needs the user's confirmation
    # "forbidden" is deliberately not a level: forbidden actions do not exist as tools.


class ToolError(Exception):
    """A tool call failed. ``code`` goes to the audit log; the message is safe to show the model."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ToolResult:
    data: dict[str, Any]  # sent to the model (JSON)
    audit: dict[str, Any] = field(default_factory=dict)  # summary for the audit log: never file contents


class Tool(ABC):
    name: ClassVar[str]
    level: ClassVar[PermissionLevel]
    Params: ClassVar[type[BaseModel]]

    @abstractmethod
    def run(self, params: BaseModel) -> ToolResult: ...

    @classmethod
    def description(cls) -> str:
        return inspect.cleandoc(cls.__doc__ or "")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        name = getattr(tool, "name", "")
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise ValueError(f"Tool name {name!r} must be snake_case ASCII, 1-64 characters")
        if name in self._tools:
            raise ValueError(f"Tool {name!r} is already registered")
        if not isinstance(getattr(tool, "level", None), PermissionLevel):
            raise ValueError(f"Tool {name!r} has no permission level (must be a PermissionLevel)")
        params = getattr(tool, "Params", None)
        if not (inspect.isclass(params) and issubclass(params, BaseModel)):
            raise ValueError(f"Tool {name!r}: Params must be a Pydantic model")
        if params.model_config.get("extra") != "forbid":
            raise ValueError(f"Tool {name!r}: Params must set extra='forbid'")
        if not tool.description():
            raise ValueError(f"Tool {name!r} has no description (docstring)")
        self._tools[name] = tool

    def names(self) -> list[str]:
        return list(self._tools)

    def level_of(self, name: str) -> PermissionLevel | None:
        tool = self._tools.get(name)
        return tool.level if tool else None

    def schemas(self) -> list[dict[str, Any]]:
        """Tool definitions in the OpenAI ``tools`` format."""
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description(),
                    "parameters": t.Params.model_json_schema(),
                },
            }
            for t in self._tools.values()
        ]

    def call(self, name: str, arguments: str | dict[str, Any]) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError("unknown_tool", f"There is no tool called {name!r}.")
        params = _validate(tool, arguments)
        if tool.level is not PermissionLevel.READ:
            raise ToolError("needs_confirmation", "That action needs your confirmation, which is not available yet.")
        return tool.run(params)


def _validate(tool: Tool, arguments: str | dict[str, Any]) -> BaseModel:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            raise ToolError("invalid_arguments", "The tool arguments are not valid JSON.") from None
    if not isinstance(arguments, dict):
        raise ToolError("invalid_arguments", "The tool arguments must be a JSON object.")
    try:
        return tool.Params.model_validate(arguments)
    except ValidationError as exc:
        # Field names and pydantic's message only: never echo the values back.
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}"
            for e in exc.errors(include_input=False, include_url=False)
        )
        raise ToolError("invalid_arguments", f"Invalid arguments for {tool.name}: {problems}") from None
