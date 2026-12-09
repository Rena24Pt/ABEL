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

STATUS = {"brain": "local", "model": "inkling-2-mini", "gpu_used_mb": 12800, "gpu_total_mb": 16300, "resting": False,
          "cpu_percent": 7, "gpu_percent": 41, "ram_used_mb": 9100, "ram_total_mb": 31900}  # fmt: skip
NOTHING = {"brain": None, "model": None, "gpu_used_mb": None, "gpu_total_mb": None, "resting": False,
           "cpu_percent": None, "gpu_percent": None, "ram_used_mb": None, "ram_total_mb": None}  # fmt: skip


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


def quiet_for(her: Client, seconds: float, kind: str = "status") -> bool:
    """True when no message of this kind arrives for that long (read straight from the socket, so a
    wait that ends in silence leaves the connection usable)."""
    import select

    deadline, pending = time.monotonic() + seconds, b""
    while (left := deadline - time.monotonic()) > 0:
        ready, _, _ = select.select([her.sock], [], [], left)
        if not ready:
            break
        data = her.sock.recv(65536)
        if not data:
            break
        pending += data
        *lines, pending = pending.split(b"\n")
        if any(json.loads(line).get("type") == kind for line in lines if line):
            return False
    return True


def test_kiri_panel_reaches_the_avatar(served) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "kiri.sock")
    assert her.hello["protocol"] == PROTOCOL == 9
    for action in ("toggle", "open", "close"):
        assert notice(tmp_path, {"type": "panel", "action": action}) == {"type": "panel_done", "shown": True}
        assert her.until("panel") == {"type": "panel", "action": action}


def test_without_an_avatar_it_says_so_and_the_command_tells_by_its_exit_code(served, tmp_path, monkeypatch) -> None:
    server, _, _ = served
    assert notice(tmp_path, {"type": "panel", "action": "toggle"}) == {"type": "panel_done", "shown": False}
    assert cli.main(["panel"]) == 1  # the core answered, but nobody showed it
    her = Client(tmp_path / "kiri.sock")
    assert cli.main(["panel"]) == 0 and her.until("panel")["action"] == "toggle"
    assert cli.main(["panel", "close"]) == 0 and her.until("panel")["action"] == "close"
    assert cli.main(["panel", "sideways"]) == 2
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "nowhere"))
    assert cli.main(["panel"]) == 1  # Mr. Kiri is not running


@pytest.mark.parametrize("bad", [{"action": "explode"}, {}, {"action": "open", "extra": 1}, {"action": 5}])
def test_a_bad_panel_message_is_refused(served, bad) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "kiri.sock")
    assert notice(tmp_path, {"type": "panel", **bad})["type"] == "error" and quiet_for(her, 0.2, "panel")


def test_panel_messages_are_rate_limited(served, monkeypatch) -> None:
    server, _, tmp_path = served
    monkeypatch.setattr(ipc, "PANEL_EVENTS_PER_MINUTE", 3)
    answers = [notice(tmp_path, {"type": "panel", "action": "toggle"})["type"] for _ in range(5)]
    assert answers == ["panel_done"] * 3 + ["error"] * 2


def test_status_comes_at_once_and_then_again_while_watched(served) -> None:
    server, source, tmp_path = served
    her = Client(tmp_path / "kiri.sock")
    assert quiet_for(her, 0.2) and source.calls == 0  # nothing is looked up while no panel watches
    her.send({"type": "watch", "on": True})
    first = her.until("status")
    assert first == {"type": "status", **STATUS}
    assert her.until("status") == first and her.until("status") == first
    her.send({"type": "watch", "on": False})
    time.sleep(0.15)
    calls = source.calls
    assert quiet_for(her, 0.3) and source.calls == calls


def test_watching_twice_does_not_double_the_readouts(served) -> None:
    server, source, tmp_path = served
    her = Client(tmp_path / "kiri.sock")
    her.send({"type": "watch", "on": True})
    her.send({"type": "watch", "on": True})
    her.until("status")
    time.sleep(0.5)
    assert source.calls <= 14  # one loop at 20 a second, not two


def test_status_stops_when_the_avatar_goes(served) -> None:
    server, source, tmp_path = served
    her = Client(tmp_path / "kiri.sock")
    her.send({"type": "watch", "on": True})
    her.until("status")
    her.file.close()  # both: a socket with a file object on it stays open until the file is closed too
    her.sock.close()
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
    her = Client(tmp_path / "kiri.sock")
    her.send({"type": "watch", "on": True})
    assert her.until("status") == {"type": "status", **NOTHING}
    source.fail = False
    for _ in range(20):
        if her.until("status")["brain"] == "local":  # and the loop is still alive
            break
    else:
        raise AssertionError("the readouts never recovered")


def test_odd_values_from_the_source_are_cleaned(served) -> None:
    server, source, tmp_path = served
    source.__class__ = type("Odd", (Source,), {"__call__": lambda self: {"brain": 5, "model": "m" * 500, "gpu_used_mb": "many", "gpu_total_mb": -1, "resting": "yes", "extra": 1,
                                                                         "cpu_percent": 250, "gpu_percent": "9", "ram_used_mb": True, "ram_total_mb": 12.6}})  # fmt: skip
    her = Client(tmp_path / "kiri.sock")
    her.send({"type": "watch", "on": True})
    status = her.until("status")
    assert set(status) == {"type", *NOTHING}
    assert (status["cpu_percent"], status["gpu_percent"], status["ram_used_mb"], status["ram_total_mb"]) == (None, None, None, 12)
    assert status["brain"] is None and len(status["model"]) <= 80 and status["gpu_used_mb"] is None and status["gpu_total_mb"] is None and status["resting"] is False


def test_watch_is_refused_on_the_notice_socket_and_a_bad_watch_on_the_main_one(served) -> None:
    server, source, tmp_path = served
    assert notice(tmp_path, {"type": "watch", "on": True})["type"] == "error" and source.calls == 0
    her = Client(tmp_path / "kiri.sock")
    for bad in [{"type": "watch"}, {"type": "watch", "on": "yes"}, {"type": "watch", "on": True, "every": 0.001}]:
        her.send(bad)
        assert her.until("error")["code"] == "bad_message"
    assert source.calls == 0


# --- a spoken yes or no ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "means"),
    [("Yes.", True), ("yes", True), (" Go ahead! ", True), ("Okay", True), ("No.", False), ("nope", False), ("Never mind.", False), ("Don't", False),
     ("yes or no", None), ("I said no such thing", None), ("yesterday", None), ("open steam yes", None), ("", None), ("not yes", None)],
)  # fmt: skip
def test_only_a_whole_plain_yes_or_no_counts(said: str, means) -> None:
    assert ipc.spoken_answer(said) is means


def heard_by(her: Client, served, message: dict, voice_pid) -> dict:
    server, _, tmp_path = served
    server.voice_pid = voice_pid
    assert notice(tmp_path, {"type": "voice", "event": "heard", **message})["shown"] is True
    return her.until("heard")


def test_a_yes_is_passed_on_only_from_the_voice_service_after_the_users_key(served) -> None:
    import os

    mine = os.getpid()  # the test itself writes to the socket, so it plays the voice service
    her = Client(served[2] / "kiri.sock")
    assert heard_by(her, served, {"text": "Yes.", "by": "key"}, lambda: mine) == {"type": "heard", "text": "Yes.", "answer": True}
    assert heard_by(her, served, {"text": "no", "by": "key"}, lambda: mine)["answer"] is False


def test_a_yes_from_any_other_program_is_only_words(served) -> None:
    her = Client(served[2] / "kiri.sock")
    assert "answer" not in heard_by(her, served, {"text": "yes", "by": "key"}, lambda: 1_999_999)  # not the voice service
    assert "answer" not in heard_by(her, served, {"text": "yes", "by": "key"}, lambda: None)  # no voice service at all


def test_a_yes_after_his_name_or_inside_a_sentence_is_only_words(served) -> None:
    import os

    mine = os.getpid()
    her = Client(served[2] / "kiri.sock")
    assert "answer" not in heard_by(her, served, {"text": "yes", "by": "wake"}, lambda: mine)  # anyone in the room can say her name
    assert "answer" not in heard_by(her, served, {"text": "yes"}, lambda: mine)
    assert "answer" not in heard_by(her, served, {"text": "yes open the config", "by": "key"}, lambda: mine)


# --- ABEL's overlay: show, hide, chat; her colour; her load; her words ----------------------------


@pytest.mark.parametrize(("args", "action"), [(["show"], "toggle"), (["hide"], "hide"), (["chat"], "chat")])
def test_show_hide_and_chat_reach_the_avatar(served, monkeypatch, args, action) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "kiri.sock")
    assert cli.main(args) == 0
    assert her.until("overlay") == {"type": "overlay", "action": action}


def test_overlay_messages_are_fixed_words_and_only_from_the_notice_socket(served) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "kiri.sock")
    for bad in [{"type": "overlay"}, {"type": "overlay", "action": "explode"}, {"type": "overlay", "action": "show", "x": 1}, {"type": "overlay", "action": ["show"]}]:
        assert notice(tmp_path, bad)["type"] == "error"
    her.send({"type": "overlay", "action": "show"})  # not the avatar's to send
    assert her.until("error")["code"] == "bad_message"
    assert cli.main(["show"]) == 0 and her.until("overlay")


def test_without_an_avatar_show_says_so_by_its_exit_code(served) -> None:
    assert cli.main(["show"]) == 1 and cli.main(["chat"]) == 1


def test_the_machines_load_is_read_from_proc_and_one_fixed_query() -> None:
    machine = ipc._Machine()
    stat1 = "cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 2 3\n"
    stat2 = "cpu  150 0 150 900 0 0 0 0 0 0\n"
    meminfo = "MemTotal:       32000000 kB\nMemFree:  1 kB\nMemAvailable:   24000000 kB\n"
    first = machine.look(stat1, meminfo, lambda: 37)
    assert "cpu_percent" not in first and first == {"ram_used_mb": 7812, "ram_total_mb": 31250, "gpu_percent": 37}  # one look is no rate yet
    second = machine.look(stat2, meminfo, lambda: None)
    assert second["cpu_percent"] == 50.0 and "gpu_percent" not in second
    assert ipc._Machine().look("garbage", "nothing here", lambda: None) == {}
    assert ipc._Machine().look("cpu x y z", "MemTotal: 0 kB\nMemAvailable: 0 kB", lambda: (_ for _ in ()).throw(OSError())) == {}


def test_a_brains_colour_is_the_owners_choice_or_follows_where_it_is(tmp_path) -> None:
    from kiri_core.brains import BrainError, Brains

    path = tmp_path / "brains.toml"
    base = '[brains.main]\nkind = "tools"\nurl = "http://127.0.0.1:8080/v1"\n{main}\n[brains.far]\nkind = "tools"\nurl = "https://x.example.org/v1"\nlocation = "remote"\n{far}\n'
    path.write_text(base.format(main="", far=""))
    found = Brains.load(config_path=path, env={}).all
    assert (found["main"].tint, found["far"].tint) == ("green", "blue")
    path.write_text(base.format(main='colour = "red"', far='colour = "green"'))
    found = Brains.load(config_path=path, env={}).all
    assert (found["main"].tint, found["far"].tint) == ("red", "green")
    path.write_text(base.format(main='colour = "purple"', far=""))
    with pytest.raises(BrainError):
        Brains.load(config_path=path, env={})


def test_her_words_are_counted_out_at_the_voices_pace(served) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "kiri.sock")
    link = server._avatar
    began = time.monotonic()
    server._pulse_words(link, "All done, Creator. `code` is **not** said `like this`.", 4.0)
    words = [her.until("word") for _ in range(9)]
    assert [w["index"] for w in words] == list(range(9)) and all(w["of"] == 9 for w in words)
    assert 0.1 < time.monotonic() - began < 2.0  # spread over the speech, not all at once
    server._pulse_words(link, "one two three four five six seven eight nine ten", 150.0)
    server._pulse_words(link, "new answer", 1.0)  # a new answer: the old count stops
    seen = [her.until("word") for _ in range(3)]
    assert seen[-1] == {"type": "word", "index": 1, "of": 2}
    assert quiet_for(her, 0.4, kind="word")
