"""Phase 0 tests: they run without a model server, using a tiny fake one."""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from abel_core.llm import ChatReply, LLMConfig, LLMError, LLMUnavailableError, LocalLLM, ToolCall


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _FakeLMStudio(BaseHTTPRequestHandler):
    models: list[str] = ["qwen3.6-35b-a3b"]
    reply: str | None = "Hi, I'm ABEL."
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
    assert _llm(fake_server).ask("hi", system="sys") == "Hi, I'm ABEL."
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
    assert reply.content == "Hi, I'm ABEL."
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


# --- long work: streamed, given up on only after silence or the overall cap ---------------------------


class _Streaming(BaseHTTPRequestHandler):
    """A server that writes a tool call's arguments piece by piece, waiting ``gaps[i]`` before piece i."""

    gaps: list[float] = []
    refuses_streams = False

    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        data = json.dumps({"object": "list", "data": [{"id": "m", "object": "model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        call = {"index": 0, "id": "c1", "type": "function", "function": {"name": "course_plan", "arguments": ""}}
        if not req.get("stream") or self.refuses_streams:
            status = 200 if not req.get("stream") else 400
            call["function"]["arguments"] = "".join(str(n) for n in range(len(self.gaps)))
            body = {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                    "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": [call]}}]}
            data = json.dumps(body if status == 200 else {"error": {"message": "no streams"}}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def piece(delta: dict, finish: str | None = None) -> None:
            chunk = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
            self.wfile.flush()

        try:
            piece({"role": "assistant", "tool_calls": [call]})
            for n, gap in enumerate(self.gaps):
                time.sleep(gap)
                piece({"tool_calls": [{"index": 0, "function": {"arguments": str(n)}}]})
            piece({}, "tool_calls")
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            pass  # the client gave up: that is what some of these tests are about


@pytest.fixture
def streaming():
    server = HTTPServer(("127.0.0.1", 0), _Streaming)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def _long(server) -> LocalLLM:
    host, port = server.server_address
    # The chat's own timeout is far shorter than the answers below take: long work must not use it.
    return LocalLLM(LLMConfig(base_url=f"http://{host}:{port}/v1", timeout_s=0.3, model="m"))


def test_long_work_that_answers_slowly_but_steadily_succeeds(streaming, monkeypatch):
    # In the time scale of the test: an answer taking 3 s, with a chat timeout of 0.3 s and 1 s of silence
    # allowed (in real use: 90 s of steady writing against 60 s of silence).
    monkeypatch.setattr(_Streaming, "gaps", [0.15] * 20)
    sizes: list[int] = []
    started = time.monotonic()
    reply = _long(streaming).chat_long([{"role": "user", "content": "plan"}], tools=[{"type": "function", "function": {"name": "course_plan"}}],
                                       on_piece=sizes.append, silence_s=1.0, cap_s=30.0)  # fmt: skip
    assert time.monotonic() - started > 2.5
    assert reply.tool_calls[0].name == "course_plan" and reply.tool_calls[0].arguments == "".join(str(n) for n in range(20))
    assert len(sizes) == 20 and all(size > 0 for size in sizes)


def test_long_work_that_goes_silent_fails_with_a_clear_message(streaming, monkeypatch):
    monkeypatch.setattr(_Streaming, "gaps", [0.05, 0.05, 5.0, 0.05])
    started = time.monotonic()
    with pytest.raises(LLMUnavailableError, match=r"went silent for 1 s"):
        _long(streaming).chat_long([{"role": "user", "content": "plan"}], silence_s=1.0, cap_s=30.0)
    assert time.monotonic() - started < 3.0  # after the silence, not after the server's own time


def test_long_work_is_stopped_at_its_overall_cap(streaming, monkeypatch):
    monkeypatch.setattr(_Streaming, "gaps", [0.1] * 60)
    started = time.monotonic()
    with pytest.raises(LLMUnavailableError, match="still writing after 1 s"):
        _long(streaming).chat_long([{"role": "user", "content": "plan"}], silence_s=0.8, cap_s=1.0)
    assert time.monotonic() - started < 3.0


def test_long_work_asks_a_server_that_will_not_stream_the_plain_way(streaming, monkeypatch):
    monkeypatch.setattr(_Streaming, "gaps", [0.0] * 4)
    monkeypatch.setattr(_Streaming, "refuses_streams", True)
    reply = _long(streaming).chat_long([{"role": "user", "content": "plan"}], silence_s=1.0, cap_s=10.0)
    assert reply.tool_calls[0].arguments == "0123"


def test_the_limits_of_long_work_can_be_set_and_nonsense_is_ignored(monkeypatch):
    from abel_core import llm as llm_module

    assert llm_module.long_limits() == (120.0, 600.0)
    monkeypatch.setenv("ABEL_LLM_SILENCE_S", "90")
    monkeypatch.setenv("ABEL_LLM_LONG_CAP_S", "1200")
    assert llm_module.long_limits() == (90.0, 1200.0)
    monkeypatch.setenv("ABEL_LLM_SILENCE_S", "soon")
    monkeypatch.setenv("ABEL_LLM_LONG_CAP_S", "0")
    assert llm_module.long_limits() == (120.0, 600.0)


def test_auto_selected_model_cannot_change_on_retry(fake_server, monkeypatch):
    from types import SimpleNamespace
    from abel_core.local_request import LocalRequest

    local = _llm(fake_server, require_loaded=True)
    request = LocalRequest.capture(SimpleNamespace(llm=local))
    messages = [{"role": "user", "content": "synthetic"}]
    request.chat(messages)
    first = fake_server.last_request
    monkeypatch.setattr(_FakeLMStudio, "models", ["replacement"])
    with pytest.raises(LLMUnavailableError, match="original local model"):
        request.chat(messages)
    assert fake_server.last_request is first


def test_stream_fallback_rechecks_before_sending(streaming, monkeypatch):
    from types import SimpleNamespace
    from abel_core.local_request import LocalRequest

    agent = SimpleNamespace(llm=_long(streaming), rest=SimpleNamespace(active=False))
    posts = []
    original = _Streaming.do_POST

    def refuse(handler):
        posts.append(handler.path)
        agent.rest.active = True
        original(handler)

    monkeypatch.setattr(_Streaming, "refuses_streams", True)
    monkeypatch.setattr(_Streaming, "do_POST", refuse)
    with pytest.raises(LLMUnavailableError, match="resting"):
        LocalRequest.capture(agent).chat_long([{"role": "user", "content": "synthetic"}])
    assert len(posts) == 1
