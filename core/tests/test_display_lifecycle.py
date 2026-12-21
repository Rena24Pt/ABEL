"""Private display ownership across short-lived IPC connections and core exit."""

import io
import json
import os
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from abel_core.agents_screen import Screen
from abel_core.ipc import IpcServer


@pytest.fixture
def runtime(tmp_path_factory):
    if not shutil.which("sway") or not shutil.which("bwrap"):
        pytest.skip("Headless integration requires Sway and Bubblewrap")
    # Keep both the Wayland and Sway IPC paths below the Unix socket limit.
    return tmp_path_factory.mktemp("sw")


def test_sway_survives_notice_threads_and_recovery(runtime, capfd, monkeypatch):
    screen = Screen(runtime)
    notify = runtime / "notify"
    server = IpcServer(SimpleNamespace(rest=SimpleNamespace()), runtime / "main",
                       notify_path=notify, desk=SimpleNamespace(screen=screen))
    handlers = []
    handle = server._handle_notice

    def track(conn):
        handlers.append(threading.current_thread())
        handle(conn)

    def request():
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(8)
            client.connect(str(notify))
            client.sendall(b'{"type":"agents_screen"}\n')
            reply = json.loads(client.makefile("rb").readline())
        handlers[-1].join(2)
        assert not handlers[-1].is_alive()
        assert reply["type"] == "agents_screen" and reply["env"]["DISPLAY"] == ""
        path = Path(reply["env"]["WAYLAND_DISPLAY"])
        assert path.parent == runtime and path.is_socket()
        return path

    def survives(process):
        with pytest.raises(subprocess.TimeoutExpired):
            process.wait(timeout=0.25)

    monkeypatch.setattr(server, "_handle_notice", track)
    server.start()
    try:
        path = request()
        first = screen._process
        survives(first)
        assert "swaybg_command -" in (runtime / "config").read_text().splitlines()
        identity = path.stat()
        assert request() == path and os.path.samestat(identity, path.stat())
        assert first is screen._process
        first.kill()
        first.wait(timeout=3)
        tick = threading.Thread(target=screen.settle, args=(True,))
        tick.start()
        tick.join(8)
        assert not tick.is_alive()
        second = screen._process
        assert second is not first
        survives(second)
        assert request() == Path(screen.display())
        assert "swaybg" not in capfd.readouterr().err
    finally:
        server.close()
        screen.stop()
    assert second.returncode is not None


def test_unexpected_core_death_ends_real_sway(runtime):
    # A disposable owner exits without calling Screen.stop. Pin the exact Sway
    # process with a pidfd before killing the owner, even if PIDs are reused.
    script = """
import sys
from pathlib import Path
from abel_core.agents_screen import Screen
screen = Screen(Path(sys.argv[1]))
print(screen.need()["SWAYSOCK"], flush=True)
sys.stdin.read()
"""
    owner = subprocess.Popen([sys.executable, "-IB", "-c", script, str(runtime)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    fd = None
    try:
        assert select.select([owner.stdout], [], [], 10)[0]
        path = Path(owner.stdout.readline().strip())
        assert path.parent == runtime and path.is_socket()
        with socket.socket(socket.AF_UNIX) as control:
            control.settimeout(3)
            control.connect(str(path))
            pid, uid, _ = struct.unpack("3i", control.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            assert uid == os.getuid() and pid == int(path.name.split(".")[2])
            fd = os.pidfd_open(pid)
        assert not select.select([fd], [], [], 0)[0]
        owner.kill()
        owner.wait(timeout=3)
        assert select.select([fd], [], [], 3)[0], "Sway outlived its owner"
    finally:
        owner.kill()
        owner.wait(timeout=3)
        owner.stdin.close()
        owner.stdout.close()
        if fd is not None:
            if not select.select([fd], [], [], 0)[0]:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            os.close(fd)


def test_core_shutdown_reaps_sway_before_ending_the_conversation(runtime, monkeypatch):
    from abel_core import __main__ as core
    from abel_core.audit import AuditLog

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("HOME", str(runtime))
    monkeypatch.setattr(core.rest, "watch", lambda *args: None)
    screens = []
    processes = []

    def serve_once(server):
        screens.append(server.desk.screen)
        server.desk.screen.need()
        processes.append(server.desk.screen._process)

    def end():
        assert processes[0].returncode is not None
        assert not screens[0].alive()

    monkeypatch.setattr(IpcServer, "serve_forever", serve_once)
    agent = SimpleNamespace(policy=None, rest=SimpleNamespace(), audit=AuditLog(runtime / "audit.jsonl"),
                            end_conversation=end)
    try:
        assert core.serve(agent, io.StringIO()) == 0
        assert len(processes) == 1
    finally:
        for screen in screens:
            screen.stop()
