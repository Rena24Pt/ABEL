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

Levels above ``read`` need the user's yes. ``change`` and ``cloud`` tools describe
themselves (``describe``), the registry asks a ``Confirmer``, and only a literal ``True``
lets the tool run: no confirmer, any other answer or a crash in the confirmer all mean No.
"""

from __future__ import annotations

import inspect
import json
import re
import uuid
from abc import ABC, abstractmethod
import dataclasses
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, ClassVar, Protocol

from pydantic import BaseModel, ValidationError

from kiri_core.permissions import DONT_ASK_TOOLS

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class PermissionLevel(StrEnum):
    READ = "read"  # runs without asking
    CHANGE = "change"  # changes something (a commit, a push, a file): needs confirmation every time
    CLOUD = "cloud"  # sends data off the machine and costs money: needs confirmation every time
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
    # Set when the result *is* the reply to the user (a cloud answer): the agent returns it as is,
    # instead of handing it to the local model to rewrite.
    final_answer: str | None = None
    # Set when the result itself is local-only knowledge (the system map): from then on the
    # conversation cannot be sent out by the model, as after reading a local-only folder.
    local_only: bool = False
    # False when a change ran without the question, because the owner set that tool to "don't ask".
    asked: bool = True


@dataclass(frozen=True)
class ConfirmRequest:
    """What the user is shown before a tool above the ``read`` level runs."""

    id: str
    action: str  # the tool's name
    level: PermissionLevel
    summary: str  # one line
    details: tuple[tuple[str, str], ...] = ()  # (label, value) pairs, e.g. ("Task", the exact text sent)


class Confirmer(Protocol):
    def confirm(self, request: ConfirmRequest) -> bool: ...


class Tool(ABC):
    name: ClassVar[str]
    level: ClassVar[PermissionLevel]
    Params: ClassVar[type[BaseModel]]
    # True for tools whose arguments leave the machine (a cloud task, a link's address). They are
    # refused once the conversation has read from a local-only folder.
    sends_out: ClassVar[bool] = False
    # False for tools whose result holds nothing that was read from a file, a page or another
    # program's output: names, sizes, "started". After such a result a low-risk action may still go
    # without the question; after any other, it asks (what was read could be speaking: principle 6).
    gives_content: ClassVar[bool] = True

    def quiet(self, params: BaseModel) -> bool:
        """May this one call go without the question, by the tool's own rule (not the owner's
        "don't ask" list)? The agent still decides whether the moment allows it."""
        return False

    @abstractmethod
    def run(self, params: BaseModel) -> ToolResult: ...

    def describe(self, params: BaseModel) -> tuple[str, list[tuple[str, str]]]:
        """For tools above ``read``: a one-line summary and (label, value) details for the confirmation.

        Runs before the user is asked, so it is also where a tool refuses a request outright
        (raise ``ToolError``): the user is never asked about something that cannot be done.
        """
        raise NotImplementedError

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
        if tool.level is not PermissionLevel.READ and type(tool).describe is Tool.describe:
            raise ValueError(f"Tool {name!r} needs confirmation, so it must implement describe()")
        self._tools[name] = tool

    def names(self) -> list[str]:
        return list(self._tools)

    def gives_content(self, name: str) -> bool:
        tool = self._tools.get(name)
        return tool is None or bool(tool.gives_content)

    def sends_out(self, name: str) -> bool:
        tool = self._tools.get(name)
        return bool(tool and tool.sends_out)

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

    def call(
        self, name: str, arguments: str | dict[str, Any], confirm: Confirmer | None = None, unasked: bool = False
    ) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError("unknown_tool", f"There is no tool called {name!r}.")
        params = _validate(tool, arguments)
        if tool.level is PermissionLevel.READ:
            return tool.run(params)
        summary, details = tool.describe(params)  # the tool's own pre-checks run here
        # A tool may say that this one call needs no question (the user's own request to a brain they
        # marked as trusted). The checks above ran all the same; only the question is left out.
        preapproved = getattr(tool, "preapproved", None)
        if preapproved is not None and preapproved(params) is True:
            return tool.run(params)
        # The owner set this tool to "don't ask" and the caller says the moment allows it. Only the
        # low-risk tools can be set so, whatever the caller says; the tool's own checks ran above.
        if unasked and tool.level is PermissionLevel.CHANGE and (tool.name in DONT_ASK_TOOLS or tool.quiet(params) is True):
            return dataclasses.replace(tool.run(params), asked=False)
        if confirm is None:
            raise ToolError("needs_confirmation", "That action needs your confirmation, and nobody can be asked.")
        request = ConfirmRequest(
            id=uuid.uuid4().hex[:12],
            action=tool.name,
            level=tool.level,
            summary=str(summary),
            details=tuple((str(label), str(value)) for label, value in details),
        )
        try:
            approved = confirm.confirm(request) is True  # a literal True, nothing "truthy"
        except Exception:
            approved = False
        if not approved:
            raise ToolError("declined", "The user declined that action.")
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
