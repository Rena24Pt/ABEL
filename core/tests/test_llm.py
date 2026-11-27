"""Phase 0 tests: they run without a model server, using a tiny fake one."""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from kiri_core.__main__ import main
from kiri_core.llm import ChatReply, LLMConfig, LLMError, LLMUnavailableError, LocalLLM, ToolCall


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _FakeLMStudio(BaseHTTPRequestHandler):
    models: list[str] = ["qwen3.6-35b-a3b"]
    reply: str | None = "Hi, I'm Mr. Kiri."
    tool_calls: list[dict] | None = None
    status: int = 200
    delay_s: float = 0.0

    def log_message(self, *args) -> None:  # keep test output quiet
        pass

    def _send(self, body: dict, status: int = 200) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._send({"object": "list", "data": [{"id": m, "object": "model"} for m in self.models]})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(length))
        self.server.last_request = req  # type: ignore[attr-defined]
        time.sleep(self.delay_s)
        if self.status != 200:
            self._send({"error": {"message": "boom", "type": "server_error"}}, status=self.status)
            return
        message = {"role": "assistant", "content": self.reply}
        if self.tool_calls:
            message["tool_calls"] = self.tool_calls
        self._send({
            "id": "x", "object": "chat.completion", "created": 0, "model": req["model"],
            "choices": [{"index": 0, "finish_reason": "tool_calls" if self.tool_calls else "stop",
                         "message": message}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
        })


@pytest.fixture
def fake_server():
    server = HTTPServer(("127.0.0.1", 0), _FakeLMStudio)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()


def _llm(server, **kw) -> LocalLLM:
    host, port = server.server_address
    return LocalLLM(LLMConfig(base_url=f"http://{host}:{port}/v1", timeout_s=5, **kw))


def test_ask_returns_text_and_uses_loaded_model(fake_server):
    assert _llm(fake_server).ask("hi", system="sys") == "Hi, I'm Mr. Kiri."
    req = fake_server.last_request
    assert req["model"] == "qwen3.6-35b-a3b"
    assert req["messages"][0] == {"role": "system", "content": "sys"}


def test_explicit_model_overrides_server_list(fake_server):
    _llm(fake_server, model="gpt-oss-20b").ask("hi")
    assert fake_server.last_request["model"] == "gpt-oss-20b"


def test_no_model_loaded_gives_clear_error(fake_server, monkeypatch):
    monkeypatch.setattr(_FakeLMStudio, "models", [])
    with pytest.raises(LLMUnavailableError, match="no model"):
        _llm(fake_server).ask("hi")


def test_empty_reply_is_an_error(fake_server, monkeypatch):
    monkeypatch.setattr(_FakeLMStudio, "reply", "")
    with pytest.raises(LLMUnavailableError, match="empty"):
        _llm(fake_server).ask("hi")


def test_server_down_gives_clear_error_not_a_crash():
    llm = LocalLLM(LLMConfig(base_url=f"http://127.0.0.1:{_free_port()}/v1", timeout_s=2))
    with pytest.raises(LLMUnavailableError, match="model server"):
        llm.ask("hi")


def test_cli_returns_1_and_prints_error_when_server_down(monkeypatch, capsys):
    monkeypatch.setenv("KIRI_LLM_BASE_URL", f"http://127.0.0.1:{_free_port()}/v1")
    assert main(["hi"]) == 1
    assert "[error]" in capsys.readouterr().err


# --- chat with tools (phase 1, step 5) -------------------------------------------------

TOOLS = [{"type": "function", "function": {"name": "read_file", "description": "Read.", "parameters": {
    "type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]


def test_chat_sends_tools_with_auto_choice_and_parses_tool_calls(fake_server, monkeypatch):
    monkeypatch.setattr(_FakeLMStudio, "reply", None)
    monkeypatch.setattr(_FakeLMStudio, "tool_calls", [
        {"id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "~/x"}'}},
        {"id": "call_2", "type": "function", "function": {"name": "list_dir", "arguments": '{"folder": "~"}'}},
    ])
    reply = _llm(fake_server).chat([{"role": "user", "content": "hi"}], tools=TOOLS)
    assert reply.tool_calls == [
        ToolCall(id="call_1", name="read_file", arguments='{"path": "~/x"}'),
        ToolCall(id="call_2", name="list_dir", arguments='{"folder": "~"}'),
    ]
    assert reply.content is None
    assert reply.finish_reason == "tool_calls"
    req = fake_server.last_request
    assert req["tools"] == TOOLS
    assert req["tool_choice"] == "auto"


def test_chat_text_reply_with_usage(fake_server):
    reply = _llm(fake_server).chat([{"role": "user", "content": "hi"}])
    assert isinstance(reply, ChatReply)
    assert reply.content == "Hi, I'm Mr. Kiri."
    assert reply.tool_calls == []
    assert reply.model == "qwen3.6-35b-a3b"
    assert (reply.prompt_tokens, reply.completion_tokens) == (12, 3)


def test_chat_without_tools_sends_no_tool_fields(fake_server):
    _llm(fake_server).chat([{"role": "user", "content": "hi"}], tools=None)
    assert "tools" not in fake_server.last_request
    assert "tool_choice" not in fake_server.last_request


def test_chat_fills_in_a_missing_tool_call_id(fake_server, monkeypatch):
    monkeypatch.setattr(_FakeLMStudio, "tool_calls", [
        {"id": "", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}])
    [call] = _llm(fake_server).chat([{"role": "user", "content": "hi"}], tools=TOOLS).tool_calls
    assert call.id


def test_chat_server_error_status_is_an_llm_error(fake_server, monkeypatch):
    monkeypatch.setattr(_FakeLMStudio, "status", 500)
    with pytest.raises(LLMError, match="HTTP 500") as info:
        _llm(fake_server).chat([{"role": "user", "content": "hi"}])
    assert not isinstance(info.value, LLMUnavailableError)


def test_chat_server_down_is_unavailable():
    llm = LocalLLM(LLMConfig(base_url=f"http://127.0.0.1:{_free_port()}/v1", timeout_s=2))
    with pytest.raises(LLMUnavailableError):
        llm.chat([{"role": "user", "content": "hi"}])


def test_unavailable_is_a_kind_of_llm_error():
    assert issubclass(LLMUnavailableError, LLMError)


def test_slow_model_is_reported_as_a_timeout_not_a_lost_connection(fake_server, monkeypatch):
    monkeypatch.setattr(_FakeLMStudio, "delay_s", 2.0)
    host, port = fake_server.server_address
    llm = LocalLLM(LLMConfig(base_url=f"http://{host}:{port}/v1", timeout_s=0.5, model="m"))
    with pytest.raises(LLMUnavailableError, match="did not answer"):
        llm.chat([{"role": "user", "content": "hi"}])
