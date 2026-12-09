"""Finding speech in a stream of microphone samples, and a spoken wake phrase in a transcript.

Nothing here touches a microphone or a model: it is arithmetic on numbers and text, so all of it
is covered by tests.

- ``Listener`` is fed 20 ms frames (16 kHz, mono, floats from -1 to 1). It learns how loud the
  room is, notices when someone starts to speak, and says when they have stopped (a pause of
  ``end_silence_s``), or when the utterance has reached its longest allowed length.
- ``after_wake`` looks for the wake phrase at the start of what was heard and returns the rest.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

RATE = 16000
FRAME = 320  # 20 ms
MIN_LEVEL = 0.010  # quieter than this is never speech
OVER_NOISE = 3.0  # speech is this many times louder than the room
MIN_SPEECH_S = 0.25  # shorter bursts are a click or a cough


def level(frame: np.ndarray) -> float:
    """How loud a frame is: the root mean square of its samples."""
    return float(np.sqrt(np.mean(np.square(frame, dtype=np.float64)))) if len(frame) else 0.0


@dataclass
class Listener:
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
        loud = level(frame)
        speaking = loud > max(MIN_LEVEL, self.noise * OVER_NOISE)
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

    def audio(self) -> np.ndarray:
        return np.concatenate(self.frames).astype(np.float32) if self.frames else np.zeros(0, dtype=np.float32)

    def reset(self) -> None:
        self.frames, self._speech_frames, self._quiet_frames, self._started, self._heard = [], 0, 0, False, 0
        self._loudness = 0.0  # what was learnt about the room (noise) is kept


# --- the wake phrase ---------------------------------------------------------------------------

# What a speech recogniser makes of "Mr. Kiri": the name is not a word it knows.
_NAMES = ("kiri", "kiry", "kirie", "keery", "keeri", "kiddy", "kitty", "curie", "kerry", "kiri's", "kirri", "cary", "carey", "kiwi")
_WAKE_RE = re.compile(
    r"^\s*(?:hey|hi|hello|ok|okay)?[\s,]*(?:mister|mr\.?|mr)[\s,]*(" + "|".join(re.escape(n) for n in _NAMES) + r")\b[\s,.!?:;-]*",
    re.IGNORECASE,
)


def after_wake(heard: str) -> str | None:
    """If what was heard starts with "Mr. Kiri" (as a recogniser might spell it), the rest of it
    (possibly empty: only the name was said). None when it does not start with the name.

    "Mister" is required: the bare name alone is too close to ordinary words to wake her by."""
    match = _WAKE_RE.match(heard)
    if match is None:
        return None
    return heard[match.end() :].strip()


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
