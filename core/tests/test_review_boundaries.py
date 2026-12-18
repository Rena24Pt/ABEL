"""Regression cases for message limits, guest input and private state."""
import os
import socket
import struct
from types import SimpleNamespace

import pytest

from abel_core import __main__, bridge, guest, llm
from abel_core.audit import AuditLog
from abel_core.framing import reply_line
from abel_core.permissions import PathDenied, Policy
from abel_core.terminal_stream import Line, MAX_LINE


@pytest.mark.parametrize("key", ["XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"])
def test_custom_roots_and_their_targets_are_private(key, tmp_path, monkeypatch):
    folder = tmp_path / "custom home"
    private = folder / "abel"
    private.mkdir(parents=True)
    (private / "marker").touch()
    alias = tmp_path / "alias"
    alias.symlink_to(folder)
    monkeypatch.setenv(key, str(alias))
    policy = Policy.load(home=tmp_path)
    for root in (folder, alias):
        with pytest.raises(PathDenied):
            policy.check_read(root / "abel/marker")


def test_audit_has_no_raw_content(tmp_path):
    log = AuditLog(tmp_path / "private/log")
    text = "synthetic-private-marker"
    log.request("r", text)
    log.error("r", "denied", text)
    log.log("confirm_request", summary=text, details=[text])
    log.log("tool_call", arguments=text, summary={"info": text, "bytes": 5})
    assert text not in log.path.read_text()
    assert log.newest(1)[0]["summary"] == {"bytes": 5}


def test_root_stops_before_agent(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert __main__.main([], agent_factory=lambda: pytest.fail("agent constructed")) == 2


def test_test_runner_is_not_the_avatar():
    assert not __main__._avatar_process(os.getpid())


def test_split_line_and_missing_newline():
    a, b = socket.socketpair()
    with a, b:
        a.sendall(b'"' + b'a' * 4094 + 'é"\n'.encode())
        assert reply_line(b).endswith("é")
        a.sendall(b"{}")
        a.shutdown(socket.SHUT_WR)
        with pytest.raises(ValueError):
            reply_line(b)


def test_too_long_even_when_delimiter_arrives_in_last_read():
    a, b = socket.socketpair()
    with a, b:
        a.sendall(b"b\n")
        assert Line(b, b"a" * MAX_LINE).read() is None


def test_viewer_does_not_receive_a_clipboard_or_invalid_rectangle():
    server, writer = socket.socketpair()
    client, reader = socket.socketpair()
    with server, writer, client, reader:
        writer.sendall(struct.pack(">B3xI", 3, 5) + b"hello")
        bridge._update(server, client)
        reader.setblocking(False)
        with pytest.raises(BlockingIOError):
            reader.recv(1)
        writer.sendall(struct.pack(">BxHHHHHi", 0, 1, 1280, 0, 1, 1, 0))
        with pytest.raises(ValueError):
            bridge._update(server, client)


@pytest.mark.parametrize("control", [False, True])
def test_watch_blocks_input_and_control_releases_held_key(control, monkeypatch):
    monkeypatch.setattr(bridge, "_hello", lambda _: None)
    server, writer = socket.socketpair()
    client, reader = socket.socketpair()
    with server, writer, client, reader:
        key = struct.pack(">BB2xI", 4, 1, 65)
        reader.sendall(key + bytes(8))
        bridge._serve(server, client, control)
        server.shutdown(socket.SHUT_WR)
        data = writer.recv(128)[10:]
        assert data == (key + struct.pack(">BB2xI", 4, 0, 65) + bytes([5, 0, 0, 0, 0, 0]) if control else b"")


def test_missing_private_display_blocks_agent(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("ABEL_AGENT", "t1")
    previous = os.umask(0o077)
    try:
        with pytest.raises(ValueError):
            guest.run("standin", "/absent", "", "/usr/bin/true")
    finally:
        os.umask(previous)


def test_stream_budget_closes_provider():
    class Stream:
        closed = False

        def __iter__(self):
            delta = SimpleNamespace(content="é" * (1024 * 1024 + 1))
            yield SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=None)])

        def close(self):
            self.closed = True

    stream = Stream()
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: stream)))
    with pytest.raises(llm.LLMUnavailableError):
        llm.LocalLLM._streamed(None, "test", [], {}, lambda _: None, client=client)
    assert stream.closed
