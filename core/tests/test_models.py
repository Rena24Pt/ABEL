"""Tests for choosing the local model (phase 2b, step 2).

A tiny fake model server stands in for PolyStrata (its /api/models routes) or for a plain
OpenAI-compatible server such as LM Studio (only /v1/models).
"""

from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from abel_core.__main__ import main
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.llm import LLMConfig, LocalLLM
from abel_core.models import ModelError, ModelManager
from abel_core.permissions import Policy

from fakes import FakeLLM, text


class _Server(BaseHTTPRequestHandler):
    """PolyStrata-like by default; set ``plain = True`` for a server with only /v1/models."""

    def log_message(self, *args) -> None:
        pass

    def _send(self, body: dict, status: int = 200) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        s = self.server
        if self.path == "/api/models" and not s.plain:
            self._send({"current": s.current, "models": [
                {"id": mid, "display_name": mid.title(), "status": self._status(mid), "current": mid == s.current,
                 "context": 32768, "ram_gb": 17.6, "vram_gb": {"least": 2.8, "all": 18.6}, "problem": s.problems.get(mid)}
                for mid in s.models]})  # fmt: skip
        elif self.path == "/v1/models":
            more = {"owned_by": "basalt", "context_length": 32768} if s.basalt else {}
            self._send({"object": "list", "data": [
                {"id": mid, "object": "model", "status": {"value": self._status(mid)}, **more} for mid in s.models]})  # fmt: skip
        else:
            self._send({"error": {"message": "not found"}}, 404)

    def _status(self, mid: str) -> str:
        s = self.server
        if mid in s.problems:
            return "unavailable"
        return "loaded" if (mid == s.current and s.loaded) else "unloaded"

    def do_POST(self) -> None:
        s = self.server
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        s.posts.append({"path": self.path, "body": body, "content_type": self.headers.get("Content-Type"),
                        "origin": self.headers.get("Origin")})  # fmt: skip
        ours = self.path.startswith("/v1/") if s.basalt else self.path.startswith("/api/models/")
        if (s.plain and not s.basalt) or not ours:
            self._send({"error": {"message": "not found"}}, 404)
        elif s.busy:
            self._send({"error": {"message": "a request is running or queued"}}, 409)
        elif self.path in ("/api/models/unload", "/v1/unload"):
            s.loaded = False
            self._send({"status": "unloaded"})
        elif body.get("model") not in s.models:
            self._send({"error": {"message": f"no model named {body.get('model')!r}"}}, 404)
        else:
            s.current, s.loaded = body["model"], True
            self._send({"status": "loaded", "model": {"id": s.current}})


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), _Server)
    srv.models = ["inkling-2-mini", "qwen-35b"]
    srv.current, srv.loaded, srv.plain, srv.busy = "inkling-2-mini", True, False, False
    srv.problems, srv.posts, srv.basalt = {}, [], False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def manager(server, **kw) -> ModelManager:
    host, port = server.server_address
    return ModelManager(f"http://{host}:{port}/v1", **kw)


# --- listing -------------------------------------------------------------------------


def test_lists_installed_models_with_status_and_needs(server) -> None:
    models = manager(server).list()
    assert [m.id for m in models] == ["inkling-2-mini", "qwen-35b"]
    first, second = models
    assert (first.status, first.current) == ("loaded", True)
    assert (second.status, second.current) == ("unloaded", False)
    assert first.name == "Inkling-2-Mini"
    assert first.context == 32768
    assert first.vram_gb == (2.8, 18.6)


def test_plain_server_falls_back_to_the_openai_list(server) -> None:
    server.plain = True
    m = manager(server)
    assert [x.id for x in m.list()] == ["inkling-2-mini", "qwen-35b"]
    assert m.list()[0].status == "loaded"
    assert m.can_load is False


def test_server_down_is_a_clear_error() -> None:
    with pytest.raises(ModelError) as info:
        ModelManager("http://127.0.0.1:9/v1", timeout_s=1).list()
    assert info.value.code == "server_unavailable"


def test_a_server_that_hung_is_not_waited_for_again_at_once() -> None:
    import socket
    import time

    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen(4)  # takes the connection, never answers
    manager = ModelManager(f"http://127.0.0.1:{silent.getsockname()[1]}/v1", timeout_s=0.3)
    try:
        for _ in range(2):
            began = time.monotonic()
            with pytest.raises(ModelError) as info:
                manager.list()
            took = time.monotonic() - began
        assert info.value.code == "server_unavailable" and took < 0.1, "the second look must not wait again"
        assert "did not answer" in str(info.value) and "try again" in str(info.value), "it says why, not 'could not reach'"
    finally:
        silent.close()


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://host/v1", "not a url", ""])
def test_only_http_servers_are_accepted(url: str) -> None:
    with pytest.raises(ModelError) as info:
        ModelManager(url)
    assert info.value.code == "bad_url"


# --- switching -----------------------------------------------------------------------


def test_switch_loads_the_named_model(server) -> None:
    info = manager(server).switch("qwen-35b")
    assert info.id == "qwen-35b" and info.status == "loaded" and info.current
    [post] = server.posts
    assert post["path"] == "/api/models/load"
    assert post["body"] == {"model": "qwen-35b"}
    assert post["content_type"].startswith("application/json")  # PolyStrata refuses anything else
    assert post["origin"] is None  # and anything that looks like a foreign web page


def test_switch_matches_names_case_insensitively_and_by_display_name(server) -> None:
    assert manager(server).switch("QWEN-35B").id == "qwen-35b"
    assert manager(server).switch("Inkling-2-Mini").id == "inkling-2-mini"


def test_unknown_model_is_refused_without_asking_the_server(server) -> None:
    with pytest.raises(ModelError) as info:
        manager(server).switch("gpt-9")
    assert info.value.code == "not_found"
    assert "inkling-2-mini" in str(info.value)  # the message lists what exists
    assert server.posts == []


def test_a_model_that_cannot_be_loaded_says_why(server) -> None:
    server.problems["qwen-35b"] = "needs 24 GB of VRAM"
    with pytest.raises(ModelError) as info:
        manager(server).switch("qwen-35b")
    assert info.value.code == "unavailable"
    assert "24 GB" in str(info.value)
    assert server.posts == []


def test_busy_server(server) -> None:
    server.busy = True
    with pytest.raises(ModelError) as info:
        manager(server).switch("qwen-35b")
    assert info.value.code == "busy"


def test_plain_server_selects_by_name_without_a_load_request(server) -> None:
    server.plain = True
    info = manager(server).switch("qwen-35b")
    assert info.id == "qwen-35b"
    assert server.posts == []


def test_unload_frees_the_model(server) -> None:
    m = manager(server)
    m.unload()
    assert server.posts[0]["path"] == "/api/models/unload"
    assert m.list()[0].status == "unloaded"


def test_unload_is_not_available_on_a_plain_server(server) -> None:
    server.plain = True
    with pytest.raises(ModelError) as info:
        manager(server).unload()
    assert info.value.code == "unsupported"


# --- the LLM client picks the right model ---------------------------------------------


def test_basalt_lists_loads_and_unloads_through_its_own_routes(server) -> None:
    server.plain = server.basalt = True  # no /api/models: its /v1/models rows say whose they are
    server.loaded = False
    models = manager(server)
    found = models.list()
    assert [(m.id, m.status, m.context) for m in found] == [("inkling-2-mini", "unloaded", 32768), ("qwen-35b", "unloaded", 32768)]
    assert models.can_load is True
    assert models.switch("qwen-35b").status == "loaded"
    assert server.posts[-1]["path"] == "/v1/load" and server.posts[-1]["body"] == {"model": "qwen-35b"}
    assert server.posts[-1]["content_type"] == "application/json" and server.posts[-1]["origin"] is None
    models.unload()
    assert server.posts[-1]["path"] == "/v1/unload" and server.loaded is False


def llm_for(server, **kw) -> LocalLLM:
    host, port = server.server_address
    return LocalLLM(LLMConfig(base_url=f"http://{host}:{port}/v1", timeout_s=5, **kw))


def test_llm_prefers_the_loaded_model_over_the_first_listed(server) -> None:
    server.current = "qwen-35b"
    assert llm_for(server)._model() == "qwen-35b"


def test_llm_use_model_overrides(server) -> None:
    llm = llm_for(server)
    llm.use_model("qwen-35b")
    assert llm._model() == "qwen-35b"


# --- /model in the dev terminal -------------------------------------------------------


class RecordingLLM(FakeLLM):
    def __init__(self, *script) -> None:
        super().__init__(*script)
        self.used: list[str] = []

    def use_model(self, name: str) -> None:
        self.used.append(name)


def run_cli(tmp_path: Path, models: ModelManager | None, llm: FakeLLM, *lines: str) -> tuple[str, str, Agent]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    agent = Agent(llm, build_registry(Policy.default(home=home, etc=tmp_path / "etc")),
                  AuditLog(tmp_path / "audit.jsonl"), models=models)  # fmt: skip
    queue = list(lines)

    def fake_input(prompt: str = "") -> str:
        if not queue:
            raise EOFError
        return queue.pop(0)

    out, err = io.StringIO(), io.StringIO()
    main([], agent_factory=lambda: agent, input_fn=fake_input, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue(), agent


def test_model_command_lists_models(server, tmp_path) -> None:
    out, _, _ = run_cli(tmp_path, manager(server), RecordingLLM(), "/model")
    assert "inkling-2-mini" in out and "qwen-35b" in out
    assert "loaded" in out and "32K" in out
    current_line = next(line for line in out.splitlines() if "inkling-2-mini" in line)
    assert current_line.lstrip().startswith("*")  # the current one is marked


def test_model_command_switches_and_the_next_question_uses_it(server, tmp_path) -> None:
    llm = RecordingLLM(text("Hello from the other model."))
    out, _, agent = run_cli(tmp_path, manager(server), llm, "/model qwen-35b", "hi")
    assert server.current == "qwen-35b"
    assert llm.used == ["qwen-35b"]
    assert "qwen-35b" in out and "abel> Hello from the other model." in out
    events = [json.loads(line) for line in agent.audit.path.read_text().splitlines()]
    switch = next(e for e in events if e["event"] == "model_switch")
    assert (switch["model"], switch["ok"]) == ("qwen-35b", True)


def test_model_command_reports_an_unknown_name(server, tmp_path) -> None:
    llm = RecordingLLM()
    out, _, agent = run_cli(tmp_path, manager(server), llm, "/model gpt-9")
    assert "inkling-2-mini" in out  # it says what exists
    assert llm.used == [] and server.posts == []
    events = [json.loads(line) for line in agent.audit.path.read_text().splitlines()]
    assert any(e["event"] == "model_switch" and e["ok"] is False for e in events)


def test_model_unload_command(server, tmp_path) -> None:
    out, _, _ = run_cli(tmp_path, manager(server), RecordingLLM(), "/model unload")
    assert server.loaded is False
    assert "unloaded" in out.lower()


def test_model_command_without_a_model_server(tmp_path) -> None:
    out, _, _ = run_cli(tmp_path, None, RecordingLLM(), "/model")
    assert "not available" in out.lower()


def test_help_lists_the_model_command(server, tmp_path) -> None:
    out, _, _ = run_cli(tmp_path, manager(server), RecordingLLM(), "/help")
    assert "/model" in out
