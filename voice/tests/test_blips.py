"""Tests for the blips: their timing rule and the sound built from it."""

from __future__ import annotations

import numpy as np
import pytest

from kiri_voice.blips import BLIP_GAP_MS, PEAK, RATE, SLOT_MAX_MS, SLOT_MIN_MS, WHOLE_TEXT_MS, blip_times, render, slot_ms


def test_short_texts_appear_at_an_easy_pace_and_long_ones_faster() -> None:
    assert slot_ms("Hello, sir.") == SLOT_MAX_MS and slot_ms("") == SLOT_MAX_MS
    long = "word " * 200  # 1000 characters
    assert slot_ms(long) == pytest.approx(WHOLE_TEXT_MS / 1000)
    assert slot_ms("x" * 100_000) == SLOT_MIN_MS
    for text in ["Hi.", long, "x" * 5000]:
        assert len(text) * slot_ms(text) <= max(WHOLE_TEXT_MS, len(text) * SLOT_MIN_MS) + 1


def test_the_pace_for_some_lengths() -> None:
    # The avatar does not work this out itself: the core passes it the pace with the answer.
    assert slot_ms("x" * 10) == 42.0
    assert slot_ms("x" * 300) == pytest.approx(30.0)
    assert slot_ms("x" * 900) == pytest.approx(10.0)
    assert slot_ms("x" * 3000) == 5.0


def test_blips_fall_on_letters_and_are_never_too_close() -> None:
    times = blip_times("Hi there, sir!")
    assert [char for _, char in times] == list("Hteesr") or all(char.isalnum() for _, char in times)
    assert all(char.isalnum() for _, char in times)
    gaps = [b[0] - a[0] for a, b in zip(times, times[1:])]
    assert all(gap >= BLIP_GAP_MS for gap in gaps)
    assert blip_times("... !!! ???   ") == [] and blip_times("") == []
    fast = blip_times("x" * 3000)  # typed out very fast: still at most one blip every 60 ms
    assert all(b[0] - a[0] >= BLIP_GAP_MS for a, b in zip(fast, fast[1:]))
    assert fast[-1][0] <= 3000 * SLOT_MIN_MS


def test_the_sound_lasts_as_long_as_the_text_takes_and_is_quiet() -> None:
    text = "Good evening, sir. What's on tonight's program?"
    sound = render(text)
    assert sound.dtype == np.int16
    seconds = len(sound) / RATE
    assert abs(seconds - len(text) * slot_ms(text) / 1000) < 0.2
    assert 0.1 * 32767 < np.max(np.abs(sound)) <= PEAK * 32767 + 1  # audible, and well below full scale
    assert len(render("... ?")) == 0 and len(render("")) == 0


def test_there_is_silence_between_blips_and_no_click_at_their_edges() -> None:
    sound = render("a          b").astype(float) / 32767
    first_end = int(RATE * 0.045)
    gap = sound[first_end + int(RATE * 0.05) : int(RATE * 0.4)]
    assert np.max(np.abs(gap)) < 0.02  # the long space is quiet
    assert abs(sound[0]) < 0.02 and abs(sound[-1]) < 0.02  # starts and ends at rest


def test_the_same_text_always_sounds_the_same_and_a_question_rises() -> None:
    assert np.array_equal(render("Consider it done, sir."), render("Consider it done, sir."))
    assert not np.array_equal(render("aaaa aaaa"), render("eeee eeee"))  # letters differ in pitch

    def last_pitch(text: str) -> float:
        sound = render(text).astype(float)
        tail = sound[-int(RATE * 0.07) :]
        spectrum = np.abs(np.fft.rfft(tail * np.hanning(len(tail))))
        return float(np.argmax(spectrum[5:]) + 5) * RATE / len(tail)

    assert last_pitch("is it done?") > last_pitch("is it done.") * 1.1


def test_the_pitch_setting_moves_the_whole_voice() -> None:
    def main_pitch(sound: np.ndarray) -> float:
        spectrum = np.abs(np.fft.rfft(sound.astype(float)))
        return float(np.argmax(spectrum[20:]) + 20) * RATE / len(sound)

    assert main_pitch(render("mmmm mmmm mmmm", pitch=500.0)) > main_pitch(render("mmmm mmmm mmmm", pitch=250.0)) * 1.6
