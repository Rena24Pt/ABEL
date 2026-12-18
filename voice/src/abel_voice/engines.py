"""The two models, the microphone and the loudspeaker: everything that is slow, large or hardware.

Kept apart from the rules (``hearing.py``) and the coordination (``service.py``) so that those can
be tested with stand-ins. The models are loaded when first needed and can be dropped again
(``unload``) so that an idle voice service is small.

- **Ears:** whisper.cpp through ``pywhispercpp``, on the CPU. English model by default.
- **Mouth:** Piper through ``piper-tts``, on the CPU. One voice file (ONNX) per voice.
- **Microphone / speaker:** PipeWire's own ``pw-record`` and ``pw-play``, with fixed arguments.
"""

from __future__ import annotations

import os
import select
import time
import re
import shutil
import subprocess
import tempfile
import tomllib
import wave
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from abel_voice.hearing import FRAME, RATE, SENSITIVITY_HIGH
from abel_voice.hearing import sensitivity as hearing_sensitivity

SAFE_PATH = "/usr/bin:/bin"
_VOICE_RE = re.compile(r"^[A-Za-z]{2}_[A-Za-z]{2}-[A-Za-z0-9_]+-(x_low|low|medium|high)$")
_SOURCE_RE = re.compile(r"^[A-Za-z0-9_.:+-]{1,200}$")
_WHISPER_MODELS = ("tiny.en", "base.en", "small.en")
SPEAK_CHOICES = ("spoken", "all", "none")
SOUND_CHOICES = ("blips", "voice", "elevenlabs")  # the last: the core fetches the speech online and hands over a file


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME", "")
    return (Path(base) if os.path.isabs(base) else Path.home() / ".local/share") / "abel" / "voice"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    voice: str = "en_GB-alan-medium"
    wake_word: bool = False  # listen all the time for her spoken commands ("Abel, appear" ...); off: only the key
    speak: str = "spoken"  # which answers are said aloud: those asked by voice, all, or none
    microphone: str = ""  # a PipeWire source name; empty: the default microphone
    model: str = "base.en"
    words: tuple[str, ...] = ()  # names and terms the user says often: told to the recogniser beforehand
    live_words: bool = True  # show the user's words while they speak (needs the live-words model: abel-voice install live)
    sensitivity: float = 0.0  # 0: she learns how loud the room is; else a mark on the meter (up to 0.95) below which sound is ignored
    volume: float = 0.4  # how loud she speaks, 0.05 to 1.0 (1.0 is as loud as the system volume allows)
    sound: str = "blips"  # how she "talks": blips in step with the text, or a spoken voice
    blip_pitch: float = 300.0  # how high the blips are, in Hz: 150 (low) to 800 (high)
    pace: float = 1.0  # how slowly she speaks: 0.7 (fast) to 1.5 (slow)
    expression: float = 0.667  # how much her tone varies: 0.2 (flat, steady) to 1.2 (lively, less even)
    # The online voice (sound = "elevenlabs") is the core's business: it reads these three itself.
    # Here they are only allowed to be in the file.
    eleven_voice: str = ""
    eleven_model: str = "eleven_flash_v2_5"
    eleven_monthly_chars: int = 20000

    @classmethod
    def load(cls, path: Path | None = None) -> Config:
        if path is None:
            home = os.environ.get("XDG_CONFIG_HOME", "")
            path = (Path(home) if os.path.isabs(home) else Path.home() / ".config") / "abel" / "voice.toml"
        if not path.exists():
            return cls()
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"Cannot read {path}: {exc}") from exc
        unknown = set(data) - {"voice", "wake_word", "speak", "microphone", "model", "words", "volume", "pace", "expression", "sound", "blip_pitch", "sensitivity", "live_words",
                               "eleven_voice", "eleven_model", "eleven_monthly_chars"}
        if unknown:
            raise ConfigError(f"{path}: unknown key(s) {sorted(unknown)}")
        config = cls(**data)
        if not isinstance(config.voice, str) or not _VOICE_RE.fullmatch(config.voice):
            raise ConfigError(f"{path}: voice must be a Piper voice name like en_GB-alan-medium")
        if config.wake_word not in (True, False):
            raise ConfigError(f"{path}: wake_word must be true or false")
        if config.live_words not in (True, False):
            raise ConfigError(f"{path}: live_words must be true or false")
        if config.speak not in SPEAK_CHOICES:
            raise ConfigError(f"{path}: speak must be one of {', '.join(SPEAK_CHOICES)}")
        if not isinstance(config.microphone, str) or (config.microphone and not _SOURCE_RE.fullmatch(config.microphone)):
            raise ConfigError(f"{path}: microphone must be a PipeWire source name (letters, digits, . _ : + -)")
        volume = config.volume
        if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0.05 <= volume <= 1.0:
            raise ConfigError(f"{path}: volume must be a number from 0.05 to 1.0")
        if config.sound not in SOUND_CHOICES:
            raise ConfigError(f"{path}: sound must be one of {', '.join(SOUND_CHOICES)}")
        for key, low, high in (("pace", 0.7, 1.5), ("expression", 0.2, 1.2), ("blip_pitch", 150, 800)):
            value = getattr(config, key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ConfigError(f"{path}: {key} must be a number from {low} to {high}")
        try:
            hearing_sensitivity(config.sensitivity)
        except ValueError:
            raise ConfigError(f"{path}: sensitivity must be a number from 0 (automatic) to {SENSITIVITY_HIGH}") from None
        if config.model not in _WHISPER_MODELS:
            raise ConfigError(f"{path}: model must be one of {', '.join(_WHISPER_MODELS)}")
        words = config.words
        if not isinstance(words, (list, tuple)) or len(words) > MAX_WORDS or not all(isinstance(w, str) and _WORD_RE.fullmatch(w) for w in words):
            raise ConfigError(f"{path}: words must be a list of at most {MAX_WORDS} short names or terms (letters, digits, spaces, . ' + -)")
        return replace(config, words=tuple(words), sensitivity=float(config.sensitivity))


_NOT_WORDS_RE = re.compile(r"[\[(][^\])]*[\])]")  # "[BLANK_AUDIO]", "(wind blowing)": the recogniser's own remarks


def voice_name(name: object) -> str | None:
    """A Piper voice name, if this is one (it becomes a file name: nothing else is accepted)."""
    return name if isinstance(name, str) and _VOICE_RE.fullmatch(name) else None


def clean_heard(text: str) -> str:
    """What was said, without the recogniser's remarks about noises, as one line."""
    return " ".join(_NOT_WORDS_RE.sub(" ", text).split())


HEARING_HINT = "A conversation with Abel, a desktop assistant. Abel."
MAX_WORDS = 40  # the recogniser reads only a short text beforehand: more than this would push her name out of it
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .'+-]{0,29}")


def hearing_hint(words: tuple[str, ...] | list[str] = ()) -> str:
    """What the recogniser is told beforehand: who is spoken to, and the user's own words. It leans
    towards words it has just read, so a name it does not know ("Hyprland") is heard and spelt right."""
    if not words:
        return HEARING_HINT
    return f"{HEARING_HINT} Words that come up: {', '.join(words)}."


class Ears:
    def __init__(self, model: str = "base.en", folder: Path | None = None, words: tuple[str, ...] = ()) -> None:
        self.model_name, self.folder, self._model = model, folder or data_dir() / "whisper", None
        self.words = tuple(words)  # may be replaced while running (the settings were read again)

    def hear(self, audio: np.ndarray) -> str:
        if len(audio) < RATE // 4:
            return ""
        if self._model is None:
            from pywhispercpp.model import Model  # here: importing it is what costs the memory

            self.folder.mkdir(parents=True, exist_ok=True)
            self._model = Model(self.model_name, models_dir=str(self.folder), redirect_whispercpp_logs_to=None,
                                print_realtime=False, print_progress=False, n_threads=4)  # fmt: skip
        # Her name is not a word the recogniser knows ("Kati", "Kitty"): told beforehand, it hears it.
        # The same goes for the user's own words.
        segments = self._model.transcribe(audio.astype(np.float32), initial_prompt=hearing_hint(self.words))
        return clean_heard(" ".join(segment.text for segment in segments))

    def unload(self) -> None:
        self._model = None


class Mouth:
    def __init__(self, voice: str, folder: Path | None = None, pace: float = 1.0, expression: float = 0.667) -> None:
        self.voice_name, self.folder = voice, folder or data_dir() / "piper"
        self.pace, self.expression = pace, expression
        self._loaded: tuple[str, object] | None = None  # the one voice in memory

    def installed(self) -> list[str]:
        try:
            return sorted(p.stem for p in self.folder.glob("*.onnx") if voice_name(p.stem))
        except OSError:
            return []

    def say_to_file(self, text: str, path: Path, voice: str | None = None) -> None:
        """Write ``text`` as speech to ``path``, in her voice or, to try one out, in another installed one."""
        name = voice_name(voice) or self.voice_name
        if self._loaded is None or self._loaded[0] != name:
            from piper import PiperVoice

            model = self.folder / f"{name}.onnx"
            if not model.exists():
                raise FileNotFoundError(f"The voice {name} is not installed in {self.folder}.")
            self._loaded = (name, PiperVoice.load(model))
        from piper import SynthesisConfig

        manner = SynthesisConfig(length_scale=self.pace, noise_scale=self.expression)
        with wave.open(str(path), "wb") as out:
            self._loaded[1].synthesize_wav(text, out, syn_config=manner)

    def unload(self) -> None:
        self._loaded = None


class Blipper:
    """Writes the blips for a text to a sound file (see ``blips.py``)."""

    def __init__(self, pitch: float = 300.0) -> None:
        self.pitch = pitch

    def say_to_file(self, text: str, path: Path) -> None:
        from abel_voice import blips

        sound = blips.render(text, self.pitch)
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(blips.RATE)
            out.writeframes(sound.tobytes())


class Microphone:
    """The microphone as a stream of 20 ms frames, for as long as it is open."""

    def __init__(self, source: str = "") -> None:
        binary = shutil.which("pw-record", path=SAFE_PATH)
        if not binary:
            raise FileNotFoundError("pw-record (PipeWire) is not installed.")
        argv = [binary, "--raw", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--media-role", "Communication"]
        # The recorder hands its sound over in blocks of an eighth of a second unless told not to hold
        # it back (measured: 128 ms blocks, the first after 150 ms; unbuffered: 21 ms, the first after
        # 20 ms). Held back, the level bars lag the voice and the end of a sentence is noticed later.
        unbuffered = shutil.which("stdbuf", path=SAFE_PATH)
        if unbuffered:
            argv = [unbuffered, "-o0", *argv]
        if source:
            argv += ["--target", source]
        env = {"PATH": SAFE_PATH, **{k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "PIPEWIRE_REMOTE") if k in os.environ}}
        self._proc = subprocess.Popen([*argv, "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=env)

    def read(self) -> np.ndarray | None:
        """The next frame, or None when the microphone is gone."""
        if self._proc.stdout is None:
            return None
        fd = self._proc.stdout.fileno()
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        end = time.monotonic() + 3
        data = b""
        while len(data) < FRAME * 2:
            left = end - time.monotonic()
            if left <= 0 or not poll.poll(int(left * 1000)):
                return None
            chunk = os.read(fd, FRAME * 2 - len(data))
            if not chunk:
                break
            data += chunk
        if len(data) < FRAME * 2:
            return None
        return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=2)
        if self._proc.stdout:
            self._proc.stdout.close()


class Speaker:
    """Plays one sound file at a time; ``stop`` cuts it off."""

    def __init__(self, volume: float = 0.4) -> None:
        self._proc: subprocess.Popen | None = None
        self.volume = min(1.0, max(0.05, float(volume)))

    def play(self, path: Path) -> None:
        binary = shutil.which("pw-play", path=SAFE_PATH)
        if not binary:
            raise FileNotFoundError("pw-play (PipeWire) is not installed.")
        env = {"PATH": SAFE_PATH, **{k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "PIPEWIRE_REMOTE") if k in os.environ}}
        self._proc = subprocess.Popen([binary, "--media-role", "Communication", "--volume", f"{self.volume:.2f}", str(path)], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)  # fmt: skip
        proc = self._proc
        try:
            proc.wait(timeout=600)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
            raise OSError("Audio playback timed out.") from None

    def stop(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()


def sound_file() -> Path:
    """A private place for the sound about to be played (the session's runtime folder)."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    folder = runtime if os.path.isabs(runtime) else None
    handle, name = tempfile.mkstemp(prefix="abel-voice-", suffix=".wav", dir=folder)
    os.close(handle)
    return Path(name)
