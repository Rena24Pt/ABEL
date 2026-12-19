"""Tests for commands, suggestions and context information over IPC (phase 3, step 4)."""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import pytest

from abel_core import commands
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.ipc import PROTOCOL, IpcServer
from abel_core.models import ModelError, ModelInfo
from abel_core.permissions import Policy

from fakes import FakeLLM, text


class Models:
    """A model server with two models, one loaded."""

    def __init__(self) -> None:
        self.loaded: str | None = "small-q4"
        self.calls: list[tuple] = []

    def list(self) -> list[ModelInfo]:
        return [
            ModelInfo("small-q4", "Small", "loaded" if self.loaded == "small-q4" else "unloaded", self.loaded == "small-q4", 32768),
            ModelInfo("big-q3", "Big", "loaded" if self.loaded == "big-q3" else "unloaded", self.loaded == "big-q3", 65536),
        ]

    def switch(self, name: str) -> ModelInfo:
        self.calls.append(("switch", name))
        if name not in ("small-q4", "big-q3"):
            raise ModelError("not_found", f"There is no model called {name}.")
        self.loaded = name
        return next(m for m in self.list() if m.id == name)

    def unload(self) -> None:
        self.calls.append(("unload",))
        self.loaded = None


class Client:
    def __init__(self, path: Path) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(str(path))
        self.file = self.sock.makefile("rwb")
        self.hello = self.read()

    def send(self, message: dict) -> None:
        self.file.write(json.dumps(message).encode() + b"\n")
        self.file.flush()

    def read(self) -> dict:
        return json.loads(self.file.readline())

    def until(self, kind: str) -> dict:
        while True:
            message = self.read()
            if message["type"] == kind:
                return message

    def command(self, line: str) -> str:
        self.send({"type": "command", "text": line})
        return self.until("command_result")["text"]

    def complete(self, typed: str) -> list[dict]:
        self.send({"type": "complete", "text": typed})
        reply = self.until("completions")
        assert reply["for"] == typed
        return reply["items"]


@pytest.fixture
def start(tmp_path: Path):
    running = []

    def _start(*script, models=None) -> tuple[Client, Agent, Models]:
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        policy = Policy.default(home=home, etc=tmp_path / "etc")
        models = models or Models()
        agent = Agent(FakeLLM(*script), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy, models=models)
        server = IpcServer(agent, tmp_path / "abel.sock")
        server.start()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        running.append(server)
        return Client(tmp_path / "abel.sock"), agent, models

    yield _start
    for server in running:
        server.close()


# --- commands ----------------------------------------------------------------------------------


def test_hello_names_the_commands_the_chat_box_can_offer(start) -> None:
    client, _, _ = start()
    assert client.hello["protocol"] == PROTOCOL == 27
    names = [c["name"] for c in client.hello["commands"]]
    assert {"/help", "/reset", "/load", "/unload", "/model", "/brain", "/guide", "/cd", "/cloud"} <= set(names)
    assert all(c["help"] for c in client.hello["commands"])
    assert "/quit" not in names  # the terminal's own


def test_help_and_guide_come_back_as_text(start) -> None:
    client, _, _ = start()
    assert "/load" in client.command("/help")
    assert "brains.toml" in client.command("/guide brains")
    assert "Unknown command" in client.command("/dance")


def test_load_without_a_name_lists_the_models(start) -> None:
    client, _, _ = start()
    listing = client.command("/load")
    assert "small-q4" in listing and "big-q3" in listing and "loaded" in listing


def test_load_and_unload_change_the_model_and_are_logged(start, tmp_path) -> None:
    client, agent, models = start()
    assert "big-q3" in client.command("/load big-q3")
    assert "free" in client.command("/unload").lower()
    assert models.calls == [("switch", "big-q3"), ("unload",)] and models.loaded is None
    kinds = [json.loads(line)["event"] for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert "model_switch" in kinds and "model_unload" in kinds


def test_model_still_works_and_a_wrong_name_is_an_ordinary_answer(start) -> None:
    client, _, models = start()
    assert "small-q4" in client.command("/model small-q4")
    assert "no model called" in client.command("/load ghost").lower()
    assert models.loaded == "small-q4"


def test_a_command_reports_thinking_while_it_runs(start) -> None:
    client, _, _ = start()
    client.send({"type": "command", "text": "/load big-q3"})
    assert client.read() == {"type": "state", "value": "thinking"}
    assert client.read()["type"] == "command_result"
    assert client.read() == {"type": "state", "value": "idle"}


def test_a_page_s_command_is_answered_with_its_number(start) -> None:
    client, _, _ = start()
    client.send({"type": "command", "text": "/load big-q3", "ask": 7})
    assert client.until("command_result")["ask"] == 7
    assert "ask" not in client.command("/load big-q3"), "a typed one has none"
    client.send({"type": "command", "text": "/load big-q3", "ask": 0})
    assert client.until("error")["code"] == "bad_message"


def test_reset_as_a_command(start) -> None:
    client, agent, _ = start(text("one"))
    client.send({"type": "user_message", "text": "hi"})
    client.until("assistant_message")
    client.send({"type": "command", "text": "/reset"})
    assert client.until("reset_done") and agent.history == []


@pytest.mark.parametrize("line", ["/brain key venice", "/quit"])
def test_commands_that_need_the_terminal_say_so(start, line: str) -> None:
    client, _, _ = start()
    assert "terminal" in client.command(line).lower()


@pytest.mark.parametrize("line", ["/brain add", "/brain add qwen", "/brain remove"])
def test_an_incomplete_brain_add_or_remove_shows_how_it_is_written(start, line: str) -> None:
    client, _, _ = start()
    assert "usage: /brain" in client.command(line).lower()  # since the chat box can add and remove brains


def test_a_command_never_reaches_the_model(start) -> None:
    client, agent, _ = start(text("should not be used"))
    client.command("/help")
    client.command("/cloudy with a chance")
    assert agent.llm.calls == []


def test_cloud_without_a_cloud_brain_is_an_error_message(start) -> None:
    client, _, _ = start()
    client.send({"type": "command", "text": "/cloud review this"})
    assert client.until("error")["code"] == "cloud_unavailable"
    client.send({"type": "command", "text": "/cloud --mode"})
    assert "Usage" in client.until("command_result")["text"]


@pytest.mark.parametrize("message", [{"type": "command"}, {"type": "command", "text": ""}, {"type": "command", "text": "x" * 5000},
                                     {"type": "command", "text": "/help", "extra": 1}, {"type": "complete", "text": "x" * 500}])  # fmt: skip
def test_bad_command_messages_are_refused(start, message: dict) -> None:
    client, _, _ = start()
    client.send(message)
    assert client.until("error")["code"] == "bad_message"


def test_text_that_is_not_a_command_is_refused_as_a_command(start) -> None:
    client, agent, _ = start(text("x"))
    assert "start with /" in client.command("delete everything")
    assert agent.llm.calls == []


# --- suggestions -------------------------------------------------------------------------------


def test_a_slash_offers_every_command(start) -> None:
    client, _, _ = start()
    items = client.complete("/")
    assert [i["text"] for i in items][:2] == ["/help", "/guide"] and len(items) >= 8
    assert all(i["note"] for i in items)


def test_typing_narrows_the_commands(start) -> None:
    client, _, _ = start()
    assert [i["text"] for i in client.complete("/lo")] == ["/load"]
    assert [i["text"] for i in client.complete("/un")] == ["/unload"]
    assert client.complete("/zzz") == []


def test_load_offers_the_models_with_their_state(start) -> None:
    client, _, _ = start()
    items = client.complete("/load ")
    assert [i["text"] for i in items] == ["/load small-q4", "/load big-q3"]
    assert "loaded" in items[0]["note"] and "32K" in items[0]["note"] and "64K" in items[1]["note"]
    assert [i["text"] for i in client.complete("/load bi")] == ["/load big-q3"]
    assert [i["text"] for i in client.complete("/model ")] == ["/model small-q4", "/model big-q3", "/model unload"]


def test_guide_offers_its_topics(start) -> None:
    client, _, _ = start()
    assert "/guide brains" in [i["text"] for i in client.complete("/guide ")]
    assert [i["text"] for i in client.complete("/guide cl")] == ["/guide cloud"]


def test_ordinary_text_gets_no_suggestions(start) -> None:
    client, _, _ = start()
    assert client.complete("how much RAM") == [] and client.complete("") == []


def test_a_model_server_that_is_down_just_means_no_model_suggestions(start) -> None:
    class Down(Models):
        def list(self):
            raise ModelError("unreachable", "The model server is not running.")

    client, _, _ = start(models=Down())
    assert client.complete("/load ") == []
    assert "not running" in client.command("/load")


def test_suggestions_are_limited() -> None:
    assert commands.MAX_SUGGESTIONS <= 12


# --- context -----------------------------------------------------------------------------------


def test_an_answer_says_how_full_the_context_is(start) -> None:
    client, _, _ = start(text("hello"))  # the fake model reports 10 tokens in and 2 out
    client.send({"type": "user_message", "text": "hi"})
    answer = client.until("assistant_message")
    assert (answer["context_used"], answer["context_size"]) == (12, 32768)


def test_only_as_much_history_is_sent_as_fits_the_budget(tmp_path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    llm = FakeLLM(*[text("a" * 1500) for _ in range(12)])
    agent = Agent(llm, build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), max_history_chars=5000)
    for n in range(12):
        agent.handle(f"question {n} " + "q" * 500)
    sent = llm.calls[-1]["messages"]
    earlier = [m["content"] for m in sent[1:-1] if m["role"] == "user"]
    assert earlier == [f"question {n} " + "q" * 500 for n in (9, 10)]  # the newest two turns fit in 5000 characters
    assert sent[-1]["content"].startswith("question 11")


def test_the_newest_turn_is_kept_even_when_it_alone_is_over_the_budget(tmp_path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    llm = FakeLLM(text("a" * 1900), text("ok"))
    agent = Agent(llm, build_registry(Policy.default(home=home, etc=tmp_path / "etc")), AuditLog(tmp_path / "audit.jsonl"), max_history_chars=100)
    agent.handle("q" * 3000)
    agent.handle("and then?")
    assert [m["role"] for m in llm.calls[-1]["messages"]] == ["system", "user", "assistant", "user"]


# --- no model is loaded behind the user's back -----------------------------------------------------


def models_server(statuses: dict[str, str | None]):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        posts = 0

        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:
            data = [{"id": name, "object": "model", **({"status": {"value": state}} if state else {})} for name, state in statuses.items()]
            body = json.dumps({"object": "list", "data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            Handler.posts += 1
            length = int(self.headers.get("Content-Length", 0))
            model = json.loads(self.rfile.read(length))["model"]
            body = json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": model, "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": f"from {model}"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, Handler


def llm_for(server, **kw):
    from abel_core.llm import LLMConfig, LocalLLM

    return LocalLLM(LLMConfig(base_url=f"http://127.0.0.1:{server.server_address[1]}/v1", timeout_s=5, **kw))


def test_a_question_does_not_load_a_model_that_was_unloaded() -> None:
    from abel_core.llm import LLMUnavailableError

    server, handler = models_server({"small-q4": "unloaded", "big-q3": "unloaded"})
    try:
        with pytest.raises(LLMUnavailableError, match="/load"):
            llm_for(server, require_loaded=True).chat([{"role": "user", "content": "hi"}])
        assert handler.posts == 0  # nothing was sent, so the server had no reason to load anything
    finally:
        server.shutdown()


def test_with_no_model_loaded_the_one_used_last_is_brought_back(tmp_path) -> None:
    from abel_core.llm import LLMUnavailableError

    last = tmp_path / "state" / "last-model"
    server, handler = models_server({"small-q4": "unloaded", "big-q3": "loaded"})
    try:
        # A model answers: its name is remembered.
        assert llm_for(server, require_loaded=True, last_model_file=last).chat([{"role": "user", "content": "hi"}]).content == "from big-q3"
        assert last.read_text() == "big-q3\n"
    finally:
        server.shutdown()
    server, handler = models_server({"small-q4": "unloaded", "big-q3": "unloaded"})
    try:
        # Later nothing is loaded: the question names the remembered model, so the server loads it.
        assert llm_for(server, require_loaded=True, last_model_file=last).chat([{"role": "user", "content": "hi"}]).content == "from big-q3"
        # A brain that names its model brings that one back.
        assert llm_for(server, require_loaded=True, last_model_file=last, model="small-q4").chat([{"role": "user", "content": "hi"}]).content == "from small-q4"
        # Nothing remembered, a remembered model that is gone, or a file that is not a name: as before, say so.
        for content in [None, "removed-model\n", "", "big-q3 --flag\n", "x" * 5000, b"\xff\xfe"]:
            other = tmp_path / "other"
            if isinstance(content, bytes):
                other.write_bytes(content)
            elif content is not None:
                other.write_text(content)
            before = handler.posts
            with pytest.raises(LLMUnavailableError, match="/load"):
                llm_for(server, require_loaded=True, last_model_file=other).chat([{"role": "user", "content": "hi"}])
            assert handler.posts == before
        with pytest.raises(LLMUnavailableError, match="/load"):
            llm_for(server, require_loaded=True, last_model_file=last, model="removed-model").chat([{"role": "user", "content": "hi"}])
    finally:
        server.shutdown()


def test_a_brain_that_names_its_model_gets_it_while_another_is_loaded() -> None:
    from abel_core.llm import LLMUnavailableError

    server, _ = models_server({"small-q4": "unloaded", "big-q3": "loaded"})
    try:
        assert llm_for(server, require_loaded=True, model="small-q4").chat([{"role": "user", "content": "hi"}]).content == "from small-q4"
        with pytest.raises(LLMUnavailableError, match="not installed"):
            llm_for(server, require_loaded=True, model="gone").chat([{"role": "user", "content": "hi"}])
    finally:
        server.shutdown()


def test_loading_a_model_by_hand_is_remembered_and_a_folder_that_cannot_be_written_is_no_error(tmp_path) -> None:
    server, _ = models_server({"small-q4": "loaded"})
    try:
        last = tmp_path / "last-model"
        llm = llm_for(server, require_loaded=True, last_model_file=last)
        llm.use_model("small-q4")  # what /load does
        assert last.read_text() == "small-q4\n"
        blocked = tmp_path / "a-file"
        blocked.write_text("x")
        assert llm_for(server, require_loaded=True, last_model_file=blocked / "last-model").chat([{"role": "user", "content": "hi"}]).content == "from small-q4"
    finally:
        server.shutdown()


def test_the_loaded_model_answers_when_no_model_is_named() -> None:
    server, handler = models_server({"small-q4": "unloaded", "big-q3": "loaded"})
    try:
        assert llm_for(server, require_loaded=True).chat([{"role": "user", "content": "hi"}]).content == "from big-q3"
        assert llm_for(server, require_loaded=True, model="big-q3").chat([{"role": "user", "content": "hi"}]).content == "from big-q3"
    finally:
        server.shutdown()


def test_a_server_that_does_not_report_states_works_as_before() -> None:
    server, _ = models_server({"only-model": None})
    try:
        assert llm_for(server, require_loaded=True).chat([{"role": "user", "content": "hi"}]).content == "from only-model"
    finally:
        server.shutdown()


def test_without_the_rule_an_unloaded_model_is_still_asked() -> None:
    server, _ = models_server({"small-q4": "unloaded"})
    try:
        assert llm_for(server).chat([{"role": "user", "content": "hi"}]).content == "from small-q4"  # remote brains, old setups
    finally:
        server.shutdown()


def test_local_brains_get_the_rule_and_remote_ones_do_not(tmp_path) -> None:
    from abel_core.brains import Brains
    from abel_core.session import Session

    path = tmp_path / "brains.toml"
    path.write_text('[brains.main]\nkind = "tools"\nurl = "http://127.0.0.1:8080/v1"\n\n'
                    '[brains.far]\nkind = "tools"\nurl = "http://192.0.2.5:8080/v1"\nlocation = "remote"\n')  # fmt: skip
    home = tmp_path / "home"
    home.mkdir()
    s = Session(policy=Policy.default(home=home, etc=tmp_path / "etc"), audit=AuditLog(tmp_path / "audit.jsonl"),
                brains=Brains.load(config_path=path, env={}))  # fmt: skip
    assert s._llm(s.brains.all["main"], None).config.require_loaded is True
    assert s._llm(s.brains.all["far"], None).config.require_loaded is False
    # Only this machine's brain brings a model back by itself; the name is kept beside the audit log.
    assert s._llm(s.brains.all["main"], None).config.last_model_file == s.audit.path.parent / "last-model"
    assert s._llm(s.brains.all["far"], None).config.last_model_file is None


# --- the terminal knows the new names too -------------------------------------------------------


def test_load_and_unload_in_the_terminal(tmp_path) -> None:
    import io

    from abel_core.__main__ import HELP, main

    home = tmp_path / "home"
    home.mkdir()
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    models = Models()
    agent = Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy, models=models)
    queue = ["/load", "/load big-q3", "/unload"]
    out = io.StringIO()
    main([], agent_factory=lambda: agent, input_fn=lambda prompt="": queue.pop(0) if queue else (_ for _ in ()).throw(EOFError), stdout=out, stderr=out)
    assert models.calls == [("switch", "big-q3"), ("unload",)]
    assert "small-q4" in out.getvalue() and "/load" in HELP and "/unload" in HELP
    assert "next question loads it again" in out.getvalue()  # since 2026-11-30 the last model comes back by itself
