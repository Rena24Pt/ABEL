"""Tests for the panel's two messages: `abel panel` reaching the avatar, and the readouts while a panel watches."""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest

from abel_core import cli, ipc
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.ipc import PROTOCOL, IpcServer
from abel_core.permissions import Policy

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
    server = IpcServer(agent, tmp_path / "abel.sock", notify_path=tmp_path / "abel-notify.sock", status=source)
    server.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, source, tmp_path
    server.close()


def notice(tmp_path: Path, message: dict) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(tmp_path / "abel-notify.sock"))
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


def test_abel_panel_reaches_the_avatar(served) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
    assert her.hello["protocol"] == PROTOCOL == 27
    for action in ("toggle", "open", "close"):
        assert notice(tmp_path, {"type": "panel", "action": action}) == {"type": "panel_done", "shown": True}
        assert her.until("panel") == {"type": "panel", "action": action}


def test_abel_app_reaches_the_avatar(served, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    her = Client(tmp_path / "abel.sock")
    assert cli.main(["app"]) == 0 and her.until("overlay") == {"type": "overlay", "action": "app"}


def test_without_an_avatar_it_says_so_and_the_command_tells_by_its_exit_code(served, tmp_path, monkeypatch) -> None:
    server, _, _ = served
    assert notice(tmp_path, {"type": "panel", "action": "toggle"}) == {"type": "panel_done", "shown": False}
    assert cli.main(["panel"]) == 1  # the core answered, but nobody showed it
    her = Client(tmp_path / "abel.sock")
    assert cli.main(["panel"]) == 0 and her.until("panel")["action"] == "toggle"
    assert cli.main(["panel", "close"]) == 0 and her.until("panel")["action"] == "close"
    assert cli.main(["panel", "sideways"]) == 2
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "nowhere"))
    assert cli.main(["panel"]) == 1  # ABEL is not running


@pytest.mark.parametrize("bad", [{"action": "explode"}, {}, {"action": "open", "extra": 1}, {"action": 5}])
def test_a_bad_panel_message_is_refused(served, bad) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
    assert notice(tmp_path, {"type": "panel", **bad})["type"] == "error" and quiet_for(her, 0.2, "panel")


def test_panel_messages_are_rate_limited(served, monkeypatch) -> None:
    server, _, tmp_path = served
    monkeypatch.setattr(ipc, "PANEL_EVENTS_PER_MINUTE", 3)
    answers = [notice(tmp_path, {"type": "panel", "action": "toggle"})["type"] for _ in range(5)]
    assert answers == ["panel_done"] * 3 + ["error"] * 2


def test_status_comes_at_once_and_then_again_while_watched(served) -> None:
    server, source, tmp_path = served
    her = Client(tmp_path / "abel.sock")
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
    her = Client(tmp_path / "abel.sock")
    her.send({"type": "watch", "on": True})
    her.send({"type": "watch", "on": True})
    her.until("status")
    time.sleep(0.5)
    assert source.calls <= 14  # one loop at 20 a second, not two


def test_status_stops_when_the_avatar_goes(served) -> None:
    server, source, tmp_path = served
    her = Client(tmp_path / "abel.sock")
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
            again = Client(tmp_path / "abel.sock")
            break
        except OSError:
            time.sleep(0.1)
    assert again is not None and quiet_for(again, 0.3)  # a new avatar gets none until it asks


def test_a_status_source_that_fails_sends_nulls_not_errors(served) -> None:
    server, source, tmp_path = served
    source.fail = True
    her = Client(tmp_path / "abel.sock")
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
    her = Client(tmp_path / "abel.sock")
    her.send({"type": "watch", "on": True})
    status = her.until("status")
    assert set(status) == {"type", *NOTHING}
    assert (status["cpu_percent"], status["gpu_percent"], status["ram_used_mb"], status["ram_total_mb"]) == (None, None, None, 12)
    assert status["brain"] is None and len(status["model"]) <= 80 and status["gpu_used_mb"] is None and status["gpu_total_mb"] is None and status["resting"] is False


def test_watch_is_refused_on_the_notice_socket_and_a_bad_watch_on_the_main_one(served) -> None:
    server, source, tmp_path = served
    assert notice(tmp_path, {"type": "watch", "on": True})["type"] == "error" and source.calls == 0
    her = Client(tmp_path / "abel.sock")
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
    her = Client(served[2] / "abel.sock")
    assert heard_by(her, served, {"text": "Yes.", "by": "key"}, lambda: mine) == {"type": "heard", "text": "Yes.", "answer": True}
    assert heard_by(her, served, {"text": "no", "by": "key"}, lambda: mine)["answer"] is False


def test_a_yes_from_any_other_program_is_only_words(served) -> None:
    her = Client(served[2] / "abel.sock")
    assert "answer" not in heard_by(her, served, {"text": "yes", "by": "key"}, lambda: 1_999_999)  # not the voice service
    assert "answer" not in heard_by(her, served, {"text": "yes", "by": "key"}, lambda: None)  # no voice service at all


def test_a_yes_after_his_name_or_inside_a_sentence_is_only_words(served) -> None:
    import os

    mine = os.getpid()
    her = Client(served[2] / "abel.sock")
    assert "answer" not in heard_by(her, served, {"text": "yes", "by": "wake"}, lambda: mine)  # anyone in the room can say her name
    assert "answer" not in heard_by(her, served, {"text": "yes"}, lambda: mine)
    assert "answer" not in heard_by(her, served, {"text": "yes open the config", "by": "key"}, lambda: mine)


# --- ABEL's overlay: show, hide, chat; her colour; her load; her words ----------------------------


@pytest.mark.parametrize(("args", "action"), [(["show"], "toggle"), (["hide"], "hide"), (["chat"], "chat")])
def test_show_hide_and_chat_reach_the_avatar(served, monkeypatch, args, action) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
    assert cli.main(args) == 0
    assert her.until("overlay") == {"type": "overlay", "action": action}


def test_overlay_messages_are_fixed_words_and_only_from_the_notice_socket(served) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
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
    from abel_core.brains import BrainError, Brains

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
    her = Client(tmp_path / "abel.sock")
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


# --- how loud the microphone is: levels for the listening pill and the settings page --------------------


def levels_line(tmp_path: Path, source: str) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(5)
    sock.connect(str(tmp_path / "abel-notify.sock"))
    sock.sendall(json.dumps({"type": "voice_levels", "source": source}).encode() + b"\n")
    return sock


def closed(sock: socket.socket) -> bool:
    """True when the core has hung up on this line."""
    sock.settimeout(3)
    try:
        return sock.recv(64) == b""
    except (TimeoutError, OSError):
        return False


def next_level(her: Client) -> dict:
    """The next level that is one (not the word that a line has closed)."""
    while (message := her.until("level")).get("over"):
        pass
    return message


def test_levels_from_the_voice_service_reach_the_avatar_and_nothing_else(served, monkeypatch) -> None:
    server, _, tmp_path = served
    monkeypatch.setattr(ipc, "LEVEL_GAP_S", 0.0)
    her = Client(tmp_path / "abel.sock")
    line = levels_line(tmp_path, "talk")
    for value in ("0.000", "0.412", "1.000"):
        line.sendall(value.encode() + b"\n")
    assert [her.until("level") for _ in range(3)] == [{"type": "level", "source": "talk", "value": v} for v in (0.0, 0.412, 1.0)]
    line.sendall(b'{"type": "notify", "text": "not a level"}\n')  # anything but a number ends the line
    assert closed(line)
    assert her.until("level") == {"type": "level", "source": "talk", "value": 0.0, "over": True}  # the avatar is told the microphone closed
    for junk in (b"nan\n", b"1.5\n", b"-0.2\n", b"0." + b"1" * 40 + b"\n"):
        line = levels_line(tmp_path, "talk")
        line.sendall(b"0.5\n" + junk + b"0.7\n")
        assert next_level(her)["value"] == 0.5 and closed(line)
        assert her.until("level")["over"] is True  # and nothing of what came after the junk
    log = (tmp_path / "audit.jsonl").read_text()
    assert "level" not in log and "0.412" not in log  # shown and forgotten


def test_levels_are_thinned_and_one_line_of_a_kind_is_listened_to(served, monkeypatch) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
    first = levels_line(tmp_path, "talk")
    first.sendall(b"0.1\n")
    assert her.until("level")["value"] == 0.1
    second = levels_line(tmp_path, "talk")
    assert closed(second)  # the first is still open
    first.sendall(b"0.2\n" * 50)  # far faster than a screen needs
    time.sleep(0.2)
    first.sendall(b"0.9\n")
    seen = []
    while (message := her.until("level"))["value"] != 0.9:
        seen.append(message)
    assert len(seen) <= 2
    monkeypatch.setattr(ipc, "LEVEL_WAIT_S", 0.1)
    silent = levels_line(tmp_path, "meter")
    assert closed(silent)  # nobody asked for the meter


def test_a_line_of_levels_is_not_taken_on_the_avatars_own_connection_nor_the_meter_on_the_notice_socket(served) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
    her.send({"type": "voice_levels", "source": "talk"})
    assert her.until("error")["code"] == "bad_message"
    assert notice(tmp_path, {"type": "meter", "on": True})["type"] == "error"


def test_the_meter_is_asked_of_the_voice_service_while_the_avatar_shows_it(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(ipc, "LEVEL_GAP_S", 0.0)
    (tmp_path / "home").mkdir()
    asked: list[dict] = []
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(tmp_path / "abel-voice.sock"))
    listener.listen(4)

    def voice_service() -> None:
        while True:
            conn, _ = listener.accept()
            with conn:
                asked.append(json.loads(conn.recv(65536).split(b"\n")[0]))
                conn.sendall(b'{"ok": true, "state": "metering"}\n')

    threading.Thread(target=voice_service, daemon=True).start()
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    agent = Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy)
    server = IpcServer(agent, tmp_path / "abel.sock", notify_path=tmp_path / "abel-notify.sock", voice_path=tmp_path / "abel-voice.sock")
    server.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        her = Client(tmp_path / "abel.sock")
        her.send({"type": "meter", "on": True})
        # The voice service opens its line of levels only once the core has asked it to: wait for that,
        # as it does. (Opened earlier, the line could reach the core before the avatar's request and be
        # dropped as unasked-for, which made this test fail now and then on a busy machine.)
        deadline = time.monotonic() + 3
        while not asked and time.monotonic() < deadline:
            time.sleep(0.01)
        line = levels_line(tmp_path, "meter")
        line.sendall(b"0.3\n")
        assert her.until("level") == {"type": "level", "source": "meter", "value": 0.3}
        assert asked == [{"type": "meter", "action": "start"}]
        her.send({"type": "meter", "on": False})
        deadline = time.monotonic() + 3
        while len(asked) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert asked[1] == {"type": "meter", "action": "stop"}
        line.sendall(b"0.4\n")
        assert closed(line) and quiet_for(her, 0.2, "level")  # nobody is looking: the line is dropped
        her.send({"type": "meter", "on": True})
        her.file.close()
        her.sock.close()  # the avatar goes away with the meter open
        deadline = time.monotonic() + 3
        while len(asked) < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert asked[2:] == [{"type": "meter", "action": "start"}, {"type": "meter", "action": "stop"}]
    finally:
        server.close()


def test_the_words_so_far_reach_the_pill_and_nothing_else(served, monkeypatch) -> None:
    server, _, tmp_path = served
    monkeypatch.setattr(ipc, "WORDS_GAP_S", 0.0)
    her = Client(tmp_path / "abel.sock")
    line = levels_line(tmp_path, "talk")
    line.sendall(b'0.5\n"Open my"\n0.6\n"Open my config\\nfile \\u001b[31m"\n')
    assert her.until("words") == {"type": "words", "text": "Open my"}
    assert her.until("words")["text"] == "Open my config file [31m"  # one line, nothing that steers a terminal
    line.sendall(json.dumps("x" * 500).encode() + b"\n")
    assert len(her.until("words")["text"]) == 200
    line.sendall(b'"yes"\n')  # words are never an answer, a request or a command
    assert her.until("words") == {"type": "words", "text": "yes"}
    assert quiet_for(her, 0.2, "heard") and server.agent.confirmer is not None
    line.sendall(b'{"type": "words"}\n')
    assert closed(line)
    log = (tmp_path / "audit.jsonl").read_text()
    assert "Open my" not in log and "words" not in log and "request" not in log
    meter = levels_line(tmp_path, "meter")
    her.send({"type": "meter", "on": True})
    meter.sendall(b'"spoken on the meter line"\n')
    assert closed(meter)  # the meter is loudness only


def test_words_are_thinned_too(served) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
    line = levels_line(tmp_path, "talk")
    line.sendall(b"".join(json.dumps(f"word {n}").encode() + b"\n" for n in range(40)))
    time.sleep(0.3)
    line.sendall(b'"the last"\n')
    seen = 0
    while her.until("words")["text"] != "the last":
        seen += 1
    assert seen <= 3


def test_levels_are_taken_only_from_the_voice_service_while_it_runs(served, monkeypatch) -> None:
    import os

    server, _, tmp_path = served
    monkeypatch.setattr(ipc, "LEVEL_GAP_S", 0.0)
    her = Client(tmp_path / "abel.sock")
    server.voice_pid = lambda: 4_000_000  # the voice service is another process than this one
    stranger = levels_line(tmp_path, "talk")
    assert json.loads(stranger.makefile().readline())["code"] == "refused"
    stranger.close()
    server.voice_pid = os.getpid  # this process is the voice service
    line = levels_line(tmp_path, "talk")
    line.sendall(b"0.500\n")
    assert her.until("level") == {"type": "level", "source": "talk", "value": 0.5}
    line.close()


def test_the_voice_going_quiet_mid_request_keeps_her_thinking(served) -> None:
    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
    deadline = time.monotonic() + 5
    while server._avatar is None and time.monotonic() < deadline:
        time.sleep(0.01)
    server._avatar.send({"type": "state", "value": "thinking"})  # a request is at work
    assert her.until("state")["value"] == "thinking"
    for before, event in (("listening", "quiet"), ("speaking", "spoken")):  # as the voice service sends them
        notice(tmp_path, {"type": "voice", "event": before})
        assert her.until("state")["value"] == before
        assert notice(tmp_path, {"type": "voice", "event": event})["shown"] is True
        assert her.until("state")["value"] == "thinking", "the live steps must not end"
    server._avatar.send({"type": "state", "value": "idle"})  # it is done
    her.until("state")
    notice(tmp_path, {"type": "voice", "event": "quiet"})
    assert her.until("state")["value"] == "idle"


def test_a_connection_with_a_high_descriptor_is_read() -> None:
    import os
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard < 1100:
        pytest.skip("descriptors above 1023 cannot be had here")
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, 1100), hard))
    a, b = socket.socketpair()
    try:
        high = os.dup2(a.fileno(), 1050)  # a busy core: select() cannot wait on this one
        far = socket.socket(fileno=high)
        link = ipc._Link(far)
        b.sendall(b'{"a": 1}\n')
        assert link.read_line(1.0) == b'{"a": 1}'
        with pytest.raises(TimeoutError):
            link.read_line(0.05)
        far.close()
    finally:
        a.close()
        b.close()
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


def test_reading_with_a_deadline_does_not_change_the_writers_timeout() -> None:
    a, b = socket.socketpair()
    try:
        link = ipc._Link(a)
        with pytest.raises(TimeoutError):
            link.read_line(0.05)
        assert a.gettimeout() == ipc.SEND_TIMEOUT_S, "a writer on another thread would get the reader's deadline"
        b.sendall(b'{"a": 1}\n')
        assert link.read_line(None) == b'{"a": 1}' and a.gettimeout() == ipc.SEND_TIMEOUT_S
    finally:
        a.close()
        b.close()


def test_the_hub_page_is_built_beside_the_download_not_in_it(served, monkeypatch) -> None:
    from abel_core import hub as hubs
    from abel_core import pages

    server, _, tmp_path = served
    her = Client(tmp_path / "abel.sock")
    monkeypatch.setattr(pages, "build", lambda *a, **k: time.sleep(0.5))  # a page that takes a while
    monkeypatch.setattr(pages, "as_message", lambda name, page: {"type": "page", "page": name})
    server._page_shown = "hub"
    server._hub_tells(server._avatar)
    began = time.monotonic()
    hubs.for_agent(server.agent).tell()  # from the download's thread
    assert time.monotonic() - began < 0.1, "the download must not wait for the page"
    assert her.until("page")["page"] == "hub"
    hubs.for_agent(server.agent).tell()
    hubs.for_agent(server.agent).tell()  # both while a page is made: one more comes, with the last change
    assert her.until("page")["page"] == "hub" and her.until("page")["page"] == "hub"
