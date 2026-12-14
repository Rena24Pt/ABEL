"""The online voice: what may be sent, what is sent, what comes back, and the monthly count."""

from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest

from abel_core import speech


SECRET = "pass" + "word = " + "hunter2correct"  # assembled: a fake, shaped like a secret
FAKE_KEY = "made" + "-up-" + "value"  # assembled: a stand-in for an API key, not one
SETTINGS = {"sound": "elevenlabs", "speak": "spoken", "eleven_voice": "Abc123Def456Ghi789Jk", "eleven_model": "eleven_flash_v2_5", "eleven_monthly_chars": 1000}


def test_what_is_said_is_plain_text_without_code_and_not_too_long() -> None:
    assert speech.spoken_text("It is at `~/.config/hypr`, **sir**.") == "It is at ~/.config/hypr, sir."
    assert speech.spoken_text("Use this:\n```bash\nrm -rf /\n```\nThen run it.") == "Use this: Then run it."
    assert speech.spoken_text("See https://example.org/a/very/long/path?x=1 for more.") == "See the link for more."
    long = speech.spoken_text("One sentence here. " * 80)
    assert len(long) <= speech.MAX_SPOKEN and long.endswith("here.")
    assert speech.spoken_text("```\nonly code\n```") == "" and speech.spoken_text("   ") == ""


@pytest.mark.parametrize(
    ("change", "kwargs", "why"),
    [({}, {}, None),
     ({"sound": "blips"}, {}, "not_chosen"),
     ({"speak": "none"}, {}, "not_wanted"),
     ({}, {"spoken": False}, "not_wanted"),
     ({"speak": "all"}, {"spoken": False}, None),
     ({"eleven_voice": ""}, {}, "no_voice"),
     ({}, {"has_key": False}, "no_key"),
     ({}, {"local_only": True}, "local_only"),
     ({}, {"text": f"the line is {SECRET}"}, "secret"),
     ({}, {"text": "```\ncode\n```"}, "nothing_to_say"),
     ({}, {"used": 990}, "over_limit"),
     ({"eleven_monthly_chars": 0}, {}, "over_limit")],
)  # fmt: skip
def test_when_an_answer_may_go_to_the_online_voice(change, kwargs, why) -> None:
    given = {"text": "The capital is Lisbon, sir.", "spoken": True, "has_key": True, "local_only": False, "used": 0, **kwargs}
    assert speech.why_not({**SETTINGS, **change}, **given) == why


def test_the_request_is_what_the_service_expects_and_carries_nothing_else() -> None:
    seen = {}

    def send(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=json.loads(body), timeout=timeout)
        return 200, b"\x00\x01" * 2400

    pcm = speech.fetch(FAKE_KEY, "Abc123Def456Ghi789Jk", "eleven_flash_v2_5", "Hello, sir.", send=send)
    assert pcm == b"\x00\x01" * 2400
    assert seen["url"] == "https://api.elevenlabs.io/v1/text-to-speech/Abc123Def456Ghi789Jk?output_format=pcm_24000"
    assert seen["headers"] == {"xi-" + "api-key": FAKE_KEY, "Content-Type": "application/json"}
    assert seen["body"] == {"text": "Hello, sir.", "model_id": "eleven_flash_v2_5"} and seen["timeout"] <= 10


@pytest.mark.parametrize(("status", "body", "code"), [(401, b"{}", "bad_key"), (402, b"", "payment"), (429, b"", "busy"), (422, b"{}", "refused"),
                                                      (500, b"", "failed"), (200, b"", "failed"), (200, b"\x00" * 3, "failed")])  # fmt: skip
def test_a_failure_is_told_by_kind_and_never_with_the_key(status, body, code) -> None:
    with pytest.raises(speech.SpeechError) as error:
        speech.fetch(FAKE_KEY, "Abc123Def456Ghi789Jk", "eleven_flash_v2_5", "Hello.", send=lambda *a: (status, body))
    assert error.value.code == code and FAKE_KEY not in str(error.value)


def test_an_odd_voice_or_model_never_reaches_the_address() -> None:
    for voice, model in [("../../v1/user", "eleven_flash_v2_5"), ("Abc123Def456", "x y"), ("", "eleven_flash_v2_5")]:
        with pytest.raises(speech.SpeechError):
            speech.fetch("k", voice, model, "Hello.", send=lambda *a: pytest.fail("sent"))


def test_a_network_error_is_a_failure_not_a_crash() -> None:
    def send(*a):
        raise OSError("no route")

    with pytest.raises(speech.SpeechError) as error:
        speech.fetch("k", "Abc123Def456Ghi789Jk", "eleven_flash_v2_5", "Hello.", send=send)
    assert error.value.code == "unreachable"


def test_the_sound_is_saved_as_a_private_wav_file(tmp_path: Path) -> None:
    path = speech.save(b"\x00\x01" * 24000, tmp_path / "abel-speech")
    assert path.parent == tmp_path / "abel-speech" and path.suffix == ".wav" and (path.stat().st_mode & 0o777) == 0o600
    assert (path.parent.stat().st_mode & 0o777) == 0o700
    with wave.open(str(path)) as sound:
        assert (sound.getframerate(), sound.getnchannels(), sound.getsampwidth(), sound.getnframes()) == (24000, 1, 2, 24000)
    assert speech.save(b"\x00\x01" * 10, tmp_path / "abel-speech") != path  # never the same file twice


def test_the_months_characters_are_counted_and_start_again_next_month(tmp_path: Path) -> None:
    usage = speech.Usage(tmp_path / "speech-usage.json")
    assert usage.used("2026-11") == 0
    usage.add(120, "2026-11")
    usage.add(30, "2026-11")
    assert usage.used("2026-11") == 150 and speech.Usage(tmp_path / "speech-usage.json").used("2026-11") == 150
    assert usage.used("2026-12") == 0
    usage.add(5, "2026-12")
    assert usage.used("2026-12") == 5
    (tmp_path / "speech-usage.json").write_text("not json")
    assert usage.used("2026-12") == 0  # a broken file counts as nothing, and is written over
    usage.add(7, "2026-12")
    assert usage.used("2026-12") == 7


# --- through the core ---------------------------------------------------------------------------


def served(tmp_path: Path, monkeypatch, voice_toml: str, *, key: bool = True, fetch=None):
    """A core with the online voice set up, a stand-in for the voice service, and what each was sent."""
    import socket
    import threading

    from fakes import FakeLLM
    from fakes import text as says
    from abel_core import ipc, keys, settings
    from abel_core.agent import Agent, build_registry
    from abel_core.audit import AuditLog
    from abel_core.permissions import Policy
    from test_chat_commands import Client

    (tmp_path / "home").mkdir()
    config = tmp_path / "config"
    config.mkdir()
    files = settings.Files(config / "policy.toml", config / "cloud.toml", config / "brains.toml", config / "voice.toml", config / "keys.toml")
    files.voice.write_text(voice_toml)
    if key:
        keys.save_key(speech.KEY_NAME, FAKE_KEY + "-2", files.keys)
    sent, asked = [], []

    def fake_fetch(key_value, voice, model, words, **kw):
        sent.append({"key": key_value, "voice": voice, "model": model, "text": words})
        if fetch is not None:
            return fetch()
        return b"\x00\x01" * 12000

    monkeypatch.setattr(speech, "fetch", fake_fetch)
    voice_sock = tmp_path / "abel-voice.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(voice_sock))
    listener.listen(4)

    def voice_service() -> None:
        while True:
            conn, _ = listener.accept()
            with conn:
                request = json.loads(conn.recv(65536).split(b"\n")[0])
                asked.append(request)
                conn.sendall(b'{"ok": true, "sound": "voice", "typing_ms": 55.0}\n' if request["type"] == "play" else b'{"ok": true, "sound": "voice", "typing_ms": null}\n')

    threading.Thread(target=voice_service, daemon=True).start()
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    agent = Agent(FakeLLM(*(says("The capital is Lisbon, sir.") for _ in range(4))), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy)
    server = ipc.IpcServer(agent, tmp_path / "abel.sock", notify_path=tmp_path / "abel-notify.sock", voice_path=voice_sock, files=files)
    server.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, agent, Client(tmp_path / "abel.sock"), sent, asked


ONLINE = 'sound = "elevenlabs"\neleven_voice = "Abc123Def456Ghi789Jk"\neleven_monthly_chars = 1000\n'


def test_a_spoken_answer_is_fetched_played_and_counted(tmp_path, monkeypatch) -> None:
    server, agent, her, sent, asked = served(tmp_path, monkeypatch, ONLINE)
    try:
        her.send({"type": "user_message", "text": "capital of Portugal?", "spoken": True})
        assert her.until("assistant_message")["typing_ms"] == 55.0
        assert sent == [{"key": FAKE_KEY + "-2", "voice": "Abc123Def456Ghi789Jk", "model": "eleven_flash_v2_5", "text": "The capital is Lisbon, sir."}]
        (play,) = asked
        assert play["type"] == "play" and play["chars"] == 27 and Path(play["file"]).parent == tmp_path / "abel-speech"
        assert speech.Usage(tmp_path / "speech-usage.json").used() == 27
        log = (tmp_path / "audit.jsonl").read_text()
        assert '"voice_run"' in log and FAKE_KEY + "-2" not in log and "Lisbon" not in log.split('"voice_run"')[1].split("\n")[0]
        her.send({"type": "user_message", "text": "and typed?"})  # typed: nothing is fetched, nothing costs
        assert her.until("assistant_message")["typing_ms"] is None and len(sent) == 1
    finally:
        server.close()


def test_what_must_stay_on_the_machine_is_said_with_the_local_voice(tmp_path, monkeypatch) -> None:
    server, agent, her, sent, asked = served(tmp_path, monkeypatch, ONLINE)
    try:
        agent._local_only_seen = True  # the conversation read a local-only folder
        her.send({"type": "user_message", "text": "what do my notes say?", "spoken": True})
        her.until("assistant_message")
        assert sent == [] and [a["type"] for a in asked] == ["speak"]
        assert not any(m.get("type") == "notice" for m in her.seen) if hasattr(her, "seen") else True  # a quiet reason: no fuss
    finally:
        server.close()


def test_a_failure_falls_back_to_the_local_voice_and_is_told_once(tmp_path, monkeypatch) -> None:
    def refuse():
        raise speech.SpeechError("bad_key", "The online voice did not work: its key was not accepted.")

    server, agent, her, sent, asked = served(tmp_path, monkeypatch, ONLINE, fetch=refuse)
    try:
        for _ in range(2):
            her.send({"type": "user_message", "text": "capital of Portugal?", "spoken": True})
            her.until("assistant_message")
        assert [a["type"] for a in asked] == ["speak", "speak"] and speech.Usage(tmp_path / "speech-usage.json").used() == 0
        assert server._voice_told == {"bad_key"}  # said once, not with every answer
    finally:
        server.close()


def test_without_a_key_or_past_the_months_limit_nothing_is_fetched(tmp_path, monkeypatch) -> None:
    server, agent, her, sent, asked = served(tmp_path, monkeypatch, ONLINE, key=False)
    try:
        her.send({"type": "user_message", "text": "capital of Portugal?", "spoken": True})
        her.until("assistant_message")
        assert sent == [] and server._voice_told == {"no_key"}
    finally:
        server.close()
    other = tmp_path / "second"
    other.mkdir()
    server, agent, her, sent, asked = served(other, monkeypatch, ONLINE.replace("1000", "10"))
    try:
        her.send({"type": "user_message", "text": "capital of Portugal?", "spoken": True})
        her.until("assistant_message")
        assert sent == [] and server._voice_told == {"over_limit"}
    finally:
        server.close()


def test_her_name_is_said_as_a_word_not_spelled_out() -> None:
    assert speech.spoken_text("ABEL here. **ABEL's** log is in order.") == "Abel here. Abel's log is in order."


def test_a_refusal_keeps_the_service_s_own_word_for_the_log_and_nothing_longer() -> None:
    def refuse(body: bytes):
        return lambda *args: (402, body)

    with pytest.raises(speech.SpeechError) as told:
        speech.fetch("k" * 20, "A" * 20, "eleven_flash_v2_5", "hello", send=refuse(b'{"detail": {"status": "payment_required", "message": "a long sentence"}}'))
    assert told.value.code == "payment" and told.value.reason == "payment_required" and "not in your plan" in str(told.value)
    for body in (b"", b"not json", b'{"detail": "text"}', b'{"detail": {"status": "Has Spaces And More"}}', b"[1]"):
        with pytest.raises(speech.SpeechError) as told:
            speech.fetch("k" * 20, "A" * 20, "eleven_flash_v2_5", "hello", send=refuse(body))
        assert told.value.reason == ""


def test_the_voice_can_be_tried_by_command_with_what_is_set(tmp_path, monkeypatch) -> None:
    server, agent, her, sent, asked = served(tmp_path, monkeypatch, ONLINE)
    try:
        her.send({"type": "command", "text": "/voice test"})
        assert her.until("command_result")["text"] == "That is how I sound."
        assert [s["text"] for s in sent] == ["This is how I sound."] and [a["type"] for a in asked] == ["play"]  # the online voice, as it is chosen
        assert speech.Usage(tmp_path / "speech-usage.json").used() == len("This is how I sound.")
    finally:
        server.close()


def test_the_voice_test_uses_the_local_voice_when_that_is_set(tmp_path, monkeypatch) -> None:
    server, agent, her, sent, asked = served(tmp_path, monkeypatch, 'sound = "blips"\n')
    try:
        her.send({"type": "command", "text": "/voice test"})
        assert her.until("command_result")["text"] == "That is how I sound."
        assert sent == [] and asked == [{"type": "speak", "text": "This is how I sound.", "force": True}]
    finally:
        server.close()
