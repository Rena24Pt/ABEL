"""Tests for settings over the socket: reading them, changing one (with a card when it widens), storing a key."""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import pytest

from abel_core import keys, settings
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.chats import Chats
from abel_core.context import Context
from abel_core.ipc import PROTOCOL, IpcServer
from abel_core.permissions import Policy
from abel_core.settings import Files

from fakes import FakeLLM, calls, text
from test_chat_commands import Client

FAKE_KEY = "sk-not-a-real-key-123"


class World:
    """A core serving settings from files under a temporary folder."""

    def __init__(self, tmp_path: Path, *script, timeout: float = 5.0) -> None:
        self.tmp, self.home, cfg = tmp_path, tmp_path / "home", tmp_path / "cfg"
        for folder in (self.home / "docs", cfg, tmp_path / "etc"):
            folder.mkdir(parents=True)
        self.files = Files(cfg / "policy.toml", cfg / "cloud.toml", cfg / "brains.toml", cfg / "voice.toml", cfg / "keys.toml")
        self.files.policy.write_text('# by hand\n[assistant]\nnotes_file = "~/notes.md"\naddress = "sir"\n\n[dont_ask]\nopen_app = true\n')
        self.llm, self.audit_path, self.context, self.builds, self.fail_rebuild = FakeLLM(*script), tmp_path / "audit.jsonl", Context(), 0, False
        self.store = Chats(tmp_path / "state" / "chats.db")
        self.server = IpcServer(self.build(), tmp_path / "abel.sock", confirm_timeout_s=timeout, notify_path=tmp_path / "abel-notify.sock",
                                files=self.files, rebuild=self.build)  # fmt: skip
        self.server.start()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.her = Client(tmp_path / "abel.sock")

    def build(self) -> Agent:
        self.builds += 1
        if self.fail_rebuild:
            raise RuntimeError("cannot start with these settings")
        policy = Policy.load(home=self.home, etc=self.tmp / "etc", config_path=self.files.policy)
        agent = Agent(self.llm, build_registry(policy, assistant=True, context=Context()), AuditLog(self.audit_path), policy=policy, context=Context())
        agent.chats = self.store
        return agent

    def events(self, kind: str) -> list[dict]:
        if not self.audit_path.exists():
            return []
        return [e for e in map(json.loads, self.audit_path.read_text().splitlines()) if e.get("event") == kind]

    def set(self, field: str, value, answer: bool | None = None) -> list[dict]:
        """Send one change; answer a card if one comes. Returns the messages up to the result."""
        self.her.send({"type": "settings_set", "field": field, "value": value})
        seen = []
        while True:
            message = self.her.read()
            seen.append(message)
            if message["type"] == "confirm_request" and answer is not None:
                self.her.send({"type": "confirm_response", "id": message["id"], "approved": answer})
            if message["type"] in ("settings_done", "error"):
                return seen


@pytest.fixture
def world(tmp_path: Path):
    made = []

    def make(*script, **kw) -> World:
        made.append(World(tmp_path, *script, **kw))
        return made[-1]

    yield make
    for w in made:
        w.server.close()


def fields(message: dict) -> dict:
    return {f["id"]: f for s in message["sections"] for f in s["fields"]}


def test_the_settings_are_listed(world) -> None:
    w = world()
    assert w.her.hello["protocol"] == PROTOCOL == 28
    w.her.send({"type": "settings_get"})
    listed = w.her.until("settings")
    by_id = fields(listed)
    assert by_id["dont_ask.open_app"]["value"] is True and by_id["assistant.address"]["value"] == "sir"
    assert set(by_id["dont_ask.open_app"]) == {"id", "label", "kind", "value", "choices", "help", "asks"}
    assert {s["id"] for s in listed["sections"]} >= {"assistant", "deny", "dont_ask", "cloud", "voice"} and all(s["title"] for s in listed["sections"])


def test_a_change_that_does_not_widen_is_made_at_once(world) -> None:
    w = world()
    seen = w.set("dont_ask.open_app", False)
    assert [m["type"] for m in seen] == ["settings_done"] and seen[0] == {"type": "settings_done", "field": "dont_ask.open_app", "ok": True, "asked": False}
    assert fields(w.her.until("settings"))["dont_ask.open_app"]["value"] is False  # a fresh list follows
    assert "open_app = false" in w.files.policy.read_text() and w.files.policy.with_name("policy.toml.by-hand").read_text().startswith("# by hand")
    changed = w.events("setting_changed")
    assert len(changed) == 1 and (changed[0]["field"], changed[0]["asked"], changed[0]["old"], changed[0]["new"]) == ("dont_ask.open_app", False, True, False)


def test_a_long_value_is_logged_cut_short() -> None:
    from abel_core.ipc import _logged_value

    assert _logged_value(["a.example", "b.example"]) == ["a.example", "b.example"] and _logged_value(3) == 3 and _logged_value(None) is None
    long = _logged_value([f"site{n}.example" for n in range(100)])
    assert isinstance(long, str) and len(long) <= 220 and long.endswith("(cut)")
    assert _logged_value("x" * 500) == "x" * 200 + "… (cut)"


def test_a_rebuild_remembers_the_brain_before_a_folder_s_own(world) -> None:
    w = world()
    w.server.agent._before_folder = "local"
    w.set("dont_ask.open_app", False)
    assert w.builds == 2 and w.server.agent._before_folder == "local", "/reset still goes back after a change of settings"


def test_a_change_that_widens_asks_and_yes_makes_it(world) -> None:
    w = world()
    seen = w.set("dont_ask.add_note", True, answer=True)
    card = next(m for m in seen if m["type"] == "confirm_request")
    assert card["action"] == "setting" and card["level"] == "change" and "Adding a line" in card["summary"]
    details = dict(map(tuple, card["details"]))
    assert (details["Now"], details["After"]) == ("off", "on") and "This lets" in details
    assert seen[-1] == {"type": "settings_done", "field": "dont_ask.add_note", "ok": True, "asked": True}
    assert "add_note = true" in w.files.policy.read_text() and w.events("setting_changed")[0]["asked"] is True


def test_no_makes_nothing_happen(world) -> None:
    w = world()
    before = w.files.policy.read_bytes()
    seen = w.set("dont_ask.add_note", True, answer=False)
    assert seen[-1]["type"] == "error" and seen[-1]["code"] == "declined"
    assert w.files.policy.read_bytes() == before and not w.files.policy.with_name("policy.toml.bak").exists()
    assert w.events("setting_changed") == [] and w.events("setting_refused")[0]["code"] == "declined" and w.builds == 1


def test_no_answer_makes_nothing_happen(world) -> None:
    w = world(timeout=0.3)
    before = w.files.policy.read_bytes()
    seen = w.set("dont_ask.add_note", True, answer=None)  # the card is left unanswered
    assert seen[-1]["code"] == "declined" and w.files.policy.read_bytes() == before


def test_a_lost_connection_while_the_card_is_open_makes_nothing_happen(world) -> None:
    w = world()
    before = w.files.policy.read_bytes()
    w.her.send({"type": "settings_set", "field": "dont_ask.add_note", "value": True})
    w.her.until("confirm_request")
    w.her.file.close()  # both: a socket with a file object on it stays open until the file is closed too
    w.her.sock.close()
    again = None
    for _ in range(50):  # the server lets go of the old connection, then takes a new one
        try:
            again = Client(w.tmp / "abel.sock")
            if again.hello.get("type") == "hello":
                break
        except OSError:
            pass
        threading.Event().wait(0.1)
    assert again is not None and w.files.policy.read_bytes() == before and w.events("setting_changed") == []


def test_the_change_is_in_use_right_away(world) -> None:
    w = world(calls(("add_note", {"text": "buy milk"})), text("Noted, sir."))
    w.set("dont_ask.add_note", True, answer=True)
    w.her.until("settings")
    w.her.send({"type": "user_message", "text": "note: buy milk"})
    kinds = []
    while "assistant_message" not in kinds:
        kinds.append(w.her.read()["type"])
    assert "confirm_request" not in kinds and "buy milk" in (w.home / "notes.md").read_text()


def test_the_conversation_and_the_current_folder_survive_a_change(world) -> None:
    w = world(text("Hello, sir."))
    w.her.send({"type": "user_message", "text": "hi"})
    w.her.until("assistant_message")
    w.server.agent.context.change(w.server.agent.policy, str(w.home / "docs"))
    first = w.server.agent
    w.set("assistant.address", "boss")
    assert w.server.agent is not first and w.builds == 2
    assert w.server.agent.history == [("hi", "Hello, sir.")] and w.server.agent.context.cwd == (w.home / "docs").resolve()
    assert w.server.agent.rest is first.rest and w.server.agent.policy.address == "boss"


def test_a_change_that_cannot_be_taken_into_use_is_put_back(world) -> None:
    w = world()
    before, first = w.files.policy.read_bytes(), w.server.agent
    w.fail_rebuild = True
    seen = w.set("assistant.address", "boss")
    assert seen[-1]["type"] == "error" and seen[-1]["code"] == "not_applied" and "cannot start" not in json.dumps(seen)
    assert w.files.policy.read_bytes() == before and w.server.agent is first
    assert w.events("setting_refused")[0]["code"] == "not_applied" and w.events("setting_changed") == []
    w.fail_rebuild = False
    assert w.set("assistant.address", "boss")[-1]["ok"] is True  # and she keeps serving


@pytest.mark.parametrize("message", [
    {"type": "settings_set", "field": "nosuch.thing", "value": True}, {"type": "settings_set", "field": "dont_ask.open_app", "value": "yes"},
    {"type": "settings_set", "field": "dont_ask.open_app", "value": True, "extra": 1}, {"type": "settings_set", "field": "dont_ask.open_app"},
    {"type": "settings_set", "field": "x" * 5000, "value": True}, {"type": "settings_set", "field": "dont_ask.git_push", "value": True},
    {"type": "settings_set", "field": "dont_ask.open_app", "value": {"a": 1}}, {"type": "settings_get", "extra": 1},
    {"type": "settings_set", "field": "dont_ask.open_app", "value": True},  # it is on already
])  # fmt: skip
def test_bad_requests_are_refused_without_side_effects(world, message) -> None:
    w = world()
    before = w.files.policy.read_bytes()
    w.her.send(message)
    assert w.her.until("error")["code"] in ("bad_message", "unknown_setting", "bad_value", "unchanged")
    assert w.files.policy.read_bytes() == before and w.builds == 1


def test_a_key_is_stored_and_never_comes_back(world, capfd) -> None:
    w = world()
    w.her.send({"type": "key_set", "name": "venice", "value": FAKE_KEY})
    seen = [w.her.read()]
    while seen[-1]["type"] not in ("settings_done", "error"):
        seen.append(w.her.read())
    assert seen[-1] == {"type": "settings_done", "field": "keys.venice", "ok": True, "asked": False}
    assert keys.has_key("venice", w.files.keys) and keys.read_key("venice", w.files.keys) == FAKE_KEY
    w.her.send({"type": "settings_get"})
    seen.append(w.her.until("settings"))
    out = capfd.readouterr()
    assert FAKE_KEY not in json.dumps(seen) and FAKE_KEY not in w.audit_path.read_text() and FAKE_KEY not in out.out + out.err
    assert [(e["field"], "new" in e, "old" in e) for e in w.events("setting_changed")] == [("keys.venice", False, False)]


@pytest.mark.parametrize("bad", [{"name": "venice", "value": ""}, {"name": "venice", "value": "x" * 513}, {"name": "venice", "value": "a\nb" + FAKE_KEY},
                                 {"name": "Bad Name", "value": FAKE_KEY}, {"name": "venice", "value": FAKE_KEY, "extra": 1}, {"name": "venice"},
                                 {"name": "../x", "value": FAKE_KEY}, {"name": "venice", "value": FAKE_KEY + "\x00"}, {"name": "venice", "value": 5}])  # fmt: skip
def test_a_bad_key_message_is_refused_and_the_value_is_not_echoed(world, bad) -> None:
    w = world()
    w.her.send({"type": "key_set", **bad})
    error = w.her.until("error")
    assert error["code"] == "bad_message"  # refused as a message, before anything looks at the value
    assert FAKE_KEY not in json.dumps(error) and not keys.has_key("venice", w.files.keys)
    assert not w.audit_path.exists() or FAKE_KEY not in w.audit_path.read_text()


def test_settings_messages_are_refused_on_the_notice_socket(world) -> None:
    w = world()
    before = w.files.policy.read_bytes()
    for message in [{"type": "settings_set", "field": "dont_ask.open_app", "value": False}, {"type": "key_set", "name": "venice", "value": FAKE_KEY}, {"type": "settings_get"}]:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(5)
            sock.connect(str(w.tmp / "abel-notify.sock"))
            sock.sendall(json.dumps(message).encode() + b"\n")
            assert json.loads(sock.recv(65536).split(b"\n")[0])["type"] == "error"
    assert w.files.policy.read_bytes() == before and not keys.has_key("venice", w.files.keys)


def test_no_tool_can_change_a_setting(tmp_path) -> None:
    (tmp_path / "home").mkdir()
    registry = build_registry(Policy.default(home=tmp_path / "home", etc=tmp_path / "etc"), assistant=True)
    assert not [name for name in registry.names() if "setting" in name or "key" in name or "brain" in name or "policy" in name]


def test_without_settings_files_the_messages_say_so(tmp_path) -> None:
    (tmp_path / "home").mkdir()
    policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
    server = IpcServer(Agent(FakeLLM(), build_registry(policy), AuditLog(tmp_path / "audit.jsonl"), policy=policy), tmp_path / "abel.sock")
    server.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        her = Client(tmp_path / "abel.sock")
        for message in [{"type": "settings_get"}, {"type": "settings_set", "field": "assistant.address", "value": "x"}, {"type": "key_set", "name": "venice", "value": FAKE_KEY}]:
            her.send(message)
            assert her.until("error")["code"] == "not_available"
    finally:
        server.close()


def test_a_voice_change_asks_the_voice_service_to_read_its_file_again(world) -> None:
    w = world()
    heard, listener = [], socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(w.tmp / "abel-voice.sock"))
    listener.listen(1)

    def voice() -> None:
        conn, _ = listener.accept()
        heard.append(json.loads(conn.recv(4096)))
        conn.sendall(b'{"ok": true, "state": "idle", "restart_needed": false}\n')
        conn.close()

    threading.Thread(target=voice, daemon=True).start()
    w.server.voice_path = w.tmp / "abel-voice.sock"
    assert w.set("voice.volume", 0.7)[-1]["ok"] is True
    assert heard == [{"type": "reload"}] and w.builds == 1 and "volume = 0.7" in w.files.voice.read_text()  # no rebuild for the voice
    w.server.voice_path = w.tmp / "nobody-there.sock"
    assert w.set("voice.volume", 0.5)[-1]["ok"] is True  # a voice service that is not running is not an error


def test_after_a_change_he_can_still_ask_for_a_yes(world) -> None:
    # The rebuilt agent must keep the connection to the person: without it every later change would be refused unseen.
    w = world(calls(("add_note", {"text": "buy milk"})), text("Very good, sir."))
    w.set("assistant.address", "boss")
    w.her.until("settings")
    w.her.send({"type": "user_message", "text": "note: buy milk"})
    card = w.her.until("confirm_request")
    assert card["action"] == "add_note"  # not switched to "don't ask", so it asks, and the card arrives
    w.her.send({"type": "confirm_response", "id": card["id"], "approved": False})
    w.her.until("assistant_message")


# --- /brain add and /brain remove from the chat box -----------------------------------------------------

BRAINS_FILE = ('[defaults]\nchat = "local"\ncloud = "claude"\n\n[brains.local]\nkind = "tools"\nurl = "http://127.0.0.1:8080/v1"\n\n'
               '[brains.claude]\nkind = "claude-code"\n\n[brains.spare]\nkind = "claude-code"\nmodel = "haiku"\n')  # fmt: skip


def command(w: World, line: str, answer: bool | None = None) -> list[dict]:
    w.her.send({"type": "command", "text": line, "menus": True})
    seen = []
    while True:
        message = w.her.read()
        seen.append(message)
        if message["type"] == "confirm_request" and answer is not None:
            w.her.send({"type": "confirm_response", "id": message["id"], "approved": answer})
        if message["type"] in ("command_result", "error", "menu"):
            return seen


def test_a_brain_is_added_from_the_chat_box_after_a_yes(world) -> None:
    from abel_core.brains import Brains

    w = world()
    w.files.brains.write_text(BRAINS_FILE)
    seen = command(w, "/brain add --kind codex --model gpt-5.5-codex mycodex", answer=True)
    card = next(m for m in seen if m["type"] == "confirm_request")
    details = dict(map(tuple, card["details"]))
    assert "mycodex" in card["summary"] and 'kind = "codex"' in details["Will be written"] and "leave" in details["This lets"]
    assert seen[-1]["type"] == "command_result" and "mycodex" in seen[-1]["text"] and "/cloud --brain mycodex" in seen[-1]["text"]
    after = Brains.load(config_path=w.files.brains, env={})
    assert after.all["mycodex"].model == "gpt-5.5-codex" and w.events("setting_changed")[0]["field"] == "brains.mycodex" and w.builds == 2


def test_a_no_adds_nothing_and_even_a_local_brain_asks(world) -> None:
    w = world()
    w.files.brains.write_text(BRAINS_FILE)
    seen = command(w, "/brain add --kind tools --url http://localhost:1234/v1 qwen", answer=False)
    assert any(m["type"] == "confirm_request" for m in seen) and seen[-1]["type"] == "error" and seen[-1]["code"] == "declined"
    assert w.files.brains.read_text() == BRAINS_FILE and w.builds == 1


def test_a_brain_is_removed_after_a_yes_and_the_ones_he_needs_cannot_be(world) -> None:
    from abel_core.brains import Brains

    w = world()
    w.files.brains.write_text(BRAINS_FILE)
    refused = command(w, "/brain remove local", answer=True)
    assert [m["type"] for m in refused if m["type"] != "state"] == ["command_result"] and "starts" in refused[-1]["text"]  # no card for what is refused anyway
    seen = command(w, "/brain remove spare", answer=True)
    assert any(m["type"] == "confirm_request" for m in seen) and "spare" in seen[-1]["text"]
    assert set(Brains.load(config_path=w.files.brains, env={}).all) == {"local", "claude"}


@pytest.mark.parametrize("line", ["/brain add --kind codex", "/brain add --kind sideways x", "/brain add --kind codex claude", "/brain remove", "/brain remove nosuch",
                                  "/brain add --kind tools --url ftp://x y"])  # fmt: skip
def test_bad_add_and_remove_lines_explain_themselves_and_change_nothing(world, line) -> None:
    w = world()
    w.files.brains.write_text(BRAINS_FILE)
    seen = command(w, line, answer=True)
    assert seen[-1]["type"] == "command_result" and seen[-1]["text"] and not any(m["type"] == "confirm_request" for m in seen)
    assert w.files.brains.read_text() == BRAINS_FILE


def test_a_value_that_cannot_be_encoded_is_refused_and_he_keeps_serving(world) -> None:
    w = world()
    w.her.file.write(b'{"type": "settings_set", "field": "assistant.notes_file", "value": "~/a\\ud800.md"}\n')
    w.her.file.flush()
    assert w.her.until("error")["code"] in ("bad_value", "bad_message")
    assert w.set("assistant.address", "boss")[-1]["ok"] is True


# --- saved chats over the socket ------------------------------------------------------------------------


def test_a_chat_is_opened_from_the_chat_box_and_the_next_message_is_kept_in_it(world) -> None:
    w = world(text("As I said, sir."))
    chat = w.store.create("Subnets", None, [("what is a subnet?", "A range, sir.")], local_only=False)
    seen = command(w, "/chats")
    assert seen[-1]["type"] == "menu" and seen[-1]["title"] == "CHATS"
    assert "Continuing chat 1" in command(w, f"/chats open {chat.id}")[-1]["text"]
    w.her.send({"type": "user_message", "text": "remind me"})
    w.her.until("assistant_message")
    assert [t.question for t in w.store.turns(chat.id)] == ["what is a subnet?", "remind me"]


def test_a_settings_change_in_the_middle_of_a_saved_chat_keeps_the_chat(world) -> None:
    w = world(text("One."), text("Two."))
    w.her.send({"type": "user_message", "text": "hello there"})
    w.her.until("assistant_message")
    assert "Saved as chat 1" in command(w, "/save")[-1]["text"]
    w.set("assistant.address", "boss")
    w.her.until("settings")
    assert w.server.agent.saved is not None and w.server.agent.saved.id == 1
    w.her.send({"type": "user_message", "text": "and now?"})
    w.her.until("assistant_message")
    assert w.store.get(1).turns == 2


def test_a_store_that_breaks_is_said_once(world) -> None:
    import os

    w = world(text("One."), text("Two."), text("Three."))
    w.her.send({"type": "user_message", "text": "hello there"})
    w.her.until("assistant_message")
    command(w, "/save")
    os.chmod(w.store.path, 0o400)
    os.chmod(w.store.path.parent, 0o500)
    try:
        w.her.send({"type": "user_message", "text": "second"})
        notice = w.her.until("notice")
        assert notice["title"] == "Saved chats" and "no longer being saved" in notice["text"]
        w.her.send({"type": "user_message", "text": "third"})
        kinds = []
        while "assistant_message" not in kinds:
            kinds.append(w.her.read()["type"])
        w.her.send({"type": "command", "text": "/help"})
        while "command_result" not in kinds:
            kinds.append(w.her.read()["type"])  # every message, so that a second notice cannot slip by
        assert "notice" not in kinds
    finally:
        os.chmod(w.store.path.parent, 0o700)
        os.chmod(w.store.path, 0o600)


def test_he_knows_that_the_conversation_is_a_saved_chat(world) -> None:
    w = world(text("One."), text("Two."))
    w.her.send({"type": "user_message", "text": "hello there"})
    w.her.until("assistant_message")
    assert "saved chat" not in w.llm.calls[-1]["messages"][0]["content"]
    command(w, "/save My networking chat")
    w.her.send({"type": "user_message", "text": "is this saved?"})
    w.her.until("assistant_message")
    assert "This conversation is the saved chat 'My networking chat'" in w.llm.calls[-1]["messages"][0]["content"]


class _Session:
    """Only what carrying the brain over uses."""

    def __init__(self, brains: dict, asked=(), default="local", rest=None) -> None:
        self.brains, self._asked, self.switched, self._default, self._rest = brains, set(asked), [], default, rest

    def default_brain(self):
        return self._default

    def stand_in(self):
        return self._rest

    def _chat_brain(self, name):
        return self.brains[name]

    def _must_ask(self, brain) -> bool:
        return brain.ask == "always" or (brain.ask == "session" and brain.name not in self._asked)

    def switch(self, agent, name, *, asked=False):
        self.switched.append((name, asked))
        agent.brain = self.brains[name]


@pytest.mark.parametrize(("ask", "said_yes", "kept"), [("session", True, True), ("never", False, True), ("session", False, False), ("always", True, False)])
def test_a_rebuild_keeps_the_brain_she_thought_with(ask, said_yes, kept) -> None:
    from types import SimpleNamespace

    from abel_core.ipc import _carry_brain

    brains = {"local": SimpleNamespace(name="local", location="local", ask="never"), "far": SimpleNamespace(name="far", location="remote", ask=ask)}
    old = SimpleNamespace(brain=brains["far"], session=_Session(brains, ["far"] if said_yes else []))
    new = SimpleNamespace(brain=brains["local"], session=_Session(brains))
    assert _carry_brain(old, new) is kept
    assert new.brain.name == ("far" if kept else "local")
    old = SimpleNamespace(brain=brains["local"], session=_Session(brains))
    assert _carry_brain(old, SimpleNamespace(brain=brains["local"], session=_Session(brains))) is True  # nothing to carry


def test_a_new_default_brain_or_stand_in_is_taken_not_the_old_one() -> None:
    from types import SimpleNamespace

    from abel_core.ipc import _carry_brain

    brains = {name: SimpleNamespace(name=name, location="local", ask="never") for name in ("qwen", "inkling", "far", "near")}
    # She was on the old default: the new default is what the change was for.
    old = SimpleNamespace(brain=brains["qwen"], session=_Session(brains, default="qwen"))
    new = SimpleNamespace(brain=brains["inkling"], session=_Session(brains, default="inkling"))
    assert _carry_brain(old, new) is False and new.brain.name == "inkling"
    # Resting on the old stand-in: she rests on the new one.
    old = SimpleNamespace(brain=brains["far"], session=_Session(brains, default="qwen", rest="far"))
    new = SimpleNamespace(brain=brains["qwen"], session=_Session(brains, default="qwen", rest="near"))
    assert _carry_brain(old, new) is True and new.brain.name == "near"


def test_settings_rebuild_revokes_pending_local_work(world):
    from abel_core.llm import LLMUnavailableError
    from abel_core.local_request import LocalRequest

    w = world()
    pending = LocalRequest.capture(w.server.agent)
    assert w.set("dont_ask.open_app", False)[-1]["ok"]
    with pytest.raises(LLMUnavailableError, match="local"):
        pending.chat([{"role": "user", "content": "synthetic"}])
    assert not w.llm.calls
