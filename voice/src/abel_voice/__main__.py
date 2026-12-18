"""``python -m abel_voice``: the voice service.

It waits on ``$XDG_RUNTIME_DIR/abel-voice.sock`` for one-line requests (from the ``abel`` command
and from ABEL's core) and tells the core what it hears through the core's notice socket:

    {"type": "listen", "action": "toggle"|"start"|"stop"}   push-to-talk
    {"type": "speak", "text": "...", "spoken": true|false, "force": true|false}
    {"type": "voices"}                                        the installed voices, and her
    {"type": "hush"}                                          stop talking and listening
    {"type": "status"}
    {"type": "reload"}                                        read voice.toml again (after a change)
    {"type": "meter", "action": "start"|"stop"}              the microphone's level, for the settings page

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
import time
from pathlib import Path

from abel_voice.engines import Blipper, Config, ConfigError, Ears, Microphone, Mouth, Speaker, sound_file, voice_name, data_dir
from abel_voice.service import Voice

SOCKET_NAME = "abel-voice.sock"
CORE_SOCKET_NAME = "abel-notify.sock"
MAX_LINE = 64 * 1024  # 8,000 characters, including JSON escapes
MAX_SPEAK_CHARS = 8000


def runtime_dir() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isabs(runtime):
        raise SystemExit("XDG_RUNTIME_DIR is not set, so there is no private place for the socket.")
    return Path(runtime)


SPEECH_FOLDER = "abel-speech"
MAX_SPEECH_BYTES = 20 * 1024 * 1024


def speech_file(name: object) -> tuple[Path, float] | None:
    """The file to play and how long it is, or None when it is not one of the core's speech files:
    a real WAV file of ours, of sane size, directly inside the private speech folder."""
    import wave

    if not isinstance(name, str) or len(name) > 400:
        return None
    try:
        folder = (runtime_dir() / SPEECH_FOLDER).resolve(strict=True)
        path = Path(name).resolve(strict=True)
        info = path.lstat()
        if path.parent != folder or path.suffix != ".wav" or not path.is_file() or info.st_uid != os.getuid() or not 44 < info.st_size <= MAX_SPEECH_BYTES:
            return None
        with wave.open(str(path), "rb") as sound:
            seconds = sound.getnframes() / float(sound.getframerate() or 1)
    except (OSError, wave.Error, EOFError, SystemExit, ValueError):
        return None
    return (path, seconds) if 0.05 <= seconds <= 600 else None


def report_to_core(event: str, text: str | None, by: str | None = None) -> None:
    """Tell ABEL's core what the voice is doing. Silent when the core is not there."""
    message = {"type": "voice", "event": event, "text": text}
    if by is not None:
        message["by"] = by
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            sock.connect(str(runtime_dir() / CORE_SOCKET_NAME))
            sock.sendall(json.dumps(message).encode("utf-8") + b"\n")
            sock.recv(1024)
    except OSError:
        pass


class LevelLine:
    """One connection to the core for as long as levels are sent: a first line that says what they
    are for, then a number per line. Sending never waits: a level that cannot go at once is dropped."""

    def __init__(self, source: str) -> None:
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._sock.settimeout(1)
            self._sock.connect(str(runtime_dir() / CORE_SOCKET_NAME))
            self._sock.sendall(json.dumps({"type": "voice_levels", "source": source}).encode("utf-8") + b"\n")
            self._sock.setblocking(False)
        except OSError:
            self._sock.close()
            raise

    def send(self, value: float) -> None:
        try:
            self._sock.send(f"{value:.3f}\n".encode("ascii"))
        except BlockingIOError:
            pass  # the core is busy: this level is not worth waiting for

    def say(self, words: str) -> None:
        """The words made out so far (a line that is a JSON string, where a level is a number)."""
        try:
            self._sock.send(json.dumps(words[:200]).encode("utf-8") + b"\n")
        except BlockingIOError:
            pass

    def close(self) -> None:
        self._sock.close()


def overlay_to_core(action: str) -> None:
    """Ask the core to show or hide her (what ``abel show`` and ``abel hide`` do). Silent when the core is not there."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            sock.connect(str(runtime_dir() / CORE_SOCKET_NAME))
            sock.sendall(json.dumps({"type": "overlay", "action": "show" if action == "show" else "hide"}).encode("utf-8") + b"\n")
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
        plan = voice.plan(text, spoken_question=spoken, force=force, voice=other)  # told back, so the chat can type in step
        threading.Thread(target=voice.say, args=(text,), kwargs={"spoken_question": spoken, "force": force, "voice": other}, daemon=True).start()
        return {"ok": True, "state": voice.status(), **plan}
    if kind == "play" and set(request) <= {"type", "file", "chars"}:
        # Speech the core fetched for her: one WAV file in the private speech folder, nothing else.
        found = speech_file(request.get("file"))
        chars = request.get("chars")
        if found is None or isinstance(chars, bool) or not isinstance(chars, int) or not 1 <= chars <= MAX_SPEAK_CHARS:
            return {"ok": False, "error": "not a speech file"}
        path, seconds = found
        threading.Thread(target=voice.play_file, args=(path,), daemon=True).start()
        return {"ok": True, "state": voice.status(), "sound": "voice", "typing_ms": min(200.0, max(1.0, seconds * 1000.0 / chars))}
    if kind == "voices" and set(request) == {"type"}:
        return {"ok": True, "voices": voice.mouth.installed(), "current": voice.mouth.voice_name}
    if kind == "hush" and set(request) == {"type"}:
        voice.hush()
        return {"ok": True, "state": voice.status()}
    if kind == "status" and set(request) == {"type"}:
        return {"ok": True, "state": voice.status()}
    if kind == "meter" and request.get("action") in ("start", "stop") and set(request) == {"type", "action"}:
        return {"ok": True, "state": voice.meter(request["action"])}
    if kind == "reload" and set(request) == {"type"}:
        # The settings file was changed (by the control panel): read it again. It reads its own file
        # and nothing it is told; what went wrong is in the service's log, not in the answer.
        try:
            restart = voice.reload()
        except Exception as exc:  # noqa: BLE001
            print(f"abel-voice: settings not reloaded: {exc}", file=sys.stderr, flush=True)
            return {"ok": False, "error": "The voice settings could not be read; the old ones stay in use."}
        return {"ok": True, "state": voice.status(), "restart_needed": restart}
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


def install_keywords() -> int:
    """Download the small model that finds her spoken commands, check it, and unpack it."""
    from abel_voice import keywords

    folder = data_dir() / "keywords"
    try:
        keywords.unpack(keywords.download(), folder)
    except keywords.KeywordsError as exc:
        print(f"abel-voice: {exc}", file=sys.stderr)
        return 1
    print(f"Installed the keyword model in {folder}.\nSwitch \"Listen for her spoken commands\" on (VOICE page), then say: "
          + ", ".join(f'"{said}"' for said in keywords.SAID.values()) + ".")
    return 0


def install_live() -> int:
    """Download the small model that shows the user's words while they speak, check it, and unpack it."""
    from abel_voice import keywords, live

    folder = data_dir() / "live"
    print("Downloading the live-words model (about 130 MB; 44 MB of it is kept)...", flush=True)
    try:
        live.unpack(live.download(), folder)
    except keywords.KeywordsError as exc:
        print(f"abel-voice: {exc}", file=sys.stderr)
        return 1
    print(f"Installed the live-words model in {folder}.\nRestart the voice service; your words then form in the pill while you speak "
          "(\"Show my words as I speak\" on the VOICE page switches it off).")
    return 0


def live_words(wanted: bool):
    """The live-words recogniser when it is wanted and installed, else None."""
    from abel_voice import live

    folder = data_dir() / "live"
    return live.Live(folder) if wanted and live.installed(folder) else None


def try_keywords(seconds: int = 45) -> int:
    """Listen for a while and print which of her spoken commands were found. Nothing is recorded."""
    from abel_voice import keywords

    folder = data_dir() / "keywords"
    if not keywords.installed(folder):
        print("abel-voice: the keyword model is not installed. Run:  abel-voice install keywords", file=sys.stderr)
        return 1
    try:
        config = Config.load()
        microphone = Microphone(config.microphone)
    except (ConfigError, OSError) as exc:
        print(f"abel-voice: {exc}", file=sys.stderr)
        return 1
    said = ", ".join(f'"{phrase}"' for phrase in keywords.SAID.values())
    print(f"Listening for {seconds} seconds. Say {said}: one at a time, with a pause of two seconds between them.\n"
          "(She reacts as usual meanwhile. Nothing is recorded.)", flush=True)
    end = time.monotonic() + seconds

    def frames():
        while time.monotonic() < end:
            frame = microphone.read()
            if frame is None:
                return
            yield frame

    try:
        counts = keywords.try_out(frames(), keywords.Spotter(folder), keywords.Spotter(folder, *keywords.LOOSE), lambda line: print(line, flush=True))
    finally:
        microphone.close()
    print(f"Done: {counts['found']} heard, {counts['loose']} only with the more sensitive setting, {counts['nothing']} not at all.")
    return 0


def install(name: str) -> int:
    """Download a Piper voice by name into the voice data folder."""
    if voice_name(name) is None:
        print("abel-voice: a voice is named like en_GB-alan-medium (language_REGION-name-quality).", file=sys.stderr)
        return 2
    from piper.download_voices import download_voice

    folder = Mouth(name).folder
    folder.mkdir(parents=True, exist_ok=True)
    try:
        download_voice(name, folder)
    except Exception as exc:  # noqa: BLE001  (no network, no such voice)
        print(f"abel-voice: could not download {name}: {exc}", file=sys.stderr)
        return 1
    print(f"Installed {name}. Try it:  abel say --voice {name} \"Good evening, sir.\"")
    return 0


def use(name: str) -> int:
    """Make an installed voice her: set it in voice.toml (the other settings are kept)."""
    if voice_name(name) is None or name not in Mouth(name).installed():
        print(f"abel-voice: {name} is not installed. Installed: {', '.join(Mouth('x').installed()) or 'none'}", file=sys.stderr)
        return 1
    home = os.environ.get("XDG_CONFIG_HOME", "")
    path = (Path(home) if os.path.isabs(home) else Path.home() / ".config") / "abel" / "voice.toml"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    setting = f'voice = "{name}"'
    found = [i for i, line in enumerate(lines) if line.split("#")[0].split("=")[0].strip() == "voice"]
    if found:
        comment = lines[found[0]].partition("#")[2]
        lines[found[0]] = setting + (f"   #{comment}" if comment else "")
    else:
        lines.append(setting)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        Config.load(path)
    except ConfigError as exc:
        print(f"abel-voice: {exc}", file=sys.stderr)
        return 2
    print(f"Her voice is now {name}. Restart the voice to hear it:  systemctl --user restart abel-voice")
    return 0


def cli() -> int:
    """``abel-voice``: run the service, or ``install NAME`` / ``use NAME`` for voices."""
    args = sys.argv[1:]
    if args == ["install", "keywords"]:
        return install_keywords()
    if args == ["install", "live"]:
        return install_live()
    if args == ["try"]:
        return try_keywords()
    if args[:1] == ["install"] and len(args) == 2:
        return install(args[1])
    if args[:1] == ["use"] and len(args) == 2:
        return use(args[1])
    if args:
        print("usage: abel-voice [install NAME | use NAME]\n\n  (no argument)  run the voice service\n"
              "  try            listen for 45 seconds and say which spoken commands were found (to check how she hears you)\n"
              "  install keywords   download the small model for her spoken commands (Abel, appear / disappear / listen)\n"
              "  install NAME   download a Piper voice (names and samples: https://rhasspy.github.io/piper-samples/)\n"
              "  use NAME       make an installed voice her", file=sys.stderr)  # fmt: skip
        return 2
    return main()


def main() -> int:
    try:
        config = Config.load()
    except ConfigError as exc:
        print(f"abel-voice: {exc}", file=sys.stderr)
        return 2
    def again() -> dict:
        new = Config.load()
        return {"mouth": Mouth(new.voice, pace=new.pace, expression=new.expression), "speaker": Speaker(new.volume),
                "blipper": Blipper(new.blip_pitch) if new.sound == "blips" else None, "speak": new.speak,
                "microphone": lambda: Microphone(new.microphone), "words": new.words, "sensitivity": new.sensitivity, "live": live_words(new.live_words),
                "restart": new.wake_word != config.wake_word or new.model != config.model}  # fmt: skip

    spotter = None
    if config.wake_word:
        from abel_voice.keywords import Spotter, installed

        if installed(data_dir() / "keywords"):
            spotter = Spotter(data_dir() / "keywords")
        else:
            print("abel-voice: her spoken commands are switched on but the keyword model is not installed. Run:  abel-voice install keywords", file=sys.stderr, flush=True)
    voice = Voice(ears=Ears(config.model, words=config.words), mouth=Mouth(config.voice, pace=config.pace, expression=config.expression), microphone=lambda: Microphone(config.microphone),
                  speaker=Speaker(config.volume), report=report_to_core, sound_file=sound_file, speak=config.speak, wake_word=config.wake_word,
                  spotter=spotter, overlay=overlay_to_core, levels=LevelLine, sensitivity=config.sensitivity, live=live_words(config.live_words),
                  blipper=Blipper(config.blip_pitch) if config.sound == "blips" else None, reload=again)  # fmt: skip
    stop = threading.Event()

    def end(signum: int, frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, end)
    signal.signal(signal.SIGINT, end)
    if spotter is not None:
        threading.Thread(target=voice.wake_loop, daemon=True).start()
    how = "blips" if config.sound == "blips" else f"voice {config.voice}"
    print(f"ABEL's voice is ready ({how}; spoken commands: {'on' if spotter is not None else 'off'}).", flush=True)
    try:
        serve(voice, runtime_dir() / SOCKET_NAME, stop)
    finally:
        voice.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
