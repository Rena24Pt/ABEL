"""One terminal over one connection: what its program prints goes down, what the owner types goes up.

Between the two stands a tmux client in control mode. A window that cannot keep up is the brake: the
sending blocks, the client is not read, tmux pauses the terminal's output by itself, and when the
window is ready again it gets the screen as it is then (a *resync*). Nothing is collected here. A
window that takes nothing at all is given up after SEND_S: tmux may hold the program itself meanwhile.

Down: ``{"out": BASE64}``, ``{"gap": true}`` (output was skipped; a whole screen follows), ``{"end": CODE}``.
Up: ``{"in": BASE64}``, ``{"size": [COLUMNS, ROWS]}``. Anything else ends the stream. The screen and the keys
are passed on and forgotten: the desk counts the bytes, and notes that something was typed.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import select
import time
import socket
import struct
import subprocess
import threading
from collections.abc import Callable
from typing import Any

from abel_core.screen import MODES, Control, Event, restore
from abel_core.tmux import Tmux, plain_env, target

PIECE = 32 * 1024  # bytes of output in one message, before base64
MAX_LINE = 72 * 1024  # of what comes up
MAX_TYPED = 48 * 1024  # bytes in one message
KEYS = 512  # bytes typed with one command of tmux's
PAUSE_AFTER_S = 2
SEND_S = 10  # a window that takes nothing for this long has hung
COLUMNS, ROWS = range(20, 501), range(5, 201)


class Line:
    """One JSON object a line over a blocking socket. ``send`` waits while the other side does not
    read, up to SEND_S: then it raises, as it does when ``hang_up`` is called, from any thread."""

    def __init__(self, sock: socket.socket, buffer: bytes = b"") -> None:
        self._sock, self._buffer = sock, buffer
        self._sock.settimeout(None)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", SEND_S, 0))  # not settimeout: that would hurry the reading too

    def read(self) -> bytes | None:
        while b"\n" not in self._buffer:
            if len(self._buffer) > MAX_LINE:
                return None
            try:
                piece = self._sock.recv(65536)
            except OSError:
                return None
            if not piece:
                return None
            self._buffer += piece
        line, _, self._buffer = self._buffer.partition(b"\n")
        return line if len(line) <= MAX_LINE else None

    def send(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=False).encode()
        if len(line) > 8 * 1024 * 1024:
            self.hang_up()
            raise OSError("Oversized desk reply")
        self._sock.sendall(line + b"\n")

    def hang_up(self) -> None:
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def size_of(value: Any) -> tuple[int, int] | None:
    if isinstance(value, list) and len(value) == 2 and all(type(n) is int for n in value) and value[0] in COLUMNS and value[1] in ROWS:
        return value[0], value[1]
    return None


def asked(line: bytes) -> bytes | tuple[int, int] | None:
    """What the window sent: keys, a size, or nothing that is allowed."""
    try:
        message = json.loads(line)
        if not isinstance(message, dict) or len(message) != 1:
            return None
        if isinstance(message.get("in"), str):
            keys = base64.b64decode(message["in"], validate=True)
            return keys if len(keys) <= MAX_TYPED else None
    except (ValueError, binascii.Error, RecursionError):
        return None
    return size_of(message.get("size"))


class TerminalStream:
    def __init__(self, tmux: Tmux, name: str, line: Line, size: tuple[int, int], typed: Callable[[bytes], None]) -> None:
        self._tmux, self._target, self._line, self._size, self._typed = tmux, target(name), line, size, typed
        self._name = name
        self._writing = threading.Lock()
        self._client: subprocess.Popen[bytes] | None = None
        self._closed = False
        self._sync = 0  # the number of the newest resync

    def run(self) -> None:
        """Until the terminal, the window or the tmux client ends."""
        self._client = subprocess.Popen(self._tmux.argv("-C", "attach-session", "-f", f"pause-after={PAUSE_AFTER_S}", "-t", f"=abel-{self._name}"),
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=plain_env())  # fmt: skip
        os.set_blocking(self._client.stdin.fileno(), False)
        reader = threading.Thread(target=self._down, daemon=True)
        try:
            self._tell(f"refresh-client -C {self._size[0]}x{self._size[1]}")
            self._tell("refresh-client -B 'end:%*:#{pane_dead} #{pane_dead_status}'")
            self._resync()
            reader.start()
            if self._closed:  # closed before there was a client to end
                self.close()
            while (line := self._line.read()) is not None:
                what = asked(line)
                if what is None:
                    break
                if isinstance(what, bytes):
                    self._typed(what)
                    for at in range(0, len(what), KEYS):
                        self._tell(f"send-keys -t '{self._target}' -H {what[at:at + KEYS].hex(' ')}")
                else:
                    self._tell(f"refresh-client -C {what[0]}x{what[1]}")
                    self._resync()  # tmux and the window's widget wrap the old lines each in their own way
        finally:
            self.close()
            if reader.ident is not None:
                reader.join(5)
            try:
                self._client.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._client.kill()
                self._client.wait(timeout=2)
            for pipe in (self._client.stdin, self._client.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass

    def close(self) -> None:
        """End the stream, from any thread. The terminal goes on."""
        self._closed = True
        self._line.hang_up()
        if self._client is not None and self._client.poll() is None:
            self._client.terminate()

    def _tell(self, command: str) -> None:
        with self._writing:
            try:
                fd = self._client.stdin.fileno()
                poll = select.poll()
                poll.register(fd, select.POLLOUT)
                end = time.monotonic() + SEND_S
                data = command.encode("ascii") + b"\n"
                while data:
                    left = end - time.monotonic()
                    if left <= 0 or not poll.poll(int(left * 1000)):
                        raise TimeoutError
                    data = data[os.write(fd, data):]
            except (OSError, ValueError):
                self.close()

    def _resync(self, paused: str = "") -> None:
        """Ask for the whole screen. One line of commands, so that its replies come together."""
        with self._writing:
            self._sync += 1
            number = self._sync
        at = f"-t '{self._target}'"
        modes = "\t".join(f"#{{{mode}}}" for mode in MODES)
        self._tell(" ; ".join([
            *([f"refresh-client -A '{paused}:continue'"] if paused else []),
            f"display-message -p {at} 'sync {number}\t{modes}'",
            f"capture-pane -p -e -N -S - -E -1 {at}", f"capture-pane -p -e -N -a -q {at}", f"capture-pane -p -e -N {at}",
        ]))  # fmt: skip

    # --- from tmux to the window, in a thread of its own ---------------------------------------

    def _down(self) -> None:
        try:
            self._read_tmux()
        except OSError:
            pass  # the window has gone
        finally:
            self._line.hang_up()  # ends the waiting for keys

    def _read_tmux(self) -> None:
        control = Control()
        current = False  # the window has the screen; until then output is dropped: the resync contains it
        modes: dict[str, str] | None = None
        parts: list[bytes] = []
        end: tuple[int | None] | None = None
        for raw in self._client.stdout:
            event = control.feed(raw.rstrip(b"\n"))
            if event is None:
                continue
            if event.kind == "exit":
                break
            if event.kind == "output" and current:
                self._out(event.data)
            elif event.kind == "pause":
                current, modes = False, None
                self._line.send({"gap": True})
                self._resync(event.pane)
            elif event.kind == "changed":
                dead, _, code = event.data.partition(b" ")
                if dead == b"1":
                    end = (int(code) if code.isdigit() else None,)
            elif event.kind in ("reply", "error"):
                if modes is None:
                    modes, parts = self._modes(event), []
                else:
                    parts.append(event.data if event.kind == "reply" else b"")
                    if len(parts) == 3:
                        self._out(restore(modes, *parts))
                        current, modes = True, None
            if end is not None and current:
                self._line.send({"end": end[0]})
                return
        if not self._closed:
            self._line.send({"end": None})

    def _modes(self, event: Event) -> dict[str, str] | None:
        """The modes, if this is the first reply of the newest resync."""
        first, *values = event.data.decode("ascii", "replace").split("\t")
        if event.kind != "reply" or first != f"sync {self._sync}" or len(values) != len(MODES):
            return None
        return dict(zip(MODES, values, strict=True))

    def _out(self, data: bytes) -> None:
        for at in range(0, len(data), PIECE):
            self._line.send({"out": base64.b64encode(data[at:at + PIECE]).decode("ascii")})
