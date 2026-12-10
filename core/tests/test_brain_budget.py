"""Tests for the budget of priced brains (phase 2c, step 6): API models cost money per token."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from abel_core.__main__ import main
from abel_core.audit import AuditLog
from abel_core.brains import BrainError, Brains
from abel_core.cloud import CloudConfig, CloudResult, CloudService
from abel_core.context import Context
from abel_core.llm import ChatReply, ToolCall
from abel_core.permissions import Policy
from abel_core.session import Session
from abel_core.tools import ToolError

from fakes import FakeLLM

# Prices chosen so that the arithmetic is easy to follow: one prompt token costs 0.10 dollars and one
# answer token 0.50 dollars. A reply of 10 prompt tokens and 2 answer tokens costs exactly 2 dollars.
BRAINS = """
[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.paid]
kind = "tools"
url = "http://127.0.0.1:9000/v1"
model = "big-model"
usd_per_mtok_in = 100000
usd_per_mtok_out = 500000
{extra}
"""


def said(content: str, prompt: int | None = 10, completion: int | None = 2) -> ChatReply:
    return ChatReply(content=content, finish_reason="stop", model="fake", prompt_tokens=prompt, completion_tokens=completion)


def wants(tool: str, arguments: dict, n: int = 0) -> ChatReply:
    return ChatReply(content=None, tool_calls=[ToolCall(id=f"c{n}", name=tool, arguments=json.dumps(arguments))],
                     finish_reason="tool_calls", model="fake", prompt_tokens=10, completion_tokens=0)  # fmt: skip


class Backend:
    name, modes = "fake", ("read_only",)

    def run(self, request):
        return CloudResult(text="cloud answer", ok=True, cost_usd=0.0)


def load(tmp_path: Path, extra: str = "") -> Brains:
    path = tmp_path / "brains.toml"
    path.write_text(BRAINS.format(extra=extra))
    return Brains.load(config_path=path, env={})


def make(tmp_path: Path, *script: ChatReply, extra: str = "", **config):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    audit = AuditLog(tmp_path / "audit.jsonl")
    brains = load(tmp_path, extra)
    config.setdefault("budget_per_day_usd", 5.0)
    config.setdefault("budget_per_request_usd", 100.0)
    cloud = CloudService(policy, CloudConfig(workspace=home / "ws", **config), Backend(), audit, brains=brains)
    llm = FakeLLM(*script)
    s = Session(policy=policy, audit=audit, brains=brains, context=Context(), cloud=cloud, llm_factory=lambda brain: llm)
    agent = s.agent()
    s.switch(agent, "paid")
    return s, agent, llm, cloud


def events(tmp_path: Path, kind: str) -> list[dict]:
    lines = (tmp_path / "audit.jsonl").read_text().splitlines()
    return [e for e in map(json.loads, lines) if e["event"] == kind]


# --- settings --------------------------------------------------------------------------------


def test_prices_and_a_budget_are_read(tmp_path) -> None:
    paid = load(tmp_path, "budget_per_request = 0.25").all["paid"]
    assert (paid.usd_per_mtok_in, paid.usd_per_mtok_out, paid.budget_per_request) == (100000.0, 500000.0, 0.25)
    assert load(tmp_path).all["main"].usd_per_mtok_in is None


@pytest.mark.parametrize(
    "block",
    [
        'kind = "tools"\nurl = "http://127.0.0.1:1/v1"\nusd_per_mtok_in = 1\n',  # one price without the other
        'kind = "tools"\nurl = "http://127.0.0.1:1/v1"\nusd_per_mtok_in = -1\nusd_per_mtok_out = 1\n',
        'kind = "tools"\nurl = "http://127.0.0.1:1/v1"\nusd_per_mtok_in = "cheap"\nusd_per_mtok_out = 1\n',
        'kind = "tools"\nurl = "http://127.0.0.1:1/v1"\nusd_per_mtok_in = true\nusd_per_mtok_out = 1\n',
        'kind = "claude-code"\nusd_per_mtok_in = 1\nusd_per_mtok_out = 1\n',
    ],
)
def test_bad_prices_fail_closed(tmp_path, block: str) -> None:
    with pytest.raises(BrainError):
        load(tmp_path, "\n[brains.x]\n" + block)


def test_free_models_can_have_a_price_of_zero(tmp_path) -> None:
    x = load(tmp_path, '\n[brains.x]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\nusd_per_mtok_in = 0\nusd_per_mtok_out = 0\n').all["x"]
    assert (x.usd_per_mtok_in, x.usd_per_mtok_out) == (0.0, 0.0)


# --- counting ----------------------------------------------------------------------------------


def test_an_answer_from_a_priced_brain_has_a_cost_and_it_is_logged(tmp_path) -> None:
    _, agent, _, cloud = make(tmp_path, said("hello"))
    reply = agent.handle("hi")
    assert reply.cost_usd == pytest.approx(2.0)
    (call,) = events(tmp_path, "model_call")
    assert call["cost_usd"] == pytest.approx(2.0) and call["brain"] == "paid"
    assert cloud.spent_today() == pytest.approx(2.0)


def test_every_model_call_of_a_request_counts(tmp_path, monkeypatch) -> None:
    _, agent, _, cloud = make(tmp_path, wants("list_dir", {"folder": "~"}), said("done"), budget_per_day_usd=50.0)
    reply = agent.handle("what is in my home?")
    assert reply.cost_usd == pytest.approx(1.0 + 2.0)  # 10 prompt tokens, then 10 + 2
    assert cloud.spent_today() == pytest.approx(3.0)


def test_a_brain_without_prices_costs_nothing_and_is_never_stopped(tmp_path) -> None:
    s, agent, llm, cloud = make(tmp_path, *[said("hello")] * 4, budget_per_day_usd=0.01)
    s.switch(agent, "main")
    for _ in range(4):
        reply = agent.handle("hi")
        assert reply.error_code is None and reply.cost_usd is None
    assert cloud.spent_today() == 0.0 and "cost_usd" not in events(tmp_path, "model_call")[0]


def test_missing_token_counts_are_estimated_not_counted_as_free(tmp_path) -> None:
    _, agent, _, cloud = make(tmp_path, said("an answer of some length", prompt=None, completion=None), budget_per_day_usd=1e9)
    reply = agent.handle("a question " * 30)
    (call,) = events(tmp_path, "model_call")
    assert reply.cost_usd > 0 and call["cost_estimated"] is True
    assert call["cost_usd"] >= 100 * 0.10  # the question alone is far more than 100 tokens' worth of text


# --- the caps ----------------------------------------------------------------------------------


def test_the_day_cap_stops_new_requests_before_the_model_is_called(tmp_path) -> None:
    _, agent, llm, _ = make(tmp_path, *[said("hello")] * 5, budget_per_day_usd=5.0)
    codes = [agent.handle("hi").error_code for _ in range(4)]  # 2, 4, 6 dollars: the third crosses the cap
    assert codes == [None, None, None, "budget_exceeded"]
    assert len(llm.calls) == 3


def test_the_day_cap_is_shared_with_the_cloud_agent(tmp_path) -> None:
    _, agent, _, cloud = make(tmp_path, said("hello"), said("hello"), budget_per_day_usd=5.0)
    agent.handle("hi")
    agent.handle("hi")  # 4 dollars spent on the priced brain
    with pytest.raises(ToolError) as info:
        cloud.prepare("review this", budget_usd=2.0)
    assert info.value.code == "budget_exceeded"
    assert cloud.prepare("review this", budget_usd=0.5).budget_usd == 0.5


def test_cloud_spending_counts_against_a_priced_brain(tmp_path) -> None:
    _, agent, llm, cloud = make(tmp_path, said("hello"), budget_per_day_usd=5.0)
    cloud.audit.log("cloud_run", cost_usd=5.0)
    assert agent.handle("hi").error_code == "budget_exceeded" and llm.calls == []


def test_the_request_cap_stops_a_request_that_keeps_going(tmp_path) -> None:
    loop = [wants("list_dir", {"folder": "~"}, n) for n in range(5)]
    _, agent, llm, _ = make(tmp_path, *loop, extra="budget_per_request = 1.5", budget_per_day_usd=1000.0)
    reply = agent.handle("keep looking")
    assert reply.error_code == "budget_exceeded"
    assert len(llm.calls) == 2  # 1 dollar, 2 dollars: over 1.5, so no third call
    assert "1.50" in reply.text


def test_a_brains_budget_is_in_the_users_currency(tmp_path) -> None:
    loop = [wants("list_dir", {"folder": "~"}, n) for n in range(5)]
    _, agent, llm, _ = make(tmp_path, *loop, extra="budget_per_request = 1.5", budget_per_day_usd=1000.0,
                            currency="EUR", usd_per_unit=2.0)  # fmt: skip
    agent.handle("keep looking")  # 1.5 euros are 3 dollars: three calls fit, the fourth does not
    assert len(llm.calls) == 3


def test_without_its_own_budget_the_general_request_budget_applies(tmp_path) -> None:
    loop = [wants("list_dir", {"folder": "~"}, n) for n in range(5)]
    _, agent, llm, _ = make(tmp_path, *loop, budget_per_request_usd=2.5, budget_per_day_usd=1000.0)
    assert agent.handle("keep looking").error_code == "budget_exceeded" and len(llm.calls) == 3


# --- what the user sees ------------------------------------------------------------------------


def run_cli(s: Session, *lines: str) -> str:
    queue = list(lines)

    def fake_input(prompt: str = "") -> str:
        if not queue:
            raise EOFError
        return queue.pop(0)

    out = io.StringIO()
    main([], agent_factory=s.agent, input_fn=fake_input, stdout=out, stderr=out)
    return out.getvalue()


def test_the_terminal_shows_what_an_answer_cost_and_the_prices(tmp_path) -> None:
    s, _, _, _ = make(tmp_path, said("hello"), said("hello"), currency="EUR", usd_per_unit=2.0)
    out = run_cli(s, "/brain", "hi", "/brain paid", "hi")
    assert "€1.00" in out and "estimate" in out  # 2 dollars at 2 dollars per euro
    assert out.count("this answer") == 1  # not for the free brain
    assert "$100000/$500000 per million tokens" in out


def test_the_guide_explains_prices() -> None:
    from abel_core import guide

    section = guide.topics()["brains"]
    assert "usd_per_mtok_in" in section and "usd_per_mtok_out" in section and "budget_per_day" in section
