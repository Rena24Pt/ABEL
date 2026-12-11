"""Finding speech in a stream of microphone samples, and making text speakable.

Nothing here touches a microphone or a model: it is arithmetic on numbers and text, so all of it
is covered by tests.

- ``Listener`` is fed 20 ms frames (16 kHz, mono, floats from -1 to 1). It learns how loud the
  room is, notices when someone starts to speak, and says when they have stopped (a pause of
  ``end_silence_s``), or when the utterance has reached its longest allowed length.
- ``shown`` and ``loudness_of`` turn a loudness into a place on a meter (0 to 1) and back. The
  microphone sensitivity setting is such a place: sound below it is not speech.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

RATE = 16000
FRAME = 320  # 20 ms
MIN_LEVEL = 0.006  # quieter than this is never speech
OVER_NOISE = 2.5  # speech is this many times louder than the room
KEEPS = 0.6  # once someone speaks, this share of the floor still counts: the soft ends of words belong to them
FULL_DB = 12.0  # a voice this far over the floor fills the bars; a louder one sets the measure for a while
MIN_SPEECH_S = 0.25  # shorter bursts are a click or a cough
# The two ends of the meter, in decibels below the loudest a microphone can give: under the first nothing
# shows, the second is full. A quiet room is then near the left end, and speech in the middle and above it.
QUIET_DB, LOUD_DB = -50.0, 0.0
SENSITIVITY_HIGH = 0.95  # the highest the sensitivity mark may be put (0 means: learn the room)


def level(frame: np.ndarray) -> float:
    """How loud a frame is: the root mean square of its samples."""
    return float(np.sqrt(np.mean(np.square(frame, dtype=np.float64)))) if len(frame) else 0.0


def shown(loud: float) -> float:
    """A loudness as a place on the meter, 0 to 1. Ears hear in ratios, so the meter does too: each
    step up is so many times louder, not so much more."""
    if loud <= 0.0:
        return 0.0
    return min(1.0, max(0.0, (20.0 * math.log10(loud) - QUIET_DB) / (LOUD_DB - QUIET_DB)))


@dataclass
class Strength:
    """How strongly a voice stands out, 0 to 1, for the bars of the listening pill: measured from
    the floor (what does not count as speech is 0) up to the loudest this speaker has been lately,
    so a quiet microphone moves the bars as much as a loud one."""

    top: float = FULL_DB  # decibels over the floor that fill the bars

    def of(self, loud: float, floor: float) -> float:
        if loud <= floor or floor <= 0.0:
            return 0.0
        over = 20.0 * math.log10(loud / floor)
        self.top = max(FULL_DB, over, self.top * 0.99)  # a shout is forgotten within a few seconds
        return round(0.2 + 0.8 * over / self.top, 3)


def loudness_of(mark: float) -> float:
    """The loudness a place on the meter stands for (the reverse of ``shown``)."""
    return 10.0 ** ((QUIET_DB + min(1.0, max(0.0, mark)) * (LOUD_DB - QUIET_DB)) / 20.0)


def sensitivity(value: object) -> float:
    """The sensitivity setting, if this is one: 0 (learn the room), or a mark on the meter."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    if not 0 <= value <= SENSITIVITY_HIGH:
        raise ValueError("out of range")
    return float(value)


@dataclass
class Listener:
    sensitivity: float = 0.0  # 0: the room is learnt; otherwise a mark on the meter, and quieter sound is ignored
    last: float = 0.0  # how loud the newest frame was
    loudest: float = 0.0  # and the loudest so far
    end_silence_s: float = 1.2
    max_s: float = 30.0
    give_up_s: float | None = 6.0  # nothing said for this long: stop listening (None: wait for ever)
    noise: float = 0.004
    frames: list[np.ndarray] = field(default_factory=list)
    _speech_frames: int = 0
    _quiet_frames: int = 0
    _started: bool = False
    _heard: int = 0
    _loudness: float = 0.0  # summed over the utterance so far

    def feed(self, frame: np.ndarray) -> str | None:
        """Take one frame. Returns "done" when an utterance has ended, "nothing" when the wait for
        speech is over, None while it goes on."""
        loud = self.last = level(frame)
        speaking = loud > self.floor() * (KEEPS if self._started else 1.0)
        self.loudest = max(self.loudest, loud)
        self._heard += 1
        if not speaking:
            self.noise = 0.95 * self.noise + 0.05 * loud  # the room, learnt slowly from the quiet frames
        if not self._started:
            # Keep a little of what came just before the first word, so its start is not cut off.
            self.frames.append(frame)
            self.frames = self.frames[-15:]
            self._speech_frames = self._speech_frames + 1 if speaking else 0
            if self._speech_frames * FRAME / RATE >= 0.06:
                self._started = True
                self._speech_frames = 3
            elif self.give_up_s is not None and self._heard * FRAME / RATE >= self.give_up_s:
                return "nothing"
            return None
        self.frames.append(frame)
        self._loudness += loud
        if speaking:
            self._speech_frames += 1
            self._quiet_frames = 0
        else:
            self._quiet_frames += 1
        seconds = len(self.frames) * FRAME / RATE
        if seconds >= self.max_s:
            # Nobody talks this long without a pause: a fan, music, a call. From now on that is the
            # room, and speech has to be louder than it.
            self.noise = max(self.noise, self._loudness / len(self.frames))
            return "done"
        if self._quiet_frames * FRAME / RATE >= self.end_silence_s:
            return "done" if self._speech_frames * FRAME / RATE >= MIN_SPEECH_S else "nothing"
        return None

    @property
    def started(self) -> bool:
        """Someone has begun to speak (``frames`` then holds the utterance so far, with a little before it)."""
        return self._started

    def floor(self) -> float:
        """Sound has to be louder than this to count as speech."""
        if self.sensitivity > 0:
            return loudness_of(self.sensitivity)
        return max(MIN_LEVEL, self.noise * OVER_NOISE)

    def audio(self) -> np.ndarray:
        return np.concatenate(self.frames).astype(np.float32) if self.frames else np.zeros(0, dtype=np.float32)

    def reset(self) -> None:
        self.frames, self._speech_frames, self._quiet_frames, self._started, self._heard = [], 0, 0, False, 0
        self._loudness = 0.0  # what was learnt about the room (noise) is kept


# --- text to be spoken ---------------------------------------------------------------------------

MAX_SPOKEN_CHARS = 700


def speakable(text: str) -> str:
    """An answer as it should be said aloud: no markup, no code blocks, no long addresses; cut to a
    length worth listening to, at the end of a sentence."""
    text = re.sub(r"```.*?```", " (code, shown in the chat) ", text, flags=re.DOTALL)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"(?<=\w)/(?=\w)", " slash ", text) if text.count("/") <= 4 else re.sub(r"\S*/\S*/\S*", "a path, shown in the chat,", text)
    text = " ".join(text.split()).replace("ABEL", "Abel")  # her name is said as a word, not spelled out
    if len(text) > MAX_SPOKEN_CHARS:
        cut = text[:MAX_SPOKEN_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = (cut[: end + 1] if end > MAX_SPOKEN_CHARS // 3 else cut) + " The rest is in the chat."
    return text
