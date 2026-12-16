import base64
import json
import os
import re
import socket
import subprocess
import threading
import time

import pytest
from conftest import wait_for

from abel_core import terminal_stream
from abel_core.screen import MODES
from abel_core.terminal_stream import Line, TerminalStream


class Window:
    """The other side: what it was sent, joined."""

    def __init__(self, sock):
        self.sock, self.file = sock, sock.makefile("rb")
        self.got: list[dict] = []
        self.over = False
        self.reading = threading.Event()
        self.reading.set()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while True:
                self.reading.wait()
                line = self.file.readline()
                if not line:
                    break
                self.got.append(json.loads(line))
        except (OSError, ValueError):
            pass
        self.over = True

    def send(self, message):
        self.sock.sendall((message if isinstance(message, bytes) else json.dumps(message).encode()) + b"\n")

    def type(self, text):
        self.send({"in": base64.b64encode(text.encode()).decode()})

    @property
    def text(self):
        return b"".join(base64.b64decode(message["out"]) for message in list(self.got) if "out" in message)

    @property
    def end(self):
        return next((message for message in list(self.got) if "end" in message), None)


@pytest.fixture
def opened(tmux, tmp_path):
    """Opens a stream on a plain ``sh`` in t1."""
    made = []

    def _open(program=("sh", "-i"), size=(80, 24), before=None):
        tmux.ensure()
        tmux.start("t1", str(tmp_path), list(program))
        if before:
            before()
        ours, theirs = socket.socketpair()
        typed: list[bytes] = []
        stream = TerminalStream(tmux, "t1", Line(ours), size, typed.append)
        thread = threading.Thread(target=stream.run, daemon=True)
        thread.start()
        window = Window(theirs)
        window.stream, window.thread, window.typed = stream, thread, typed
        made.append(window)
        wait_for(lambda: window.got)
        return window

    yield _open
    for window in made:
        window.reading.set()
        window.stream.close()
        window.thread.join(5)
        assert not window.thread.is_alive()


def test_what_is_typed_comes_back(opened):
    window = opened()
    window.type("echo h''i\r")
    wait_for(lambda: b"\rhi\r" in window.text)
    assert b"".join(window.typed) == b"echo h''i\r"


def test_the_first_thing_sent_is_the_screen_as_it_is(opened, tmux, tmp_path):
    window = opened(("sh", "-c", "echo BEFORE; touch done; exec cat"), before=lambda: wait_for((tmp_path / "done").exists))
    assert "out" in window.got[0] and base64.b64decode(window.got[0]["out"]).startswith(b"\x1bc")
    wait_for(lambda: b"BEFORE" in window.text)
    assert window.text.count(b"BEFORE") <= 2 and {"gap": True} not in window.got  # (a second time: the program's line as tmux drew it at the new size)


def memory() -> int:
    with open("/proc/self/status") as status:
        return next(int(line.split()[1]) for line in status if line.startswith("VmRSS"))  # kB


def test_a_flood_with_a_slow_window_ends_on_the_true_screen(opened):
    window = opened()
    window.reading.clear()
    before = memory()
    window.type("seq 999999999\r")
    time.sleep(5)
    assert memory() - before < 20_000  # nothing is collected for a window that does not read
    window.type("\x03")  # it is heard although the window is far behind
    window.type("echo LA''ST\r")
    window.reading.set()
    wait_for(lambda: b"LAST" in window.text, 30)
    # Either tmux held the program until the window was ready (then nothing is missing), or it went on
    # and the window was told of the gap. Which of the two is a matter of timing.
    last = max((n for n, message in enumerate(window.got) if "gap" in message), default=None)
    if last is None:
        numbers = [int(n) for n in re.findall(rb"(?<=\n)(\d+)(?=\r\n)", window.text)]
        assert len(numbers) > 1000 and numbers == list(range(numbers[0], numbers[0] + len(numbers)))
        return
    after = b"".join(base64.b64decode(message["out"]) for message in window.got[last:] if "out" in message)
    assert after.startswith(b"\x1bc") and b"LAST" in after
    assert sum(len(message.get("out", "")) for message in window.got) < 40_000_000


def test_a_pause_is_a_gap_and_then_the_whole_screen():
    ours, theirs = socket.socketpair()
    stream = TerminalStream(None, "t1", Line(ours), (80, 24), lambda n: None)
    told = []
    stream._tell = told.append
    zeros = "\t".join("0" for _ in MODES)
    stream._sync = 1
    lines = [b"%output %0 dropped", b"%begin 1 1 1", f"sync 1\t{zeros}".encode(), b"%end 1 1 1"]
    for n, part in enumerate((b"", b"", b"ONE"), 2):
        lines += [b"%%begin 1 %d 1" % n, part, b"%%end 1 %d 1" % n]
    lines += [b"%output %0 +", b"%pause %0", b"%output %0 dropped", b"%begin 1 8 1", f"sync 2\t{zeros}".encode(), b"%end 1 8 1"]
    for n, part in enumerate((b"", b"", b"TWO"), 9):
        lines += [b"%%begin 1 %d 1" % n, part, b"%%end 1 %d 1" % n]
    stream._client = type("Client", (), {"stdout": [line + b"\n" for line in lines], "poll": lambda self: 0})()
    window = Window(theirs)
    stream._read_tmux()
    wait_for(lambda: window.end)
    kinds = [next(iter(message)) for message in window.got]
    assert kinds == ["out", "out", "gap", "out", "end"] and b"dropped" not in window.text
    assert b"ONE" in base64.b64decode(window.got[0]["out"]) and b"TWO" in base64.b64decode(window.got[3]["out"])
    assert told[0].startswith("refresh-client -A '%0:continue' ; display-message")


def test_a_window_that_hangs_does_not_hold_the_program(opened, tmux, monkeypatch):
    monkeypatch.setattr(terminal_stream, "SEND_S", 1)
    window = opened()
    window.reading.clear()
    window.type("seq 999999999\r")
    window.thread.join(8)
    assert not window.thread.is_alive()

    def newest():
        shown = subprocess.run(tmux.argv("capture-pane", "-p", "-t", "=abel-t1:"), capture_output=True, text=True).stdout.split()
        return max((int(word) for word in shown if word.isdigit()), default=0)

    before = newest()
    wait_for(lambda: newest() > before + 1000)


def test_the_end_is_told_with_its_code(opened):
    window = opened()
    window.type("echo BY''E; exit 3\r")
    assert wait_for(lambda: window.end) == {"end": 3}
    assert b"BYE" in window.text and window.got[-1] == {"end": 3}
    wait_for(lambda: window.over)


def test_one_that_has_ended_already_shows_its_last_screen(opened, tmux):
    window = opened(("sh", "-c", "echo LAST WORDS; exit 4"), before=lambda: wait_for(lambda: tmux.panes()[0].dead))
    assert wait_for(lambda: window.end) == {"end": 4}
    assert b"LAST WORDS" in window.text


def test_a_killed_session_ends_with_null(opened, tmux):
    window = opened()
    tmux.kill("t1")
    assert wait_for(lambda: window.end) == {"end": None}


def clients(tmux):
    return subprocess.run(tmux.argv("list-clients"), capture_output=True, text=True).stdout.split()


def test_the_window_going_away_ends_the_client_and_not_the_shell(opened, tmux):
    window = opened()
    assert clients(tmux)
    window.sock.shutdown(socket.SHUT_RDWR)
    window.thread.join(5)
    assert not window.thread.is_alive()
    wait_for(lambda: not clients(tmux))
    assert [pane.dead for pane in tmux.panes()] == [False]


def test_a_window_that_stopped_reading_can_still_be_closed(opened, tmux):
    window = opened()
    window.reading.clear()
    window.type("seq 3000000\r")
    time.sleep(1)
    window.stream.close()
    window.thread.join(5)
    assert not window.thread.is_alive()


@pytest.mark.parametrize("bad", [
    b"x", b"[]", b'{"in": 5}', b'{"in": "%%"}', b'{"size": [1, 1]}', b'{"size": [true, 30]}', b'{"size": [80]}', b'{"size": [80, 24.5]}',
    b'{"run": "x"}', b'{"in": "eA==", "size": [80, 24]}', b"{}", b'{"in": "' + base64.b64encode(b"x" * 50_000) + b'"}', b"\xff",
])  # fmt: skip
def test_anything_else_ends_the_stream_and_types_nothing(opened, tmux, bad):
    window = opened()
    window.send(bad)
    window.thread.join(5)
    assert not window.thread.is_alive() and window.typed == []
    assert [pane.dead for pane in tmux.panes()] == [False]


def test_a_line_without_an_end_is_not_collected(opened):
    window = opened()
    try:
        window.sock.sendall(b"x" * 200_000)
    except OSError:
        pass
    window.thread.join(5)
    assert not window.thread.is_alive()


def test_a_new_size_reaches_the_program(opened):
    window = opened()
    window.send({"size": [90, 20]})
    time.sleep(0.5)  # tmux hands a new size on after a quarter of a second
    window.type("stty size\r")
    wait_for(lambda: b"20 90" in window.text)


def test_every_key_arrives_as_it_was(opened, tmp_path):
    window = opened(("sh", "-c", "stty raw -echo; touch ready; head -c 256 > keys; sleep 60"), before=lambda: wait_for((tmp_path / "ready").exists))
    window.send({"in": base64.b64encode(bytes(range(256))).decode()})
    wait_for(lambda: (tmp_path / "keys").exists() and os.path.getsize(tmp_path / "keys") == 256)
    assert (tmp_path / "keys").read_bytes() == bytes(range(256))
