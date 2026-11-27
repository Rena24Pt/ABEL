"""Tests for the dev terminal (phase 1, step 6): `python -m kiri_core`."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from kiri_core.__main__ import MAX_INPUT_CHARS, main, sanitize
from kiri_core.agent import Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.llm import LLMUnavailableError
from kiri_core.permissions import Policy, PolicyError

from fakes import FakeLLM, calls, text


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    (home / "Documents/notes.md").write_text("buy milk\n")
    return home


def make(llm: FakeLLM, home: Path, tmp_path: Path) -> Agent:
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    return Agent(llm, build_registry(policy), AuditLog(tmp_path / "audit.jsonl"))


def scripted_input(*lines: str):
    """Stands in for input(): returns the lines, then raises EOFError like Ctrl-D."""
    queue = list(lines)

    def fake_input(prompt: str = "") -> str:
        if not queue:
            raise EOFError
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    return fake_input


def run(agent: Agent, argv: list[str], *lines) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, agent_factory=lambda: agent, input_fn=scripted_input(*lines), stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


# --- one-shot mode -------------------------------------------------------------------


def test_one_shot_prints_the_answer(home, tmp_path) -> None:
    code, out, err = run(make(FakeLLM(text("Hello!")), home, tmp_path), ["hi", "there"])
    assert code == 0
    assert out.strip().endswith("Hello!")
    assert err == ""


def test_one_shot_sends_all_arguments_as_one_message(home, tmp_path) -> None:
    llm = FakeLLM(text("ok"))
    run(make(llm, home, tmp_path), ["where", "is", "my", "config?"])
    assert llm.calls[0]["messages"][-1]["content"] == "where is my config?"


def test_one_shot_error_goes_to_stderr_with_exit_code_1(home, tmp_path) -> None:
    code, out, err = run(make(FakeLLM(LLMUnavailableError("The model server is down.")), home, tmp_path), ["hi"])
    assert code == 1
    assert "[error]" in err
    assert "model server is down" in err


def test_bad_policy_file_stops_with_exit_code_2(tmp_path) -> None:
    def broken():
        raise PolicyError("Invalid policy file: unknown key")

    out, err = io.StringIO(), io.StringIO()
    assert main(["hi"], agent_factory=broken, stdout=out, stderr=err) == 2
    assert "Invalid policy file" in err.getvalue()


def test_real_factory_reports_a_down_server(monkeypatch, capsys, tmp_path) -> None:
    # End to end with the real build: real policy loading, real audit (in the test XDG dir).
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("KIRI_LLM_BASE_URL", f"http://127.0.0.1:{port}/v1")
    assert main(["hi"]) == 1
    assert "[error]" in capsys.readouterr().err


# --- REPL ----------------------------------------------------------------------------


def test_repl_answers_and_exits_on_quit(home, tmp_path) -> None:
    code, out, _ = run(make(FakeLLM(text("Hello!")), home, tmp_path), [], "hi", "/quit")
    assert code == 0
    assert "kiri> Hello!" in out


def test_repl_exits_cleanly_on_ctrl_d(home, tmp_path) -> None:
    code, out, _ = run(make(FakeLLM(), home, tmp_path), [])
    assert code == 0


def test_repl_exits_cleanly_on_ctrl_c_at_the_prompt(home, tmp_path) -> None:
    code, _, _ = run(make(FakeLLM(), home, tmp_path), [], KeyboardInterrupt())
    assert code == 0


def test_ctrl_c_during_a_request_cancels_only_that_request(home, tmp_path) -> None:
    llm = FakeLLM(KeyboardInterrupt(), text("Still here."))
    code, out, _ = run(make(llm, home, tmp_path), [], "slow question", "next question")
    assert code == 0
    assert "[interrupted]" in out
    assert "kiri> Still here." in out


def test_repl_ignores_empty_lines(home, tmp_path) -> None:
    llm = FakeLLM(text("ok"))
    run(make(llm, home, tmp_path), [], "", "   ", "hi")
    assert len(llm.calls) == 1


def test_repl_help(home, tmp_path) -> None:
    _, out, _ = run(make(FakeLLM(), home, tmp_path), [], "/help")
    assert "/reset" in out and "/quit" in out


def test_repl_reset_forgets_the_conversation(home, tmp_path) -> None:
    llm = FakeLLM(text("first answer"), text("second answer"))
    agent = make(llm, home, tmp_path)
    run(agent, [], "first", "/reset", "second")
    users = [m["content"] for m in llm.calls[-1]["messages"] if m["role"] == "user"]
    assert users == ["second"]


def test_repl_unknown_command(home, tmp_path) -> None:
    llm = FakeLLM()
    _, out, _ = run(make(llm, home, tmp_path), [], "/rm -rf")
    assert "Unknown command" in out
    assert llm.calls == []


def test_repl_errors_are_shown_and_the_repl_continues(home, tmp_path) -> None:
    llm = FakeLLM(LLMUnavailableError("The model server is down."), text("Back online."))
    code, out, err = run(make(llm, home, tmp_path), [], "hi", "hi again")
    assert code == 0
    assert "model server is down" in err
    assert "kiri> Back online." in out


def test_too_long_input_is_refused_without_asking_the_model(home, tmp_path) -> None:
    llm = FakeLLM()
    _, out, _ = run(make(llm, home, tmp_path), [], "x" * (MAX_INPUT_CHARS + 1))
    assert "too long" in out
    assert llm.calls == []


# --- showing what actually ran -------------------------------------------------------


def test_tool_actions_are_shown_under_the_answer(home, tmp_path) -> None:
    llm = FakeLLM(
        calls(("read_file", {"path": "~/Documents/notes.md"}), ("read_file", {"path": "~/.ssh/id_ed25519"})),
        text("Your notes say buy milk."),
    )
    _, out, _ = run(make(llm, home, tmp_path), [], "notes?")
    assert "read_file path=~/Documents/notes.md → ok" in out
    assert "read_file path=~/.ssh/id_ed25519 → denied_path" in out


def test_no_tool_line_when_nothing_ran(home, tmp_path) -> None:
    _, out, _ = run(make(FakeLLM(text("Hi.")), home, tmp_path), [], "hi")
    assert "→" not in out


# --- terminal escape sequences -------------------------------------------------------


def test_escape_sequences_in_the_answer_are_neutralised(home, tmp_path) -> None:
    # OSC 52 writes to the clipboard; CSI sequences can rewrite what is on screen.
    evil = "ok\x1b]52;c;cm0gLXJmIH4=\x07 \x1b[2J\x1b[1A done\r fake"
    _, out, _ = run(make(FakeLLM(text(evil)), home, tmp_path), [], "hi")
    assert "\x1b" not in out
    assert "\x07" not in out
    assert "\r" not in out


def test_sanitize_keeps_newlines_tabs_and_unicode() -> None:
    assert sanitize("a\nb\tc é ✓") == "a\nb\tc é ✓"
    assert sanitize("a\x1bb\x00c\x9bd") == "a\\x1bb\\x00c\\x9bd"


def test_tool_arguments_are_sanitised_too(home, tmp_path) -> None:
    llm = FakeLLM(calls(("read_file", {"path": "~/\x1b[2Jx"})), text("ok"))
    _, out, _ = run(make(llm, home, tmp_path), [], "hi")
    assert "\x1b" not in out


def test_the_session_is_audited(home, tmp_path) -> None:
    agent = make(FakeLLM(text("Hello!")), home, tmp_path)
    run(agent, [], "hi")
    events = [json.loads(line)["event"] for line in agent.audit.path.read_text().splitlines()]
    assert events == ["request", "model_call", "reply"]
