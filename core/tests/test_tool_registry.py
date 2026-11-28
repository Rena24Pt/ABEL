"""Tests for the tool framework: every tool has a level, a Pydantic model and a description,
and invalid calls never reach the tool's code (principles 2 and 3 in docs/PRINCIPLES.md)."""

from __future__ import annotations

import json

import pytest
from pydantic import BaseModel, ConfigDict, Field

from kiri_core.tools import PermissionLevel, Tool, ToolError, ToolRegistry, ToolResult


class EchoParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(description="Text to echo back.", max_length=20)
    times: int = Field(default=1, ge=1, le=3)


class Echo(Tool):
    """Echo the given text back. Used only in tests."""

    name = "echo"
    level = PermissionLevel.READ
    Params = EchoParams

    def __init__(self) -> None:
        self.calls: list[EchoParams] = []

    def run(self, params: EchoParams) -> ToolResult:
        self.calls.append(params)
        return ToolResult(data={"text": params.text * params.times}, audit={"length": len(params.text)})


class Overwrite(Tool):
    """Pretend to change something. Used only in tests."""

    name = "overwrite"
    level = PermissionLevel.CHANGE
    Params = EchoParams

    def __init__(self) -> None:
        self.ran = False

    def describe(self, params) -> tuple[str, list[tuple[str, str]]]:
        return "Overwrite something", []

    def run(self, params: EchoParams) -> ToolResult:
        self.ran = True
        return ToolResult(data={}, audit={})


@pytest.fixture
def echo() -> Echo:
    return Echo()


@pytest.fixture
def registry(echo: Echo) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(echo)
    return reg


def error_of(registry: ToolRegistry, name: str, args) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(name, args)
    return info.value


# --- registration --------------------------------------------------------------------


def test_registered_tool_is_listed(registry: ToolRegistry) -> None:
    assert registry.names() == ["echo"]


def test_schema_is_openai_tool_format_from_the_pydantic_model(registry: ToolRegistry) -> None:
    [schema] = registry.schemas()
    assert schema["type"] == "function"
    fn = schema["function"]
    assert fn["name"] == "echo"
    assert fn["description"] == "Echo the given text back. Used only in tests."
    assert fn["parameters"]["additionalProperties"] is False
    assert fn["parameters"]["required"] == ["text"]
    assert fn["parameters"]["properties"]["text"]["maxLength"] == 20


def test_rejects_duplicate_names(registry: ToolRegistry) -> None:
    with pytest.raises(ValueError, match="already registered"):
        registry.register(Echo())


def test_rejects_tool_without_permission_level() -> None:
    class NoLevel(Echo):
        """No level."""

        level = "read"  # a plain string is not a PermissionLevel

    with pytest.raises(ValueError, match="permission level"):
        ToolRegistry().register(NoLevel())


def test_rejects_tool_without_description() -> None:
    class NoDoc(Echo):
        name = "nodoc"

    NoDoc.__doc__ = None
    with pytest.raises(ValueError, match="description"):
        ToolRegistry().register(NoDoc())


def test_rejects_params_that_are_not_a_pydantic_model() -> None:
    class BadParams(Echo):
        """Bad params."""

        name = "bad"
        Params = dict

    with pytest.raises(ValueError, match="Pydantic"):
        ToolRegistry().register(BadParams())


def test_rejects_params_that_allow_extra_fields() -> None:
    class Loose(BaseModel):
        text: str

    class LooseTool(Echo):
        """Loose."""

        name = "loose"
        Params = Loose

    with pytest.raises(ValueError, match="extra"):
        ToolRegistry().register(LooseTool())


@pytest.mark.parametrize("name", ["", "Has Space", "rm -rf", "a" * 65, "élan"])
def test_rejects_bad_tool_names(name: str) -> None:
    class Named(Echo):
        """Named."""

    Named.name = name
    with pytest.raises(ValueError, match="name"):
        ToolRegistry().register(Named())


# --- calling -------------------------------------------------------------------------


def test_call_with_json_string_arguments(registry: ToolRegistry) -> None:
    result = registry.call("echo", '{"text": "hi", "times": 2}')
    assert result.data == {"text": "hihi"}


def test_call_with_dict_arguments(registry: ToolRegistry) -> None:
    assert registry.call("echo", {"text": "hi"}).data == {"text": "hi"}


def test_unknown_tool(registry: ToolRegistry) -> None:
    err = error_of(registry, "delete_file", "{}")
    assert err.code == "unknown_tool"


@pytest.mark.parametrize(
    "args",
    [
        "not json",
        "[1, 2]",  # JSON, but not an object
        '{"text": "hi", "shell": "rm -rf ~"}',  # extra field
        '{"text": 5}',  # wrong type; strict mode does not coerce
        '{"text": "hi", "times": "2"}',  # no string-to-int coercion either
        '{"text": "hi", "times": 99}',  # out of range
        '{"text": "' + "x" * 21 + '"}',  # too long
        "{}",  # missing required field
    ],
)
def test_invalid_arguments_never_reach_the_tool(registry: ToolRegistry, echo: Echo, args: str) -> None:
    err = error_of(registry, "echo", args)
    assert err.code == "invalid_arguments"
    assert echo.calls == []


def test_invalid_argument_message_names_the_field_but_not_the_value(registry: ToolRegistry) -> None:
    err = error_of(registry, "echo", '{"text": "hi", "sneaky_field": "SECRET-VALUE"}')
    assert "sneaky_field" in str(err)
    assert "SECRET-VALUE" not in str(err)


def test_change_tools_do_not_run_without_confirmation(echo: Echo) -> None:
    # Phase 1 has no confirmation flow yet, so a change tool must fail closed.
    reg = ToolRegistry()
    tool = Overwrite()
    reg.register(tool)
    err = error_of(reg, "overwrite", '{"text": "hi"}')
    assert err.code == "needs_confirmation"
    assert tool.ran is False


def test_tool_errors_carry_a_code_and_a_safe_message() -> None:
    err = ToolError("not_found", "That file does not exist.")
    assert err.code == "not_found"
    assert str(err) == "That file does not exist."


def test_tool_result_data_is_json_serialisable(registry: ToolRegistry) -> None:
    json.dumps(registry.call("echo", '{"text": "hi"}').data)


def test_level_of_a_registered_and_an_unknown_tool(registry: ToolRegistry) -> None:
    assert registry.level_of("echo") is PermissionLevel.READ
    assert registry.level_of("delete_file") is None
