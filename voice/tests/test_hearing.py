"""Tests for finding speech in microphone samples, and text made speakable."""

from __future__ import annotations

import numpy as np
import pytest

from abel_voice.hearing import FRAME, MAX_SPOKEN_CHARS, RATE, Listener, level, speakable


def frames(seconds: float, loud: float, seed: int = 0) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    count = int(seconds * RATE / FRAME)
    return [(rng.standard_normal(FRAME) * loud).astype(np.float32) for _ in range(count)]


def run(listener: Listener, *parts: list[np.ndarray]) -> tuple[str | None, float]:
    fed = 0
    for part in parts:
        for frame in part:
            fed += 1
            result = listener.feed(frame)
            if result is not None:
                return result, fed * FRAME / RATE
    return None, fed * FRAME / RATE


def test_level_is_the_loudness_of_a_frame() -> None:
    assert level(np.zeros(FRAME, dtype=np.float32)) == 0.0
    assert level(np.full(FRAME, 0.5, dtype=np.float32)) == pytest.approx(0.5)
    assert level(np.zeros(0, dtype=np.float32)) == 0.0


def test_an_utterance_ends_after_a_pause() -> None:
    listener = Listener(end_silence_s=1.0)
    result, at = run(listener, frames(0.5, 0.002), frames(2.0, 0.2), frames(3.0, 0.002))
    assert result == "done" and 3.4 < at < 3.7  # half a second of room, two of speech, one of pause
    audio = listener.audio()
    assert audio.dtype == np.float32 and 2.9 * RATE < len(audio) < 3.5 * RATE  # the speech with its edges, not the wait


def test_a_short_pause_inside_a_sentence_does_not_end_it() -> None:
    listener = Listener(end_silence_s=1.0)
    result, at = run(listener, frames(1.0, 0.2), frames(0.6, 0.002), frames(1.0, 0.2), frames(2.0, 0.002))
    assert result == "done" and at > 3.5


def test_silence_alone_is_given_up_on() -> None:
    result, at = run(Listener(give_up_s=3.0), frames(10.0, 0.002))
    assert result == "nothing" and 2.9 < at < 3.2
    result, _ = run(Listener(give_up_s=None), frames(10.0, 0.002))
    assert result is None  # wake mode: it waits for as long as it takes


def test_a_click_is_not_an_utterance() -> None:
    result, _ = run(Listener(end_silence_s=0.5), frames(0.3, 0.002), frames(0.1, 0.5), frames(2.0, 0.002))
    assert result == "nothing"


def test_talking_on_and_on_is_cut_off() -> None:
    result, at = run(Listener(max_s=5.0), frames(20.0, 0.2))
    assert result == "done" and 4.9 < at < 5.4


def test_speech_is_judged_against_the_room() -> None:
    noisy = Listener(end_silence_s=0.8, max_s=4.0)
    result, at = run(noisy, frames(10.0, 0.03))  # a fan: at first it sounds like someone who never pauses
    assert result == "done" and 3.9 < at < 4.3
    noisy.reset()
    assert run(noisy, frames(6.0, 0.03))[0] == "nothing"  # now it is the room: no utterance starts
    noisy.reset()
    result, _ = run(noisy, frames(1.0, 0.03), frames(1.5, 0.4), frames(2.0, 0.03))
    assert result == "done"  # and a voice well over the fan is still heard, and still ends


def test_reset_starts_over() -> None:
    listener = Listener(end_silence_s=0.5)
    run(listener, frames(1.0, 0.2), frames(1.0, 0.002))
    listener.reset()
    assert len(listener.audio()) == 0
    assert run(listener, frames(1.0, 0.2), frames(1.0, 0.002))[0] == "done"


# --- speakable text ------------------------------------------------------------------------------


def test_markup_code_and_links_are_not_read_out() -> None:
    said = speakable("**Splendid**, sir: the `root` disk has 584 GB free.\n- see https://example.org/a/b?c=d\n```\nls -la\n```")
    assert said == "Splendid, sir: the root disk has 584 GB free. see a link (code, shown in the chat)"
    assert "path, shown in the chat" in speakable("It is at ~/.config/hypr/hyprland.lua and ~/.config/hypr/macshell.lua, sir.")
    assert speakable("Use read slash write mode") == "Use read slash write mode"
    assert speakable("and/or") == "and slash or"


def test_a_long_answer_is_cut_at_a_sentence() -> None:
    said = speakable("This is a sentence. " * 100)
    assert len(said) <= MAX_SPOKEN_CHARS + 30 and said.endswith("sentence. The rest is in the chat.")
    assert speakable("") == "" and speakable("   \n ") == ""


def test_her_name_is_said_as_a_word_not_spelled_out() -> None:
    assert speakable("ABEL is here.") == "Abel is here."


# --- the meter and the sensitivity mark -----------------------------------------------------------


def test_the_meter_runs_from_silence_to_loud_and_back_again() -> None:
    from abel_voice.hearing import loudness_of, shown

    assert shown(0.0) == 0.0 and shown(0.0005) == 0.0 and shown(1.0) == 1.0
    assert 0.3 < shown(0.02) < shown(0.1) < 0.9  # louder is further along
    for mark in (0.05, 0.3, 0.5, 0.95):
        assert shown(loudness_of(mark)) == pytest.approx(mark)


def test_sound_below_the_sensitivity_mark_is_not_speech() -> None:
    from abel_voice.hearing import loudness_of

    leak = frames(8.0, 0.02)  # headphones heard by the microphone: loud enough to count when the room is learnt
    assert run(Listener(), frames(0.5, 0.001), leak)[0] is None  # taken for someone speaking
    mark = 0.6
    assert loudness_of(mark) > 0.03
    assert run(Listener(sensitivity=mark), frames(0.5, 0.001), leak)[0] == "nothing"
    result, _ = run(Listener(sensitivity=mark), frames(0.5, 0.02), frames(1.0, 0.15), frames(2.0, 0.02))
    assert result == "done"  # a voice above the mark is heard, and the leak after it counts as the pause


def test_the_sensitivity_setting_is_nothing_or_a_mark_on_the_meter() -> None:
    from abel_voice.hearing import sensitivity

    assert sensitivity(0) == 0.0 and sensitivity(0.4) == 0.4
    for bad in (True, "0.4", None, -0.1, 0.99, 2):
        with pytest.raises(ValueError):
            sensitivity(bad)


def test_the_bars_measure_how_far_a_voice_stands_out_not_how_loud_the_microphone_is() -> None:
    from abel_voice.hearing import Strength

    for floor in (0.006, 0.05):  # a quiet microphone and a loud one
        strength = Strength()
        assert strength.of(floor, floor) == 0.0 and strength.of(floor / 2, floor) == 0.0
        faint, ordinary, full = (strength.of(floor * times, floor) for times in (1.2, 2.0, 4.0))
        assert 0.2 < faint < ordinary < full == 1.0
    strength = Strength()
    assert strength.of(0.6, 0.006) == 1.0  # a shout
    assert strength.of(0.024, 0.006) < 0.5  # sets the measure for a moment
    for _ in range(300):
        strength.of(0.007, 0.006)
    assert strength.of(0.024, 0.006) == 1.0  # and is forgotten


def test_once_someone_speaks_the_soft_ends_of_their_words_still_count() -> None:
    from abel_voice.hearing import FRAME, Listener, loudness_of

    def tone(loud: float, seconds: float) -> list[np.ndarray]:
        return [np.full(FRAME, loud, dtype=np.float32) for _ in range(int(seconds * 50))]

    floor = loudness_of(0.5)
    listener = Listener(sensitivity=0.5)
    soft = tone(floor * 0.8, 2.0)
    assert all(listener.feed(frame) is None for frame in soft) and not listener.started  # soft alone starts nothing
    for frame in tone(floor * 2, 0.3):
        listener.feed(frame)
    assert listener.started
    assert all(listener.feed(frame) is None for frame in soft)  # it goes on, where it would have ended after 1.2 s
    assert listener.loudest == pytest.approx(floor * 2)
