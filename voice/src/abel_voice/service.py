"""The voice service: listens when asked (or for her spoken commands), and says answers aloud.

It decides nothing. What it hears goes to ABEL's core as text (and from there into the chat
box, exactly as if it had been typed); what the core gives it to say, it says. One thing happens
at a time: while she speaks the microphone is not listened to, so she never hears herself.

``report(event, text)`` tells the core what is going on: ``listening``, ``quiet``, ``heard``
(with the text), ``speaking``, ``spoken``.

``levels(source)`` opens a line to the core for how loud the microphone is, as a place on a meter
(0 to 1), 25 times a second: while a request is being listened to (``talk``: what is below
the sensitivity mark is sent as 0, so the bars only move for speech), and while the settings
page shows its meter (``meter``: as it is). A level is a number; no sound leaves this program.
With a live-words recogniser (``live``, see live.py) the words made out so far go over the same
line while the user speaks: for the eyes only. What she is asked is what ``ears`` hears afterwards.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable

from abel_voice.hearing import KEEPS, Listener, Strength, level, loudness_of, shown, speakable
from abel_voice.keywords import Pause

IDLE_UNLOAD_S = 180.0  # models are dropped after this long without use
MAX_HEARD_CHARS = 1000
LEVEL_EVERY = 2  # frames per level sent: one every 40 ms
SEND_WORDS_EVERY_S = 0.2  # the words so far go out at most this often
METER_AT_MOST_S = 300.0  # the settings page's meter closes the microphone by itself after this long


class Voice:
    def __init__(self, *, ears, mouth, microphone: Callable[[], object], speaker, report: Callable[[str, str | None], None],
                 sound_file: Callable[[], object], speak: str = "spoken", wake_word: bool = False,
                 clock: Callable[[], float] = time.monotonic, blipper=None, reload: Callable[[], dict] | None = None,
                 spotter=None, overlay: Callable[[str], None] | None = None,
                 levels: Callable[[str], object] | None = None, sensitivity: float = 0.0, live=None) -> None:  # fmt: skip
        self.live = live  # makes out the words while the user speaks, for the pill; None: bars only
        self._levels = levels  # opens a line for loudness levels (see above); None: none are sent
        self._meter: threading.Event | None = None  # set to stop the meter that is running
        self._meter_since = 0.0  # when the meter was last asked for
        self.sensitivity = 0.0
        self.spotter = spotter  # finds her spoken commands in the sound; None: she has none
        self._overlay = overlay or (lambda action: None)  # asks the core to show or hide her
        self._reload = reload  # reads the settings file again and builds the parts that depend on it
        self.blipper = blipper  # with one, she "talks" in blips in step with the text instead of a voice
        self.ears, self.mouth, self.speaker = ears, mouth, speaker
        self._microphone, self._sound_file, self._report = microphone, sound_file, report
        self.speak_policy, self.wake_word, self.clock = speak, wake_word, clock
        self._lock = threading.Lock()
        self._listening: threading.Event | None = None  # set to stop the capture that is running
        self._speaking = False
        self._closed = False
        self._last_use = clock()
        self.hear_from(sensitivity)

    def hear_from(self, sensitivity: float) -> None:
        """Use this microphone sensitivity from now on: for requests and for her spoken commands."""
        self.sensitivity = float(sensitivity)
        if self.spotter is not None:
            self.spotter.hears_from(loudness_of(self.sensitivity) if self.sensitivity > 0 else None)

    # --- the settings changed ------------------------------------------------------------------

    def reload(self) -> bool:
        """Read the settings again and use them from the next thing she says or hears. Returns whether
        something only a restart can change was changed too (the wake word, the hearing model).
        Settings that cannot be read change nothing: the error is the caller's to report."""
        if self._reload is None:
            raise RuntimeError("this voice cannot read its settings again")
        new = self._reload()
        parts = (new["mouth"], new["speaker"], new["blipper"], new["speak"], new["microphone"])  # all there, or nothing changes
        with self._lock:
            self.mouth, self.speaker, self.blipper, self.speak_policy, self._microphone = parts
            if "words" in new:
                self.ears.words = tuple(new["words"])  # from the next thing she hears
        if "sensitivity" in new:
            self.hear_from(new["sensitivity"])
        if "live" in new:
            self.live = new["live"]
        return new.get("restart") is True

    # --- listening on request ------------------------------------------------------------------

    def listen(self, action: str = "toggle", by: str = "key") -> str:
        """Start or stop listening (push-to-talk). Returns what it is doing now. ``by`` says what
        started it: the user's key, or her name being heard (which anyone in the room can say)."""
        with self._lock:
            running = self._listening
            if running is not None:
                if action in ("stop", "toggle"):
                    running.set()  # the capture ends and what was said so far is used
                return "listening" if action == "start" else "stopping"
            if action == "stop" or self._speaking:
                return "speaking" if self._speaking else "idle"
            stop = threading.Event()
            self._listening = stop
        threading.Thread(target=self._capture_once, args=(stop,), kwargs={"by": by}, daemon=True).start()
        return "listening"

    def _capture_once(self, stop: threading.Event, give_up_s: float = 6.0, by: str = "key") -> None:
        text = ""
        try:
            self._tell("listening")
            listener = Listener(give_up_s=give_up_s, sensitivity=self.sensitivity)
            microphone = self._microphone()
            line = self._line("talk")
            result, peak, count, strength = None, 0.0, 0, Strength()
            words = _Words(self.live if line.open else None, self.clock)  # nobody to show them to: not worked out
            try:
                while not stop.is_set():
                    frame = microphone.read()
                    result = listener.feed(frame) if frame is not None else "nothing"
                    if result is not None:
                        break
                    if listener.started:
                        said = words.so_far(listener.frames)
                        if said is not None:
                            line.say(said)
                    peak, count = max(peak, listener.last), count + 1
                    if count >= LEVEL_EVERY:
                        # What is not speech is sent as nothing: the bars move for the user's voice only,
                        # and by how far it stands out, not by how loud this microphone happens to be.
                        line.send(strength.of(peak, listener.floor() * (KEEPS if listener.started else 1.0)))
                        peak, count = 0.0, 0
            finally:
                microphone.close()
                line.close()
            # Loudness only, for when "she did not hear me": where speech began and how loud it got.
            print(f"abel-voice: listened ({result or 'stopped'}): speech from {shown(listener.floor()):.0%} of the meter, loudest {shown(listener.loudest):.0%}", file=sys.stderr, flush=True)
            # Nothing was said: the recogniser is not even loaded for it.
            text = self.ears.hear(listener.audio())[:MAX_HEARD_CHARS] if result != "nothing" else ""
        except Exception:  # noqa: BLE001  (no microphone, no model: nothing was heard)
            text = ""
        finally:
            with self._lock:
                self._listening = None
            self._last_use = self.clock()
        self._tell("heard", text, by) if text else self._tell("quiet")

    # --- the meter on the settings page ----------------------------------------------------------

    def meter(self, action: str) -> str:
        """Start or stop sending the microphone's level for the settings page. Only loudness is
        worked out: nothing is recognised and nothing is kept. It ends by itself after a while, and
        when the core stops taking the levels."""
        with self._lock:
            running = self._meter
            if action == "stop":
                if running is not None:
                    running.set()
                self._meter = None
                return "stopped"
            self._meter_since = self.clock()  # asked for (again): it runs its full time from now
            if running is not None:
                return "metering"
            stop = threading.Event()
            self._meter = stop
        threading.Thread(target=self._meter_once, args=(stop,), daemon=True).start()
        return "metering"

    def _meter_once(self, stop: threading.Event) -> None:
        line = self._line("meter")
        try:
            microphone = self._microphone()
            try:
                peak, count = 0.0, 0
                while not stop.is_set() and line.open and self.clock() - self._meter_since < METER_AT_MOST_S:
                    frame = microphone.read()
                    if frame is None:
                        break
                    peak, count = max(peak, level(frame)), count + 1
                    if count >= LEVEL_EVERY:
                        line.send(shown(peak))
                        peak, count = 0.0, 0
            finally:
                microphone.close()
        except Exception:  # noqa: BLE001  (no microphone: the meter stays flat)
            pass
        finally:
            line.close()
            with self._lock:
                if self._meter is stop:
                    self._meter = None

    def _line(self, source: str):
        try:
            line = self._levels(source) if self._levels is not None else None
        except Exception:  # noqa: BLE001  (the core is not there: nobody to show a level to)
            line = None
        return _Line(line)

    # --- her spoken commands ---------------------------------------------------------------------

    def wake_loop(self) -> None:
        """Listen all the time for "Abel, appear", "Abel, disappear" and "Abel, listen" (run in a
        thread of its own; ends with ``close``). Only the keyword model hears this sound: nothing
        is transcribed and nothing is kept."""
        if self.spotter is None:
            return
        pause = Pause()
        while not self._closed:
            try:
                microphone = self._microphone()
            except Exception:  # noqa: BLE001
                time.sleep(5)
                continue
            deaf = True  # the sound so far is to be forgotten before the next piece counts
            try:
                while not self._closed:
                    frame = microphone.read()
                    if frame is None:
                        break
                    if self._speaking or self._listening is not None:
                        deaf = True  # her own voice, or a capture that was asked for: not for this ear
                        continue
                    try:
                        if deaf:
                            self.spotter.reset()
                            deaf = False
                        word = self.spotter.feed(frame)
                    except Exception:  # noqa: BLE001  (no keyword model: there is nothing to listen with)
                        return
                    if word is None or not pause.may(self.clock()):
                        continue
                    self._last_use = self.clock()
                    # Which command was heard goes to the service's log (the word, never the sound):
                    # when one "did not work", this says whether it was heard at all.
                    print(f"abel-voice: heard the command \"{word}\"", file=sys.stderr, flush=True)
                    if word == "listen":
                        self.listen("start", by="wake")
                    else:
                        self._show("show" if word == "appear" else "hide")
            finally:
                microphone.close()
            if not self._closed:
                time.sleep(1)  # the microphone went away: try again

    def _show(self, action: str) -> None:
        try:
            self._overlay(action)
        except Exception:  # noqa: BLE001  (the core is not there)
            pass

    # --- speaking ----------------------------------------------------------------------------------

    def plan(self, text: str, *, spoken_question: bool = False, force: bool = False, voice: str | None = None) -> dict:
        """What saying this would be, without saying it: ``{"sound": "blips"|"voice"|None, "typing_ms": ...}``.
        With blips, ``typing_ms`` is how long each character takes: the chat box types the text out at
        that pace, so that sound and letters go together."""
        wanted = force or self.speak_policy == "all" or (self.speak_policy == "spoken" and spoken_question)
        if not wanted or self._speaking or not text.strip():
            return {"sound": None, "typing_ms": None}
        if self.blipper is not None and voice is None:
            from abel_voice.blips import blip_times, slot_ms

            return {"sound": "blips", "typing_ms": slot_ms(text)} if blip_times(text) else {"sound": None, "typing_ms": None}
        return {"sound": "voice", "typing_ms": None} if speakable(text) else {"sound": None, "typing_ms": None}

    def play_file(self, path) -> bool:
        """Play speech the core made (the online voice). The file is removed afterwards. True when played."""
        with self._lock:
            if self._speaking:
                return False
            self._speaking = True
        try:
            self._tell("speaking")
            self.speaker.play(path)
            return True
        except Exception:  # noqa: BLE001  (no loudspeaker: she stays silent)
            return False
        finally:
            with self._lock:
                self._speaking = False
            self._last_use = self.clock()
            self._tell("spoken")
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def say(self, text: str, *, spoken_question: bool = False, force: bool = False, voice: str | None = None) -> bool:
        """Say an answer (in blips or aloud), if the settings say this one is to be said. True when it was."""
        kind = self.plan(text, spoken_question=spoken_question, force=force, voice=voice)["sound"]
        words = text if kind == "blips" else speakable(text)
        if kind is None:
            return False
        with self._lock:
            if self._speaking:
                return False
            self._speaking = True
        path = None
        try:
            path = self._sound_file()
            if kind == "blips":
                self.blipper.say_to_file(words, path)
            elif voice:
                self.mouth.say_to_file(words, path, voice)
            else:
                self.mouth.say_to_file(words, path)
            self._tell("speaking")
            self.speaker.play(path)
            return True
        except Exception:  # noqa: BLE001  (no voice installed, no loudspeaker: she stays silent)
            return False
        finally:
            with self._lock:
                self._speaking = False
            self._last_use = self.clock()
            self._tell("spoken")
            try:
                if path is not None:
                    path.unlink(missing_ok=True)
            except OSError:
                pass

    def hush(self) -> None:
        """Stop talking and stop listening, now."""
        self.speaker.stop()
        with self._lock:
            running, meter = self._listening, self._meter
        if running is not None:
            running.set()
        if meter is not None:
            meter.set()

    # --- housekeeping ------------------------------------------------------------------------------

    def tidy(self) -> bool:
        """Drop the models when nothing was heard or said for a while. True when they were dropped."""
        if self._speaking or self._listening is not None or self.clock() - self._last_use < IDLE_UNLOAD_S:
            return False
        self.mouth.unload()
        self.ears.unload()  # her spoken commands do not use the recogniser
        if self.live is not None:
            self.live.unload()
        return True

    def status(self) -> str:
        return "speaking" if self._speaking else ("listening" if self._listening is not None else "idle")

    def close(self) -> None:
        self._closed = True
        self.hush()

    def _tell(self, event: str, text: str | None = None, by: str | None = None) -> None:
        try:
            if by == "key":
                self._report(event, text, by)  # only the key is worth saying: it is what lets a spoken yes count
            else:
                self._report(event, text)
        except Exception:  # noqa: BLE001  (the core is not there: the voice works on, unheard)
            pass


class _Line:
    """A line for levels that never fails the listening: once it cannot send, it is closed for good."""

    def __init__(self, line) -> None:
        self._line, self.open = line, line is not None

    def send(self, value: float) -> None:
        if not self.open:
            return
        try:
            self._line.send(round(min(1.0, max(0.0, float(value))), 3))
        except Exception:  # noqa: BLE001
            self.close()

    def say(self, words: str) -> None:
        if not self.open:
            return
        try:
            self._line.say(words)
        except Exception:  # noqa: BLE001
            self.close()

    def close(self) -> None:
        line, self._line, self.open = self._line, None, False
        try:
            if line is not None:
                line.close()
        except Exception:  # noqa: BLE001
            pass


class _Words:
    """The words so far of the utterance being listened to, from the live recogniser. Only speech
    reaches it (the utterance's frames, from just before the first word), so sound under the
    sensitivity mark is never made into words. A recogniser that fails is left out for this request:
    the words are an extra, the listening goes on."""

    def __init__(self, live, clock: Callable[[], float]) -> None:
        self._live, self._clock = live, clock
        self._fed, self._last, self._sent_at = 0, "", float("-inf")

    def so_far(self, frames: list) -> str | None:
        """Take the frames that are new. The words, when they changed and it is time to send them."""
        if self._live is None:
            return None
        try:
            if self._fed == 0:
                self._live.start()
            text = ""
            for frame in frames[self._fed :]:
                text = self._live.feed(frame)
            new, self._fed = self._fed < len(frames), len(frames)
        except Exception:  # noqa: BLE001  (no model, a broken model)
            self._live = None
            return None
        now = self._clock()
        if not new or not text or text == self._last or now - self._sent_at < SEND_WORDS_EVERY_S:
            return None
        self._last, self._sent_at = text, now
        return text
