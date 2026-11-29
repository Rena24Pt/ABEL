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
import re
import shutil
import subprocess
import tempfile
import tomllib
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from kiri_voice.hearing import FRAME, RATE

SAFE_PATH = "/usr/bin:/bin"
_VOICE_RE = re.compile(r"^[A-Za-z]{2}_[A-Za-z]{2}-[A-Za-z0-9_]+-(x_low|low|medium|high)$")
_SOURCE_RE = re.compile(r"^[A-Za-z0-9_.:+-]{1,200}$")
_WHISPER_MODELS = ("tiny.en", "base.en", "small.en")
SPEAK_CHOICES = ("spoken", "all", "none")


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME", "")
    return (Path(base) if os.path.isabs(base) else Path.home() / ".local/share") / "kiri" / "voice"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    voice: str = "en_GB-alan-medium"
    wake_word: bool = False  # listen all the time for "Mr. Kiri" (off: only when asked to listen)
    speak: str = "spoken"  # which answers are said aloud: those asked by voice, all, or none
    microphone: str = ""  # a PipeWire source name; empty: the default microphone
    model: str = "base.en"

    @classmethod
    def load(cls, path: Path | None = None) -> Config:
        if path is None:
            home = os.environ.get("XDG_CONFIG_HOME", "")
            path = (Path(home) if os.path.isabs(home) else Path.home() / ".config") / "kiri" / "voice.toml"
        if not path.exists():
            return cls()
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"Cannot read {path}: {exc}") from exc
        unknown = set(data) - {"voice", "wake_word", "speak", "microphone", "model"}
        if unknown:
            raise ConfigError(f"{path}: unknown key(s) {sorted(unknown)}")
        config = cls(**data)
        if not isinstance(config.voice, str) or not _VOICE_RE.fullmatch(config.voice):
            raise ConfigError(f"{path}: voice must be a Piper voice name like en_GB-alan-medium")
        if config.wake_word not in (True, False):
            raise ConfigError(f"{path}: wake_word must be true or false")
        if config.speak not in SPEAK_CHOICES:
            raise ConfigError(f"{path}: speak must be one of {', '.join(SPEAK_CHOICES)}")
        if not isinstance(config.microphone, str) or (config.microphone and not _SOURCE_RE.fullmatch(config.microphone)):
            raise ConfigError(f"{path}: microphone must be a PipeWire source name (letters, digits, . _ : + -)")
        if config.model not in _WHISPER_MODELS:
            raise ConfigError(f"{path}: model must be one of {', '.join(_WHISPER_MODELS)}")
        return config


_NOT_WORDS_RE = re.compile(r"[\[(][^\])]*[\])]")  # "[BLANK_AUDIO]", "(wind blowing)": the recogniser's own remarks


def clean_heard(text: str) -> str:
    """What was said, without the recogniser's remarks about noises, as one line."""
    return " ".join(_NOT_WORDS_RE.sub(" ", text).split())


class Ears:
    def __init__(self, model: str = "base.en", folder: Path | None = None) -> None:
        self.model_name, self.folder, self._model = model, folder or data_dir() / "whisper", None

    def hear(self, audio: np.ndarray) -> str:
        if len(audio) < RATE // 4:
            return ""
        if self._model is None:
            from pywhispercpp.model import Model  # here: importing it is what costs the memory

            self.folder.mkdir(parents=True, exist_ok=True)
            self._model = Model(self.model_name, models_dir=str(self.folder), redirect_whispercpp_logs_to=None,
                                print_realtime=False, print_progress=False, n_threads=4)  # fmt: skip
        segments = self._model.transcribe(audio.astype(np.float32))
        return clean_heard(" ".join(segment.text for segment in segments))

    def unload(self) -> None:
        self._model = None


class Mouth:
    def __init__(self, voice: str, folder: Path | None = None) -> None:
        self.voice_name, self.folder, self._voice = voice, folder or data_dir() / "piper", None

    def say_to_file(self, text: str, path: Path) -> None:
        if self._voice is None:
            from piper import PiperVoice

            model = self.folder / f"{self.voice_name}.onnx"
            if not model.exists():
                raise FileNotFoundError(f"The voice {self.voice_name} is not installed in {self.folder}.")
            self._voice = PiperVoice.load(model)
        with wave.open(str(path), "wb") as out:
            self._voice.synthesize_wav(text, out)

    def unload(self) -> None:
        self._voice = None


class Microphone:
    """The microphone as a stream of 20 ms frames, for as long as it is open."""

    def __init__(self, source: str = "") -> None:
        binary = shutil.which("pw-record", path=SAFE_PATH)
        if not binary:
            raise FileNotFoundError("pw-record (PipeWire) is not installed.")
        argv = [binary, "--raw", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--media-role", "Communication"]
        if source:
            argv += ["--target", source]
        env = {"PATH": SAFE_PATH, **{k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "PIPEWIRE_REMOTE") if k in os.environ}}
        self._proc = subprocess.Popen([*argv, "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=env)

    def read(self) -> np.ndarray | None:
        """The next frame, or None when the microphone is gone."""
        data = self._proc.stdout.read(FRAME * 2) if self._proc.stdout else b""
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
        if self._proc.stdout:
            self._proc.stdout.close()


class Speaker:
    """Plays one sound file at a time; ``stop`` cuts it off."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None

    def play(self, path: Path) -> None:
        binary = shutil.which("pw-play", path=SAFE_PATH)
        if not binary:
            raise FileNotFoundError("pw-play (PipeWire) is not installed.")
        env = {"PATH": SAFE_PATH, **{k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "PIPEWIRE_REMOTE") if k in os.environ}}
        self._proc = subprocess.Popen([binary, "--media-role", "Communication", str(path)], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)  # fmt: skip
        self._proc.wait()

    def stop(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()


def sound_file() -> Path:
    """A private place for the sound about to be played (the session's runtime folder)."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    folder = runtime if os.path.isabs(runtime) else None
    handle, name = tempfile.mkstemp(prefix="kiri-voice-", suffix=".wav", dir=folder)
    os.close(handle)
    return Path(name)
