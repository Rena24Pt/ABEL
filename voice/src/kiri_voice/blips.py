"""Blips: instead of a spoken voice, a short soft sound for the letters of what she says, in step
with the text appearing in her chat box (the way characters "talk" in some games).

All of it is arithmetic: the timing rule (the pace is handed to the avatar with the answer, and
it types the text out at that pace) and the sound itself, built from numbers. Nothing here plays
anything.

**Timing.** Every character of the text takes one slot of ``slot_ms`` milliseconds, so character
``i`` appears at ``i * slot_ms``. The slot is 42 ms for short texts and shrinks for long ones, so
that even a long answer is out in about nine seconds. A blip sounds on a letter or a digit, never
on a space or punctuation, and never sooner than 60 ms after the last one.

**Sound.** A blip is about 45 ms: a soft tone with one overtone and a little radio hiss, faded in
and out so that it does not click. Its pitch moves a little from letter to letter (by the letter,
so the same word always sounds the same) and rises at the end of a question. The whole thing is
kept well below full scale: it is meant to be heard, not noticed.
"""

from __future__ import annotations

import numpy as np

RATE = 22050
SLOT_MAX_MS = 42.0
SLOT_MIN_MS = 5.0
WHOLE_TEXT_MS = 9000.0  # a long text is revealed in about this long
BLIP_GAP_MS = 60.0
BLIP_MS = 45.0
PEAK = 0.35  # of full scale, before the playback volume


def slot_ms(text: str) -> float:
    """How long each character takes to appear, in milliseconds."""
    count = max(1, len(text))
    return float(min(SLOT_MAX_MS, max(SLOT_MIN_MS, WHOLE_TEXT_MS / count)))


def blip_times(text: str) -> list[tuple[float, str]]:
    """(when in ms, for which character) for every blip of this text."""
    slot = slot_ms(text)
    times: list[tuple[float, str]] = []
    last = -BLIP_GAP_MS
    for index, char in enumerate(text):
        at = index * slot
        if char.isalnum() and at - last >= BLIP_GAP_MS:
            times.append((at, char))
            last = at
    return times


def _pitch_of(char: str, base: float) -> float:
    """A blip's pitch: the base, moved by up to about three semitones depending on the letter."""
    steps = ord(char.lower()) % 7 - 3  # -3 .. 3, the same for the same letter every time
    return base * 2 ** (steps / 12)


def _blip(pitch: float, rng: np.random.Generator) -> np.ndarray:
    n = int(RATE * BLIP_MS / 1000)
    t = np.arange(n) / RATE
    tone = np.sin(2 * np.pi * pitch * t) + 0.35 * np.sin(2 * np.pi * pitch * 2 * t)
    hiss = rng.standard_normal(n)
    hiss = np.convolve(hiss, np.ones(4) / 4, mode="same")  # a little duller than white noise
    envelope = np.minimum(1.0, t / 0.006) * np.exp(-t / 0.018)  # quick, soft start; fades by itself
    wave = (tone + 0.18 * hiss) * envelope
    return wave / max(1e-9, float(np.max(np.abs(wave))))


def render(text: str, pitch: float = 300.0, seed: int = 7) -> np.ndarray:
    """The blips for this text as sound: 16-bit samples at ``RATE`` Hz, one channel."""
    times = blip_times(text)
    if not times:
        return np.zeros(0, dtype=np.int16)
    length = int(RATE * (times[-1][0] + BLIP_MS + 30) / 1000)
    out = np.zeros(length, dtype=np.float64)
    rng = np.random.default_rng(seed)
    question_from = text.rstrip().endswith("?") and max(0, len(times) - 4)
    for number, (at, char) in enumerate(times):
        tone = _pitch_of(char, pitch)
        if question_from is not False and number >= question_from:
            tone *= 1.0 + 0.06 * (number - question_from + 1)  # a question rises at its end
        blip = _blip(tone, rng)
        start = int(RATE * at / 1000)
        out[start : start + len(blip)] += blip[: max(0, length - start)]
    out = np.clip(out, -1.0, 1.0) * PEAK
    return (out * 32767).astype(np.int16)
