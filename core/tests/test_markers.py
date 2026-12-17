import json
import socket
import threading

import pytest

from abel_core import session_hook
from abel_core.markers import valid


def test_only_a_marker_is_a_marker():
    values = ("t3", "pid:4242", "t0", "pid:0", "pid:1", "pid:" + "9" * 11, "../x", "t3\n", "", "T3", "pid:-4")
    assert [valid(v) for v in values] == [True, True, False, False, False, False, False, False, False, False, False]


@pytest.fixture
def notify(tmp_path, monkeypatch):
    """A notice socket that keeps what it is sent."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    got = []
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(tmp_path / session_hook.NOTIFY_SOCKET_NAME))
    server.listen()

    def serve():
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return
            with client:
                got.append(json.loads(client.makefile().readline()))
                client.sendall(b'{"type": "session_done"}\n')

    threading.Thread(target=serve, daemon=True).start()
    yield got
    server.close()


class Piped:
    def read(self, _):
        return "{}"

    def isatty(self):
        return False


def test_the_hook_says_which_agent_it_is(notify, monkeypatch):
    monkeypatch.setenv("ABEL_AGENT", "pid:4242")
    session_hook.session(["working"], stdin=Piped())
    monkeypatch.setenv("ABEL_AGENT", "../x")
    session_hook.session(["working"], stdin=Piped())
    monkeypatch.delenv("ABEL_AGENT")
    session_hook.session(["working"], stdin=Piped())
    assert [one.get("agent") for one in notify] == ["pid:4242", None, None]
