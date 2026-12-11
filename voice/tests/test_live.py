"""Tests for the live words: how they are shown, the model's files, and the recogniser around a stand-in engine."""

from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from abel_voice import live
from abel_voice.keywords import KeywordsError


def test_the_models_capitals_become_a_sentence_and_only_the_newest_end_is_kept() -> None:
    assert live.shown("") == "" and live.shown("   ") == ""
    assert live.shown("OPEN  MY CONFIG\n FILE") == "Open my config file"
    long = " ".join(f"WORD{n}" for n in range(60))
    kept = live.shown(long)
    assert kept.startswith("… word") and kept.endswith("word59") and len(kept) <= live.MAX_CHARS + 2
    assert " word" in kept and "word0 " not in kept  # cut at a whole word, from the old end


def archive(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:bz2") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def test_only_the_four_named_files_are_unpacked_and_only_from_the_expected_archive(tmp_path: Path) -> None:
    files = {f"{live.MODEL}/{name}": name.encode() for name in live.FILES}
    files[f"{live.MODEL}/encoder-epoch-99-avg-1.onnx"] = b"the big one, not needed"
    files["../outside.txt"] = b"no"
    data = archive(files)
    folder = tmp_path / "live"
    with pytest.raises(KeywordsError, match="live-words model"):
        live.unpack(data, folder)  # not the pinned file
    assert not folder.exists() and not live.installed(folder)
    live.unpack(data, folder, hashlib.sha256(data).hexdigest())
    assert live.installed(folder) and sorted(p.name for p in folder.iterdir()) == sorted(live.FILES)
    assert not (tmp_path / "outside.txt").exists()
    assert live.download(lambda url: url.encode()) == live.ARCHIVE_URL.encode() and live.ARCHIVE_URL.startswith("https://github.com/k2-fsa/sherpa-onnx/releases/download/")
    assert len(live.ARCHIVE_SHA256) == 64


def test_without_its_model_it_says_how_to_install_it(tmp_path: Path) -> None:
    with pytest.raises(KeywordsError, match="abel-voice install live"):
        live.Live(tmp_path).start()


class Engine:
    """Stands in for the streaming model: one more word for every ten pieces of sound."""

    def __init__(self) -> None:
        self.streams = 0

    def create_stream(self):
        self.streams += 1
        return Stream()

    def is_ready(self, stream) -> bool:
        return stream.fed - stream.decoded >= 10

    def decode_stream(self, stream) -> None:
        stream.decoded += 10

    def get_result(self, stream) -> str:
        return " ".join(["HELLO", "THERE", "ABEL"][: stream.decoded // 10])


class Stream:
    def __init__(self) -> None:
        self.fed, self.decoded = 0, 0

    def accept_waveform(self, rate: int, samples) -> None:
        assert rate == 16000
        self.fed += 1


def test_the_words_grow_with_the_sound_and_each_utterance_starts_afresh(tmp_path: Path) -> None:
    words = live.Live(tmp_path)
    words._engine = Engine()
    words.start()
    said = [words.feed([0.0] * 320) for _ in range(25)]
    assert said[0] == "" and said[9] == "Hello" and said[24] == "Hello there"
    words.start()
    assert words.feed([0.0] * 320) == "" and words._engine.streams == 2
    words.unload()
    assert words._engine is None
