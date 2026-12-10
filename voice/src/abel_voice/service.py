"""The voice service: listens when asked (or for her spoken commands), and says answers aloud.

It decides nothing. What it hears goes to ABEL's core as text (and from there into the chat
box, exactly as if it had been typed); what the core gives it to say, it says. One thing happens
at a time: while she speaks the microphone is not listened to, so she never hears herself.

``report(event, text)`` tells the core what is going on: ``listening``, ``quiet``, ``heard``
(with the text), ``speaking``, ``spoken``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from abel_voice.hearing import Listener, speakable
from abel_voice.keywords import Pause

IDLE_UNLOAD_S = 180.0  # models are dropped after this long without use
MAX_HEARD_CHARS = 1000


class Voice:
    def __init__(self, *, ears, mouth, microphone: Callable[[], object], speaker, report: Callable[[str, str | None], None],
                 sound_file: Callable[[], object], speak: str = "spoken", wake_word: bool = False,
                 clock: Callable[[], float] = time.monotonic, blipper=None, reload: Callable[[], dict] | None = None,
                 spotter=None, overlay: Callable[[str], None] | None = None) -> None:  # fmt: skip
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
            listener = Listener(give_up_s=give_up_s)
            microphone = self._microphone()
            result = None
            try:
                while not stop.is_set():
                    frame = microphone.read()
                    result = listener.feed(frame) if frame is not None else "nothing"
                    if result is not None:
                        break
            finally:
                microphone.close()
            # Nothing was said: the recogniser is not even loaded for it.
            text = self.ears.hear(listener.audio())[:MAX_HEARD_CHARS] if result != "nothing" else ""
        except Exception:  # noqa: BLE001  (no microphone, no model: nothing was heard)
            text = ""
        finally:
            with self._lock:
                self._listening = None
            self._last_use = self.clock()
        self._tell("heard", text, by) if text else self._tell("quiet")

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
            running = self._listening
        if running is not None:
            running.set()

    # --- housekeeping ------------------------------------------------------------------------------

    def tidy(self) -> bool:
        """Drop the models when nothing was heard or said for a while. True when they were dropped."""
        if self._speaking or self._listening is not None or self.clock() - self._last_use < IDLE_UNLOAD_S:
            return False
        self.mouth.unload()
        self.ears.unload()  # her spoken commands do not use the recogniser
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
