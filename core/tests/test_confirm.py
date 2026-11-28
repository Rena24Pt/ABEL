"""Tests for the confirmation framework (phase 2, step 1).

Tools above the `read` level only run after the user says yes. Everything here fails
closed: no confirmer, a "maybe", a crash in the confirmer, all mean No.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, Field

from kiri_core.agent import Agent
from kiri_core.audit import AuditLog
from kiri_core.confirm import ConfirmRequest, DenyAll, TerminalConfirmer
from kiri_core.tools import PermissionLevel, Tool, ToolError, ToolRegistry, ToolResult

from fakes import FakeLLM, calls, text


class SendParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task: str = Field(max_length=200)


class SendAway(Tool):
    """Pretend cloud tool, for tests."""

    name = "send_away"
    level = PermissionLevel.CLOUD
    Params = SendParams

    def __init__(self) -> None:
        self.ran: list[str] = []

    def describe(self, params: SendParams) -> tuple[str, list[tuple[str, str]]]:
        if "forbidden" in params.task:
            raise ToolError("outgoing_blocked", "That cannot be sent.")
        return "Send a task to the cloud", [("Task", params.task), ("Leaves this machine", "yes")]

    def run(self, params: SendParams) -> ToolResult:
        self.ran.append(params.task)
        return ToolResult(data={"answer": "done"}, audit={"chars": 4})


class Overwrite(Tool):
    """Pretend change tool, for tests."""

    name = "overwrite"
    level = PermissionLevel.CHANGE
    Params = SendParams

    def __init__(self) -> None:
        self.ran = False

    def describe(self, params) -> tuple[str, list[tuple[str, str]]]:
        return "Overwrite something", [("Text", params.task)]

    def run(self, params) -> ToolResult:
        self.ran = True
        return ToolResult(data={})


class Recorder:
    """A confirmer that records what it was asked and answers with a fixed value."""

    def __init__(self, answer) -> None:
        self.answer = answer
        self.asked: list[ConfirmRequest] = []

    def confirm(self, request: ConfirmRequest):
        self.asked.append(request)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


@pytest.fixture
def tool() -> SendAway:
    return SendAway()


@pytest.fixture
def registry(tool: SendAway) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(tool)
    return reg


def error(registry: ToolRegistry, name: str, args: dict, confirm=None) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(name, args, confirm=confirm)
    return info.value


# --- registry ------------------------------------------------------------------------


def test_cloud_tool_does_not_run_without_a_confirmer(registry, tool) -> None:
    assert error(registry, "send_away", {"task": "x"}).code == "needs_confirmation"
    assert tool.ran == []


def test_cloud_tool_runs_after_approval(registry, tool) -> None:
    confirmer = Recorder(True)
    result = registry.call("send_away", {"task": "explain this"}, confirm=confirmer)
    assert result.data == {"answer": "done"}
    assert tool.ran == ["explain this"]
    [request] = confirmer.asked
    assert request.action == "send_away"
    assert request.level is PermissionLevel.CLOUD
    assert request.summary == "Send a task to the cloud"
    assert request.details == (("Task", "explain this"), ("Leaves this machine", "yes"))
    assert request.id


def test_declined_means_not_run(registry, tool) -> None:
    assert error(registry, "send_away", {"task": "x"}, Recorder(False)).code == "declined"
    assert tool.ran == []


@pytest.mark.parametrize("answer", [None, 1, "yes", "y", [True], RuntimeError("confirmer crashed")])
def test_anything_but_a_literal_true_is_a_no(registry, tool, answer) -> None:
    assert error(registry, "send_away", {"task": "x"}, Recorder(answer)).code == "declined"
    assert tool.ran == []


def test_deny_all_confirmer(registry, tool) -> None:
    assert error(registry, "send_away", {"task": "x"}, DenyAll()).code == "declined"


def test_tool_precheck_refuses_before_the_user_is_asked(registry, tool) -> None:
    confirmer = Recorder(True)
    assert error(registry, "send_away", {"task": "forbidden thing"}, confirmer).code == "outgoing_blocked"
    assert confirmer.asked == []
    assert tool.ran == []


def test_invalid_arguments_never_reach_the_confirmer(registry, tool) -> None:
    confirmer = Recorder(True)
    assert error(registry, "send_away", {"task": "x", "extra": 1}, confirmer).code == "invalid_arguments"
    assert confirmer.asked == []


def change_registry() -> tuple[ToolRegistry, Overwrite]:
    reg, tool = ToolRegistry(), Overwrite()
    reg.register(tool)
    return reg, tool


def test_change_tools_run_after_a_yes() -> None:
    reg, tool = change_registry()
    confirmer = Recorder(True)
    reg.call("overwrite", {"task": "x"}, confirm=confirmer)
    assert tool.ran is True
    assert confirmer.asked[0].level is PermissionLevel.CHANGE
    assert confirmer.asked[0].summary == "Overwrite something"


@pytest.mark.parametrize("confirmer, code", [(None, "needs_confirmation"), (Recorder(False), "declined"),
                                             (Recorder("yes"), "declined"), (Recorder(RuntimeError("x")), "declined")])  # fmt: skip
def test_change_tools_do_not_run_without_a_clear_yes(confirmer, code: str) -> None:
    reg, tool = change_registry()
    assert error(reg, "overwrite", {"task": "x"}, confirmer).code == code
    assert tool.ran is False


def test_change_tool_must_describe_itself() -> None:
    class Silent(Overwrite):
        """No describe."""

        name = "silent_change"
        describe = Tool.describe

    with pytest.raises(ValueError, match="describe"):
        ToolRegistry().register(Silent())


def test_cloud_tool_must_describe_itself() -> None:
    class Silent(SendAway):
        """No describe."""

        name = "silent"
        describe = Tool.describe

    with pytest.raises(ValueError, match="describe"):
        ToolRegistry().register(Silent())


# --- terminal confirmer --------------------------------------------------------------


def ask(answer) -> tuple[bool, str]:
    out = io.StringIO()

    def fake_input(prompt: str = "") -> str:
        out.write(prompt)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    request = ConfirmRequest(
        id="c1", action="send_away", level=PermissionLevel.CLOUD, summary="Send a task to the cloud",
        details=(("Task", "explain \x1b[2Jthis"), ("Leaves this machine", "yes")),
    )  # fmt: skip
    return TerminalConfirmer(fake_input, out).confirm(request), out.getvalue()


@pytest.mark.parametrize("answer", ["y", "Y", "yes", " YES "])
def test_terminal_yes(answer: str) -> None:
    assert ask(answer)[0] is True


@pytest.mark.parametrize("answer", ["", "n", "no", "maybe", "yy", "sure", EOFError(), KeyboardInterrupt()])
def test_terminal_everything_else_is_no(answer) -> None:
    assert ask(answer)[0] is False


def test_terminal_shows_what_will_happen_with_escapes_neutralised() -> None:
    _, shown = ask("n")
    assert "Send a task to the cloud" in shown
    assert "Task" in shown and "explain" in shown
    assert "\x1b" not in shown
    assert "[y/N]" in shown


# --- audit ---------------------------------------------------------------------------


def events(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_confirmation_is_audited_around_the_tool_call(registry, tmp_path) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    audit.call_tool(registry, "r1", "send_away", {"task": "explain this"}, confirm=Recorder(True))
    request, response, call = events(audit.path)
    assert request["event"] == "confirm_request"
    assert request["tool"] == "send_away"
    assert request["level"] == "cloud"
    assert request["summary"] == "Send a task to the cloud"
    assert ["Task", "explain this"] in request["details"]
    assert response["event"] == "confirm_response"
    assert response["confirm_id"] == request["confirm_id"]
    assert response["approved"] is True
    assert call["event"] == "tool_call" and call["outcome"] == "ok"
    assert {request["request_id"], response["request_id"], call["request_id"]} == {"r1"}


def test_a_declined_confirmation_is_audited(registry, tmp_path) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    with pytest.raises(ToolError):
        audit.call_tool(registry, "r1", "send_away", {"task": "x"}, confirm=Recorder(False))
    _, response, call = events(audit.path)
    assert response["approved"] is False
    assert call["outcome"] == "error" and call["error_code"] == "declined"


def test_a_crashing_confirmer_is_audited_as_declined(registry, tmp_path) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    with pytest.raises(ToolError):
        audit.call_tool(registry, "r1", "send_away", {"task": "x"}, confirm=Recorder(RuntimeError("boom")))
    _, response, _ = events(audit.path)
    assert response["approved"] is False
    assert response["error"] == "RuntimeError"


# --- agent ---------------------------------------------------------------------------


def make_agent(llm, registry, tmp_path, confirmer=None) -> Agent:
    return Agent(llm, registry, AuditLog(tmp_path / "audit.jsonl"), confirmer=confirmer)


def test_agent_passes_the_confirmer_and_reports_a_decline_to_the_model(registry, tool, tmp_path) -> None:
    llm = FakeLLM(calls(("send_away", {"task": "x"})), text("Okay, I won't send it."))
    reply = make_agent(llm, registry, tmp_path, Recorder(False)).handle("send it")
    body = json.loads(llm.calls[1]["messages"][-1]["content"])
    assert body["ok"] is False and body["error_code"] == "declined"
    assert tool.ran == []
    assert reply.actions[0].error_code == "declined"


def test_agent_runs_the_tool_after_a_yes(registry, tool, tmp_path) -> None:
    llm = FakeLLM(calls(("send_away", {"task": "x"})), text("Sent."))
    make_agent(llm, registry, tmp_path, Recorder(True)).handle("send it")
    assert tool.ran == ["x"]


def test_agent_without_a_confirmer_fails_closed(registry, tool, tmp_path) -> None:
    llm = FakeLLM(calls(("send_away", {"task": "x"})), text("I can't."))
    make_agent(llm, registry, tmp_path).handle("send it")
    assert tool.ran == []
