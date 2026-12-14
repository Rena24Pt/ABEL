"""How she got there: thinking and tool steps told while a request runs (steps.py, llm streaming)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from abel_core import steps
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.llm import ChatReply, LLMConfig, LocalLLM, ToolCall
from abel_core.permissions import Policy

from fakes import FakeLLM, calls, text


def test_every_tool_says_which_of_its_arguments_a_step_may_show(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    registry = build_registry(Policy.default(home))
    offered = {schema["function"]["name"] for schema in registry.schemas()}
    assert offered and offered <= set(steps.SHOWN)  # a new tool must be put in the table on purpose
    free_text = {"text", "fact", "message", "task", "reason", "find", "replace", "url", "exclude"}
    assert not any(free_text & set(names) for names in steps.SHOWN.values())


def test_a_tool_step_shows_places_and_switches_never_free_text() -> None:
    assert steps.shown("read_file", '{"path": "~/notes/todo.md"}') == "path: ~/notes/todo.md"
    assert steps.shown("git_diff", '{"repo": "~/p", "staged": true, "path": "a.py"}') == "repo: ~/p · staged: yes · path: a.py"
    assert steps.shown("search_text", '{"text": "my password is hunter2", "folder": "~/notes"}') == "folder: ~/notes"
    assert steps.shown("git_commit", '{"repo": "~/p", "message": "secret plan", "files": ["a", "b", "c", "d"]}') == "repo: ~/p · files: a, b, c and 1 more"
    assert steps.shown("add_note", '{"text": "private"}') == "" and steps.shown("open_url", '{"url": "https://x.example/?q=private"}') == ""
    assert steps.shown("remember", '{"fact": "x"}') == "" and steps.shown("unknown_tool", '{"path": "x"}') == ""
    assert steps.shown("read_file", "not json") == "" and steps.shown("read_file", "[1]") == ""
    assert steps.shown("read_file", json.dumps({"path": "a\x1b[31m" + "b" * 300})).count("b") < 90  # cleaned and cut
    assert "\x1b" not in steps.shown("read_file", json.dumps({"path": "a\x1b[31mb"}))


def test_thinking_is_gathered_sent_in_batches_and_cut_at_the_limit() -> None:
    told: list[dict] = []
    now = [100.0]
    thoughts = steps.Thoughts("r1", told.append, clock=lambda: now[0])
    thoughts.add("Let me ")
    assert told == [{"request_id": "r1", "kind": "thought", "text": "Let me "}]
    thoughts.add("look ")
    thoughts.add("at it.")  # no time has passed: kept back
    assert len(told) == 1
    thoughts.tool("read_file", '{"path": "~/a"}', True, 0.25)  # a tool step sends what was waiting first
    assert told[1]["text"] == "look at it." and told[2] == {"request_id": "r1", "kind": "tool", "tool": "read_file", "ok": True, "ms": 250, "about": "path: ~/a"}
    now[0] += 1
    thoughts.add("x" * (steps.MAX_THOUGHT_CHARS + 50))
    assert told[-1]["cut"] is True and sum(len(s.get("text", "")) for s in told if s["kind"] == "thought") == steps.MAX_THOUGHT_CHARS
    now[0] += 1
    thoughts.add("more")
    thoughts.flush()
    assert told[-1]["cut"] is True and thoughts.chars > steps.MAX_THOUGHT_CHARS  # nothing after the cut; the count goes on


def test_a_watcher_that_fails_never_costs_the_request() -> None:
    def broken(step: dict) -> None:
        raise OSError("gone")

    thoughts = steps.Thoughts("r1", broken)
    thoughts.add("x")
    thoughts.tool("list_apps", "{}", True, 0.0)


# --- the agent ---------------------------------------------------------------------------------------


class ThinkingLLM(FakeLLM):
    """A stand-in that streams: tells its thinking before each scripted reply."""

    streams = True

    def chat(self, messages, tools=None, on_thought=None) -> ChatReply:
        reply = super().chat(messages, tools)
        if on_thought is not None and reply.reasoning:
            on_thought(reply.reasoning)
        return reply


def agent_for(tmp_path: Path, llm) -> tuple[Agent, Path]:
    home = tmp_path / "home"
    (home / "notes").mkdir(parents=True)
    (home / "notes" / "todo.md").write_text("buy milk\n")
    policy = Policy.default(home)
    log = tmp_path / "state" / "audit.jsonl"
    return Agent(llm, build_registry(policy), AuditLog(log)), log


def test_the_agent_tells_each_step_as_it_happens_and_logs_only_how_much_it_thought(tmp_path: Path) -> None:
    import dataclasses

    first = dataclasses.replace(calls(("list_dir", {"folder": "~/notes"})), reasoning="The user wants their notes folder.")
    last = dataclasses.replace(text("There is one note: todo.md."), reasoning="One file.")
    llm = ThinkingLLM(first, last)
    agent, log = agent_for(tmp_path, llm)
    told: list[dict] = []
    agent.on_step = told.append
    reply = agent.handle("What notes do I have?")
    assert reply.text == "There is one note: todo.md." and reply.error_code is None
    assert [(s["kind"], s.get("text") or s.get("tool")) for s in told] == [
        ("thought", "The user wants their notes folder."), ("tool", "list_dir"), ("thought", "One file.")]  # fmt: skip
    assert told[1]["ok"] is True and told[1]["about"] == "folder: ~/notes" and {s["request_id"] for s in told} == {reply.request_id}
    # Thinking is never sent back to the model, and never written down: only its length.
    assert "wants their notes folder" not in llm.sent()
    written = log.read_text()
    assert "wants their notes folder" not in written and "One file." not in written
    lengths = [json.loads(line).get("reasoning_chars") for line in written.splitlines() if '"model_call"' in line]
    assert lengths == [len("The user wants their notes folder."), len("One file.")]


def test_nobody_watching_means_nothing_is_told_and_a_plain_model_is_asked_the_plain_way(tmp_path: Path) -> None:
    llm = FakeLLM(text("Hello."))  # takes no on_thought: must not be given one
    agent, _ = agent_for(tmp_path, llm)
    told: list[dict] = []
    agent.on_step = told.append
    assert agent.handle("hi").text == "Hello." and told == []
    agent2, _ = agent_for(tmp_path / "b", ThinkingLLM(text("Hello.")))
    assert agent2.handle("hi").text == "Hello."  # no watcher: the stream is not asked for


# --- the model client -----------------------------------------------------------------------------------


class _Streaming(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        self._json({"object": "list", "data": [{"id": "m1", "object": "model", "status": {"value": "loaded"}}]})

    def _json(self, body: dict, status: int = 200) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.server.seen.append(body)
        if not body.get("stream"):
            return self._json({"id": "x", "object": "chat.completion", "created": 1, "model": "m1", "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "Plain answer.", "reasoning_content": "Thought whole."}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9}})  # fmt: skip
        if self.server.no_stream:
            return self._json({"error": {"message": "stream is not supported"}}, 400)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        deltas = [{"role": "assistant"}, {"reasoning_content": "Let me "}, {"reasoning_content": "check."}, {"content": "I will look."},
                  {"tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {"name": "read_file", "arguments": ""}}]},
                  {"tool_calls": [{"index": 0, "function": {"arguments": '{"path": '}}]},
                  {"tool_calls": [{"index": 0, "function": {"arguments": '"~/a"}'}}, {"index": 1, "id": "c2", "type": "function", "function": {"name": "list_apps", "arguments": "{}"}}]}]  # fmt: skip
        for i, delta in enumerate(deltas):
            chunk = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m1",
                     "choices": [{"index": 0, "delta": delta, "finish_reason": "tool_calls" if i == len(deltas) - 1 else None}]}  # fmt: skip
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        usage = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m1", "choices": [],
                 "usage": {"prompt_tokens": 20, "completion_tokens": 30, "total_tokens": 50}}  # fmt: skip
        self.wfile.write(f"data: {json.dumps(usage)}\n\ndata: [DONE]\n\n".encode())


@pytest.fixture
def streaming():
    server = HTTPServer(("127.0.0.1", 0), _Streaming)
    server.seen, server.no_stream = [], False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def client(server) -> LocalLLM:
    return LocalLLM(LLMConfig(base_url=f"http://127.0.0.1:{server.server_address[1]}/v1", timeout_s=5))


def test_a_streamed_reply_is_put_together_and_its_thinking_told_piece_by_piece(streaming) -> None:
    pieces: list[str] = []
    reply = client(streaming).chat([{"role": "user", "content": "hi"}], tools=[{"type": "function", "function": {"name": "read_file", "parameters": {}}}],
                                   on_thought=pieces.append)  # fmt: skip
    assert pieces == ["Let me ", "check."] and reply.reasoning == "Let me check."
    assert reply.content == "I will look." and reply.finish_reason == "tool_calls" and reply.model == "m1"
    assert reply.tool_calls == [ToolCall("c1", "read_file", '{"path": "~/a"}'), ToolCall("c2", "list_apps", "{}")]
    assert (reply.prompt_tokens, reply.completion_tokens) == (20, 30)
    assert streaming.seen[-1]["stream"] is True and streaming.seen[-1]["stream_options"] == {"include_usage": True}


def test_without_a_listener_the_request_is_the_plain_one_and_still_brings_the_thinking(streaming) -> None:
    reply = client(streaming).chat([{"role": "user", "content": "hi"}])
    assert "stream" not in streaming.seen[-1] and reply.content == "Plain answer." and reply.reasoning == "Thought whole."


def test_a_server_that_cannot_stream_is_asked_the_plain_way_from_then_on(streaming) -> None:
    streaming.no_stream = True
    llm, pieces = client(streaming), []
    reply = llm.chat([{"role": "user", "content": "hi"}], on_thought=pieces.append)
    assert reply.content == "Plain answer." and reply.reasoning == "Thought whole." and pieces == []
    assert [bool(body.get("stream")) for body in streaming.seen] == [True, False]
    llm.chat([{"role": "user", "content": "hi"}], on_thought=pieces.append)
    assert [bool(body.get("stream")) for body in streaming.seen] == [True, False, False]


# --- the answer as it is written -------------------------------------------------------------------------


class SayingLLM(FakeLLM):
    """A stand-in that streams what it writes too, word by word."""

    streams = True
    says = True

    def chat(self, messages, tools=None, on_thought=None, on_text=None) -> ChatReply:
        reply = super().chat(messages, tools)
        if on_thought is not None and reply.reasoning:
            on_thought(reply.reasoning)
        if on_text is not None and reply.content:
            for word in reply.content.split(" "):
                on_text(word + " ")
        return reply


def test_the_answer_is_told_as_it_is_written_and_taken_back_before_a_tool(tmp_path: Path) -> None:
    import dataclasses

    first = dataclasses.replace(calls(("list_dir", {"folder": "~/notes"})), content="I will look.", reasoning="Notes.")
    llm = SayingLLM(first, text("There is one note: todo.md."))
    agent, log = agent_for(tmp_path, llm)
    told: list[dict] = []
    agent.on_step = told.append
    reply = agent.handle("What notes do I have?")
    kinds = [(s["kind"], s.get("reset", False)) for s in told]
    # The sentence before the tool call was shown and then taken away; the tool; then the real answer.
    assert kinds[0] == ("thought", False) and ("answer", True) in kinds and kinds.index(("answer", True)) < kinds.index(("tool", False))
    after = "".join(s["text"] for s in told[kinds.index(("tool", False)):] if s["kind"] == "answer")
    assert after.strip() == reply.text == "There is one note: todo.md."
    assert "one note" not in "".join(line for line in log.read_text().splitlines() if '"step"' in line)  # nothing of it is logged as a step


def test_with_the_steps_switched_off_only_the_answer_is_told(tmp_path: Path) -> None:
    import dataclasses

    first = dataclasses.replace(calls(("list_dir", {"folder": "~/notes"})), reasoning="Notes.")
    agent, _ = agent_for(tmp_path, SayingLLM(first, dataclasses.replace(text("One note."), reasoning="One.")))
    agent.policy = dataclasses.replace(Policy.default(tmp_path / "home"), show_steps=False)
    told: list[dict] = []
    agent.on_step = told.append
    assert agent.handle("What notes do I have?").text == "One note."
    assert {s["kind"] for s in told} == {"answer"} and "".join(s["text"] for s in told).strip() == "One note."


def test_what_is_said_is_gathered_cut_at_its_limit_and_thoughts_come_first() -> None:
    now = [0.0]
    told: list[dict] = []
    thoughts = steps.Thoughts("r1", told.append, clock=lambda: now[0])
    thoughts.add("Hm.")
    now[0] = 1.0
    thoughts.say("Hel")
    thoughts.say("lo")
    assert [(s["kind"], s["text"]) for s in told] == [("thought", "Hm."), ("answer", "Hel")]  # the first piece at once, the next waits
    thoughts.flush_said()
    assert told[-1] == {"request_id": "r1", "kind": "answer", "text": "lo"}
    thoughts.say("x" * (steps.MAX_ANSWER_CHARS + 50))
    thoughts.flush_said()
    assert sum(len(s["text"]) for s in told if s["kind"] == "answer") == steps.MAX_ANSWER_CHARS
    thoughts.unsay()
    assert told[-1] == {"request_id": "r1", "kind": "answer", "text": "", "reset": True}
    thoughts.unsay()
    assert told[-1]["reset"] is True and sum(1 for s in told if s.get("reset")) == 1  # nothing shown: nothing to take back


def test_a_streamed_reply_hands_on_what_is_written(streaming) -> None:
    said: list[str] = []
    reply = client(streaming).chat([{"role": "user", "content": "hi"}], tools=[{"type": "function", "function": {"name": "read_file", "parameters": {}}}],
                                   on_thought=lambda piece: None, on_text=said.append)  # fmt: skip
    assert "".join(said) == reply.content == "I will look."
