"""Tests for the IPC server (phase 3, step 1): the avatar talks to the core over a Unix socket.

One JSON object per line. The avatar only shows things and passes on what the user typed or
clicked; every decision stays in the core. See docs/ipc-protocol.md.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import threading
import time
from pathlib import Path

import pytest

from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.ipc import MAX_LINE_BYTES, PROTOCOL, IpcError, IpcServer, default_socket_path
from abel_core.llm import LLMUnavailableError
from abel_core.permissions import Policy

from conftest import wait_for
from fakes import FakeLLM, calls, text


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / "Notes").mkdir(parents=True)
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[assistant]\nnotes_file = "~/Notes/notes.md"\n')
    return Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)


class Client:
    def __init__(self, path: Path) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(str(path))
        self.file = self.sock.makefile("rwb")

    def send(self, message: dict | bytes) -> None:
        data = message if isinstance(message, bytes) else json.dumps(message).encode()
        self.file.write(data + b"\n")
        self.file.flush()

    def read(self) -> dict | None:
        line = self.file.readline()
        return json.loads(line) if line else None

    def until(self, kind: str) -> dict:
        """Read messages until one of this type arrives; the ones before it are kept in ``seen``."""
        self.seen: list[dict] = []
        while True:
            message = self.read()
            assert message is not None, f"connection closed while waiting for {kind}; saw {self.seen}"
            if message["type"] == kind:
                return message
            self.seen.append(message)

    def close(self) -> None:
        self.file.close()
        self.sock.close()


def next_avatar(path: Path) -> Client:
    """Connect after another avatar left, and read the hello. The core takes a moment to let the old one
    go and says "busy" until then; the real avatar tries again too."""

    def let_in() -> Client | None:
        client = Client(path)
        if client.read()["type"] == "hello":
            return client
        client.close()
        return None

    return wait_for(let_in)


@pytest.fixture
def start(tmp_path: Path, policy: Policy):
    running: list[IpcServer] = []

    def _start(*script, **kw) -> tuple[IpcServer, Agent, Path]:
        path = tmp_path / f"abel-{len(running)}.sock"
        agent = Agent(FakeLLM(*script), build_registry(policy, assistant=True), AuditLog(tmp_path / "audit.jsonl"),
                      policy=policy)  # fmt: skip
        server = IpcServer(agent, path, **kw)
        server.start()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        running.append(server)
        return server, agent, path

    yield _start
    for server in running:
        server.close()


def note(home: Path) -> str:
    path = home / "Notes/notes.md"
    return path.read_text() if path.exists() else ""


ADD_NOTE = (calls(("add_note", {"text": "dentist on Monday"})), text("Saved."))


# --- connecting --------------------------------------------------------------------------------


def test_the_core_says_hello_with_the_protocol_version(start) -> None:
    _, _, path = start()
    hello = Client(path).read()
    assert (hello["type"], hello["protocol"], hello["state"]) == ("hello", PROTOCOL, "idle")


def test_the_socket_is_private(start) -> None:
    _, _, path = start()
    mode = os.stat(path).st_mode
    assert stat.S_ISSOCK(mode) and mode & 0o777 == 0o600


def test_the_main_socket_is_in_a_folder_of_its_own_and_the_others_where_the_hooks_look(tmp_path, monkeypatch) -> None:
    from abel_core import session_hook
    from abel_core.ipc import default_notify_path, default_voice_path

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert default_socket_path() == tmp_path / "abel" / "abel.sock"  # an agent is started with this folder hidden
    assert default_notify_path() == tmp_path / session_hook.NOTIFY_SOCKET_NAME
    assert default_voice_path() == tmp_path / "abel-voice.sock"
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    with pytest.raises(IpcError):
        default_socket_path()  # no world-writable fallback such as /tmp


def test_its_folder_is_made_private_and_a_link_in_its_place_is_refused(tmp_path, policy) -> None:
    def server(path: Path) -> IpcServer:
        return IpcServer(Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl")), path)

    made = server(tmp_path / "abel" / "abel.sock")
    made.start()
    assert (tmp_path / "abel").stat().st_mode & 0o777 == 0o700
    made.close()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(IpcError):
        server(tmp_path / "link" / "abel.sock").start()


def test_a_connection_from_another_user_is_dropped(start) -> None:
    _, _, path = start(allowed_uid=os.geteuid() + 1)
    client = Client(path)
    assert client.read() is None  # closed without a word


# --- a conversation ------------------------------------------------------------------------------


def test_a_question_gets_states_and_an_answer(start) -> None:
    _, _, path = start(text("It is at ~/.config/hypr/hyprland.lua"))
    client = Client(path)
    client.read()
    client.send({"type": "user_message", "text": "where is my hyprland config?"})
    assert client.read() == {"type": "state", "value": "thinking"}
    answer = client.read()
    assert answer["type"] == "assistant_message" and answer["text"] == "It is at ~/.config/hypr/hyprland.lua"
    assert answer["source"] == "local" and answer["actions"] == [] and answer["request_id"]
    assert client.read() == {"type": "state", "value": "idle"}


def test_an_answer_says_how_long_it_took(start) -> None:
    _, _, path = start(text("Four."))
    client = Client(path)
    client.read()
    client.send({"type": "user_message", "text": "two plus two?"})
    answer = client.until("assistant_message")
    assert {"seconds", "tokens_out", "model"} <= set(answer)
    assert isinstance(answer["seconds"], float) and 0 <= answer["seconds"] < 5
    assert answer["tokens_out"] is None or isinstance(answer["tokens_out"], int)
    assert answer["model"] is None or isinstance(answer["model"], str)


def test_the_answer_lists_the_tools_that_really_ran(start, home) -> None:
    (home / "a.txt").write_text("hello\n")
    _, _, path = start(calls(("read_file", {"path": "~/a.txt"})), text("It says hello."))
    client = Client(path)
    client.send({"type": "user_message", "text": "what is in a.txt?"})
    answer = client.until("assistant_message")
    assert answer["actions"] == [{"tool": "read_file", "outcome": "ok", "error_code": None}]


def test_a_failed_request_is_an_error_and_the_core_goes_back_to_idle(start) -> None:
    _, _, path = start(text(""))
    client = Client(path)
    client.send({"type": "user_message", "text": "hi"})
    error = client.until("error")
    assert error["code"] == "empty_reply" and error["message"]
    assert client.read() == {"type": "state", "value": "idle"}


def test_when_the_model_server_is_down_the_state_is_offline(start) -> None:
    _, _, path = start(LLMUnavailableError("Could not reach the local model server."))
    client = Client(path)
    client.send({"type": "user_message", "text": "hi"})
    assert client.until("error")["code"] == "llm_unavailable"
    assert client.read() == {"type": "state", "value": "offline"}


def test_reset_forgets_the_conversation(start) -> None:
    _, agent, path = start(text("one"))
    client = Client(path)
    client.send({"type": "user_message", "text": "hi"})
    client.until("assistant_message")
    assert agent.history
    client.send({"type": "reset"})
    assert client.until("reset_done") == {"type": "reset_done"}
    assert agent.history == []


# --- confirmations ---------------------------------------------------------------------------------


def test_the_panel_can_start_and_stop_watching_while_a_card_is_open(start, home, monkeypatch) -> None:
    from abel_core import ipc

    monkeypatch.setattr(ipc, "STATUS_EVERY_S", 0.05)
    looked = []
    _, _, path = start(*ADD_NOTE, status=lambda: looked.append(1) or {"brain": "local"})
    client = Client(path)
    client.send({"type": "user_message", "text": "note that the dentist is on Monday"})
    request = client.until("confirm_request")
    client.send({"type": "watch", "on": True})
    assert client.until("status")["brain"] == "local" and client.until("status")
    assert not any(m.get("type") == "error" for m in client.seen)  # not "answer the confirmation first"
    client.send({"type": "watch", "on": False})
    time.sleep(0.2)
    count = len(looked)
    time.sleep(0.3)
    assert len(looked) == count  # nobody watches: nothing is looked up any more
    client.send({"type": "confirm_response", "id": request["id"], "approved": True})
    assert client.until("assistant_message")


def test_a_change_waits_for_the_users_yes(start, home) -> None:
    _, _, path = start(*ADD_NOTE)
    client = Client(path)
    client.send({"type": "user_message", "text": "note that the dentist is on Monday"})
    request = client.until("confirm_request")
    assert {"type": "state", "value": "confirm_request"} in client.seen
    assert request["action"] == "add_note" and request["level"] == "change" and request["summary"]
    assert ["Note", "dentist on Monday"] in request["details"]
    assert note(home) == ""  # nothing happened yet
    client.send({"type": "confirm_response", "id": request["id"], "approved": True})
    assert client.until("assistant_message")["text"] == "Saved."
    assert "dentist on Monday" in note(home)


@pytest.mark.parametrize("approved", [False, "true", "yes", 1, None])
def test_only_a_real_true_approves(start, home, approved) -> None:
    _, _, path = start(*ADD_NOTE)
    client = Client(path)
    client.send({"type": "user_message", "text": "note it"})
    request = client.until("confirm_request")
    client.send({"type": "confirm_response", "id": request["id"], "approved": approved})
    client.until("assistant_message")
    assert note(home) == ""


def test_an_answer_for_another_confirmation_does_not_approve_this_one(start, home) -> None:
    _, _, path = start(*ADD_NOTE, confirm_timeout_s=0.5)
    client = Client(path)
    client.send({"type": "user_message", "text": "note it"})
    client.until("confirm_request")
    client.send({"type": "confirm_response", "id": "something-else", "approved": True})
    client.until("assistant_message")
    assert note(home) == ""


def test_no_answer_in_time_means_no(start, home) -> None:
    _, _, path = start(*ADD_NOTE, confirm_timeout_s=0.3)
    client = Client(path)
    client.send({"type": "user_message", "text": "note it"})
    client.until("confirm_request")
    client.until("assistant_message")  # arrives by itself after the timeout
    assert note(home) == ""


def test_other_messages_while_a_confirmation_is_open_do_not_approve_it(start, home) -> None:
    _, _, path = start(*ADD_NOTE, confirm_timeout_s=0.5)
    client = Client(path)
    client.send({"type": "user_message", "text": "note it"})
    client.until("confirm_request")
    client.send({"type": "user_message", "text": "yes"})
    client.send(b"not json")
    client.until("assistant_message")
    assert note(home) == ""


def test_hanging_up_during_a_confirmation_means_no(start, home) -> None:
    server, agent, path = start(*ADD_NOTE, confirm_timeout_s=5)
    client = Client(path)
    client.send({"type": "user_message", "text": "note it"})
    client.until("confirm_request")
    client.close()
    deadline = time.monotonic() + 3
    while agent.llm.script and time.monotonic() < deadline:  # the request finishes: the model is told "declined"
        time.sleep(0.02)
    assert not agent.llm.script and note(home) == ""


def test_with_no_avatar_connected_nothing_can_be_confirmed(start, home) -> None:
    _, agent, path = start(*ADD_NOTE)
    client = Client(path)
    client.read()
    client.close()
    time.sleep(0.1)
    agent.handle("note it")  # somebody calls the agent while no avatar is there
    assert note(home) == ""


# --- bad input -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "message, code",
    [
        (b"not json", "bad_message"),
        (b"[1, 2]", "bad_message"),
        ({"type": "launch_missiles"}, "bad_message"),
        ({"type": "user_message"}, "bad_message"),
        ({"type": "user_message", "text": 5}, "bad_message"),
        ({"type": "user_message", "text": "hi", "sudo": True}, "bad_message"),
        ({"type": "user_message", "text": ""}, "bad_message"),
        ({"type": "user_message", "text": "x" * 5000}, "bad_message"),
        ({"type": "confirm_response", "id": "c1", "approved": True}, "nothing_to_confirm"),
    ],
)
def test_a_bad_message_gets_an_error_and_the_connection_goes_on(start, message, code: str) -> None:
    _, agent, path = start(text("still here"))
    client = Client(path)
    client.send(message)
    assert client.until("error")["code"] == code
    client.send({"type": "user_message", "text": "hi"})
    assert client.until("assistant_message")["text"] == "still here"
    assert len(agent.llm.calls) == 1  # the bad message never reached the model


def test_a_line_that_is_far_too_long_ends_the_connection(start) -> None:
    _, _, path = start()
    client = Client(path)
    client.read()
    try:
        client.send(b"x" * (MAX_LINE_BYTES + 10))
        assert client.until("error")["code"] == "line_too_long"
        assert client.read() is None
    except (BrokenPipeError, ConnectionResetError):
        pass  # the core hung up while we were still sending: also fine


def test_text_with_control_characters_arrives_as_data(start) -> None:
    _, _, path = start(text("line one\nline two \x1b[31mred\x1b[0m"))
    client = Client(path)
    client.send({"type": "user_message", "text": "hi"})
    raw_answer = client.until("assistant_message")
    assert raw_answer["text"] == "line one\nline two \x1b[31mred\x1b[0m"  # JSON-escaped on the wire, one line


# --- one avatar at a time, and the socket file ---------------------------------------------------


def test_a_second_avatar_is_told_the_core_is_busy(start) -> None:
    _, _, path = start(text("for the first"))
    first = Client(path)
    first.read()
    second = Client(path)
    assert second.read() == {"type": "error", "code": "busy", "message": "Another avatar is already connected."}
    assert second.read() is None
    first.send({"type": "user_message", "text": "hi"})
    assert first.until("assistant_message")["text"] == "for the first"


def test_after_the_avatar_leaves_a_new_one_can_connect(start) -> None:
    _, _, path = start(text("welcome back"))
    first = Client(path)
    first.read()
    first.close()
    second = next_avatar(path)
    second.send({"type": "user_message", "text": "hi"})
    assert second.until("assistant_message")["text"] == "welcome back"


def test_a_stale_socket_file_is_replaced(tmp_path, policy) -> None:
    path = tmp_path / "stale.sock"
    old = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old.bind(str(path))
    old.close()  # the file stays behind, nobody listens
    agent = Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"))
    server = IpcServer(agent, path)
    server.start()
    try:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        assert Client(path).read()["type"] == "hello"
    finally:
        server.close()
    assert not path.exists()  # closing removes the socket file


def test_a_second_core_does_not_take_over_a_live_socket(start, tmp_path, policy) -> None:
    _, _, path = start()
    agent = Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit2.jsonl"))
    with pytest.raises(IpcError):
        IpcServer(agent, path).start()
    next_avatar(path)  # the first one is untouched (the second core's probe counted as an avatar for a moment)


def test_a_file_that_is_not_a_socket_is_never_removed(tmp_path, policy) -> None:
    path = tmp_path / "abel.sock"
    path.write_text("important\n")
    agent = Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"))
    with pytest.raises(IpcError):
        IpcServer(agent, path).start()
    assert path.read_text() == "important\n"


def test_connections_are_in_the_audit_log(start, tmp_path) -> None:
    _, _, path = start()
    client = Client(path)
    client.read()
    client.close()

    def kinds() -> list[str]:
        return [json.loads(line)["event"] for line in (tmp_path / "audit.jsonl").read_text().splitlines()]

    wait_for(lambda: len(kinds()) >= 2)
    assert kinds()[:2] == ["ipc_connect", "ipc_disconnect"]


# --- starting it ---------------------------------------------------------------------------------


def test_serve_flag_starts_the_server_instead_of_the_terminal(tmp_path, policy, monkeypatch) -> None:
    from abel_core import __main__ as cli

    agent = Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"))
    started = []
    monkeypatch.setattr(cli, "serve", lambda a, out: started.append(a) or 0)
    assert cli.main(["--serve"], agent_factory=lambda: agent) == 0
    assert started == [agent]


def test_after_the_avatar_leaves_nobody_can_be_asked(start) -> None:
    from abel_core.confirm import DenyAll

    _, agent, path = start()
    assert isinstance(agent.confirmer, DenyAll)  # before anyone connected
    client = Client(path)
    client.read()
    assert not isinstance(agent.confirmer, DenyAll)
    client.close()
    time.sleep(0.1)
    assert isinstance(agent.confirmer, DenyAll)


def test_a_line_that_never_ends_is_not_collected_forever(start) -> None:
    _, _, path = start()
    client = Client(path)
    client.read()
    try:
        for _ in range(4):  # four times the limit, and no newline
            client.sock.sendall(b"x" * MAX_LINE_BYTES)
    except (BrokenPipeError, ConnectionResetError):
        pass  # the core hung up while we were still sending
    received = b""
    client.sock.settimeout(3)
    try:
        while chunk := client.sock.recv(4096):  # until the core closes the connection
            received += chunk
    except (ConnectionResetError, BrokenPipeError):
        pass
    assert b"line_too_long" in received or received == b""


def test_after_he_started_a_game_he_rests_as_soon_as_his_answer_is_out(start) -> None:
    _, agent, path = start(text("Started, sir."))
    client = Client(path)
    agent.game_opened = True  # what the open_app tool leaves behind for a game
    client.send({"type": "user_message", "text": "open the game"})
    assert client.until("assistant_message")["text"] == "Started, sir."
    assert client.until("state")["value"] == "resting" or client.until("state")["value"] == "resting"
    assert agent.rest.active and not agent.rest.forced and not agent.game_opened
