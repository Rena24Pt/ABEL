"""A short-lived, Unix-only wayvnc viewer for one headless sway output.

Only the trusted core speaks RFB. GTK gets bounded raw rectangles, with no clipboard,
resize, URL or file-transfer channel. A change of control always opens a fresh session.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import secrets
import select
import socket
import struct
import subprocess
import threading
import time

WIDTH, HEIGHT = 1280, 720
LEASE = 300
_CONTROL = threading.Lock()
LOG = logging.getLogger(__name__)


def binary(name: str) -> Path:
    system = Path("/usr/bin") / name
    return system if system.is_file() else Path.home() / ".local/opt/abel-workspace-0.10.2/usr/bin" / name


def isolated_server(folder: Path, *, compositor: bool = False) -> list[str]:
    """Minimal OS tree. Sway needs peer PIDs for attribution, but no host procfs."""
    namespaces = ["--unshare-user", "--unshare-net", "--unshare-ipc", "--unshare-uts"] if compositor else ["--unshare-all"]
    return ["/usr/bin/bwrap", *namespaces, "--die-with-parent", "--cap-drop", "ALL",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib", "/lib64", "--ro-bind", "/etc/fonts", "/etc/fonts",
            "--dev", "/dev", "--tmpfs", "/tmp", "--bind", str(folder), str(folder), "--chdir", str(folder)]


def _read(sock, size):
    data = bytearray()
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part:
            raise EOFError
        data.extend(part)
    return data


def _hello(server):
    version = b"RFB 003.008\n"
    if _read(server, 12) != version:
        raise ValueError("Unsupported RFB version")
    server.sendall(version)
    if 1 not in _read(server, _read(server, 1)[0]):
        raise ValueError("Private listener rejected")
    server.sendall(b"\x01")
    if any(_read(server, 4)):
        raise ValueError("RFB handshake failed")
    server.sendall(b"\x01")
    w, h, length = struct.unpack(">HH16xI", _read(server, 24))
    if (w, h) != (WIDTH, HEIGHT) or length > 4096:
        raise ValueError("Unexpected screen geometry")
    _read(server, length)
    # 32-bit little endian BGRX, raw rectangles only.
    server.sendall(struct.pack(">4xBBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
    server.sendall(struct.pack(">BxHi", 2, 1, 0))


def _request(server, incremental):
    server.sendall(struct.pack(">BBHHHH", 3, incremental, 0, 0, WIDTH, HEIGHT))


def _update(server, client):
    kind = _read(server, 1)[0]
    if kind == 2:  # bell
        return
    if kind == 3:  # guest clipboard, never forwarded
        size = struct.unpack(">3xI", _read(server, 7))[0]
        if size > 1_048_576:
            raise ValueError("Oversized clipboard")
        _read(server, size)
        return
    if kind != 0:
        raise ValueError("Unexpected server message")
    count = struct.unpack(">xH", _read(server, 3))[0]
    if count > 4096:
        raise ValueError("Too many rectangles")
    for _ in range(count):
        x, y, w, h, encoding = struct.unpack(">HHHHi", _read(server, 12))
        if encoding or not w or not h or x + w > WIDTH or y + h > HEIGHT:
            raise ValueError("Invalid rectangle")
        pixels = _read(server, w * h * 4)
        client.sendall(struct.pack(">HHHH", x, y, w, h))
        client.sendall(pixels)
    _request(server, True)


def _event(sock):
    # sway speaks i3 IPC in native byte order.
    magic, size, kind = struct.unpack("=6sII", _read(sock, 14))
    if magic != b"i3-ipc" or size > 1024 * 1024:
        raise ValueError("Invalid compositor event")
    return kind, json.loads(_read(sock, size))


def _subscribe(sock, path):
    sock.settimeout(1)
    sock.connect(path)
    body = b'["window"]'
    sock.sendall(struct.pack("=6sII", b"i3-ipc", len(body), 2) + body)
    kind, reply = _event(sock)
    if kind != 2 or not isinstance(reply, dict) or reply.get("success") is not True:
        raise ValueError("Cannot watch guest focus")


def _serve(server, client, control, events=None):
    _hello(server)
    client.sendall(b"USE!" if control else b"VIEW")
    _request(server, False)
    end = time.monotonic() + LEASE
    poll = select.poll()
    for sock in (client, server):
        poll.register(sock, select.POLLIN)
    if events is not None:
        poll.register(events, select.POLLIN)
    keys = set()
    try:
        while not control or time.monotonic() < end:
            ready = dict(poll.poll(500 if control else None))
            if events is not None and events.fileno() in ready:
                _, change = _event(events)
                if not isinstance(change, dict) or change.get("change") in ("focus", "close", "new"):
                    return
                continue
            for fd in ready:
                if fd == server.fileno():
                    _update(server, client)
                    continue
                msg = _read(client, 8)
                if not control or time.monotonic() >= end:
                    return
                if msg[0] == 4 and msg[1] in (0, 1):
                    key = int.from_bytes(msg[4:], "big")
                    (keys.add if msg[1] else keys.discard)(key)
                    if len(keys) > 128:
                        return
                    server.sendall(struct.pack(">BB2xI", 4, msg[1], key))
                elif msg[0] == 5:
                    x, y = struct.unpack(">HH", msg[2:6])
                    if x >= WIDTH or y >= HEIGHT:
                        return
                    server.sendall(msg[:6])
                else:
                    return
    finally:
        if control:
            server.settimeout(0.2)
            server.sendall(b"".join(struct.pack(">BB2xI", 4, 0, key) for key in keys) + bytes([5, 0, 0, 0, 0, 0]))


def watch(desk, client, capture, control):
    screen = desk.screen
    if screen is None or not (display := screen.display()):
        return
    if not any(w.capture == capture and (not control or w.focused) for w in desk.workspace.look()) or screen.display() != display:
        return
    if control and not _CONTROL.acquire(timeout=1):
        return
    try:
        if control:
            with socket.socket(socket.AF_UNIX) as events:
                path = screen.socket()
                if not path:
                    return
                _subscribe(events, path)
                if not any(w.focused and w.capture == capture for w in desk.workspace.look()) or screen.socket() != path:
                    return
                _watch(desk, client, display, True, events)
        else:
            _watch(desk, client, display, False)
    except EOFError:
        pass
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        LOG.warning("Workspace stream stopped (%s)", type(error).__name__)
    finally:
        if control:
            _CONTROL.release()


def _watch(desk, client, display, control, events=None):
    runtime = desk.tmux.socket.parent
    program = binary("wayvnc")
    desk.audit.log("workspace_view", control=control)
    folder = runtime / ("view-" + secrets.token_hex(6))
    folder.mkdir(mode=0o700)
    path, ctl = folder / "rfb", folder / "ctl"
    env = {"XDG_RUNTIME_DIR": str(folder), "WAYLAND_DISPLAY": "/run/guest-0", "HOME": "/tmp",
           "PATH": "/usr/bin", "LD_LIBRARY_PATH": "/opt/wayvnc/lib"}
    proc = None
    try:
        box = isolated_server(folder)
        if not program.is_relative_to("/usr"):
            box += ["--ro-bind", str(program.parent.parent), "/opt/wayvnc"]
            program = Path("/opt/wayvnc/bin/wayvnc")
        args = [*box, "--ro-bind", display, "/run/guest-0", "--", str(program), "-C", "/dev/null", "-S", str(ctl),
                "-u", "-R", "-r", "-e", "-f", "20"]
        if not control:
            args.append("-d")
        proc = subprocess.Popen([*args, str(path)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        with socket.socket(socket.AF_UNIX) as server:
            server.settimeout(3)
            client.settimeout(3)
            end = time.monotonic() + 4
            while proc.poll() is None and time.monotonic() < end:
                try:
                    server.connect(str(path))
                except (FileNotFoundError, ConnectionRefusedError):
                    time.sleep(0.03)
                    continue
                _serve(server, client, control, events)
                return
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        for file in (path, ctl):
            file.unlink(missing_ok=True)
        folder.rmdir()
