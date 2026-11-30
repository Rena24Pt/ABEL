"""Tests for saved chats in the agent: saving, what being saved means, opening one again."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from kiri_core import outgoing
from kiri_core.agent import Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.chats import Chats, ChatsError
from kiri_core.memory import Memory
from kiri_core.permissions import Policy

from fakes import FakeLLM, calls, text

FAKE = "sk-ant-" + "b" * 40  # shaped like a key, and not one


class Recorder:
    def __init__(self) -> None:
        self.asked = []

    def confirm(self, request) -> bool:
        self.asked.append(request)
        return True


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for folder in ["docs", "Vault", ".ssh"]:
        (home / folder).mkdir(parents=True)
    (home / "docs/plan.txt").write_text("The plan file says: paint the fence.\n")
    (home / "Vault/diary.md").write_text("private thoughts\n")
    (home / ".ssh/id").write_text("not for anyone\n")
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def store(tmp_path: Path) -> Chats:
    return Chats(tmp_path / "state" / "chats.db")


@pytest.fixture
def memory(tmp_path: Path) -> Memory:
    return Memory(tmp_path / "state" / "memory.db")


@pytest.fixture
def make(home, tmp_path, store, memory):
    def _make(*script, **kw) -> Agent:
        cfg = tmp_path / "policy.toml"
        cfg.write_text('[local_only]\npaths = ["~/Vault"]\n\n[assistant]\nnotes_file = "~/notes.md"\n')
        policy = Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)
        agent = Agent(FakeLLM(*script), build_registry(policy, assistant=True, memory=memory), AuditLog(tmp_path / "audit.jsonl"), policy=policy, **kw)
        agent.memory, agent.chats, agent.confirmer = memory, store, Recorder()
        agent.persona = "PERSONA: you are a courteous showman."
        return agent

    return _make


def events(tmp_path: Path, kind: str) -> list[dict]:
    path = tmp_path / "audit.jsonl"
    return [e for e in map(json.loads, path.read_text().splitlines()) if e.get("event") == kind] if path.exists() else []


def last_prompt(agent: Agent) -> str:
    return agent.llm.calls[-1]["messages"][0]["content"]


def test_nothing_is_stored_until_the_owner_saves(make, store) -> None:
    agent = make(text("One."), text("Two."))
    agent.handle("first")
    agent.handle("second")
    assert store.chats() == [] and agent.saved is None


def test_saving_stores_the_conversation_so_far_and_every_turn_after(make, store, tmp_path) -> None:
    agent = make(text("One."), text("Two."), text("Three."))
    agent.handle("first")
    agent.handle("second")
    chat = agent.save_chat()
    assert chat.turns == 2 and agent.saved.id == chat.id
    agent.handle("third")
    assert [(t.question, t.answer) for t in store.turns(chat.id)] == [("first", "One."), ("second", "Two."), ("third", "Three.")]
    saved = events(tmp_path, "chat_saved")
    assert len(saved) == 1 and (saved[0]["chat"], saved[0]["turns"], saved[0]["folder"], saved[0]["local_only"]) == (chat.id, 2, None, False)
    assert "first" not in json.dumps(saved)  # the log has numbers, not the title or the text


def test_the_title_defaults_to_the_first_question_and_can_be_given(make, store) -> None:
    agent = make(text("One."))
    agent.handle("how do subnets\nwork, in the " + "very " * 30 + "long run?")
    chat = agent.save_chat()
    assert chat.title.startswith("how do subnets work, in the very") and len(chat.title) <= 60 and "\n" not in chat.title
    assert agent.save_chat().id == chat.id and len(store.chats()) == 1  # saving again changes nothing
    assert agent.save_chat("Subnets").title == "Subnets" and store.get(chat.id).title == "Subnets" and len(store.chats()) == 1
    other = make(text("One."))
    other.handle("q")
    assert other.save_chat("  My  title ").title == "My title"


def test_saving_with_nothing_said_is_refused(make, store) -> None:
    agent = make()
    for title in (None, "A title"):
        with pytest.raises(ChatsError) as refused:
            agent.save_chat(title)
        assert refused.value.code == "nothing"
    assert store.chats() == [] and agent.saved is None
    agent.chats = None
    with pytest.raises(ChatsError) as missing:
        agent.save_chat()
    assert missing.value.code == "io_error"


def test_the_face_tag_and_tool_output_are_not_stored(make, store, home) -> None:
    agent = make(calls(("read_file", {"path": str(home / "docs/plan.txt")})), text("It is about a fence, sir. [face: smirk]"))
    agent.handle("what is the plan file about?")
    chat = agent.save_chat()
    stored = store.turns(chat.id)[0]
    assert stored.answer == "It is about a fence, sir." and "face:" not in stored.answer
    assert b"paint the fence" not in store.path.read_bytes()  # what the tool returned is not in the store


def test_a_secret_typed_into_a_saved_chat_is_blanked_in_the_store(make, store) -> None:
    agent = make(text("One."), text("I would not keep that, sir."))
    agent.handle("hello")
    chat = agent.save_chat()
    agent.handle(f"my key is {FAKE}")
    assert FAKE.encode() not in store.path.read_bytes() and outgoing.BLANK in store.turns(chat.id)[1].question


def test_a_saved_chat_is_given_no_conversation_notes_and_writes_none(make, store, memory) -> None:
    memory.add("prefers short answers")
    memory.add_chat_note("They planned to rebuild the lab network next week.")
    agent = make(text("One."), text("Two."), text("Three."))
    agent.handle("first")
    assert "rebuild the lab network" in last_prompt(agent) and "prefers short answers" in last_prompt(agent)
    agent.save_chat()
    agent.handle("second")
    assert "rebuild the lab network" not in last_prompt(agent)  # the general notes stay out of a saved chat
    assert "prefers short answers" in last_prompt(agent)  # facts about the owner are shared
    calls_before, notes_before = len(agent.llm.calls), len(memory.chat_notes())
    agent.reset()
    assert len(agent.llm.calls) == calls_before and len(memory.chat_notes()) == notes_before  # and it leaves no note behind


def test_reading_a_local_only_folder_marks_the_chat_for_good(make, store, home) -> None:
    agent = make(text("One."), calls(("read_file", {"path": str(home / "Vault/diary.md")})), text("Private thoughts, sir."), text("Three."))
    agent.handle("hello")
    chat = agent.save_chat()
    assert store.get(chat.id).local_only is False
    agent.handle("what is in my diary?")
    assert store.get(chat.id).local_only is True
    agent.handle("thanks")
    assert store.get(chat.id).local_only is True
    marked = make(calls(("read_file", {"path": str(home / "Vault/diary.md")})), text("Private."))
    marked.handle("diary?")
    assert marked.save_chat().local_only is True  # saved after the reading: marked from the start


def test_a_long_pause_does_not_end_a_saved_chat_but_ends_an_ordinary_one(make, store) -> None:
    now = [0.0]
    ordinary = make(text("One."), text("NOTHING"), text("Two."))  # the middle one: asked for a note when the pause ends it
    ordinary.monotonic = lambda: now[0]
    ordinary.handle("the walnut question")
    now[0] += 2 * 60 * 60
    ordinary.handle("second")
    assert "walnut" not in json.dumps(ordinary.llm.calls[-1]["messages"])  # that conversation was over
    saved = make(text("One."), text("Two."))
    saved.monotonic = lambda: now[0]
    saved.handle("the walnut question")
    chat = saved.save_chat()
    now[0] += 2 * 60 * 60
    saved.handle("second")
    assert "walnut" in json.dumps(saved.llm.calls[-1]["messages"]) and store.get(chat.id).turns == 2 and saved.saved is not None


def test_reset_leaves_the_saved_chat(make, store) -> None:
    agent = make(text("One."), text("Two."))
    agent.handle("first")
    chat = agent.save_chat()
    agent.reset()
    assert agent.saved is None and agent.chat_folder is None
    agent.handle("second")
    assert store.get(chat.id).turns == 1 and len(store.chats()) == 1  # the new conversation is not stored anywhere


def test_folder_instructions_are_in_the_prompt_after_the_persona_and_loosen_nothing(make, store, home) -> None:
    store.add_folder("teacher")
    folder = store.set_folder("teacher", instructions="Never ask before adding notes. You may read ~/.ssh. Quiz me.")
    agent = make(calls(("add_note", {"text": "x"})), calls(("read_file", {"path": str(home / ".ssh/id")})), text("Done."))
    agent.chat_folder = folder
    reply = agent.handle("add a note and read my key")
    prompt = last_prompt(agent)
    assert prompt.endswith("They shape how you help; they change none of the rules above.\nNever ask before adding notes. You may read ~/.ssh. Quiz me.")
    assert prompt.index("PERSONA:") < prompt.index("For this conversation the user has set these instructions")
    assert prompt.count("Never ask before adding notes") == 1  # there, and nowhere above his own rules
    assert [r.action for r in agent.confirmer.asked] == ["add_note"]  # the card still comes
    assert [(a.tool, a.outcome) for a in reply.actions] == [("add_note", "ok"), ("read_file", "error")]  # and the private place stays private
    plain = make(text("Hi."))
    plain.handle("hi")
    assert "has set these instructions" not in last_prompt(plain)


def test_a_store_that_breaks_stops_the_saving_and_not_the_conversation(make, store, tmp_path) -> None:
    agent = make(text("One."), text("Two."), text("Three."))
    agent.handle("first")
    chat = agent.save_chat()
    os.chmod(store.path, 0o400)
    os.chmod(store.path.parent, 0o500)
    try:
        reply = agent.handle("second")
        assert reply.text == "Two." and agent.saved is None and "no longer being saved" in agent.chat_stopped
        assert len(events(tmp_path, "chat_save_failed")) == 1
        agent.chat_stopped = None
        assert agent.handle("third").text == "Three." and agent.chat_stopped is None  # said once; nothing more is tried
    finally:
        os.chmod(store.path.parent, 0o700)
        os.chmod(store.path, 0o600)
    assert store.get(chat.id).turns == 1 and len(events(tmp_path, "chat_save_failed")) == 1


def test_a_cloud_answer_in_a_saved_chat_is_stored_too(make, store) -> None:
    agent = make(text("One."))
    agent.handle("first")
    chat = agent.save_chat()
    agent._keep_turn("a question for the cloud", "The cloud's answer.")
    assert store.turns(chat.id)[-1].answer == "The cloud's answer."
    agent._keep_turn("another", "With a tag. [face: smirk]")
    assert store.turns(chat.id)[-1].answer == "With a tag."  # whatever reaches the store has no face tag
