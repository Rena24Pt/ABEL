"""The user's words as they form, while they speak: a small streaming recogniser.

For the eyes only. What it makes out is shown in the listening pill while the user talks, and is
replaced by what the real recogniser (whisper) hears once they stop. It is never a request, never
a command, never a yes or a no, and it is kept nowhere. It is a small model and gets words wrong;
early words may change as more is heard.

The model is one of the streaming models published with the sherpa-onnx library (English, about
20 million parameters, Apache-2.0; see ASSETS.md), run on the CPU: measured, about 0.1 s of
processor time for 5 s of speech. It is loaded when the first request is listened to and dropped
with the other models when the voice has been idle.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from abel_voice import keywords

RATE = 16000
MODEL = "sherpa-onnx-streaming-zipformer-en-20M-2023-02-17"
ARCHIVE_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL}.tar.bz2"
ARCHIVE_SHA256 = "9c559283e8498d3fe95913c79ca1cb454bb26281ac2b102b41306c7d752765d9"
MAX_ARCHIVE_BYTES = 160 * 1024 * 1024
ENCODER, DECODER, JOINER, TOKENS = ("encoder-epoch-99-avg-1.int8.onnx", "decoder-epoch-99-avg-1.int8.onnx", "joiner-epoch-99-avg-1.int8.onnx", "tokens.txt")
FILES = (ENCODER, DECODER, JOINER, TOKENS)
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_CHARS = 200  # how much of the words so far is shown: the newest end
SEND_EVERY_S = 0.2  # the words are sent on at most this often


def installed(folder: Path) -> bool:
    return all((folder / name).is_file() for name in FILES)


def unpack(archive: bytes, folder: Path, sha256: str = ARCHIVE_SHA256) -> None:
    """Check the archive against the pinned hash and write only the four files the model needs."""
    keywords.unpack(archive, folder, sha256, model=MODEL, files=FILES, most=MAX_FILE_BYTES, what="live-words model")


def download(fetch: Callable[[str], bytes] | None = None) -> bytes:
    return keywords.download(fetch, url=ARCHIVE_URL, most=MAX_ARCHIVE_BYTES, what="live-words model")


def shown(text: str) -> str:
    """The model's words as they are shown: it writes in capitals, so they are made a sentence;
    when there are too many, the newest end is kept, from a whole word on."""
    words = " ".join(text.split()).lower()
    if not words:
        return ""
    if len(words) > MAX_CHARS:
        kept = words[-MAX_CHARS:]
        return "… " + kept[kept.find(" ") + 1 :]
    return words[0].upper() + words[1:]


class Live:
    """Sound in, the words so far out. ``start`` begins a new utterance."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._engine = None
        self._stream = None

    def _load(self) -> None:
        if not installed(self.folder):
            raise keywords.KeywordsError(f"The live-words model is not installed in {self.folder}. Install it with:  abel-voice install live")
        import sherpa_onnx  # here: importing it is what costs the memory

        self._engine = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(self.folder / TOKENS), encoder=str(self.folder / ENCODER), decoder=str(self.folder / DECODER),
            joiner=str(self.folder / JOINER), num_threads=1, provider="cpu", decoding_method="greedy_search",
        )  # fmt: skip

    def start(self) -> None:
        if self._engine is None:
            self._load()
        self._stream = self._engine.create_stream()

    def feed(self, samples) -> str:
        """Give it the next piece of sound (floats, 16 kHz). The words so far, as they are shown."""
        if self._stream is None:
            self.start()
        self._stream.accept_waveform(RATE, samples)
        while self._engine.is_ready(self._stream):
            self._engine.decode_stream(self._stream)
        return shown(self._engine.get_result(self._stream))

    def unload(self) -> None:
        self._engine = self._stream = None
