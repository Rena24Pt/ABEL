"""Tests for the panel's two messages: `kiri panel` reaching the avatar, and the readouts while a panel watches."""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest

from kiri_core import cli, ipc
from kiri_core.agent import Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.ipc import PROTOCOL, IpcServer
from kiri_core.permissions import Policy

from fakes import FakeLLM
from test_chat_commands import Client

STATUS = {"brain": "local", "model": "inkling-2-mini", "gpu_used_mb": 12800, "gpu_total_mb": 16300, "resting": False}


class Source:
    def __init__(self) -> None:
        self.calls, self.fail = 0, False

    def __call__(self) -> dict:
        self.calls += 1
        if self.fail:
            raise RuntimeError("nvidia-smi went away")
        return dict(STATUS)


@pytest.fixture
def served(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(ipc, "STATUS_EVERY_S", 0.05)
    (tmp_path / "home").mkdir()
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    agent = Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy)
    source = Source()
    server = IpcServer(agent, tmp_path / "kiri.sock", notify_path=tmp_path / "kiri-notify.sock", status=source)
    server.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, source, tmp_path
    server.close()


def notice(tmp_path: Path, message: dict) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(tmp_path / "kiri-notify.sock"))
        sock.sendall(json.dumps(message).encode() + b"\n")
        return json.loads(sock.recv(65536).split(b"\n")[0])


def quiet_for(him: Client, seconds: float, kind: str = "status") -> bool:
    """True when no message of this kind arrives for that long (read straight from the socket, so a
    wait that ends in silence leaves the connection usable)."""
    import select

    deadline, pending = time.monotonic() + seconds, b""
    while (left := deadline - time.monotonic()) > 0:
        ready, _, _ = select.select([him.sock], [], [], left)
        if not ready:
            break
        data = him.sock.recv(65536)
        if not data:
            break
        pending += data
        *lines, pending = pending.split(b"\n")
        if any(json.loads(line).get("type") == kind for line in lines if line):
            return False
    return True


def test_kiri_panel_reaches_the_avatar(served) -> None:
    server, _, tmp_path = served
    him = Client(tmp_path / "kiri.sock")
    assert him.hello["protocol"] == PROTOCOL == 6
    for action in ("toggle", "open", "close"):
        assert notice(tmp_path, {"type": "panel", "action": action}) == {"type": "panel_done", "shown": True}
        assert him.until("panel") == {"type": "panel", "action": action}


def test_without_an_avatar_it_says_so_and_the_command_tells_by_its_exit_code(served, tmp_path, monkeypatch) -> None:
    server, _, _ = served
    assert notice(tmp_path, {"type": "panel", "action": "toggle"}) == {"type": "panel_done", "shown": False}
    assert cli.main(["panel"]) == 1  # the core answered, but nobody showed it
    him = Client(tmp_path / "kiri.sock")
    assert cli.main(["panel"]) == 0 and him.until("panel")["action"] == "toggle"
    assert cli.main(["panel", "close"]) == 0 and him.until("panel")["action"] == "close"
    assert cli.main(["panel", "sideways"]) == 2
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "nowhere"))
    assert cli.main(["panel"]) == 1  # Mr. Kiri is not running


@pytest.mark.parametrize("bad", [{"action": "explode"}, {}, {"action": "open", "extra": 1}, {"action": 5}])
def test_a_bad_panel_message_is_refused(served, bad) -> None:
    server, _, tmp_path = served
    him = Client(tmp_path / "kiri.sock")
    assert notice(tmp_path, {"type": "panel", **bad})["type"] == "error" and quiet_for(him, 0.2, "panel")


def test_panel_messages_are_rate_limited(served, monkeypatch) -> None:
    server, _, tmp_path = served
    monkeypatch.setattr(ipc, "PANEL_EVENTS_PER_MINUTE", 3)
    answers = [notice(tmp_path, {"type": "panel", "action": "toggle"})["type"] for _ in range(5)]
    assert answers == ["panel_done"] * 3 + ["error"] * 2


def test_status_comes_at_once_and_then_again_while_watched(served) -> None:
    server, source, tmp_path = served
    him = Client(tmp_path / "kiri.sock")
    assert quiet_for(him, 0.2) and source.calls == 0  # nothing is looked up while no panel watches
    him.send({"type": "watch", "on": True})
    first = him.until("status")
    assert first == {"type": "status", **STATUS}
    assert him.until("status") == first and him.until("status") == first
    him.send({"type": "watch", "on": False})
    time.sleep(0.15)
    calls = source.calls
    assert quiet_for(him, 0.3) and source.calls == calls


def test_watching_twice_does_not_double_the_readouts(served) -> None:
    server, source, tmp_path = served
    him = Client(tmp_path / "kiri.sock")
    him.send({"type": "watch", "on": True})
    him.send({"type": "watch", "on": True})
    him.until("status")
    time.sleep(0.5)
    assert source.calls <= 14  # one loop at 20 a second, not two


def test_status_stops_when_the_avatar_goes(served) -> None:
    server, source, tmp_path = served
    him = Client(tmp_path / "kiri.sock")
    him.send({"type": "watch", "on": True})
    him.until("status")
    him.file.close()  # both: a socket with a file object on it stays open until the file is closed too
    him.sock.close()
    time.sleep(0.3)
    calls = source.calls
    time.sleep(0.3)
    assert source.calls == calls
    again = None
    for _ in range(50):
        try:
            again = Client(tmp_path / "kiri.sock")
            break
        except OSError:
            time.sleep(0.1)
    assert again is not None and quiet_for(again, 0.3)  # a new avatar gets none until it asks


def test_a_status_source_that_fails_sends_nulls_not_errors(served) -> None:
    server, source, tmp_path = served
    source.fail = True
    him = Client(tmp_path / "kiri.sock")
    him.send({"type": "watch", "on": True})
    assert him.until("status") == {"type": "status", "brain": None, "model": None, "gpu_used_mb": None, "gpu_total_mb": None, "resting": False}
    source.fail = False
    for _ in range(20):
        if him.until("status")["brain"] == "local":  # and the loop is still alive
            break
    else:
        raise AssertionError("the readouts never recovered")


def test_odd_values_from_the_source_are_cleaned(served) -> None:
    server, source, tmp_path = served
    source.__class__ = type("Odd", (Source,), {"__call__": lambda self: {"brain": 5, "model": "m" * 500, "gpu_used_mb": "many", "gpu_total_mb": -1, "resting": "yes", "extra": 1}})
    him = Client(tmp_path / "kiri.sock")
    him.send({"type": "watch", "on": True})
    status = him.until("status")
    assert set(status) == {"type", "brain", "model", "gpu_used_mb", "gpu_total_mb", "resting"}
    assert status["brain"] is None and len(status["model"]) <= 80 and status["gpu_used_mb"] is None and status["gpu_total_mb"] is None and status["resting"] is False


def test_watch_is_refused_on_the_notice_socket_and_a_bad_watch_on_the_main_one(served) -> None:
    server, source, tmp_path = served
    assert notice(tmp_path, {"type": "watch", "on": True})["type"] == "error" and source.calls == 0
    him = Client(tmp_path / "kiri.sock")
    for bad in [{"type": "watch"}, {"type": "watch", "on": "yes"}, {"type": "watch", "on": True, "every": 0.001}]:
        him.send(bad)
        assert him.until("error")["code"] == "bad_message"
    assert source.calls == 0


# --- a spoken yes or no ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "means"),
    [("Yes.", True), ("yes", True), (" Go ahead! ", True), ("Okay", True), ("No.", False), ("nope", False), ("Never mind.", False), ("Don't", False),
     ("yes or no", None), ("I said no such thing", None), ("yesterday", None), ("open steam yes", None), ("", None), ("not yes", None)],
)  # fmt: skip
def test_only_a_whole_plain_yes_or_no_counts(said: str, means) -> None:
    assert ipc.spoken_answer(said) is means


def heard_by(him: Client, served, message: dict, voice_pid) -> dict:
    server, _, tmp_path = served
    server.voice_pid = voice_pid
    assert notice(tmp_path, {"type": "voice", "event": "heard", **message})["shown"] is True
    return him.until("heard")


def test_a_yes_is_passed_on_only_from_the_voice_service_after_the_users_key(served) -> None:
    import os

    mine = os.getpid()  # the test itself writes to the socket, so it plays the voice service
    him = Client(served[2] / "kiri.sock")
    assert heard_by(him, served, {"text": "Yes.", "by": "key"}, lambda: mine) == {"type": "heard", "text": "Yes.", "answer": True}
    assert heard_by(him, served, {"text": "no", "by": "key"}, lambda: mine)["answer"] is False


def test_a_yes_from_any_other_program_is_only_words(served) -> None:
    him = Client(served[2] / "kiri.sock")
    assert "answer" not in heard_by(him, served, {"text": "yes", "by": "key"}, lambda: 1_999_999)  # not the voice service
    assert "answer" not in heard_by(him, served, {"text": "yes", "by": "key"}, lambda: None)  # no voice service at all


def test_a_yes_after_his_name_or_inside_a_sentence_is_only_words(served) -> None:
    import os

    mine = os.getpid()
    him = Client(served[2] / "kiri.sock")
    assert "answer" not in heard_by(him, served, {"text": "yes", "by": "wake"}, lambda: mine)  # anyone in the room can say his name
    assert "answer" not in heard_by(him, served, {"text": "yes"}, lambda: mine)
    assert "answer" not in heard_by(him, served, {"text": "yes open the config", "by": "key"}, lambda: mine)
