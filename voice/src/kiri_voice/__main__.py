"""``python -m kiri_voice``: the voice service.

It waits on ``$XDG_RUNTIME_DIR/kiri-voice.sock`` for one-line requests (from the ``kiri`` command
and from Mr. Kiri's core) and tells the core what it hears through the core's notice socket:

    {"type": "listen", "action": "toggle"|"start"|"stop"}   push-to-talk
    {"type": "speak", "text": "...", "spoken": true|false, "force": true|false}
    {"type": "voices"}                                        the installed voices, and his
    {"type": "hush"}                                          stop talking and listening
    {"type": "status"}

Every request gets one line back: ``{"ok": true, "state": "idle"|"listening"|"speaking"}``.
The socket is the user's own (mode 600, peer checked); nothing here runs a command from a
request or reads a file named in one.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import stat
import struct
import sys
import threading
from pathlib import Path

from kiri_voice.engines import Config, ConfigError, Ears, Microphone, Mouth, Speaker, sound_file, voice_name
from kiri_voice.service import Voice

SOCKET_NAME = "kiri-voice.sock"
CORE_SOCKET_NAME = "kiri-notify.sock"
MAX_LINE = 16 * 1024
MAX_SPEAK_CHARS = 8000


def runtime_dir() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isabs(runtime):
        raise SystemExit("XDG_RUNTIME_DIR is not set, so there is no private place for the socket.")
    return Path(runtime)


def report_to_core(event: str, text: str | None) -> None:
    """Tell Mr. Kiri's core what the voice is doing. Silent when the core is not there."""
    message = {"type": "voice", "event": event, "text": text}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            sock.connect(str(runtime_dir() / CORE_SOCKET_NAME))
            sock.sendall(json.dumps(message).encode("utf-8") + b"\n")
            sock.recv(1024)
    except OSError:
        pass


def answer(voice: Voice, line: bytes) -> dict:
    """What one request does, and the line that goes back."""
    try:
        request = json.loads(line.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {"ok": False, "error": "not a request"}
    if not isinstance(request, dict):
        return {"ok": False, "error": "not a request"}
    kind = request.get("type")
    if kind == "listen" and request.get("action", "toggle") in ("toggle", "start", "stop") and set(request) <= {"type", "action"}:
        return {"ok": True, "state": voice.listen(request.get("action", "toggle"))}
    if kind == "speak" and isinstance(request.get("text"), str) and set(request) <= {"type", "text", "spoken", "force", "voice"}:
        text = request["text"][:MAX_SPEAK_CHARS]
        spoken, force = request.get("spoken") is True, request.get("force") is True
        other = request.get("voice")  # to try out another installed voice, once
        if other is not None and (voice_name(other) is None or other not in voice.mouth.installed()):
            return {"ok": False, "error": "no such voice", "voices": voice.mouth.installed()}
        threading.Thread(target=voice.say, args=(text,), kwargs={"spoken_question": spoken, "force": force, "voice": other}, daemon=True).start()
        return {"ok": True, "state": voice.status()}
    if kind == "voices" and set(request) == {"type"}:
        return {"ok": True, "voices": voice.mouth.installed(), "current": voice.mouth.voice_name}
    if kind == "hush" and set(request) == {"type"}:
        voice.hush()
        return {"ok": True, "state": voice.status()}
    if kind == "status" and set(request) == {"type"}:
        return {"ok": True, "state": voice.status()}
    return {"ok": False, "error": "not a request"}


def serve(voice: Voice, path: Path, stop: threading.Event) -> None:
    try:
        info = os.lstat(path)
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
            raise SystemExit(f"{path} exists and is not a socket of yours; it was left alone.")
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.settimeout(1)
            probe.connect(str(path))
        except OSError:
            os.unlink(path)  # a leftover: nobody listens
        else:
            raise SystemExit("The voice service is already running.")
        finally:
            probe.close()
    except FileNotFoundError:
        pass
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o177)  # the socket file is born with mode 600
    try:
        listener.bind(str(path))
    finally:
        os.umask(old_umask)
    listener.listen(4)
    listener.settimeout(1.0)
    try:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                voice.tidy()
                continue
            except OSError:
                break
            with conn:
                try:
                    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
                    if uid != os.geteuid():
                        continue  # another user: not a word
                    conn.settimeout(2)
                    data = b""
                    while b"\n" not in data and len(data) <= MAX_LINE:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    reply = answer(voice, data.split(b"\n", 1)[0]) if b"\n" in data and len(data) <= MAX_LINE else {"ok": False, "error": "not a request"}
                    conn.sendall(json.dumps(reply).encode("utf-8") + b"\n")
                except OSError:
                    continue
    finally:
        listener.close()
        try:
            os.unlink(path)
        except OSError:
            pass


def main() -> int:
    try:
        config = Config.load()
    except ConfigError as exc:
        print(f"kiri-voice: {exc}", file=sys.stderr)
        return 2
    voice = Voice(ears=Ears(config.model), mouth=Mouth(config.voice), microphone=lambda: Microphone(config.microphone),
                  speaker=Speaker(config.volume), report=report_to_core, sound_file=sound_file, speak=config.speak, wake_word=config.wake_word)  # fmt: skip
    stop = threading.Event()

    def end(signum: int, frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, end)
    signal.signal(signal.SIGINT, end)
    if config.wake_word:
        threading.Thread(target=voice.wake_loop, daemon=True).start()
    print(f"Mr. Kiri's voice is ready (voice: {config.voice}; wake word: {'on' if config.wake_word else 'off'}).", flush=True)
    try:
        serve(voice, runtime_dir() / SOCKET_NAME, stop)
    finally:
        voice.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
