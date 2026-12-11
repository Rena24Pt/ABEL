"""Tests for her spoken commands: which phrase means what, how often she acts, and what is unpacked."""

from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from abel_voice import keywords
from abel_voice.keywords import FILES, MODEL, PHRASES, KeywordsError, Pause, chosen, installed, keyword_line, unpack, word_of


def test_every_phrase_is_two_words_and_begins_with_her_name() -> None:
    assert set(PHRASES) == {"appear", "disappear", "listen"}
    for pieces in PHRASES.values():
        assert pieces.startswith("▁A B EL ▁") and pieces.count("▁") == 2  # her bare name fired on "table"


def test_a_phrase_is_written_as_the_model_wants_it() -> None:
    assert keyword_line("appear", 1.5, 0.15) == "▁A B EL ▁APP E AR :1.5 #0.15"
    assert keyword_line("appear").endswith(f" :{keywords.BOOST} #{keywords.THRESHOLD}")
    assert keyword_line("listen").endswith(" :2.0 #0.1")  # her least reliably heard phrase is favoured more
    assert " :" in keyword_line("listen") and ": " not in keyword_line("listen") and "# " not in keyword_line("listen")


@pytest.mark.parametrize(("result", "word"), [
    ("ABEL APPEAR", "appear"), ("▁A B EL ▁DIS A P PE AR", "disappear"), ("abel listen", "listen"),
    ("ABEL", None), ("APPEAR", None), ("HELLO WORLD", None), ("", None), ("ABEL APPEARS", None),
])  # fmt: skip
def test_a_result_is_one_of_her_commands_or_nothing(result: str, word: str | None) -> None:
    assert word_of(result) == word


def test_hiding_wins_when_two_are_found_at_once() -> None:
    assert chosen(["appear", "disappear"]) == "disappear" and chosen(["listen", "appear"]) == "appear"
    assert chosen([None, "listen"]) == "listen" and chosen([]) is None and chosen([None, "rm -rf"]) is None


def test_she_acts_once_in_a_while_not_on_every_echo() -> None:
    pause = Pause(2.0)
    assert pause.may(10.0) is True and pause.may(11.0) is False and pause.may(11.9) is False
    assert pause.may(12.1) is True and pause.may(12.2) is False


def test_the_models_memory_is_cleared_once_after_a_second_of_quiet_that_follows_talk() -> None:
    settled = keywords.Settled(seconds=1.0, frame_s=0.02)
    assert not any(settled.clear_now(0.001) for _ in range(200))  # quiet from the start: nothing to clear
    assert not any(settled.clear_now(0.2) for _ in range(30))  # talk
    assert [settled.clear_now(0.001) for _ in range(49)] == [False] * 49  # not before the second is over: a phrase is reported late
    assert settled.clear_now(0.001) is True
    assert not any(settled.clear_now(0.001) for _ in range(200))  # once, not on every quiet frame
    assert not any(settled.clear_now(0.2 if n % 40 == 0 else 0.001) for n in range(400))  # talk with short gaps never clears


def archive(members: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:bz2") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
    return out.getvalue()


def good() -> dict[str, bytes]:
    return {f"{MODEL}/{name}": name.encode() for name in FILES}


def test_only_the_named_files_are_unpacked_under_plain_names(tmp_path: Path) -> None:
    data = archive({**good(), f"{MODEL}/README.md": b"x", "../../evil.sh": b"boom", "/etc/abel-test": b"boom", f"{MODEL}/../../up.onnx": b"boom"})
    folder = tmp_path / "keywords"
    unpack(data, folder, hashlib.sha256(data).hexdigest())
    assert sorted(p.name for p in folder.iterdir()) == sorted(FILES) and installed(folder)
    assert (folder / "tokens.txt").read_bytes() == b"tokens.txt"
    assert not (tmp_path / "evil.sh").exists() and not (tmp_path.parent / "evil.sh").exists() and not (tmp_path / "up.onnx").exists()


def test_a_file_of_the_right_name_in_another_folder_is_not_taken(tmp_path: Path) -> None:
    data = archive({**good(), "other/tokens.txt": b"decoy", "tokens.txt": b"decoy", f"{MODEL}/sub/tokens.txt": b"decoy"})
    unpack(data, tmp_path / "k", hashlib.sha256(data).hexdigest())
    assert (tmp_path / "k" / "tokens.txt").read_bytes() == b"tokens.txt"


def test_an_archive_with_another_hash_installs_nothing(tmp_path: Path) -> None:
    with pytest.raises(KeywordsError, match="hash"):
        unpack(archive(good()), tmp_path / "k")  # not the pinned file
    assert not (tmp_path / "k").exists()


def test_a_link_in_place_of_a_file_or_a_missing_file_installs_nothing(tmp_path: Path) -> None:
    members = good()
    del members[f"{MODEL}/tokens.txt"]
    for data in (archive(members), archive(members, {f"{MODEL}/tokens.txt": "/etc/passwd"}), b"not an archive"):
        with pytest.raises(KeywordsError):
            unpack(data, tmp_path / "k", hashlib.sha256(data).hexdigest())
        assert not (tmp_path / "k").exists()


def test_the_download_comes_from_the_one_fixed_address() -> None:
    asked: list[str] = []
    assert keywords.download(lambda url: (asked.append(url), b"data")[1]) == b"data"
    assert asked == [keywords.ARCHIVE_URL] and keywords.ARCHIVE_URL.startswith("https://github.com/k2-fsa/sherpa-onnx/releases/download/")


def test_without_the_model_the_spotter_says_how_to_get_it(tmp_path: Path) -> None:
    with pytest.raises(KeywordsError, match="abel-voice install keywords"):
        keywords.Spotter(tmp_path / "none").feed([0.3] * 320)  # at the first loud sound


class Engine:
    """Stands in for the model: each stream finds what the test queued for it."""

    def __init__(self) -> None:
        self.results: list[list[str]] = []
        self.resets = 0

    def create_stream(self, more: str | None = None):
        self.results.append([])
        return Stream(len(self.results) - 1)

    def is_ready(self, stream) -> bool:
        return stream.pending > 0

    def decode_stream(self, stream) -> None:
        stream.pending -= 1

    def get_result(self, stream) -> str:
        return self.results[stream.n].pop(0) if self.results[stream.n] else ""

    def reset_stream(self, stream) -> None:
        self.resets += 1


class Stream:
    def __init__(self, n: int) -> None:
        self.n, self.pending = n, 0

    def accept_waveform(self, rate: int, samples) -> None:
        assert rate == 16000
        self.pending += 1


def spotter_with(engine: Engine, tmp_path: Path) -> keywords.Spotter:
    spotter = keywords.Spotter(tmp_path)
    spotter._engine, spotter._streams = engine, [engine.create_stream() for _ in PHRASES]
    return spotter


QUIET, TALK = [0.0] * 320, [0.3] * 320


def test_the_spotter_gives_the_command_and_then_forgets_the_sound(tmp_path: Path) -> None:
    engine = Engine()
    spotter = spotter_with(engine, tmp_path)
    assert spotter.feed(TALK) is None and engine.resets == 0
    engine.results[1].append("ABEL DISAPPEAR")
    assert spotter.feed(TALK) == "disappear"
    assert engine.resets == 1 + 3  # the stream that found it, then all of them
    before = engine.resets
    for _ in range(10):
        spotter.feed(TALK)
    for _ in range(60):
        spotter.feed(QUIET)
    assert engine.resets == before + 3  # talk, then over a second of quiet: all streams start afresh, once
    engine.results[0].append("SOMETHING ELSE")
    assert spotter.feed(TALK) is None


def test_in_a_quiet_room_the_model_is_not_run_and_the_start_of_a_phrase_is_not_lost(tmp_path: Path) -> None:
    engine = Engine()
    fed: list[int] = []
    original = Stream.accept_waveform

    def counting(self, rate, samples):
        fed.append(self.n)
        original(self, rate, samples)

    Stream.accept_waveform = counting
    try:
        spotter = spotter_with(engine, tmp_path)
        for _ in range(500):
            assert spotter.feed(QUIET) is None
        assert fed == []  # ten seconds of quiet: the model saw none of it
        spotter.feed(TALK)
        assert len(fed) == 3 * (keywords.BEFORE_FRAMES + 1)  # the half second before, then the loud frame, to each stream
        fed.clear()
        for _ in range(49):
            spotter.feed(QUIET)  # short quiet inside talk still goes in: a phrase is reported after it ended
        assert len(fed) == 3 * 49
        fed.clear()
        for _ in range(200):
            spotter.feed(QUIET)
        assert len(fed) <= 3 * 2  # then she stops running it
    finally:
        Stream.accept_waveform = original


def test_the_install_command_puts_the_model_in_her_data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    from abel_voice import __main__ as program

    data = archive(good())
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(keywords, "download", lambda fetch=None: data)
    monkeypatch.setattr(keywords, "ARCHIVE_SHA256", "0" * 64)
    assert program.install_keywords() == 1 and "hash" in capsys.readouterr().err  # not the pinned file: nothing installed
    assert not (tmp_path / "abel" / "voice" / "keywords").exists()
    monkeypatch.setattr(keywords, "unpack", lambda archive, folder, sha256=hashlib.sha256(data).hexdigest(), real=keywords.unpack: real(archive, folder, sha256))
    assert program.install_keywords() == 0 and "Abel, appear" in capsys.readouterr().out
    assert installed(tmp_path / "abel" / "voice" / "keywords")


class Finds:
    def __init__(self, at: dict[int, str]) -> None:
        self.at, self.n = at, 0

    def feed(self, frame):
        self.n += 1
        return self.at.get(self.n)


def test_trying_it_out_says_for_each_stretch_of_talk_what_was_found() -> None:
    stretch = [TALK] * 20 + [QUIET] * 60  # talk, then over a second of quiet
    said: list[str] = []
    counts = keywords.try_out(stretch * 3 + [QUIET] * 100, Finds({10: "listen"}), Finds({10: "listen", 90: "appear"}), said.append)
    assert counts == {"found": 1, "loose": 1, "nothing": 1}  # the quiet at the end is no stretch
    assert said == ['  heard: "Abel, listen"', '  not heard ("Abel, appear" only with a much more sensitive setting)', "  talk, but none of her phrases"]


def test_sound_under_the_sensitivity_level_never_reaches_the_model(tmp_path) -> None:
    from abel_voice.keywords import KeywordsError, Spotter

    spotter = Spotter(tmp_path)  # no model here: running it would fail
    leak = [0.02] * 320
    with pytest.raises(KeywordsError):
        spotter.feed(leak)  # at the usual level this is loud enough to wake the model
    spotter = Spotter(tmp_path)
    spotter.hears_from(0.05)
    assert all(spotter.feed(leak) is None for _ in range(100))
    spotter.hears_from(None)
    with pytest.raises(KeywordsError):
        spotter.feed(leak)


def test_a_quiet_microphone_is_followed_so_its_talk_wakes_the_model_and_is_made_louder(tmp_path: Path) -> None:
    from abel_voice import keywords

    spotter = keywords.Spotter(tmp_path)
    assert spotter.gain == 1.0 and keywords.LOUD <= 0.004  # a voice at 0.01 is talk, not the room
    for _ in range(200):
        spotter._follow(0.002)  # the room: learnt nothing from it
    assert spotter.gain == 1.0
    for _ in range(200):
        spotter._follow(0.016)
    assert spotter.gain == pytest.approx(keywords.GAIN_TO / 0.016, rel=0.05)
    for _ in range(400):
        spotter._follow(0.0045)
    assert spotter.gain == keywords.GAIN_AT_MOST  # never more than this
    for _ in range(400):
        spotter._follow(0.3)
    assert spotter.gain == 1.0  # a loud microphone is left as it is
    assert keywords.OWN["disappear"] == keywords.OWN["listen"]  # the two that were found least often
