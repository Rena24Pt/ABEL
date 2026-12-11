"""Her spoken commands: three short phrases found in the microphone's sound by a small keyword
model, with no speech recogniser and no language model involved.

- "Abel, appear" shows her, "Abel, disappear" hides her, "Abel, listen" makes her listen for a
  request (as the talk key does).
- The phrases are two words on purpose. Measured on synthetic voices, her bare name fired on
  "table", "cable" and "label", and "appear" on "a pair"; the two-word phrases were found about
  nine times in ten and almost never by mistake.
- The model (sherpa-onnx keyword spotting, English, about 14 MB on disk) is not shipped: ``abel-voice
  install keywords`` downloads it, checks it against a pinned hash and unpacks only the files named
  here. Nothing that is heard is kept: sound goes into the model and a word, or nothing, comes out.

The rules (which phrase means what, how often she may act, what is unpacked) are plain functions;
``Spotter`` is the only part that touches the model.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path

RATE = 16000

# Each phrase in the model's own word pieces (from its ``bpe.model``; worked out once, so that
# the tokeniser is not needed at run time).
PHRASES: dict[str, str] = {
    "appear": "▁A B EL ▁APP E AR",
    "disappear": "▁A B EL ▁DIS A P PE AR",
    "listen": "▁A B EL ▁LI S T EN",
}
SAID = {"appear": "Abel, appear", "disappear": "Abel, disappear", "listen": "Abel, listen"}
BOOST, THRESHOLD = 1.5, 0.15  # how much a phrase is favoured, and how sure the model must be (0 to 1)
# "Abel, listen" is the one the owner's own voice was heard least reliably on, so it is favoured more.
# Measured on the synthetic clips, this setting found the same phrases and fired on the same few look-alikes.
OWN = {"listen": (2.0, 0.10), "disappear": (2.0, 0.10)}
LOOSE = (3.0, 0.05)  # a far more sensitive setting, only for `abel-voice try`: "would a looser setting have found it?"
SETTLE_S = 1.0  # quiet for this long after talk: the model starts afresh
# A frame at least this loud (root mean square) counts as talk. Measured on a quiet microphone (a
# voice whose loudest moments reach 0.03): at 0.010 most of a phrase was under it and none was found.
LOUD = 0.004
# A quiet voice is made louder before the model hears it, up to this many times, towards this loudness
# (measured: found somewhat more often; the model was trained on louder speech).
GAIN_TO, GAIN_AT_MOST = 0.08, 10.0
BEFORE_FRAMES = 25  # half a second of sound kept from before the first loud frame
PAUSE_S = 2.0  # at most one command in this time: an echo or a repeat does not act twice

MODEL = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
ARCHIVE_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{MODEL}.tar.bz2"
ARCHIVE_SHA256 = "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
MAX_ARCHIVE_BYTES = 40 * 1024 * 1024
ENCODER, DECODER, JOINER, TOKENS = (
    "encoder-epoch-12-avg-2-chunk-16-left-64.onnx",
    "decoder-epoch-12-avg-2-chunk-16-left-64.onnx",
    "joiner-epoch-12-avg-2-chunk-16-left-64.onnx",
    "tokens.txt",
)
FILES = (ENCODER, DECODER, JOINER, TOKENS)
MAX_FILE_BYTES = 32 * 1024 * 1024


class KeywordsError(Exception):
    pass


# --- the rules -------------------------------------------------------------------------------------


def keyword_line(word: str, boost: float | None = None, threshold: float | None = None) -> str:
    """One phrase as the model's keywords format: pieces, then ``:boost`` and ``#threshold``. Without
    numbers, the phrase's own setting (``OWN``) or the general one."""
    own = OWN.get(word, (BOOST, THRESHOLD))
    return f"{PHRASES[word]} :{own[0] if boost is None else boost} #{own[1] if threshold is None else threshold}"


def word_of(result: str) -> str | None:
    """Which command a result of the model is ("ABEL APPEAR" -> "appear"); None for anything else."""
    said = "".join(ch for ch in result.upper() if ch.isalpha())
    for word, pieces in PHRASES.items():
        if said == "".join(ch for ch in pieces if ch.isalpha()):
            return word
    return None


def chosen(words: Iterable[str | None]) -> str | None:
    """Of what was found at the same moment, the one she acts on. Hiding wins: if in doubt she goes away."""
    found = {w for w in words if w in PHRASES}
    return next((w for w in ("disappear", "appear", "listen") if w in found), None)


class Pause:
    """At most one command every ``seconds``."""

    def __init__(self, seconds: float = PAUSE_S) -> None:
        self.seconds, self._last = seconds, None

    def may(self, now: float) -> bool:
        if self._last is not None and now - self._last < self.seconds:
            return False
        self._last = now
        return True


class Settled:
    """Says when the model's memory of the sound should be cleared: once, after ``seconds`` of quiet
    that follow something loud. Measured: on one endless stream the model finds a phrase far less
    often when other talk came shortly before it; cleared after a second of quiet it finds it as
    well as on a fresh stream. Not sooner: it reports a phrase up to 0.7 s after it ended."""

    def __init__(self, seconds: float = SETTLE_S, frame_s: float = 0.02, loud: float = LOUD) -> None:
        self.frames, self.loud = max(1, round(seconds / frame_s)), loud
        self._quiet, self._heard = 0, False

    def clear_now(self, level: float) -> bool:
        if level >= self.loud:
            self._quiet, self._heard = 0, True
            return False
        self._quiet += 1
        if self._heard and self._quiet >= self.frames:
            self._heard = False
            return True
        return False


# --- the model's files ----------------------------------------------------------------------------


def installed(folder: Path) -> bool:
    return all((folder / name).is_file() for name in FILES)


def unpack(archive: bytes, folder: Path, sha256: str = ARCHIVE_SHA256, *, model: str = MODEL, files: tuple[str, ...] = FILES,
           most: int = MAX_FILE_BYTES, what: str = "keyword model") -> None:  # fmt: skip
    """Check the downloaded archive against the pinned hash, then write only the files named above,
    under their plain names. Nothing else in the archive is touched, whatever its path says."""
    if hashlib.sha256(archive).hexdigest() != sha256:
        raise KeywordsError(f"The downloaded {what} is not the file that was expected (its hash differs). Nothing was installed.")
    wanted = {f"{model}/{name}": name for name in files}
    found: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:bz2") as tar:
            for member in tar:
                name = wanted.get(member.name)
                if name is None or not member.isfile() or member.size > most:
                    continue
                source = tar.extractfile(member)
                if source is not None:
                    found[name] = source.read(most + 1)[:most]
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise KeywordsError(f"The {what} archive cannot be read: {exc}") from exc
    if set(found) != set(files):
        raise KeywordsError(f"The {what} archive does not hold the files that were expected.")
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in found.items():
        (folder / name).write_bytes(data)


def download(fetch: Callable[[str], bytes] | None = None, *, url: str = ARCHIVE_URL, most: int = MAX_ARCHIVE_BYTES, what: str = "keyword model") -> bytes:
    """The archive's bytes, from the one fixed address."""
    if fetch is not None:
        return fetch(url)
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "abel-voice"})
    try:
        with urllib.request.urlopen(request, timeout=300) as answer:  # noqa: S310  (a fixed https address)
            data = answer.read(most + 1)
    except OSError as exc:
        raise KeywordsError(f"The {what} could not be downloaded: {exc}") from exc
    if len(data) > most:
        raise KeywordsError(f"The {what} download is larger than expected. Nothing was installed.")
    return data


# --- the model -------------------------------------------------------------------------------------


def _level(samples) -> float:
    count = len(samples)
    return (sum(float(x) * float(x) for x in samples) / count) ** 0.5 if count else 0.0


class Spotter:
    """Sound in, a command word (or None) out. The model is loaded on the first sound; each phrase
    has a stream of its own, because finding one phrase resets a stream and would swallow another."""

    def __init__(self, folder: Path, boost: float | None = None, threshold: float | None = None) -> None:
        self.folder, self.boost, self.threshold = folder, boost, threshold
        self._engine = None
        self._streams: list = []
        self._settled = Settled()
        self.gain = 1.0  # how many times louder the model gets the sound: follows the voice, see ``_follow``
        self._voice: float | None = None  # how loud talk has been lately
        self._awake = False  # the model is only run from the first loud sound until it is quiet again
        self._before: deque = deque(maxlen=BEFORE_FRAMES)

    def _load(self) -> None:
        if not installed(self.folder):
            raise KeywordsError(f"The keyword model is not installed in {self.folder}. Install it with:  abel-voice install keywords")
        import sherpa_onnx  # here: importing it is what costs the memory

        words = list(PHRASES)
        # The model wants a file (the other phrases are added per stream). One per setting, so that two
        # spotters with different settings (``abel-voice try``) never read each other's.
        first = self.folder / f"keywords-{self.boost}-{self.threshold}.txt"
        first.write_text(keyword_line(words[0], self.boost, self.threshold) + "\n", encoding="utf-8")
        self._engine = sherpa_onnx.KeywordSpotter(
            tokens=str(self.folder / TOKENS), encoder=str(self.folder / ENCODER), decoder=str(self.folder / DECODER),
            joiner=str(self.folder / JOINER), keywords_file=str(first), num_threads=1, provider="cpu",
        )  # fmt: skip
        self._streams = [self._engine.create_stream()] + [self._engine.create_stream(keyword_line(w, self.boost, self.threshold)) for w in words[1:]]

    def _follow(self, loud: float) -> None:
        """Learn how loud this microphone's talk is, slowly and from the loud frames only."""
        if loud < self._settled.loud:
            return
        self._voice = loud if self._voice is None else 0.97 * self._voice + 0.03 * loud
        self.gain = min(GAIN_AT_MOST, max(1.0, GAIN_TO / self._voice))

    def feed(self, samples) -> str | None:
        """Give it the next piece of sound (floats, 16 kHz). The command that was just completed, if any.

        While the room is quiet the model is not run at all: the last half second is kept aside, and
        when something loud comes that half second goes in first, so the start of a phrase is not lost."""
        loud = _level(samples)
        self._follow(loud)
        if self._settled.clear_now(loud):
            self.reset()
            self._awake = False
        if not self._awake:
            if loud < self._settled.loud:
                self._before.append(samples)
                return None
            self._awake = True
            pieces = [*self._before, samples]
            self._before.clear()
        else:
            pieces = [samples]
        if self._engine is None:
            self._load()
        heard: list[str | None] = []
        for piece in pieces:
            for stream in self._streams:
                stream.accept_waveform(RATE, piece * self.gain if self.gain != 1.0 else piece)
                while self._engine.is_ready(stream):
                    self._engine.decode_stream(stream)
                    result = self._engine.get_result(stream)
                    if result:
                        heard.append(word_of(result))
                        self._engine.reset_stream(stream)
        word = chosen(heard)
        if word is not None:
            self.reset()
        return word

    def hears_from(self, loud: float | None) -> None:
        """Sound quieter than this is not listened to at all (None: the usual level). This is the
        microphone sensitivity setting: headphones leaking into the microphone stay below it."""
        self._settled.loud = LOUD if loud is None else float(loud)

    def reset(self) -> None:
        """Forget the sound so far (she spoke herself, or a command was just taken)."""
        self._before.clear()
        if self._engine is not None:
            for stream in self._streams:
                self._engine.reset_stream(stream)


# --- trying it out -------------------------------------------------------------------------------


def try_out(frames: Iterable, normal, loose, tell: Callable[[str], None]) -> dict[str, int]:
    """``abel-voice try``: listen for a while and say, for every stretch of talk, what was found: with
    her usual setting, only with a far more sensitive one, or not at all. Nothing is recorded; the
    counts are returned. ``normal`` and ``loose`` are two spotters fed the same sound."""
    counts = {"found": 0, "loose": 0, "nothing": 0}
    settled = Settled()
    talking, found, nearly = False, None, None
    for frame in frames:
        loud = _level(frame)
        ended = settled.clear_now(loud)
        talking = talking or loud >= settled.loud
        found = normal.feed(frame) or found
        nearly = loose.feed(frame) or nearly
        if ended and talking:
            if found:
                counts["found"] += 1
                tell(f'  heard: "{SAID[found]}"')
            elif nearly:
                counts["loose"] += 1
                tell(f'  not heard ("{SAID[nearly]}" only with a much more sensitive setting)')
            else:
                counts["nothing"] += 1
                tell("  talk, but none of her phrases")
            talking, found, nearly = False, None, None
    return counts
