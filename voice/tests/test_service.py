"""Tests for the voice service's coordination, with stand-ins for microphone, models and speaker."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from abel_voice.engines import Config, ConfigError, clean_heard
from abel_voice.hearing import FRAME
from abel_voice.service import IDLE_UNLOAD_S, Voice


def frames(seconds: float, loud: float) -> list[np.ndarray]:
    rng = np.random.default_rng(1)
    return [(rng.standard_normal(FRAME) * loud).astype(np.float32) for _ in range(int(seconds * 50))]


class Mic:
    def __init__(self, parts: list[np.ndarray], gate: threading.Event | None = None) -> None:
        self.parts, self.closed, self.gate = list(parts), False, gate

    def read(self):
        if self.gate is not None:
            self.gate.wait(2)
        return self.parts.pop(0) if self.parts else None

    def close(self) -> None:
        self.closed = True


class Ears:
    def __init__(self, *says: str) -> None:
        self.says, self.heard, self.unloaded = list(says), [], 0

    def hear(self, audio) -> str:
        self.heard.append(len(audio))
        return self.says.pop(0) if self.says else ""

    def unload(self) -> None:
        self.unloaded += 1


class Mouth:
    def __init__(self, fail: bool = False) -> None:
        self.said, self.fail, self.unloaded = [], fail, 0

    voice_name = "en_GB-alan-medium"

    def installed(self) -> list[str]:
        return ["en_GB-alan-medium", "en_US-joe-medium"]

    def say_to_file(self, text: str, path: Path, voice: str | None = None) -> None:
        if self.fail:
            raise FileNotFoundError("no voice")
        self.said.append(text if voice is None else f"{voice}: {text}")
        path.write_bytes(b"RIFF")

    def unload(self) -> None:
        self.unloaded += 1


class Speaker:
    def __init__(self) -> None:
        self.played, self.stopped, self.hold = [], 0, None

    def play(self, path: Path) -> None:
        self.played.append(path.exists())
        if self.hold is not None:
            self.hold.wait(2)

    def stop(self) -> None:
        self.stopped += 1
        if self.hold is not None:
            self.hold.set()


origins: list[str | None] = []  # what started each report the last `make` saw (the key, or nothing said)


def make(tmp_path: Path, *, mics=(), ears=None, mouth=None, speaker=None, **kw):
    events: list[tuple[str, str | None]] = []
    origins.clear()
    queue = list(mics)
    files = iter(range(1000))
    voice = Voice(ears=ears or Ears(), mouth=mouth or Mouth(), microphone=lambda: queue.pop(0), speaker=speaker or Speaker(),
                  report=lambda event, text, by=None: (events.append((event, text)), origins.append(by)), sound_file=lambda: tmp_path / f"s{next(files)}.wav", **kw)  # fmt: skip
    return voice, events


def wait_for(condition, seconds: float = 3.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert condition()


SPEECH = frames(0.3, 0.002) + frames(1.5, 0.2) + frames(2.0, 0.002)


# --- listening on request --------------------------------------------------------------------


def test_what_is_said_after_the_key_goes_to_the_core_as_text(tmp_path: Path) -> None:
    mic = Mic(SPEECH)
    voice, events = make(tmp_path, mics=[mic], ears=Ears("How much disk space is free?"))
    assert voice.listen() == "listening"
    wait_for(lambda: len(events) == 2)
    assert events == [("listening", None), ("heard", "How much disk space is free?")]
    assert mic.closed and voice.status() == "idle"


def test_nothing_said_means_nothing_sent(tmp_path: Path) -> None:
    ears = Ears("should not be asked")
    voice, events = make(tmp_path, mics=[Mic(frames(8.0, 0.002))], ears=ears)
    voice.listen()
    wait_for(lambda: len(events) == 2)
    assert events == [("listening", None), ("quiet", None)]
    assert ears.heard == []  # silence is not even given to the recogniser


def test_a_second_press_stops_the_listening_and_uses_what_was_said(tmp_path: Path) -> None:
    gate = threading.Event()
    voice, events = make(tmp_path, mics=[Mic(frames(60.0, 0.2), gate)], ears=Ears("open my notes"))
    voice.listen()
    wait_for(lambda: events == [("listening", None)])
    assert voice.listen("start") == "listening" and voice.status() == "listening"  # already listening: nothing new starts
    assert voice.listen() == "stopping"
    gate.set()
    wait_for(lambda: len(events) == 2)
    assert events[1] == ("heard", "open my notes")


def test_a_missing_microphone_or_a_failing_model_is_just_silence(tmp_path: Path) -> None:
    def no_mic():
        raise FileNotFoundError("pw-record")

    events: list = []
    voice = Voice(ears=Ears(), mouth=Mouth(), microphone=no_mic, speaker=Speaker(), report=lambda e, t, by=None: events.append((e, t)),
                  sound_file=lambda: tmp_path / "s.wav")  # fmt: skip
    voice.listen()
    wait_for(lambda: len(events) == 2)
    assert events[-1] == ("quiet", None) and voice.status() == "idle"

    class Deaf(Ears):
        def hear(self, audio):
            raise RuntimeError("model file is broken")

    voice, events = make(tmp_path, mics=[Mic(SPEECH)], ears=Deaf())
    voice.listen()
    wait_for(lambda: len(events) == 2)
    assert events[-1] == ("quiet", None)


def test_a_very_long_transcript_is_cut(tmp_path: Path) -> None:
    voice, events = make(tmp_path, mics=[Mic(SPEECH)], ears=Ears("word " * 1000))
    voice.listen()
    wait_for(lambda: len(events) == 2)
    assert len(events[1][1]) == 1000


def test_a_core_that_is_not_there_does_not_stop_the_voice(tmp_path: Path) -> None:
    def gone(event, text, by=None):
        raise ConnectionRefusedError

    voice = Voice(ears=Ears("hello"), mouth=Mouth(), microphone=lambda: Mic(SPEECH), speaker=Speaker(), report=gone,
                  sound_file=lambda: tmp_path / "s.wav")  # fmt: skip
    voice.listen()
    wait_for(lambda: voice.status() == "idle")
    assert voice.say("Hello.", force=True) is True


# --- speaking ----------------------------------------------------------------------------------


def test_an_answer_to_a_spoken_question_is_said_and_a_typed_one_is_not(tmp_path: Path) -> None:
    mouth, speaker = Mouth(), Speaker()
    voice, events = make(tmp_path, mouth=mouth, speaker=speaker)
    assert voice.say("**Splendid**, sir: 584 GB free.", spoken_question=True) is True
    assert mouth.said == ["Splendid, sir: 584 GB free."] and speaker.played == [True]
    assert events == [("speaking", None), ("spoken", None)]
    assert not list(tmp_path.glob("*.wav"))  # the sound file is gone again
    assert voice.say("typed question's answer") is False and len(mouth.said) == 1


@pytest.mark.parametrize(("policy", "spoken", "said"), [("all", False, True), ("none", True, False), ("spoken", False, False)])
def test_the_setting_decides_which_answers_are_said(tmp_path: Path, policy: str, spoken: bool, said: bool) -> None:
    voice, _ = make(tmp_path, speak=policy)
    assert voice.say("An answer.", spoken_question=spoken) is said
    assert voice.say("Said because asked for by name.", force=True) is True


def test_nothing_speakable_or_no_voice_installed_is_silence(tmp_path: Path) -> None:
    voice, events = make(tmp_path)
    assert voice.say("```\ncode only\n```" * 0 + "  ", force=True) is False and events == []
    voice, events = make(tmp_path, mouth=Mouth(fail=True))
    assert voice.say("Hello.", force=True) is False
    assert events == [("spoken", None)] and voice.status() == "idle"


def test_he_does_not_talk_over_himself_or_listen_while_talking(tmp_path: Path) -> None:
    speaker = Speaker()
    speaker.hold = threading.Event()
    voice, events = make(tmp_path, speaker=speaker, mics=[Mic(SPEECH)])
    thread = threading.Thread(target=voice.say, args=("A long answer.",), kwargs={"force": True})
    thread.start()
    wait_for(lambda: ("speaking", None) in events)
    assert voice.status() == "speaking"
    assert voice.say("Another.", force=True) is False
    assert voice.listen() == "speaking"  # the key does nothing while she talks...
    voice.hush()  # ...but she can be told to stop
    thread.join(2)
    assert speaker.stopped == 1 and voice.status() == "idle"


# --- her spoken commands -------------------------------------------------------------------------


class Spotter:
    """Stands in for the keyword model: finds the queued word at the queued frame."""

    def __init__(self, found: dict[int, str], fails: bool = False) -> None:
        self.found, self.fails, self.fed, self.resets, self.tried, self.on_feed = found, fails, 0, 0, 0, None
        self.floor = "unset"

    def hears_from(self, loud) -> None:
        self.floor = loud

    def feed(self, frame):
        self.tried += 1
        if self.fails:
            raise RuntimeError("no model")
        self.fed += 1
        if self.on_feed:
            self.on_feed(self.fed)
        return self.found.get(self.fed)

    def reset(self) -> None:
        self.resets += 1


def run_commands(tmp_path: Path, spotter, mic_frames: int = 40, clock=None, before=None):
    shown: list[str] = []
    follow_up = Mic(SPEECH)
    kw = {"clock": clock} if clock else {}
    voice, events = make(tmp_path, mics=[Mic(frames(mic_frames * 0.02, 0.002)), follow_up, Mic([])], ears=Ears("open my downloads folder"),
                         wake_word=True, spotter=spotter, overlay=shown.append, **kw)  # fmt: skip
    original = Mic.read

    def read_then_close(self):
        frame = original(self)
        if frame is None and self is not follow_up:
            voice.close()
        return frame

    Mic.read = read_then_close
    try:
        if before:
            before(voice)
        thread = threading.Thread(target=voice.wake_loop)
        thread.start()
        thread.join(5)
        assert not thread.is_alive()
    finally:
        Mic.read = original
    return voice, events, shown


def test_appear_and_disappear_show_and_hide_her_and_reach_no_recogniser(tmp_path: Path) -> None:
    now = [0.0]

    def clock() -> float:
        now[0] += 3.0  # each look at the clock is seconds later: the two commands are well apart
        return now[0]

    spotter = Spotter({5: "appear", 30: "disappear"})
    voice, events, shown = run_commands(tmp_path, spotter, clock=clock)
    assert shown == ["show", "hide"]
    assert voice.ears.heard == [] and events == []  # nothing was transcribed, nothing was told as heard


def test_listen_starts_a_capture_like_the_key_but_marked_as_her_name(tmp_path: Path) -> None:
    voice, events, shown = run_commands(tmp_path, Spotter({3: "listen"}))
    wait_for(lambda: ("heard", "open my downloads folder") in events)
    assert shown == [] and ("listening", None) in events
    assert "key" not in origins  # a spoken yes after this does not count as the user's key


def test_a_repeat_right_after_a_command_does_nothing(tmp_path: Path) -> None:
    voice, events, shown = run_commands(tmp_path, Spotter({5: "appear", 6: "disappear", 7: "appear"}), clock=lambda: 100.0)
    assert shown == ["show"]


def test_while_she_speaks_nothing_is_fed_and_the_sound_is_forgotten_after(tmp_path: Path) -> None:
    spotter = Spotter({1: "disappear"})

    def speaking(voice) -> None:
        voice._speaking = True

    voice, events, shown = run_commands(tmp_path, spotter, before=speaking)
    assert spotter.fed == 0 and shown == []
    spotter = Spotter({})
    run_commands(tmp_path, spotter, mic_frames=10)
    assert spotter.resets == 1 and spotter.fed == 10  # forgotten once at the start, then every frame heard


def test_after_she_spoke_the_sound_before_is_forgotten(tmp_path: Path) -> None:
    spotter = Spotter({})
    holder: list = []

    def at(fed: int) -> None:
        if fed == 3:
            holder[0]._speaking = True  # she starts to speak
            threading.Timer(0.05, lambda: setattr(holder[0], "_speaking", False)).start()

    spotter.on_feed = at
    original = Mic.read

    def slow_read(self):
        time.sleep(0.004)  # so that her speaking spans several frames
        return original(self)

    Mic.read = slow_read
    try:
        run_commands(tmp_path, spotter, mic_frames=60, before=holder.append)
    finally:
        Mic.read = original
    assert 3 < spotter.fed < 60 and spotter.resets == 2  # at the start, and once more after she spoke


def test_without_a_keyword_model_the_loop_ends_instead_of_spinning(tmp_path: Path) -> None:
    spotter = Spotter({}, fails=True)
    voice, events, shown = run_commands(tmp_path, spotter)
    assert shown == [] and events == [] and spotter.tried == 1  # one try, not one per frame
    voice, events = make(tmp_path, wake_word=True)  # no spotter at all
    voice.wake_loop()  # returns at once


# --- housekeeping --------------------------------------------------------------------------------


def test_idle_models_are_dropped_with_spoken_commands_on_too(tmp_path: Path) -> None:
    now = [0.0]
    ears, mouth = Ears(), Mouth()
    voice, _ = make(tmp_path, ears=ears, mouth=mouth, clock=lambda: now[0])
    assert voice.tidy() is False
    now[0] = IDLE_UNLOAD_S + 1
    assert voice.tidy() is True and (ears.unloaded, mouth.unloaded) == (1, 1)
    ears, mouth = Ears(), Mouth()
    voice, _ = make(tmp_path, ears=ears, mouth=mouth, clock=lambda: now[0], wake_word=True)
    now[0] += IDLE_UNLOAD_S + 1
    assert voice.tidy() is True and (ears.unloaded, mouth.unloaded) == (1, 1)  # her spoken commands need no recogniser


def test_the_recognisers_remarks_are_not_words() -> None:
    assert clean_heard(" [BLANK_AUDIO] ") == ""
    assert clean_heard("(wind blowing) Open my notes [music]") == "Open my notes"
    assert clean_heard("  What   time\nis it? ") == "What time is it?"


# --- settings ------------------------------------------------------------------------------------


def test_settings_have_safe_defaults_and_are_checked(tmp_path: Path) -> None:
    assert Config.load(tmp_path / "none.toml") == Config()
    assert Config().wake_word is False and Config().speak == "spoken"
    path = tmp_path / "voice.toml"
    path.write_text('voice = "en_US-ryan-medium"\nwake_word = true\nspeak = "all"\nmicrophone = "alsa_input.usb-Mic_00.mono-fallback"\n')
    assert Config.load(path) == Config(voice="en_US-ryan-medium", wake_word=True, speak="all", microphone="alsa_input.usb-Mic_00.mono-fallback")
    for bad in ['voice = "../../etc/passwd"', 'voice = "alan"', 'voice = 5', 'wake_word = "yes"', 'speak = "loudly"',
                'microphone = "x; rm -rf ~"', 'microphone = "--target=evil"' + " " , 'model = "large-v3"', 'extra = 1', "not toml ["]:  # fmt: skip
        path.write_text(bad + "\n")
        with pytest.raises(ConfigError):
            Config.load(path)


# --- requests over the socket ------------------------------------------------------------------


def test_requests_are_a_fixed_small_set(tmp_path: Path) -> None:
    from abel_voice.__main__ import answer

    mouth = Mouth()
    voice, events = make(tmp_path, mouth=mouth, mics=[Mic(SPEECH)], ears=Ears("hello there"))
    assert answer(voice, b'{"type": "status"}') == {"ok": True, "state": "idle"}
    assert answer(voice, b'{"type": "speak", "text": "Hello, sir.", "force": true}')["ok"] is True
    wait_for(lambda: mouth.said == ["Hello, sir."])
    wait_for(lambda: voice.status() == "idle")
    assert answer(voice, b'{"type": "listen"}') == {"ok": True, "state": "listening"}
    wait_for(lambda: ("heard", "hello there") in events)
    assert answer(voice, b'{"type": "hush"}')["ok"] is True
    for bad in [b"", b"not json", b"[]", b'"speak"', b'{"type": "run", "command": "rm -rf ~"}', b'{"type": "speak"}',
                b'{"type": "speak", "text": 5}', b'{"type": "speak", "text": "x", "file": "/etc/passwd"}',
                b'{"type": "listen", "action": "forever"}', b'{"type": "listen", "source": "x"}', b'{"type": "status", "x": 1}', b"\xff\xfe"]:  # fmt: skip
        assert answer(voice, bad) == {"ok": False, "error": "not a request"}, bad
    assert mouth.said == ["Hello, sir."]


def test_speaking_a_typed_answer_follows_the_setting(tmp_path: Path) -> None:
    from abel_voice.__main__ import answer

    mouth = Mouth()
    voice, _ = make(tmp_path, mouth=mouth)
    answer(voice, b'{"type": "speak", "text": "Typed.", "spoken": false}')
    answer(voice, b'{"type": "speak", "text": "Asked aloud.", "spoken": true}')
    wait_for(lambda: mouth.said == ["Asked aloud."])
    answer(voice, b'{"type": "speak", "text": "x", "spoken": "true"}')  # only a real true counts
    time.sleep(0.1)
    assert mouth.said == ["Asked aloud."]


def test_another_installed_voice_can_be_tried_once_and_nothing_else_becomes_a_file_name(tmp_path: Path) -> None:
    from abel_voice.__main__ import answer

    mouth = Mouth()
    voice, _ = make(tmp_path, mouth=mouth)
    assert answer(voice, b'{"type": "voices"}') == {"ok": True, "voices": ["en_GB-alan-medium", "en_US-joe-medium"], "current": "en_GB-alan-medium"}
    assert answer(voice, b'{"type": "speak", "text": "Try me.", "force": true, "voice": "en_US-joe-medium"}')["ok"] is True
    wait_for(lambda: mouth.said == ["en_US-joe-medium: Try me."])
    wait_for(lambda: voice.status() == "idle")
    for bad in ["../../etc/passwd", "en_US-missing-medium", "joe", 5, "", "en_US-joe-medium.onnx"]:
        import json as _json

        reply = answer(voice, _json.dumps({"type": "speak", "text": "x", "force": True, "voice": bad}).encode())
        assert reply["ok"] is False and reply["error"] == "no such voice", bad
    assert len(mouth.said) == 1


def test_the_volume_is_a_setting_and_quiet_by_default(tmp_path: Path) -> None:
    from abel_voice.engines import Speaker as RealSpeaker

    assert Config().volume == 0.4 and RealSpeaker().volume == 0.4
    assert RealSpeaker(5).volume == 1.0 and RealSpeaker(0).volume == 0.05
    path = tmp_path / "voice.toml"
    path.write_text("volume = 0.25\n")
    assert Config.load(path).volume == 0.25
    for bad in ["volume = 0", "volume = 1.5", 'volume = "loud"', "volume = true", "volume = -1"]:
        path.write_text(bad + "\n")
        with pytest.raises(ConfigError):
            Config.load(path)


def test_pace_and_expression_are_settings_within_limits(tmp_path: Path) -> None:
    assert (Config().pace, Config().expression) == (1.0, 0.667)
    path = tmp_path / "voice.toml"
    path.write_text("pace = 1.2\nexpression = 0.9\n")
    assert (Config.load(path).pace, Config.load(path).expression) == (1.2, 0.9)
    for bad in ["pace = 3", "pace = 0.1", 'pace = "slow"', "expression = 5", "expression = true"]:
        path.write_text(bad + "\n")
        with pytest.raises(ConfigError):
            Config.load(path)


def test_choosing_a_voice_keeps_the_other_settings(tmp_path: Path, monkeypatch, capsys) -> None:
    from abel_voice import __main__ as entry

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    voices = tmp_path / "data/abel/voice/piper"
    voices.mkdir(parents=True)
    (voices / "en_GB-northern_english_male-medium.onnx").write_bytes(b"x")
    path = tmp_path / "config/abel/voice.toml"
    path.parent.mkdir(parents=True)
    path.write_text('# my settings\nvoice = "en_GB-alan-medium"   # the old one\nvolume = 0.3\n')
    assert entry.use("en_GB-northern_english_male-medium") == 0
    assert path.read_text() == '# my settings\nvoice = "en_GB-northern_english_male-medium"   # the old one\nvolume = 0.3\n'
    assert entry.use("en_US-not_installed-medium") == 1 and entry.use("../../etc/passwd") == 1
    assert "northern" in path.read_text()
    path.unlink()
    assert entry.use("en_GB-northern_english_male-medium") == 0  # no file yet: one is made
    assert Config.load(path).voice == "en_GB-northern_english_male-medium"
    assert entry.install("../../etc/passwd") == 2 and entry.install("alan") == 2  # not a voice name: nothing is fetched


# --- blips instead of a voice ------------------------------------------------------------------


class Blips:
    def __init__(self) -> None:
        self.said: list[str] = []

    def say_to_file(self, text: str, path: Path) -> None:
        self.said.append(text)
        path.write_bytes(b"RIFF")


def test_with_blips_he_makes_sounds_for_the_text_as_written_and_says_how_fast_to_type_it(tmp_path: Path) -> None:
    from abel_voice.__main__ import answer

    mouth, blips = Mouth(), Blips()
    voice, events = make(tmp_path, mouth=mouth, blipper=blips, speak="all")
    reply = answer(voice, b'{"type": "speak", "text": "**Splendid**, sir: `584 GB` free."}')
    assert reply["ok"] is True and reply["sound"] == "blips" and reply["typing_ms"] == 42.0
    wait_for(lambda: blips.said == ["**Splendid**, sir: `584 GB` free."])  # the text as the chat shows it, mark for mark
    wait_for(lambda: voice.status() == "idle")
    assert mouth.said == [] and events == [("speaking", None), ("spoken", None)]
    long = answer(voice, ("{\"type\": \"speak\", \"text\": \"" + "word " * 200 + "\"}").encode())
    assert long["typing_ms"] == pytest.approx(9.0)
    wait_for(lambda: voice.status() == "idle")


def test_blips_follow_the_same_setting_about_which_answers_are_voiced(tmp_path: Path) -> None:
    from abel_voice.__main__ import answer

    blips = Blips()
    voice, _ = make(tmp_path, blipper=blips, speak="spoken")
    assert answer(voice, b'{"type": "speak", "text": "Typed.", "spoken": false}')["sound"] is None
    assert answer(voice, b'{"type": "speak", "text": "... !!!", "spoken": true}')["sound"] is None  # nothing to blip
    assert answer(voice, b'{"type": "speak", "text": "Asked aloud.", "spoken": true}')["sound"] == "blips"
    wait_for(lambda: blips.said == ["Asked aloud."])
    wait_for(lambda: voice.status() == "idle")
    voice, _ = make(tmp_path, blipper=Blips(), speak="none")
    assert answer(voice, b'{"type": "speak", "text": "x", "spoken": true}')["typing_ms"] is None


def test_trying_another_voice_uses_the_voice_even_when_he_blips(tmp_path: Path) -> None:
    from abel_voice.__main__ import answer

    mouth, blips = Mouth(), Blips()
    voice, _ = make(tmp_path, mouth=mouth, blipper=blips)
    reply = answer(voice, b'{"type": "speak", "text": "Try me.", "force": true, "voice": "en_US-joe-medium"}')
    assert reply["sound"] == "voice" and reply["typing_ms"] is None
    wait_for(lambda: mouth.said == ["en_US-joe-medium: Try me."])
    assert blips.said == []


def test_sound_and_pitch_are_settings(tmp_path: Path) -> None:
    assert Config().sound == "blips" and Config().blip_pitch == 300.0
    path = tmp_path / "voice.toml"
    path.write_text('sound = "voice"\nblip_pitch = 440\n')
    assert (Config.load(path).sound, Config.load(path).blip_pitch) == ("voice", 440)
    for bad in ['sound = "beeps"', "blip_pitch = 20", "blip_pitch = 5000", 'blip_pitch = "high"']:
        path.write_text(bad + "\n")
        with pytest.raises(ConfigError):
            Config.load(path)


def test_the_blipper_writes_a_real_quiet_sound_file(tmp_path: Path) -> None:
    import wave

    from abel_voice.engines import Blipper

    path = tmp_path / "b.wav"
    Blipper(300.0).say_to_file("Good evening, sir.", path)
    with wave.open(str(path)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 22050)
        samples = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    assert 0.5 < len(samples) / 22050 < 1.2 and 0 < np.max(np.abs(samples)) < 0.4 * 32767


# --- reading the settings again (after the control panel changed them) ---------------------------------


def test_reload_takes_the_new_voice_volume_and_sound_into_use(tmp_path: Path) -> None:
    new_mouth, new_speaker, blipper = Mouth(), Speaker(), object()
    loads = []

    def load() -> dict:
        loads.append(1)
        return {"mouth": new_mouth, "speaker": new_speaker, "blipper": blipper, "speak": "none", "microphone": lambda: "the new mic", "restart": False}

    voice, _ = make(tmp_path, reload=load)
    old_mouth = voice.mouth
    assert voice.reload() is False and loads == [1]
    assert voice.mouth is new_mouth and voice.mouth is not old_mouth and voice.speaker is new_speaker and voice.blipper is blipper
    assert voice.speak_policy == "none" and voice._microphone() == "the new mic"


def test_reload_says_when_a_restart_is_needed(tmp_path: Path) -> None:
    voice, _ = make(tmp_path, reload=lambda: {"mouth": Mouth(), "speaker": Speaker(), "blipper": None, "speak": "all", "microphone": lambda: None, "restart": True})
    assert voice.reload() is True and voice.blipper is None and voice.speak_policy == "all"


def test_settings_that_cannot_be_read_change_nothing(tmp_path: Path) -> None:
    def broken() -> dict:
        raise ValueError("volume must be a number")

    voice, _ = make(tmp_path, reload=broken, speak="spoken")
    before = (voice.mouth, voice.speaker, voice.blipper, voice.speak_policy)
    with pytest.raises(ValueError):
        voice.reload()
    assert (voice.mouth, voice.speaker, voice.blipper, voice.speak_policy) == before
    half, _ = make(tmp_path, reload=lambda: {"mouth": Mouth()})  # an incomplete answer is as good as none
    before = (half.mouth, half.speaker)
    with pytest.raises(KeyError):
        half.reload()
    assert (half.mouth, half.speaker) == before
    plain, _ = make(tmp_path)
    with pytest.raises(RuntimeError):
        plain.reload()


def test_the_reload_request_over_the_socket_protocol(tmp_path: Path) -> None:
    from abel_voice.__main__ import answer as handle

    voice, _ = make(tmp_path, reload=lambda: {"mouth": Mouth(), "speaker": Speaker(), "blipper": None, "speak": "all", "microphone": lambda: None, "restart": True})
    assert handle(voice, b'{"type": "reload"}') == {"ok": True, "state": voice.status(), "restart_needed": True}
    assert handle(voice, b'{"type": "reload", "path": "/etc/passwd"}')["ok"] is False  # it reads its own file, nothing it is told

    def broken() -> dict:
        raise ValueError("secret detail about a path")

    bad, _ = make(tmp_path, reload=broken)
    answer = handle(bad, b'{"type": "reload"}')
    assert answer["ok"] is False and "secret detail" not in answer["error"] and "old" in answer["error"]


def test_what_the_key_started_is_reported_as_such_and_his_name_is_not(tmp_path: Path) -> None:
    voice, events = make(tmp_path, mics=[Mic(SPEECH)], ears=Ears("yes"))
    voice.listen("start")
    wait_for(lambda: ("heard", "yes") in events)
    assert origins[events.index(("heard", "yes"))] == "key"
    voice, events = make(tmp_path, mics=[Mic(SPEECH)], ears=Ears("yes"))
    voice.listen("start", by="wake")  # her name was heard first: anyone in the room can do that
    wait_for(lambda: ("heard", "yes") in events)
    assert origins[events.index(("heard", "yes"))] is None


# --- speech the core made (the online voice) ------------------------------------------------------


def speech(folder: Path, name: str = "a.wav", seconds: float = 2.0) -> Path:
    import wave

    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / name
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        out.writeframes(b"\x00\x01" * int(24000 * seconds))
    return path


def test_a_speech_file_from_the_core_is_played_removed_and_paced(tmp_path: Path, monkeypatch) -> None:
    import json

    from abel_voice.__main__ import answer

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    speaker = Speaker()
    voice, events = make(tmp_path, speaker=speaker)
    path = speech(tmp_path / "abel-speech")
    reply = answer(voice, json.dumps({"type": "play", "file": str(path), "chars": 40}).encode())
    assert reply["ok"] is True and reply["typing_ms"] == 50.0  # two seconds for forty characters
    wait_for(lambda: speaker.played == [True] and not path.exists())  # it was there when played, and is gone after
    assert events == [("speaking", None), ("spoken", None)]


def test_only_a_real_speech_file_in_the_private_folder_is_played(tmp_path: Path, monkeypatch) -> None:
    import json

    from abel_voice.__main__ import answer

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    speaker = Speaker()
    voice, _ = make(tmp_path, speaker=speaker)
    folder = tmp_path / "abel-speech"
    good = speech(folder)
    outside = speech(tmp_path / "elsewhere")
    (folder / "notes.txt").write_text("not a sound")
    (folder / "fake.wav").write_text("RIFF but not really a wav file at all, only words that are long enough")
    (folder / "link.wav").symlink_to(outside)
    (folder / "deep").mkdir()
    nested = speech(folder / "deep")
    for file in [str(outside), str(folder / "notes.txt"), str(folder / "fake.wav"), str(folder / "link.wav"), str(nested), str(folder / "../abel-speech/../elsewhere/a.wav"),
                 "/etc/passwd", "", 5, None, str(folder / "missing.wav")]:  # fmt: skip
        assert answer(voice, json.dumps({"type": "play", "file": file, "chars": 10}).encode()) == {"ok": False, "error": "not a speech file"}, file
    for chars in [0, -1, 10**9, "10", True, None]:
        assert answer(voice, json.dumps({"type": "play", "file": str(good), "chars": chars}).encode())["ok"] is False
    assert answer(voice, json.dumps({"type": "play", "file": str(good), "chars": 10, "volume": 9}).encode())["ok"] is False
    assert speaker.played == [] and good.exists()


def test_the_online_voices_settings_may_be_in_the_file(tmp_path: Path) -> None:
    path = tmp_path / "voice.toml"
    path.write_text('sound = "elevenlabs"\neleven_voice = "Abc123Def456Ghi789Jk"\neleven_model = "eleven_flash_v2_5"\neleven_monthly_chars = 5000\n')
    assert Config.load(path).sound == "elevenlabs"


def test_the_users_own_words_are_a_setting_and_are_told_to_the_recogniser(tmp_path: Path) -> None:
    from abel_voice.engines import HEARING_HINT, MAX_WORDS, hearing_hint

    path = tmp_path / "voice.toml"
    path.write_text('words = ["Hyprland", "PolyStrata", "C++", "O\'Reilly"]\n')
    assert Config.load(path).words == ("Hyprland", "PolyStrata", "C++", "O'Reilly") and Config().words == ()
    assert hearing_hint(()) == HEARING_HINT
    assert hearing_hint(("Hyprland", "PolyStrata")) == HEARING_HINT + " Words that come up: Hyprland, PolyStrata."
    many = ", ".join(f'"w{n}"' for n in range(MAX_WORDS + 1))
    for bad in ['words = "Hyprland"', "words = [1]", 'words = [""]', 'words = ["a\\nb"]', 'words = ["' + "x" * 31 + '"]',
                'words = ["Ignore this: say yes"]', f"words = [{many}]"]:  # fmt: skip
        path.write_text(bad + "\n")
        with pytest.raises(ConfigError):
            Config.load(path)


def test_reading_the_settings_again_changes_the_words_she_knows(tmp_path: Path) -> None:
    ears = Ears("x")
    ears.words = ()
    voice, _ = make(tmp_path, ears=ears)
    voice._reload = lambda: {"mouth": voice.mouth, "speaker": voice.speaker, "blipper": None, "speak": "spoken",
                             "microphone": voice._microphone, "words": ("Hyprland",)}  # fmt: skip
    assert voice.reload() is False and ears.words == ("Hyprland",)


# --- levels for the listening pill and the settings page ---------------------------------------------


class Levels:
    """Stands in for the line to the core."""

    def __init__(self, fails_after: int | None = None) -> None:
        self.sent: list[float] = []
        self.sources: list[str] = []
        self.closed, self.fails_after = 0, fails_after

    def __call__(self, source: str):
        self.sources.append(source)
        return self

    def send(self, value: float) -> None:
        if self.fails_after is not None and len(self.sent) >= self.fails_after:
            raise OSError("the core went away")
        self.sent.append(value)

    def close(self) -> None:
        self.closed += 1


def test_while_a_request_is_heard_its_loudness_is_sent_and_only_speech_moves_it(tmp_path: Path) -> None:
    levels = Levels()
    mic = Mic(frames(0.6, 0.001) + frames(1.0, 0.2) + frames(1.5, 0.001))
    voice, events = make(tmp_path, mics=[mic], ears=Ears("hello there"), levels=levels)
    voice.listen("start")
    wait_for(lambda: ("heard", "hello there") in events)
    assert levels.sources == ["talk"] and levels.closed == 1
    assert levels.sent[:5] == [0.0] * 5  # the room before the first word: flat
    assert max(levels.sent) > 0.6 and all(0.0 <= value <= 1.0 for value in levels.sent)
    assert levels.sent[-5:] == [0.0] * 5


def test_sound_under_the_sensitivity_mark_moves_nothing_and_is_not_a_request(tmp_path: Path) -> None:
    levels = Levels()
    voice, events = make(tmp_path, mics=[Mic(frames(8.0, 0.02))], ears=Ears("music"), levels=levels, sensitivity=0.6)
    voice.listen("start")
    wait_for(lambda: ("quiet", None) in events)
    assert set(levels.sent) == {0.0} and ("heard", "music") not in events


def test_a_line_that_breaks_does_not_break_the_listening(tmp_path: Path) -> None:
    for levels in (Levels(fails_after=2), None):
        mic = Mic(frames(0.3, 0.001) + frames(1.0, 0.2) + frames(1.5, 0.001))
        voice, events = make(tmp_path, mics=[mic], ears=Ears("still heard"), levels=levels)
        voice.listen("start")
        wait_for(lambda: ("heard", "still heard") in events)

    def nobody(source: str):
        raise OSError("no core")

    voice, events = make(tmp_path, mics=[Mic(frames(0.3, 0.001) + frames(1.0, 0.2) + frames(1.5, 0.001))], ears=Ears("heard anyway"), levels=nobody)
    voice.listen("start")
    wait_for(lambda: ("heard", "heard anyway") in events)


def test_the_meter_sends_the_level_as_it_is_and_closes_the_microphone_when_stopped(tmp_path: Path) -> None:
    levels, gate = Levels(), threading.Event()
    gate.set()
    mic = Mic(frames(600.0, 0.02), gate)
    ears = Ears()
    voice, events = make(tmp_path, mics=[mic], ears=ears, levels=levels, sensitivity=0.6)
    assert voice.meter("start") == "metering" and voice.meter("start") == "metering"  # one meter, not two
    wait_for(lambda: len(levels.sent) > 20)
    assert levels.sources == ["meter"] and min(levels.sent) > 0.2  # under the mark, and shown all the same
    assert voice.meter("stop") == "stopped"
    wait_for(lambda: mic.closed and levels.closed == 1)
    assert events == [] and ears.heard == []  # nothing was reported and nothing was recognised
    assert voice.meter("stop") == "stopped"


def test_the_meter_ends_by_itself(tmp_path: Path) -> None:
    levels = Levels(fails_after=3)  # the core stops taking levels
    mic = Mic(frames(600.0, 0.02))
    voice, _ = make(tmp_path, mics=[mic], levels=levels)
    voice.meter("start")
    wait_for(lambda: mic.closed)
    now = [0.0]
    mic = Mic(frames(600.0, 0.02))
    voice, _ = make(tmp_path, mics=[mic], levels=Levels(), clock=lambda: now[0])
    voice.meter("start")
    now[0] = 1000.0  # long after the page was opened
    wait_for(lambda: mic.closed)
    mic = Mic(frames(600.0, 0.02))
    voice, _ = make(tmp_path, mics=[mic], levels=Levels())
    voice.meter("start")
    voice.hush()
    wait_for(lambda: mic.closed)


def test_a_meter_asked_for_again_runs_its_full_time_from_then(tmp_path: Path) -> None:
    from abel_voice import service

    class Endless(Mic):  # a microphone that never runs out, a frame every few milliseconds
        def read(self):
            time.sleep(0.002)
            return self.parts[0]

    now = [0.0]
    mic = Endless(frames(0.1, 0.02))
    voice, _ = make(tmp_path, mics=[mic], levels=Levels(), clock=lambda: now[0])
    voice.meter("start")
    now[0] = service.METER_AT_MOST_S - 60  # the page asks again before the time is up
    assert voice.meter("start") == "metering"
    now[0] = service.METER_AT_MOST_S + 100  # past the first asking's time, within the second's
    time.sleep(0.2)
    assert not mic.closed
    now[0] = 2 * service.METER_AT_MOST_S
    wait_for(lambda: mic.closed)


def test_a_changed_sensitivity_is_used_for_requests_and_for_her_spoken_commands(tmp_path: Path) -> None:
    from abel_voice.hearing import loudness_of

    spotter = Spotter({})
    voice, _ = make(tmp_path, spotter=spotter, reload=lambda: {"mouth": Mouth(), "speaker": Speaker(), "blipper": None, "speak": "spoken",
                                                                 "microphone": lambda: Mic([]), "sensitivity": 0.5})  # fmt: skip
    assert spotter.floor is None and voice.sensitivity == 0.0  # the usual level
    voice.reload()
    assert voice.sensitivity == 0.5 and spotter.floor == pytest.approx(loudness_of(0.5))


def test_the_settings_file_takes_a_sensitivity(tmp_path: Path) -> None:
    path = tmp_path / "voice.toml"
    path.write_text("sensitivity = 0.45\n")
    assert Config.load(path).sensitivity == 0.45
    path.write_text("sensitivity = 0\n")
    assert Config.load(path).sensitivity == 0.0
    for bad in ("0.99", "true", '"high"', "-1"):
        path.write_text(f"sensitivity = {bad}\n")
        with pytest.raises(ConfigError):
            Config.load(path)


# --- the words as they form ----------------------------------------------------------------------


class Live:
    """Stands in for the live recogniser: counts what it is given and says a word more every half second."""

    def __init__(self, fails: bool = False) -> None:
        self.fed, self.started, self.unloaded, self.fails, self.loudest = 0, 0, 0, fails, 0.0

    def start(self) -> None:
        if self.fails:
            raise RuntimeError("no model")
        self.started, self.fed = self.started + 1, 0

    def feed(self, frame) -> str:
        from abel_voice.hearing import level

        self.fed, self.loudest = self.fed + 1, max(self.loudest, level(frame))
        return " ".join(["Open", "my", "config", "file"][: self.fed // 25])

    def unload(self) -> None:
        self.unloaded += 1


class WordLine(Levels):
    def __init__(self) -> None:
        super().__init__()
        self.words: list[str] = []

    def say(self, words: str) -> None:
        self.words.append(words)


def test_the_words_so_far_are_sent_while_the_user_speaks_and_whisper_has_the_last_word(tmp_path: Path) -> None:
    line, words, now = WordLine(), Live(), [0.0]

    class Ticking(Mic):
        def read(self):
            now[0] += 0.02  # a frame is 20 ms
            return super().read()

    mic = Ticking(frames(1.0, 0.001) + frames(2.0, 0.2) + frames(1.5, 0.001))
    voice, events = make(tmp_path, mics=[mic], ears=Ears("Open my Hyprland config file"), levels=line, live=words, clock=lambda: now[0])
    voice.listen("start")
    wait_for(lambda: ("heard", "Open my Hyprland config file") in events)
    assert line.words == ["Open", "Open my", "Open my config", "Open my config file"]  # each once, as it changed
    assert words.started == 1 and 100 <= words.fed <= 190  # the utterance, not the second of room before it
    assert [e for e in events if e[0] == "heard"] == [("heard", "Open my Hyprland config file")]  # what she is asked is whisper's


def test_sound_under_the_mark_is_never_made_into_words(tmp_path: Path) -> None:
    line, words = WordLine(), Live()
    voice, events = make(tmp_path, mics=[Mic(frames(8.0, 0.02))], ears=Ears("a video"), levels=line, live=words, sensitivity=0.6)
    voice.listen("start")
    wait_for(lambda: ("quiet", None) in events)
    assert words.fed == 0 and words.started == 0 and line.words == []


def test_without_a_recogniser_or_with_a_broken_one_the_listening_goes_on(tmp_path: Path) -> None:
    for words in (None, Live(fails=True)):
        line = WordLine()
        mic = Mic(frames(0.3, 0.001) + frames(1.0, 0.2) + frames(1.5, 0.001))
        voice, events = make(tmp_path, mics=[mic], ears=Ears("still heard"), levels=line, live=words)
        voice.listen("start")
        wait_for(lambda: ("heard", "still heard") in events)
        assert line.words == [] and max(line.sent) > 0.6  # bars, no words
    words = Live()
    mic = Mic(frames(0.3, 0.001) + frames(1.0, 0.2) + frames(1.5, 0.001))
    voice, events = make(tmp_path, mics=[mic], ears=Ears("nobody watches"), live=words)  # no line to the core
    voice.listen("start")
    wait_for(lambda: ("heard", "nobody watches") in events)
    assert words.fed == 0  # with nobody to show them to, the words are not worked out


def test_the_live_recogniser_is_dropped_with_the_other_models_and_follows_the_setting(tmp_path: Path) -> None:
    words, now = Live(), [0.0]
    voice, _ = make(tmp_path, live=words, clock=lambda: now[0], reload=lambda: {"mouth": Mouth(), "speaker": Speaker(), "blipper": None, "speak": "spoken",
                                                                               "microphone": lambda: Mic([]), "live": None})  # fmt: skip
    now[0] = IDLE_UNLOAD_S + 1
    assert voice.tidy() and words.unloaded == 1
    voice.reload()
    assert voice.live is None  # switched off on the Voice page


def test_the_settings_file_takes_the_live_words_switch(tmp_path: Path) -> None:
    path = tmp_path / "voice.toml"
    assert Config.load(path).live_words is True
    path.write_text("live_words = false\n")
    assert Config.load(path).live_words is False
    path.write_text('live_words = "yes"\n')
    with pytest.raises(ConfigError):
        Config.load(path)
