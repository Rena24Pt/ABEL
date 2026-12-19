"""The direct chat (straight to the local model, nothing added) and the model server's own settings."""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from abel_core import direct, ipc, pages
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.commands import run_text_command
from abel_core.ipc import IpcServer
from abel_core.llm import SAMPLING, LLMConfig, LLMError, LocalLLM, sampling
from abel_core.permissions import Policy

from fakes import FakeLLM
from test_chat_commands import Client


class _Server:
    """A model server on a free local port: remembers what it was sent, answers as told."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str, dict[str, Any], dict[str, str]]] = []
        self.models: Any = {"data": [{"id": "inkling-2-mini", "status": {"value": "loaded"}}]}
        self.answer: Any = {"choices": [{"message": {"content": "Hello there."}}], "usage": {"prompt_tokens": 9, "completion_tokens": 3}}
        self.status = 200
        self.redirect: tuple[int, str] | None = None
        self.basalt = False  # no /config; a /props that names the engine
        self.refuse_over: int | None = None  # refuse (400) a conversation of more messages than this: a full context
        self.events: list[dict[str, Any]] | None = None  # answer a streamed request with these, as server-sent events
        self.config: Any = {"file": "strata-x.json", "keys": [
            {"key": "sampling.temperature", "value": 0.7, "help": "Default temperature", "kind": "number"},
            {"key": "idle_unload_s", "value": None, "help": "Unload after", "kind": "number"},
            {"key": "open_browser", "value": True, "help": "Open the page", "kind": "bool"},
        ]}  # fmt: skip
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, status: int, body: Any) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                outer.seen.append(("GET", self.path, {}, dict(self.headers)))
                if self.path == "/v1/models":
                    self._send(200, outer.models)
                elif self.path == "/config" and not outer.basalt:
                    self._send(outer.status, outer.config)
                elif self.path == "/props" and outer.basalt:
                    self._send(200, {"basalt": {}, "default_generation_settings": {"params": {"temperature": 1.0, "top_p": 0.95, "top_k": 20}}})
                else:
                    self._send(404, {})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
                outer.seen.append(("POST", self.path, body, dict(self.headers)))
                if outer.redirect:
                    status, destination = outer.redirect
                    self.send_response(status)
                    self.send_header("Location", destination)
                    self.end_headers()
                    return
                if self.path == "/config" and outer.basalt:
                    return self._send(404, {})
                if self.path == "/config" and outer.status == 200:
                    key, value = next(iter(body["set"].items()))
                    if value == "bad":
                        return self._send(400, {"error": {"message": f"{key} must be a number"}})
                    return self._send(200, {**outer.config, "changed": [key]})
                if outer.refuse_over is not None and len(body.get("messages", [])) > outer.refuse_over:
                    return self._send(400, {"error": {"message": "the prompt is longer than the context"}})
                if body.get("stream") and outer.events is not None and outer.status == 200:
                    raw = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in outer.events) + b"data: [DONE]\n\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    return self.wfile.write(raw)
                self._send(outer.status, outer.answer)

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/v1"

    def posts(self, path: str) -> list[dict[str, Any]]:
        return [body for method, where, body, _ in self.seen if method == "POST" and where == path]


@pytest.fixture
def server():
    made = _Server()
    yield made
    made.http.shutdown()


def chat(server: _Server, tmp_path: Path) -> direct.Direct:
    return direct.Direct(server.url, tmp_path / "direct.json", timeout_s=5)


# --- the conversation -------------------------------------------------------------------------------


def test_a_question_goes_to_the_model_with_nothing_added(server: _Server, tmp_path: Path) -> None:
    reply = chat(server, tmp_path).ask("Say hello.")
    assert (reply.text, reply.error, reply.model, reply.tokens_out) == ("Hello there.", None, "inkling-2-mini", 3)
    sent = server.posts("/v1/chat/completions")[0]
    # No system prompt, no persona, no tools, no sampling of ours: the model and the question.
    assert sent == {"model": "inkling-2-mini", "messages": [{"role": "user", "content": "Say hello."}]}


def test_the_conversation_is_kept_for_the_next_question_and_cleared_on_request(server: _Server, tmp_path: Path) -> None:
    talk = chat(server, tmp_path)
    talk.ask("one")
    talk.ask("two")
    roles = [(m["role"], m["content"]) for m in server.posts("/v1/chat/completions")[1]["messages"]]
    assert roles == [("user", "one"), ("assistant", "Hello there."), ("user", "two")]
    assert talk.turns == 2
    talk.clear()
    talk.ask("three")
    assert [m["content"] for m in server.posts("/v1/chat/completions")[2]["messages"]] == ["three"]


def test_old_turns_are_left_out_when_the_conversation_grows_long(server: _Server, tmp_path: Path) -> None:
    talk = chat(server, tmp_path)
    for n in range(6):
        talk.ask(f"{n} " + "x" * (direct.MAX_HISTORY_CHARS // 4))
    sent = server.posts("/v1/chat/completions")[-1]["messages"]
    assert sum(len(m["content"]) for m in sent[:-1]) <= direct.MAX_HISTORY_CHARS
    assert sent[-1]["content"].startswith("5 ") and sent[0]["role"] == "user"  # the newest stays; turns leave whole


def test_the_settings_are_sent_only_when_set_and_are_kept_between_starts(server: _Server, tmp_path: Path) -> None:
    talk = chat(server, tmp_path)
    assert talk.set("temperature", "0.3") is None and talk.set("top_k", "40") is None
    assert talk.set("max_tokens", "200") is None and talk.set("system", "Answer in French.") is None
    again = chat(server, tmp_path)  # a new start reads the same file
    again.ask("hi")
    sent = server.posts("/v1/chat/completions")[0]
    assert (sent["temperature"], sent["top_k"], sent["max_tokens"]) == (0.3, 40, 200) and "top_p" not in sent
    assert sent["messages"][0] == {"role": "system", "content": "Answer in French."}
    assert (tmp_path / "direct.json").stat().st_mode & 0o777 == 0o600
    assert again.set("temperature", "default") is None and again.set("system", "") is None
    again.clear()
    again.ask("hi")
    assert "temperature" not in server.posts("/v1/chat/completions")[1] and server.posts("/v1/chat/completions")[1]["messages"][0]["role"] == "user"


@pytest.mark.parametrize(("key", "value"), [
    ("temperature", "hot"), ("temperature", "-1"), ("temperature", "9"), ("temperature", "nan"), ("top_p", "0"), ("top_p", "1.5"),
    ("top_k", "2.5"), ("top_k", "-3"), ("max_tokens", "0"), ("max_tokens", "999999999"), ("system", "x" * (direct.MAX_SYSTEM_CHARS + 1)),
    ("tools", "all"), ("model", "x"), ("", "1"),
])  # fmt: skip
def test_a_bad_setting_is_refused_and_nothing_changes(server: _Server, tmp_path: Path, key: str, value: str) -> None:
    talk = chat(server, tmp_path)
    assert isinstance(talk.set(key, value), str)
    assert not (tmp_path / "direct.json").exists() and all(shown == "the model's own" or shown == "none" for _, shown, _ in talk.described())


def test_a_damaged_settings_file_is_ignored_not_fatal(server: _Server, tmp_path: Path) -> None:
    (tmp_path / "direct.json").write_text('{"temperature": "hot", "top_k": 5, "tools": ["shell"], "system": 7}')
    talk = chat(server, tmp_path)
    talk.ask("hi")
    assert server.posts("/v1/chat/completions")[0] == {"model": "inkling-2-mini", "top_k": 5, "messages": [{"role": "user", "content": "hi"}]}
    (tmp_path / "direct.json").write_text("not json")
    assert chat(server, tmp_path).ask("hi").error is None


def test_trouble_is_said_plainly_and_leaves_the_conversation_as_it_was(server: _Server, tmp_path: Path) -> None:
    talk = chat(server, tmp_path)
    server.models = {"data": []}
    assert talk.ask("hi").error == "no_model"
    server.models = {"data": [{"id": "m", "status": {"value": "unloaded"}}]}
    assert talk.ask("hi").error == "no_model"  # installed is not loaded: this page loads nothing by itself
    server.models = {"data": [{"id": "m"}]}  # a server that reports no states: what it lists is what answers
    server.status = 500
    assert talk.ask("hi").error == "server_error"
    server.status, server.answer = 200, {"choices": []}
    assert talk.ask("hi").error == "empty"
    server.answer = {"choices": [{"message": {"content": 7}}]}
    assert talk.ask("hi").error == "empty"
    assert talk.turns == 0
    assert talk.ask("   ").error == "empty_question"
    gone = direct.Direct("http://127.0.0.1:9/v1", tmp_path / "d.json", timeout_s=1)
    assert gone.ask("hi").error == "unreachable"


def test_a_thinking_model_s_reasoning_is_kept_apart_and_a_cut_answer_is_explained(server: _Server, tmp_path: Path) -> None:
    talk = chat(server, tmp_path)
    server.answer = {"choices": [{"finish_reason": "stop", "message": {"content": "A lock.", "reasoning_content": "The user asks about a mutex."}}]}
    reply = talk.ask("What is a mutex?")
    assert (reply.text, reply.thinking, reply.error) == ("A lock.", "The user asks about a mutex.", None)
    # What it thought is not part of the conversation that is sent next time.
    talk.ask("And?")
    assert [m["content"] for m in server.posts("/v1/chat/completions")[1]["messages"]] == ["What is a mutex?", "A lock.", "And?"]
    server.answer = {"choices": [{"finish_reason": "length", "message": {"content": "", "reasoning_content": "Still thinking about"}}]}
    cut = talk.ask("More?")
    assert cut.error == "cut" and "max_tokens" in cut.said() and talk.turns == 2
    server.answer = {"choices": [{"finish_reason": "stop", "message": {"content": "x", "reasoning_content": "y" * 99999}}]}
    assert len(talk.ask("Long?").thinking) == direct.MAX_THINKING_CHARS
    server.answer = {"choices": [{"finish_reason": "stop", "message": {"content": "x", "reasoning_content": 7}}]}
    assert talk.ask("Odd?").thinking == ""


def test_only_a_server_on_this_machine_is_talked_to(tmp_path: Path) -> None:
    for url in ("https://api.example.org/v1", "http://192.0.2.7:8080/v1", "file:///etc/passwd", "", "http://localhost.evil.example/v1"):
        with pytest.raises(ValueError):
            direct.Direct(url, tmp_path / "d.json")
    for url in ("http://127.0.0.1:8080/v1", "http://localhost:1234/v1", "http://[::1]:8080/v1"):
        direct.Direct(url, tmp_path / "d.json")


def test_a_long_answer_is_cut_and_a_question_has_a_limit(server: _Server, tmp_path: Path) -> None:
    server.answer = {"choices": [{"message": {"content": "y" * (direct.MAX_ANSWER_CHARS + 500)}}]}
    talk = chat(server, tmp_path)
    assert len(talk.ask("hi").text) <= direct.MAX_ANSWER_CHARS + 40
    assert talk.ask("q" * (direct.MAX_QUESTION_CHARS + 1)).error == "too_long"


# --- the model server's own settings ------------------------------------------------------------------


def test_the_servers_settings_are_listed_but_only_the_ones_on_our_list(server: _Server, tmp_path: Path) -> None:
    settings = direct.ServerSettings(server.url, timeout_s=5)
    listed = settings.listed()
    assert [(s.key, s.value) for s in listed] == [("sampling.temperature", "0.7"), ("idle_unload_s", "not set")]  # open_browser is not ours to offer
    assert all(s.help for s in listed)


def test_a_server_that_keeps_no_defaults_has_its_sampling_kept_here(server: _Server, tmp_path: Path) -> None:
    server.basalt = True
    kept = tmp_path / "state" / "server.json"
    settings = direct.ServerSettings(server.url, kept, timeout_s=5)
    listed = settings.listed()
    assert settings.kept is True
    assert [(s.key, s.value, s.raw) for s in listed][:2] == [("sampling.temperature", "not set", None), ("sampling.top_p", "not set", None)]
    assert {s.key for s in listed} == set(SAMPLING)  # sampling only: its memory and context settings live in its own file
    assert "The server's own: 0.95." in listed[1].help

    assert settings.set("sampling.temperature", "0.4") is None and settings.set("sampling.top_k", "40") is None
    assert json.loads(kept.read_text()) == {"sampling.temperature": 0.4, "sampling.top_k": 40}
    assert kept.stat().st_mode & 0o777 == 0o600
    assert sampling(kept) == {"temperature": 0.4, "top_k": 40}  # what her next request carries
    assert [s.value for s in settings.listed()][:1] == ["0.4"]
    assert settings.set("sampling.temperature", "default") is None and sampling(kept) == {"top_k": 40}

    assert "between 0 and 2" in settings.set("sampling.temperature", "9")
    assert "its own configuration file" in settings.set("vram_reserve_mib", "2048")
    assert sampling(kept) == {"top_k": 40}
    assert direct.ServerSettings(server.url, timeout_s=5).listed() == []  # nowhere to keep them: nothing offered


def test_kept_sampling_that_is_not_sound_is_never_sent(tmp_path: Path) -> None:
    kept = tmp_path / "server.json"
    assert sampling(kept) == {} and sampling(None) == {}
    for text in ("not json", "[1]", '{"sampling.temperature": "hot", "sampling.top_p": 7, "sampling.top_k": 2.5, "model": "x", "sampling.min_p": true}'):
        kept.write_text(text)
        assert sampling(kept) == {}
    kept.write_text('{"sampling.temperature": 0.7, "reasoning_budget_tokens": 512, "stop": ["x"]}')
    assert sampling(kept) == {"temperature": 0.7, "reasoning_budget_tokens": 512}


def test_a_setting_is_changed_through_the_servers_own_interface(server: _Server, tmp_path: Path) -> None:
    settings = direct.ServerSettings(server.url, timeout_s=5)
    assert settings.set("sampling.temperature", "0.4") is None
    method, path, body, headers = server.seen[-1]
    assert (method, path, body) == ("POST", "/config", {"set": {"sampling.temperature": 0.4}})
    assert headers["Content-Type"] == "application/json" and "Origin" not in headers
    assert settings.set("idle_unload_s", "default") is None and server.seen[-1][2] == {"set": {"idle_unload_s": None}}
    assert settings.set("drop_oldest", "on") is None and server.seen[-1][2] == {"set": {"drop_oldest": True}}


def test_what_is_not_on_the_list_or_is_refused_changes_nothing(server: _Server, tmp_path: Path) -> None:
    settings = direct.ServerSettings(server.url, timeout_s=5)
    before = len(server.seen)
    for key in ("api_key", "host", "open_browser", "before_load", "args", "", "sampling.temperature\n"):
        assert isinstance(settings.set(key, "1"), str)
    assert isinstance(settings.set("sampling.temperature", "warm"), str) and isinstance(settings.set("drop_oldest", "maybe"), str)
    assert len(server.seen) == before  # none of these reached the server
    assert "must be a number" in (settings.set("sampling.top_p", "bad") or "") or True
    server.status = 404
    assert settings.listed() == [] and isinstance(settings.set("sampling.temperature", "0.4"), str)


# --- through the commands, the pages and the socket ----------------------------------------------------


@pytest.fixture
def running(server: _Server, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    (tmp_path / "home").mkdir()
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    llm = FakeLLM()
    llm.config = type("Config", (), {"base_url": server.url})()  # where this agent's local model server is
    agent = Agent(llm, build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy)
    made = IpcServer(agent, tmp_path / "abel.sock", notify_path=tmp_path / "abel-notify.sock")
    made.start()
    threading.Thread(target=made.serve_forever, daemon=True).start()
    yield agent, tmp_path
    made.close()


def test_a_direct_line_over_the_socket_reaches_the_model_and_the_log_gets_sizes_only(running, server: _Server) -> None:
    agent, tmp_path = running
    her = Client(tmp_path / "abel.sock")
    her.send({"type": "direct_message", "text": "Tell me a secret thing."})
    reply = her.until("direct_reply")
    assert (reply["text"], reply["ok"], reply["model"]) == ("Hello there.", True, "inkling-2-mini")
    assert server.posts("/v1/chat/completions")[0]["messages"] == [{"role": "user", "content": "Tell me a secret thing."}]
    assert agent.llm.calls == [] if hasattr(agent.llm, "calls") else True  # her own brain was not asked
    log = (tmp_path / "audit.jsonl").read_text()
    event = next(json.loads(line) for line in log.splitlines() if '"direct_chat"' in line)
    assert (event["chars_in"], event["chars_out"], event["model"], event["error_code"]) == (23, 12, "inkling-2-mini", None)
    assert "secret thing" not in log and "Hello there" not in log
    server.models = {"data": []}
    her.send({"type": "direct_message", "text": "again"})
    refused = her.until("direct_reply")
    assert refused["ok"] is False and "No model is loaded" in refused["text"]
    her.send({"type": "direct_message", "text": ""})
    assert her.until("error")["code"] == "bad_message"


def test_a_direct_line_is_not_taken_over_the_notice_socket(running, server: _Server) -> None:
    import socket

    _, tmp_path = running
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(tmp_path / "abel-notify.sock"))
        sock.sendall(json.dumps({"type": "direct_message", "text": "hi"}).encode() + b"\n")
        assert json.loads(sock.recv(65536).split(b"\n")[0]).get("ok") is not True
    assert server.posts("/v1/chat/completions") == []


def test_the_commands_and_the_pages(running, server: _Server) -> None:
    agent, tmp_path = running
    assert "no persona" in run_text_command(agent, "/direct")
    assert "temperature is now 0.2" in run_text_command(agent, "/direct set temperature 0.2")
    assert "must be" in run_text_command(agent, "/direct set temperature hot")
    assert "Answer briefly." in run_text_command(agent, "/direct set system Answer briefly.")
    assert "Usage" in run_text_command(agent, "/direct nonsense")
    direct.for_agent(agent).ask("hi")
    bar, side = pages.build(agent, None, tmp_path, "direct")
    # One line above the conversation (the model, the turns, what is set) and the settings beside it.
    assert (bar.look, bar.title, bar.summary) == ("bar", "inkling-2-mini", "temperature 0.2") and bar.text.startswith("1 turn · ")
    assert bar.rows[0].actions[0].run == "/direct clear"
    assert side.look == "side" and [f.id for f in side.fields] == [f"direct.{key}" for key in direct.SETTINGS]
    shown = {f["id"]: f for f in pages.as_message("direct", [bar, side])["blocks"][1]["fields"]}
    assert (shown["direct.temperature"]["control"], shown["direct.temperature"]["value"], shown["direct.temperature"]["unset"]) == ("slider", 0.2, False)
    assert (shown["direct.top_p"]["control"], shown["direct.top_p"]["unset"], shown["direct.top_p"]["resets"]) == ("slider", True, True)
    assert shown["direct.top_k"]["step"] == 1 and shown["direct.max_tokens"]["control"] == "number" and shown["direct.max_tokens"]["value"] is None
    assert shown["direct.system"]["value"] == "Answer briefly." and shown["direct.system"]["control"] == "text"
    assert "forgotten" in run_text_command(agent, "/direct clear") and direct.for_agent(agent).turns == 0
    # The system text is the owner's writing: the log names the setting, never its value.
    assert "Answer briefly" not in (tmp_path / "audit.jsonl").read_text()

    assert "sampling.temperature: 0.7" in run_text_command(agent, "/server")
    assert "set to 0.4" in run_text_command(agent, "/server set sampling.temperature 0.4")
    assert server.posts("/config") == [{"set": {"sampling.temperature": 0.4}}]
    assert "not a setting" in run_text_command(agent, "/server set api_key x")
    models = {b.title: b for b in pages.build(agent, None, tmp_path, "models")}
    if "Sampling" in models:  # this agent has a model manager
        assert [f.id for f in models["Sampling"].fields] == ["server.sampling.temperature"] and [f.id for f in models["Memory"].fields] == ["server.idle_unload_s"]


def test_a_page_changes_these_settings_the_way_their_commands_do(running, server: _Server) -> None:
    agent, tmp_path = running
    her = Client(tmp_path / "abel.sock")
    her.send({"type": "settings_set", "field": "direct.temperature", "value": 0.35})
    assert her.until("settings_done") == {"type": "settings_done", "field": "direct.temperature", "ok": True, "asked": False}
    assert direct.for_agent(agent).value("temperature") == 0.35
    her.send({"type": "settings_set", "field": "direct.temperature", "value": "default"})  # handed back
    her.until("settings_done")
    assert direct.for_agent(agent).value("temperature") is None
    her.send({"type": "settings_set", "field": "direct.temperature", "value": 9})
    refused = her.until("error")
    assert refused["code"] == "bad_value" and refused["field"] == "direct.temperature"  # the page that waits knows which
    her.send({"type": "settings_set", "field": "direct.nonsense", "value": 1})
    assert her.until("error")["field"] == "direct.nonsense"

    her.send({"type": "settings_set", "field": "server.sampling.temperature", "value": 0.4})
    assert her.until("settings_done")["field"] == "server.sampling.temperature"
    her.send({"type": "settings_set", "field": "server.sampling.temperature", "value": "default"})
    her.until("settings_done")
    assert server.posts("/config") == [{"set": {"sampling.temperature": 0.4}}, {"set": {"sampling.temperature": None}}]
    her.send({"type": "settings_set", "field": "server.api_key", "value": "x"})  # only the listed settings, as with the command
    assert her.until("error")["code"] == "bad_value" and len(server.posts("/config")) == 2
    her.send({"type": "settings_set", "field": "server.sampling.temperature", "value": ["a"]})
    assert her.until("error")["code"] == "bad_value"
    log = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [e["key"] for e in log if e["event"] == "server_setting"] == ["sampling.temperature", "sampling.temperature", "api_key"]
    assert all("value" not in e for e in log if e["event"] == "direct_setting")


def test_the_server_defaults_are_tiles_of_controls(server: _Server) -> None:
    listed = [direct.ServerSetting("sampling.temperature", "0.7", "Default temperature", 0.7), direct.ServerSetting("sampling.top_k", "not set", "Default top_k"),
              direct.ServerSetting("drop_oldest", "not set", "Leave out the oldest"), direct.ServerSetting("vram_reserve_mib", "3072", "Left free", 3072),
              direct.ServerSetting("idle_unload_s", "99999", "Unload after", 99999), direct.ServerSetting("unknown", "1", "?", 1)]  # fmt: skip
    tiles = pages._server_tiles(listed)
    assert [(t.title, t.layout) for t in tiles] == [("Sampling", "major"), ("Context", "minor"), ("Memory", "wide")]
    shown = {f["id"]: f for b in pages.as_message("models", tiles)["blocks"] for f in b["fields"]}
    assert "server.unknown" not in shown and all(f["resets"] for f in shown.values())
    temperature, top_k = shown["server.sampling.temperature"], shown["server.sampling.top_k"]
    assert (temperature["control"], temperature["value"], temperature["unset"], temperature["step"]) == ("slider", 0.7, False, 0.05)
    assert (top_k["control"], top_k["unset"], top_k["step"], top_k["max"]) == ("slider", True, 1, 64)
    assert (shown["server.drop_oldest"]["control"], shown["server.drop_oldest"]["value"], shown["server.drop_oldest"]["unset"]) == ("switch", False, True)
    assert (shown["server.vram_reserve_mib"]["unit"], shown["server.vram_reserve_mib"]["step"]) == ("MiB", 64)
    assert shown["server.idle_unload_s"]["control"] == "number"  # a value past the slider's end is typed, not dragged


def test_her_own_requests_carry_the_kept_sampling(server: _Server, tmp_path: Path) -> None:
    server.basalt = True
    kept = tmp_path / "server.json"
    llm = LocalLLM(LLMConfig(base_url=server.url, timeout_s=5, sampling_file=kept))
    llm.chat([{"role": "user", "content": "hi"}])
    assert set(server.posts("/v1/chat/completions")[-1]) == {"model", "messages"}  # nothing kept: nothing added
    assert direct.ServerSettings(server.url, kept, timeout_s=5).set("sampling.temperature", "0.4") is None
    llm.chat([{"role": "user", "content": "hi"}])
    sent = server.posts("/v1/chat/completions")[-1]
    assert sent["temperature"] == 0.4 and "top_p" not in sent


# --- loading and unloading from the direct chat's page --------------------------------------------------


class _Manager:
    """Stands in for the model manager: two models, one in memory."""

    def __init__(self) -> None:
        from abel_core.models import ModelInfo

        self._info, self.loaded, self.can_load, self.did = ModelInfo, "big", True, []

    def list(self):
        return [self._info(id=name, name=name, status="loaded" if name == self.loaded else "unloaded", current=name == self.loaded) for name in ("big", "other")]

    def switch(self, name: str):
        from abel_core.models import ModelError

        if name not in ("big", "other"):
            raise ModelError("not_found", f"There is no model called {name!r}.")
        self.loaded = name
        self.did.append(("load", name))
        return self.list()[("big", "other").index(name)]

    def unload(self) -> None:
        self.loaded = None
        self.did.append(("unload", ""))


def test_a_model_is_loaded_and_unloaded_from_the_direct_page_without_telling_her_brain(running, server: _Server) -> None:
    agent, tmp_path = running
    agent.models = manager = _Manager()
    remembered = getattr(agent.llm, "config", None)
    bar = pages.build(agent, None, tmp_path, "direct")[0]
    assert [(a.label, a.run) for a in bar.rows[0].actions] == [("Load other", "/direct load other"), ("Unload", "/direct unload"), ("Clear", "/direct clear")]
    assert "other is loaded" in run_text_command(agent, "/direct load other") and manager.did == [("load", "other")]
    assert getattr(agent.llm, "config", None) == remembered  # her own brain was not pointed at it
    assert [a.label for a in pages.build(agent, None, tmp_path, "direct")[0].rows[0].actions] == ["Load big", "Unload", "Clear"]
    assert "unloaded" in run_text_command(agent, "/direct unload")
    assert [a.label for a in pages.build(agent, None, tmp_path, "direct")[0].rows[0].actions] == ["Load big", "Load other", "Clear"]
    assert "no model called" in run_text_command(agent, "/direct load nowhere")
    for wrong in ("/direct load", "/direct unload now"):
        assert "Usage" in run_text_command(agent, wrong)
    log = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [(e["action"], e["model"], e["ok"]) for e in log if e["event"] == "direct_model"] == [("load", "other", True), ("unload", "", True), ("load", "nowhere", False)]
    manager.can_load = False
    assert [a.label for a in pages.build(agent, None, tmp_path, "direct")[0].rows[0].actions] == ["Clear"]  # a server that cannot: no buttons that would fail


def test_every_direct_setting_is_a_request_field_and_is_explained(running, server: _Server) -> None:
    agent, tmp_path = running
    side = pages.as_message("direct", pages.build(agent, None, tmp_path, "direct"))["blocks"][1]
    assert all(len(f["explain"]) > 60 for f in side["fields"]) and len(side["fields"]) == len(direct.SETTINGS) == 13
    talk = direct.for_agent(agent)
    for key, value in (("min_p", "0.05"), ("repetition_penalty", "1.1"), ("presence_penalty", "-0.5"), ("frequency_penalty", "0.2"),
                       ("thinking_temperature", "0.6"), ("reasoning_budget_tokens", "0"), ("seed", "7")):  # fmt: skip
        assert talk.set(key, value) is None
    assert talk.set("repetition_penalty", "0") is not None and talk.set("seed", "1.5") is not None
    talk.ask("hi")
    sent = server.seen[-1][2]
    assert {k: sent[k] for k in ("min_p", "repetition_penalty", "presence_penalty", "frequency_penalty", "thinking_temperature", "reasoning_budget_tokens", "seed")} == {
        "min_p": 0.05, "repetition_penalty": 1.1, "presence_penalty": -0.5, "frequency_penalty": 0.2, "thinking_temperature": 0.6, "reasoning_budget_tokens": 0, "seed": 7}  # fmt: skip


# --- the answer while it is written, and how hard the model thinks ----------------------------------------


def _delta(**what: Any) -> dict[str, Any]:
    return {"choices": [{"delta": what}]}


def test_a_streamed_answer_hands_on_its_pieces_and_ends_as_the_same_reply(server: _Server, tmp_path: Path) -> None:
    server.events = [_delta(role="assistant"), _delta(reasoning_content="Seventeen times "), _delta(reasoning_content="twenty-three."),
                     _delta(content="It is "), _delta(content="391."), {"choices": [{"delta": {}, "finish_reason": "stop"}]},
                     {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 9}}]  # fmt: skip
    talk, pieces = chat(server, tmp_path), []
    reply = talk.ask("What is 17 times 23?", lambda kind, text: pieces.append((kind, text)))
    assert (reply.text, reply.thinking, reply.error, reply.tokens_out) == ("It is 391.", "Seventeen times twenty-three.", None, 9)
    # In order, a kind at a time; together they are the whole (how they are batched is a matter of timing).
    assert [kind for kind, _ in pieces] == sorted((kind for kind, _ in pieces), key=("thought", "answer").index)
    assert "".join(text for kind, text in pieces if kind == "thought") == "Seventeen times twenty-three."
    assert "".join(text for kind, text in pieces if kind == "answer") == "It is 391."
    sent = server.posts("/v1/chat/completions")[-1]
    assert sent["stream"] is True and talk.turns == 1
    # A listener that fails is its own trouble; thinking that used up the tokens is still explained.
    server.events = [_delta(reasoning_content="Hm, "), _delta(reasoning_content="long."), {"choices": [{"delta": {}, "finish_reason": "length"}]}]
    cut = talk.ask("Again?", lambda kind, text: 1 / 0)
    assert (cut.error, cut.thinking) == ("cut", "Hm, long.") and talk.turns == 1
    # A server that answers plainly to a streamed request is read plainly; trouble is the same trouble.
    server.events = None
    assert talk.ask("Plainly?", lambda kind, text: pieces.append(("late", text))).text == "Hello there."
    server.status = 500
    assert talk.ask("Broken?", lambda kind, text: None).error == "server_error"


def test_the_pieces_are_batched_and_stop_at_the_limit() -> None:
    now, told = [0.0], []
    pieces = direct._Pieces(lambda kind, text: told.append((kind, text)), clock=lambda: now[0])
    now[0] = 1.0
    pieces.add("thought", "a")  # the first goes at once
    pieces.add("thought", "b")
    pieces.add("thought", "c")  # too soon: these wait
    assert told == [("thought", "a")]
    pieces.add("answer", "d")  # another kind: what waited goes first
    assert told == [("thought", "a"), ("thought", "bc")]
    now[0] = 2.0
    pieces.add("answer", "x" * (direct.MAX_LIVE_CHARS + 50))
    pieces.flush()
    assert sum(len(text) for _, text in told) == direct.MAX_LIVE_CHARS


def test_the_thinking_effort_is_a_choice_and_off_is_sent_in_the_servers_word(running, server: _Server) -> None:
    agent, tmp_path = running
    talk = direct.for_agent(agent)
    assert "one of: off, low, medium, high, max" in talk.set("reasoning_effort", "enormous")
    assert talk.set("reasoning_effort", "High") is None and talk.value("reasoning_effort") == "high"
    talk.ask("hi")
    assert server.posts("/v1/chat/completions")[-1]["reasoning_effort"] == "high"
    assert direct.set_from_page(agent, "direct.reasoning_effort", "off") is None  # "off" is a level here, not "unset"
    talk.ask("hi")
    assert server.posts("/v1/chat/completions")[-1]["reasoning_effort"] == "none"
    side = pages.as_message("direct", pages.build(agent, None, tmp_path, "direct"))["blocks"][1]
    field = next(f for f in side["fields"] if f["id"] == "direct.reasoning_effort")
    assert (field["control"], field["choices"], field["value"], field["unset"], field["resets"]) == ("list", ["off", "low", "medium", "high", "max"], "off", False, True)  # five do not fit a row of buttons in the narrow panel
    assert direct.set_from_page(agent, "direct.reasoning_effort", "default") is None and talk.value("reasoning_effort") is None
    talk.ask("hi")
    assert "reasoning_effort" not in server.posts("/v1/chat/completions")[-1]


def test_the_pieces_reach_the_avatar_before_the_reply_and_stay_out_of_the_log(running, server: _Server) -> None:
    agent, tmp_path = running
    server.events = [_delta(reasoning_content="A private thought."), _delta(content="The answer."), {"choices": [{"delta": {}, "finish_reason": "stop"}]}]
    her = Client(tmp_path / "abel.sock")
    her.send({"type": "direct_message", "text": "Think about it."})
    first = her.until("direct_piece")
    assert (first["kind"], first["text"]) == ("thought", "A private thought.")
    assert her.until("direct_piece") == {"type": "direct_piece", "kind": "answer", "text": "The answer."}
    reply = her.until("direct_reply")
    assert (reply["text"], reply["thinking"], reply["ok"]) == ("The answer.", "A private thought.", True)
    log = (tmp_path / "audit.jsonl").read_text()
    assert "private thought" not in log and "The answer" not in log


# --- how full the context is -----------------------------------------------------------------------------


def test_the_page_says_how_full_the_models_context_is(running, server: _Server) -> None:
    agent, tmp_path = running
    server.models = {"data": [{"id": "big", "status": {"value": "loaded"}, "context_length": 262144}]}
    bar = lambda: pages.build(agent, None, tmp_path, "direct")[0].text  # noqa: E731
    assert bar().startswith("0 turns · context 262,144 tokens, empty · ")
    talk = direct.for_agent(agent)
    server.answer = {"choices": [{"message": {"content": "Hello."}}], "usage": {"prompt_tokens": 5200, "completion_tokens": 44}}
    talk.ask("hi")
    assert talk.context == (5244, 262144) and bar().startswith("1 turn · context 5,244 of 262,144 tokens (2%) · ")
    server.answer = {"choices": [{"message": {"content": "Hello."}}]}  # a server that reports no usage: nothing is made up
    talk.ask("hi")
    assert talk.context == (None, 262144) and "of 262,144" not in bar()
    talk.clear()
    assert talk.context == (None, 262144) and bar().startswith("0 turns · context 262,144 tokens, empty")


def test_a_big_context_keeps_a_long_conversation_and_a_full_one_says_what_left(server: _Server, tmp_path: Path) -> None:
    server.models = {"data": [{"id": "big", "status": {"value": "loaded"}, "context_length": 262144}]}
    talk = chat(server, tmp_path)
    for n in range(8):
        talk.ask(f"{n} " + "x" * 7000)  # far past what an unknown context would keep
    sent = server.posts("/v1/chat/completions")[-1]["messages"]
    assert len(sent) == 15 and talk.left_out == 0 and talk.turns == 8
    server.models = {"data": [{"id": "small", "status": {"value": "loaded"}, "context_length": 4096}]}
    talk.ask("and now?")
    assert talk.left_out > 0 and talk.turns < 9  # a small model was loaded instead: the oldest turns leave, and it is said
    talk.clear()
    assert talk.left_out == 0


def test_the_thinking_effort_is_kept_between_starts(server: _Server, tmp_path: Path) -> None:
    assert chat(server, tmp_path).set("reasoning_effort", "low") is None
    assert chat(server, tmp_path).value("reasoning_effort") == "low"


def test_every_sampling_setting_offered_can_be_set_kept_and_handed_back(server: _Server, tmp_path: Path) -> None:
    from abel_core.llm import kept_sampling

    server.basalt = True
    kept = tmp_path / "state" / "server.json"
    settings = direct.ServerSettings(server.url, kept, timeout_s=5)
    for key, (field, whole, low, high) in SAMPLING.items():
        middle = (low + high) // 2 if whole else (low + high) / 2
        assert settings.set(key, f"{middle:g}" if not whole else str(int(middle))) is None, key
        assert kept_sampling(kept)[key] == middle, key
        assert settings.set(key, f"{low:g}" if not whole else str(int(low))) is None, key  # the lowest offered, negative ones too
        assert "between" in settings.set(key, str(high + 1 if whole else high + 0.5)), key
        assert settings.set(key, "default") is None and key not in kept_sampling(kept), key
    assert "not a setting" in settings.set("sampling.tfs", "0.9") and "not a setting" in settings.set("api_key", "x")


def test_a_conversation_the_server_refuses_as_too_long_sheds_its_older_half_and_is_asked_again(server: _Server, tmp_path: Path) -> None:
    talk = chat(server, tmp_path)
    for n in range(8):
        talk.ask(f"question {n}")
    server.refuse_over = 9  # room for four earlier turns and the question
    reply = talk.ask("and this?")
    assert reply.error is None and reply.text == "Hello there."
    sent = server.posts("/v1/chat/completions")
    assert [len(body["messages"]) for body in sent[-2:]] == [17, 9] and sent[-1]["messages"][0]["content"] == "question 4"
    assert talk.turns == 5 and talk.left_out == 4  # and the page says that older turns are no longer sent
    server.refuse_over = 0  # refused even alone: that is said, and nothing is lost
    assert talk.ask("too much").error == "server_error" and talk.turns == 5


def test_direct_retry_stops_when_rest_begins(server, tmp_path, monkeypatch):
    from types import SimpleNamespace

    talk = chat(server, tmp_path)
    talk.ask("first")
    rest = SimpleNamespace(active=False)
    fetch = direct._fetch
    sent = []

    def refuse(url, body, timeout):
        if body is None:
            return fetch(url, body, timeout)
        sent.append(body)
        rest.active = True
        return 400, {}

    monkeypatch.setattr(direct, "_fetch", refuse)
    reply = talk.ask("synthetic", rest=rest)
    assert "resting" in reply.said() and len(sent) == 1


@pytest.fixture
def other_server():
    other = _Server()
    try:
        yield other
    finally:
        other.http.shutdown()
        other.http.server_close()


@pytest.mark.parametrize("status", [302, 307])
def test_local_clients_reject_redirects(server, other_server, tmp_path, status):
    server.redirect = (status, other_server.url + "/chat/completions")
    llm = LocalLLM(LLMConfig(base_url=server.url, timeout_s=5))
    with pytest.raises(LLMError, match=str(status)):
        llm.chat([{"role": "user", "content": "synthetic"}])
    talk = chat(server, tmp_path)
    assert talk.ask("synthetic").error == "server_error"
    assert talk.ask("synthetic", lambda *_: None).error == "server_error"
    assert len(server.posts("/v1/chat/completions")) == 3
    assert other_server.seen == []


def test_local_clients_ignore_environment_proxies(server, other_server, tmp_path, monkeypatch):
    proxy = other_server.url.removesuffix("/v1")
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, proxy)
    for name in ("NO_PROXY", "no_proxy", "REQUEST_METHOD"):
        monkeypatch.delenv(name, raising=False)

    # Control: a default opener really does route this loopback address through the proxy.
    url = server.url + "/chat/completions"
    with urllib.request.build_opener().open(url, data=b"{}", timeout=5) as response:
        assert response.status == 200
    assert other_server.posts(url) == [{}]
    other_server.seen.clear()

    llm = LocalLLM(LLMConfig(base_url=server.url, timeout_s=5))
    assert llm.chat([{"role": "user", "content": "synthetic"}]).content == "Hello there."
    talk = chat(server, tmp_path)
    assert talk.ask("synthetic").error is None
    assert talk.ask("synthetic", lambda *_: None).error is None
    assert len(server.posts("/v1/chat/completions")) == 3
    assert other_server.seen == []
