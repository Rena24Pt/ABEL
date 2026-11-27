"""Phase 0 tests: they run without a model server, using a tiny fake one."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from kiri_core.__main__ import main
from kiri_core.llm import LLMConfig, LLMUnavailableError, LocalLLM


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _FakeLMStudio(BaseHTTPRequestHandler):
    models: list[str] = ["qwen3.6-35b-a3b"]
    reply: str = "Hi, I'm Mr. Kiri."

    def log_message(self, *args) -> None:  # keep test output quiet
        pass

    def _send(self, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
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
        self._send({
            "id": "x", "object": "chat.completion", "created": 0, "model": req["model"],
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": self.reply}}],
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
